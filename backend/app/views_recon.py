"""Conciliación manual: estados de cuenta capturados vs saldo calculado (RF-28 a RF-30)."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from . import calc, dates
from .db import audit, get_db, now_iso
from .forms import Form

bp = Blueprint("recon", __name__, url_prefix="/conciliacion")


def _with_diff(s):
    calculated = calc.balance_at(s["card_id"], s["cut_date"])
    diff = None if s["balance_c"] is None else s["balance_c"] - calculated
    return {**dict(s), "calculated": calculated, "diff": diff}


@bp.route("/")
def index():
    rows = get_db().execute(
        "SELECT s.*, c.alias, c.color FROM statements s JOIN cards c ON c.id=s.card_id ORDER BY s.cut_date DESC, c.alias"
    ).fetchall()
    return render_template("recon.html", rows=[_with_diff(r) | {"alias": r["alias"], "color": r["color"]} for r in rows])


def _form(st=None):
    db = get_db()
    cards = db.execute("SELECT id, alias FROM cards ORDER BY active DESC, alias").fetchall()
    if request.method == "POST":
        f = Form(request.form)
        card_id = request.form.get("card_id", type=int)
        if not db.execute("SELECT 1 FROM cards WHERE id=?", (card_id,)).fetchone():
            f.errors.append("Seleccione una tarjeta válida.")
        v = {
            "card_id": card_id,
            "cut_date": f.date("cut_date", "La fecha de corte"),
            "due_date": f.date("due_date", "La fecha límite", required=False),
            "balance_c": f.money("balance", "El saldo al corte", required=False, zero=True, signed=True),
            "pay_no_interest_c": f.money("pay_no_interest", "El pago para no generar intereses", required=False, zero=True),
            "min_payment_c": f.money("min_payment", "El pago mínimo", required=False, zero=True),
            "captured_date": f.date("captured_date", "La fecha de captura"),
            "notes": f.text("notes", "Las notas", required=False, maxlen=500),
        }
        if not f.errors:
            with db:
                if st:
                    db.execute("UPDATE statements SET card_id=:card_id, cut_date=:cut_date, due_date=:due_date, "
                               "balance_c=:balance_c, pay_no_interest_c=:pay_no_interest_c, min_payment_c=:min_payment_c, "
                               "captured_date=:captured_date, notes=:notes WHERE id=:id", {**v, "id": st["id"]})
                    audit("editar", "estado_cuenta", st["id"], old=st, new=v)
                    sid = st["id"]
                else:
                    cur = db.execute("INSERT INTO statements (card_id,cut_date,due_date,balance_c,pay_no_interest_c,"
                                     "min_payment_c,captured_date,notes) VALUES (:card_id,:cut_date,:due_date,:balance_c,"
                                     ":pay_no_interest_c,:min_payment_c,:captured_date,:notes)", v)
                    sid = cur.lastrowid
                    audit("crear", "estado_cuenta", sid, new=v)
            flash("Ciclo guardado. Revise la comparación antes de registrar ajustes.", "ok")
            return redirect(url_for("recon.detail", sid=sid))
        for e in f.errors:
            flash(e, "error")
        st = {**v, "id": st["id"] if st else None, "balance": request.form.get("balance", ""),
              "pay_no_interest": request.form.get("pay_no_interest", ""), "min_payment": request.form.get("min_payment", "")}
    elif not st:
        st = {"id": None, "card_id": request.args.get("tarjeta", type=int), "cut_date": request.args.get("corte", ""),
              "captured_date": dates.today().isoformat()}
    return render_template("statement_form.html", st=st, cards=cards)


@bp.route("/nuevo", methods=["GET", "POST"])
def new():
    return _form()


@bp.route("/<int:sid>/editar", methods=["GET", "POST"])
def edit(sid):
    st = get_db().execute("SELECT * FROM statements WHERE id=?", (sid,)).fetchone()
    if not st:
        abort(404)
    return _form(st)


@bp.route("/<int:sid>")
def detail(sid):
    db = get_db()
    st = db.execute("SELECT * FROM statements WHERE id=?", (sid,)).fetchone()
    if not st:
        abort(404)
    card = db.execute("SELECT * FROM cards WHERE id=?", (st["card_id"],)).fetchone()
    comp = _with_diff(st)
    movs = db.execute(
        """SELECT * FROM movements WHERE card_id=? AND date<=? AND
           ((kind='gasto' AND status='confirmado') OR (kind='pago' AND status='realizado') OR kind='ajuste')
           ORDER BY date DESC, id DESC""", (st["card_id"], st["cut_date"])).fetchall()
    adjustments = db.execute("SELECT * FROM movements WHERE statement_id=? ORDER BY id DESC", (sid,)).fetchall()
    return render_template("recon_detail.html", st=st, card=card, comp=comp, movs=movs, adjustments=adjustments)


@bp.route("/<int:sid>/ajuste", methods=["POST"])
def adjust(sid):
    """Registra un ajuste de conciliación; el dato original queda en el historial de actividad."""
    db = get_db()
    st = db.execute("SELECT * FROM statements WHERE id=?", (sid,)).fetchone()
    if not st:
        abort(404)
    f = Form(request.form)
    v = {
        "description": f.text("description", "La descripción", maxlen=120),
        "amount_c": f.money("amount", "El importe", signed=True),
        "date": f.date("date", "La fecha"),
    }
    if f.errors:
        for e in f.errors:
            flash(e, "error")
        return redirect(url_for("recon.detail", sid=sid))
    with db:
        ts = now_iso()
        before = calc.balance_at(st["card_id"], st["cut_date"])
        cur = db.execute(
            "INSERT INTO movements (card_id,kind,description,amount_c,date,status,statement_id,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (st["card_id"], "ajuste", v["description"], v["amount_c"], v["date"], "confirmado", sid, ts, ts))
        audit("ajuste_conciliacion", "ajuste", cur.lastrowid,
              old={"saldo_calculado_al_corte_c": before, "saldo_estado_c": st["balance_c"]}, new=v)
    flash("Ajuste registrado y auditado.", "ok")
    return redirect(url_for("recon.detail", sid=sid))


@bp.route("/<int:sid>/eliminar", methods=["POST"])
def delete(sid):
    db = get_db()
    st = db.execute("SELECT * FROM statements WHERE id=?", (sid,)).fetchone()
    if not st:
        abort(404)
    with db:
        db.execute("UPDATE movements SET statement_id=NULL WHERE statement_id=?", (sid,))
        db.execute("DELETE FROM statements WHERE id=?", (sid,))
        audit("eliminar", "estado_cuenta", sid, old=st)
    flash("Ciclo eliminado (los movimientos y ajustes se conservan).", "ok")
    return redirect(url_for("recon.index"))
