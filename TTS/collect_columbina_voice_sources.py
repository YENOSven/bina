from __future__ import annotations

import argparse
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

import requests


ROOT = Path(__file__).resolve().parent
WORKSPACE_ROOT = ROOT.parent
PROJECT_ROOT = ROOT.parent / "columbina_mistral"
OUT_DIR = ROOT / "fine_tuning" / "source_inventory"
MANIFEST_PATH = OUT_DIR / "columbina_voice_source_manifest.json"
CANDIDATES_PATH = OUT_DIR / "columbina_dialogue_candidates.jsonl"
SEGMENTS_PATH = OUT_DIR / "columbina_voice_segments.jsonl"

FANDOM_API = "https://genshin-impact.fandom.com/api.php"
FIRECRAWL_SCRAPE_URL = "https://api.firecrawl.dev/v1/scrape"

SEED_URLS = [
    "https://genshin-impact.fandom.com/wiki/Columbina/Voice-Overs",
    "https://genshin-impact.fandom.com/wiki/Columbina/Profile",
    "https://genshin-impact.fandom.com/wiki/Columbina/Storyline",
    "https://genshin-impact.fandom.com/wiki/The_Moon_Adorning_the_Night",
    "https://genshin-impact.fandom.com/wiki/The_Dark_Side_of_Memory",
    "https://genshin-impact.fandom.com/wiki/The_First_Sliver_of_Moonlight",
    "https://genshin-impact.fandom.com/wiki/Where_Does_Her_Name_Rest%3F",
    "https://genshin-impact.fandom.com/wiki/Where_Our_Space_and_Time_Intersect",
    "https://genshin-impact.fandom.com/wiki/Come_Play_With_the_Moon",
    "https://genshin-impact.fandom.com/wiki/The_Night_the_Moon_Returns_Home",
    "https://genshin-impact.fandom.com/wiki/Return_to_the_Moon",
    "https://genshin-impact.fandom.com/wiki/Her_Past",
    "https://genshin-impact.fandom.com/wiki/Stories_Make_the_Best_Pastries",
    "https://genshin-impact.fandom.com/wiki/Just_Like_Old_Times",
    "https://genshin-impact.fandom.com/wiki/Silvermoon_Hall%3A_Selenic_Chronicles",
    "https://wiki.hoyolab.com/m/genshin/entry/9121?lang=en-us",
]


def read_env_value(name: str) -> str | None:
    value = os.environ.get(name)
    if value:
        return value
    for env_path in [WORKSPACE_ROOT / ".env", PROJECT_ROOT / ".env", ROOT / ".env"]:
        if not env_path.exists():
            continue
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith(f"{name}="):
                return line.split("=", 1)[1].strip().strip('"')
    return None


def scrape_firecrawl(url: str, api_key: str) -> str:
    response = requests.post(
        FIRECRAWL_SCRAPE_URL,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={"url": url, "formats": ["markdown"], "onlyMainContent": True},
        timeout=90,
    )
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") or payload
    return str(data.get("markdown") or data.get("content") or data.get("html") or "")


def scrape_plain(url: str) -> str:
    response = requests.get(url, timeout=45, headers={"User-Agent": "ColumbinaVoiceSourceInventory/1.0"})
    response.raise_for_status()
    return response.text


def is_fandom_wiki_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.netloc.lower() == "genshin-impact.fandom.com" and "/wiki/" in parsed.path


def fandom_title_from_url(url: str) -> str:
    parsed = urlparse(url)
    raw = parsed.path.split("/wiki/", 1)[1]
    return unquote(raw).replace("_", " ")


def scrape_fandom_wikitext(url: str) -> str:
    title = fandom_title_from_url(url)
    response = requests.get(
        FANDOM_API,
        params={
            "action": "query",
            "format": "json",
            "prop": "revisions",
            "rvprop": "content",
            "rvslots": "main",
            "titles": title,
        },
        timeout=45,
        headers={"User-Agent": "ColumbinaVoiceSourceInventory/1.0"},
    )
    response.raise_for_status()
    pages = response.json().get("query", {}).get("pages", {})
    for page in pages.values():
        revisions = page.get("revisions") or []
        if not revisions:
            continue
        revision = revisions[0]
        slots = revision.get("slots") or {}
        content = (slots.get("main") or {}).get("*") or revision.get("*") or ""
        if content:
            return str(content)
    return ""


def clean_line(line: str) -> str:
    line = re.sub(r"<!--.*?-->", "", line)
    line = line.replace("&mdash;", "-")
    line = line.replace("&ndash;", "-")
    line = line.replace("&times;", "x")
    line = re.sub(r"https?://\S+", "", line)
    line = re.sub(r"Media:[^:]{0,120}\.ogg", "", line, flags=re.IGNORECASE)
    line = re.sub(r"File:[^:]{0,120}\.ogg", "", line, flags=re.IGNORECASE)
    line = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", line)
    line = re.sub(r"\[[^\]]*\]\([^)]*\)", "", line)
    line = re.sub(r"\[\[([^|\]]+)\|([^\]]+)\]\]", r"\2", line)
    line = re.sub(r"\[\[([^\]]+)\]\]", r"\1", line)
    line = re.sub(r"\{\{sic\|([^}|]+)[^}]*\}\}", r"\1", line)
    line = re.sub(r"\{\{Traveler\}\}", "Traveler", line)
    line = re.sub(r"\{\{DIcon\}\}", "", line)
    line = re.sub(r"\{\{A\|[^}]+\.ogg\}\}", "", line, flags=re.IGNORECASE)
    line = re.sub(r"'''", "", line)
    line = re.sub(r"\s+", " ", line)
    return line.strip(" -*\t")


def truncate(value: str, max_chars: int) -> str:
    value = value.strip()
    if len(value) <= max_chars:
        return value
    return value[: max_chars - 1].rstrip() + "..."


def template_fields(text: str) -> dict[str, str]:
    fields: dict[str, list[str]] = {}
    current: str | None = None
    for raw in text.splitlines():
        match = re.match(r"^\s*\|\s*([A-Za-z0-9_]+)\s*=\s*(.*)$", raw)
        if match:
            current = match.group(1).strip()
            fields[current] = [match.group(2)]
            continue
        if current and not re.match(r"^\s*[|}]", raw):
            fields[current].append(raw)

    return {key: clean_line(" ".join(value)) for key, value in fields.items()}


def character_name_from_text(text: str) -> str:
    fields = template_fields(text)
    return fields.get("character") or "Columbina"


def expand_voiceover_filename(filename: str, character: str) -> str:
    filename = clean_line(filename)
    filename = filename.replace("{character}", character).replace("{Character}", character)
    filename = filename.replace("{language}", "").replace("{Language}", "")
    filename = re.sub(r"\s+", " ", filename.replace("_", " ")).strip()
    return filename


def extract_file_titles(text: str) -> list[str]:
    titles: set[str] = set()

    for match in re.finditer(r"https://genshin-impact\.fandom\.com/wiki/File:([^\s\]\)<>\"]+?\.ogg)", text):
        titles.add("File:" + unquote(match.group(1)).replace("_", " ").strip())

    for match in re.finditer(r"\bFile:([^\n\]\|<>{}]{0,180}?(?:columbina|damselette)[^\n\]\|<>{}]{0,180}?\.ogg)", text, re.IGNORECASE):
        title = "File:" + clean_line(match.group(1)).strip()
        if len(title) <= 220:
            titles.add(title)

    for match in re.finditer(r"\bMedia:([^\n\]\|<>{}]{0,180}?(?:columbina|damselette)[^\n\]\|<>{}]{0,180}?\.ogg)", text, re.IGNORECASE):
        title = "File:" + clean_line(match.group(1)).strip()
        if len(title) <= 220:
            titles.add(title)

    for match in re.finditer(r"\{\{A\|([^}|]*\bcolumbina\b[^}|]*?\.ogg)\}\}", text, re.IGNORECASE):
        title = "File:" + clean_line(match.group(1)).strip()
        if len(title) <= 220:
            titles.add(title)

    fields = template_fields(text)
    character = fields.get("character") or "Columbina"
    for key, value in fields.items():
        if not re.fullmatch(r"vo_[\d_]+_file", key, re.IGNORECASE):
            continue
        filename = expand_voiceover_filename(value, character)
        if re.search(r"\b(columbina|damselette)\b", filename, re.IGNORECASE):
            titles.add("File:" + filename)

    return sorted(titles)


def file_page_url(title: str) -> str:
    normalized = re.sub(r"\s+", "_", title.strip())
    return "https://genshin-impact.fandom.com/wiki/" + quote(normalized, safe="/:_-.%")


def resolve_media(title: str) -> dict:
    response = requests.get(
        FANDOM_API,
        params={
            "action": "query",
            "format": "json",
            "titles": title,
            "prop": "imageinfo",
            "iiprop": "url|size|mime",
        },
        timeout=30,
        headers={"User-Agent": "ColumbinaVoiceSourceInventory/1.0"},
    )
    response.raise_for_status()
    pages = response.json().get("query", {}).get("pages", {})
    for page in pages.values():
        info = (page.get("imageinfo") or [{}])[0]
        if info.get("url"):
            return {
                "direct_url": info.get("url"),
                "mime": info.get("mime"),
                "size": info.get("size"),
            }
    return {}


def existing_media_cache() -> dict[str, dict]:
    if not MANIFEST_PATH.exists():
        return {}
    try:
        data = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}

    cache: dict[str, dict] = {}
    for page in data.get("pages", []):
        for item in page.get("media", []):
            title = item.get("title")
            if not title:
                continue
            cached = {
                key: item[key]
                for key in ("direct_url", "mime", "size")
                if item.get(key) is not None
            }
            if cached:
                cache[str(title)] = cached
    return cache


def extract_voice_segments(text: str, source_url: str, max_excerpt_chars: int | None = None) -> list[dict]:
    segments: list[dict] = []
    fields = template_fields(text)
    character = fields.get("character") or "Columbina"

    for key, filename in fields.items():
        file_match = re.fullmatch(r"(vo_[\d_]+)_file", key, re.IGNORECASE)
        if not file_match:
            continue
        prefix = file_match.group(1)
        transcript = fields.get(f"{prefix}_tx") or ""
        if not transcript:
            continue
        expanded = expand_voiceover_filename(filename, character)
        if not re.search(r"\b(columbina|damselette)\b", expanded, re.IGNORECASE):
            continue
        transcript = clean_line(transcript)
        if not transcript:
            continue
        segments.append(
            {
                "source_url": source_url,
                "speaker": "Columbina",
                "title": "File:" + expanded,
                "transcript": truncate(transcript, max_excerpt_chars) if max_excerpt_chars else transcript,
            }
        )

    for raw in text.splitlines():
        media_match = re.search(r"\{\{A\|([^}|]*\bcolumbina\b[^}|]*?\.ogg)\}\}", raw, re.IGNORECASE)
        if not media_match:
            continue
        line = clean_line(raw)
        dialogue_match = re.search(r"\b(Columbina|The Damselette)\s*:\s*(.+)", line, re.IGNORECASE)
        if not dialogue_match:
            continue
        transcript = clean_line(dialogue_match.group(2))
        if not transcript:
            continue
        title = "File:" + clean_line(media_match.group(1))
        segments.append(
            {
                "source_url": source_url,
                "speaker": dialogue_match.group(1),
                "title": title,
                "transcript": truncate(transcript, max_excerpt_chars) if max_excerpt_chars else transcript,
            }
        )

    return segments


def extract_dialogue_candidates(text: str, source_url: str, max_excerpt_chars: int) -> list[dict]:
    segments = extract_voice_segments(text, source_url, max_excerpt_chars=max_excerpt_chars)
    if segments:
        return [
            {
                "source_url": item["source_url"],
                "speaker": item["speaker"],
                "excerpt_for_review": item["transcript"],
                "audio_title": item.get("title"),
            }
            for item in segments
        ]

    candidates = []
    for raw in text.splitlines():
        line = clean_line(raw)
        if not line:
            continue

        speaker = ""
        excerpt = ""
        quest_match = re.search(r"\b(Columbina|The Damselette)\s*:\s*(.+)", line, re.IGNORECASE)
        voiceover_match = re.search(r"^\|\s*vo_[\d_]+_tx\s*=\s*(.+)", line, re.IGNORECASE)
        if quest_match:
            speaker = quest_match.group(1)
            excerpt = quest_match.group(2)
        elif voiceover_match:
            speaker = "Columbina"
            excerpt = voiceover_match.group(1)
        else:
            continue

        excerpt = clean_line(excerpt)
        excerpt = excerpt.strip()
        if not excerpt:
            continue
        excerpt = truncate(excerpt, max_excerpt_chars)
        candidates.append(
            {
                "source_url": source_url,
                "speaker": speaker.strip(),
                "excerpt_for_review": excerpt,
            }
        )
    return candidates


def collect(args: argparse.Namespace) -> dict:
    api_key = read_env_value("FIRECRAWL_API_KEY")
    if args.firecrawl and not api_key:
        raise RuntimeError("FIRECRAWL_API_KEY was not found in the environment or root .env.")

    urls = list(dict.fromkeys([*SEED_URLS, *(args.url or [])]))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    pages = []
    all_candidates = []
    all_segments = []
    seen_titles: set[str] = set()
    media_cache = existing_media_cache() if args.use_cache else {}

    for index, url in enumerate(urls, start=1):
        print(f"[{index}/{len(urls)}] Scraping {url}")
        try:
            if args.fandom_api and is_fandom_wiki_url(url):
                text = scrape_fandom_wikitext(url)
                scrape_status = "ok:fandom_api"
            elif args.skip_non_fandom:
                text = ""
                scrape_status = "skipped:non_fandom"
            else:
                text = scrape_firecrawl(url, api_key) if args.firecrawl else scrape_plain(url)
                scrape_status = "ok:firecrawl" if args.firecrawl else "ok:plain_requests"
        except Exception as exc:
            text = ""
            scrape_status = f"{type(exc).__name__}: {exc}"

        segments = extract_voice_segments(text, url, max_excerpt_chars=None)
        all_segments.extend(segments)
        file_titles = sorted(set([*extract_file_titles(text), *(item["title"] for item in segments)]))
        media_items = []
        for title in file_titles:
            if title in seen_titles:
                continue
            seen_titles.add(title)
            item = {"title": title, "file_page_url": file_page_url(title)}
            if title in media_cache:
                item.update(media_cache[title])
            elif args.resolve_media_urls:
                try:
                    item.update(resolve_media(title))
                    time.sleep(args.delay)
                except Exception as exc:
                    item["resolve_error"] = f"{type(exc).__name__}: {exc}"
            media_items.append(item)

        candidates = extract_dialogue_candidates(text, url, args.max_excerpt_chars)
        all_candidates.extend(candidates)
        pages.append(
            {
                "url": url,
                "scrape_status": scrape_status,
                "columbina_media_count": len(media_items),
                "dialogue_candidate_count": len(candidates),
                "voice_segment_count": len(segments),
                "media": media_items,
            }
        )
        time.sleep(args.delay)

    manifest = {
        "note": (
            "This is a source inventory for review. It records links and short excerpts only; "
            "do not use copyrighted game dialogue/audio for redistribution or commercial training unless you have rights."
        ),
        "scraper": "firecrawl" if args.firecrawl else "plain_requests",
        "fandom_api_enabled": args.fandom_api,
        "source_url_count": len(urls),
        "unique_media_count": sum(len(page["media"]) for page in pages),
        "dialogue_candidate_count": len(all_candidates),
        "voice_segment_count": len(all_segments),
        "pages": pages,
    }
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    with CANDIDATES_PATH.open("w", encoding="utf-8") as handle:
        for item in all_candidates:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
    with SEGMENTS_PATH.open("w", encoding="utf-8") as handle:
        for item in all_segments:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
    return manifest


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Collect Columbina dialogue/audio source links with Firecrawl.")
    parser.add_argument("--url", action="append", default=None, help="Extra URL to scrape.")
    parser.add_argument("--no-firecrawl", dest="firecrawl", action="store_false")
    parser.set_defaults(firecrawl=True)
    parser.add_argument("--no-fandom-api", dest="fandom_api", action="store_false")
    parser.set_defaults(fandom_api=True)
    parser.add_argument("--skip-non-fandom", action="store_true")
    parser.add_argument("--no-cache", dest="use_cache", action="store_false")
    parser.set_defaults(use_cache=True)
    parser.add_argument("--resolve-media-urls", action="store_true")
    parser.add_argument("--delay", type=float, default=0.4)
    parser.add_argument("--max-excerpt-chars", type=int, default=180)
    return parser.parse_args()


def main() -> int:
    try:
        manifest = collect(parse_args())
    except Exception as exc:
        print(f"Source collection failed: {type(exc).__name__}: {exc}")
        return 1
    print(json.dumps({k: v for k, v in manifest.items() if k != "pages"}, indent=2))
    print(f"Manifest: {MANIFEST_PATH}")
    print(f"Dialogue review candidates: {CANDIDATES_PATH}")
    print(f"Voice segments: {SEGMENTS_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
