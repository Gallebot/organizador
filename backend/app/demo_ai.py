"""Proveedor local de la demo. Produce las mismas propuestas que valida el asistente."""
import re

from .money import fmt, parse_money

MODEL = "demo-simulado"
EXAMPLE = "Agrega un gasto de 350 en Café Cometa con la Bruma Azul"
MOVEMENT = re.compile(
    r"(?:(?:agrega|anota|registra)\s+(?:(?:un|una|el)\s+)?)?"
    r"(?P<kind>gasto|compra|pago|reembolso)\s+(?:de\s+)?"
    r"(?P<amount>\$?(?:\d{1,3}(?:,\d{3}){1,2}|\d{1,9})(?:\.\d{1,2})?)"
    r"(?:\s+(?:pesos|mxn))?(?P<details>\s.*)?", re.IGNORECASE,
)
INSTALLMENTS = re.compile(r"\ba\s+(\d{1,2})\s+(?:msi|meses sin intereses)\b", re.IGNORECASE)
CARD_CORRECTION = re.compile(r"(?:no,\s*)?(?:fue\s+)?con\s+(?:la\s+)?(.+)", re.IGNORECASE)


def interpret(text, context):
    previous = context.get("borrador_anterior", [])
    correction = CARD_CORRECTION.fullmatch(text)
    if correction and len(previous) == 1 and previous[0]["tipo"] in {"gasto", "pago", "msi", "reembolso"}:
        return {"intencion": "registrar", "acciones": [{**previous[0], "tarjeta": correction[1]}]}

    match = MOVEMENT.fullmatch(text.rstrip(".!"))
    if match:
        try:
            amount = parse_money(match["amount"])
        except ValueError as error:
            return {"intencion": "aclaracion", "mensaje": str(error)}
        kind = match["kind"].lower()
        details = (match["details"] or "").strip()
        installments = INSTALLMENTS.search(details) if kind in {"compra", "gasto"} else None
        if installments:
            details = INSTALLMENTS.sub("", details).strip()
        card = re.search(r"(?:^|\s)con\s+(?:la\s+)?(.+)$", details, re.IGNORECASE)
        if not card and kind in {"pago", "reembolso"}:
            card = re.search(r"(?:^|\s)a\s+(?:la\s+)?(.+)$", details, re.IGNORECASE)
        description = details[:card.start()].strip() if card else details
        description = re.sub(r"^(?:en|por|de)\s+", "", description, flags=re.IGNORECASE)
        return {"intencion": "registrar", "acciones": [{
            "tipo": "msi" if installments else "gasto" if kind == "compra" else kind,
            "monto": amount / 100, "descripcion": description or None,
            "tarjeta": card[1] if card else None, "meses": int(installments[1]) if installments else None,
        }]}
    if re.search(r"\b(?:tarjetas?|saldo|disponible|conviene|utilizaci[oó]n)\b", text, re.IGNORECASE):
        return {"intencion": "pregunta"}
    return {"intencion": "aclaracion", "mensaje": f"Indica el importe, el concepto y el alias. Prueba con «{EXAMPLE}»."}


def recommend(ranking, amount_c):
    best = next((card for card in ranking if card["fits"]), None)
    if best is None:
        return "Las tarjetas con límite conocido no tienen crédito suficiente. Revisa el panel de tarjetas."
    if amount_c == 0:
        return (f"{best['alias']} tiene una utilización de {best['util_after']}% y "
                f"{fmt(best['available'])} disponibles. Indica un monto para comparar una compra.")
    return (f"Para una compra de {fmt(amount_c)}, considera {best['alias']}. "
            f"La utilización estimada quedaría en {best['util_after']}%.")
