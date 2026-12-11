# One line of a tax return, proved: Form 1040 line 25c = $1,980

Everything in quotes or code blocks below is copied, not paraphrased: from the signed record our system made for
TaxCalcBench household ty25-us-005 (public, synthetic data), from the encoding (the rules) that record was compiled
against, or from Lean's own output. Where a quote of the official text leaves words out, "…" marks the gap.

Line 25c is not itself one of the lines TaxCalcBench grades for this household; it feeds line 25d (total federal
income tax withheld, lines 25a through 25c), which is graded.

## The example in one paragraph

TaxCalcBench household **ty25-us-005** has one Form W-2: Medicare wages of **$420,000** (box 5) and Medicare tax
withheld of **$8,070** (box 6). An employer withholds an extra 0.9% Additional Medicare Tax on wages above $200,000, and
the IRS counts that extra as federal income tax already paid: Form 8959, Part V, works it out and sends it to Form 1040,
line 25c. Our return shows **line 25c = $1,980** (the regular 1.45% on $420,000 is $6,090; $8,070 - $6,090 = $1,980).
The proof of that line is **14 steps**. Each step is one sentence, the law it cites, and the earlier steps it follows
from.

## What is readable, and what is machine-checked

- **Readable** (Prameya, controlled English): the facts, each rule, and the chain of steps below. Each rule is written
  next to the source it encodes (the official sentence; for 4 of these 14 steps, the row of the forms spreadsheet the
  encoding was generated from), and each step names the law it uses and the steps it follows from. A
  person can follow the chain and redo the arithmetic.
- **Machine-checked** (Lean): Prameya compiles every step into a Lean theorem ("from the household's facts, the cited
  law and the cited earlier steps, this sentence holds"), and Lean's kernel checks each theorem's proof. Then Lean's
  own `leanchecker` replays every declaration of the household's compiled record through the kernel again, in a fresh
  process that runs none of Prameya's code.
- **The Lean proofs themselves are not meant to be read.** They are built by automation; what a reader reads is the
  Prameya chain, and what the kernel checks is the Lean.
- **What the kernel does not check:** that the facts were read correctly from the household's documents, and that each
  rule says what its official sentence says. Those rest on our document reader and on the review of the encoding, not
  on Lean.

## (a) The proof, as Prameya states it

### The facts it rests on

Three facts come from the household's W-2 (the record's `Given:` list). Three more are values no document states; the
record lists them under `Assuming:`, set by a stated premise (a missing amount is $0, a missing list of forms is
empty).

| In the proof report | The fact, as the record states it | Where it came from |
|---|---|---|
| Given 1 | `the w-2 forms of R is W1.` | the household's one Form W-2 (`w2_1.pdf`) |
| Given 6 | `the amount in box 5 of W1 is 420000.` | Form W-2, box 5 |
| Given 7 | `the amount in box 6 of W1 is 8070.` | Form W-2, box 6 |
| Suppose 398 | `the W-2G forms of R is Nil.` | no Form W-2G among the documents: premise |
| Suppose 828 | `the amount on line 14 of form 8959 of R is 0.` | no railroad (RRTA) compensation stated: premise |
| Suppose 893 | `the federal income tax withheld shown on other forms on line 25c of form 1040 of R is 0.` | no Schedule K-1, Form 1042-S, 8805 or 8288-A withholding stated: premise |

(`R` is the return and `W1` its Form W-2. The record has 61 stated facts and 979 assumed values in all; this line's
proof uses the six above.)

### The 14 steps

Each step is copied from the record's `Proof:` block: the sentence, then `[the law it cites; from the steps it follows
from]`. A step with an empty `from` follows from facts alone (listed under it). Step numbers are the record's own: the
whole record proves the 57 Form 1040 lines our system works out for this household, in 1,824 steps, and these are the
14 that line 25c needs. Under each step: the rule in Prameya's words, then the source sentence it encodes, as the encoding quotes it.

**Step 1559.** `the amount in box 5 of form w-2 of R is equal to $420,000 [922.2.135-t; from].`
- Follows from: Given 1, Given 6.
- Rule 922.2.135-t: "The amount in box 5 of Form W-2 of a return R is equal to the total of the amount in box 5 of W
  for each W in the W-2 forms of R."
- Source (the forms spreadsheet's row for box 5): "5,Medicare wages and tips"

**Step 1560.** `the amount on line 1 of form 8959 of R is equal to $420,000 [8959.1.a1-1; from 1559].`
- Definition 8959.1.a1-1: "The amount on line 1 of Form 8959 of a return R is the amount in box 5 of Form W-2 of R."
- Source (Form 8959, line 1): "Medicare wages and tips from Form W-2, box 5. If you have more than one Form W-2, enter
  the total of the amounts from box 5"

**Step 1649.** `the medicare wages above $200,000 mark of W1 is equal to 1 [1040.9.8959-w; from].`
- Follows from: Given 6.
- Definition 1040.9.8959-w: "The Medicare wages above $200,000 mark of a W-2 form W is: • 1 if the amount in box 5 of W
  is greater than $200,000; • 0 otherwise."
- Source (Instructions for Form 8959 (2025), who must file; the bullet this mark encodes): "Your Medicare wages and tips
  on any single Form W-2 (box 5) are greater than $200,000."

**Step 1650.** `R files form 8959 for additional medicare tax [1040.9.8959-f; from 1649].`
- Also uses: Given 1, Suppose 828.
- Definition 1040.9.8959-f: "A return R files Form 8959 for Additional Medicare Tax if the total of the Medicare wages
  above $200,000 mark of W for each W in the W-2 forms of R is greater than 0, or the amount on line 14 of Form 8959 of
  R is greater than $200,000, or the amount on line 4 of Form 8959 of R plus the amount on line 8 of Form 8959 of R is
  greater than the threshold amount for your filing status on Form 8959 of R, or the amount on line 14 of Form 8959 of
  R is greater than the threshold amount for your filing status on Form 8959 of R."
- Source (Instructions for Form 8959 (2025)): "You must file Form 8959 if one or more of the following applies to you.
  • Your Medicare wages and tips on any single Form W-2 (box 5) are greater than $200,000. • Your RRTA compensation on
  any single Form W-2 (box 14) is greater than $200,000. • Your total Medicare wages and tips plus your
  self-employment income, if any, and your spouse's Medicare wages and tips and self-employment income, if married
  filing jointly, are greater than the threshold amount for your filing status in the Threshold Amounts for Additional
  Medicare Tax chart. • Your total RRTA compensation and tips (Form W-2, box 14) and your spouse's RRTA compensation
  and tips, if married filing jointly, are greater than the threshold amount for your filing status in the Threshold
  Amounts for Additional Medicare Tax chart. … Your employer is responsible for withholding the 0.9% Additional Medicare
  Tax on your Medicare wages or RRTA compensation paid in excess of $200,000 in a calendar year."
- Note: for RRTA compensation this rule tests the total on Form 8959 line 14, where the instructions test each
  single Form W-2. It makes no difference here (the household has no RRTA compensation); it is an error in our
  encoding, to be fixed.

**Step 1651.** `the amount in box 4 of form W-2G of R is equal to $0 [922.2.217-t; from].`
- Follows from: Suppose 398.
- Rule 922.2.217-t: "The amount in box 4 of Form W-2G of a return R is equal to the total of the amount in box 4 of G
  for each G in the W-2G forms of R."
- Source (the forms spreadsheet's row for Form W-2G box 4): "Federal income tax withheld (Form 1040, line 25b)" (the 2025 Instructions for Form 1040 put this
  amount on line 25c, which is where our rule sends it)

**Step 1652.** `the amount in box 6 of form w-2 of R is equal to $8,070 [922.2.136-t; from].`
- Follows from: Given 1, Given 7.
- Rule 922.2.136-t: "The amount in box 6 of Form W-2 of a return R is equal to the total of the amount in box 6 of W
  for each W in the W-2 forms of R."
- Source (the forms spreadsheet's row for box 6): "6,Medicare tax withheld"

**Step 1653.** `the amount on line 19 of form 8959 of R is equal to $8,070 [8959.1.a19-1; from 1652].`
- Definition 8959.1.a19-1: "The amount on line 19 of Form 8959 of a return R is the amount in box 6 of Form W-2 of R."
- Source (Form 8959, line 19): "Medicare tax withheld from Form W-2, box 6. If you have more than one Form W-2, enter the
  total of the amounts from box 6"

**Step 1654.** `the amount on line 20 of form 8959 of R is equal to $420,000 [8959.1.a20-1; from 1560].`
- Definition 8959.1.a20-1: "The amount on line 20 of Form 8959 of a return R is the amount on line 1 of Form 8959 of
  R."
- Source (Form 8959, line 20): "Enter the amount from line 1"

**Step 1655.** `the regular medicare tax withholding before rounding on line 21 of form 8959 of R is equal to $6,090 [8959.9.a21; from 1654].`
- Definition 8959.9.a21: "The regular Medicare tax withholding before rounding on line 21 of Form 8959 of a return R is
  the amount on line 20 of Form 8959 of R times the regular Medicare tax withholding rate divided by 10000."
- With Definition 8959.2.r103-1: "The regular Medicare tax withholding rate is 1.45%." (Source: "Regular Medicare tax
  withholding rate (line 21)")
- Source (Form 8959, line 21): "Multiply line 20 by 1.45% (0.0145). This is your regular Medicare tax withholding on
  Medicare wages"

**Step 1656.** `the amount on line 21 of form 8959 of R is equal to $6,090 [8959.1.a21-1; from 1655].`
- Definition 8959.1.a21-1: "The amount on line 21 of Form 8959 of a return R is the value of the regular Medicare tax
  withholding before rounding on line 21 of Form 8959 of R rounded to the nearest dollar."
- Source: the same line 21 sentence as step 1655.

**Step 1657.** `the amount on line 22 of form 8959 of R is equal to $1,980 [8959.1.a22-1; from 1653, 1656].`
- Rule 8959.1.a22-1: "The amount on line 22 of Form 8959 of a return R is equal to the maximum of the amount on line
  19 of Form 8959 of R minus the amount on line 21 of Form 8959 of R and $0."
- Source (Form 8959, line 22): "Subtract line 21 from line 19. If zero or less, enter -0-. This is your Additional
  Medicare Tax withholding on Medicare wages"

**Step 1658.** `the amount on line 23 of form 8959 of R is equal to $0 [8959.2.r142-1; from].`
- Follows from: Suppose 828.
- Rule 8959.2.r142-1: "If the amount on line 14 of Form 8959 of a return R is equal to $0, then the amount on line 23
  of Form 8959 of R must be equal to $0."
- Source (the forms spreadsheet's check for line 23): "Line 23 Additional Medicare Tax withheld on RRTA compensation
  requires RRTA compensation on line 14 (Instructions, Part V / Line 23)"

**Step 1659.** `the amount on line 24 of form 8959 of R is equal to $1,980 [8959.1.a24-1; from 1657, 1658].`
- Definition 8959.1.a24-1: "The amount on line 24 of Form 8959 of a return R is the amount on line 22 of Form 8959 of
  R plus the amount on line 23 of Form 8959 of R."
- Source (Form 8959, line 24): "**Total Additional Medicare Tax withholding.** Add lines 22 and 23. Also include this
  amount with federal income tax withholding on Form 1040, 1040-SR, or 1040-NR, line 25c (Form 1040-SS filers, see
  instructions)"

**Step 1660.** `the amount on line 25c of form 1040 of R is equal to $1,980 [1040.9.25c; from 1650, 1651, 1659].`
- Also uses: Suppose 893.
- Rule 1040.9.25c: "If a return R files Form 8959 for Additional Medicare Tax, then the amount on line 25c of Form
  1040 of R is equal to the amount in box 4 of Form W-2G of R plus the amount on line 24 of Form 8959 of R plus the
  federal income tax withheld shown on other forms on line 25c of Form 1040 of R."
- Source (2025 Instructions for Form 1040, line 25c): "Line 25c—Other Forms. Include on line 25c any • Federal income
  tax withheld on your Form(s) W-2G. The amount withheld should be shown in box 4. … • Additional Medicare Tax you had
  withheld. Include the amount shown on Form 8959, line 24, in the total on line 25c. … • Federal income tax withheld
  that is shown on a Schedule K-1. • Tax withheld that is shown on Form 1042-S, Form 8805, or Form 8288-A."

The record's expectation for this line, and what its proof report says about it:
`• the amount on line 25c of form 1040 of R is equal to $1,980.`
`expectation 43 (the amount on line 25c of form 1040 of R is equal to $1,980) is proved from step 1660`

And the line as it appears on the return our system wrote:
`Line 25c: Federal income tax withheld from other forms | computed | $1,980`

## (b) The Lean that the kernel checked

Every step is a theorem in the household's compiled record, named after its step. Each theorem's hypotheses are only
what its cited law reads: the law itself (for a Rule), the facts the law reads, and the earlier steps the step
cites. Each is stated for the return and all its documents (the variables `R`, `W1`, `O1`, ... below), whether or not
the law reads them. Here are two steps whole, exactly as Lean's own `#print` shows them (the file asking for
them opens the encoding's namespaces so the names print short; nothing is cut). Lean writes money as a count of cents:
`{ cents := Int.ofNat 198000 }` is $1,980.00. `SignedRecord` is the household's compiled record, and `Generated_d94228baba12` is the encoding's Lean namespace (its own name, not a commit).

Step 1657 (line 22 = line 19 minus line 21, at least $0):

```
theorem SignedRecord.Scenario_The_computation_step1657 : ∀ (R : «return») (W1 : w_2_form)
  (O1 : ScheduleC.Entity.schedule_c_form) (N1 : «1099_int_form») (V1 : «1099_div_form») (D1 : listed_dependent)
  (D21 : TaxCalcBenchIntake.Entity.prior_year_dependent_line),
  eq (the_amount_on_line_22_of_form_8959_of_ R)
      (maxM (the_amount_on_line_19_of_form_8959_of_ R - the_amount_on_line_21_of_form_8959_of_ R)
        { cents := Int.ofNat 0 }) →
    eq (the_amount_on_line_19_of_form_8959_of_ R) { cents := Int.ofNat 807000 } →
      eq (the_amount_on_line_21_of_form_8959_of_ R) { cents := Int.ofNat 609000 } →
        eq (the_amount_on_line_22_of_form_8959_of_ R) { cents := Int.ofNat 198000 } :=
fun R W1 O1 N1 V1 D1 D21 x x_1 x_2 =>
  Eq.mpr
    (id
      (congrFun'
        (congrArg Eq
          (Eq.trans x (congrFun' (congrArg maxM (congr (congrArg HSub.hSub x_1) x_2)) { cents := Int.ofNat 0 })))
        { cents := Int.ofNat 198000 }))
    (of_decide_eq_true (id (Eq.refl true)))
```

How to read it: for the return `R` and its forms, if line 22 is the larger of line 19 minus line 21 and $0 (Rule
8959.1.a22-1, the hypothesis named `x`), line 19 is $8,070 (step 1653, `x_1`) and line 21 is $6,090 (step 1656, `x_2`),
then line 22 is $1,980. The proof rewrites the goal with `x`, then with `x_1` and `x_2`, which leaves
`max($8,070 - $6,090, $0) = $1,980`; `of_decide_eq_true (id (Eq.refl true))` has the kernel compute that and find it
true.

Step 1655 (line 21 before rounding = line 20 times 1.45%). The cited law is a Definition, so the proof unfolds it
instead of taking it as a hypothesis; Prameya writes the 1.45% rate as 145 parts in 10,000:

```
theorem SignedRecord.Scenario_The_computation_step1655 : ∀ (R : «return») (W1 : w_2_form)
  (O1 : ScheduleC.Entity.schedule_c_form) (N1 : «1099_int_form») (V1 : «1099_div_form») (D1 : listed_dependent)
  (D21 : TaxCalcBenchIntake.Entity.prior_year_dependent_line),
  eq (the_amount_on_line_20_of_form_8959_of_ R) { cents := Int.ofNat 42000000 } →
    eq (the_regular_medicare_tax_withholding_before_rounding_on_line_21_of_form_8959_of_ R)
      { cents := Int.ofNat 609000 } :=
fun R W1 O1 N1 V1 D1 D21 x =>
  Eq.mpr
    (id
      (congrFun'
        (congrArg Eq
          (congrFun' (congrArg HDiv.hDiv (congrFun' (congrArg HMul.hMul x) (Int.ofNat 145))) (Int.ofNat 10000)))
        { cents := Int.ofNat 609000 }))
    (of_decide_eq_true (id (Eq.refl true)))
```

These proofs are generated by Prameya's proof search, not written by a person; they are shown so readers can see it is
real Lean, not as something to read.

## (c) The independent re-check

When our system signed this household, Lean's kernel checked every step as it was declared. Then Lean's own
`leanchecker` re-ran the kernel over every declaration of the household's compiled record, in a fresh process that
runs none of Prameya's code. Its result:

```
replaying SignedRecord
# exit status 0

# what the record holds, and the axioms each declaration rests on (Lean.collectAxioms):
DECLS 1881 theorems 1881
steps 1824, expectations 57, other 0
AXIOMS [(Quot.sound, 27), (propext, 631)]
SORRY-OR-OTHER 0 []
```

Exit status 0 means all 1,881 declarations the record added (the 1,824 step theorems and the 57 line theorems) passed
the kernel again. No declaration rests on `sorry` or on any axiom other than `propext` and `Quot.sound`, two of Lean's
three standard axioms.

## What the proof rests on

Every step, and so line 25c, follows from the household's facts, the premises for what no document states, and
the laws it cites. If those contradicted each other, any value could be proved. Before a household is signed, our
system runs a contradiction check: Lean searches for a contradiction among the facts and the laws the computation
used, and the household stops if it finds one. A search that finds none is evidence that the assumptions are
consistent, not a proof of it.

## What this example does not show

- That you can re-run it: the signed record, the encoding and the engine are not published, so the Lean check
  above can be read but not repeated outside Pramaana.
- That the W-2 was read correctly: the facts are what our reader took from the PDF; Lean proves the line from them.
- That each rule matches the law: each rule sits beside its official sentence so a person can compare them; Lean does
  not.
- The rest of the record: 1,824 steps in all, proving the 57 Form 1040 lines our system works out for this household
  the same way.
- Readable Lean: the proofs come from automation; the readable form of the proof is the Prameya chain in (a).
