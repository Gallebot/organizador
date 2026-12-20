"""Genera ejemplos de la API real para verificar la decodificación Swift, sin datos personales."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sys
import uuid

from werkzeug.security import generate_password_hash

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app  # noqa: E402
from app import ai  # noqa: E402
from app.db import get_db, init_db, set_setting  # noqa: E402

out = Path(__file__).resolve().parents[2] / "ios/OrganizadorCore/Tests/OrganizadorCoreTests/Fixtures"
out.mkdir(parents=True, exist_ok=True)

with TemporaryDirectory() as directory:
    app = create_app({"DATABASE": str(Path(directory) / "sample.db"), "DATA_DIR": directory,
                      "SECRET_KEY": "contract-only", "TESTING": True})
    with app.app_context():
        init_db()
        with get_db():
            set_setting("password_hash", generate_password_hash("contract-password"))
            set_setting("ai_enabled", "1")
            set_setting("ai_consent_at", "2026-10-01 10:00:00")
    client = app.test_client()
    session = client.post("/api/v1/session", json={"password": "contract-password", "device_name": "fixture"}).json
    headers = {"Authorization": "Bearer " + session["token"]}
    card = client.post("/api/v1/cards", json={
        "alias": "Tarjeta de ejemplo", "issuer": "Banco de prueba", "credit_limit_c": 100_000,
        "cut_rule": "day", "cut_day": 15, "due_rule": "day", "due_value": 28,
        "active": True, "color": "#0F766E"}, headers={**headers, "Idempotency-Key": str(uuid.uuid4())}).json
    client.post("/api/v1/movements", json={
        "card_id": card["id"], "kind": "gasto", "description": "Compra de prueba", "amount_c": 12_550,
        "date": "2026-09-26", "status": "confirmado"},
        headers={**headers, "Idempotency-Key": str(uuid.uuid4())})
    for name, path in (("dashboard", "/dashboard"), ("cards", "/cards"), ("movements", "/movements?kind=gasto")):
        response = client.get("/api/v1" + path, headers=headers)
        assert response.status_code == 200, response.json
        (out / (name + ".json")).write_text(json.dumps(response.json, indent=2, ensure_ascii=False) + "\n")

    # Gemini simulado: sólo interesa la forma de la respuesta del servidor.
    import os
    os.environ.setdefault("GEMINI_API_KEY", "contract-only")
    ai._post = lambda *a, **k: {"candidates": [{"content": {"parts": [{"text": json.dumps({
        "intencion": "registrar", "acciones": [{"tipo": "msi", "tarjeta": "Tarjeta de ejemplo", "descripcion": "Almacén Sol de Tinta",
                                                "monto": 6000, "meses": 6, "fecha": "2026-10-12"}]})}]}}]}
    with app.app_context():
        interpret = client.post("/api/v1/assistant/interpret", json={"text": "compra de 6000 a 6 MSI en Almacén Sol de Tinta"},
                                headers=headers)
        assert interpret.status_code == 200, interpret.json
        confirmation = client.post(f"/api/v1/assistant/drafts/{interpret.json['draft_id']}/confirm", json={},
                                   headers={**headers, "Idempotency-Key": str(uuid.uuid4())})
        assert confirmation.status_code == 201, confirmation.json
    for name, body in (("assistant_interpret", interpret.json), ("assistant_confirm", confirmation.json)):
        (out / (name + ".json")).write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n")

print(out)
