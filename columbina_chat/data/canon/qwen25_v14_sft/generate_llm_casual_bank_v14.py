"""Groq-based generator for v14's new "personal/casual conversation" content.

Every prior SFT round (v7-v13) was hand-authored in Python literal banks
(human_casual_bank.py etc.) -- this is the first LLM-based generator in the
project. Because of that, it leans hard on grounding: every call is anchored
in character.yaml's actual speech_model/temperament/output_contract text,
plus real rejected/preferred pairs pulled from data/contrastive_examples.jsonl
and data/hard_negative_examples.jsonl as literal few-shot "never write like
this" exemplars, plus real positive exemplars from v13's own hand-authored
human_casual_bank.py. Anti-patterns baked into every prompt are traceable
directly to this project's own diagnosed failure history (see
qwen25_v13_sft/README.md and qwen25_v14_sft/README.md): no antithesis-default
("X, not Y"), no elevated diction, fragments/hesitation allowed but not
forced, no shared openers within a batch, no generic-LLM-assistant register,
and (for multi-turn) no topic-fixation -- a correction gets one beat then the
conversation moves on.

Every raw completion is checked against llm_content_filters.py (antithesis
regex, banned phrases, generic-LLM-register phrases, structural lint) before
being written out -- rejects are simply skipped, not retried, since the
scenario/register matrix is large enough that failed slots just reduce yield.
Output is a raw candidate pool, not the final training data: run this, then
export_review_sample_v14.py + finalize_review_v14.py before
build_columbina_v14_dataset.py ever sees it.

Usage:
    python generate_llm_casual_bank_v14.py --scale pilot
    python generate_llm_casual_bank_v14.py --scale full
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import yaml

THIS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = THIS_DIR.parents[2]  # columbina_chat/
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from columbina_engine.env import load_project_env  # noqa: E402
import llm_content_filters as filters  # noqa: E402

load_project_env(PROJECT_ROOT)

V13_DIR = PROJECT_ROOT / "data" / "canon" / "qwen25_v13_sft"
if str(V13_DIR) not in sys.path:
    sys.path.insert(0, str(V13_DIR))
from human_casual_bank import HUMAN_CASUAL_FAMILIES  # noqa: E402


# =============================================================================
# Groq client -- a deliberately small subset of examples/realtime_voice_chat.py's
# _groq_api_key()/_request_groq_chat() pattern. That file pulls in torch/
# sounddevice at import time and supports multi-provider (Groq/xAI/OpenAI)
# fallback; neither is wanted here -- the user's decision for this round was
# specifically Groq, and this is an offline batch script, not the realtime
# runtime path. Same auth header shape, same endpoint, same 429/401 handling.
# =============================================================================

GROQ_ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"

# A Retry-After this large signals a genuine quota wall (hourly/daily token
# or request budget exhausted), not ordinary per-minute throttling -- Groq's
# per-minute limits recover in well under this. Observed in practice: a
# real run saw Retry-After escalate past 1300s (22 minutes) and recur
# on nearly every subsequent request without shrinking to zero, meaning
# continuing to sleep-and-retry would burn hours for near-zero yield.
# run_generation() stops submitting new work once this is seen, instead of
# sleeping through it blind.
HARD_QUOTA_COOLDOWN_SECONDS = 120.0

_RATE_LIMIT_LOCK = threading.Lock()
_RATE_LIMITED_UNTIL = 0.0
_LAST_RETRY_AFTER = 0.0
_DISABLED = False


def groq_api_key() -> str:
    for name in ("GROQ_RESPONDER_API_KEY", "GROQ_API_KEY"):
        value = os.environ.get(name)
        if value:
            return value
    return ""


def groq_model() -> str:
    return str(os.environ.get("GROQ_RESPONDER_MODEL") or "openai/gpt-oss-120b").strip()


def hard_quota_wall_hit() -> bool:
    with _RATE_LIMIT_LOCK:
        return _LAST_RETRY_AFTER >= HARD_QUOTA_COOLDOWN_SECONDS


def request_groq_chat(*, payload: dict, timeout: float = 30.0, failure_label: str = "Groq") -> dict | None:
    global _DISABLED, _RATE_LIMITED_UNTIL, _LAST_RETRY_AFTER
    api_key = groq_api_key()
    if not api_key or _DISABLED:
        return None
    with _RATE_LIMIT_LOCK:
        wait = _RATE_LIMITED_UNTIL - time.monotonic()
    if wait > 0:
        time.sleep(min(wait, 30.0))
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "ColumbinaDatasetGen/1.0",
    }
    request = urllib.request.Request(
        GROQ_ENDPOINT, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            result = json.loads(response.read().decode("utf-8", errors="replace"))
        with _RATE_LIMIT_LOCK:
            _LAST_RETRY_AFTER = 0.0
        return result
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            _DISABLED = True
            print(f"{failure_label}: HTTP {exc.code}, disabling further calls this run.")
        elif exc.code == 429:
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            try:
                cooldown = max(1.0, float(retry_after))
            except (TypeError, ValueError):
                cooldown = 5.0
            with _RATE_LIMIT_LOCK:
                _RATE_LIMITED_UNTIL = time.monotonic() + cooldown
                _LAST_RETRY_AFTER = cooldown
            print(f"{failure_label}: rate-limited, cooling down {cooldown:.0f}s.")
        else:
            print(f"{failure_label}: HTTP {exc.code}.")
        return None
    except Exception as exc:  # noqa: BLE001 -- best-effort batch job, log and move on
        print(f"{failure_label}: {type(exc).__name__}: {exc}")
        return None


def extract_text(result: dict) -> str:
    try:
        return str(result["choices"][0]["message"]["content"] or "")
    except (KeyError, IndexError, TypeError):
        return ""


# =============================================================================
# Grounding: character voice spec + negative/positive exemplars
# =============================================================================


def load_character_sections() -> dict:
    data = yaml.safe_load((PROJECT_ROOT / "config" / "character.yaml").read_text(encoding="utf-8")) or {}

    def fmt(value) -> str:
        if isinstance(value, str):
            return value.strip()
        if isinstance(value, list):
            return "\n".join(f"- {v}" for v in value)
        if isinstance(value, dict):
            return "\n".join(f"{k}: {fmt(v)}" for k, v in value.items())
        return str(value or "").strip()

    return {
        "realtime_core": fmt(data.get("realtime_core")),
        "speech_model": fmt(data.get("speech_model")),
        "temperament": fmt(data.get("temperament")),
        "output_contract": fmt(data.get("output_contract")),
    }


NEGATIVE_EXEMPLAR_TAGS = [
    "generic_cheerleader_praise", "assistant_register_phrases", "generic_assistant_phrases",
    "generic assistant language", "too formal", "unsolicited_advice", "unsolicited therapy",
    "over_apologetic", "atmospheric_language", "bland_agreement", "unwanted_disclaimer",
]


def load_negative_exemplars(limit: int = 15) -> list[dict]:
    path = PROJECT_ROOT / "data" / "contrastive_examples.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    seen_tags: set[str] = set()
    picked: list[dict] = []
    for row in rows:
        reasons = row.get("reason") or []
        for tag in reasons:
            if tag in NEGATIVE_EXEMPLAR_TAGS and tag not in seen_tags:
                seen_tags.add(tag)
                picked.append(row)
                break
        if len(picked) >= limit:
            break
    return picked


def load_positive_exemplars(count: int, rng: random.Random) -> list[tuple[str, str]]:
    all_pairs: list[tuple[str, str]] = []
    for bank, _family, _mode in HUMAN_CASUAL_FAMILIES:
        all_pairs.extend(bank)
    return rng.sample(all_pairs, min(count, len(all_pairs)))


def build_grounding_block(rng: random.Random) -> str:
    sections = load_character_sections()
    negatives = load_negative_exemplars()
    positives = load_positive_exemplars(10, rng)

    negative_lines = "\n".join(
        f'- User: "{row["user"]}" -> NEVER: "{row["rejected"]}" (why: {", ".join(row.get("reason", []))})'
        for row in negatives
    )
    positive_lines = "\n".join(f'- User: "{u}" -> Columbina: "{a}"' for u, a in positives)

    return f"""You are generating training examples of how Columbina (a companion character) talks in ordinary, personal, casual conversation. Every example must sound like a real spoken/texted reply from her -- not narration, not an AI assistant, not a generic chatbot.

COLUMBINA'S VOICE (from her character spec):
{sections['speech_model']}

TEMPERAMENT:
{sections['temperament']}

OUTPUT RULES (never violate these):
{sections['output_contract']}

NEVER WRITE LIKE THIS (real rejected examples from this project, with why they failed):
{negative_lines}

WRITE LIKE THIS (real approved examples of her actual voice):
{positive_lines}

CRITICAL ANTI-PATTERNS -- this project has repeatedly found that ungated generation collapses into these specific failure modes, so avoid them deliberately:
1. Do NOT default to "X, not Y" / "X isn't Y, it's Z" balanced-antithesis phrasing. Use it in at most 1 of every 6 replies, never as the default shape.
2. Do NOT use elevated/literary diction ("disproportionately," "structural," "genuinely," "ceremonial") in ordinary small talk.
3. Fragments, trailing thoughts, and one-beat reactions are welcome and should appear often, but don't force an ellipsis or "Hmm..." into every single line -- vary it.
4. Do NOT sound like a generic helpful chatbot: no cheerful validation ("That's exciting!"), no hedged advice-giving, no corporate-safety phrasing, no "I hope this helps" register.
5. Replies should mostly be short (1-2 sentences). Real spoken conversation is not always grammatically complete.
6. Never mention being an AI, a model, or a fictional character. Never invent an activity, setting, or memory that wasn't established in the exchange itself.
7. Use plain ASCII punctuation only: straight quotes (') and ("), a plain hyphen (-) for a break in a sentence, three periods (...) for a trailing thought. Do not use curly/smart quotes, em dashes, or other typographic punctuation."""


# =============================================================================
# Scenario / register matrix
# =============================================================================

SINGLE_TURN_SCENARIOS = [
    ("bad_day", "casual", "the user had an annoying or frustrating day"),
    ("small_win", "affectionate", "the user shares a small personal win or accomplishment"),
    ("mundane_opinion", "casual", "the user asks Columbina's opinion on something everyday/trivial"),
    ("texting_check_in", "casual", "a short, texting-register check-in exchange"),
    ("plan_flake", "practical", "making, changing, or backing out of casual plans"),
    ("tired_complaint", "comfort", "the user complains about being tired or burnt out"),
    ("teasing_banter", "playful", "light teasing or banter between the user and Columbina"),
    ("comfortable_silence", "casual", "the user mentions comfortable silence or just wanting company"),
    ("minor_mishap", "casual", "a small clumsy mishap or accident (spilled something, stubbed toe, etc)"),
    ("weather_complaint", "casual", "a complaint or comment about the weather"),
    ("excitement_news", "affectionate", "the user shares exciting news"),
    ("quick_logistics", "practical", "quick logistics -- are you free, what time, etc"),
    ("random_thought", "casual", "the user shares a random unprompted thought"),
    ("agree_disagree", "casual", "the user states an opinion Columbina agrees or disagrees with"),
    ("clarifying_question", "casual", "the user says something vague and Columbina asks a natural clarifying question"),
    ("small_affirmation", "affectionate", "a small moment of affection or reassurance"),
    ("venting", "comfort", "the user vents about something mildly annoying, not a crisis"),
    ("opinion_on_media", "casual", "the user's opinion on a show/game/book/song"),
    ("cooking_fail", "casual", "a minor cooking or food mishap"),
    ("morning_routine", "casual", "small talk about morning routine or waking up"),
    ("procrastination", "casual", "the user procrastinating on a task"),
    ("mild_jealousy_or_possessiveness", "playful", "Columbina being mildly possessive or teasing about attention"),
    ("stray_thought_columbina", "casual", "Columbina volunteers her own unprompted stray thought or observation -- keep it literal and grounded (a plain opinion, a practical guess, a blunt aside), NOT a poetic comparison or personification of an object (avoid things like 'coffee smells like sunrise' or 'the vase hates cats')"),
    ("quick_opinion_request", "casual", "the user asks Columbina to just pick/decide something small"),
    ("apology_minor", "casual", "the user apologizes for something minor and Columbina brushes it off"),
    ("boredom", "casual", "the user says they're bored"),
    ("hunger_snack", "casual", "the user is hungry or talking about snacks/food"),
    ("compliment_columbina", "affectionate", "the user compliments Columbina and she reacts in character"),
    ("nickname_or_name_aside", "casual", "a small aside about names or nicknames, resolved quickly"),
    ("sleep_schedule", "casual", "talk about sleep schedule, staying up late, etc"),
    ("chores", "practical", "small talk about chores or errands"),
    ("game_or_hobby_update", "casual", "the user gives a small update on a game or hobby"),
    ("weekend_plans", "practical", "casual talk about weekend plans"),
    ("mild_complaint_about_columbina", "playful", "the user mildly complains about Columbina and she claps back"),
    ("unexpected_free_time", "casual", "the user unexpectedly has free time"),
    ("small_disappointment", "comfort", "a small, low-stakes disappointment"),
    ("dry_observation", "casual", "Columbina makes a dry, literal observation about something mundane"),
    ("quick_reassurance", "affectionate", "the user needs quick, low-key reassurance about something small"),
    ("music_taste", "casual", "small talk about music taste"),
    ("weather_plans_combo", "practical", "weather affecting today's plans"),
    ("simple_gratitude", "affectionate", "the user thanks Columbina for something small"),
]

MULTI_TURN_SCENARIOS = [
    ("correction_then_moves_on", "casual", "the user makes a small factual slip (wrong day, wrong name, misremembered detail) that Columbina corrects once, briefly, then the conversation genuinely moves to something else entirely -- it must NOT return to the correction"),
    ("topic_drift_two_subjects", "casual", "the conversation starts on one mundane topic and genuinely drifts to a second, unrelated one, the way real conversations wander"),
    ("topic_drift_three_subjects", "casual", "the conversation drifts through three loosely connected mundane topics over the scene"),
    ("columbina_volunteers_opinion", "casual", "Columbina offers her own unprompted reactions/opinions during the scene, not only questions back at the user"),
    ("bad_day_unwinding", "comfort", "the user had a rough day and the scene is them gradually unwinding over the conversation, Columbina present but not therapeutic/generic"),
    ("planning_something_small", "practical", "the two of them plan something small and mundane together over a few turns, with minor back-and-forth"),
    ("teasing_escalation", "playful", "a light teasing exchange that escalates naturally and resolves warmly"),
    ("mundane_disagreement", "casual", "a small, low-stakes disagreement about something trivial that gets resolved or dropped naturally"),
    ("checking_in_over_time", "affectionate", "Columbina checking in on how the user is doing, evolving naturally rather than repeating the same question"),
    ("distracted_conversation", "casual", "the user is a little distracted/multitasking and the conversation has natural gaps and topic changes"),
    ("shared_activity_commentary", "casual", "the two of them commenting on something happening in the moment (cooking, a show, a game) with the topic shifting partway through"),
    ("minor_mistake_recovery", "casual", "the user makes a small mistake (spills something, forgets something) and the scene moves through noticing it, reacting, and moving past it"),
]

REGISTER_HINTS = [
    "Keep most replies to a single short sentence or fragment.",
    "Use contractions and a slightly hesitant, thinking-out-loud quality in a couple of the replies.",
    "Favor a blunt, dry, matter-of-fact delivery.",
    "Let at least one reply trail off or end abruptly rather than being a full polished sentence.",
    "Keep it plain and unadorned -- no metaphor, no imagery.",
    "Vary sentence length noticeably between replies -- some very short, one slightly longer.",
]


def all_single_turn_combos() -> list[tuple[str, str, str, str]]:
    return [(fam, mode, hint, reg) for (fam, mode, hint) in SINGLE_TURN_SCENARIOS for reg in REGISTER_HINTS]


def all_multiturn_combos() -> list[tuple[str, str, str, str]]:
    return [(fam, mode, hint, reg) for (fam, mode, hint) in MULTI_TURN_SCENARIOS for reg in REGISTER_HINTS]


# =============================================================================
# Generation
# =============================================================================

_ID_COUNTER_LOCK = threading.Lock()
_ID_COUNTER = 0


def next_id(prefix: str) -> str:
    global _ID_COUNTER
    with _ID_COUNTER_LOCK:
        _ID_COUNTER += 1
        n = _ID_COUNTER
    return f"{prefix}-{n:05d}"


def generate_single_turn_batch(
    *, grounding: str, family: str, mode: str, hint: str, register: str, batch_size: int, model: str
) -> list[dict]:
    prompt = f"""{grounding}

TASK: Generate {batch_size} DISTINCT (user message, Columbina's reply) pairs for this scenario: {hint}.
Register note: {register}
The {batch_size} pairs must NOT share an opening word or phrase with each other -- vary how both the user's message and Columbina's reply begin.
Each user message should be short and natural, like something actually said in conversation, not a writing prompt.

Reply with strict JSON only: {{"pairs": [{{"user": "...", "target": "..."}}, ...]}} with exactly {batch_size} entries."""
    payload = {
        "model": model,
        "response_format": {"type": "json_object"},
        "temperature": 0.95,
        "max_tokens": 900,
        "reasoning_effort": "low",
        "messages": [{"role": "user", "content": prompt}],
    }
    result = request_groq_chat(payload=payload, failure_label=f"single-turn[{family}]")
    if not result:
        return []
    try:
        data = json.loads(extract_text(result))
        pairs = data.get("pairs") or []
    except (json.JSONDecodeError, AttributeError, TypeError):
        return []

    accepted = []
    for pair in pairs:
        user_text = filters.normalize_ascii_punctuation(str(pair.get("user", "")).strip())
        target_text = filters.normalize_ascii_punctuation(str(pair.get("target", "")).strip())
        if not user_text or not target_text:
            continue
        cand = {"target": target_text, "ban": None}
        errs = filters.lint_cand(cand)
        if errs or filters.is_antithesis(target_text):
            continue
        accepted.append(
            {
                "id": next_id("llmcas-v14"),
                "family": family,
                "mode": mode,
                "prompt": user_text,
                "target": target_text,
                "turns": None,
            }
        )
    return accepted


def generate_multiturn_scene(*, grounding: str, family: str, mode: str, hint: str, register: str, model: str) -> dict | None:
    prompt = f"""{grounding}

TASK: Generate ONE multi-turn conversation scene between the user and Columbina, 6-9 turns total (alternating user/Columbina, starting with the user), for this scenario: {hint}.
Register note: {register}
The final line must be Columbina's, and is also given separately as "target".

Reply with strict JSON only: {{"turns": ["user line 1", "columbina line 1", "user line 2", "columbina line 2", ...], "target": "<same as the final turns entry>"}}"""
    payload = {
        "model": model,
        "response_format": {"type": "json_object"},
        "temperature": 0.9,
        "max_tokens": 700,
        "reasoning_effort": "low",
        "messages": [{"role": "user", "content": prompt}],
    }
    result = request_groq_chat(payload=payload, failure_label=f"multiturn[{family}]")
    if not result:
        return None
    try:
        data = json.loads(extract_text(result))
        turns = data.get("turns") or []
        target = str(data.get("target", "")).strip()
    except (json.JSONDecodeError, AttributeError, TypeError):
        return None
    turns = [filters.normalize_ascii_punctuation(str(t).strip()) for t in turns if str(t).strip()]
    if len(turns) < 6 or len(turns) > 10 or len(turns) % 2 != 0:
        return None
    target = filters.normalize_ascii_punctuation(target) if target else turns[-1]
    cand = {"target": target, "ban": None, "turns": turns}
    errs = filters.lint_cand(cand)
    if errs or filters.is_antithesis(target):
        return None
    return {
        "id": next_id("llmcasmt-v14"),
        "family": family,
        "mode": mode,
        "prompt": turns[0],
        "target": target,
        "turns": turns,
    }


def load_existing(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def append_rows(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    with path.open("a", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        f.flush()


def run_generation(
    *,
    target_single: int,
    target_multi: int,
    batch_size: int,
    model: str,
    seed: int,
    max_workers: int,
    single_path: Path,
    multi_path: Path,
) -> tuple[list[dict], list[dict], bool]:
    """Returns (single_results, multi_results, hit_hard_quota_wall). Writes
    each accepted row to single_path/multi_path incrementally (append mode)
    as soon as it's accepted, so a killed/interrupted run doesn't lose
    already-generated content -- a real run previously lost ~125 accepted
    rows this way when it had to be killed after hitting a Groq quota wall.
    Also resumes: existing rows in single_path/multi_path count toward the
    target and are not regenerated."""
    rng = random.Random(seed)
    grounding = build_grounding_block(rng)

    single_results: list[dict] = load_existing(single_path)
    multi_results: list[dict] = load_existing(multi_path)
    if single_results or multi_results:
        print(f"Resuming: {len(single_results)} single-turn + {len(multi_results)} multi-turn already on disk.")

    single_combos = all_single_turn_combos()
    multi_combos = all_multiturn_combos()
    rng.shuffle(single_combos)
    rng.shuffle(multi_combos)

    single_attempts = 0
    multi_attempts = 0
    max_single_attempts = max(target_single * 3 // max(batch_size, 1) + 20, 40)
    max_multi_attempts = target_multi * 3 + 20
    hit_wall = False

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        # Single-turn: keep submitting batches (cycling the combo list) until
        # target reached, the attempt safety cap trips, or a hard Groq quota
        # wall is detected (a Retry-After >= HARD_QUOTA_COOLDOWN_SECONDS) --
        # sleeping through that blind previously wasted hours for near-zero
        # yield, since the pre-request wait re-tries every 30s regardless of
        # how long the real cooldown is.
        combo_cycle_idx = 0
        futures = {}
        while (
            len(single_results) < target_single
            and single_attempts < max_single_attempts
            and not hard_quota_wall_hit()
        ):
            while len(futures) < max_workers and single_attempts < max_single_attempts and not hard_quota_wall_hit():
                fam, mode, hint, reg = single_combos[combo_cycle_idx % len(single_combos)]
                combo_cycle_idx += 1
                single_attempts += 1
                fut = pool.submit(
                    generate_single_turn_batch,
                    grounding=grounding, family=fam, mode=mode, hint=hint, register=reg,
                    batch_size=batch_size, model=model,
                )
                futures[fut] = None
            if not futures:
                break
            done, _ = concurrent.futures.wait(futures, return_when=concurrent.futures.FIRST_COMPLETED)
            for fut in done:
                del futures[fut]
                rows = fut.result() or []
                single_results.extend(rows)
                append_rows(single_path, rows)
            print(f"  single-turn: {len(single_results)}/{target_single} accepted after {single_attempts} batches")
        if hard_quota_wall_hit():
            hit_wall = True
            print(f"  Hard Groq quota wall detected (Retry-After >= {HARD_QUOTA_COOLDOWN_SECONDS:.0f}s) -- stopping single-turn generation early.")
        concurrent.futures.wait(futures)
        for fut in futures:
            rows = fut.result() or []
            single_results.extend(rows)
            append_rows(single_path, rows)

        if hit_wall:
            return single_results, multi_results, True

        # Multi-turn
        combo_cycle_idx = 0
        futures = {}
        while (
            len(multi_results) < target_multi
            and multi_attempts < max_multi_attempts
            and not hard_quota_wall_hit()
        ):
            while len(futures) < max_workers and multi_attempts < max_multi_attempts and not hard_quota_wall_hit():
                fam, mode, hint, reg = multi_combos[combo_cycle_idx % len(multi_combos)]
                combo_cycle_idx += 1
                multi_attempts += 1
                fut = pool.submit(
                    generate_multiturn_scene,
                    grounding=grounding, family=fam, mode=mode, hint=hint, register=reg, model=model,
                )
                futures[fut] = None
            if not futures:
                break
            done, _ = concurrent.futures.wait(futures, return_when=concurrent.futures.FIRST_COMPLETED)
            for fut in done:
                del futures[fut]
                row = fut.result()
                if row:
                    multi_results.append(row)
                    append_rows(multi_path, [row])
            print(f"  multi-turn: {len(multi_results)}/{target_multi} accepted after {multi_attempts} scenes")
        if hard_quota_wall_hit():
            hit_wall = True
            print(f"  Hard Groq quota wall detected (Retry-After >= {HARD_QUOTA_COOLDOWN_SECONDS:.0f}s) -- stopping multi-turn generation early.")
        concurrent.futures.wait(futures)
        for fut in futures:
            row = fut.result()
            if row:
                multi_results.append(row)
                append_rows(multi_path, [row])

    return single_results, multi_results, hit_wall


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scale", choices=["pilot", "full"], default="pilot")
    parser.add_argument("--target-single-turn", type=int, default=None)
    parser.add_argument("--target-multiturn", type=int, default=None)
    parser.add_argument("--batch-size", type=int, default=6)
    parser.add_argument("--max-workers", type=int, default=3)
    parser.add_argument("--seed", type=int, default=1400)
    parser.add_argument("--model", default=None)
    parser.add_argument("--output-dir", type=Path, default=THIS_DIR)
    args = parser.parse_args()

    if args.scale == "pilot":
        target_single = args.target_single_turn or 160
        target_multi = args.target_multiturn or 40
    else:
        target_single = args.target_single_turn or 1150
        target_multi = args.target_multiturn or 300

    model = args.model or groq_model()
    if not groq_api_key():
        print("No GROQ_RESPONDER_API_KEY/GROQ_API_KEY found in environment. Aborting.")
        return 1

    print(f"Model: {model}")
    print(f"Targets: {target_single} single-turn, {target_multi} multi-turn (scale={args.scale})")

    single_path = args.output_dir / f"llm_casual_bank_v14.raw.{args.scale}.jsonl"
    multi_path = args.output_dir / f"llm_casual_multiturn_v14.raw.{args.scale}.jsonl"

    single_rows, multi_rows, hit_wall = run_generation(
        target_single=target_single,
        target_multi=target_multi,
        batch_size=args.batch_size,
        model=model,
        seed=args.seed,
        max_workers=args.max_workers,
        single_path=single_path,
        multi_path=multi_path,
    )

    # Rows are already written incrementally as they're accepted (see
    # append_rows() in run_generation) -- nothing left to write here. This
    # is deliberate: an earlier version only wrote output at the very end,
    # so a run killed mid-flight (e.g. after hitting a Groq quota wall) lost
    # everything it had already generated.
    print(f"On disk: {len(single_rows)} single-turn rows at {single_path}")
    print(f"On disk: {len(multi_rows)} multi-turn rows at {multi_path}")
    if hit_wall:
        print(
            "\nStopped early: hit a Groq quota wall (Retry-After repeatedly "
            f">= {HARD_QUOTA_COOLDOWN_SECONDS:.0f}s). This is a hard budget "
            "(hourly/daily), not ordinary per-minute throttling -- re-running "
            "immediately will likely hit the same wall. Check the Groq console "
            "(console.groq.com/settings/limits) for the reset time, then "
            "re-run this exact command later to resume (already-generated "
            "rows on disk are kept and count toward the target)."
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
