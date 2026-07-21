from __future__ import annotations

import json
import re
import sqlite3
import threading
from pathlib import Path

import yaml

from columbina_engine.config import PACKAGE_ROOT


DEFAULT_SOURCE = PACKAGE_ROOT / "data" / "canon" / "yatta_columbina_dialogue.jsonl"
DEFAULT_DATABASE = PACKAGE_ROOT / "data" / "canon" / "yatta_columbina.sqlite3"
DEFAULT_FACTS = PACKAGE_ROOT / "data" / "canon" / "entity_facts.yaml"
CANON_SCHEMA_VERSION = "2"

ENTITY_ALIASES = {
    "arlecchino": ("arlecchino", "knave"),
    "damselette": ("damselette", "columbina"),
    "kuutar": ("kuutar", "columbina"),
    "sandrone": ("sandrone", "marionette"),
    "tartaglia": ("tartaglia", "childe"),
}

LORE_MARKERS = frozenset(
    {
        "abyss",
        "arlecchino",
        "childe",
        "dainsleif",
        "damselette",
        "dottore",
        "fatui",
        "frostmoon",
        "harbinger",
        "hiisi",
        "kuuhenki",
        "kuutar",
        "kuuvahki",
        "lauma",
        "marionette",
        "moon",
        "moonchanter",
        "nod-krai",
        "nodkrai",
        "rosalyne",
        "sandrone",
        "snezhnaya",
        "tartaglia",
        "traveler",
        "tsaritsa",
    }
)

STOP_WORDS = frozenset(
    {
        "a",
        "about",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "between",
        "but",
        "columbina",
        "did",
        "do",
        "does",
        "feel",
        "for",
        "from",
        "happen",
        "happened",
        "had",
        "has",
        "have",
        "her",
        "herself",
        "him",
        "his",
        "how",
        "i",
        "in",
        "is",
        "it",
        "know",
        "me",
        "of",
        "on",
        "or",
        "other",
        "relationship",
        "say",
        "she",
        "tell",
        "that",
        "the",
        "their",
        "them",
        "they",
        "think",
        "to",
        "was",
        "were",
        "what",
        "when",
        "where",
        "who",
        "why",
        "with",
        "you",
        "your",
    }
)


class QuestCanonStore:
    """Local mixture-of-retrievers over exact quest dialogue involving Columbina."""

    def __init__(
        self,
        source_path: str | Path = DEFAULT_SOURCE,
        database_path: str | Path = DEFAULT_DATABASE,
        facts_path: str | Path | None = None,
    ):
        self.source_path = Path(source_path)
        self.database_path = Path(database_path)
        if facts_path is None and self.source_path.resolve() == DEFAULT_SOURCE.resolve():
            facts_path = DEFAULT_FACTS
        self.facts_path = Path(facts_path) if facts_path else None
        self._fact_cards = _read_fact_cards(self.facts_path)
        self._lock = threading.RLock()
        self._connection: sqlite3.Connection | None = None
        self.last_diagnostics: dict[str, int] = {}

    def available(self) -> bool:
        return self.source_path.is_file()

    def search(self, query: str, *, limit: int = 3) -> list[dict]:
        terms = _query_terms(query)
        if not terms or not self.available() or limit <= 0:
            self.last_diagnostics = {"terms": len(terms), "candidates": 0, "selected": 0}
            return []
        with self._lock:
            connection = self._connect()
            expression = " OR ".join(f'"{term.replace(chr(34), chr(34) * 2)}"' for term in terms)
            rows = connection.execute(
                """
                SELECT quest_id, chapter_title, route, role, text, source_url,
                       node_id, source_order, is_columbina, mentions_columbina,
                       bm25(canon_dialogue) AS score
                FROM canon_dialogue
                WHERE canon_dialogue MATCH ?
                ORDER BY score
                LIMIT ?
                """,
                (expression, max(100, int(limit) * 50)),
            ).fetchall()
            fact_matches = _matching_fact_cards(query, self._fact_cards)
            selected = self._mix_experts(
                connection,
                rows,
                terms,
                fact_matches=fact_matches,
                limit=max(1, int(limit)),
            )
        self.last_diagnostics = {
            "terms": len(terms),
            "candidates": len(rows),
            "voice_candidates": sum(1 for row in rows if int(row[8] or 0)),
            "reference_candidates": sum(1 for row in rows if not int(row[8] or 0)),
            "fact_candidates": len(fact_matches),
            "selected": len(selected),
        }
        return selected

    def _mix_experts(
        self,
        connection: sqlite3.Connection,
        rows: list[sqlite3.Row],
        terms: list[str],
        *,
        fact_matches: list[dict],
        limit: int,
    ) -> list[dict]:
        ranked = sorted(rows, key=lambda row: _evidence_rank(row, terms), reverse=True)
        direct_voice = [row for row in ranked if int(row[8] or 0)]
        outside_reference = [row for row in ranked if not int(row[8] or 0)]
        scene_rows = self._scene_context(connection, ranked[: min(4, len(ranked))])
        expert_lists = (
            ("direct_voice", direct_voice),
            ("outside_reference", outside_reference),
            ("scene_context", scene_rows),
            ("lexical_fallback", ranked),
        )

        selected: list[dict] = []
        seen: set[str] = set()
        for fact in fact_matches:
            key = re.sub(r"\W+", " ", fact["content"].casefold()).strip()
            if key and key not in seen:
                seen.add(key)
                selected.append(fact)
            if len(selected) >= limit:
                return selected
        for expert, candidates in expert_lists:
            for row in candidates:
                item = _row_to_item(row, expert=expert)
                key = re.sub(r"\W+", " ", item["content"].casefold()).strip()
                if not key or key in seen:
                    continue
                seen.add(key)
                selected.append(item)
                break
            if len(selected) >= limit:
                return selected

        for row in ranked:
            if len(selected) >= limit:
                break
            item = _row_to_item(row, expert="lexical_fallback")
            key = re.sub(r"\W+", " ", item["content"].casefold()).strip()
            if key and key not in seen:
                seen.add(key)
                selected.append(item)
        return selected

    @staticmethod
    def _scene_context(connection: sqlite3.Connection, anchors: list[sqlite3.Row]) -> list[sqlite3.Row]:
        nearby: list[sqlite3.Row] = []
        seen: set[tuple[int, int]] = set()
        for anchor in anchors:
            quest_id = int(anchor[0] or 0)
            source_order = int(anchor[7] or 0)
            if not quest_id or not source_order:
                continue
            rows = connection.execute(
                """
                SELECT quest_id, chapter_title, route, role, text, source_url,
                       node_id, source_order, is_columbina, mentions_columbina, 0.0 AS score
                FROM canon_dialogue
                WHERE quest_id = ? AND source_order BETWEEN ? AND ? AND source_order != ?
                ORDER BY ABS(source_order - ?), source_order
                LIMIT 4
                """,
                (quest_id, source_order - 8, source_order + 8, source_order, source_order),
            ).fetchall()
            for row in rows:
                key = (int(row[0] or 0), int(row[7] or 0))
                if key not in seen:
                    seen.add(key)
                    nearby.append(row)
        return nearby

    def close(self) -> None:
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

    def _connect(self) -> sqlite3.Connection:
        if self._connection is not None:
            return self._connection
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.database_path, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS canon_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        current_columns = {
            str(row[1]) for row in connection.execute("PRAGMA table_info(canon_dialogue)").fetchall()
        }
        required_columns = {
            "quest_id",
            "chapter_title",
            "route",
            "role",
            "text",
            "source_url",
            "node_id",
            "source_order",
            "is_columbina",
            "mentions_columbina",
        }
        if current_columns and current_columns != required_columns:
            connection.execute("DROP TABLE canon_dialogue")
        connection.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS canon_dialogue USING fts5(
                quest_id UNINDEXED,
                chapter_title,
                route,
                role,
                text,
                source_url UNINDEXED,
                node_id UNINDEXED,
                source_order UNINDEXED,
                is_columbina UNINDEXED,
                mentions_columbina UNINDEXED,
                tokenize='unicode61 remove_diacritics 2'
            )
            """
        )
        source_signature = f"{CANON_SCHEMA_VERSION}:{_source_signature(self.source_path)}"
        stored = connection.execute(
            "SELECT value FROM canon_meta WHERE key = 'source_signature'"
        ).fetchone()
        if stored is None or stored[0] != source_signature:
            self._rebuild(connection, source_signature)
        self._connection = connection
        return connection

    def _rebuild(self, connection: sqlite3.Connection, source_signature: str) -> None:
        rows = []
        for line in self.source_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            text = _clean_source_text(record.get("text"))
            if not text or text == "..." or not re.search(r"[A-Za-z0-9]", text):
                continue
            rows.append(
                (
                    int(record.get("quest_id") or 0),
                    str(record.get("chapter_title") or record.get("route") or ""),
                    str(record.get("route") or ""),
                    str(record.get("role") or ""),
                    text,
                    str(record.get("source_url") or ""),
                    str(record.get("node_id") or ""),
                    int(record.get("source_order") or 0),
                    1 if record.get("is_columbina") else 0,
                    1 if record.get("mentions_columbina") else 0,
                )
            )
        with connection:
            connection.execute("DELETE FROM canon_dialogue")
            connection.executemany(
                "INSERT INTO canon_dialogue VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
            connection.execute(
                "INSERT OR REPLACE INTO canon_meta(key, value) VALUES ('source_signature', ?)",
                (source_signature,),
            )


def should_lookup_quest_canon(query: str) -> bool:
    normalized = _normalize(query)
    if not normalized:
        return False
    if any(marker in normalized for marker in LORE_MARKERS):
        return True
    return bool(
        re.search(
            r"\b(where (?:do|did) you (?:live|come from)|who (?:are|were) you|your "
            r"(?:origin|past|history|home|title|power|powers|former life|old life)|"
            r"why did you leave|are you still a harbinger)\b",
            normalized,
        )
    )


def format_quest_canon(entries: list[dict], *, query: str = "") -> str:
    if not entries:
        return ""
    lines = [
        "Local canon facts and relationship continuity selected by independent retrieval experts. "
        "These facts outrank conflicting assumptions in the latest message. Use only what they support, "
        "do not fill gaps with plausible events, and do not imitate or quote source dialogue by default.",
    ]
    conflicts = _premise_conflicts(query, entries)
    if conflicts:
        lines.append("Detected premise conflicts in the latest message:")
        lines.extend(f"- {conflict}" for conflict in conflicts)
        lines.append("Correct every detected premise conflict naturally before answering the question.")
    for entry in entries:
        if entry.get("retrieval_expert") == "entity_fact":
            facts = entry.get("facts") or [entry.get("content")]
            for fact in facts:
                if str(fact or "").strip():
                    lines.append(f"- Verified {entry.get('title')} fact: {str(fact).strip()}")
            continue
        lines.append(
            f"- {entry.get('title')} | {entry.get('role')}: {entry.get('content')}"
        )
    return "\n".join(lines)


def _query_terms(query: str) -> list[str]:
    normalized = _normalize(query)
    raw_terms = re.findall(r"[a-z0-9][a-z0-9'-]+", normalized)
    terms: list[str] = []
    for term in raw_terms:
        if term in STOP_WORDS or len(term) < 3:
            continue
        for alias in ENTITY_ALIASES.get(term, (term,)):
            if alias not in terms:
                terms.append(alias)
    if should_lookup_quest_canon(query) and not any(term in LORE_MARKERS for term in terms):
        for expansion in ("kuutar", "damselette", "columbina", "hiisi", "moon"):
            if expansion not in terms:
                terms.append(expansion)
    return terms[:8]


def _normalize(value: str) -> str:
    text = str(value or "").casefold().replace("nod krai", "nod-krai")
    return re.sub(r"\s+", " ", text).strip()


def _source_signature(path: Path) -> str:
    stat = path.stat()
    return f"{stat.st_size}:{stat.st_mtime_ns}"


def _evidence_rank(row: sqlite3.Row, terms: list[str]) -> float:
    text = str(row[4] or "")
    normalized = text.casefold()
    words = re.findall(r"[a-z0-9][a-z0-9'-]+", normalized)
    term_hits = sum(1 for term in terms if term in normalized)
    direct_bonus = 100.0 if int(row[8] or 0) else 0.0
    substance = min(len(words), 32)
    short_penalty = 80.0 if len(words) < 6 else 0.0
    aside_penalty = 12.0 if text.lstrip().startswith("(") else 0.0
    placeholder_penalty = 20.0 if "#" in text else 0.0
    return direct_bonus + term_hits * 20.0 + substance - short_penalty - aside_penalty - placeholder_penalty


def _row_to_item(row: sqlite3.Row, *, expert: str) -> dict:
    return {
        "id": f"yatta-{int(row[0] or 0)}-{int(row[7] or 0)}",
        "quest_id": int(row[0] or 0),
        "title": str(row[1] or "Quest dialogue"),
        "route": str(row[2] or ""),
        "role": str(row[3] or "Narration"),
        "content": _clean_source_text(row[4]),
        "source_url": str(row[5] or ""),
        "source_kind": "yatta_quest_dialogue",
        "retrieval_expert": expert,
        "source_order": int(row[7] or 0),
        "is_columbina": bool(row[8]),
    }


def _clean_source_text(value: object) -> str:
    text = str(value or "").strip()
    replacements = {
        "\u00e2\u20ac\u201d": "\u2014",
        "\u00e2\u20ac\u201c": "\u2013",
        "\u00e2\u20ac\u2122": "'",
        "\u00e2\u20ac\u02dc": "'",
        "\u00e2\u20ac\u0153": '"',
        "\u00e2\u20ac\u009d": '"',
        "\u00e2\u20ac\u00a6": "...",
        "\u00e2\u2122\u00aa": "\u266a",
    }
    for source, replacement in replacements.items():
        text = text.replace(source, replacement)
    return re.sub(r"\s+", " ", text).strip()


def _read_fact_cards(path: Path | None) -> list[dict]:
    if path is None or not path.is_file():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    cards: list[dict] = []
    for entity_id, value in (data.get("entities") or {}).items():
        aliases = [str(alias).casefold().strip() for alias in value.get("aliases", []) if str(alias).strip()]
        facts = [_clean_source_text(fact) for fact in value.get("facts", []) if _clean_source_text(fact)]
        if not aliases or not facts:
            continue
        cards.append(
            {
                "entity_id": str(entity_id),
                "aliases": aliases,
                "facts": facts,
                "attributes": dict(value.get("attributes") or {}),
                "evidence": [str(item) for item in value.get("evidence", [])],
            }
        )
    return cards


def _matching_fact_cards(query: str, cards: list[dict]) -> list[dict]:
    normalized = _normalize(query)
    matches: list[dict] = []
    for card in cards:
        aliases = card.get("aliases", [])
        matched_alias = next((alias for alias in aliases if alias in normalized), "")
        if not matched_alias:
            continue
        content = " ".join(card.get("facts", []))
        matches.append(
            {
                "id": f"canon-fact-{card['entity_id']}",
                "quest_id": 0,
                "title": str(card["entity_id"]).replace("_", " ").title(),
                "route": "",
                "role": "Canon facts",
                "content": content,
                "source_url": "",
                "source_kind": "curated_quest_facts",
                "retrieval_expert": "entity_fact",
                "source_order": 0,
                "is_columbina": False,
                "evidence": list(card.get("evidence", [])),
                "matched_alias": matched_alias,
                "facts": list(card.get("facts", [])),
                "attributes": dict(card.get("attributes") or {}),
            }
        )
    return matches


def _premise_conflicts(query: str, entries: list[dict]) -> list[str]:
    normalized = _normalize(query)
    if not normalized:
        return []
    conflicts: list[str] = []
    for entry in entries:
        if entry.get("retrieval_expert") != "entity_fact":
            continue
        entity = str(entry.get("title") or "The named character")
        attributes = entry.get("attributes") or {}
        gender = str(attributes.get("gender") or "").casefold()
        if gender == "woman" and re.search(r"\b(he|him|his|man|male)\b", normalized):
            conflicts.append(
                f"{entity} is a woman; male references to her in the user message are not canon."
            )
        elif gender == "man" and re.search(r"\b(she|her|hers|woman|female)\b", normalized):
            conflicts.append(
                f"{entity} is a man; female references to him in the user message are not canon."
            )
        if attributes.get("alive") is True and re.search(
            r"\b(dead|died|deceased|killed|passed away|gone forever)\b", normalized
        ):
            conflicts.append(
                f"{entity} is alive in the latest retrieved canon; the death premise is not canon."
            )
    return list(dict.fromkeys(conflicts))


def find_canon_conflicts(text: str, entries: list[dict]) -> list[str]:
    """Return structured-fact conflicts without judging style or wording."""

    return _premise_conflicts(text, entries)
