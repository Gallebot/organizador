import datetime as dt
import io
import json
import re
import urllib.error

import pytest
from reportlab.lib.pagesizes import A4
from reportlab.lib.pdfencrypt import StandardEncryption
from reportlab.pdfgen import canvas

from app import ai, pdfextract
from app.db import get_db
from test_core import app, client, row_for, token  # noqa: F401  (fixtures compartidas)

STATEMENT_LINES = [
    "ESTADO DE CUENTA",
    "Fecha de corte: 12/05/2027",
    "Fecha límite de pago: 29/05/2027",
    "Saldo al corte: $1,642.45",
    "Pago para no generar intereses: $1,642.45",
    "Pago mínimo: $308.60",
    "Detalle de movimientos",
    "03/05/2027 GASOLINA RUTA CLARA $182.40",
    "04/05/2027 RESTAURANTE JARDÍN ÍNDIGO $308.60",
    "05/05/2027 PAPELERÍA LUNA CÍVICA $91.80",
    "06/05/2027 PAGO RECIBIDO $829.00-",
    "12/04/2027 TIENDA CIRCUITO NORTE MONITOR MSI 2 de 6 $1,185.25",
]


def make_pdf(lines, encrypt=None):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4, encrypt=StandardEncryption(encrypt, canPrint=1) if encrypt else None)
    y = 800
    for ln in lines:
        c.drawString(40, y, ln)
        y -= 18
    c.save()
    return buf.getvalue()


def upload(client, card_id, data, name="estado.pdf", cut="2027-05-12"):
    t = token(client, "/documentos/")
    return client.post("/documentos/subir", data={"csrf": t, "card_id": str(card_id), "period_cut": cut,
                       "file": (io.BytesIO(data), name)}, content_type="multipart/form-data")


def doc_id(app):
    with app.app_context():
        r = get_db().execute("SELECT id FROM documents ORDER BY id DESC LIMIT 1").fetchone()
        return r[0] if r else None


# ---- extracción ----------------------------------------------------------------------

def test_extract_header_and_transactions():
    p = pdfextract.extract(make_pdf(STATEMENT_LINES), dt.date(2027, 5, 12), 10**7)
    h = p["header"]
    assert h["cut_date"]["value"] == "2027-05-12" and h["due_date"]["value"] == "2027-05-29"
    assert h["balance_c"]["value"] == 164245 and h["pay_no_interest_c"]["value"] == 164245
    assert h["min_payment_c"]["value"] == 30860 and h["balance_c"]["conf"] == "alta"
    tx = {t["description"]: t for t in p["txns"]}
    assert len(p["txns"]) == 5
    assert tx["PAGO RECIBIDO"]["kind"] == "abono" and tx["PAGO RECIBIDO"]["amount_c"] == 82900
    msi = next(t for t in p["txns"] if t["msi"])
    assert msi["msi"] == {"n": 2, "of": 6} and msi["amount_c"] == 118525


def test_date_and_amount_formats():
    ref = dt.date(2028, 1, 10)
    assert pdfextract.parse_date("9 de mayo de 2027")[0] == dt.date(2027, 5, 9)
    assert pdfextract.parse_date("12-MAY-27")[0] == dt.date(2027, 5, 12)
    assert pdfextract.parse_date("19/12", ref) == (dt.date(2027, 12, 19), True)  # año inferido
    assert pdfextract.parse_amount("$1,234.50") == 123450 and pdfextract.parse_amount("50.00 CR") == -5000


def test_header_conflicting_values_flagged_low_confidence():
    lines = ["Saldo al corte: $100.00", "Saldo al corte: $200.00", "Fecha de corte: 12/05/2027"]
    p = pdfextract.extract(make_pdf(lines + ["x" * 40]), dt.date(2027, 5, 12), 10**7)
    assert p["header"]["balance_c"]["conf"] == "baja" and p["header"]["balance_c"]["alts"] == [20000]


# ---- carga y errores (RF-32, RF-33, RF-39) -------------------------------------------------

def test_non_pdf_rejected_without_record(app, client):
    r = upload(client, row_for(app, "Faro Cobre")["card"]["id"], b"hola esto no es pdf", "malo.pdf")
    assert r.status_code == 302 and doc_id(app) is None


def test_corrupt_pdf_rejected(app, client):
    upload(client, row_for(app, "Faro Cobre")["card"]["id"], b"%PDF-1.4\nbasura sin estructura")
    assert doc_id(app) is None


def test_oversize_rejected(app, client, monkeypatch):
    monkeypatch.setenv("ORGANIZADOR_MAX_PDF_MB", "0.001")
    upload(client, row_for(app, "Faro Cobre")["card"]["id"], make_pdf(STATEMENT_LINES) + b"0" * 5000)
    assert doc_id(app) is None


@pytest.mark.parametrize("data,msg", [
    (make_pdf(STATEMENT_LINES, encrypt="secreto"), "cifrado"),
    (make_pdf([]), "legible"),
    (make_pdf(["Este documento habla de gatos y nada mas, sin importes ni fechas que reconocer aqui"]), "formato"),
])
def test_unreadable_pdf_kept_with_error_and_no_changes(app, client, data, msg):
    before = row_for(app, "Faro Cobre")["committed"]
    r = upload(client, row_for(app, "Faro Cobre")["card"]["id"], data)
    did = doc_id(app)
    assert r.status_code == 302 and did
    page = client.get(f"/documentos/{did}").get_data(as_text=True)
    assert msg in page and "Capturar los datos manualmente" in page
    assert row_for(app, "Faro Cobre")["committed"] == before


# ---- propuesta, comparación y confirmación (RF-35 a RF-38) ---------------------------------------

def _setup_doc(app, client):
    card = row_for(app, "Faro Cobre")["card"]
    with app.app_context():
        db = get_db()
        with db:
            db.execute("INSERT INTO movements (card_id,kind,description,amount_c,date,status,created_at,updated_at) "
                       "VALUES (?,?,?,?,?,?,?,?)", (card["id"], "gasto", "Cine solo local", 12000, "2027-05-07",
                                                    "confirmado", "x", "x"))
    upload(client, card["id"], make_pdf(STATEMENT_LINES))
    return card["id"], doc_id(app)


def test_upload_creates_proposal_and_changes_nothing(app, client):
    before = row_for(app, "Faro Cobre")["committed"]
    cid, did = _setup_doc(app, client)
    with app.app_context():
        n_mov = get_db().execute("SELECT COUNT(*) FROM movements").fetchone()[0]
    page = client.get(f"/documentos/{did}").get_data(as_text=True)
    assert "sin confirmar" in page and "Sólo en el PDF" in page and "Diferencia" in page and "Coincide" in page
    assert "Sólo en el sistema" in page and "Cine solo local" in page
    assert row_for(app, "Faro Cobre")["committed"] == before + 12000  # sólo por el cine que agregó la prueba
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM movements").fetchone()[0] == n_mov


def _confirm_form(client, did, extra):
    html = client.get(f"/documentos/{did}").get_data(as_text=True)
    sig = re.search(r'name="sig" value="([0-9a-f]+)"', html).group(1)
    return client.post(f"/documentos/{did}/confirmar", data={"csrf": token(client, f"/documentos/{did}"), "sig": sig, **extra})


def test_confirm_applies_only_chosen_decisions_and_never_deletes(app, client):
    cid, did = _setup_doc(app, client)
    with app.app_context():
        n_before = get_db().execute("SELECT COUNT(*) FROM movements").fetchone()[0]
    # 0 gasolina coincide · 1 restaurante diferencia · 2 tienda solo_pdf · 3 abono solo_pdf · 4 msi diferencia
    r = _confirm_form(client, did, {"act_1": "corregir", "act_2": "agregar", "act_4": "corregir", "apply_header": "1"})
    assert r.status_code == 302
    with app.app_context():
        db = get_db()
        rest = db.execute("SELECT * FROM movements WHERE description LIKE 'Restaurante%'").fetchone()
        assert rest["amount_c"] == 30860  # corregido con el PDF
        tienda = db.execute("SELECT * FROM movements WHERE description='PAPELERÍA LUNA CÍVICA'").fetchone()
        assert tienda["amount_c"] == 9180 and tienda["source"] == "pdf" and tienda["status"] == "confirmado"
        assert not db.execute("SELECT 1 FROM movements WHERE description='PAGO RECIBIDO'").fetchone()  # no elegido
        assert db.execute("SELECT COUNT(*) FROM movements").fetchone()[0] == n_before + 1  # sólo se agregó uno
        assert db.execute("SELECT 1 FROM movements WHERE description='Cine solo local'").fetchone()  # jamás se borra
        plan = db.execute("SELECT * FROM msi_plans WHERE description LIKE 'Tienda Circuito Norte%'").fetchone()
        assert plan["applied"] == 2
        st = db.execute("SELECT * FROM statements WHERE card_id=? AND cut_date='2027-05-12'", (cid,)).fetchone()
        assert st["min_payment_c"] == 30860 and st["due_date"] == "2027-05-29"
        assert db.execute("SELECT status FROM documents WHERE id=?", (did,)).fetchone()[0] == "confirmado"
        acts = {r[0] for r in db.execute("SELECT action FROM audit_log")}
        assert {"crear_desde_pdf", "corregir_desde_pdf", "confirmar_conciliacion"} <= acts
        old = db.execute("SELECT old_json FROM audit_log WHERE action='corregir_desde_pdf' AND entity='gasto'").fetchone()[0]
        assert '"amount_c": 27480' in old  # valor anterior conservado
    # ya confirmado: no se puede confirmar dos veces
    assert client.post(f"/documentos/{did}/confirmar", data={"csrf": token(client, "/documentos/"), "sig": "x"}).status_code == 400


def test_link_ambiguous_or_missing_needs_valid_local_record(app, client):
    cid, did = _setup_doc(app, client)
    r = _confirm_form(client, did, {"act_2": "vincular", "link_2": "999999"})
    assert r.status_code == 302
    with app.app_context():
        assert get_db().execute("SELECT status FROM documents WHERE id=?", (did,)).fetchone()[0] == "propuesta"


def test_stale_comparison_is_rejected(app, client):
    cid, did = _setup_doc(app, client)
    html = client.get(f"/documentos/{did}").get_data(as_text=True)
    sig = re.search(r'name="sig" value="([0-9a-f]+)"', html).group(1)
    with app.app_context():
        with get_db() as db:
            db.execute("INSERT INTO movements (card_id,kind,description,amount_c,date,status,created_at,updated_at) "
                       "VALUES (?,?,?,?,?,?,?,?)", (cid, "gasto", "Nuevo", 9180, "2027-05-05", "confirmado", "x", "x"))
    client.post(f"/documentos/{did}/confirmar", data={"csrf": token(client, f"/documentos/{did}"), "sig": sig, "act_2": "agregar"})
    with app.app_context():
        assert not get_db().execute("SELECT 1 FROM movements WHERE description='PAPELERÍA LUNA CÍVICA'").fetchone()


def test_edit_proposal_then_delete_pdf_keeps_confirmed_movements(app, client):
    cid, did = _setup_doc(app, client)
    _confirm_form(client, did, {"act_2": "agregar"})
    assert client.get(f"/documentos/{did}/pdf").mimetype == "application/pdf"
    client.post(f"/documentos/{did}/eliminar", data={"csrf": token(client, f"/documentos/{did}")})
    with app.app_context():
        db = get_db()
        assert not db.execute("SELECT 1 FROM documents").fetchone()
        assert db.execute("SELECT document_id FROM movements WHERE description='PAPELERÍA LUNA CÍVICA'").fetchone()[0] is None
    assert not list((__import__("pathlib").Path(app.config["DATA_DIR"]) / "uploads").glob("*.pdf"))


def test_save_proposal_edits(app, client):
    cid, did = _setup_doc(app, client)
    html = client.get(f"/documentos/{did}").get_data(as_text=True)
    n = int(re.search(r'name="t_n" value="(\d+)"', html).group(1))
    data = {"csrf": token(client, f"/documentos/{did}"), "t_n": str(n), "h_balance_c": "1642.45", "h_cut_date": "2027-05-12"}
    data.update({"t0_date": "2027-05-03", "t0_desc": "GASOLINA EDITADA", "t0_kind": "cargo", "t0_amt": "182.40"})
    client.post(f"/documentos/{did}/propuesta", data=data)
    with app.app_context():
        p = json.loads(get_db().execute("SELECT proposal_json FROM documents WHERE id=?", (did,)).fetchone()[0])
    assert len(p["txns"]) == 1 and p["txns"][0]["description"] == "GASOLINA EDITADA" and p["txns"][0]["conf"] == "revisado"


def test_pdf_requires_login(app):
    assert app.test_client().get("/documentos/1/pdf").status_code == 302


# ---- asistente Gemini (RF-40 a RF-45) ------------------------------------------------------------

@pytest.fixture()
def gemini(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "clave-de-prueba-SECRETA")
    calls = []

    def fake_post(url, headers, payload, timeout=60):
        calls.append({"url": url, "headers": headers, "payload": payload})
        return {"candidates": [{"content": {"parts": [{"text": "Use Luz: menor utilización."}]}}]}
    monkeypatch.setattr(ai, "_post", fake_post)
    return calls


def _enable(client):
    return client.post("/asistente/consentimiento", data={"csrf": token(client, "/asistente/"), "action": "enable", "accept": "1"})


def test_requires_explicit_consent(app, client, gemini):
    r = client.post("/asistente/consentimiento", data={"csrf": token(client, "/asistente/"), "action": "enable"})
    assert r.status_code == 302
    client.post("/asistente/preguntar", data={"csrf": token(client, "/asistente/"), "question": "hola"})
    assert gemini == []  # sin consentimiento no hay llamadas


def test_context_is_minimal_and_key_never_stored(app, client, gemini):
    with app.app_context():
        with get_db() as db:
            db.execute("UPDATE cards SET last4='9876', notes='NOTA-PRIVADA', benefits='5% en gasolina' WHERE alias='Luz'")
    _enable(client)
    r = client.post("/asistente/preguntar", data={"csrf": token(client, "/asistente/"), "monto": "1000", "desc": "Tenis",
                                                 "question": "mi tarjeta 4111 1111 1111 1111 sirve?"})
    assert r.status_code == 302 and len(gemini) == 1
    call = gemini[0]
    sent = json.dumps(call["payload"], ensure_ascii=False)
    for forbidden in ("9876", "NOTA-PRIVADA", "4111", "issuer", "emisor", "last4", "clave-de-prueba"):
        assert forbidden not in sent, forbidden
    assert "5% en gasolina" in sent and "Luz" in sent and "compra_propuesta" in sent
    assert call["headers"]["x-goog-api-key"] == "clave-de-prueba-SECRETA" and "clave-de-prueba" not in call["url"]
    page = client.get("/asistente/").get_data(as_text=True)
    assert "no garantizada" in page and "Use Luz" in page and "clave-de-prueba" not in page
    with app.app_context():
        assert "clave-de-prueba" not in json.dumps([dict(r) for r in get_db().execute("SELECT * FROM ai_recs")])
        assert "clave-de-prueba" not in json.dumps([dict(r) for r in get_db().execute("SELECT * FROM audit_log")])


def test_context_flags_missing_and_stale_data(app):
    with app.app_context():
        ctx = ai.build_context()
        mp = next(c for c in ctx["tarjetas"] if c["alias"] == "Billetera Nube")
        assert mp["limite_mxn"] is None and "Billetera Nube" in ctx["tarjetas_sin_limite_configurado"]
        assert ctx["meta_utilizacion_global_pct"] == 30.0


def test_revoke_stops_requests(app, client, gemini):
    _enable(client)
    client.post("/asistente/consentimiento", data={"csrf": token(client, "/asistente/"), "action": "revoke"})
    client.post("/asistente/preguntar", data={"csrf": token(client, "/asistente/"), "question": "hola"})
    assert gemini == []


def test_gemini_error_falls_back_gracefully(app, client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")

    def boom(*a, **k):
        raise urllib.error.HTTPError("u", 429, "quota", {}, None)
    monkeypatch.setattr(ai, "_post", boom)
    _enable(client)
    client.post("/asistente/preguntar", data={"csrf": token(client, "/asistente/"), "question": "hola"})
    page = client.get("/asistente/?monto=500").get_data(as_text=True)
    assert "límite de uso" in page and "mejor según reglas locales" in page  # error + cálculo local disponible


def test_empty_gemini_answer_is_reported(app, client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setattr(ai, "_post", lambda *a, **k: {"candidates": [{"finishReason": "MAX_TOKENS", "content": {}}]})
    _enable(client)
    client.post("/asistente/preguntar", data={"csrf": token(client, "/asistente/"), "question": "hola"})
    assert "respuesta vacía" in client.get("/asistente/").get_data(as_text=True)


def test_local_ranking_and_ignore(app, client, gemini):
    with app.app_context():
        rank, skipped = ai.local_ranking(100000)
    assert rank[0]["alias"] == "Luz" and skipped == ["Billetera Nube"]
    with app.app_context():
        big, _ = ai.local_ranking(2_000_000)  # $20,000: no cabe en ninguna
    assert not any(r["fits"] for r in big)
    _enable(client)
    client.post("/asistente/preguntar", data={"csrf": token(client, "/asistente/"), "question": "hola"})
    with app.app_context():
        rid = get_db().execute("SELECT id FROM ai_recs").fetchone()[0]
    client.post(f"/asistente/{rid}/ignorar", data={"csrf": token(client, "/asistente/")})
    with app.app_context():
        assert get_db().execute("SELECT status FROM ai_recs WHERE id=?", (rid,)).fetchone()[0] == "ignorada"


def test_assistant_does_not_mutate_financial_data(app, client, gemini):
    def snapshot():
        with app.app_context():
            db = get_db()
            return [db.execute(f"SELECT COUNT(*), COALESCE(SUM(amount_c),0) FROM movements").fetchone()[:],
                    db.execute("SELECT COUNT(*) FROM msi_plans").fetchone()[0]]
    before = snapshot()
    _enable(client)
    client.post("/asistente/preguntar", data={"csrf": token(client, "/asistente/"), "monto": "800"})
    assert snapshot() == before
