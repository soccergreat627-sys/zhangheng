"""Check the scope labels against independently transcribed references."""

import unittest
from collections import Counter, defaultdict

from .. import score
from . import restore_cases


class TestScopeLabels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = restore_cases.templates()
        cls.sessions = defaultdict(list)
        for t in cls.rows:
            cls.sessions[t["session"]].append(t)

    def test_scope_set_integrity(self):
        self.assertEqual(len(score.keyed(self.rows)), 84)
        self.assertEqual(len(self.sessions), 4)
        self.assertEqual(len({t["doc"] for t in self.rows if t["doc"]}), 16)
        self.assertEqual(
            Counter(t["kind"] for t in self.rows),
            dict(open=18, article=31, fact=16, ambiguous=15, clear=4),
        )
        self.assertEqual(sum("item" in t["tags"] for t in self.rows), 10)
        unique = set()
        for t in self.rows:
            self.assertEqual(
                set(t),
                {"id", "session", "turn", "question", "kind", "tags", "doc", "sha256", "spans"},
            )
            self.assertEqual(bool(t["doc"]), t["kind"] not in ("ambiguous", "clear"))
            self.assertEqual(bool(t["doc"]), bool(t["sha256"]))
            for line, start, stop in t["spans"]:
                self.assertGreaterEqual(line, 1)
                self.assertGreaterEqual(start, 0)
                self.assertGreater(stop, start)
                self.assertNotIn((t["doc"], line), unique)
                unique.add((t["doc"], line))
        self.assertEqual(len(unique), 47)

    def test_references_and_history_boundaries(self):
        # One-based numbers transcribed from the questions. They never enter a model or a score.
        turn_targets = [[5, 3, 6], [3, 6, 4, 7], [2, 5, 3], [4, 7, 8, 11]]
        ordinal_targets = [[1, 3, 2, 1], [2, 1, 3, 4], [2, 3, 4, 1, 1], [1, 3, 4, 3]]
        for rows, turns, ordinals in zip(
            self.sessions.values(), turn_targets, ordinal_targets, strict=True
        ):
            self.assertEqual(len(rows), 21)
            self.assertEqual(len({t["doc"] for t in rows if t["doc"]}), 4)
            self.assertEqual(sum("turn" in t["tags"] for t in rows), len(turns))
            self.assertEqual(sum("ordinal" in t["tags"] for t in rows), len(ordinals))
            order = []
            boundary = 0
            for j, t in enumerate(rows, 1):
                self.assertEqual(t["turn"], j)
                if t["kind"] == "clear":
                    order = []
                    boundary = j
                if t["kind"] == "open" and t["doc"] not in order:
                    order.append(t["doc"])
                if t["doc"]:
                    self.assertIn(t["doc"], order)
                if "turn" in t["tags"]:
                    target = turns.pop(0)
                    self.assertTrue(boundary < target < j)
                    self.assertEqual(t["doc"], rows[target - 1]["doc"])
                if "ordinal" in t["tags"]:
                    self.assertEqual(t["doc"], order[ordinals.pop(0) - 1])
                if "cleared" in t["tags"]:
                    self.assertGreater(boundary, 0)
                    self.assertEqual(order, [])
