"""Escenarios de iPhone sobre la misma base que usa la web."""
import re
import uuid

import pytest
from werkzeug.security import generate_password_hash

from app import create_app
from app.db import get_db, init_db, set_setting


@pytest.fixture()
def app(tmp_path):
    app = create_app({"DATABASE": str(tmp_path / "test.db"), "DATA_DIR": str(tmp_path),
                      "TESTING": True, "SECRET_KEY": "solo-pruebas"})
    with app.app_context():
        init_db()
        with get_db():
            set_setting("password_hash", generate_password_hash("mi-clave-segura"))
    return app


@pytest.fixture()
def client(app):
    return app.test_client()


def auth(client):
    response = client.post("/api/v1/session", json={"password": "mi-clave-segura", "device_name": "iPhone"})
    assert response.status_code == 200, response.json
    return {"Authorization": "Bearer " + response.json["token"]}


def post(client, path, data, headers):
    return client.post(path, json=data, headers={**headers, "Idempotency-Key": str(uuid.uuid4())})


def card_body():
    return {"alias": "Personal", "issuer": "Banco", "credit_limit_c": 100_000,
            "cut_rule": "day", "cut_day": 15, "due_rule": "day", "due_value": 28,
            "active": True, "color": "#0F766E"}


def movement_body(card_id, kind, amount, status):
    return {"card_id": card_id, "kind": kind, "description": "Prueba", "amount_c": amount,
            "date": "2026-09-26", "status": status,
            **({"payment_type": "parcial"} if kind == "pago" else {})}


def test_personal_financial_flow_and_idempotent_retry(app, client):
    headers = auth(client)
    card = post(client, "/api/v1/cards", card_body(), headers)
    assert card.status_code == 201
    card_id = card.json["id"]
    assert card.json["summary"]["committed_c"] == 0

    expense = movement_body(card_id, "gasto", 12_550, "confirmado")
    key = str(uuid.uuid4())
    request_headers = {**headers, "Idempotency-Key": key}
    first = client.post("/api/v1/movements", json=expense, headers=request_headers)
    retry = client.post("/api/v1/movements", json=expense, headers=request_headers)
    assert first.status_code == retry.status_code == 201
    assert first.json["id"] == retry.json["id"]

    scheduled = post(client, "/api/v1/movements", movement_body(card_id, "pago", 5_000, "programado"), headers)
    assert scheduled.status_code == 201
    dashboard = client.get("/api/v1/dashboard", headers=headers).json
    assert dashboard["totals"]["committed_c"] == 12_550
    assert isinstance(dashboard["totals"]["utilization_percent"], float)
    assert dashboard["totals"]["scheduled_payments_c"] == 5_000
    assert dashboard["totals"]["available_c"] == 87_450

    complete = post(client, f"/api/v1/payments/{scheduled.json['id']}/complete", {},
                    {**headers, "If-Match": f'"{scheduled.json["revision"]}"'})
    assert complete.status_code == 200
    assert complete.json["status"] == "realizado"
    dashboard = client.get("/api/v1/dashboard", headers=headers).json
    assert dashboard["totals"]["committed_c"] == 7_550
    assert dashboard["totals"]["scheduled_payments_c"] == 0
    assert len(client.get("/api/v1/movements?kind=gasto", headers=headers).json["items"]) == 1
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 4


def test_stale_iphone_edit_after_web_change_is_rejected(app, client):
    headers = auth(client)
    card = post(client, "/api/v1/cards", card_body(), headers).json
    web = app.test_client()
    page = web.get("/login")
    token = re.search(r'name="csrf" value="([0-9a-f]+)"', page.get_data(as_text=True)).group(1)
    assert web.post("/login", data={"csrf": token, "password": "mi-clave-segura"}).status_code == 302
    page = web.get(f"/tarjetas/{card['id']}/editar")
    csrf = re.search(r'name="csrf" value="([0-9a-f]+)"', page.get_data(as_text=True)).group(1)
    response = web.post(f"/tarjetas/{card['id']}/editar", data={
        "csrf": csrf, "alias": "Editada en web", "issuer": "Banco", "last4": "",
        "credit_limit": "1000", "cut_rule": "day", "cut_day": "15", "due_rule": "day",
        "due_value_day": "28", "due_value_offset": "28", "color": "#0F766E",
    })
    assert response.status_code == 302
    stale = client.patch(f"/api/v1/cards/{card['id']}", json=card_body(), headers={
        **headers, "If-Match": f'"{card["revision"]}"', "Idempotency-Key": str(uuid.uuid4())})
    assert stale.status_code == 409
    assert stale.json["error"]["code"] == "stale_record"
    latest = client.get(f"/api/v1/cards/{card['id']}", headers=headers).json
    assert latest["alias"] == "Editada en web"
    assert latest["revision"] > card["revision"]


def test_api_needs_bearer_and_password_change_expires_session(app, client):
    headers = auth(client)
    assert client.get("/api/v1/cards").status_code == 401
    assert client.post("/api/v1/cards", json=card_body(), headers={"Idempotency-Key": str(uuid.uuid4())}).status_code == 401
    with app.app_context():
        with get_db():
            set_setting("password_hash", generate_password_hash("nueva-clave-segura"))
    assert client.get("/api/v1/cards", headers=headers).status_code == 401


def test_rejects_invalid_financial_input_and_key_reuse(client):
    headers = auth(client)
    bad_card = {**card_body(), "last4": "1234567890123456"}
    assert post(client, "/api/v1/cards", bad_card, headers).status_code == 422
    card = post(client, "/api/v1/cards", card_body(), headers).json
    bad_amount = movement_body(card["id"], "gasto", -1, "confirmado")
    assert post(client, "/api/v1/movements", bad_amount, headers).status_code == 422
    request_headers = {**headers, "Idempotency-Key": str(uuid.uuid4())}
    assert client.post("/api/v1/movements", json=movement_body(card["id"], "gasto", 100, "confirmado"),
                       headers=request_headers).status_code == 201
    reused = client.post("/api/v1/movements", json=movement_body(card["id"], "gasto", 200, "confirmado"),
                         headers=request_headers)
    assert reused.status_code == 409
    assert reused.json["error"]["code"] == "idempotency_conflict"
