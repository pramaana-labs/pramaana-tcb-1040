# pramaana-tcb-1040

Reproduce Pramaana's results on [TaxCalcBench](https://github.com/column-tax/tax-calc-bench)'s 50 households (tax year
2025): our server prepares each household's return, and this client grades the returns on your machine with
TaxCalcBench's own grader.

## Install

You need Python 3.11 or later, git, and [uv](https://docs.astral.sh/uv/).

```
git clone https://github.com/pramaana-labs/pramaana-tcb-1040
uv tool install ./pramaana-tcb-1040        # or: pip install ./pramaana-tcb-1040
```

## Run

```
pramaana-tcb-1040 run --all --fresh                    # all 50, read fresh by Panini-1 (about 9 minutes)
pramaana-tcb-1040 run --all                            # all 50, replayed (about 2 minutes)
pramaana-tcb-1040 run --household ty25-ny-003 --fresh  # one household; or --state ny
```

- **Fresh read** (`--fresh`): Panini-1, Pramaana's own model, reads each household's documents anew and our system
  prepares the return. A read can differ from one run to the next.
- **Replay** (the default): our system prepares the returns again from a Panini-1 read we recorded once. It checks the
  computation, not the reading, and gives the same returns every time.

No key or account is needed, and a run is free. The client clones TaxCalcBench at commit `c18e71ca1` into
`./tax-calc-bench` (or pass `--tcb PATH`), saves the returns where TaxCalcBench saves a model's outputs, and grades
them. If the client stops, the job goes on: `pramaana-tcb-1040 fetch --job <id>` picks it up.

## Scores

`run` prints two scores: first the main score, on TaxCalcBench's answer keys with 40 corrected cells; then
TaxCalcBench's own score, on its published keys. [corrections/](corrections/) lists the 40 cells, why each is wrong,
and the official text behind each.

To grade any model's saved outputs the same way:

```
pramaana-tcb-1040 grade --model <provider>/<model>   # any model TaxCalcBench has saved outputs for
```

## One line, proved

[proof/ty25-us-005-line-25c.md](proof/ty25-us-005-line-25c.md) walks through one line of one return (Form 1040 line
25c = $1,980) step by step, with the Lean proofs Lean's kernel checked.

## Your own households

Edit a household's input files in your TaxCalcBench checkout, or add one in TaxCalcBench's format, and run it with
`--fresh`. Its return is saved apart and not graded, since TaxCalcBench's answers are for its own files.

## Good to know

- One household run alone (`run --household <id> --fresh`) takes about a minute. In a job of many households they
  run together, so TaxCalcBench's *Time/Return* column counts each one's time from the start of the job.
- Limits for each address: 2 jobs at a time, 30 jobs an hour, and 100 households read fresh an hour.
- Cost/Return for a fresh read is an estimate: its tokens priced at public rates for a comparable open model; a replay
  costs nothing.
- Send only TaxCalcBench's files or made-up ones, never real tax documents. Our server deletes each job's files after
  7 days and keeps request logs (including IP addresses) for 180 days.
- Tests: `pip install requests`, then `python -m unittest discover -s tests`. Five more tests run TaxCalcBench's own
  grader when `PRAMAANA_TCB_TEST_CHECKOUT` points at a TaxCalcBench checkout at `c18e71ca1`.
