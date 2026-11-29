"""Configurações salvas pelo painel (ficam no banco da VPS, nunca no GitHub).

Ordem de prioridade: o que foi salvo no painel > variável de ambiente > padrão.
"""
import hashlib
import hmac
import os
import secrets

_db = None


def init(db):
    global _db
    _db = db


def _all():
    return (_db.get("settings") or {}) if _db else {}


def get(key, default=""):
    value = _all().get(key)
    if value not in (None, ""):
        return value
    return os.getenv(key, default)


def update(**values):
    data = _all()
    for k, v in values.items():
        if v is None:
            continue
        data[k] = v
    _db.set("settings", data)


# ---------------------------------------------------------------- senha do administrador
def has_admin():
    return bool(_db and _db.get("admin_password"))


def set_admin_password(password: str):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200_000).hex()
    _db.set("admin_password", {"salt": salt, "hash": digest})


def check_admin_password(password: str) -> bool:
    stored = _db.get("admin_password") if _db else None
    if not stored:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(stored["salt"]), 200_000).hex()
    return hmac.compare_digest(digest, stored["hash"])


def mask(secret: str) -> str:
    if not secret:
        return ""
    return "••••••" + secret[-4:]
