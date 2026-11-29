"""Crypto Brain 🧠 — IA própria que analisa as 200 moedas mais negociadas da Binance e avisa no Telegram.

Uso local:
    python main.py           # modo real (precisa do .env com as chaves)
    python main.py --demo    # mercado simulado, sem chaves, para testar o painel

Hospedagem (Railway, Render, VPS…):
    gunicorn main:app --workers 1 --threads 4 --bind 0.0.0.0:$PORT
    (use SEMPRE 1 worker: cada worker abriria um cérebro e um bot do Telegram.)

Este arquivo exporta `app` (WSGI). Ao ser importado, ele já liga o motor e o bot.
"""
import argparse
import logging
import os
import sys
import threading

import config
import dashboard

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)-9s %(message)s",
                    datefmt="%H:%M:%S")
log = logging.getLogger("main")

# hospedagens informam a porta pela variável PORT
if os.getenv("PORT"):
    config.DASHBOARD_PORT = int(os.environ["PORT"])
    config.DASHBOARD_HOST = "0.0.0.0"

_engine = None
_lock = threading.Lock()


def start(demo: bool = False):
    """Liga o cérebro, o motor de varredura e o bot (uma única vez)."""
    global _engine
    with _lock:
        if _engine is not None:
            return _engine

        demo = demo or os.getenv("DEMO", "").lower() in ("1", "true", "sim")
        if demo:
            from demo import FakeMarket
            market = FakeMarket()
            config.SCAN_INTERVAL_SEC = 5
            config.LEARN_HORIZON_HOURS = 0.03
            config.SIGNAL_COOLDOWN_HOURS = 0.1
            config.MIN_VOLUME_USD = 0
            config.DB_PATH = config.BASE_DIR / "data" / "demo.db"
        else:
            from binance import Binance
            market = Binance()

        import settings
        from engine import Engine
        from storage import Storage
        from telegram_bot import TelegramBot

        db = Storage(config.DB_PATH)
        settings.init(db)
        try:
            config.BUY_SCORE_THRESHOLD = float(settings.get("BUY_SCORE_THRESHOLD", config.BUY_SCORE_THRESHOLD))
        except ValueError:
            pass
        engine = Engine(market, db)
        bot = TelegramBot(engine)
        engine.bot = bot

        threading.Thread(target=engine.run_forever, daemon=True, name="engine").start()
        threading.Thread(target=bot.run_forever, daemon=True, name="telegram").start()
        if bot.enabled and bot.chat_id:
            bot.send("🧠 <b>Crypto Brain ligado!</b> Analisando as top 200… Mande /ajuda para ver os comandos.")
        _engine = engine
        return engine


def _get_engine():
    return _engine


# ---- `app` exportado (WSGI) ----
app = dashboard.make_wsgi(_get_engine)
application = app

# Quando importado por um servidor (gunicorn etc.), liga tudo automaticamente.
if __name__ != "__main__":
    try:
        start()
    except Exception as e:  # noqa: BLE001
        log.error("Não consegui iniciar o motor: %s", e)
        dashboard.STARTUP_ERROR["msg"] = str(e)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="usa mercado simulado")
    args = ap.parse_args()
    try:
        start(demo=args.demo)
    except Exception as e:  # noqa: BLE001
        log.error("Não consegui iniciar o motor: %s", e)
        dashboard.STARTUP_ERROR["msg"] = str(e)
        log.info("O painel vai abrir mesmo assim, mostrando 'aguardando chaves'.")
    dashboard.serve(app)  # bloqueia; Ctrl+C para sair


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nAté logo 👋")
