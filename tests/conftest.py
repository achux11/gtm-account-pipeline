import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gtm import db  # noqa: E402


@pytest.fixture
def con(tmp_path):
    return db.connect(tmp_path / "test.db")


def tool_response(payload, tool_id="tool_1"):
    """Shape of an Anthropic Messages response that contains one tool call."""
    return SimpleNamespace(content=[SimpleNamespace(type="tool_use", id=tool_id, name="record_icp_assessment",
                                                    input=payload)])


class FakeClaude:
    """Returns queued responses (or raises queued exceptions) in order."""

    def __init__(self, *responses):
        self.queue = list(responses)
        self.calls = []
        self.messages = self

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        item = self.queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
