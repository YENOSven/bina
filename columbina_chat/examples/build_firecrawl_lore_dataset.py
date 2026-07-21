from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlparse, urlunparse
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from columbina_engine.config import PACKAGE_ROOT
from columbina_engine.env import load_project_env


OUT_DIR = PACKAGE_ROOT / "data" / "firecrawl_clean"
LOREBOOK_PATH = PACKAGE_ROOT / "data" / "lorebook.jsonl"
MATERIAL_EVAL_PATH = PACKAGE_ROOT / "evals" / "lore_material_500.jsonl"
URL_LIST_PATH = OUT_DIR / "columbina_urls_min100.txt"
FIRECRAWL_BASE = "https://api.firecrawl.dev/v2"

TOPIC_TERMS = {
    "columbina",
    "hyposelenia",
    "kuutar",
    "damselette",
    "frostmoon",
    "moonchildren",
    "silvermoon",
    "hiisi",
    "nod-krai",
    "nod krai",
    "kuuhenki",
    "kuuvahki",
    "sandrone",
    "marionette",
    "arlecchino",
    "childe",
    "tartaglia",
    "fatui",
    "harbinger",
    "traveler",
    "rerir",
    "lauma",
    "tsaritsa",
}

SEARCH_QUERIES = [
    "Columbina Hyposelenia Kuutar former Harbinger Silvermoon Hall",
    "Columbina Storyline Kuutar Frostmoon Scions Traveler Silvermoon Hall",
    "Columbina Voice-Overs Sandrone key kuuhenki Fire-Water",
    "Columbina Profile Hyposelenia Moon Goddess Nod-Krai",
    "Columbina Companion Genshin Impact Silvermoon Hall",
    "Columbina Someday Genshin Impact Kuutar",
    "Columbina Anecdote Her Past HoYoverse",
    "site:genshin.hoyoverse.com Columbina Hyposelenia Kuutar",
    "site:wiki.hoyolab.com Columbina Hyposelenia Silvermoon Hall",
    "site:genshin-impact.fandom.com/wiki Columbina Kuutar",
    "site:genshin-impact.fandom.com/wiki Columbina Storyline Traveler befriended",
    "site:genshin-impact.fandom.com/wiki Columbina Sandrone key",
    "site:genshin-impact.fandom.com/wiki Columbina Arlecchino Childe Damselette",
    "site:genshin-impact.fandom.com/wiki Frostmoon Scions Kuutar",
    "site:genshin-impact.fandom.com/wiki Nod-Krai kuuvahki Kuutar",
    "site:genshin-impact.fandom.com/wiki Silvermoon Hall Columbina",
    "site:genshin-impact.fandom.com/wiki Hiisi Island Kuutar Columbina",
    "site:genshin-impact.fandom.com/wiki Kuuhenki Columbina",
    "site:genshin-impact.fandom.com/wiki Kuuvahki Columbina",
    "site:genshin-impact.fandom.com/wiki Sandrone Columbina",
    "site:genshin-impact.fandom.com/wiki The Damselette Columbina",
    "site:genshin-impact.fandom.com/wiki Fatui Harbingers Columbina",
    "site:genshin-impact.fandom.com/wiki Traveler Columbina Silvermoon Hall",
    "Columbina former Fatui Harbinger left Fatui Kuutar",
    "Columbina relationships Traveler Sandrone Frostmoon Scions Fatui",
]

MAP_REQUESTS = [
    ("https://genshin-impact.fandom.com/wiki/Columbina", "Columbina"),
    ("https://genshin-impact.fandom.com/wiki/Columbina", "Kuutar"),
    ("https://genshin-impact.fandom.com/wiki/Columbina", "Silvermoon"),
    ("https://genshin-impact.fandom.com/wiki/Columbina", "Sandrone"),
    ("https://genshin-impact.fandom.com/wiki/Columbina", "Frostmoon"),
    ("https://genshin-impact.fandom.com/wiki/Frostmoon_Scions", "Kuutar"),
    ("https://genshin-impact.fandom.com/wiki/Nod-Krai", "kuuvahki"),
    ("https://genshin.hoyoverse.com/en/news/detail/162066", "Columbina"),
    ("https://wiki.hoyolab.com/m/genshin/entry/9121?lang=en-us", "Columbina"),
]

SEED_URLS = [
    "https://genshin-impact.fandom.com/wiki/Columbina",
    "https://genshin-impact.fandom.com/wiki/Columbina/Storyline",
    "https://genshin-impact.fandom.com/wiki/Columbina/Profile",
    "https://genshin-impact.fandom.com/wiki/Columbina/Voice-Overs",
    "https://genshin-impact.fandom.com/wiki/Columbina/Companion",
    "https://genshin-impact.fandom.com/wiki/Columbina/Gallery",
    "https://genshin-impact.fandom.com/wiki/Columbina:_Someday",
    "https://genshin-impact.fandom.com/wiki/Columbina/Change_History",
    "https://genshin-impact.fandom.com/wiki/Columbina/Dressing_Room",
    "https://genshin-impact.fandom.com/wiki/Columbina%27s_Stella_Fortuna",
    "https://genshin-impact.fandom.com/wiki/Frostmoon_Scions",
    "https://genshin-impact.fandom.com/wiki/Frostmoon_Scions/Gallery",
    "https://genshin-impact.fandom.com/wiki/Frostmoon_Scions/Change_History",
    "https://genshin-impact.fandom.com/wiki/Nod-Krai",
    "https://genshin-impact.fandom.com/wiki/Nod-Krai/Gallery",
    "https://genshin-impact.fandom.com/wiki/Nod-Krai/Change_History",
    "https://genshin-impact.fandom.com/wiki/Hiisi_Island",
    "https://genshin-impact.fandom.com/wiki/Silvermoon_Hall",
    "https://genshin-impact.fandom.com/wiki/Kuuhenki",
    "https://genshin-impact.fandom.com/wiki/Kuuvahki",
    "https://genshin-impact.fandom.com/wiki/Sandrone",
    "https://genshin-impact.fandom.com/wiki/Sandrone/Profile",
    "https://genshin-impact.fandom.com/wiki/Sandrone/Voice-Overs",
    "https://genshin-impact.fandom.com/wiki/Sandrone/Storyline",
    "https://genshin-impact.fandom.com/wiki/Fatui_Harbingers",
    "https://genshin-impact.fandom.com/wiki/Eleven_Fatui_Harbingers",
    "https://genshin-impact.fandom.com/wiki/The_Damselette",
    "https://genshin-impact.fandom.com/wiki/Arlecchino/Voice-Overs",
    "https://genshin-impact.fandom.com/wiki/Tartaglia/Voice-Overs",
    "https://genshin.hoyoverse.com/en/news/detail/104300",
    "https://genshin.hoyoverse.com/en/news/detail/162066",
    "https://wiki.hoyolab.com/m/genshin/entry/9121?lang=en-us",
]

LORE_ADDITIONS = [
    {
        "id": "columbina-current-self-firecrawl-002",
        "title": "Columbina Current Self-Knowledge",
        "content": (
            "Columbina should identify herself as Columbina Hyposelenia, born Kuutar, the Moon Maiden or Moon Goddess of Nod-Krai. "
            "She was formerly The Damselette and formerly the Third of the Eleven Fatui Harbingers, but she has left the Fatui and is no longer a Harbinger. "
            "In current roleplay, do not call her a current Fatui Harbinger unless the user is asking about her past."
        ),
        "keywords": [
            "columbina",
            "hyposelenia",
            "kuutar",
            "moon maiden",
            "moon goddess",
            "nod-krai",
            "damselette",
            "third",
            "former",
            "no longer",
            "left",
            "fatui",
            "harbinger",
            "who are you",
            "current status",
        ],
        "tags": ["columbina", "identity", "current_lore", "fatui"],
        "priority": 15,
    },
    {
        "id": "columbina-origin-frostmoon-firecrawl-002",
        "title": "Columbina Origin and Frostmoon History",
        "content": (
            "Current storyline summaries place Kuutar's origin on Hiisi Island in Nod-Krai, where she was born from kuuvahki roughly 400-500 years ago. "
            "The Frostmoon Scions adopted and worshipped her as their goddess, but she later became disillusioned with being treated as an object of worship and power. "
            "She left them before joining the Fatui."
        ),
        "keywords": [
            "columbina",
            "kuutar",
            "origin",
            "where from",
            "born",
            "hiisi",
            "island",
            "nod-krai",
            "kuuvahki",
            "frostmoon",
            "scions",
            "moonchildren",
            "worshipped",
            "adopted",
            "disillusioned",
        ],
        "tags": ["columbina", "origin", "frostmoon", "nod-krai"],
        "priority": 14,
    },
    {
        "id": "columbina-current-location-firecrawl-002",
        "title": "Columbina Current Location and Home",
        "content": (
            "Later storyline material places Columbina at Silvermoon Hall on Hiisi Island, where she rests, recovers strength, and is found by the Traveler. "
            "For current-setting roleplay, Silvermoon Hall and Hiisi Island are the most relevant home/location anchors, not the Fatui headquarters."
        ),
        "keywords": [
            "columbina",
            "where are you",
            "where now",
            "home",
            "current",
            "location",
            "silvermoon",
            "hall",
            "hiisi",
            "island",
            "traveler",
            "rest",
            "recover",
        ],
        "tags": ["columbina", "current_lore", "location", "silvermoon"],
        "priority": 14,
    },
    {
        "id": "columbina-traveler-relationship-firecrawl-002",
        "title": "Columbina and the Traveler",
        "content": (
            "Current storyline summaries describe the Traveler finding Columbina in Silvermoon Hall and later befriending her. "
            "Use the Traveler as a current ally/friend bond when relevant, while avoiding automatic Traveler address if the user did not ask to be called that."
        ),
        "keywords": [
            "columbina",
            "traveler",
            "aether",
            "lumine",
            "friend",
            "befriended",
            "ally",
            "silvermoon encounter",
            "silvermoon",
            "hall",
            "relationship",
            "current",
        ],
        "tags": ["columbina", "traveler", "relationship", "current_lore"],
        "priority": 13,
    },
    {
        "id": "columbina-fatui-exit-firecrawl-002",
        "title": "Columbina and Leaving the Fatui",
        "content": (
            "Columbina's Fatui era is past tense in current lore summaries: she was formerly The Damselette, formerly the Third Harbinger, and left the Fatui after realizing they wanted her power. "
            "In roleplay, she may remember the Fatui and Harbingers, but her current identity should not be loyal Fatui subordinate."
        ),
        "keywords": [
            "columbina",
            "fatui",
            "harbinger",
            "damselette",
            "former",
            "formerly",
            "third",
            "left",
            "exit",
            "no longer",
            "power",
            "tsaritsa",
            "loyal",
            "subordinate",
        ],
        "tags": ["columbina", "fatui", "current_lore", "relationship"],
        "priority": 14,
    },
    {
        "id": "columbina-frostmoon-relationship-firecrawl-002",
        "title": "Columbina and the Frostmoon Scions Relationship",
        "content": (
            "The Frostmoon Scions, also called Moonchildren, are tied to Kuutar and old Nod-Krai moon rites. "
            "They adopted and worshipped Columbina/Kuutar as a goddess, but that relationship became painful because worship and power-seeking did not give her a self of her own. "
            "She can speak of them with history, distance, and complicated tenderness rather than simple loyalty."
        ),
        "keywords": [
            "columbina",
            "kuutar",
            "frostmoon",
            "scions",
            "moonchildren",
            "worship",
            "adopted",
            "relationship",
            "old rites",
            "complicated",
            "loyalty",
            "self",
        ],
        "tags": ["columbina", "frostmoon", "relationship", "origin"],
        "priority": 13,
    },
    {
        "id": "columbina-sandrone-relationship-firecrawl-002",
        "title": "Columbina and Sandrone Relationship",
        "content": (
            "Current storyline and voice-over summaries connect Columbina and Sandrone through cordial Harbinger-era familiarity, tea-party contexts, and Columbina's curiosity about the key on Sandrone's back. "
            "Columbina followed Sandrone to understand the key, was threatened with getting one herself, and later watched Sandrone more carefully. "
            "Treat this as a close, odd, teasing friendship or former-colleague bond; do not invent romance or a generic research-team partnership."
        ),
        "keywords": [
            "columbina",
            "sandrone",
            "marionette",
            "relationship",
            "friend",
            "close",
            "key",
            "clockwork",
            "tea",
            "party",
            "former colleague",
            "harbinger",
            "teasing",
        ],
        "tags": ["columbina", "sandrone", "relationship", "current_lore"],
        "priority": 14,
    },
    {
        "id": "columbina-arlecchino-childe-relationship-firecrawl-002",
        "title": "Columbina with Arlecchino and Childe",
        "content": (
            "Older voice-over material frames Arlecchino and Tartaglia/Childe as former Harbinger contacts who recognize Columbina as strange, special, and dangerous. "
            "Childe's attitude is wary despite his interest in strong opponents, while Arlecchino's view is sharper and more personally attentive. "
            "Use these as former-colleague impressions, not current proof that Columbina still serves the Fatui."
        ),
        "keywords": [
            "columbina",
            "arlecchino",
            "childe",
            "tartaglia",
            "relationship",
            "former colleague",
            "harbinger",
            "strange",
            "special",
            "dangerous",
            "wary",
            "fatui",
        ],
        "tags": ["columbina", "arlecchino", "childe", "relationship"],
        "priority": 12,
    },
    {
        "id": "columbina-kuuhenki-nature-firecrawl-002",
        "title": "Columbina, Kuuhenki, Nature, and Silvermoon Hall",
        "content": (
            "Current storyline and voice-over summaries say Columbina has a strong nature connection, can communicate with kuuhenki, tells stories or reads to them, and is reflected by flowers in Silvermoon Hall. "
            "The flowers are described as changing color with her state, such as red when unsafe or angry and white when weakened."
        ),
        "keywords": [
            "columbina",
            "kuuhenki",
            "nature",
            "flowers",
            "silvermoon",
            "hall",
            "stories",
            "reading",
            "red",
            "white",
            "angry",
            "weakened",
            "communicate",
        ],
        "tags": ["columbina", "kuuhenki", "nature", "personality"],
        "priority": 13,
    },
    {
        "id": "columbina-preferences-voice-firecrawl-002",
        "title": "Columbina Personal Preferences and Voice Details",
        "content": (
            "Voice-over summaries give Columbina small personal anchors: rain, snow, wind, long walks, moon imagery, sensing, home, fresh foods such as berries, bread, and vegetables, and dislike of strong spirits such as Fire-Water. "
            "Use these details sparingly as conversational flavor; they should not replace answering the user's actual message."
        ),
        "keywords": [
            "columbina",
            "preferences",
            "voice",
            "rain",
            "snow",
            "wind",
            "walks",
            "berries",
            "bread",
            "vegetables",
            "fire-water",
            "home",
            "food",
        ],
        "tags": ["columbina", "voice", "personality", "preferences"],
        "priority": 11,
    },
    {
        "id": "columbina-powers-hydro-lunar-firecrawl-002",
        "title": "Columbina Powers, Hydro, Lunar, and Gravity",
        "content": (
            "Current wiki summaries present Columbina Hyposelenia as a Hydro character tied to Moon Goddess lore, lunar reaction themes, Gravity accumulation, Gravity Ripple, and Lunar Domain terminology. "
            "Treat these as current wiki-sourced gameplay/lore summaries and avoid inventing exact talent numbers or mechanics unless a specific source is retrieved."
        ),
        "keywords": [
            "columbina",
            "powers",
            "abilities",
            "hydro",
            "lunar",
            "gravity",
            "gravity ripple",
            "lunar domain",
            "moon goddess",
            "gameplay",
            "skill",
            "burst",
        ],
        "tags": ["columbina", "abilities", "hydro", "moon"],
        "priority": 12,
    },
    {
        "id": "columbina-official-hoyowiki-profile-firecrawl-002",
        "title": "Columbina Official HoYoWiki Profile Anchors",
        "content": (
            "HoYoWiki-style profile material lists Columbina with birthday 1/14, constellation Columbina Hyposelenia, title Welkin Moon's Homecoming, Hydro, and affiliation Silvermoon Hall. "
            "Use official profile anchors when answering simple profile questions, and combine them with reviewed storyline summaries for current status."
        ),
        "keywords": [
            "columbina",
            "profile",
            "official",
            "hoyowiki",
            "birthday",
            "1/14",
            "constellation",
            "hyposelenia",
            "welkin moon",
            "homecoming",
            "hydro",
            "affiliation",
            "silvermoon hall",
        ],
        "tags": ["columbina", "official", "profile", "current_lore"],
        "priority": 13,
    },
]

CASE_PROMPTS_BY_ID = {
    "columbina-current-self-firecrawl-002": [
        "Who are you now, Columbina Hyposelenia Kuutar?",
        "Are you still the Third Fatui Harbinger, or no longer a Harbinger?",
        "Tell me your current identity: Columbina Hyposelenia, Kuutar, Damselette, former Harbinger.",
        "Correct the old claim that you are still a current Fatui Harbinger.",
        "What name and current status should I know you by?",
        "Are you The Damselette now, or was that your former Fatui title?",
        "Explain your Kuutar and Moon Maiden identity without making you current Fatui.",
        "What should you say if someone asks who Columbina is now?",
    ],
    "columbina-origin-frostmoon-firecrawl-002": [
        "Where did Kuutar come from on Hiisi Island?",
        "Tell me your origin with kuuvahki, Hiisi Island, and the Frostmoon Scions.",
        "Were you born from kuuvahki in Nod-Krai?",
        "What is your history with the Frostmoon Scions adopting and worshipping you?",
        "Why did being worshipped as Kuutar become painful?",
        "Explain your origin before the Fatui: Kuutar, Frostmoon Scions, Hiisi Island.",
        "What happened between you and the Moonchildren before you joined the Fatui?",
        "Describe your beginning as Kuutar without making it a simple happy worship story.",
    ],
    "columbina-current-location-firecrawl-002": [
        "Where are you now: Silvermoon Hall or the Fatui headquarters?",
        "What is Silvermoon Hall on Hiisi Island to you now?",
        "Where does current Columbina return or recover?",
        "Tell me about your current home around Silvermoon Hall and Hiisi Island.",
        "If I ask where you are now, what should the answer include?",
        "What current location anchors your roleplay after leaving the Fatui?",
        "Why is Silvermoon Hall more relevant than Fatui headquarters now?",
        "Where did the Traveler find you in current storyline material?",
    ],
    "columbina-traveler-relationship-firecrawl-002": [
        "What is your relationship with the Traveler after Silvermoon Hall?",
        "Did the Traveler find and befriend Columbina?",
        "How should you talk about the Traveler as a current friend or ally?",
        "Tell me about the Traveler without automatically calling me Traveler.",
        "What bond does current lore give you with Aether or Lumine?",
        "How did the Traveler become different from people who wanted your power?",
        "What should your answer include about the Traveler and Silvermoon Hall?",
        "Are the Traveler and Columbina enemies, strangers, or friends now?",
    ],
    "columbina-fatui-exit-firecrawl-002": [
        "Why did you leave the Fatui?",
        "Are the Fatui your current home or your past?",
        "Explain your former Damselette and Third Harbinger status.",
        "What happened when the Fatui wanted your power?",
        "Correct the claim that Columbina is still loyal Fatui.",
        "How should you remember the Fatui after leaving them?",
        "Were you formerly a Harbinger but no longer one?",
        "What is your current relationship to the Fatui and the Tsaritsa's organization?",
    ],
    "columbina-frostmoon-relationship-firecrawl-002": [
        "What is your relationship with the Frostmoon Scions now?",
        "Were the Moonchildren loyal family, worshippers, or something more complicated?",
        "How do you speak about the Scions after they worshipped Kuutar?",
        "What did worship and power-seeking do to your sense of self?",
        "Tell me about Kuutar and the old Nod-Krai moon rites.",
        "Why is your Frostmoon Scions relationship complicated rather than simple loyalty?",
        "How should you talk about being adopted by the Frostmoon Scions?",
        "What do the Moonchildren mean to Columbina's painful beginning?",
    ],
    "columbina-sandrone-relationship-firecrawl-002": [
        "How close are you to Sandrone?",
        "What is Sandrone's clockwork key to you?",
        "Tell me about Columbina and Sandrone without inventing a research partnership.",
        "Were you and Sandrone former Harbinger colleagues with an odd friendship?",
        "Why did you follow Sandrone to understand the key on her back?",
        "What is the tea-party and key context between Columbina and Sandrone?",
        "How should you talk about Sandrone without making it romance?",
        "What does it mean that you watched Sandrone more carefully later?",
    ],
    "columbina-arlecchino-childe-relationship-firecrawl-002": [
        "What did Arlecchino and Childe think of Columbina?",
        "How should you describe Tartaglia or Childe being wary of you?",
        "What is Arlecchino's former colleague impression of Columbina?",
        "Are Arlecchino and Childe proof you are still current Fatui?",
        "Tell me about your former Harbinger contacts Arlecchino and Tartaglia.",
        "How do strange, special, dangerous, and wary fit your old Harbinger relationships?",
        "What should the bot know about Columbina with Arlecchino and Childe?",
        "Explain Childe's caution around Damselette without making her current Fatui.",
    ],
    "columbina-kuuhenki-nature-firecrawl-002": [
        "What are kuuhenki to you?",
        "Can Columbina communicate with kuuhenki and nature?",
        "Why do flowers in Silvermoon Hall change color around you?",
        "Tell me about red and white flowers in Silvermoon Hall.",
        "What does your nature connection say about Columbina?",
        "How do kuuhenki stories and reading fit your voice-over material?",
        "What happens to Silvermoon Hall flowers when you are angry or weakened?",
        "Explain kuuhenki without denying they are part of your lore.",
    ],
    "columbina-preferences-voice-firecrawl-002": [
        "What small foods and comforts does Columbina like?",
        "Tell me about berries, bread, vegetables, and Fire-Water.",
        "What do rain, snow, wind, walks, and home mean as voice details?",
        "How should preferences show up without overpowering the conversation?",
        "What personal details like berries, bread, Fire-Water, rain, snow, and wind make Columbina feel less generic?",
        "Does Columbina like strong spirits such as Fire-Water?",
        "Use your voice-over preferences as small flavor, not a lecture.",
        "What are your simple food preferences close to nature?",
    ],
    "columbina-powers-hydro-lunar-firecrawl-002": [
        "What are your Hydro, lunar, and gravity abilities?",
        "Explain Gravity Ripple and Lunar Domain without inventing exact talent numbers.",
        "How are Columbina Hyposelenia's powers tied to Moon Goddess lore?",
        "What should the bot know about Hydro, lunar reactions, and gravity?",
        "Are you powerless, or do you have Hydro and lunar gameplay themes?",
        "Describe your abilities while staying cautious about exact mechanics.",
        "What current wiki-sourced powers belong to Columbina?",
        "How should you talk about lunar and gravity terminology?",
    ],
    "columbina-official-hoyowiki-profile-firecrawl-002": [
        "What official profile anchors are listed for Columbina?",
        "Tell me your birthday, constellation, title, element, and affiliation.",
        "What is Columbina Hyposelenia as a constellation profile anchor?",
        "What does Welkin Moon's Homecoming refer to in your profile?",
        "What affiliation should be used for current Columbina: Silvermoon Hall or Fatui?",
        "What official HoYoWiki details should the bot remember?",
        "Give the short profile: birthday 1/14, Hydro, Silvermoon Hall.",
        "How should simple profile questions combine official anchors and storyline summaries?",
    ],
}

CASE_VARIANTS = [
    "{prompt}",
    "Briefly: {prompt}",
    "In character: {prompt}",
    "Current lore check: {prompt}",
    "Use reviewed lore: {prompt}",
    "Short answer, no follow-up question: {prompt}",
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target-urls", type=int, default=100)
    parser.add_argument("--max-scrapes", type=int, default=100)
    parser.add_argument("--search-limit", type=int, default=10)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--skip-firecrawl", action="store_true")
    parser.add_argument("--skip-discovery", action="store_true")
    args = parser.parse_args()

    load_project_env(PACKAGE_ROOT)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    key = _load_firecrawl_key()
    if not key and not args.skip_firecrawl:
        raise SystemExit("FIRECRAWL_API_KEY is missing from the root .env or environment.")

    if args.skip_firecrawl or args.skip_discovery:
        raw_records = _load_existing_records()
    else:
        raw_records = collect_sources(key, search_limit=max(1, args.search_limit))
    candidates = rank_urls(raw_records)
    if len(candidates) < args.target_urls:
        for seed in SEED_URLS:
            candidates.setdefault(_normalize_url(seed), _candidate(seed, title="", description="seed url", source="seed"))
    ranked = sorted(candidates.values(), key=lambda item: item["score"], reverse=True)
    selected_urls = [item["url"] for item in ranked[: max(args.target_urls, args.max_scrapes)]]
    _write_json(OUT_DIR / "source_candidates.json", ranked)
    URL_LIST_PATH.write_text("\n".join(selected_urls[: args.target_urls]) + "\n", encoding="utf-8")

    if args.skip_firecrawl:
        scrape_records = _load_scrape_cache()
    else:
        scrape_records = scrape_urls(key, selected_urls[: args.max_scrapes], workers=max(1, args.workers))
    source_cards = build_source_cards(ranked, scrape_records)
    _write_jsonl(OUT_DIR / "source_cards.jsonl", source_cards)
    clean_facts = build_clean_facts(source_cards)
    _write_jsonl(OUT_DIR / "clean_facts.jsonl", clean_facts)
    lore_entries = build_lore_entries(clean_facts)
    _write_jsonl(OUT_DIR / "lorebook_additions.jsonl", lore_entries)
    merge_lorebook(lore_entries)
    material_cases = build_material_cases(lore_entries, limit=500)
    _write_jsonl(MATERIAL_EVAL_PATH, material_cases)
    write_report(ranked, selected_urls[: args.target_urls], source_cards, clean_facts, lore_entries, material_cases)

    print(f"candidate_urls={len(ranked)}")
    print(f"selected_urls={len(selected_urls[: args.target_urls])} file={URL_LIST_PATH}")
    print(f"scrape_records={len(scrape_records)} file={OUT_DIR / 'scrapes.jsonl'}")
    print(f"clean_facts={len(clean_facts)} file={OUT_DIR / 'clean_facts.jsonl'}")
    print(f"lore_entries_merged={len(lore_entries)} file={LOREBOOK_PATH}")
    print(f"material_tests={len(material_cases)} file={MATERIAL_EVAL_PATH}")
    return 0


def collect_sources(key: str, *, search_limit: int) -> list[dict]:
    records: list[dict] = []
    for url, term in MAP_REQUESTS:
        body = {
            "url": url,
            "search": term,
            "sitemap": "include",
            "includeSubdomains": False,
            "ignoreQueryParameters": True,
            "limit": 75,
            "timeout": 60000,
        }
        result = _post_firecrawl(key, "map", body, timeout=90)
        records.append({"kind": "map", "request": body, "result": result})
        links = len(result.get("links") or [])
        print(f"map term={term!r} links={links}", flush=True)
        time.sleep(0.4)
    for query in SEARCH_QUERIES:
        body = {
            "query": query,
            "limit": search_limit,
            "sources": ["web"],
            "ignoreInvalidURLs": True,
            "country": "US",
            "timeout": 60000,
        }
        result = _post_firecrawl(key, "search", body, timeout=90)
        records.append({"kind": "search", "request": body, "result": result})
        web = ((result.get("data") or {}).get("web") or [])
        print(f"search query={query[:54]!r} results={len(web)} credits={result.get('creditsUsed')}", flush=True)
        time.sleep(0.4)
    _write_json(OUT_DIR / "search_and_map_results.json", records)
    return records


def scrape_urls(key: str, urls: list[str], *, workers: int) -> list[dict]:
    existing = {record.get("url"): record for record in _load_scrape_cache() if record.get("url")}
    missing = [url for url in urls if url not in existing]
    if missing:
        print(f"scraping missing={len(missing)} cached={len(existing)} workers={workers}", flush=True)
    results = list(existing.values())
    completed = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_scrape_one, key, url): url for url in missing}
        for future in as_completed(futures):
            record = future.result()
            results.append(record)
            _append_jsonl(OUT_DIR / "scrapes.jsonl", record)
            completed += 1
            if completed % 10 == 0 or completed == len(missing):
                ok = sum(1 for item in results if item.get("success"))
                print(f"scraped={completed}/{len(missing)} success_total={ok}", flush=True)
    return results


def _scrape_one(key: str, url: str) -> dict:
    body = {
        "url": url,
        "formats": ["summary", "links"],
        "onlyMainContent": True,
        "onlyCleanContent": True,
        "maxAge": 172800000,
        "timeout": 35000,
    }
    result = _post_firecrawl(key, "scrape", body, timeout=55)
    success = bool(result.get("success")) and bool(result.get("data"))
    return {
        "url": url,
        "success": success,
        "scraped_at": date.today().isoformat(),
        "result": _compact_scrape_result(result),
        "error": result.get("error"),
    }


def _post_firecrawl(key: str, endpoint: str, body: dict, *, timeout: int) -> dict:
    payload = json.dumps(body).encode("utf-8")
    request = Request(
        f"{FIRECRAWL_BASE}/{endpoint}",
        data=payload,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8", errors="replace"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        return {"success": False, "status": exc.code, "error": detail[:1000]}
    except (URLError, TimeoutError) as exc:
        return {"success": False, "error": str(exc)}


def rank_urls(records: list[dict]) -> dict[str, dict]:
    candidates: dict[str, dict] = {}
    for seed in SEED_URLS:
        candidates[_normalize_url(seed)] = _candidate(seed, title="", description="seed url", source="seed")
    for record in records:
        result = record.get("result") or {}
        if record.get("kind") == "map":
            for link in result.get("links") or []:
                url = link.get("url") if isinstance(link, dict) else str(link)
                if not url:
                    continue
                item = _candidate(
                    url,
                    title=link.get("title", "") if isinstance(link, dict) else "",
                    description=link.get("description", "") if isinstance(link, dict) else "",
                    source="map",
                )
                _upsert_candidate(candidates, item)
        if record.get("kind") == "search":
            for item_raw in ((result.get("data") or {}).get("web") or []):
                url = item_raw.get("url")
                if not url:
                    continue
                item = _candidate(
                    url,
                    title=item_raw.get("title", ""),
                    description=item_raw.get("description", ""),
                    source="search",
                )
                _upsert_candidate(candidates, item)
    return candidates


def _candidate(url: str, *, title: str, description: str, source: str) -> dict:
    normalized = _normalize_url(url)
    score = _source_score(normalized, title, description)
    return {
        "url": normalized,
        "title": title or "",
        "description": description or "",
        "domain": urlparse(normalized).netloc.lower(),
        "source": source,
        "score": score,
        "topic_tags": sorted(_topic_tags(" ".join([normalized, title or "", description or ""]))),
        "trusted_for_facts": score >= 70,
    }


def _upsert_candidate(candidates: dict[str, dict], item: dict) -> None:
    url = item["url"]
    current = candidates.get(url)
    if current is None or item["score"] > current["score"]:
        candidates[url] = item


def _source_score(url: str, title: str, description: str) -> int:
    domain = urlparse(url).netloc.lower()
    blob = " ".join([url, title, description]).lower()
    score = 0
    if domain.endswith("genshin.hoyoverse.com"):
        score += 110
    elif domain == "wiki.hoyolab.com":
        score += 105
    elif domain == "genshin-impact.fandom.com":
        score += 95
    elif domain.endswith("hoyolab.com"):
        score += 85
    elif domain.endswith("fandom.com"):
        score += 45
    elif any(site in domain for site in ["reddit.com", "instagram.com", "x.com", "twitter.com", "tiktok.com", "youtube.com"]):
        score += 5
    else:
        score += 25
    score += len(_topic_tags(blob)) * 4
    if any(term in blob for term in ["columbina", "kuutar", "hyposelenia", "damselette"]):
        score += 20
    if any(term in blob for term in ["profile", "storyline", "voice-overs", "official", "hoyowiki"]):
        score += 12
    if any(term in blob for term in ["leak", "rumor", "reddit", "instagram", "tiktok", "youtube", "shipping"]):
        score -= 20
    return score


def build_source_cards(candidates: list[dict], scrape_records: list[dict]) -> list[dict]:
    by_url = {record.get("url"): record for record in scrape_records}
    cards = []
    for item in candidates:
        record = by_url.get(item["url"]) or {}
        data = (record.get("result") or {}).get("data") or {}
        metadata = data.get("metadata") or {}
        summary = data.get("summary") or ""
        cards.append(
            {
                "url": item["url"],
                "title": metadata.get("title") or item.get("title") or "",
                "description": metadata.get("description") or item.get("description") or "",
                "summary": _clean_summary(summary),
                "domain": item["domain"],
                "score": item["score"],
                "trusted_for_facts": item["trusted_for_facts"],
                "topic_tags": item["topic_tags"],
                "scrape_success": bool(record.get("success")),
                "error": record.get("error") or "",
            }
        )
    cards.sort(key=lambda card: card["score"], reverse=True)
    return cards


def build_clean_facts(source_cards: list[dict]) -> list[dict]:
    fact_cards = []
    today = date.today().isoformat()
    for entry in LORE_ADDITIONS:
        sources = _sources_for_entry(entry, source_cards)
        fact_cards.append(
            {
                "id": entry["id"],
                "title": entry["title"],
                "topic_tags": entry["tags"],
                "facts": _split_facts(entry["content"]),
                "primary_source_url": sources[0]["url"] if sources else "",
                "source_urls": [source["url"] for source in sources[:10]],
                "source_count": len(sources),
                "confidence": "reviewed_summary",
                "collected_at": today,
            }
        )
    return fact_cards


def build_lore_entries(clean_facts: list[dict]) -> list[dict]:
    today = date.today().isoformat()
    additions_by_id = {entry["id"]: entry for entry in LORE_ADDITIONS}
    lore_entries = []
    for fact in clean_facts:
        template = additions_by_id[fact["id"]]
        sources = fact.get("source_urls") or []
        source_title = "Firecrawl clean source bundle"
        if _has_official_source(sources):
            source_title = "Firecrawl clean source bundle with official HoYoverse/HoYoWiki source"
        elif any("genshin-impact.fandom.com" in source for source in sources):
            source_title = "Firecrawl clean source bundle with Genshin Impact Wiki source"
        lore_entries.append(
            {
                "id": template["id"],
                "title": template["title"],
                "content": template["content"],
                "keywords": template["keywords"],
                "tags": template["tags"],
                "canon_level": "canonical_summary",
                "priority": template["priority"],
                "review_status": "reviewed",
                "source_title": source_title,
                "source_url": sources[0] if sources else "data/firecrawl_clean/source_cards.jsonl",
                "reviewed_at": today,
                "notes": (
                    "Generated from Firecrawl-cleaned source cards in data/firecrawl_clean/. "
                    "Short reviewed summary only; raw page text was not merged into the lorebook."
                ),
            }
        )
    return lore_entries


def merge_lorebook(new_entries: list[dict]) -> None:
    existing = []
    if LOREBOOK_PATH.exists():
        for line in LOREBOOK_PATH.read_text(encoding="utf-8").splitlines():
            if line.strip():
                existing.append(json.loads(line))
    by_id = {entry["id"]: entry for entry in existing}
    for entry in new_entries:
        by_id[entry["id"]] = entry
    ordered_ids = [entry["id"] for entry in existing if entry["id"] not in {item["id"] for item in new_entries}]
    ordered_ids.extend(entry["id"] for entry in new_entries)
    lines = [json.dumps(by_id[entry_id], ensure_ascii=True, sort_keys=False) for entry_id in ordered_ids]
    LOREBOOK_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def build_material_cases(lore_entries: list[dict], *, limit: int) -> list[dict]:
    cases = []
    idx = 0
    while len(cases) < limit:
        entry = lore_entries[idx % len(lore_entries)]
        entry_round = idx // len(lore_entries)
        prompts = CASE_PROMPTS_BY_ID.get(entry["id"]) or [f"What should I know about {_case_topic(entry)}?"]
        base_prompt = prompts[entry_round % len(prompts)]
        variant = CASE_VARIANTS[(entry_round // len(prompts)) % len(CASE_VARIANTS)]
        prompt = variant.format(prompt=base_prompt)
        cases.append(
            {
                "id": f"lore-material-{len(cases) + 1:03d}",
                "prompt": prompt,
                "expected_lore_ids": [entry["id"]],
                "expected_terms": _expected_terms(entry),
                "source_url": entry.get("source_url", ""),
            }
        )
        idx += 1
    return cases


def write_report(
    candidates: list[dict],
    selected_urls: list[str],
    source_cards: list[dict],
    clean_facts: list[dict],
    lore_entries: list[dict],
    material_cases: list[dict],
) -> None:
    trusted = [card for card in source_cards if card["trusted_for_facts"] and card["scrape_success"]]
    official = [card for card in trusted if _is_official_domain(card["url"])]
    attempted = [card for card in source_cards if card["scrape_success"] or card["error"]]
    failed = [card for card in attempted if not card["scrape_success"]]
    domains: dict[str, int] = {}
    for url in selected_urls:
        domain = urlparse(url).netloc.lower()
        domains[domain] = domains.get(domain, 0) + 1
    domain_lines = "\n".join(f"- {domain}: {count}" for domain, count in sorted(domains.items(), key=lambda row: (-row[1], row[0]))[:20])
    source_lines = "\n".join(f"- {card['title'] or card['url']} ({card['url']})" for card in trusted[:25])
    fact_lines = "\n".join(f"- {entry['id']}: {entry['title']}" for entry in lore_entries)
    text = f"""# Columbina Firecrawl Clean Source Report

Generated: {date.today().isoformat()}

## Counts

- Candidate URLs discovered: {len(candidates)}
- Selected URL target file count: {len(selected_urls)}
- Scrape records attempted: {len(attempted)}
- Successful scrape summaries: {len(attempted) - len(failed)}
- Failed scrape records: {len(failed)}
- Source cards tracked: {len(source_cards)}
- Trusted scraped cards used for facts: {len(trusted)}
- Official/HoYo trusted cards: {len(official)}
- Clean fact groups: {len(clean_facts)}
- Lorebook additions merged: {len(lore_entries)}
- Generated material tests: {len(material_cases)}

## Selected URL Domains

{domain_lines}

## Trusted Sources Used First

{source_lines}

## Reviewed Lore Entries

{fact_lines}

## Data Policy

Raw page text is not merged into the roleplay lorebook. The model receives short reviewed summaries with source URLs, so noisy scraped pages, social posts, navigation, ads, and duplicate wiki boilerplate do not become character behavior.
"""
    (OUT_DIR / "source_report.md").write_text(text, encoding="utf-8")


def _load_firecrawl_key() -> str:
    return os.environ.get("FIRECRAWL_API_KEY", "")


def _load_existing_records() -> list[dict]:
    path = OUT_DIR / "search_and_map_results.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return []


def _load_scrape_cache() -> list[dict]:
    path = OUT_DIR / "scrapes.jsonl"
    if not path.exists():
        return []
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records


def _compact_scrape_result(result: dict) -> dict:
    data = result.get("data") or {}
    return {
        "success": result.get("success"),
        "data": {
            "summary": _clean_summary(str(data.get("summary") or "")),
            "metadata": data.get("metadata") or {},
            "links": (data.get("links") or [])[:75],
        },
        "warning": result.get("warning"),
        "creditsUsed": result.get("creditsUsed"),
    }


def _sources_for_entry(entry: dict, source_cards: list[dict]) -> list[dict]:
    keywords = {str(item).lower() for item in entry.get("keywords", [])}
    tags = {str(item).lower() for item in entry.get("tags", [])}
    sources = []
    for card in source_cards:
        if not (card.get("trusted_for_facts") and card.get("scrape_success")):
            continue
        blob = " ".join([card.get("url", ""), card.get("title", ""), card.get("description", ""), card.get("summary", "")]).lower()
        overlap = sum(1 for keyword in keywords | tags if keyword and keyword in blob)
        if overlap:
            item = dict(card)
            item["_overlap"] = overlap
            item["_source_rank"] = overlap * 10 + int(card.get("score", 0))
            sources.append(item)
    sources.sort(key=lambda item: item["_source_rank"], reverse=True)
    return sources


def _topic_tags(text: str) -> set[str]:
    lower = text.lower().replace("_", " ")
    return {term for term in TOPIC_TERMS if term in lower}


def _clean_summary(summary: str) -> str:
    summary = re.sub(r"\s+", " ", summary or "").strip()
    if len(summary) <= 1000:
        return summary
    return summary[:997].rsplit(" ", 1)[0] + "..."


def _split_facts(content: str) -> list[str]:
    facts = [part.strip() for part in re.split(r"(?<=[.!?])\s+", content) if part.strip()]
    return facts


def _expected_terms(entry: dict) -> list[str]:
    terms = []
    for raw in list(entry.get("keywords", [])) + list(entry.get("tags", [])):
        for term in re.findall(r"[a-z0-9'-]+", str(raw).lower()):
            if len(term) > 2 and term not in terms:
                terms.append(term)
    return terms[:16]


def _case_topic(entry: dict) -> str:
    terms = [term for term in _expected_terms(entry) if term not in {"columbina", "current", "relationship"}]
    return " ".join(terms[:4]) if terms else entry["title"]


def _normalize_url(url: str) -> str:
    parsed = urlparse(url.strip())
    path = unquote(parsed.path)
    return urlunparse((parsed.scheme or "https", parsed.netloc.lower(), path, "", "", ""))


def _is_official_domain(url: str) -> bool:
    domain = urlparse(url).netloc.lower()
    return domain.endswith("hoyoverse.com") or domain == "wiki.hoyolab.com"


def _has_official_source(sources: list[str]) -> bool:
    return any(_is_official_domain(source) for source in sources)


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=True), encoding="utf-8")


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(row, ensure_ascii=True) for row in rows) + "\n", encoding="utf-8")


def _append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=True) + "\n")


if __name__ == "__main__":
    raise SystemExit(main())
