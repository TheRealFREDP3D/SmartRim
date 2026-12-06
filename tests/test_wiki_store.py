"""Tests for the wiki facts store (YAML source -> SQLite + FTS5 index)."""

import os
import tempfile
import time
import unittest

from smartrim import wiki_store

YAML = """\
- text: Batteries store power at 50% efficiency
  source_page: Batteries
  status: verified
- text: Simple meal provides 0.9 nutrition
  source_page: Meals
  status: verified
- text: Colonists require 1.6 nutrition per day
  source_page: [Food, Nutrition]
  status: verified
- text: Unreviewed claim about boomrats
  source_page: Boomrat
  status: unverified
"""


class TestWikiFact(unittest.TestCase):
    def test_citation_single_and_multi_page(self):
        one = wiki_store.WikiFact(text="A", pages=("Food",))
        two = wiki_store.WikiFact(text="B", pages=("Food", "Nutrition"))
        bare = wiki_store.WikiFact(text="C")
        self.assertEqual(one.citation(), "A (wiki:Food)")
        self.assertEqual(two.citation(), "B (wiki:Food, wiki:Nutrition)")
        self.assertEqual(bare.citation(), "C")

    def test_page_is_the_first_citation(self):
        fact = wiki_store.WikiFact(text="B", pages=("Food", "Nutrition"))
        self.assertEqual(fact.page, "Food")


class TestLoadFacts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.yaml = os.path.join(self.tmp, "facts.yaml")

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, body=YAML):
        with open(self.yaml, "w", encoding="utf-8") as fh:
            fh.write(body)

    def test_load_parses_entries_and_skips_empty_text(self):
        self._write(YAML + "- text: ''\n  source_page: Food\n- not-a-dict\n")
        facts = wiki_store.load_facts(self.yaml)
        self.assertEqual(len(facts), 4)
        self.assertEqual(facts[2].pages, ("Food", "Nutrition"))
        self.assertFalse(facts[3].verified)

    def test_missing_file_returns_empty(self):
        self.assertEqual(wiki_store.load_facts(os.path.join(self.tmp, "nope.yaml")), [])

    def test_bad_yaml_returns_empty(self):
        self._write("- text: [unclosed\n")
        self.assertEqual(wiki_store.load_facts(self.yaml), [])


class TestWikiFactStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.yaml = os.path.join(self.tmp, "facts.yaml")
        self.db = os.path.join(self.tmp, "facts.sqlite")
        with open(self.yaml, "w", encoding="utf-8") as fh:
            fh.write(YAML)
        self.store = wiki_store.WikiFactStore(yaml_path=self.yaml, db_path=self.db)

    def tearDown(self):
        import shutil

        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_reindex_counts_all_facts(self):
        self.assertEqual(self.store.reindex(verbose=False), 4)
        self.assertEqual(self.store.count(), 4)
        self.assertEqual(self.store.count(verified_only=True), 3)

    def test_retrieve_by_page_is_case_insensitive(self):
        self.store.reindex(verbose=False)
        facts = self.store.retrieve(pages=["meals"])
        self.assertEqual([fact.text for fact in facts], ["Simple meal provides 0.9 nutrition"])

    def test_retrieve_by_any_cited_page(self):
        self.store.reindex(verbose=False)
        for page in ("Food", "Nutrition"):
            facts = self.store.retrieve(pages=[page])
            self.assertEqual(
                [fact.text for fact in facts],
                ["Colonists require 1.6 nutrition per day"],
            )

    def test_retrieve_by_query_uses_fts(self):
        self.store.reindex(verbose=False)
        facts = self.store.retrieve(query="nutrition")
        self.assertTrue(facts)
        self.assertTrue(all("nutrition" in fact.text.lower() for fact in facts))

    def test_query_and_pages_narrow_each_other(self):
        self.store.reindex(verbose=False)
        # "nutrition" hits Food/Nutrition/Meals, but not the Batteries page.
        self.assertEqual(self.store.retrieve(pages=["Batteries"], query="nutrition"), [])
        facts = self.store.retrieve(pages=["Meals"], query="nutrition")
        self.assertEqual([fact.text for fact in facts], ["Simple meal provides 0.9 nutrition"])

    def test_verified_only_hides_unreviewed_facts(self):
        self.store.reindex(verbose=False)
        facts = self.store.retrieve(query="boomrat")
        self.assertEqual(facts, [])
        facts = self.store.retrieve(query="boomrat", verified_only=False)
        self.assertEqual(len(facts), 1)

    def test_retrieve_limit_is_respected(self):
        self.store.reindex(verbose=False)
        self.assertEqual(len(self.store.retrieve(limit=2)), 2)
        self.assertEqual(self.store.retrieve(limit=0), [])

    def test_ensure_fresh_rebuilds_when_yaml_is_newer(self):
        self.store.reindex(verbose=False)
        with open(self.yaml, "a", encoding="utf-8") as fh:
            fh.write("- text: New fact about pemmican\n  source_page: Pemmican\n  status: verified\n")
        newer = time.time() + 5
        os.utime(self.yaml, (newer, newer))
        facts = self.store.retrieve(query="pemmican")
        self.assertEqual([fact.text for fact in facts], ["New fact about pemmican"])

    def test_empty_yaml_builds_an_empty_index(self):
        with open(self.yaml, "w", encoding="utf-8") as fh:
            fh.write("")
        self.assertEqual(self.store.reindex(verbose=False), 0)
        self.assertEqual(self.store.retrieve(), [])


if __name__ == "__main__":
    unittest.main()
