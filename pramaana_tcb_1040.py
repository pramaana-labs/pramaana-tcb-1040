"""Run Pramaana's tax system on TaxCalcBench's 2025 households, and grade the returns with TaxCalcBench's own grader.

    pramaana-tcb-1040 run --household ty25-ny-003 | --state ny | --all  [--fresh] [--tcb PATH] [--server URL]
    pramaana-tcb-1040 fetch --job ID  [--token T] [--tcb PATH] [--server URL]   # a job already started
    pramaana-tcb-1040 grade [--returns DIR | --model PROVIDER/MODEL] [--tcb PATH]   # the two scores
With --fresh a job is the whole system: Panini-1, Pramaana's own model on our GPUs, reads the documents anew (no key
needed, free; its answers, and so the returns, can differ). Without it (the default) a job is a replay: it recomputes
the returns from our recorded Panini-1 read, with no reading (it checks the computation, not the reading). No key and no access token: the server's answer gives the job its own token, kept
in ~/.pramaana-tcb-1040/jobs.json (yours only) for `fetch`. A household folder you edited (or added) in your
TaxCalcBench checkout is sent as it is (fresh reads only); its return is saved apart and not graded (TaxCalcBench's
answers are for its own files). run, fetch and grade print two scores: the main one, TaxCalcBench's grader on its
answer keys with our 40 corrected cells, then TaxCalcBench's own, its grader on its published keys.
"""
import argparse
import csv
import io
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import requests

TCB_REPO = "https://github.com/column-tax/tax-calc-bench.git"
TCB_COMMIT = "c18e71ca1cf492bca5df26e411c5a4bf8cd7179f"     # the only TaxCalcBench the server runs (API v1)
SERVER = "https://tcb.pramaanalabs.ai"   # our server; --server or PRAMAANA_TCB_SERVER
                                                                     # overrides it
TEST_DATA, RESULTS = "tax_calc_bench/ty25/test_data", "tax_calc_bench/ty25/results"
PROVIDER, MODEL, LEVEL = "pramaana", "pramaana-tcb-1040", "xhigh"   # our system's name in TaxCalcBench's tables
USAGE = "evaluation_result_{}_1.md"     # beside model_completed_return_{}_1.md: where TaxCalcBench's quick eval reads a
                                        # return's time and cost (its quick_runner.py, _load_generation_usage)
POLL_SECONDS = 30
START_WAIT_SECONDS = 15 * 60                                # how long to wait for a stopped server to start
# How long a job takes: the one text of it (the README says the same words; filled in from the final run).
TIMING = "a job takes about 15 seconds to 3 minutes for one household, and about 2 minutes replayed or 9 minutes read fresh for all 50"
SECRETS = []                                                # the job's token: hide() blanks it
VERSION = "0.3.0"                                           # this client's version (pyproject.toml says the same)
USER_AGENT = f"pramaana-tcb-1040/{VERSION}"                 # every request to the server says so

# ---- The server's API (v1): everything this client assumes of it is here and in call(). -------------------------
# POST /v1/jobs, multipart: `inputs` (a zip of <household>/input/<file>), `tcb_commit`, `read` (READS' keys). No key,
#   no token. Its answer: {"job": ID, "job_token": T}.
# GET /v1/jobs/ID and GET /v1/jobs/ID/returns, with "Authorization: Bearer T".
#   The job: {"state": queued|running|done|failed, "started", "ended" (ISO times), "reason" (when failed), "queue"
#   (while queued: position, households_ahead, running), "households": {case: {"state", "reason"}}}.
#   returns.zip: <case>/return.md of each finished household; outcomes.json: {case: {"state", "reason", "inputs"
#   (OWN or not), COST, SECONDS}}; versions.json: {"system": {"version", "checksum"}, "taxcalcbench": {"commit"},
#   "read": {"model", "effort" (when the read has one), "tools", "made"}}.
READ_FIELD = "read"
READS = {"replay": "our recorded read by Panini-1, replayed (no model call)",   # read.made in versions.json, by READ_FIELD
         "fresh": "a fresh read by Panini-1"}
JOB_TOKEN = "job_token"
# What a replay is, said plainly: where a replay job starts and in its summary.
REPLAY_IS = "recomputes the returns from our recorded Panini-1 read, with no reading"
REPLAY_CHECKS = "it checks the computation, not the reading"
FULL = "pramaana-tcb-1040 run --all --fresh"                # the whole system, reading included
COST, SECONDS = "read_cost_usd", "seconds"      # outcomes.json: the read's cost (none for a replay); the household's
                                                # time on the server
# ---- end of the server's API --------------------------------------------------------------------------------------
# The 40 corrected answer-key cells (corrections/README.md): beside this file in the repository; installed, in the
# environment's share/ folder (pyproject.toml's data-files).
CORRECTIONS_NAME = "key-corrections.csv"
CORRECTIONS = [Path(__file__).resolve().parent / "corrections" / CORRECTIONS_NAME,
               Path(sys.prefix) / "share" / "pramaana-tcb-1040" / CORRECTIONS_NAME]
CORRECTION_COLUMNS = ("household", "form", "line", "xpath", "published", "corrected", "category", "in_tcb_readme",
                      "how_derived", "reason", "official_text", "source")
# `grade` (and the end of `run` and `fetch`): TaxCalcBench's own grader, in its checkout, on the corrected key. Its own
# eval_via_xml reads each answer key and calls its own TaxReturnEvaluator.evaluate; the one change is that evaluator's
# parse_xml_value,
# which, for the 40 corrected cells only, gives the corrected value instead of the key's (after checking the key still
# holds the published value the correction was written for). Its own QuickRunner and tables then score the returns, so
# strict, lenient and by line are TaxCalcBench's. No file of TaxCalcBench changes. The job comes on stdin (JSON).
GRADE_SCRIPT = r'''
import json, sys
from collections import defaultdict
from tax_calc_bench import config, helpers, quick_runner
from tax_calc_bench.tax_return_evaluator import TaxReturnEvaluator
from tax_calc_bench.ty25_scoring import get_ty25_scoring_fields

job = json.load(sys.stdin)
cells = defaultdict(dict)                       # household -> the grader's XPath -> the correction
for row in job["corrections"]:
    scored = {f.xpath: f.label for f in get_ty25_scoring_fields(config.jurisdiction_from_test_name(row["household"]))}
    if scored.get(row["xpath"]) != row["line"]:
        sys.exit(f"the correction for {row['household']} {row['line']!r} names no line TaxCalcBench grades there")
    cells[row["household"]][row["xpath"]] = row
now, stale, failed = [None], {}, []


class CorrectedKey(TaxReturnEvaluator):
    """TaxCalcBench's evaluator; a corrected cell's expected value is the correction's, if the key still holds the
    published value the correction was written for (otherwise the key's value stays and the run is refused)."""

    def parse_xml_value(self, tree, xpath):
        value = super().parse_xml_value(tree, xpath)
        row = cells.get(now[0], {}).get(xpath)
        if row is None:
            return value
        if value != float(row["published"]):
            stale[(now[0], row["line"])] = value
            return value
        return float(row["corrected"])


helpers.TaxReturnEvaluator = CorrectedKey          # TaxCalcBench's own eval_via_xml now builds this evaluator
eval_via_xml = helpers.eval_via_xml


def eval_via_corrected_key(text, test_name, tax_year=config.TY25):
    now[0] = test_name
    result = eval_via_xml(text, test_name, tax_year)
    if result is None:
        failed.append(test_name)
        return None
    result.lines = {}                               # each graded line: right or wrong (no value is kept)
    for line in result.report.splitlines():
        for mark, right in ((": ✓ correct, expected:", True), (": ✗ incorrect, expected:", False)):
            if mark in line:
                result.lines[line.split(mark)[0]] = right
    return result


quick_runner.eval_via_xml = eval_via_corrected_key
runner = quick_runner.QuickRunner(tax_year=config.TY25)
print("TaxCalcBench's own grader, against its answer keys with the corrected cells of corrections/key-corrections.csv "
      f"({len(job['corrections'])} cells in {len(cells)} households):" if job["corrections"] else
      "TaxCalcBench's own grader, against its published answer keys:", flush=True)
if job["mode"] == "saved":                       # saved returns, as TaxCalcBench's quick eval finds them
    config.TY25_PROVIDER_TO_MODELS.clear()
    config.TY25_PROVIDER_TO_MODELS[job["provider"]] = [job["model"]]
    runner.run()
else:                                           # a folder of returns: one each, graded the same way
    runner.set_total_test_cases(helpers.discover_test_cases(config.TY25))
    for case, text in sorted(job["returns"].items()):
        result = eval_via_corrected_key(text, case, config.TY25)
        if result is not None:
            result.model_name, result.test_name, result.thinking_level = job["name"], case, "-"
            runner.model_name_to_results[job["name"]].append(result)
    runner.print_summary_table()

results = [r for rs in runner.model_name_to_results.values() for r in rs]
if stale:
    for (case, line), value in sorted(stale.items()):
        print(f"NOT APPLIED: {case} {line}: TaxCalcBench's key no longer holds the published value this correction "
              f"was written for (it holds {value:g})")
    sys.exit("the corrections were written for TaxCalcBench c18e71ca1's keys: these returns were not graded on them")
if failed:
    sys.exit(f"TaxCalcBench's grader could not grade {', '.join(sorted(set(failed)))}")
if not results:
    sys.exit("no return to grade")
groups = defaultdict(list)
for r in results:
    groups[(r.model_name, r.thinking_level or "unknown", r.tool_use or "-")].append(r)
print("\nCounted (TaxCalcBench's definitions; a return is one saved output):")
for (model, thinking, tools), rs in groups.items():
    lines = sum(len(r.lines) for r in rs)
    right = sum(round(r.correct_by_line_score * len(r.lines)) for r in rs)
    lenient = sum(round(r.lenient_correct_by_line_score * len(r.lines)) for r in rs)
    print(f"  {model} ({thinking}, tools {tools}): {len(rs)} returns of {len({r.test_name for r in rs})} households "
          f"(TaxCalcBench has {runner.total_test_cases}); fully right: {sum(r.strictly_correct_return for r in rs)} "
          f"strict, {sum(r.lenient_correct_return for r in rs)} lenient; lines right: {right} of {lines} "
          f"({lenient} within $5)")
if job["corrections"]:
    print("The corrected cells (corrections/key-corrections.csv), against the corrected value:")
for row in job["corrections"]:
    rs = [r for r in results if r.test_name == row["household"]]
    if rs:                                      # a run TaxCalcBench zeroes (it searched for the key) counts as wrong
        right = sum(bool(r.lines.get(row["line"])) and r.correct_by_line_score > 0 for r in rs)
        said = ("right" if right else "wrong") if len(rs) == 1 else f"right in {right} of {len(rs)} returns"
        print(f"  {row['household']} {row['line'].split(':')[0]}: {said}")
'''
GRADE_RUNNER = ["uv", "run", "python", "-c", GRADE_SCRIPT]
# TaxCalcBench's own score on its published answer keys: its grader as its
# README runs it (`tax-calc-bench --quick-eval`), unchanged, with its list of models holding only the one graded (in
# memory; no file of TaxCalcBench changes), given as PROVIDER MODEL after the code.
PUBLISHED_CODE = ("import sys; from tax_calc_bench import config, main; provider, model = sys.argv[1:3]; "
                  "config.TY25_PROVIDER_TO_MODELS.clear(); config.TY25_PROVIDER_TO_MODELS[provider] = [model]; "
                  "sys.argv = ['tax-calc-bench', '--quick-eval']; main.main()")
PUBLISHED_RUNNER = ["uv", "run", "python", "-c", PUBLISHED_CODE]
MAIN_SCORE = ("MAIN SCORE: TaxCalcBench's own grader on its answer keys with the 40 corrected cells "
              "(corrections/key-corrections.csv)")
TCB_SCORE = "TaxCalcBench's own score: its grader on its published answer keys, as TaxCalcBench runs it"
JOBS_FILE = Path.home() / ".pramaana-tcb-1040" / "jobs.json"   # "<server> <job>" -> the job's token (mode 600)
CASE = re.compile(r"ty25-(us|ny|va|ca|il)-\d{3}")            # a household's name, as TaxCalcBench names them
EDITED = MODEL + "-edited"                                  # where an edited or new household's return goes: not
                                                            # graded (TaxCalcBench's answer is for its own files)
OWN = "TaxCalcBench's own"                                  # the server's word for a household not edited


def hide(text):
    for secret in SECRETS:
        text = text.replace(secret, "[hidden]")
    return text


def git(folder, *args):
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True)
    if done.returncode:
        sys.exit(f"git {' '.join(args)} in {folder}: {done.stderr.decode().strip()}")
    return done.stdout


def starting(reply):
    """Whether the server's front says its worker is starting: 503 with {"state": "starting"}."""
    try:
        return reply.status_code == 503 and reply.json().get("state") == "starting"
    except (ValueError, AttributeError):
        return False


class NoAnswer(Exception):
    """The server gave no answer the client can use: no connection, a timeout, or an HTTP error (its status and the
    server's words, in the message). Each caller says it plainly: never a traceback."""


def said_by(reply):
    """The server's own words in an error answer: its JSON "error", else the start of its text."""
    try:
        words = reply.json().get("error")
    except (ValueError, AttributeError):
        words = None
    return hide(str(words if words else reply.text.strip()[:300] or reply.reason or ""))


def call(method, url, **kwargs):
    """One request to the server, as pramaana-tcb-1040/VERSION (its User-Agent). While its worker starts (503,
    "starting"), the request is sent again at the server's Retry-After, for up to 15 minutes: a refused request did
    nothing (no job), so sending it again is safe. Any other HTTP error, or no answer at all, raises NoAnswer, which
    the caller says plainly; no redirect is followed (the job's token goes only to the URL given)."""
    headers = {"User-Agent": USER_AGENT, **(kwargs.pop("headers", None) or {})}

    def send():
        try:
            return requests.request(method, url, timeout=600, allow_redirects=False, headers=headers, **kwargs)
        except requests.RequestException as error:
            raise NoAnswer(f"no answer ({type(error).__name__})") from None

    deadline = time.monotonic() + START_WAIT_SECONDS
    reply = send()
    if starting(reply):
        print("the server is starting; waiting", flush=True)
    while starting(reply):
        if time.monotonic() >= deadline:
            sys.exit(f"the server did not start within {START_WAIT_SECONDS // 60} minutes: try again later")
        retry_after = reply.headers.get("Retry-After", "")
        time.sleep(min(int(retry_after) if retry_after.isdigit() else 10, max(0, deadline - time.monotonic())))
        reply = send()
    if reply.status_code >= 300:
        raise NoAnswer(f"HTTP {reply.status_code}" + (f": {said_by(reply)}" if said_by(reply) else ""))
    return reply


def save_token(server, job, token):
    """The job's token, kept for `fetch` in JOBS_FILE (its folder 700, the file 600: yours only)."""
    JOBS_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    kept = json.loads(JOBS_FILE.read_text()) if JOBS_FILE.exists() else {}
    kept[f"{server} {job}"] = token
    tmp = JOBS_FILE.with_suffix(".tmp")
    tmp.touch(mode=0o600)
    os.chmod(tmp, 0o600)
    tmp.write_text(json.dumps(kept, indent=1))
    os.replace(tmp, JOBS_FILE)


def load_token(server, job):
    kept = json.loads(JOBS_FILE.read_text()) if JOBS_FILE.exists() else {}
    return kept.get(f"{server} {job}")


def say(text):
    print(f"{time.strftime('%H:%M:%S')}  {hide(text)}", flush=True)


def part(record, name):
    """RECORD[NAME] when it is a dict (a JSON object), else an empty dict: what the server sent, taken with care."""
    value = record.get(name) if isinstance(record, dict) else None
    return value if isinstance(value, dict) else {}


def number(value):
    """VALUE when it is a finite number (not a bool), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def what_ran(versions):
    """One line of what the server ran, from its versions.json, saying only what a user is told: the system's version
    and checksum, TaxCalcBench's commit, and the read (anything else the server sends is not printed)."""
    system, read = part(versions, "system"), part(versions, "read")
    return (f"the server ran {system.get('version')} (checksum {system.get('checksum')}) on TaxCalcBench "
            f"{str(part(versions, 'taxcalcbench').get('commit'))[:9]}; the read: {read.get('model')}"
            + (f", effort {read.get('effort')}" if read.get("effort") else "") + f", tools {read.get('tools')}: "
            f"{read.get('made')}")


NO_CALL = "none: no model call"                            # a replay's cost source, for TaxCalcBench's tables


def usage_report(job, case, outcome, replay=False):
    """The household's time and cost on the server, as TaxCalcBench writes them in its evaluation report
    (data_classes.py, GenerationUsage.summary_lines), for its quick eval to read beside the return: a fresh read's
    cost is the server's estimate ("(estimate)"); a REPLAY's is $0, no model call ("(none: no model call)"; krs, Dec 10:
    TaxCalcBench's Cost/Return then shows $0.00, not "-"). None when there is neither time nor cost."""
    seconds, cost = number(outcome.get(SECONDS)), (0.0 if replay else number(outcome.get(COST)))
    if seconds is None and cost is None:
        return None
    lines = [f"{case}, job {job}: the time and cost of this return on Pramaana's server, written by pramaana-tcb-1040 "
             f"where TaxCalcBench's quick eval reads them (it is not a grade).", "", "API Usage and Cost:"]
    if seconds is not None:
        lines.append(f"  Generation time: {seconds:.2f} seconds")
    lines.append(f"  Cost: ${cost:.6f} USD ({NO_CALL if replay else 'estimate'})" if cost is not None else
                 "  Cost: unavailable")
    return "\n".join(lines) + "\n"


def minutes(seconds):
    return f"{int(seconds // 60)} min {round(seconds % 60)} s" if seconds >= 60 else f"{seconds:.0f} s"


def cost_and_time(status, outcomes, cases):
    """One line: the households' time and the reads' cost as the server counted them, and the job's own time."""
    times = [t for t in (number(part(outcomes, c).get(SECONDS)) for c in cases) if t is not None]
    costs = [c for c in (number(part(outcomes, c).get(COST)) for c in cases) if c is not None]
    said = []
    if times:
        said.append(f"{minutes(sum(times) / len(times))} a household on average (longest {minutes(max(times))}; "
                    f"{len(times)} household{'' if len(times) == 1 else 's'})")
    if costs:
        said.append(f"the reads' estimated cost ${sum(costs):.2f} in all (${sum(costs) / len(costs):.2f} a "
                    f"household)")
    try:
        ran = (datetime.fromisoformat(status["ended"]) - datetime.fromisoformat(status["started"])).total_seconds()
        said.append(f"the job ran {minutes(ran)} on the server")
    except (KeyError, TypeError, ValueError):
        pass
    return "time and cost (the server's count): " + ("; ".join(said) if said else "not given by the server")


def state(household):
    return household["state"] + (f": {household['reason']}" if household.get("reason") else "")


def checkout(given, edits=False):
    """TaxCalcBench at the pinned commit, its code unchanged (graded_as_published says how): (its folder, its
    households). Without GIVEN, ./tax-calc-bench, cloned there if missing. With EDITS (run, fetch), households may be
    added: its households are then the folders <household>/input/ in the checkout; else (grade) those of the pinned
    commit. A household's input/ files may always be edited (the grader never reads them); its answer key may not:
    `grade` refuses a checkout with one changed, `run` and `fetch` do not grade that household (graded_as_published)."""
    tcb = Path(given or "tax-calc-bench").resolve()
    if not given and not tcb.exists():
        git(tcb.parent, "clone", "--quiet", TCB_REPO, tcb.name)
        git(tcb, "-c", "advice.detachedHead=false", "checkout", "--quiet", TCB_COMMIT)
    head, code, keys = graded_as_published(tcb)
    if head != TCB_COMMIT or code:
        sys.exit(f"{tcb} is at commit {head[:9]}{', with changes to its code' if code else ''}: the server runs "
                 f"TaxCalcBench at {TCB_COMMIT[:9]} only, and its grader must grade there: "
                 + (restore(tcb, code) if head == TCB_COMMIT else f"git -C {tcb} checkout {TCB_COMMIT[:9]}"))
    if keys and not edits:
        sys.exit(f"{len(keys)} households' answer keys differ from TaxCalcBench's {TCB_COMMIT[:9]}: "
                 f"{', '.join(sorted(keys))}. Grading them would not be TaxCalcBench's grade; nothing was graded. "
                 f"Restore them with: {restore(tcb, [p for ps in keys.values() for p in ps])}")
    if edits:
        return tcb, sorted(p.parent.name for p in (tcb / TEST_DATA).glob("*/input") if CASE.fullmatch(p.parent.name))
    return tcb, [Path(n).name for n in git(tcb, "ls-tree", "--name-only", TCB_COMMIT, f"{TEST_DATA}/").decode().split()]


def graded_as_published(tcb):
    """The one rule run, fetch and grade grade by: (the checkout's commit, the paths of TaxCalcBench's
    code that differ from the pinned commit, {household: the paths of its test data that differ, but its input/
    files}): its grader reads its code and each household's answer key (output.xml), never its input/ files, which a
    user may edit to see a return change. Tracked files only, as git compares them with the pinned commit."""
    head = git(tcb, "rev-parse", "HEAD").decode().strip()
    if head != TCB_COMMIT:                              # another commit: refused as a whole (checkout)
        return head, [], {}
    changed = git(tcb, "diff", "--name-only", "-z", TCB_COMMIT, "--", "tax_calc_bench/*.py", TEST_DATA).decode()
    code, keys = [], {}
    for path in (p for p in changed.split("\0") if p):
        if not path.startswith(TEST_DATA + "/"):
            code.append(path)
            continue
        case, _, rest = path[len(TEST_DATA) + 1:].partition("/")
        if not rest.startswith("input/"):
            keys.setdefault(case, []).append(path)
    return head, code, keys


def restore(tcb, paths):
    """The command that puts PATHS back as TaxCalcBench's pinned commit has them (and so as its grader expects)."""
    return f"git -C {shlex.quote(str(tcb))} checkout {TCB_COMMIT} -- " + " ".join(shlex.quote(p) for p in paths)


def edits(tcb, case):
    """The changes git sees in a household's input/ folder (changed, added or removed files), hidden files (such as
    the .DS_Store a Mac's Finder leaves) left out: they are never sent."""
    seen = git(tcb, "status", "--porcelain", "-z", "--untracked-files=all", "--", f"{TEST_DATA}/{case}/input")
    return [entry for entry in seen.decode().split("\0") if entry and not Path(entry[3:]).name.startswith(".")]


def corrections(given=None):
    """The corrected cells, as the corrections file holds them (one row per cell): checked for their columns, whole-
    dollar values and one row per cell."""
    path = Path(given) if given else next((p for p in CORRECTIONS if p.is_file()), None)
    if path is None or not path.is_file():
        sys.exit(f"no corrections file at {given or CORRECTIONS[0]}: pass --corrections (corrections/"
                 f"{CORRECTIONS_NAME} in this client's repository)")
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if tuple(reader.fieldnames or ()) != CORRECTION_COLUMNS:
            sys.exit(f"{path}: its columns are not {', '.join(CORRECTION_COLUMNS)}")
        rows = list(reader)
    if len({(row["household"], row["xpath"]) for row in rows}) != len(rows):
        sys.exit(f"{path}: a cell is corrected twice")
    for row in rows:
        if not all(re.fullmatch(r"-?\d+", row[name]) for name in ("published", "corrected")):
            sys.exit(f"{path}: {row['household']} {row['line']!r}: the published and corrected values are whole dollars")
    return rows


def grade(args):
    """`grade`: TaxCalcBench's own grader, in its checkout, against its answer keys with the corrected cells: on a
    folder of returns, on the returns `run` saved, or on another model's saved outputs. Prints TaxCalcBench's own
    tables and counts on the corrected key only. Exit code: TaxCalcBench's grader's (non-zero when a correction no
    longer fits the key, or a return could not be graded)."""
    if not shutil.which(GRADE_RUNNER[0]):
        sys.exit("TaxCalcBench's grader runs with uv (its README); install it: https://docs.astral.sh/uv/")
    tcb, every = checkout(args.tcb)
    job = {"corrections": corrections(args.corrections)}
    unreturned = []
    if args.returns:
        folder = Path(args.returns).resolve()
        if not folder.is_dir():
            sys.exit(f"{folder}: no such folder")
        found = {case: next((p for p in (folder / case / "return.md", folder / f"{case}.md") if p.is_file()), None)
                 for case in every}
        unreturned = [case for case, path in found.items() if path is None]
        if len(unreturned) == len(every):
            sys.exit(f"{folder} holds no return of a TaxCalcBench household (<household>/return.md or <household>.md)")
        job.update(mode="folder", name=folder.name,
                   returns={case: path.read_text(encoding="utf-8") for case, path in found.items() if path})
    else:
        provider, _, model = (args.model or f"{PROVIDER}/{MODEL}").partition("/")
        if not provider or not model or ".." in (provider, model):
            sys.exit(f"--model {args.model}: give it as PROVIDER/MODEL, as TaxCalcBench's results folder names it")
        job.update(mode="saved", provider=provider, model=model)
    returncode = both_scores(tcb, job)
    for case in unreturned:
        print(f"{case}: no return in {args.returns}")
    if unreturned:
        print("TaxCalcBench's tables leave a household with no return out of their percentages: count each one above "
              "as wrong")
    return returncode


def grader_env():
    """The environment TaxCalcBench's grader (through uv) runs in: this one, without any API key variable that may be set
    and without VIRTUAL_ENV (uv would take this client's virtual environment for TaxCalcBench's)."""
    return {name: value for name, value in os.environ.items() if not name.endswith("_API_KEY") and name != "VIRTUAL_ENV"}


def shown(grader):
    """What a grader prints, shown, but its lines for households with no saved return. Its exit code."""
    for line in grader.stdout:
        if ": No saved outputs found for " not in line:
            print(hide(line), end="", flush=True)
    grader.wait()
    return grader.returncode


def corrected_grade(tcb, job):
    """TaxCalcBench's own grader on the corrected key (GRADE_SCRIPT), in its checkout, given JOB on its stdin (with no
    corrections: on its published keys, as for a folder of returns). Its exit code."""
    with subprocess.Popen(GRADE_RUNNER, cwd=tcb, env=grader_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, encoding="utf-8") as grader:
        grader.stdin.write(json.dumps(job))
        grader.stdin.close()
        return shown(grader)


def both_scores(tcb, job):
    """The two scores: first the main one, TaxCalcBench's grader on its answer keys with the corrected
    cells; then TaxCalcBench's own, its grader on its published keys, unchanged (`--quick-eval` for saved returns;
    for a folder of returns, which it has no command for, the same evaluator and tables with no cell corrected). The
    first non-zero exit code of the two, else 0."""
    print(f"\n=== {MAIN_SCORE} ===", flush=True)
    first = corrected_grade(tcb, job)
    print(f"\n=== {TCB_SCORE} ===", flush=True)
    if job["mode"] == "folder":
        second = corrected_grade(tcb, {**job, "corrections": []})
    else:
        with subprocess.Popen([*PUBLISHED_RUNNER, job["provider"], job["model"]], cwd=tcb, env=grader_env(),
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, encoding="utf-8") as grader:
            second = shown(grader)
    return first or second


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pramaana-tcb-1040", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="start a job, wait for it, save its returns and grade them")
    which = run.add_mutually_exclusive_group(required=True)
    which.add_argument("--household", action="append", help="a household, e.g. ty25-ny-003 (may be repeated)")
    which.add_argument("--state", choices=["us", "ca", "il", "ny", "va"], help="its 10 households (us: federal only)")
    which.add_argument("--all", action="store_true", help="all 50 households")
    run.add_argument("--fresh", action="store_true", help="the whole system: Panini-1, Pramaana's own model on our "
                                                          "GPUs, reads the documents anew (free, no key); without it, "
                                                          "a replay: it " + REPLAY_IS)
    fetch = commands.add_parser("fetch", help="a job already started: wait for it, save its returns and grade them")
    fetch.add_argument("--job", required=True, help="the job's id, as `run` printed it")
    fetch.add_argument("--token", help="the job's token (default: the one `run` kept in ~/.pramaana-tcb-1040/jobs.json)")
    grade_ = commands.add_parser("grade", help="grade returns with TaxCalcBench's own grader against its answer keys "
                                               "with the 40 corrected cells (corrections/); no server, token or key")
    graded = grade_.add_mutually_exclusive_group()
    graded.add_argument("--returns", help="a folder with one return per household: <household>/return.md or "
                                          "<household>.md (default: the returns `run` saved in TaxCalcBench)")
    graded.add_argument("--model", help="a model's outputs saved in TaxCalcBench's results folder, as "
                                        "<provider>/<model> (every thinking level and run it has)")
    grade_.add_argument("--corrections", help="the corrections file (default: the one shipped with this client)")
    for command in (run, fetch, grade_):
        command.add_argument("--tcb", help="your TaxCalcBench checkout at the pinned commit (default: "
                                           "./tax-calc-bench, cloned if missing)")
    for command in (run, fetch):
        command.add_argument("--server", default=os.environ.get("PRAMAANA_TCB_SERVER", SERVER), help="the server's URL")
    args = parser.parse_args(argv)
    if args.command == "grade":
        try:
            return grade(args)
        except KeyboardInterrupt:
            print("\nstopped", flush=True)
            return 130
    fresh = args.command == "run" and args.fresh
    server = args.server
    if server.startswith("<"):
        sys.exit("this client names no server yet: pass --server or set PRAMAANA_TCB_SERVER")
    if urlsplit(server).scheme != "https" and urlsplit(server).hostname not in ("127.0.0.1", "localhost"):
        sys.exit(f"{server}: the server must be https (the job's token travels in a header)")
    if not shutil.which(GRADE_RUNNER[0]):
        sys.exit("TaxCalcBench's grader runs with uv (its README); install it: https://docs.astral.sh/uv/")
    rows = corrections()                            # the corrected cells the job's returns are graded on (step 5)
    server = server.rstrip("/")
    token = (args.token or load_token(server, args.job)) if args.command == "fetch" else None
    if args.command == "fetch" and not token:
        sys.exit(f"no token kept for job {args.job} of {server}: pass --token (the one `run` was given)")
    SECRETS[:] = [token] if token else []
    job, ended = (args.job if args.command == "fetch" else None), False
    folder = Path(args.tcb or "tax-calc-bench").resolve()            # as checkout() takes it

    def pick_up(job):
        return f"pramaana-tcb-1040 fetch --job {job} --tcb {folder} --server {server}"

    try:
        # 1. TaxCalcBench at the pinned commit, its code unchanged (its grader runs from this checkout). Its
        # households' input files may be edited, and households added (a folder <household>/input/ named as
        # TaxCalcBench names them).
        tcb, every = checkout(args.tcb, edits=True)

        # 2. run: each household's input/ files, zipped as <household>/input/<file>: as git holds them at the pinned
        # commit, or, for a household edited or added (fresh reads only), as they are in your checkout (hidden files,
        # such as .DS_Store, left out, and not counted as edits).
        if args.command == "run":
            unknown = set(args.household or []) - set(every)
            if unknown:
                sys.exit(f"{tcb / TEST_DATA} has no household folder {', '.join(sorted(unknown))} (with an input/ "
                         f"folder)")
            own = set(Path(n).name for n in git(tcb, "ls-tree", "--name-only", TCB_COMMIT, f"{TEST_DATA}/").decode()
                      .split())
            cases = [c for c in every if c in (args.household or []) or (args.all or c.split("-")[1] == args.state)
                     and (fresh or c in own)]           # a replay of --all or --state: TaxCalcBench's own households
            edited = [c for c in cases if c not in own or edits(tcb, c)]
            if edited and not fresh:
                sys.exit(f"edited or new households: {' '.join(edited)}. A replay runs TaxCalcBench's own households "
                         f"only, as published (our recorded read is of those): send these with --fresh, or undo the "
                         f"edits. No job was sent.")
            zipped = io.BytesIO()
            with zipfile.ZipFile(zipped, "w", zipfile.ZIP_DEFLATED) as inputs:
                for case in cases:
                    if case in edited:
                        for path in sorted((tcb / TEST_DATA / case / "input").iterdir()):
                            if path.is_file() and not path.is_symlink() and not path.name.startswith("."):
                                inputs.writestr(f"{case}/input/{path.name}", path.read_bytes())
                        continue
                    names = git(tcb, "ls-tree", "-r", "-z", "--name-only", TCB_COMMIT, f"{TEST_DATA}/{case}/input/")
                    for name in names.decode().split("\0")[:-1]:
                        inputs.writestr(name[len(TEST_DATA) + 1:], git(tcb, "show", f"{TCB_COMMIT}:{name}"))
            job = ""                                        # sending: the server may take the job before it answers
            try:
                sent = call("POST", f"{server}/v1/jobs", headers={},
                            data={"tcb_commit": TCB_COMMIT, READ_FIELD: "fresh" if fresh else "replay"},
                            files={"inputs": ("inputs.zip", zipped.getvalue(), "application/zip")})
            except NoAnswer as why:
                if str(why).startswith("HTTP "):        # the server answered: it did not take the job
                    sys.exit(f"the server did not take the job: {why}; no job id came back, so nothing is running")
                sys.exit(f"the server did not answer the job request ({why}): no job id came back, so this client "
                         f"cannot follow it (if the server took the job, it runs on); try again later")
            try:
                sent = sent.json()
                job, token = str(sent["job"]), sent.get(JOB_TOKEN)
            except (ValueError, KeyError, TypeError, AttributeError):
                sys.exit("the server's answer to the job request named no job: this client cannot follow it")
            if not token:
                sys.exit(f"the server gave job {job} no token: this client cannot follow it")
            SECRETS.append(token)
            save_token(server, job, token)
            print(f"job {job}: {len(cases)} households sent, "
                  + (READS["fresh"] if fresh else f"a replay: it {REPLAY_IS} ({REPLAY_CHECKS})")
                  + (f" ({len(edited)} edited or new: {' '.join(edited)}; their returns are saved apart, not graded)"
                     if edited else "")
                  + f"; {TIMING}. If this client stops, the job goes on; pick it up with: {pick_up(job)}",
                  flush=True)
        auth = {"Authorization": f"Bearer {token}"}

        # 3. The job, polled: a line each time a household's state changes.
        shown, place = {}, None
        while True:
            try:
                status = call("GET", f"{server}/v1/jobs/{job}", headers=auth).json()
                if not isinstance(status, dict) or not isinstance(status.get("households"), dict):
                    raise ValueError
            except NoAnswer as why:
                if str(why).startswith(("HTTP 4", "HTTP 3")):    # refused (no such job, not this token): no use
                    sys.exit(f"the server would not show job {job}: {why}")
                say(f"the server did not answer ({why}); trying again")
                status = {"state": "unknown", "households": {}}
            except ValueError:
                say("the server's answer about the job was not one this client reads; trying again")
                status = {"state": "unknown", "households": {}}
            queue = status.get("queue")
            if queue and queue != place:
                say(f"queued: number {queue.get('position')} in line ({queue.get('households_ahead')} households "
                    f"ahead; {queue.get('running')} jobs running)")
            place = queue
            for case, household in status["households"].items():
                if shown.get(case) != state(household):
                    say(f"{case}  {state(household)}")
                    shown[case] = state(household)
            if status["state"] in ("done", "failed"):
                break
            time.sleep(POLL_SECONDS)
        ended = True
        if status["state"] == "failed":
            sys.exit(f"job {job} failed on the server ({hide(str(status.get('reason')))}): no returns")

        # 4. Only our system's read (our recorded read replayed, or a fresh model read) is its answer: a job the
        # server answered otherwise is never saved or graded. Then each return where TaxCalcBench's grader reads a
        # model's output, with its time and cost beside it, after every earlier return saved under our name is
        # removed (only ours): the grader's tables then show this job alone.
        try:
            returns = zipfile.ZipFile(io.BytesIO(call("GET", f"{server}/v1/jobs/{job}/returns", headers=auth).content))
            versions = json.loads(returns.read("versions.json"))
        except NoAnswer as why:
            sys.exit(f"the server did not give job {job}'s returns ({why}); the job is kept there 7 days: pick it up "
                     f"again with: {pick_up(job)}")
        except (zipfile.BadZipFile, KeyError, ValueError):
            sys.exit(f"job {job}'s returns did not come back whole; pick them up again with: {pick_up(job)}")
        print(hide(what_ran(versions)))
        made = part(versions, "read").get("made")
        if args.command == "run" and made in READS.values() and made != READS["fresh" if fresh else "replay"]:
            sys.exit(f"the server answered job {job} with {hide(str(made))}, not the read asked for: nothing was saved "
                     f"or graded")
        if made not in READS.values():
            sys.exit(f"\n*** NOT A SCORE: the server did not answer job {job} with our system's read (its "
                     f"versions.json says: {hide(str(made))}). These are not our system's returns: none was saved or "
                     f"graded. ***")
        for name in (MODEL, EDITED):
            for pattern in ("model_completed_return_*_*.md", "evaluation_result_*_*.md"):
                for earlier in (tcb / RESULTS).glob(f"*/{PROVIDER}/{name}/{pattern}"):
                    earlier.unlink()
        outcomes = json.loads(returns.read("outcomes.json")) if "outcomes.json" in returns.namelist() else {}
        if made == READS["replay"]:                     # no model call: a cost the server names is not this job's
            outcomes = {c: {**part(outcomes, c), COST: None} for c in status["households"]}
        unreturned, apart = {}, []
        _, _, keys = graded_as_published(tcb)          # the one rule grade grades by: an answer key as published
        for case, household in status["households"].items():
            if not CASE.fullmatch(case):                # a name from the server becomes a path: only a household's
                sys.exit(f"the server named a household TaxCalcBench does not have: {hide(case)!r}")
            mine = part(outcomes, case).get("inputs", OWN) == OWN and case not in keys
            saved = tcb / RESULTS / case / PROVIDER / (MODEL if mine else EDITED) / \
                f"model_completed_return_{LEVEL}_1.md"
            if household["state"] == "finished" and f"{case}/return.md" in returns.namelist():
                saved.parent.mkdir(parents=True, exist_ok=True)
                saved.write_bytes(returns.read(f"{case}/return.md"))
                usage = usage_report(job, case, part(outcomes, case), replay=made == READS["replay"])
                if usage:
                    (saved.parent / USAGE.format(LEVEL)).write_text(usage, encoding="utf-8")
                if not mine and case not in keys:
                    apart.append(case)
            else:
                unreturned[case] = state(household)
        print(cost_and_time(status, outcomes, list(status["households"])), flush=True)
        if apart:
            print(f"{len(apart)} edited or new households ({' '.join(apart)}): returns saved as {tcb / RESULTS}/"
                  f"<household>/{PROVIDER}/{EDITED}/model_completed_return_{LEVEL}_1.md, not graded (TaxCalcBench's "
                  f"answers are for its own files)", flush=True)
        changed_keys = sorted(c for c in keys if c in status["households"])
        if changed_keys:
            print(f"not graded: {' '.join(changed_keys)}: the answer key differs from TaxCalcBench's {TCB_COMMIT[:9]} "
                  f"(its grade would not be TaxCalcBench's). Restore it with: "
                  f"{restore(tcb, [p for c in changed_keys for p in keys[c]])}", flush=True)
        if not set(status["households"]) - set(unreturned) - set(apart) - set(changed_keys):
            print("\n".join(f"{case}: no return ({hide(why)})" for case, why in unreturned.items()))
            if (apart or changed_keys) and not unreturned:
                return 0
            sys.exit(f"no household of job {job} has a return: nothing was graded")
        print(f"returns saved as {tcb / RESULTS}/<household>/{PROVIDER}/{MODEL}/model_completed_return_{LEVEL}_1.md "
              f"(each one's time and cost beside it, in {USAGE.format(LEVEL)})", flush=True)

        # 5. Graded as `grade` grades them: the main score, TaxCalcBench's own grader on its answer keys with the
        # corrected cells, then TaxCalcBench's own score on its published keys in its checkout.
        returncode = both_scores(tcb, {"corrections": rows, "mode": "saved", "provider": PROVIDER, "model": MODEL})
        for case, why in unreturned.items():
            print(f"{case}: no return ({hide(why)})")
        if unreturned:
            print("TaxCalcBench's tables leave a household with no return out of their percentages: count each one "
                  "above as wrong (so this run exits with a non-zero code)")
        if made == READS["replay"]:
            print(f"\nThis was a replay: it {REPLAY_IS}; {REPLAY_CHECKS}. The whole system, reading included: {FULL} "
                  f"(Panini-1 reads the PDFs anew; free; about 9 minutes for all 50).", flush=True)
        return returncode or (1 if unreturned else 0)
    except KeyboardInterrupt:                       # Ctrl-C: the job (if sent) goes on on the server
        if job is None:
            print("\nstopped; no job was sent", flush=True)
        elif not job:
            print("\nstopped before the server answered: no job id came back, so this client cannot follow the job "
                  "(if the server took it, it runs on)", flush=True)
        elif not ended:
            print(f"\nstopped; the job goes on on the server; pick it up with: {pick_up(job)}", flush=True)
        else:
            print(f"\nstopped; the job has ended on the server (kept there 7 days); pick it up again with: "
                  f"{pick_up(job)}", flush=True)
        return 130


if __name__ == "__main__":
    sys.exit(main())
