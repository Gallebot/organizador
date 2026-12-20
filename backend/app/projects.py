"""Proyectos: agrupan los gastos de un tema (p. ej. «Viaje a Puerto Lucero») pagados en efectivo, con tarjeta o por otra persona.

- Cada gasto del proyecto tiene una o varias formas de pago. Lo pagado con tarjeta crea además el cargo normal en
  esa tarjeta (movements, source='proyecto') para que saldos, cortes y conciliación sigan cuadrando; el efectivo y
  lo que pagan otras personas sólo vive aquí.
- Gastos compartidos: cada gasto se reparte en partes iguales entre los participantes elegidos (0 = yo).
- Lo que web, API y asistente comparten está aquí; quien llama abre y confirma la transacción.
"""
import json

from .db import audit, get_db, now_iso

ME = 0
METHODS = ("efectivo", "tarjeta", "persona")


DUP_DAYS = 3  # misma regla de fechas que la conciliación de estados de cuenta


class ProjectError(Exception):
    def __init__(self, message, status=422):
        super().__init__(message)
        self.message, self.status = message, status


class PossibleDuplicate(ProjectError):
    """Un pago con tarjeta coincide con cargos que ya están en Gastos; el usuario decide."""
    def __init__(self, card_alias, candidates):
        c = candidates[0]
        super().__init__(f"Ya tienes un cargo de ${c['amount_c'] // 100:,}.{c['amount_c'] % 100:02d} en {card_alias} "
                         f"del {c['date']} («{c['description']}»). ¿Usar ese cargo o crear otro?", 409)
        self.candidates = candidates


def duplicate_candidates(card_id, amount_c, date, exclude_item=None):
    """Gastos de la tarjeta con el mismo importe y fecha cercana que no están en ningún proyecto."""
    rows = get_db().execute(
        "SELECT m.id, m.card_id, c.alias AS card_alias, m.description, m.amount_c, m.date, m.source FROM movements m "
        "JOIN cards c ON c.id=m.card_id WHERE m.kind='gasto' AND m.status<>'cancelado' AND m.card_id=? AND m.amount_c=? "
        "AND ABS(julianday(m.date)-julianday(?))<=? AND m.id NOT IN (SELECT pp.movement_id FROM project_payments pp "
        "WHERE pp.movement_id IS NOT NULL AND pp.item_id IS NOT ?) ORDER BY ABS(julianday(m.date)-julianday(?)), m.id",
        (card_id, amount_c, date, DUP_DAYS, exclude_item, date)).fetchall()
    return [dict(r) for r in rows]


def duplicate_candidates_by_id(mid):
    row = get_db().execute("SELECT id, card_id, amount_c FROM movements WHERE id=? AND kind='gasto'", (mid,)).fetchone()
    return dict(row) if row else None


def project_of_movement(mid):
    row = get_db().execute("SELECT p.id, p.name, i.id AS item_id FROM project_payments pp JOIN project_items i ON "
                           "i.id=pp.item_id JOIN projects p ON p.id=i.project_id WHERE pp.movement_id=?", (mid,)).fetchone()
    return dict(row) if row else None


def init_schema(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS projects (
      id INTEGER PRIMARY KEY,
      name TEXT NOT NULL,
      start_date TEXT,
      end_date TEXT,
      budget_c INTEGER,                    -- presupuesto para «tu parte»; NULL = sin presupuesto
      status TEXT NOT NULL DEFAULT 'activo' CHECK (status IN ('activo','cerrado')),
      notes TEXT,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS project_people (
      id INTEGER PRIMARY KEY,
      project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
      name TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS project_items (
      id INTEGER PRIMARY KEY,
      project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
      description TEXT NOT NULL,
      date TEXT NOT NULL,
      category TEXT,
      notes TEXT,
      split_json TEXT NOT NULL DEFAULT '[0]',  -- participantes del reparto: 0 = yo, n = project_people.id
      receipt TEXT,                            -- foto del ticket en uploads/
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    );
    -- Con tarjeta, el importe vigente es el del cargo vinculado (si se edita en Gastos o al conciliar, aquí se refleja).
    CREATE TABLE IF NOT EXISTS project_payments (
      id INTEGER PRIMARY KEY,
      item_id INTEGER NOT NULL REFERENCES project_items(id) ON DELETE CASCADE,
      method TEXT NOT NULL CHECK (method IN ('efectivo','tarjeta','persona')),
      amount_c INTEGER NOT NULL,
      movement_id INTEGER REFERENCES movements(id) ON DELETE CASCADE,
      person_id INTEGER REFERENCES project_people(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS ix_pp_item ON project_payments(item_id);
    CREATE INDEX IF NOT EXISTS ix_pp_mov ON project_payments(movement_id);
    -- amount_c > 0: la persona te pagó; < 0: tú le pagaste.
    CREATE TABLE IF NOT EXISTS project_settlements (
      id INTEGER PRIMARY KEY,
      project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
      person_id INTEGER NOT NULL REFERENCES project_people(id) ON DELETE CASCADE,
      amount_c INTEGER NOT NULL,
      date TEXT NOT NULL,
      notes TEXT
    );
    """)


# ---- Cálculos (puros) ------------------------------------------------------------------

def split_amount(total, participants):
    """Reparte en partes iguales; los centavos sobrantes van a los primeros (yo primero)."""
    people = sorted(set(participants)) or [ME]
    base, extra = divmod(total, len(people))
    return {p: base + (1 if i < extra else 0) for i, p in enumerate(people)}


def summarize(items, people, settlements):
    """items: [{total_c, split, payments:[{method, amount_c, card_id, card_alias, person_id}], category}]."""
    names = {ME: "Tú", **{p["id"]: p["name"] for p in people}}
    paid = {pid: 0 for pid in names}
    owed = {pid: 0 for pid in names}
    by_method = {"efectivo": 0, "tarjetas": {}, "personas": 0}
    by_category = {}
    total = 0
    for it in items:
        total += it["total_c"]
        cat = it.get("category") or "Sin categoría"
        by_category[cat] = by_category.get(cat, 0) + it["total_c"]
        for p in it["payments"]:
            if p["method"] == "persona":
                paid[p["person_id"]] = paid.get(p["person_id"], 0) + p["amount_c"]
                by_method["personas"] += p["amount_c"]
            else:
                paid[ME] += p["amount_c"]
                if p["method"] == "efectivo":
                    by_method["efectivo"] += p["amount_c"]
                else:
                    by_method["tarjetas"][p["card_alias"]] = by_method["tarjetas"].get(p["card_alias"], 0) + p["amount_c"]
        valid = [x for x in it["split"] if x in names] or [ME]
        for pid, share in split_amount(it["total_c"], valid).items():
            owed[pid] += share
    settled = {pid: 0 for pid in names}
    for s in settlements:
        if s["person_id"] in settled:
            settled[s["person_id"]] += s["amount_c"]
    # net > 0: le debes a esa persona; net < 0: esa persona te debe.
    balances = [{"person_id": pid, "name": names[pid], "paid_c": paid[pid], "share_c": owed[pid],
                 "settled_c": settled[pid], "net_c": paid[pid] - owed[pid] + settled[pid]}
                for pid in names if pid != ME]
    return {"total_c": total, "paid_by_me_c": paid[ME], "my_share_c": owed[ME], "by_method": by_method,
            "by_category": dict(sorted(by_category.items(), key=lambda kv: -kv[1])), "balances": balances}


# ---- Lectura ---------------------------------------------------------------------------

def get_project(pid):
    row = get_db().execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not row:
        raise ProjectError("El proyecto no existe.", 404)
    return row


def people_of(pid):
    return [dict(r) for r in get_db().execute("SELECT * FROM project_people WHERE project_id=? ORDER BY id", (pid,))]


def items_of(pid):
    db = get_db()
    items = [dict(r) for r in db.execute(
        "SELECT * FROM project_items WHERE project_id=? ORDER BY date DESC, id DESC", (pid,))]
    pays = db.execute(
        "SELECT pp.id, pp.item_id, pp.method, pp.person_id, pp.movement_id, "
        "CASE WHEN pp.method='tarjeta' THEN m.amount_c ELSE pp.amount_c END AS amount_c, "
        "m.card_id, c.alias AS card_alias, c.color AS card_color, pe.name AS person_name "
        "FROM project_payments pp JOIN project_items i ON i.id=pp.item_id "
        "LEFT JOIN movements m ON m.id=pp.movement_id LEFT JOIN cards c ON c.id=m.card_id "
        "LEFT JOIN project_people pe ON pe.id=pp.person_id WHERE i.project_id=? ORDER BY pp.id", (pid,)).fetchall()
    by_item = {}
    for p in pays:
        by_item.setdefault(p["item_id"], []).append(dict(p))
    for it in items:
        it["payments"] = by_item.get(it["id"], [])
        it["total_c"] = sum(p["amount_c"] for p in it["payments"])
        it["split"] = json.loads(it["split_json"])
    return items


def settlements_of(pid):
    return [dict(r) for r in get_db().execute(
        "SELECT s.*, p.name FROM project_settlements s JOIN project_people p ON p.id=s.person_id "
        "WHERE s.project_id=? ORDER BY s.date DESC, s.id DESC", (pid,))]


def detail(pid):
    project = dict(get_project(pid))
    people, items, settlements = people_of(pid), items_of(pid), settlements_of(pid)
    summary = summarize(items, people, settlements)
    budget = project["budget_c"]
    summary["budget_left_c"] = None if budget is None else budget - summary["my_share_c"]
    return {"project": project, "people": people, "items": items, "settlements": settlements, "summary": summary}


def list_projects():
    out = []
    for r in get_db().execute("SELECT id FROM projects ORDER BY status='cerrado', COALESCE(start_date, created_at) DESC, id DESC"):
        d = detail(r["id"])
        out.append({**d["project"], "summary": d["summary"], "n_items": len(d["items"]), "people": d["people"]})
    return out


# ---- Escritura (el llamador abre/confirma la transacción) --------------------------------

def save_project(values, pid=None, origin="web"):
    db = get_db()
    if not (values.get("name") or "").strip():
        raise ProjectError("El nombre del proyecto es obligatorio.")
    if values.get("start_date") and values.get("end_date") and values["end_date"] < values["start_date"]:
        raise ProjectError("La fecha final no puede ser anterior a la inicial.")
    v = {k: values.get(k) for k in ("name", "start_date", "end_date", "budget_c", "notes")}
    v["status"] = values.get("status") or "activo"
    if v["status"] not in ("activo", "cerrado"):
        raise ProjectError("El estado del proyecto no es válido.")
    ts = now_iso()
    if pid is not None:
        old = get_project(pid)
        db.execute("UPDATE projects SET name=:name, start_date=:start_date, end_date=:end_date, budget_c=:budget_c, "
                   "status=:status, notes=:notes, updated_at=:ts WHERE id=:id", {**v, "ts": ts, "id": pid})
        audit("editar", "proyecto", pid, old=old, new={**v, "origen": origin})
        return pid
    pid = db.execute("INSERT INTO projects (name,start_date,end_date,budget_c,status,notes,created_at,updated_at) "
                     "VALUES (:name,:start_date,:end_date,:budget_c,:status,:notes,:ts,:ts)", {**v, "ts": ts}).lastrowid
    audit("crear", "proyecto", pid, new={**v, "origen": origin})
    return pid


def delete_project(pid, origin="web"):
    """Los cargos a tarjetas ya ocurrieron: se conservan en Gastos, sólo se desvinculan."""
    old = get_project(pid)
    db = get_db()
    db.execute("UPDATE movements SET notes=COALESCE(notes||' ','')||? WHERE id IN (SELECT pp.movement_id FROM "
               "project_payments pp JOIN project_items i ON i.id=pp.item_id WHERE i.project_id=?)",
               (f"(Era del proyecto eliminado «{old['name']}».)", pid))
    receipts = [r[0] for r in db.execute("SELECT receipt FROM project_items WHERE project_id=? AND receipt IS NOT NULL", (pid,))]
    db.execute("DELETE FROM projects WHERE id=?", (pid,))
    audit("eliminar", "proyecto", pid, old={**dict(old), "origen": origin})
    return receipts


def add_person(pid, name, origin="web"):
    get_project(pid)
    name = (name or "").strip()
    if not name or len(name) > 60:
        raise ProjectError("Escribe el nombre de la persona (máx. 60 caracteres).")
    if any(p["name"].lower() == name.lower() for p in people_of(pid)):
        raise ProjectError("Esa persona ya está en el proyecto.")
    rid = get_db().execute("INSERT INTO project_people (project_id,name) VALUES (?,?)", (pid, name)).lastrowid
    audit("crear", "persona_proyecto", rid, new={"proyecto": pid, "nombre": name, "origen": origin})
    return rid


def remove_person(pid, person_id, origin="web"):
    db = get_db()
    person = db.execute("SELECT * FROM project_people WHERE id=? AND project_id=?", (person_id, pid)).fetchone()
    if not person:
        raise ProjectError("La persona no existe en este proyecto.", 404)
    if db.execute("SELECT 1 FROM project_payments WHERE person_id=?", (person_id,)).fetchone():
        raise ProjectError("Esa persona pagó gastos del proyecto; cambia esos pagos antes de quitarla.", 409)
    for it in items_of(pid):
        if person_id in it["split"]:
            db.execute("UPDATE project_items SET split_json=? WHERE id=?",
                       (json.dumps([x for x in it["split"] if x != person_id] or [ME]), it["id"]))
    db.execute("DELETE FROM project_people WHERE id=?", (person_id,))
    audit("eliminar", "persona_proyecto", person_id, old={**dict(person), "origen": origin})


def _check_payments(pid, payments):
    db = get_db()
    people = {p["id"] for p in people_of(pid)}
    if not payments:
        raise ProjectError("Agrega al menos una forma de pago con su importe.")
    if len(payments) > 8:
        raise ProjectError("Máximo 8 formas de pago por gasto.")
    for p in payments:
        if p.get("method") not in METHODS:
            raise ProjectError("Forma de pago no válida.")
        if type(p.get("amount_c")) is not int or p["amount_c"] <= 0:
            raise ProjectError("Cada forma de pago necesita un importe mayor que cero.")
        if p["method"] == "tarjeta" and p.get("movement_id"):
            m = db.execute("SELECT * FROM movements WHERE id=?", (p["movement_id"],)).fetchone()
            if not m or m["kind"] != "gasto":
                raise ProjectError("El cargo elegido ya no existe en Gastos.")
            p["card_id"] = m["card_id"]
        elif p["method"] == "tarjeta" and not db.execute("SELECT 1 FROM cards WHERE id=?", (p.get("card_id"),)).fetchone():
            raise ProjectError("Una de las tarjetas no existe.")
        if p["method"] == "persona" and p.get("person_id") not in people:
            raise ProjectError("Una de las personas no está en el proyecto.")


def save_item(pid, values, payments, split, item_id=None, origin="web", on_duplicate="create"):
    """values: description, date, category, notes. payments: [{method, amount_c, card_id?, person_id?, movement_id?}].
    movement_id vincula un cargo que ya está en Gastos (no se crea otro). on_duplicate='ask' lanza PossibleDuplicate
    si un pago nuevo con tarjeta coincide con un cargo existente sin proyecto."""
    db = get_db()
    project = get_project(pid)
    desc = (values.get("description") or "").strip()
    if not desc or len(desc) > 120:
        raise ProjectError("La descripción es obligatoria (máx. 120 caracteres).")
    if not values.get("date"):
        raise ProjectError("La fecha es obligatoria.")
    _check_payments(pid, payments)
    linked = [p["movement_id"] for p in payments if p["method"] == "tarjeta" and p.get("movement_id")]
    if len(linked) != len(set(linked)):
        raise ProjectError("El mismo cargo no puede usarse dos veces en un gasto.")
    for mid in linked:
        other = project_of_movement(mid)
        if other and other["item_id"] != item_id:
            raise ProjectError(f"Ese cargo ya está en el proyecto «{other['name']}».", 409)
    valid = {ME} | {p["id"] for p in people_of(pid)}
    split = sorted({x for x in (split or [ME]) if x in valid}) or [ME]
    v = {"description": desc, "date": values["date"], "category": values.get("category") or None,
         "notes": values.get("notes") or None, "split_json": json.dumps(split)}
    ts = now_iso()
    old_moves = {}
    if item_id is not None:
        old = db.execute("SELECT * FROM project_items WHERE id=? AND project_id=?", (item_id, pid)).fetchone()
        if not old:
            raise ProjectError("El gasto ya no existe.", 404)
        db.execute("UPDATE project_items SET description=:description, date=:date, category=:category, notes=:notes, "
                   "split_json=:split_json, updated_at=:ts WHERE id=:id", {**v, "ts": ts, "id": item_id})
        # Reutiliza los cargos existentes por tarjeta para no perder su vínculo con estados de cuenta.
        for r in db.execute("SELECT pp.movement_id, m.card_id FROM project_payments pp JOIN movements m ON m.id=pp.movement_id "
                            "WHERE pp.item_id=? ORDER BY pp.id", (item_id,)):
            old_moves.setdefault(r["card_id"], []).append(r["movement_id"])
        if on_duplicate == "ask":
            _ask_duplicates(payments, values["date"], item_id, old_moves)
        db.execute("DELETE FROM project_payments WHERE item_id=?", (item_id,))
        audit("editar", "gasto_proyecto", item_id, old=old, new={**v, "pagos": payments, "origen": origin})
    else:
        if on_duplicate == "ask":
            _ask_duplicates(payments, values["date"], None, {})
        item_id = db.execute("INSERT INTO project_items (project_id,description,date,category,notes,split_json,created_at,"
                             "updated_at) VALUES (:pid,:description,:date,:category,:notes,:split_json,:ts,:ts)",
                             {**v, "pid": pid, "ts": ts}).lastrowid
        audit("crear", "gasto_proyecto", item_id, new={**v, "proyecto": pid, "pagos": payments, "origen": origin})
    note = f"Proyecto: {project['name']}"
    for p in payments:
        mid = None
        if p["method"] == "tarjeta":
            reuse = old_moves.get(p["card_id"])
            mv = {"card_id": p["card_id"], "description": desc, "amount_c": p["amount_c"], "date": v["date"],
                  "category": v["category"], "notes": note, "ts": ts}
            if p.get("movement_id"):
                mid = p["movement_id"]
                if reuse and mid in reuse:
                    reuse.remove(mid)
                _link_existing(mid, mv)
            elif reuse:
                mid = reuse.pop(0)
                _update_linked(mid, mv)
            else:
                mid = db.execute(
                    "INSERT INTO movements (card_id,kind,description,amount_c,date,status,category,notes,source,created_at,"
                    "updated_at) VALUES (:card_id,'gasto',:description,:amount_c,:date,'confirmado',:category,:notes,"
                    "'proyecto',:ts,:ts)", mv).lastrowid
                audit("crear", "gasto", mid, new={**mv, "origen": f"{origin}-proyecto"})
        db.execute("INSERT INTO project_payments (item_id,method,amount_c,movement_id,person_id) VALUES (?,?,?,?,?)",
                   (item_id, p["method"], p["amount_c"], mid, p.get("person_id") if p["method"] == "persona" else None))
    for leftover in old_moves.values():
        for mid in leftover:
            _release(mid, note)
    db.execute("UPDATE projects SET updated_at=? WHERE id=?", (ts, pid))
    return item_id


def _ask_duplicates(payments, date, item_id, old_moves):
    for p in payments:
        if p["method"] != "tarjeta" or p.get("movement_id") or old_moves.get(p["card_id"]):
            continue
        found = duplicate_candidates(p["card_id"], p["amount_c"], date, item_id)
        if found:
            raise PossibleDuplicate(found[0]["card_alias"], found)


def _link_existing(mid, mv):
    """Un cargo que ya estaba en Gastos conserva su fecha y descripción; sólo se ajusta el importe y se anota el proyecto."""
    db = get_db()
    m = db.execute("SELECT * FROM movements WHERE id=?", (mid,)).fetchone()
    if m["source"] == "proyecto":
        return _update_linked(mid, mv)
    notes = m["notes"] or ""
    if mv["notes"] not in notes:
        notes = (notes + " " if notes else "") + mv["notes"]
    db.execute("UPDATE movements SET amount_c=?, category=COALESCE(category, ?), notes=?, updated_at=? WHERE id=?",
               (mv["amount_c"], mv["category"], notes, mv["ts"], mid))
    if m["amount_c"] != mv["amount_c"] or m["notes"] != notes:
        audit("vincular_proyecto", "gasto", mid, old={"amount_c": m["amount_c"], "notes": m["notes"]},
              new={"amount_c": mv["amount_c"], "notes": notes})


def _update_linked(mid, mv):
    db = get_db()
    m = db.execute("SELECT source FROM movements WHERE id=?", (mid,)).fetchone()
    if m and m["source"] != "proyecto":
        db.execute("UPDATE movements SET amount_c=?, updated_at=? WHERE id=?", (mv["amount_c"], mv["ts"], mid))
        return
    db.execute("UPDATE movements SET description=:description, amount_c=:amount_c, date=:date, "
               "category=:category, updated_at=:ts WHERE id=:id", {**mv, "id": mid})


def _release(mid, note):
    """Al quitar un pago del proyecto: el cargo creado por el proyecto se borra; uno que ya estaba en Gastos se queda."""
    db = get_db()
    m = db.execute("SELECT * FROM movements WHERE id=?", (mid,)).fetchone()
    if not m:
        return
    if m["source"] == "proyecto":
        audit("eliminar", "gasto", mid, old=m)
        db.execute("DELETE FROM movements WHERE id=?", (mid,))
    else:
        notes = (m["notes"] or "").replace(note, "").strip() or None
        db.execute("UPDATE movements SET notes=?, updated_at=? WHERE id=?", (notes, now_iso(), mid))
        audit("desvincular_proyecto", "gasto", mid, old={"notes": m["notes"]}, new={"notes": notes})


def delete_item(pid, item_id, origin="web"):
    """Borra los cargos que creó el proyecto; los que ya estaban en Gastos (p. ej. de un Atajo) sólo se desvinculan."""
    db = get_db()
    project = get_project(pid)
    item = db.execute("SELECT * FROM project_items WHERE id=? AND project_id=?", (item_id, pid)).fetchone()
    if not item:
        raise ProjectError("El gasto ya no existe.", 404)
    mids = [r[0] for r in db.execute("SELECT movement_id FROM project_payments WHERE item_id=? AND movement_id IS NOT NULL",
                                     (item_id,))]
    db.execute("DELETE FROM project_items WHERE id=?", (item_id,))
    for mid in mids:
        _release(mid, f"Proyecto: {project['name']}")
    audit("eliminar", "gasto_proyecto", item_id, old={**dict(item), "origen": origin})
    return item["receipt"]


def add_settlement(pid, person_id, amount_c, date, notes=None, origin="web"):
    get_project(pid)
    if person_id not in {p["id"] for p in people_of(pid)}:
        raise ProjectError("La persona no está en el proyecto.")
    if type(amount_c) is not int or amount_c == 0:
        raise ProjectError("El importe del reembolso no puede ser cero.")
    rid = get_db().execute("INSERT INTO project_settlements (project_id,person_id,amount_c,date,notes) VALUES (?,?,?,?,?)",
                           (pid, person_id, amount_c, date, notes)).lastrowid
    audit("crear", "reembolso_proyecto", rid, new={"proyecto": pid, "persona": person_id, "importe": amount_c, "origen": origin})
    return rid


def delete_settlement(pid, sid, origin="web"):
    db = get_db()
    row = db.execute("SELECT * FROM project_settlements WHERE id=? AND project_id=?", (sid, pid)).fetchone()
    if not row:
        raise ProjectError("El reembolso ya no existe.", 404)
    db.execute("DELETE FROM project_settlements WHERE id=?", (sid,))
    audit("eliminar", "reembolso_proyecto", sid, old={**dict(row), "origen": origin})


def set_receipt(pid, item_id, stored):
    db = get_db()
    item = db.execute("SELECT * FROM project_items WHERE id=? AND project_id=?", (item_id, pid)).fetchone()
    if not item:
        raise ProjectError("El gasto ya no existe.", 404)
    db.execute("UPDATE project_items SET receipt=? WHERE id=?", (stored, item_id))
    return item["receipt"]
