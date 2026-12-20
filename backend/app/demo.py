"""Base temporal y controles del modo de demostración público."""
import os
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from time import monotonic, sleep

from flask import abort, g, request, session
from werkzeug.security import generate_password_hash

from .db import get_db, init_db, set_setting

RESET_SECONDS = 6 * 60 * 60
BLOCKED_COMMANDS = {"set-password", "muse-token", "backup"}
UPLOAD_DISABLED = "La carga de archivos está desactivada en la demo."


class DemoData:
    def __init__(self, app):
        self.data = None
        self.deadline = 0
        self.lock = Lock()
        self.current(app)

    def current(self, app):
        from seed_data import seed

        with self.lock:
            if self.data is None or monotonic() >= self.deadline:
                data = TemporaryDirectory(prefix="organizador-demo-")
                with app.app_context():
                    g.demo_data = data
                    init_db()
                    seed(include_project=True)
                    with get_db():
                        set_setting("demo_user", app.config["DEMO_USERNAME"])
                        set_setting("password_hash", generate_password_hash(app.config["DEMO_PASSWORD"]))
                self.data = data
                self.deadline = monotonic() + RESET_SECONDS
                app.config.update(DATA_DIR=data.name, DATABASE=str(Path(data.name) / "organizador.db"))
            return self.data

    def start(self, app):
        def reset_periodically():
            while True:
                sleep(max(0, self.deadline - monotonic()))
                try:
                    self.current(app)
                except Exception:
                    app.logger.exception("No se pudo reiniciar la base de demostración.")
                    sleep(60)

        Thread(target=reset_periodically, name="organizador-demo-reset", daemon=True).start()


def init_demo(app):
    app.config["DEMO_USERNAME"] = os.environ.get("DEMO_USERNAME") or "demo"
    app.config["DEMO_PASSWORD"] = os.environ.get("DEMO_PASSWORD") or "demo1234"
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = secrets.token_hex(32)
    data = app.extensions["demo"] = DemoData(app)

    @app.before_request
    def demo_request():
        # La API queda abierta para el botón "Probar demo" de la app; los tokens mueren con cada reinicio de la base.
        if request.endpoint in {"docs.upload", "ai.statement", "api.assistant_statement", "api.project_receipt_upload"}:
            abort(403, UPLOAD_DISABLED)
        if request.path == "/cuenta" and request.method in {"POST", "DELETE"}:
            abort(403, "Cambiar la contraseña o borrar la cuenta está desactivado en la demo.")

        # Cada petición conserva su base hasta terminar, incluso si se publica una nueva mientras tanto.
        g.demo_data = data.current(app)
        generation = Path(g.demo_data.name).name
        if session.get("demo_generation") != generation:
            session.clear()
            session["demo_generation"] = generation
