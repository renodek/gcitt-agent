r"""Stockage SQLite : prospects, brouillons de mails, liste d'opposition, journal d'audit.

Cycle de vie
------------
Prospect : a_examiner -> valide | rejete            (décision humaine)
Mail     : brouillon -> approuve -> envoye           (décision humaine, puis envoi)
                     \-> rejete
Un mail ne part que si : mail approuvé + prospect validé + base légale définie
+ adresse absente de la liste d'opposition.
"""
from __future__ import annotations

import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import settings

LEAD_STATUSES = ("a_examiner", "valide", "rejete")
DRAFT_STATUSES = ("brouillon", "approuve", "envoye", "rejete", "echec")
# Bases légales autorisant un envoi. "a_determiner" bloque toute campagne.
LEGAL_BASES = ("a_determiner", "consentement", "interet_legitime_b2b", "relation_existante")
SENDABLE_LEGAL_BASES = ("consentement", "interet_legitime_b2b", "relation_existante")

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id TEXT,
    first_name TEXT,
    last_name TEXT,
    organization TEXT,
    role TEXT,
    email TEXT,
    phone TEXT,
    city TEXT,
    country_verified TEXT NOT NULL DEFAULT 'non vérifié',
    source_url TEXT NOT NULL,
    collected_at TEXT NOT NULL,
    method TEXT NOT NULL,
    segment TEXT,
    interest TEXT NOT NULL DEFAULT 'à qualifier',
    score INTEGER,
    score_reason TEXT,
    suggested_legal_basis TEXT,
    legal_basis TEXT NOT NULL DEFAULT 'a_determiner',
    consent_status TEXT NOT NULL DEFAULT 'aucun',
    consent_proof TEXT,
    usage_restrictions TEXT,
    agent_notes TEXT,
    status TEXT NOT NULL DEFAULT 'a_examiner',
    reviewed_by TEXT,
    reviewed_at TEXT,
    mautic_status TEXT NOT NULL DEFAULT 'non importé',
    unsubscribe_token TEXT NOT NULL UNIQUE
);
CREATE UNIQUE INDEX IF NOT EXISTS leads_email_uq ON leads(lower(email)) WHERE email IS NOT NULL AND email <> '';

CREATE TABLE IF NOT EXISTS drafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id INTEGER NOT NULL REFERENCES leads(id),
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'fr',
    rationale TEXT,
    sensitive INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'brouillon',
    created_at TEXT NOT NULL,
    approved_by TEXT,
    approved_at TEXT,
    sent_at TEXT,
    error TEXT
);

CREATE TABLE IF NOT EXISTS suppression (
    email TEXT PRIMARY KEY,
    reason TEXT,
    added_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    mission TEXT NOT NULL,
    body TEXT NOT NULL,
    cost_usd REAL
);

CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = Path(path or settings.db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def session(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    conn = connect(path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db(path: Path | None = None) -> None:
    with session(path) as conn:
        conn.executescript(SCHEMA)


def audit(conn: sqlite3.Connection, actor: str, action: str, detail: str = "") -> None:
    conn.execute(
        "INSERT INTO audit(at, actor, action, detail) VALUES (?,?,?,?)",
        (now(), actor, action, detail),
    )


def is_suppressed(conn: sqlite3.Connection, email: str | None) -> bool:
    if not email:
        return False
    row = conn.execute("SELECT 1 FROM suppression WHERE email = lower(?)", (email.strip(),)).fetchone()
    return row is not None


def suppress(conn: sqlite3.Connection, email: str, reason: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO suppression(email, reason, added_at) VALUES (lower(?),?,?)",
        (email.strip(), reason, now()),
    )


def new_token() -> str:
    return secrets.token_urlsafe(24)


def rows(cursor: sqlite3.Cursor) -> list[dict[str, Any]]:
    return [dict(r) for r in cursor.fetchall()]
