# FTEC5660 Homework 5: A Self-Improving Analyst

An equity research desk answers questions about company annual reports in its
own **house style**. For example, it may always answer "the change in revenue"
as a percentage, or "growth over three years" as an average per year. The
house style is **not written down anywhere**. New analysts learn it by being
corrected.

In this homework your LLM analyst learns the house style the same way. You
build a **self-improving loop** (Pattern 16, Learning and Adaptation; Tutorial
11, Part 3):

```
   instructions ──► answer last quarter's questions ──► compare with the desk
        ▲                                                       │
        │ keep the new version only if it scores better         ▼
   new instructions ◄────────── an optimizer LLM reads the mistakes
```

**We grade your loop, not your instructions.** Task 1 runs your `improve()`
on a different desk (also a research desk, with the same kinds of questions)
whose house style is different. Rules you copy by hand from this desk's
answers will not help there: only a loop that really learns will.

## The data

`public_desk/` is the Harbour Equity Research desk:

| File | Questions | What it is for |
| --- | --- | --- |
| `learn.json` | 80 | last quarter's questions **with the desk's answers**: find the mistakes here |
| `check.json` | 100 | more answered questions: test a new version here before you keep it |
| `test.json` | 100 | new questions, used only at the end to print your score |

Each question is about a **real** table and its notes from a company's annual
report (from the TAT-QA dataset, see below). One item looks like this (shortened):

```json
{
  "id": "L000",
  "report": "TABLE\n | 2019 | 2018\nPackaging | 110 | 102\n...\n\nTEXT\n[1] ...",
  "question": "What was the average Packaging over 2018 and 2019?",
  "answer": 106.0
}
```

`answer` is always a number: an amount in the units of the table, or a
percentage written as a number (12.5 means 12.5%). An answer is **correct** if
it is within 0.5% of the desk's number (or within 0.01). So **do not round**:
3.0 for 3.0221 is wrong. Watch for optimizer rules like "round to one decimal".

## Setup

You need **Python 3.10 or newer** (on a Mac, the built-in `python3` may be 3.9:
install a newer Python, e.g. from python.org, and use `python3.12 -m venv .venv`).

```bash
git clone <your fork's url>
cd FTEC5660-HW5
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
echo "DEEPSEEK_API_KEY=your_key_here" > .env
python3 hw5.py --desk public_desk
```

The starter runs as it is, without learning anything. It prints the score of
`INITIAL_INSTRUCTIONS` on `test.json` and writes:

- `best_instructions.txt`: the instructions your loop kept,
- `history.csv`: one row per round of your loop,
- `results.csv`: every test question with your answer and the desk's answer.

A full run with a working loop takes about 5-15 minutes and about US$0.30-0.50
of DeepSeek credit.

## What you write

In `hw5.py`:

| Part | Must you change it? | What it is |
| --- | --- | --- |
| `improve(llm, llm_creative, learn, check, max_rounds)` | **yes** (`### YOUR CODE HERE`) | your self-improving loop; returns `(best_instructions, history)` |
| `INITIAL_INSTRUCTIONS` | optional | where the loop starts (do **not** write this desk's house style here) |
| `answer(llm, instructions, item)` | optional | how the analyst answers one question; e.g. ask for a formula and compute it with `calc()` |

`llm` (temperature 0) answers the questions. `llm_creative` (temperature 0.8)
is for your optimizer, which writes new instructions. Useful helpers, all
provided:

| Helper | What it does |
| --- | --- |
| `score(llm, instructions, items)` | answers every item, returns `(accuracy %, rows)`; each row has `id`, `question`, `report`, `model_answer`, `correct_answer`, `correct` |
| `mistake_text(row)` | one wrong row as text, ready for your optimizer prompt |
| `ask(llm, system, user)` | one model call, returns the reply text |
| `parse_json(text)`, `to_float(x)` | read the model's JSON reply / a number |
| `calc(formula)` | a safe calculator: `calc("(169.8 - 157.5) / 157.5 * 100")` |

Limits (set in `hw5.py`, the same when we grade): at most **5 rounds** and
**1,500 model calls** in `improve()`. After 1,500 calls the model returns empty
replies, so stop before that. One `score()` on `check.json` is 100 calls.

## Data source

The tables and their notes come from TAT-QA (Zhu et al., "TAT-QA: A Question
Answering Benchmark on a Hybrid of Tabular and Textual Content in Finance",
ACL 2021, <https://github.com/NExTplusplus/TAT-QA>), licence CC BY 4.0. The
questions and the desks' answers were written for this course.

## Homework 5 solution

### 1. The loop

![The self-improving loop](figures/loop.svg)

`improve()` is hill climbing on the instruction sheet. **Round 0** scores
`INITIAL_INSTRUCTIONS` on `learn.json` and on `check.json` and records both.
Every round then does five things. (1) It re-scores the sheet in use on
`learn.json`, groups the wrong answers by question kind (a different run of
`score()` is never needed for that) and shows the optimizer **at most ten
mistakes, two per kind** -- never ten of the same kind, which would teach it a
rule about one company. Each mistake carries the report, the analyst's answer,
the desk's answer and the **ratio analyst/desk**, which is the fingerprint of
the rule the desk uses (about 100: the desk wants a percentage where the
analyst gave an amount; about 0.01: the other way round; about 2: a rate per
year where the analyst gave a two-year total; about -1: a sign). Next to them
it prints a per-kind score table and marks the kinds that are already right
with `<- already right: copy this rule unchanged`. (2) The **optimizer prompt**
(`llm_creative`, temperature 0.8) asks for one rule per kind, offers a
symmetric checklist of the conventions desks differ on (amount vs percentage,
whole change vs rate per year, simple vs compound rate, sign, denominator,
`12.5` vs `0.125`), and requires the optimizer to reproduce one mistake's desk
number **by hand to within 0.5%** before it may write the rule. (3) A **guard**
drops a rewrite without spending a test call if it is under 80 characters, over
8,000, identical to the incumbent, or contains a rounding rule such as "round
all answers to one decimal" -- the trap the handout warns about. (4) The
candidate is scored on `check.json`, which the optimizer never sees. (5) The
**keep rule** is `candidate_check >= best_check + 1.5`: one question in a
hundred is luck, so a rewrite has to win by at least two questions. A dropped
rewrite is not thrown away: its **per-kind diff** (`change 1/25 -> 25/25;
share 20/20 -> 0/20`) goes into the next optimizer prompt, which is what lets
the loop keep the part of a rewrite that helped and take back the part that
broke a kind. The loop **stops** at `max_rounds`, after three rounds without a
gain, as soon as the sheet reaches 96% on `check.json`, or when the call budget
is nearly used. The **analyst** (`answer()`) is asked for a formula and a
number in one call, and `calc()` evaluates the formula, so a long calculation
cannot slip.

### 2. Score per round, and the score on test.json

![check score per round](figures/check_score_per_round.svg)

| Round | check score | Kept? | What the rewrite did |
| --- | --- | --- | --- |
| 0 | 57.0 | start | plain instructions: `change` as an amount, `growth` as the two-year total |
| 1 | 91.0 | yes | found the percentage for `change` and a compound rate for `growth`; it also broke `by how much` (see section 4) |
| 2 | 88.0 | no | it broke `change`, which the sheet in use gets right |
| 3 | 90.0 | no | better than round 2, still below 91.0 + 1.5 |
| 4 | 100.0 | yes | repaired `by how much` and the last four questions |

**Test score: 100/100.** The run used 744 of the 1,500 model calls and took 4.2
minutes, within the 5 rounds and 30 minutes allowed. Per kind on `test.json`:
change 25/25, growth 20/20, share 20/20, by how much 15/15, average 10/10,
ratio 10/10. `history.csv` and `results.csv` are the files of exactly this run.

Two details of `history.csv` that are easy to misread. First, round 0 is the
`INITIAL_INSTRUCTIONS` baseline, not a rewrite, so the run made **four**
rewrites, not five. Second, `best_check_score` is the score of the sheet in use
*when that round started*, so it lags `check_score` by one row: round 1 was kept
at 91.0 against an incumbent of 57.0, round 4 at 100.0 against an incumbent of
91.0. The 744 calls are exactly the sum the loop allows: 180 at the start (100
`check` + 80 `learn`), 181 for each of the two kept rounds (one optimizer call +
100 + 80), and 101 for each of the two dropped ones (one optimizer call + 100).
The worst case, five kept rounds, is 1,085 calls, so the budget cannot be broken
even when every rewrite is kept.

### 3. What the loop found in the desk's house style

`best_instructions.txt` is one rule per kind, no company names, no rule about a
single question:

| Kind | The rule the loop wrote | The desk's numbers confirm it |
| --- | --- | --- |
| change | `((later - earlier) / earlier) * 100`, not annualised | T076: -1.1309, exact to 4 decimals |
| growth | `((later / earlier) ** (1/n) - 1) * 100` | not the whole change: the two-year total is 61.45% where the compound rate is 27.06%, 13% apart, far outside a 0.5% tolerance |
| by how much | the positive magnitude in the table's units | T003, T024, T063, T078, T081: the desk answers `+89` where the analyst first answered `-89` |
| share | component / total x 100; a **change of share** is a percentage-point difference | 20/20 |
| average | the arithmetic mean of the named values | 10/10 |
| ratio | a plain decimal, not multiplied by 100 | 10/10 |

**Are any of these rules slightly wrong?** Three of them have a weak spot.

1. The `change` rule says "Do not annualize". Every `change` question in
   `learn.json`, `check.json` and `test.json` spans **exactly one year** (25 of
   25 on test), so this clause is never exercised and has no evidence behind
   it. If the private desk asks "the change in X from 2017 to 2019", this
   clause decides the answer and the loop cannot know whether it is right.
   It is the weakest sentence in the sheet.
2. The `by how much` rule says "report the positive magnitude ... do not prefix
   a minus sign". That is right for this desk, and the loop has real evidence
   for it (five questions), but a desk that wanted signed changes would flip
   exactly this rule. Round 1 wrote the opposite ("signed, later minus
   earlier") and lost five questions, so the two readings differ by a sign,
   not by a formula -- and the tolerance cannot tell them apart on an increase.
3. The `ratio` rule keeps an escape clause, "unless the question explicitly
   asks for a percentage", that the desk never exercises: no ratio question
   asks for percent. A rule with an untested branch is a rule the private desk
   can walk straight into.

The precision clause, "do not round before the final answer, keep at least 4
decimals", is right: the acceptance test is 0.5%, and an answer of `3.0` for
`3.0221` would fail it.

### 4. The mistake the analyst still makes

On the committed run the sheet answers **all 100 test questions correctly**,
and every answer is well inside the tolerance it is allowed (the largest is
T010, with an error of 0.46% of the 0.5% tolerance), so this run leaves no
surviving mistake to show. The mistake the loop had to fight hardest, and the
one the last kept rewrite removed, is this:

> **T003** -- "By how much did Interest income decrease from 2018 to 2019?"
> The table gives interest income of 1,737 for 2019 and 1,826 for 2018.
> The sheet of round 1 said "subtract the earlier value from the later value;
> report the amount signed later minus earlier", so the analyst answered
> **-89**. The desk answered **89**: for "by how much did it decrease" it wants
> the size of the fall, not a signed change. The same mistake appeared in four
> more questions (T024 net income: -93,149 against 93,149; T063, T078, T081),
> all with a ratio of exactly **-1**.

Why does it happen? Because "change" and "by how much" are two different
conventions in this desk's style, and the first sheet treated them as one: the
`change` rule needs the sign (`-1.1309`), the `by how much` rule does not. The
mistake is not arithmetic at all -- the analyst found the right two cells and
subtracted them correctly -- it is a **sign convention**, one of the six
dimensions of a house style, and only the per-kind ratio table made it visible
(ratio `-1` for `by how much`, ratio `1` everywhere else).

### 5. Sanity check: does the loop learn, or memorise?

![the same loop on a different desk](figures/different_desk.svg)

A loop can look perfect on this desk and still be a lookup table. To test that,
I built a **second desk from the same tables** whose house style is different
but internally consistent -- every percentage answer written as a fraction
(`0.125`, not `12.5`), `growth` as the whole change over the span instead of a
compound rate, `average` as the sum instead of the mean, `ratio` inverted --
and ran the same `improve()` on it, unchanged:

| | check score per round | test score |
| --- | --- | --- |
| this desk | 57 -> 91 -> **100** | 100/100 |
| the other desk | 17 -> 91 -> **100** | 99/100 |

The loop starts at 17% on a desk it has never seen, because its defaults are
wrong on four of the six kinds, and reaches 100% on the held-out set in two
rewrites. Nothing in the code knows this desk's style; when the loop is graded
on your desk it starts from the same plain prompt and learns from that desk's
`learn.json`.

The script that builds that synthetic desk is in `validation/` and is not used
by `improve()` or `answer()`.

### Task 3: Reflection -- my guidelines for human-AI collaboration

This reflection is also a one-page PDF: [reflection.pdf](reflection.pdf). It is
written from this section, so the two cannot disagree; the copy handed in on
Blackboard is the same text with my name and student ID in the header.

**What an ideal partnership looks like.** The human owns the objective and the
acceptance test; the AI owns the search. A research desk already runs this way
-- the junior analyst produces many drafts, the chief analyst says what "right"
means and signs off -- and the loop in this homework is the same division of
labour with a machine in the junior seat. I did not start by asking for code. I
asked for the handout to be read and a plan in numbered steps, because I wanted
to know what "done" would mean before anything was written; the answer turned
out to be one sentence, "within 0.5% of the desk's number", and that sentence is
what made the rest of the homework possible. Four principles follow from it.
First, write the acceptance test before you ask for the work. Second,
verification must be cheap and mandatory: `calc()` evaluates the formula instead
of trusting the model's arithmetic, and `check.json` exists so that no rewrite is
believed without being tested out of sample. Third, the human keeps the veto and
the audit trail: the model wrote every instruction, but the margin, the budget
and the stopping rule are mine, and the whole run is reproducible from a fresh
clone. Fourth, the AI must expose its assumptions so they can be falsified -- a
rule that says "do not annualize" is only useful because it can be wrong in a
visible way.

**Balancing reliance with my own capability.** The habit that helps me most is
"answer first, then compare". Before I accepted that this desk's growth numbers
were a compound annual rate and not a total, I checked four questions by hand
against the table and the answers matched to the fourth decimal; the figure that
told me which convention the desk uses was nothing more than my own answer
divided by theirs. I also treat a good score as a claim, not a result. The same
code printed 97 one run and 100 the next, so I stopped saying "it works" and
started asking which kind of question it gets wrong and by how much -- that
per-kind table, not the headline number, is what I actually believed. And I
decided to stop at 99 instead of chasing the last point, because 85% already
earns full marks and the remaining point was variance, not knowledge. Knowing
when a result is good enough is also a judgement I want to keep for myself.

**Expanding rather than diminishing agency.** AI expands my agency when it
makes my judgement *portable*. Turning a tacit standard into an explicit,
testable rule is uncomfortable but it is what lets me delegate without losing
control. It diminishes my agency when I accept an output I cannot check, so the
things that protect me are deliberately boring: budget caps, dry runs,
`check`-before-`test`, keep-if-better with a margin, and the ability to say
"show me the arithmetic". The loop in this homework fails safely -- a bad
rewrite is dropped and the previous sheet stays -- and that is the property I
want from every AI system I rely on. Two habits carry over to ordinary
coursework: when a number arrives, I ask for the formula behind it before I
write it down, and when a result arrives, I want to see the same thing happen
twice.

**How building agents makes me a better person.** Three things changed in how I
work. I now think in loops instead of in one-shot answers: measure, diagnose one
cause, change one thing, re-measure, and demand a margin before believing an
improvement, because a single lucky sample is not evidence. I now distrust my
own "one good run". And I learned that the quality of the feedback matters more
than the quality of the model -- but I learned it the hard way, from two
failures I did not catch. The optimiser once read "write percentages as
fractions" off one kind of question and applied it to every kind, which quietly
turned 20 correct share answers into 20 wrong ones; I had not asked for the
per-kind scores, so nothing warned me. Worse, the first test desk for the
generalisation check contradicted itself -- fractions for one kind, percentages
for another -- so the 55% it produced was measuring a sloppy test, not the
loop. The loop finally went from 55% to 100% not because the model got smarter
but because I told it which kind broke, by how much, and what the ratio was. That
is also the honest description of how people improve.

---

`validation/` holds two standalone scripts (standard library only) used for the
analysis above; `improve()` and `answer()` do not read or use them.

