import time
from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .forms import safe_next
from .db import audit, get_db, get_setting, set_setting

bp = Blueprint("auth", __name__)

_fails = {}  # ip -> [timestamps]; bloqueo simple contra fuerza bruta
MAX_FAILS, WINDOW = 5, 300


def _blocked(ip):
    now = time.time()
    recent = [t for t in _fails.get(ip, []) if now - t < WINDOW]
    _fails[ip] = recent
    return len(recent) >= MAX_FAILS


@bp.before_app_request
def require_login():
    ep = request.endpoint or ""
    if request.path.startswith("/api/"):
        return None
    if ep in ("auth.login", "static") or session.get("user"):
        return None
    return redirect(url_for("auth.login", next=request.script_root + request.path))


@bp.route("/login", methods=["GET", "POST"])
def login():
    password_hash = get_setting("password_hash")
    configured = password_hash is not None
    demo = current_app.config["DEMO_MODE"]
    user = get_setting("demo_user") if demo else "owner"
    if request.method == "POST":
        ip = request.remote_addr or "?"
        if not demo and _blocked(ip):
            flash("Demasiados intentos fallidos. Espere unos minutos.", "error")
        elif (configured and (not demo or request.form.get("username") == user)
              and check_password_hash(password_hash, request.form.get("password", ""))):
            generation = session.get("demo_generation")
            session.clear()
            if demo:
                session["demo_generation"] = generation
            session["user"] = user
            session.permanent = True
            nxt = request.args.get("next", "")
            return redirect(safe_next(nxt) or url_for("dashboard.index"))
        else:
            if not demo:
                _fails.setdefault(ip, []).append(time.time())
            flash("Usuario o contraseña incorrectos." if demo else "Contraseña incorrecta.", "error")
    return render_template("login.html", configured=configured)


@bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("auth.login"))


@bp.route("/cuenta", methods=["GET", "POST"])
def account():
    if request.method == "POST":
        current, new, again = (request.form.get(k, "") for k in ("current", "new", "again"))
        if not check_password_hash(get_setting("password_hash", ""), current):
            flash("La contraseña actual no coincide.", "error")
        elif len(new) < 10:
            flash("La nueva contraseña debe tener al menos 10 caracteres.", "error")
        elif new != again:
            flash("La confirmación no coincide.", "error")
        else:
            with get_db():
                set_setting("password_hash", generate_password_hash(new))
                audit("cambiar_contraseña", "cuenta", None)
            flash("Contraseña actualizada.", "ok")
            return redirect(url_for("auth.account"))
    return render_template("account.html")
