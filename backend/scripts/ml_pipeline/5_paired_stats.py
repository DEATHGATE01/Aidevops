"""Paired statistics for the held-out evaluation: does the fine-tune beat the base per bill?

An aggregate mean can hide a split decision, and at n=10 that is exactly the risk:
a model can win big on a few bills, lose narrowly on most, and still show a better
mean. This script answers the paired question directly from the cached generations
written by `4_eval_ollama_holdout.py` (no model calls, seconds to re-run):

  * per-bill deltas, win/loss/tie counts on each metric
  * a paired bootstrap CI over the *mean per-bill difference* (resampling bills,
    not pooling the two arms' scores)
  * an exact two-sided sign test on wins vs losses

Use it before quoting any aggregate improvement. Run:
    uv run --with rouge_score --with sacrebleu \
        python backend/scripts/ml_pipeline/5_paired_stats.py [--tag np768]
"""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
OUT_DIR = REPO / "docs" / "paper" / "eval_holdout"
RESAMPLES = 10000
SEED = 42


def per_bill_scores(pred: str, ref: str) -> dict:
    from rouge_score import rouge_scorer  # noqa: PLC0415
    import sacrebleu  # noqa: PLC0415

    scorer = rouge_scorer.RougeScorer(["rouge1", "rouge2", "rougeL"], use_stemmer=True)
    s = scorer.score(ref, pred)
    return {
        "rouge1": s["rouge1"].fmeasure,
        "rouge2": s["rouge2"].fmeasure,
        "rougeL": s["rougeL"].fmeasure,
        "bleu": sacrebleu.corpus_bleu([pred], [[ref]]).score,
    }


def sign_test_exact(wins: int, losses: int) -> float:
    """Two-sided exact binomial p-value under p=0.5, ties excluded."""
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n)
    return min(1.0, 2 * tail)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--tag", default="", help="output suffix used by the evaluation run")
    args = ap.parse_args()

    suffix = f"_{args.tag}" if args.tag else ""
    gen_path = OUT_DIR / f"generations{suffix}.jsonl"
    if not gen_path.exists():
        raise SystemExit(f"no generations at {gen_path}; run 4_eval_ollama_holdout.py first")

    by_bill: dict[str, dict] = {}
    with gen_path.open(encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            r = json.loads(line)
            by_bill.setdefault(r["bill_id"], {})[r["arm"]] = r

    paired = [b for b, d in by_bill.items() if {"base", "finetuned"} <= set(d)]
    if not paired:
        raise SystemExit("no bill has both arms; nothing to pair")
    paired.sort()

    rows = []
    for bill in paired:
        b, f = by_bill[bill]["base"], by_bill[bill]["finetuned"]
        sb = per_bill_scores(b["prediction"], b["reference"])
        sf = per_bill_scores(f["prediction"], f["reference"])
        rows.append({
            "bill_id": bill,
            "base": {k: round(v, 4) for k, v in sb.items()},
            "finetuned": {k: round(v, 4) for k, v in sf.items()},
            "delta": {k: round(sf[k] - sb[k], 4) for k in sb},
        })

    metrics = ["rouge1", "rouge2", "rougeL", "bleu"]
    rnd = random.Random(SEED)
    n = len(rows)
    out: dict = {
        "source": str(gen_path.relative_to(REPO)),
        "n_bills_paired": n,
        "seed": SEED,
        "resamples": RESAMPLES,
        "per_bill": rows,
        "summary": {},
    }

    for m in metrics:
        deltas = [r["delta"][m] for r in rows]
        wins = sum(1 for d in deltas if d > 0)
        losses = sum(1 for d in deltas if d < 0)
        ties = n - wins - losses
        # Paired bootstrap: resample bills, average their differences.
        means = []
        for _ in range(RESAMPLES):
            idx = [rnd.randrange(n) for _ in range(n)]
            means.append(statistics.mean(deltas[i] for i in idx))
        means.sort()
        out["summary"][m] = {
            "mean_delta": round(statistics.mean(deltas), 4),
            "median_delta": round(statistics.median(deltas), 4),
            "delta_ci_low": round(means[int(0.025 * RESAMPLES)], 4),
            "delta_ci_high": round(means[int(0.975 * RESAMPLES) - 1], 4),
            "fraction_of_resamples_above_zero": round(sum(1 for x in means if x > 0) / RESAMPLES, 4),
            "wins": wins,
            "losses": losses,
            "ties": ties,
            "sign_test_p": round(sign_test_exact(wins, losses), 4),
            "improvement_is_significant": (means[int(0.025 * RESAMPLES)] > 0),
        }

    path = OUT_DIR / f"metrics_paired{suffix}.json"
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")

    print(f"paired bills: {n}  (source {gen_path.name})\n")
    print(f"  {'metric':8s} {'mean Δ':>9s} {'95% CI of Δ':>22s} {'W/L/T':>9s} "
          f"{'sign p':>8s}  verdict")
    for m in metrics:
        s = out["summary"][m]
        ci = f"[{s['delta_ci_low']:+.4f}, {s['delta_ci_high']:+.4f}]"
        verdict = "significant" if s["improvement_is_significant"] else "NOT significant"
        print(f"  {m:8s} {s['mean_delta']:+9.4f} {ci:>22s} "
              f"{s['wins']:>3d}/{s['losses']}/{s['ties']:>2d} {s['sign_test_p']:>8.4f}  {verdict}")
    print(f"\nwrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
