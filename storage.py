"""Memória do cérebro: banco SQLite com histórico de preços, sinais, posições e o modelo."""
import json
import sqlite3
import threading
import time

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    coin_id INTEGER, symbol TEXT, ts REAL, price REAL, volume REAL
);
CREATE INDEX IF NOT EXISTS idx_snap ON snapshots(coin_id, ts);

CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    coin_id INTEGER, symbol TEXT, ts REAL, price REAL, score REAL,
    features TEXT, evaluated INTEGER DEFAULT 0, outcome INTEGER, max_gain REAL
);

CREATE TABLE IF NOT EXISTS positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    coin_id INTEGER, symbol TEXT, entry_price REAL, amount_usd REAL,
    target_pct REAL, stop_pct REAL, opened_ts REAL,
    status TEXT DEFAULT 'open', closed_ts REAL, exit_price REAL,
    peak_price REAL, features TEXT,
    alerted_target INTEGER DEFAULT 0, alerted_near INTEGER DEFAULT 0,
    alerted_stop INTEGER DEFAULT 0, last_crash_alert REAL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    coin_id INTEGER, ts REAL, price REAL, features TEXT, evaluated INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""


class Storage:
    def __init__(self, path=config.DB_PATH):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.conn.executescript(SCHEMA)
            self.conn.commit()

    # ---------- utilidades ----------
    def _exec(self, sql, args=()):
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur

    def _all(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def _one(self, sql, args=()):
        rows = self._all(sql, args)
        return rows[0] if rows else None

    # ---------- chave/valor (modelo, chat id...) ----------
    def get(self, key, default=None):
        row = self._one("SELECT v FROM kv WHERE k=?", (key,))
        return json.loads(row["v"]) if row else default

    def set(self, key, value):
        self._exec("INSERT OR REPLACE INTO kv(k, v) VALUES(?, ?)", (key, json.dumps(value)))

    # ---------- histórico de preços ----------
    def save_snapshots(self, coins, ts=None):
        ts = ts or time.time()
        with self.lock:
            self.conn.executemany(
                "INSERT INTO snapshots VALUES(?,?,?,?,?)",
                [(c["id"], c["symbol"], ts, c["price"], c["volume_24h"]) for c in coins],
            )
            # guarda só os últimos 14 dias
            self.conn.execute("DELETE FROM snapshots WHERE ts < ?", (ts - 14 * 86400,))
            self.conn.commit()

    def price_history(self, coin_id, since_hours=72):
        rows = self._all(
            "SELECT ts, price FROM snapshots WHERE coin_id=? AND ts>=? ORDER BY ts",
            (coin_id, time.time() - since_hours * 3600),
        )
        return [r["price"] for r in rows], [r["ts"] for r in rows]

    def price_at(self, coin_id, ts):
        row = self._one(
            "SELECT price FROM snapshots WHERE coin_id=? AND ts<=? ORDER BY ts DESC LIMIT 1",
            (coin_id, ts),
        )
        return row["price"] if row else None

    def max_price_between(self, coin_id, t0, t1):
        row = self._one(
            "SELECT MAX(price) AS m FROM snapshots WHERE coin_id=? AND ts BETWEEN ? AND ?",
            (coin_id, t0, t1),
        )
        return row["m"] if row else None

    # ---------- sinais de compra ----------
    def add_signal(self, coin, score, features):
        self._exec(
            "INSERT INTO signals(coin_id, symbol, ts, price, score, features) VALUES(?,?,?,?,?,?)",
            (coin["id"], coin["symbol"], time.time(), coin["price"], score, json.dumps(features)),
        )

    def last_signal_ts(self, coin_id):
        row = self._one("SELECT MAX(ts) AS t FROM signals WHERE coin_id=?", (coin_id,))
        return row["t"] if row and row["t"] else 0

    def pending_signals(self, older_than_ts):
        return self._all("SELECT * FROM signals WHERE evaluated=0 AND ts<=?", (older_than_ts,))

    def mark_signal(self, sig_id, outcome, max_gain):
        self._exec("UPDATE signals SET evaluated=1, outcome=?, max_gain=? WHERE id=?",
                   (outcome, max_gain, sig_id))

    def recent_signals(self, limit=20):
        return self._all("SELECT * FROM signals ORDER BY ts DESC LIMIT ?", (limit,))

    def signal_stats(self):
        row = self._one(
            "SELECT COUNT(*) AS n, SUM(outcome) AS wins, AVG(max_gain) AS avg_gain "
            "FROM signals WHERE evaluated=1"
        )
        total = self._one("SELECT COUNT(*) AS n FROM signals")["n"]
        n = row["n"] or 0
        return {
            "total": total,
            "evaluated": n,
            "wins": int(row["wins"] or 0),
            "hit_rate": (row["wins"] or 0) / n * 100 if n else None,
            "avg_max_gain": row["avg_gain"],
        }

    # ---------- amostras de estudo (o cérebro aprende sozinho com elas) ----------
    def add_samples(self, rows):
        ts = time.time()
        with self.lock:
            self.conn.executemany(
                "INSERT INTO samples(coin_id, ts, price, features) VALUES(?,?,?,?)",
                [(cid, ts, price, json.dumps(f)) for cid, price, f in rows],
            )
            self.conn.commit()

    def pending_samples(self, older_than_ts, limit=500):
        return self._all(
            "SELECT * FROM samples WHERE evaluated=0 AND ts<=? LIMIT ?", (older_than_ts, limit)
        )

    def mark_sample(self, sample_id):
        self._exec("UPDATE samples SET evaluated=1 WHERE id=?", (sample_id,))

    def prune_samples(self):
        self._exec("DELETE FROM samples WHERE evaluated=1 AND ts < ?", (time.time() - 3 * 86400,))

    # ---------- posições (suas compras) ----------
    def open_position(self, coin, entry_price, target_pct, stop_pct, amount_usd, features):
        cur = self._exec(
            "INSERT INTO positions(coin_id, symbol, entry_price, amount_usd, target_pct, stop_pct,"
            " opened_ts, peak_price, features) VALUES(?,?,?,?,?,?,?,?,?)",
            (coin["id"], coin["symbol"], entry_price, amount_usd, target_pct, stop_pct,
             time.time(), entry_price, json.dumps(features)),
        )
        return cur.lastrowid

    def open_positions(self):
        return self._all("SELECT * FROM positions WHERE status='open' ORDER BY opened_ts")

    def find_open_position(self, symbol):
        return self._one(
            "SELECT * FROM positions WHERE status='open' AND symbol=? ORDER BY opened_ts DESC LIMIT 1",
            (symbol.upper(),),
        )

    def update_position(self, pos_id, **fields):
        cols = ", ".join(f"{k}=?" for k in fields)
        self._exec(f"UPDATE positions SET {cols} WHERE id=?", (*fields.values(), pos_id))

    def close_position(self, pos_id, exit_price):
        self.update_position(pos_id, status="closed", closed_ts=time.time(), exit_price=exit_price)

    def closed_positions(self, limit=20):
        return self._all(
            "SELECT * FROM positions WHERE status='closed' ORDER BY closed_ts DESC LIMIT ?", (limit,)
        )
