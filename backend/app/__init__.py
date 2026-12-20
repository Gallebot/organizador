import os
import secrets
from pathlib import Path

from flask import Flask, abort, render_template, request, session

from . import db as dbm
from .dates import DEFAULT_TZ, today
from .money import fmt, plain

ROOT = Path(__file__).resolve().parent.parent


def create_app(config=None):
    app = Flask(__name__)
    data_dir = Path(os.environ.get("ORGANIZADOR_DATA_DIR", ROOT / "data"))
    app.config.update(
        DEMO_MODE=os.environ.get("DEMO_MODE") == "1",
        DATABASE=str(data_dir / "organizador.db"),
        DATA_DIR=str(data_dir),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("ORGANIZADOR_COOKIE_SECURE") == "1",
        PERMANENT_SESSION_LIFETIME=8 * 3600,
        MAX_CONTENT_LENGTH=int(float(os.environ.get("ORGANIZADOR_MAX_PDF_MB", "15")) * 1024 * 1024) + 1024 * 1024,
    )
    prefix = os.environ.get("ORGANIZADOR_URL_PREFIX", "").rstrip("/")  # p. ej. /tarjetas cuando nginx lo publica en un subpath
    if prefix:
        # nginx entrega la ruta ya sin el prefijo; aquí sólo se le indica a Flask para generar enlaces correctos.
        inner = app.wsgi_app
        app.wsgi_app = lambda environ, start: inner({**environ, "SCRIPT_NAME": prefix}, start)
        app.config["SESSION_COOKIE_PATH"] = prefix
    app.config["SESSION_COOKIE_NAME"] = "organizador_session"  # no chocar con cookies de otros servicios del mismo host
    if config:
        app.config.update(config)

    app.teardown_appcontext(dbm.close_db)
    if app.config["DEMO_MODE"]:
        from .demo import init_demo
        init_demo(app)
    else:
        data_dir.mkdir(parents=True, exist_ok=True)

    # En el servidor privado la clave de sesión vive en el directorio de datos.
    if not app.config.get("SECRET_KEY"):
        key_file = data_dir / "secret_key"
        if not key_file.exists():
            key_file.write_text(secrets.token_hex(32))
            try:
                key_file.chmod(0o600)
            except OSError:
                pass
        app.config["SECRET_KEY"] = key_file.read_text().strip()

    @app.before_request
    def csrf_protect():
        if request.path.startswith("/api/"):
            return None  # La API usa un token Bearer, nunca cookies del navegador.
        if request.method == "POST":
            token = session.get("csrf")
            if not token or not secrets.compare_digest(token, request.form.get("csrf", "")):
                abort(400, "Token de formulario inválido; recargue la página.")

    @app.after_request
    def security_headers(resp):
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
            "frame-ancestors 'none'"
        )
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.context_processor
    def inject():
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)
        return {"csrf_token": session["csrf"], "fmt": fmt, "plain": plain, "today": today(DEFAULT_TZ)}

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(413)
    @app.errorhandler(405)
    @app.errorhandler(415)
    @app.errorhandler(428)
    def http_error(err):
        if request.path.startswith("/api/"):
            return {"error": {"code": "http_error", "message": err.description}}, err.code
        return render_template("error.html", err=err), err.code

    from . import api, auth, views_ai, views_cards, views_dashboard, views_docs, views_money, views_projects, views_recon

    for mod in (auth, views_dashboard, views_cards, views_money, views_projects, views_recon, views_docs, views_ai, api):
        app.register_blueprint(mod.bp)
    return app
