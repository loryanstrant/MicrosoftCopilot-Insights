# Research: scoring the quality of Copilot prompts and Cowork briefs

The research behind issue #6 and `docs/brief-quality.md`, done on 17 November 2026 by reading
about 33 public sources. It's kept here in full so the product and its documentation can link to
the evidence. The machine-readable reference list is in `references.json`.

**How to read it:** thresholds and pass marks marked *proposed* are the research's own suggestions;
no source sets them. Several papers were read as abstracts only, as noted under *Gaps*.

## 1. The framework: GCSE + 3 delegation levers

### Microsoft's own guidance

- Microsoft's current pages still teach four elements: **Goal, Context, Source, Expectations**
  [[ms-prompts-support]](#ms-prompts-support), [[ms-prompts-training]](#ms-prompts-training).
- Microsoft says "all that's required is a clear goal", and that you "can put a little or a lot
  into a prompt" [[ms-prompts-support]](#ms-prompts-support). It calls a clear goal "the
  foundation of any prompt" [[ms-prompts-training]](#ms-prompts-training). That supports two
  design choices: marking levers *not needed*, and counting Goal double.
- **Microsoft hasn't extended GCSE for agentic work.**
  - The Cowork documentation gives only a general tip: "The more specific you are, the better
    your results." Its example adds a recipient and an output format
    [[ms-cowork-start]](#ms-cowork-start).
  - Cowork stays in control through approval prompts, not through how the brief is written
    [[ms-cowork-overview]](#ms-cowork-overview).
  - Microsoft's Prompt Coach agent template coaches on "goals, context, and expectations"
    [[ms-prompt-coach]](#ms-prompt-coach).

### What the model providers add for delegated work

- **Anthropic:** each delegated sub-agent needs "an objective, an output format, guidance on the
  tools and sources to use, and clear task boundaries" [[anthropic-multi-agent]](#anthropic-multi-agent).
- **OpenAI:** "clearly state the stop conditions… outline safe versus unsafe actions, and define
  when… it's acceptable… to hand back to the user" [[openai-gpt5-guide]](#openai-gpt5-guide).
- **Anthropic and Google** treat output format as its own element
  [[anthropic-prompting]](#anthropic-prompting), [[google-prompting-strategies]](#google-prompting-strategies).
  Microsoft files format under Goal and audience, tone and length under Expectations
  [[ms-prompts-training]](#ms-prompts-training).

Those three additions become the delegation levers: **Deliverable** (output), **Guardrails**
(boundaries) and **Done criteria** (stop condition).

### Levers

| Lever | What the judge checks | Chat | Cowork | Weight |
|---|---|---|---|---|
| Goal | The action or question is clear. Never "not needed" | ✔ | ✔ | 2 |
| Context | Why it's needed, who's involved, the situation | ✔ | ✔ | 1 |
| Sources | Files, emails, meetings, people or web to use, or samples to imitate | ✔ | ✔ | 1 |
| Expectations | What the content is like: audience, tone, length, structure | ✔ | ✔ | 1 |
| Deliverable | The artefact and where it goes | — | ✔ | 1 |
| Guardrails | What not to touch, who must not receive it, scope or effort limits, when to check back | — | ✔ | 1 |
| Done criteria | How the agent knows it has finished | — | ✔ | 1 |

### Recommendations that shaped the decision

1. **A hard boundary between Expectations and Deliverable.** Deliverable is *what artefact, and
   where or to whom*; Expectations is *what the content is like*. Without a crisp rule the judge
   double-counts.
2. **Fold, don't add:**
   - a persona or role counts as Context (Copilot already sets its own role);
   - examples count as Sources (Microsoft's Source definition includes "samples");
   - effort budgets and approval or hand-back points count as Guardrails
     [[anthropic-multi-agent]](#anthropic-multi-agent), [[openai-gpt5-guide]](#openai-gpt5-guide).
3. **Rate each lever 0–3 from two or three yes/no checks.** Checklist judging is more reliable than
   a single rating scale:
   - CheckEval improved agreement between evaluator models by 0.45 and reduced variance
     compared with Likert scoring [[checkeval]](#checkeval);
   - TICK raised exact agreement with humans from 46.4% to 52.2% compared with direct scoring
     [[tick]](#tick).
4. **Calculate the overall score in code** over the levers that applied.
5. **Not needed is explicit.** Code fixes which levers can apply in each mode; the judge gives a
   reason for each "not needed"; Goal is never not needed.
6. **Keep the outcome out of the score.** Valid agent runs take different paths, so the brief and
   the result are measured separately [[anthropic-multi-agent]](#anthropic-multi-agent).

## 2. Judge design

- **Score each lever separately, not one holistic score.**
  - OpenAI advises scoring against specific criteria and calibrating with human feedback
    [[openai-evals]](#openai-evals).
  - Microsoft Foundry's prompt-based evaluators support ordinal, continuous or binary scoring with
    a result and a reason [[ms-foundry-evaluators]](#ms-foundry-evaluators).
- **Reason before rating**, following G-Eval's chain of thought plus form filling [[g-eval]](#g-eval).
- **"Not applicable" is its own state, never 0.** Foundry's result schema has a `skipped` status
  with null score [[ms-foundry-evaluators]](#ms-foundry-evaluators).
- **Anchors and examples.**
  - Prometheus matched GPT-4-level correlation with humans only when given a score rubric and
    reference material [[prometheus]](#prometheus).
  - Anthropic recommends three to five diverse examples [[anthropic-prompting]](#anthropic-prompting).
- **Biases:**
  - MT-Bench documents verbosity, position and self-enhancement biases [[mt-bench]](#mt-bench).
  - Judge accuracy shifts with formatting, paraphrasing and verbosity [[judge-reliability-harness]](#judge-reliability-harness).
  - Self-preference [[self-preference]](#self-preference) matters little while people write the
    briefs; it matters if Copilot-rewritten briefs are scored.
- **Determinism:**
  - Fixed decoding reduces but doesn't remove inconsistency: pairwise preferences flipped 13.6% of
    the time across repeated runs [[coin-flip-judge]](#coin-flip-judge).
  - Model choice was the largest source of variance, and changing the rating scale shifted
    measured bias by up to 0.93 points [[judge-design-choices]](#judge-design-choices).
  - So re-validate on every model change.
- **Consistency isn't validity.** Local judges with 92–97% self-consistency correlated with humans
  at only 0.28–0.34 [[consistency-vs-reliability]](#consistency-vs-reliability). Human calibration
  is still needed; Anthropic and OpenAI both say to start small and keep calibrating
  [[anthropic-evals]](#anthropic-evals), [[openai-evals]](#openai-evals).

**Proposed repeat-run gates** (about 100 briefs × 5 runs):
- applicability agreement ≥ 95%;
- lever rating identical ≥ 85%, and within one ≥ 98%;
- overall score standard deviation ≤ 0.5.

**Proposed human calibration:** 150–200 labelled briefs, weighted kappa ≥ 0.6 per lever.

## 3. Across languages

- Across 25 languages, judges averaged a Fleiss' kappa of about 0.3, worst in low-resource
  languages; neither model scale nor multilingual training fixed it [[multilingual-judge]](#multilingual-judge).
- GPT-4 judges scored non-English output higher, and needed calibration against native speakers
  [[hada-multilingual]](#hada-multilingual).
- With the content held constant, judgments of coherence and instruction-following reversed
  rankings across Estonian, Finnish and Hungarian, while surface metrics stayed stable
  [[finno-ugric]](#finno-ugric). Lever judgments are of that pragmatic kind, so expect drift.
- Translating and then judging beat out-of-distribution judging in 13 of 16 languages for toxicity
  detection [[translate-then-detect]](#translate-then-detect). That's a different task: validate
  before relying on it.

**The test:**
- **Briefs:** 80 English briefs (20 one-line, 30 chat, 30 Cowork) with each lever deliberately
  present, vague or absent.
- **Translation:** professionally translated or native-reviewed, back-translated, with names, file
  references and dates unchanged.
- **Runs:** each judged three times per language.

**Proposed pass marks per language:**
- applicability agreement ≥ 90%;
- lever rating exact ≥ 80%, within one ≥ 95%, weighted kappa ≥ 0.7;
- mean score difference within ±0.5 (90% equivalence test);
- no more than 5% of briefs moving by more than 2 points;
- spread across languages no more than 1.5× the English repeat-run spread.

## 4. Existing prompt-scoring tools

- **Microsoft Prompt Coach** coaches towards goals, context and expectations, and checks
  Responsible AI compliance. It publishes no numeric scoring [[ms-prompt-coach]](#ms-prompt-coach).
- **Google** uses four areas, says "you don't need to use all four in every prompt", and offers a
  "Make this a power prompt" rewriter [[google-workspace-prompts]](#google-workspace-prompts).
- **OpenAI** offers a prompt optimiser [[openai-gpt5-guide]](#openai-gpt5-guide).
- None of the vendor tools found publishes a per-element numeric rubric.

## 5. Risks

1. **"Not needed" inflation:** the judge may mark levers not needed to avoid low scores. Track the
   rate per lever, sample it, and include adversarial examples.
2. **Boundary leakage** between Expectations, Deliverable and Goal.
3. **Context outside the brief:** Cowork's clarifying questions, earlier tasks, custom
   instructions and skills [[ms-cowork-use]](#ms-cowork-use). A terse brief that refers to an
   earlier task may be fine.
4. **Guardrails versus approvals:** Cowork's approval prompts partly replace written guardrails.
   Coach guardrails only where the action is risky.
5. **Model drift:** re-run the test sets on every model or prompt change.
6. **Comparability:** scores change from the old holistic 1–10. Re-baseline and label the version.

## Gaps

- **GCSE's origin:** the original publication and date of GCSE couldn't be confirmed. It's commonly
  attributed to Copilot Lab around 2023; unverified.
- **Researcher:** no Microsoft prompting guidance for Researcher was found.
- **Read in part only:**
  - the arXiv papers, read as abstracts;
  - Anthropic's grading-tips section;
  - OpenAI's deep-research FAQ, which returned 403.
- **Excluded:** a withdrawn paper (arXiv 2606.19544).

## References

Titles of the research papers were checked against arXiv on 17 November 2026. The same list,
with the tags the product uses to choose which references to show, is in `references.json`.

### Microsoft

- <a id="ms-prompts-support"></a>**Get started writing prompts in Microsoft 365 Copilot**. Microsoft Support. https://support.microsoft.com/en-us/microsoft-365-copilot/get-started-writing-prompts-in-microsoft-365-copilot
- <a id="ms-prompts-training"></a>**Write prompts that get results**. Microsoft Learn. https://learn.microsoft.com/en-us/training/modules/get-ready-work-microsoft-365-copilot/4-write-prompts-that-get-results
- <a id="ms-cowork-overview"></a>**Copilot Cowork overview**. Microsoft Learn. https://learn.microsoft.com/en-us/copilot/cowork/
- <a id="ms-cowork-start"></a>**Get started with Cowork**. Microsoft Learn. https://learn.microsoft.com/en-us/copilot/cowork/get-started
- <a id="ms-cowork-use"></a>**Use Cowork**. Microsoft Learn. https://learn.microsoft.com/en-us/copilot/cowork/use-cowork
- <a id="ms-prompt-coach"></a>**Prompt Coach agent template**. Microsoft Learn. https://learn.microsoft.com/en-us/plugins/agent-template-prompt-coach
- <a id="ms-foundry-evaluators"></a>**Custom evaluators (Azure AI Foundry)**. Microsoft Learn. https://learn.microsoft.com/en-us/azure/foundry/concepts/evaluation-evaluators/custom-evaluators

### Model providers

- <a id="anthropic-multi-agent"></a>**How we built our multi-agent research system**. Anthropic. https://www.anthropic.com/research/multi-agent-research-system
- <a id="anthropic-prompting"></a>**Prompting best practices**. Anthropic. https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices
- <a id="anthropic-evals"></a>**Develop tests**. Anthropic. https://platform.claude.com/docs/en/test-and-evaluate/develop-tests
- <a id="openai-gpt5-guide"></a>**GPT-5 prompting guide**. OpenAI. https://developers.openai.com/cookbook/examples/gpt-5/gpt-5_prompting_guide
- <a id="openai-evals"></a>**Evaluation best practices**. OpenAI. https://developers.openai.com/api/docs/guides/evaluation-best-practices
- <a id="google-workspace-prompts"></a>**Writing effective prompts**. Google. https://workspace.google.com/resources/ai/writing-effective-prompts/
- <a id="google-prompting-strategies"></a>**Prompting strategies (Gemini API)**. Google. https://aistudio.google.com/docs/prompting-strategies

### Research papers

- <a id="g-eval"></a>**G-Eval: NLG Evaluation using GPT-4 with Better Human Alignment**. arXiv 2303.16634. https://arxiv.org/abs/2303.16634
- <a id="mt-bench"></a>**Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena**. arXiv 2306.05685. https://arxiv.org/abs/2306.05685
- <a id="prometheus"></a>**Prometheus: Inducing Fine-grained Evaluation Capability in Language Models**. arXiv 2310.08491. https://arxiv.org/abs/2310.08491
- <a id="tick"></a>**TICKing All the Boxes: Generated Checklists Improve LLM Evaluation and Generation**. arXiv 2410.03608. https://arxiv.org/abs/2410.03608
- <a id="checkeval"></a>**CheckEval: A reliable LLM-as-a-Judge framework for evaluating text generation using checklists**. arXiv 2403.18771. https://arxiv.org/abs/2403.18771
- <a id="self-preference"></a>**LLM Evaluators Recognize and Favor Their Own Generations**. arXiv 2404.13076. https://arxiv.org/abs/2404.13076
- <a id="coin-flip-judge"></a>**The Coin Flip Judge? Reliability and Bias in LLM-as-a-Judge Evaluation**. arXiv 2606.13685. https://arxiv.org/abs/2606.13685
- <a id="judge-reliability-harness"></a>**Judge Reliability Harness: Stress Testing the Reliability of LLM Judges**. arXiv 2603.05399. https://arxiv.org/abs/2603.05399
- <a id="consistency-vs-reliability"></a>**When Consistency Does Not Mean Reliability: Evaluating Local LLM Judges Against Human Ratings**. arXiv 2609.13824. https://arxiv.org/abs/2609.13824
- <a id="judge-design-choices"></a>**How Much Do LLM-as-a-Judge Design Choices Matter? A Systematic Comparison of Prompt Designs, Rating Scales, and Models**. arXiv 2610.05094. https://arxiv.org/abs/2610.05094
- <a id="multilingual-judge"></a>**How Reliable is Multilingual LLM-as-a-Judge?**. arXiv 2505.12201. https://arxiv.org/abs/2505.12201
- <a id="hada-multilingual"></a>**Are Large Language Model-based Evaluators the Solution to Scaling Up Multilingual Evaluation?**. arXiv 2309.07462. https://arxiv.org/abs/2309.07462
- <a id="finno-ugric"></a>**Cross-Lingual Stability of LLM Judges Under Controlled Generation: Evidence from Finno-Ugric Languages**. arXiv 2602.02287. https://arxiv.org/abs/2602.02287
- <a id="translate-then-detect"></a>**Translate, then Detect: Leveraging Machine Translation for Cross-Lingual Toxicity Classification**. arXiv 2509.14493. https://arxiv.org/abs/2509.14493
