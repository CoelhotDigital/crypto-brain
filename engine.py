"""Motor principal: varre o mercado, pensa, avisa, acompanha suas compras e aprende."""
import collections
import logging
import threading
import time

import config
from brain import Brain
from telegram_bot import esc, fmt_price

log = logging.getLogger("engine")


class Engine:
    def __init__(self, market, storage):
        self.market = market
        self.db = storage
        self.brain = Brain(storage)
        self.bot = None  # ligado depois em main.py
        self.coins = {}          # símbolo -> dados mais recentes
        self.ranking = []        # análises ordenadas pela nota
        self.events = collections.deque(maxlen=120)
        self.last_scan = 0
        self.scan_count = 0
        self.market_mood = {}
        self.lock = threading.RLock()
        self._last_market_alert = 0

    # ------------------------------------------------------------------ util
    def notify(self, text, kind="info"):
        plain = text.replace("<b>", "").replace("</b>", "").replace("<i>", "").replace("</i>", "")
        plain = plain.replace("<code>", "").replace("</code>", "")
        short = "\n".join(plain.splitlines()[:3])
        self.events.appendleft({"ts": time.time(), "kind": kind, "text": short})
        if self.bot:
            self.bot.send(text)

    def log_event(self, text, kind="info"):
        self.events.appendleft({"ts": time.time(), "kind": kind, "text": text})

    @staticmethod
    def tradable(c):
        if c["symbol"] in config.EXCLUDED_SYMBOLS:
            return False
        if any(t in config.EXCLUDED_TAGS for t in c.get("tags", [])):
            return False
        return c["price"] > 0 and c["volume_24h"] >= config.MIN_VOLUME_USD

    def find_coin(self, symbol):
        symbol = symbol.upper()
        with self.lock:
            if symbol in self.coins:
                return self.coins[symbol]
        try:
            found = self.market.quotes([symbol])
            if found:
                with self.lock:
                    self.coins[symbol] = found[0]
                return found[0]
        except Exception as e:  # noqa: BLE001
            log.warning("Não achei %s: %s", symbol, e)
        return None

    # ------------------------------------------------------------------ varredura
    def scan_once(self):
        coins = self.market.top_listings(config.TOP_N)
        if not coins:
            return
        # moedas que você tem mas que estão fora do top 200
        held = {p["symbol"] for p in self.db.open_positions()}
        missing = held - {c["symbol"] for c in coins}
        if missing:
            try:
                coins += self.market.quotes(sorted(missing))
            except Exception as e:  # noqa: BLE001
                log.warning("Falha ao buscar moedas da carteira: %s", e)

        self.db.save_snapshots(coins)
        with self.lock:
            self.coins = {c["symbol"]: c for c in coins}

        analyses = [self.brain.think(c) for c in coins if self.tradable(c)]
        analyses.sort(key=lambda a: a["score"], reverse=True)
        with self.lock:
            self.ranking = analyses

        top20 = coins[:20]
        self.market_mood = {
            "avg_1h": sum(c["pc_1h"] for c in top20) / len(top20),
            "avg_24h": sum(c["pc_24h"] for c in top20) / len(top20),
            "up_24h": sum(1 for c in coins if c["pc_24h"] > 0),
            "total": len(coins),
        }

        self._buy_signals(analyses)
        self._check_positions()
        self._market_alert()
        self._learn([c for c in coins if self.tradable(c)])

        self.last_scan = time.time()
        self.scan_count += 1
        best = analyses[0] if analyses else None
        self.log_event(f"Varredura #{self.scan_count}: {len(analyses)} moedas analisadas"
                       + (f" · melhor: {best['symbol']} ({best['score']})" if best else ""), "scan")

    def run_forever(self):
        while True:
            t0 = time.time()
            try:
                self.scan_once()
            except Exception as e:  # noqa: BLE001
                log.exception("Erro na varredura")
                self.log_event(f"Erro na varredura: {e}", "error")
            time.sleep(max(5, config.SCAN_INTERVAL_SEC - (time.time() - t0)))

    # ------------------------------------------------------------------ compra
    def _buy_signals(self, analyses):
        held = {p["symbol"] for p in self.db.open_positions()}
        sent = 0
        for a in analyses:
            if sent >= config.MAX_SIGNALS_PER_SCAN or a["score"] < config.BUY_SCORE_THRESHOLD:
                break
            if a["symbol"] in held:
                continue
            if time.time() - self.db.last_signal_ts(a["id"]) < config.SIGNAL_COOLDOWN_HOURS * 3600:
                continue
            self.db.add_signal(self.coins[a["symbol"]], a["score"], a["features"])
            self.notify(self._buy_message(a), "buy")
            sent += 1

    def _buy_message(self, a):
        reasons = "\n".join(f"  • {esc(r)}" for r in a["reasons"][:6])
        p = a["price"]
        return (
            f"🟢 <b>HORA DE COMPRAR? {esc(a['symbol'])}</b> ({esc(a['name'])}, #{a['rank']})\n"
            f"💵 Preço: <b>{fmt_price(p)}</b>\n"
            f"🧠 Nota do cérebro: <b>{a['score']}/100</b> "
            f"(instinto {a['instinct']} · rede neural {a['neural_prob']}% · peso da rede {a['neural_weight']}%)\n"
            f"📈 1h {a['pc_1h']:+.2f}% · 24h {a['pc_24h']:+.2f}% · 7d {a['pc_7d']:+.2f}%\n"
            f"🎯 Alvo sugerido: +{a['suggested_target_pct']}% → {fmt_price(p * (1 + a['suggested_target_pct'] / 100))}\n"
            f"🛡️ Stop sugerido: -{a['suggested_stop_pct']}% → {fmt_price(p * (1 - a['suggested_stop_pct'] / 100))}\n"
            f"<b>Por quê:</b>\n{reasons}\n\n"
            f"Se comprar, me avise: <code>/comprei {esc(a['symbol'])} {p:.6g} {a['suggested_target_pct']}%</code>"
        )

    def register_buy(self, symbol, price=None, target=None, stop=None, amount=None):
        coin = self.find_coin(symbol)
        if not coin:
            return f"❌ Não encontrei a moeda {esc(symbol)} na Binance."
        price = price or coin["price"]
        target = target if target is not None else config.DEFAULT_TARGET_PCT
        analysis = self.brain.think(coin)
        stop = stop if stop is not None else analysis["suggested_stop_pct"]
        self.db.open_position(coin, price, target, stop, amount, analysis["features"])
        self.log_event(f"Compra registrada: {coin['symbol']} a {fmt_price(price)} (alvo +{target}%)", "position")
        return (
            f"📝 <b>Compra registrada: {esc(coin['symbol'])}</b>\n"
            f"💵 Entrada: {fmt_price(price)}" + (f" · investido: {amount:,.2f} {config.CONVERT}" if amount else "") + "\n"
            f"🎯 Alvo: +{target:g}% → <b>{fmt_price(price * (1 + target / 100))}</b>\n"
            f"🛡️ Stop: -{stop:g}% → {fmt_price(price * (1 - stop / 100))}\n"
            f"📊 Preço agora: {fmt_price(coin['price'])} · nota do cérebro: {analysis['score']}\n\n"
            f"Pode deixar comigo 👀 Vou vigiar e te aviso na hora de vender ou se ela ameaçar despencar."
        )

    # ------------------------------------------------------------------ venda
    def register_sell(self, symbol, price=None):
        pos = self.db.find_open_position(symbol)
        if not pos:
            return f"Você não tem posição aberta em {esc(symbol.upper())}."
        coin = self.find_coin(symbol)
        price = price or (coin["price"] if coin else pos["entry_price"])
        self.db.close_position(pos["id"], price)
        pnl = (price - pos["entry_price"]) / pos["entry_price"] * 100
        # o cérebro aprende com o resultado real da sua operação
        import json
        self.brain.learn(json.loads(pos["features"] or "{}"), 1 if pnl > 0.5 else 0)
        self.brain.save()
        money = f" ({pos['amount_usd'] * pnl / 100:+,.2f} {config.CONVERT})" if pos["amount_usd"] else ""
        emoji = "🏆" if pnl > 0 else "📉"
        self.log_event(f"Venda registrada: {pos['symbol']} {pnl:+.2f}%", "position")
        return (f"{emoji} <b>Venda registrada: {esc(pos['symbol'])}</b>\n"
                f"Entrada {fmt_price(pos['entry_price'])} → saída {fmt_price(price)}\n"
                f"Resultado: <b>{pnl:+.2f}%</b>{money}\n🧠 Aprendi com essa operação.")

    def update_position_param(self, symbol, target=None, stop=None):
        pos = self.db.find_open_position(symbol)
        if not pos:
            return f"Você não tem posição aberta em {esc(symbol.upper())}."
        if target is not None:
            self.db.update_position(pos["id"], target_pct=target, alerted_target=0, alerted_near=0)
            return f"🎯 Novo alvo de {esc(pos['symbol'])}: +{target:g}% → {fmt_price(pos['entry_price'] * (1 + target / 100))}"
        self.db.update_position(pos["id"], stop_pct=stop, alerted_stop=0)
        return f"🛡️ Novo stop de {esc(pos['symbol'])}: -{stop:g}% → {fmt_price(pos['entry_price'] * (1 - stop / 100))}"

    def _check_positions(self):
        now = time.time()
        for pos in self.db.open_positions():
            coin = self.coins.get(pos["symbol"])
            if not coin:
                continue
            price, entry = coin["price"], pos["entry_price"]
            peak = max(pos["peak_price"] or entry, price)
            if peak != pos["peak_price"]:
                self.db.update_position(pos["id"], peak_price=peak)
                pos["peak_price"] = peak
            pnl = (price - entry) / entry * 100
            from_peak = (price - peak) / peak * 100
            target, stop = pos["target_pct"], pos["stop_pct"]
            danger, dreasons = self.brain.danger(coin, pos)
            analysis = self.brain.think(coin)
            sym = esc(pos["symbol"])
            money = f" ({pos['amount_usd'] * pnl / 100:+,.2f} {config.CONVERT})" if pos["amount_usd"] else ""

            # 🎯 bateu o lucro desejado
            if pnl >= target and not pos["alerted_target"]:
                strong = analysis["score"] >= 65 and danger < 35
                advice = (f"🧠 O momento ainda está forte (nota {analysis['score']}). Dá para segurar com "
                          f"stop móvel em {fmt_price(peak * 0.97)} — eu continuo vigiando."
                          if strong else
                          f"🧠 O impulso está perdendo força (nota {analysis['score']}, perigo {danger:.0f}). "
                          f"<b>Minha leitura: realize o lucro.</b>")
                self.notify(f"🎯💰 <b>HORA DE VENDER {sym}!</b>\n"
                            f"Seu alvo de +{target:g}% foi atingido.\n"
                            f"Entrada {fmt_price(entry)} → agora <b>{fmt_price(price)}</b>\n"
                            f"Lucro: <b>{pnl:+.2f}%</b>{money}\n{advice}\n\n"
                            f"Vendeu? Me avise: <code>/vendi {sym} {price:.6g}</code>", "sell")
                self.db.update_position(pos["id"], alerted_target=1)
                continue

            # 📉 já passou do alvo e está devolvendo o lucro
            if pos["alerted_target"] and from_peak <= -3 and pnl > 0 and \
                    now - (pos["last_crash_alert"] or 0) > config.CRASH_ALERT_COOLDOWN_MIN * 60:
                self.notify(f"⚠️ <b>{sym} está devolvendo o lucro</b>\n"
                            f"Caiu {from_peak:.1f}% desde o topo ({fmt_price(peak)}). "
                            f"Lucro atual: <b>{pnl:+.2f}%</b>{money}\n"
                            f"🧠 Eu venderia agora para garantir.", "sell")
                self.db.update_position(pos["id"], last_crash_alert=now)
                continue

            # 👀 perto do alvo
            if pnl >= target * 0.8 and not pos["alerted_near"] and not pos["alerted_target"]:
                self.notify(f"👀 <b>{sym} chegando no alvo</b>: {pnl:+.2f}% de +{target:g}%"
                            f" · preço {fmt_price(price)}", "info")
                self.db.update_position(pos["id"], alerted_near=1)

            # 🛑 stop
            if pnl <= -stop and not pos["alerted_stop"]:
                self.notify(f"🛑 <b>STOP ATINGIDO EM {sym}</b>\n"
                            f"Queda de <b>{pnl:.2f}%</b>{money} (seu limite era -{stop:g}%).\n"
                            f"Preço {fmt_price(price)} · perigo {danger:.0f}/100\n"
                            f"🧠 Proteja seu capital: considere vender.\n"
                            f"<code>/vendi {sym} {price:.6g}</code>", "danger")
                self.db.update_position(pos["id"], alerted_stop=1)
                continue

            # 🚨 risco de despencar
            if danger >= 60 and now - (pos["last_crash_alert"] or 0) > config.CRASH_ALERT_COOLDOWN_MIN * 60:
                reasons = "\n".join(f"  • {esc(r)}" for r in dreasons)
                self.notify(f"🚨 <b>ALERTA: {sym} pode despencar</b>\n"
                            f"Perigo: <b>{danger:.0f}/100</b> · seu resultado: {pnl:+.2f}%{money}\n"
                            f"{reasons}\n🧠 Avalie sair ou apertar o stop: <code>/stop {sym} 3</code>", "danger")
                self.db.update_position(pos["id"], last_crash_alert=now)

    def _market_alert(self):
        m = self.market_mood
        if not m:
            return
        if m["avg_1h"] <= -2.5 and time.time() - self._last_market_alert > 3 * 3600:
            self._last_market_alert = time.time()
            self.notify(f"🌪️ <b>MERCADO EM QUEDA FORTE</b>\nAs top 20 caem em média {m['avg_1h']:.2f}% na última hora "
                        f"({m['avg_24h']:+.2f}% em 24h). Cuidado com novas compras e revise seus stops.", "danger")

    # ------------------------------------------------------------------ aprendizado
    def _learn(self, coins):
        import json
        horizon = config.LEARN_HORIZON_HOURS * 3600
        cutoff = time.time() - horizon
        learned = 0

        for s in self.db.pending_samples(cutoff):
            label = self._outcome(s["coin_id"], s["ts"], s["price"], horizon)
            if label is not None:
                self.brain.learn(json.loads(s["features"]), label[0])
                learned += 1
            self.db.mark_sample(s["id"])

        for s in self.db.pending_signals(cutoff):
            label = self._outcome(s["coin_id"], s["ts"], s["price"], horizon)
            if label is None:
                self.db.mark_signal(s["id"], None, None)
                continue
            win, gain = label
            self.db.mark_signal(s["id"], win, gain)
            self.brain.learn(json.loads(s["features"]), win)
            self.brain.learn(json.loads(s["features"]), win)  # sinais reais pesam em dobro
            learned += 1
            self.log_event(f"Sinal de {s['symbol']} avaliado: {'✅ acertou' if win else '❌ errou'} "
                           f"(máx {gain:+.1f}%)", "learn")

        self.db.add_samples(self.brain.sample_for_study(coins))
        self.db.prune_samples()
        if learned:
            self.log_event(f"🧠 Aprendi com {learned} experiências (total {self.brain.trained})", "learn")
        self.brain.save()

    def _outcome(self, coin_id, ts, price0, horizon):
        end_price = self.db.price_at(coin_id, ts + horizon)
        mx = self.db.max_price_between(coin_id, ts, ts + horizon)
        if not end_price or not mx or not price0:
            return None
        gain = (mx - price0) / price0 * 100
        end = (end_price - price0) / price0 * 100
        win = 1 if gain >= config.LEARN_WIN_PCT and end > -config.LEARN_WIN_PCT else 0
        return win, gain

    # ------------------------------------------------------------------ textos p/ Telegram
    def portfolio_text(self):
        positions = self.db.open_positions()
        if not positions:
            return "📭 Nenhuma posição aberta. Quando comprar, me avise com /comprei."
        lines, total_usd = ["💼 <b>Sua carteira</b>"], 0.0
        for p in positions:
            c = self.coins.get(p["symbol"])
            price = c["price"] if c else p["entry_price"]
            pnl = (price - p["entry_price"]) / p["entry_price"] * 100
            danger = self.brain.danger(c, p)[0] if c else 0
            prog = max(0, min(10, int(pnl / p["target_pct"] * 10))) if p["target_pct"] else 0
            bar = "█" * prog + "░" * (10 - prog)
            usd = ""
            if p["amount_usd"]:
                v = p["amount_usd"] * pnl / 100
                total_usd += v
                usd = f" ({v:+,.2f} {config.CONVERT})"
            lines.append(f"\n<b>{esc(p['symbol'])}</b> {'🟢' if pnl >= 0 else '🔴'} <b>{pnl:+.2f}%</b>{usd}\n"
                         f"  {fmt_price(p['entry_price'])} → {fmt_price(price)}\n"
                         f"  alvo +{p['target_pct']:g}% [{bar}] · stop -{p['stop_pct']:g}% · perigo {danger:.0f}")
        if total_usd:
            lines.append(f"\n<b>Total: {total_usd:+,.2f} {config.CONVERT}</b>")
        return "\n".join(lines)

    def analysis_text(self, symbol):
        coin = self.find_coin(symbol)
        if not coin:
            return f"❌ Não encontrei {esc(symbol.upper())}."
        a = self.brain.think(coin)
        danger, dr = self.brain.danger(coin)
        verdict = ("🟢 boa entrada" if a["score"] >= config.BUY_SCORE_THRESHOLD else
                   "🟡 neutra, espere" if a["score"] >= 50 else "🔴 evite por enquanto")
        reasons = "\n".join(f"  • {esc(r)}" for r in a["reasons"]) or "  • sem destaques"
        dtext = ("\n".join(f"  • {esc(r)}" for r in dr)) if dr else "  • nada preocupante agora"
        return (f"🧠 <b>Análise de {esc(a['symbol'])}</b> ({esc(a['name'])}, #{a['rank']})\n"
                f"💵 {fmt_price(a['price'])} · 1h {a['pc_1h']:+.2f}% · 24h {a['pc_24h']:+.2f}% · 7d {a['pc_7d']:+.2f}%\n"
                f"Nota: <b>{a['score']}/100</b> → {verdict}\n"
                f"RSI {a['raw']['rsi']:.0f} · MACD {a['raw']['macd_pct']:+.2f}% · volatilidade/dia {a['raw']['daily_vol']:.1f}%\n"
                f"🎯 alvo sugerido +{a['suggested_target_pct']}% · 🛡️ stop -{a['suggested_stop_pct']}%\n"
                f"<b>Sinais a favor/contra:</b>\n{reasons}\n<b>Perigo de queda: {danger:.0f}/100</b>\n{dtext}")

    def top_text(self, n=10):
        with self.lock:
            top = self.ranking[:n]
        if not top:
            return "Ainda estou fazendo a primeira varredura, tente em 1 minuto ⏳"
        lines = ["🏆 <b>Melhores oportunidades agora</b> (top 200)\n"]
        for i, a in enumerate(top, 1):
            lines.append(f"{i}. <b>{esc(a['symbol'])}</b> {a['score']} · {fmt_price(a['price'])} · "
                         f"24h {a['pc_24h']:+.1f}% · alvo +{a['suggested_target_pct']}%")
        lines.append("\nDetalhes: /analise SÍMBOLO")
        return "\n".join(lines)

    def brain_text(self):
        s, st = self.brain.stats(), self.db.signal_stats()
        top_w = sorted(s["weights"].items(), key=lambda kv: abs(kv[1]), reverse=True)[:5]
        w = "\n".join(f"  • {k}: {v:+.3f}" for k, v in top_w)
        hit = f"{st['hit_rate']:.0f}%" if st["hit_rate"] is not None else "ainda avaliando"
        acc = f"{s['accuracy']}%" if s["accuracy"] is not None else "-"
        return (f"🧠 <b>Meu cérebro</b>\nExperiências aprendidas: <b>{s['trained']}</b>\n"
                f"Precisão da rede neural: {acc}\nPeso da rede na decisão: {s['neural_weight']}%\n"
                f"Sinais enviados: {st['total']} · avaliados: {st['evaluated']} · acerto: {hit}\n"
                f"<b>O que mais pesa para mim hoje:</b>\n{w}")

    # ------------------------------------------------------------------ painel
    def snapshot(self):
        with self.lock:
            ranking = self.ranking[:30]
        positions = []
        for p in self.db.open_positions():
            c = self.coins.get(p["symbol"])
            price = c["price"] if c else p["entry_price"]
            pnl = (price - p["entry_price"]) / p["entry_price"] * 100
            positions.append({
                "symbol": p["symbol"], "entry": p["entry_price"], "price": price, "pnl": pnl,
                "target": p["target_pct"], "stop": p["stop_pct"], "amount": p["amount_usd"],
                "danger": self.brain.danger(c, p)[0] if c else 0,
            })
        return {
            "now": time.time(),
            "last_scan": self.last_scan,
            "scan_count": self.scan_count,
            "interval": config.SCAN_INTERVAL_SEC,
            "threshold": config.BUY_SCORE_THRESHOLD,
            "mood": self.market_mood,
            "brain": self.brain.stats(),
            "signals": self.db.signal_stats(),
            "ranking": [{k: a[k] for k in ("symbol", "name", "rank", "price", "score", "instinct",
                                             "neural_prob", "pc_1h", "pc_24h", "pc_7d",
                                             "suggested_target_pct", "suggested_stop_pct", "reasons")}
                        for a in ranking],
            "positions": positions,
            "recent_signals": [{k: s[k] for k in ("symbol", "ts", "price", "score", "outcome", "max_gain")}
                               for s in self.db.recent_signals(10)],
            "events": list(self.events)[:40],
            "telegram": {
                "configured": bool(self.bot and self.bot.enabled),
                "bot_username": self.bot.username if self.bot else "",
                "owner_linked": bool(self.bot and self.bot.chat_id),
            },
        }
