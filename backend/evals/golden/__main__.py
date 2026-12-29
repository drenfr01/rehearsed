"""CLI entrypoint for the Golden Pedagogical Evaluation Suite."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from evals.golden.runner import EvalBackend, run_golden_evals


def main() -> None:
    """Parse CLI flags, run golden evals, and print or write the JSON report."""
    parser = argparse.ArgumentParser(description="Run Rehearsed golden pedagogical evaluations.")
    parser.add_argument(
        "--backend",
        choices=tuple(b.value for b in EvalBackend),
        default=EvalBackend.DRY_RUN.value,
        help="Evaluation backend adapter to execute.",
    )
    parser.add_argument("--output", type=Path, default=None, help="Optional JSON report path.")
    parser.add_argument("--judge", action="store_true", help="Enable optional Gemini LLM-as-judge scoring.")
    args = parser.parse_args()

    backend = EvalBackend(args.backend)
    report = asyncio.run(run_golden_evals(backend=backend, use_judge=args.judge))
    payload = json.dumps(report.to_dict(), indent=2) + "\n"
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload, encoding="utf-8")
    else:
        sys.stdout.write(payload)


if __name__ == "__main__":
    main()
