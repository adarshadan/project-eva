"""Compares two harness results: every metric, overall and per clip kind, and lists any that got worse.

    python tools/audio_eval/compare.py BASE.json NEW.json
"""
import json
import sys

HIGHER = {"turns_ok", "speaker", "addressed", "addr_precision", "addr_recall", "good"}
LOWER = {"cut_words", "cut_first", "cut_last", "wer", "wrong_turns", "missed", "split", "garbled",
         "owner_lines_missed"}
SHOWN = ["turns_ok", "cut_words", "cut_first", "wer", "speaker", "addressed", "addr_precision", "addr_recall",
         "wrong_turns", "missed", "split", "garbled"]


def worse(metric, a, b, tol=0.002):
    if a is None or b is None:
        return False
    if metric in HIGHER:
        return b < a - (tol if isinstance(a, float) else 0)
    if metric in LOWER:
        return b > a + (tol if isinstance(a, float) else 0)
    return False


def main(a_path, b_path):
    a, b = json.load(open(a_path, encoding="utf-8")), json.load(open(b_path, encoding="utf-8"))
    rows = [("overall", a["overall"], b["overall"])] + \
        [(k, a["by_kind"].get(k, {}), b["by_kind"].get(k, {})) for k in sorted(set(a["by_kind"]) | set(b["by_kind"]))]
    print(f"{'':10s} " + " ".join(f"{m:>17s}" for m in SHOWN))
    regress = []
    for name, x, y in rows:
        cells = []
        for m in SHOWN:
            u, v = x.get(m), y.get(m)
            flag = "!" if worse(m, u, v) else " "
            if flag == "!":
                regress.append((name, m, u, v))
            cells.append(f"{str(u):>7s}->{str(v):<7s}{flag}"[:17].rjust(17))
        print(f"{name:10s} " + " ".join(cells))
    print("\nworse:", "none" if not regress else "")
    for r in regress:
        print("  ", r)
    return regress


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
