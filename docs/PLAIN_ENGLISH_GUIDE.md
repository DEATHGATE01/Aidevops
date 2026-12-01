# VidhanAI in plain English

This is for **you**, not for submission. Read it once, then try to explain each
section out loud without looking. That is what a viva is.

---

## The project in one minute

Bills in Parliament are written in hard legal language. VidhanAI reads a bill and
explains it in simple English. The danger: an AI can write a smooth summary that is
**wrong** (says "fine of Rs 10 lakh" when the bill says Rs 1 lakh). So the real
project is not "make a summary". It is "make a summary **and prove it is right**".

---

## The two questions your teacher asked

### 1. "How would you verify that the summary is correct?"

Think of a strict exam checker who has the bill open next to the summary:

1. **Numbers first.** Every amount, date, percentage and section number in the summary
   must appear in the bill. If even one doesn't, reject the summary and redo it.
2. **One claim at a time.** Break the summary into single statements ("The penalty is
   Rs 1 lakh." "It applies to companies.").
3. **Find the proof.** For each statement, find the bill passage that should back it up.
4. **Ask a checker model:** "Does this passage support this statement?" It answers
   *Supported*, *Contradicted* or *Not enough information*.
5. **Decide.** All supported → show the summary with section numbers. Otherwise redo it
   with a bigger model; if that also fails, show the bill's own sentences with a warning.

Then, because the checker can also be wrong, **test the checker**: put known mistakes
into correct summaries and see how many it catches. And two of you read about 50
summaries by hand and compare your scores with the model's scores.

### 2. "Should we fine-tune the model or just write better prompts?"

- **Prompt** = the instructions you give the model. "Better prompt" = clearer
  instructions, a few worked examples, and the relevant bill text pasted in.
- **Fine-tuning** = extra training so the model itself changes. Slower and costlier.

Nobody has tested this for a small model on Indian bills, so **we run a fair race**:
five setups summarise the same bills the model never trained on, and every summary goes
through the checker above.

| Setup | What it is |
|---|---|
| A | Small model, basic prompt |
| B | Small model, better prompt (format + examples) |
| C | B plus the relevant bill passages pasted in (this is "RAG") |
| D | Fine-tuned small model, using C's prompt |
| E | Large model, using C's prompt |

**Decision rule:** pick the simplest setup that hits the target (90% of statements
supported). Fine-tune only if D beats C by more than the "margin of error", or if we
must run offline. If C is as good as D, use better prompts. Either result is a valid
finding; we are not promising which one wins.

---

## Glossary (everyday meaning first)

| Term | Everyday meaning |
|---|---|
| **LLM** | The AI that writes text (like ChatGPT). Ours: a small one on your laptop (Llama-3.2-3B) and a big one online (Llama-3.3-70B). |
| **Agent** | An LLM given a job, some tools, and instructions. Like an employee with a job description. |
| **Multi-agent system** | Several agents that hand work to each other. Like a team: researcher, writer, fact-checker. |
| **Prompt** | The instructions you type to the LLM. |
| **RAG** | "Open-book exam." Look up the right bill passages first, then write the answer from them, instead of from memory. |
| **Fine-tuning / QLoRA** | Extra training on example summaries. QLoRA is a cheap way to do it: we change only 24 million of the model's 3.2 billion numbers (0.76%). These changed numbers are the "trainable parameters". |
| **Hallucination** | The AI confidently states something untrue. |
| **Faithfulness** | Every statement in the summary is backed by the bill. |
| **Verification** | Checking one summary, every time, statement by statement. |
| **Evaluation** | Scoring how good the system is overall, on a sample (like a report card). |
| **NLI** | A model that answers "does passage A support statement B?" |
| **Entropy** | How **undecided** the model is. Low = confident. High = torn between many answers. |
| **Token entropy** | Undecided about the next word. Only available on the local model (the online one hides these numbers). |
| **Semantic entropy** | Ask the same question 5-10 times. If the answers mean different things, the model is unsure. Works on any model. This is the one we lean on. |
| **Escalate** | Small model unsure → hand the job to the bigger model. |
| **LLM-as-judge** | Another AI grades the summary on a 1-5 scale. We use a judge from a **different AI family** so it doesn't favour its own style. |
| **Cohen's kappa** | How much two graders agree, beyond luck. We compare the AI judge with human graders. |
| **AUROC** | How well a signal (like entropy) separates wrong summaries from right ones. 0.5 = coin flip, 1.0 = perfect. |
| **Confidence interval / bootstrap** | The margin of error. We re-sample the bills many times to see how much the result would wobble. |
| **Ablation** | Remove or change one thing at a time to see what it was worth. |
| **Blackboard** | One shared notes board per run where every agent reads and writes. Each note records who wrote it, so we can find who caused a mistake. |
| **MCP** | A standard way for an agent to plug into tools (like a USB port for tools). |
| **Sequential / hierarchical** | Sequential = assembly line. Hierarchical = a manager agent assigns work to others. |
| **Latency** | How long something takes. |
| **ReAct** | The agent alternates between thinking and using a tool. |
| **Chain-of-thought** | Asking the model to "think step by step" before answering. |

---

## What is real today vs. only planned

Be honest about this in the viva. **Today:** 140 bills stored, one working AI agent with
7 tools, a fine-tuned small model, email alerts. **Not built yet:** the checker described
above, entropy measurement, the search index (currently empty), the 72 logged runs, the
five-setup comparison. Everything in the synopsis about those is a **plan with targets**,
not a result. Never say a target as if it were a measured number.

---

## 10 questions to practise

1. Why can a fluent summary still be wrong?
2. Walk through the five verification steps.
3. What is the difference between verification and evaluation?
4. What is entropy, in one sentence a friend would understand?
5. Why semantic entropy and not just token entropy?
6. What is RAG and why does it matter for facts?
7. How will you decide between fine-tuning and better prompts?
8. What would make you choose fine-tuning?
9. How do you know your AI judge and checker are themselves right?
10. What has been done before, and what is new in your project? (Answer: each technique
    exists; the combination on Indian bills is what we did not find.)
