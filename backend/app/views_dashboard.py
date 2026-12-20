import calendar
import csv
import datetime as dt
import io

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for

from . import calc, dates
from .db import audit, get_db, get_setting, now_iso, set_setting
from .forms import Form
from .money import plain

bp = Blueprint("dashboard", __name__)

MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
          "septiembre", "octubre", "noviembre", "diciembre"]


def build_events(start, end):
    """Cortes, vencimientos, pagos programados y fechas personalizadas en [start, end] (RF-19)."""
    db = get_db()
    ev = []
    cards = db.execute("SELECT * FROM cards WHERE active=1").fetchall()
    for c in cards:
        for d in dates.cuts_between(c, start, end):
            ev.append({"date": d, "type": "corte", "title": f"Corte {c['alias']}", "card": c, "amount": None})
        for d in dates.dues_between(c, start, end):
            ev.append({"date": d, "type": "limite", "title": f"Fecha límite {c['alias']}", "card": c, "amount": None})
    for r in db.execute(
        """SELECT m.*, c.alias, c.color FROM movements m JOIN cards c ON c.id=m.card_id
           WHERE m.kind='pago' AND m.status='programado' AND m.date BETWEEN ? AND ?""",
        (start.isoformat(), end.isoformat()),
    ):
        ev.append({"date": dates.parse_date(r["date"]), "type": "pago", "title": f"Pago {r['alias']}: {r['description']}",
                   "card": {"color": r["color"], "alias": r["alias"]}, "amount": r["amount_c"],
                   "url": url_for("money.payment_edit", pid=r["id"])})
    for r in db.execute(
        """SELECT e.*, c.alias, c.color FROM events e LEFT JOIN cards c ON c.id=e.card_id
           WHERE e.date BETWEEN ? AND ?""",
        (start.isoformat(), end.isoformat()),
    ):
        ev.append({"date": dates.parse_date(r["date"]), "type": "evento", "title": r["title"],
                   "card": {"color": r["color"], "alias": r["alias"]} if r["alias"] else None,
                   "amount": r["amount_c"], "url": url_for("dashboard.event_edit", eid=r["id"])})
    order = {"limite": 0, "pago": 1, "corte": 2, "evento": 3}
    ev.sort(key=lambda e: (e["date"], order[e["type"]], e["title"]))
    return ev


@bp.route("/")
def index():
    db = get_db()
    rows = calc.card_summaries()
    tot = calc.totals(rows)
    today = dates.today()
    overdue = db.execute(
        """SELECT m.*, c.alias FROM movements m JOIN cards c ON c.id=m.card_id
           WHERE m.kind='pago' AND m.status='programado' AND m.date < ? ORDER BY m.date""",
        (today.isoformat(),),
    ).fetchall()
    upcoming = [e for e in build_events(today, today + dt.timedelta(days=30)) if e["type"] in ("limite", "pago")]
    pending_pay = db.execute(
        """SELECT m.*, c.alias FROM movements m JOIN cards c ON c.id=m.card_id
           WHERE m.kind='pago' AND m.status='programado' AND m.date >= ? ORDER BY m.date""",
        (today.isoformat(),),
    ).fetchall()
    chart = {
        "labels": [r["card"]["alias"] for r in rows if r["limit"]],
        "colors": [r["card"]["color"] for r in rows if r["limit"]],
        "limit": [r["limit"] / 100 for r in rows if r["limit"]],
        "used": [r["committed"] / 100 for r in rows if r["limit"]],
        "total_used": tot["committed"] / 100,
        "total_available": tot["available"] / 100,
    }
    target = get_setting("util_target")
    return render_template("dashboard.html", rows=rows, tot=tot, overdue=overdue, upcoming=upcoming,
                           pending_pay=pending_pay, chart=chart, target=float(target) if target else None,
                           scheduled_total=sum(p["amount_c"] for p in pending_pay))


@bp.route("/meta", methods=["POST"])
def set_target():
    f = Form(request.form)
    v = f.integer("target", "La meta", 1, 100)
    if f.errors:
        flash(" ".join(f.errors), "error")
    else:
        with get_db():
            set_setting("util_target", v)
            audit("meta_utilizacion", "preferencia", None, new={"meta": v})
        flash("Meta de utilización guardada.", "ok")
    return redirect(url_for("dashboard.index"))


@bp.route("/calendario")
def calendar_view():
    today = dates.today()
    try:
        y, m = (int(x) for x in request.args.get("mes", f"{today.year}-{today.month}").split("-"))
        first = dt.date(y, m, 1)
    except ValueError:
        abort(400, "Mes no válido.")
    last = dt.date(y, m, calendar.monthrange(y, m)[1])
    events = build_events(first, last)
    by_day = {}
    for e in events:
        by_day.setdefault(e["date"], []).append(e)
    weeks = calendar.Calendar(firstweekday=0).monthdatescalendar(y, m)
    py, pm = dates.shift_month(y, m, -1)
    ny, nm = dates.shift_month(y, m, 1)
    upcoming = build_events(today, today + dt.timedelta(days=45))
    return render_template("calendar.html", weeks=weeks, by_day=by_day, month=m, year=y, month_name=MONTHS[m - 1],
                           prev=f"{py}-{pm}", next=f"{ny}-{nm}", upcoming=upcoming, events=events)


def _event_form(ev=None):
    db = get_db()
    cards = db.execute("SELECT id, alias FROM cards ORDER BY alias").fetchall()
    if request.method == "POST":
        f = Form(request.form)
        vals = {
            "title": f.text("title", "El título"),
            "date": f.date("date", "La fecha"),
            "category": f.text("category", "La categoría", required=False, maxlen=60),
            "amount_c": f.money("amount", "El importe", required=False),
            "notes": f.text("notes", "Las notas", required=False, maxlen=500),
        }
        cid = request.form.get("card_id") or None
        if cid and not db.execute("SELECT 1 FROM cards WHERE id=?", (cid,)).fetchone():
            f.errors.append("La tarjeta no existe.")
        vals["card_id"] = int(cid) if cid else None
        if not f.errors:
            with db:
                if ev:
                    db.execute("UPDATE events SET title=:title,date=:date,category=:category,card_id=:card_id,"
                               "amount_c=:amount_c,notes=:notes WHERE id=:id", {**vals, "id": ev["id"]})
                    audit("editar", "evento", ev["id"], old=ev, new=vals)
                else:
                    cur = db.execute("INSERT INTO events (title,date,category,card_id,amount_c,notes) "
                                     "VALUES (:title,:date,:category,:card_id,:amount_c,:notes)", vals)
                    audit("crear", "evento", cur.lastrowid, new=vals)
            flash("Fecha guardada.", "ok")
            return redirect(url_for("dashboard.calendar_view", mes=(vals["date"] or "")[:7].lstrip("0") or None))
        for e in f.errors:
            flash(e, "error")
        ev = {**vals, "amount": request.form.get("amount", ""), "id": ev["id"] if ev else None}
    return render_template("event_form.html", ev=ev, cards=cards)


@bp.route("/eventos/nuevo", methods=["GET", "POST"])
def event_new():
    return _event_form()


@bp.route("/eventos/<int:eid>/editar", methods=["GET", "POST"])
def event_edit(eid):
    ev = get_db().execute("SELECT * FROM events WHERE id=?", (eid,)).fetchone()
    if not ev:
        abort(404)
    return _event_form(ev)


@bp.route("/eventos/<int:eid>/eliminar", methods=["POST"])
def event_delete(eid):
    db = get_db()
    ev = db.execute("SELECT * FROM events WHERE id=?", (eid,)).fetchone()
    if not ev:
        abort(404)
    with db:
        db.execute("DELETE FROM events WHERE id=?", (eid,))
        audit("eliminar", "evento", eid, old=ev)
    flash("Fecha eliminada.", "ok")
    return redirect(url_for("dashboard.calendar_view"))


@bp.route("/historial")
def history():
    rows = get_db().execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT 300").fetchall()
    return render_template("history.html", rows=rows)


# ---- Exportación CSV (RF-31) ------------------------------------------------

def _safe(v):
    """Evita inyección de fórmulas al abrir el CSV en hojas de cálculo."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


EXPORTS = {
    "tarjetas": ("SELECT alias, issuer AS emisor, network AS red, last4 AS ultimos4, credit_limit_c AS limite_mxn, "
                 "cut_rule AS regla_corte, cut_day AS dia_corte, due_rule AS regla_limite, due_value AS valor_limite, "
                 "currency AS moneda, active AS activa, notes AS notas FROM cards ORDER BY alias", ["limite_mxn"]),
    "gastos": ("SELECT m.date AS fecha, c.alias AS tarjeta, m.kind AS tipo, m.description AS descripcion, "
               "m.amount_c AS importe_mxn, m.status AS estado, m.category AS categoria, m.notes AS notas "
               "FROM movements m JOIN cards c ON c.id=m.card_id WHERE m.kind IN ('gasto','ajuste') ORDER BY m.date", ["importe_mxn"]),
    "pagos": ("SELECT m.date AS fecha, c.alias AS tarjeta, m.description AS descripcion, m.amount_c AS importe_mxn, "
              "m.payment_type AS tipo, m.status AS estado, m.reference AS referencia, m.notes AS notas "
              "FROM movements m JOIN cards c ON c.id=m.card_id WHERE m.kind='pago' ORDER BY m.date", ["importe_mxn"]),
    "msi": ("SELECT c.alias AS tarjeta, p.description AS descripcion, p.purchase_date AS fecha_compra, "
            "p.total_c AS total_mxn, p.n_installments AS cuotas, p.installment_c AS cuota_mxn, "
            "p.first_charge_date AS primer_cargo, p.applied AS cuotas_aplicadas, p.status AS estado, p.notes AS notas "
            "FROM msi_plans p JOIN cards c ON c.id=p.card_id ORDER BY c.alias", ["total_mxn", "cuota_mxn"]),
    "fechas": ("SELECT e.date AS fecha, e.title AS titulo, e.category AS categoria, c.alias AS tarjeta, "
               "e.amount_c AS importe_mxn, e.notes AS notas FROM events e LEFT JOIN cards c ON c.id=e.card_id "
               "ORDER BY e.date", ["importe_mxn"]),
}


@bp.route("/exportar")
def export_index():
    return render_template("export.html", names=list(EXPORTS))


@bp.route("/exportar/<name>.csv")
def export_csv(name):
    if name not in EXPORTS:
        abort(404)
    sql, money_cols = EXPORTS[name]
    cur = get_db().execute(sql)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([d[0] for d in cur.description])
    names = [d[0] for d in cur.description]
    for row in cur:
        w.writerow([plain(v) if n in money_cols else _safe(v) for n, v in zip(names, row)])
    body = "﻿" + buf.getvalue()  # BOM para que Excel lea UTF-8
    return Response(body, mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename={name}_{dates.today().isoformat()}.csv"})
