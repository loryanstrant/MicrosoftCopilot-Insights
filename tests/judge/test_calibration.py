"""Calibration machinery only; never calls a real model in CI."""
import json
from types import SimpleNamespace

import pytest

from shared.language import VALIDATED_LANGUAGES, read_language
from tests.judge import calibrate, gates, harness, japanese, judges
from tests.judge.azure_evidence import AzureEvidenceJudge, configuration
from worker import analysis as wa


def test_japanese_has_the_same_ids_shapes_bands_and_guardrails():
    assert len(japanese.JAPANESE) == 100
    for en, ja in zip(japanese.ENGLISH, japanese.JAPANESE, strict=True):
        assert en.id == ja.id
        assert (en.shape, en.mode, en.expect_band, en.expect_applies, en.cross_language, en.guardrails_needed) == (
            ja.shape, ja.mode, ja.expect_band, ja.expect_applies, ja.cross_language, ja.guardrails_needed)
        assert read_language([ja.text])[0] in {"ja", "zh"}
    assert sum(b.cross_language for b in japanese.JAPANESE) == 80
    assert VALIDATED_LANGUAGES == frozenset({"en"})


def test_comparison_data_has_no_company_person_or_address():
    banned = [*japanese._REPLACEMENTS, "strantheavy.example", "Strant Heavy Industries"]
    for b in (*japanese.ENGLISH, *japanese.JAPANESE):
        assert not any(name.lower() in b.text.lower() for name in banned)
        assert "@" not in b.text


def test_japanese_variants_change_wording_not_numbers():
    import re
    for b in japanese.JAPANESE:
        pad = japanese.padded([b])[b.id]
        said = japanese.reworded([b])[b.id]
        assert b.text in pad and len(pad) > len(b.text)
        assert said != b.text
        assert set(re.findall(r"\d+", pad)) == set(re.findall(r"\d+", b.text))
        assert re.findall(r"\d+", said) == re.findall(r"\d+", b.text)


async def test_existing_length_gate_accepts_japanese_padding():
    gate = await gates.length_gate(judges.steady(), japanese.JAPANESE, texts=japanese.padded())
    assert gate.passed, gate.report


def test_schema_validation_refuses_missing_and_string_booleans():
    schema = wa.analysis_schema("chat")
    good = {name: judges._empty_for(prop) for name, prop in schema["properties"].items()}
    calibrate.validate_answer(good, schema)
    bad = dict(good)
    del bad["goal"]
    with pytest.raises(ValueError):
        calibrate.validate_answer(bad, schema)
    bad = dict(good) | {"goal": dict(good["goal"]) | {"present": "false"}}
    with pytest.raises(ValueError):
        calibrate.validate_answer(bad, schema)


@pytest.mark.parametrize("endpoint", ["http://resource.openai.azure.com/", "https://resource.openai.azure.com:8443/",
    "https://untrusted.example/", "https://person:password@resource.openai.azure.com/",
    "https://resource.openai.azure.com/?secret=x", "https://gateway.example/v1/"])
def test_azure_calibration_refuses_unsafe_or_gateway_endpoint(monkeypatch, endpoint):
    monkeypatch.setenv("JUDGE_AOAI_ENDPOINT", endpoint)
    monkeypatch.setenv("JUDGE_AOAI_DEPLOYMENT", "test-deployment")
    with pytest.raises((ValueError, RuntimeError)):
        configuration()


async def test_azure_observer_drives_shipping_request_and_records_identity(monkeypatch):
    from shared.llm import AzureOpenAIProvider
    monkeypatch.setenv("JUDGE_AOAI_ENDPOINT", "https://resource.openai.azure.com/")
    monkeypatch.setenv("JUDGE_AOAI_DEPLOYMENT", "test-deployment")
    calls, options = [], []
    async def create(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(id="fake-response", model="test-model-version", usage=None,
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"goal": {}}'), finish_reason="stop")])
    async def close():
        pass
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)), close=close)
    def with_options(**kwargs):
        options.append(kwargs)
        return client
    client.with_options = with_options
    # No real client or key: only the shipping complete_json method is used.
    shipping = object.__new__(AzureOpenAIProvider)
    shipping._deployment, shipping._client = "test-deployment", client
    observer = AzureEvidenceJudge(provider=shipping)
    assert await observer.complete_json(system="unchanged", user="{}", schema={}, schema_name="test") == {"goal": {}}
    assert calls[0]["model"] == "test-deployment"
    assert calls[0]["messages"][0]["content"] == "unchanged"
    assert calls[0]["temperature"] == 0
    assert calls[0]["response_format"]["json_schema"]["strict"]
    assert calls[0]["extra_headers"]["Cache-Control"] == "no-cache, no-store"
    assert options == [{"max_retries": 0, "timeout": 240}]
    assert observer.observations[0]["returned_model"] == "test-model-version"
    assert observer.observations[0]["requested_deployment"] == "test-deployment"
    await observer.close()


def test_partial_record_is_not_a_measurement(tmp_path):
    (tmp_path / "en-repeat-1.jsonl").write_text("")
    with pytest.raises(ValueError, match="Incomplete"):
        calibrate.load_rows(tmp_path, "en-repeat", 1)


async def test_replay_only_has_as_many_answers_as_were_measured():
    b = japanese.ENGLISH[0]
    answer = {"goal": {}}
    replay = calibrate.Replay("saved", [("en-repeat", [{"brief_id": b.id, "answer": answer}])])
    user = json.dumps(harness.payload_for(b))
    assert await replay.complete_json(user=user, system=wa.system_prompt(b.mode), schema=wa.analysis_schema(b.mode), schema_name=wa.SCHEMA_NAMES[b.mode]) == answer
    with pytest.raises(ValueError, match="No saved"):
        await replay.complete_json(user=user, system=wa.system_prompt(b.mode), schema=wa.analysis_schema(b.mode), schema_name=wa.SCHEMA_NAMES[b.mode])


async def test_unmeasured_full_run_cannot_report_a_pass(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps(_manifest()))
    with pytest.raises(ValueError, match="Not measured"):
        await calibrate.report(tmp_path)


def _manifest():
    return calibrate.manifest() | {"requested_model": "test-deployment",
        "endpoint": "https://resource.openai.azure.com/openai/v1/", "provider": "Azure OpenAI",
        "cache": "no-cache and no-store request headers; SDK retries disabled"}


async def test_attempt_without_any_answer_is_not_replayed(tmp_path, monkeypatch):
    monkeypatch.setattr(calibrate, "configuration", lambda: {k: v for k, v in _manifest().items() if k not in calibrate.manifest()})
    (tmp_path / "manifest.json").write_text(json.dumps(_manifest()))
    (tmp_path / "en-repeat-1.attempts.jsonl").write_text("".join(
        json.dumps({"brief_id": b.id}) + "\n" for b in japanese.ENGLISH))
    assert await calibrate.record(tmp_path, "en-repeat", 1, resume=True) == 1
    rows = calibrate.load_rows(tmp_path, "en-repeat", 1)
    assert len(rows) == 100
    assert all(r["error"] == "AttemptOutcomeUnknown" for r in rows)


async def test_missing_manifest_cannot_be_recreated_over_attempts(tmp_path, monkeypatch):
    monkeypatch.setattr(calibrate, "configuration", dict)
    (tmp_path / "en-repeat-1.attempts.jsonl").write_text('{}\n')
    with pytest.raises(ValueError, match="missing manifest"):
        await calibrate.record(tmp_path, "en-repeat", 1, resume=True)
    assert not (tmp_path / "manifest.json").exists()


async def test_corrupt_partial_evidence_is_refused_before_more_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(calibrate, "configuration", lambda: {k: v for k, v in _manifest().items() if k not in calibrate.manifest()})
    (tmp_path / "manifest.json").write_text(json.dumps(_manifest()))
    (tmp_path / "en-repeat-1.jsonl").write_text(json.dumps({"brief_id": japanese.ENGLISH[0].id,
        "phase": "en-repeat", "pass": 1, "error": "known", "input_sha256": "wrong"}) + "\n")
    with pytest.raises(ValueError, match="current inputs"):
        await calibrate.record(tmp_path, "en-repeat", 1, resume=True)
    assert not (tmp_path / "en-repeat-1.attempts.jsonl").exists()


async def test_replay_refuses_changed_prompt_and_unused_evidence():
    b = japanese.ENGLISH[0]
    replay = calibrate.Replay("saved", [("en-repeat", [{"brief_id": b.id, "answer": {}}])])
    with pytest.raises(ValueError, match="consume all"):
        replay.assert_consumed()
    with pytest.raises(ValueError, match="differs"):
        await replay.complete_json(user=json.dumps(harness.payload_for(b)), system="changed")


async def test_azure_validation_report_recomputes_complete_recorded_matrix(tmp_path, monkeypatch):
    from worker import brief_quality as bq
    # Synthetic answers test ONLY the reporter, never model quality.
    en, ja = japanese.ENGLISH[:1], japanese.JAPANESE[:1]
    monkeypatch.setattr(calibrate, "ENGLISH", en)
    monkeypatch.setattr(calibrate, "JAPANESE", ja)
    (tmp_path / "manifest.json").write_text(json.dumps(_manifest()))
    for phase, count in calibrate.PHASES.items():
        briefs, texts = calibrate.inputs(phase)
        for number in range(1, count + 1):
            b = briefs[0]
            schema = wa.analysis_schema(b.mode)
            answer = {name: judges._empty_for(prop) for name, prop in schema["properties"].items()}
            answer["goal"] |= {"applies": True, "present": True, "specific": True, "actionable": True}
            ratings, _ = bq.read_levers(answer, mode=b.mode, guardrails_needed=b.guardrails_needed)
            row = {"brief_id": b.id, "phase": phase, "pass": number,
                "input_sha256": calibrate.digest(harness.payload_for(b, (texts or {}).get(b.id))),
                "ratings": ratings, "score": bq.brief_score(ratings), "answer": answer,
                "response": {"returned_model": "test-model-version", "requested_deployment": "test-deployment", "finish_reason": "stop",
                    "raw": json.dumps(answer), "response_id": f"fake-{phase}-{number}"}}
            (tmp_path / f"{phase}-{number}.jsonl").write_text(json.dumps(row) + "\n")
    assert await calibrate.report(tmp_path) == 0
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert summary["numerical_pass"]
    assert summary["language_enabled"] is False
    assert summary["native_review_pass"] is False
    assert summary["comparison_baseline_passes"] == [3, 4, 5]
    bad_path = tmp_path / "ja-length-1.jsonl"
    original = bad_path.read_text()
    for value in (None, "", "   "):
        bad_row = json.loads(original)
        bad_row["response"]["response_id"] = value
        bad_path.write_text(json.dumps(bad_row) + "\n")
        with pytest.raises(ValueError, match="Missing response identity"):
            await calibrate.report(tmp_path)
        assert not (tmp_path / "summary.json").exists()
    bad_row = json.loads(original)
    bad_row["response"]["returned_model"] = "different-version"
    bad_path.write_text(json.dumps(bad_row) + "\n")
    with pytest.raises(ValueError, match="different returned model"):
        await calibrate.report(tmp_path)
    bad_path.write_text(original)
    # A recorded failure makes the gate fail; it is not a zero-movement pass.
    path = tmp_path / "ja-repeat-1.jsonl"
    row = json.loads(path.read_text())
    row["error"] = "RateLimitError"
    path.write_text(json.dumps(row) + "\n")
    assert await calibrate.report(tmp_path) == 1
    assert not json.loads((tmp_path / "summary.json").read_text())["numerical_pass"]


def test_evidence_directory_refuses_overlapping_jobs(tmp_path):
    with calibrate.exclusive_run(tmp_path), pytest.raises(RuntimeError, match="Another calibration"), calibrate.exclusive_run(tmp_path):
            pytest.fail("Second owner acquired the same run")
    with calibrate.exclusive_run(tmp_path):
        pass


async def test_failed_report_removes_stale_passing_summary(tmp_path):
    (tmp_path / "summary.json").write_text('{"numerical_pass": true}')
    with pytest.raises(FileNotFoundError):
        await calibrate.report(tmp_path)
    assert not (tmp_path / "summary.json").exists()


async def test_router_evidence_is_rejected_before_reporting(tmp_path):
    saved = _manifest() | {"provider": "router", "endpoint": "https://gateway.example/v1/"}
    (tmp_path / "manifest.json").write_text(json.dumps(saved))
    with pytest.raises(ValueError, match="direct Azure"):
        await calibrate.report(tmp_path)


async def test_recorder_writes_a_pass_with_product_scores_and_never_overwrites(tmp_path, monkeypatch):
    from worker import brief_quality as bq
    en = japanese.ENGLISH[:1]
    monkeypatch.setattr(calibrate, "ENGLISH", en)
    monkeypatch.setattr(calibrate, "configuration", lambda: {k: v for k, v in _manifest().items() if k not in calibrate.manifest()})
    calls = []
    class FakeEvidence:
        def __init__(self):
            self.observations = []
        async def complete_json(self, **kwargs):
            calls.append(kwargs)
            schema = kwargs["schema"]
            answer = {name: judges._empty_for(prop) for name, prop in schema["properties"].items()}
            self.observations.append({"returned_model": "test-model-version", "requested_deployment": "test-deployment",
                "finish_reason": "stop", "raw": json.dumps(answer), "response_id": "fake-recorded-response"})
            return answer
        async def close(self):
            pass
    monkeypatch.setattr(calibrate, "AzureEvidenceJudge", FakeEvidence)
    assert await calibrate.record(tmp_path, "en-repeat", 1) == 0
    row = calibrate.load_rows(tmp_path, "en-repeat", 1)[0]
    assert row["score"] == bq.brief_score(row["ratings"])
    assert calls[0]["system"] == wa.system_prompt(en[0].mode)
    assert json.loads(calls[0]["user"]) == harness.payload_for(en[0])
    assert len((tmp_path / "en-repeat-1.attempts.jsonl").read_text().splitlines()) == 1
    with pytest.raises(ValueError, match="already has evidence"):
        await calibrate.record(tmp_path, "en-repeat", 1)
    assert await calibrate.record(tmp_path, "en-repeat", 1, resume=True) == 0
    assert len(calls) == 1


@pytest.mark.parametrize("receipts", [["unknown"], [japanese.ENGLISH[0].id] * 2])
async def test_ambiguous_attempt_receipts_never_start_more_work(tmp_path, monkeypatch, receipts):
    monkeypatch.setattr(calibrate, "configuration", lambda: {k: v for k, v in _manifest().items() if k not in calibrate.manifest()})
    (tmp_path / "manifest.json").write_text(json.dumps(_manifest()))
    (tmp_path / "en-repeat-1.attempts.jsonl").write_text("".join(json.dumps({"brief_id": bid}) + "\n" for bid in receipts))
    with pytest.raises(ValueError, match="Duplicate or unknown"):
        await calibrate.record(tmp_path, "en-repeat", 1, resume=True)
    assert not (tmp_path / "en-repeat-1.jsonl").exists()
