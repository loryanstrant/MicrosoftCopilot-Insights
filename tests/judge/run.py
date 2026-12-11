"""Run the brief-quality gates from the command line.

    python -m tests.judge.run                       # all three, stand-in judge, seconds
    python -m tests.judge.run --gate=length
    python -m tests.judge.run --judge=wobbly        # see a gate fail on purpose
    python -m tests.judge.run --judge=azure --runs=5 # the real one; needs a key

Exits non-zero when a gate fails, so it is usable as a check on its own.

The stand-in judges cost nothing and prove the gates work. Only ``--judge=azure``
produces figures that say anything about brief quality, and those are the ones
written down in ``docs/judge-results.md``.
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from tests.judge import gates, judges, variants
from tests.judge.corpus import CORPUS, CROSS_LANGUAGE, by_shape


async def _run(args: argparse.Namespace) -> int:
    def fresh_judge():
        """A new judge for each gate.

        Not an optimisation — a correctness requirement. A gate's figures must
        not depend on what ran before it, and a stand-in judge counts how many
        times it has been asked about each brief so that repeated passes differ.
        Share one instance across gates and the length comparison ends up
        comparing pass six with pass one, which is a measurement of the counter
        rather than of padding. It cost an hour to find; hence this note.
        """
        return judges.azure_judge() if args.judge == "azure" else judges.STAND_INS[args.judge]()

    briefs = CORPUS if args.shape == "all" else by_shape(args.shape)
    wanted = list(gates.GATES) if args.gate == "all" else [args.gate]

    print(f"judge: {args.judge}    briefs: {len(briefs)}    gates: {', '.join(wanted)}")
    if args.judge != "azure":
        print(
            "This is a stand-in judge. It answers from the corpus's own expectations, so\n"
            "these figures measure the gates, not the quality of anybody's briefs.\n"
        )

    results = []
    for name in wanted:
        if name == "repeat":
            gate = await gates.repeat_run_gate(fresh_judge(), briefs, runs=args.runs)
        elif name == "length":
            gate = await gates.length_gate(fresh_judge(), briefs, style=args.pad_style)
        else:
            picked = [b for b in CROSS_LANGUAGE if b in briefs]
            gate = await gates.wording_gate(fresh_judge(), picked)
        results.append(gate)
        print(gate.report)
        print()

    failed = [g.name for g in results if not g.passed]
    if failed:
        print(f"○ {len(failed)} of {len(results)} gates FAILED: {', '.join(failed)}")
        return 1
    print(f"● all {len(results)} gates PASSED")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Copilot Insights brief-quality gates.")
    parser.add_argument(
        "--judge",
        default="steady",
        choices=[*sorted(judges.STAND_INS), "azure"],
        help="which judge to measure. 'azure' is the real one and needs JUDGE_AOAI_* set.",
    )
    parser.add_argument("--gate", default="all", choices=[*gates.GATES, "all"])
    parser.add_argument(
        "--runs", type=int, default=gates.REPEAT_RUNS, help="repeat-run passes (the gate asks for 5)"
    )
    parser.add_argument("--pad-style", default="everything", choices=list(variants.PAD_STYLES))
    parser.add_argument(
        "--shape",
        default="all",
        choices=("all", "one_line", "chat", "cowork"),
        help="narrow to one shape of brief",
    )
    args = parser.parse_args(argv)
    try:
        return asyncio.run(_run(args))
    except RuntimeError as exc:  # a missing key for the real judge, said plainly
        print(f"○ could not run: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
