# 🩻 Repo X-Ray

**See where a codebase will hurt before it does.**

Point it at any local git repo. In one pass over git history + the working
tree + the import graph, it finds the files that change constantly *and* are
complex, the knowledge silos only one person understands, the file pairs that
secretly always change together, import cycles, and secret-like files tracked
in git — then gives the repo a health score with evidence for every flag.

Zero dependencies. No network. **It never executes repository code** and never
prints file contents.

```bash
pip install repo-xray-scan
repo-xray /path/to/repo
```

## What it finds

| Signal | How |
|---|---|
| **Hotspots** | churn × complexity proxy × recency decay — the classic "changes a lot and is hard to change" quadrant |
| **Risky files** | hotspot + bus factor 1 + size + TODO debt + no matching test + secret-like filename tracked + large binaries + stale-but-huge, each with a written reason |
| **Ownership / bus factor** | per file and per repo: smallest set of authors covering ≥50% of commits, owner share, Herfindahl concentration |
| **Hidden coupling** | file pairs that co-change across history, ranked by Jaccard similarity (mega-commits excluded as noise) |
| **Dependency graph** | local imports resolved for Python (AST, incl. relative), JS/TS, Go; most-depended-on files, external packages, **import cycles** (Tarjan SCC) |
| **Health score** | 0–100 + grade from top risks, silo ratio, cycles, tracked secrets, test presence |

## Usage

```bash
repo-xray .                              # terminal report
repo-xray . --since "6 months ago"       # recent window only
repo-xray . --format html -o report.html # self-contained HTML: charts + graph
repo-xray . --format json                # full machine-readable data
repo-xray . --format markdown            # paste into a PR / wiki
repo-xray . --format dot                 # Graphviz dependency graph
repo-xray . --fail-on-risk 70            # CI gate: exit 1 if any file is that risky
repo-xray . --min-health 60              # CI gate on health score
```

Exit codes: `0` ok · `1` gate tripped · `2` not a git repo / git error.

Example (abridged):

```
REPO X-RAY  demo  (master@5772945)
health 38.5/100 (F)  files 4  lines 19  commits 5  authors 1  bus factor 1  silos 2  cycles 1

HOTSPOTS  (churn x complexity x recency)
  ███████████░░░░░░░  61.1  pkg/core.py  churn=10 commits=5 lines=10

RISKY FILES
  risk  73.1  pkg/core.py
      - hotspot 61.1: churn 10 in 5 commits, complexity 50.0
      - bus factor 1 (Alice owns 100%)
  risk  48.0  .env
      - secret-like file tracked in git

HIDDEN COUPLING
  jaccard 1.00  x5  pkg/core.py  <->  pkg/util.py

DEPENDENCY GRAPH  2 nodes, 2 edges, 1 cycles
  CYCLE: pkg/core.py -> pkg/util.py -> pkg/core.py
```

## How scores work (no black box)

- **Complexity proxy** per file: log size + branch-keyword density + max
  indentation + TODO/FIXME count + long lines. A proxy, labelled as one.
- **Hotspot** = recency-weighted blend of normalized churn (45%), complexity
  (30%), commit count (25%), damped by touch-count confidence so one giant
  initial-import commit is not a "hotspot". Recency decays over ~1 year so a
  file that *used* to churn doesn't haunt you forever.
- **Risk** = hotspot + explicit penalties (bus factor 1: +12, >800 lines: +8,
  no matching test: +6, tracked secret-like file: +40, …), capped at 100.
  Every penalty prints its reason.
- **Bus factor** = fewest authors covering ≥50% of a file's (or repo's) commits.

## Safety

- Read-only: runs `git log` / `git ls-files` / `git rev-parse`, reads files.
- Never executes, imports, or installs anything from the target repo.
- File *contents* are never printed — a tracked `.env` is flagged by name only.
- Vendor/build directories (`node_modules`, `.venv`, `dist`, …) are excluded.

## Requirements

Python ≥ 3.10, `git` on PATH. No third-party packages.

## License

MIT © Manas Jena
