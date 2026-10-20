"""Suite-wide guards for running the tests under pytest.

Each test module is also a script (`python -m backend.tests.<name>`) whose
run() puts the planner offline and injects the stub generator before
calling its tests. pytest calls the test functions directly and never runs
run(), so without this file every pipeline test would call Gemini with the
key in backend/.env -- the region catalogue test alone runs all fifteen
regions -- and send generation to whatever GENERATOR_BACKEND names,
including the Colab GPU. The suite must cost nothing and be deterministic,
so both are pinned here for every test.

Tests that set their own generator (a hallucinating stub, a fake remote)
still do: set_generator() in the test body runs after this fixture.

The local CPU diffusion check downloads ~4 GB of weights and runs for many
minutes, so it runs only when asked for: GEOCF_RUN_DIFFUSION=1.
"""

from __future__ import annotations

import os

import pytest

import backend.agents.planner as planner_mod
from backend.agents import generator_node
from backend.generator.stub import StubGenerator

# Modules that test the Gemini client itself, against a fake transport.
REAL_PLANNER_MODULES = {"test_planner_fallback"}
HEAVY_MODULES = {"test_phase4_generator"}

# Captured before any test module loads. Several modules assign an offline
# stub to planner_mod.parse_intent_with_gemini and never restore it (fine
# when each runs as its own script); the modules that test the real
# function get it back explicitly rather than inheriting a leaked stub.
REAL_PARSE = planner_mod.parse_intent_with_gemini


def pytest_collection_modifyitems(config, items):
    if os.environ.get("GEOCF_RUN_DIFFUSION") == "1":
        return
    skip = pytest.mark.skip(reason="CPU diffusion; set GEOCF_RUN_DIFFUSION=1")
    for item in items:
        if item.module.__name__.rsplit(".", 1)[-1] in HEAVY_MODULES:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def offline_pipeline(request, monkeypatch):
    module = request.module.__name__.rsplit(".", 1)[-1]
    if module in REAL_PLANNER_MODULES:
        monkeypatch.setattr(planner_mod, "parse_intent_with_gemini",
                            REAL_PARSE)
    else:
        monkeypatch.setattr(planner_mod, "parse_intent_with_gemini",
                            lambda *a, **k: (None, "offline"))
    previous = generator_node._generator
    generator_node.set_generator(StubGenerator())
    yield
    generator_node.set_generator(previous)
