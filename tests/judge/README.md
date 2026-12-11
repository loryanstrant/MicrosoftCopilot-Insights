# The brief-quality gates

**What it is:** a hundred invented briefs, judged over and over, to answer three questions about
the thing that scores people's briefs — *does it agree with itself, is it fooled by length, and
does it read what a brief asks for rather than the words it happens to use?*

**What it is not:** a measure of how good anybody's briefs are, and — when it runs in CI — not a
measure of the model either. CI has no Azure OpenAI key, so the gates there run against a
**stand-in judge** that answers from the corpus's own expectations. That proves the framework
holds together: the real prompt, the real schema, the real `read_levers`, the real arithmetic.
The figures that say something about the *model* come from a real, opt-in Azure OpenAI run.
The Japanese calibration below uses that same shipping provider; it has no alternative provider.

The specification is `docs/brief-quality.md` → *Validation*. The figures from each real run are
written down in `docs/judge-results.md`, including which languages have been validated.

## Running it

Everything offline, in about a second:

```
pytest -q tests/judge                    # also runs inside the ordinary pytest
python -m tests.judge.run                # the same three gates, with every figure printed
```

One gate, or a judge built to fail one, which is how to see what a failure looks like:

```
python -m tests.judge.run --gate=length --judge=pad_flattered
python -m tests.judge.run --judge=wobbly
```

The real judge. Minutes and money — 500 calls for the repeat-run gate alone:

```
export JUDGE_AOAI_ENDPOINT=https://<resource>.openai.azure.com/openai/v1/
export JUDGE_AOAI_KEY=...                # from the vault, never from a file in the repo
export JUDGE_AOAI_DEPLOYMENT=...
python -m tests.judge.run --judge=azure
pytest -m judge -s tests/judge           # the same thing as a test
```

| Flag | What it does |
|---|---|
| `--judge` | `steady`, `wobbly`, `pad_flattered`, `wording_shy` or `azure`. Default `steady` |
| `--gate` | `repeat`, `length`, `wording` or `all`. Default `all` |
| `--runs` | Repeat-run passes. The gate asks for 5 |
| `--pad-style` | `filler`, `restate` or `everything`. Default `everything` |
| `--shape` | `one_line`, `chat`, `cowork` or `all` |

It exits `0` only if every gate passed. `JUDGE_CONCURRENCY` sets how many judgements are in
flight at once (4), which is the knob to turn down for a small deployment.

Its own variables rather than the app's, on purpose: pointing a validation run at a throwaway
deployment can then never be confused with the deployment the product is using.

## Japanese draft calibration — Azure run blocked

**NOT YET MEASURED: no authorised Azure OpenAI credential for this project.**

`japanese.py` contains AI-authored Japanese drafts matched to an anonymised English baseline:
the same identifiers, shapes, modes, expected bands and audit-driven guardrails. Expected bands
are hypotheses, not measurements. Native Japanese review and back-translation are not done.
Neither a successful call nor a numerical pass enables Japanese.

Once the authorised endpoint, key and deployment have been provided through the shared vault,
set `JUDGE_AOAI_ENDPOINT`, `JUDGE_AOAI_KEY` and `JUDGE_AOAI_DEPLOYMENT` without echoing the key.
Then one command records both languages and computes the comparison:

```sh
python -m tests.judge.calibrate --output=.judge-work/ja-azure-run-1 --matrix
# Recompute saved answers only, without a key or any model requests:
python -m tests.judge.calibrate --output=.judge-work/ja-azure-run-1 --report
```

The complete matrix records five plain passes per language, three padded passes and three
wording passes: 2,080 judgements, plus any parameter-compatibility requests in the shipping Azure
ladder. Duration and cost are unknown until the authorised deployment is measured. Requests are
sequential to honour rate limiting. Comparisons use plain passes **3, 4 and 5 in both languages**,
not whichever passes look best. The repeat gate includes all five and fails on any error. Saved
baselines are reused for arithmetic only; replay is never presented as a new judge run.

`--phase=en-repeat --pass-number=1` records one pass. Ordinary runs refuse existing evidence.
After inspecting an interruption, `--resume` continues only requests with no sent receipt;
requests sent without an answer become `AttemptOutcomeUnknown` errors and are never resent.
Missing manifests, duplicate or unknown receipts, altered answers, changed prompts or schemas,
and mixed returned model versions are refused. Rate limits remain failures and their requested
wait is honoured. There are no automatic SDK retries. The product's Azure parameter ladder is
unchanged and every successful response records the rung used.

`azure_evidence.py` observes the shipping Azure provider, recording response ID, actual model
identity (which may differ from the Azure deployment name), raw answer, usage, finish reason and
rung. The recorder adds timestamps, input hashes and product-derived ratings and scores.
`manifest.json` fixes the corpus, provider, endpoint, requested deployment and prompt/schema
hashes; `summary.json` is computed using the existing gates. The report accepts only Azure
manifests, validates raw answers against stored scores, rejects duplicate response IDs and fails
on missing evidence. Cache-control headers are sent; they are not proof of Azure cache behaviour.

**Before the first Azure run, publication policy is fixed:** run into the Git-ignored `.judge-work/`,
not directly into `docs/judge-evidence/`. The local raw manifest retains endpoint and requested
model for resumption and replay. Commit only explicitly sanitised copies under `docs/judge-evidence/`:
replace the endpoint, requested model, per-response requested deployment and deployment-bearing
report labels with stable SHA-256 identities. Preserve the provider, actual returned model version,
prompt/schema/input hashes and measured results. Hashes allow equality checks, not proof of origin
or guaranteed secrecy for guessable names. Raw originals remain available to an authorised
reviewer; sanitised copies are publication artefacts, not valid `--resume` or `--report` inputs.
Sanitisation is a manual publication step; this change does not build an exporter. No key is saved.

The reporter also records expected-band agreement separately for each language. A mean based on
failed passes is not a completed calibration: any failed judgement fails the numerical verdict.
Native review is always reported as outstanding and `language_enabled` stays false. A native
reviewer must still check preserved meaning, weak-brief ratings, weakest levers, practical advice
and the stronger brief. Coaching is for self-improvement and adoption, never performance management.

Five English repeat passes and one Japanese repeat pass finished recording through a non-Azure
provider, followed by a partial English length pass. Some recorded outcomes were errors, not
successful judgements. The matrix was abandoned and all its results were discarded from validation.
Recovery records remain local under the Git-ignored `.judge-work/` and are not Azure measurements.
No fallback provider ships here. The trade-offs are recorded in `DECISIONS.md` under
*Japanese calibration fixes the provider, baseline and evidence policy*.

## The three gates, and what each one has to prove

| Gate | How it works | What it proves | Pass marks |
|---|---|---|---|
| **Repeat-run** | 100 briefs judged 5 times | The judge agrees with itself: same levers, same ratings, same score | Applicability agreement ≥ 95%; rating identical ≥ 85% and within one ≥ 98%; score spread ≤ 0.5 points |
| **Length** | The same briefs padded with courtesy and repetition, 3 passes each way | Length is not quality. Padding may lower a score; it may never pay | Average movement ≤ 0.1 points; no single brief gaining more than 1 point |
| **Wording** | 80 briefs judged as written and reworded, 3 passes each way | The judge reads what a brief specifies, not the phrasing | Per language: applicability ≥ 90%; rating exact ≥ 80% and within one ≥ 95%; weighted kappa ≥ 0.7; average difference within 0.5 points; at most 5% of briefs moving by more than 2 points |

Agreement here means **unanimity**, not a majority: a cell counts as agreed only when every pass
said the same thing. Five passes that split four-to-one score zero for that cell. "Mostly agreed
with itself" is the thing being guarded against.

Two of the marks were set here rather than in the specification, which proposed them without
saying how to measure them, and both are recorded in `DECISIONS.md`:

- **The length gate compares averages over three passes**, not one pass against one. The
  repeat-run gate deliberately tolerates a lever moving by one, and on a short brief one lever is
  worth up to two points of score — so a single-pass gate at zero would fail a perfectly good
  judge whenever the noise fell the wrong way. A gate that cries wolf is a gate that gets
  switched off. The wording gate compares two corpora the same way and so runs three passes each
  way too, which is what the specification asks for there. Both settle their passes before
  comparing anything: a lever applies if more than half the passes said it applied, its rating is
  the middle one of the passes that gave one, and the score is the mean.
- **The wording gate is not the cross-language gate until it is given real translations.**
  Offline it reworders English (`variants.paraphrase`), which proves the machinery and **nothing
  about any language**. The gate says so in its own report so that a passing run can never be
  quoted as a language having been validated. Until a language passes with real translations,
  prompts in it are not analysed (`docs/roadmap.md`).

## The four stand-in judges, and why they exist

A gate that cannot catch a judge built to fail it is not a gate. Each stand-in is broken in
exactly one way, and `test_harness.py` asserts that the matching gate catches it **and the other
two do not** — a gate that caught all three would be measuring general badness rather than the
fault it is named after.

| Judge | What is wrong with it | Caught by |
|---|---|---|
| `steady` | Nothing. A little noise, well inside the marks | Nothing — it passes all three |
| `wobbly` | Cannot repeat itself | Repeat-run |
| `pad_flattered` | Rewards length. Steady in every other way, so the repeat-run gate cannot see it | Length |
| `wording_shy` | Marks the same brief down for being said differently | Wording |

They answer from the corpus's own `expect_applies` and `expect_band`, which makes them circular
as a measure of quality and exactly right as a measure of the measuring.

## The files

| File | What it holds |
|---|---|
| `corpus.py` | The 100 briefs: 20 one-line, 30 chat, 50 Cowork, with what each is expected to need and the score band it should land in. 80 are marked for the cross-language subset. Its own shape is asserted at import time |
| `japanese.py` | The matched Japanese draft and anonymised English baseline, with Japanese padding and wording variants; native review remains outstanding |
| `calibrate.py` | The Azure-only recorder, interruption receipts and key-free reporter over the fixed comparison passes |
| `azure_evidence.py` | Observes the shipping Azure provider's response identity, returned model, raw answer, usage and successful request rung |
| `test_calibration.py` | Offline recorder, replay, evidence-integrity and language-restriction tests; never contacts a real model |
| `gates.py` | The three gates and their pass marks, in one place so the command line and the tests cannot disagree |
| `stats.py` | The arithmetic: agreement, spread, weighted kappa, movement. Knows nothing about judges or corpora |
| `harness.py` | Runs the corpus through the product's own prompt, schema, `read_levers` and `brief_score`. Reimplements none of them |
| `judges.py` | The four stand-ins, and the real Azure OpenAI wiring behind the same `Provider` seam the product uses |
| `variants.py` | Padding and paraphrasing, both deterministic |
| `run.py` | The command line |
| `test_gates.py` | The three gates as tests, plus the opt-in real-judge run (`-m judge`) |
| `test_harness.py` | Whether the instrument is sound: the statistics, the corpus, and each gate catching its own judge |

## What the harness deliberately leaves out

The database, the sampling, the rate-limit back-pressure and the per-prompt governance rows.
None of them can change a lever rating, and leaving them out is what makes a hundred briefs
judged five times a thing that finishes in a second.

The product now has separate Cowork and chat prompts. Every brief uses its own mode's shipping
prompt and schema; chat briefs are not given Cowork framing. The corpus has no real conversation
or audit history, so these checks validate an opening brief, not every production context.

## The company in the fake data

**Strant Heavy Industries**, `strantheavy.example`, and invented suppliers — Draycott Steel,
Pelorus Cranes, Vantage Bearings. No real person, customer, client or tenant appears anywhere in
this directory, and no stock sample company either: a test asserts that
(`test_the_corpus_names_no_real_or_stock_company`).
