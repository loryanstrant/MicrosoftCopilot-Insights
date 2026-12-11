# Brief quality: one framework for prompts and Cowork tasks

Decided 17 November 2026 (issue #6), after research into Microsoft's prompting guidance, the model
providers' guidance on briefing agents, and the evidence on LLM-as-judge scoring. Sources are at
the end; thresholds marked *proposed* come from the research write-up, not from a published
standard.

![One brief-quality framework](mockups/issue6-brief-quality.png)

## The framework: GCSE + 3 delegation levers

Microsoft still teaches four elements (Goal, Context, Source, Expectations) and says "all that's
required is a clear goal". It hasn't extended them for Cowork. The three delegation levers come
from what OpenAI and Anthropic say a delegated, multi-step task needs: an output, boundaries, and
a stop condition.

| Lever | What the judge checks | Chat | Cowork | Weight |
|---|---|---|---|---|
| **Goal** | The action or question is clear and unambiguous. Never "not needed" | ✔ | ✔ | 2 |
| **Context** | Why it's needed, who's involved, the situation | ✔ | ✔ | 1 |
| **Sources** | Which files, emails, meetings, people or web to use, or samples to imitate | ✔ | ✔ | 1 |
| **Expectations** | What the content should be like: audience, tone, length, structure | ✔ | ✔ | 1 |
| **Deliverable** | The artefact and where it goes: file type, recipients, channel, save location | — | ✔ | 1 |
| **Guardrails** | Boundaries: what not to touch, who must not receive it, scope or effort limits, when to check back | — | ✔ | 1 |
| **Done criteria** | How Cowork knows it has finished | — | ✔ | 1 |

**Boundaries, so the judge doesn't double-count:**

- **Deliverable** is *what artefact, and where or to whom*. **Expectations** is *what the content
  is like*. In chat, a format request counts under Expectations.
- A persona or role counts as Context; examples count as Sources; effort limits and approval
  points count as Guardrails.

**When levers apply:**

- Code fixes which levers can apply in each mode: four for chat, seven for Cowork. Chat prompts
  are never marked down for the delegation levers.
- Within those, the judge marks a lever **not needed**, with a one-line reason. Goal can never be
  not needed. So a one-line question with a clear goal can score highly.
- **Guardrails** applies to a Cowork task only when it **sends, deletes, shares or reaches
  external people**. That's decided in code from the Purview audit log, not by the judge. If the
  audit record hasn't arrived yet (Purview can lag by up to a day), applicability is re-checked
  when it does.
- **The outcome never feeds the score.** Task outcomes are unavailable in the prompts-only build.

## Rating and score

- Each lever is rated **0–3**, derived in code from two or three yes/no checks:
  0 needed but absent · 1 present but vague · 2 adequate · 3 specific and actionable.
- **Not needed is recorded as "not needed", never as 0.**
- **Score out of 10**, calculated in code over the levers that applied:
  `1 + 9 × Σ(weight × rating) ÷ Σ(weight × 3)`. Pages show how many levers applied.

  For example, a chat question with Goal 3 and Sources 2, and Context and Expectations not needed,
  gives 1 + 9 × 8 ÷ 9 = **9**.
- Results are labelled with the framework version. Scores aren't comparable with the old Prompt
  Analyser or Cowork Insights scores, so trends start again from version 1.

## Judge design

- **One structured call per conversation**, returning for each lever: whether it applied (with a
  reason when it didn't), a quote from the brief as evidence, the yes/no checks, the rating and a
  coaching tip. The reason comes before the rating.
- **Written anchors** for every rating level of every lever, plus 6–10 fixed example briefs. These
  include short questions that should score high and long, padded briefs that should score low.
  The judge prompt also says plainly that length is not quality.
- **For Cowork, the judge sees** the opening user prompt, bounded later user prompts and permitted
  audit metadata, never Copilot answers or clarifying questions. Earlier tasks and skills it refers to are noted by name only.
- The lowest temperature the model allows, a pinned model, and a recorded judge-prompt version.
  Changing any of these triggers re-analysis (capped per run).
- The shared no-identifiers rule applies to every tip and summary. The stronger rewritten brief
  is shown only to its owner and keeps their specifics.

## Validation

**Before version 1, automated:** gates in CI and on every model or prompt change.

1. **Repeat-run test set:** about 100 fictional briefs, each run five times. *Proposed* gates:
   - agreement on whether each lever applies ≥ 95%;
   - lever rating identical ≥ 85%, and within one ≥ 98%;
   - overall score standard deviation ≤ 0.5.
2. **Length test:** padded copies of the same briefs must not score higher.
3. **Cross-language test:** 80 English briefs (20 one-line, 30 chat, 30 Cowork) translated and
   back-translated, each judged three times per language. *Proposed* pass marks, per language:
   - applicability agreement ≥ 90%;
   - lever rating exact ≥ 80%, within one ≥ 95%, weighted kappa ≥ 0.7;
   - mean score difference within ±0.5;
   - no more than 5% of briefs moving by more than 2 points.

   If a language passes, prompts in it are scored and coached in that language. If it fails,
   prompts in it aren't analysed and are flagged *not analysed* (`docs/roadmap.md`).

   **The flag shipped on 21 November 2026, and a language that has not been tested counts as not
   passed.** `shared/language.py` holds the list of languages the framework has been checked in —
   `en` and nothing else today, because this test has not been run. A brief in any other language
   is given no Brief score, is never sent to the model, and says on the task and in the coverage
   banner why it has none. Adding a language to that list re-opens every brief already held back,
   on the next ordinary run. Scheduled runs are classified rather than scored, so they are never
   held back.

**Japanese calibration preparation (22 November 2026):** `tests/judge/japanese.py` holds an
AI-authored draft matched to an anonymised English baseline, including expected bands and Japanese
padding/wording variants. `python -m tests.judge.calibrate --output=.judge-work/ja-azure-run-1
--matrix` records and compares both through the shipping Azure provider. **NOT YET MEASURED: no
authorised Azure OpenAI credential for this project.** Native review and back-translation are also
not done. `docs/judge-results.md` records these gaps; the English-only policy is unchanged.

**After version 1, human:** calibration against real feedback. A "was this tip useful?" control on
coaching gives that signal, so it needs to ship by 1.0. **It shipped on 20 November 2026**: a
Yes / No under every tip on a person's own coaching page, stored in `coaching_feedback` against the
task and a hash of the tip's wording, so an answer to a tip that has since been re-worded is not
read as a verdict on the new words. Nothing reads the answers back yet, and nothing should until
the calibration is done by hand — a page totalling them up is the first step towards the
performance use `docs/implementation/07-privacy-and-data.md` forbids.

**Watch in production:** the rate of "not needed" per lever (a judge can dodge low scores by
marking levers not needed), and score drift after any model change.

## Sources

The full research, with every source, is in
[research/brief-quality-research.md](research/brief-quality-research.md). The reference list the
product links to is [research/references.json](research/references.json).

### References in the product

Users and administrators should be able to see why they're scored the way they are. All of this
shipped on 20 November 2026:

- **About → Methodology** lists every reference in `references.json`, grouped as Microsoft, model
  providers and research papers, each with a link and the date the list was last checked.
- **Coaching** (the lever tips, and *A stronger way to ask*) links to the Microsoft guidance tagged
  `coaching`: Microsoft's own prompting guidance first, so the advice points people at material
  their organisation already trusts. It is a fold-away block under the tips, **Where this advice
  comes from**, closing with a link to the full list on About.
- **Prompt quality** links to the methodology from its info tips — the *Average brief* figure and
  *The seven levers* chart.
- Ship `references.json` with the app rather than fetching it, and keep it in step with this
  document. It is read once at start-up (`shared/references.py`) and served from
  `GET /metrics/references`; a malformed file is a start-up failure rather than a page with nothing
  on it.
