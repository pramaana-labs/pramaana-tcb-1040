"""`grade`: TaxCalcBench's own grader against its answer keys with the corrected cells of corrections/.

    python -m unittest discover -s tests -v

Without a TaxCalcBench checkout, these tests check the corrections file and what `grade` hands TaxCalcBench's grader
(a stand-in grader prints the job back). With PRAMAANA_TCB_TEST_CHECKOUT set to a TaxCalcBench checkout at the pinned
commit (and uv installed), they also run TaxCalcBench's real grader: returns that copy the published answer keys are
wrong on exactly the corrected cells and right everywhere else; returns that copy the keys with the corrections are
right on every line; a correction whose published value the key does not hold is refused; another model's saved
outputs are graded. The returns are built here from the keys, when the tests run: no key value is in this file.
"""
import contextlib
import csv
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pramaana_tcb_1040 as client  # noqa: E402
from test_client import INPUTS, fake_taxcalcbench  # noqa: E402

# A stand-in for TaxCalcBench's grader: it prints back what it was handed (the job on stdin) and exits with code 3.
ECHO = ("import json, sys; job = json.load(sys.stdin); "
        "print('MODE', job['mode'], job.get('provider'), job.get('model'), job.get('name')); "
        "print('CELLS', len(job['corrections'])); "
        "[print('RETURN', case, len(text)) for case, text in sorted(job.get('returns', {}).items())]; "
        "print('ty25-us-001: No saved outputs found for x'); sys.exit(3)")


# A stand-in for TaxCalcBench's own quick eval on its published keys: it prints what it was asked to grade.
PUBLISHED_ECHO = "import sys; print('PUBLISHED', *sys.argv[1:])"


def grade(*args: str, runner=None, commit: str | None = None) -> tuple[object, str]:
    """The client's `grade ARGS`, with no token, key or server in the environment: (its exit code or message, what
    it printed)."""
    printed = io.StringIO()
    environment = {k: v for k, v in os.environ.items()
                   if k not in ("PRAMAANA_TCB_TOKEN", "PRAMAANA_TCB_SERVER") and not k.endswith("_API_KEY")}
    with mock.patch.dict(os.environ, environment, clear=True), contextlib.redirect_stdout(printed), \
            mock.patch.object(client, "GRADE_RUNNER", runner or client.GRADE_RUNNER), \
            mock.patch.object(client, "PUBLISHED_RUNNER", [sys.executable, "-c", PUBLISHED_ECHO] if runner else
                              client.PUBLISHED_RUNNER), \
            mock.patch.object(client, "TCB_COMMIT", commit or client.TCB_COMMIT):
        try:
            outcome = client.main(["grade", *args])
        except SystemExit as stop:
            outcome = stop.code
    return outcome, printed.getvalue()


class TestTheCorrections(unittest.TestCase):
    """corrections/key-corrections.csv, as the client reads it."""

    rows = client.corrections()

    def test_one_row_per_corrected_cell_in_five_documented_kinds(self):
        self.assertEqual(len(self.rows), 40)
        self.assertEqual(len({(row["household"], row["line"]) for row in self.rows}), 40)
        self.assertEqual(Counter(row["category"] for row in self.rows), {
            "stated-no-beside-amount": 17, "ny-tuition-credit": 10, "va-19a-19b": 6, "ca-009-mortgage-interest": 5,
            "va-age-deduction": 2})

    def test_thirteen_cells_are_in_taxcalcbench_s_own_known_issues_and_twenty_seven_are_new(self):
        said = Counter((row["household"], row["category"], row["in_tcb_readme"]) for row in self.rows)
        self.assertEqual(sum(n for (_, _, known), n in said.items() if known != "new"), 13)
        self.assertEqual(said[("ty25-ny-003", "stated-no-beside-amount", "known")], 7)
        self.assertEqual({(case, known) for case, category, known in said if category == "va-19a-19b"},
                         {("ty25-va-005", "known-in-part"), ("ty25-va-006", "known"), ("ty25-va-007", "known")})

    def test_every_row_says_how_its_value_is_derived_why_and_from_which_official_text(self):
        for row in self.rows:
            self.assertRegex(row["household"], r"^ty25-(ny|va|ca)-0\d\d$")
            self.assertRegex(row["line"], r"^Line \w+: ")
            self.assertNotEqual(row["published"], row["corrected"], row)
            for name in ("form", "xpath", "how_derived", "reason", "official_text"):
                self.assertGreater(len(row[name]), 10, (row["household"], row["line"], name))
            self.assertIn("https://", row["source"])
            self.assertIn('"', row["official_text"])          # the text is quoted

    def test_a_file_that_corrects_a_cell_twice_is_refused(self):
        self.assertRaisesRegex(SystemExit, "corrected twice", self.reread, lambda rows: rows + rows[:1])

    def test_a_value_that_is_not_whole_dollars_is_refused(self):
        self.assertRaisesRegex(SystemExit, "whole dollars", self.reread,
                               lambda rows: [{**rows[0], "corrected": "12.5"}, *rows[1:]])

    def test_a_file_with_other_columns_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "c.csv")
            path.write_text("household,line,value\nty25-ny-002,Line 62,1\n")
            self.assertRaisesRegex(SystemExit, "its columns are not", client.corrections, path)

    def reread(self, change):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "c.csv")
            with path.open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=client.CORRECTION_COLUMNS)
                writer.writeheader()
                writer.writerows(change(self.rows))
            return client.corrections(path)


class TestWhatGradeHandsTheGrader(unittest.TestCase):
    """`grade` against a stand-in TaxCalcBench checkout and a stand-in grader."""

    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp(prefix="pramaana-tcb-1040-grade-")).resolve()
        cls.tcb, cls.commit = fake_taxcalcbench(cls.folder)
        cls.returns = cls.folder / "returns"
        (cls.returns / "ty25-ny-003").mkdir(parents=True)
        (cls.returns / "ty25-ny-003" / "return.md").write_text("a return in a household's folder")
        (cls.returns / "ty25-va-001.md").write_text("a return named for its household")
        (cls.returns / "notes.md").write_text("not a return")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.folder)

    def run_grade(self, *args):
        return grade(*args, "--tcb", str(self.tcb), runner=[sys.executable, "-c", ECHO], commit=self.commit)

    def test_a_folder_s_returns_are_handed_over_in_either_layout_and_a_missing_household_is_named(self):
        outcome, printed = self.run_grade("--returns", str(self.returns))
        self.assertEqual(outcome, 3, printed)                       # the grader's exit code
        self.assertIn("MODE folder None None returns\nCELLS 40\n", printed)
        self.assertIn("RETURN ty25-ny-003 32\nRETURN ty25-va-001 32\n", printed)
        self.assertIn("ty25-ny-004: no return in", printed)         # the stand-in checkout's third household
        self.assertNotIn("No saved outputs found", printed)
        self.assertEqual(sorted(INPUTS), ["ty25-ny-003", "ty25-ny-004", "ty25-va-001"])

    def test_without_a_folder_the_returns_run_saved_are_graded(self):
        outcome, printed = self.run_grade()
        self.assertIn("MODE saved pramaana pramaana-tcb-1040 None", printed)

    def test_both_scores_the_main_one_first(self):
        outcome, printed = self.run_grade()
        self.assertEqual(outcome, 3, printed)                                  # the first grader's exit code
        self.assertRegex(printed, r"(?s)=== MAIN SCORE: .*===\nMODE saved pramaana pramaana-tcb-1040 None\nCELLS 40\n"
                                  r".*=== TaxCalcBench's own score: .*===\nPUBLISHED pramaana pramaana-tcb-1040\n")
        outcome, printed = self.run_grade("--returns", str(self.returns))   # a folder: the same evaluator, no cell
        self.assertRegex(printed, r"(?s)CELLS 40\n.*=== TaxCalcBench's own score: .*===\nMODE folder None None "
                                  r"returns\nCELLS 0\n")                     # corrected

    def test_edited_inputs_are_graded_an_edited_answer_key_is_refused_and_the_hint_restores_it(self):   # L5, M1
        tcb, commit = fake_taxcalcbench(Path(tempfile.mkdtemp(dir=self.folder)))
        run = lambda: grade("--tcb", str(tcb), runner=[sys.executable, "-c", ECHO], commit=commit)
        (tcb / client.TEST_DATA / "ty25-ny-003/input/remaining_data.json").write_bytes(b'{"edited": 1}')
        (tcb / client.TEST_DATA / "ty25-ny-003/input/1099b_1.pdf").write_bytes(b"%PDF-1.4 added")
        outcome, printed = run()
        self.assertIn("MODE saved", printed)                                   # graded: the grader never reads them
        (tcb / client.TEST_DATA / "ty25-va-001/output.xml").write_bytes(b"<Return>edited</Return>")
        outcome, printed = run()
        self.assertIn("1 households' answer keys differ from TaxCalcBench's", str(outcome))
        self.assertIn("ty25-va-001", str(outcome))
        self.assertNotIn("MODE", printed)                                      # nothing graded
        subprocess.run(str(outcome).split("Restore them with: ")[1], shell=True, check=True)
        outcome, printed = run()
        self.assertIn("MODE saved", printed)                                   # restored: graded again

    def test_another_model_s_saved_outputs_can_be_graded(self):
        outcome, printed = self.run_grade("--model", "anthropic/claude-opus-5-5")
        self.assertIn("MODE saved anthropic claude-opus-5-5 None", printed)

    def test_a_model_named_without_its_provider_is_refused(self):
        outcome, printed = self.run_grade("--model", "claude-opus-5-5")
        self.assertIn("PROVIDER/MODEL", str(outcome))

    def test_a_folder_with_no_household_s_return_is_refused(self):
        outcome, printed = self.run_grade("--returns", str(self.folder))
        self.assertIn("holds no return", str(outcome))

    def test_a_checkout_at_another_commit_is_refused(self):
        outcome, printed = grade("--returns", str(self.returns), "--tcb", str(self.tcb),
                                 runner=[sys.executable, "-c", ECHO], commit="0" * 40)
        self.assertIn("the server runs TaxCalcBench at", str(outcome))
        self.assertNotIn("MODE", printed)


def key_value(tree, xpath: str) -> float:
    """What TaxCalcBench's grader reads from an answer key at XPATH (an absolute path, perhaps ending in /@attribute;
    nothing there reads as 0), read with the standard library."""
    path, _, attribute = xpath.partition("/@")
    steps = path.strip("/").split("/")
    if tree.tag != steps[0]:
        return 0.0
    node = tree.find("/".join(steps[1:]))
    text = node.get(attribute) if node is not None and attribute else (node.text if node is not None else None)
    return float(text) if text and text.strip() else 0.0


# TaxCalcBench's own quick eval reading one return's evaluation file: the cost it reads, its source, and what its table
# prints as Cost/Return for that return alone (its own functions; no answer key is read).
COST_IN_THE_TABLE = """import sys
from pathlib import Path
from types import SimpleNamespace
from tax_calc_bench import config
from tax_calc_bench.base_runner import BaseRunner
from tax_calc_bench.quick_runner import QuickRunner
usage = QuickRunner(tax_year=config.TY25)._load_generation_usage(Path(sys.argv[1]))
print(usage.cost_usd, usage.cost_source, BaseRunner._format_cost_per_return(
    BaseRunner._average_generation_metric([SimpleNamespace(generation_usage=usage)], "cost_usd")))
"""


@unittest.skipUnless(os.environ.get("PRAMAANA_TCB_TEST_CHECKOUT"), "set PRAMAANA_TCB_TEST_CHECKOUT to run")
class TestTaxCalcBenchsTableOfAReplaysCost(unittest.TestCase):
    """krs, Dec 10: a replay's Cost/Return in TaxCalcBench's own table is $0.00 (no model call), not "-"."""

    def test_a_replay_s_evaluation_file_is_0_00_in_taxcalcbench_s_table(self):
        tcb = Path(os.environ["PRAMAANA_TCB_TEST_CHECKOUT"]).resolve()
        with tempfile.TemporaryDirectory() as folder:
            saved = Path(folder) / "ty25-ny-003" / client.PROVIDER / client.MODEL / \
                f"model_completed_return_{client.LEVEL}_1.md"
            saved.parent.mkdir(parents=True)
            saved.write_text("a return")
            (saved.parent / client.USAGE.format(client.LEVEL)).write_text(
                client.usage_report("j1", "ty25-ny-003", {client.SECONDS: 14.8}, replay=True))
            said = subprocess.run(["uv", "run", "python", "-c", COST_IN_THE_TABLE, str(saved)], cwd=tcb,
                                  capture_output=True, text=True, timeout=600)
        self.assertEqual(said.stdout.split(), ["0.0", "none:", "no", "model", "call", "$0.00"], said.stderr)


@unittest.skipUnless(os.environ.get("PRAMAANA_TCB_TEST_CHECKOUT"), "set PRAMAANA_TCB_TEST_CHECKOUT to run")
class TestTaxCalcBenchsGraderOnTheCorrectedKey(unittest.TestCase):
    """TaxCalcBench's real grader, through `uv run`, on returns built from its own answer keys."""

    @classmethod
    def setUpClass(cls):
        cls.tcb = Path(os.environ["PRAMAANA_TCB_TEST_CHECKOUT"]).resolve()
        cls.folder = Path(tempfile.mkdtemp(prefix="pramaana-tcb-1040-grade-")).resolve()
        fields = json.loads(subprocess.run(
            ["uv", "run", "python", "-c", "import json; from tax_calc_bench.ty25_scoring import "
             "TY25_SCORING_FIELDS_BY_JURISDICTION as F; print(json.dumps({j: [[f.label, f.xpath] for f in fs] "
             "for j, fs in F.items()}))"], cwd=cls.tcb, capture_output=True, text=True, check=True).stdout)
        cls.rows = client.corrections()
        corrected = {(row["household"], row["line"]): row["corrected"] for row in cls.rows}
        cls.cases = sorted(p.name for p in (cls.tcb / client.TEST_DATA).iterdir() if p.name.startswith("ty25-"))
        cls.lines = 0
        for kind in ("published", "corrected"):
            for case in cls.cases:
                tree = ET.parse(cls.tcb / client.TEST_DATA / case / "output.xml").getroot()
                rows = []
                for label, xpath in fields[case.split("-")[1]]:
                    value = key_value(tree, xpath)
                    if kind == "corrected":
                        value = float(corrected.get((case, label), value))
                    rows.append(f"{label} | built from the key | ${value:,.2f}")
                cls.lines += len(rows) if kind == "published" else 0
                (cls.folder / kind / case).mkdir(parents=True)
                (cls.folder / kind / case / "return.md").write_text("\n".join(rows) + "\n")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.folder)

    def counted(self, printed: str) -> tuple[int, int, int, int]:
        """The returns, fully right (strict), lines right and lines graded `grade` counted."""
        m = re.search(r": (\d+) returns of \d+ households .*?fully right: (\d+) strict, \d+ lenient; lines right: "
                      r"(\d+) of (\d+)", printed)
        self.assertIsNotNone(m, printed)
        return tuple(int(g) for g in m.groups())

    def test_returns_that_copy_the_published_keys_are_wrong_on_exactly_the_corrected_cells(self):
        outcome, printed = grade("--returns", str(self.folder / "published"), "--tcb", str(self.tcb))
        self.assertEqual(outcome, 0, printed)
        households = len({row["household"] for row in self.rows})
        self.assertEqual(self.counted(printed), (len(self.cases), len(self.cases) - households,
                                                 self.lines - len(self.rows), self.lines))
        self.assertEqual(printed.count(": wrong\n"), len(self.rows))
        self.assertIn("SUMMARY TABLE", printed)                     # TaxCalcBench's own table

    def test_returns_that_copy_the_corrected_keys_are_right_on_every_line(self):
        outcome, printed = grade("--returns", str(self.folder / "corrected"), "--tcb", str(self.tcb))
        self.assertEqual(outcome, 0, printed)
        self.assertEqual(self.counted(printed), (len(self.cases), len(self.cases), self.lines, self.lines))
        self.assertEqual(printed.count(": right\n"), len(self.rows))
        self.assertRegex(printed, r"\b50×1/50 +100\.00% +100\.00% +100\.00% +100\.00%")

    def test_a_correction_whose_published_value_the_key_does_not_hold_is_not_applied(self):
        path = self.folder / "changed.csv"
        with path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=client.CORRECTION_COLUMNS)
            writer.writeheader()
            writer.writerows([{**self.rows[0], "published": str(int(self.rows[0]["published"]) + 1)}, *self.rows[1:]])
        outcome, printed = grade("--returns", str(self.folder / "corrected"), "--tcb", str(self.tcb),
                                 "--corrections", str(path))
        self.assertNotEqual(outcome, 0, printed)
        self.assertIn(f"NOT APPLIED: {self.rows[0]['household']} {self.rows[0]['line']}", printed)
        self.assertNotIn("Counted", printed.split(client.TCB_SCORE)[0])   # no corrected score (TaxCalcBench's own may follow)

    def test_another_model_s_saved_outputs_are_graded_with_taxcalcbench_s_own_quick_eval(self):
        outcome, printed = grade("--model", "anthropic/claude-opus-5-5", "--tcb", str(self.tcb))
        self.assertEqual(outcome, 0, printed)
        self.assertRegex(printed, r"claude-opus-5-5 +high +- +50×1/50 ")
        self.assertRegex(printed, r"ty25-va-006 Line 19a: right in \d+ of \d+ returns")


if __name__ == "__main__":
    unittest.main()
