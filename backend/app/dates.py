"""Reglas de calendario de corte y vencimiento (RF-20)."""
import calendar
import datetime as dt
from zoneinfo import ZoneInfo

DEFAULT_TZ = "America/Mexico_City"


def today(tzname=DEFAULT_TZ):
    return dt.datetime.now(ZoneInfo(tzname)).date()


def month_last(y, m):
    return calendar.monthrange(y, m)[1]


def clamp(y, m, d):
    """Día d del mes; si no existe, último día natural del mes."""
    return dt.date(y, m, min(d, month_last(y, m)))


def shift_month(y, m, k):
    idx = y * 12 + (m - 1) + k
    return idx // 12, idx % 12 + 1


def cut_date(card, y, m):
    if card["cut_rule"] == "last":
        return dt.date(y, m, month_last(y, m))
    return clamp(y, m, card["cut_day"])


def due_for_cut(card, cut):
    """Fecha límite del ciclo que cierra en `cut`."""
    if card["due_rule"] == "offset":
        return cut + dt.timedelta(days=card["due_value"])
    d = clamp(cut.year, cut.month, card["due_value"])
    if d <= cut:  # el día ya pasó en el mes del corte: es el del mes siguiente
        y, m = shift_month(cut.year, cut.month, 1)
        d = clamp(y, m, card["due_value"])
    return d


def cuts_between(card, start, end):
    y, m = shift_month(start.year, start.month, -1)
    out = []
    while dt.date(y, m, 1) <= end:
        c = cut_date(card, y, m)
        if start <= c <= end:
            out.append(c)
        y, m = shift_month(y, m, 1)
    return out


def dues_between(card, start, end):
    """Vencimientos en [start, end], derivados de los cortes de los 3 meses previos."""
    y, m = shift_month(start.year, start.month, -3)
    out = []
    while dt.date(y, m, 1) <= end:
        d = due_for_cut(card, cut_date(card, y, m))
        if start <= d <= end:
            out.append(d)
        y, m = shift_month(y, m, 1)
    return sorted(set(out))


def cycle_cut(card, day):
    """Corte que cierra el ciclo al que pertenece `day` (el día de corte cuenta en ese ciclo)."""
    c = cut_date(card, day.year, day.month)
    if day <= c:
        return c
    y, m = shift_month(day.year, day.month, 1)
    return cut_date(card, y, m)


def parse_date(s):
    return dt.date.fromisoformat(s)
