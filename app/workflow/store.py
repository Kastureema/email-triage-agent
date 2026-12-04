"""SQLite persistence for runs and the (simulated) outbox.

Two kinds of state share one database file:
  * LangGraph checkpoints (written by AsyncSqliteSaver) - the paused graph itself.
  * `runs` / `outbox` tables (this file) - what the API and humans query.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id            TEXT PRIMARY KEY,
    email_id      TEXT NOT NULL,
    email_json    TEXT NOT NULL,
    status        TEXT NOT NULL,      -- running | pending_approval | deciding | executed | rejected | failed
    proposal_json TEXT,
    decision      TEXT,               -- approve | edit | reject
    reviewer      TEXT,
    comment       TEXT,
    error         TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS runs_status ON runs(status);
CREATE TABLE IF NOT EXISTS outbox (
    run_id      TEXT PRIMARY KEY,     -- one send per run, enforced by the database
    email_id    TEXT NOT NULL,
    action_json TEXT NOT NULL,
    approved_by TEXT NOT NULL,
    executed_at TEXT NOT NULL
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


async def connect(path: str) -> aiosqlite.Connection:
    if path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    db = await aiosqlite.connect(path)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA journal_mode=WAL")
    await db.executescript(SCHEMA)
    await db.commit()
    return db


class Store:
    def __init__(self, db: aiosqlite.Connection) -> None:
        self.db = db

    async def create_run(self, run_id: str, email_id: str, email_json: str) -> None:
        t = now()
        await self.db.execute(
            "INSERT INTO runs(id,email_id,email_json,status,created_at,updated_at) VALUES(?,?,?,?,?,?)",
            (run_id, email_id, email_json, "running", t, t),
        )
        await self.db.commit()

    async def update(self, run_id: str, **fields) -> None:
        fields["updated_at"] = now()
        cols = ", ".join(f"{k}=?" for k in fields)
        await self.db.execute(f"UPDATE runs SET {cols} WHERE id=?", (*fields.values(), run_id))
        await self.db.commit()

    async def claim(self, run_id: str) -> bool:
        """Atomically move pending_approval -> deciding. Exactly one concurrent caller wins."""
        cur = await self.db.execute(
            "UPDATE runs SET status='deciding', updated_at=? WHERE id=? AND status='pending_approval'",
            (now(), run_id),
        )
        await self.db.commit()
        return cur.rowcount == 1

    async def get(self, run_id: str) -> dict | None:
        cur = await self.db.execute("SELECT * FROM runs WHERE id=?", (run_id,))
        row = await cur.fetchone()
        return dict(row) if row else None

    async def list(self, status: str | None = None) -> list[dict]:
        q, args = "SELECT * FROM runs", ()
        if status:
            q, args = q + " WHERE status=?", (status,)
        cur = await self.db.execute(q + " ORDER BY created_at DESC, rowid DESC", args)
        return [dict(r) for r in await cur.fetchall()]

    async def send(self, run_id: str, email_id: str, action: dict, approved_by: str) -> None:
        """Idempotent: a second call for the same run is a no-op (PRIMARY KEY + OR IGNORE)."""
        await self.db.execute(
            "INSERT OR IGNORE INTO outbox(run_id,email_id,action_json,approved_by,executed_at) VALUES(?,?,?,?,?)",
            (run_id, email_id, json.dumps(action), approved_by, now()),
        )
        await self.db.commit()

    async def has_sent(self, run_id: str) -> bool:
        cur = await self.db.execute("SELECT 1 FROM outbox WHERE run_id=?", (run_id,))
        return await cur.fetchone() is not None

    async def outbox(self) -> list[dict]:
        cur = await self.db.execute("SELECT * FROM outbox ORDER BY executed_at DESC, rowid DESC")
        return [dict(r) for r in await cur.fetchall()]
