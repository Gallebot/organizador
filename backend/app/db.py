import json
import sqlite3
from datetime import datetime
from pathlib import Path

from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS cards (
  id INTEGER PRIMARY KEY,
  alias TEXT NOT NULL,
  issuer TEXT NOT NULL,
  network TEXT,
  last4 TEXT,
  credit_limit_c INTEGER,              -- NULL = límite desconocido (RF-08)
  cut_rule TEXT NOT NULL DEFAULT 'day' CHECK (cut_rule IN ('day','last')),
  cut_day INTEGER NOT NULL DEFAULT 1 CHECK (cut_day BETWEEN 1 AND 31),
  due_rule TEXT NOT NULL DEFAULT 'day' CHECK (due_rule IN ('day','offset')),
  due_value INTEGER NOT NULL CHECK (due_value BETWEEN 1 AND 90),
  currency TEXT NOT NULL DEFAULT 'MXN',
  active INTEGER NOT NULL DEFAULT 1,
  color TEXT NOT NULL DEFAULT '#4b5563',
  notes TEXT,
  created_at TEXT NOT NULL
);

-- gasto | pago | ajuste. Importes de gasto/pago positivos; ajuste con signo.
CREATE TABLE IF NOT EXISTS movements (
  id INTEGER PRIMARY KEY,
  card_id INTEGER NOT NULL REFERENCES cards(id),
  kind TEXT NOT NULL CHECK (kind IN ('gasto','pago','ajuste')),
  description TEXT NOT NULL,
  amount_c INTEGER NOT NULL,
  date TEXT NOT NULL,
  status TEXT NOT NULL,
  category TEXT,
  notes TEXT,
  payment_type TEXT,
  reference TEXT,
  cycle_override TEXT,                 -- fecha de corte que cierra el ciclo, si el emisor difiere
  statement_id INTEGER,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_mov_card ON movements(card_id, kind, status);

CREATE TABLE IF NOT EXISTS msi_plans (
  id INTEGER PRIMARY KEY,
  card_id INTEGER NOT NULL REFERENCES cards(id),
  description TEXT NOT NULL,
  total_c INTEGER NOT NULL,
  purchase_date TEXT NOT NULL,
  n_installments INTEGER NOT NULL CHECK (n_installments >= 2),
  installment_c INTEGER NOT NULL,
  first_charge_date TEXT,
  applied INTEGER NOT NULL DEFAULT 0,  -- cuotas ya cargadas al saldo facturado
  status TEXT NOT NULL DEFAULT 'activo' CHECK (status IN ('activo','cancelado')),
  notes TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  date TEXT NOT NULL,
  category TEXT,
  card_id INTEGER REFERENCES cards(id),
  amount_c INTEGER,
  notes TEXT
);

CREATE TABLE IF NOT EXISTS statements (
  id INTEGER PRIMARY KEY,
  card_id INTEGER NOT NULL REFERENCES cards(id),
  cut_date TEXT NOT NULL,
  due_date TEXT,
  balance_c INTEGER,
  pay_no_interest_c INTEGER,
  min_payment_c INTEGER,
  captured_date TEXT NOT NULL,
  notes TEXT
);

-- Fase 2: estados de cuenta PDF
CREATE TABLE IF NOT EXISTS documents (
  id INTEGER PRIMARY KEY,
  card_id INTEGER NOT NULL REFERENCES cards(id),
  period_cut TEXT NOT NULL,            -- fecha de corte del periodo
  original_name TEXT NOT NULL,
  stored_name TEXT NOT NULL,
  size_bytes INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('propuesta','error','confirmado')),
  error TEXT,
  proposal_json TEXT,                  -- datos extraídos/editados, pendientes de confirmar
  uploaded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reconciliations (
  id INTEGER PRIMARY KEY,
  document_id INTEGER,
  card_id INTEGER NOT NULL,
  period_cut TEXT NOT NULL,
  decided_at TEXT NOT NULL,
  decisions_json TEXT NOT NULL
);

-- Fase 2: recomendaciones de IA (sugerencias, nunca datos calculados)
CREATE TABLE IF NOT EXISTS ai_recs (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL,
  question TEXT NOT NULL,
  context_json TEXT NOT NULL,          -- exactamente lo enviado a Gemini, para transparencia
  response TEXT,
  error TEXT,
  model TEXT,
  status TEXT NOT NULL DEFAULT 'activa' CHECK (status IN ('activa','ignorada'))
);

CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL,
  action TEXT NOT NULL,
  entity TEXT NOT NULL,
  entity_id INTEGER,
  old_json TEXT,
  new_json TEXT
);
"""


def get_db():
    if "db" not in g:
        demo_data = g.get("demo_data")
        database = Path(demo_data.name) / "organizador.db" if demo_data else current_app.config["DATABASE"]
        g.db = sqlite3.connect(database)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
        g.db.execute("PRAGMA journal_mode = WAL")
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


MIGRATIONS = [  # (tabla, columna, definición) agregadas después de la fase 1
    ("cards", "benefits", "TEXT"),
    ("movements", "source", "TEXT NOT NULL DEFAULT 'manual'"),
    ("movements", "document_id", "INTEGER"),
]


def init_db():
    db = get_db()
    db.executescript(SCHEMA)
    for table, col, ddl in MIGRATIONS:
        cols = {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}
        if col not in cols:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
    from .api import init_schema as init_api_schema
    init_api_schema(db)
    from .assistant import init_schema as init_assistant_schema
    init_assistant_schema(db)
    from .projects import init_schema as init_projects_schema
    init_projects_schema(db)
    from .recurring import init_schema as init_recurring_schema
    init_recurring_schema(db)
    db.commit()


def now_iso():
    return datetime.now().replace(microsecond=0).isoformat(sep=" ")


def audit(action, entity, entity_id, old=None, new=None):
    """Historial de cambios visible al propietario (RNF-06). Se llama dentro de la transacción."""
    get_db().execute(
        "INSERT INTO audit_log (ts, action, entity, entity_id, old_json, new_json) VALUES (?,?,?,?,?,?)",
        (
            now_iso(), action, entity, entity_id,
            json.dumps(dict(old), ensure_ascii=False, default=str) if old is not None else None,
            json.dumps(dict(new), ensure_ascii=False, default=str) if new is not None else None,
        ),
    )


def get_setting(key, default=None):
    row = get_db().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key, value):
    get_db().execute(
        "INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )
