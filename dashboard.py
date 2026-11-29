"""Painel web (só biblioteca padrão).

- `make_wsgi(get_engine)` cria um app WSGI (usado por gunicorn / hospedagens).
- `serve(app)` roda o painel localmente com o servidor embutido do Python.
"""
import base64
import hmac
import json
import logging
from wsgiref.simple_server import WSGIRequestHandler, make_server
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIServer

import config

log = logging.getLogger("dashboard")

STARTUP_ERROR = {}  # preenchido por main.py se o motor não ligar (ex.: faltam chaves)


LOCKED_PAGE = """<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Crypto Brain</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#05060d;color:#e8ecff;
font-family:system-ui,sans-serif;text-align:center}div{max-width:460px;padding:24px}h1{font-size:44px;margin:0}
p{color:#9aa3cf;line-height:1.6}code{color:#38f2ff}</style></head><body><div><h1>&#129504;</h1>
<h2>Painel do Crypto Brain bloqueado</h2><p>Para abrir o painel, crie uma senha: na Hostinger, em
<b>Gerenciador Docker &rarr; crypto-brain &rarr; Editar</b>, adicione a linha<br>
<code>DASHBOARD_PASSWORD=sua_senha</code><br>e salve.</p></div></body></html>"""


def _authorized(environ):
    pwd = config.DASHBOARD_PASSWORD
    header = environ.get("HTTP_AUTHORIZATION", "")
    if not header.startswith("Basic "):
        return False
    try:
        _, _, given = base64.b64decode(header[6:]).decode("utf-8").partition(":")
    except Exception:  # noqa: BLE001
        return False
    return hmac.compare_digest(given.encode(), pwd.encode())


def make_wsgi(get_engine):
    index = (config.WEB_DIR / "index.html").read_bytes()

    def app(environ, start_response):
        path = environ.get("PATH_INFO", "/")
        engine = get_engine()
        if path.startswith("/health"):
            start_response("200 OK", [("Content-Type", "text/plain")])
            return [b"ok"]
        if config.DASHBOARD_REQUIRE_PASSWORD:
            if not config.DASHBOARD_PASSWORD:
                body = LOCKED_PAGE.encode()
                start_response("403 Forbidden", [("Content-Type", "text/html; charset=utf-8"),
                                                 ("Content-Length", str(len(body)))])
                return [body]
            if not _authorized(environ):
                body = "Digite a senha do painel (qualquer usuário).".encode()
                start_response("401 Unauthorized", [
                    ("WWW-Authenticate", 'Basic realm="Crypto Brain", charset="UTF-8"'),
                    ("Content-Type", "text/plain; charset=utf-8"), ("Content-Length", str(len(body)))])
                return [body]
        if path.startswith("/api/state"):
            if engine is None:
                msg = {"waiting": True, "error": STARTUP_ERROR.get("msg", "motor nao iniciado")}
                body, status = json.dumps(msg).encode(), "503 Service Unavailable"
            else:
                body, status = json.dumps(engine.snapshot(), default=str).encode(), "200 OK"
            ctype = "application/json"
        elif path in ("/", "/index.html"):
            body, status, ctype = index, "200 OK", "text/html; charset=utf-8"
        else:
            body, status, ctype = b"not found", "404 Not Found", "text/plain"
        start_response(status, [("Content-Type", ctype), ("Cache-Control", "no-store"),
                                ("Content-Length", str(len(body)))])
        return [body]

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
