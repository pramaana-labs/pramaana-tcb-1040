"""What a user reads says what the client does.

    python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pramaana_tcb_1040 as client  # noqa: E402


class TestTheReadme(unittest.TestCase):
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    said = " ".join(readme.split())

    def test_it_names_the_reader(self):
        self.assertIn("Panini-1, Pramaana's own model", self.said)

    def test_it_leads_with_the_fresh_read(self):
        self.assertLess(self.readme.index("**Fresh read** (`--fresh`)"), self.readme.index("**Replay** (the default)"))
        self.assertLess(self.readme.index(client.FULL), self.readme.index("pramaana-tcb-1040 run --all   "))

    def test_it_says_no_key_is_needed_and_a_run_is_free(self):
        self.assertIn("No key or account is needed, and a run is free.", self.said)

    def test_it_gives_both_scores_the_corrected_one_first(self):
        self.assertIn("`run` prints two scores: first the main score, on TaxCalcBench's answer keys with 40 corrected "
                      "cells; then TaxCalcBench's own score, on its published keys.", self.said)

    def test_it_names_the_pinned_commit(self):
        self.assertIn(f"`{client.TCB_COMMIT[:9]}`", self.readme)

    def test_it_states_the_limits(self):
        self.assertIn("2 jobs at a time, 30 jobs an hour, and 100 households read fresh an hour", self.said)

    def test_it_says_a_fresh_read_s_cost_is_an_estimate_and_names_no_rate_or_base_model(self):   # krs, Dec 9
        self.assertIn("Cost/Return for a fresh read is an estimate: its tokens priced at public rates for a comparable "
                      "open model; a replay costs nothing.", self.said)
        for not_named in ("0.06", "1.96", "per million"):
            self.assertNotIn(not_named, self.readme)
            self.assertNotIn(not_named, (ROOT / "pramaana_tcb_1040.py").read_text(encoding="utf-8"))

    def test_it_says_what_is_kept_and_for_how_long(self):
        self.assertIn("Send only TaxCalcBench's files or made-up ones, never real tax documents. Our server deletes each "
                      "job's files after 7 days and keeps request logs (including IP addresses) for 180 days.",
                      self.said)


if __name__ == "__main__":
    unittest.main()
