"""Cargos que ya están en Gastos (p. ej. del Atajo) y proyectos: vincular sin duplicar."""
import uuid

from app import projects
from app.db import get_db
from test_assistant import act, confirm, gemini, headers, interpret  # noqa: F401
from test_core import app, client, token  # noqa: F401


def mutate(client, headers, method, path, body=None):
    return client.open(path, method=method, json=body, headers={**headers, "Idempotency-Key": uuid.uuid4().hex})


def shortcut_expense(client, headers, card, amount=25500, date="2026-11-02", desc="Hotel Centro"):
    r = mutate(client, headers, "POST", "/api/v1/movements",
               {"card_id": card, "kind": "gasto", "description": desc, "amount_c": amount, "date": date, "status": "confirmado"})
    assert r.status_code == 201, r.json
    return r.json["id"]


def setup(app):
    with app.app_context():
        with get_db() as db:
            pid = projects.save_project({"name": "Viaje a Puerto Lucero"})
            card = db.execute("SELECT id FROM cards WHERE alias='Bruma Azul'").fetchone()[0]
    return pid, card


def count(app, sql, *args):
    with app.app_context():
        return get_db().execute(sql, args).fetchone()[0]


def item_body(card, **pay):
    return {"description": "Hospedaje", "date": "2026-11-03", "split": [0],
            "payments": [{"method": "tarjeta", "card_id": card, "amount_c": 25500, **pay}]}


def test_link_existing_charge_no_duplicate_and_delete_keeps_it(app, client, headers):
    pid, card = setup(app)
    mid = shortcut_expense(client, headers, card)
    r = mutate(client, headers, "POST", f"/api/v1/projects/{pid}/items", item_body(card, movement_id=mid))
    assert r.status_code == 201, r.json
    assert count(app, "SELECT COUNT(*) FROM movements WHERE card_id=? AND amount_c=25500", card) == 1
    m = client.get(f"/api/v1/movements/{mid}", headers=headers).json
    assert m["project_name"] == "Viaje a Puerto Lucero" and m["description"] == "Hotel Centro" and m["date"] == "2026-11-02"
    mutate(client, headers, "DELETE", f"/api/v1/projects/{pid}/items/{r.json['saved_item_id']}")
    m = client.get(f"/api/v1/movements/{mid}", headers=headers).json  # el cargo del Atajo se conserva
    assert m["project_id"] is None and "Proyecto" not in (m["notes"] or "")


def test_ask_reports_candidates_then_create_or_use(app, client, headers):
    pid, card = setup(app)
    mid = shortcut_expense(client, headers, card)
    r = mutate(client, headers, "POST", f"/api/v1/projects/{pid}/items", {**item_body(card), "on_duplicate": "ask"})
    assert r.status_code == 409 and r.json["error"]["code"] == "possible_duplicate"
    assert [c["id"] for c in r.json["error"]["candidates"]] == [mid]
    assert count(app, "SELECT COUNT(*) FROM project_items") == 0
    far = mutate(client, headers, "POST", f"/api/v1/projects/{pid}/items",
                 {**item_body(card), "date": "2026-11-10", "on_duplicate": "ask"})
    assert far.status_code == 201  # a más de 3 días no se considera duplicado
    assert count(app, "SELECT COUNT(*) FROM movements WHERE card_id=? AND amount_c=25500", card) == 2


def test_charge_only_in_one_project(app, client, headers):
    pid, card = setup(app)
    mid = shortcut_expense(client, headers, card)
    with app.app_context():
        with get_db():
            other = projects.save_project({"name": "Boda"})
    assert mutate(client, headers, "POST", f"/api/v1/projects/{pid}/items", item_body(card, movement_id=mid)).status_code == 201
    r = mutate(client, headers, "POST", f"/api/v1/projects/{other}/items", item_body(card, movement_id=mid))
    assert r.status_code == 409


def test_web_from_expense_and_duplicate_prompt(app, client, headers):
    pid, card = setup(app)
    mid = shortcut_expense(client, headers, card)
    page = client.get("/gastos").get_data(as_text=True)
    assert f"/proyectos/desde-gasto/{mid}" in page
    assert "Viaje a Puerto Lucero" in client.get(f"/proyectos/desde-gasto/{mid}").get_data(as_text=True)
    form = client.get(f"/proyectos/{pid}/gastos/nuevo?movimiento={mid}").get_data(as_text=True)
    assert 'value="Hotel Centro"' in form and f'name="payment_movement" value="{mid}"' in form
    csrf = token(client, "/proyectos/")
    base = {"csrf": csrf, "description": "Hotel", "date": "2026-11-02", "split": "0",
            "payment_method": [f"c{card}", ""], "payment_amount": ["255.00", ""], "payment_movement": [str(mid), ""]}
    r = client.post(f"/proyectos/{pid}/gastos/nuevo?movimiento={mid}", data=base)
    assert r.status_code == 302
    assert count(app, "SELECT COUNT(*) FROM movements WHERE card_id=? AND amount_c=25500", card) == 1
    assert "Viaje a Puerto Lucero" in client.get("/gastos").get_data(as_text=True)
    # Otro cargo igual desde el proyecto (sin vincular): primero pregunta, luego crea si el usuario dice que es otra compra.
    mid2 = shortcut_expense(client, headers, card, desc="Otro hotel")
    new = {**base, "payment_movement": ["", ""]}
    r = client.post(f"/proyectos/{pid}/gastos/nuevo", data=new)
    assert r.status_code == 200 and "Posible duplicado" in r.get_data(as_text=True) and f"use:{mid2}" in r.get_data(as_text=True)
    r = client.post(f"/proyectos/{pid}/gastos/nuevo", data={**new, "dup_choice": f"use:{mid2}"})
    assert r.status_code == 302
    assert count(app, "SELECT COUNT(*) FROM movements WHERE card_id=? AND amount_c=25500", card) == 2
    r = client.post(f"/proyectos/{pid}/gastos/nuevo", data={**new, "dup_choice": "create"})
    assert r.status_code == 302
    assert count(app, "SELECT COUNT(*) FROM movements WHERE card_id=? AND amount_c=25500", card) == 3


def test_assistant_reuses_shortcut_charge(app, client, gemini, headers):
    pid, card = setup(app)
    mid = shortcut_expense(client, headers, card)
    gemini["replies"].append({"intencion": "registrar", "acciones": [act(
        "proyecto_gasto", proyecto="viaje a Puerto Lucero", descripcion="Hospedaje", monto=255, fecha="2026-11-03",
        pagos=[{"metodo": "tarjeta", "tarjeta": "la Bruma", "monto": 255}])]})
    r = interpret(client, headers, "agrega al viaje a Puerto Lucero los 255 del hotel con la Bruma")
    assert "cargo que ya tenías" in r.json["actions"][0]["summary"]
    assert confirm(client, headers, r.json["draft_id"]).status_code == 201
    assert count(app, "SELECT COUNT(*) FROM movements WHERE card_id=? AND amount_c=25500", card) == 1
    assert client.get(f"/api/v1/movements/{mid}", headers=headers).json["project_id"] == pid
