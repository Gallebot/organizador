"""Cálculo de saldos, MSI y utilización (secciones 3.6 y 6 del SRS)."""
from . import dates
from .db import get_db
from .money import pct


def msi_pending(plan):
    """Saldo del plan aún no cargado a estados de cuenta. Una cuota se cuenta una sola vez (regla 4)."""
    if plan["status"] != "activo":
        return 0
    n, applied, cuota = plan["n_installments"], plan["applied"], plan["installment_c"]
    if applied >= n:
        return 0
    return max(0, plan["total_c"] - applied * cuota)


def msi_cycle_charge(plan):
    """Cargo del próximo ciclo; la última cuota absorbe el residuo de redondeo."""
    if plan["status"] != "activo" or plan["applied"] >= plan["n_installments"]:
        return 0
    if plan["applied"] == plan["n_installments"] - 1:
        return plan["total_c"] - (plan["n_installments"] - 1) * plan["installment_c"]
    return plan["installment_c"]


def card_summaries(include_inactive=False):
    """Una fila por tarjeta con saldo comprometido, disponible, utilización y desglose."""
    db = get_db()
    cards = db.execute(
        "SELECT * FROM cards" + ("" if include_inactive else " WHERE active=1") + " ORDER BY alias"
    ).fetchall()
    mov = {
        r["card_id"]: r
        for r in db.execute(
            """SELECT card_id,
                 COALESCE(SUM(CASE WHEN kind='gasto' AND status='confirmado' THEN amount_c END),0) AS gastos,
                 COALESCE(SUM(CASE WHEN kind='pago'  AND status='realizado'  THEN amount_c END),0) AS pagos,
                 COALESCE(SUM(CASE WHEN kind='ajuste' THEN amount_c END),0) AS ajustes,
                 COALESCE(SUM(CASE WHEN kind='pago' AND status='programado' THEN amount_c END),0) AS programados,
                 MAX(updated_at) AS last_update
               FROM movements GROUP BY card_id"""
        )
    }
    plans = db.execute("SELECT * FROM msi_plans WHERE status='activo'").fetchall()
    pending, charge, plan_upd = {}, {}, {}
    for p in plans:
        pending[p["card_id"]] = pending.get(p["card_id"], 0) + msi_pending(p)
        charge[p["card_id"]] = charge.get(p["card_id"], 0) + msi_cycle_charge(p)
        plan_upd[p["card_id"]] = max(plan_upd.get(p["card_id"], ""), p["updated_at"])

    out = []
    for c in cards:
        m = mov.get(c["id"])
        gastos, pagos, ajustes, prog = (m["gastos"], m["pagos"], m["ajustes"], m["programados"]) if m else (0, 0, 0, 0)
        regular = gastos - pagos + ajustes
        msi = pending.get(c["id"], 0)
        committed = regular + msi
        limit = c["credit_limit_c"]
        out.append({
            "card": c,
            "limit": limit,
            "regular": regular,
            "msi_pending": msi,
            "msi_charge": charge.get(c["id"], 0),
            "committed": committed,
            "available": max(0, limit - committed) if limit is not None else None,
            "excess": max(0, committed - limit) if limit is not None else 0,
            "util": pct(committed, limit) if limit else None,
            "scheduled": prog,
            "last_update": max(filter(None, [m["last_update"] if m else None, plan_upd.get(c["id"])]), default=None),
        })
    return out


def totals(rows):
    """Agregados sólo con tarjetas que tienen límite; cuenta las excluidas (RF-08, RF-22)."""
    with_limit = [r for r in rows if r["limit"]]
    limit = sum(r["limit"] for r in with_limit)
    committed = sum(r["committed"] for r in with_limit)
    return {
        "limit": limit,
        "committed": committed,
        "available": max(0, limit - committed),
        "excess": sum(r["excess"] for r in with_limit),
        "util": pct(committed, limit),
        "n_without_limit": len(rows) - len(with_limit),
        "without_limit": [r for r in rows if not r["limit"]],
        "committed_without_limit": sum(r["committed"] for r in rows if not r["limit"]),
        "msi_pending": sum(r["msi_pending"] for r in rows),
        "msi_charge": sum(r["msi_charge"] for r in rows),
    }


def balance_at(card_id, cut_iso):
    """Saldo registrado hasta la fecha de corte (sin MSI aún no facturado), para conciliar."""
    r = get_db().execute(
        """SELECT COALESCE(SUM(CASE WHEN kind='gasto' AND status='confirmado' THEN amount_c
                                    WHEN kind='pago' AND status='realizado' THEN -amount_c
                                    WHEN kind='ajuste' THEN amount_c END),0) AS bal
           FROM movements WHERE card_id=? AND date<=?""",
        (card_id, cut_iso),
    ).fetchone()
    return r["bal"]


def movement_cycle(card, mov):
    if mov["cycle_override"]:
        return dates.parse_date(mov["cycle_override"])
    return dates.cycle_cut(card, dates.parse_date(mov["date"]))
