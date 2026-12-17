"""Command-line interface for envguard."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import List, Optional, Sequence

from . import __version__
from .checker import ERROR, check
from .colors import Palette, supports_color
from .differ import ADDED, CHANGED, REMOVED, UNCHANGED, diff
from .scanner import scan_paths
from .syncer import sync


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--no-color",
        action="store_true",
        default=argparse.SUPPRESS,
        help="disable coloured output",
    )
    common.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="print machine-readable JSON",
    )

    parser = argparse.ArgumentParser(
        prog="envguard",
        description="Keep your .env files in sync and your secrets out of git.",
        parents=[common],
    )
    parser.add_argument("-V", "--version", action="version", version="envguard " + __version__)
    sub = parser.add_subparsers(dest="command", metavar="{check,diff,sync,scan}")

    p_check = sub.add_parser(
        "check",
        parents=[common],
        help="compare .env against .env.example",
        description="Compare a .env file against .env.example and report missing, extra, empty, duplicate or mistyped keys.",
    )
    p_check.add_argument("--env", default=".env", help="path to the env file (default: .env)")
    p_check.add_argument("--example", default=".env.example", help="path to the example file (default: .env.example)")
    p_check.add_argument("--strict", action="store_true", help="treat undocumented (extra) keys as errors")
    p_check.add_argument("--allow-empty", action="store_true", help="do not error on empty values for required keys")
    p_check.add_argument("-q", "--quiet", action="store_true", help="only print problems")

    p_diff = sub.add_parser(
        "diff",
        parents=[common],
        help="diff two .env files (values masked by default)",
        description="Show keys added, removed or changed between two env files. Values are masked unless --show-values is given.",
    )
    p_diff.add_argument("left", help="base env file (e.g. .env.staging)")
    p_diff.add_argument("right", help="env file to compare (e.g. .env.production)")
    p_diff.add_argument("--show-values", action="store_true", help="reveal raw values (careful when sharing!)")
    p_diff.add_argument("--show-unchanged", action="store_true", help="also list keys with identical values")
    p_diff.add_argument("--exit-code", action="store_true", help="exit 1 when the files differ")

    p_sync = sub.add_parser(
        "sync",
        parents=[common],
        help="generate or update .env.example from .env",
        description="Generate or update .env.example from .env, preserving comments and replacing real values with safe placeholders.",
    )
    p_sync.add_argument("--env", default=".env", help="source env file (default: .env)")
    p_sync.add_argument("-o", "--output", default=".env.example", help="example file to write (default: .env.example)")
    p_sync.add_argument("-n", "--dry-run", action="store_true", help="show what would change without writing")
    p_sync.add_argument("--prune", action="store_true", help="remove keys from the example that no longer exist in .env")

    p_scan = sub.add_parser(
        "scan",
        parents=[common],
        help="scan files for leaked secrets",
        description="Scan files or directories for leaked secrets (API keys, tokens, private keys, DB passwords, high-entropy assignments).",
    )
    p_scan.add_argument("paths", nargs="*", help="files or directories to scan (default: current directory)")
    p_scan.add_argument("--staged", action="store_true", help="scan only files staged in git (their staged content)")
    p_scan.add_argument("--exclude", action="append", default=[], metavar="GLOB", help="exclude files matching GLOB (repeatable)")
    p_scan.add_argument("--no-gitignore", action="store_true", help="do not honour .gitignore rules")
    p_scan.add_argument("--no-entropy", action="store_true", help="disable high-entropy assignment detection")
    p_scan.add_argument("--entropy-threshold", type=float, default=3.5, metavar="N", help="entropy threshold (default: 3.5)")
    return parser


def _err(msg: str) -> None:
    print("envguard: error: " + msg, file=sys.stderr)


def _require_file(path: str) -> bool:
    if not Path(path).is_file():
        _err("file not found: %s" % path)
        return False
    return True


def _loc(file: Optional[str], line: Optional[int]) -> str:
    if file and line:
        return "%s:%d" % (file, line)
    return file or ""


def cmd_check(args: argparse.Namespace, c: Palette) -> int:
    if not _require_file(args.env):
        return 2
    if not _require_file(args.example):
        return 2
    result = check(args.env, args.example, strict=args.strict, allow_empty=args.allow_empty)
    if args.json:
        print(result.to_json())
        return 0 if result.ok else 1
    if not args.quiet:
        print(c.bold("envguard check") + "  %s vs %s" % (args.env, args.example))
    for f in result.findings:
        tag = c.paint("error", "red", "bold") if f.level == ERROR else c.paint("warn ", "yellow", "bold")
        where = _loc(f.file, f.line)
        suffix = c.dim("  (%s)" % where) if where else ""
        print("  %s %s%s" % (tag, f.message, suffix))
    n_err, n_warn = len(result.errors), len(result.warnings)
    if result.ok and n_warn == 0:
        print(c.green("OK") + " %d keys checked, no problems found" % result.keys_checked)
    elif result.ok:
        print(c.green("OK") + " %d keys checked, %d warning(s)" % (result.keys_checked, n_warn))
    else:
        print(c.red("FAILED") + " %d error(s), %d warning(s)" % (n_err, n_warn))
    return 0 if result.ok else 1


def cmd_diff(args: argparse.Namespace, c: Palette) -> int:
    for p in (args.left, args.right):
        if not _require_file(p):
            return 2
    result = diff(args.left, args.right, show_values=args.show_values)
    if args.json:
        print(result.to_json())
    else:
        print(c.bold("envguard diff") + "  %s -> %s%s" % (args.left, args.right, "" if args.show_values else c.dim("  (values masked)")))
        symbols = {ADDED: ("+", "green"), REMOVED: ("-", "red"), CHANGED: ("~", "yellow"), UNCHANGED: (" ", "dim")}
        shown = 0
        for item in result.items:
            if item.status == UNCHANGED and not args.show_unchanged:
                continue
            shown += 1
            sym, colour = symbols[item.status]
            d = result._display
            if item.status == ADDED:
                detail = d(item.right) or '""'
            elif item.status == REMOVED:
                detail = d(item.left) or '""'
            elif item.status == CHANGED:
                detail = "%s -> %s" % (d(item.left) or '""', d(item.right) or '""')
            else:
                detail = d(item.left) or '""'
            print("  %s %s  %s" % (c.paint(sym, colour), c.paint("%-28s" % item.key, colour), c.dim(detail) if item.status == UNCHANGED else detail))
        summary = result.to_dict()["summary"]  # type: ignore[index]
        if not result.has_differences and shown == 0:
            print("  no differences")
        print(
            "%d added, %d removed, %d changed, %d unchanged"
            % (summary[ADDED], summary[REMOVED], summary[CHANGED], summary[UNCHANGED])  # type: ignore[index]
        )
    if args.exit_code and result.has_differences:
        return 1
    return 0


def cmd_sync(args: argparse.Namespace, c: Palette) -> int:
    if not _require_file(args.env):
        return 2
    result = sync(args.env, args.output, dry_run=args.dry_run, prune=args.prune)
    if args.json:
        import json

        print(
            json.dumps(
                {
                    "source": result.source,
                    "output": result.output,
                    "changed": result.changed,
                    "written": result.written,
                    "dry_run": result.dry_run,
                    "added": result.added,
                    "kept": result.kept,
                    "stale": result.stale,
                    "content": result.content,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0
    action = "would update" if args.dry_run else "updated"
    if result.previous is None:
        action = "would create" if args.dry_run else "created"
    if not result.changed:
        print(c.green("OK") + " %s is already up to date" % result.output)
        return 0
    if args.dry_run:
        sys.stdout.write(result.unified_diff())
    if result.added:
        print("  added:   " + ", ".join(result.added))
    stale_unpruned = [k for k in result.stale if not args.prune]
    if stale_unpruned:
        print(c.yellow("  stale:   " + ", ".join(stale_unpruned) + " (not in %s; use --prune to remove)" % args.env))
    print(c.green(action) + " %s" % result.output + (c.dim("  (dry run, nothing written)") if args.dry_run else ""))
    return 0


def cmd_scan(args: argparse.Namespace, c: Palette) -> int:
    for p in args.paths:
        if not Path(p).exists():
            _err("path not found: %s" % p)
            return 2
    try:
        result = scan_paths(
            args.paths,
            staged=args.staged,
            exclude=args.exclude,
            use_gitignore=not args.no_gitignore,
            entropy_threshold=args.entropy_threshold,
            detect_entropy=not args.no_entropy,
        )
    except RuntimeError as exc:
        _err(str(exc))
        return 2
    if args.json:
        print(result.to_json())
        return 0 if result.ok else 1
    scope = "staged files" if args.staged else ", ".join(args.paths or ["."])
    print(c.bold("envguard scan") + "  %s" % scope)
    for f in result.findings:
        sev = c.paint(f.severity.upper().ljust(6), "red" if f.severity == "high" else "yellow", "bold")
        print("  %s %s  %s  %s" % (sev, c.cyan("%s:%d:%d" % (f.path, f.line, f.column)), f.description, c.dim("[" + f.match + "]")))
        print(c.dim("         rule: %s" % f.rule))
    if result.ok:
        print(c.green("OK") + " no secrets found in %d file(s)" % result.files_scanned)
        return 0
    print(c.red("FAILED") + " %d potential secret(s) found in %d file(s)" % (len(result.findings), result.files_scanned))
    print(c.dim("If a finding is a false positive, add '# envguard:ignore' on the same or previous line."))
    return 1


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    args.no_color = getattr(args, "no_color", False)
    args.json = getattr(args, "json", False)
    if not args.command:
        parser.print_help()
        return 0
    palette = Palette(supports_color(sys.stdout, force_disable=args.no_color))
    handlers = {"check": cmd_check, "diff": cmd_diff, "sync": cmd_sync, "scan": cmd_scan}
    try:
        return handlers[args.command](args, palette)
    except BrokenPipeError:  # pragma: no cover
        return 0
    except UnicodeDecodeError as exc:  # pragma: no cover
        _err(str(exc))
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
