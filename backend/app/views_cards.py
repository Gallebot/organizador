import datetime as dt
import re

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from . import calc, dates
from .db import audit, get_db, now_iso
from .forms import Form

bp = Blueprint("cards", __name__, url_prefix="/tarjetas")


def _next_dates(card):
    t = dates.today()
    cut = dates.cuts_between(card, t, t + dt.timedelta(days=62))
    due = dates.dues_between(card, t, t + dt.timedelta(days=90))
    return (cut[0] if cut else None), (due[0] if due else None)


@bp.route("/")
def index():
    show_all = request.args.get("todas") == "1"
    rows = calc.card_summaries(include_inactive=show_all)
    for r in rows:
        r["next_cut"], r["next_due"] = _next_dates(r["card"])
    return render_template("cards.html", rows=rows, show_all=show_all)


def _form(card=None):
    if request.method == "POST":
        src = request.form.to_dict()
        src["due_value"] = src.get("due_value_offset" if src.get("due_rule") == "offset" else "due_value_day", "")
        f = Form(src)
        v = {
            "alias": f.text("alias", "El alias", maxlen=60),
            "issuer": f.text("issuer", "El emisor", maxlen=60),
            "network": f.text("network", "La red", required=False, maxlen=30),
            "last4": f.text("last4", "Los últimos cuatro dígitos", required=False),
            "credit_limit_c": f.money("credit_limit", "El límite", required=False),
            "cut_rule": f.choice("cut_rule", "La regla de corte", ("day", "last")),
            "cut_day": f.integer("cut_day", "El día de corte", 1, 31, required=request.form.get("cut_rule") != "last"),
            "due_rule": f.choice("due_rule", "La regla de fecha límite", ("day", "offset")),
            "due_value": f.integer("due_value", "El valor de la fecha límite", 1, 90),
            "currency": "MXN",
            "active": card["active"] if card else 1,
            "color": request.form.get("color", "#4b5563"),
            "notes": f.text("notes", "Las notas", required=False, maxlen=500),
            "benefits": f.text("benefits", "Los beneficios", required=False, maxlen=400),
        }
        if v["cut_day"] is None:
            v["cut_day"] = 31
        if v["last4"] and not re.fullmatch(r"\d{4}", v["last4"]):
            f.errors.append("Los últimos cuatro dígitos deben ser exactamente 4 números (nunca capture el número completo).")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", v["color"]):
            v["color"] = "#4b5563"
        if v["due_rule"] == "day" and v["due_value"] and v["due_value"] > 31:
            f.errors.append("El día de vencimiento debe estar entre 1 y 31.")
        if not f.errors:
            db = get_db()
            with db:
                if card:
                    db.execute(
                        "UPDATE cards SET alias=:alias, issuer=:issuer, network=:network, last4=:last4, "
                        "credit_limit_c=:credit_limit_c, cut_rule=:cut_rule, cut_day=:cut_day, due_rule=:due_rule, "
                        "due_value=:due_value, active=:active, color=:color, notes=:notes, benefits=:benefits WHERE id=:id",
                        {**v, "id": card["id"]})
                    audit("editar", "tarjeta", card["id"], old=card, new=v)
                    cid = card["id"]
                else:
                    cur = db.execute(
                        "INSERT INTO cards (alias,issuer,network,last4,credit_limit_c,cut_rule,cut_day,due_rule,"
                        "due_value,currency,active,color,notes,benefits,created_at) VALUES (:alias,:issuer,:network,:last4,"
                        ":credit_limit_c,:cut_rule,:cut_day,:due_rule,:due_value,:currency,:active,:color,:notes,:benefits,:created)",
                        {**v, "created": now_iso()})
                    cid = cur.lastrowid
                    audit("crear", "tarjeta", cid, new=v)
            flash("Tarjeta guardada.", "ok")
            return redirect(url_for("cards.detail", cid=cid))
        for e in f.errors:
            flash(e, "error")
        card = {**v, "id": card["id"] if card else None, "credit_limit": request.form.get("credit_limit", "")}
    return render_template("card_form.html", card=card)


@bp.route("/nueva", methods=["GET", "POST"])
def new():
    return _form()


@bp.route("/<int:cid>/editar", methods=["GET", "POST"])
def edit(cid):
    card = get_db().execute("SELECT * FROM cards WHERE id=?", (cid,)).fetchone()
    if not card:
        abort(404)
    return _form(card)


@bp.route("/<int:cid>")
def detail(cid):
    db = get_db()
    card = db.execute("SELECT * FROM cards WHERE id=?", (cid,)).fetchone()
    if not card:
        abort(404)
    summary = next(r for r in calc.card_summaries(include_inactive=True) if r["card"]["id"] == cid)
    summary["next_cut"], summary["next_due"] = _next_dates(card)
    movs = db.execute("SELECT * FROM movements WHERE card_id=? ORDER BY date DESC, id DESC", (cid,)).fetchall()
    cycles = {m["id"]: calc.movement_cycle(card, m) for m in movs}
    plans = db.execute("SELECT * FROM msi_plans WHERE card_id=? ORDER BY purchase_date DESC", (cid,)).fetchall()
    stmts = db.execute("SELECT * FROM statements WHERE card_id=? ORDER BY cut_date DESC", (cid,)).fetchall()
    return render_template("card_detail.html", card=card, s=summary, movs=movs, cycles=cycles, plans=plans,
                           stmts=stmts, msi_pending=calc.msi_pending)


@bp.route("/<int:cid>/archivar", methods=["POST"])
def archive(cid):
    db = get_db()
    card = db.execute("SELECT * FROM cards WHERE id=?", (cid,)).fetchone()
    if not card:
        abort(404)
    new_state = 0 if card["active"] else 1
    with db:
        db.execute("UPDATE cards SET active=? WHERE id=?", (new_state, cid))
        audit("archivar" if not new_state else "reactivar", "tarjeta", cid, old=card, new={"active": new_state})
    flash("Tarjeta archivada; su historial se conserva." if not new_state else "Tarjeta reactivada.", "ok")
    return redirect(url_for("cards.detail", cid=cid))


def _dependents(cid):
    db = get_db()
    q = lambda t: db.execute(f"SELECT COUNT(*) FROM {t} WHERE card_id=?", (cid,)).fetchone()[0]
    return {"movimientos": q("movements"), "planes MSI": q("msi_plans"),
            "estados de cuenta": q("statements"), "fechas": q("events")}


@bp.route("/<int:cid>/eliminar", methods=["GET", "POST"])
def delete(cid):
    db = get_db()
    card = db.execute("SELECT * FROM cards WHERE id=?", (cid,)).fetchone()
    if not card:
        abort(404)
    deps = {k: n for k, n in _dependents(cid).items() if n}
    if request.method == "POST":
        if deps and request.form.get("confirm_all") != "1":
            flash("Confirme la eliminación de los registros dependientes o archive la tarjeta.", "error")
            return redirect(url_for("cards.delete", cid=cid))
        with db:
            for t in ("movements", "msi_plans", "statements", "events"):
                db.execute(f"DELETE FROM {t} WHERE card_id=?", (cid,))
            db.execute("DELETE FROM cards WHERE id=?", (cid,))
            audit("eliminar", "tarjeta", cid, old={**dict(card), "dependientes": deps})
        flash("Tarjeta eliminada.", "ok")
        return redirect(url_for("cards.index"))
    return render_template("card_delete.html", card=card, deps=deps)
