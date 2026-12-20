from itertools import zip_longest

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, send_file, url_for
from werkzeug.exceptions import NotFound

from . import projects, uploads
from .db import get_db
from .demo import UPLOAD_DISABLED
from .forms import Form
from .money import plain

bp = Blueprint("projects", __name__, url_prefix="/proyectos")


@bp.errorhandler(projects.ProjectError)
def project_error(error):
    if error.status == 404:
        return render_template("error.html", err=NotFound(error.message)), 404
    flash(error.message, "error")
    pid = (request.view_args or {}).get("pid")
    return redirect(url_for("projects.detail", pid=pid) if pid else url_for("projects.index"))


def _errors(form):
    for error in form.errors:
        flash(error, "error")


@bp.get("/")
def index():
    return render_template("projects.html", rows=projects.list_projects(), project={})


def _project_form(pid=None):
    project = dict(projects.get_project(pid)) if pid is not None else {}
    if request.method == "POST":
        f = Form(request.form)
        values = {
            "name": f.text("name", "El nombre", maxlen=120),
            "start_date": f.date("start_date", "La fecha inicial", required=False),
            "end_date": f.date("end_date", "La fecha final", required=False),
            "budget_c": f.money("budget", "El presupuesto", required=False, zero=True),
            "notes": f.text("notes", "Las notas", required=False, maxlen=500),
            "status": f.choice("status", "El estado", ("activo", "cerrado"), default="activo"),
        }
        if not f.errors:
            with get_db():
                saved = projects.save_project(values, pid)
                if pid is None:
                    for name in (request.form.get("people") or "").split(","):
                        if name.strip():
                            projects.add_person(saved, name)
            flash("Proyecto guardado.", "ok")
            return redirect(url_for("projects.detail", pid=saved))
        _errors(f)
        project = {**project, **{key: request.form.get(key, "") for key in
                               ("name", "start_date", "end_date", "budget", "notes", "status", "people")}}
    if pid is not None:
        return render_template("project_form.html", project=project)
    return render_template("projects.html", rows=projects.list_projects(), project=project)


@bp.post("/nuevo")
def new():
    return _project_form()


@bp.route("/<int:pid>/editar", methods=["GET", "POST"])
def edit(pid):
    return _project_form(pid)


@bp.post("/<int:pid>/eliminar")
def delete(pid):
    with get_db():
        receipts = projects.delete_project(pid)
    for receipt in receipts:
        uploads.remove(receipt)
    flash("Proyecto eliminado. Los cargos a tarjetas se conservan en Gastos.", "ok")
    return redirect(url_for("projects.index"))


@bp.get("/<int:pid>")
def detail(pid):
    data = projects.detail(pid)
    return render_template("project_detail.html", **data,
                           names={0: "Tú", **{p["id"]: p["name"] for p in data["people"]}})


def _item(pid, iid):
    item = get_db().execute("SELECT * FROM project_items WHERE id=? AND project_id=?", (iid, pid)).fetchone()
    if item is None:
        abort(404)
    return item


def _item_form(pid, iid=None):
    data = projects.detail(pid)
    item = next((i for i in data["items"] if i["id"] == iid), None)
    if iid is not None and item is None:
        abort(404)
    # Conserva los pagos de una tarjeta archivada al editar un gasto existente.
    used_cards = {p["card_id"] for p in item["payments"] if p["method"] == "tarjeta"} if item else set()
    duplicates, linked = None, None
    from_mid = request.values.get("movimiento", type=int) if iid is None else None
    if from_mid:  # «Agregar a proyecto» desde Gastos: el pago con tarjeta usa ese cargo
        linked = get_db().execute("SELECT m.*, c.alias AS card_alias FROM movements m JOIN cards c ON c.id=m.card_id "
                                  "WHERE m.id=? AND m.kind='gasto'", (from_mid,)).fetchone()
        if not linked:
            abort(404)
        used_cards.add(linked["card_id"])
    cards = [c for c in get_db().execute("SELECT id, alias, active FROM cards ORDER BY alias")
             if c["active"] or c["id"] in used_cards]
    methods = {"efectivo": {"method": "efectivo"},
               **{f"c{c['id']}": {"method": "tarjeta", "card_id": c["id"]} for c in cards},
               **{f"p{p['id']}": {"method": "persona", "person_id": p["id"]} for p in data["people"]}}
    if request.method == "POST":
        f = Form(request.form)
        values = {"description": f.text("description", "La descripción", maxlen=120),
                  "date": f.date("date", "La fecha"),
                  "category": f.text("category", "La categoría", required=False, maxlen=60),
                  "notes": f.text("notes", "Las notas", required=False, maxlen=500)}
        rows = list(zip_longest(request.form.getlist("payment_method"), request.form.getlist("payment_amount"),
                                request.form.getlist("payment_movement"), fillvalue=""))
        payments = []
        for method, amount, movement in rows:
            if not method and not amount.strip():
                continue
            row = Form({"amount": amount})
            amount_c = row.money("amount", "El importe de la forma de pago")
            f.errors.extend(row.errors)
            if method not in methods:
                f.errors.append("Selecciona una forma de pago válida.")
            else:
                payment = {**methods[method], "amount_c": amount_c}
                if movement.isdigit() and method.startswith("c"):
                    payment["movement_id"] = int(movement)
                payments.append(payment)
        choice = request.form.get("dup_choice", "")
        if choice.startswith("use:") and choice[4:].isdigit():
            chosen = projects.duplicate_candidates_by_id(int(choice[4:]))
            target = next((p for p in payments if chosen and p["method"] == "tarjeta" and not p.get("movement_id")
                           and p["card_id"] == chosen["card_id"] and p["amount_c"] == chosen["amount_c"]), None)
            if target:
                target["movement_id"] = chosen["id"]
        selected = request.form.getlist("split")
        valid_split = {"0", *(str(p["id"]) for p in data["people"])}
        if not selected or any(p not in valid_split for p in selected):
            f.errors.append("Selecciona al menos un participante válido para el reparto.")
        upload = request.files.get("receipt")
        receipt_data = receipt_mime = None
        if current_app.config["DEMO_MODE"] and request.files:
            abort(403, UPLOAD_DISABLED)
        if upload and upload.filename:
            receipt_data = upload.read(uploads.MAX_IMAGE_BYTES + 1)
            receipt_mime = uploads.sniff(receipt_data)
            if len(receipt_data) > uploads.MAX_IMAGE_BYTES:
                f.errors.append("La foto del ticket no puede exceder 10 MB.")
            elif not receipt_mime or not receipt_mime.startswith("image/"):
                f.errors.append("El ticket debe ser una imagen válida (JPG, PNG, WebP o HEIC).")
        if not f.errors:
            stored = old_receipt = None
            try:
                if receipt_data is not None:
                    stored = uploads.store(receipt_data, receipt_mime, "ticket_")
                with get_db():
                    saved = projects.save_item(pid, values, payments, [int(p) for p in selected], item_id=iid,
                                               on_duplicate="create" if choice == "create" else "ask")
                    if stored:
                        old_receipt = projects.set_receipt(pid, saved, stored)
            except projects.PossibleDuplicate as dup:
                uploads.remove(stored)
                duplicates = dup.candidates
            except Exception:
                uploads.remove(stored)
                raise
            if duplicates is None:
                uploads.remove(old_receipt)
                flash("Gasto guardado.", "ok")
                return redirect(url_for("projects.detail", pid=pid))
        _errors(f)
        item = {**(item or {}), **{key: request.form.get(key, "") for key in values}}
    else:
        selected = [str(p) for p in item["split"]] if item else ["0", *(str(p["id"]) for p in data["people"])]
        rows = []
        for payment in item["payments"] if item else []:
            method = (f"c{payment['card_id']}" if payment["method"] == "tarjeta" else
                      f"p{payment['person_id']}" if payment["method"] == "persona" else "efectivo")
            rows.append((method, plain(payment["amount_c"]), payment["movement_id"]
                         if payment["method"] == "tarjeta" else ""))
        if linked:
            rows = [(f"c{linked['card_id']}", plain(linked["amount_c"]), linked["id"])]
            item = {"description": linked["description"], "date": linked["date"], "category": linked["category"]}
    n_rows = max(4, len(item["payments"]) + 1, len(rows)) if iid else max(4, len(rows))
    rows.extend([("", "", "")] * (n_rows - len(rows)))
    return render_template("project_item_form.html", project=data["project"], people=data["people"],
                           item=item or {}, cards=cards, payment_rows=rows, selected=selected,
                           duplicates=duplicates, linked=linked)


@bp.get("/desde-gasto/<int:mid>")
def from_expense(mid):
    """«Agregar a proyecto» desde Gastos: elegir a qué proyecto va un cargo que ya existe."""
    move = get_db().execute("SELECT m.*, c.alias AS card_alias FROM movements m JOIN cards c ON c.id=m.card_id "
                            "WHERE m.id=? AND m.kind='gasto'", (mid,)).fetchone()
    if not move:
        abort(404)
    current = projects.project_of_movement(mid)
    if current:
        flash(f"Ese cargo ya está en el proyecto «{current['name']}».", "warn")
        return redirect(url_for("projects.detail", pid=current["id"]))
    rows = [p for p in projects.list_projects() if p["status"] == "activo"]
    return render_template("project_pick.html", move=move, rows=rows)


@bp.route("/<int:pid>/gastos/nuevo", methods=["GET", "POST"])
def item_new(pid):
    return _item_form(pid)


@bp.route("/<int:pid>/gastos/<int:iid>/editar", methods=["GET", "POST"])
def item_edit(pid, iid):
    return _item_form(pid, iid)


@bp.post("/<int:pid>/gastos/<int:iid>/eliminar")
def item_delete(pid, iid):
    with get_db():
        receipt = projects.delete_item(pid, iid)
    uploads.remove(receipt)
    flash("Gasto eliminado junto con sus cargos a tarjeta.", "ok")
    return redirect(url_for("projects.detail", pid=pid))


@bp.get("/<int:pid>/gastos/<int:iid>/ticket")
def ticket(pid, iid):
    receipt = _item(pid, iid)["receipt"]
    if not receipt or not uploads.path(receipt).is_file():
        abort(404)
    return send_file(uploads.path(receipt), mimetype=uploads.mime_of(receipt), as_attachment=False)


@bp.post("/<int:pid>/gastos/<int:iid>/ticket/eliminar")
def ticket_delete(pid, iid):
    with get_db():
        receipt = projects.set_receipt(pid, iid, None)
    uploads.remove(receipt)
    flash("Ticket eliminado.", "ok")
    return redirect(url_for("projects.detail", pid=pid))


@bp.post("/<int:pid>/personas")
def person_add(pid):
    with get_db():
        projects.add_person(pid, request.form.get("name"))
    flash("Persona agregada.", "ok")
    return redirect(url_for("projects.detail", pid=pid))


@bp.post("/<int:pid>/personas/<int:person_id>/eliminar")
def person_delete(pid, person_id):
    with get_db():
        projects.remove_person(pid, person_id)
    flash("Persona eliminada.", "ok")
    return redirect(url_for("projects.detail", pid=pid))


@bp.post("/<int:pid>/reembolsos")
def settlement_add(pid):
    projects.get_project(pid)
    f = Form(request.form)
    person = f.choice("person_id", "La persona", [str(p["id"]) for p in projects.people_of(pid)])
    amount = f.money("amount", "El importe")
    direction = f.choice("direction", "La dirección", ("me_pago", "le_pague"))
    date = f.date("date", "La fecha")
    notes = f.text("notes", "Las notas", required=False, maxlen=500)
    if not f.errors:
        with get_db():
            projects.add_settlement(pid, int(person), amount if direction == "me_pago" else -amount, date, notes)
        flash("Reembolso guardado.", "ok")
    _errors(f)
    return redirect(url_for("projects.detail", pid=pid))


@bp.post("/<int:pid>/reembolsos/<int:sid>/eliminar")
def settlement_delete(pid, sid):
    with get_db():
        projects.delete_settlement(pid, sid)
    flash("Reembolso eliminado.", "ok")
    return redirect(url_for("projects.detail", pid=pid))
