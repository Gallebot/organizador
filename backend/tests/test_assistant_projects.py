"""Asistente con proyectos y estados de cuenta leídos con IA; API de proyectos."""
import uuid

from app import projects
from app.db import get_db
from test_assistant import act, confirm, gemini, headers, interpret  # noqa: F401  (fixtures compartidas)
from test_core import app, client  # noqa: F401
from test_phase2 import make_pdf

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 200


def mutate(client, headers, method, path, body=None):
    return client.open(path, method=method, json=body, headers={**headers, "Idempotency-Key": uuid.uuid4().hex})


def card_id(app, alias):
    with app.app_context():
        return get_db().execute("SELECT id FROM cards WHERE alias=?", (alias,)).fetchone()["id"]


def test_split_math_is_exact():
    assert projects.split_amount(1000, [0, 3, 5]) == {0: 334, 3: 333, 5: 333}
    s = projects.summarize(
        [{"total_c": 900, "split": [0, 1, 2], "category": None, "payments": [{"method": "persona", "person_id": 1, "amount_c": 900}]},
         {"total_c": 300, "split": [0], "category": "Taxi", "payments": [{"method": "efectivo", "amount_c": 300}]}],
        [{"id": 1, "name": "Persona A"}, {"id": 2, "name": "Persona B"}], [{"person_id": 2, "amount_c": 100}])
    by = {b["name"]: b["net_c"] for b in s["balances"]}
    assert by == {"Persona A": 600, "Persona B": -200}  # le debo 600 a Persona A; Persona B me debe 300 y ya me dio 100
    assert s["my_share_c"] == 600 and s["paid_by_me_c"] == 300 and s["total_c"] == 1200


def test_api_project_flow(app, client, headers):
    r = mutate(client, headers, "POST", "/api/v1/projects", {"name": "Viaje a Puerto Lucero", "budget_c": 100000, "people": ["Persona A"]})
    assert r.status_code == 201, r.json
    pid, persona_a = r.json["id"], r.json["people"][0]["id"]
    oro = card_id(app, "Bruma Azul")
    item = {"description": "Hospedaje", "date": "2026-11-02", "split": [0, persona_a],
            "payments": [{"method": "tarjeta", "card_id": oro, "amount_c": 25500}, {"method": "efectivo", "amount_c": 10000}]}
    r = mutate(client, headers, "POST", f"/api/v1/projects/{pid}/items", item)
    assert r.status_code == 201, r.json
    s = r.json["summary"]
    assert s["total_c"] == 35500 and s["cash_c"] == 10000 and s["by_card"] == [{"name": "Bruma Azul", "amount_c": 25500}]
    assert s["my_share_c"] == 17750 and s["budget_left_c"] == 100000 - 17750
    assert s["balances"][0]["net_c"] == -17750  # Persona A me debe su mitad
    iid = r.json["items"][0]["id"]
    with app.app_context():
        mov = get_db().execute("SELECT * FROM movements WHERE source='proyecto'").fetchone()
        assert mov["card_id"] == oro and mov["amount_c"] == 25500
    item["payments"][0]["amount_c"] = 30000
    r = mutate(client, headers, "PATCH", f"/api/v1/projects/{pid}/items/{iid}", item)
    assert r.status_code == 200 and r.json["summary"]["total_c"] == 40000
    with app.app_context():
        assert get_db().execute("SELECT amount_c FROM movements WHERE id=?", (mov["id"],)).fetchone()[0] == 30000
    r = client.put(f"/api/v1/projects/{pid}/items/{iid}/receipt", data=JPEG, headers=headers, content_type="image/jpeg")
    assert r.status_code == 200 and r.json["items"][0]["has_receipt"]
    assert client.get(f"/api/v1/projects/{pid}/items/{iid}/receipt", headers=headers).data == JPEG
    bad = client.put(f"/api/v1/projects/{pid}/items/{iid}/receipt", data=b"not an image", headers=headers)
    assert bad.status_code == 422
    r = mutate(client, headers, "POST", f"/api/v1/projects/{pid}/settlements",
               {"person_id": persona_a, "amount_c": 20000, "date": "2026-11-05"})
    assert r.status_code == 201 and r.json["summary"]["balances"][0]["net_c"] == 0
    assert mutate(client, headers, "DELETE", f"/api/v1/projects/{pid}/items/{iid}").status_code == 200
    with app.app_context():
        assert not get_db().execute("SELECT 1 FROM movements WHERE id=?", (mov["id"],)).fetchone()
    assert mutate(client, headers, "DELETE", f"/api/v1/projects/{pid}").status_code == 200
    assert client.get(f"/api/v1/projects/{pid}", headers=headers).status_code == 404


def test_assistant_project_expense_split_payment(app, client, gemini, headers):
    with app.app_context():
        with get_db():
            pid = projects.save_project({"name": "Viaje a Puerto Lucero"})
            projects.add_person(pid, "Persona A")
    gemini["replies"].append({"intencion": "registrar", "acciones": [act(
        "proyecto_gasto", proyecto="el viaje a Puerto Lucero", descripcion="Hospedaje", monto=355, compartido="todos",
        pagos=[{"metodo": "tarjeta", "tarjeta": "la Bruma", "monto": 255}, {"metodo": "efectivo", "monto": None}])]})
    r = interpret(client, headers, "agrega al viaje a Puerto Lucero 355 de hospedaje, 255 con la Bruma y lo demás en efectivo")
    assert r.status_code == 200 and r.json["ready"], r.json
    assert r.json["actions"][0]["project_name"] == "Viaje a Puerto Lucero"
    assert "Bruma Azul $255.00 + efectivo $100.00" in r.json["actions"][0]["summary"]
    assert "proyectos_activos" in gemini["calls"][0]["contents"][0]["parts"][0]["text"]
    c = confirm(client, headers, r.json["draft_id"])
    assert c.status_code == 201, c.json
    with app.app_context():
        d = projects.detail(pid)
        assert d["summary"]["total_c"] == 35500 and d["summary"]["my_share_c"] == 17750
        assert d["items"][0]["split"] == [0, d["people"][0]["id"]]


def test_assistant_new_project_and_expense_paid_by_friend(app, client, gemini, headers):
    gemini["replies"].append({"intencion": "registrar", "acciones": [
        act("proyecto_nuevo", nombre="Viaje a Villa Bruma", presupuesto=8000, personas=["Persona B"]),
        act("proyecto_gasto", proyecto="Villa Bruma", descripcion="Cena", monto=600, compartido="todos",
            pagos=[{"metodo": "persona", "persona": "Persona B", "monto": 600}])]})
    r = interpret(client, headers, "nuevo viaje a Villa Bruma con 8000 de presupuesto con Persona B; Persona B pagó la cena de 600")
    assert r.json["ready"], r.json
    assert confirm(client, headers, r.json["draft_id"]).status_code == 201
    with app.app_context():
        d = projects.detail(get_db().execute("SELECT id FROM projects").fetchone()[0])
        assert d["project"]["budget_c"] == 800000
        assert d["summary"]["balances"][0]["net_c"] == 30000  # le debo 300 a Persona B


def test_assistant_project_missing_card_asks_and_fills(app, client, gemini, headers):
    with app.app_context():
        with get_db():
            projects.save_project({"name": "Boda"})
    gemini["replies"].append({"intencion": "registrar", "acciones": [act(
        "proyecto_gasto", proyecto="boda", descripcion="Flores", monto=900, pagos=[{"metodo": "tarjeta", "tarjeta": None}])]})
    r = interpret(client, headers, "900 de flores para la boda con tarjeta")
    assert r.json["missing_card"] and r.json["actions"][0]["missing"] == ["tarjeta"]
    c = confirm(client, headers, r.json["draft_id"], {"card_id": card_id(app, "Nácar")})
    assert c.status_code == 201, c.json


STATEMENT = {"tarjeta": "Bruma Azul", "ultimos_digitos": None, "fecha_corte": "2026-11-01", "fecha_limite": "2026-11-21",
             "saldo_corte": 1234.5, "pago_no_intereses": 1234.5, "pago_minimo": 200,
             "movimientos": [{"fecha": "2026-10-20", "descripcion": "Cine Prisma", "monto": 300, "tipo": "cargo"},
                             {"fecha": "2026-10-22", "descripcion": "Pago recibido", "monto": 500, "tipo": "abono"}]}


def test_statement_pdf_sends_text_and_applies(app, client, gemini, headers):
    gemini["replies"].append(STATEMENT)
    pdf = make_pdf(["Estado de cuenta Bruma Azul", "Tarjeta 0000 0000 0000 0000", "Fecha de corte 01/11/2026",
                    "20/10/2026 CINE PRISMA 300.00", "22/10/2026 PAGO RECIBIDO 500.00-"])
    r = client.post("/api/v1/assistant/statement?filename=oct.pdf", data=pdf, headers=headers,
                    content_type="application/pdf")
    assert r.status_code == 200, r.json
    call = gemini["calls"][0]["contents"][0]["parts"]
    assert len(call) == 1 and "0000 0000 0000 0000" not in call[0]["text"]  # sólo texto, sin número de tarjeta
    a = r.json["actions"][0]
    assert a["type"] == "estado_cuenta" and a["card_alias"] == "Bruma Azul" and a["statement"]["n_new"] == 2
    c = confirm(client, headers, r.json["draft_id"])
    assert c.status_code == 201, c.json
    assert "agregué 2" in c.json["message"] and "review_path" not in c.json
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM movements WHERE source='pdf'").fetchone()[0] == 2
        st = db.execute("SELECT * FROM statements WHERE cut_date='2026-11-01'").fetchone()
        assert st["balance_c"] == 123450 and st["min_payment_c"] == 20000
        assert db.execute("SELECT status FROM documents").fetchone()[0] == "confirmado"
    gemini["replies"].append(STATEMENT)
    again = client.post("/api/v1/assistant/statement", data=pdf, headers=headers)
    assert confirm(client, headers, again.json["draft_id"]).status_code == 409  # mismo archivo, misma tarjeta


def test_statement_photo_unknown_card_then_choose(app, client, gemini, headers):
    gemini["replies"].append({**STATEMENT, "tarjeta": "Banco desconocido"})
    r = client.post("/api/v1/assistant/statement", data=JPEG, headers=headers, content_type="image/jpeg")
    assert r.status_code == 200 and r.json["missing_card"], r.json
    assert gemini["calls"][0]["contents"][0]["parts"][0]["inline_data"]["mime_type"] == "image/jpeg"
    c = confirm(client, headers, r.json["draft_id"], {"card_id": card_id(app, "Nácar")})
    assert c.status_code == 201, c.json


def test_statement_with_doubtful_rows_left_for_review(app, client, gemini, headers):
    nacar = card_id(app, "Nácar")
    with app.app_context():
        with get_db() as db:
            for _ in range(2):  # dos gastos iguales: el cargo del estado de cuenta queda ambiguo
                db.execute("INSERT INTO movements (card_id,kind,description,amount_c,date,status,created_at,updated_at) "
                           "VALUES (?,'gasto','Cine',30000,'2026-10-20','confirmado','x','x')", (nacar,))
    gemini["replies"].append(STATEMENT)
    r = client.post(f"/api/v1/assistant/statement?card_id={nacar}", data=JPEG, headers=headers)
    assert r.json["actions"][0]["statement"]["n_review"] == 1
    c = confirm(client, headers, r.json["draft_id"])
    assert c.status_code == 201 and c.json["review_path"].startswith("/documentos/")
    with app.app_context():
        assert get_db().execute("SELECT status FROM documents").fetchone()[0] == "propuesta"


def test_statement_rejects_other_files(app, client, gemini, headers):
    r = client.post("/api/v1/assistant/statement", data=b"hola", headers=headers)
    assert r.status_code == 422 and not gemini["calls"]


def test_discard_statement_removes_file(app, client, gemini, headers):
    gemini["replies"].append(STATEMENT)
    r = client.post("/api/v1/assistant/statement", data=JPEG, headers=headers)
    with app.app_context():
        from app import uploads
        files = list(uploads.folder().glob("edocta_*"))
        assert len(files) == 1
        key = {**headers, "Idempotency-Key": uuid.uuid4().hex}
        assert client.post(f"/api/v1/assistant/drafts/{r.json['draft_id']}/discard", json={}, headers=key).status_code == 200
        assert not files[0].exists()
