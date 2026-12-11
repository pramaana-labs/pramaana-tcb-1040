"""The client against a stand-in server on this machine's loopback: no network, no real key, no model call.
Every run has an API key variable set (unless a test says otherwise): the client must never send it.

    python -m unittest discover -s tests -v

With PRAMAANA_TCB_TEST_CHECKOUT set to a TaxCalcBench checkout at the pinned commit (and uv installed), one more test
runs TaxCalcBench's real grader on made-up returns of two households: it checks only that the grader read them.
"""
import contextlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pramaana_tcb_1040 as client  # noqa: E402

KEY, TOKEN = "test-model-key-not-a-real-one", "test-job-token-not-a-real-one"     # TOKEN: the job's, from its POST
INPUTS = {"ty25-ny-003": {"w2_1.pdf": b"%PDF-1.4 a W-2", "remaining_data.json": b'{"filing_status": "single"}'},
          "ty25-ny-004": {"1099int_1.pdf": b"%PDF-1.4 a 1099-INT", "remaining_data.json": b"{}"},
          "ty25-va-001": {"w2_1.pdf": b"%PDF-1.4 another W-2", "remaining_data.json": b"{}"}}
RETURN = b"Form 1040: U.S. Individual Income Tax Return\n===\nLine 1a: Total amount from Form(s) W-2 | W-2 | $1\n"
STOP = "a check stopped it: two documents disagree"
STARTING = b'{"state": "starting"}'                         # the front's answer while the worker starts
# A versions.json of a replay (what a user is told, client.READS) with one more field a user is not shown: the
# client prints none of it.
VERSIONS = {"system": {"version": "pramaana-tcb-1040", "checksum": "0" * 64}, "taxcalcbench": {"commit": "c18e71ca1"},
            "read": {"model": "panini-1", "tools": "none", "made": client.READS["replay"]},
            "more": {"name": "a name not shown to users"}}
FRESH = {**VERSIONS, "read": {**VERSIONS["read"], "made": client.READS["fresh"]}}
NOT_OURS = "some other read"                                   # neither our recorded read nor a fresh one
# TaxCalcBench's quick eval reads a return's time and cost from its evaluation report with these two patterns
# (tax_calc_bench/quick_runner.py at c18e71ca1, lines 107-120).
TIME_LINE, COST_LINE = (re.compile(r"^  Generation time: ([0-9.eE+-]+) seconds$", re.M),
                        re.compile(r"^  Cost: \$([0-9.eE+-]+) USD(?: \(([^)]+)\))?$", re.M))
# A stand-in for TaxCalcBench's code: its model list, and a --quick-eval (its grader on the PUBLISHED key, which this
# client must never run) that lists, for each listed model, the households with a saved return.
FAKE_CONFIG = 'TY25_PROVIDER_TO_MODELS = {"anthropic": ["claude-opus-5-5"]}\n'
FAKE_MAIN = '''import sys
from pathlib import Path
from tax_calc_bench import config


def main():
    assert sys.argv[1:] == ["--quick-eval"], sys.argv
    cases = sorted(p.name for p in Path("tax_calc_bench/ty25/test_data").iterdir())
    for provider, models in config.TY25_PROVIDER_TO_MODELS.items():
        for model in models:
            graded = [c for c in cases if list(Path("tax_calc_bench/ty25/results", c, provider, model).glob(
                "model_completed_return_*_*.md"))]
            for case in cases:
                if case not in graded:
                    print(f"{case}: No saved outputs found for {model}")
            print("PUBLISHED-KEY SUMMARY TABLE")
            print(f"{provider}/{model} graded {len(graded)}/{len(cases)}: {' '.join(graded)}")
'''


# A stand-in for the client's corrected-key grader (GRADE_SCRIPT, run in the checkout with the job on stdin): it lists
# the households with a saved return under the job's model, as TaxCalcBench's quick eval finds them, and whether the
# key reached its environment.
FAKE_CORRECTED = '''import json, os, sys
from pathlib import Path
job = json.load(sys.stdin)
assert job["mode"] == "saved", job
cases = sorted(p.name for p in Path("tax_calc_bench/ty25/test_data").iterdir())
graded = [c for c in cases if list(Path("tax_calc_bench/ty25/results", c, job["provider"], job["model"]).glob(
    "model_completed_return_*_*.md"))]
for case in cases:
    if case not in graded:
        print(f"{case}: No saved outputs found for {job['model']}")
print(f"CORRECTED KEY ({len(job['corrections'])} cells)")
print(f"{job['provider']}/{job['model']} graded {len(graded)}/{len(cases)}: {' '.join(graded)}")
print("the key reached the grader" if any(k.endswith("_API_KEY") for k in os.environ) else "no key in the grader")
print("a virtual environment reached the grader" if os.environ.get("VIRTUAL_ENV") else
      "no virtual environment in the grader")
'''


def fake_taxcalcbench(root: Path) -> tuple[Path, str]:
    """A git repository shaped like TaxCalcBench (made-up files), committed: (its folder, the commit)."""
    tcb = root / "tax-calc-bench"
    files = {"tax_calc_bench/__init__.py": b"", "tax_calc_bench/config.py": FAKE_CONFIG.encode(),
             "tax_calc_bench/main.py": FAKE_MAIN.encode()}
    for case, inputs in INPUTS.items():
        files[f"{client.TEST_DATA}/{case}/output.xml"] = b"<Return/>"
        files.update({f"{client.TEST_DATA}/{case}/input/{name}": data for name, data in inputs.items()})
    for name, data in files.items():
        (tcb / name).parent.mkdir(parents=True, exist_ok=True)
        (tcb / name).write_bytes(data)
    git = ["git", "-C", str(tcb), "-c", "user.name=test", "-c", "user.email=test@example.com"]
    subprocess.run(["git", "init", "--quiet", str(tcb)], check=True)
    subprocess.run([*git, "add", "--all"], check=True)
    subprocess.run([*git, "commit", "--quiet", "--message", "a stand-in for TaxCalcBench"], check=True)
    return tcb, client.git(tcb, "rev-parse", "HEAD").decode().strip()


def job_status(state: str, **households: str) -> dict:
    return {"job": "j1", "state": state, "households": {
        case.replace("_", "-"): {"state": s.split(": ")[0], **({"reason": s.split(": ", 1)[1]} if ": " in s else {})}
        for case, s in households.items()}}


class StandIn(BaseHTTPRequestHandler):
    """The runner's API v1, scripted: every request is kept; the job's status follows SCRIPT (the last one repeats;
    a number is an HTTP error; no script: no such job); RETURNS are the finished households' return.md; REFUSAL
    refuses the job; the first STARTING calls get the server's 503 "starting". VERSIONS is the versions.json it sends
    with the returns."""
    seen, script, returns, refusal, models, starting, versions, outcomes = [], [], {}, None, 200, 0, {}, None
    returns_status = None                                   # an HTTP error for GET .../returns (None: the returns)

    def answer(self, code: int, body: bytes, kind: str = "application/json") -> None:
        self.send_response(code)
        if code == 503 and body == STARTING:
            self.send_header("Retry-After", "0")
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        StandIn.seen.append(("POST", self.path, dict(self.headers), body))
        if StandIn.starting:
            StandIn.starting -= 1
            return self.answer(503, STARTING)
        if StandIn.refusal:
            return self.answer(*StandIn.refusal)
        if "Authorization" in self.headers:          # the open server takes a job with no token
            return self.answer(400, b'{"error": "a job request takes no token"}')
        read = multipart(dict(self.headers), body).get("read", b"").decode()
        if read not in ("replay", "fresh"):
            return self.answer(400, b'{"error": "read is replay or fresh"}')
        self.answer(202, json.dumps({"job": "j1", "households": [], "status_url": "/v1/jobs/j1",
                                     "job_token": TOKEN}).encode())

    def do_GET(self):
        StandIn.seen.append(("GET", self.path, dict(self.headers), b""))
        if StandIn.starting:
            StandIn.starting -= 1
            return self.answer(503, STARTING)
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self.answer(404, b'{"error": "no such job"}')       # any other token sees nothing
        if self.path == "/v1/jobs/j1" and StandIn.script:
            status = StandIn.script.pop(0) if len(StandIn.script) > 1 else StandIn.script[0]
            return self.answer(status, b"busy") if isinstance(status, int) else self.answer(
                200, json.dumps(status).encode())
        if self.path == "/v1/jobs/j1/returns" and StandIn.returns_status:
            return self.answer(StandIn.returns_status, b'{"error": "the worker broke off before answering"}')
        if self.path == "/v1/jobs/j1/returns":
            zipped = io.BytesIO()
            with zipfile.ZipFile(zipped, "w") as returns:
                for case, text in StandIn.returns.items():
                    returns.writestr(f"{case}/return.md", text)
                returns.writestr("outcomes.json", json.dumps(StandIn.outcomes or StandIn.script[-1]["households"]))
                returns.writestr("versions.json", json.dumps(StandIn.versions, indent=1))
            return self.answer(200, zipped.getvalue(), "application/zip")
        self.answer(404, b'{"error": "no such job"}')

    def log_message(self, *args):
        pass


def posted() -> list:
    """The requests that sent a job."""
    return [request for request in StandIn.seen if request[0] == "POST"]


def multipart(headers: dict, body: bytes) -> dict:
    """The form's parts by name, from a multipart/form-data body."""
    boundary = headers["Content-Type"].split("boundary=")[1].encode()
    return {re.search(rb'name="([^"]+)"', part).group(1).decode(): part.partition(b"\r\n\r\n")[2][:-2]
            for part in body.split(b"--" + boundary)[1:-1]}


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.folder = Path(tempfile.mkdtemp(prefix="pramaana-tcb-1040-test-")).resolve()   # as the client prints it
        StandIn.models, StandIn.starting, StandIn.versions, StandIn.outcomes = 200, 0, VERSIONS, None

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.folder)

    @classmethod
    def run_client(cls, tcb: Path, commit: str, *args: str, server: str = "", grader=None,
                   key: str | None = KEY) -> tuple[object, str]:
        """The client's ARGS (`run ...` or `fetch ...`) against the stand-in server, with an API key KEY in the
        environment (None: no key; no read needs one, and the client must never send it): (its exit code or message,
        what it printed). Its own grader's environment (and so the key, if it got there) goes to GRADED."""
        StandIn.seen.clear()
        printed = io.StringIO()
        with mock.patch.dict(os.environ, {"SOME_PROVIDER_API_KEY": key or "", "VIRTUAL_ENV": "/a/venv/of/the/client"}), \
                mock.patch.object(client, "PUBLISHED_RUNNER", [sys.executable, "-c", client.PUBLISHED_CODE]), \
                mock.patch.object(client, "JOBS_FILE", cls.folder / "home" / ".pramaana-tcb-1040" / "jobs.json"), \
                mock.patch.object(client, "TCB_COMMIT", commit), mock.patch.object(client, "POLL_SECONDS", 0), \
                mock.patch.object(client, "GRADE_RUNNER", grader or [sys.executable, "-c", FAKE_CORRECTED]), \
                contextlib.redirect_stdout(printed):
            if key is None:
                del os.environ["SOME_PROVIDER_API_KEY"]
            try:
                outcome = client.main([*args, "--tcb", str(tcb), "--server", server or cls.url])
            except SystemExit as stop:
                outcome = stop.code
        return outcome, printed.getvalue()


class TestRun(Case):
    """One run of `--state ny` (2 households), a replay (the default): ty25-ny-003 finishes; ty25-ny-004 is stopped by a
    check and had a return of ours from an earlier job; ty25-va-001 (not in this job) has two earlier returns of ours,
    with their time and cost, and one of another model. TestFreshRun runs the same with --fresh."""
    FRESH = False

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tcb, commit = fake_taxcalcbench(cls.folder)
        (cls.tcb / client.TEST_DATA / "ty25-ny-003/input/.DS_Store").write_bytes(b"not TaxCalcBench's")
        for case in ("ty25-ny-004", "ty25-va-001"):
            cls.saved(case).parent.mkdir(parents=True)
            cls.saved(case).write_bytes(b"an earlier job's return")
        cls.saved("ty25-va-001").with_name("model_completed_return_xhigh_2.md").write_bytes(b"an earlier job's return")
        cls.saved("ty25-va-001").with_name("evaluation_result_xhigh_1.md").write_bytes(b"an earlier job's time")
        cls.other().parent.mkdir(parents=True)
        cls.other().write_bytes(b"another model's return")
        StandIn.refusal, StandIn.returns, StandIn.starting = None, {"ty25-ny-003": RETURN}, 2
        StandIn.script = [job_status("queued", ty25_ny_003="queued", ty25_ny_004="queued"),
                          503,
                          job_status("running", ty25_ny_003="reading", ty25_ny_004="queued"),
                          job_status("running", ty25_ny_003="computing", ty25_ny_004="reading"),
                          job_status("running", ty25_ny_003="computing", ty25_ny_004=f"stopped: {STOP}"),
                          {**job_status("done", ty25_ny_003="finished", ty25_ny_004=f"stopped: {STOP}"),
                           "started": "2026-12-10T09:00:05-08:00", "ended": "2026-12-10T09:01:17-08:00"}]
        StandIn.versions = FRESH if cls.FRESH else VERSIONS
        StandIn.outcomes = {"ty25-ny-003": {"state": "finished", "inputs": "TaxCalcBench's own", "seconds": 41.5,
                                            "read_cost_usd": 0.1312},     # a replay's: not this job's (no call)
                            "ty25-ny-004": {"state": "stopped", "reason": STOP, "inputs": "TaxCalcBench's own",
                                            "read_cost_usd": 0.12}}
        cls.outcome, cls.printed = cls.run_client(cls.tcb, commit, "run", "--state", "ny",
                                                  *(["--fresh"] if cls.FRESH else []))
        cls.requests = list(StandIn.seen)
        StandIn.outcomes = None

    @classmethod
    def saved(cls, case: str) -> Path:
        return cls.tcb / client.RESULTS / case / "pramaana" / "pramaana-tcb-1040" / "model_completed_return_xhigh_1.md"

    @classmethod
    def other(cls) -> Path:
        return cls.tcb / client.RESULTS / "ty25-va-001/anthropic/claude-opus-5-5/model_completed_return_high_1.md"

    def test_a_household_with_no_return_makes_the_exit_non_zero(self):
        self.assertEqual(self.outcome, 1, self.printed)                        # ty25-ny-004 stopped; ny-003 graded
        self.assertIn("(so this run exits with a non-zero code)", self.printed)

    def test_while_the_server_starts_the_job_is_sent_again_with_one_line_said(self):
        posts = [r for r in self.requests if r[0] == "POST"]
        self.assertEqual(len(posts), 3)                                        # two 503 "starting", then 202
        forms = [multipart(r[2], r[3]) for r in posts]
        self.assertTrue(all(form == forms[0] for form in forms))               # the same submission each time
        self.assertEqual(self.printed.count("the server is starting; waiting"), 1)

    def test_the_command_that_picks_the_job_up_is_printed_before_any_wait(self):
        first = self.printed.splitlines()[1]                                    # after "the server is starting"
        self.assertTrue(first.startswith("job j1: 2 households sent, " + (
            "a fresh read by Panini-1" if self.FRESH else
            "a replay: it recomputes the returns from our recorded Panini-1 read, with no reading (it checks the "
            "computation, not the reading)")), first)
        self.assertIn(f"; {client.TIMING}. ", first)
        self.assertIn(f"pramaana-tcb-1040 fetch --job j1 --tcb {self.tcb} --server {self.url}", first)

    def test_the_zip_holds_each_household_s_input_files_as_taxcalcbench_has_them(self):
        posts = [r for r in self.requests if r[0] == "POST"]
        self.assertEqual({r[1] for r in posts}, {"/v1/jobs"})
        form = multipart(posts[-1][2], posts[-1][3])                           # the one accepted
        self.assertEqual(set(form), {"inputs", "tcb_commit", "read"})
        self.assertEqual(form["read"], b"fresh" if self.FRESH else b"replay")
        self.assertEqual(form["tcb_commit"].decode(), client.git(self.tcb, "rev-parse", "HEAD").decode().strip())
        with zipfile.ZipFile(io.BytesIO(form["inputs"])) as inputs:
            sent = {name: inputs.read(name) for name in inputs.namelist()}
        self.assertEqual(sent, {f"{case}/input/{name}": data for case in ("ty25-ny-003", "ty25-ny-004")
                                for name, data in INPUTS[case].items()})       # no answer key, no stray file

    def test_the_client_sends_no_key(self):
        for method, path, headers, body in self.requests:
            self.assertEqual(headers.get("Authorization"), None if method == "POST" else f"Bearer {TOKEN}")
            self.assertNotIn(KEY.encode(), body + path.encode() + json.dumps(headers).encode())

    def test_neither_the_key_nor_the_token_is_printed_or_written(self):
        self.assertNotIn(KEY, self.printed)
        self.assertNotIn(TOKEN, self.printed)
        kept = self.folder / "home" / ".pramaana-tcb-1040" / "jobs.json"     # the job's token: there only, yours only
        self.assertEqual(json.loads(kept.read_text()), {f"{self.url} j1": TOKEN})
        self.assertEqual((kept.stat().st_mode & 0o777, kept.parent.stat().st_mode & 0o777), (0o600, 0o700))
        for path in self.folder.rglob("*"):
            if path.is_file() and path != kept:
                self.assertNotIn(KEY.encode(), path.read_bytes(), path)
                self.assertNotIn(TOKEN.encode(), path.read_bytes(), path)

    def test_a_line_each_time_a_household_s_state_changes(self):
        lines = re.findall(r"^\d\d:\d\d:\d\d  (ty25-\S+)  (.+)$", self.printed, re.M)
        self.assertEqual(lines, [("ty25-ny-003", "queued"), ("ty25-ny-004", "queued"),
                                 ("ty25-ny-003", "reading"), ("ty25-ny-003", "computing"), ("ty25-ny-004", "reading"),
                                 ("ty25-ny-004", f"stopped: {STOP}"), ("ty25-ny-003", "finished")])
        self.assertIn("the server did not answer (HTTP 503: busy); trying again", self.printed)

    def test_what_the_server_ran_is_said_in_one_line_and_nothing_more_of_its_versions(self):
        made = client.READS["fresh" if self.FRESH else "replay"]
        read = "panini-1"                                                      # both reads Panini-1's: no effort
        self.assertIn(f"the server ran pramaana-tcb-1040 (checksum {'0' * 64}) on TaxCalcBench c18e71ca1; the read: "
                      f"{read}, tools none: {made}\n", self.printed)
        self.assertNotIn("a name not shown to users", self.printed)

    def test_each_return_s_time_and_cost_are_where_taxcalcbench_s_quick_eval_reads_them(self):
        usage = self.saved("ty25-ny-003").with_name("evaluation_result_xhigh_1.md").read_text()
        self.assertEqual(TIME_LINE.search(usage).group(1), "41.50")
        cost = COST_LINE.search(usage)
        if self.FRESH:
            self.assertEqual(cost.groups(), ("0.131200", "estimate"))           # the server's estimate
        else:                                                                  # a replay: no model call, $0
            self.assertEqual(cost.groups(), ("0.000000", "none: no model call"))   # TaxCalcBench's own pattern
            self.assertEqual(float(cost.group(1)), 0.0)                        # reads it as 0.0: its table $0.00
        self.assertFalse(self.saved("ty25-va-001").with_name("evaluation_result_xhigh_1.md").exists())   # earlier

    def test_a_line_says_the_time_and_cost_the_server_counted(self):
        self.assertIn("time and cost (the server's count): 42 s a household on average (longest 42 s; 1 household)"
                      + ("; the reads' estimated cost $0.25 in all ($0.13 a household)" if self.FRESH else "")
                      + "; the job ran 1 min 12 s on the server\n", self.printed)

    def test_a_return_is_put_where_taxcalcbench_s_grader_reads_a_model_s_output(self):
        self.assertEqual(self.saved("ty25-ny-003").read_bytes(), RETURN)

    def test_a_stopped_household_has_no_return_and_is_listed_with_its_reason(self):
        self.assertFalse(self.saved("ty25-ny-004").exists())                    # the earlier job's return is gone
        self.assertIn(f"ty25-ny-004: no return (stopped: {STOP})", self.printed)
        self.assertIn("count each one above as wrong", self.printed)

    def test_every_earlier_return_of_ours_is_removed_and_nothing_else(self):
        self.assertFalse(self.saved("ty25-va-001").exists())
        self.assertFalse(self.saved("ty25-va-001").with_name("model_completed_return_xhigh_2.md").exists())
        self.assertEqual(self.other().read_bytes(), b"another model's return")

    def test_taxcalcbench_s_grader_grades_this_job_s_returns_only(self):
        self.assertIn("CORRECTED KEY (40 cells)\n", self.printed)               # the corrected key
        self.assertIn("no key in the grader\n", self.printed)
        self.assertIn("no virtual environment in the grader\n", self.printed)

    def test_a_replay_s_summary_says_what_it_checked_and_how_to_run_the_whole_system(self):
        said = (f"\nThis was a replay: it {client.REPLAY_IS}; {client.REPLAY_CHECKS}. The whole system, reading "
                f"included: {client.FULL} (Panini-1 reads the PDFs anew; free; about 9 minutes for all 50).\n")
        if self.FRESH:
            self.assertNotIn("This was a replay", self.printed)
        else:
            self.assertIn(said, self.printed)
            self.assertGreater(self.printed.index(said), self.printed.index(client.TCB_SCORE))   # after the scores

    def test_both_scores_the_main_one_first_each_labelled(self):
        main, own = self.printed.index(f"=== {client.MAIN_SCORE} ===\n"), self.printed.index(
            f"=== {client.TCB_SCORE} ===\n")
        self.assertLess(main, self.printed.index("CORRECTED KEY (40 cells)"))
        self.assertLess(self.printed.index("CORRECTED KEY (40 cells)"), own)
        self.assertLess(own, self.printed.index("PUBLISHED-KEY SUMMARY TABLE\npramaana/pramaana-tcb-1040 graded "
                                                "1/3: ty25-ny-003\n"))      # TaxCalcBench's own quick eval, as is
        self.assertIn("pramaana/pramaana-tcb-1040 graded 1/3: ty25-ny-003\n", self.printed)
        self.assertNotIn("anthropic/claude-opus-5-5 graded", self.printed)     # no other model graded
        self.assertNotIn("No saved outputs found", self.printed)


class TestFreshRun(TestRun):
    """TestRun's job with --fresh: a fresh read with the user's key."""
    FRESH = True


class TestRefusals(Case):
    def setUp(self):
        self.tcb, self.commit = fake_taxcalcbench(Path(tempfile.mkdtemp(dir=self.folder)).resolve())
        StandIn.refusal, StandIn.script, StandIn.models, StandIn.starting = None, [], 200, 0
        StandIn.versions, StandIn.returns, StandIn.returns_status = VERSIONS, {"ty25-ny-003": RETURN}, None

    def refused(self, *args: str, commit: str = "", server: str = "") -> str:
        """`run ARGS`, which must stop with a message (without the key)."""
        outcome, printed = self.run_client(self.tcb, commit or self.commit, "run", *args, server=server)
        self.assertIsInstance(outcome, str, printed)
        self.assertNotIn(KEY, outcome + printed)
        return outcome

    def test_an_http_error_or_no_answer_is_said_plainly_with_no_traceback(self):
        StandIn.refusal = (502, b'{"error": "the worker broke off before answering"}')
        self.assertEqual(self.refused("--household", "ty25-ny-003"),
                         "the server did not take the job: HTTP 502: the worker broke off before answering; no job id "
                         "came back, so nothing is running")
        closed = socket.socket()
        closed.bind(("127.0.0.1", 0))
        port = closed.getsockname()[1]
        closed.close()                                                         # nothing listens there
        said = self.refused("--household", "ty25-ny-003", server=f"http://127.0.0.1:{port}")
        self.assertTrue(said.startswith("the server did not answer the job request (no answer (ConnectionError))"),
                        said)
        StandIn.refusal, StandIn.returns_status = None, 502
        StandIn.script = [job_status("done", ty25_ny_003="finished")]
        said = self.refused("--household", "ty25-ny-003")
        self.assertTrue(said.startswith("the server did not give job j1's returns (HTTP 502: the worker broke off "
                                        "before answering); the job is kept there 7 days: pick it up again with: "
                                        "pramaana-tcb-1040 fetch --job j1"), said)

    def test_every_request_says_it_is_this_client(self):
        StandIn.script = [job_status("done", ty25_ny_003="finished")]
        self.run_client(self.tcb, self.commit, "run", "--household", "ty25-ny-003")
        self.assertEqual({r[2].get("User-Agent") for r in StandIn.seen}, {f"pramaana-tcb-1040/{client.VERSION}"})
        project = (Path(client.__file__).resolve().parent / "pyproject.toml").read_text()
        self.assertIn(f'\nversion = "{client.VERSION}"\n', project)

    def test_a_household_whose_answer_key_differs_is_not_graded_and_the_hint_restores_it(self):
        key = self.tcb / client.TEST_DATA / "ty25-ny-003/output.xml"
        key.write_bytes(b"<Return>edited</Return>")
        (self.tcb / client.TEST_DATA / "ty25-ny-004/input/remaining_data.json").write_bytes(b"{}")   # as it is
        StandIn.returns = {"ty25-ny-003": RETURN, "ty25-ny-004": RETURN}
        StandIn.script = [job_status("done", ty25_ny_003="finished", ty25_ny_004="finished")]
        outcome, printed = self.run_client(self.tcb, self.commit, "run", "--state", "ny")
        self.assertEqual(outcome, 0, printed)
        hint = re.search(r"^not graded: ty25-ny-003: the answer key differs from TaxCalcBench's \w+ \(its grade would "
                         r"not be TaxCalcBench's\)\. Restore it with: (.+)$", printed, re.M)
        self.assertIsNotNone(hint, printed)
        self.assertIn("pramaana/pramaana-tcb-1040 graded 1/3: ty25-ny-004\n", printed)      # the other, graded
        self.assertTrue((self.tcb / client.RESULTS / "ty25-ny-003/pramaana" / client.EDITED /
                         "model_completed_return_xhigh_1.md").exists())                   # saved apart
        subprocess.run(hint.group(1), shell=True, check=True)                  # the hint, as a user would run it
        self.assertEqual(key.read_bytes(), b"<Return/>")
        self.assertEqual(client.graded_as_published(self.tcb), (self.commit, [], {}))

    def test_a_checkout_at_another_commit_is_named_and_nothing_is_sent(self):
        self.assertIn("is at commit", self.refused("--all", commit="0" * 40))
        self.assertEqual(posted(), [])

    def test_a_changed_code_file_is_named_and_nothing_is_sent(self):
        (self.tcb / "tax_calc_bench/config.py").write_text(FAKE_CONFIG + "# changed\n")
        self.assertIn("with changes to its code", self.refused("--all"))
        self.assertEqual(posted(), [])

    def test_an_unknown_household_is_named(self):
        said = self.refused("--household", "ty25-ny-003", "--household", "ty25-ny-901")
        self.assertIn("has no household folder ty25-ny-901", said)
        self.assertEqual(posted(), [])

    def test_an_edited_and_a_new_household_are_sent_as_they_are_and_their_returns_saved_apart(self):
        (self.tcb / client.TEST_DATA / "ty25-ny-003/input/remaining_data.json").write_bytes(b'{"edited": 1}')
        (self.tcb / client.TEST_DATA / "ty25-ny-901/input").mkdir(parents=True)
        (self.tcb / client.TEST_DATA / "ty25-ny-901/input/w2_1.pdf").write_bytes(b"%PDF-1.4 new")
        StandIn.returns = {"ty25-ny-003": RETURN, "ty25-ny-004": RETURN, "ty25-ny-901": RETURN}
        StandIn.script = [job_status("done", ty25_ny_003="finished", ty25_ny_004="finished", ty25_ny_901="finished")]
        edited = {"state": "finished", "inputs": "not TaxCalcBench's own (edited or new)"}
        StandIn.outcomes = {"ty25-ny-003": edited, "ty25-ny-901": edited,
                            "ty25-ny-004": {"state": "finished", "inputs": "TaxCalcBench's own"}}
        StandIn.versions = FRESH
        outcome, printed = self.run_client(self.tcb, self.commit, "run", "--state", "ny", "--fresh")
        self.assertEqual(outcome, 0, printed)
        self.assertIn("(2 edited or new: ty25-ny-003 ty25-ny-901; their returns are saved apart, not graded)", printed)
        with zipfile.ZipFile(io.BytesIO(multipart(posted()[-1][2], posted()[-1][3])["inputs"])) as inputs:
            self.assertEqual(inputs.read("ty25-ny-003/input/remaining_data.json"), b'{"edited": 1}')
            self.assertEqual(inputs.read("ty25-ny-901/input/w2_1.pdf"), b"%PDF-1.4 new")
        results = self.tcb / client.RESULTS
        self.assertTrue((results / "ty25-ny-003/pramaana/pramaana-tcb-1040-edited/model_completed_return_xhigh_1.md")
                        .is_file())
        self.assertFalse((results / "ty25-ny-003/pramaana/pramaana-tcb-1040").exists())
        self.assertTrue((results / "ty25-ny-004/pramaana/pramaana-tcb-1040/model_completed_return_xhigh_1.md").is_file())
        self.assertIn("pramaana/pramaana-tcb-1040 graded 1/4: ty25-ny-004\n", printed)   # the edited: not graded

    def test_a_replay_of_an_edited_or_new_household_is_refused_and_nothing_is_sent(self):
        (self.tcb / client.TEST_DATA / "ty25-ny-003/input/remaining_data.json").write_bytes(b'{"edited": 1}')
        said = self.refused("--state", "ny")
        self.assertIn("edited or new households: ty25-ny-003. A replay runs TaxCalcBench's own households only", said)
        self.assertIn("send these with --fresh", said)
        (self.tcb / client.TEST_DATA / "ty25-ny-901/input").mkdir(parents=True)
        (self.tcb / client.TEST_DATA / "ty25-ny-901/input/w2_1.pdf").write_bytes(b"%PDF-1.4 new")
        self.assertIn("edited or new households: ty25-ny-901. A replay",
                      self.refused("--household", "ty25-ny-901", "--household", "ty25-ny-004"))
        self.assertEqual(StandIn.seen, [])

    def test_a_replay_of_a_state_leaves_out_a_household_added_to_the_checkout(self):
        (self.tcb / client.TEST_DATA / "ty25-ny-901/input").mkdir(parents=True)
        (self.tcb / client.TEST_DATA / "ty25-ny-901/input/w2_1.pdf").write_bytes(b"%PDF-1.4 new")
        (self.tcb / client.TEST_DATA / "ty25-ny-004/input/.DS_Store").write_bytes(b"a Mac's Finder")   # not an edit
        StandIn.returns = {"ty25-ny-003": RETURN, "ty25-ny-004": RETURN}
        StandIn.script = [job_status("done", ty25_ny_003="finished", ty25_ny_004="finished")]
        outcome, printed = self.run_client(self.tcb, self.commit, "run", "--state", "ny")
        self.assertEqual(outcome, 0, printed)
        with zipfile.ZipFile(io.BytesIO(multipart(posted()[-1][2], posted()[-1][3])["inputs"])) as inputs:
            self.assertEqual(sorted(inputs.namelist()), sorted(f"{case}/input/{name}" for case in ("ty25-ny-003",
                             "ty25-ny-004") for name in INPUTS[case]))       # as published; no .DS_Store

    def test_a_read_other_than_the_one_asked_for_is_not_saved(self):
        StandIn.script = [job_status("done", ty25_ny_003="finished")]
        StandIn.versions = FRESH                                               # a replay was asked for
        self.assertIn("not the read asked for: nothing was saved or graded", self.refused("--household", "ty25-ny-003"))
        self.assertFalse((self.tcb / client.RESULTS).exists())

    def test_a_queued_job_s_place_is_said_when_it_changes(self):
        queued = {**job_status("queued", ty25_ny_003="queued"), "queue": {"position": 3, "households_ahead": 51,
                                                                         "running": 1}}
        StandIn.script = [queued, queued, {**queued, "queue": {"position": 1, "households_ahead": 1, "running": 1}},
                          job_status("done", ty25_ny_003="finished")]
        outcome, printed = self.run_client(self.tcb, self.commit, "run", "--household", "ty25-ny-003")
        self.assertEqual(outcome, 0, printed)
        self.assertEqual(re.findall(r"queued: number (\d) in line \((\d+) households ahead; (\d) jobs running\)",
                                    printed), [("3", "51", "1"), ("1", "1", "1")])

    def test_the_server_s_refusal_is_shown(self):
        StandIn.refusal = (422, json.dumps({"error": "ty25-ny-003/input/w2_1.pdf differs"}).encode())
        said = self.refused("--household", "ty25-ny-003", "--fresh")
        self.assertIn("the server did not take the job: HTTP 422", said)
        self.assertIn("w2_1.pdf differs", said)

    def test_households_named_one_by_one_are_the_ones_sent(self):
        StandIn.refusal = (429, b'{"error": "you have a job queued or running"}')
        self.assertIn("HTTP 429", self.refused("--household", "ty25-va-001", "--household", "ty25-ny-003"))
        with zipfile.ZipFile(io.BytesIO(multipart(posted()[0][2], posted()[0][3])["inputs"])) as inputs:
            self.assertEqual({name.split("/")[0] for name in inputs.namelist()}, {"ty25-ny-003", "ty25-va-001"})

    def test_a_failed_job_says_why_and_nothing_is_graded(self):
        StandIn.script = [{**job_status("failed", ty25_ny_003="failed"), "reason": "the worker stopped"}]
        self.assertIn("failed on the server (the worker stopped)", self.refused("--household", "ty25-ny-003"))
        self.assertNotIn("/v1/jobs/j1/returns", [request[1] for request in StandIn.seen])

    def test_a_household_the_server_names_must_be_a_household_s_name(self):
        StandIn.script = [{"job": "j1", "state": "done", "households": {"../../outside": {"state": "finished"}}}]
        self.assertIn("a household TaxCalcBench does not have: '../../outside'", self.refused("--all"))
        self.assertEqual(list(self.tcb.parent.rglob("pramaana")), [])

    def test_a_fresh_read_needs_no_key(self):
        StandIn.versions = FRESH
        StandIn.script = [job_status("done", ty25_ny_003="finished")]
        outcome, printed = self.run_client(self.tcb, self.commit, "run", "--household", "ty25-ny-003", "--fresh",
                                           key=None)
        StandIn.versions = VERSIONS
        self.assertEqual(outcome, 0, printed)
        self.assertEqual([(r[0], r[1]) for r in StandIn.seen][0], ("POST", "/v1/jobs"))
        self.assertIn("a fresh read by Panini-1", printed)

    def test_a_replay_needs_no_key(self):
        StandIn.script = [job_status("done", ty25_ny_003="finished")]
        outcome, printed = self.run_client(self.tcb, self.commit, "run", "--household", "ty25-ny-003", key=None)
        self.assertEqual(outcome, 0, printed)
        self.assertEqual([(r[0], r[1]) for r in StandIn.seen][0], ("POST", "/v1/jobs"))

    def test_a_server_that_does_not_start_in_time_stops_the_client(self):
        StandIn.starting = 10 ** 6
        with mock.patch.object(client, "START_WAIT_SECONDS", 0):
            self.assertIn("the server did not start within 0 minutes", self.refused("--all"))
        self.assertEqual(len(posted()), 1)                                    # refused, so no job

    def test_a_job_not_answered_by_our_system_s_read_is_not_saved_or_graded_as_ours(self):
        earlier = self.tcb / client.RESULTS / "ty25-va-001/pramaana/pramaana-tcb-1040/model_completed_return_xhigh_1.md"
        earlier.parent.mkdir(parents=True)
        earlier.write_bytes(b"an earlier job's return")
        StandIn.versions = {**VERSIONS, "read": {**VERSIONS["read"], "made": NOT_OURS}}
        StandIn.script = [job_status("done", ty25_ny_003="finished")]
        outcome, printed = self.run_client(self.tcb, self.commit, "run", "--household", "ty25-ny-003")
        self.assertIn(f"NOT A SCORE: the server did not answer job j1 with our system's read (its versions.json "
                      f"says: {NOT_OURS})", outcome)                           # a message: a non-zero exit
        self.assertEqual([path.name for path in (self.tcb / client.RESULTS).rglob("*.md")], [earlier.name])
        self.assertEqual(earlier.read_bytes(), b"an earlier job's return")    # nothing saved, nothing removed
        self.assertNotIn("CORRECTED KEY", printed)                            # nothing graded

    def test_a_versions_json_that_does_not_name_our_system_s_read_is_not_a_score(self):
        StandIn.versions = {"taxcalcbench": {"commit": "c18e71ca1"}}
        StandIn.script = [job_status("done", ty25_ny_003="finished")]
        self.assertIn("NOT A SCORE", self.refused("--household", "ty25-ny-003"))

    def test_a_job_whose_every_household_has_a_return_ends_well(self):
        StandIn.script = [job_status("done", ty25_ny_003="finished")]
        outcome, printed = self.run_client(self.tcb, self.commit, "run", "--household", "ty25-ny-003")
        self.assertEqual(outcome, 0, printed)
        self.assertIn("pramaana/pramaana-tcb-1040 graded 1/3: ty25-ny-003\n", printed)

    def test_a_job_with_no_return_at_all_ends_in_failure(self):
        StandIn.returns = {}
        StandIn.script = [job_status("done", ty25_ny_003=f"stopped: {STOP}")]
        outcome, printed = self.run_client(self.tcb, self.commit, "run", "--household", "ty25-ny-003")
        self.assertEqual(outcome, "no household of job j1 has a return: nothing was graded")   # a non-zero exit
        self.assertIn(f"ty25-ny-003: no return (stopped: {STOP})", printed)
        self.assertNotIn("CORRECTED KEY", printed)

    def test_plain_http_to_another_machine_is_refused(self):
        self.assertIn("must be https", self.refused("--all", server="http://runner.example.com"))
        self.assertEqual(StandIn.seen, [])

    def test_the_server_is_ours_unless_pramaana_tcb_server_or_server_names_another(self):
        self.assertEqual(client.SERVER, "https://tcb.pramaanalabs.ai")
        asked = []

        def stop(method, url, **kwargs):                                      # in place of the network
            asked.append(url)
            raise SystemExit("stopped here")

        for env, flag, url in (({}, [], client.SERVER), ({"PRAMAANA_TCB_SERVER": self.url}, [], self.url),
                               ({"PRAMAANA_TCB_SERVER": self.url}, ["--server", "https://another.example"],
                                "https://another.example")):
            others = {name: value for name, value in os.environ.items() if name != "PRAMAANA_TCB_SERVER"}
            with mock.patch.dict(os.environ, {**others, **env}, clear=True), \
                    mock.patch.object(client, "call", side_effect=stop), \
                    mock.patch.object(client, "TCB_COMMIT", self.commit), \
                    mock.patch.object(client, "GRADE_RUNNER", [sys.executable, "-c", FAKE_CORRECTED]), \
                    mock.patch.object(client, "JOBS_FILE", self.folder / "home" / ".pramaana-tcb-1040" / "jobs.json"), \
                    contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
                client.main(["run", "--household", "ty25-ny-003", "--tcb", str(self.tcb), *flag])
            self.assertEqual(asked.pop(), f"{url}/v1/jobs")

    def test_a_client_that_names_no_server_says_so(self):
        self.assertEqual(self.refused("--all", server="<the server's URL>"),          # as SERVER is until launch
                         "this client names no server yet: pass --server or set PRAMAANA_TCB_SERVER")
        self.assertEqual(StandIn.seen, [])
        self.assertEqual(posted(), [])


class TestStop(Case):
    """Ctrl-C (KeyboardInterrupt) at each stage: the client says what became of the job and how to pick it up, and
    exits with 130 (as a shell does after Ctrl-C)."""

    def setUp(self):
        self.tcb, self.commit = fake_taxcalcbench(Path(tempfile.mkdtemp(dir=self.folder)).resolve())
        StandIn.refusal, StandIn.models, StandIn.starting, StandIn.versions = None, 200, 0, VERSIONS
        StandIn.returns, StandIn.script = {"ty25-ny-003": RETURN}, [job_status("running", ty25_ny_003="computing")]

    def stopped(self, *args: str, grader=None) -> str:
        outcome, printed = self.run_client(self.tcb, self.commit, "run", "--household", "ty25-ny-003", *args,
                                           grader=grader)
        self.assertEqual(outcome, 130, printed)
        self.assertNotIn(KEY, printed)
        self.assertNotIn(TOKEN, printed)
        return printed.splitlines()[-1]

    def test_while_the_job_runs_the_job_goes_on_and_the_pick_up_command_is_said(self):
        with mock.patch.object(client.time, "sleep", side_effect=KeyboardInterrupt):     # Ctrl-C between two looks
            said = self.stopped()
        self.assertEqual(said, f"stopped; the job goes on on the server; pick it up with: pramaana-tcb-1040 fetch "
                               f"--job j1 --tcb {self.tcb} --server {self.url}")
        kept = json.loads((self.folder / "home" / ".pramaana-tcb-1040" / "jobs.json").read_text())
        self.assertEqual(kept[f"{self.url} j1"], TOKEN)                       # so `fetch` can follow the job
        self.assertFalse((self.tcb / client.RESULTS).exists())                # nothing saved

    def test_before_the_job_is_sent_no_job_was_sent(self):
        with mock.patch.object(client, "checkout", side_effect=KeyboardInterrupt):
            self.assertEqual(self.stopped(), "stopped; no job was sent")
        with mock.patch.object(client, "checkout", side_effect=KeyboardInterrupt):
            self.assertEqual(self.stopped("--fresh"), "stopped; no job was sent")
        self.assertEqual(posted(), [])

    def test_while_the_job_is_being_sent_the_client_says_it_cannot_follow_it(self):
        with mock.patch.object(client, "call", side_effect=KeyboardInterrupt):
            self.assertIn("stopped before the server answered: no job id came back", self.stopped())

    def test_after_the_job_ended_the_pick_up_command_is_said(self):
        StandIn.script = [job_status("done", ty25_ny_003="finished")]
        ctrl_c = [sys.executable, "-c", "import os, signal; os.kill(os.getppid(), signal.SIGINT)"]   # in the grader
        self.assertEqual(self.stopped(grader=ctrl_c),
                         f"stopped; the job has ended on the server (kept there 7 days); pick it up again with: "
                         f"pramaana-tcb-1040 fetch --job j1 --tcb {self.tcb} --server {self.url}")


class TestFetch(Case):
    """`fetch --job j1`, with no key in the environment: the job (started earlier) is polled to its end, then its
    returns are saved and graded as `run` does."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tcb, commit = fake_taxcalcbench(cls.folder)
        StandIn.refusal, StandIn.returns, StandIn.starting = None, {"ty25-ny-003": RETURN}, 2
        StandIn.script = [job_status("running", ty25_ny_003="computing", ty25_ny_004="queued"),
                          job_status("done", ty25_ny_003="finished", ty25_ny_004=f"stopped: {STOP}")]
        with mock.patch.object(client, "JOBS_FILE", cls.folder / "home" / ".pramaana-tcb-1040" / "jobs.json"):
            client.save_token(cls.url, "j1", TOKEN)                           # as `run` kept it
        cls.outcome, cls.printed = cls.run_client(cls.tcb, commit, "fetch", "--job", "j1", key=None)
        cls.requests = list(StandIn.seen)

    def test_it_polls_the_job_and_fetches_its_returns_without_starting_one(self):
        self.assertEqual(self.outcome, 1, self.printed)                        # ty25-ny-004 stopped
        self.assertEqual([(r[0], r[1]) for r in self.requests],                # the first two: 503 "starting"
                         [("GET", "/v1/jobs/j1")] * 4 + [("GET", "/v1/jobs/j1/returns")])
        self.assertEqual(self.printed.count("the server is starting; waiting"), 1)

    def test_it_needs_the_job_s_token(self):
        outcome, printed = self.run_client(self.tcb, client.git(self.tcb, "rev-parse", "HEAD").decode().strip(),
                                           "fetch", "--job", "j2", key=None)
        self.assertIn("no token kept for job j2", outcome)
        self.assertEqual(StandIn.seen, [])
        outcome, printed = self.run_client(self.tcb, client.git(self.tcb, "rev-parse", "HEAD").decode().strip(),
                                           "fetch", "--job", "j1", "--token", "another-token-x", key=None)
        self.assertIn("HTTP 404", outcome)                                    # another token sees nothing

    def test_it_saves_and_grades_the_returns_as_run_does(self):
        saved = self.tcb / client.RESULTS / "ty25-ny-003/pramaana/pramaana-tcb-1040/model_completed_return_xhigh_1.md"
        self.assertEqual(saved.read_bytes(), RETURN)
        self.assertIn("pramaana/pramaana-tcb-1040 graded 1/3: ty25-ny-003\n", self.printed)
        self.assertIn(f"ty25-ny-004: no return (stopped: {STOP})", self.printed)


@unittest.skipUnless(os.environ.get("PRAMAANA_TCB_TEST_CHECKOUT"), "set PRAMAANA_TCB_TEST_CHECKOUT to run")
class TestTaxCalcBenchGrader(Case):
    """TaxCalcBench's real grader on the corrected key (the client's GRADE_SCRIPT, through `uv run`), on made-up returns
    of two federal households (the other eight stopped): `run --state us`."""

    def test_taxcalcbench_s_grader_reads_the_returns_where_they_are_put(self):
        tcb = Path(os.environ["PRAMAANA_TCB_TEST_CHECKOUT"]).resolve()
        cases = [f"ty25-us-{n:03}" for n in range(1, 11)]
        ours = [tcb / client.RESULTS / case / "pramaana" for case in cases]
        if any(folder.exists() for folder in ours):
            self.skipTest(f"{tcb} holds returns of ours already: use a checkout without them")
        StandIn.refusal, StandIn.returns = None, {case: RETURN for case in cases[:2]}
        StandIn.script = [{"job": "j1", "state": "done", "households": {
            case: {"state": "finished"} if case in cases[:2] else {"state": "stopped", "reason": STOP}
            for case in cases}}]
        try:
            outcome, printed = self.run_client(tcb, client.TCB_COMMIT, "run", "--state", "us",
                                               grader=client.GRADE_RUNNER)
        finally:
            for folder in ours:
                shutil.rmtree(folder, ignore_errors=True)
        self.assertEqual(outcome, 1, printed)                                  # 8 households stopped
        rows = [line for line in printed.splitlines() if line.startswith("pramaana-tcb-1040 ")]
        self.assertTrue(any(" 2×1/50 " in row for row in rows), printed)     # its summary: 2 returns, 1 run each, of 50
        self.assertTrue(any(" US " in row and " 2×1/10 " in row for row in rows), printed)  # and its US row
        self.assertIn(f"ty25-us-010: no return (stopped: {STOP})", printed)


if __name__ == "__main__":
    unittest.main()
