"""Dados de mercado da Binance (API pública — não precisa de chave).

Pega as 200 moedas com maior volume negociado contra USDT na Binance e calcula
as variações de 1h, 24h, 7 dias e 30 dias.
"""
import json
import logging
import re
import time
import zlib

import requests

import config

log = logging.getLogger("binance")

# data-api.binance.vision é o endpoint oficial só de dados de mercado (funciona em mais regiões)
BASES = ["https://data-api.binance.vision", "https://api.binance.com",
         "https://api1.binance.com", "https://api2.binance.com"]

# moedas que não fazem sentido analisar (stablecoins, moedas fiduciárias, ouro tokenizado…)
NOT_COINS = {"USDT", "USDC", "FDUSD", "TUSD", "USDP", "DAI", "BUSD", "USD1", "USDE", "PYUSD",
             "RLUSD", "USDS", "EUR", "EURI", "AEUR", "GBP", "BRL", "TRY", "ARS", "PAXG", "XUSD",
             "BFUSD", "WBTC", "WBETH", "BNSOL", "SUSD", "UST", "USTC"}
LEVERAGED = ("UP", "DOWN", "BULL", "BEAR")
VALID_BASE = re.compile(r"^[A-Z0-9]{2,20}$")  # ignora pares com caracteres especiais (ex.: nomes em chinês)


class MarketError(Exception):
    pass


def coin_id(base: str) -> int:
    return zlib.crc32(base.encode()) & 0x7FFFFFFF


class Binance:
    def __init__(self):
        self.session = requests.Session()
        self.base = None
        self._daily = {}  # par -> (ts, klines diários)

    # ---------------------------------------------------------------- HTTP
    def _get(self, path, params=None):
        bases = ([self.base] + [b for b in BASES if b != self.base]) if self.base else BASES
        last = None
        for base in bases:
            try:
                r = self.session.get(base + path, params=params, timeout=25)
                if r.status_code in (418, 429):
                    wait = min(int(r.headers.get("Retry-After", "30")), 120)
                    log.warning("Limite da Binance, aguardando %ss", wait)
                    time.sleep(wait)
                    last = f"limite ({r.status_code})"
                    continue
                if r.status_code in (403, 451):
                    last = f"{base} bloqueado nesta região ({r.status_code})"
                    continue
                if r.status_code == 400:
                    raise MarketError(r.text[:200])
                r.raise_for_status()
                self.base = base
                return r.json()
            except requests.RequestException as e:
                last = e
        raise MarketError(f"Binance indisponível: {last}")

    # ---------------------------------------------------------------- ajudas
    @staticmethod
    def _is_coin(base: str) -> bool:
        if base in NOT_COINS or not VALID_BASE.match(base):
            return False
        if base.endswith(LEVERAGED) and len(base) > 4:
            return False
        return True

    def _rate(self, tickers_by_symbol):
        if config.CONVERT == "BRL":
            t = tickers_by_symbol.get("USDTBRL")
            if t:
                return float(t["lastPrice"])
        elif config.CONVERT == "EUR":
            t = tickers_by_symbol.get("EURUSDT")
            if t and float(t["lastPrice"]):
                return 1 / float(t["lastPrice"])
        return 1.0

    def _rolling_pct(self, pairs, window):
        """Variação % numa janela móvel (1h, 7d…) para vários pares de uma vez."""
        out = {}
        for i in range(0, len(pairs), 100):
            batch = pairs[i:i + 100]
            try:
                data = self._get("/api/v3/ticker", {
                    "symbols": json.dumps(batch, separators=(",", ":")),
                    "windowSize": window, "type": "MINI",
                })
            except MarketError as e:
                log.warning("Falha na janela %s: %s", window, str(e)[:120])
                if len(batch) > 1:  # tenta em pedaços menores para isolar o par problemático
                    half = len(batch) // 2
                    out.update(self._rolling_pct(batch[:half], window))
                    out.update(self._rolling_pct(batch[half:], window))
                continue
            for t in data:
                o, c = float(t["openPrice"]), float(t["lastPrice"])
                out[t["symbol"]] = (c / o - 1) * 100 if o else 0.0
        return out

    def _daily_stats(self, pair):
        """Variação de 30 dias e mudança de volume (usa velas diárias, com cache de 6h)."""
        cached = self._daily.get(pair)
        if not cached or time.time() - cached[0] > 6 * 3600:
            try:
                kl = self._get("/api/v3/klines", {"symbol": pair, "interval": "1d", "limit": 31})
                cached = (time.time(), kl)
                self._daily[pair] = cached
            except MarketError:
                return 0.0, 0.0
        kl = cached[1]
        if len(kl) < 3:
            return 0.0, 0.0
        first_open = float(kl[0][1])
        last_close = float(kl[-1][4])
        pc_30d = (last_close / first_open - 1) * 100 if first_open else 0.0
        qv_prev, qv_last = float(kl[-3][7]), float(kl[-2][7])  # dois últimos dias completos
        vol_change = (qv_last / qv_prev - 1) * 100 if qv_prev else 0.0
        return pc_30d, vol_change

    def _build(self, tickers, rate, rank_start=1):
        pairs = [t["symbol"] for t in tickers]
        pc1h = self._rolling_pct(pairs, "1h")
        pc7d = self._rolling_pct(pairs, "7d")
        coins = []
        for i, t in enumerate(tickers):
            pair = t["symbol"]
            base = pair[:-4]
            pc30, volchg = self._daily_stats(pair)
            coins.append({
                "id": coin_id(base),
                "symbol": base,
                "name": base,
                "rank": rank_start + i,
                "tags": [],
                "price": float(t["lastPrice"]) * rate,
                "volume_24h": float(t["quoteVolume"]) * rate,
                "volume_change_24h": volchg,
                "market_cap": 0.0,  # a Binance não informa capitalização
                "pc_1h": pc1h.get(pair, 0.0),
                "pc_24h": float(t["priceChangePercent"]),
                "pc_7d": pc7d.get(pair, 0.0),
                "pc_30d": pc30,
                "pc_60d": 0.0,
                "pc_90d": 0.0,
            })
        return coins

    # ---------------------------------------------------------------- público
    def top_listings(self, limit=config.TOP_N):
        """As `limit` moedas com mais volume em USDT na Binance."""
        all_t = self._get("/api/v3/ticker/24hr")
        by_symbol = {t["symbol"]: t for t in all_t}
        now_ms = time.time() * 1000
        usdt = [
            t for t in all_t
            if t["symbol"].endswith("USDT")
            and self._is_coin(t["symbol"][:-4])
            and float(t.get("quoteVolume") or 0) > 0
            and now_ms - float(t.get("closeTime") or 0) < 3 * 3600 * 1000  # par ativo
        ]
        usdt.sort(key=lambda t: float(t["quoteVolume"]), reverse=True)
        return self._build(usdt[:limit], self._rate(by_symbol))

    def quotes(self, symbols):
        """Cotação de moedas específicas (ex.: uma que você comprou e saiu do top 200)."""
        out = []
        rate = 1.0
        if config.CONVERT in ("BRL", "EUR"):
            try:
                pair = "USDTBRL" if config.CONVERT == "BRL" else "EURUSDT"
                rate = self._rate({pair: self._get("/api/v3/ticker/24hr", {"symbol": pair})})
            except MarketError:
                pass
        for s in sorted({s.upper() for s in symbols}):
            try:
                t = self._get("/api/v3/ticker/24hr", {"symbol": f"{s}USDT"})
            except MarketError:
                continue
            out += self._build([t], rate, rank_start=999)
        return out
