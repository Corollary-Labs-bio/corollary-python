"""The ``corollary`` command: the developer API from a terminal."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional

from . import __version__
from .client import Corollary, CorollaryError, Event

#: Exit status when a research run stopped to ask a question.
NEEDS_ANSWER = 3


def _print_json(value: Any) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False))


def _note(text: str) -> None:
    print(text, file=sys.stderr)


def parse_inputs(pairs: list[str], fields: list[dict]) -> dict:
    """``name=value`` arguments, typed by what the model declares.

    ``name=@path`` reads the value from a file, which is how a structure or a
    long sequence is passed. Numbers become numbers only where the model says
    the input is a number, so an accession such as ``1234`` stays text.
    """
    declared = {f["name"]: f for f in fields}
    inputs: dict = {}
    for pair in pairs:
        name, sep, value = pair.partition("=")
        if not sep or not name:
            raise SystemExit(f'Inputs are written name=value; got "{pair}".')
        field = declared.get(name)
        if field is None:
            known = ", ".join(declared) or "none"
            raise SystemExit(f'This model has no input "{name}". Its inputs: {known}.')
        if field.get("type") == "file":
            raise SystemExit(f'"{name}" is a file upload, which this command does not send yet. Run the model from its page instead.')
        if value.startswith("@"):
            path = Path(value[1:]).expanduser()
            if not path.is_file():
                raise SystemExit(f"No file at {path}.")
            value = path.read_text()
        if field.get("type") == "number":
            try:
                inputs[name] = int(value) if value.strip().lstrip("+-").isdigit() else float(value)
            except ValueError:
                raise SystemExit(f'"{name}" takes a number; got "{value}".') from None
        else:
            inputs[name] = value
    missing = [f["name"] for f in fields if f.get("required") and f["name"] not in inputs]
    if missing:
        raise SystemExit(f"Missing required input{'s' if len(missing) > 1 else ''}: {', '.join(missing)}. See: corollary describe <model>")
    return inputs


def write_outputs(outputs: dict, directory: Path) -> list[Path]:
    """Save a model run's outputs: text as files, everything together as JSON."""
    directory.mkdir(parents=True, exist_ok=True)
    written = []
    for name, value in outputs.items():
        if isinstance(value, str) and len(value) > 200:
            suffix = ".pdb" if value.lstrip().startswith(("ATOM", "HEADER", "MODEL", "REMARK", "CRYST1")) else ".cif" if value.lstrip().startswith("data_") else ".txt"
            path = directory / f"{name}{suffix}"
            path.write_text(value)
            written.append(path)
    path = directory / "outputs.json"
    path.write_text(json.dumps(outputs, indent=2, ensure_ascii=False))
    written.append(path)
    return written


def _summarise(value: Any) -> str:
    if isinstance(value, str):
        return value if len(value) <= 200 else f"{value[:80].rstrip()}… ({len(value):,} characters)"
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 200 else f"{text[:120]}… ({len(text):,} characters of JSON)"


# ------------------------------------------------------------------ commands


def cmd_me(client: Corollary, args) -> int:
    me = client.me()
    if args.json:
        _print_json(me)
    else:
        credits = me.get("credits", {})
        print(f"{me.get('plan', {}).get('name', '?')} plan · {credits.get('available', 0):,} credits available · {credits.get('reserved', 0):,} reserved · key \"{me.get('key', {}).get('name', '')}\"")
    return 0


def cmd_describe(client: Corollary, args) -> int:
    model = client.model(args.model)
    if args.json:
        _print_json(model)
        return 0
    print(f"{model['name']} ({model['id']})")
    if model.get("summary"):
        print(model["summary"])
    print(f"Licence: {model.get('licence') or 'see the model page'} · {model.get('url')}")
    print("\nInputs")
    for f in model.get("inputs", []):
        extra = f" [{' | '.join(f['options'])}]" if f.get("options") else ""
        print(f"  {f['name']}  ({f['type']}{', required' if f.get('required') else ''}){extra}  {f.get('help') or f.get('label') or ''}".rstrip())
    print("\nOutputs")
    for f in model.get("outputs", []):
        print(f"  {f['name']}  ({f['type']})  {f.get('description') or ''}".rstrip())
    return 0


def cmd_run(client: Corollary, args) -> int:
    inputs = parse_inputs(args.inputs, client.model(args.model).get("inputs", []))
    _note(f"Running {args.model}…")
    run = client.run_model(args.model, inputs, mode="async" if args.background else None, wait=not args.background)
    return _report_model_run(run, args)


def cmd_model_run(client: Corollary, args) -> int:
    run = client.model_run(args.id)
    if args.wait:
        run = client.wait_for_model_run(run)
    return _report_model_run(run, args)


def _report_model_run(run: dict, args) -> int:
    if args.json:
        _print_json(run)
    elif run["status"] == "running":
        print(f"{run['id']} is running. Read it with: corollary model-run {run['id']} --wait")
    elif run["status"] == "succeeded":
        for note in run.get("adjusted_inputs") or []:
            _note(f"Adjusted: {note}")
        outputs = run.get("outputs") or {}
        for name, value in outputs.items():
            print(f"{name}: {_summarise(value)}")
        if args.out:
            for path in write_outputs(outputs, Path(args.out)):
                _note(f"Saved {path}")
        if run.get("credits") is not None:
            _note(f"{run['credits']:,} credits")
    else:
        _note(f"{run['status']}: {run.get('error') or 'no reason given'}")
    return 0 if run["status"] in ("succeeded", "running") else 1


def _show_tool(event: Event) -> None:
    if event.event == "tool.started":
        _note(f"\n  → {event.data.get('tool')}")
    elif event.data.get("status") == "failed":
        _note(f"  ✗ {event.data.get('tool')}: {event.data.get('error') or 'failed'}")


def _finish_run(client: Corollary, run: dict, args, streamed: bool) -> int:
    if args.json:
        _print_json(run)
    elif not streamed:
        print((run.get("output") or {}).get("text") or "")
    else:
        print()
    if args.out and run.get("status") != "running":
        for path in client.download_all(run, Path(args.out)):
            _note(f"Saved {path}")
    status = run.get("status")
    if status == "requires_action":
        action = run.get("required_action") or {}
        _note(f"\nThe agent is waiting for a decision ({action.get('tool')}):")
        _note(json.dumps(action.get("input"), indent=2, ensure_ascii=False))
        _note(f"\nAnswer it with:  corollary respond {run['id']} '<answer as JSON>'")
        _note("Answer shapes: https://corollary-labs.com/developers/docs/runs-guide")
        return NEEDS_ANSWER
    if status == "failed":
        error = run.get("error") or {}
        _note(f"\nFailed: {error.get('code', '')} {error.get('message', '')}".rstrip())
        return 1
    if not args.json:
        _note(f"\nThread {run.get('thread_id')} · continue with --thread")
    return 0


def _follow(client: Corollary, run: dict, args) -> int:
    if args.background:
        if args.json:
            _print_json(run)
        else:
            print(f"{run['id']} is running. Read it with: corollary get {run['id']}")
        return 0
    if args.json:
        return _finish_run(client, client.wait_for_run(run), args, streamed=False)
    final = client.stream(run["id"], on_text=lambda text: (sys.stdout.write(text), sys.stdout.flush()), on_tool=_show_tool)
    return _finish_run(client, final or client.run(run["id"]), args, streamed=True)


def cmd_ask(client: Corollary, args) -> int:
    question = sys.stdin.read() if args.question == "-" else args.question
    if not question.strip():
        raise SystemExit("Nothing to ask.")
    run = client.ask(question, thread_id=args.thread, approvals="auto" if args.auto else None, timezone=args.timezone, wait=False)
    return _follow(client, run, args)


def cmd_respond(client: Corollary, args) -> int:
    try:
        answer = json.loads(args.answer)
    except ValueError:
        raise SystemExit("The answer is JSON, for example '{\"approved\": true}'.") from None
    run = client.respond(args.id, answer, approvals="auto" if args.auto else None, wait=False)
    return _follow(client, run, args)


def cmd_get(client: Corollary, args) -> int:
    return _finish_run(client, client.run(args.id), args, streamed=False)


def cmd_cancel(client: Corollary, args) -> int:
    run = client.cancel(args.id)
    print(f"{run['id']}: {run['status']}")
    return 0


def cmd_download(client: Corollary, args) -> int:
    print(client.download(args.file, args.out))
    return 0


# ------------------------------------------------------------------ entry


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="corollary",
        description="Run open scientific AI models and Corollary's research agent from a terminal. Needs COROLLARY_API_KEY (https://corollary-labs.com/developers/keys).",
    )
    parser.add_argument("--version", action="version", version=f"corollary {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="command")

    def add(name: str, func, help: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help, description=help)
        p.set_defaults(func=func)
        p.add_argument("--json", action="store_true", help="print the API's JSON instead of a summary")
        return p

    add("me", cmd_me, "Show the plan and the credits left.")

    p = add("describe", cmd_describe, "Show a model's inputs and outputs.")
    p.add_argument("model", help="model id: the last part of its page URL, e.g. esmfold2")

    p = add("run", cmd_run, "Run one model.")
    p.add_argument("model", help="model id, e.g. esmfold2")
    p.add_argument("inputs", nargs="*", metavar="name=value", help="an input; name=@file reads the value from a file")
    p.add_argument("-o", "--out", metavar="DIR", help="save the outputs in this directory")
    p.add_argument("--background", action="store_true", help="start the run and return at once")

    p = add("model-run", cmd_model_run, "Read a model run started with --background.")
    p.add_argument("id")
    p.add_argument("--wait", action="store_true", help="wait until it finishes")
    p.add_argument("-o", "--out", metavar="DIR", help="save the outputs in this directory")

    p = add("ask", cmd_ask, "Ask the research agent a question.")
    p.add_argument("question", help='the question, or "-" to read it from standard input')
    p.add_argument("--thread", metavar="ID", help="continue this thread")
    p.add_argument("--auto", action="store_true", help="approve plans automatically, so the run never stops to ask")
    p.add_argument("--timezone", metavar="ZONE", help="IANA time zone, e.g. Europe/Rome")
    p.add_argument("-o", "--out", metavar="DIR", help="save the files the run makes in this directory")
    p.add_argument("--background", action="store_true", help="start the run and return at once")

    p = add("respond", cmd_respond, "Answer a question a run stopped on.")
    p.add_argument("id", help="the run that is waiting")
    p.add_argument("answer", help="the answer as JSON, e.g. '{\"approved\": true}'")
    p.add_argument("--auto", action="store_true", help="approve later plans automatically")
    p.add_argument("-o", "--out", metavar="DIR", help="save the files the run makes in this directory")
    p.add_argument("--background", action="store_true", help="return at once")

    p = add("get", cmd_get, "Read a research run.")
    p.add_argument("id")
    p.add_argument("-o", "--out", metavar="DIR", help="save the files the run made in this directory")

    p = add("cancel", cmd_cancel, "Cancel a research run.")
    p.add_argument("id")

    p = add("download", cmd_download, "Save a file a run made.")
    p.add_argument("file", help="a file id (art_…) or its URL")
    p.add_argument("-o", "--out", metavar="PATH", help="a directory or a file path (default: here)")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(Corollary(), args)
    except ValueError as err:
        _note(str(err))
        return 2
    except CorollaryError as err:
        _note(f"{err.type}: {err.message}")
        if err.type == "insufficient_credits":
            _note("See your balance with: corollary me")
        return 1
    except KeyboardInterrupt:
        _note("\nInterrupted. The run carries on; read it later with `corollary get` or stop it with `corollary cancel`.")
        return 130
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
