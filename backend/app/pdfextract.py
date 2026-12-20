"""Extracción local de estados de cuenta PDF (RF-32 a RF-35, RF-39).

Sin OCR ni servicios externos: sólo se lee la capa de texto del PDF con pypdf. Los formatos de cada emisor
varían, así que la extracción es heurística y siempre produce una *propuesta* con nivel de confianza por campo;
nada se aplica sin revisión y confirmación del usuario.
"""
import datetime as dt
import io
import re
import unicodedata
from decimal import Decimal, InvalidOperation

from pypdf import PdfReader
from pypdf.errors import PyPdfError

MAX_PAGES = 80

MONTHS = {"ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6, "jul": 7, "ago": 8,
          "sep": 9, "set": 9, "oct": 10, "nov": 11, "dic": 12}

_PLAIN = str.maketrans("áéíóúüñÁÉÍÓÚÜÑ", "aeiouunAEIOUUN")  # misma longitud: los índices coinciden

NUM_DATE = r"\d{1,2}[/\-.]\d{1,2}(?:[/\-.]\d{2,4})?"
TXT_DATE = r"\d{1,2}[\s\-/]+(?:de\s+)?[A-Za-zñÑ]{3,10}\.?(?:[\s\-/]+(?:de\s+)?\d{2,4})?"
DATE = rf"(?:{NUM_DATE}|{TXT_DATE})"
AMT = r"(-?\s?\$?\s?-?\d{1,3}(?:,\d{3})*\.\d{2}|-?\s?\$?\s?-?\d+\.\d{2})(\s?-|\s?CR\b)?"
AMT_RE = re.compile(AMT)
DATE_RE = re.compile(DATE)

TX_LINE = re.compile(rf"^\s*(?P<d1>{DATE})\s+(?:(?P<d2>{DATE})\s+)?(?P<desc>.+?)\s+(?P<amt>{AMT})\s*$")
MSI_RE = re.compile(r"(?<!\d)(\d{1,2})\s*(?:de|/)\s*(\d{1,2})(?!\d)", re.I)
MSI_WORDS = re.compile(r"\b(msi|meses|mensualidad|parcialidad|plazo|cuota|diferid)", re.I)
CREDIT_WORDS = re.compile(r"\b(pago|abono|bonificaci|devoluci|reembolso|cancelaci)", re.I)

# etiqueta -> (tipo de valor, patrones de etiqueta ya sin acentos y en minúsculas)
HEADER_LABELS = {
    "cut_date": ("date", [r"fecha\s+de\s+corte", r"fecha\s+corte", r"periodo\s+.*?\bal\b"]),
    "due_date": ("date", [r"fecha\s+l[ií]mite\s+de\s+pago", r"fecha\s+limite", r"fecha\s+de\s+vencimiento",
                          r"pague\s+antes\s+del?", r"pago\s+antes\s+del?"]),
    "balance_c": ("money", [r"saldo\s+al\s+corte", r"saldo\s+total", r"saldo\s+actual", r"saldo\s+deudor",
                            r"saldo\s+insoluto"]),
    "pay_no_interest_c": ("money", [r"pago\s+para\s+no\s+generar\s+intereses", r"pago\s+no\s+generar\s+intereses"]),
    "min_payment_c": ("money", [r"pago\s+minimo"]),
}


class ExtractError(Exception):
    """Error mostrable al usuario; nunca altera datos financieros.

    `keep=True` indica que el archivo es un PDF válido que conviene conservar asociado al ciclo aunque no se
    haya podido extraer nada (cifrado, escaneado, formato no reconocido)."""

    def __init__(self, message, keep=False):
        super().__init__(message)
        self.keep = keep


def _plain(s):
    return s.translate(_PLAIN).lower()


def parse_amount(text):
    """'$1,234.50-' -> -123450. Devuelve None si no es un importe."""
    m = AMT_RE.fullmatch(text.strip())
    if not m:
        return None
    raw = m.group(1).replace("$", "").replace(",", "").replace(" ", "")
    try:
        cents = int(Decimal(raw) * 100)
    except InvalidOperation:
        return None
    if m.group(2):
        cents = -abs(cents)
    return cents


def parse_date(text, ref=None):
    """Fechas dd/mm/aaaa, dd-mm-aa, '01 SEP 2026', '1 de septiembre de 2026'; sin año se infiere desde `ref`."""
    t = text.strip().lower().translate(_PLAIN)
    day = month = year = None
    m = re.fullmatch(r"(\d{1,2})[/\-.](\d{1,2})(?:[/\-.](\d{2,4}))?", t)
    if m:
        day, month, year = int(m.group(1)), int(m.group(2)), m.group(3)
    else:
        m = re.fullmatch(r"(\d{1,2})[\s\-/]+(?:de\s+)?([a-z]{3,10})\.?(?:[\s\-/]+(?:de\s+)?(\d{2,4}))?", t)
        if not m:
            return None, False
        month = MONTHS.get(m.group(2)[:3])
        if month is None:
            return None, False
        day, year = int(m.group(1)), m.group(3)
    inferred = year is None
    try:
        if year is not None:
            y = int(year)
            y = y + 2000 if y < 100 else y
            return dt.date(y, month, day), False
        if ref is None:
            return None, True
        d = dt.date(ref.year, month, day)
        if d > ref + dt.timedelta(days=31):  # consumo de diciembre en un corte de enero, etc.
            d = dt.date(ref.year - 1, month, day)
        return d, inferred
    except ValueError:
        return None, False


def read_text(data, max_bytes):
    """Valida el archivo y devuelve (texto, páginas). Lanza ExtractError con un mensaje claro."""
    if len(data) > max_bytes:
        raise ExtractError(f"El archivo excede el tamaño máximo de {max_bytes // (1024 * 1024)} MB.")
    if not data.lstrip()[:1024].startswith(b"%PDF-") and b"%PDF-" not in data[:1024]:
        raise ExtractError("El archivo no es un PDF. Sólo se aceptan archivos PDF.")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ExtractError("El PDF está cifrado con contraseña; no se puede leer. Capture los datos manualmente.", keep=True)
        if len(reader.pages) > MAX_PAGES:
            raise ExtractError(f"El PDF tiene más de {MAX_PAGES} páginas.")
        text = "\n".join((p.extract_text() or "") for p in reader.pages)
        pages = len(reader.pages)
    except ExtractError:
        raise
    except (PyPdfError, ValueError, KeyError, OSError, RecursionError, TypeError, AttributeError):
        raise ExtractError("El PDF está dañado o no se pudo abrir. Capture los datos manualmente.")
    if len(text.strip()) < 40:
        raise ExtractError("El PDF no contiene texto legible (¿está escaneado?). Capture los datos manualmente.", keep=True)
    return text, pages


def _header(text, ref):
    plain = _plain(text)
    out = {}
    for field, (kind, labels) in HEADER_LABELS.items():
        found = []
        for lab in labels:
            for m in re.finditer(lab, plain):
                window = text[m.end():m.end() + 90]
                if kind == "date":
                    dm = DATE_RE.search(window)
                    val = parse_date(dm.group(0), ref)[0] if dm else None
                    val = val.isoformat() if val else None
                else:
                    am = AMT_RE.search(window)
                    val = parse_amount(am.group(0)) if am else None
                if val is not None:
                    found.append(val)
            if found and kind == "money":  # etiquetas ordenadas por preferencia
                break
        distinct = list(dict.fromkeys(found))
        out[field] = {"value": distinct[0] if distinct else None,
                      "conf": "falta" if not distinct else ("alta" if len(distinct) == 1 else "baja"),
                      "alts": distinct[1:]}
    return out


def _transactions(text, ref):
    txns = []
    for line in text.splitlines():
        m = TX_LINE.match(line)
        if not m:
            continue
        date, inferred = parse_date(m.group("d1"), ref)
        amount = parse_amount(m.group("amt"))
        desc = re.sub(r"\s+", " ", m.group("desc")).strip(" -.")
        if date is None or amount is None or len(desc) < 2 or re.search(r"saldo", desc, re.I):
            continue
        credit = amount < 0 or bool(CREDIT_WORDS.search(desc))
        msi = None
        mm = MSI_RE.search(desc)
        if mm and MSI_WORDS.search(desc) and 1 <= int(mm.group(1)) <= int(mm.group(2)):
            msi = {"n": int(mm.group(1)), "of": int(mm.group(2))}
        txns.append({"date": date.isoformat(), "description": desc[:120], "amount_c": abs(amount),
                     "kind": "abono" if credit else "cargo", "msi": msi,
                     "conf": "media" if inferred else "alta"})
    return txns


def extract(data, period_cut, max_bytes):
    """Devuelve la propuesta editable. `period_cut` (date) ancla el año de fechas sin año."""
    text, pages = read_text(data, max_bytes)
    ref = period_cut
    header = _header(text, ref)
    cut = header["cut_date"]["value"]
    if cut:
        ref = dt.date.fromisoformat(cut)
    txns = _transactions(text, ref)
    if not txns and all(h["value"] is None for h in header.values()):
        raise ExtractError("No se reconoció el formato del estado de cuenta (no se encontraron fechas, importes "
                           "ni movimientos). Capture los datos manualmente.", keep=True)
    return {"header": header, "txns": txns, "pages": pages, "chars": len(text)}
