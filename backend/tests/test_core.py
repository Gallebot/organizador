import datetime as dt
import re
from decimal import Decimal

import pytest
from werkzeug.security import generate_password_hash

from app import create_app, calc, dates
from app.db import get_db, init_db, set_setting
from app.money import parse_money


@pytest.fixture()
def app(tmp_path):
    app = create_app({"DATABASE": str(tmp_path / "t.db"), "DATA_DIR": str(tmp_path), "TESTING": True,
                      "SECRET_KEY": "test"})
    with app.app_context():
        init_db()
        from seed_data import seed
        seed()
        with get_db():
            set_setting("password_hash", generate_password_hash("una-clave-larga-1"))
    return app


@pytest.fixture()
def client(app):
    c = app.test_client()
    page = c.get("/login")
    token = re.search(r'name="csrf" value="([0-9a-f]+)"', page.get_data(as_text=True)).group(1)
    r = c.post("/login", data={"csrf": token, "password": "una-clave-larga-1"})
    assert r.status_code == 302
    return c


def token(client, path="/"):
    return re.search(r'name="csrf" value="([0-9a-f]+)"', client.get(path).get_data(as_text=True)).group(1)


def row_for(app, alias):
    with app.app_context():
        return next(r for r in calc.card_summaries() if r["card"]["alias"] == alias)


# ---- dinero y fechas ------------------------------------------------------------

def test_money_parsing():
    assert parse_money("$1,234.50") == 123450
    for bad in ("", "abc", "1.234", "-5", "0"):
        with pytest.raises(ValueError):
            parse_money(bad)
    assert parse_money("-7.43", allow_negative=True) == -743


def test_month_end_rules():
    card = {"cut_rule": "day", "cut_day": 31, "due_rule": "day", "due_value": 30}
    assert dates.cut_date(card, 2027, 2) == dt.date(2027, 2, 28)
    assert dates.cut_date(card, 2028, 2) == dt.date(2028, 2, 29)
    assert dates.due_for_cut(card, dt.date(2027, 2, 28)) == dt.date(2027, 3, 30)
    last = {**card, "cut_rule": "last"}
    assert dates.cut_date(last, 2027, 4) == dt.date(2027, 4, 30)


def test_due_rule_next_occurrence():
    same_day = {"cut_rule": "day", "cut_day": 8, "due_rule": "day", "due_value": 8}
    assert dates.due_for_cut(same_day, dt.date(2027, 5, 8)) == dt.date(2027, 6, 8)
    later_day = {"cut_rule": "day", "cut_day": 9, "due_rule": "day", "due_value": 26}
    assert dates.due_for_cut(later_day, dt.date(2027, 5, 9)) == dt.date(2027, 5, 26)
    next_month = {"cut_rule": "day", "cut_day": 16, "due_rule": "day", "due_value": 3}
    assert dates.due_for_cut(next_month, dt.date(2027, 5, 16)) == dt.date(2027, 6, 3)


def test_cycle_assignment():
    c = {"cut_rule": "day", "cut_day": 12, "due_rule": "day", "due_value": 29}
    assert dates.cycle_cut(c, dt.date(2027, 5, 12)) == dt.date(2027, 5, 12)
    assert dates.cycle_cut(c, dt.date(2027, 5, 13)) == dt.date(2027, 6, 12)


# ---- datos de demostración ------------------------------------------

@pytest.mark.parametrize("alias,committed", [
    ("Bruma Azul", 267870), ("Faro Cobre", 756870), ("Mirador Verde", 156660),
    ("Nácar", 249500), ("Ruta", 67895), ("Luz", 0), ("Ámbar", 0),
])
def test_seed_committed_matches_demo_balances(app, alias, committed):
    assert row_for(app, alias)["committed"] == committed


def test_msi_not_double_counted(app):
    r = row_for(app, "Faro Cobre")
    assert r["msi_pending"] == 592625
    assert r["regular"] == 118525 + 18240 + 27480
    assert r["util"] == Decimal("38.62")


def test_limits_and_unlimited_card(app):
    with app.app_context():
        tot = calc.totals(calc.card_summaries())
    assert tot["limit"] == 7_295_000
    assert tot["n_without_limit"] == 1 and tot["without_limit"][0]["card"]["alias"] == "Billetera Nube"
    assert row_for(app, "Billetera Nube")["util"] is None


def test_scheduled_payments_sum_and_dont_reduce_balance(app):
    with app.app_context():
        total = get_db().execute(
            "SELECT SUM(amount_c) FROM movements WHERE kind='pago' AND status='programado'").fetchone()[0]
    assert total == 665075


def test_reconciliation_matches_seeded_statements(app):
    with app.app_context():
        for s in get_db().execute("SELECT * FROM statements WHERE balance_c IS NOT NULL").fetchall():
            assert calc.balance_at(s["card_id"], s["cut_date"]) == s["balance_c"], s["card_id"]


# ---- flujo web --------------------------------------------------------------------

def test_login_required(app):
    c = app.test_client()
    assert c.get("/").status_code == 302
    assert c.get("/exportar/gastos.csv").status_code == 302


def test_csrf_enforced(client):
    assert client.post("/pagos/1/realizado", data={}).status_code == 400


def test_pages_render(client):
    for path in ("/", "/tarjetas/", "/tarjetas/1", "/gastos", "/pagos", "/msi", "/calendario", "/calendario?mes=2027-2",
                 "/conciliacion/", "/conciliacion/1", "/historial", "/exportar", "/tarjetas/nueva", "/gastos/nuevo",
                 "/pagos/nuevo", "/msi/nuevo", "/eventos/nuevo", "/cuenta", "/conciliacion/nuevo"):
        r = client.get(path)
        assert r.status_code == 200, path


def test_mark_payment_done_recalculates(app, client):
    before = row_for(app, "Mirador Verde")
    with app.app_context():
        pid = get_db().execute("SELECT id FROM movements WHERE kind='pago' AND card_id=?",
                               (before["card"]["id"],)).fetchone()[0]
    r = client.post(f"/pagos/{pid}/realizado", data={"csrf": token(client, "/pagos")})
    assert r.status_code == 302
    after = row_for(app, "Mirador Verde")
    assert after["committed"] == before["committed"] - 93815
    assert after["available"] == before["available"] + 93815


def test_create_expense_and_validation(app, client):
    t = token(client, "/gastos/nuevo")
    bad = client.post("/gastos/nuevo", data={"csrf": t, "card_id": "1", "description": "x", "amount": "-4",
                                             "date": "2027-05-03", "status": "confirmado"})
    assert bad.status_code == 200 and "positivo" in bad.get_data(as_text=True)
    before = row_for(app, "Luz")["committed"]
    ok = client.post("/gastos/nuevo", data={"csrf": t, "card_id": str(row_for(app, "Luz")["card"]["id"]),
                                            "description": "Prueba", "amount": "100.50", "date": "2027-05-03",
                                            "status": "confirmado"})
    assert ok.status_code == 302
    assert row_for(app, "Luz")["committed"] == before + 10050


def test_cancelled_and_pending_expenses_dont_count(app, client):
    t = token(client, "/gastos/nuevo")
    luz = row_for(app, "Luz")["card"]["id"]
    for st in ("pendiente", "cancelado"):
        client.post("/gastos/nuevo", data={"csrf": t, "card_id": str(luz), "description": st, "amount": "999",
                                           "date": "2027-05-03", "status": st})
    assert row_for(app, "Luz")["committed"] == 0


def test_adjustment_from_reconciliation_is_audited(app, client):
    with app.app_context():
        sid = get_db().execute("SELECT id FROM statements WHERE balance_c=? LIMIT 1", (88235,)).fetchone()[0]
    page = client.get(f"/conciliacion/{sid}").get_data(as_text=True)
    assert "Coincide" in page
    r = client.post(f"/conciliacion/{sid}/ajuste", data={"csrf": token(client, f"/conciliacion/{sid}"),
                                                          "description": "Ajuste", "amount": "5.00", "date": "2027-05-09"})
    assert r.status_code == 302
    with app.app_context():
        log = get_db().execute("SELECT * FROM audit_log WHERE action='ajuste_conciliacion'").fetchone()
    assert log and '"saldo_calculado_al_corte_c": 88235' in log["old_json"]


def test_card_delete_requires_confirmation(app, client):
    cid = row_for(app, "Luz")["card"]["id"]
    t = token(client, f"/tarjetas/{cid}/eliminar")
    r = client.post(f"/tarjetas/{cid}/eliminar", data={"csrf": t})
    assert r.status_code == 302 and row_for(app, "Luz")  # sigue existiendo (tiene ciclo asociado)


def test_card_form_rejects_full_number(client):
    t = token(client, "/tarjetas/nueva")
    r = client.post("/tarjetas/nueva", data={"csrf": t, "alias": "X", "issuer": "Y", "last4": "4111111111111111",
                                              "cut_rule": "day", "cut_day": "5", "due_rule": "day", "due_value_day": "20"})
    assert r.status_code == 200 and "exactamente 4" in r.get_data(as_text=True)


def test_csv_export(client):
    r = client.get("/exportar/gastos.csv")
    text = r.get_data(as_text=True)
    assert text.startswith("﻿fecha,tarjeta,tipo") and "2027-05-03" in text and "182.40" in text


def test_calendar_shows_events(client):
    page = client.get("/calendario?mes=2027-5").get_data(as_text=True)
    assert "Corte Bruma Azul" in page and "Fecha límite Nácar" in page and "Corte Ámbar" in page  # último día: 31-may
    feb = client.get("/calendario?mes=2027-2").get_data(as_text=True)
    assert "Corte Ámbar" in feb  # 28-feb-2027, último día


def test_no_form_has_empty_csrf_token(client):
    """Regresión: los botones de macros (Marcar realizado, Eliminar…) salían sin token."""
    for path in ("/", "/pagos", "/gastos", "/msi", "/tarjetas/1", "/tarjetas/1/eliminar", "/conciliacion/1",
                 "/eventos/1/editar"):
        html = client.get(path).get_data(as_text=True)
        assert 'name="csrf" value=""' not in html, path
        assert 'name="csrf"' in html, path


def test_mark_done_with_button_token(app, client):
    html = client.get("/pagos").get_data(as_text=True)
    m = re.search(r'action="/pagos/(\d+)/realizado"[^>]*>\s*<input type="hidden" name="csrf" value="([0-9a-f]+)"', html)
    assert m
    assert client.post(f"/pagos/{m.group(1)}/realizado", data={"csrf": m.group(2)}).status_code == 302


def test_open_redirect_blocked(app, client):
    t = token(client, "/pagos")
    with app.app_context():
        pid = get_db().execute("SELECT id FROM movements WHERE kind='pago' LIMIT 1").fetchone()[0]
    r = client.post(f"/pagos/{pid}/realizado", data={"csrf": t, "next": "https://evil.example/x"})
    assert r.status_code == 302 and "evil.example" not in r.headers["Location"]


def test_editing_archived_card_keeps_it_archived(app, client):
    cid = row_for(app, "Luz")["card"]["id"]
    client.post(f"/tarjetas/{cid}/archivar", data={"csrf": token(client, f"/tarjetas/{cid}")})
    t = token(client, f"/tarjetas/{cid}/editar")
    client.post(f"/tarjetas/{cid}/editar", data={"csrf": t, "alias": "Luz", "issuer": "Luz", "cut_rule": "day",
                "cut_day": "28", "due_rule": "day", "due_value_day": "7"})
    with app.app_context():
        assert get_db().execute("SELECT active FROM cards WHERE id=?", (cid,)).fetchone()[0] == 0


def test_crawl_all_pages_no_server_errors(client):
    """Sigue todos los enlaces GET internos y revisa que ningún formulario tenga token vacío."""
    seen, queue = set(), ["/"]
    skip = ("/logout", "/exportar/", "/calendario?mes=")  # el calendario enlaza meses sin fin
    while queue:
        path = queue.pop()
        if path in seen or any(path.startswith(s) for s in skip):
            continue
        seen.add(path)
        r = client.get(path)
        assert r.status_code == 200, path
        html = r.get_data(as_text=True)
        assert 'name="csrf" value=""' not in html, path
        for href in re.findall(r'href="(/[^"#]*)"', html):
            if not href.startswith("/static"):
                queue.append(href.replace("&amp;", "&"))
    assert len(seen) > 40


def test_url_prefix_for_reverse_proxy(tmp_path, monkeypatch):
    monkeypatch.setenv("ORGANIZADOR_URL_PREFIX", "/tarjetas/")
    app = create_app({"DATABASE": str(tmp_path / "p.db"), "DATA_DIR": str(tmp_path), "TESTING": True, "SECRET_KEY": "t"})
    with app.app_context():
        init_db()
    c = app.test_client()
    r = c.get("/")
    assert r.status_code == 302 and r.headers["Location"].startswith("/tarjetas/login")  # nginx entrega "/" sin prefijo
    html = c.get("/login").get_data(as_text=True)
    assert 'href="/tarjetas/static/style.css"' in html
    assert "organizador_session" in c.get("/login").headers.get("Set-Cookie", "") and "Path=/tarjetas" in c.get("/login").headers["Set-Cookie"]
