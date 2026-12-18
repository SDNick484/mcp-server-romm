"""Fixtures for every test module.

Async tests run on anyio's pytest plugin (``pytest.mark.anyio``), as in the sibling servers,
and never on pytest-asyncio. The shared tests (``test_tasks.py``, ``test_remote.py``,
``test_authorization.py``) are written for anyio and rely on each sibling's conftest providing
``anyio_backend``. With pytest-asyncio's auto mode installed beside it, pytest-asyncio also took
the shared ``start`` fixture in ``test_tasks.py``: the fixture ran on one event loop and its
tasks on another, so a task left dropping cancellations kept pytest-asyncio's loop from closing,
and the suite hung on Python 3.12 and 3.14 until CI's 15 minute limit.
"""

from __future__ import annotations

import pytest


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
