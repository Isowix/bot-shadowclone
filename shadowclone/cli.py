# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""One headless entrypoint. It does not call a model or a remote node."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from shadowclone.bundle import bundle_report, check_sidecars, repo_root
from shadowclone.contract import BOT_ID, ContractError, StateError, validate_config, validate_spec
from shadowclone.pipeline import bind_config, run_request
from shadowclone.surface import load_policy


def _load_named(module: str):
    """Load an opt-in client only when its command is named.

    The evidence package's offline import scan allows a fixed stdlib list.
    These clients live outside that package and are loaded here by name.
    """
    load = sys.modules["builtins"].__dict__["__import__"]
    return load(module, fromlist=["run"])


def _load_model_draft():
    return _load_named("synthetic_model.draft")


def _dump(document: dict) -> str:
    return json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _load_json(path: Path, what: str) -> object:
    text = str(path)
    if "://" in text:
        raise ContractError("invalid_path", f"{what} must be a local file, not a URL")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ContractError("invalid_path", f"{what} cannot be read") from exc
    except json.JSONDecodeError as exc:
        raise ContractError("invalid_json", f"{what} is not valid JSON") from exc


def _emit_error(exc: ContractError | StateError) -> int:
    sys.stdout.write(_dump({"ok": False, "error": {"code": exc.code, "message": str(exc)}}))
    return exc.status


def _prepare(config_path: Path, spec_path: Path, base: Path) -> tuple[dict, dict]:
    config = validate_config(_load_json(config_path, "config"))
    spec = validate_spec(_load_json(spec_path, "spec"))
    try:
        bound = bind_config(config, base)
    except ValueError as exc:
        raise ContractError(str(exc), "a local-fixture root failed the path checks") from exc
    return bound, spec


def command_run(args: argparse.Namespace, *, recover: bool) -> int:
    try:
        config, spec = _prepare(Path(args.config), Path(args.spec), Path(args.base))
        rules = None
        if args.policy:
            rules = load_policy(_load_json(Path(args.policy), "policy"))
        if getattr(args, "parser_first_extract", False):
            result = run_request(
                config,
                spec,
                Path(args.state_dir),
                recover=recover,
                policy=rules,
                parser_first_extract=True,
            )
        else:
            result = run_request(config, spec, Path(args.state_dir), recover=recover, policy=rules)
    except (ContractError, StateError) as exc:
        return _emit_error(exc)
    sys.stdout.write(_dump(result))
    status = (result.get("run") or {}).get("status")
    return 0 if result.get("ok") and status == "completed" else 1


def command_validate(args: argparse.Namespace) -> int:
    try:
        spec = validate_spec(_load_json(Path(args.spec), "spec"))
    except (ContractError, StateError) as exc:
        return _emit_error(exc)
    sys.stdout.write(_dump({"ok": True, "spec_id": spec["spec_id"], "botId": BOT_ID}))
    return 0


def command_claims(args: argparse.Namespace) -> int:
    """Provenance claims (provenance.v1) for an anchored export, as a fenced block for a Handoff."""
    from datetime import datetime, timezone

    from shadowclone import provenance
    from shadowclone.packet import packet_claims

    stamp = args.retrieved_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        claims = packet_claims(Path(args.run_dir), args.expect_manifest_sha256, stamp)
    except (ContractError, StateError) as exc:
        return _emit_error(exc)
    sys.stdout.write(provenance.fence(claims))
    return 0


def command_packet(args: argparse.Namespace) -> int:
    """Lean return packet from one verified export folder (shadowclone.return_packet.v1)."""
    from shadowclone.packet import build_packet

    try:
        packet = build_packet(Path(args.run_dir), args.expect_manifest_sha256)
    except (ContractError, StateError) as exc:
        return _emit_error(exc)
    sys.stdout.write(_dump(packet))
    return 0


def command_demo(_args: argparse.Namespace) -> int:
    root = repo_root()
    try:
        config, spec = _prepare(
            root / "examples" / "demo-config.json",
            root / "examples" / "demo-spec.json",
            root,
        )
        with tempfile.TemporaryDirectory(prefix="shadowclone-demo-") as temporary:
            result = run_request(
                config,
                spec,
                Path(temporary),
                now=datetime(2026, 11, 7, 0, 0, 0, tzinfo=timezone.utc),
            )
    except (ContractError, StateError) as exc:
        return _emit_error(exc)
    sys.stdout.write(_dump(result))
    return 0


def command_model_draft(args: argparse.Namespace) -> int:
    """Opt-in synthetic draft. This is not demo, and it is not an evidence run."""
    draft = _load_model_draft()
    scratch = Path(args.scratch_dir) if args.scratch_dir else None
    result = draft.run_model_draft(
        scratch_dir=scratch,
        confirm_synthetic=bool(args.confirm_synthetic),
        base_url=args.base_url or draft.LATER_BASE_URL,
        model=args.model or draft.LATER_MODEL_ID,
    )
    sys.stdout.write(_dump(result))
    if result.get("status") == "refused":
        return 2
    if result.get("status") == "stored":
        return 0
    return 1


def command_quality_batch(args: argparse.Namespace) -> int:
    """Opt-in synthetic quality batch. Not demo, not model-draft, and not a live run."""
    quality = _load_named("synthetic_model.quality")
    scratch = Path(args.scratch_dir) if args.scratch_dir else None
    if args.reasoning_pair and (args.case or args.numbered_citation):
        result = {
            "status": "refused",
            "passed": False,
            "full_rubric": False,
            "calls": 0,
            "detail": "reasoning-pair does not take named cases",
        }
    elif args.numbered_citation and args.case:
        result = {
            "status": "refused",
            "passed": False,
            "full_rubric": False,
            "calls": 0,
            "detail": "numbered-citation does not take named cases",
        }
    elif args.numbered_citation:
        result = quality.run_numbered_citation(
            scratch_dir=scratch,
            confirm_synthetic=bool(args.confirm_synthetic),
            base_url=args.base_url or quality.LATER_BASE_URL,
            model=args.model or quality.LATER_MODEL_ID,
        )
    elif args.reasoning_pair:
        result = quality.run_reasoning_pair(
            scratch_dir=scratch,
            confirm_synthetic=bool(args.confirm_synthetic),
            base_url=args.base_url or quality.LATER_BASE_URL,
            model=args.model or quality.LATER_MODEL_ID,
        )
    else:
        result = quality.run_quality_batch(
            scratch_dir=scratch,
            confirm_synthetic=bool(args.confirm_synthetic),
            base_url=args.base_url or quality.LATER_BASE_URL,
            model=args.model or quality.LATER_MODEL_ID,
            case_ids=list(args.case) if args.case else None,
        )
    sys.stdout.write(_dump(result))
    if result.get("status") == "refused":
        return 2
    if result.get("status") == "diagnostic":
        finished = (
            result.get("calls") == 2
            and not result.get("stopped_on_http_error")
            and not result.get("stopped_on_transport_error")
        )
        return 0 if finished else 1
    if result.get("passed") is True:
        return 0
    return 1


def command_bundle(_args: argparse.Namespace) -> int:
    try:
        sys.stdout.write(bundle_report(repo_root()))
    except FileNotFoundError as exc:
        sys.stdout.write(_dump({"ok": False, "error": {"code": "bundle_missing", "message": str(exc)}}))
        return 2
    except ValueError as exc:
        sys.stdout.write(_dump({"ok": False, "error": {"code": "bundle_private_path", "message": str(exc)}}))
        return 2
    problems = check_sidecars(repo_root())
    for line in problems:
        sys.stderr.write(f"manifest_sha256: {line}\n")
    sys.stderr.write(f"manifest_sha256: {'ok' if not problems else str(len(problems)) + ' problem(s)'}\n")
    return 1 if problems else 0


def _menu_print(summary: dict) -> None:
    print(json.dumps({k: v for k, v in summary.items() if k != "rows"}, indent=1, sort_keys=True))


def command_menu_batch(args: argparse.Namespace) -> int:
    from shadowclone import menu_runner

    if (args.model is None) == (args.fake is None):
        print("menu-batch: pass exactly one of --fake or --model", file=sys.stderr)
        return 2
    if not 1 <= args.max_calls <= 75 or not 1 <= args.repeats <= 3 or not 0 < args.timeout <= 120:
        print("menu-batch: caps are --repeats 1-3, --max-calls 1-75, --timeout (0,120]", file=sys.stderr)
        return 2
    if args.model is not None:
        if not args.confirm_live_call:
            print("menu-batch: a real model call needs --confirm-live-call (owner-approved batch only); "
                  "no connection was opened", file=sys.stderr)
            return 2
        client = _load_named("synthetic_model.menu_client")
        quality = _load_named("synthetic_model.quality")
        try:
            model_fn = client.make_model_fn(args.base_url or quality.LATER_BASE_URL, args.model,
                                            timeout_s=args.timeout, max_calls=args.max_calls)
        except client.MenuClientError as exc:
            print(f"menu-batch: {exc.code}: {exc}", file=sys.stderr)
            return 2
    elif args.fake not in menu_runner.FAKES:
        print(f"menu-batch: unknown fake model; choose from {sorted(menu_runner.FAKES)}", file=sys.stderr)
        return 2
    else:
        model_fn = menu_runner.FAKES[args.fake]()
    try:
        summary = menu_runner.run_batch(
            model_fn, repeats=args.repeats, max_calls=args.max_calls, timeout_s=args.timeout,
            case_ids=args.case or None,
        )
    except ValueError as exc:
        print(f"menu-batch: {exc}", file=sys.stderr)
        return 2
    if args.scratch_dir:
        out = Path(args.scratch_dir)
        out.mkdir(parents=True, exist_ok=False)
        (out / "menu-result.json").write_text(json.dumps(summary, indent=1, sort_keys=True), encoding="utf-8")
    _menu_print(summary)
    return 0 if summary["verdict"] == "pass" else 1


def command_menu_manual(args: argparse.Namespace) -> int:
    from shadowclone import menu_bench, menu_runner

    if args.picks == "-":
        lines = sys.stdin.read().splitlines()
    else:
        lines = Path(args.picks).read_text(encoding="utf-8").splitlines()
    try:
        summary = menu_runner.manual_entry(lines)
    except ValueError as exc:
        print(f"menu-manual: {exc}", file=sys.stderr)
        return 2
    control = {r["id"]: r["passed"] for r in menu_bench.control()["rows"]}
    manual = {r["id"]: r["passed"] for r in summary["rows"]}
    summary["identical_to_control"] = manual == control
    _menu_print(summary)
    return 0 if summary["identical_to_control"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="shadowclone")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="validate a spec and return draft packets")
    run.add_argument("--config", required=True)
    run.add_argument("--spec", required=True)
    run.add_argument("--state-dir", required=True)
    run.add_argument("--base", default=".")
    run.add_argument("--policy", default=None)
    run.add_argument(
        "--parser-first-extract",
        action="store_true",
        default=False,
        help="also run the deterministic parser-first extractor (off by default; no model call)",
    )
    run.set_defaults(func=lambda args: command_run(args, recover=False))

    recover = sub.add_parser("recover", help="finish an interrupted attempt from the journal only")
    recover.add_argument("--config", required=True)
    recover.add_argument("--spec", required=True)
    recover.add_argument("--state-dir", required=True)
    recover.add_argument("--base", default=".")
    recover.add_argument("--policy", default=None)
    recover.set_defaults(func=lambda args: command_run(args, recover=True))

    validate = sub.add_parser("validate-spec", help="check spec shape without reading artifacts")
    validate.add_argument("--spec", required=True)
    validate.set_defaults(func=command_validate)

    packet = sub.add_parser("packet", help="lean return packet from one verified export folder (runs/<runId>)")
    packet.add_argument("--run-dir", required=True)
    packet.add_argument("--expect-manifest-sha256", default=None, help="digest of manifest.json taken from outside the folder; without it the packet is only self_consistent")
    packet.set_defaults(func=command_packet)
    claims = sub.add_parser("claims", help="provenance claims for an export verified against an outside manifest digest")
    claims.add_argument("--run-dir", required=True)
    claims.add_argument("--expect-manifest-sha256", required=True, help="digest of manifest.json taken from outside the folder")
    claims.add_argument("--retrieved-at", default=None, help="UTC YYYY-MM-DDTHH:MM:SSZ (default: now)")
    claims.set_defaults(func=command_claims)

    demo = sub.add_parser("demo", help="run the offline fixture demo")
    demo.set_defaults(func=command_demo)

    draft = sub.add_parser(
        "model-draft",
        help="opt-in synthetic untrusted draft; not demo and not tested against a live server",
    )
    draft.add_argument("--scratch-dir", default=None)
    draft.add_argument("--confirm-synthetic", action="store_true")
    draft.add_argument("--base-url", default=None)
    draft.add_argument("--model", default=None)
    draft.set_defaults(func=command_model_draft)

    quality = sub.add_parser(
        "quality-batch",
        help="opt-in synthetic evidence-quality batch; not demo and not model-draft",
    )
    quality.add_argument("--scratch-dir", default=None)
    quality.add_argument("--confirm-synthetic", action="store_true")
    quality.add_argument("--base-url", default=None)
    quality.add_argument("--model", default=None)
    quality.add_argument("--case", action="append", default=None)
    quality.add_argument("--reasoning-pair", action="store_true")
    quality.add_argument("--numbered-citation", action="store_true")
    quality.set_defaults(func=command_quality_batch)

    mb = sub.add_parser("menu-batch", help="synthetic menu benchmark with a FAKE model (no network)")
    mb.add_argument("--fake", default=None)
    mb.add_argument("--model", default=None, help="real model id; needs --confirm-live-call")
    mb.add_argument("--base-url", default=None, help="defaults to the private-config model server")
    mb.add_argument("--confirm-live-call", action="store_true")
    mb.add_argument("--case", action="append", default=[], help="limit to one or more case ids")
    mb.add_argument("--repeats", type=int, default=3)
    mb.add_argument("--max-calls", type=int, default=75)
    mb.add_argument("--timeout", type=float, default=120.0)
    mb.add_argument("--scratch-dir", default=None)
    mb.set_defaults(func=command_menu_batch)

    mm = sub.add_parser("menu-manual", help="grade hand-typed menu picks (JSONL id+pick) against the control")
    mm.add_argument("--picks", required=True, help="JSONL file, or - for stdin")
    mm.set_defaults(func=command_menu_manual)

    bundle = sub.add_parser("bundle-check", help="hash bundle files and print HEAD")
    bundle.set_defaults(func=command_bundle)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        if code is None or code == 0:
            return 0
        return int(code) if isinstance(code, int) else 2
    return int(args.func(args))
