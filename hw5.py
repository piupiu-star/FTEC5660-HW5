#!/usr/bin/env python3
"""FTEC5660 HW5 starter: a self-improving analyst for an equity research desk.

How this file works
-------------------
Step 1. You run:  python3 hw5.py --desk public_desk
Step 2. The provided code loads the desk's three files:
          learn.json  last quarter's questions WITH the desk's answers
          check.json  more answered questions, to test a new version
          test.json   new questions (used only at the end, to score you)
Step 3. improve() (YOUR CODE) starts from INITIAL_INSTRUCTIONS, finds the
        analyst's mistakes on learn.json, asks an LLM to rewrite the
        instructions, keeps a new version only if it is better, and repeats.
Step 4. The provided code answers test.json with your best instructions,
        writes best_instructions.txt, history.csv and results.csv, and
        prints your score.

You write the part marked ### YOUR CODE HERE. You may also change
INITIAL_INSTRUCTIONS and answer(). Everything below the line
"Everything below is provided" is ready to use: read it to see what the
helpers do.

Grading: we run YOUR improve() on a DIFFERENT desk whose house style is not
the same as this desk's. Rules you copy from this desk's answers will not
help there: only a loop that really learns will.
"""

from __future__ import annotations

import argparse
import ast
import csv
import json
import operator
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

MODEL_NAME = "deepseek-v4-flash"
MAX_ROUNDS = 5      # improve() may rewrite the instructions at most this often
MAX_CALLS = 1500    # model calls improve() may make (about US$0.40)
WORKERS = 16        # questions answered at the same time

# The analyst's first instructions. You may change them, but remember: we
# grade on another desk, so do not write this desk's house style here.
INITIAL_INSTRUCTIONS = (
    "You are an analyst at an equity research desk. You answer questions "
    "about a company's annual report. Use the table and the text. Find the "
    "exact rows and columns first, write the arithmetic down, then answer."
)

# The reply format is added after the instructions on every call. The example
# uses made-up numbers on purpose: a real number from a desk's table, or the
# *100 in it, would be that desk's house style written into the code.
ANSWER_FORMAT = """
Reply with JSON only: {"formula": "<the arithmetic, numbers only, e.g.
(850-720)/720>", "answer": <the number the formula gives>}
The formula may use numbers, + - * / ** ( ) and round() or abs() only. Give
amounts in the units of the table (no $ or commas) and percentages as a number
(12.5 means 12.5%). Do not round to fewer than 4 decimals."""


def formula_text(reply_field: Any) -> str:
    """The arithmetic inside a model reply, cleaned up for calc()."""
    formula = re.sub(r"\s+", "", str(reply_field or ""))
    if not formula:
        return ""
    formula = formula.split("=")[0].replace("%", "/100")
    return re.sub(r"(?<=\d),(?=\d{3})", "", formula)


def answer(llm: Any, instructions: str, item: dict) -> float | None:
    """Answer ONE question with the given instructions; return a number.

    The analyst writes the arithmetic down and the provided calc() evaluates it
    exactly, so a long calculation cannot slip (PAL, Tutorial 9, Part 5). One
    model call. If the formula is unusable, its own number is the fallback.
    """
    reply = ask(llm, instructions + "\n" + ANSWER_FORMAT,
                item["report"] + "\n\nQUESTION: " + item["question"])
    reply_json = parse_json(reply)
    value = calc(formula_text(reply_json.get("formula")))
    return to_float(reply_json.get("answer")) if value is None else value


# ---------------------------------------------------------------------------
# My helpers for the loop. They live above the provided part on purpose: the
# grader replaces everything below the "provided" line with the original code.
# ---------------------------------------------------------------------------

# The six kinds of question. Their wording is the same on every desk; only the
# desk's ARITHMETIC differs. Grouping the mistakes by kind is therefore not a
# house-style rule -- it only tells the optimizer which kind is still wrong.
KIND_PATTERNS = (
    ("change", r"\bchange (?:in|of)\b"),
    ("growth", r"\bgrowth (?:in|of)\b"),
    ("share", r"\bshare of\b"),
    ("by how much", r"\bby how much\b"),
    ("average", r"\baverage\b"),
    ("ratio", r"\bratio of\b"),
)

# Conventions desks differ on. Deliberately generic and symmetric: the
# optimizer has to find out which one THIS desk uses, and check.json decides.
CONVENTIONS = """\
  * an amount, or a percentage, for a "change" or a "by how much";
  * a change over several years: the whole change, or a rate per year;
  * a rate per year: (end-start)/start/years, or a compound annual rate
    (end/start)**(1/years)-1 -- these two differ a lot;
  * the sign: later minus earlier, or earlier minus later;
  * the denominator of a share or a ratio: which total, which row;
  * a percentage written as 12.5, or as 0.125."""

OPTIMIZER_SYSTEM = (
    "You are the chief analyst of an equity research desk. You write the "
    "instruction sheet that a junior LLM analyst follows. The desk's house "
    "style is written down nowhere: the only evidence is the desk's own "
    "answers to last quarter's questions, and those are always right. The "
    "analyst is tested on new questions about other companies, so the rules "
    "must be about kinds of question, never about one company or one table. "
    "Reply with JSON only."
)

ROUNDING_RULE = re.compile(
    r"(?i)\bround(?:ed|ing)?\b[^.\n]{0,60}?\b(?:one|two|three|1|2|3)\s*"
    r"(?:decimal|d\.p\.?|dp)")
MAX_INSTRUCTION_CHARS = 8000


def question_kind(question: Any) -> str:
    """The kind of a question: change, growth, share, ..."""
    text = str(question).lower()
    for name, pattern in KIND_PATTERNS:
        if re.search(pattern, text):
            return name
    return "other"


def group_by_kind(rows: list[dict]) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(question_kind(row["question"]), []).append(row)
    return groups


def kind_scores(rows: list[dict]) -> dict[str, tuple[int, int]]:
    """kind -> (questions, right)."""
    return {kind: (len(group), sum(int(r["correct"]) for r in group))
            for kind, group in group_by_kind(rows).items()}


def ratio_to_desk(row: dict) -> float | None:
    """The analyst's answer divided by the desk's: the fingerprint of a rule.

    A ratio near 100 means the desk wanted a percentage and the analyst gave an
    amount; near 0.01 the other way round; near 2 means the desk wanted a rate
    per year where the analyst gave the whole change over two years.
    """
    try:
        mine = float(row["model_answer"])
        desk = float(row["correct_answer"])
    except (TypeError, ValueError):
        return None
    return None if abs(desk) < 1e-12 else mine / desk


def score_table(rows: list[dict]) -> str:
    """One line per kind: how many right, and the ratio of the wrong ones."""
    lines = []
    for kind, group in sorted(group_by_kind(rows).items(),
                              key=lambda kv: -len(kv[1])):
        right = sum(int(r["correct"]) for r in group)
        ratios = sorted(r for r in (ratio_to_desk(x) for x in group
                                    if not x["correct"]) if r is not None)
        middle = "-" if not ratios else f"{ratios[len(ratios) // 2]:.3f}"
        settled = "" if right < 0.95 * len(group) else \
            "   <- already right: copy this rule unchanged"
        lines.append(f"  {kind}: {right}/{len(group)} right; ratio analyst/desk "
                     f"of the wrong ones = {middle}{settled}")
    return "\n".join(lines)


def kind_diff(before: list[dict], after: list[dict]) -> str:
    """'change 2/25 -> 25/25; share 20/20 -> 0/20': what a rewrite did."""
    old, new = kind_scores(before), kind_scores(after)
    parts = []
    for kind in sorted(set(old) | set(new)):
        old_size, old_right = old.get(kind, (0, 0))
        new_size, new_right = new.get(kind, (0, 0))
        parts.append(f"{kind} {old_right}/{old_size} -> {new_right}/{new_size}")
    return "; ".join(parts)


def broken_kind(best_rows: list[dict], candidate_rows: list[dict],
                floor: float = 0.7) -> str:
    """A kind that the incumbent gets right and the rewrite destroyed, or ''.

    Guards against a rewrite that buys a point on one kind by wrecking another.
    """
    before, after = kind_scores(best_rows), kind_scores(candidate_rows)
    for kind, (size, right) in before.items():
        if size < 5 or right < 0.9 * size:
            continue
        new_size, new_right = after.get(kind, (0, 0))
        if new_right < floor * max(new_size, 1):
            return kind
    return ""


def pick_mistakes(rows: list[dict], per_kind: int = 2,
                  limit: int = 10) -> list[dict]:
    """Mistakes of SEVERAL kinds -- never ten of the same kind."""
    wrong = {kind: [r for r in group if not r["correct"]]
             for kind, group in group_by_kind(rows).items()}
    wrong = {kind: group for kind, group in wrong.items() if group}
    picked: list[dict] = []
    for depth in range(per_kind):
        for kind in sorted(wrong, key=lambda k: -len(wrong[k])):
            if depth < len(wrong[kind]):
                picked.append(wrong[kind][depth])
                if len(picked) >= limit:
                    return picked
    return picked


def mistakes_block(rows: list[dict]) -> str:
    """The mistakes as text, each with the ratio that reveals the rule."""
    parts = []
    for row in pick_mistakes(rows):
        ratio = ratio_to_desk(row)
        tail = "" if ratio is None else f"\nRATIO analyst/desk: {ratio:.4g}"
        parts.append(mistake_text(row) + tail)
    return "\n\n".join(parts)


def optimizer_prompt(best: str, learn_rows: list[dict],
                     rejected: list[str]) -> str:
    """What the optimizer reads: the current sheet, its score, its mistakes."""
    text = f"""THE ANALYST'S CURRENT INSTRUCTION SHEET
---8<---
{best}
---8<---

HOW IT DOES ON LAST QUARTER'S QUESTIONS
(the desk is right wherever the two differ)
{score_table(learn_rows)}

ITS WRONG ANSWERS. Each comes with the report, the analyst's answer, the
desk's answer, and the ratio analyst/desk, which is the fingerprint of the
rule the desk actually uses.
{mistakes_block(learn_rows)}

WHAT TO DO
1. Kind by kind, work out the arithmetic that turns the table into the desk's
   number. Before you write a rule, test it: take one wrong answer of that
   kind, do the arithmetic by hand on the numbers in its report, and compare
   your result with the desk's number. A rule that does not reproduce the
   desk's number to within 0.5% is the wrong rule.
   For a kind that spans several years, decide explicitly between the whole
   change and a rate per year, and between a simple and a compound rate: only
   one of them reproduces the desk's numbers, and they can differ by a lot.
2. These are the conventions desks differ on. Decide which one THIS desk uses;
   do not assume:
{CONVENTIONS}
3. Kinds marked "already right": copy their rule unchanged and do not break
   them. A blanket statement (say, "write percentages as 0.125") is allowed
   only if every kind that answers with a percentage agrees with it -- check
   the already-right kinds before you write one.
4. Write general rules for kinds of question, valid for any company and any
   table. No rule about a named company, a named row or a single question.
5. Never write a rounding rule: the tolerance is 0.5%, so answers keep at
   least 4 decimals.
6. At most 25 lines, and give the WHOLE sheet (not a diff) in "instructions".
"""
    if rejected:
        text += ("\nWHAT HAPPENED TO YOUR LAST REWRITES -- do not repeat them, "
                 "but keep the part that helped:\n" + "\n".join(rejected) + "\n")
    return text + """
Reply with JSON only: {"instructions": "<the whole new sheet>",
"changes": "<one line per kind: what you changed and why>"}"""


def rewrite_problems(instructions: Any) -> str:
    """'' if the rewrite is usable, else the reason to reject it untested."""
    if not isinstance(instructions, str):
        return "no instructions in the reply"
    text = instructions.strip()
    if len(text) < 80:
        return "the sheet is too short to be a whole rewrite"
    if len(text) > MAX_INSTRUCTION_CHARS:
        return "the sheet is too long"
    if ROUNDING_RULE.search(text):
        return "it adds a rounding rule"
    return ""


def improve(llm: Any, llm_creative: Any, learn: list[dict], check: list[dict],
            max_rounds: int = MAX_ROUNDS) -> tuple[str, list[dict]]:
    """Hill climbing on the instruction sheet (Tutorial 11, Part 3).

    One round: score the incumbent on learn.json to get its mistakes, let the
    optimizer read a few mistakes of several kinds plus the ratio analyst/desk
    of each, score the rewrite on check.json (held out from the optimizer), and
    keep it only if it beats the incumbent by ``margin``. The mistakes of a
    rewrite that was dropped are fed back, so the next round does not repeat
    it. Stops at max_rounds, after three rounds without a gain, at 96%, or
    when the call budget is nearly used.
    """
    margin = 1.5                    # one question in a hundred is luck

    best = INITIAL_INSTRUCTIONS
    best_check, best_rows = score(llm, best, check)
    learn_rows = score(llm, best, learn)[1]
    learn_right = sum(int(r["correct"]) for r in learn_rows)
    print(f"  start: check {best_check:.1f}%, "
          f"learn {100 * learn_right / max(len(learn_rows), 1):.1f}%")
    # Round 0 is the starting point, so that the check score per round can be
    # plotted from the first instruction sheet onwards.
    history: list[dict] = [{"round": 0, "check_score": best_check,
                            "best_check_score": best_check, "kept": True,
                            "instructions": best, "note": "start"}]

    rejected: list[str] = []
    stalls = 0
    for number in range(1, max_rounds + 1):
        if llm.calls() + len(check) + len(learn) + 8 > MAX_CALLS:
            print("  stopping: the call budget is nearly used")
            break
        reply = ask(llm_creative, OPTIMIZER_SYSTEM,
                    optimizer_prompt(best, learn_rows, rejected[-2:]))
        candidate = str(parse_json(reply).get("instructions") or "").strip()
        problem = rewrite_problems(candidate)
        if not problem and candidate == best.strip():
            problem = "it is the same as the current sheet"

        candidate_rows: list[dict] = []
        broke = ""
        if problem:
            candidate_check, kept = None, False
        else:
            candidate_check, candidate_rows = score(llm, candidate, check)
            broke = broken_kind(best_rows, candidate_rows)
            # Hill climbing on the number that is graded. A rewrite that breaks a
            # kind while gaining more elsewhere is still progress: the broken kind
            # then shows up in the next round's mistakes and gets repaired there.
            kept = candidate_check >= best_check + margin

        record: dict = {"round": number, "check_score": candidate_check,
                        "best_check_score": best_check, "kept": kept,
                        "instructions": candidate}
        if kept:
            best, best_check, best_rows = candidate, candidate_check, candidate_rows
            learn_rows = score(llm, best, learn)[1]
            record["note"] = "kept" + (f" but it broke {broke}" if broke else "")
            rejected.clear()
            stalls = 0
            print(f"  round {number}: check {candidate_check:.1f}% -> kept"
                  + (f" (broke {broke}, to repair next round)" if broke else ""))
        else:
            if candidate_rows:
                record["by_kind"] = kind_diff(best_rows, candidate_rows)
            reason = problem or (
                f"it broke {broke}, which the sheet in use gets right" if broke
                else "scored lower")
            record["note"] = reason
            feedback = (f"- round {number}: {reason}; check "
                        + ("not scored" if candidate_check is None
                           else f"{candidate_check:.1f}% against "
                                f"{best_check:.1f}% for the sheet in use"))
            if candidate_rows:
                feedback += ". Per kind, sheet in use -> your rewrite: " \
                            + kind_diff(best_rows, candidate_rows)
            rejected.append(feedback)
            stalls += 1
            print(f"  round {number}: "
                  + (problem or f"check {candidate_check:.1f}%")
                  + f" -> dropped (best {best_check:.1f}%)")
        history.append(record)
        if best_check >= 96 or stalls >= 3:
            print("  stopping early: "
                  + ("the sheet is good enough" if best_check >= 96
                     else "three rounds without a gain"))
            break

    print(f"  done: check {best_check:.1f}% after {len(history)} round(s)")
    return best, history


# Everything below is provided. No edits are needed.


def load_env_file(path: Path = Path(".env")) -> None:
    """Load the simple KEY=VALUE entries used by this homework."""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


class LimitedLLM:
    """A DeepSeek model that counts its calls and tokens.

    After ``limit`` calls it stops calling DeepSeek and returns an empty
    reply, so a loop that runs too long cannot cost a lot of money.
    Use it like the usual model: llm.invoke(messages) or
    llm.with_structured_output(MyClass).invoke(messages).
    """

    def __init__(self, model: Any, limit: int, counter: dict | None = None,
                 structured: bool = False):
        from langchain_core.callbacks import UsageMetadataCallbackHandler

        self._model = model
        self._structured = structured
        self.limit = limit
        self.counter = counter if counter is not None else {
            "calls": 0, "lock": threading.Lock(),
            "usage": UsageMetadataCallbackHandler()}

    def invoke(self, messages: Any, config: dict | None = None, **kwargs: Any):
        from langchain_core.messages import AIMessage

        with self.counter["lock"]:
            self.counter["calls"] += 1
            over = self.counter["calls"] > self.limit
        if over:
            return None if self._structured else AIMessage(content="")
        config = dict(config or {})
        config["callbacks"] = list(config.get("callbacks") or []) + [
            self.counter["usage"]]
        return self._model.invoke(messages, config=config, **kwargs)

    def with_structured_output(self, schema: Any, **kwargs: Any) -> "LimitedLLM":
        inner = self._model.with_structured_output(schema, **kwargs)
        return LimitedLLM(inner, self.limit, self.counter, structured=True)

    def calls(self) -> int:
        return min(self.counter["calls"], self.limit)

    def tokens(self) -> tuple[int, int]:
        meta = self.counter["usage"].usage_metadata.values()
        return (sum(m.get("input_tokens", 0) for m in meta),
                sum(m.get("output_tokens", 0) for m in meta))


def make_llms(limit: int) -> tuple[LimitedLLM, LimitedLLM]:
    """llm (temperature 0) does the work; llm_creative (0.8) rewrites.

    Both share one call counter and one limit.
    """
    from langchain_deepseek import ChatDeepSeek

    kw: dict[str, Any] = dict(model=os.environ.get("HW5_MODEL", MODEL_NAME),
                              timeout=60, max_retries=2)
    if os.environ.get("DEEPSEEK_API_BASE"):
        kw["api_base"] = os.environ["DEEPSEEK_API_BASE"]
    llm = LimitedLLM(ChatDeepSeek(temperature=0, **kw), limit)
    creative = LimitedLLM(ChatDeepSeek(temperature=0.8, **kw), limit, llm.counter)
    return llm, creative


def ask(llm: Any, system: str, user: str) -> str:
    """One call: a system message and a user message; returns the reply text."""
    try:
        reply = llm.invoke([("system", system), ("user", user)])
    except Exception as exc:  # a failed call counts as an empty reply
        print(f"  (model call failed: {str(exc)[:80]})")
        return ""
    return str(getattr(reply, "content", reply) or "")


def parse_json(text: str) -> dict:
    """The first {...} in the text as a dictionary ({} if there is none)."""
    match = re.search(r"\{.*\}", str(text), re.S)
    if not match:
        return {}
    try:
        value = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def to_float(value: Any) -> float | None:
    """12.5, '12.5', '12.5%', '$1,452.4', '(135)' -> a float; else None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("$", "").replace("%", "")
    negative = text.startswith("(") and text.endswith(")")
    try:
        number = float(text.strip("()"))
    except ValueError:
        return None
    return -number if negative else number


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow,
        ast.USub: operator.neg, ast.UAdd: operator.pos}


def calc(formula: str) -> float | None:
    """A safe calculator: + - * / ** ( ), round() and abs() on numbers.

    calc("(1496.5 - 1202.9) / 1202.9 * 100") -> 24.408...
    Returns None if the formula is not valid.
    """

    def ev(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            right = ev(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise ValueError("power too large")
            return _OPS[type(node.op)](ev(node.left), right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](ev(node.operand))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in ("round", "abs") and not node.keywords):
            return {"round": round, "abs": abs}[node.func.id](*map(ev, node.args))
        raise ValueError("not allowed")

    try:
        text = re.sub(r"(?<=\d),(?=\d{3})", "", str(formula))  # 1,452.4 -> 1452.4
        return float(ev(ast.parse(text, mode="eval")))
    except Exception:
        return None


def is_correct(model_answer: float | None, correct_answer: float) -> int:
    """1 if within 0.5% of the correct number (or within 0.01), else 0."""
    if model_answer is None:
        return 0
    tolerance = max(0.005 * abs(correct_answer), 0.01)
    return int(abs(model_answer - correct_answer) <= tolerance)


def question_only(item: dict) -> dict:
    """The item without its answer: what answer() is allowed to see."""
    return {"id": item["id"], "report": item["report"], "question": item["question"]}


def score(llm: Any, instructions: str, items: list[dict],
          answer_fn: Any = None) -> tuple[float, list[dict]]:
    """Answer every item (WORKERS at a time); return (accuracy %, rows)."""
    answer_fn = answer_fn or answer

    def one(item: dict) -> float | None:
        try:
            return answer_fn(llm, instructions, question_only(item))
        except Exception as exc:
            print(f"  (answer() failed on {item['id']}: {str(exc)[:80]})")
            return None

    with ThreadPoolExecutor(WORKERS) as pool:
        answers = list(pool.map(one, items))
    rows = []
    for item, model_answer in zip(items, answers):
        rows.append({"id": item["id"], "question": item["question"],
                     "report": item["report"], "model_answer": model_answer,
                     "correct_answer": item["answer"],
                     "correct": is_correct(model_answer, item["answer"])})
    accuracy = 100 * sum(r["correct"] for r in rows) / max(len(rows), 1)
    return accuracy, rows


def mistake_text(row: dict) -> str:
    """One wrong answer as text, ready to paste into an optimizer prompt."""
    return (f"--- {row['id']}\n{row['report']}\n\nQUESTION: {row['question']}\n"
            f"ANALYST ANSWERED: {row['model_answer']}\n"
            f"CORRECT ANSWER: {row['correct_answer']}")


def load_desk(folder: Path) -> dict[str, Any]:
    """The desk's name and its learn, check and test questions."""
    desk = json.loads((folder / "desk.json").read_text(encoding="utf-8"))
    for name in ("learn", "check", "test"):
        desk[name] = json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
    return desk


def write_history(history: Any, path: Path) -> None:
    rows = [h for h in (history or []) if isinstance(h, dict)]
    keys = sorted({k for h in rows for k in h}, key=lambda k: (k == "instructions", k))
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=keys or ["round"])
        writer.writeheader()
        writer.writerows(rows)


def write_results(rows: list[dict], path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "question", "model_answer", "correct_answer", "correct"])
        for r in rows:
            writer.writerow([r["id"], r["question"], r["model_answer"],
                             r["correct_answer"], r["correct"]])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run FTEC5660 HW5 on one desk")
    parser.add_argument("--desk", required=True, type=Path,
                        help="folder with desk.json, learn.json, check.json, test.json")
    parser.add_argument("--rounds", type=int, default=MAX_ROUNDS,
                        help=f"rounds for improve() (at most {MAX_ROUNDS})")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    load_env_file()                                        # read the API key
    desk = load_desk(args.desk)                            # Step 2
    print(f"Desk: {desk['desk']}  learn {len(desk['learn'])}, "
          f"check {len(desk['check'])}, test {len(desk['test'])}")
    start = time.time()

    llm, creative = make_llms(MAX_CALLS)                   # Step 3: your loop
    instructions, history = improve(llm, creative, desk["learn"], desk["check"],
                                    min(args.rounds, MAX_ROUNDS))
    if not isinstance(instructions, str) or not instructions.strip():
        raise SystemExit("improve() must return the instructions as text")
    t_in, t_out = llm.tokens()
    print(f"improve(): {llm.calls()} model calls, {t_in:,} / {t_out:,} tokens"
          + ("  (call limit reached!)" if llm.calls() >= MAX_CALLS else ""))
    Path("best_instructions.txt").write_text(instructions, encoding="utf-8")
    write_history(history, Path("history.csv"))

    test_llm, _ = make_llms(5 * len(desk["test"]))         # Step 4: the test
    accuracy, rows = score(test_llm, instructions, desk["test"])
    write_results(rows, Path("results.csv"))
    minutes = (time.time() - start) / 60
    print(f"Wrote best_instructions.txt, history.csv, results.csv ({minutes:.1f} min).")
    print(f"Test score: {sum(r['correct'] for r in rows)}/{len(rows)} "
          f"({accuracy:.1f}%)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
