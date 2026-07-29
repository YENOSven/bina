from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from columbina_engine.config import PACKAGE_ROOT


SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS schema_migrations (
        version INTEGER PRIMARY KEY,
        applied_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sessions (
        id TEXT PRIMARY KEY,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        title TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS messages (
        id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL,
        role TEXT NOT NULL,
        content TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS generation_attempts (
        id TEXT PRIMARY KEY,
        session_id TEXT,
        user_message TEXT NOT NULL,
        response TEXT NOT NULL,
        plan_json TEXT,
        score_json TEXT,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rolling_summaries (
        session_id TEXT PRIMARY KEY,
        summary_json TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS summary_history (
        id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL,
        summary_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS long_term_memories (
        id TEXT PRIMARY KEY,
        fact TEXT NOT NULL,
        category TEXT NOT NULL,
        confidence REAL NOT NULL DEFAULT 0.75,
        source_message_id TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        last_used_at TEXT,
        use_count INTEGER NOT NULL DEFAULT 0,
        enabled INTEGER NOT NULL DEFAULT 1,
        pinned INTEGER NOT NULL DEFAULT 0,
        expires_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS relationship_state (
        session_id TEXT PRIMARY KEY,
        current_stage TEXT NOT NULL,
        previous_stage TEXT,
        change_reason TEXT,
        confirmed_by_user INTEGER NOT NULL DEFAULT 0,
        changed_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS scene_state (
        session_id TEXT PRIMARY KEY,
        state_json TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS feedback (
        id TEXT PRIMARY KEY,
        record_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
]


CONVERSATION_SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS conversation_turns (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        turn_id TEXT NOT NULL UNIQUE,
        session_id TEXT NOT NULL,
        user_text TEXT NOT NULL,
        assistant_text TEXT NOT NULL,
        created_at TEXT NOT NULL,
        FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_conversation_turns_session_id
    ON conversation_turns(session_id, id DESC)
    """,
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS conversation_turns_fts USING fts5(
        user_text,
        assistant_text,
        session_id UNINDEXED,
        content='conversation_turns',
        content_rowid='id',
        tokenize='unicode61 remove_diacritics 2'
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS conversation_turns_ai AFTER INSERT ON conversation_turns BEGIN
        INSERT INTO conversation_turns_fts(rowid, user_text, assistant_text, session_id)
        VALUES (new.id, new.user_text, new.assistant_text, new.session_id);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS conversation_turns_ad AFTER DELETE ON conversation_turns BEGIN
        INSERT INTO conversation_turns_fts(conversation_turns_fts, rowid, user_text, assistant_text, session_id)
        VALUES ('delete', old.id, old.user_text, old.assistant_text, old.session_id);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS conversation_turns_au AFTER UPDATE ON conversation_turns BEGIN
        INSERT INTO conversation_turns_fts(conversation_turns_fts, rowid, user_text, assistant_text, session_id)
        VALUES ('delete', old.id, old.user_text, old.assistant_text, old.session_id);
        INSERT INTO conversation_turns_fts(rowid, user_text, assistant_text, session_id)
        VALUES (new.id, new.user_text, new.assistant_text, new.session_id);
    END
    """,
]


_FTS_STOP_WORDS = {
    "and",
    "are",
    "about",
    "again",
    "been",
    "could",
    "from",
    "have",
    "just",
    "know",
    "like",
    "that",
    "their",
    "them",
    "then",
    "there",
    "they",
    "this",
    "what",
    "when",
    "where",
    "which",
    "with",
    "would",
    "you",
    "your",
}


class PersistentStore:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else PACKAGE_ROOT / "data" / "columbina.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._migrate()

    def connect(self):
        db = sqlite3.connect(self.path, timeout=5.0)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=5000")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("PRAGMA temp_store=MEMORY")
        return db

    def create_session(self, session_id: str | None = None, title: str | None = None) -> str:
        session_id = session_id or uuid.uuid4().hex
        now = _now()
        with self.connect() as db:
            db.execute(
                """
                INSERT INTO sessions (id, created_at, updated_at, title)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET updated_at=excluded.updated_at
                """,
                (session_id, now, now, title),
            )
        return session_id

    def append_conversation_turn(
        self,
        session_id: str,
        user_text: str,
        assistant_text: str,
        *,
        turn_id: str | None = None,
    ) -> dict:
        user_text = str(user_text or "").strip()
        assistant_text = str(assistant_text or "").strip()
        if not user_text or not assistant_text:
            raise ValueError("Conversation turns require non-empty user and assistant text.")
        turn_id = turn_id or uuid.uuid4().hex
        now = _now()
        with self.connect() as db:
            db.execute(
                """
                INSERT INTO sessions (id, created_at, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET updated_at=excluded.updated_at
                """,
                (session_id, now, now),
            )
            cursor = db.execute(
                """
                INSERT INTO conversation_turns
                    (turn_id, session_id, user_text, assistant_text, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (turn_id, session_id, user_text, assistant_text, now),
            )
            row_id = int(cursor.lastrowid)
        return {
            "id": row_id,
            "turn_id": turn_id,
            "session_id": session_id,
            "user_text": user_text,
            "assistant_text": assistant_text,
            "created_at": now,
        }

    def recent_conversation_turns(self, limit: int = 6) -> list[dict]:
        limit = max(0, int(limit))
        if limit == 0:
            return []
        with self.connect() as db:
            rows = db.execute(
                """
                SELECT id, turn_id, session_id, user_text, assistant_text, created_at
                FROM conversation_turns
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [_turn_dict(row) for row in reversed(rows)]

    def search_conversation_turns(
        self,
        query: str,
        *,
        limit: int = 2,
        exclude_ids: set[int] | None = None,
    ) -> list[dict]:
        fts_query = _fts_query(query)
        limit = max(0, int(limit))
        if not fts_query or limit == 0:
            return []
        excluded = sorted(int(value) for value in (exclude_ids or set()))
        exclusion_sql = ""
        parameters: list[object] = [fts_query]
        if excluded:
            placeholders = ",".join("?" for _ in excluded)
            exclusion_sql = f" AND turn.id NOT IN ({placeholders})"
            parameters.extend(excluded)
        parameters.append(limit)
        with self.connect() as db:
            rows = db.execute(
                f"""
                SELECT turn.id, turn.turn_id, turn.session_id, turn.user_text,
                       turn.assistant_text, turn.created_at,
                       bm25(conversation_turns_fts, 1.0, 0.75, 0.0) AS score
                FROM conversation_turns_fts
                JOIN conversation_turns AS turn ON turn.id = conversation_turns_fts.rowid
                WHERE conversation_turns_fts MATCH ?{exclusion_sql}
                ORDER BY score ASC, turn.id DESC
                LIMIT ?
                """,
                parameters,
            ).fetchall()
        return [_turn_dict(row, include_score=True) for row in rows]

    def clear_conversation_turns(self) -> int:
        """Deletes every stored conversation turn (the AFTER DELETE trigger
        mirrors this into the FTS5 index automatically). Returns the number
        of rows removed."""
        with self.connect() as db:
            cur = db.execute("DELETE FROM conversation_turns")
            return cur.rowcount

    def clear_long_term_memories(self) -> int:
        """Deletes every long-term memory row outright (not a soft
        disable=0 like disable_memory) -- used for a full memory reset.
        Returns the number of rows removed."""
        with self.connect() as db:
            cur = db.execute("DELETE FROM long_term_memories")
            return cur.rowcount

    def journal_mode(self) -> str:
        with self.connect() as db:
            return str(db.execute("PRAGMA journal_mode").fetchone()[0]).lower()

    def fts5_enabled(self) -> bool:
        with self.connect() as db:
            return bool(db.execute("SELECT sqlite_compileoption_used('ENABLE_FTS5')").fetchone()[0])

    def checkpoint(self) -> None:
        with self.connect() as db:
            db.execute("PRAGMA wal_checkpoint(PASSIVE)")

    def active_memories(self, limit: int = 8) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                """
                SELECT id, fact, category, confidence, use_count, pinned
                FROM long_term_memories
                WHERE enabled = 1 AND (expires_at IS NULL OR expires_at > ?)
                ORDER BY pinned DESC, use_count DESC, updated_at DESC
                LIMIT ?
                """,
                (_now(), limit),
            ).fetchall()
            return [
                {
                    "id": row[0],
                    "content": row[1],
                    "category": row[2],
                    "confidence": row[3],
                    "priority": 10 if row[5] else 5 + int(row[4] or 0),
                    "active": True,
                }
                for row in rows
            ]

    def upsert_memory(
        self,
        fact: str,
        category: str = "other",
        memory_id: str | None = None,
        confidence: float = 0.75,
        pinned: bool = False,
    ) -> str:
        memory_id = memory_id or uuid.uuid4().hex
        now = _now()
        with self.connect() as db:
            db.execute(
                """
                INSERT INTO long_term_memories (id, fact, category, confidence, pinned, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET fact=excluded.fact, category=excluded.category,
                    confidence=excluded.confidence, pinned=excluded.pinned, updated_at=excluded.updated_at, enabled=1
                """,
                (memory_id, fact, category, confidence, int(pinned), now, now),
            )
        return memory_id

    def disable_memory(self, memory_id: str) -> bool:
        with self.connect() as db:
            cur = db.execute("UPDATE long_term_memories SET enabled=0, updated_at=? WHERE id=?", (_now(), memory_id))
            return cur.rowcount > 0

    def delete_memory(self, memory_id: str) -> bool:
        with self.connect() as db:
            cur = db.execute("DELETE FROM long_term_memories WHERE id=?", (memory_id,))
            return cur.rowcount > 0

    def save_feedback(self, record: dict) -> str:
        record_id = record.get("id") or uuid.uuid4().hex
        record["id"] = record_id
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO feedback (id, record_json, created_at) VALUES (?, ?, ?)",
                (record_id, json.dumps(record, ensure_ascii=False, sort_keys=True), _now()),
            )
        return record_id

    def _migrate(self) -> None:
        with self.connect() as db:
            journal_mode = str(db.execute("PRAGMA journal_mode=WAL").fetchone()[0]).lower()
            if journal_mode != "wal":
                raise RuntimeError(f"SQLite could not enable WAL mode for {self.path}.")
            for statement in SCHEMA:
                db.execute(statement)
            db.execute(
                "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (1, _now()),
            )
            version = int(db.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0])
            if version < 2:
                if not db.execute("SELECT sqlite_compileoption_used('ENABLE_FTS5')").fetchone()[0]:
                    raise RuntimeError("This Python SQLite build does not include FTS5 support.")
                for statement in CONVERSATION_SCHEMA:
                    db.execute(statement)
                db.execute("INSERT INTO conversation_turns_fts(conversation_turns_fts) VALUES ('rebuild')")
                db.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (2, _now()),
                )


def _turn_dict(row: sqlite3.Row, *, include_score: bool = False) -> dict:
    result = {
        "id": int(row["id"]),
        "turn_id": str(row["turn_id"]),
        "session_id": str(row["session_id"]),
        "user_text": str(row["user_text"]),
        "assistant_text": str(row["assistant_text"]),
        "created_at": str(row["created_at"]),
    }
    if include_score:
        result["score"] = float(row["score"])
    return result


def _fts_query(text: str, max_terms: int = 10) -> str:
    terms: list[str] = []
    for raw in re.findall(r"[^\W_]+(?:[-'][^\W_]+)*", str(text or "").lower(), flags=re.UNICODE):
        term = raw.strip("-'")
        if len(term) < 3 or term in _FTS_STOP_WORDS or term in terms:
            continue
        terms.append(term)
        if len(terms) >= max_terms:
            break
    return " OR ".join(f'"{term.replace(chr(34), chr(34) * 2)}"' for term in terms)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
    "did",
    "does",
    "doing",
    "good",
    "hello",
    "how",
    "the",
    "was",
    "were",
