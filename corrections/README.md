# Corrections to TaxCalcBench's answer keys

`key-corrections.csv` lists 40 cells of TaxCalcBench's published answer keys (commit `c18e71ca1`) where we believe
the key is wrong. One row per cell. `pramaana-tcb-1040 grade` uses this file (see the main README).

## The columns

| Column | What it holds |
|---|---|
| `household` | TaxCalcBench's household, e.g. `ty25-ny-002` |
| `form` | the state return the line is on |
| `line` | the line as TaxCalcBench's grader names it (its label in `tax_calc_bench/ty25_scoring.py`) |
| `xpath` | where the grader reads that line in the answer key (`output.xml`) |
| `published` | the value in TaxCalcBench's answer key |
| `corrected` | the value we believe is right |
| `category` | which of the five issues below |
| `in_tcb_readme` | `known` if TaxCalcBench's own README lists the issue under "Known issues" (at `c18e71ca1`), `known-in-part` if it lists only part of the difference, `new` if not |
| `how_derived` | the arithmetic that gives the corrected value |
| `reason` | why the published value is wrong |
| `official_text` | the official instructions, quoted |
| `source` | where the text is: document, page, URL |

## How the 40 cells were found

We checked every cell where our system's return disagreed with the published key. For each, we worked out the value
from the official text, not from our returns: we start from the answer key's own return, change only the item in
question as the official instructions say, using the household's own documents, and redo every line that depends on
it with the official forms and tables (the tax tables, the EIC table, the rate schedules); `how_derived` shows that
arithmetic, and `official_text` and `source` quote the rule. We kept a correction only where the official text
supports it. In all 40 cells, the value worked out this way equals our system's answer. Cells where our system and
the key agree were not audited, so an error both share would not be found.

## The five issues

| Category | Cells | Households | In TaxCalcBench's README | In one sentence |
|---|---|---|---|---|
| `ny-tuition-credit` | 10 | ny-002, ny-003, ny-007 | new | The key takes New York's college tuition credit from Form 1098-T. The New York instructions (IT-272-I) say: "You cannot use federal Form 1098-T". |
| `va-19a-19b` | 6 | va-005, va-006, va-007 | known (va-005: in part) | The key splits Virginia tax withheld on Forms 1099 between the two spouses (half each for a joint account). The instructions put Form 1099 only on line 19a; line 19b is the spouse's W-2 and VK-1. |
| `ca-009-mortgage-interest` | 5 | ca-009 | new | The household states the mortgage interest it paid (Form 8396, line 1). The key leaves it out of California's itemized deductions. |
| `va-age-deduction` | 2 | va-006 | new (TaxCalcBench issue #162) | Virginia's age deduction is split in two and rounded. The instructions round 50 cents up in each half; the key rounds one half down. This is TaxCalcBench's open issue #162. |
| `stated-no-beside-amount` | 17 | ny-003, ca-007, ca-008 | ny-003 known (7); ca-007, ca-008 new (10) | The household's file answers "No" to a question (student loan interest; IRA contributions; HSA contributions) and also gives an amount under it. The key counts the amount; we follow the "No". |

**Known or new.** TaxCalcBench's README lists 13 of the 40 cells under "Known issues": ty25-ny-003's "no" to the
student loan interest question beside "$98 of student loan interest paid" (7 cells), and, for va-005, va-006 and
va-007, "Forms 1099 marked as jointly owned that show Virginia tax withheld. The expected output splits that
withholding evenly between Form 760 lines 19a and 19b" (6 cells; in va-005 the key also puts the spouse's own
Forms 1099 on line 19b, which the README does not mention). The other 27 are new: the New York tuition credit (10),
ca-007 and ca-008's "No" beside an amount (10), ca-009's mortgage interest (5) and va-006's age deduction (2; reported
as TaxCalcBench issue #162, since fixed).

## Since this version

These corrections are for TaxCalcBench at commit `c18e71ca1` (Nov 13, 2026), the version this client pins. Since then,
TaxCalcBench has fixed va-006's age deduction (#196, Dec 3, closing our issue #162), and on Nov 15 it made the
Virginia joint-form split a stated rule in its prompt and took it off its Known issues.

## Two things to know

- **The "No" rows (17) rest on a rule, not on the official text.** The file contradicts itself, and no official
  text says which answer is true. We follow the stated "No", one rule for all 50 households. TaxCalcBench's own
  README lists the same kind of contradiction for ty25-ny-003 under "Known issues" and says a return that follows
  the "No" is marked wrong. The ca-007 and ca-008 pairs are not in that list.
- **The tuition rows (10) have no answer the files can give.** The instructions forbid Form 1098-T and count tuition
  only (no fees or course materials). No file gives a tuition bill. TaxCalcBench treats its files as complete: what no
  file states is none. So the corrected credit is $0, and the cell is the key's own line without the credit.
  ty25-ny-003's lines 76-78 carry both of its corrections (the tuition credit and the "No").

The Virginia 19a/19b rows follow the instructions' words; those words do not mention a spouse's own Form 1099 or a
joint account directly.

## How `grade` uses this file

It runs TaxCalcBench's own grader. For these 40 cells only, the grader's expected value is the `corrected` one;
every other line is graded against the key as published. Before it uses a correction, it checks that the key still
holds the `published` value. If not, it grades nothing and says which cell no longer fits.
