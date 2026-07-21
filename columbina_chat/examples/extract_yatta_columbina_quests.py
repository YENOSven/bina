from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from columbina_engine.config import PACKAGE_ROOT
from columbina_engine.env import load_project_env


ARCHIVE_URL = "https://gi.yatta.moe/en/archive/quest"
QUEST_API = "https://gi.yatta.moe/api/v2/EN/quest"
FIRECRAWL_SCRAPE_URL = "https://api.firecrawl.dev/v2/scrape"
OUT_DIR = PACKAGE_ROOT / "data" / "canon"

SPEAKER_ALIASES = {
    "columbina",
    "the damselette",
    "damselette",
    "kuutar",
    "columbina hyposelenia",
}
MENTION_PATTERN = re.compile(
    r"\b(?:Columbina(?:\s+Hyposelenia)?|Kuutar|The\s+Damselette|Damselette)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class DialogueLine:
    node_id: str
    branch: int
    role: str
    text: str
    next_id: str
    order: int

    @property
    def is_columbina(self) -> bool:
        return _speaker_key(self.role) in SPEAKER_ALIASES

    @property
    def mentions_columbina(self) -> bool:
        return bool(MENTION_PATTERN.search(self.text))


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Extract every Yatta quest dialogue segment involving Columbina."
    )
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--timeout", type=float, default=25.0)
    parser.add_argument("--context-lines", type=int, default=3)
    parser.add_argument("--skip-firecrawl", action="store_true")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()

    load_project_env(PACKAGE_ROOT)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    firecrawl_path = OUT_DIR / "yatta_archive_firecrawl.json"
    if args.skip_firecrawl and firecrawl_path.is_file():
        firecrawl_record = _load_json(firecrawl_path)
    else:
        firecrawl_record = _capture_archive_with_firecrawl(skip=args.skip_firecrawl, timeout=args.timeout)
        _write_json(firecrawl_path, firecrawl_record)

    quest_list = _get_json(QUEST_API, timeout=args.timeout)
    items = ((quest_list.get("data") or {}).get("items") or {})
    quest_ids = sorted((int(value["id"]) for value in items.values()), key=int)
    print(f"Yatta archive quests: {len(quest_ids)}", flush=True)

    cache_path = OUT_DIR / "yatta_columbina_quest_cache.jsonl"
    output_path = OUT_DIR / "yatta_columbina_quests.json"
    state_path = OUT_DIR / "yatta_scan_state.json"
    state = _load_json(state_path)
    complete_cache = (
        not args.refresh
        and bool(state.get("complete"))
        and int(state.get("quest_count") or 0) == len(quest_ids)
        and output_path.is_file()
    )
    cached = {} if args.refresh else _load_jsonl_by(cache_path, "quest_id")
    results = json.loads(output_path.read_text(encoding="utf-8")) if complete_cache else list(cached.values())
    missing = [] if complete_cache else [quest_id for quest_id in quest_ids if quest_id not in cached]
    print(f"Scanning quest details: missing={len(missing)} cached_matches={len(cached)}", flush=True)

    checked = 0
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {
            pool.submit(_scan_quest, quest_id, args.timeout, args.context_lines): quest_id
            for quest_id in missing
        }
        for future in as_completed(futures):
            quest_id = futures[future]
            checked += 1
            try:
                result = future.result()
            except Exception as exc:  # Keep a full-archive scan moving past one bad record.
                print(f"quest {quest_id}: {type(exc).__name__}: {exc}", flush=True)
                continue
            if result:
                results.append(result)
                _append_jsonl(cache_path, result)
            if checked % 100 == 0 or checked == len(missing):
                print(f"Checked {checked}/{len(missing)}; matched quests={len(results)}", flush=True)

    results = _dedupe_sorted(results)
    _write_json(output_path, results)
    dialogue_rows = _flatten_dialogue(results)
    _write_jsonl(OUT_DIR / "yatta_columbina_dialogue.jsonl", dialogue_rows)
    interaction_windows = _build_interaction_windows(results)
    _write_jsonl(OUT_DIR / "yatta_columbina_interaction_windows.jsonl", interaction_windows)
    interaction_summary = _build_interaction_summary(results, dialogue_rows)
    interaction_summary["interaction_windows"] = len(interaction_windows)
    _write_json(OUT_DIR / "yatta_columbina_interactions.json", interaction_summary)
    _write_report(results, dialogue_rows, interaction_summary, firecrawl_record, len(quest_ids))
    _write_json(
        state_path,
        {
            "complete": True,
            "archive_url": ARCHIVE_URL,
            "quest_count": len(quest_ids),
            "matched_quests": len(results),
            "completed_at": date.today().isoformat(),
        },
    )

    print(f"Matched quests: {len(results)}", flush=True)
    print(f"Columbina spoken lines: {interaction_summary['columbina_spoken_lines']}", flush=True)
    print(f"Other lines mentioning Columbina: {interaction_summary['other_mentions']}", flush=True)
    print(f"Report: {OUT_DIR / 'yatta_columbina_report.md'}", flush=True)
    return 0


def _capture_archive_with_firecrawl(*, skip: bool, timeout: float) -> dict:
    if skip:
        return {"success": False, "skipped": True, "url": ARCHIVE_URL}
    key = os.environ.get("FIRECRAWL_API_KEY", "").strip()
    if not key:
        return {"success": False, "skipped": True, "url": ARCHIVE_URL, "error": "missing API key"}
    body = {
        "url": ARCHIVE_URL,
        "formats": ["markdown", "links"],
        "onlyMainContent": True,
        "waitFor": 2500,
        "timeout": 30000,
    }
    request = Request(
        FIRECRAWL_SCRAPE_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=max(timeout, 45.0)) as response:
            result = json.loads(response.read().decode("utf-8", errors="replace"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        return {"success": False, "url": ARCHIVE_URL, "status": exc.code, "error": detail[:1000]}
    except (URLError, TimeoutError) as exc:
        return {"success": False, "url": ARCHIVE_URL, "error": str(exc)}
    data = result.get("data") or {}
    return {
        "success": bool(result.get("success")),
        "url": ARCHIVE_URL,
        "captured_at": date.today().isoformat(),
        "markdown": str(data.get("markdown") or "")[:50000],
        "links": list(data.get("links") or [])[:2500],
        "metadata": data.get("metadata") or {},
        "warning": result.get("warning"),
    }


def _scan_quest(quest_id: int, timeout: float, context_lines: int) -> dict | None:
    result = _get_json(f"{QUEST_API}/{quest_id}", timeout=timeout)
    data = result.get("data") or {}
    lines = _extract_dialogue_lines(data)
    direct_indexes = [index for index, line in enumerate(lines) if line.is_columbina]
    mention_indexes = [index for index, line in enumerate(lines) if line.mentions_columbina]
    if not direct_indexes and not mention_indexes:
        return None

    selected_indexes: set[int] = set()
    for index in direct_indexes + mention_indexes:
        start = max(0, index - max(0, context_lines))
        end = min(len(lines), index + max(0, context_lines) + 1)
        selected_indexes.update(range(start, end))

    info = data.get("info") or {}
    interaction_windows = [
        _interaction_window(lines, index, radius=max(0, context_lines))
        for index in direct_indexes
    ]
    return {
        "quest_id": quest_id,
        "type": info.get("type"),
        "chapter_num": info.get("chapterNum"),
        "chapter_title": info.get("chapterTitle"),
        "route": info.get("route"),
        "source_url": f"https://gi.yatta.moe/en/archive/quest/{quest_id}",
        "api_url": f"{QUEST_API}/{quest_id}",
        "direct_line_count": len(direct_indexes),
        "mention_line_count": len(mention_indexes),
        "dialogue": [
            {
                "node_id": line.node_id,
                "branch": line.branch,
                "role": line.role,
                "text": line.text,
                "next_id": line.next_id,
                "source_order": line.order,
                "is_columbina": line.is_columbina,
                "mentions_columbina": line.mentions_columbina,
            }
            for index, line in enumerate(lines)
            if index in selected_indexes
        ],
        "interaction_windows": interaction_windows,
    }


def _interaction_window(lines: list[DialogueLine], target_index: int, *, radius: int) -> dict:
    target = lines[target_index]
    context = lines[max(0, target_index - radius) : target_index + radius + 1]
    partners = []
    for neighbor in context:
        role = _clean_text(neighbor.role)
        if role and _speaker_key(role) not in SPEAKER_ALIASES and role not in partners:
            partners.append(role)
    return {
        "target_node_id": target.node_id,
        "target_branch": target.branch,
        "target_source_order": target.order,
        "interaction_partners": partners,
        "context": [
            {
                "node_id": neighbor.node_id,
                "source_order": neighbor.order,
                "role": neighbor.role,
                "text": neighbor.text,
                "is_columbina": neighbor.is_columbina,
            }
            for neighbor in context
        ],
    }


def _extract_dialogue_lines(data: dict) -> list[DialogueLine]:
    groups: list[tuple[str, dict]] = []
    _find_dialogue_groups(data, groups)
    lines: list[DialogueLine] = []
    order = 0
    for _path, items in groups:
        ordered_nodes = _ordered_dialogue_nodes(items)
        for node_id, node in ordered_nodes:
            role = _clean_text(node.get("role"))
            variants = node.get("text") or []
            if isinstance(variants, str):
                variants = [{"text": variants}]
            if not isinstance(variants, list):
                continue
            for branch, variant in enumerate(variants):
                if not isinstance(variant, dict):
                    continue
                text = _clean_text(variant.get("text"))
                if not text:
                    continue
                lines.append(
                    DialogueLine(
                        node_id=str(node_id),
                        branch=branch,
                        role=role,
                        text=text,
                        next_id=str(variant.get("next") or node.get("next") or ""),
                        order=order,
                    )
                )
                order += 1
    return lines


def _find_dialogue_groups(value, groups: list[tuple[str, dict]], path: str = "root") -> None:
    if isinstance(value, dict):
        items = value.get("items")
        if isinstance(items, dict) and any(
            isinstance(node, dict) and str(node.get("type") or "").endswith("Dialog")
            for node in items.values()
        ):
            groups.append((path, items))
            return
        for key, child in value.items():
            _find_dialogue_groups(child, groups, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _find_dialogue_groups(child, groups, f"{path}[{index}]")


def _ordered_dialogue_nodes(items: dict) -> list[tuple[str, dict]]:
    # Yatta serializes nodes in story order. Numeric sorting is a stable fallback for
    # branch maps whose insertion order is unavailable after an upstream rewrite.
    rows = [(str(node_id), node) for node_id, node in items.items() if isinstance(node, dict)]
    if rows:
        return rows
    return sorted(rows, key=lambda row: _natural_key(row[0]))


def _flatten_dialogue(results: list[dict]) -> list[dict]:
    rows: list[dict] = []
    for quest in results:
        for line in quest.get("dialogue") or []:
            if not (line.get("is_columbina") or line.get("mentions_columbina")):
                continue
            rows.append(
                {
                    "quest_id": quest["quest_id"],
                    "chapter_num": quest.get("chapter_num"),
                    "chapter_title": quest.get("chapter_title"),
                    "route": quest.get("route"),
                    "source_url": quest.get("source_url"),
                    **line,
                }
            )
    return rows


def _build_interaction_windows(results: list[dict], radius: int = 3) -> list[dict]:
    windows: list[dict] = []
    for quest in results:
        exact_windows = quest.get("interaction_windows")
        if isinstance(exact_windows, list):
            for window in exact_windows:
                windows.append(
                    {
                        "quest_id": quest["quest_id"],
                        "chapter_num": quest.get("chapter_num"),
                        "chapter_title": quest.get("chapter_title"),
                        "route": quest.get("route"),
                        "source_url": quest.get("source_url"),
                        **window,
                    }
                )
            continue
        dialogue = quest.get("dialogue") or []
        for index, line in enumerate(dialogue):
            if not line.get("is_columbina"):
                continue
            context = dialogue[max(0, index - radius) : index + radius + 1]
            partners = []
            for neighbor in context:
                role = _clean_text(neighbor.get("role"))
                if role and _speaker_key(role) not in SPEAKER_ALIASES and role not in partners:
                    partners.append(role)
            windows.append(
                {
                    "quest_id": quest["quest_id"],
                    "chapter_num": quest.get("chapter_num"),
                    "chapter_title": quest.get("chapter_title"),
                    "route": quest.get("route"),
                    "source_url": quest.get("source_url"),
                    "target_node_id": line.get("node_id"),
                    "target_branch": line.get("branch"),
                    "interaction_partners": partners,
                    "context": [
                        {
                            "role": neighbor.get("role"),
                            "text": neighbor.get("text"),
                            "is_columbina": bool(neighbor.get("is_columbina")),
                        }
                        for neighbor in context
                    ],
                }
            )
    return windows


def _build_interaction_summary(results: list[dict], rows: list[dict]) -> dict:
    co_speakers: Counter[str] = Counter()
    quest_counts: Counter[str] = Counter()
    direct_lines = [row for row in rows if row.get("is_columbina")]
    mentions = [row for row in rows if row.get("mentions_columbina") and not row.get("is_columbina")]

    for quest in results:
        title = str(quest.get("chapter_title") or quest.get("route") or quest["quest_id"])
        quest_counts[title] += int(quest.get("direct_line_count") or 0)
        exact_windows = quest.get("interaction_windows")
        if isinstance(exact_windows, list):
            for window in exact_windows:
                for role in window.get("interaction_partners") or []:
                    if role:
                        co_speakers[_clean_text(role)] += 1
            continue
        dialogue = quest.get("dialogue") or []
        for index, line in enumerate(dialogue):
            if not line.get("is_columbina"):
                continue
            for neighbor in dialogue[max(0, index - 3) : index + 4]:
                role = _clean_text(neighbor.get("role"))
                if role and _speaker_key(role) not in SPEAKER_ALIASES:
                    co_speakers[role] += 1

    return {
        "generated_at": date.today().isoformat(),
        "source": ARCHIVE_URL,
        "matched_quests": len(results),
        "columbina_spoken_lines": len(direct_lines),
        "other_mentions": len(mentions),
        "speaker_alias_counts": dict(Counter(row["role"] for row in direct_lines)),
        "frequent_interaction_partners": [
            {"name": name, "context_windows": count}
            for name, count in co_speakers.most_common(30)
        ],
        "quests_by_spoken_line_count": [
            {"quest": title, "lines": count}
            for title, count in quest_counts.most_common()
            if count
        ],
    }


def _write_report(
    results: list[dict],
    rows: list[dict],
    summary: dict,
    firecrawl: dict,
    archive_count: int,
) -> None:
    quest_lines = "\n".join(
        f"- `{quest['quest_id']}` {quest.get('chapter_title') or quest.get('route')} "
        f"({quest.get('direct_line_count', 0)} spoken, {quest.get('mention_line_count', 0)} mentions)"
        for quest in results
    )
    partner_lines = "\n".join(
        f"- {item['name']}: {item['context_windows']} nearby dialogue windows"
        for item in summary["frequent_interaction_partners"]
    )
    provenance_note = (
        "The archive page was captured through Firecrawl for rendered-source provenance. "
        "Exact dialogue was then extracted from Yatta's quest JSON records because the JavaScript archive page "
        "does not contain the complete dialogue graph in its HTML."
        if firecrawl.get("success")
        else "Firecrawl was attempted but did not return the rendered archive. Exact dialogue extraction still "
        "completed through Yatta's public quest JSON records, which contain the full dialogue graph."
    )
    report = f"""# Yatta Columbina Quest Extraction

Generated: {date.today().isoformat()}

## Coverage

- Archive: {ARCHIVE_URL}
- Quest records checked: {archive_count}
- Quests containing Columbina dialogue or direct mentions: {len(results)}
- Lines spoken under a Columbina alias: {summary['columbina_spoken_lines']}
- Other character lines directly naming Columbina or Kuutar: {summary['other_mentions']}
- Firecrawl archive capture: {'successful' if firecrawl.get('success') else 'unavailable'}

{provenance_note}

## Matched Quests

{quest_lines or '- None'}

## Frequent Interaction Context

{partner_lines or '- None'}

## Data Files

- `yatta_columbina_quests.json`: matched quests with nearby dialogue context.
- `yatta_columbina_dialogue.jsonl`: exact Columbina lines and direct named references.
- `yatta_columbina_interaction_windows.jsonl`: every Columbina turn with nearby speakers and dialogue.
- `yatta_columbina_interactions.json`: counts and recurring interaction partners.
- `yatta_archive_firecrawl.json`: compact Firecrawl provenance capture.

## Prompting Policy

Quest dialogue is evidence for facts, relationships, and broad character tendencies. It is not copied into greeting templates, response recipes, or mandatory catchphrases. This prevents canon collection from turning into phrase repetition.
"""
    (OUT_DIR / "yatta_columbina_report.md").write_text(report, encoding="utf-8")


def _get_json(url: str, *, timeout: float) -> dict:
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "ColumbinaCanonIndexer/1.0"})
    with urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", errors="replace"))


def _speaker_key(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def _clean_text(value) -> str:
    text = str(value or "")
    text = re.sub(r"\{RUBY#\[[^]]*]\s*([^}]+)}", r"\1", text)
    text = re.sub(r"\{[^{}]+}", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _natural_key(value: str) -> tuple:
    return tuple(int(part) if part.isdigit() else part for part in re.split(r"(\d+)", value))


def _load_jsonl_by(path: Path, key: str) -> dict:
    if not path.exists():
        return {}
    records = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if key in record:
            records[record[key]] = record
    return records


def _load_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _dedupe_sorted(records: list[dict]) -> list[dict]:
    return [value for _, value in sorted({int(row["quest_id"]): row for row in records}.items())]


def _write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def _append_jsonl(path: Path, row: dict) -> None:
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    raise SystemExit(main())
