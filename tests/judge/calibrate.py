"""Record real judge passes, then report the existing gates without more calls.

python -m tests.judge.calibrate --output=.judge-work/ja-azure-run-1 --phase=en-repeat --pass-number=1
python -m tests.judge.calibrate --output=.judge-work/ja-azure-run-1 --report

Five plain passes per language; three padded and three reworded passes. The
last three plain passes are the baseline for each comparison, rather than
buying identical extra calls. Replays below are ONLY arithmetic over saved
real answers, never presented as fresh model runs. Native review is separate.
"""
from __future__ import annotations

import argparse
import asyncio
import fcntl
import hashlib
import json
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from tests.judge import gates, harness, stats, variants
from tests.judge.azure_evidence import AzureEvidenceJudge, configuration
from tests.judge.japanese import ENGLISH, JAPANESE, padded, reworded
from worker import analysis as wa
from worker import brief_quality as bq

PHASES = {f"{lang}-{kind}": 5 if kind == "repeat" else 3
          for lang in ("en", "ja") for kind in ("repeat", "length", "wording")}


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def inputs(phase):
    lang, kind = phase.split("-")
    briefs = ENGLISH if lang == "en" else JAPANESE
    if kind == "wording":
        briefs = tuple(b for b in briefs if b.cross_language)
    texts = None
    if kind == "length":
        texts = variants.pad_all(briefs) if lang == "en" else padded(briefs)
    elif kind == "wording":
        texts = variants.paraphrase_all(briefs) if lang == "en" else reworded(briefs)
    return briefs, texts


def manifest():
    # JSON normalisation makes tuples compare identically after disk read-back.
    return json.loads(json.dumps({
        "corpus": [asdict(b) | {"expect_applies": sorted(b.expect_applies)} for b in ENGLISH],
        "japanese": [asdict(b) | {"expect_applies": sorted(b.expect_applies)} for b in JAPANESE],
        "variants": {phase: inputs(phase)[1] for phase in PHASES},
        "prompt_versions": wa.PROMPT_VERSIONS,
        "prompt_hashes": {mode: digest(wa.system_prompt(mode)) for mode in wa.MODES},
        "schema_hashes": {mode: digest(wa.analysis_schema(mode)) for mode in wa.MODES},
        "framework_version": bq.FRAMEWORK_VERSION,
        "native_review": "not performed; AI-authored draft",
        "back_translation": "not performed",
    }, ensure_ascii=False))


def validate_answer(answer, schema):
    """Fail closed on incomplete or ill-typed structured output.

    Product arithmetic remains read_levers/brief_score; this checks whether a
    run actually measured an answer, rather than rewarding missing fields.
    """
    kind = schema["type"]
    if kind == "object":
        if not isinstance(answer, dict) or set(answer) != set(schema["required"]):
            raise ValueError("The judge answer has missing or unexpected fields.")
        for name, field in schema["properties"].items():
            validate_answer(answer[name], field)
    elif kind == "array":
        if not isinstance(answer, list):
            raise ValueError("Expected an array in the judge answer.")
        for item in answer:
            validate_answer(item, schema["items"])
    else:
        expected = {"boolean": bool, "string": str, "integer": int}[kind]
        if type(answer) is not expected:
            raise ValueError(f"Expected {kind} in the judge answer.")
        if "enum" in schema and answer not in schema["enum"]:
            raise ValueError("Invalid enum in the judge answer.")
        if "minimum" in schema and answer < schema["minimum"]:
            raise ValueError("Judge answer below minimum.")
        if "maximum" in schema and answer > schema["maximum"]:
            raise ValueError("Judge answer above maximum.")


@contextmanager
def exclusive_run(output):
    """One recorder or reporter owns this evidence directory at a time."""
    output.mkdir(parents=True, exist_ok=True)
    with (output / ".calibration.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Another calibration owns this evidence directory.") from exc
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


async def record(output: Path, phase: str, number: int, *, resume: bool = False):
    with exclusive_run(output):
        (output / "summary.json").unlink(missing_ok=True)
        return await _record(output, phase, number, resume=resume)


async def _record(output: Path, phase: str, number: int, *, resume: bool = False):
    if not 1 <= number <= PHASES[phase]:
        raise ValueError("Pass number outside the required run count.")
    output.mkdir(parents=True, exist_ok=True)
    target = output / f"{phase}-{number}.jsonl"
    # Never overwrite paid evidence or blindly replay an uncertain run.
    attempts = output / f"{phase}-{number}.attempts.jsonl"
    if (target.exists() or attempts.exists()) and not resume:
        raise ValueError("That pass already has evidence; inspect it before choosing explicit continuation.")
    current = manifest() | configuration()
    metadata = output / "manifest.json"
    if metadata.exists():
        if json.loads(metadata.read_text()) != current:
            raise ValueError("Corpus, prompt, schema or model differs from the saved run.")
    else:
        if any(output.glob("*.jsonl")):
            raise ValueError("Cannot recreate a missing manifest over existing evidence.")
        metadata.write_text(json.dumps(current, ensure_ascii=False, indent=2) + "\n")
    briefs, texts = inputs(phase)
    completed = set()
    if target.exists() or attempts.exists():
        existing = load_rows(output, phase, number, partial=True) if target.exists() else []
        completed = {r["brief_id"] for r in existing}
        if len(existing) != len(completed):
            raise ValueError("Duplicate completed evidence; cannot continue.")
        known = {b.id for b in briefs}
        if not completed <= known:
            raise ValueError("Unknown brief in existing evidence.")
        # A sent request without a returned answer has an uncertain outcome.
        # Record the gap; never resend it or call the pass complete evidence.
        receipts = [json.loads(line)["brief_id"] for line in attempts.read_text().splitlines()] if attempts.exists() else list(known)
        if len(receipts) != len(set(receipts)) or not set(receipts) <= known:
            raise ValueError("Duplicate or unknown attempt receipt; inspect the evidence before continuing.")
        sent = set(receipts)
        for b in briefs:
            if b.id in sent - completed:
                with target.open("a") as stream:
                    stream.write(json.dumps({"brief_id": b.id, "phase": phase, "pass": number,
                        "input_sha256": digest(harness.payload_for(b, (texts or {}).get(b.id))),
                        "error": "AttemptOutcomeUnknown",
                        "finished_at": datetime.now(ZoneInfo("Australia/Sydney")).isoformat()}) + "\n")
                completed.add(b.id)
        if completed == known:
            rows = load_rows(output, phase, number)
            return int(any("error" in r for r in rows))
    pending = [b for b in briefs if b.id not in completed]
    sem = asyncio.Semaphore(1)
    start = datetime.now(ZoneInfo("Australia/Sydney"))
    count = len(completed)

    async def one(brief):
        nonlocal count
        payload = harness.payload_for(brief, (texts or {}).get(brief.id))
        schema = wa.analysis_schema(brief.mode)
        row = {"brief_id": brief.id, "phase": phase, "pass": number,
               "input_sha256": digest(payload), "started_at": datetime.now(ZoneInfo("Australia/Sydney")).isoformat()}
        async with sem:
            # One provider per in-flight call means the observation cannot be
            # picked up from a sibling that finished a moment earlier.
            child = AzureEvidenceJudge()
            with attempts.open("a") as stream:
                stream.write(json.dumps({"brief_id": brief.id, "sent_at": datetime.now(ZoneInfo("Australia/Sydney")).isoformat()}) + "\n")
            try:
                answer = await child.complete_json(system=wa.system_prompt(brief.mode),
                    user=json.dumps(payload, ensure_ascii=False, indent=1), schema=schema,
                    schema_name=wa.SCHEMA_NAMES[brief.mode])
                row["response"] = child.observations[-1]
                validate_answer(answer, schema)
                ratings, detail = bq.read_levers(answer, mode=brief.mode, guardrails_needed=brief.guardrails_needed)
                row.update(answer=answer, ratings=ratings, score=bq.brief_score(ratings),
                           weakest_lever=bq.weakest_lever(ratings), detail=detail)
            except Exception as exc:  # noqa: BLE001 - one recorded failure per brief
                # Never save error bodies, which may contain upstream auth data.
                row["error"] = type(exc).__name__
                from shared.llm import looks_rate_limited, retry_after_seconds
                if looks_rate_limited(exc):
                    wait = retry_after_seconds(exc)
                    row["retry_after_seconds"] = wait
                    # This answer remains failed; do not hide it with a retry.
                    # Hold the slot before sending another brief.
                    await asyncio.sleep(wait if wait is not None else 60)
                if child.observations:
                    row["response"] = child.observations[-1]
            finally:
                await child.close()
            row["finished_at"] = datetime.now(ZoneInfo("Australia/Sydney")).isoformat()
            with target.open("a") as stream:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            count += 1
            if count % 10 == 0 or count == len(briefs):
                print(f"{phase} pass {number}: {count}/{len(briefs)} recorded", flush=True)

    await asyncio.gather(*(one(b) for b in pending))
    rows = load_rows(output, phase, number)
    errors = sum("error" in r for r in rows)
    print(f"{phase} pass {number}: {len(rows)} answers, {errors} errors; started {start.isoformat()}")
    return int(bool(errors))


def load_rows(output, phase, number, *, partial=False):
    path = output / f"{phase}-{number}.jsonl"
    if not path.exists():
        raise ValueError(f"Not measured: {phase} pass {number}.")
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    briefs, texts = inputs(phase)
    ids = [r["brief_id"] for r in rows]
    if len(ids) != len(set(ids)) or not set(ids) <= {b.id for b in briefs} or (not partial and len(rows) != len(briefs)):
        raise ValueError(f"Incomplete or duplicate evidence: {phase} pass {number}.")
    by_id = {b.id: b for b in briefs}
    for row in rows:
        brief = by_id[row["brief_id"]]
        expected = digest(harness.payload_for(brief, (texts or {}).get(brief.id)))
        if row["input_sha256"] != expected or row["phase"] != phase or row["pass"] != number:
            raise ValueError("Saved evidence does not match the current inputs.")
        if "error" not in row:
            response = row["response"]
            if not isinstance(response["response_id"], str) or not response["response_id"].strip():
                raise ValueError("Missing response identity: independence is not established.")
            saved = json.loads((output / "manifest.json").read_text())
            if (response["requested_deployment"] != saved["requested_model"]
                    or response["finish_reason"] != "stop" or not response["returned_model"]):
                raise ValueError("Evidence is from a different model or incomplete answer.")
            from shared.llm import _loads
            raw_answer = _loads(response["raw"])
            validate_answer(raw_answer, wa.analysis_schema(brief.mode))
            if digest(raw_answer) != digest(row["answer"]):
                raise ValueError("Saved answer differs from the raw model response.")
            validate_answer(row["answer"], wa.analysis_schema(brief.mode))
            ratings, _ = bq.read_levers(row["answer"], mode=brief.mode, guardrails_needed=brief.guardrails_needed)
            if row["ratings"] != ratings or row["score"] != bq.brief_score(ratings):
                raise ValueError("Saved score does not match product arithmetic.")
    return rows


class Replay:
    """Feed saved actual answers through existing gates; makes no model call."""
    def __init__(self, label, groups):
        self.label = label
        self.queues = {}
        for phase, rows in groups:
            briefs, texts = inputs(phase)
            by_id = {b.id: b for b in briefs}
            for row in rows:
                brief = by_id[row["brief_id"]]
                payload = harness.payload_for(brief, (texts or {}).get(brief.id))
                context = {"system": wa.system_prompt(brief.mode), "schema": wa.analysis_schema(brief.mode), "schema_name": wa.SCHEMA_NAMES[brief.mode]}
                self.queues.setdefault(digest(payload), []).append((row, context))

    async def complete_json(self, *, user, **kwargs):
        queue = self.queues.get(digest(json.loads(user)))
        if not queue:
            raise ValueError("No saved judgement for this input and pass.")
        row, context = queue.pop(0)
        if digest(kwargs) != digest(context):
            raise ValueError("Replay request differs from product prompt/schema.")
        if "error" in row:
            raise RuntimeError("Recorded judge error: " + row["error"])
        return row["answer"]

    def assert_consumed(self):
        if any(self.queues.values()):
            raise ValueError("Gate did not consume all supplied evidence.")


async def report(output):
    with exclusive_run(output):
        (output / "summary.json").unlink(missing_ok=True)
        return await _report(output)


async def _report(output):
    saved = json.loads((output / "manifest.json").read_text())
    current = manifest() | configuration(endpoint=saved.get("endpoint", ""), deployment=saved.get("requested_model", ""))
    if any(saved.get(k) != v for k, v in current.items()):
        raise ValueError("Saved manifest differs from current corpus/prompt/schema.")
    groups = {phase: [load_rows(output, phase, n) for n in range(1, count + 1)]
              for phase, count in PHASES.items()}
    label = "recorded real answers / " + saved["requested_model"]
    reports = []
    bands = {}
    for lang, briefs in (("en", ENGLISH), ("ja", JAPANESE)):
        plain = groups[f"{lang}-repeat"]
        rep = Replay(label, [(f"{lang}-repeat", rows) for rows in plain])
        reports.append(await gates.repeat_run_gate(rep, briefs))
        rep.assert_consumed()
        rep = Replay(label, [(f"{lang}-repeat", rows) for rows in plain[-3:]] +
                     [(f"{lang}-length", rows) for rows in groups[f"{lang}-length"]])
        reports.append(await gates.length_gate(rep, briefs, texts=inputs(f"{lang}-length")[1]))
        rep.assert_consumed()
        subset = tuple(b for b in briefs if b.cross_language)
        base = [[r for r in rows if by_cross(r["brief_id"])] for rows in plain[-3:]]
        rep = Replay(label, [(f"{lang}-repeat", rows) for rows in base] +
                     [(f"{lang}-wording", rows) for rows in groups[f"{lang}-wording"]])
        reports.append(await gates.wording_gate(rep, subset, texts=inputs(f"{lang}-wording")[1],
                                               language=f"reworded {lang}"))
        rep.assert_consumed()
        means = stats.mean_scores([{r["brief_id"]: r for r in rows if "error" not in r} for rows in plain])
        bands[lang] = {"in_expected_band": sum(b.expect_band[0] <= means.get(b.id, -1) <= b.expect_band[1] for b in briefs),
                       "total": len(briefs), "means": means}
    english = tuple(b for b in ENGLISH if b.cross_language)
    base = [[r for r in rows if by_cross(r["brief_id"])] for rows in groups["en-repeat"][-3:]]
    ja = [[r for r in rows if by_cross(r["brief_id"])] for rows in groups["ja-repeat"][-3:]]
    rep = Replay(label, [("en-repeat", rows) for rows in base] + [("ja-repeat", rows) for rows in ja])
    translations = {b.id: b.text for b in JAPANESE if b.cross_language}
    reports.append(await gates.wording_gate(rep, english, texts=translations, language="Japanese draft vs English"))
    rep.assert_consumed()
    all_rows = [r for passes in groups.values() for rows in passes for r in rows]
    response_ids = [r["response"]["response_id"] for r in all_rows if "response" in r]
    if len(response_ids) != len(set(response_ids)):
        raise ValueError("Duplicate response ids: independence is not established.")
    returned_models = {r["response"]["returned_model"] for r in all_rows if "response" in r}
    if len(returned_models) != 1:
        raise ValueError("Evidence uses different returned model versions.")
    result = {"gates": [asdict(g) | {"passed": g.passed} for g in reports], "bands": bands,
              "comparison_baseline_passes": [3, 4, 5],
              "numerical_pass": all(g.passed for g in reports), "native_review_pass": False,
              "language_enabled": False,
              "returned_models": sorted(returned_models)}
    (output / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    for g in reports:
        print(g.report + "\n")
    print("Native review and back-translation: NOT YET MEASURED. Japanese remains disabled.")
    return int(not result["numerical_pass"])


def by_cross(bid):
    return any(b.id == bid and b.cross_language for b in ENGLISH)


async def matrix(output, *, resume=False):
    for phase, count in PHASES.items():
        for number in range(1, count + 1):
            await record(output, phase, number, resume=resume)
    return await report(output)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--phase", choices=PHASES)
    parser.add_argument("--pass-number", type=int)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--report", action="store_true")
    mode.add_argument("--matrix", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if not (args.report or args.matrix) and (args.phase is None or args.pass_number is None):
        parser.error("Choose --report, --matrix, or a phase and pass number.")
    job = matrix(args.output, resume=args.resume) if args.matrix else report(args.output) if args.report else record(
        args.output, args.phase, args.pass_number, resume=args.resume)
    try:
        return asyncio.run(job)
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"○ Not measured: {type(exc).__name__}. Check configuration and evidence; no passing report written.")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
