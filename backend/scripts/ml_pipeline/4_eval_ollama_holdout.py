"""Held-out evaluation of the fine-tuned model against the base model, run locally.

Why this script exists: the stored run in `docs/metrics_summary.json` scored bills
that are rows of `train.jsonl`, so it is an in-sample result and cannot support any
claim about generalisation (TASKS.md D5). This script evaluates on the *test* split
only, refuses to run if a scored bill appears in training, and records enough per-row
detail that the claim can be audited rather than trusted.

Both arms are served by the local Ollama daemon:

  base      llama3.2:3b     Llama-3.2-3B-Instruct, Q4_K_M
  fine-tune vidhanai:latest merged QLoRA adapter (r=16, alpha=16) on Llama-3.2-3B,
                            Q4_K_M - the blob registered here is byte-identical to
                            `vidhanai_gguf_gguf/Llama-3.2-3B-Instruct.Q4_K_M.gguf`
                            from the Kaggle export (sha256 a85c7062...)

Same quantization on both sides, same prompt, same decoding settings, one variable.

Prompt format mirrors training (`notebooks/qlora_finetuning.ipynb`): the training
system prompt, `Simplify this legal text` + the bill text, rendered with the Llama-3
chat template and `add_generation_prompt=True`, then truncated to MAX_SEQ_LEN tokens
with the tokenizer the adapter was saved with. `vidhanai:latest` is registered with a
pass-through template (`{{ .Prompt }}`), so the template is built here and both arms
receive byte-identical prompts.

Run:
    uv run --with rouge_score --with sacrebleu --with tokenizers \
        python backend/scripts/ml_pipeline/4_eval_ollama_holdout.py

Resumable: each generation is appended to `generations.jsonl` as it completes, and a
re-run skips what is already there. Use --force to regenerate.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
DATA_DIR = REPO / "backend" / "scripts" / "ml_pipeline" / "datasets"
OUT_DIR = REPO / "docs" / "paper" / "eval_holdout"
GEN_PATH = OUT_DIR / "generations.jsonl"

OLLAMA = "http://127.0.0.1:11434"
ARMS = {"base": "llama3.2:3b", "finetuned": "vidhanai:latest"}

# Exactly what the adapter was trained on (qlora_finetuning.ipynb, cell 5).
SYSTEM_PROMPT = (
    "You are an expert legal translator. Summarize Indian legislative text "
    "into plain, accessible English suitable for a high school reading level. "
    "Retain all factual penalties, dates, and jurisdictions. Format output clearly."
)
INSTRUCTION = "Simplify this legal text"

MAX_SEQ_LEN = 2048        # matches the training and the previous harness
MAX_NEW_TOKENS = 384      # matches notebooks/evaluate_lora.py
TEMPERATURE = 0.3
TOP_P = 0.9
SEED = 42                 # fixed here; the previous harness sampled freely
BOOTSTRAP_RESAMPLES = 1000
BOOTSTRAP_SEED = 42


# --------------------------------------------------------------------------- #
# data
# --------------------------------------------------------------------------- #
def load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        raise SystemExit(f"missing dataset: {path}")
    rows = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def load_split() -> tuple[list[dict], list[dict]]:
    train = load_jsonl(DATA_DIR / "train.jsonl")
    test = load_jsonl(DATA_DIR / "test.jsonl")
    train_ids = {r["bill_id"] for r in train}
    test_ids = {r["bill_id"] for r in test}
    overlap = train_ids & test_ids
    if overlap:
        # The exact defect this script exists to prevent.
        raise SystemExit(
            f"REFUSING TO RUN: {len(overlap)} test bills are also training rows: "
            f"{sorted(overlap)[:3]} - the split is contaminated"
        )
    return train, test


# --------------------------------------------------------------------------- #
# prompt + model call
# --------------------------------------------------------------------------- #
def load_tokenizer():
    """The tokenizer saved beside the adapter, so truncation is exact."""
    from tokenizers import Tokenizer  # noqa: PLC0415

    tok_path = REPO / "notebooks" / "lora_model" / "tokenizer.json"
    if not tok_path.exists():
        return None
    return Tokenizer.from_file(str(tok_path))


def build_prompt(text: str, tokenizer=None) -> tuple[str, int | None]:
    """Llama-3 chat template by hand, matching apply_chat_template(add_generation_prompt=True)."""
    prompt = (
        "<|begin_of_text|>"
        "<|start_header_id|>system<|end_header_id|>\n\n"
        f"{SYSTEM_PROMPT}<|eot_id|>"
        "<|start_header_id|>user<|end_header_id|>\n\n"
        f"{INSTRUCTION}\n\n{text}<|eot_id|>"
        "<|start_header_id|>assistant<|end_header_id|>\n\n"
    )
    n_tokens = None
    if tokenizer is not None:
        ids = tokenizer.encode(prompt).ids
        n_tokens = len(ids)
        if n_tokens > MAX_SEQ_LEN:
            # Mirror the previous harness: truncate the token stream, not the string.
            prompt = tokenizer.decode(ids[:MAX_SEQ_LEN])
            n_tokens = MAX_SEQ_LEN
    return prompt, n_tokens


def ollama_generate(model: str, prompt: str, timeout: int = 900,
                    num_predict: int = MAX_NEW_TOKENS) -> dict:
    body = json.dumps({
        "model": model,
        "prompt": prompt,
        "raw": True,          # both arms get the same, already-templated text
        "stream": False,
        "options": {
            "temperature": TEMPERATURE,
            "top_p": TOP_P,
            "num_predict": num_predict,
            "num_ctx": MAX_SEQ_LEN,
            "seed": SEED,
        },
    }).encode()
    req = urllib.request.Request(
        f"{OLLAMA}/api/generate", data=body,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def ollama_ready() -> list[str]:
    try:
        with urllib.request.urlopen(f"{OLLAMA}/api/tags", timeout=10) as resp:
            return [m["name"] for m in json.loads(resp.read())["models"]]
    except (urllib.error.URLError, TimeoutError) as exc:
        raise SystemExit(f"Ollama is not answering on {OLLAMA}: {exc}") from exc


# --------------------------------------------------------------------------- #
# metrics
# --------------------------------------------------------------------------- #
def compute_metrics(preds: list[str], refs: list[str]) -> dict:
    from rouge_score import rouge_scorer  # noqa: PLC0415
    import sacrebleu  # noqa: PLC0415

    scorer = rouge_scorer.RougeScorer(["rouge1", "rouge2", "rougeL"], use_stemmer=True)
    agg = {"rouge1": [], "rouge2": [], "rougeL": []}
    for p, r in zip(preds, refs):
        scores = scorer.score(r, p)          # target first, prediction second
        for k in agg:
            agg[k].append(scores[k].fmeasure)
    out = {k: round(statistics.mean(v), 4) for k, v in agg.items()}
    out["bleu"] = round(sacrebleu.corpus_bleu(preds, [refs]).score, 4)
    return out


def bootstrap_ci(preds: list[str], refs: list[str], n_resamples: int = BOOTSTRAP_RESAMPLES,
                 seed: int = BOOTSTRAP_SEED) -> dict:
    """Percentage bootstrap over bills, same shape as the stored metrics_summary.json.

    n=10 means these intervals will be wide. That is the honest reading, not a defect.
    """
    if len(preds) != len(refs) or len(preds) < 2:
        return {}
    rnd = random.Random(seed)
    n = len(preds)
    sampled = []
    for _ in range(n_resamples):
        idx = [rnd.randrange(n) for _ in range(n)]
        sampled.append(compute_metrics([preds[i] for i in idx], [refs[i] for i in idx]))
    names = sampled[0].keys()
    return {
        name: {
            "mean": round(statistics.mean(m[name] for m in sampled), 4),
            "ci_low": round(sorted(m[name] for m in sampled)[int(0.025 * n_resamples)], 4),
            "ci_high": round(sorted(m[name] for m in sampled)[int(0.975 * n_resamples) - 1], 4),
            "median": round(statistics.median(m[name] for m in sampled), 4),
        }
        for name in names
    }


# --------------------------------------------------------------------------- #
# generation loop (resumable)
# --------------------------------------------------------------------------- #
def load_done(gen_path: Path) -> dict[tuple[str, str], dict]:
    done = {}
    if gen_path.exists():
        with gen_path.open(encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                row = json.loads(line)
                done[(row["arm"], row["bill_id"])] = row
    return done


def run_generations(test: list[dict], arms: dict[str, str], limit: int | None,
                    force: bool, gen_path: Path, max_new_tokens: int) -> list[dict]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    done = {} if force else load_done(gen_path)
    if force and gen_path.exists():
        gen_path.unlink()
    tokenizer = load_tokenizer()
    print(f"tokenizer: {'exact token truncation' if tokenizer else 'character fallback'}"
          f" | rows: {len(test)} | arms: {list(arms)} | num_predict={max_new_tokens}")

    todo = [(a, r) for a in arms for r in (test[:limit] if limit else test)]
    remaining = [(a, r) for a, r in todo if (a, r["bill_id"]) not in done]
    print(f"already generated: {len(todo) - len(remaining)} of {len(todo)}\n")

    for i, (arm, row) in enumerate(remaining, 1):
        prompt, n_tok = build_prompt(row["input"], tokenizer)
        t0 = time.time()
        try:
            resp = ollama_generate(arms[arm], prompt, num_predict=max_new_tokens)
        except (urllib.error.URLError, TimeoutError) as exc:
            print(f"  !! {arm} / {row['bill_id'][:40]}: {exc}")
            continue
        rec = {
            "arm": arm,
            "model": arms[arm],
            "bill_id": row["bill_id"],
            "max_new_tokens": max_new_tokens,
            "prompt_tokens_built": n_tok,
            "prompt_eval_count": resp.get("prompt_eval_count"),
            "eval_count": resp.get("eval_count"),
            "seconds": round(time.time() - t0, 1),
            "prediction": resp.get("response", "").strip(),
            "reference": row["output"],
        }
        with gen_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        done[(arm, row["bill_id"])] = rec
        print(f"  [{i}/{len(remaining)}] {arm:9s} {row['bill_id'][:44]:44s} "
              f"{rec['seconds']:6.1f}s  {rec['eval_count']} tok  "
              f"pred {len(rec['prediction'])}ch / ref {len(rec['reference'])}ch")

    return [done[(a, r["bill_id"])] for a, r in todo if (a, r["bill_id"]) in done]


# --------------------------------------------------------------------------- #
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int, default=None, help="use only the first N test rows")
    ap.add_argument("--force", action="store_true", help="ignore the generations file and redo")
    ap.add_argument("--arms", default="base,finetuned")
    ap.add_argument("--max-new-tokens", type=int, default=MAX_NEW_TOKENS,
                    help="output cap; 384 mirrors the previous harness")
    ap.add_argument("--tag", default="", help="suffix for the output files, e.g. 'np768'")
    args = ap.parse_args()

    suffix = f"_{args.tag}" if args.tag else ""
    gen_path = OUT_DIR / f"generations{suffix}.jsonl"
    metrics_path = OUT_DIR / f"metrics_holdout{suffix}.json"
    csv_path = OUT_DIR / f"evaluation_results_holdout{suffix}.csv"

    arms = {a: ARMS[a] for a in args.arms.split(",") if a in ARMS}
    if not arms:
        raise SystemExit(f"no valid arms in {args.arms!r}; known: {list(ARMS)}")

    models = ollama_ready()
    print(f"ollama models: {models}")
    for a, m in arms.items():
        if m not in models:
            raise SystemExit(f"model for arm {a!r} is not registered in Ollama: {m}")

    train, test = load_split()
    print(f"split check OK: {len(test)} test rows, {len(train)} train rows, "
          f"intersection = 0 (this is what the stored run got wrong)\n")

    recs = run_generations(test, arms, args.limit, args.force, gen_path, args.max_new_tokens)
    if not recs:
        raise SystemExit("no generations available; nothing to score")

    n_rows = len(test[:args.limit] if args.limit else test)
    summary = {
        "evaluation_config": {
            "test_samples": n_rows,
            "split": "datasets/test.jsonl (held out; intersection with train.jsonl asserted empty)",
            "base_model": f"{arms.get('base', 'n/a')} - Llama-3.2-3B-Instruct Q4_K_M (Ollama)",
            "finetuned_model": (f"{arms.get('finetuned', 'n/a')} - merged QLoRA adapter "
                                "(r=16, alpha=16) on Llama-3.2-3B, Q4_K_M (Ollama)"),
            "decoding": {"temperature": TEMPERATURE, "top_p": TOP_P,
                         "num_predict": args.max_new_tokens, "num_ctx": MAX_SEQ_LEN,
                         "seed": SEED},
            "output_tag": args.tag or "default",
            "prompt": "training system prompt + 'Simplify this legal text' + bill text, "
                      "Llama-3 chat template, truncated to 2048 tokens",
            "golden_reference": "test.jsonl 'output' field (teacher: groq/compound)",
            "bootstrap_resamples": BOOTSTRAP_RESAMPLES,
            "ran_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        },
        "per_arm": {},
    }

    for arm in arms:
        arm_recs = [r for r in recs if r["arm"] == arm and r["prompt_eval_count"]]
        if not arm_recs:
            continue
        preds = [r["prediction"] for r in arm_recs]
        refs = [r["reference"] for r in arm_recs]
        m = compute_metrics(preds, refs)
        ci = bootstrap_ci(preds, refs)
        # Per-bill scores, so the paper can show which bills each arm won rather
        # than only the two means (at n=10 an aggregate can hide a split decision).
        per_bill = [
            {"bill_id": r["bill_id"], **compute_metrics([r["prediction"]], [r["reference"]])}
            for r in arm_recs
        ]
        summary["per_arm"][arm] = {
            "metrics": m,
            "bootstrap": ci,
            "per_bill": per_bill,
            "n": len(arm_recs),
            "mean_seconds": round(statistics.mean(r["seconds"] for r in arm_recs), 1),
            "mean_prediction_chars": int(statistics.mean(len(p) for p in preds)),
            "mean_reference_chars": int(statistics.mean(len(r) for r in refs)),
            "max_prompt_tokens": max(r["prompt_eval_count"] for r in arm_recs),
        }

    if {"base", "finetuned"} <= set(summary["per_arm"]):
        b, f = summary["per_arm"]["base"]["metrics"], summary["per_arm"]["finetuned"]["metrics"]
        summary["improvement_delta"] = {k: round(f[k] - b[k], 4) for k in b}

    metrics_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    by_bill: dict[str, dict] = {}
    for r in recs:
        by_bill.setdefault(r["bill_id"], {})[r["arm"]] = r
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        import csv  # noqa: PLC0415
        w = csv.writer(fh)
        w.writerow(["bill_id", "Golden Summary", "Base Output", "Fine-Tuned Output",
                    "base_pred_chars", "ft_pred_chars", "ref_chars"])
        for bill, d in by_bill.items():
            ref = (d.get("base") or d.get("finetuned") or {}).get("reference", "")
            w.writerow([
                bill, ref,
                (d.get("base") or {}).get("prediction", ""),
                (d.get("finetuned") or {}).get("prediction", ""),
                len((d.get("base") or {}).get("prediction", "")),
                len((d.get("finetuned") or {}).get("prediction", "")),
                len(ref),
            ])

    print("\n=== held-out results ===")
    for arm, d in summary["per_arm"].items():
        m = d["metrics"]
        print(f"  {arm:9s} n={d['n']}  ROUGE-1 {m['rouge1']:.4f}  ROUGE-2 {m['rouge2']:.4f}  "
              f"ROUGE-L {m['rougeL']:.4f}  BLEU {m['bleu']:.2f}  "
              f"({d['mean_seconds']}s/row, pred {d['mean_prediction_chars']}ch vs ref "
              f"{d['mean_reference_chars']}ch)")
    if "improvement_delta" in summary:
        print(f"  delta     {summary['improvement_delta']}")
    print(f"\nwrote {metrics_path}\n      {csv_path}\n      {gen_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
