"""Local deployment-owner commands for email prompt evaluation and activation."""

import argparse
import asyncio
import json
import os
import re
import sys
import unicodedata
from pathlib import Path
from typing import Never, cast
from uuid import UUID

from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from eshopi_agent.prompt_eval import CaseResult, compare, complete, evaluate
from eshopi_agent.prompt_eval_cases import DATASETS, JUDGE, Dataset, verify_definitions
from eshopi_agent.shared.database import database_url
from eshopi_agent.shared.email_execution import safe_model_id
from eshopi_agent.shared.prompt_versions import (
    Capability,
    EvaluationRunRow,
    PromptStore,
)
from eshopi_agent.worker.email_classification import has_sensitive_content


class CommandParser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        self.exit(
            2, "Invalid command arguments. Use --help for the operator contract.\n"
        )


def parser() -> argparse.ArgumentParser:
    root = CommandParser(description=__doc__)
    commands = root.add_subparsers(dest="command", required=True)
    for name in ("list", "register", "evaluate", "compare", "activate", "restore"):
        command = commands.add_parser(name)
        if name != "compare":
            command.add_argument(
                "--capability", required=True, choices=("classification", "reply")
            )
        if name in {"register", "evaluate", "restore"}:
            command.add_argument("--version", required=True)
        if name == "register":
            command.add_argument("--instructions-file", type=Path, required=True)
        if name == "evaluate":
            command.add_argument("--dataset", required=True)
            command.add_argument("--judge-model")
        if name in {"compare", "activate"}:
            command.add_argument("--baseline-run", type=UUID, required=True)
            command.add_argument("--candidate-run", type=UUID, required=True)
        if name in {"activate", "restore"}:
            command.add_argument("--expected-activation", type=int, required=True)
    return root


def dataset_for(capability: str, revision: str) -> Dataset:
    for dataset in DATASETS:
        if dataset.capability == capability and dataset.revision == revision:
            return dataset
    raise ValueError(
        "The packaged dataset revision is unavailable for this capability."
    )


def reviewed_prompt(path: Path, protected: tuple[str, ...]) -> str:
    try:
        with path.open("rb") as stream:
            text = stream.read(32001).decode("utf-8")
    except (OSError, UnicodeError):
        raise ValueError("A readable UTF-8 prompt file is required.") from None
    value = text.strip()
    if (
        len(text.encode("utf-8")) > 32000
        or not 1 <= len(value) <= 8000
        or has_sensitive_content(value)
        or re.search(
            r"(?im)^\s*[A-Z][A-Z_]*(?:KEY|TOKEN|PASSWORD|SECRET|DATABASE_URL)\s*=",
            value,
        )
        or any(secret and secret in value for secret in protected)
        or any(
            unicodedata.category(char).startswith("C") and char not in "\r\n\t"
            for char in value
        )
    ):
        raise ValueError("The prompt file contains invalid or protected content.")
    return value


def verify_activation(baseline: EvaluationRunRow, candidate: EvaluationRunRow) -> None:
    if not compare(baseline, candidate)["eligible"]:
        raise ValueError("The evaluation evidence is ineligible for activation.")


async def run(args: argparse.Namespace) -> int:
    raw_url = os.environ.get("ESHOPI_DATABASE_URL", "")
    url = database_url(raw_url)
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    protected = (key, raw_url, url.password or "")
    async with PromptStore(url) as store:
        await store.authorize()
        if args.command == "compare":
            reports = await store.reports(args.baseline_run, args.candidate_run)
            output = compare(*reports)
        else:
            capability = cast(Capability, args.capability)
            match args.command:
                case "list":
                    output = await store.inventory(capability)
                    output["datasets"] = [
                        d.revision for d in DATASETS if d.capability == capability
                    ]
                case "register":
                    if (
                        not re.fullmatch(
                            r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", args.version
                        )
                        or safe_model_id(args.version, protected) is None
                    ):
                        raise ValueError("A valid prompt version label is required.")
                    await store.register(
                        capability,
                        args.version,
                        reviewed_prompt(args.instructions_file, protected),
                    )
                    output = {"version": args.version}
                case "evaluate":
                    return await run_evaluation(store, args, capability, key, protected)
                case "activate":
                    output = await store.transition(
                        capability,
                        args.expected_activation,
                        evidence=(args.baseline_run, args.candidate_run),
                        verify=verify_activation,
                    )
                case "restore":
                    output = await store.transition(
                        capability,
                        args.expected_activation,
                        restore_version=args.version,
                    )
                case _:
                    raise ValueError("Invalid operator command.")
        print(json.dumps(output))
        return 0


async def run_evaluation(
    store: PromptStore,
    args: argparse.Namespace,
    capability: Capability,
    key: str,
    protected: tuple[str, ...],
) -> int:
    judge_model = safe_model_id(args.judge_model, protected)
    model = safe_model_id(os.environ.get("OPENAI_MODEL", "").strip(), protected)
    if not key or model is None:
        raise ValueError("Protected evaluation provider settings are required.")
    if (capability == "reply" and judge_model is None) or (
        capability == "classification" and args.judge_model is not None
    ):
        raise ValueError("Specify a valid judge model for reply evaluation only.")
    dataset = dataset_for(capability, args.dataset)
    judge = JUDGE if capability == "reply" else None
    verify_definitions(dataset, judge)
    run_id, instructions = await store.begin_run(
        capability,
        args.version,
        dataset.revision,
        dataset.checks,
        judge.revision if judge else None,
        model,
        judge_model,
    )
    try:
        results = await evaluate(
            dataset, instructions, key, model, judge_model, protected
        )
    except (ValueError, RuntimeError):
        results = [
            CaseResult(
                case_id=case.id, outcome="unevaluated", reason="runner_unavailable"
            )
            for case in dataset.cases
        ]
    finished = complete(results)
    try:
        await store.finish_run(
            run_id, [case.model_dump(mode="json") for case in results], finished
        )
    except (SQLAlchemyError, ValueError):
        print(json.dumps({"run_id": str(run_id), "state": "unverified"}))
        return 1
    print(
        json.dumps(
            {"run_id": str(run_id), "state": "complete" if finished else "incomplete"}
        )
    )
    return 0 if finished else 1


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        return asyncio.run(run(args), loop_factory=loop_factory)
    except IntegrityError:
        print(
            "The requested change conflicts with existing prompt records.",
            file=sys.stderr,
        )
    except SQLAlchemyError:
        print("The prompt database operation failed.", file=sys.stderr)
    except ValueError as error:
        print(str(error), file=sys.stderr)
    except KeyboardInterrupt:
        print("The operator command was interrupted.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
