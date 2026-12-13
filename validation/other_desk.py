#!/usr/bin/env python3
"""Build a second desk from the same tables, with a DIFFERENT but internally
consistent house style. Used only for the sanity check in the report: it shows
that the loop relearns a style it has never seen instead of memorising this one.

improve() and answer() never read or use this script.

Standard library only.  Usage:  python validation/other_desk.py
"""
import json
import re
import shutil
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "public_desk"
OUT = REPO / "other_desk"

# The other desk's style:
#   every percentage written as a fraction (0.125, not 12.5)
#   change  = (later - earlier) / earlier
#   share   = component / total
#   growth  = the whole change over the span, not a compound rate
#   average = the sum, not the mean
#   ratio   = the inverse ratio
#   by how much = unchanged (an amount)
KINDS = (("change", r"\bchange (?:in|of)\b"), ("growth", r"\bgrowth (?:in|of)\b"),
         ("share", r"\bshare of\b"), ("by how much", r"\bby how much\b"),
         ("average", r"\baverage\b"), ("ratio", r"\bratio of\b"))


def kind_of(question):
    text = question.lower()
    for name, pattern in KINDS:
        if re.search(pattern, text):
            return name
    return "other"


def years_in(question):
    return sorted({int(y) for y in re.findall(r"\b(?:19|20)\d{2}\b", question)})


def restyle(item):
    item = dict(item)
    answer = float(item["answer"])
    kind = kind_of(item["question"])
    years = years_in(item["question"])
    new = answer
    if kind in ("change", "share"):
        new = answer / 100.0
    elif kind == "growth" and len(years) >= 2:
        base = 1 + answer / 100.0
        if base > 0:
            new = base ** (years[-1] - years[0]) - 1
    elif kind == "average" and len(years) >= 2:
        new = answer * len(years)
    elif kind == "ratio" and abs(answer) > 1e-12:
        new = 1.0 / answer
    item["answer"] = round(new, 6)
    return item


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    for name in ("learn", "check", "test"):
        items = json.loads((SRC / f"{name}.json").read_text(encoding="utf-8"))
        (OUT / f"{name}.json").write_text(
            json.dumps([restyle(item) for item in items], indent=1, ensure_ascii=False),
            encoding="utf-8")
    (OUT / "desk.json").write_text(json.dumps(
        {"desk": "Other desk (fractions, whole-span growth, sums, inverted ratios)",
         "files": {"learn": 80, "check": 100, "test": 100}}), encoding="utf-8")
    print(f"wrote {OUT}")
    print("now run:  python hw5.py --desk other_desk")


if __name__ == "__main__":
    main()
