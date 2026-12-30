"""Keep proposed grid columns as hints only. Verify the returned source addresses."""

import agent57 as base
from agent61 import Work
from agent64 import Agent as Agent64
from agent68 import Store, commit, gather, partition, remember
from proof68 import attribute as request_evidence
from proof68 import reconcile, validate
from retrieve61 import expand
from service510 import publish


def attribute(s, rt):
    result = request_evidence(s, rt)
    # The proposal has already served its purpose in candidate ranking and
    # request assembly. Do not let it replace the returned source addresses.
    grid = getattr(rt.context.task, "grid", None)
    if grid:
        grid.pop("column_plan", None)
    return result


__all__ = [
    "Agent64",
    "Store",
    "Work",
    "base",
    "commit",
    "expand",
    "gather",
    "partition",
    "publish",
    "reconcile",
    "remember",
    "validate",
]
