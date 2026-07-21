from __future__ import annotations

import json

from columbina_engine.quest_canon import (
    QuestCanonStore,
    format_quest_canon,
    should_lookup_quest_canon,
)


def test_quest_canon_is_on_demand_and_prefers_columbina_lines(tmp_path):
    source = tmp_path / "dialogue.jsonl"
    rows = [
        {
            "quest_id": 1,
            "chapter_title": "A Test Quest",
            "role": "Marionette",
            "text": "Columbina once joined me for tea.",
            "source_url": "https://example.test/1",
            "is_columbina": False,
        },
        {
            "quest_id": 1,
            "chapter_title": "A Test Quest",
            "role": "The Damselette",
            "text": "Sandrone dislikes it when I examine the key on her back.",
            "source_url": "https://example.test/1",
            "is_columbina": True,
        },
    ]
    source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    store = QuestCanonStore(source, tmp_path / "canon.sqlite3")

    assert not should_lookup_quest_canon("hello bina")
    assert should_lookup_quest_canon("What do you think about Sandrone?")
    matches = store.search("What do you think about Sandrone?", limit=2)

    assert matches[0]["role"] == "The Damselette"
    assert "key on her back" in matches[0]["content"]
    assert "facts and relationship continuity" in format_quest_canon(matches)
    store.close()


def test_quest_canon_rebuilds_when_source_changes(tmp_path):
    source = tmp_path / "dialogue.jsonl"
    source.write_text(
        json.dumps(
            {
                "quest_id": 2,
                "chapter_title": "First",
                "role": "The Damselette",
                "text": "The kuuhenki are waiting outside.",
                "source_url": "https://example.test/2",
                "is_columbina": True,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    database = tmp_path / "canon.sqlite3"
    first = QuestCanonStore(source, database)
    assert first.search("kuuhenki", limit=1)
    first.close()

    source.write_text(
        json.dumps(
            {
                "quest_id": 3,
                "chapter_title": "Second",
                "role": "Columbina",
                "text": "Arlecchino came to the tea party.",
                "source_url": "https://example.test/3",
                "is_columbina": True,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    second = QuestCanonStore(source, database)

    assert not second.search("kuuhenki", limit=1)
    assert second.search("Arlecchino", limit=1)[0]["quest_id"] == 3
    second.close()


def test_retrieval_mixer_prioritizes_the_named_entity_and_adds_scene_context(tmp_path):
    source = tmp_path / "dialogue.jsonl"
    rows = [
        {
            "quest_id": 4,
            "chapter_title": "A Friendship",
            "route": "Workshop",
            "role": "The Damselette",
            "text": "Sandrone is my friend, even when she pretends to be annoyed with me.",
            "source_url": "https://example.test/4",
            "node_id": "10",
            "source_order": 10,
            "is_columbina": True,
            "mentions_columbina": True,
        },
        {
            "quest_id": 4,
            "chapter_title": "A Friendship",
            "route": "Workshop",
            "role": "Sandrone",
            "text": "Please stop touching that mechanism.",
            "source_url": "https://example.test/4",
            "node_id": "11",
            "source_order": 11,
            "is_columbina": False,
            "mentions_columbina": True,
        },
        {
            "quest_id": 4,
            "chapter_title": "A Friendship",
            "route": "Workshop",
            "role": "Paimon",
            "text": "Those two certainly have an unusual way of getting along.",
            "source_url": "https://example.test/4",
            "node_id": "12",
            "source_order": 12,
            "is_columbina": False,
            "mentions_columbina": True,
        },
        {
            "quest_id": 5,
            "chapter_title": "Names",
            "route": "Elsewhere",
            "role": "The Damselette",
            "text": "I have a different relationship with names than other people.",
            "source_url": "https://example.test/5",
            "node_id": "20",
            "source_order": 20,
            "is_columbina": True,
            "mentions_columbina": True,
        },
    ]
    source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    store = QuestCanonStore(source, tmp_path / "canon.sqlite3")

    matches = store.search("What is your relationship with Sandrone?", limit=3)

    assert matches[0]["retrieval_expert"] == "direct_voice"
    assert "Sandrone is my friend" in matches[0]["content"]
    assert any(item["retrieval_expert"] == "scene_context" for item in matches)
    assert store.last_diagnostics["selected"] == 3
    store.close()


def test_identity_questions_activate_local_canon_without_named_entities():
    assert should_lookup_quest_canon("Where did you come from?")
    assert should_lookup_quest_canon("Are you still a Harbinger?")
    assert not should_lookup_quest_canon("How was your afternoon?")


def test_fact_graph_surfaces_false_gender_and_death_premises(tmp_path):
    source = tmp_path / "dialogue.jsonl"
    source.write_text(
        json.dumps(
            {
                "quest_id": 9,
                "chapter_title": "Friends",
                "role": "Columbina",
                "text": "Sandrone is doing well.",
                "source_url": "https://example.test/9",
                "is_columbina": True,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    facts = tmp_path / "facts.yaml"
    facts.write_text(
        "entities:\n"
        "  sandrone:\n"
        "    aliases: [sandrone]\n"
        "    facts: [Sandrone is a woman and is alive.]\n"
        "    attributes:\n"
        "      gender: woman\n"
        "      alive: true\n",
        encoding="utf-8",
    )
    store = QuestCanonStore(source, tmp_path / "canon.sqlite3", facts)
    query = "Since Sandrone was a man and died, do you still miss him?"
    context = format_quest_canon(store.search(query, limit=2), query=query)

    assert "male references" in context
    assert "death premise" in context
    store.close()
