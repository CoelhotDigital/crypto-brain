"""O CÉREBRO 🧠

Duas partes trabalham juntas:

1. Córtex de regras (instinto): indicadores técnicos clássicos — tendência, momento,
   RSI, MACD, volume, liquidez, queda desde o topo — viram uma nota de 0 a 100.
2. Rede neural própria (memória/aprendizado): um modelo que aprende sozinho com o
   próprio histórico. A cada varredura ele "fotografa" moedas, espera o horizonte
   configurado (ex.: 24h) e confere se elas subiram. Com isso ajusta seus pesos e,
   conforme ganha experiência, passa a ter mais voz na nota final.

Nada aqui é garantia de lucro: é uma ferramenta de apoio à decisão.
"""
import math
import random

import config

FEATURES = [
    "pc_1h", "pc_24h", "pc_7d", "pc_30d", "trend", "liquidity", "vol_change",
    "rsi", "macd", "drawdown", "volatility", "rank", "bias",
]


# ------------------------------------------------------------------ indicadores
def ema(values, period):
    if not values:
        return None
    k = 2 / (period + 1)
    e = values[0]
    for v in values[1:]:
        e = v * k + e * (1 - k)
    return e


def rsi(values, period=14):
    if len(values) < period + 1:
        return None
    gains, losses = 0.0, 0.0
    for a, b in zip(values[-period - 1:-1], values[-period:]):
        d = b - a
        if d > 0:
            gains += d
        else:
            losses -= d
    if losses == 0:
        return 100.0
    rs = (gains / period) / (losses / period)
    return 100 - 100 / (1 + rs)


def stdev_returns(values):
    if len(values) < 3:
        return None
    rets = [(b - a) / a for a, b in zip(values[:-1], values[1:]) if a]
    if len(rets) < 2:
        return None
    m = sum(rets) / len(rets)
    return math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1))


def _t(x, scale):
    return math.tanh(x / scale)


# ------------------------------------------------------------------ cérebro
class Brain:
    def __init__(self, storage):
        self.db = storage
        state = storage.get("brain_model") or {}
        self.weights = state.get("weights") or {f: 0.0 for f in FEATURES}
        self.trained = state.get("trained", 0)
        self.correct = state.get("correct", 0)  # acertos do modelo antes de treinar (validação online)
        self.lr = 0.05
        self.activity = {f: 0.0 for f in FEATURES}  # usado pelo painel p/ animar o cérebro

    # ---------- percepção: transforma dados crus em sinais nervosos ----------
    def perceive(self, coin):
        prices, _ = self.db.price_history(coin["id"], since_hours=72)
        prices = prices + [coin["price"]]

        r = rsi(prices[-60:]) if len(prices) >= 15 else None
        if r is None:  # aproximação enquanto o cérebro ainda não tem histórico próprio
            r = 50 + 50 * math.tanh((coin["pc_24h"] * 0.6 + coin["pc_1h"] * 2) / 12)

        macd_pct = 0.0
        if len(prices) >= 26:
            e12, e26 = ema(prices[-80:], 12), ema(prices[-80:], 26)
            macd_pct = (e12 - e26) / e26 * 100 if e26 else 0.0
        else:
            macd_pct = (coin["pc_24h"] - coin["pc_7d"] / 7) / 3

        high = max(prices) if prices else coin["price"]
        drawdown = (coin["price"] - high) / high * 100 if high else 0.0

        vol = stdev_returns(prices[-100:])
        # volatilidade diária estimada (%)
        if vol is not None and len(prices) > 20:
            per_day = 86400 / max(config.SCAN_INTERVAL_SEC, 60)
            daily_vol = vol * math.sqrt(per_day) * 100
        else:
            daily_vol = max(abs(coin["pc_24h"]), abs(coin["pc_7d"]) / math.sqrt(7), 1.0)

        liq = coin["volume_24h"] / coin["market_cap"] if coin.get("market_cap") else None

        raw = {
            "price": coin["price"], "rsi": r, "macd_pct": macd_pct, "drawdown": drawdown,
            "daily_vol": daily_vol, "liquidity": liq, "history_points": len(prices),
        }
        f = {
            "pc_1h": _t(coin["pc_1h"], 3),
            "pc_24h": _t(coin["pc_24h"], 8),
            "pc_7d": _t(coin["pc_7d"], 20),
            "pc_30d": _t(coin["pc_30d"], 40),
            "trend": 1.0 if coin["pc_7d"] > 0 and coin["pc_30d"] > 0 else
                     (-1.0 if coin["pc_7d"] < 0 and coin["pc_30d"] < 0 else 0.0),
            "liquidity": _t(liq - 0.05, 0.1) if liq is not None else 0.0,
            "vol_change": _t(coin["volume_change_24h"], 100),
            "rsi": (r - 50) / 50,
            "macd": _t(macd_pct, 2),
            "drawdown": _t(drawdown, 15),
            "volatility": _t(daily_vol - 5, 5),
            "rank": 1 - min(coin.get("rank") or 200, 200) / 200,
            "bias": 1.0,
        }
        return f, raw

    # ---------- córtex de regras ----------
    def instinct(self, coin, raw):
        score, reasons = 50.0, []
        pc1, pc24, pc7, pc30 = coin["pc_1h"], coin["pc_24h"], coin["pc_7d"], coin["pc_30d"]
        r = raw["rsi"]

        if pc7 > 0 and pc30 > 0:
            score += 10; reasons.append("tendência de alta em 7 e 30 dias")
        elif pc7 < 0 and pc30 < 0:
            score -= 12; reasons.append("tendência de baixa em 7 e 30 dias")

        if 0.5 <= pc24 <= 8:
            score += 8; reasons.append(f"alta saudável em 24h ({pc24:+.1f}%)")
        elif pc24 > 20:
            score -= 12; reasons.append(f"subiu demais em 24h ({pc24:+.1f}%), risco de correção")
        elif pc24 < -10:
            score -= 8; reasons.append(f"queda forte em 24h ({pc24:+.1f}%)")

        if pc7 > 0 and -6 <= pc24 < 0 and pc1 > 0:
            score += 9; reasons.append("recuo dentro de tendência de alta e já reagindo na última hora")

        if 40 <= r <= 65:
            score += 7; reasons.append(f"RSI em zona boa ({r:.0f})")
        elif r > 75:
            score -= 12; reasons.append(f"RSI sobrecomprado ({r:.0f})")
        elif r < 30 and pc1 > 0.3:
            score += 6; reasons.append(f"RSI sobrevendido ({r:.0f}) com repique começando")
        elif r < 30:
            score -= 4; reasons.append(f"RSI sobrevendido ({r:.0f}) ainda caindo")

        if raw["macd_pct"] > 0.15:
            score += 7; reasons.append("MACD positivo (médias curtas acima das longas)")
        elif raw["macd_pct"] < -0.15:
            score -= 7; reasons.append("MACD negativo")

        if coin["volume_change_24h"] > 30 and pc24 > 0:
            score += 6; reasons.append("volume crescendo junto com o preço")
        elif coin["volume_change_24h"] > 50 and pc24 < 0:
            score -= 6; reasons.append("volume alto na queda (pressão vendedora)")

        if raw["liquidity"] is not None and raw["liquidity"] < 0.01:
            score -= 8; reasons.append("pouca liquidez")
        if pc1 < -2.5:
            score -= 8; reasons.append(f"caindo forte agora ({pc1:+.1f}% em 1h)")

        return max(0.0, min(100.0, score)), reasons

    # ---------- rede neural própria ----------
    def neural(self, f):
        z = sum(self.weights.get(k, 0.0) * v for k, v in f.items())
        z = max(-30, min(30, z))
        return 1 / (1 + math.exp(-z))

    def experience_weight(self):
        """Quanto a rede neural pesa na decisão (cresce com a experiência, até 60%)."""
        return min(0.6, self.trained / 400 * 0.6)

    def learn(self, f, label):
        """Um passo de aprendizado (gradiente de regressão logística)."""
        p = self.neural(f)
        if (p >= 0.5) == bool(label):
            self.correct += 1
        err = label - p
        for k, v in f.items():
            self.weights[k] = self.weights.get(k, 0.0) + self.lr * err * v - 0.0005 * self.weights.get(k, 0.0)
            self.activity[k] = min(1.0, self.activity.get(k, 0) + abs(err * v))
        self.trained += 1

    def save(self):
        self.db.set("brain_model", {"weights": self.weights, "trained": self.trained,
                                     "correct": self.correct})

    # ---------- pensamento completo ----------
    def think(self, coin):
        f, raw = self.perceive(coin)
        inst, reasons = self.instinct(coin, raw)
        prob = self.neural(f)
        w = self.experience_weight()
        score = (1 - w) * inst + w * prob * 100

        dv = raw["daily_vol"]
        target = max(3.0, min(40.0, dv * 1.6 * math.sqrt(3)))
        stop = max(2.0, min(25.0, dv * 1.0 * math.sqrt(3)))

        for k, v in f.items():  # "acende" neurônios no painel
            self.activity[k] = min(1.0, 0.85 * self.activity.get(k, 0) + 0.15 * abs(v))

        return {
            "symbol": coin["symbol"], "name": coin["name"], "id": coin["id"],
            "rank": coin.get("rank"), "price": coin["price"],
            "score": round(score, 1), "instinct": round(inst, 1),
            "neural_prob": round(prob * 100, 1), "neural_weight": round(w * 100),
            "reasons": reasons, "features": f, "raw": raw,
            "suggested_target_pct": round(target, 1), "suggested_stop_pct": round(stop, 1),
            "pc_1h": coin["pc_1h"], "pc_24h": coin["pc_24h"], "pc_7d": coin["pc_7d"],
        }

    def danger(self, coin, position=None):
        """Nota de perigo 0-100: chance de a moeda despencar."""
        f, raw = self.perceive(coin)
        d, reasons = 0.0, []
        pc1, pc24 = coin["pc_1h"], coin["pc_24h"]
        if pc1 < -1.5:
            d += min(30, abs(pc1) * 8); reasons.append(f"queda de {pc1:+.1f}% na última hora")
        if pc24 < -5:
            d += min(25, abs(pc24) * 2); reasons.append(f"queda de {pc24:+.1f}% em 24h")
        if raw["macd_pct"] < -0.2:
            d += 15; reasons.append("MACD virou para baixo")
        if raw["rsi"] < 38 and pc1 < 0:
            d += 10; reasons.append(f"RSI enfraquecendo ({raw['rsi']:.0f})")
        if coin["volume_change_24h"] > 50 and pc24 < 0:
            d += 15; reasons.append("volume disparando na queda (pânico/venda forte)")
        if position:
            peak = position.get("peak_price") or position["entry_price"]
            from_peak = (coin["price"] - peak) / peak * 100
            if from_peak < -5:
                d += min(20, abs(from_peak) * 2); reasons.append(f"{from_peak:.1f}% abaixo do topo desde a compra")
        return min(100.0, d), reasons

    def sample_for_study(self, coins, n=25):
        """Escolhe moedas aleatórias para o cérebro estudar e aprender depois."""
        picks = random.sample(coins, min(n, len(coins)))
        return [(c["id"], c["price"], self.perceive(c)[0]) for c in picks]

    def stats(self):
        return {
            "trained": self.trained,
            "accuracy": round(self.correct / self.trained * 100, 1) if self.trained else None,
            "neural_weight": round(self.experience_weight() * 100),
            "weights": {k: round(v, 3) for k, v in self.weights.items()},
            "activity": {k: round(v, 3) for k, v in self.activity.items()},
        }
