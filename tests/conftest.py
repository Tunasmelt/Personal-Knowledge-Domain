from pathlib import Path

import pytest

from pkd.config import load_config
from pkd.models import Item
from pkd.store import Store

ROOT = Path(__file__).resolve().parent.parent
FIX = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture
def cfg():
    return load_config(ROOT / "config" / "topics.yaml")


@pytest.fixture
def store():
    return Store(":memory:")


@pytest.fixture
def paper(store):
    item = Item(
        source="arxiv", source_id="2601.01234", version="v2", url="https://arxiv.org/abs/2601.01234",
        title="Securing Tool Calls", topic="agent-security",
        text="We study prompt injection through tool descriptions in MCP servers. We find that 43 of 60 "
             "tested clients execute instructions embedded in tool metadata without confirmation.",
    )
    store.add_item(item)
    return item
