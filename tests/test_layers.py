import importlib

import pytest

MODULES = [
    "grudgekeep.core.daemon",
    "grudgekeep.core.client",
    "grudgekeep.core.types",
    "grudgekeep.core.receipts",
    "grudgekeep.telemetry.exporter",
    "grudgekeep.incidents.minimize",
    "grudgekeep.replay.bundle",
    "grudgekeep.replay.runner",
    "grudgekeep.freshness.outcomes",
    "grudgekeep.agents",
    "grudgekeep.cli",
]


@pytest.mark.parametrize("name", MODULES)
def test_module_imports(name):
    assert importlib.import_module(name)
