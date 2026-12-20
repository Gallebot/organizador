"""Comparación de una propuesta extraída de PDF contra los registros locales (RF-36).

Reglas de coincidencia (se muestran al usuario en la interfaz):
1. Cargo del PDF = gasto local de la misma tarjeta con el MISMO importe y fecha a ±3 días.
2. Abono del PDF = pago local con el mismo importe y fecha a ±3 días.
3. Si un cargo/abono tiene varios candidatos posibles, o un candidato lo reclaman varios, es AMBIGUO y el usuario vincula.
4. Sin candidato exacto, un registro local de descripción parecida (>= 60%) a ±10 días se muestra como DIFERENCIA.
5. Lo demás es "solo en el PDF"; los registros locales del periodo sin contraparte son "solo en el sistema".
6. Cuotas MSI del PDF se comparan contra planes activos por parecido de descripción o cuota igual.
Nada se elimina ni se modifica automáticamente.
"""
import datetime as dt
import hashlib
import json
from difflib import SequenceMatcher

from . import calc, dates
from .db import get_db

TOL_DAYS = 3
FUZZY_DAYS = 10
FUZZY_RATIO = 0.6

RULES = [
    "Cargo del PDF = gasto local con el mismo importe y fecha a ±3 días.",
    "Abono del PDF = pago local con el mismo importe y fecha a ±3 días.",
    "Si hay varios candidatos (o varios cargos reclaman el mismo registro), queda como ambiguo para que usted vincule.",
    "Sin coincidencia exacta, un registro de descripción parecida (≥60%) a ±10 días se marca como diferencia.",
    "Las cuotas MSI se comparan con los planes activos por parecido de descripción o cuota igual.",
    "Nada se elimina: los registros locales sin contraparte sólo se listan.",
]


def _d(s):
    return dt.date.fromisoformat(s)


def _ratio(a, b):
    return SequenceMatcher(None, (a or "").lower(), (b or "").lower()).ratio()


def _pool(card_id, kind, statuses, start, end):
    q = ",".join("?" * len(statuses))
    return [dict(r) for r in get_db().execute(
        f"SELECT * FROM movements WHERE card_id=? AND kind=? AND status IN ({q}) AND date BETWEEN ? AND ?",
        (card_id, kind, *statuses, start.isoformat(), end.isoformat()))]


def _match_group(txns, pool):
    """txns: [(idx, txn)]. Devuelve {idx: {status, local, candidates, diffs}} y los locales usados."""
    res, used = {}, set()

    def cands(t, avail):
        return [m for m in avail if m["amount_c"] == t["amount_c"]
                and abs((_d(m["date"]) - _d(t["date"])).days) <= TOL_DAYS]

    for _pass in (1, 2):
        avail = [m for m in pool if m["id"] not in used]
        cmap = {i: cands(t, avail) for i, t in txns if i not in res}
        claims = {}
        for i, cs in cmap.items():
            for m in cs:
                claims[m["id"]] = claims.get(m["id"], 0) + 1
        for i, cs in cmap.items():
            if len(cs) == 1 and claims[cs[0]["id"]] == 1:
                res[i] = {"status": "coincide", "local": cs[0], "candidates": [], "diffs": []}
                used.add(cs[0]["id"])
    for i, t in txns:
        if i in res:
            continue
        cs = cands(t, [m for m in pool if m["id"] not in used])
        if cs:
            res[i] = {"status": "ambigua", "local": None, "candidates": cs, "diffs": []}
    for i, t in txns:  # difusa: sólo entre lo que quedó libre
        if i in res:
            continue
        free = [m for m in pool if m["id"] not in used
                and abs((_d(m["date"]) - _d(t["date"])).days) <= FUZZY_DAYS
                and _ratio(m["description"], t["description"]) >= FUZZY_RATIO]
        if free:
            best = max(free, key=lambda m: _ratio(m["description"], t["description"]))
            diffs = []
            if best["amount_c"] != t["amount_c"]:
                diffs.append(("importe", best["amount_c"], t["amount_c"]))
            if best["date"] != t["date"]:
                diffs.append(("fecha", best["date"], t["date"]))
            res[i] = {"status": "diferencia", "local": best, "candidates": [], "diffs": diffs}
            used.add(best["id"])
    for i, t in txns:
        res.setdefault(i, {"status": "solo_pdf", "local": None, "candidates": [], "diffs": []})
    # Coincidencias exactas con estado por confirmar (gasto pendiente / pago programado): diferencia de estado.
    for i, r in res.items():
        if r["status"] == "coincide" and r["local"]["status"] in ("pendiente", "programado"):
            r["status"] = "diferencia"
            r["diffs"] = [("estado", r["local"]["status"], "confirmado" if r["local"]["kind"] == "gasto" else "realizado")]
    return res, used


def compare(card, doc_cut, proposal):
    """Devuelve la comparación completa para la propuesta (ya editada por el usuario)."""
    db = get_db()
    cut = _d(doc_cut)
    py, pm = dates.shift_month(cut.year, cut.month, -1)
    start = dates.cut_date(card, py, pm) + dt.timedelta(days=1)
    lo, hi = start - dt.timedelta(days=TOL_DAYS), cut + dt.timedelta(days=TOL_DAYS)

    txns = proposal.get("txns", [])
    cargos = [(i, t) for i, t in enumerate(txns) if t["kind"] == "cargo" and not t.get("msi")]
    abonos = [(i, t) for i, t in enumerate(txns) if t["kind"] == "abono"]
    msis = [(i, t) for i, t in enumerate(txns) if t["kind"] == "cargo" and t.get("msi")]

    g_pool = _pool(card["id"], "gasto", ("confirmado", "pendiente"), lo, hi)
    p_pool = _pool(card["id"], "pago", ("realizado", "programado"), lo, hi)
    res_c, used_c = _match_group(cargos, g_pool)
    res_a, used_a = _match_group(abonos, p_pool)

    plans = [dict(r) for r in db.execute("SELECT * FROM msi_plans WHERE card_id=? AND status='activo'", (card["id"],))]
    res_m = {}
    for i, t in msis:
        best = None
        for p in plans:
            score = max(_ratio(p["description"], t["description"]),
                        1.0 if p["installment_c"] == t["amount_c"] else 0)
            if score >= 0.5 and (best is None or score > best[0]):
                best = (score, p)
        if not best:
            res_m[i] = {"status": "solo_pdf", "local": None, "candidates": [], "diffs": []}
            continue
        p, diffs = best[1], []
        if p["applied"] < t["msi"]["n"]:
            diffs.append(("cuotas aplicadas", p["applied"], t["msi"]["n"]))
        if p["n_installments"] != t["msi"]["of"]:
            diffs.append(("total de cuotas", p["n_installments"], t["msi"]["of"]))
        last = t["msi"]["n"] == t["msi"]["of"]
        if p["installment_c"] != t["amount_c"] and not last:
            diffs.append(("importe de cuota", p["installment_c"], t["amount_c"]))
        res_m[i] = {"status": "diferencia" if diffs else "coincide", "local": p, "candidates": [], "diffs": diffs}

    items = []
    for i, t in enumerate(txns):
        r = res_c.get(i) or res_a.get(i) or res_m.get(i)
        kind = "msi" if t.get("msi") and t["kind"] == "cargo" else t["kind"]
        items.append({"idx": i, "type": kind, "txn": t, **r})

    unmatched = [m for m in g_pool if m["id"] not in used_c] + [m for m in p_pool if m["id"] not in used_a]
    only_local = [m for m in unmatched if start <= _d(m["date"]) <= cut]

    header = proposal.get("header", {})
    balance = header.get("balance_c", {}).get("value")
    calculated = calc.balance_at(card["id"], doc_cut)
    existing = db.execute("SELECT * FROM statements WHERE card_id=? AND cut_date=?", (card["id"], doc_cut)).fetchone()
    cmp_ = {"items": items, "only_local": only_local, "calculated": calculated,
            "balance_diff": None if balance is None else balance - calculated,
            "existing_statement": dict(existing) if existing else None, "period_start": start.isoformat()}
    cmp_["signature"] = signature(cmp_)
    return cmp_


def signature(cmp_):
    """Huella de la comparación: si cambia entre ver y confirmar, se pide revisar de nuevo."""
    basis = [[it["idx"], it["status"], (it["local"] or {}).get("id"), [c["id"] for c in it["candidates"]]]
             for it in cmp_["items"]]
    basis.append(sorted(m["id"] for m in cmp_["only_local"]))
    return hashlib.sha256(json.dumps(basis).encode()).hexdigest()[:16]
