"""Bot do Telegram: envia os alertas e recebe seus comandos (comprei, vendi, carteira...)."""
import html
import logging
import re
import time

import requests

import config
import settings

log = logging.getLogger("telegram")


def check_token(token: str) -> str:
    """Confere o token com o Telegram e devolve o @usuário do bot."""
    r = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=15)
    data = r.json()
    if not data.get("ok"):
        raise ValueError(data.get("description") or "token inválido")
    return data["result"].get("username", "")


CUR = {"USD": "$", "BRL": "R$", "EUR": "€"}.get(config.CONVERT, config.CONVERT + " ")


def fmt_price(p):
    if p is None:
        return "-"
    if p >= 1000:
        return f"{CUR}{p:,.2f}"
    if p >= 1:
        return f"{CUR}{p:,.4f}"
    if p >= 0.01:
        return f"{CUR}{p:.5f}"
    return f"{CUR}{p:.8f}"


def esc(s):
    return html.escape(str(s))


# ------------------------------------------------------------------ parser
_NUM = r"(\d+(?:[.,]\d+)?)"
_STOP_WORDS = {"A", "AO", "POR", "DE", "DO", "DA", "EM", "NO", "NA", "QUERO", "LUCRO", "ALVO",
               "STOP", "PRECO", "PREÇO", "INVESTI", "VALOR", "COM", "E", "USD", "US", "REAIS",
               "DOLARES", "DÓLARES", "COMPREI", "VENDI", "PAGUEI", "META"}


def _num(s):
    return float(s.replace(",", "."))


def parse_buy(text: str) -> dict:
    """Entende tanto o formato curto quanto frases naturais. Exemplos:
        /comprei SOL
        /comprei SOL 142.5 15%
        /comprei SOL 142,5 lucro 15 stop 8 valor 500
        comprei sol a 142.5 quero 15% de lucro, investi 500
    """
    t = text.strip()
    t = re.sub(r"^/\w+(@\w+)?", "", t)  # remove o comando
    up = t.upper()
    out = {"symbol": None, "price": None, "target": None, "stop": None, "amount": None}

    for tok in re.findall(r"[^\W\d_]\w{1,14}", t):
        if tok.upper() not in _STOP_WORDS:
            out["symbol"] = tok.upper()
            break

    used = []

    def grab(pattern, key):
        if out[key] is not None:
            return
        for m in re.finditer(pattern, up):
            if any(a <= m.start(1) < b for a, b in used):
                continue
            out[key] = _num(m.group(1))
            used.append(m.span(1))
            return

    grab(_NUM + r"\s*%\s*(?:DE\s+)?(?:LUCRO|ALVO|META)", "target")
    grab(r"(?:LUCRO|ALVO|META)(?:\s+DE)?[\s:=]*" + _NUM, "target")
    grab(r"STOP(?:\s+DE)?[\s:=]*" + _NUM, "stop")
    grab(r"(?:INVESTI|VALOR|PAGUEI|TOTAL)(?:\s+DE)?[\s:=]*(?:R\$|US\$|\$)?\s*" + _NUM, "amount")
    grab(r"(?:\bA\b|\bPOR\b|PRE[CÇ]O|@)[\s:=]*(?:US\$|\$)?\s*" + _NUM, "price")
    grab(_NUM + r"\s*(?:D[OÓ]LARES|REAIS|USDT|USD|BRL)", "amount")
    grab(r"(?:US\$|R\$|\$)\s*" + _NUM, "amount")

    # números restantes: com % = lucro (depois stop); sem % = preço
    for m in re.finditer(_NUM + r"(\s*%)?", up):
        if any(a <= m.start(1) < b for a, b in used):
            continue
        val = _num(m.group(1))
        if m.group(2):
            if out["target"] is None:
                out["target"] = val
            elif out["stop"] is None:
                out["stop"] = val
        else:
            if out["price"] is None:
                out["price"] = val
            elif out["target"] is None:
                out["target"] = val
            elif out["stop"] is None and val < 90:
                out["stop"] = val
    return out


# ------------------------------------------------------------------ bot
class TelegramBot:
    def __init__(self, engine, token=None):
        self.engine = engine
        self.chat_id = settings.get("TELEGRAM_CHAT_ID") or (engine.db.get("telegram_chat_id") or "")
        self.offset = None
        self.pending = {}  # compras esperando você dizer o % de lucro
        self.username = ""
        self.set_token(token if token is not None else settings.get("TELEGRAM_TOKEN"))

    def set_token(self, token):
        """Troca o token do bot sem reiniciar o app (usado pela tela de Configurações)."""
        self.token = (token or "").strip()
        self.api = f"https://api.telegram.org/bot{self.token}"
        self.offset = None
        self.enabled = bool(self.token)
        self.username = ""
        if self.enabled:
            try:
                self.username = check_token(self.token)
            except Exception as e:  # noqa: BLE001
                log.warning("Token do Telegram não confirmado: %s", e)

    # ---------- envio ----------
    def send(self, text, chat_id=None):
        chat_id = chat_id or self.chat_id
        if not self.enabled or not chat_id:
            log.info("[telegram desligado] %s", re.sub("<[^>]+>", "", text)[:200])
            return
        for chunk in [text[i:i + 3900] for i in range(0, len(text), 3900)]:
            try:
                requests.post(f"{self.api}/sendMessage", json={
                    "chat_id": chat_id, "text": chunk, "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                }, timeout=20)
            except requests.RequestException as e:
                log.warning("Falha ao enviar no Telegram: %s", e)

    # ---------- recebimento ----------
    def run_forever(self):
        warned = False
        while True:
            if not self.enabled:
                if not warned:
                    log.warning("Telegram ainda não configurado: cole o token em ⚙️ Configurações no painel")
                    warned = True
                time.sleep(5)
                continue
            if warned:
                log.info("Bot do Telegram ligado (@%s), ouvindo comandos…", self.username or "?")
                warned = False
            api = self.api
            try:
                params = {"timeout": 25}
                if self.offset:
                    params["offset"] = self.offset
                r = requests.get(f"{api}/getUpdates", params=params, timeout=35)
                if api != self.api:  # token trocado durante a espera
                    continue
                data = r.json()
                if not data.get("ok"):
                    log.warning("Telegram recusou o token: %s", data.get("description"))
                    time.sleep(15)
                    continue
                for upd in data.get("result", []):
                    self.offset = upd["update_id"] + 1
                    msg = upd.get("message") or upd.get("edited_message")
                    if msg and msg.get("text"):
                        self.handle(msg)
            except Exception as e:  # noqa: BLE001 - o bot nunca pode morrer
                log.warning("Erro no loop do Telegram: %s", e)
                time.sleep(5)

    def handle(self, msg):
        chat = str(msg["chat"]["id"])
        text = msg["text"].strip()
        low = text.lower()

        if low.startswith("/start"):
            if not self.chat_id:
                self.chat_id = chat
                self.engine.db.set("telegram_chat_id", chat)
            if chat != str(self.chat_id):
                self.send("⛔ Este bot é privado.", chat)
                return
            self.send(HELP_TEXT.format(chat=chat), chat)
            return

        if chat != str(self.chat_id):
            self.send("⛔ Este bot é privado.", chat)
            return

        try:
            reply = self.route(chat, text, low)
        except Exception as e:  # noqa: BLE001
            log.exception("Erro ao processar comando")
            reply = f"⚠️ Erro: {esc(e)}"
        if reply:
            self.send(reply, chat)

    def route(self, chat, text, low):
        # resposta a "quanto de lucro você quer?"
        if chat in self.pending and re.fullmatch(r"\s*\d+(?:[.,]\d+)?\s*%?\s*", text):
            data = self.pending.pop(chat)
            data["target"] = _num(text.replace("%", "").strip())
            return self.engine.register_buy(**data)

        if low.startswith(("/comprei", "comprei")):
            p = parse_buy(text)
            if not p["symbol"]:
                return "Me diga a moeda. Ex.: <code>/comprei SOL 142.5 15%</code>"
            if p["target"] is None:
                self.pending[chat] = p
                coin = self.engine.find_coin(p["symbol"])
                hint = ""
                if coin:
                    a = self.engine.brain.think(coin)
                    hint = (f"\n🧠 Pela volatilidade, eu sugiro alvo de "
                            f"<b>{a['suggested_target_pct']}%</b> e stop de {a['suggested_stop_pct']}%.")
                return (f"✅ Anotei a compra de <b>{esc(p['symbol'])}</b>."
                        f"\n💰 Quanto % de lucro você quer? (responda só o número, ex.: 15){hint}")
            return self.engine.register_buy(**p)

        if low.startswith(("/vendi", "vendi")):
            p = parse_buy(text)
            if not p["symbol"]:
                return "Qual moeda? Ex.: <code>/vendi SOL 165.2</code>"
            return self.engine.register_sell(p["symbol"], p["price"])

        if low.startswith(("/lucro", "/alvo")):
            p = parse_buy(text)
            val = p["target"] if p["target"] is not None else p["price"]
            if not p["symbol"] or val is None:
                return "Use: <code>/lucro SOL 20</code>"
            return self.engine.update_position_param(p["symbol"], target=val)

        if low.startswith("/stop"):
            p = parse_buy(text)
            val = p["stop"] if p["stop"] is not None else (p["price"] or p["target"])
            if not p["symbol"] or val is None:
                return "Use: <code>/stop SOL 8</code>"
            return self.engine.update_position_param(p["symbol"], stop=val)

        if low.startswith(("/carteira", "/posicoes", "/posições")):
            return self.engine.portfolio_text()

        if low.startswith(("/analise", "/análise")):
            parts = text.split()
            if len(parts) < 2:
                return "Use: <code>/analise BTC</code>"
            return self.engine.analysis_text(parts[1])

        if low.startswith(("/top", "/oportunidades")):
            return self.engine.top_text()

        if low.startswith(("/cerebro", "/cérebro")):
            return self.engine.brain_text()

        if low.startswith(("/ajuda", "/help")):
            return HELP_TEXT.format(chat=chat)

        return "Não entendi 🤔. Mande /ajuda para ver os comandos."


HELP_TEXT = """🧠 <b>Crypto Brain</b> — sua IA de cripto

Eu analiso as 200 moedas mais negociadas da Binance o tempo todo e te aviso:
🟢 quando aparecer uma boa hora de <b>comprar</b>
🎯 quando sua moeda bater o <b>lucro</b> que você pediu
🚨 quando uma moeda sua estiver com cara de que vai <b>despencar</b>

<b>Comandos</b>
/comprei SOL 142.5 15% — registra compra (preço e lucro desejado)
   também entendo: <i>comprei sol a 142,5 quero 15% de lucro, stop 8, investi 500</i>
   sem preço eu uso o preço atual; sem lucro eu te pergunto
/vendi SOL 165 — fecha a posição (e eu aprendo com o resultado)
/lucro SOL 20 — muda o alvo de lucro
/stop SOL 8 — muda o stop de proteção
/carteira — suas posições e o lucro agora
/analise BTC — o que meu cérebro acha da moeda
/top — melhores oportunidades agora
/cerebro — quanto eu já aprendi

Seu chat id: <code>{chat}</code>
⚠️ Isto é apoio à decisão, não recomendação financeira."""
