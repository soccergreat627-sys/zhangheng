import agent57 as base
import agent65 as old
from agent61 import Work
from agent64 import Agent as Agent64
from compat65 import CurrentHistory
from evidence65 import gather
from intent662 import Ledger
from memory65 import DEFAULT
from retrieve61 import expand
from route663 import Resolver
from service510 import publish


class Store(CurrentHistory, old.Store):
    def __init__(self, source, idx, path, budget=DEFAULT):
        self.source = source
        self.idx = idx
        self.budget = budget
        self.journal = Ledger(path, idx.revision, budget)
        self.router = Resolver(idx.catalog, idx, budget)


__all__ = ["Agent64", "Work", "base", "expand", "gather", "publish"]
