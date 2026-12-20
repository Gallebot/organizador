"""Gastos recurrentes (presupuesto mensual) e histórico de planes MSI. Compartido por web y API."""
from . import calc, dates
from .db import audit, get_db, now_iso


def init_schema(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS recurring_expenses (
      id INTEGER PRIMARY KEY,
      description TEXT NOT NULL,
      amount_c INTEGER NOT NULL,           -- importe estimado; cada mes se registra el real
      day INTEGER NOT NULL CHECK (day BETWEEN 1 AND 31),
      card_id INTEGER REFERENCES cards(id),  -- tarjeta habitual (la última usada)
      category TEXT,
      active INTEGER NOT NULL DEFAULT 1,
      notes TEXT,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    );
    """)
    cols = {r["name"] for r in db.execute("PRAGMA table_info(movements)")}
    if "recurring_id" not in cols:
        db.execute("ALTER TABLE movements ADD COLUMN recurring_id INTEGER")


def month_bounds(day):
    first = day.replace(day=1)
    return first, dates.clamp(day.year, day.month, 31)


def overview(today=None):
    """Recurrentes con su cargo de este mes (si ya se registró) y el presupuesto mensual."""
    today = today or dates.today()
    first, last = month_bounds(today)
    db = get_db()
    items = []
    for r in db.execute("SELECT r.*, c.alias, c.color FROM recurring_expenses r LEFT JOIN cards c ON c.id=r.card_id "
                        "ORDER BY r.active DESC, r.day, r.description"):
        m = db.execute(
            "SELECT m.id, m.amount_c, m.date, m.card_id, c.alias, c.color FROM movements m JOIN cards c ON c.id=m.card_id "
            "WHERE m.recurring_id=? AND m.status!='cancelado' AND m.date BETWEEN ? AND ? ORDER BY m.date DESC LIMIT 1",
            (r["id"], first.isoformat(), last.isoformat())).fetchone()
        items.append({**dict(r), "due": dates.clamp(today.year, today.month, r["day"]).isoformat(),
                      "this_month": dict(m) if m else None})
    active = [i for i in items if i["active"]]
    msi = calc.totals(calc.card_summaries(include_inactive=True))["msi_charge"]
    # Lo registrado cuenta con su importe real; lo pendiente, con el estimado.
    expected = sum(i["this_month"]["amount_c"] if i["this_month"] else i["amount_c"] for i in active)
    return {
        "month": first.isoformat()[:7], "items": items,
        "budget": {"recurring_c": expected,
                   "registered_c": sum(i["this_month"]["amount_c"] for i in active if i["this_month"]),
                   "pending_c": sum(i["amount_c"] for i in active if not i["this_month"]),
                   "msi_c": msi, "total_c": expected + msi},
    }


def register(rid, card_id, amount_c, date, origin="web"):
    """Registra el cargo del mes como gasto confirmado en la tarjeta elegida; esa pasa a ser la habitual."""
    db = get_db()
    r = db.execute("SELECT * FROM recurring_expenses WHERE id=?", (rid,)).fetchone()
    if not r:
        return None
    ts = now_iso()
    v = {"card_id": card_id, "kind": "gasto", "description": r["description"], "amount_c": amount_c, "date": date,
         "status": "confirmado", "category": r["category"], "recurring_id": rid, "ts": ts}
    cur = db.execute("INSERT INTO movements (card_id,kind,description,amount_c,date,status,category,recurring_id,"
                     "created_at,updated_at) VALUES (:card_id,:kind,:description,:amount_c,:date,:status,:category,"
                     ":recurring_id,:ts,:ts)", v)
    audit("crear", "gasto", cur.lastrowid, new={**v, "origen": origin})
    if r["card_id"] != card_id:
        db.execute("UPDATE recurring_expenses SET card_id=?, updated_at=? WHERE id=?", (card_id, ts, rid))
    return cur.lastrowid


def history(rid, limit=24):
    return [dict(m) for m in get_db().execute(
        "SELECT m.id, m.amount_c, m.date, m.status, c.alias, c.color FROM movements m JOIN cards c ON c.id=m.card_id "
        "WHERE m.recurring_id=? ORDER BY m.date DESC LIMIT ?", (rid, limit))]


# ---- MSI ---------------------------------------------------------------------------------

def msi_state(plan):
    if plan["status"] == "cancelado":
        return "cancelado"
    return "terminado" if plan["applied"] >= plan["n_installments"] else "activo"


def msi_end(plan):
    """Mes aproximado de la última cuota: desde el primer cargo, o el mes siguiente a la compra."""
    start = dates.parse_date(plan["first_charge_date"] or plan["purchase_date"])
    k = plan["n_installments"] - (1 if plan["first_charge_date"] else 0)
    y, m = dates.shift_month(start.year, start.month, k)
    return dates.clamp(y, m, start.day)


def msi_plans():
    rows = get_db().execute("SELECT p.*, c.alias, c.color FROM msi_plans p JOIN cards c ON c.id=p.card_id "
                            "ORDER BY p.purchase_date DESC, p.id DESC").fetchall()
    return [{**dict(p), "state": msi_state(p), "pending_c": calc.msi_pending(p),
             "cycle_charge_c": calc.msi_cycle_charge(p),
             "paid_c": p["total_c"] if p["applied"] >= p["n_installments"] else p["applied"] * p["installment_c"],
             "end_date": msi_end(p).isoformat()} for p in rows]


def msi_advance(pid):
    """Suma una cuota aplicada. Devuelve False si el plan no existe o ya terminó."""
    db = get_db()
    plan = db.execute("SELECT * FROM msi_plans WHERE id=?", (pid,)).fetchone()
    if not plan or plan["applied"] >= plan["n_installments"] or plan["status"] != "activo":
        return False
    db.execute("UPDATE msi_plans SET applied=applied+1, updated_at=? WHERE id=?", (now_iso(), pid))
    audit("cuota_aplicada", "msi", pid, old={"applied": plan["applied"]}, new={"applied": plan["applied"] + 1})
    return True

