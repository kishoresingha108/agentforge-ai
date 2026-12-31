"""SQLite persistence with one connection per operation."""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, prompt TEXT NOT NULL,
                    mode TEXT NOT NULL, template TEXT NOT NULL, status TEXT NOT NULL,
                    provider TEXT NOT NULL, model TEXT NOT NULL, created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL, files TEXT NOT NULL, report TEXT NOT NULL,
                    approval_note TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL,
                    stage TEXT NOT NULL, status TEXT NOT NULL, message TEXT NOT NULL,
                    created_at TEXT NOT NULL, FOREIGN KEY(run_id) REFERENCES runs(id)
                );
                CREATE INDEX IF NOT EXISTS events_run ON events(run_id, id);
                CREATE TABLE IF NOT EXISTS publications (
                    run_id TEXT NOT NULL REFERENCES runs(id), repository TEXT COLLATE NOCASE NOT NULL,
                    result TEXT NOT NULL, created_at TEXT NOT NULL,
                    PRIMARY KEY(run_id,repository)
                );
            """)
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(runs)")}
            if "owner_id" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN owner_id TEXT")
            if "test_requested" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN test_requested INTEGER NOT NULL DEFAULT 0")
            conn.execute("CREATE INDEX IF NOT EXISTS runs_owner ON runs(owner_id,created_at)")

    def connect(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def create(self, data: dict[str, Any], owner_id: str) -> str:
        run_id = str(uuid.uuid4())
        stamp = now()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO runs(id,title,prompt,mode,template,status,provider,model,created_at,updated_at,files,report,approval_note,owner_id,test_requested) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (run_id, data["title"], data["prompt"], data["mode"], data["template"],
                 "queued", data["provider"], data["model"], stamp, stamp,
                 json.dumps(data["files"]), "{}", "", owner_id, int(data.get("run_tests", False))),
            )
            conn.execute("INSERT INTO events(run_id,stage,status,message,created_at) VALUES (?,?,?,?,?)",
                         (run_id, "workspace", "queued", "Workspace created. Waiting for agents.", stamp))
        return run_id

    @staticmethod
    def decode(row):
        result = dict(row)
        result["files"] = json.loads(result["files"])
        result["report"] = json.loads(result["report"])
        return result

    def get(self, run_id: str):
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            if not row:
                return None
            result = self.decode(row)
            result["events"] = [dict(e) for e in conn.execute(
                "SELECT stage,status,message,created_at FROM events WHERE run_id=? ORDER BY id", (run_id,))]
            result["publications"] = [dict(json.loads(r["result"]), created_at=r["created_at"]) for r in conn.execute(
                "SELECT result,created_at FROM publications WHERE run_id=? ORDER BY created_at DESC", (run_id,))]
            return result

    def publication_exists(self, run_id, repository):
        with self.connect() as conn:
            return conn.execute("SELECT 1 FROM publications WHERE run_id=? AND repository=?", (run_id, repository)).fetchone() is not None

    def record_publication(self, run_id, result):
        with self.connect() as conn:
            stamp = now()
            # Store only the verified publication metadata, never the PAT.
            fields = {key: result[key] for key in ("repository","branch","base_branch","commit","url","private","file_count")}
            cursor = conn.execute("INSERT OR IGNORE INTO publications VALUES(?,?,?,?)", (run_id, fields["repository"], json.dumps(fields), stamp))
            if cursor.rowcount:
                conn.execute("INSERT INTO events(run_id,stage,status,message,created_at) VALUES (?,?,?,?,?)",
                             (run_id, "github", "completed", "Published approved source to " + fields["repository"] + " / " + fields["branch"], stamp))

    def list(self, owner_id):
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT id,title,mode,template,status,provider,model,created_at,updated_at "
                "FROM runs WHERE owner_id=? ORDER BY created_at DESC, rowid DESC LIMIT 200", (owner_id,))]

    def update(self, run_id: str, **fields):
        allowed = {"status", "files", "report", "approval_note"}
        if not fields.keys() <= allowed:
            raise ValueError("Invalid store field")
        fields["updated_at"] = now()
        for field in ("files", "report"):
            if field in fields:
                fields[field] = json.dumps(fields[field])
        with self.connect() as conn:
            conn.execute("UPDATE runs SET " + ",".join(f"{key}=?" for key in fields) + " WHERE id=?",
                         (*fields.values(), run_id))

    def event(self, run_id, stage, status, message):
        with self.connect() as conn:
            conn.execute("INSERT INTO events(run_id,stage,status,message,created_at) VALUES (?,?,?,?,?)",
                         (run_id, stage, status, message, now()))

    def decide(self, run_id: str, decision: str, note: str) -> bool:
        """Atomic approval gate; a second decision cannot overwrite the first."""
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE runs SET status=?,approval_note=?,updated_at=? WHERE id=? AND status='awaiting_approval'",
                (decision, note, now(), run_id))
            if cur.rowcount != 1:
                return False
            conn.execute("INSERT INTO events(run_id,stage,status,message,created_at) VALUES (?,?,?,?,?)",
                         (run_id, "approval", decision, "Human reviewed the workspace." + (" " + note if note else ""), now()))
            return True

    def recover(self):
        with self.connect() as conn:
            rows = conn.execute("SELECT id FROM runs WHERE status IN ('queued','running')").fetchall()
            for row in rows:
                conn.execute("UPDATE runs SET status='failed',updated_at=? WHERE id=?", (now(), row["id"]))
                conn.execute("INSERT INTO events(run_id,stage,status,message,created_at) VALUES (?,?,?,?,?)",
                             (row["id"], "workspace", "failed", "Server restarted before this run completed. Create a new run to retry.", now()))
