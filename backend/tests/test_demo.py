import sqlite3
from contextlib import closing
from io import BytesIO
from urllib.parse import parse_qs, urlsplit

import pytest
from werkzeug.security import check_password_hash

from app import ai, create_app
from app.db import get_db, get_setting
from app.demo import RESET_SECONDS
from app.demo_ai import EXAMPLE, MODEL
from manage import main
from test_core import token


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "1")
    for key in ("DEMO_USERNAME", "DEMO_PASSWORD", "GEMINI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    return create_app({"TESTING": True})


def login(app, username="demo", password="demo1234"):
    client = app.test_client()
    response = client.post("/login", data={"csrf": token(client, "/login"),
                                           "username": username, "password": password})
    assert response.status_code == 302
    with client.session_transaction() as data:
        assert data["user"] == username
    return client


@pytest.mark.parametrize("secure", [False, True])
def test_demo_security_headers_and_cookie(monkeypatch, secure):
    monkeypatch.setenv("DEMO_MODE", "1")
    monkeypatch.setenv("ORGANIZADOR_COOKIE_SECURE", "1" if secure else "0")
    app = create_app({"TESTING": True})
    client = app.test_client()
    response = client.get("/login")

    assert response.status_code == 200
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"].split("; ")
    cookie = client.get_cookie(app.config["SESSION_COOKIE_NAME"])
    assert cookie is not None
    assert cookie.http_only and cookie.same_site == "Lax"
    assert cookie.secure is secure
    assert "Partitioned" not in response.headers["Set-Cookie"]


def test_starts_with_separate_fictitious_data(app, tmp_path, monkeypatch):
    private_db = tmp_path / "organizador.db"
    with closing(sqlite3.connect(private_db)) as private:
        private.execute("CREATE TABLE private_data (value TEXT)")
    monkeypatch.setenv("ORGANIZADOR_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DEMO_USERNAME", "visita")
    monkeypatch.setenv("DEMO_PASSWORD", "ficticia1234")
    restarted = create_app({"TESTING": True})
    assert restarted.config["DATABASE"] not in {app.config["DATABASE"], str(private_db)}
    with restarted.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM cards").fetchone()[0] == 8
        assert db.execute("SELECT COUNT(*) FROM movements WHERE kind='pago'").fetchone()[0] == 6
        assert db.execute("SELECT COUNT(*) FROM msi_plans").fetchone()[0] == 3
        assert db.execute("SELECT name FROM projects").fetchone()[0] == "Viaje a Puerto Lucero"
        assert get_setting("demo_user") == "visita"
        assert check_password_hash(get_setting("password_hash"), "ficticia1234")
    with closing(sqlite3.connect(private_db)) as private:
        assert private.execute("SELECT name FROM sqlite_master").fetchall() == [("private_data",)]

    page = restarted.test_client().get("/login").get_data(as_text=True)
    assert "visita" in page and "ficticia1234" in page
    assert "Demo con datos ficticios; se reinicia periódicamente" in page
    client = login(restarted, "visita", "ficticia1234")
    assert "Bruma Azul" in client.get("/").get_data(as_text=True)
    assert "Viaje a Puerto Lucero" in client.get("/proyectos/").get_data(as_text=True)


def test_reset_replaces_data_and_expires_sessions(app, monkeypatch):
    from app import demo

    client = login(app)
    state = app.extensions["demo"]
    old_data = state.data
    with app.app_context():
        with get_db() as db:
            db.execute("UPDATE cards SET alias='Temporal' WHERE alias='Bruma Azul'")
    deadline = state.deadline
    monkeypatch.setattr(demo, "monotonic", lambda: deadline)
    assert client.get("/").location == "/login?next=/"
    assert state.deadline == deadline + RESET_SECONDS
    assert state.data is not old_data
    assert "Bruma Azul" in login(app).get("/").get_data(as_text=True)


def test_blocks_account_tokens_and_uploads(app):
    client = login(app)
    csrf = token(client)
    for method, path in (("POST", "/cuenta"), ("DELETE", "/cuenta")):
        response = client.open(path, method=method, data={"csrf": csrf},
                               headers={"Authorization": "Bearer muse-ficticio"})
        assert response.status_code == 403
        assert "demo" in response.get_data(as_text=True)

    for path, field in (("/documentos/subir", "file"), ("/asistente/estado-de-cuenta", "file"),
                        ("/proyectos/1/gastos/nuevo", "receipt")):
        response = client.post(path, data={"csrf": csrf, field: (BytesIO(b"archivo ficticio"), "demo.pdf")})
        assert response.status_code == 403
        assert "carga de archivos está desactivada" in response.get_data(as_text=True)


@pytest.mark.parametrize("command", ["set-password", "muse-token", "backup"])
def test_blocks_admin_commands(monkeypatch, command):
    monkeypatch.setenv("DEMO_MODE", "1")
    with pytest.raises(SystemExit, match="desactivado en la demo"):
        main(["manage.py", command])


def test_simulated_assistant_requires_confirmation(app, monkeypatch):
    def unexpected_network(*args, **kwargs):
        pytest.fail("La simulación intentó llamar a Gemini")

    monkeypatch.setattr(ai, "_post", unexpected_network)
    client = login(app)
    page = client.get("/asistente/").get_data(as_text=True)
    assert "Asistente simulado" in page and EXAMPLE in page
    csrf = token(client, "/asistente/")
    response = client.post("/asistente/registrar", data={"csrf": csrf, "text": EXAMPLE})
    draft_id = parse_qs(urlsplit(response.location).query)["borrador"][0]
    assert "Guardar" in client.get(response.location).get_data(as_text=True)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT model FROM assistant_drafts WHERE id=?", (draft_id,)).fetchone()[0] == MODEL
        assert db.execute("SELECT 1 FROM movements WHERE amount_c=35000").fetchone() is None

    response = client.post(f"/asistente/borrador/{draft_id}/confirmar", data={"csrf": csrf}, follow_redirects=True)
    assert "Los saldos se recalcularon" in response.get_data(as_text=True)
    with app.app_context():
        row = get_db().execute("SELECT m.description, c.alias FROM movements m JOIN cards c ON c.id=m.card_id "
                               "WHERE m.kind='gasto' AND m.amount_c=35000").fetchone()
        assert tuple(row) == ("Café Cometa", "Bruma Azul")

    response = client.post("/asistente/preguntar", data={"csrf": csrf, "monto": "350"}, follow_redirects=True)
    assert "La utilización estimada quedaría" in response.get_data(as_text=True)


def test_demo_gemini_key_uses_real_provider_after_session_consent(app, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "clave-ficticia")
    calls = []

    def fake_post(url, headers, payload, timeout):
        calls.append(headers["x-goog-api-key"])
        return {"candidates": [{"content": {"parts": [{"text": '{"intencion":"aclaracion","acciones":[],'
                                                                '"mensaje":"Consulta de prueba"}'}]}}]}

    monkeypatch.setattr(ai, "_post", fake_post)
    client = login(app)
    csrf = token(client, "/asistente/")
    body = {"csrf": csrf, "text": EXAMPLE}
    client.post("/asistente/registrar", data=body)
    assert calls == []
    client.post("/asistente/consentimiento", data={"csrf": csrf, "action": "enable", "accept": "1"})
    response = client.post("/asistente/registrar", data=body, follow_redirects=True)
    assert "Consulta de prueba" in response.get_data(as_text=True)
    assert calls == ["clave-ficticia"]
    other = login(app)
    other.post("/asistente/registrar", data={"csrf": token(other), "text": EXAMPLE})
    assert calls == ["clave-ficticia"]


def test_app_can_use_api_with_demo_password(app):
    client = app.test_client()
    assert client.post("/api/v1/session", json={"password": "incorrecta", "device_name": "iPhone"}).status_code == 401
    session = client.post("/api/v1/session", json={"password": "demo1234", "device_name": "iPhone"})
    assert session.status_code in (200, 201)
    auth = {"Authorization": "Bearer " + session.json["token"]}
    assert client.get("/api/v1/dashboard", headers=auth).status_code == 200
    for method, path in (("POST", "/api/v1/assistant/statement"), ("PUT", "/api/v1/projects/1/items/1/receipt")):
        response = client.open(path, method=method, data=b"%PDF-1.4 ficticio", headers=auth)
        assert response.status_code == 403
        assert "carga de archivos está desactivada" in response.json["error"]["message"]
