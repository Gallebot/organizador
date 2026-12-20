"""Datos ficticios para explorar la aplicación y sus flujos de conciliación."""
from app.db import audit, get_db, now_iso, set_setting
from app.money import parse_money

CAPTURA = "2027-05-17"
FECHA_COMPRA_MSI = "2027-02-12"


def M(s):
    return parse_money(s, allow_negative=True, allow_zero=True)


CARDS = [
    # alias, emisor, red, límite, regla corte, día corte, regla límite, valor, color, notas
    ("Bruma Azul", "Banco Bruma", "Red Órbita", "13250.00", "day", 9, "day", 26, "#2466a7", None),
    ("Faro Cobre", "Banco Faro", None, "19600.00", "day", 12, "day", 29, "#a4422b", None),
    ("Mirador Verde", "Banco Mirador", "Red Órbita", "8750.00", "day", 14, "day", 30, "#2a775c",
     "Tarjeta de compras del hogar."),
    ("Nácar", "Banco Cedro", None, "9150.00", "day", 8, "day", 8, "#ae7522", None),
    ("Billetera Nube", "Financiera Nube", None, None, "day", 16, "day", 3, "#6b5ba5",
     "Límite sin configurar."),
    ("Ruta", "Banco Sendero", None, "4650.00", "day", 19, "day", 4, "#c46332", None),
    ("Luz", "Banco Vela", "Red Trama", "11100.00", "day", 24, "day", 11, "#264b80", None),
    ("Ámbar", "Banco Ámbar", "Red Órbita", "6450.00", "last", 31, "day", 13, "#963a64", None),
]

# (tarjeta, tipo, descripción, importe, fecha, estado, notas)
MOVEMENTS = [
    ("Bruma Azul", "ajuste", "Saldo inicial del ciclo", "517.20", "2027-05-09", "confirmado", None),
    ("Bruma Azul", "gasto", "Librería Papel Lunar", "226.80", "2027-05-09", "confirmado", None),
    ("Bruma Azul", "gasto", "Café Cometa", "138.35", "2027-05-09", "confirmado", None),
    ("Bruma Azul", "gasto", "Mercado de Fruta Azul", "193.60", "2027-05-13", "confirmado", None),
    ("Bruma Azul", "ajuste", "Devolución de un cuaderno", "-37.25", "2027-05-15", "confirmado", None),
    ("Faro Cobre", "ajuste", "Saldo inicial del ciclo", "1185.25", "2027-04-12", "confirmado", None),
    ("Faro Cobre", "gasto", "Gasolina Ruta Clara", "182.40", "2027-05-03", "confirmado", None),
    ("Faro Cobre", "gasto", "Restaurante Jardín Índigo", "274.80", "2027-05-04", "confirmado", None),
    ("Mirador Verde", "ajuste", "Saldo inicial del ciclo", "938.15", "2027-05-14", "confirmado", None),
    ("Mirador Verde", "gasto", "Ferretería Tuerca Azul", "628.45", "2027-05-16", "confirmado", None),
    ("Nácar", "ajuste", "Saldo inicial del ciclo", "2073.65", "2027-05-08", "confirmado", None),
    ("Nácar", "gasto", "Supermercado Cesta Lunar", "421.35", "2027-05-16", "confirmado", None),
    ("Billetera Nube", "ajuste", "Saldo inicial del ciclo", "727.40", "2027-05-16", "confirmado", None),
    ("Ruta", "ajuste", "Saldo inicial del ciclo", "386.75", "2027-04-19", "confirmado", None),
    ("Ruta", "gasto", "Taller Rueda de Bronce", "292.20", "2027-05-11", "confirmado", None),
]

# (tarjeta, descripción, total, cuotas, cuota, aplicadas, notas)
PLANS = [
    ("Bruma Azul", "Silla de escritorio de Muebles Rocío", "2624.00", 8, "328.00", 3, None),
    ("Faro Cobre", "Tienda Circuito Norte: monitor", "7111.50", 6, "1185.25", 1, None),
    ("Billetera Nube", "Lámpara de Estudio Lumbre", "1491.00", 3, "497.00", 1, None),
]

# (tarjeta, corte, límite, saldo al corte, pago sin intereses, notas)
STATEMENTS = [
    ("Bruma Azul", "2027-05-09", "2027-05-26", "882.35", "882.35", None),
    ("Faro Cobre", "2027-05-12", "2027-05-29", "1642.45", "1642.45", None),
    ("Mirador Verde", "2027-05-14", "2027-05-30", "938.15", "938.15", None),
    ("Nácar", "2027-05-08", "2027-06-08", "2073.65", "2073.65", None),
    ("Billetera Nube", "2027-05-16", "2027-06-03", "727.40", "727.40", None),
    ("Ruta", "2027-04-19", "2027-05-04", None, "386.75", "Saldo al corte pendiente de captura."),
    ("Luz", "2027-04-24", "2027-05-11", "0.00", "0.00", None),
    ("Ámbar", "2027-04-30", "2027-05-13", "0.00", "0.00", None),
]

# Pagos programados (pago para no generar intereses): (tarjeta, fecha, importe, notas)
PAYMENTS = [
    ("Ruta", "2027-05-04", "386.75", None),
    ("Bruma Azul", "2027-05-26", "882.35", None),
    ("Faro Cobre", "2027-05-29", "1642.45", None),
    ("Mirador Verde", "2027-05-30", "938.15", None),
    ("Billetera Nube", "2027-06-03", "727.40", None),
    ("Nácar", "2027-06-08", "2073.65", None),
]

# Fechas personalizadas: (título, fecha, categoría, tarjeta, importe, notas)
EVENTS = [
    ("Renovación del club de lectura", "2027-06-18", "suscripcion", "Bruma Azul", "315.00", None),
    ("Cuota del monitor", "2027-06-12", "msi", "Faro Cobre", "1185.25", None),
    ("Compra de útiles", "2027-07-21", "otro", "Mirador Verde", "483.60", None),
    ("Revisión de presupuesto", "2027-06-09", "otro", "Nácar", "1950.00", None),
]


def seed(*, include_project=False):
    db = get_db()
    if db.execute("SELECT COUNT(*) FROM cards").fetchone()[0]:
        raise SystemExit("La base ya tiene tarjetas; no se carga la información inicial.")
    ts = now_iso()
    with db:
        ids = {}
        for alias, issuer, network, limit, cut_rule, cut_day, due_rule, due_val, color, notes in CARDS:
            cur = db.execute(
                "INSERT INTO cards (alias,issuer,network,credit_limit_c,cut_rule,cut_day,due_rule,due_value,currency,"
                "active,color,notes,created_at) VALUES (?,?,?,?,?,?,?,?,'MXN',1,?,?,?)",
                (alias, issuer, network, M(limit) if limit else None, cut_rule, cut_day, due_rule, due_val, color, notes, ts))
            ids[alias] = cur.lastrowid
        stmt_ids = {}
        for card, cut, due, bal, pay, notes in STATEMENTS:
            cur = db.execute(
                "INSERT INTO statements (card_id,cut_date,due_date,balance_c,pay_no_interest_c,captured_date,notes) "
                "VALUES (?,?,?,?,?,?,?)",
                (ids[card], cut, due, M(bal) if bal else None, M(pay), CAPTURA, notes))
            stmt_ids[card] = cur.lastrowid
        for card, kind, desc, amt, date, status, notes in MOVEMENTS:
            db.execute(
                "INSERT INTO movements (card_id,kind,description,amount_c,date,status,notes,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)", (ids[card], kind, desc, M(amt), date, status, notes, ts, ts))
        for card, desc, total, n, cuota, applied, notes in PLANS:
            db.execute(
                "INSERT INTO msi_plans (card_id,description,total_c,purchase_date,n_installments,installment_c,applied,"
                "status,notes,created_at,updated_at) VALUES (?,?,?,?,?,?,?,'activo',?,?,?)",
                (ids[card], desc, M(total), FECHA_COMPRA_MSI, n, M(cuota), applied, notes, ts, ts))
        for card, date, amt, notes in PAYMENTS:
            db.execute(
                "INSERT INTO movements (card_id,kind,description,amount_c,date,status,payment_type,notes,created_at,updated_at) "
                "VALUES (?,'pago','Pago para no generar intereses',?,?,'programado','no_intereses',?,?,?)",
                (ids[card], M(amt), date, notes, ts, ts))
        for title, date, cat, card, amt, notes in EVENTS:
            db.execute("INSERT INTO events (title,date,category,card_id,amount_c,notes) VALUES (?,?,?,?,?,?)",
                       (title, date, cat, ids[card], M(amt), notes))
        if include_project:
            from app import projects

            pid = projects.save_project({"name": "Viaje a Puerto Lucero", "budget_c": M("6500.00"),
                                         "start_date": "2027-05-09", "end_date": "2027-05-11"}, origin="seed")
            person = projects.add_person(pid, "Ari Nube", origin="seed")
            projects.save_item(pid, {"description": "Paseo por la bahía", "date": "2027-05-10"},
                               [{"method": "efectivo", "amount_c": M("480.00")}], [projects.ME, person], origin="seed")
        set_setting("util_target", 30)
        audit("carga_inicial", "sistema", None, new={"fuente": "datos_demo", "tarjetas": len(CARDS)})
