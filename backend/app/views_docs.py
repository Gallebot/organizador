"""Estados de cuenta PDF: carga, propuesta editable, comparación y confirmación (RF-32 a RF-39)."""
import hashlib
import json
import os
import uuid
from pathlib import Path

from flask import (Blueprint, Response, abort, current_app, flash, redirect, render_template, request, url_for)

from . import dates, pdfextract, statement_match, uploads
from .db import audit, get_db, now_iso
from .forms import Form

bp = Blueprint("docs", __name__, url_prefix="/documentos")

CONF_LABEL = {"alta": "confianza alta", "media": "confianza media (año inferido)", "baja": "varios valores: revisar",
              "falta": "no encontrado", "revisado": "editado por usted", "ia": "leído con IA: revisar"}
HEADER_FIELDS = [("cut_date", "Fecha de corte", "date"), ("due_date", "Fecha límite de pago", "date"),
                 ("balance_c", "Saldo al corte", "money"), ("pay_no_interest_c", "Pago para no generar intereses", "money"),
                 ("min_payment_c", "Pago mínimo", "money")]


def max_pdf_bytes():
    return int(float(os.environ.get("ORGANIZADOR_MAX_PDF_MB", "15")) * 1024 * 1024)


def upload_dir():
    d = Path(current_app.config["DATA_DIR"]) / "uploads"  # fuera de static: sólo se sirve autenticado
    d.mkdir(parents=True, exist_ok=True)
    return d


def _doc(did):
    doc = get_db().execute("SELECT * FROM documents WHERE id=?", (did,)).fetchone()
    if not doc:
        abort(404)
    return doc


def _proposal(doc):
    return json.loads(doc["proposal_json"]) if doc["proposal_json"] else None


@bp.route("/")
def index():
    db = get_db()
    docs = db.execute("SELECT d.*, c.alias, c.color FROM documents d JOIN cards c ON c.id=d.card_id "
                      "ORDER BY d.period_cut DESC, d.id DESC").fetchall()
    cards = db.execute("SELECT id, alias FROM cards WHERE active=1 ORDER BY alias").fetchall()
    return render_template("documents.html", docs=docs, cards=cards, max_mb=max_pdf_bytes() // (1024 * 1024),
                           sel=request.args.get("tarjeta", type=int))


@bp.route("/subir", methods=["POST"])
def upload():
    db = get_db()
    f = Form(request.form)
    card_id = request.form.get("card_id", type=int)
    card = db.execute("SELECT * FROM cards WHERE id=?", (card_id,)).fetchone()
    if not card:
        f.errors.append("Seleccione una tarjeta válida.")
    cut = f.date("period_cut", "El periodo (fecha de corte)")
    up = request.files.get("file")
    if not up or not up.filename:
        f.errors.append("Seleccione un archivo PDF.")
    if f.errors:
        for e in f.errors:
            flash(e, "error")
        return redirect(url_for("docs.index"))
    data = up.read(max_pdf_bytes() + 1)
    err, proposal, keep = None, None, False
    try:
        proposal = pdfextract.extract(data, dates.parse_date(cut), max_pdf_bytes())
    except pdfextract.ExtractError as e:
        err, keep = str(e), e.keep
    if err and not keep:  # no es PDF, es demasiado grande o está dañado: no se guarda nada
        flash(err, "error")
        return redirect(url_for("docs.index"))
    stored = f"{uuid.uuid4().hex}.pdf"
    (upload_dir() / stored).write_bytes(data)
    with db:
        cur = db.execute(
            "INSERT INTO documents (card_id,period_cut,original_name,stored_name,size_bytes,sha256,status,error,"
            "proposal_json,uploaded_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (card_id, cut, os.path.basename(up.filename)[:200], stored, len(data), hashlib.sha256(data).hexdigest(),
             "error" if err else "propuesta", err, json.dumps(proposal) if proposal else None, now_iso()))
        audit("cargar_pdf", "documento", cur.lastrowid, new={"tarjeta": card_id, "periodo": cut, "error": err})
    flash(err or "PDF cargado. Revise la propuesta extraída: nada se aplica hasta que la confirme.", "error" if err else "ok")
    return redirect(url_for("docs.detail", did=cur.lastrowid))


@bp.route("/<int:did>")
def detail(did):
    doc = _doc(did)
    db = get_db()
    card = db.execute("SELECT * FROM cards WHERE id=?", (doc["card_id"],)).fetchone()
    proposal = _proposal(doc)
    cmp_ = statement_match.compare(card, doc["period_cut"], proposal) if proposal else None
    decisions = None
    if doc["status"] == "confirmado":
        r = db.execute("SELECT * FROM reconciliations WHERE document_id=? ORDER BY id DESC", (did,)).fetchone()
        decisions = json.loads(r["decisions_json"]) if r else []
    return render_template("document_detail.html", doc=doc, card=card, proposal=proposal, cmp=cmp_,
                           header_fields=HEADER_FIELDS, conf_label=CONF_LABEL, rules=statement_match.RULES,
                           decisions=decisions, candidates_all=(cmp_["only_local"] if cmp_ else []))


@bp.route("/<int:did>/pdf")
def download(did):
    doc = _doc(did)
    path = upload_dir() / doc["stored_name"]
    if not path.exists():
        abort(404, "El archivo ya no existe en el servidor.")
    name = doc["original_name"].replace('"', "")
    return Response(path.read_bytes(), mimetype=uploads.mime_of(doc["stored_name"]),
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@bp.route("/<int:did>/eliminar", methods=["POST"])
def delete(did):
    doc = _doc(did)
    db = get_db()
    with db:
        db.execute("UPDATE movements SET document_id=NULL WHERE document_id=?", (did,))  # movimientos confirmados se conservan
        db.execute("DELETE FROM documents WHERE id=?", (did,))
        audit("eliminar_pdf", "documento", did, old={k: doc[k] for k in ("card_id", "period_cut", "original_name", "status")})
    try:
        (upload_dir() / doc["stored_name"]).unlink()
    except OSError:
        pass
    flash("PDF eliminado. Los movimientos ya confirmados se conservan.", "ok")
    return redirect(url_for("docs.index"))


@bp.route("/<int:did>/propuesta", methods=["POST"])
def save_proposal(did):
    doc = _doc(did)
    if doc["status"] != "propuesta":
        abort(400, "Este documento ya no admite edición de la propuesta.")
    old = _proposal(doc)
    f = Form(request.form)
    header = {}
    for key, label, kind in HEADER_FIELDS:
        name = "h_" + key
        val = f.date(name, label, required=False) if kind == "date" else f.money(name, label, required=False, zero=True, signed=(key == "balance_c"))
        prev = old["header"].get(key, {})
        conf = prev.get("conf", "falta") if val == prev.get("value") else ("revisado" if val is not None else "falta")
        header[key] = {"value": val, "conf": conf, "alts": prev.get("alts", []) if conf == prev.get("conf") else []}
    txns = []
    n = min(request.form.get("t_n", type=int) or 0, 500)
    for i in range(n):
        if request.form.get(f"t{i}_del"):
            continue
        desc, dstr, astr = (request.form.get(f"t{i}_{k}", "").strip() for k in ("desc", "date", "amt"))
        if not (desc or dstr or astr):
            continue
        rf = Form({"date": dstr, "desc": desc, "amt": astr, "kind": request.form.get(f"t{i}_kind", "cargo"),
                   "mn": request.form.get(f"t{i}_msi_n", ""), "mo": request.form.get(f"t{i}_msi_of", "")})
        t = {"date": rf.date("date", "fecha"), "description": rf.text("desc", "descripción", maxlen=120),
             "amount_c": rf.money("amt", "importe"), "kind": rf.choice("kind", "tipo", ("cargo", "abono"))}
        mn = rf.integer("mn", "cuota", 1, 60, required=False)
        mo = rf.integer("mo", "total de cuotas", 1, 60, required=False)
        if (mn is None) != (mo is None) or (mn and mo and mn > mo):
            rf.errors.append("cuota MSI incompleta o mayor que el total")
        t["msi"] = {"n": mn, "of": mo} if mn and mo else None
        f.errors += [f"Fila {i + 1}: {e}" for e in rf.errors]
        prev = old["txns"][i] if i < len(old["txns"]) else None
        same = prev and all(prev.get(k) == t.get(k) for k in ("date", "description", "amount_c", "kind", "msi"))
        t["conf"] = prev["conf"] if same else "revisado"
        txns.append(t)
    if f.errors:
        for e in f.errors:
            flash(e, "error")
        return redirect(url_for("docs.detail", did=did))
    new = {**old, "header": header, "txns": txns}
    db = get_db()
    with db:
        db.execute("UPDATE documents SET proposal_json=? WHERE id=?", (json.dumps(new), did))
        audit("editar_propuesta_pdf", "documento", did, old={"movimientos": len(old["txns"])}, new={"movimientos": len(txns)})
    flash("Propuesta guardada; la comparación se actualizó. Aún no se ha modificado ningún registro.", "ok")
    return redirect(url_for("docs.detail", did=did))


@bp.route("/<int:did>/confirmar", methods=["POST"])
def confirm(did):
    doc = _doc(did)
    if doc["status"] != "propuesta":
        abort(400, "Este documento ya fue confirmado o no tiene propuesta.")
    db = get_db()
    card = db.execute("SELECT * FROM cards WHERE id=?", (doc["card_id"],)).fetchone()
    proposal = _proposal(doc)
    cmp_ = statement_match.compare(card, doc["period_cut"], proposal)
    if request.form.get("sig") != cmp_["signature"]:
        flash("Los registros cambiaron desde que abrió la comparación. Revísela de nuevo antes de confirmar.", "error")
        return redirect(url_for("docs.detail", did=did))

    def choose(it):
        return request.form.get(f"act_{it['idx']}", ""), request.form.get(f"link_{it['idx']}", type=int)
    with db:
        decisions, errors = reconcile(doc, card, proposal, cmp_, choose, bool(request.form.get("apply_header")))
        if errors:
            db.rollback()
    if errors:
        for e in errors:
            flash(e, "error")
        return redirect(url_for("docs.detail", did=did))
    flash(f"Conciliación confirmada: {len(decisions)} cambio(s) aplicado(s). Nada se eliminó.", "ok")
    return redirect(url_for("docs.detail", did=did))


def reconcile(doc, card, proposal, cmp_, choose, apply_header):
    """Aplica las decisiones sobre la comparación. `choose(item)` -> (acción, id_local_a_vincular).
    No abre ni confirma la transacción; devuelve (decisiones, errores) y el llamador revierte si hay errores."""
    db = get_db()
    did = doc["id"]
    allowed_links = {m["id"] for m in cmp_["only_local"]}
    for it in cmp_["items"]:
        allowed_links |= {c["id"] for c in it["candidates"]}
    decisions, errors, linked = [], [], set()
    ts = now_iso()
    for it in cmp_["items"]:
        act, link = choose(it)
        if not act:
            continue
        t, st = it["txn"], it["status"]
        ok = {"solo_pdf": ("agregar", "vincular"), "ambigua": ("vincular", "agregar"),
              "diferencia": ("corregir",)}.get(st, ())
        if it["type"] == "msi" and st == "solo_pdf":
            ok = ()
        if act not in ok:
            errors.append(f"Movimiento {it['idx'] + 1}: acción no permitida.")
            continue
        entry = {"idx": it["idx"], "action": act, "description": t["description"], "amount_c": t["amount_c"], "date": t["date"]}
        if act == "vincular":
            if link not in allowed_links or link in linked:
                errors.append(f"Movimiento {it['idx'] + 1}: elija un registro local válido para vincular.")
                continue
            linked.add(link)
            entry["local_id"] = link
        elif act == "agregar":
            kind, status = ("gasto", "confirmado") if t["kind"] == "cargo" else ("pago", "realizado")
            cur = db.execute(
                "INSERT INTO movements (card_id,kind,description,amount_c,date,status,payment_type,notes,source,"
                "document_id,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (card["id"], kind, t["description"], t["amount_c"], t["date"], status,
                 "otro" if kind == "pago" else None, f"Desde estado de cuenta PDF (corte {doc['period_cut']}), revisado.",
                 "pdf", did, ts, ts))
            entry["new_id"] = cur.lastrowid
            audit("crear_desde_pdf", kind, cur.lastrowid, new=entry)
        elif act == "corregir" and it["type"] == "msi":
            p = it["local"]
            n, of = t["msi"]["n"], t["msi"]["of"]
            new = {"applied": max(p["applied"], n), "n_installments": of,
                   "installment_c": p["installment_c"] if n == of else t["amount_c"]}
            db.execute("UPDATE msi_plans SET applied=?, n_installments=?, installment_c=?, updated_at=? WHERE id=?",
                       (new["applied"], new["n_installments"], new["installment_c"], ts, p["id"]))
            audit("corregir_desde_pdf", "msi", p["id"], old={k: p[k] for k in new}, new=new)
            entry["local_id"] = p["id"]
        elif act == "corregir":
            m = it["local"]
            new = {"amount_c": t["amount_c"], "date": t["date"],
                   "status": {"pendiente": "confirmado", "programado": "realizado"}.get(m["status"], m["status"])}
            db.execute("UPDATE movements SET amount_c=?, date=?, status=?, updated_at=? WHERE id=?",
                       (new["amount_c"], new["date"], new["status"], ts, m["id"]))
            audit("corregir_desde_pdf", m["kind"], m["id"], old={k: m[k] for k in new}, new=new)
            entry["local_id"] = m["id"]
        decisions.append(entry)

    if apply_header:
        h = {k: v["value"] for k, v in proposal["header"].items()}
        vals = {k: h.get(k) for k in ("due_date", "balance_c", "pay_no_interest_c", "min_payment_c")}
        if all(v is None for v in vals.values()):
            errors.append("El encabezado no tiene datos que aplicar.")
        else:
            ex = cmp_["existing_statement"]
            note = f"Desde PDF {doc['original_name']} (revisado)."
            if ex:
                new = {k: (v if v is not None else ex[k]) for k, v in vals.items()}
                db.execute("UPDATE statements SET due_date=?, balance_c=?, pay_no_interest_c=?, min_payment_c=?, "
                           "captured_date=? WHERE id=?", (*new.values(), dates.today().isoformat(), ex["id"]))
                audit("corregir_desde_pdf", "estado_cuenta", ex["id"], old={k: ex[k] for k in new}, new=new)
            else:
                cur = db.execute("INSERT INTO statements (card_id,cut_date,due_date,balance_c,pay_no_interest_c,"
                                 "min_payment_c,captured_date,notes) VALUES (?,?,?,?,?,?,?,?)",
                                 (card["id"], doc["period_cut"], *vals.values(), dates.today().isoformat(), note))
                audit("crear_desde_pdf", "estado_cuenta", cur.lastrowid, new=vals)
            decisions.append({"action": "aplicar_encabezado", "values": vals})
    if not errors:
        db.execute("INSERT INTO reconciliations (document_id,card_id,period_cut,decided_at,decisions_json) VALUES (?,?,?,?,?)",
                   (did, card["id"], doc["period_cut"], ts, json.dumps(decisions)))
        db.execute("UPDATE documents SET status='confirmado' WHERE id=?", (did,))
        audit("confirmar_conciliacion", "documento", did, new={"decisiones": len(decisions)})
    return decisions, errors
