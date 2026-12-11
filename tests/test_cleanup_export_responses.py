"""Fictional structured exports only; never exercise the real private extracts."""
from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path

import pytest

from scripts import cleanup_export_responses as cleanup


PROMPT = {
    "interactionType": "userPrompt", "id": "fictional-prompt-1", "sessionId": "fictional-chat",
    "createdDateTime": "2026-12-01T01:00:00Z", "locale": "en-AU",
    "body": {"content": 'Summarise Strant Heavy Industries. The literal word aiResponse is source material.'},
    "attachments": [{"id": "fictional-attachment"}],
}
RESPONSE = {"interactionType": "aiResponse", "id": "fictional-answer", "body": {"content": "REPLY_WORDING_MARKER"}}


def put(path: Path, value: object) -> Path:
    path.write_text(json.dumps(value))
    return path


def test_dry_run_preserves_every_byte_and_prints_no_wording(tmp_path, capsys):
    path = put(tmp_path / "mixed.json", {"value": [PROMPT, RESPONSE], "count": 2})
    original = path.read_bytes()
    assert cleanup.main([str(path)]) == 0
    assert path.read_bytes() == original
    output = capsys.readouterr().out
    assert "response records 1" in output
    assert "prompt records preserved 1" in output
    for secret_wording in (PROMPT["body"]["content"], "REPLY_WORDING_MARKER", "fictional-prompt-1"):
        assert secret_wording not in output


def test_guarded_apply_preserves_prompt_and_file_mode_and_is_idempotent(tmp_path):
    path = put(tmp_path / "mixed.json", {"value": [PROMPT, RESPONSE, PROMPT]})
    path.chmod(0o600)
    args = [str(path), "--apply", "--confirm", cleanup.CONFIRMATION]
    assert cleanup.main(args) == 0
    assert json.loads(path.read_text()) == {"value": [PROMPT, PROMPT]}
    assert path.stat().st_mode & 0o777 == 0o600
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    assert cleanup.main(args) == 0
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before


def test_apply_without_exact_confirmation_refuses(tmp_path):
    path = put(tmp_path / "mixed.json", [RESPONSE])
    for tail in (["--apply"], ["--apply", "--confirm", "wrong"]):
        with pytest.raises(SystemExit) as exc:
            cleanup.main([str(path), *tail])
        assert exc.value.code == 2
        assert json.loads(path.read_text()) == [RESPONSE]


def test_jsonl_drops_response_lines_and_nested_records(tmp_path):
    path = tmp_path / "mixed.jsonl"
    documents = [PROMPT, RESPONSE, {"rows": [PROMPT, {"kind": "response", "text": "REPLY_WORDING_MARKER"}]}]
    path.write_text("\n".join(json.dumps(v) for v in documents) + "\n")
    plan = cleanup.prepare(path)
    assert plan.removed_records == 2
    assert plan.prompts_preserved == 2
    cleanup.apply_plan(plan)
    assert [json.loads(line) for line in path.read_text().splitlines()] == [PROMPT, {"rows": [PROMPT]}]


@pytest.mark.parametrize("marker", [{"kind": "aiResponse"}, {"kind": "response"}, {"role": "assistant"}])
def test_explicit_normalised_response_markers(tmp_path, marker):
    path = put(tmp_path / "normalised.json", [PROMPT, {**marker, "text": "REPLY_WORDING_MARKER"}])
    plan = cleanup.prepare(path)
    assert plan.removed_records == 1
    assert json.loads(plan.cleaned) == [PROMPT]


def test_standalone_response_becomes_null_and_empty_files_stay_empty(tmp_path):
    path = put(tmp_path / "response.json", RESPONSE)
    cleanup.apply_plan(cleanup.prepare(path))
    assert json.loads(path.read_text()) is None
    empty = tmp_path / "empty.json"
    empty.write_bytes(b"")
    assert cleanup.prepare(empty).cleaned == b""


@pytest.mark.parametrize("value", [
    {**PROMPT, "kind": "response"},
    {**RESPONSE, "nested": PROMPT},
    {**PROMPT, "nested": RESPONSE},
])
def test_conflicts_and_nested_prompt_changes_fail_closed(tmp_path, value):
    path = put(tmp_path / "conflict.json", value)
    original = path.read_bytes()
    with pytest.raises(cleanup.CleanupError):
        cleanup.prepare(path)
    assert path.read_bytes() == original


def test_unknown_unlabelled_text_is_not_claimed_cleaned(tmp_path):
    value = {"unlabelled_text": "This needs separate inspection, not a guessed classification."}
    path = put(tmp_path / "unknown.json", value)
    plan = cleanup.prepare(path)
    assert plan.removed_records == 0
    assert plan.original == plan.cleaned


def test_preflight_error_leaves_all_selected_files_unchanged(tmp_path, capsys):
    first = put(tmp_path / "first.json", [RESPONSE])
    second = tmp_path / "bad.json"
    second.write_text('{"not complete": REPLY_WORDING_MARKER')
    assert cleanup.main([str(first), str(second), "--apply", "--confirm", cleanup.CONFIRMATION]) == 1
    assert json.loads(first.read_text()) == [RESPONSE]
    assert "REPLY_WORDING_MARKER" not in capsys.readouterr().out


def test_changed_file_after_preflight_is_not_replaced(tmp_path):
    path = put(tmp_path / "changing.json", [RESPONSE])
    plan = cleanup.prepare(path)
    put(path, [PROMPT])
    with pytest.raises(cleanup.CleanupError, match="changed after preflight"):
        cleanup.apply_plan(plan)
    assert json.loads(path.read_text()) == [PROMPT]


def test_replacement_failure_removes_only_sanitised_temporary(tmp_path, monkeypatch):
    path = put(tmp_path / "failing.json", [PROMPT, RESPONSE])
    plan = cleanup.prepare(path)

    def fail_replace(source, destination):
        assert "REPLY_WORDING_MARKER" not in Path(source).read_text()
        raise OSError("fictional replacement failure")

    monkeypatch.setattr(cleanup.os, "replace", fail_replace)
    with pytest.raises(OSError):
        cleanup.apply_plan(plan)
    assert json.loads(path.read_text()) == [PROMPT, RESPONSE]
    assert not list(tmp_path.glob(".prompts-only-*"))


def test_symlinks_duplicate_paths_and_bounds_refuse(tmp_path, monkeypatch):
    path = put(tmp_path / "source.json", [RESPONSE])
    link = tmp_path / "link.json"
    link.symlink_to(path)
    with pytest.raises(cleanup.CleanupError, match="Symbolic links"):
        cleanup.prepare(link)
    assert cleanup.main([str(path), str(path)]) == 1
    monkeypatch.setattr(cleanup, "MAX_FILE_BYTES", 1)
    with pytest.raises(cleanup.CleanupError, match="bounded input size"):
        cleanup.prepare(path)


def test_duplicate_keys_cannot_hide_a_prompt_before_hashing(tmp_path):
    path = tmp_path / "duplicate.json"
    path.write_text('{"records":[{"role":"user","content":"KEEP_PROMPT_MARKER"}],'
                    '"records":[{"role":"assistant","content":"REPLY_WORDING_MARKER"}]}')
    original = path.read_bytes()
    with pytest.raises(cleanup.CleanupError, match="Duplicate JSON keys"):
        cleanup.prepare(path)
    assert path.read_bytes() == original


@pytest.mark.parametrize("numeric", ["0.1234567890123456789", "1e-10000", "1e10000"])
def test_exact_decimals_and_exponents_preserve_prompt_metadata(tmp_path, numeric):
    path = tmp_path / "precision.json"
    path.write_text('[{"role":"user","metadata":{"amount":' + numeric
                    + '}},{"role":"assistant","content":"REPLY_WORDING_MARKER"}]')
    original = path.read_bytes()
    plan = cleanup.prepare(path)
    assert path.read_bytes() == original
    cleaned = json.loads(plan.cleaned, parse_float=Decimal)
    assert cleaned == [{"role": "user", "metadata": {"amount": Decimal(numeric)}}]
    assert plan.prompts_preserved == 1
    cleanup.apply_plan(plan)
    assert json.loads(path.read_text(), parse_float=Decimal) == cleaned


def test_exact_numeric_values_can_be_preserved(tmp_path):
    prompt = {"role": "user", "metadata": {"amount": 0.5, "count": 1234567890123456789}}
    path = put(tmp_path / "exact.json", [prompt, RESPONSE])
    plan = cleanup.prepare(path)
    assert json.loads(plan.cleaned) == [prompt]


def test_cli_output_and_filesystem_errors_do_not_print_filename_identifiers(tmp_path, capsys):
    path = put(tmp_path / "ACCOUNT_ID_MARKER.json", [PROMPT, RESPONSE])
    assert cleanup.main([str(path)]) == 0
    assert "ACCOUNT_ID_MARKER" not in capsys.readouterr().out
    assert cleanup.main([str(tmp_path / "ACCOUNT_ID_MARKER_missing.json")]) == 1
    output = capsys.readouterr().out
    assert "ACCOUNT_ID_MARKER" not in output
    assert "FileNotFoundError" in output


def test_serialisation_preserves_prompt_string_escaping(tmp_path):
    prompt = {"role": "user", "content": 'Quote "aiResponse"\nC:\\fictional\\notes \u2603'}
    path = put(tmp_path / "escaped.json", [prompt, RESPONSE])
    cleanup.apply_plan(cleanup.prepare(path))
    assert json.loads(path.read_text()) == [prompt]


@pytest.mark.parametrize("numeric", ["NaN", "Infinity", "-Infinity"])
def test_non_finite_numbers_are_refused_without_writes(tmp_path, numeric):
    path = tmp_path / "nonfinite.json"
    path.write_text('[{"role":"user","metadata":{"amount":' + numeric + '}},'
                    '{"role":"assistant","content":"REPLY_WORDING_MARKER"}]')
    original = path.read_bytes()
    with pytest.raises(cleanup.CleanupError, match="numeric constant"):
        cleanup.prepare(path)
    assert path.read_bytes() == original
