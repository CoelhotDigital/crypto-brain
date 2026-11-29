"""Configurações do app. Lê o arquivo .env (sem dependências extras)."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env(BASE_DIR / ".env")


def _f(name, default):
    return float(os.getenv(name, default))


def _i(name, default):
    return int(float(os.getenv(name, default)))


# --- Chaves ---
CMC_API_KEY = os.getenv("CMC_API_KEY", "")
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
# Só este chat pode dar comandos ao bot (segurança). Use /start para descobrir o seu.
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# --- Mercado ---
TOP_N = _i("TOP_N", 200)
CONVERT = os.getenv("CONVERT", "USD")
SCAN_INTERVAL_SEC = _i("SCAN_INTERVAL_SEC", 300)  # 5 min ≈ 8.640 créditos/mês no plano grátis

# --- Cérebro / sinais ---
BUY_SCORE_THRESHOLD = _f("BUY_SCORE_THRESHOLD", 72)     # 0-100
SIGNAL_COOLDOWN_HOURS = _f("SIGNAL_COOLDOWN_HOURS", 12)  # não repete sinal da mesma moeda
MAX_SIGNALS_PER_SCAN = _i("MAX_SIGNALS_PER_SCAN", 3)
MIN_VOLUME_USD = _f("MIN_VOLUME_USD", 5_000_000)         # ignora moedas com pouca liquidez
LEARN_HORIZON_HOURS = _f("LEARN_HORIZON_HOURS", 24)      # quanto tempo espera p/ avaliar um sinal
LEARN_WIN_PCT = _f("LEARN_WIN_PCT", 3.0)                 # subiu X% = sinal acertou

# --- Posições ---
DEFAULT_TARGET_PCT = _f("DEFAULT_TARGET_PCT", 10)
DEFAULT_STOP_PCT = _f("DEFAULT_STOP_PCT", 8)
CRASH_ALERT_COOLDOWN_MIN = _f("CRASH_ALERT_COOLDOWN_MIN", 60)

# --- Painel ---
DASHBOARD_HOST = os.getenv("DASHBOARD_HOST", "127.0.0.1")
DASHBOARD_PORT = _i("DASHBOARD_PORT", 8080)
DASHBOARD_PASSWORD = os.getenv("DASHBOARD_PASSWORD", "")
# Exige senha quando o painel fica aberto para a internet (ligado automaticamente em 0.0.0.0)
DASHBOARD_REQUIRE_PASSWORD = os.getenv(
    "DASHBOARD_REQUIRE_PASSWORD", "1" if DASHBOARD_HOST == "0.0.0.0" else "0") == "1"

DB_PATH = BASE_DIR / "data" / "brain.db"
WEB_DIR = BASE_DIR / "web"

# Moedas que não fazem sentido operar (stablecoins, wrapped etc.)
EXCLUDED_TAGS = {"stablecoin", "wrapped-tokens", "asset-backed-stablecoin", "fiat-stablecoin"}
EXCLUDED_SYMBOLS = {"USDT", "USDC", "DAI", "FDUSD", "TUSD", "USDE", "PYUSD", "USDD", "WBTC",
                    "WETH", "STETH", "WSTETH", "WEETH", "BUSD", "USD1", "RLUSD", "USDS"}
