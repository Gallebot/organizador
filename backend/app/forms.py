"""Lectura y validación de formularios; acumula errores para mostrarlos todos a la vez."""
import datetime as dt

from .money import parse_money


class Form:
    def __init__(self, src):
        self.src = src
        self.errors = []

    def text(self, name, label, required=True, maxlen=200):
        v = (self.src.get(name) or "").strip()
        if required and not v:
            self.errors.append(f"{label} es obligatorio.")
        if len(v) > maxlen:
            self.errors.append(f"{label} excede {maxlen} caracteres.")
        return v or None

    def choice(self, name, label, options, default=None):
        v = self.src.get(name) or default
        if v not in options:
            self.errors.append(f"{label} no es válido.")
        return v

    def date(self, name, label, required=True):
        v = (self.src.get(name) or "").strip()
        if not v:
            if required:
                self.errors.append(f"{label} es obligatoria.")
            return None
        try:
            dt.date.fromisoformat(v)
        except ValueError:
            self.errors.append(f"{label} no es una fecha válida (AAAA-MM-DD).")
            return None
        return v

    def money(self, name, label, required=True, signed=False, zero=False):
        v = (self.src.get(name) or "").strip()
        if not v and not required:
            return None
        try:
            return parse_money(v, allow_negative=signed, allow_zero=zero)
        except ValueError as e:
            self.errors.append(f"{label}: {e}")
            return None

    def integer(self, name, label, lo, hi, required=True):
        v = (self.src.get(name) or "").strip()
        if not v and not required:
            return None
        try:
            n = int(v)
        except ValueError:
            self.errors.append(f"{label} debe ser un número entero.")
            return None
        if not lo <= n <= hi:
            self.errors.append(f"{label} debe estar entre {lo} y {hi}.")
            return None
        return n



def safe_next(url):
    """Sólo rutas internas: evita redirecciones abiertas desde el campo `next`."""
    if url and url.startswith("/") and not url.startswith("//") and "\\" not in url:
        return url
    return None
