"""API personal para iOS. Las reglas de saldos siguen en calc.py y dates.py."""
import datetime as dt
import hashlib
import hmac
import json
import re
import secrets
import time
from functools import wraps

from flask import Blueprint, Response, current_app, g, jsonify, request
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash

from . import assistant, calc, dates, projects, recurring, uploads
from .db import audit, get_db, get_setting, now_iso

bp = Blueprint("api", __name__, url_prefix="/api/v1")
SESSION_SECONDS = 30 * 24 * 3600
MAX_AMOUNT = 1_000_000_000_000


class APIProblem(Exception):
    def __init__(self, status, code, message, extra=None):
        self.status, self.code, self.message, self.extra = status, code, message, extra or {}


def problem(status, code, message, extra=None):
    raise APIProblem(status, code, message, extra)


@bp.errorhandler(APIProblem)
def api_problem(error):
    return jsonify(error={"code": error.code, "message": error.message, **error.extra}), error.status


def init_schema(db):
    """Migración aditiva; se invoca desde db.init_db, después del esquema original."""
    db.executescript("""
    CREATE TABLE IF NOT EXISTS api_sessions (
      token_hash TEXT PRIMARY KEY, device_name TEXT NOT NULL,
      password_version TEXT NOT NULL, created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS api_login_attempts (ip TEXT NOT NULL, ts INTEGER NOT NULL);
    CREATE INDEX IF NOT EXISTS ix_api_login_attempts ON api_login_attempts(ip, ts);
    CREATE TABLE IF NOT EXISTS api_requests (
      request_key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
      response_json TEXT NOT NULL, status_code INTEGER NOT NULL, created_at INTEGER NOT NULL
    );
    """)
    for table in ("cards", "movements"):
        columns = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
        if "revision" not in columns:
            db.execute(f"ALTER TABLE {table} ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
        # También registra ediciones de la web, sin depender de qué vista haga el UPDATE.
        db.executescript(f"""
        CREATE TRIGGER IF NOT EXISTS api_revision_{table}
        AFTER UPDATE ON {table} FOR EACH ROW WHEN NEW.revision = OLD.revision
        BEGIN
          UPDATE {table} SET revision=OLD.revision+1 WHERE id=NEW.id;
        END;
        """)
    db.commit()


def install_error_handlers(app):
    @app.errorhandler(HTTPException)
    def http_error(error):
        if request.path.startswith("/api/"):
            return jsonify(error={"code": "http_error", "message": error.description}), error.code
        return error


def _password_version(password_hash):
    return hashlib.sha256(password_hash.encode()).hexdigest()


UPLOAD_ENDPOINTS = ("api.project_receipt_upload", "api.assistant_statement")
# Muse (asistente externo) solo lee y registra por el asistente, que exige confirmar cada borrador.
MUSE_ENDPOINTS = {"api.dashboard", "api.cards", "api.card_detail", "api.movements", "api.movement_detail",
                  "api.msi_list", "api.recurring_list", "api.assistant_interpret", "api.assistant_confirm",
                  "api.assistant_discard"}


@bp.before_request
def authenticate():
    limit = 16 * 1024 * 1024 if request.endpoint in UPLOAD_ENDPOINTS else 65536
    if request.content_length and request.content_length > limit:
        problem(413, "too_large", "La petición excede el tamaño permitido.")
    if request.endpoint == "api.login":
        return
    value = request.headers.get("Authorization", "")
    if not value.startswith("Bearer ") or len(value) > 256:
        problem(401, "unauthorized", "Inicia sesión para continuar.")
    token_hash = hashlib.sha256(value[7:].encode()).hexdigest()
    db = get_db()
    g.api_client = "app"
    muse_hash = get_setting("muse_token_hash", "")
    if muse_hash and hmac.compare_digest(muse_hash, token_hash):
        if request.endpoint not in MUSE_ENDPOINTS:
            problem(403, "forbidden", "Muse no tiene permiso para esta operación.")
        g.api_client = "muse"
    session = db.execute("SELECT * FROM api_sessions WHERE token_hash=?", (token_hash,)).fetchone()
    password_hash = get_setting("password_hash", "")
    if g.api_client == "app" and (not session or session["expires_at"] <= time.time() or not password_hash
            or not hmac.compare_digest(session["password_version"], _password_version(password_hash))):
        problem(401, "unauthorized", "La sesión venció. Vuelve a iniciar sesión.")
    g.api_token_hash = token_hash
    if request.method == "GET":
        db.execute("BEGIN")  # Un snapshot coherente para todos los cálculos de esta respuesta.


def _body(allowed):
    if not request.is_json:
        problem(415, "json_required", "Envía los datos como application/json.")
    value = request.get_json(silent=True)
    if not isinstance(value, dict):
        problem(400, "invalid_json", "La petición debe ser un objeto JSON válido.")
    if set(value) - set(allowed):
        problem(422, "unknown_fields", "La petición contiene campos no admitidos.")
    return value


def _text(values, key, maximum, required=False):
    value = values.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str):
        problem(422, "invalid_field", f"El campo {key} debe ser texto.")
    value = value.strip()
    if len(value) > maximum or (required and not value):
        problem(422, "invalid_field", f"Revisa el campo {key}: es obligatorio o excede {maximum} caracteres.")
    return value or None


def _integer(values, key, minimum, maximum, optional=False):
    value = values.get(key)
    if value is None and optional:
        return None
    if type(value) is not int or not minimum <= value <= maximum:
        problem(422, "invalid_field", f"El campo {key} debe ser un entero entre {minimum} y {maximum}.")
    return value


def _choice(values, key, options):
    value = values.get(key)
    if not isinstance(value, str) or value not in options:
        problem(422, "invalid_field", f"El campo {key} no tiene un valor válido.")
    return value


def _date(values, key, optional=False):
    value = values.get(key)
    if value is None and optional:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        problem(422, "invalid_date", f"El campo {key} debe usar AAAA-MM-DD.")
    try:
        dt.date.fromisoformat(value)
    except ValueError:
        problem(422, "invalid_date", f"La fecha {key} no existe.")
    return value


def _row(table, record_id):
    row = get_db().execute(f"SELECT * FROM {table} WHERE id=?", (record_id,)).fetchone()
    if row is None:
        problem(404, "not_found", "El registro ya no existe.")
    return row


def _check_revision(row):
    value = request.headers.get("If-Match", "")
    if not value:
        problem(428, "revision_required", "Falta la versión del registro (If-Match).")
    match = re.fullmatch(r'"([1-9][0-9]{0,15})"', value)
    if not match:
        problem(422, "invalid_revision", "La versión del registro no es válida.")
    if int(match.group(1)) != row["revision"]:
        problem(409, "stale_record", "El registro cambió desde que lo abriste. Recarga su versión actual.")


def mutation(function):
    """La operación y el recibo se confirman juntos; un reintento devuelve el mismo resultado."""
    @wraps(function)
    def wrapped(*args, **kwargs):
        key = request.headers.get("Idempotency-Key", "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", key):
            problem(400, "idempotency_required", "Falta una clave válida para evitar operaciones duplicadas.")
        payload = request.get_json(silent=True)
        canonical = json.dumps([request.method, request.path, request.headers.get("If-Match"), payload], sort_keys=True)
        fingerprint = hashlib.sha256(canonical.encode()).hexdigest()
        db = get_db()
        try:
            db.execute("BEGIN IMMEDIATE")
            saved = db.execute("SELECT * FROM api_requests WHERE request_key=?", (key,)).fetchone()
            if saved:
                if not hmac.compare_digest(saved["fingerprint"], fingerprint):
                    problem(409, "idempotency_conflict", "Esta operación ya se usó con otros datos. Vuelve a abrir el formulario.")
                body, status = saved["response_json"], saved["status_code"]
            else:
                result, status = function(*args, **kwargs)
                body = current_app.json.dumps(result)
                db.execute("INSERT INTO api_requests VALUES (?,?,?,?,?)", (key, fingerprint, body, status, int(time.time())))
            db.commit()
        except Exception:
            db.rollback()
            raise
        return Response(body, status=status, mimetype="application/json")
    return wrapped


@bp.post("/session")
def login():
    values = _body(("password", "device_name"))
    password = values.get("password")
    if not isinstance(password, str) or not 1 <= len(password) <= 1024:
        problem(422, "invalid_password", "Introduce tu contraseña de Organizador.")
    device_name = _text(values, "device_name", 80) or "iPhone"
    db = get_db()
    ip, now = request.remote_addr or "unknown", int(time.time())
    with db:
        db.execute("DELETE FROM api_login_attempts WHERE ts < ?", (now - 300,))
        attempts = db.execute("SELECT COUNT(*) FROM api_login_attempts WHERE ip=?", (ip,)).fetchone()[0]
        if attempts >= 5:
            problem(429, "rate_limited", "Demasiados intentos. Espera cinco minutos e inténtalo de nuevo.")
        db.execute("INSERT INTO api_login_attempts VALUES (?,?)", (ip, now))
    password_hash = get_setting("password_hash", "")
    if not password_hash or not check_password_hash(password_hash, password):
        problem(401, "invalid_credentials", "Contraseña incorrecta.")
    token = secrets.token_urlsafe(32)
    with db:
        db.execute("DELETE FROM api_login_attempts WHERE ip=?", (ip,))
        db.execute("DELETE FROM api_sessions WHERE expires_at<=?", (now,))
        db.execute("INSERT INTO api_sessions VALUES (?,?,?,?,?)", (
            hashlib.sha256(token.encode()).hexdigest(), device_name, _password_version(password_hash), now, now + SESSION_SECONDS))
    expires = dt.datetime.fromtimestamp(now + SESSION_SECONDS, dt.timezone.utc).isoformat()
    return jsonify(token=token, expires_at=expires)


@bp.delete("/session")
def logout():
    with get_db():
        get_db().execute("DELETE FROM api_sessions WHERE token_hash=?", (g.api_token_hash,))
    return jsonify(ok=True)


def _card_json(card, summary=None):
    result = {key: card[key] for key in (
        "id", "alias", "issuer", "network", "last4", "credit_limit_c", "cut_rule", "cut_day",
        "due_rule", "due_value", "currency", "color", "notes", "benefits", "revision")}
    result["active"] = bool(card["active"])
    if summary is None:
        summary = next(row for row in calc.card_summaries(include_inactive=True) if row["card"]["id"] == card["id"])
    result["summary"] = {
        "regular_c": summary["regular"], "committed_c": summary["committed"], "available_c": summary["available"],
        "msi_pending_c": summary["msi_pending"], "scheduled_c": summary["scheduled"],
        "utilization_percent": float(summary["util"]) if summary["util"] is not None else None,
    }
    today = dates.today()
    cuts = dates.cuts_between(card, today, today + dt.timedelta(days=62))
    dues = dates.dues_between(card, today, today + dt.timedelta(days=120))
    result["next_cut"] = cuts[0].isoformat() if cuts else None
    result["next_due"] = dues[0].isoformat() if dues else None
    return result


@bp.get("/dashboard")
def dashboard():
    from .views_dashboard import build_events
    rows = calc.card_summaries()
    total = calc.totals(rows)
    today = dates.today()
    scheduled = get_db().execute("SELECT COALESCE(SUM(amount_c),0) FROM movements WHERE kind='pago' AND status='programado'").fetchone()[0]
    events = build_events(today, today + dt.timedelta(days=30))
    return jsonify(
        cards=[_card_json(row["card"], row) for row in rows],
        totals={"credit_limit_c": total["limit"], "committed_c": total["committed"],
                "available_c": total["available"], "msi_pending_c": total["msi_pending"],
                "scheduled_payments_c": scheduled,
                "utilization_percent": float(total["util"]) if total["util"] is not None else None,
                "cards_without_limit": total["n_without_limit"], "committed_without_limit_c": total["committed_without_limit"]},
        upcoming=[{"date": event["date"].isoformat(), "type": event["type"], "title": event["title"], "amount_c": event["amount"]}
                  for event in events if event["type"] in ("pago", "limite")],
        as_of=today.isoformat(),
    )


@bp.get("/cards")
def cards():
    return jsonify([_card_json(row["card"], row) for row in calc.card_summaries(include_inactive=True)])


@bp.get("/cards/<int:cid>")
def card_detail(cid):
    return jsonify(_card_json(_row("cards", cid)))


CARD_FIELDS = ("alias", "issuer", "network", "last4", "credit_limit_c", "cut_rule", "cut_day", "due_rule", "due_value", "active", "color", "notes", "benefits")


def _card_values(old=None):
    incoming = _body(CARD_FIELDS)
    values = {"cut_rule": "day", "cut_day": 1, "due_rule": "day", "due_value": 1, "active": True, "color": "#0F766E"}
    if old:
        values.update({key: old[key] for key in CARD_FIELDS})
        values["active"] = bool(old["active"])
    values.update(incoming)
    result = {key: _text(values, key, length, required=key in ("alias", "issuer")) for key, length in (
        ("alias", 60), ("issuer", 60), ("network", 30), ("last4", 4), ("notes", 500), ("benefits", 400))}
    if result["last4"] and not re.fullmatch(r"[0-9]{4}", result["last4"]):
        problem(422, "invalid_last4", "Escribe únicamente los últimos cuatro dígitos de la tarjeta.")
    result["credit_limit_c"] = _integer(values, "credit_limit_c", 1, MAX_AMOUNT, optional=True)
    result["cut_rule"] = _choice(values, "cut_rule", ("day", "last"))
    result["cut_day"] = _integer(values, "cut_day", 1, 31)
    result["due_rule"] = _choice(values, "due_rule", ("day", "offset"))
    result["due_value"] = _integer(values, "due_value", 1, 31 if result["due_rule"] == "day" else 90)
    if type(values["active"]) is not bool:
        problem(422, "invalid_active", "El estado de la tarjeta debe ser verdadero o falso.")
    result["active"] = int(values["active"])
    result["color"] = _text(values, "color", 7, required=True)
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", result["color"]):
        problem(422, "invalid_color", "El color de la tarjeta no es válido.")
    return result


@bp.post("/cards")
@mutation
def create_card():
    values = _card_values()
    values.update(currency="MXN", created_at=now_iso())
    columns = list(values)
    cursor = get_db().execute(f"INSERT INTO cards ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})", tuple(values.values()))
    saved = _row("cards", cursor.lastrowid)
    audit("crear", "tarjeta", saved["id"], new={**dict(saved), "origen": "iphone"})
    return _card_json(saved), 201


@bp.patch("/cards/<int:cid>")
@mutation
def update_card(cid):
    old = _row("cards", cid)
    _check_revision(old)
    values = _card_values(old)
    get_db().execute(f"UPDATE cards SET {','.join(key+'=?' for key in values)} WHERE id=?", (*values.values(), cid))
    saved = _row("cards", cid)
    audit("editar", "tarjeta", cid, old=old, new={**dict(saved), "origen": "iphone"})
    return _card_json(saved), 200


def _movement_json(row):
    result = {key: row[key] for key in ("id", "card_id", "kind", "description", "amount_c", "date", "status", "category", "notes", "payment_type", "reference", "cycle_override", "revision")}
    result["card_alias"] = _row("cards", row["card_id"])["alias"]
    linked = projects.project_of_movement(row["id"])
    result["project_id"], result["project_name"] = (linked["id"], linked["name"]) if linked else (None, None)
    return result


@bp.get("/movements")
def movements():
    kind = request.args.get("kind", "gasto")
    if kind not in ("gasto", "pago"):
        problem(422, "invalid_kind", "Selecciona gastos o pagos.")
    cursor = request.args.get("cursor")
    params = [kind]
    sql = "SELECT * FROM movements WHERE kind=?"
    if cursor is not None:
        if not re.fullmatch(r"[1-9][0-9]{0,17}", cursor):
            problem(422, "invalid_cursor", "El cursor de la lista no es válido.")
        sql += " AND id < ?"; params.append(int(cursor))
    rows = get_db().execute(sql + " ORDER BY id DESC LIMIT 101", params).fetchall()
    page = rows[:100]
    return jsonify(items=[_movement_json(row) for row in page], has_more=len(rows) > 100,
                   next_cursor=page[-1]["id"] if len(rows) > 100 else None)


@bp.get("/movements/<int:mid>")
def movement_detail(mid):
    row = _row("movements", mid)
    if row["kind"] not in ("gasto", "pago"):
        problem(404, "not_found", "Este tipo de movimiento se administra desde la web.")
    return jsonify(_movement_json(row))


MOVEMENT_FIELDS = ("card_id", "kind", "description", "amount_c", "date", "status", "category", "notes", "payment_type", "reference", "cycle_override")


def _movement_values(old=None):
    incoming = _body(MOVEMENT_FIELDS)
    values = {key: old[key] for key in MOVEMENT_FIELDS} if old else {}
    values.update(incoming)
    kind = _choice(values, "kind", ("gasto", "pago"))
    if old and old["kind"] != kind:
        problem(422, "immutable_kind", "No puedes convertir un gasto en pago ni un pago en gasto.")
    result = {"kind": kind, "card_id": _integer(values, "card_id", 1, 2**63 - 1),
              "description": _text(values, "description", 120, required=True),
              "amount_c": _integer(values, "amount_c", 1, MAX_AMOUNT), "date": _date(values, "date"),
              "status": _choice(values, "status", ("programado", "realizado", "cancelado") if kind == "pago" else ("pendiente", "confirmado", "cancelado")),
              "notes": _text(values, "notes", 500), "cycle_override": _date(values, "cycle_override", optional=True)}
    _row("cards", result["card_id"])
    result["category"] = _text(values, "category", 60) if kind == "gasto" else None
    result["payment_type"] = _choice(values, "payment_type", ("no_intereses", "minimo", "parcial", "otro")) if kind == "pago" else None
    result["reference"] = _text(values, "reference", 80) if kind == "pago" else None
    return result


@bp.post("/movements")
@mutation
def create_movement():
    values = _movement_values()
    values.update(created_at=now_iso(), updated_at=now_iso())
    columns = list(values)
    cursor = get_db().execute(f"INSERT INTO movements ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})", tuple(values.values()))
    saved = _row("movements", cursor.lastrowid)
    audit("crear", saved["kind"], saved["id"], new={**dict(saved), "origen": "iphone"})
    return _movement_json(saved), 201


@bp.patch("/movements/<int:mid>")
@mutation
def update_movement(mid):
    old = _row("movements", mid)
    _check_revision(old)
    values = _movement_values(old)
    values["updated_at"] = now_iso()
    get_db().execute(f"UPDATE movements SET {','.join(key+'=?' for key in values)} WHERE id=?", (*values.values(), mid))
    saved = _row("movements", mid)
    audit("editar", saved["kind"], mid, old=old, new={**dict(saved), "origen": "iphone"})
    return _movement_json(saved), 200


@bp.post("/payments/<int:mid>/complete")
@mutation
def complete_payment(mid):
    _body(())
    old = _row("movements", mid)
    _check_revision(old)
    if old["kind"] != "pago" or old["status"] != "programado":
        problem(409, "invalid_state", "Solo un pago programado se puede marcar como realizado.")
    get_db().execute("UPDATE movements SET status='realizado', updated_at=? WHERE id=?", (now_iso(), mid))
    saved = _row("movements", mid)
    audit("marcar_realizado", "pago", mid, old=old, new={**dict(saved), "origen": "iphone"})
    return _movement_json(saved), 200


# ---- MSI e histórico; gastos recurrentes y presupuesto mensual ------------------------------

MSI_KEYS = ("id", "card_id", "alias", "color", "description", "total_c", "purchase_date", "n_installments", "installment_c",
            "first_charge_date", "applied", "state", "pending_c", "cycle_charge_c", "paid_c", "end_date", "notes")


@bp.get("/msi")
def msi_list():
    plans = [{k: p[k] for k in MSI_KEYS} for p in recurring.msi_plans()]
    active = [p for p in plans if p["state"] == "activo"]
    return jsonify(items=plans, cycle_charge_c=sum(p["cycle_charge_c"] for p in active),
                   pending_c=sum(p["pending_c"] for p in active))


@bp.post("/msi/<int:pid>/advance")
@mutation
def msi_advance(pid):
    _body(())
    _row("msi_plans", pid)
    if not recurring.msi_advance(pid):
        problem(409, "invalid_state", "El plan ya tiene todas sus cuotas aplicadas o está cancelado.")
    return next({k: p[k] for k in MSI_KEYS} for p in recurring.msi_plans() if p["id"] == pid), 200


def _recurring_json(item):
    out = {k: item[k] for k in ("id", "description", "amount_c", "day", "card_id", "category", "notes", "due")}
    out["card_alias"], out["active"] = item["alias"], bool(item["active"])
    m = item["this_month"]
    out["this_month"] = {"movement_id": m["id"], "amount_c": m["amount_c"], "date": m["date"],
                         "card_id": m["card_id"], "card_alias": m["alias"]} if m else None
    return out


@bp.get("/recurring")
def recurring_list():
    data = recurring.overview()
    return jsonify(month=data["month"], budget=data["budget"], items=[_recurring_json(i) for i in data["items"]])


def _recurring_item(rid):
    return next(_recurring_json(i) for i in recurring.overview()["items"] if i["id"] == rid)


RECURRING_FIELDS = ("description", "amount_c", "day", "card_id", "category", "active", "notes")


def _recurring_values(old=None):
    values = {k: old[k] for k in RECURRING_FIELDS} if old else {"active": True}
    values.update(_body(RECURRING_FIELDS))
    out = {"description": _text(values, "description", 120, required=True),
           "amount_c": _integer(values, "amount_c", 1, MAX_AMOUNT), "day": _integer(values, "day", 1, 31),
           "card_id": _integer(values, "card_id", 1, 2**63 - 1, optional=True),
           "category": _text(values, "category", 60), "notes": _text(values, "notes", 500)}
    if out["card_id"]:
        _row("cards", out["card_id"])
    if type(values["active"]) not in (bool, int):
        problem(422, "invalid_field", "active debe ser verdadero o falso.")
    out["active"] = int(bool(values["active"]))
    return out


@bp.post("/recurring")
@mutation
def recurring_create():
    v = _recurring_values()
    ts = now_iso()
    cols = [*v, "created_at", "updated_at"]
    cur = get_db().execute(f"INSERT INTO recurring_expenses ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                           (*v.values(), ts, ts))
    audit("crear", "recurrente", cur.lastrowid, new={**v, "origen": "iphone"})
    return _recurring_item(cur.lastrowid), 201


@bp.patch("/recurring/<int:rid>")
@mutation
def recurring_update(rid):
    old = _row("recurring_expenses", rid)
    v = _recurring_values(old)
    get_db().execute(f"UPDATE recurring_expenses SET {','.join(k+'=?' for k in v)}, updated_at=? WHERE id=?",
                     (*v.values(), now_iso(), rid))
    audit("editar", "recurrente", rid, old=old, new={**v, "origen": "iphone"})
    return _recurring_item(rid), 200


@bp.delete("/recurring/<int:rid>")
@mutation
def recurring_delete(rid):
    old = _row("recurring_expenses", rid)
    get_db().execute("UPDATE movements SET recurring_id=NULL WHERE recurring_id=?", (rid,))
    get_db().execute("DELETE FROM recurring_expenses WHERE id=?", (rid,))
    audit("eliminar", "recurrente", rid, old=old)
    return {"ok": True}, 200


@bp.post("/recurring/<int:rid>/register")
@mutation
def recurring_register(rid):
    _row("recurring_expenses", rid)
    values = _body(("card_id", "amount_c", "date"))
    card_id = _integer(values, "card_id", 1, 2**63 - 1)
    _row("cards", card_id)
    recurring.register(rid, card_id, _integer(values, "amount_c", 1, MAX_AMOUNT), _date(values, "date"), origin="iphone")
    return _recurring_item(rid), 201


# ---- Asistente en lenguaje natural (contrato en docs/asistente-contrato.md) ----------------

def _assistant(call):
    try:
        return call()
    except assistant.AssistantError as error:
        problem(error.status, error.code, error.message)


@bp.post("/assistant/interpret")
def assistant_interpret():
    values = _body(("text", "previous_draft_id"))
    text = _text(values, "text", 500, required=True)
    previous = _integer(values, "previous_draft_id", 1, 2**63 - 1, optional=True)
    return jsonify(_assistant(lambda: assistant.interpret(text, previous)))


@bp.post("/assistant/drafts/<int:did>/confirm")
@mutation
def assistant_confirm(did):
    card_id = _integer(_body(("card_id",)), "card_id", 1, 2**63 - 1, optional=True)
    return _assistant(lambda: assistant.confirm(
        did, card_id, origin="muse" if g.api_client == "muse" else "iphone-asistente")), 201


@bp.post("/assistant/drafts/<int:did>/discard")
@mutation
def assistant_discard(did):
    _body(())
    _assistant(lambda: assistant.discard(did))
    return {"ok": True}, 200


# ---- Proyectos (contrato en docs/proyectos-contrato.md) ------------------------------------

def _projects_call(call):
    try:
        return call()
    except projects.PossibleDuplicate as error:
        problem(409, "possible_duplicate", error.message, {"candidates": [
            {k: c[k] for k in ("id", "card_id", "card_alias", "description", "amount_c", "date")} for c in error.candidates]})
    except projects.ProjectError as error:
        problem(error.status, "not_found" if error.status == 404 else "invalid_field", error.message)


def _summary_json(s):
    return {"total_c": s["total_c"], "paid_by_me_c": s["paid_by_me_c"], "my_share_c": s["my_share_c"],
            "budget_left_c": s.get("budget_left_c"), "cash_c": s["by_method"]["efectivo"],
            "others_c": s["by_method"]["personas"],
            "by_card": [{"name": k, "amount_c": v} for k, v in s["by_method"]["tarjetas"].items()],
            "by_category": [{"name": k, "amount_c": v} for k, v in s["by_category"].items()],
            "balances": [{k: b[k] for k in ("person_id", "name", "paid_c", "share_c", "settled_c", "net_c")}
                         for b in s["balances"]]}


def _project_json(pid):
    d = projects.detail(pid)
    p = d["project"]
    result = {k: p[k] for k in ("id", "name", "start_date", "end_date", "budget_c", "status", "notes")}
    result["people"] = [{"id": x["id"], "name": x["name"]} for x in d["people"]]
    result["items"] = [{
        "id": it["id"], "description": it["description"], "date": it["date"], "category": it["category"],
        "notes": it["notes"], "split": it["split"], "has_receipt": bool(it["receipt"]), "total_c": it["total_c"],
        "payments": [{k: pay[k] for k in ("id", "method", "amount_c", "card_id", "card_alias", "person_id", "person_name")}
                     for pay in it["payments"]]} for it in d["items"]]
    result["settlements"] = [{k: s[k] for k in ("id", "person_id", "name", "amount_c", "date", "notes")}
                             for s in d["settlements"]]
    result["summary"] = _summary_json(d["summary"])
    return result


def _project_values(old=None):
    incoming = _body(("name", "start_date", "end_date", "budget_c", "status", "notes", "people"))
    values = {k: old[k] for k in ("name", "start_date", "end_date", "budget_c", "status", "notes")} if old else {}
    values.update({k: v for k, v in incoming.items() if k != "people"})
    out = {"name": _text(values, "name", 80, required=True), "start_date": _date(values, "start_date", optional=True),
           "end_date": _date(values, "end_date", optional=True),
           "budget_c": _integer(values, "budget_c", 1, MAX_AMOUNT, optional=True),
           "status": _choice({"status": values.get("status") or "activo"}, "status", ("activo", "cerrado")),
           "notes": _text(values, "notes", 500)}
    people = incoming.get("people") or []
    if not isinstance(people, list) or len(people) > 20 or not all(isinstance(x, str) for x in people):
        problem(422, "invalid_field", "people debe ser una lista de nombres.")
    return out, people


def _item_values():
    values = _body(("description", "date", "category", "notes", "split", "payments", "on_duplicate"))
    out = {"description": _text(values, "description", 120, required=True), "date": _date(values, "date"),
           "category": _text(values, "category", 60), "notes": _text(values, "notes", 500)}
    split = values.get("split") or [0]
    if not isinstance(split, list) or not all(type(x) is int for x in split):
        problem(422, "invalid_field", "split debe ser una lista de ids (0 = tú).")
    payments = values.get("payments")
    if not isinstance(payments, list) or not payments:
        problem(422, "invalid_field", "Agrega al menos una forma de pago.")
    clean = []
    for p in payments:
        if not isinstance(p, dict) or set(p) - {"method", "amount_c", "card_id", "person_id", "movement_id"}:
            problem(422, "invalid_field", "Forma de pago no válida.")
        method = _choice(p, "method", projects.METHODS)
        movement = _integer(p, "movement_id", 1, 2**63 - 1, optional=True) if method == "tarjeta" else None
        clean.append({"method": method, "amount_c": _integer(p, "amount_c", 1, MAX_AMOUNT),
                      "card_id": _integer(p, "card_id", 1, 2**63 - 1, optional=movement is not None) if method == "tarjeta" else None,
                      "person_id": _integer(p, "person_id", 1, 2**63 - 1) if method == "persona" else None,
                      "movement_id": movement})
    out["on_duplicate"] = _choice({"v": values.get("on_duplicate") or "create"}, "v", ("ask", "create"))
    return out, clean, split


@bp.get("/projects")
def projects_list():
    return jsonify(items=[_project_json(p["id"]) for p in projects.list_projects()])


@bp.get("/projects/<int:pid>")
def project_detail(pid):
    return jsonify(_projects_call(lambda: _project_json(pid)))


@bp.post("/projects")
@mutation
def project_create():
    values, people = _project_values()

    def run():
        pid = projects.save_project(values, origin="iphone")
        for name in people:
            projects.add_person(pid, name, origin="iphone")
        return _project_json(pid)
    return _projects_call(run), 201


@bp.patch("/projects/<int:pid>")
@mutation
def project_update(pid):
    old = _projects_call(lambda: projects.get_project(pid))
    values, _ = _project_values(old)
    return _projects_call(lambda: (projects.save_project(values, pid, origin="iphone"), _project_json(pid))[1]), 200


@bp.delete("/projects/<int:pid>")
@mutation
def project_delete(pid):
    receipts = _projects_call(lambda: projects.delete_project(pid, origin="iphone"))
    g.after_commit_remove = receipts
    return {"ok": True}, 200


@bp.post("/projects/<int:pid>/people")
@mutation
def project_person_add(pid):
    name = _text(_body(("name",)), "name", 60, required=True)
    return _projects_call(lambda: (projects.add_person(pid, name, origin="iphone"), _project_json(pid))[1]), 201


@bp.delete("/projects/<int:pid>/people/<int:person_id>")
@mutation
def project_person_remove(pid, person_id):
    return _projects_call(lambda: (projects.remove_person(pid, person_id, origin="iphone"), _project_json(pid))[1]), 200


@bp.post("/projects/<int:pid>/items")
@mutation
def project_item_create(pid):
    values, payments, split = _item_values()
    iid = _projects_call(lambda: projects.save_item(pid, values, payments, split, origin="iphone",
                                                    on_duplicate=values["on_duplicate"]))
    return {**_project_json(pid), "saved_item_id": iid}, 201


@bp.patch("/projects/<int:pid>/items/<int:iid>")
@mutation
def project_item_update(pid, iid):
    values, payments, split = _item_values()
    _projects_call(lambda: projects.save_item(pid, values, payments, split, item_id=iid, origin="iphone",
                                              on_duplicate=values["on_duplicate"]))
    return {**_project_json(pid), "saved_item_id": iid}, 200


@bp.delete("/projects/<int:pid>/items/<int:iid>")
@mutation
def project_item_delete(pid, iid):
    receipt = _projects_call(lambda: projects.delete_item(pid, iid, origin="iphone"))
    g.after_commit_remove = [receipt]
    return _project_json(pid), 200


@bp.post("/projects/<int:pid>/settlements")
@mutation
def project_settlement_add(pid):
    values = _body(("person_id", "amount_c", "date", "notes"))
    person = _integer(values, "person_id", 1, 2**63 - 1)
    amount = _integer(values, "amount_c", -MAX_AMOUNT, MAX_AMOUNT)
    date, notes = _date(values, "date"), _text(values, "notes", 200)
    return _projects_call(lambda: (projects.add_settlement(pid, person, amount, date, notes, origin="iphone"),
                                   _project_json(pid))[1]), 201


@bp.delete("/projects/<int:pid>/settlements/<int:sid>")
@mutation
def project_settlement_delete(pid, sid):
    return _projects_call(lambda: (projects.delete_settlement(pid, sid, origin="iphone"), _project_json(pid))[1]), 200


@bp.put("/projects/<int:pid>/items/<int:iid>/receipt")
def project_receipt_upload(pid, iid):
    data = request.get_data(cache=False)
    mime = uploads.sniff(data)
    if not data or not mime or not mime.startswith("image/") or len(data) > uploads.MAX_IMAGE_BYTES:
        problem(422, "invalid_file", "Envía una foto JPEG, PNG, WebP o HEIC de hasta 10 MB.")
    stored = uploads.store(data, mime, "ticket_")
    db = get_db()
    try:
        with db:
            old = _projects_call(lambda: projects.set_receipt(pid, iid, stored))
    except Exception:
        uploads.remove(stored)
        raise
    uploads.remove(old)
    return jsonify(_project_json(pid))


@bp.get("/projects/<int:pid>/items/<int:iid>/receipt")
def project_receipt(pid, iid):
    row = get_db().execute("SELECT receipt FROM project_items WHERE id=? AND project_id=?", (iid, pid)).fetchone()
    if not row or not row["receipt"] or not uploads.path(row["receipt"]).exists():
        problem(404, "not_found", "Este gasto no tiene ticket.")
    return Response(uploads.path(row["receipt"]).read_bytes(), mimetype=uploads.mime_of(row["receipt"]))


@bp.post("/assistant/statement")
def assistant_statement():
    data = request.get_data(cache=False)
    card_id = request.args.get("card_id", type=int)
    name = (request.args.get("filename") or "estado-de-cuenta")[:200]
    return jsonify(_assistant(lambda: assistant.read_statement(data, name, card_id)))


@bp.after_app_request
def _remove_files(response):
    for name in g.pop("after_commit_remove", None) or []:
        if response.status_code < 300:
            uploads.remove(name)
    return response
