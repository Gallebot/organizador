"""Importes monetarios: se guardan como enteros en centavos (RNF-04, regla 1)."""
from decimal import Decimal, InvalidOperation

MAX_CENTS = 10_000_000_000  # 100 millones de MXN, tope de cordura


def parse_money(text, allow_negative=False, allow_zero=False):
    """Convierte '$1,234.50' a 123450. Lanza ValueError con mensaje en español."""
    raw = (text or "").strip().replace("$", "").replace(",", "").replace(" ", "")
    if not raw:
        raise ValueError("El importe es obligatorio.")
    try:
        d = Decimal(raw)
    except InvalidOperation:
        raise ValueError("Importe no válido; use el formato 1234.56.")
    if not d.is_finite():
        raise ValueError("Importe no válido.")
    if d != d.quantize(Decimal("0.01")):
        raise ValueError("El importe admite máximo dos decimales.")
    cents = int(d * 100)
    if cents < 0 and not allow_negative:
        raise ValueError("El importe debe ser positivo.")
    if cents == 0 and not allow_zero:
        raise ValueError("El importe debe ser mayor que cero.")
    if abs(cents) > MAX_CENTS:
        raise ValueError("El importe es demasiado grande.")
    return cents


def fmt(cents, sign=False):
    if cents is None:
        return "No disponible"
    neg = cents < 0
    s = f"{abs(cents) // 100:,}.{abs(cents) % 100:02d}"
    if neg:
        return f"-${s}"
    return f"+${s}" if sign and cents > 0 else f"${s}"


def plain(cents):
    """Formato para CSV y campos de formulario: 1234.50."""
    if not isinstance(cents, int):
        return ""
    return f"{'-' if cents < 0 else ''}{abs(cents) // 100}.{abs(cents) % 100:02d}"


def pct(numerator, denominator):
    """Porcentaje con dos decimales (Decimal), o None si no hay denominador."""
    if not denominator:
        return None
    return (Decimal(numerator) * 100 / Decimal(denominator)).quantize(Decimal("0.01"))
