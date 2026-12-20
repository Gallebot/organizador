"""Administración: python manage.py {init-db|seed|set-password|muse-token [revoke]|run|backup}"""
import getpass
import hashlib
import os
import secrets
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from werkzeug.security import generate_password_hash

from app import create_app
from app.db import audit, get_db, init_db, set_setting


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    if os.environ.get("DEMO_MODE") == "1":
        from app.demo import BLOCKED_COMMANDS
        if cmd in BLOCKED_COMMANDS:
            raise SystemExit(f"El comando {cmd} está desactivado en la demo.")
    app = create_app()
    if cmd == "init-db":
        with app.app_context():
            init_db()
        print("Base de datos lista:", app.config["DATABASE"])
    elif cmd == "seed":
        from seed_data import seed
        if not app.config["DEMO_MODE"]:
            with app.app_context():
                init_db()
                seed()
        print("Datos ficticios de demostración cargados.")
    elif cmd == "set-password":
        pw = os.environ.get("ORGANIZADOR_NEW_PASSWORD") or getpass.getpass("Nueva contraseña (mín. 10 caracteres): ")
        if len(pw) < 10:
            raise SystemExit("La contraseña debe tener al menos 10 caracteres.")
        if not os.environ.get("ORGANIZADOR_NEW_PASSWORD") and pw != getpass.getpass("Repetir: "):
            raise SystemExit("No coinciden.")
        with app.app_context():
            init_db()
            with get_db():
                set_setting("password_hash", generate_password_hash(pw))
                audit("restablecer_contraseña", "cuenta", None)
        print("Contraseña actualizada.")
    elif cmd == "muse-token":
        revoke = argv[2:] == ["revoke"]
        token = secrets.token_urlsafe(32)
        with app.app_context():
            init_db()
            with get_db():  # solo se guarda el hash; generar otro invalida el anterior
                set_setting("muse_token_hash", "" if revoke else hashlib.sha256(token.encode()).hexdigest())
                audit("revocar_token_muse" if revoke else "crear_token_muse", "cuenta", None)
        print("Token de Muse revocado." if revoke else
              f"Token de Muse (guárdalo en un lugar seguro; no se vuelve a mostrar):\n{token}")
    elif cmd == "run":
        from waitress import serve
        if app.config["DEMO_MODE"]:
            app.extensions["demo"].start(app)
        else:
            with app.app_context():
                init_db()
        host, port = os.environ.get("ORGANIZADOR_HOST", "127.0.0.1"), int(os.environ.get("ORGANIZADOR_PORT", "8080"))
        print(f"Escuchando en http://{host}:{port}")
        proxy = {"trusted_proxy": "127.0.0.1", "trusted_proxy_headers": {"x-forwarded-for", "x-forwarded-proto"},
                 "clear_untrusted_proxy_headers": True} if os.environ.get("ORGANIZADOR_BEHIND_PROXY") == "1" else {}
        serve(app, host=host, port=port, threads=4, **proxy)
    elif cmd == "backup":
        dest = Path(argv[2] if len(argv) > 2 else Path(app.config["DATA_DIR"]) / "backups")
        dest.mkdir(parents=True, exist_ok=True)
        out = dest / f"organizador-{datetime.now():%Y%m%d-%H%M%S}.db"
        src = sqlite3.connect(app.config["DATABASE"])
        dst = sqlite3.connect(out)
        with dst:
            src.backup(dst)  # copia consistente aunque la app esté en uso
        src.close(); dst.close()
        print("Respaldo:", out)
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
