"""Painel web (só biblioteca padrão).

- `make_wsgi(get_engine)` cria um app WSGI (usado por gunicorn / hospedagens).
- `serve(app)` roda o painel localmente com o servidor embutido do Python.
"""
import json
import logging
from wsgiref.simple_server import WSGIRequestHandler, make_server
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIServer

import config

log = logging.getLogger("dashboard")


def make_wsgi(get_engine):
    index = (config.WEB_DIR / "index.html").read_bytes()

    def app(environ, start_response):
        path = environ.get("PATH_INFO", "/")
        engine = get_engine()
        if path.startswith("/api/state"):
            if engine is None:
                body, status = b'{"error":"motor nao iniciado - veja os logs"}', "503 Service Unavailable"
            else:
                body, status = json.dumps(engine.snapshot(), default=str).encode(), "200 OK"
            ctype = "application/json"
        elif path.startswith("/health"):
            body, status, ctype = b"ok", "200 OK", "text/plain"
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
