# VidhanAI — Research Brief (evidence base for the synopsis rebuild)

Prepared 2026-09-21 in response to the Phase-1 feedback (5/10): research **agent
entropy, summarization evaluation, summarization verification, architecture,
proper approach, and prompting vs fine-tuning**.

**How this was built.** Research passes each opened their sources; the items
marked ✔ below were re-checked a second time by the lead against the primary page.
Anything not opened is listed in §8 and must NOT be cited. Every result in this
file is either a cited finding or a labelled *design proposal* — nothing here is a
result of our own system. Our own numbers only come from our own runs (see §6).

---

## 1. What the professor is asking for (from the course handout)

The handout's "Critical Play Areas" table is the rubric behind the feedback:

| Area | Parameters the course wants | Question to answer |
|---|---|---|
| LLM | **No. of trainable parameters, entropy** | Which LLM is better for which agent |
| Architecture | Manager, Sequential, Event-driven | Which is better for optimal MAS performance |
| Communication protocol | Blackboard, Peer-to-peer, Broadcast, MCP | Which messaging protocol is better |
| Latency and accuracy | Latency per agent; accuracy per agent via **LLM-as-Judge** | Which agent causes delays or poor accuracy |

Also required: ≥ 40 traced runs, runs linked to target personas, ≥ 1 agent with a
distinct prompt strategy (CoT/ReAct), RAG in ≥ 1 agent, a tool set (ML / topic
modelling allowed), "trivial agents are not allowed", and **roles must rotate
across phases**. Phase-1 rubric: C1 problem, C2 objectives/outcomes, C3
methodology, C4 feasibility/resources, C5 individual understanding.

A synopsis that only *describes* the app scores low because none of these are
*research questions with a measurable answer*. The fix is to state hypotheses and
the experiment that tests each.

---

## 2. Agent entropy

**Plain-English definitions**
- **Token entropy** at step *t*: `H_t = −Σ_v p_t(v)·log p_t(v)`. High when many next
  tokens are plausible. Measured at temperature 1.
- **Perplexity** = `exp(mean(−log p(x_t | x_<t)))`: the surprise of one realised
  sequence (entropy is the expected surprise under the model's own distribution).
- **Semantic entropy (SE)**: sample N answers, cluster by meaning (bidirectional
  entailment), `SE = −Σ_c p(c)·log p(c)` with `p(c)=|c|/N`. Fixes token entropy's
  problem that different wordings of the same answer look "uncertain".
- Temperature rescales logits (`p_i ∝ exp(z_i/τ)`): higher τ → higher entropy.
  Top-p truncates the tail (Holtzman et al., ICLR 2020, arXiv 1904.09751).
- **Trainable parameters** (capacity/cost axis) ≠ **entropy** (behaviour of the
  output distribution). Ours: 24,313,856 LoRA parameters = 0.76 % of 3.2 B.

**Verified evidence**
- ✔ Farquhar, Kossen, Kuhn, Gal, *Detecting hallucinations in LLMs using semantic
  entropy*, Nature 2024 (PMC11186750): averaged over 30 task–model combinations,
  SE AUROC **0.790** vs naive entropy **0.691**; uses **ten** generations per query.
  Detects confabulations (arbitrary errors), not consistent systematic errors.
- Kuhn, Gal, Farquhar, *Semantic Uncertainty*, ICLR 2023 (arXiv 2302.09664).
- Kossen et al., *Semantic Entropy Probes* (arXiv 2406.15927): a linear probe on
  hidden states approximates SE without 5–10× sampling; needs white-box weights.
- Manakul et al., *SelfCheckGPT*, EMNLP 2023 (arXiv 2303.08896): sampling-consistency
  hallucination detection, no logprobs needed.
- Vashurin et al., *Benchmarking UQ Methods for LLMs with LM-Polygraph*, TACL 2025
  (aclanthology 2025.tacl-1.11): on **XSum summarization**, sample-diversity methods
  (incl. semantic entropy) win; most information-based (token) methods are near
  random. **Implication: token entropy is a weak faithfulness signal for
  summarization — lead with sampling-based entropy.**
- Xu, Desai, Durrett, EMNLP 2020 (aclanthology 2020.emnlp-main.508): in BART/PEGASUS,
  low token entropy correlates with *copying*, so a fluent extractive summary looks
  "certain" whether or not it is correct.
- Yang et al., *Laplace-LoRA* (arXiv 2308.13111): LoRA-fine-tuned LLMs "often become
  overconfident, especially on small datasets" — compare models by calibration/AUROC,
  never by raw entropy.
- Agent-level uncertainty (recent, mostly preprints/workshops): SAUP (arXiv 2412.01033),
  Oh et al. (arXiv 2602.05073, position paper), CoE multi-LLM collaborative entropy
  (arXiv 2603.28360). Present as an emerging area, not settled.
- Cascades (escalate small → large model on uncertainty): FrugalGPT (arXiv 2305.05176),
  Gupta et al. (arXiv 2404.10136), Soiffer et al., *Semantic Agreement Enables
  Efficient Open-Ended LLM Cascades*, EMNLP Industry 2025 (arXiv 2509.21837): meaning-
  level agreement beats token confidence as a black-box deferral signal.

**Access facts (checked against current docs):** Groq exposes **no logprobs**
(`logprobs`/`top_logprobs` unsupported; `n` must be 1) → Groq uncertainty must be
sampling-based (N separate calls). Ollama supports `logprobs` (added v0.12.11; check
the installed version). CrewAI's LLM wrapper may not forward `logprobs` — call the
Ollama API directly for that measurement.

**Design for VidhanAI (proposal, not yet built)**
1. *Token entropy (local only):* log mean and max `H_t` (top-K approximation with the
   tail as one lump), NLL, perplexity, per agent call.
2. *Semantic entropy (local + Groq):* N = 5–10 samples at τ≈0.8; for summaries cluster
   at **claim level** (sentence supported if an NLI model says other samples entail it),
   report `SE_norm = SE / log N` and claim consistency.
3. *Per-agent quantity:* Router = tool-choice entropy over N rollouts; Summarizer =
   claim consistency; Verifier = label entropy over {SUPPORTED, CONTRADICTED, NEI};
   Amendment-diff = diff-JSON agreement (near-deterministic, so high entropy is a flag).
4. *Choosing an LLM per agent:* for each (agent, model) compute faithfulness, AUROC of
   entropy → error, ECE, accuracy-vs-coverage curve, latency, cost; assign the cheapest
   model that meets the target at acceptable coverage.
5. *Escalation:* `SE_norm ≤ θ_lo` accept local; between → accept only if verifier passes;
   `> θ_hi` or any unsupported claim → re-run on Groq; still failing → extractive
   fallback with a low-confidence flag. Tune θ on a dev set; report escalation rate.
6. Pipeline uncertainty `U = 1 − Π(1 − u_i)` is **our heuristic**, not from a paper —
   validate against end-to-end correctness before claiming anything.

**Honest expectations:** SE ≥ token entropy as a predictor (literature); fine-tuned 3B
lower entropy but not necessarily better calibrated. Both are hypotheses to test.

---

## 3. Summarization evaluation vs verification

- **Evaluation** = "how good is this summary?" (relevance, coherence, consistency,
  fluency); offline, on a sample; output is a score with a confidence interval.
- **Verification** = "is each claim true according to *this bill*?"; per-claim, every
  run, reference-free, returns a verdict plus evidence.
- Why both: a summary can be fluent and score well on ROUGE while stating "₹10 lakh"
  where the bill says "₹1 lakh". Deroy et al. (arXiv 2306.01248) found this pattern on
  Indian court judgments: generative summaries with strong overlap metrics but
  inconsistent or hallucinated content; they recommend human-in-the-loop checks.
- ✔ Magesh, Surani, Dahl, Suzgun, Manning, Ho, *Hallucination-Free?* (arXiv 2405.20362):
  Lexis+ AI, Westlaw AI-Assisted Research and Ask Practical Law AI "each hallucinate
  between 17% and 33% of the time" (legal research **QA**, not summarization).

**Evaluation sources.** SummEval (Fabbri et al., TACL 2021, arXiv 2007.12626: 4
dimensions, 1–5 scale; expert α 0.71 vs crowd 0.49). BERTScore (1904.09675), BARTScore
(2106.11520), G-Eval (2303.16634; Spearman 0.514 with humans on SummEval — moderate),
UniEval (2210.07197), Prometheus (2310.08491). **Judge bias:** Zheng et al., NeurIPS 2023
(arXiv 2306.05685): GPT-4 vs human agreement 85 % (ties excluded) vs 81 % human–human,
but position, verbosity and self-enhancement bias exist; Wang et al. (2305.17926) show
reordering candidates flips rankings; Panickssery et al. (2404.13076) link
self-recognition to self-preference → **use a judge from a different model family than
the generator**. Long docs: FABLES (2404.01261) found LLM raters correlate poorly with
humans on unfaithful claims. Error bars: Miller (2411.00640); Bowyer et al. (2503.01747):
CLT intervals are too small on small benchmarks — use bootstrap.

**Verification sources.** SummaC (2111.09525; sentence-level NLI, 74.4 % balanced acc.),
AlignScore (2305.16739; 355 M model, 22 datasets), ✔ MiniCheck (Tang, Laban, Durrett,
EMNLP 2024, arXiv 2404.10774): MiniCheck-FT5 (770 M) "reaches GPT-4 accuracy" at "400x
lower cost"; **SummEdits** (Laban et al., arXiv 2305.14540): 6,348 samples, 10 domains
incl. legal (BillSum) — balanced acc.: human 90.9, GPT-4 82.4, GPT-3.5 71.3, SummaC
58.8. FActScore (2305.14251, atomic-claim decomposition), SAFE/LongFact (2403.18802),
Chain-of-Verification (2309.11495), RAGAS faithfulness (2309.15217; supported claims ÷
total claims), TruLens groundedness, ARES (2311.09476). Godbole & Jia (2501.14883):
factuality metrics disagree and are biased against paraphrase — validate on your own
domain first.

**Legal / legislative.** BillSum (Kornilova & Eidelman, 1910.00523), IN-Abs/IN-Ext
(Shukla et al., 2210.07544: ROUGE and legal experts disagree), InLegalBERT (2209.06049).
**Amendment/diff summarization — CORRECTED 2026-09-21:** an earlier pass said no prior
work exists; a fuller search found **LLaMandement** (Gesnouin et al., arXiv 2401.16182),
which fine-tunes LLMs to summarize French legislative amendments. What we still did not
find is *version-to-version* summaries of a bill with the output verified. Never write
"no prior work"; write "the closest prior work summarizes individual amendments" (see §10).

**Design (proposal):**
- *L0 deterministic gate, every run:* extract numbers, dates, ₹/lakh/crore amounts,
  percentages, durations and section numbers from the summary; each must appear in the
  cited source span; a cited section that doesn't exist is a failure; numeric mismatch is
  a hard fail regardless of any NLI score.
- *L1 verifier agent:* atomic-claim decomposition → retrieve top-3 spans (BM25+embedding)
  → NLI entailment (MiniCheck-FT5 / AlignScore, both local) → LLM judge only in an
  uncertain band → verdict = worst claim, faithfulness = supported ÷ total, with section
  citation. Tune the NLI threshold on a dev set (as SummaC does).
- *L2 offline evaluation:* G-Eval-style rubric judge (temp 0, CoT, median of 3) from a
  different family; ROUGE-L/BERTScore vs PRS summaries as **secondary** only.
- *Gold set:* 20–30 bills incl. 8–10 version pairs; 2 annotators then adjudication;
  ~40–60 annotated summaries, ~200–500 atomic claims, 15–20 seeded-error summaries.
  Rubric 1–5: consistency, relevance/completeness, coherence, plain-language fluency,
  citation correctness (binary).
- *Judge validation:* quadratic-weighted Cohen's κ + Spearman vs humans; plain κ for binary
  claim labels; human–human κ as ceiling; revise rubric if κ < ~0.6; probe position,
  verbosity and self-preference.
- *Statistics:* bootstrap 95 % CI, 10 000 resamples, **resample by bill** (claims within
  a bill are correlated — our recommendation).

---

## 4. Prompting vs fine-tuning

**Answer for this project.** Not either/or:
1. **Prompting is the baseline, and can win on summarization.** Goyal et al. (arXiv
   2209.12356): humans overwhelmingly preferred GPT-3 summaries from a task description
   over fine-tuned models, and automatic metrics couldn't judge them reliably. Zhang et
   al. (2301.13848): instruction tuning, not size, drives zero-shot summarization. Pu et
   al. (2309.09558): raters preferred LLM summaries for factual consistency.
2. **RAG supplies knowledge; fine-tuning supplies behaviour.** Ovadia et al. (2312.05934):
   RAG beats unsupervised fine-tuning for old and new knowledge. Gekhman et al., EMNLP
   2024 (2405.05904): fine-tuning on new-knowledge examples is learned slowly and, once
   learned, *increases* hallucination. In VidhanAI the bill text is in context → facts
   belong in RAG; fine-tune only for style, format and reading level.
3. **A few hundred distilled examples is a legitimate regime for style.** LIMA (2305.11206,
   1,000 curated examples), QLoRA (2305.14314), LoRA (2106.09685), LoRA Learns Less and
   Forgets Less (2405.09673). Ceiling is the teacher (our inference).
4. **Tuned-3B vs well-prompted-3B/70B on Indian bills is unanswered in the literature** — no
   published Llama-3.2-3B bill-summarization benchmark was found. Legal results are mixed
   (preprints: Datta 2602.07382, Vaddi 2603.25944 — few-shot most consistent, CoT mixed;
   Cohere 2601.05794 — fine-tuned won on simplification). **That gap is our experiment.**
5. **CoT is a risk on a 3B model.** Wei et al. (2201.11903): CoT emerges at scale; Sprague
   et al. (2409.12183): CoT helps mainly on math/symbolic tasks; Liu et al. (2410.21333):
   CoT can reduce accuracy. Test it, don't assume it. Self-refine without external
   feedback can hurt (Huang et al., 2310.01798); a stronger verifier helps small models
   (Zhang et al., 2404.17140). Strict JSON constraints can degrade reasoning (Tam et al.,
   2408.02442); Sclar et al. (2310.11324): prompt formatting alone swings accuracy by up to
   76 points → report a range over prompt variants.

**Ablation ladder (same held-out bills, same metrics, paired bootstrap, Holm correction):**
L0 base 3B zero-shot → L1 + structured prompt → L2 + few-shot → L3a + clause-extraction
CoT / L3b + Chain-of-Density-lite (Adams 2309.04269, GPT-4/news only) → L4 + RAG grounding
→ L5a self-verification (same 3B) / L5b verification by stronger model or NLI → L6a QLoRA
3B with the same prompt / L6b QLoRA + RAG → L7 Llama-3.3-70B prompted; run the teacher
too (it caps a distilled student). Split by bill, temp 0 main runs + 3 seeds, 3 prompt
paraphrases per rung, cost/latency columns, ≥ 40–60 held-out bills, human check on 20.

**Hypotheses (state uncertainty, don't promise a winner):** H1 structured + few-shot
raises format compliance for base 3B; H2 RAG raises faithfulness/coverage; H3 CoT/CoD on
3B gives no gain; H4 same-model self-verification helps little, external verifier helps
more; H5 QLoRA-3B ≈ prompted 70B on style, likely below on faithfulness, better on
latency/cost/privacy.

**Prompt strategy per agent:** Router = ReAct (validated for tool use, Yao et al.
2210.03629); Summarizer = structured + few-shot; Q&A = RAG with citations (place best
chunks first/last — Lost in the Middle, 2307.03172); Verifier = CoVe-style claim
decomposition; a CoT reasoning step (e.g. "who is affected") on the **70B** model.

---

## 5. Architecture, protocols, observability

- **No architecture wins in general.** Kim et al., *Towards a Science of Scaling Agent
  Systems* (arXiv 2512.08296): 260 configurations, effects from +80.8 % to −70.0 %;
  coordination gives diminishing returns once a single agent is already strong; error
  amplification vs single agent: centralized 4.4×, decentralized 7.8×, independent 17.2×.
- Anthropic, *How we built our multi-agent research system* (2025): orchestrator-worker
  beat single-agent by 90.2 % on their internal eval at ~15× the tokens (single agent ~4×);
  token usage alone explained 80 % of variance on BrowseComp. Anthropic, *Building
  effective agents*: prefer the simplest workflow that works.
- Cemri et al., *Why Do Multi-Agent LLM Systems Fail?* (arXiv 2503.13657): 14 failure modes
  in 3 categories (design/spec, inter-agent misalignment, task verification); adding a
  verification step to ChatDev raised success by 15.6 %.
- Debate is a weak choice (Zhang et al., 2502.08788). Blackboard evidence is thin but
  positive (Han & Zhang 2507.01701; Salemi et al. 2510.01285).
- **Blackboard / peer-to-peer / broadcast are communication *topologies*; MCP and A2A are
  *wire protocols*** at different layers: MCP = agent-to-tool, A2A = agent-to-agent, and
  the A2A docs say they complement each other. State this distinction explicitly.
- Security: MCP tool descriptions are untrusted (MCP spec; MCPTox, arXiv 2508.14925).
- Observability: OpenTelemetry GenAI conventions (`invoke_agent`, `chat`, `execute_tool`
  spans; token and duration metrics — still "Development" status); Langfuse for
  self-hosted tracing. Automated agent-level error attribution is weak (Who&When,
  arXiv 2505.00212: 53.5 % agent, 14.2 % step) → hand-label ~20 failures.

**Design (proposal):**
- *Variants:* V0 single ReAct agent with all tools (the baseline: "does MAS help at all?");
  V1 sequential workflow Router → Retriever → Summarizer → Verifier (bounded retry) →
  Amendment-Diff; V2 hierarchical manager over the same workers (any difference is
  coordination alone).
- *Runs:* 12 queries (4 personas × 3 query types) × 3 variants × 2 repeats = 72 runs,
  plus ~12 ablation runs (remove Verifier / Summarizer). Analyse paired by query.
- *Shared state:* one blackboard JSON per run (query, persona, passages, draft, claims,
  verdicts, diff); every write logs its author agent → error attribution for free. Wrap
  tools as an MCP server; A2A only as a demonstration.
- *Trace schema (one row per span):* run_id, trace_id, query_id, persona, variant, repeat,
  model, git_sha; span_id, parent_id, agent, operation, start/end ms, in/out tokens, tool
  name/status, retries, error type; judge scores per agent, rationale.
- *Metrics:* MAS: judged quality, groundedness, e2e latency p50/p95, tokens, failures.
  Agent: span latency and share of critical path, tokens, error rate, own judge score,
  **ablation delta**. Personas (our proposal): journalist, student, affected citizen,
  policy/legal analyst.
- *Non-trivial agent test:* distinct goal + own tools/data + own prompt strategy + a KPI +
  a non-zero ablation delta. A wrapper with no logic fails.

---

## 6. Where VidhanAI stands today (code audit, 2026-09-21)

| Course requirement | Verified state |
|---|---|
| Multiple real agents | **1** LLM agent (`orchestrator.py:313`, CrewAI, 7 tools, `Process.sequential` with one task). `FactCheckerAgent`, `AmendmentDiffAgent` etc. are plain functions used as trace labels |
| Planner/router | None; only a regex on "diff\|compare". LLM planner is off by default (`routes.py:1335`) |
| Prompt strategies | One zero-shot `EXPERT_SYSTEM_PROMPT` for every backend; no few-shot/CoT; ReAct is CrewAI's default loop, not our template |
| RAG | Code exists (1000-word chunks, MiniLM-L6-v2) but ChromaDB has **0 embeddings** (TASKS T4) |
| Verification | Regex check that amounts/dates/years appear verbatim in the source; reports only, never blocks; skipped when retrieval is empty |
| Evaluation | ROUGE/BLEU, **n = 5**, CIs overlap on every metric; reference = another LLM's output (same model that wrote the training targets); the scored bills now sit in `train.jsonl`; no LLM judge, BERTScore or faithfulness metric |
| Observability | 0 persisted runs; trace/`token_usage` returned in the HTTP response only |
| Entropy / logprobs | Not captured anywhere |
| MCP / A2A / blackboard / event bus | Not implemented (n8n webhooks only) |
| ML/topic tool | None (`topics`/`keywords` columns exist, unpopulated) |
| Personas | None |
| Data | 140 bills (median 4.5 k chars, max 30 k), 8 hand-seeded version pairs, 5 stored summaries |
| Fine-tuning | QLoRA r=16, α=16, 7 modules, 60 steps (eff. batch 8), Kaggle T4; adapter 97 MB, 24.3 M trainable params; saved notebook has no outputs/constants |
| Groq backend | `groq/compound` — **shut down by Groq on 2026-09-21** (TASKS D3) |

Also: `docs/IEEE_Report.md` contradicts the code (Gemini teacher, 500 docs, Llama-3-8B,
3 epochs) and `generate_extra_charts.py` plots hard-coded numbers — neither may be cited
as evidence. Reported results must come only from our own logged runs.

**Pinned models proposed (Groq production list checked 2026-09-21):** generators =
local Llama-3.2-3B (base / QLoRA) and `llama-3.3-70b-versatile`; judge =
`openai/gpt-oss-120b` (different family, avoids self-preference).

---

## 7. Viva questions you should be able to answer

1. What is entropy of an LLM agent, and how is it different from perplexity?
2. Why isn't token entropy enough for summaries? (copying, wording variants, XSum result)
3. How do you get uncertainty from Groq if it has no logprobs? (sampling-based SE)
4. Trainable parameters vs entropy — why are both in the course table?
5. Evaluation vs verification — which one runs on every request?
6. Why not report only ROUGE? Why a judge from a different model family?
7. How do you know your LLM judge is right? (κ vs human labels, human–human ceiling)
8. Why is a fine-tuned 3B not automatically better than prompting? What would change your mind?
9. Why is RAG, not fine-tuning, responsible for facts?
10. Is blackboard a protocol? What do MCP and A2A actually standardize?
11. Which of your "agents" would survive the non-trivial test, and how do you measure it?
12. How would you find which agent is the bottleneck in one run? (span latency, critical
    path, ablation delta)

---

## 8. Unverified — do NOT cite

Wei 2022 "≈100B threshold" exact wording; venues for Self-Refine/Wei/Reflexion (cite as
arXiv); any mT5-vs-GPT-4 Indian-legal-summarization ROUGE claim; MCP latency figures
(12.4/23.7 ms); Phoenix/OpenInference and Langfuse–CrewAI/ADK integration claims; exact OTel
`gen_ai.agent.name`; A2A governance claims; ADK/CrewAI A2A support; "Numerical Hallucinations
in RAG" (SIGIR 2026); ILSUM numbers; Kirk et al. venue; SAUP ACL-2025 acceptance.

---

## 9. Section-3 (individual understanding) — prompts, not prose

The handout grades C5 by viva and says each student must be able to explain and modify
**any** part. So write your own section in your own words. Use these prompts; the source
facts are in §2–§6.

- *Everyone:* what problem does VidhanAI solve, and what would "trustworthy" mean?
  What are the target personas? Which claim in the synopsis would you defend first?
- *Orchestration/architecture owner:* why is V0 the baseline; what would make V1 beat V2?
  How does the blackboard give error attribution? What does MCP standardize?
- *RAG/data owner:* what limits retrieval quality for a 30 k-character bill; how is the
  gold set built and split by bill; why does numeric mismatch override NLI?
- *LLM/evaluation owner:* what is SE vs token entropy; what does the ablation ladder
  isolate; how is judge–human κ computed; what result would falsify H5?
- Roles rotate each phase (see the synopsis matrix) — prepare all three sections.

---

## 10. Literature review: has this been done? (searched 2026-09-21)

**Bottom line.** Every component has close prior work; we did **not** find the
combination. Frame the contribution as *application and combination of established
methods in a new domain (Indian parliamentary bills)*, not a new algorithm, and never
write "first" or "nobody has". Two close neighbours to name yourselves before a reader does:
**LLaMandement** (amendment summaries) and **HASSUM** (semantic entropy in a multi-agent system).

| Area | Closest prior work (opened) | Verdict |
|---|---|---|
| Bill summarization | BillSum (Kornilova & Eidelman, NewSum @ EMNLP 2019, aclanthology D19-5406): first US/California bill corpus. PRS BillTrack publishes expert-written "Key Features". | Partly done (US). No automated Indian-bill system found. |
| Amendment summaries | ✔ LLaMandement (Gesnouin et al., arXiv 2401.16182): fine-tuned LLMs summarize French legislative amendments. | Partly done. Version-to-version bill summaries + output verification not found. |
| Legal multi-agent | ✔ L-MARS (Yuan & Wang, arXiv 2509.00761): legal QA with judge loop, strict citation F1 0.13 → 0.25. ✔ NyayaAI (Deepanshu et al., arXiv 2605.10155): Indian legal assistant, summarization sub-agent, 72 % response accuracy. Also PAKTON (2506.00608), MASLegalBench (2509.24922). | Partly done. None targets legislative summaries or compares architectures. |
| Summary verification | Deroy et al. (2306.01248, 2407.12848): NumPrec/NEPrec + SummaC on IN-Abs (evaluation only). ✔ FENICE (Scirè, Ghonim, Navigli, ACL 2024, arXiv 2403.02270): NLI over atomic claims, general domain. | Components exist; inline combined gate for legislative summaries not found. |
| Uncertainty routing | ✔ HASSUM (Knowlton, Guha, Miikkulainen, arXiv 2608.14707, 11 Aug 2026): semantic entropy + density steer a hierarchical MAS (StrategyQA, TruthfulQA, JailbreakBench). Also Hybrid LLM (ICLR 2024), Gupta et al. cascades (2404.10136), OI-MAS (2601.04861). | Partly done. Not summarization/legal; no per-agent local→hosted escalation. |
| Prompt vs FT vs RAG | Datta et al. (2602.07382, Indian legal summarization); Ovadia et al. (2312.05934, QA); BOE-XSUM (2509.24908, Spanish decrees, fine-tuned 6B); Vaddi (2603.25944, sub-10B prompting/RAG, no fine-tuning). | Partly done. No ladder on bill summarization with a 3B model. |
| Architecture comparison | ✔ Kulkarni & Kulkarni (arXiv 2603.22651): sequential/parallel/hierarchical/reflexive on 10,000 SEC filings; hierarchical F1 0.921 at 1.4× cost, reflexive F1 0.943 at 2.3×. Kim et al. (2512.08296). MAFBench (2602.03128), MAESTRO (2601.00481). | Partly done. Financial extraction; per-agent judge accuracy not reported. |
| Plain-language legal text | BOE-XSUM (Spanish decrees), USLT (2209.00557), MILDSum (2310.18600, Indian judgments EN/HI). | Partly done. None targets Indian bills for citizens; none verifies output. |

✔ = abstract re-fetched a second time by the lead. Others were opened by the search agent.

**Not found in our search (say exactly this, hedged):** (i) a system summarizing Indian
parliamentary bills; (ii) version-to-version bill summaries; (iii) inline numeric gate +
claim-level NLI for legislative summaries; (iv) per-agent entropy escalation from a local
3B model to a hosted model in a summarization pipeline; (v) one controlled study running the
prompting/fine-tuning/RAG ladder and the single/sequential/hierarchical comparison on one
bill corpus with per-agent latency and judge accuracy.

**Replication vs novel.** Established: BillSum-style bill summarization; LoRA/QLoRA tuning
(LLaMandement, BOE-XSUM); numeric/entity precision (Deroy); NLI claim checking (FENICE);
semantic entropy (Kuhn, Farquhar); small→large cascades; topology comparison (Kulkarni,
Kim). Novel only as a *combination in this domain*.

**Search log (about 55 queries, ~60 pages opened; 2026-09-21).** Topics × example queries:
bill summarization ("LLM summarization of legislative bills BillSum", "Indian parliamentary
bills summarization dataset PRS India LLM", "DeepParliament"); amendments ("summarizing
amendments between versions of legislation LLM", "legislative amendment summarization diff
redline", "bill as introduced vs as passed comparison NLP"); legal MAS ("multi-agent LLM
framework legal document summarization", "multi-agent LLM Indian legal system agents");
verification ("numeric consistency check summary numbers dates amounts legislative",
"atomic claim decomposition verify legal case summary"); uncertainty routing ("semantic
entropy routing escalation multi-agent small large LLM", "Hybrid LLM cost-efficient
quality-aware query routing"); fine-tune/prompt/RAG ("fine-tuning vs prompting vs RAG legal
summarization small language models", "QLoRA Llama 3 legal judgment summarization Indian
IN-Abs"); plain language ("lay summarization legal text plain language citizens LLM");
architectures ("benchmark multi-agent LLM architectures single vs sequential vs hierarchical
latency accuracy", "Which Agent Causes Task Failures and When?"). Re-run these before the
viva; new papers appear monthly, especially 2026 preprints.

**Unverified from this pass — do not cite:** Farquhar via nature.com (use PMC copy);
Moro et al. legal lay summarization (Springer login wall); ILSUM 2022 findings (unreadable —
ILSUM is a *news* benchmark per its 2023 page, so do not call it a legal benchmark);
Mudgal 2026 small-model token-entropy paper (title/date mismatch, arXiv 2609.20824 — check
before use); LLaMandement dataset size/model sizes (arXiv HTML summary only); Westlaw
Compare / Plural blog claims; BillTrack50/MyCapitol/Quorum commercial summaries (snippets
only). Whether PRS uses AI for its summaries is **not** stated on the pages opened.
