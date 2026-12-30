"""Offline consistency checks for the independently locked second batch."""

import unittest
from collections import Counter, defaultdict

from .. import score
from . import restore_cases


class TestConfirmation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = restore_cases.templates()

    def test_no_answers_or_text_fields_in_public_coordinates(self):
        keys = {"id", "session", "turn", "question", "kind", "tags", "doc", "sha256", "spans"}
        for t in self.rows:
            self.assertEqual(set(t), keys)
            self.assertEqual(bool(t["doc"]), bool(t["sha256"]))
            for line, start, stop in t["spans"]:
                self.assertGreaterEqual(line, 1)
                self.assertGreaterEqual(start, 0)
                self.assertGreater(stop, start)

    def test_cases_and_unique_targets(self):
        self.assertEqual(len(score.keyed(self.rows)), 357)
        self.assertEqual(sum(len(t["spans"]) for t in self.rows), 430)
        self.assertEqual(
            Counter(t["kind"] for t in self.rows),
            dict(open=40, article=120, missing=40, fact=40, triple=90, ambiguous=17, clear=10),
        )
        for kind in ["triple", "fact", "article"]:
            selected = [t for t in self.rows if t["kind"] == kind]
            self.assertEqual(len({t["doc"] for t in selected}), 40)
        targets = set()
        for t in self.rows:
            if not t["spans"]:
                continue
            self.assertEqual(len({span[0] for span in t["spans"]}), 1)
            key = t["doc"], t["spans"][0][0]
            self.assertNotIn(key, targets)
            targets.add(key)

    def test_followups_and_resets(self):
        groups = defaultdict(list)
        for t in self.rows:
            groups[t["session"]].append(t)
        self.assertEqual(len(groups), 10)
        for rows in groups.values():
            self.assertTrue(31 <= len(rows) <= 41)
            self.assertEqual(sum(t["kind"] == "clear" for t in rows), 1)
            self.assertEqual(len({t["doc"] for t in rows if t["doc"]}), 4)
            since_reset = []
            for i, t in enumerate(rows):
                self.assertEqual(t["turn"], i + 1)
                if t["kind"] == "clear":
                    self.assertEqual(rows[i + 1]["kind"], "ambiguous")
                    since_reset = []
                if t["kind"] == "open":
                    since_reset.append(t["doc"])
                if "return" in t["tags"]:
                    self.assertIn(t["doc"], since_reset)
                    self.assertNotEqual(t["doc"], rows[i - 1]["doc"])
                if "linked" in t["tags"]:
                    self.assertEqual(t["doc"], rows[i - 1]["doc"])
                    self.assertIn(rows[i - 1]["kind"], ("triple", "fact"))
                if "correction" in t["tags"]:
                    self.assertEqual(rows[i - 1]["kind"], "article")
                    self.assertEqual(t["doc"], rows[i - 1]["doc"])
