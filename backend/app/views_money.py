from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from . import calc, recurring
from .db import audit, get_db, now_iso
from .forms import Form, safe_next

bp = Blueprint("money", __name__)

STATUSES = {"gasto": ("pendiente", "confirmado", "cancelado"),
            "pago": ("programado", "realizado", "cancelado"),
            "ajuste": ("confirmado",)}
PAYMENT_TYPES = {"no_intereses": "Pago para no generar intereses", "minimo": "Pago mínimo",
                 "parcial": "Pago parcial", "otro": "Otro"}


def _cards():
    return get_db().execute("SELECT id, alias, active FROM cards ORDER BY active DESC, alias").fetchall()


def _get_mov(mid, kinds):
    m = get_db().execute("SELECT * FROM movements WHERE id=?", (mid,)).fetchone()
    if not m or m["kind"] not in kinds:
        abort(404)
    return m


def _mov_form(kind, mov=None):
    """Alta/edición de gastos, ajustes y pagos (mismo formulario, campos según tipo)."""
    db = get_db()
    endpoint = "money.payments" if kind == "pago" else "money.expenses"
    if request.method == "POST":
        f = Form(request.form)
        card_id = request.form.get("card_id", type=int)
        if not db.execute("SELECT 1 FROM cards WHERE id=?", (card_id,)).fetchone():
            f.errors.append("Seleccione una tarjeta válida.")
        v = {
            "card_id": card_id,
            "kind": kind,
            "description": f.text("description", "La descripción", maxlen=120),
            "amount_c": f.money("amount", "El importe", signed=(kind == "ajuste")),
            "date": f.date("date", "La fecha"),
            "status": f.choice("status", "El estado", STATUSES[kind], default="confirmado" if kind == "ajuste" else None),
            "category": f.text("category", "La categoría", required=False, maxlen=60) if kind == "gasto" else None,
            "notes": f.text("notes", "Las notas", required=False, maxlen=500),
            "payment_type": f.choice("payment_type", "El tipo de pago", tuple(PAYMENT_TYPES)) if kind == "pago" else None,
            "reference": f.text("reference", "La referencia", required=False, maxlen=80) if kind == "pago" else None,
            "cycle_override": f.date("cycle_override", "El ciclo (fecha de corte)", required=False),
        }
        if not f.errors:
            with db:
                ts = now_iso()
                if mov:
                    db.execute(
                        "UPDATE movements SET card_id=:card_id, description=:description, amount_c=:amount_c, date=:date, "
                        "status=:status, category=:category, notes=:notes, payment_type=:payment_type, "
                        "reference=:reference, cycle_override=:cycle_override, updated_at=:ts WHERE id=:id",
                        {**v, "ts": ts, "id": mov["id"]})
                    audit("editar", kind, mov["id"], old=mov, new=v)
                else:
                    cur = db.execute(
                        "INSERT INTO movements (card_id,kind,description,amount_c,date,status,category,notes,payment_type,"
                        "reference,cycle_override,created_at,updated_at) VALUES (:card_id,:kind,:description,:amount_c,"
                        ":date,:status,:category,:notes,:payment_type,:reference,:cycle_override,:ts,:ts)", {**v, "ts": ts})
                    audit("crear", kind, cur.lastrowid, new=v)
            flash("Guardado. Los saldos se recalcularon.", "ok")
            return redirect(safe_next(request.form.get("next")) or url_for(endpoint))
        for e in f.errors:
            flash(e, "error")
        mov = {**v, "id": mov["id"] if mov else None, "amount": request.form.get("amount", "")}
    else:
        default_card = request.args.get("tarjeta", type=int)
        if not mov and default_card:
            mov = {"card_id": default_card, "id": None}
    return render_template("movement_form.html", kind=kind, mov=mov, cards=_cards(), statuses=STATUSES[kind],
                           payment_types=PAYMENT_TYPES, next=request.args.get("next", ""))


def _delete_mov(mid, kinds, endpoint):
    m = _get_mov(mid, kinds)
    db = get_db()
    with db:
        db.execute("DELETE FROM movements WHERE id=?", (mid,))
        audit("eliminar", m["kind"], mid, old=m)
    flash("Eliminado. Los saldos se recalcularon.", "ok")
    return redirect(safe_next(request.form.get("next")) or url_for(endpoint))


# ---- Gastos y ajustes ------------------------------------------------------------

@bp.route("/gastos")
def expenses():
    card = request.args.get("tarjeta", type=int)
    status = request.args.get("estado")
    sql = ("SELECT m.*, c.alias, c.color FROM movements m JOIN cards c ON c.id=m.card_id "
           "WHERE m.kind IN ('gasto','ajuste')")
    args = []
    if card:
        sql += " AND m.card_id=?"
        args.append(card)
    if status in STATUSES["gasto"]:
        sql += " AND m.status=?"
        args.append(status)
    rows = get_db().execute(sql + " ORDER BY m.date DESC, m.id DESC", args).fetchall()
    cards = {c["id"]: dict(c) for c in get_db().execute("SELECT * FROM cards")}
    cycles = {m["id"]: calc.movement_cycle(cards[m["card_id"]], m) for m in rows}
    in_project = {r["movement_id"]: {"id": r["pid"], "name": r["name"]} for r in get_db().execute(
        "SELECT pp.movement_id, p.id AS pid, p.name FROM project_payments pp JOIN project_items i ON i.id=pp.item_id "
        "JOIN projects p ON p.id=i.project_id WHERE pp.movement_id IS NOT NULL")}
    return render_template("expenses.html", rows=rows, cycles=cycles, cards=_cards(), sel_card=card, sel_status=status,
                           in_project=in_project)


@bp.route("/gastos/nuevo", methods=["GET", "POST"])
def expense_new():
    return _mov_form("ajuste" if request.args.get("tipo") == "ajuste" else "gasto")


@bp.route("/gastos/<int:mid>/editar", methods=["GET", "POST"])
def expense_edit(mid):
    m = _get_mov(mid, ("gasto", "ajuste"))
    return _mov_form(m["kind"], m)


@bp.route("/gastos/<int:mid>/eliminar", methods=["POST"])
def expense_delete(mid):
    return _delete_mov(mid, ("gasto", "ajuste"), "money.expenses")


# ---- Pagos -----------------------------------------------------------------------

@bp.route("/pagos")
def payments():
    rows = get_db().execute(
        "SELECT m.*, c.alias, c.color FROM movements m JOIN cards c ON c.id=m.card_id "
        "WHERE m.kind='pago' ORDER BY m.status='programado' DESC, m.date, m.id").fetchall()
    return render_template("payments.html", rows=rows, types=PAYMENT_TYPES)


@bp.route("/pagos/nuevo", methods=["GET", "POST"])
def payment_new():
    return _mov_form("pago")


@bp.route("/pagos/<int:pid>/editar", methods=["GET", "POST"])
def payment_edit(pid):
    return _mov_form("pago", _get_mov(pid, ("pago",)))


@bp.route("/pagos/<int:pid>/eliminar", methods=["POST"])
def payment_delete(pid):
    return _delete_mov(pid, ("pago",), "money.payments")


@bp.route("/pagos/<int:pid>/realizado", methods=["POST"])
def payment_done(pid):
    m = _get_mov(pid, ("pago",))
    if m["status"] != "programado":
        flash("Sólo un pago programado puede marcarse como realizado.", "error")
    else:
        db = get_db()
        with db:
            db.execute("UPDATE movements SET status='realizado', updated_at=? WHERE id=?", (now_iso(), pid))
            audit("marcar_realizado", "pago", pid, old={"status": m["status"]}, new={"status": "realizado"})
        flash("Pago marcado como realizado; saldo, disponible y utilización recalculados.", "ok")
    return redirect(safe_next(request.form.get("next")) or url_for("money.payments"))


# ---- Planes MSI --------------------------------------------------------------------

@bp.route("/msi")
def msi():
    plans = recurring.msi_plans()
    return render_template("msi.html", active=[p for p in plans if p["state"] == "activo"],
                           done=[p for p in plans if p["state"] != "activo"])


def _msi_form(plan=None):
    db = get_db()
    if request.method == "POST":
        f = Form(request.form)
        card_id = request.form.get("card_id", type=int)
        if not db.execute("SELECT 1 FROM cards WHERE id=?", (card_id,)).fetchone():
            f.errors.append("Seleccione una tarjeta válida.")
        n = f.integer("n_installments", "La cantidad de cuotas", 2, 60)
        total = f.money("total", "El importe total")
        cuota = f.money("installment", "La cuota", required=False)
        if cuota is None and total and n:
            cuota = round(total / n)  # estimada; el usuario puede fijarla si el emisor difiere
        applied = f.integer("applied", "Las cuotas aplicadas", 0, n or 60)
        if cuota and n and total and not (cuota * (n - 1) < total <= cuota * n + n):
            f.errors.append("La cuota no es coherente con el total y la cantidad de cuotas.")
        v = {
            "card_id": card_id, "description": f.text("description", "La descripción", maxlen=120),
            "total_c": total, "purchase_date": f.date("purchase_date", "La fecha de compra"),
            "n_installments": n, "installment_c": cuota,
            "first_charge_date": f.date("first_charge_date", "El primer cargo", required=False),
            "applied": applied, "status": f.choice("status", "El estado", ("activo", "cancelado"), default="activo"),
            "notes": f.text("notes", "Las notas", required=False, maxlen=500),
        }
        if not f.errors:
            with db:
                ts = now_iso()
                if plan:
                    db.execute("UPDATE msi_plans SET card_id=:card_id, description=:description, total_c=:total_c, "
                               "purchase_date=:purchase_date, n_installments=:n_installments, installment_c=:installment_c, "
                               "first_charge_date=:first_charge_date, applied=:applied, status=:status, notes=:notes, "
                               "updated_at=:ts WHERE id=:id", {**v, "ts": ts, "id": plan["id"]})
                    audit("editar", "msi", plan["id"], old=plan, new=v)
                else:
                    cur = db.execute("INSERT INTO msi_plans (card_id,description,total_c,purchase_date,n_installments,"
                                     "installment_c,first_charge_date,applied,status,notes,created_at,updated_at) VALUES "
                                     "(:card_id,:description,:total_c,:purchase_date,:n_installments,:installment_c,"
                                     ":first_charge_date,:applied,:status,:notes,:ts,:ts)", {**v, "ts": ts})
                    audit("crear", "msi", cur.lastrowid, new=v)
            flash("Plan MSI guardado.", "ok")
            return redirect(url_for("money.msi"))
        for e in f.errors:
            flash(e, "error")
        plan = {**v, "id": plan["id"] if plan else None, "total": request.form.get("total", ""),
                "installment": request.form.get("installment", "")}
    elif not plan and request.args.get("tarjeta", type=int):
        plan = {"card_id": request.args.get("tarjeta", type=int), "id": None}
    return render_template("msi_form.html", plan=plan, cards=_cards())


@bp.route("/msi/nuevo", methods=["GET", "POST"])
def msi_new():
    return _msi_form()


@bp.route("/msi/<int:pid>/editar", methods=["GET", "POST"])
def msi_edit(pid):
    plan = get_db().execute("SELECT * FROM msi_plans WHERE id=?", (pid,)).fetchone()
    if not plan:
        abort(404)
    return _msi_form(plan)


@bp.route("/msi/<int:pid>/cuota", methods=["POST"])
def msi_advance(pid):
    db = get_db()
    if not db.execute("SELECT 1 FROM msi_plans WHERE id=?", (pid,)).fetchone():
        abort(404)
    with db:
        ok = recurring.msi_advance(pid)
    if ok:
        flash("Cuota aplicada: el saldo pendiente del plan bajó una cuota.", "ok")
    else:
        flash("El plan ya tiene todas sus cuotas aplicadas o está cancelado.", "error")
    return redirect(safe_next(request.form.get("next")) or url_for("money.msi"))


@bp.route("/msi/<int:pid>/eliminar", methods=["POST"])
def msi_delete(pid):
    db = get_db()
    plan = db.execute("SELECT * FROM msi_plans WHERE id=?", (pid,)).fetchone()
    if not plan:
        abort(404)
    with db:
        db.execute("DELETE FROM msi_plans WHERE id=?", (pid,))
        audit("eliminar", "msi", pid, old=plan)
    flash("Plan eliminado.", "ok")
    return redirect(url_for("money.msi"))


# ---- Gastos recurrentes (presupuesto mensual) ----------------------------------------------

@bp.route("/recurrentes")
def recurring_index():
    return render_template("recurring.html", data=recurring.overview(), cards=_cards())


def _get_recurring(rid):
    r = get_db().execute("SELECT * FROM recurring_expenses WHERE id=?", (rid,)).fetchone()
    if not r:
        abort(404)
    return r


def _recurring_form(r=None):
    db = get_db()
    if request.method == "POST":
        f = Form(request.form)
        card_id = request.form.get("card_id", type=int)
        if card_id and not db.execute("SELECT 1 FROM cards WHERE id=?", (card_id,)).fetchone():
            f.errors.append("Seleccione una tarjeta válida.")
        v = {"description": f.text("description", "El concepto", maxlen=120),
             "amount_c": f.money("amount", "El importe estimado"), "day": f.integer("day", "El día de cobro", 1, 31),
             "card_id": card_id or None, "category": f.text("category", "La categoría", required=False, maxlen=60),
             "active": 0 if request.form.get("active") == "0" else 1,
             "notes": f.text("notes", "Las notas", required=False, maxlen=500)}
        if not f.errors:
            with db:
                ts = now_iso()
                if r:
                    db.execute("UPDATE recurring_expenses SET description=:description, amount_c=:amount_c, day=:day, "
                               "card_id=:card_id, category=:category, active=:active, notes=:notes, updated_at=:ts "
                               "WHERE id=:id", {**v, "ts": ts, "id": r["id"]})
                    audit("editar", "recurrente", r["id"], old=r, new=v)
                else:
                    cur = db.execute("INSERT INTO recurring_expenses (description,amount_c,day,card_id,category,active,"
                                     "notes,created_at,updated_at) VALUES (:description,:amount_c,:day,:card_id,:category,"
                                     ":active,:notes,:ts,:ts)", {**v, "ts": ts})
                    audit("crear", "recurrente", cur.lastrowid, new=v)
            flash("Gasto recurrente guardado.", "ok")
            return redirect(url_for("money.recurring_index"))
        for e in f.errors:
            flash(e, "error")
        r = {**v, "id": r["id"] if r else None, "amount": request.form.get("amount", "")}
    return render_template("recurring_form.html", r=r or {}, cards=_cards(),
                           hist=recurring.history(r["id"]) if r and r["id"] else [])


@bp.route("/recurrentes/nuevo", methods=["GET", "POST"])
def recurring_new():
    return _recurring_form()


@bp.route("/recurrentes/<int:rid>/editar", methods=["GET", "POST"])
def recurring_edit(rid):
    return _recurring_form(_get_recurring(rid))


@bp.route("/recurrentes/<int:rid>/registrar", methods=["POST"])
def recurring_register(rid):
    _get_recurring(rid)
    f = Form(request.form)
    card_id = request.form.get("card_id", type=int)
    if not get_db().execute("SELECT 1 FROM cards WHERE id=?", (card_id,)).fetchone():
        f.errors.append("Seleccione una tarjeta válida.")
    amount, date = f.money("amount", "El importe"), f.date("date", "La fecha")
    if f.errors:
        for e in f.errors:
            flash(e, "error")
    else:
        with get_db():
            recurring.register(rid, card_id, amount, date)
        flash("Cargo registrado como gasto confirmado; los saldos se recalcularon.", "ok")
    return redirect(url_for("money.recurring_index"))


@bp.route("/recurrentes/<int:rid>/eliminar", methods=["POST"])
def recurring_delete(rid):
    r = _get_recurring(rid)
    db = get_db()
    with db:
        db.execute("UPDATE movements SET recurring_id=NULL WHERE recurring_id=?", (rid,))
        db.execute("DELETE FROM recurring_expenses WHERE id=?", (rid,))
        audit("eliminar", "recurrente", rid, old=r)
    flash("Recurrente eliminado; sus gastos registrados se conservan.", "ok")
    return redirect(url_for("money.recurring_index"))
