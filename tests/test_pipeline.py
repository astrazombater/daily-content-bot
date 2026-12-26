"""Offline tests: no network, no API keys."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import analyzer  # noqa: E402
import generator  # noqa: E402
import main  # noqa: E402
import publisher  # noqa: E402

NOW = datetime.now(timezone.utc)


def item(title="Probe returns 42 samples from asteroid", url="https://example.org/a",
         category="space", days=0):
    return analyzer.Item(category, title, url, "The probe returned 42 samples.", "Test",
                         NOW - timedelta(days=days))


def content(**overrides):
    data = {name: "The probe returned 42 samples." for name in generator.TEXT_FIELDS}
    data.update(card_points=["One fact", "Two fact", "Three fact"],
                hashtags=["space", "probe", "asteroid", "science"])
    data.update(overrides)
    return data


class AnalyzerTests(unittest.TestCase):
    def test_history_blocks_repeats(self):
        history = {"posts": [{"key": item().key, "title": item().title, "category": "space"}]}
        self.assertTrue(analyzer.is_duplicate(item(), history))
        reworded = item(title="Probe returns 42 samples from an asteroid",
                        url="https://other.example/b")
        self.assertTrue(analyzer.is_duplicate(reworded, history))

    def test_stale_dropped_and_categories_rotate(self):
        history = {"posts": [{"key": "x", "title": "old thing", "category": "space"}]}
        ranked = analyzer.rank([
            item(), item("Old story entirely", "https://e.org/old", days=30),
            item("Fresh anime announcement today", "https://e.org/anime", "anime")], history)
        self.assertEqual([i.category for i in ranked], ["anime", "space"])

    def test_sky_today(self):
        self.assertIn("Moon", analyzer.sky_today()[0].title)


class GeneratorTests(unittest.TestCase):
    def test_invented_numbers_are_flagged(self):
        bad = generator.validate(content(short_post="It returned 9000 samples"))
        self.assertEqual(generator.unsupported_numbers(bad, item()), {"9000"})

    def test_urls_removed_and_lengths_enforced(self):
        out = generator.validate(content(short_post="See https://fake.example " + "a " * 400))
        self.assertNotIn("http", out["short_post"])
        self.assertLessEqual(len(out["short_post"]), 220)


class PipelineTests(unittest.TestCase):
    def test_full_run_records_history_and_drafts(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.json"
            load, save = analyzer.load_history, analyzer.save_history
            with mock.patch.dict(os.environ, {"PLATFORMS": "quora,twitter"}, clear=True), \
                 mock.patch.object(analyzer, "load_history", lambda: load(path)), \
                 mock.patch.object(analyzer, "save_history", lambda h: save(h, path)), \
                 mock.patch.object(analyzer, "fetch_all", lambda: [item()]), \
                 mock.patch.object(generator, "generate", lambda i: content()), \
                 mock.patch.object(publisher, "create_draft_issue",
                                   return_value="https://issue") as issue:
                self.assertEqual(main.run(), 0)
                self.assertEqual(main.run(), 0)  # same day: nothing new
            issue.assert_called_once()
            posts = json.loads(path.read_text())["posts"]
            self.assertEqual(len(posts), 1)
            self.assertIn("draft", posts[0]["platforms"]["quora"])


if __name__ == "__main__":
    unittest.main()
