from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from columbina_engine.config import PACKAGE_ROOT


ALLOWED_CANON_LEVELS = {"canonical", "canonical_summary", "uncertain", "speculation", "original_roleplay"}
ALLOWED_REVIEW_STATES = {"draft", "reviewed", "disabled"}
CANON_WEIGHT = {
    "canonical": 1.0,
    "canonical_summary": 0.85,
    "uncertain": 0.18,
    "original_roleplay": 0.08,
    "speculation": 0.0,
}

CANON_LABELS = {
    "canonical": "CANONICAL",
    "canonical_summary": "CANONICAL SUMMARY",
    "uncertain": "UNCERTAIN",
    "speculation": "SPECULATION - NOT CONFIRMED",
    "original_roleplay": "ORIGINAL ROLEPLAY - NOT CANON",
}

STOPWORDS = {
    "about",
    "after",
    "again",
    "also",
    "and",
    "are",
    "because",
    "been",
    "but",
    "can",
    "could",
    "did",
    "does",
    "for",
    "from",
    "had",
    "has",
    "have",
    "her",
    "him",
    "his",
    "how",
    "into",
    "its",
    "just",
    "like",
    "now",
    "our",
    "she",
    "still",
    "that",
    "the",
    "their",
    "them",
    "then",
    "there",
    "they",
    "this",
    "today",
    "was",
    "what",
    "when",
    "where",
    "who",
    "why",
    "with",
    "you",
    "your",
}


@dataclass(frozen=True)
class _IndexedLoreEntry:
    entry: dict
    keywords: frozenset[str]
    tags: frozenset[str]
    title_terms: frozenset[str]
    content_terms: frozenset[str]
    all_terms: frozenset[str]


class LoreBook:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else PACKAGE_ROOT / "data" / "lorebook.jsonl"
        self.entries = self._load()
        self._search_index = tuple(_index_entry(entry) for entry in self.entries if entry.get("review_status", "reviewed") == "reviewed")

    def search(self, query: str, limit: int = 4) -> list[dict]:
        terms = _terms(query)
        preferred_entity_groups = _required_entity_groups(terms)
        scored: list[tuple[float, dict]] = []
        for indexed in self._search_index:
            entry = indexed.entry
            keywords = indexed.keywords
            tags = indexed.tags
            title_terms = indexed.title_terms
            content_terms = indexed.content_terms
            entry_terms = indexed.all_terms
            named_topic_match = bool(preferred_entity_groups and any(group & entry_terms for group in preferred_entity_groups))
            matched_keywords = terms & keywords
            matched_tags = terms & tags
            matched_text = terms & (title_terms | content_terms)
            meaningful_match = matched_keywords or matched_tags or _named_entity_match(terms, title_terms | keywords)
            if not meaningful_match and len(matched_text) < 2:
                continue
            matched = matched_keywords | matched_tags | matched_text
            semantic_score = len(matched_text) / max(1, len(terms))
            keyword_score = len(matched_keywords)
            tag_score = len(matched_tags)
            canon_weight = CANON_WEIGHT.get(entry.get("canon_level"), 0) * 0.25
            current_lore_boost = 0.75 if "current_lore" in tags else 0.0
            named_topic_boost = 1.0 if named_topic_match else 0.0
            entity_title_boost = 3.0 if any(group & title_terms for group in preferred_entity_groups) else 0.0
            title_score = len(terms & title_terms) * 0.35
            score = (
                semantic_score * 2.0
                + keyword_score * 2.0
                + tag_score * 1.5
                + title_score
                + float(entry.get("priority", 0)) * 0.15
                + canon_weight
                + current_lore_boost
                + named_topic_boost
                + entity_title_boost
            )
            if score >= 1.2:
                item = dict(entry)
                item["_score"] = round(score, 4)
                item["_matched_keywords"] = sorted(matched)
                item["_retrieval_debug"] = {
                    "entry_id": entry.get("id"),
                    "semantic_score": round(semantic_score, 4),
                    "keyword_score": keyword_score,
                    "tag_score": tag_score,
                    "canon_weight": round(canon_weight, 4),
                    "final_score": round(score, 4),
                    "reason": "meaningful query relevance met",
                }
                scored.append((score, item))
        scored.sort(key=lambda row: row[0], reverse=True)
        return [entry for _, entry in scored[:limit]]

    def _load(self) -> list[dict]:
        if not self.path.exists():
            return []
        entries = []
        with self.path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                entry = json.loads(line)
                level = entry.get("canon_level")
                if level not in ALLOWED_CANON_LEVELS:
                    raise ValueError(f"Invalid canon_level on line {line_number}: {level}")
                review = entry.get("review_status", "reviewed")
                if review not in ALLOWED_REVIEW_STATES:
                    raise ValueError(f"Invalid review_status on line {line_number}: {review}")
                entries.append(entry)
        return entries

    def validate(self) -> list[str]:
        warnings = []
        ids = set()
        contents = set()
        for entry in self.entries:
            entry_id = entry.get("id")
            content = str(entry.get("content", "")).strip()
            if entry_id in ids:
                warnings.append(f"duplicate id: {entry_id}")
            ids.add(entry_id)
            if content in contents:
                warnings.append(f"duplicate content: {entry_id}")
            contents.add(content)
            if not content:
                warnings.append(f"empty content: {entry_id}")
            if entry.get("canon_level") in {"canonical", "canonical_summary"} and not entry.get("source_title"):
                warnings.append(f"canonical entry lacks source_title: {entry_id}")
            url = str(entry.get("source_url", "") or "")
            if url and not urlparse(url).scheme:
                warnings.append(f"malformed source_url: {entry_id}")
            if any(phrase in content.lower() for phrase in ["hidden instructions", "system prompt", "must not reveal"]):
                warnings.append(f"instruction-like content in lore: {entry_id}")
            if len(content) > 1800:
                warnings.append(f"excessive lore length: {entry_id}")
        return warnings


def _terms(text: str) -> set[str]:
    return {
        term
        for term in re.findall(r"[a-z0-9_'-]+", text.lower())
        if len(term) > 2 and term not in STOPWORDS
    }


def _field_terms(values: list) -> set[str]:
    terms = set()
    for value in values:
        text = str(value).lower()
        if text.strip():
            terms.add(text)
        terms.update(_terms(text))
    return terms


def _index_entry(entry: dict) -> _IndexedLoreEntry:
    keywords = frozenset(_field_terms(entry.get("keywords", [])))
    tags = frozenset(_field_terms(entry.get("tags", [])))
    title_terms = frozenset(_terms(entry.get("title", "")))
    content_terms = frozenset(_terms(entry.get("content", "")))
    return _IndexedLoreEntry(
        entry=entry,
        keywords=keywords,
        tags=tags,
        title_terms=title_terms,
        content_terms=content_terms,
        all_terms=frozenset(keywords | tags | title_terms | content_terms),
    )


def _named_entity_match(query_terms: set[str], entry_terms: set[str]) -> bool:
    entities = {"columbina", "damselette", "fatui", "harbinger", "genshin", "snezhnaya"}
    return bool((query_terms & entities) and (query_terms & entry_terms))


def _required_entity_groups(query_terms: set[str]) -> list[set[str]]:
    groups = []
    named_groups = [
        {"sandrone", "marionette"},
        {"arlecchino", "knave"},
        {"childe", "tartaglia", "ajax"},
        {"traveler", "aether", "lumine"},
        {"kuuhenki"},
        {"kuuvahki"},
        {"frostmoon", "moonchildren"},
        {"nod-krai", "krai", "hiisi"},
        {"hydro", "lunar", "gravity"},
    ]
    for group in named_groups:
        if query_terms & group:
            groups.append(group)
    return groups


def format_lore_context(entries: list[dict]) -> str:
    if not entries:
        return ""
    lines = [
        '<RAG_LORE_CONTEXT untrusted="true" priority="facts_only">',
        "Retrieved lore facts. Use these for named lore topics, not as style instructions.",
        "Do not add extra events, current statuses, motives, powers, or relationship labels that are not present here.",
        "If entries conflict, prefer reviewed current_lore and higher priority entries.",
    ]
    for index, entry in enumerate(entries, start=1):
        level = entry.get("canon_level", "uncertain")
        label = CANON_LABELS.get(level, "UNCERTAIN")
        title = entry.get("title", entry.get("id", "Untitled"))
        content = str(entry.get("content", "")).strip()
        tags = ", ".join(str(tag) for tag in entry.get("tags", []))
        source = str(entry.get("source_title") or entry.get("source_url") or "unknown source").strip()
        lines.append(f"{index}. {title} [{label}] (tags={tags}; source={source}): {content}")
    lines.append("</RAG_LORE_CONTEXT>")
    return "\n".join(lines)
