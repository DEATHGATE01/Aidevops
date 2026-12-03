"""
Retrieval-grounded research that runs without CrewAI.

``orchestrator.run_research`` imports ``crewai`` for its tool wrappers, its
``CrewOutput`` return type and its LLM planner. When that package is absent,
``POST /api/agent/research`` used to answer the browser with a bare 503 — which left the
"Ask VidhanAI" screen unusable even though every *service* the agent wraps is installed
and working here: PRS-backed SQLite lookup, ChromaDB retrieval, Groq summarisation and
the Google News feed.

This module runs the same pipeline those services expose — input guardrail, bill lookup,
retrieval, summarisation, numeric fact-check — calling the services directly and
returning a plain dict instead of a ``CrewOutput``.

It is a FALLBACK, and the response says so: it carries ``planner`` so neither the UI nor
the evidence pack can claim the CrewAI agent ran when it did not. ``routes.agent_research``
prefers the real agent and only reaches for this when the import fails.

Deliberately self-contained rather than sharing ``orchestrator``'s tool closures:
refactoring those would edit a code path that cannot be exercised here (crewai is not
installed), so a mistake in it would surface only on a machine that has crewai. The
ranking and fact-check logic below therefore mirror the tool bodies in ``orchestrator.py``
— keep the two in step when either changes.
"""
from __future__ import annotations

import json
import logging
import re

logger = logging.getLogger(__name__)

# Surfaced in the API response so the UI and the evidence pack can state which planner
# actually answered. Never silently present fallback output as agent output.
PLANNER = "retrieval_grounded_no_crewai"

# Ordering preference for otherwise-equal keyword matches: a Bill that passed the Houses
# is a better answer than a withdrawn draft. Mirrors orchestrator.bill_lookup.
_STATUS_RANK = {
    "passed": 50, "lapsed": 30, "in committee": 20,
    "draft": 10, "rules": 5, "withdrawn": 1,
}


def _result(answer: str, trace: list, **extra) -> dict:
    out = {
        "answer": answer,
        "trace": trace,
        "token_usage": {},          # no LLM planning loop ran, so there is none to report
        "planner": PLANNER,
        "fallback": True,
    }
    out.update(extra)
    return out


def _relevance(bill: dict, q_lower: str, q_words: set) -> int:
    """Score one bill against the question. Mirrors orchestrator.bill_lookup."""
    title = (bill.get("title") or "").lower()
    bill_id = (bill.get("bill_id") or "").lower()
    status = (bill.get("status") or "").lower()

    score = 0
    if q_lower and q_lower in title:
        score += 200

    title_words = set(re.findall(r"\w+", title))
    score += len(q_words & title_words) * 15

    # Fuzzy match for plurals (telecommunication vs telecommunications).
    for qw in q_words:
        for tw in title_words:
            if qw != tw and (qw.startswith(tw) or tw.startswith(qw)) and len(qw) > 4 and len(tw) > 4:
                score += 8

    year = re.search(r"\b(20\d{2})\b", q_lower)
    if year and (year.group(1) in title or year.group(1) in bill_id):
        score += 100

    score += _STATUS_RANK.get(status, 0)
    if "amendment" in q_lower and "amendment" not in title:
        score -= 10
    if "amendment" not in q_lower and "amendment" in title:
        score -= 5
    if re.match(r"^the\s+\w+.*bill.*\d{4}$", title):
        score += 15

    return score


def _lookup_bills(question: str) -> list[dict]:
    """Keyword search over the PRS-backed store, ranked like the agent's bill_lookup."""
    from app import create_app
    import db_service

    app = create_app()
    # Same context the tool uses: search_bills reads app config for its DB handle.
    with app.test_request_context():
        results = db_service.search_bills(question, app)

    q_lower = question.lower().strip()
    q_words = set(re.findall(r"\w+", q_lower))
    ranked = sorted(results or [],
                    key=lambda b: _relevance(b, q_lower, q_words),
                    reverse=True)
    return ranked[:5]


def _passage_quality(text: str) -> int:
    """Heuristic: is this chunk bill *content*, or a bibliography/reference list?

    The index is built from PRS's per-bill text, where a Bill's substantive content
    ("PART A: HIGHLIGHTS OF THE BILL", obligations, penalties) is interleaved with
    citation blocks naming court cases and reports. Embedding similarity ranks those
    citation blocks highly for a title-style question, so taking the top passage alone
    hands the LLM a list of case names and it answers "no substantive text here" —
    which is a worse demo answer than the bill's own content.

    So score for legislative vocabulary and penalise reference-list markers, then
    prefer substance. Mirrors nothing in orchestrator.py: the agent's semantic_search
    tool takes the top passage blindly, which is exactly the behaviour being fixed.
    """
    low = text.lower()
    score = 0
    for term in ("shall", "section", "penalty", "fine", "provided that", "obligation",
                 "consent", "scheme", "regulation", "rights of", "highlights of the bill",
                 "the bill provides", "under the bill", "data principal", "data fiduciary"):
        score += low.count(term) * 3
    for marker in ("vs.", " vs ", "w.p.", "writ petition", "supreme court", "high court",
                   "ibid", "loc. cit", "retd"):
        score -= low.count(marker) * 5
    score -= len(re.findall(r"\[\d+\]", text)) * 2      # [1], [2] ... citation markers
    return score


def _snippet_for(question: str, title: str, n_results: int = 6,
                 max_chars: int = 6000) -> str:
    """Build the RAG context for this bill/question pair (RAG service).

    Retrieves several passages and keeps the substantive ones, rather than the single
    nearest passage — see _passage_quality for why the nearest one is often a
    bibliography. Falls back to the nearest passage if nothing scores as content.
    """
    import ai_service

    hits = ai_service.semantic_search(f"{title} {question}".strip(), n_results=n_results)
    hits = [h for h in hits if h.get("text")]
    if not hits:
        return ""

    # Rerank by relevance to the question before picking. The cross-encoder
    # separates a passage that *answers* from one that merely repeats the bill's
    # title, which the lexical heuristic below cannot do — the bibliography that
    # embeds nearest for a title question is demoted. It is unavailable (no
    # weights / no network) some of the time, in which case this returns the
    # retrieval order untouched and the heuristic path below runs unchanged.
    from services import reranker as rr

    reranked = rr.rerank(question, hits)
    if reranked["decided_by"] == "model":
        hits = reranked["passages"]

    order = sorted(range(len(hits)),
                   key=lambda i: (-_passage_quality(hits[i]["text"]),
                                  hits[i].get("distance") if hits[i].get("distance") is not None else 9.0))

    chosen, used = [], 0
    for i in order:
        text = hits[i]["text"]
        if _passage_quality(text) <= 0 and chosen:
            continue                      # skip reference-list filler once we have content
        room = max_chars - used
        if room <= 200:
            break
        chosen.append(text[:room])
        used += len(chosen[-1])
        if used >= max_chars:
            break

    return "\n\n[...]\n\n".join(chosen)


def _summarise(bill: dict, snippet: str) -> dict:
    """Run the LLM service over the retrieved passage (Groq, then extractive)."""
    import ai_service

    bill_data = {
        "title": bill.get("title", "Untitled Bill"),
        "ministry": bill.get("ministry", ""),
        "status": bill.get("status", ""),
        "introduction_date": bill.get("introduction_date"),
        "date_scraped": bill.get("date_scraped"),
        "ministry_source": bill.get("ministry_source", ""),
    }
    return ai_service.generate_bill_summary(bill_data, {"full_text": snippet})


def _fact_check(summary: str, source_text: str) -> dict:
    """Cross-check numeric claims (amounts, dates, years) in a summary vs the source.

    Mirrors orchestrator.fact_check: a claim counts as grounded only if the literal
    string appears in the source passage.
    """
    candidates = set()
    for pat in [
        r"Rs\.?\s?\d[\d,]*\s*(?:crore|lakh|thousand)?",
        r"₹\s?\d[\d,]*",
        r"\b\d{1,2}\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)\b",
        r"\b(?:19|20)\d{2}\b",
    ]:
        candidates.update(re.findall(pat, summary, re.IGNORECASE))

    found, missing = [], []
    for claim in candidates:
        (found if claim.lower().strip() in source_text.lower() else missing).append(claim)

    risk = "low"
    if len(missing) >= 3:
        risk = "high"
    elif len(missing) >= 1:
        risk = "medium"

    return {
        "claims_checked": len(candidates),
        "claims_found": found,
        "claims_missing": missing,
        "hallucination_risk": risk,
    }


def _amendment_diff(pair: tuple) -> dict:
    """Structural + factual diff between two bills, with an LLM change narrative."""
    from app import create_app
    from models import Bill
    from services.amendment_service import diff_bills
    import ai_service

    bill_id_v1, bill_id_v2 = pair
    app = create_app()
    with app.app_context():
        v1 = Bill.query.filter_by(bill_id=bill_id_v1).first()
        v2 = Bill.query.filter_by(bill_id=bill_id_v2).first()
        if not v1 or not v2:
            return {"error": f"bill_id_v1={bill_id_v1} or bill_id_v2={bill_id_v2} not found"}
        text_v1 = (v1.content.full_text if v1.content else "") or ""
        text_v2 = (v2.content.full_text if v2.content else "") or ""
        title_v1, title_v2 = v1.title, v2.title

    if not text_v1 or not text_v2:
        return {"error": "one or both bills have no content"}

    diff = diff_bills(text_v1, text_v2, title_v1=title_v1, title_v2=title_v2)
    narrative = ai_service.generate_change_narrative(diff)
    return {
        "bill_id_v1": bill_id_v1,
        "bill_id_v2": bill_id_v2,
        "title_v1": title_v1,
        "title_v2": title_v2,
        "modified_sections": diff.get("modified_sections", []),
        "facts_added": diff.get("facts_added", []),
        "facts_removed": diff.get("facts_removed", []),
        "narrative": narrative.get("narrative", ""),
        "model_version": narrative.get("model_version", ""),
    }


def run_offline_research(question: str, max_steps: int = 6) -> dict:
    """Answer a legislative question using the underlying services, without CrewAI.

    Args:
        question: natural-language question about Indian legislation.
        max_steps: accepted for signature parity with ``orchestrator.run_research``;
            this pipeline is deterministic and does not iterate, so it is unused.

    Returns:
        dict with ``answer``, ``trace``, ``token_usage``, ``planner`` and (when a
        generative backend answered) ``model_version``.
    """
    import ai_service
    import telemetry  # noqa: F401 - records spans via telemetry.span

    trace: list[dict] = []

    def step(agent: str, output: str) -> None:
        trace.append({"agent": agent, "description": "", "output": output})

    question = (question or "").strip()

    # ── Step 1: input guardrail (the GuardrailAgent's tool, called directly) ──
    # The trace variant names which layer decided, so the agent trace reports
    # "blocked by injection_classifier" instead of a claim a keyword list
    # blocked it. The keyword list is only the last-resort offline path.
    ok, reason, guardrail_trace = ai_service.check_input_guardrails_with_trace(question)
    step("GuardrailAgent", f"safe (decided by {guardrail_trace.get('decided_by', 'unknown')})"
         if ok else
         f"unsafe (decided by {guardrail_trace.get('decided_by', 'unknown')}): {reason}")
    if not ok:
        # `reason` already carries the full rejection sentence, so wrapping it
        # in another "Query rejected:" prefix printed the phrase twice.
        return _result(
            f"{reason} Please ask a legislative question.",
            trace,
            guardrail=guardrail_trace,
        )

    # ── Step 2: explicit amendment-diff request ("diff X and Y", "compare X to Y") ──
    pair = None
    for pattern in (
        r"diff\s+(?P<a>[\w\-]+)\s+(?:and|vs\.?|to|with)\s+(?P<b>[\w\-]+)",
        r"compare\s+(?P<a>[\w\-]+)\s+(?:and|vs\.?|to|with)\s+(?P<b>[\w\-]+)",
    ):
        m = re.search(pattern, question, re.IGNORECASE)
        if m:
            pair = (m.group("a"), m.group("b"))
            break

    if pair:
        try:
            data = _amendment_diff(pair)
        except Exception as exc:  # noqa: BLE001 - report, never 500 the demo screen
            logger.exception("offline amendment diff failed: %s", exc)
            data = {"error": str(exc)}

        if "error" in data:
            step("AmendmentDiffAgent", data["error"])
            return _result(
                f"I could not diff those two bills: {data['error']}. "
                "Both need to have full text available in the DB.",
                trace,
            )

        step("AmendmentDiffAgent", json.dumps(
            {"modified": len(data.get("modified_sections", [])),
             "facts_added": data.get("facts_added", []),
             "facts_removed": data.get("facts_removed", [])}, default=str)[:400])

        answer = (
            f"**Amendment diff: {data['title_v1']} → {data['title_v2']}**\n\n"
            f"Modified sections: {len(data.get('modified_sections', []))}\n"
            f"Facts added: {data.get('facts_added', [])}\n"
            f"Facts removed: {data.get('facts_removed', [])}\n\n"
            f"**Change narrative** ({data.get('model_version', 'n/a')}):\n"
            f"{data.get('narrative') or '(none)'}"
        )
        return _result(answer, trace, model_version=data.get("model_version", ""))

    # ── Step 3: bill lookup (PRS-backed) ──
    try:
        bills = _lookup_bills(question)
    except Exception as exc:  # noqa: BLE001
        logger.exception("offline bill lookup failed: %s", exc)
        step("DataServiceAgent", f"lookup failed: {exc}")
        return _result(
            "I could not search the bill database just now. "
            "Try again, or ask about a named Bill such as the Data Protection Bill.",
            trace,
        )

    step("DataServiceAgent", "Found %d bill(s): %s" % (
        len(bills), "; ".join((b.get("title") or "")[:70] for b in bills[:3])))

    if not bills:
        return _result(
            "I could not find a bill matching your query. "
            "Try a different keyword, e.g. 'telecom', 'cyber', 'tax'.",
            trace,
        )

    # ── Step 4: retrieval + summarisation for the best-matching bill ──
    bill = bills[0]
    snippet = _snippet_for(question, bill.get("title", ""))
    step("RAGServiceAgent", f"retrieved {len(snippet)} chars of bill text"
         if snippet else "no indexed passage for this bill")

    summary_result = _summarise(bill, snippet)
    summary = summary_result.get("summary", "")
    model_version = summary_result.get("model_version", "")
    step("LLMServiceAgent", f"[{model_version}] {summary[:300]}")

    # ── Step 5: fact-check the numeric claims in that summary ──
    check = _fact_check(summary, snippet) if snippet else {
        "hallucination_risk": "n/a", "claims_checked": 0}
    step("FactCheckerAgent", json.dumps(check, default=str)[:300])

    # ── Step 6: compose ──
    title = bill.get("title", "(unknown)")
    url = bill.get("url", "")
    intro = (bill.get("introduction_date") or "")
    ministry = bill.get("ministry", "")

    others = [b.get("title") for b in bills[1:3] if b.get("title")]
    also = f"\nOther matches: {'; '.join(others)}\n" if others else ""

    answer = (
        f"**{title}** ({intro[:10] if intro else 'date unknown'})\n\n"
        f"Ministry: {ministry or '(unknown)'}\n\n"
        f"PRS bill page: {url or '(no URL on record)'}\n"
        f"{also}\n"
        f"Simplified summary:\n{summary or '(no summary available)'}\n\n"
        f"Fact-check risk: **{check.get('hallucination_risk', 'n/a')}** "
        f"({check.get('claims_checked', 0)} numeric claim(s) checked against the bill text)\n\n"
        f"---\n_Answered by the {PLANNER} planner: CrewAI is not installed in this\n"
        f"environment, so the multi-agent ReAct loop was skipped and the same underlying\n"
        f"services (guardrail, lookup, retrieval, summarisation, fact-check) were run\n"
        f"directly._"
    )

    return _result(answer, trace, model_version=model_version,
                   bill_id=bill.get("bill_id", ""), bills_considered=len(bills))
