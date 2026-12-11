"""Prepare or explicitly apply response removal in named private JSON exports.

No directory discovery, API access, model calls or backup copies. This only
recognises explicitly typed response records; it is not a complete purge tool.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, DecimalException
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
from typing import Any

CONFIRMATION = "REMOVE_EXPORTED_RESPONSES"
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_TOTAL_BYTES = 128 * 1024 * 1024
_DROP = object()


class CleanupError(ValueError):
    """A safe refusal whose message never contains source wording."""


def _record_type(value: dict[str, Any]) -> tuple[bool, bool]:
    prompt = (value.get("interactionType") == "userPrompt"
              or value.get("kind") in ("prompt", "userPrompt")
              or value.get("role") == "user")
    response = (value.get("interactionType") == "aiResponse"
                or value.get("kind") in ("response", "aiResponse")
                or value.get("role") == "assistant")
    if prompt and response:
        raise CleanupError("Contradictory prompt and response record markers")
    return prompt, response


def _prompt_hashes(value: Any) -> Counter[str]:
    hashes: Counter[str] = Counter()
    if isinstance(value, dict):
        prompt, _ = _record_type(value)
        if prompt:
            canonical = _dumps(value, sort_keys=True)
            hashes[hashlib.sha256(canonical.encode()).hexdigest()] += 1
        for item in value.values():
            hashes.update(_prompt_hashes(item))
    elif isinstance(value, list):
        for item in value:
            hashes.update(_prompt_hashes(item))
    return hashes


def _prune(value: Any) -> tuple[Any, int]:
    if isinstance(value, dict):
        if _record_type(value)[1]:
            return _DROP, 1
        out: dict[str, Any] = {}
        removed = 0
        for key, item in value.items():
            clean, count = _prune(item)
            removed += count
            if clean is not _DROP:
                out[key] = clean
        return out, removed
    if isinstance(value, list):
        out_list: list[Any] = []
        removed = 0
        for item in value:
            clean, count = _prune(item)
            removed += count
            if clean is not _DROP:
                out_list.append(clean)
        return out_list, removed
    return value, 0


def _reject_constant(_: str) -> None:
    raise CleanupError("Non-standard JSON numeric constant")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise CleanupError("Duplicate JSON keys are not safe to rewrite")
        value[key] = item
    return value


def _exact_number(text: str) -> Decimal:
    try:
        value = Decimal(text)
    except DecimalException:
        raise CleanupError("Unsupported numeric representation") from None
    if not value.is_finite():
        raise CleanupError("Non-finite numeric representation")
    return value


def _loads(text: str) -> Any:
    return json.loads(text, parse_constant=_reject_constant, parse_float=_exact_number,
                      object_pairs_hook=_unique_object)


def _dumps(value: Any, *, sort_keys: bool = False) -> str:
    # Emit Decimal as a JSON number, never a rounded float or a quoted string.
    # All values came from the strict decoder; strings still use JSON escaping.
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise CleanupError("Non-finite numeric representation")
        return str(value)
    if isinstance(value, dict):
        keys = sorted(value) if sort_keys else value.keys()
        return "{" + ",".join(json.dumps(key, ensure_ascii=True) + ":"
                              + _dumps(value[key], sort_keys=sort_keys) for key in keys) + "}"
    if isinstance(value, list):
        return "[" + ",".join(_dumps(item, sort_keys=sort_keys) for item in value) + "]"
    return json.dumps(value, ensure_ascii=True, allow_nan=False)


@dataclass(frozen=True)
class Plan:
    path: Path
    original: bytes
    cleaned: bytes
    removed_records: int
    prompts_preserved: int
    mode: int


def prepare(path: Path) -> Plan:
    """Read one explicit file, preserve every prompt and make no writes."""
    if path.is_symlink():
        raise CleanupError("Symbolic links are not accepted")
    if not path.is_file() or path.suffix.lower() not in {".json", ".jsonl"}:
        raise CleanupError("Expected a regular JSON or JSONL file")
    if path.stat().st_size > MAX_FILE_BYTES:
        raise CleanupError("File exceeds the bounded input size")
    original = path.read_bytes()
    if len(original) > MAX_FILE_BYTES:
        raise CleanupError("File grew beyond the bounded input size")
    mode = stat.S_IMODE(path.stat().st_mode)
    if not original.strip():
        return Plan(path, original, original, 0, 0, mode)
    try:
        text = original.decode("utf-8")
        documents = ([_loads(line) for line in text.splitlines() if line.strip()]
                     if path.suffix.lower() == ".jsonl" else [_loads(text)])
        before: Counter[str] = Counter()
        after: Counter[str] = Counter()
        kept = []
        removed = 0
        for document in documents:
            before.update(_prompt_hashes(document))
            clean, count = _prune(document)
            removed += count
            if clean is not _DROP:
                after.update(_prompt_hashes(clean))
                kept.append(clean)
        if before != after:
            raise CleanupError("Cleanup would remove or alter a nested user prompt")
        if not removed:
            cleaned = original
        elif path.suffix.lower() == ".jsonl":
            cleaned = "".join(_dumps(doc) + "\n" for doc in kept).encode()
        else:
            # A standalone response becomes JSON null, not a deleted file.
            cleaned = (_dumps(kept[0] if kept else None) + "\n").encode()
    except CleanupError:
        raise
    except (UnicodeError, ValueError, RecursionError, OverflowError):
        raise CleanupError("Malformed or unsupported structured input; inspect separately") from None
    return Plan(path, original, cleaned, removed, before.total(), mode)


def apply_plan(plan: Plan) -> None:
    """Atomically replace one preflighted file; never save old-content backups."""
    if plan.path.is_symlink() or plan.path.read_bytes() != plan.original:
        raise CleanupError("Input changed after preflight; nothing written to this file")
    if not plan.removed_records:
        return
    fd, name = tempfile.mkstemp(prefix=".prompts-only-", dir=plan.path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(plan.cleaned)
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temporary, plan.mode)
        if plan.path.is_symlink() or plan.path.read_bytes() != plan.original:
            raise CleanupError("Input changed during cleanup; nothing replaced")
        os.replace(temporary, plan.path)
    finally:
        temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--confirm")
    args = parser.parse_args(argv)
    if args.apply and args.confirm != CONFIRMATION:
        parser.error("Applying requires --confirm " + CONFIRMATION)
    try:
        resolved = [path.resolve() for path in args.files]
        if len(set(resolved)) != len(resolved):
            raise CleanupError("Duplicate input files are not accepted")
        if sum(path.stat().st_size for path in args.files) > MAX_TOTAL_BYTES:
            raise CleanupError("Selected files exceed the bounded total input size")
        # Prepare every file before the first replacement, so malformed input
        # cannot cause an otherwise avoidable partially applied selection.
        plans = [prepare(path) for path in args.files]
        for ordinal, plan in enumerate(plans, start=1):
            if args.apply:
                apply_plan(plan)
            print(f"File {ordinal}: response records {plan.removed_records}; "
                  f"prompt records preserved {plan.prompts_preserved}")
        print("Applied" if args.apply else "Dry run: no files changed")
        print("Explicitly typed records only; unlabelled wording and backups are not covered.")
    except CleanupError as exc:
        print(f"Refused: {exc}")
        return 1
    except (OSError, RuntimeError) as exc:
        # Filesystem exception strings can contain identifiers from filenames.
        print(f"Refused: filesystem operation failed ({type(exc).__name__})")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
