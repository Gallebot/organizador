"""Asistente de registro en lenguaje natural: interpretar → borrador → confirmar."""
import json
import time
import uuid

import pytest

from app import ai, assistant, dates
from app.db import get_db, set_setting
from test_core import app, client, row_for, token  # noqa: F401  (fixtures compartidas)


@pytest.fixture()
def gemini(app, monkeypatch):
    """Simula Gemini: devuelve en orden las respuestas encoladas en `replies`."""
    monkeypatch.setenv("GEMINI_API_KEY", "clave-de-prueba-SECRETA")
    state = {"replies": [], "calls": []}

    def fake_post(url, headers, payload, timeout=60):
        state["calls"].append(payload)
        reply = state["replies"].pop(0)
        text = reply if isinstance(reply, str) else json.dumps(reply)
        return {"candidates": [{"content": {"parts": [{"text": text}]}}]}
    monkeypatch.setattr(ai, "_post", fake_post)
    with app.app_context():
        with get_db():
            set_setting("ai_enabled", "1")
            set_setting("ai_consent_at", "2026-10-01 10:00:00")
            get_db().execute("UPDATE cards SET last4='4321' WHERE alias='Luz'")
    return state


@pytest.fixture()
def headers(client):
    r = client.post("/api/v1/session", json={"password": "una-clave-larga-1"})
    return {"Authorization": "Bearer " + r.json["token"]}


def interpret(client, headers, text, previous=None):
    body = {"text": text, **({"previous_draft_id": previous} if previous else {})}
    return client.post("/api/v1/assistant/interpret", json=body, headers=headers)


def confirm(client, headers, did, body=None, key=None):
    return client.post(f"/api/v1/assistant/drafts/{did}/confirm", json=body or {},
                       headers={**headers, "Idempotency-Key": key or str(uuid.uuid4())})


def act(tipo, **kw):
    return {"tipo": tipo, **kw}


def test_expense_flow_creates_movement_only_after_confirm(app, client, gemini, headers):
    before = row_for(app, "Bruma Azul")["committed"]
    gemini["replies"].append({"intencion": "registrar", "acciones": [
        act("gasto", tarjeta="la Bruma", descripcion="Tienda Trébol", monto=350.5, categoria="Súper")]})
    r = interpret(client, headers, "agrega un gasto de 350.50 en la tienda Trébol con la Bruma")
    assert r.status_code == 200, r.json
    body = r.json
    assert body["kind"] == "acciones" and body["ready"] and not body["missing_card"]
    a = body["actions"][0]
    assert (a["type"], a["card_alias"], a["amount_c"], a["status"]) == ("gasto", "Bruma Azul", 35050, "confirmado")
    assert a["date"] == dates.today().isoformat() and "hoy" in a["summary"] and "¿Lo guardo?" in body["message"]
    assert row_for(app, "Bruma Azul")["committed"] == before  # el borrador no toca saldos

    key = str(uuid.uuid4())
    first = confirm(client, headers, body["draft_id"], key=key)
    retry = confirm(client, headers, body["draft_id"], key=key)
    assert first.status_code == retry.status_code == 201 and first.json == retry.json
    assert first.json["created"][0]["type"] == "gasto" and first.json["message"].startswith("Listo")
    assert row_for(app, "Bruma Azul")["committed"] == before + 35050
    with app.app_context():
        m = get_db().execute("SELECT * FROM movements WHERE id=?", (first.json["created"][0]["id"],)).fetchone()
        assert (m["source"], m["category"], m["description"]) == ("asistente", "Súper", "Tienda Trébol")
        assert get_db().execute("SELECT COUNT(*) FROM audit_log WHERE new_json LIKE '%iphone-asistente%'").fetchone()[0] == 1
    again = confirm(client, headers, body["draft_id"])
    assert again.status_code == 409 and again.json["error"]["code"] == "draft_used"


def test_msi_and_payment_in_one_request(app, client, gemini, headers):
    gemini["replies"].append({"intencion": "registrar", "acciones": [
        act("msi", tarjeta="Luz", descripcion="Almacén Sol de Tinta", monto=6000, meses=6, fecha="2026-10-01"),
        act("pago", tarjeta="Faro Cobre", monto=1500, tipo_pago="no_intereses", fecha="2099-01-05")]})
    body = interpret(client, headers, "compré tenis a 6 MSI de 6000 con la Luz y programa pago de 1500 a la Faro").json
    msi, pago = body["actions"]
    assert (msi["installments"], msi["installment_c"], msi["status"]) == (6, 100000, "activo")
    assert "6 cuotas de $1,000.00" in msi["summary"]
    assert (pago["status"], pago["payment_type"], pago["description"]) == ("programado", "no_intereses", "Pago Faro Cobre")
    before = row_for(app, "Luz")["msi_pending"]
    created = confirm(client, headers, body["draft_id"]).json["created"]
    assert [c["type"] for c in created] == ["msi", "pago"]
    assert row_for(app, "Luz")["msi_pending"] == before + 600000
    assert row_for(app, "Faro Cobre")["scheduled"] >= 150000


def test_missing_card_can_be_chosen_on_confirm(app, client, gemini, headers):
    gemini["replies"].append({"intencion": "registrar", "acciones": [act("gasto", descripcion="Gasolina", monto=800)]})
    body = interpret(client, headers, "gasté 800 en gasolina").json
    assert not body["ready"] and body["missing_card"] and body["actions"][0]["missing"] == ["tarjeta"]
    assert "Falta la tarjeta" in body["message"]
    incomplete = confirm(client, headers, body["draft_id"])
    assert incomplete.status_code == 422 and incomplete.json["error"]["code"] == "draft_incomplete"
    cid = row_for(app, "Ruta")["card"]["id"]
    ok = confirm(client, headers, body["draft_id"], {"card_id": cid})
    assert ok.status_code == 201 and "Ruta" in ok.json["message"]


def test_ambiguous_card_and_missing_amount_not_ready(app, client, gemini, headers):
    gemini["replies"].append({"intencion": "registrar", "acciones": [act("msi", tarjeta="la Red Órbita", monto=None, meses=3)]})
    body = interpret(client, headers, "compra a 3 meses con la red órbita").json
    a = body["actions"][0]
    assert set(a["missing"]) == {"tarjeta", "monto"} and not body["missing_card"]
    assert "varias tarjetas coinciden" in body["message"]


def test_correction_uses_previous_draft(app, client, gemini, headers):
    gemini["replies"] += [
        {"intencion": "registrar", "acciones": [act("gasto", tarjeta="Luz", descripcion="Cine", monto=240)]},
        {"intencion": "registrar", "acciones": [act("gasto", tarjeta="Ámbar", descripcion="Cine", monto=240)]},
    ]
    first = interpret(client, headers, "240 de cine con la luz").json
    second = interpret(client, headers, "no, con la Ámbar", previous=first["draft_id"]).json
    sent = json.dumps(gemini["calls"][1], ensure_ascii=False)
    assert "borrador_anterior" in sent and "Cine" in sent
    assert second["actions"][0]["card_alias"] == "Ámbar"
    assert confirm(client, headers, first["draft_id"]).json["error"]["code"] == "draft_used"
    assert confirm(client, headers, second["draft_id"]).status_code == 201


def test_privacy_only_aliases_reach_gemini_and_last4_resolves_locally(app, client, gemini, headers):
    gemini["replies"].append({"intencion": "registrar", "acciones": [act("gasto", tarjeta="terminación 4321", monto=99)]})
    body = interpret(client, headers, "99 pesos con la que termina en 4321, mi otra es 4111 1111 1111 1111").json
    assert body["actions"][0]["card_alias"] == "Luz"
    sent = json.dumps(gemini["calls"][0], ensure_ascii=False)
    for forbidden in ("4111", "Banco Mirador\"", "Red Órbita", "Tarjeta de compras del hogar.", "clave-de-prueba"):
        assert forbidden not in sent, forbidden
    assert "Mirador Verde" in sent and "responseSchema" in sent


def test_question_and_clarification(app, client, gemini, headers):
    gemini["replies"] += [{"intencion": "pregunta", "acciones": []}, "La Luz tiene $11,100.00 disponibles.",
                          {"intencion": "aclaracion", "mensaje": "¿Qué quieres registrar?", "acciones": []}]
    q = interpret(client, headers, "¿cuánto tengo disponible en la Luz?").json
    assert q["kind"] == "respuesta" and "disponibles" in q["message"] and q["draft_id"] is None
    c = interpret(client, headers, "hola").json
    assert c["kind"] == "aclaracion" and c["message"] == "¿Qué quieres registrar?"
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM assistant_drafts").fetchone()[0] == 0


def test_disabled_ai_bad_json_and_expired_draft(app, client, gemini, headers):
    gemini["replies"] += ["esto no es json", {"intencion": "registrar", "acciones": [act("gasto", tarjeta="Luz", monto=1)]}]
    bad = interpret(client, headers, "gasto de 1 con la luz")
    assert bad.status_code == 503 and bad.json["error"]["code"] == "ai_unavailable"
    did = interpret(client, headers, "gasto de 1 con la luz").json["draft_id"]
    with app.app_context():
        with get_db():
            get_db().execute("UPDATE assistant_drafts SET created_at=? WHERE id=?", (int(time.time()) - 3600, did))
    assert confirm(client, headers, did).json["error"]["code"] == "draft_expired"
    with app.app_context():
        with get_db():
            set_setting("ai_enabled", "0")
    off = interpret(client, headers, "gasto de 1")
    assert off.status_code == 503 and "desactivado" in off.json["error"]["message"]
    assert len(gemini["calls"]) == 2


def test_discard_and_auth(app, client, gemini, headers):
    gemini["replies"].append({"intencion": "registrar", "acciones": [act("gasto", tarjeta="Luz", monto=10)]})
    did = interpret(client, headers, "10 con la luz").json["draft_id"]
    r = client.post(f"/api/v1/assistant/drafts/{did}/discard", json={},
                    headers={**headers, "Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 200 and r.json == {"ok": True}
    assert confirm(client, headers, did).json["error"]["code"] == "draft_used"
    assert client.post("/api/v1/assistant/interpret", json={"text": "x"}).status_code == 401


def test_web_register_and_confirm(app, client, gemini):
    gemini["replies"].append({"intencion": "registrar", "acciones": [act("gasto", descripcion="Farmacia", monto=120)]})
    r = client.post("/asistente/registrar", data={"csrf": token(client, "/asistente/"), "text": "120 en farmacia"})
    assert r.status_code == 302 and "borrador=" in r.headers["Location"]
    page = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "Farmacia" in page and "falta: tarjeta" in page and 'name="card_id"' in page
    did = int(r.headers["Location"].split("borrador=")[1])
    cid = row_for(app, "Nácar")["card"]["id"]
    before = row_for(app, "Nácar")["committed"]
    r = client.post(f"/asistente/borrador/{did}/confirmar", data={"csrf": token(client, "/asistente/"), "card_id": str(cid)})
    assert r.status_code == 302
    assert row_for(app, "Nácar")["committed"] == before + 12000
    assert "Listo: guardé" in client.get("/asistente/").get_data(as_text=True)


def test_resolve_card_rules(app):
    with app.app_context():
        cards = get_db().execute("SELECT * FROM cards WHERE active=1").fetchall()
        alias = lambda m: (assistant.resolve_card(m, cards)[0] or {"alias": None})["alias"]  # noqa: E731
        assert alias("la luz") == "Luz" and alias("Luz") == "Luz"
        assert alias("contraluz") is None  # sin falsos positivos por subcadenas
        assert alias("la azul") == "Bruma Azul" and alias("mirador") == "Mirador Verde"
        assert alias("la de billetera nube") == "Billetera Nube" and alias("ámbar") == "Ámbar"
        assert assistant.resolve_card("la red órbita", cards) == (None, True)


def test_refund_is_saved_as_negative_adjustment(app, client, gemini, headers):
    before = row_for(app, "Bruma Azul")["committed"]
    gemini["replies"].append({"intencion": "registrar", "acciones": [
        act("reembolso", tarjeta="la Bruma", descripcion="Bazar Cometa", monto=350)]})
    r = interpret(client, headers, "me reembolsaron 350 de Bazar Cometa en la Bruma")
    a = r.json["actions"][0]
    assert (a["type"], a["amount_c"], a["ready"]) == ("reembolso", 35000, True) and "Reembolso" in a["summary"]
    assert row_for(app, "Bruma Azul")["committed"] == before
    done = confirm(client, headers, r.json["draft_id"])
    assert done.status_code == 201 and "un reembolso de $350.00 en Bazar Cometa" in done.json["message"]
    assert row_for(app, "Bruma Azul")["committed"] == before - 35000
    with app.app_context():
        m = get_db().execute("SELECT * FROM movements WHERE id=?", (done.json["created"][0]["id"],)).fetchone()
        assert (m["kind"], m["amount_c"], m["description"]) == ("ajuste", -35000, "Reembolso Bazar Cometa")


def test_muse_token_reads_and_uses_assistant_only(app, client, gemini, monkeypatch):
    import manage
    monkeypatch.setattr(manage, "create_app", lambda: app)
    printed = []
    monkeypatch.setattr("builtins.print", lambda *a: printed.append(" ".join(map(str, a))))
    assert manage.main(["manage.py", "muse-token"]) == 0
    muse = {"Authorization": "Bearer " + printed[-1].splitlines()[-1]}

    assert client.get("/api/v1/dashboard", headers=muse).status_code == 200
    assert client.get("/api/v1/recurring", headers=muse).status_code == 200
    denied = client.post("/api/v1/movements", json={}, headers={**muse, "Idempotency-Key": str(uuid.uuid4())})
    assert denied.status_code == 403
    assert client.delete("/api/v1/session", headers=muse).status_code == 403

    gemini["replies"].append({"intencion": "registrar", "acciones": [
        act("msi", tarjeta="la Bruma", descripcion="Almacén Sol de Tinta", monto=6000, meses=6)]})
    r = interpret(client, muse, "tenis de 6000 a 6 MSI con la Bruma en Almacén Sol de Tinta")
    assert r.json["actions"][0]["installment_c"] == 100000
    gemini["replies"].append({"intencion": "registrar", "acciones": [
        act("gasto", tarjeta="la Bruma", descripcion="Tienda Trébol", monto=50)]})
    g2 = interpret(client, muse, "50 en Tienda Trébol con la Bruma")
    assert confirm(client, muse, r.json["draft_id"]).status_code == 201
    created = confirm(client, muse, g2.json["draft_id"]).json["created"][0]["id"]
    with app.app_context():
        assert get_db().execute("SELECT source FROM movements WHERE id=?", (created,)).fetchone()[0] == "muse"

    assert manage.main(["manage.py", "muse-token", "revoke"]) == 0
    assert client.get("/api/v1/dashboard", headers=muse).status_code == 401
