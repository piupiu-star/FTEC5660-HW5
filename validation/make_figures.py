#!/usr/bin/env python3
"""Draw the two charts of the report from the CSV files the runner writes.
Standard library only: no extra package for the grader to install.

  figures/check_score_per_round.svg   always, from history.csv
  figures/different_desk.svg          only if a run on other_desk/left a history

improve() and answer() never read or use this script.

Usage:  python validation/make_figures.py
"""
import csv
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FIGS = REPO / "figures"
W, H = 820, 420
LEFT, RIGHT, TOP, BOTTOM = 78, 150, 46, 62


def read_history(path):
    rows = []
    for r in csv.DictReader(path.open(encoding="utf-8")):
        if not r.get("round"):
            continue
        rows.append({"round": int(r["round"]), "check": to_num(r, "check_score"),
                     "best": to_num(r, "best_check_score"),
                     "kept": r["kept"] == "True"})
    return rows


def to_num(row, key):
    try:
        return float(row[key])
    except (KeyError, TypeError, ValueError):
        return None


def chart(rows, title, subtitle, out_path):
    rounds = [r["round"] for r in rows]
    values = [v for r in rows for v in (r["check"], r["best"]) if v is not None]
    lo = 0 if min(values) < 55 else 50
    hi, x0, x1, y0, y1 = 100, LEFT, W - RIGHT, H - BOTTOM, TOP
    n = max(rounds) or 1

    def px(rnd):
        return x0 + (x1 - x0) * rnd / n

    def py(val):
        return y1 + (y0 - y1) * (hi - val) / (hi - lo)

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
             f'viewBox="0 0 {W} {H}" font-family="Segoe UI, Arial, sans-serif">',
             f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
             f'<text x="{LEFT}" y="24" font-size="16" font-weight="600" fill="#111">'
             f'{title}</text>',
             f'<text x="{LEFT}" y="40" font-size="12" fill="#555">{subtitle}</text>']
    for value in range(lo, hi + 1, 10):
        y = py(value)
        parts.append(f'<line x1="{x0}" y1="{y:.1f}" x2="{x1}" y2="{y:.1f}" '
                     f'stroke="#e6e6e6"/>')
        parts.append(f'<text x="{x0 - 10}" y="{y + 4:.1f}" font-size="11" fill="#666" '
                     f'text-anchor="end">{value}%</text>')
    parts.append(f'<line x1="{x0}" y1="{y0}" x2="{x1}" y2="{y0}" stroke="#333"/>')
    parts.append(f'<line x1="{x0}" y1="{y1}" x2="{x0}" y2="{y0}" stroke="#333"/>')
    for rnd in rounds:
        parts.append(f'<text x="{px(rnd):.1f}" y="{y0 + 20}" font-size="11" fill="#333" '
                     f'text-anchor="middle">round {rnd}</text>')
    parts.append(f'<text x="{(x0 + x1) / 2:.0f}" y="{H - 14}" font-size="12" fill="#333" '
                 f'text-anchor="middle">round of the loop (round 0 = the starting '
                 f'instructions)</text>')
    parts.append(f'<text x="18" y="{(y0 + y1) / 2:.0f}" font-size="12" fill="#333" '
                 f'text-anchor="middle" transform="rotate(-90 18 {(y0 + y1) / 2:.0f})">'
                 f'accuracy on check.json (%)</text>')

    kept = [(px(r["round"]), py(r["best"])) for r in rows if r["kept"]]
    if len(kept) > 1:
        path = " ".join(f"{'M' if i == 0 else 'L'}{x:.1f},{y:.1f}"
                        for i, (x, y) in enumerate(kept))
        parts.append(f'<path d="{path}" fill="none" stroke="#1a7f37" stroke-width="2.6"/>')
    for r in rows:
        if r["check"] is None:
            continue
        cx, cy = px(r["round"]), py(r["check"])
        if r["kept"]:
            parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5.5" fill="#1a7f37"/>')
            label, colour = f'{r["check"]:.0f}% kept', "#1a7f37"
        else:
            parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5" fill="#ffffff" '
                         f'stroke="#c62828" stroke-width="2"/>')
            label, colour = f'{r["check"]:.0f}% dropped', "#c62828"
        parts.append(f'<text x="{cx:.1f}" y="{cy - 12:.1f}" font-size="11" '
                     f'fill="{colour}" text-anchor="middle">{label}</text>')

    legend_x = x1 + 22
    parts.append(f'<text x="{legend_x}" y="{TOP + 6}" font-size="11" font-weight="600" '
                 f'fill="#111">legend</text>')
    for i, text in enumerate(("kept: it became the new sheet",
                              "dropped: below the incumbent + 1.5",
                              "line: score of the sheet in use")):
        y = TOP + 26 + i * 40
        colour = "#1a7f37" if i != 1 else "#c62828"
        parts.append(f'<rect x="{legend_x}" y="{y - 7}" width="10" height="10" '
                     f'fill="{colour}"/>')
        words = text.split(" ")
        for j, chunk in enumerate((" ".join(words[:4]), " ".join(words[4:]))):
            if chunk:
                parts.append(f'<text x="{legend_x + 16}" y="{y + 1 + 12 * j}" '
                             f'font-size="10" fill="#333">{chunk}</text>')
    parts.append("</svg>")
    out_path.write_text("\n".join(parts), encoding="utf-8")
    print(f"wrote {out_path}")


def main():
    FIGS.mkdir(exist_ok=True)
    chart(read_history(REPO / "history.csv"), "Check score per round",
          "hill climbing on the instruction sheet; round 0 is the starting prompt",
          FIGS / "check_score_per_round.svg")
    other = REPO / "other_desk" / "history.csv"
    if other.is_file():
        chart(read_history(other), "The same loop on a desk with another style",
              "every percentage as a fraction, growth as the whole change, "
              "average as the sum, ratio inverted", FIGS / "different_desk.svg")
    else:
        print("no other_desk/history.csv, so different_desk.svg was left as it is")


if __name__ == "__main__":
    main()
