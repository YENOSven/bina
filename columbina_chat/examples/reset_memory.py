"""Reset Columbina's stored conversation memory and/or long-term facts.

Two independent things live in the same SQLite database
(data/columbina.sqlite3 by default): raw conversation turns (recency +
keyword-search recall) and long-term facts (MemoryBook's priority-ranked
"remember this specifically" store, including anything the background
fact-extraction in realtime_voice_chat.py has written). This lets you clear
either one independently, both, or preview counts first with --dry-run.

Close any running voice chat session before using this -- the database is
opened in WAL mode, and clearing rows while another process holds it open
can leave a stale -wal file around until that process's next checkpoint.

Examples:
    python examples/reset_memory.py --dry-run --all
    python examples/reset_memory.py --conversation
    python examples/reset_memory.py --facts --yes
    python examples/reset_memory.py --all
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from columbina_engine.env import load_project_env  # noqa: E402
from columbina_engine.persistence import PersistentStore  # noqa: E402


def _count(store: PersistentStore, table: str) -> int:
    with store.connect() as db:
        return int(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def main() -> int:
    load_project_env(PROJECT_ROOT)
    parser = argparse.ArgumentParser(
        description="Clear Columbina's stored conversation turns and/or long-term facts.",
    )
    parser.add_argument(
        "--memory-db",
        type=Path,
        default=Path(os.environ.get("MEMORY_DB_PATH") or PROJECT_ROOT / "data" / "columbina.sqlite3"),
        help="Path to the SQLite database (defaults to the same one the voice app uses).",
    )
    parser.add_argument("--conversation", action="store_true", help="Clear stored conversation turns.")
    parser.add_argument(
        "--facts",
        action="store_true",
        help="Clear long-term facts (MemoryBook), including anything auto-extracted from past "
        "conversations. Baseline facts from config/memories.yaml are re-seeded automatically the "
        "next time the app starts -- this resets to that curated baseline, not to a blank slate.",
    )
    parser.add_argument("--all", action="store_true", help="Shorthand for --conversation --facts.")
    parser.add_argument("--dry-run", action="store_true", help="Report counts only; delete nothing.")
    parser.add_argument("--yes", action="store_true", help="Skip the confirmation prompt.")
    args = parser.parse_args()

    if args.all:
        args.conversation = True
        args.facts = True
    if not args.conversation and not args.facts:
        parser.error("Nothing to do -- pass --conversation, --facts, or --all.")

    print(f"Database: {args.memory_db}")
    if not args.memory_db.exists():
        print("Database file does not exist yet; nothing to clear.")
        return 0

    store = PersistentStore(args.memory_db)
    conversation_count = _count(store, "conversation_turns") if args.conversation else 0
    facts_count = _count(store, "long_term_memories") if args.facts else 0

    if args.conversation:
        print(f"Conversation turns: {conversation_count}")
    if args.facts:
        print(f"Long-term facts: {facts_count}")

    if args.dry_run:
        print("Dry run: nothing deleted.")
        return 0

    if conversation_count == 0 and facts_count == 0:
        print("Nothing to clear.")
        return 0

    if not args.yes:
        targets = [
            name
            for flag, name in ((args.conversation, "conversation turns"), (args.facts, "long-term facts"))
            if flag
        ]
        reply = input(
            f"This will permanently delete {' and '.join(targets)} from {args.memory_db}. Type 'yes' to continue: "
        ).strip().lower()
        if reply != "yes":
            print("Cancelled.")
            return 1

    if args.conversation:
        removed = store.clear_conversation_turns()
        print(f"Cleared {removed} conversation turn(s).")
    if args.facts:
        removed = store.clear_long_term_memories()
        print(f"Cleared {removed} long-term fact(s). Baseline facts from config/memories.yaml will "
              "be re-seeded next time the app starts.")

    store.checkpoint()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
