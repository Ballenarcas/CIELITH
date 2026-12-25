"""How often the search by words brings the right memory (ADR 0017). All of it is invented.

`pytest tests/integration/test_memory_search.py -s` prints the figures.
"""

import json
import os
import uuid
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy.orm import Session

from alembic import command
from app.database.session import get_engine
from app.modules.memories.service import create_memory, matching_memories
from app.modules.users.models import User

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(
        os.environ.get("RUN_POSTGRES_TESTS") != "1", reason="RUN_POSTGRES_TESTS is not set"
    ),
]

SET = json.loads(Path(__file__).with_name("memory_questions.json").read_text(encoding="utf-8"))


def test_the_search_by_words_finds_what_shares_a_word() -> None:
    command.upgrade(Config("alembic.ini"), "head")
    found: dict[str, list[bool]] = {"words": [], "meaning": []}
    brought: list[int] = []
    with Session(get_engine()) as db:
        user = User(email=f"{uuid.uuid4()}@example.com", password_hash="x", display_name="Ada")
        db.add(user)
        db.flush()
        keys = {
            create_memory(db, user, content=content, pinned=False).id: key
            for key, content in SET["memories"].items()
        }
        for question in SET["questions"]:
            result = [keys[m.id] for m in matching_memories(db, user, question["text"])]
            if question["kind"] == "none":
                brought.append(len(result[:8]))
            else:
                found[question["kind"]].append(question["answer"] in result[:5])
            print(question["kind"], question["text"], "->", result[:8])
        db.rollback()

    share = {kind: sum(hits) / len(hits) for kind, hits in found.items()}
    print(share, "brought when nothing fits:", brought)
    assert share["words"] == 1.0
