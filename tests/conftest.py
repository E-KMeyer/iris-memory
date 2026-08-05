from __future__ import annotations

import pytest

from iris_memory import MemoryStore


@pytest.fixture
def store(tmp_path):
    return MemoryStore.create(tmp_path / "memory")
