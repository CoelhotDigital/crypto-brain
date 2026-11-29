"""Painel web (só biblioteca padrão).

- `make_wsgi(get_engine)` cria um app WSGI (usado por gunicorn / hospedagens).
- `serve(app)` roda o painel com o servidor embutido do Python.

O painel é público para VER. A tela ⚙️ Configurações (onde você cola o token do
Telegram) exige a senha de administrador, criada no primeiro acesso.
"""
import base64
import hmac
import json
import logging
import secrets
import threading
import time
from http.cookies import SimpleCookie
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

import config
import settings

log = logging.getLogger("dashboard")

STARTUP_ERROR = {}  # preenchido por main.py se o motor não ligar

SESSION_COOKIE = "cb_session"
SESSION_TTL = 12 * 3600
_sessions = {}           # token -> expira_em
_failed = []             # horários de senhas erradas (proteção contra tentativa e erro)
_lock = threading.Lock()

LOCKED_PAGE = """<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Crypto Brain</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#05060d;color:#e8ecff;
font-family:system-ui,sans-serif;text-align:center}div{max-width:460px;padding:24px}h1{font-size:44px;margin:0}
p{color:#9aa3cf;line-height:1.6}code{color:#38f2ff}</style></head><body><div><h1>&#129504;</h1>
<h2>Painel do Crypto Brain bloqueado</h2><p>Defina <code>DASHBOARD_PASSWORD</code> para abrir o painel.</p>
</div></body></html>"""


# ---------------------------------------------------------------- sessões
def _new_session():
    token = secrets.token_urlsafe(32)
    with _lock:
        now = time.time()
        for t, exp in list(_sessions.items()):
            if exp < now:
                _sessions.pop(t, None)
        _sessions[token] = now + SESSION_TTL
    return token


def _logged_in(environ):
    cookie = SimpleCookie(environ.get("HTTP_COOKIE", ""))
    morsel = cookie.get(SESSION_COOKIE)
    if not morsel:
        return False
    with _lock:
        exp = _sessions.get(morsel.value)
        return bool(exp and exp > time.time())


def _too_many_failures():
    now = time.time()
    with _lock:
        _failed[:] = [t for t in _failed if now - t < 600]
        return len(_failed) >= 8


def _register_failure():
    with _lock:
        _failed.append(time.time())


def _basic_auth_ok(environ):
    header = environ.get("HTTP_AUTHORIZATION", "")
    if not header.startswith("Basic "):
        return False
    try:
        _, _, given = base64.b64decode(header[6:]).decode("utf-8").partition(":")
    except Exception:  # noqa: BLE001
        return False
    return hmac.compare_digest(given.encode(), config.DASHBOARD_PASSWORD.encode())


def _read_json(environ):
    try:
        size = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        size = 0
    if size <= 0 or size > 20_000:
        return {}
    try:
        return json.loads(environ["wsgi.input"].read(size) or b"{}")
    except (ValueError, KeyError):
        return {}


# ---------------------------------------------------------------- app
def make_wsgi(get_engine):
    index = (config.WEB_DIR / "index.html").read_bytes()

    def respond(start_response, status, body, ctype="application/json", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, default=str).encode()
        elif isinstance(body, str):
            body = body.encode()
        headers = [("Content-Type", ctype), ("Cache-Control", "no-store"),
                   ("Content-Length", str(len(body))), ("X-Frame-Options", "DENY")]
        headers += extra or []
        start_response(status, headers)
        return [body]

    def settings_state(engine):
        bot = engine.bot if engine else None
        token = settings.get("TELEGRAM_TOKEN")
        return {
            "logged_in": True,
            "telegram_configured": bool(token),
            "token_hint": settings.mask(token),
            "bot_username": bot.username if bot else "",
            "owner_linked": bool(bot and bot.chat_id),
            "threshold": config.BUY_SCORE_THRESHOLD,
        }

    def session_cookie():
        token = _new_session()
        return ("Set-Cookie", f"{SESSION_COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_TTL}")

    def app(environ, start_response):
        path = environ.get("PATH_INFO", "/")
        method = environ.get("REQUEST_METHOD", "GET")
        engine = get_engine()

        if path.startswith("/health"):
            return respond(start_response, "200 OK", "ok", "text/plain")

        # senha opcional para ver o painel inteiro
        if config.DASHBOARD_REQUIRE_PASSWORD:
            if not config.DASHBOARD_PASSWORD:
                return respond(start_response, "403 Forbidden", LOCKED_PAGE, "text/html; charset=utf-8")
            if not _basic_auth_ok(environ):
                return respond(start_response, "401 Unauthorized", "Digite a senha do painel.",
                               "text/plain; charset=utf-8",
                               [("WWW-Authenticate", 'Basic realm="Crypto Brain", charset="UTF-8"')])

        # ---------- configurações ----------
        if path == "/api/settings" and method == "GET":
            if not settings.has_admin():
                return respond(start_response, "200 OK", {"needs_setup": True})
            if not _logged_in(environ):
                return respond(start_response, "200 OK", {"needs_login": True})
            return respond(start_response, "200 OK", settings_state(engine))

        if path == "/api/setup" and method == "POST":
            if settings.has_admin():
                return respond(start_response, "409 Conflict", {"error": "A senha já foi criada. Faça login."})
            pwd = str(_read_json(environ).get("password", ""))
            if len(pwd) < 6:
                return respond(start_response, "400 Bad Request", {"error": "Use pelo menos 6 caracteres."})
            settings.set_admin_password(pwd)
            log.info("Senha de administrador criada pelo painel")
            return respond(start_response, "200 OK", settings_state(engine), extra=[session_cookie()])

        if path == "/api/login" and method == "POST":
            if _too_many_failures():
                return respond(start_response, "429 Too Many Requests",
                               {"error": "Muitas tentativas. Espere 10 minutos."})
            pwd = str(_read_json(environ).get("password", ""))
            if not settings.check_admin_password(pwd):
                _register_failure()
                time.sleep(1)
                return respond(start_response, "401 Unauthorized", {"error": "Senha incorreta."})
            return respond(start_response, "200 OK", settings_state(engine), extra=[session_cookie()])

        if path == "/api/logout" and method == "POST":
            cookie = SimpleCookie(environ.get("HTTP_COOKIE", "")).get(SESSION_COOKIE)
            if cookie:
                with _lock:
                    _sessions.pop(cookie.value, None)
            return respond(start_response, "200 OK", {"ok": True},
                           extra=[("Set-Cookie", f"{SESSION_COOKIE}=; Path=/; Max-Age=0")])

        if path == "/api/settings" and method == "POST":
            if not _logged_in(environ):
                return respond(start_response, "401 Unauthorized", {"error": "Faça login de novo."})
            data = _read_json(environ)
            changes = {}
            token = str(data.get("telegram_token") or "").strip()
            if token:
                from telegram_bot import check_token
                try:
                    username = check_token(token)
                except Exception as e:  # noqa: BLE001
                    return respond(start_response, "400 Bad Request",
                                   {"error": f"O Telegram recusou esse token ({e}). Confira no @BotFather."})
                changes["TELEGRAM_TOKEN"] = token
                log.info("Token do Telegram atualizado pelo painel (@%s)", username)
            if data.get("threshold") not in (None, ""):
                try:
                    thr = max(40.0, min(95.0, float(data["threshold"])))
                except (TypeError, ValueError):
                    return respond(start_response, "400 Bad Request", {"error": "Limiar inválido."})
                changes["BUY_SCORE_THRESHOLD"] = thr
                config.BUY_SCORE_THRESHOLD = thr
            if changes:
                settings.update(**changes)
            if token and engine and engine.bot:
                engine.bot.set_token(token)
            return respond(start_response, "200 OK", {**settings_state(engine), "saved": True})

        if path == "/api/telegram/test" and method == "POST":
            if not _logged_in(environ):
                return respond(start_response, "401 Unauthorized", {"error": "Faça login de novo."})
            bot = engine.bot if engine else None
            if not bot or not bot.enabled:
                return respond(start_response, "400 Bad Request", {"error": "Cole o token do bot primeiro."})
            if not bot.chat_id:
                return respond(start_response, "400 Bad Request",
                               {"error": f"Abra o Telegram e mande /start para @{bot.username} primeiro."})
            bot.send("✅ <b>Teste do Crypto Brain</b>: o painel está falando com o seu bot!")
            return respond(start_response, "200 OK", {"ok": True})

        # ---------- painel ----------
        if path.startswith("/api/state"):
            if engine is None:
                return respond(start_response, "503 Service Unavailable",
                               {"waiting": True, "error": STARTUP_ERROR.get("msg", "motor não iniciado")})
            return respond(start_response, "200 OK", engine.snapshot())

        if path in ("/", "/index.html"):
            return respond(start_response, "200 OK", index, "text/html; charset=utf-8")

        return respond(start_response, "404 Not Found", "not found", "text/plain")

    return app


class _ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class _QuietHandler(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def serve(app):
    server = make_server(config.DASHBOARD_HOST, config.DASHBOARD_PORT, app,
                         server_class=_ThreadingWSGIServer, handler_class=_QuietHandler)
    log.info("🧠 Painel em http://%s:%s", config.DASHBOARD_HOST, config.DASHBOARD_PORT)
    server.serve_forever()
