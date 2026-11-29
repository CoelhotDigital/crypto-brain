"""Mercado simulado para testar o app sem chaves (python main.py --demo)."""
import math
import random

NAMES = ["Bitcoin", "Ethereum", "Solana", "XRP", "BNB", "Cardano", "Dogecoin", "Avalanche", "Chainlink",
         "Polkadot", "Tron", "Toncoin", "Sui", "Near", "Aptos", "Litecoin", "Render", "Injective",
         "Arbitrum", "Optimism", "Pepe", "Bonk", "Kaspa", "Stellar", "Hedera", "Cosmos", "Filecoin",
         "Algorand", "Fetch", "Sei"]
SYMBOLS = ["BTC", "ETH", "SOL", "XRP", "BNB", "ADA", "DOGE", "AVAX", "LINK", "DOT", "TRX", "TON",
           "SUI", "NEAR", "APT", "LTC", "RENDER", "INJ", "ARB", "OP", "PEPE", "BONK", "KAS", "XLM",
           "HBAR", "ATOM", "FIL", "ALGO", "FET", "SEI"]


class FakeMarket:
    def __init__(self, n=200, seed=7):
        rnd = random.Random(seed)
        self.rnd = rnd
        self.coins = []
        for i in range(n):
            sym = SYMBOLS[i] if i < len(SYMBOLS) else f"C{i:03d}"
            name = NAMES[i] if i < len(NAMES) else f"Coin {i}"
            price = 60000 / (1 + i) ** 1.6 * rnd.uniform(0.5, 1.5)
            self.coins.append({
                "id": 1000 + i, "symbol": sym, "name": name, "rank": i + 1, "tags": [],
                "price": price, "drift": rnd.gauss(0, 0.002), "vol": rnd.uniform(0.002, 0.012),
                "mcap": 1.2e12 / (1 + i) ** 1.3, "hist": [price] * 300,
            })

    def _step(self):
        for c in self.coins:
            if self.rnd.random() < 0.02:  # muda de "regime" (tendência)
                c["drift"] = self.rnd.gauss(0, 0.003)
            shock = self.rnd.gauss(c["drift"], c["vol"])
            c["price"] *= math.exp(shock)
            c["hist"].append(c["price"])
            c["hist"] = c["hist"][-300:]

    def _row(self, c):
        h = c["hist"]
        pc = lambda k: (h[-1] / h[-1 - k] - 1) * 100 if len(h) > k else 0.0  # noqa: E731
        mcap = c["mcap"] * (c["price"] / h[0])
        return {
            "id": c["id"], "symbol": c["symbol"], "name": c["name"], "rank": c["rank"], "tags": [],
            "price": c["price"], "market_cap": mcap,
            "volume_24h": mcap * self.rnd.uniform(0.02, 0.2),
            "volume_change_24h": self.rnd.gauss(5, 30),
            "pc_1h": pc(2), "pc_24h": pc(24), "pc_7d": pc(84), "pc_30d": pc(200) * 1.5,
            "pc_60d": pc(250) * 2, "pc_90d": pc(299) * 2.5,
        }

    def top_listings(self, limit=200):
        self._step()
        return [self._row(c) for c in self.coins[:limit]]

    def quotes(self, symbols):
        s = {x.upper() for x in symbols}
        return [self._row(c) for c in self.coins if c["symbol"] in s]
