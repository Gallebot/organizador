import io

import pytest

from app import projects, uploads
from app.db import get_db
from tests.test_core import app, client, token


def post(client, path, **data):
    return client.post(path, data={"csrf": token(client), **data}, follow_redirects=True)


def create_project(app, client, people="Persona A, Persona B"):
    page = post(client, "/proyectos/nuevo", name="Viaje a Puerto Lucero", start_date="2026-11-01",
                end_date="2026-11-05", budget="1000", notes="Vacaciones", people=people)
    assert page.status_code == 200
    with app.app_context():
        return get_db().execute("SELECT id FROM projects").fetchone()[0]


def card_id(app):
    with app.app_context():
        return get_db().execute("SELECT id FROM cards WHERE active=1 ORDER BY id").fetchone()[0]


def add_item(client, pid, **changes):
    values = dict(description="Comida", date="2026-11-02", category="Comida", notes="",
                  payment_method=["efectivo", "", "", ""], payment_amount=["200", "", "", ""], split=["0"])
    return post(client, f"/proyectos/{pid}/gastos/nuevo", **(values | changes))


def test_create_project_with_people(app, client):
    pid = create_project(app, client)
    with app.app_context():
        d = projects.detail(pid)
        assert [p["name"] for p in d["people"]] == ["Persona A", "Persona B"]
        assert d["project"]["budget_c"] == 100000
    page = client.get("/proyectos/").get_data(as_text=True)
    assert "Viaje a Puerto Lucero" in page and "Te quedan $1,000.00" in page
    assert "Editar proyecto" not in page


def test_card_cash_edit_and_delete_item(app, client):
    pid = create_project(app, client)
    cid = card_id(app)
    page = add_item(client, pid, payment_method=[f"c{cid}", "efectivo", "", ""],
                    payment_amount=["255", "100", "", ""])
    assert page.status_code == 200
    with app.app_context():
        item = projects.detail(pid)["items"][0]
        mid = item["payments"][0]["movement_id"]
        move = get_db().execute("SELECT * FROM movements WHERE id=?", (mid,)).fetchone()
        assert (move["source"], move["amount_c"], move["card_id"]) == ("proyecto", 25500, cid)
        assert item["total_c"] == 35500
    iid = item["id"]
    edit = client.get(f"/proyectos/{pid}/gastos/{iid}/editar").get_data(as_text=True)
    assert 'value="255.00"' in edit and edit.count('name="payment_method"') == 4
    post(client, f"/proyectos/{pid}/gastos/{iid}/editar", description="Cena", date="2026-11-03",
         category="Comida", payment_method=[f"c{cid}", "efectivo"], payment_amount=["300", "100"], split=["0"])
    with app.app_context():
        updated = projects.detail(pid)["items"][0]
        assert updated["payments"][0]["movement_id"] == mid
        assert get_db().execute("SELECT amount_c FROM movements WHERE id=?", (mid,)).fetchone()[0] == 30000
        assert get_db().execute("SELECT COUNT(*) FROM movements WHERE source='proyecto'").fetchone()[0] == 1
    post(client, f"/proyectos/{pid}/gastos/{iid}/eliminar")
    with app.app_context():
        assert not projects.detail(pid)["items"]
        assert get_db().execute("SELECT 1 FROM movements WHERE id=?", (mid,)).fetchone() is None


def test_person_paid_balance_and_settlement(app, client):
    pid = create_project(app, client, people="Persona A")
    with app.app_context():
        person = projects.people_of(pid)[0]["id"]
    page = add_item(client, pid, payment_method=[f"p{person}"], payment_amount=["200"], split=["0", str(person)])
    assert "Le debes $100.00 a Persona A" in page.get_data(as_text=True)
    page = post(client, f"/proyectos/{pid}/reembolsos", person_id=str(person), amount="100",
                direction="le_pague", date="2026-11-03", notes="Transferencia")
    assert "A mano" in page.get_data(as_text=True)
    with app.app_context():
        d = projects.detail(pid)
        assert d["summary"]["balances"][0]["net_c"] == 0
        settlement = d["settlements"][0]
        assert settlement["amount_c"] == -10000
    post(client, f"/proyectos/{pid}/reembolsos/{settlement['id']}/eliminar")
    page = post(client, f"/proyectos/{pid}/reembolsos", person_id=str(person), amount="25",
                direction="me_pago", date="2026-11-03")
    assert "Le debes $125.00 a Persona A" in page.get_data(as_text=True)


def test_delete_project_keeps_card_charge(app, client):
    pid = create_project(app, client)
    add_item(client, pid, payment_method=[f"c{card_id(app)}"], payment_amount=["255"])
    with app.app_context():
        mid = projects.detail(pid)["items"][0]["payments"][0]["movement_id"]
    page = post(client, f"/proyectos/{pid}/eliminar")
    assert page.status_code == 200
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone() is None
        assert db.execute("SELECT amount_c FROM movements WHERE id=?", (mid,)).fetchone()[0] == 25500


def test_invalid_ticket_saves_nothing(app, client):
    pid = create_project(app, client)
    page = add_item(client, pid, payment_method=[f"c{card_id(app)}"], payment_amount=["255"],
                    receipt=(io.BytesIO(b"%PDF-1.4 fake"), "ticket.jpg"))
    assert "imagen" in page.get_data(as_text=True)
    with app.app_context():
        assert projects.detail(pid)["items"] == []
        assert get_db().execute("SELECT 1 FROM movements WHERE source='proyecto'").fetchone() is None
        assert list(uploads.folder().iterdir()) == []


def test_project_edit_validation_and_people(app, client):
    pid = create_project(app, client, people="Persona A")
    assert client.get(f"/proyectos/{pid}/editar").status_code == 200
    page = post(client, f"/proyectos/{pid}/editar", name="Viaje terminado", status="cerrado",
                budget="0", start_date="2026-11-05", end_date="2026-11-01")
    assert "anterior" in page.get_data(as_text=True)
    with app.app_context():
        assert projects.get_project(pid)["name"] == "Viaje a Puerto Lucero"
    post(client, f"/proyectos/{pid}/editar", name="Viaje terminado", status="cerrado", budget="0")
    post(client, f"/proyectos/{pid}/personas", name="Persona B")
    with app.app_context():
        assert projects.get_project(pid)["status"] == "cerrado"
        assert projects.get_project(pid)["budget_c"] == 0
        person = projects.people_of(pid)[-1]["id"]
    post(client, f"/proyectos/{pid}/personas/{person}/eliminar")
    with app.app_context():
        assert [p["name"] for p in projects.people_of(pid)] == ["Persona A"]
    page = post(client, "/proyectos/nuevo", name="Duplicado", people="Persona A, persona a")
    assert "ya está" in page.get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 1


@pytest.mark.parametrize("path,method", [
    ("/proyectos/0/editar", "get"), ("/proyectos/0/editar", "post"),
    ("/proyectos/999", "get"), ("/proyectos/999/editar", "get"),
    ("/proyectos/999/gastos/nuevo", "get"), ("/proyectos/999/eliminar", "post"),
    ("/proyectos/999/gastos/999/eliminar", "post"), ("/proyectos/999/personas", "post"),
    ("/proyectos/999/reembolsos/999/eliminar", "post"),
])
def test_missing_resources_are_404(client, path, method):
    response = client.get(path) if method == "get" else client.post(path, data={"csrf": token(client)})
    assert response.status_code == 404


def test_ticket_lifecycle_and_project_isolation(app, client):
    pid = create_project(app, client)
    image = b"\x89PNG\r\n\x1a\nfirst"
    add_item(client, pid, receipt=(io.BytesIO(image), "ticket.png"))
    with app.app_context():
        item = projects.detail(pid)["items"][0]
        receipt = item["receipt"]
        assert uploads.path(receipt).read_bytes() == image
        with get_db():
            other = projects.save_project({"name": "Otro"})
    iid = item["id"]
    url = f"/proyectos/{pid}/gastos/{iid}/ticket"
    with client.get(url) as response:
        assert response.data == image and response.mimetype == "image/png"
        assert "inline" in response.headers["Content-Disposition"]
    assert app.test_client().get(url).status_code == 302
    for suffix in ("ticket", "editar"):
        assert client.get(f"/proyectos/{other}/gastos/{iid}/{suffix}").status_code == 404
    assert client.post(f"/proyectos/{other}/gastos/{iid}/eliminar", data={"csrf": token(client)}).status_code == 404
    post(client, f"/proyectos/{pid}/gastos/{iid}/editar", description="Cena", date="2026-11-02",
         payment_method=["efectivo"], payment_amount=["250"], split=["0"],
         receipt=(io.BytesIO(b"\xff\xd8\xffsecond"), "ticket.jpg"))
    with app.app_context():
        assert not uploads.path(receipt).exists()
        receipt = projects.detail(pid)["items"][0]["receipt"]
    post(client, url + "/eliminar")
    with app.app_context():
        assert not uploads.path(receipt).exists()
        assert projects.detail(pid)["items"][0]["receipt"] is None
    assert client.get(url).status_code == 404


def test_ticket_transaction_failure_keeps_old_file_and_values(app, client, monkeypatch):
    pid = create_project(app, client)
    add_item(client, pid, receipt=(io.BytesIO(b"\xff\xd8\xffold"), "ticket.jpg"))
    with app.app_context():
        old = projects.detail(pid)["items"][0]
    original = projects.set_receipt

    def fail_after_update(*args):
        original(*args)
        raise projects.ProjectError("No se pudo guardar el ticket.")

    monkeypatch.setattr(projects, "set_receipt", fail_after_update)
    page = post(client, f"/proyectos/{pid}/gastos/{old['id']}/editar", description="Otra cena", date="2026-11-02",
                payment_method=[f"c{card_id(app)}"], payment_amount=["999"], split=["0"],
                receipt=(io.BytesIO(b"\xff\xd8\xffnew"), "ticket.jpg"))
    assert "No se pudo guardar" in page.get_data(as_text=True)
    with app.app_context():
        item = projects.detail(pid)["items"][0]
        assert (item["description"], item["total_c"], item["receipt"]) == ("Comida", 20000, old["receipt"])
        assert [p.name for p in uploads.folder().iterdir()] == [old["receipt"]]
        assert get_db().execute("SELECT 1 FROM movements WHERE source='proyecto'").fetchone() is None


def test_large_ticket_and_bad_money_are_rejected(app, client, monkeypatch):
    pid = create_project(app, client)
    monkeypatch.setattr(uploads, "MAX_IMAGE_BYTES", 12)
    page = add_item(client, pid, receipt=(io.BytesIO(b"\x89PNG\r\n\x1a\nlarge ticket"), "ticket.png"))
    assert "exceder" in page.get_data(as_text=True)
    for changes in ({"payment_amount": ["-3"]}, {"payment_amount": ["1.001"]},
                    {"payment_method": ["c9999"]}, {"date": "2026-02-30"}, {"split": []}):
        assert 'class="flash error"' in add_item(client, pid, **changes).get_data(as_text=True)
    with app.app_context():
        assert projects.detail(pid)["items"] == []
        assert list(uploads.folder().iterdir()) == []


def test_many_payment_rows_and_archived_card_are_preserved(app, client):
    pid = create_project(app, client)
    cid = card_id(app)
    with app.app_context():
        with get_db():
            iid = projects.save_item(pid, {"description": "Varios pagos", "date": "2026-11-02"},
                                     [{"method": "tarjeta", "card_id": cid, "amount_c": 1000}] * 5, [0])
            get_db().execute("UPDATE cards SET active=0 WHERE id=?", (cid,))
    page = client.get(f"/proyectos/{pid}/gastos/{iid}/editar").get_data(as_text=True)
    assert page.count('name="payment_method"') == 6
    assert page.count('value="10.00"') == 5
    assert "(archivada)" in page
    post(client, f"/proyectos/{pid}/gastos/{iid}/editar", description="Varios pagos", date="2026-11-02",
         payment_method=[f"c{cid}"] * 5 + [""], payment_amount=["10"] * 5 + [""], split=["0"])
    with app.app_context():
        assert projects.detail(pid)["items"][0]["total_c"] == 5000


@pytest.mark.parametrize("delete_project", [False, True])
def test_deletion_removes_ticket_after_commit(app, client, monkeypatch, delete_project):
    pid = create_project(app, client)
    add_item(client, pid, receipt=(io.BytesIO(b"\xff\xd8\xffticket"), "ticket.jpg"))
    with app.app_context():
        item = projects.detail(pid)["items"][0]
    remove = uploads.remove

    def check_commit(name):
        if name:
            assert not get_db().in_transaction
            assert get_db().execute("SELECT 1 FROM project_items WHERE id=?", (item["id"],)).fetchone() is None
        remove(name)

    monkeypatch.setattr(uploads, "remove", check_commit)
    path = f"/proyectos/{pid}/eliminar" if delete_project else f"/proyectos/{pid}/gastos/{item['id']}/eliminar"
    assert post(client, path).status_code == 200
    with app.app_context():
        assert not uploads.path(item["receipt"]).exists()


def test_new_form_defaults_and_over_budget(app, client):
    pid = create_project(app, client)
    page = client.get(f"/proyectos/{pid}/gastos/nuevo").get_data(as_text=True)
    assert 'enctype="multipart/form-data"' in page and 'accept="image/*"' in page
    assert 'value="2026-11-01"' in page
    assert page.count('name="payment_method"') == 4
    assert page.count(' checked>') == 3
    assert client.post(f"/proyectos/{pid}/personas", data={"name": "Sin CSRF"}).status_code == 400
    add_item(client, pid, payment_amount=["1200"])
    page = client.get(f"/proyectos/{pid}").get_data(as_text=True)
    assert "Te pasaste por $200.00" in page
    assert "Te pasaste por $200.00" in client.get("/proyectos/").get_data(as_text=True)
