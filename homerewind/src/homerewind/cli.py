"""Command line interface: ``homerewind snapshot|watch|serve|log|diff|impact``."""

from __future__ import annotations

import argparse
import os
import signal
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from homerewind import __version__
from homerewind.gitrepo import GitError, GitRepo
from homerewind.haapi import DEFAULT_URL, HAClient
from homerewind.integration import SENSOR, TRIGGER_EVENT, Integration
from homerewind.service import SnapshotService
from homerewind.snapshot import SnapshotAborted, SnapshotResult
from homerewind.tracking import MAX_EXTRA_PATTERNS, validate_extra
from homerewind.watcher import MODES, run_watch

if TYPE_CHECKING:
    from homerewind.web.server import UiServer

DEFAULT_SOURCE = "/homeassistant"
DEFAULT_REPO = "/data/repo"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="homerewind",
        description="Version Home Assistant configuration changes in a local git repository.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--source",
        type=Path,
        default=Path(os.environ.get("HOMEREWIND_SOURCE", DEFAULT_SOURCE)),
        help=f"Home Assistant config directory (default: {DEFAULT_SOURCE})",
    )
    parser.add_argument(
        "--extra",
        action="append",
        default=[],
        metavar="PATTERN",
        help="also track YAML files matching PATTERN, e.g. 'packages/*.yaml' (repeatable)",
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=Path(os.environ.get("HOMEREWIND_REPO", DEFAULT_REPO)),
        help=f"git repository directory (default: {DEFAULT_REPO})",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    snap = sub.add_parser("snapshot", help="copy tracked files and commit if anything changed")
    snap.add_argument(
        "--show-log",
        type=int,
        default=0,
        metavar="N",
        help="after a commit, print the last N log entries",
    )
    snap.add_argument(
        "--all-warnings",
        action="store_true",
        help="print every warning, not only those that are new since the last run",
    )

    watch = sub.add_parser(
        "watch",
        help="snapshot now, then whenever tracked files change (runs until stopped)",
    )
    watch.add_argument(
        "--mode",
        choices=MODES,
        default="auto",
        help="file watcher: inotify, polling, or auto (inotify, polling if that fails)",
    )
    watch.add_argument(
        "--interval",
        type=float,
        default=60,
        metavar="MIN",
        help="fallback snapshot every MIN minutes, 0 disables it (default: 60)",
    )
    watch.add_argument(
        "--debounce",
        type=float,
        default=10,
        metavar="SEC",
        help="snapshot once tracked files were quiet for SEC seconds (default: 10)",
    )
    watch.add_argument(
        "--max-wait",
        type=float,
        default=60,
        metavar="SEC",
        help="snapshot at the latest SEC seconds after the first change (default: 60)",
    )
    watch.add_argument("--show-log", type=int, default=0, metavar="N", help="as for snapshot")
    watch.add_argument(
        "--alert-threshold",
        type=int,
        default=0,
        metavar="N",
        help="notify Home Assistant when a snapshot deletes N or more items "
        "(needs SUPERVISOR_TOKEN; 0 disables, the default)",
    )
    watch.add_argument(
        "--impact-notify",
        action="store_true",
        help="notify Home Assistant when a snapshot removes or renames entities that are "
        "still referenced (needs SUPERVISOR_TOKEN)",
    )
    watch.add_argument(
        "--ha-integration",
        action="store_true",
        help=f"keep a last-snapshot sensor in Home Assistant and take a snapshot when the "
        f"'{TRIGGER_EVENT}' event is fired (needs SUPERVISOR_TOKEN)",
    )
    _add_ui_arguments(watch, default_port=0)

    serve = sub.add_parser("serve", help="run only the web UI (runs until stopped)")
    _add_ui_arguments(serve, default_port=8099)

    log = sub.add_parser("log", help="list snapshots, newest first")
    log.add_argument("-n", "--limit", type=int, default=20, help="number of entries (default: 20)")

    diff = sub.add_parser("diff", help="show the changes made by a snapshot")
    diff.add_argument("commit", help="commit id (as shown by 'log')")

    impact = sub.add_parser(
        "impact", help="list entities a snapshot removed or renamed that are still referenced"
    )
    impact.add_argument("commit", nargs="?", default="HEAD", help="commit id (default: latest)")
    return parser


def _add_ui_arguments(parser: argparse.ArgumentParser, default_port: int) -> None:
    parser.add_argument(
        "--ui-port",
        type=int,
        default=default_port,
        metavar="PORT",
        help=f"serve the web UI on PORT, 0 disables it (default: {default_port})",
    )
    parser.add_argument(
        "--ui-host",
        default="0.0.0.0",  # noqa: S104 - reachable from the ingress gateway only
        metavar="HOST",
        help="address the web UI binds to (default: 0.0.0.0)",
    )
    parser.add_argument(
        "--ui-allow",
        action="append",
        metavar="IP",
        help="accept web UI requests only from this client IP (repeatable; default: any)",
    )
    parser.add_argument(
        "--rollback",
        action="store_true",
        help="let the web UI restore items through the Home Assistant API "
        "(needs SUPERVISOR_TOKEN in the environment)",
    )
    parser.add_argument(
        "--ha-url",
        default=DEFAULT_URL,
        metavar="URL",
        help=f"Home Assistant base URL for rollback (default: {DEFAULT_URL})",
    )


def _ha_client(args: argparse.Namespace, feature: str) -> HAClient | None:
    client = HAClient.from_env(args.ha_url)
    if client is None:
        print(
            f"WARNING: {feature} is off, SUPERVISOR_TOKEN is not set", file=sys.stderr, flush=True
        )
    return client


def _start_ui(args: argparse.Namespace, service: SnapshotService) -> UiServer | None:
    """Start the web UI if a port is set; return the server or None."""
    if args.ui_port <= 0:
        return None
    # Imported here so the snapshot/log/diff commands stay fast.
    from homerewind.web.server import UiServer

    client = _ha_client(args, "rollback") if args.rollback else None
    server = UiServer(
        args.repo,
        args.ui_host,
        args.ui_port,
        args.ui_allow,
        source=args.source if client else None,
        service=service if client else None,
        client=client,
    )
    if server.start():
        mode = "rollback enabled" if client else "read-only"
        print(f"Web UI listening on port {args.ui_port} ({mode})", flush=True)
        return server
    print(f"ERROR: web UI could not start on port {args.ui_port}", file=sys.stderr, flush=True)
    server.stop()
    return None


def _print_log(repo: GitRepo, limit: int) -> None:
    commits = repo.log(limit)
    if not commits:
        print("No snapshots yet.")
        return
    for commit in commits:
        print(f"{commit.sha}  {commit.date}  {commit.subject}")


def _reporter(
    repo: Path, show_log: int = 0, all_warnings: bool = False
) -> Callable[[SnapshotResult], None]:
    def report(result: SnapshotResult) -> None:
        for warning in result.warnings if all_warnings else result.new_warnings:
            print(f"WARNING: {warning}", file=sys.stderr)
        if result.committed:
            by = f" by {result.attribution.name}" if result.attribution else ""
            print(f"Snapshot {result.commit}{by}: {len(result.changes)} file(s) changed")
            for line in result.changes:
                print(f"  {line}")
            if show_log > 0:
                _print_log(GitRepo(repo), show_log)

    return report


def _snapshot_and_report(service: SnapshotService) -> int:
    try:
        service.snapshot()
    except SnapshotAborted as err:
        print(f"ERROR: snapshot aborted: {err}", file=sys.stderr)
        return 2
    return 0


def _cmd_snapshot(args: argparse.Namespace) -> int:
    report = _reporter(args.repo, args.show_log, args.all_warnings)
    return _snapshot_and_report(SnapshotService(args.source, args.repo, report, extra=args.extra))


def _cmd_watch(args: argparse.Namespace) -> int:
    # Long-running: make sure every line reaches the add-on log right away.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(line_buffering=True)

    hooks: list[Callable[[SnapshotResult], None]] = [_reporter(args.repo, args.show_log)]
    if args.alert_threshold > 0:
        client = _ha_client(args, "the deletion alert")
        if client is not None:
            from homerewind.alerts import Alerter

            hooks.append(Alerter(GitRepo(args.repo), client, args.alert_threshold))
    if args.impact_notify:
        client = _ha_client(args, "the impact alert")
        if client is not None:
            from homerewind.impact import ImpactNotifier

            hooks.append(ImpactNotifier(GitRepo(args.repo), client))
    integration: Integration | None = None
    if args.ha_integration:
        client = _ha_client(args, "the Home Assistant sensor and event")
        if client is not None:
            integration = Integration(GitRepo(args.repo), client)
            hooks.append(integration)

    def report(result: SnapshotResult) -> None:
        for hook in hooks:
            hook(result)

    service = SnapshotService(args.source, args.repo, report, extra=args.extra)

    def snapshot() -> None:
        # A failing snapshot must not end the watcher; the next one may work.
        try:
            _snapshot_and_report(service)
        except GitError as err:
            print(f"ERROR: {err}", file=sys.stderr)
        except Exception as err:
            print(f"ERROR: snapshot failed: {err}", file=sys.stderr)

    stop = threading.Event()
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
    ui = _start_ui(args, service)
    if integration is not None:
        integration.service = service
        integration.start(stop)
        print(f"Home Assistant: {SENSOR} and event '{TRIGGER_EVENT}'", flush=True)
    try:
        run_watch(
            args.source,
            snapshot,
            mode=args.mode,
            quiet=args.debounce,
            max_wait=args.max_wait,
            interval=args.interval * 60 if args.interval > 0 else None,
            extra=args.extra,
            stop=stop,
            out=sys.stdout,
            err=sys.stderr,
        )
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        if ui is not None:
            ui.stop()
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    stop = threading.Event()
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
    service = SnapshotService(args.source, args.repo, _reporter(args.repo), extra=args.extra)
    ui = _start_ui(args, service)
    if ui is None:
        return 1
    try:
        while not stop.wait(1.0):
            if not ui.running:
                print("ERROR: web UI stopped", file=sys.stderr)
                return 1
    except KeyboardInterrupt:
        pass
    finally:
        ui.stop()
    return 0


def _cmd_log(args: argparse.Namespace) -> int:
    _print_log(GitRepo(args.repo), args.limit)
    return 0


def _cmd_diff(args: argparse.Namespace) -> int:
    repo = GitRepo(args.repo)
    sha = repo.resolve(args.commit)
    sys.stdout.write(repo.show(sha))
    return 0


def _cmd_impact(args: argparse.Namespace) -> int:
    from homerewind.impact import check

    repo = GitRepo(args.repo)
    sha = repo.resolve(args.commit)
    report = check(repo, sha)
    if not report.changes:
        print(f"Snapshot {sha[:7]} removed or renamed no entities.")
        return 0
    used = {impact.change.entity_id: impact for impact in report.impacts}
    for change in report.changes:
        what = f"renamed to {change.new_entity_id}" if change.renamed else "removed"
        print(f"{change.entity_id} ({change.name}) {what}")
        for ref in used[change.entity_id].references if change.entity_id in used else []:
            print(f"  still used in {ref.where}")
    return 0


def _extra_patterns(raw: list[str]) -> tuple[str, ...]:
    """Validated extra patterns; invalid ones are reported and ignored."""
    patterns: list[str] = []
    for pattern in raw:
        try:
            patterns.append(validate_extra(pattern))
        except ValueError as err:
            print(f"WARNING: ignoring extra pattern {pattern!r}: {err}", file=sys.stderr)
    if len(patterns) > MAX_EXTRA_PATTERNS:
        print(
            f"WARNING: only the first {MAX_EXTRA_PATTERNS} extra patterns are used",
            file=sys.stderr,
        )
    return tuple(dict.fromkeys(patterns[:MAX_EXTRA_PATTERNS]))


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    args.extra = _extra_patterns(args.extra)
    handlers = {
        "snapshot": _cmd_snapshot,
        "watch": _cmd_watch,
        "serve": _cmd_serve,
        "log": _cmd_log,
        "diff": _cmd_diff,
        "impact": _cmd_impact,
    }
    try:
        return handlers[args.command](args)
    except GitError as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1
