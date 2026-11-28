import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .medvoice.review import review_extraction
from .medvoice.schemas import ExtractedMedicine


def connect():
    folder = Path(os.getenv("DATA_DIR", "data"))
    folder.mkdir(exist_ok=True, parents=True)
    db = sqlite3.connect(folder / "suno.sqlite3", timeout=8)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


@contextmanager
def transaction(write=False):
    db = connect()
    try:
        if write:
            db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    finally:
        db.close()


def initialize():
    with transaction() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS plans (
            owner TEXT PRIMARY KEY, id TEXT NOT NULL, sample INTEGER NOT NULL, image BLOB
        );
        CREATE TABLE IF NOT EXISTS lines (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES plans(owner) ON DELETE CASCADE,
            position INTEGER NOT NULL, evidence TEXT NOT NULL, reasons TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft', version INTEGER NOT NULL DEFAULT 1,
            spoken TEXT NOT NULL DEFAULT '', scheduled TEXT, audio BLOB,
            snooze_until TEXT, taken_at TEXT,
            clarification TEXT, clarified_by TEXT, clarified_at TEXT
        );
        CREATE TABLE IF NOT EXISTS questions (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES plans(owner) ON DELETE CASCADE,
            line_id TEXT REFERENCES lines(id) ON DELETE CASCADE,
            text TEXT NOT NULL, created_at TEXT NOT NULL, answered INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS notes (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES plans(owner) ON DELETE CASCADE,
            line_id TEXT NOT NULL REFERENCES lines(id) ON DELETE CASCADE,
            text TEXT NOT NULL, source TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS notes_owner ON notes(owner, line_id);
        CREATE INDEX IF NOT EXISTS questions_owner ON questions(owner, answered);""")
        have = {r["name"] for r in db.execute("PRAGMA table_info(lines)")}
        for column in ("clarification", "clarified_by", "clarified_at"):
            if column not in have:  # databases created before clarifications existed
                db.execute(f"ALTER TABLE lines ADD COLUMN {column} TEXT")
        # Review rules change over time: re-check flags on entries nobody has confirmed yet.
        for row in db.execute("SELECT id,evidence,reasons FROM lines WHERE status IN ('draft','held')").fetchall():
            try:
                reasons = json.dumps(review_extraction(ExtractedMedicine.model_validate_json(row["evidence"])).reasons)
            except ValueError:
                continue  # evidence from an older format: leave its flags as they were
            if reasons != row["reasons"]:
                db.execute("UPDATE lines SET reasons=? WHERE id=?", (reasons, row["id"]))
        # Built-in sample plans were removed; clear any left in an existing database.
        db.execute("DELETE FROM plans WHERE sample=1")


def review_item(row):
    return dict(
        id=row["id"],
        evidence=json.loads(row["evidence"]),
        reasons=json.loads(row["reasons"]),
        status=row["status"],
        version=row["version"],
        spoken=row["spoken"],
        scheduled=row["scheduled"],
        taken_at=row["taken_at"],
        clarification=row["clarification"],
        clarified_by=row["clarified_by"],
        clarified_at=row["clarified_at"],
    )
