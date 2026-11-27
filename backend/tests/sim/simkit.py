"""Small, fast simulated days for tests (same code paths as full runs; only the config is smaller)."""
from __future__ import annotations

import copy
import json
from functools import lru_cache

from app.config import get_settings
from app.services.context import limits_from, rules_from
from app.sim.engine import Engine, make_engine_config
from app.sim.policies import POLICIES
from app.sim.tape import build_tape
from app.sim.world import CONFIG_FILE, build_world, map_inputs


def small_config(attempts: int = 350, **overrides) -> dict:
    c = json.loads(CONFIG_FILE.read_text())
    c = copy.deepcopy(c)
    c["demand"]["attempts_per_day"] = attempts
    for path, value in overrides.items():
        node = c
        keys = path.split("__")
        for k in keys[:-1]:
            node = node[k]
        node[keys[-1]] = value
    return c


@lru_cache
def world():
    return build_world()


def tape_for(scenario="S1", seed=1, roster=50, cfg=None):
    cfg = cfg or small_config()
    return build_tape(cfg, "test-config", scenario, seed, roster, world())


def run_engine(tape, cfg=None, policy="baseline", limits=None):
    cfg = cfg or small_config()
    s = get_settings()
    _, matrix = map_inputs()
    e = Engine(tape, make_engine_config(cfg, limits or limits_from(s), rules_from(s)), matrix, POLICIES[policy]())
    e.run()
    return e
