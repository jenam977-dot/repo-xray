"""repo-xray CLI. Exit 0 ok, 1 risk gate tripped, 2 error."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .core import XrayError, analyze
from .render import dot, html_report, markdown, table


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="repo-xray",
        description="X-ray a local git repo: hotspots, churn, ownership, "
                    "bus factor, risky files, hidden coupling, dependency graph.")
    p.add_argument("path", nargs="?", default=".", help="repo path (default .)")
    p.add_argument("--since", default="", help='git date, e.g. "6 months ago"')
    p.add_argument("--max-commits", type=int, default=5000)
    p.add_argument("--top", type=int, default=20)
    p.add_argument("--format", choices=["table", "json", "markdown", "html", "dot"],
                   default="table")
    p.add_argument("--output", "-o", help="write report to file instead of stdout")
    p.add_argument("--fail-on-risk", type=float, metavar="SCORE",
                   help="exit 1 if any file risk >= SCORE (CI gate)")
    p.add_argument("--min-health", type=float, metavar="SCORE",
                   help="exit 1 if health score < SCORE (CI gate)")
    p.add_argument("--version", action="version", version=f"repo-xray {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        r = analyze(a.path, since=a.since, max_commits=a.max_commits, top=a.top)
    except XrayError as e:
        print(f"repo-xray: {e}", file=sys.stderr)
        return 2
    text = {"table": lambda: table(r, a.top),
            "markdown": lambda: markdown(r, a.top),
            "html": lambda: html_report(r, a.top),
            "dot": lambda: dot(r),
            "json": lambda: json.dumps(r, indent=2)}[a.format]()
    if a.output:
        Path(a.output).write_text(text, encoding="utf-8")
        print(f"wrote {a.output}  health={r['summary']['health_score']} "
              f"({r['summary']['health_grade']})")
    else:
        print(text, end="" if text.endswith("\n") else "\n")
    if a.fail_on_risk is not None and any(
            f["risk"] >= a.fail_on_risk for f in r["files"]):
        print(f"repo-xray: risk gate tripped (>= {a.fail_on_risk})", file=sys.stderr)
        return 1
    if a.min_health is not None and r["summary"]["health_score"] < a.min_health:
        print(f"repo-xray: health {r['summary']['health_score']} < {a.min_health}",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
