import json

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for

from . import ai, assistant, demo_ai
from .db import audit, get_db, get_setting, now_iso, set_setting
from .forms import Form

bp = Blueprint("ai", __name__, url_prefix="/asistente")


@bp.route("/")
def index():
    db = get_db()
    ranking = skipped = purchase = None
    monto = request.args.get("monto", "").strip()
    if monto:
        f = Form({"m": monto})
        cents = f.money("m", "El monto de la compra")
        if f.errors:
            flash(" ".join(f.errors), "error")
        else:
            ranking, skipped = ai.local_ranking(cents)
            purchase = {"monto_mxn": cents / 100, "descripcion": ai.scrub(request.args.get("desc"), 120)[0] or None}
    recs = db.execute("SELECT * FROM ai_recs ORDER BY id DESC LIMIT 20").fetchall()
    draft = None
    did = request.args.get("borrador", type=int)
    if did:
        try:
            row = assistant.load_draft(did)
            draft = assistant.reply(row["id"], json.loads(row["actions_json"]))
            draft["text"] = row["text"]
        except assistant.AssistantError as e:
            flash(e.message, "error")
    cards = db.execute("SELECT id, alias FROM cards WHERE active=1 ORDER BY alias").fetchall()
    demo = current_app.config["DEMO_MODE"]
    return render_template("assistant.html", enabled=ai.is_enabled(), has_key=bool(ai.api_key()), model=ai.model_name(),
                           draft=draft, cards=cards,
                           simulated=ai.is_simulated(), demo_example=demo_ai.EXAMPLE,
                           consent_at=session.get("demo_ai_consent_at") if demo else get_setting("ai_consent_at"),
                           ranking=ranking, skipped=skipped, purchase=purchase, monto=monto,
                           desc=request.args.get("desc", ""), recs=recs, json=json)


@bp.route("/consentimiento", methods=["POST"])
def consent():
    if current_app.config["DEMO_MODE"]:
        if ai.is_simulated():
            abort(403, "El asistente simulado funciona sin enviar datos a Gemini.")
        if request.form.get("action") != "enable":
            session.pop("demo_ai_consent_at", None)
            flash("Consentimiento revocado en esta sesión.", "ok")
        elif request.form.get("accept") == "1":
            session["demo_ai_consent_at"] = now_iso()
            flash("Gemini habilitado en esta sesión.", "ok")
        else:
            flash("Debe aceptar expresamente el envío de datos para habilitar Gemini.", "error")
        return redirect(url_for("ai.index"))

    db = get_db()
    if request.form.get("action") == "enable":
        if request.form.get("accept") != "1":
            flash("Debe aceptar expresamente el envío de datos para habilitar las recomendaciones.", "error")
            return redirect(url_for("ai.index"))
        with db:
            set_setting("ai_enabled", "1")
            set_setting("ai_consent_at", now_iso())
            audit("consentir_ia", "preferencia", None, new={"ai_enabled": True})
        flash("Recomendaciones habilitadas. Puede revocar el consentimiento cuando quiera.", "ok")
    else:
        with db:
            set_setting("ai_enabled", "0")
            db.execute("DELETE FROM settings WHERE key='ai_consent_at'")
            audit("revocar_ia", "preferencia", None, new={"ai_enabled": False})
        flash("Consentimiento revocado: no se enviarán más solicitudes a Gemini.", "ok")
    return redirect(url_for("ai.index"))


@bp.route("/preguntar", methods=["POST"])
def ask():
    if not ai.is_enabled():
        flash("Habilite primero las recomendaciones y acepte el envío de datos.", "error")
        return redirect(url_for("ai.index"))
    question, removed = ai.scrub(request.form.get("question"), 500)
    purchase = None
    if request.form.get("monto", "").strip():
        f = Form(request.form)
        cents = f.money("monto", "El monto de la compra")
        if f.errors:
            flash(" ".join(f.errors), "error")
            return redirect(url_for("ai.index"))
        desc, r2 = ai.scrub(request.form.get("desc"), 120)
        removed = removed or r2
        purchase = {"monto_mxn": cents / 100, "descripcion": desc or None}
        question = question or "¿Con qué tarjeta me conviene hacer esta compra?"
    if not question:
        flash("Escriba una pregunta o indique una compra propuesta.", "error")
        return redirect(url_for("ai.index"))
    ctx = ai.build_context(purchase)
    db = get_db()
    response = error = None
    used_model = ai.model_name()
    try:
        response, used_model = ai.ask_gemini(ctx, question)
    except ai.AIError as e:
        error = str(e)
    with db:
        db.execute("INSERT INTO ai_recs (ts,question,context_json,response,error,model) VALUES (?,?,?,?,?,?)",
                   (now_iso(), question, json.dumps(ctx, ensure_ascii=False), response, error, used_model))
    if removed:
        flash("Se omitieron de la consulta secuencias que parecían números de tarjeta.", "warn")
    if error:
        flash(f"{error} El cálculo local sigue disponible.", "error")
    return redirect(url_for("ai.index") + "#recs")


@bp.route("/<int:rid>/ignorar", methods=["POST"])
def ignore(rid):
    db = get_db()
    if not db.execute("SELECT 1 FROM ai_recs WHERE id=?", (rid,)).fetchone():
        abort(404)
    with db:
        db.execute("UPDATE ai_recs SET status='ignorada' WHERE id=?", (rid,))
    return redirect(url_for("ai.index") + "#recs")


# ---- Registro en lenguaje natural -------------------------------------------------------

@bp.route("/registrar", methods=["POST"])
def register():
    previous = request.form.get("previous", type=int)
    try:
        result = assistant.interpret(request.form.get("text", ""), previous)
    except assistant.AssistantError as e:
        flash(e.message, "error")
        return redirect(url_for("ai.index"))
    if result["kind"] != "acciones":
        flash(result["message"], "ok" if result["kind"] == "respuesta" else "warn")
        return redirect(url_for("ai.index") + ("#recs" if result["kind"] == "respuesta" else ""))
    return redirect(url_for("ai.index", borrador=result["draft_id"]))


@bp.route("/estado-de-cuenta", methods=["POST"])
def statement():
    up = request.files.get("file")
    if not up or not up.filename:
        flash("Seleccione un PDF o una foto del estado de cuenta.", "error")
        return redirect(url_for("ai.index"))
    try:
        result = assistant.read_statement(up.read(assistant.MAX_STATEMENT_BYTES + 1), up.filename[:200],
                                          request.form.get("card_id", type=int))
    except assistant.AssistantError as e:
        flash(e.message, "error")
        return redirect(url_for("ai.index"))
    if result["kind"] != "acciones":
        flash(result["message"], "warn")
        return redirect(url_for("ai.index"))
    return redirect(url_for("ai.index", borrador=result["draft_id"]))


@bp.route("/borrador/<int:did>/confirmar", methods=["POST"])
def draft_confirm(did):
    db = get_db()
    try:
        db.execute("BEGIN IMMEDIATE")
        result = assistant.confirm(did, request.form.get("card_id", type=int), origin="web-asistente")
        db.commit()
    except assistant.AssistantError as e:
        db.rollback()
        flash(e.message, "error")
        return redirect(url_for("ai.index", borrador=did) if e.code == "draft_incomplete" else url_for("ai.index"))
    flash(result["message"] + " Los saldos se recalcularon.", "warn" if result.get("review_path") else "ok")
    return redirect(result.get("review_path") or url_for("ai.index"))


@bp.route("/borrador/<int:did>/descartar", methods=["POST"])
def draft_discard(did):
    db = get_db()
    try:
        with db:
            assistant.discard(did)
        flash("Borrador descartado; no se guardó nada.", "ok")
    except assistant.AssistantError as e:
        flash(e.message, "error")
    return redirect(url_for("ai.index"))
