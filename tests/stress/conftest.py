"""Every test in tests/stress is marked `stress`: skipped by default (they take minutes).
Run them with:  uv run pytest -m stress tests/stress"""
import pathlib

import pytest

_HERE = pathlib.Path(__file__).parent


def pytest_collection_modifyitems(config, items):
    for item in items:
        if _HERE in pathlib.Path(str(item.fspath)).parents:
            item.add_marker(pytest.mark.stress)
