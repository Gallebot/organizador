import re
import uuid

from app import dates
from app.db import get_db
from tests.test_api import app, auth, card_body, client, post  # noqa: F401  (fixtures)


def test_recurring_budget_register_switches_card(app, client):
    h = auth(client)
    a = post(client, "/api/v1/cards", card_body(), h).json["id"]
    b = post(client, "/api/v1/cards", {**card_body(), "alias": "Otra"}, h).json["id"]
    r = post(client, "/api/v1/recurring", {"description": "Suscripción a Cine Prisma", "amount_c": 29_900, "day": 31, "card_id": a}, h)
    assert r.status_code == 201 and r.json["this_month"] is None
    rid = r.json["id"]
    budget = client.get("/api/v1/recurring", headers=h).json["budget"]
    assert budget["pending_c"] == 29_900 and budget["registered_c"] == 0

    today = dates.today().isoformat()
    reg = post(client, f"/api/v1/recurring/{rid}/register", {"card_id": b, "amount_c": 31_900, "date": today}, h)
    assert reg.status_code == 201
    assert reg.json["card_id"] == b and reg.json["this_month"]["amount_c"] == 31_900  # la tarjeta habitual cambió
    budget = client.get("/api/v1/recurring", headers=h).json["budget"]
    assert (budget["registered_c"], budget["pending_c"], budget["recurring_c"]) == (31_900, 0, 31_900)
    card_b = client.get(f"/api/v1/cards/{b}", headers=h).json
    assert card_b["summary"]["committed_c"] == 31_900  # el cargo sí suma al saldo

    assert client.delete(f"/api/v1/recurring/{rid}", headers={**h, "Idempotency-Key": str(uuid.uuid4())}).status_code == 200
    assert client.get(f"/api/v1/cards/{b}", headers=h).json["summary"]["committed_c"] == 31_900  # el gasto se conserva


def test_msi_history_and_advance(app, client):
    h = auth(client)
    cid = post(client, "/api/v1/cards", card_body(), h).json["id"]
    with app.app_context(), get_db() as db:
        for desc, applied, status in (("Tele", 1, "activo"), ("Bici", 3, "activo"), ("Sofá", 0, "cancelado")):
            db.execute("INSERT INTO msi_plans (card_id,description,total_c,purchase_date,n_installments,installment_c,"
                       "first_charge_date,applied,status,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,'x','x')",
                       (cid, desc, 30_000, "2026-01-10", 3, 10_000, "2026-02-15", applied, status))
    data = client.get("/api/v1/msi", headers=h).json
    states = {p["description"]: p["state"] for p in data["items"]}
    assert states == {"Tele": "activo", "Bici": "terminado", "Sofá": "cancelado"}
    tele = next(p for p in data["items"] if p["description"] == "Tele")
    assert (tele["paid_c"], tele["pending_c"], tele["end_date"]) == (10_000, 20_000, "2026-04-15")
    assert data["cycle_charge_c"] == 10_000

    adv = post(client, f"/api/v1/msi/{tele['id']}/advance", {}, h)
    assert adv.status_code == 200 and adv.json["applied"] == 2
    bici = next(p for p in data["items"] if p["description"] == "Bici")
    assert post(client, f"/api/v1/msi/{bici['id']}/advance", {}, h).status_code == 409


def test_web_pages(app, client):
    with app.app_context(), get_db() as db:
        db.execute("INSERT INTO cards (alias,issuer,due_value,created_at) VALUES ('T','B',20,'x')")
    from werkzeug.security import generate_password_hash
    from app.db import set_setting
    with app.app_context(), get_db():
        set_setting("password_hash", generate_password_hash("clave-web-123"))
    tok = lambda path: re.search(r'name="csrf" value="([0-9a-f]+)"', client.get(path).get_data(as_text=True)).group(1)
    client.post("/login", data={"csrf": tok("/login"), "password": "clave-web-123"})
    t = tok("/recurrentes")
    r = client.post("/recurrentes/nuevo", data={"csrf": t, "description": "Luz", "amount": "450", "day": "5", "card_id": ""})
    assert r.status_code == 302
    page = client.get("/recurrentes").get_data(as_text=True)
    assert "Luz" in page and "Registrar" in page
    with app.app_context():
        rid = get_db().execute("SELECT id FROM recurring_expenses").fetchone()[0]
        card = get_db().execute("SELECT id FROM cards").fetchone()[0]
    r = client.post(f"/recurrentes/{rid}/registrar", data={"csrf": t, "card_id": card, "amount": "480",
                                                            "date": dates.today().isoformat()})
    assert r.status_code == 302
    assert "480.00" in client.get("/recurrentes").get_data(as_text=True)
    assert "Histórico" in client.get("/msi").get_data(as_text=True)
    assert "Cargos registrados" in client.get(f"/recurrentes/{rid}/editar").get_data(as_text=True)
