"""Repo X-Ray core: git history + working tree + import graph analysis.

Zero dependencies. Never executes repository code, never touches the network.
All scores are explainable heuristics — every finding carries its evidence.
"""
from __future__ import annotations

import ast
import math
import os
import re
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path

EXCLUDE_DIRS = {
    ".git", "node_modules", "vendor", ".venv", "venv", "__pycache__",
    "dist", "build", "target", ".next", ".tox", ".mypy_cache",
    ".pytest_cache", "coverage", ".idea", ".vscode",
}
LANG_BY_EXT = {
    ".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript",
    ".ts": "TypeScript", ".tsx": "TypeScript", ".go": "Go",
    ".rs": "Rust", ".java": "Java", ".rb": "Ruby", ".php": "PHP",
    ".c": "C", ".h": "C", ".cpp": "C++", ".cc": "C++", ".hpp": "C++",
    ".cs": "C#", ".swift": "Swift", ".kt": "Kotlin", ".sh": "Shell",
    ".md": "Markdown", ".yml": "YAML", ".yaml": "YAML", ".toml": "TOML",
    ".json": "JSON", ".html": "HTML", ".css": "CSS", ".sql": "SQL",
}
CODE_EXTS = {e for e, l in LANG_BY_EXT.items()
             if l not in ("Markdown", "YAML", "TOML", "JSON", "HTML", "CSS")}
SECRET_NAME_RE = re.compile(
    r"(^|/)(\.env(\..+)?|.*\.(pem|key|p12|pfx)|id_rsa.*|credentials.*|.*secret.*)$",
    re.IGNORECASE)
TODO_RE = re.compile(r"\b(TODO|FIXME|XXX|HACK)\b")
BRANCH_RE = re.compile(
    r"\b(if|elif|else if|for|while|case|catch|except|switch|\?\.|&&|\|\|)\b")
TEST_RE = re.compile(r"(^|/)(tests?|__tests__|spec)(/|$)|(^|/)test_[^/]+$|_test\.[^/]+$|\.(test|spec)\.[^/]+$")


class XrayError(Exception):
    pass


def _git(root: Path, *args: str, check: bool = True) -> str:
    try:
        p = subprocess.run(["git", "-C", str(root), *args],
                           capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise XrayError(f"git failed: {e}") from e
    if check and p.returncode != 0:
        raise XrayError(f"git {' '.join(args[:2])} failed: {p.stderr.strip()[:300]}")
    return p.stdout


def find_root(path: Path) -> Path:
    path = path.expanduser().resolve()
    if not path.exists():
        raise XrayError(f"path does not exist: {path}")
    out = _git(path if path.is_dir() else path.parent,
               "rev-parse", "--show-toplevel", check=False).strip()
    if not out:
        raise XrayError(f"not a git repository: {path}")
    return Path(out)


@dataclass
class FileStat:
    path: str
    commits: int = 0
    additions: int = 0
    deletions: int = 0
    authors: Counter = field(default_factory=Counter)
    last_touch: int = 0          # epoch
    first_touch: int = 0
    lines: int = 0
    bytes: int = 0
    binary: bool = False
    complexity: float = 0.0
    todos: int = 0
    max_indent: int = 0
    long_lines: int = 0
    language: str = "Other"
    is_test: bool = False
    tracked: bool = True

    @property
    def churn(self) -> int:
        return self.additions + self.deletions

    @property
    def owner(self) -> tuple[str, float]:
        if not self.authors:
            return ("", 0.0)
        name, n = self.authors.most_common(1)[0]
        return name, n / max(1, sum(self.authors.values()))

    @property
    def bus_factor(self) -> int:
        """Smallest #authors covering >=50% of this file's commits."""
        total = sum(self.authors.values())
        if not total:
            return 0
        acc = 0
        for i, (_, n) in enumerate(self.authors.most_common(), 1):
            acc += n
            if acc * 2 >= total:
                return i
        return len(self.authors)

    @property
    def concentration(self) -> float:
        """Herfindahl index of authorship: 1.0 = one person knows it all."""
        total = sum(self.authors.values())
        if not total:
            return 0.0
        return sum((n / total) ** 2 for n in self.authors.values())


def bus_factor_of(counter: Counter) -> int:
    total = sum(counter.values())
    if not total:
        return 0
    acc = 0
    for i, (_, n) in enumerate(counter.most_common(), 1):
        acc += n
        if acc * 2 >= total:
            return i
    return len(counter)


def parse_log(text: str):
    """Yield (epoch, author, [(add, del, path), ...]) from git log --numstat.

    Format per commit: \\x01<epoch>\\x1f<author> then numstat lines.
    Renames appear as 'old => new' or 'dir/{old => new}/file'.
    """
    commits = []
    cur = None
    for line in text.splitlines():
        if line.startswith("\x01"):
            epoch, _, author = line[1:].partition("\x1f")
            cur = (int(epoch or 0), author.strip(), [])
            commits.append(cur)
        elif cur is not None and "\t" in line:
            parts = line.split("\t")
            if len(parts) < 3:
                continue
            add, dele, path = parts[0], parts[1], "\t".join(parts[2:])
            path = _rename_target(path)
            cur[2].append((0 if add == "-" else int(add),
                           0 if dele == "-" else int(dele), path))
    return commits


def _rename_target(path: str) -> str:
    m = re.search(r"\{(.*?) => (.*?)\}", path)
    if m:
        path = path[:m.start()] + m.group(2) + path[m.end():]
        return re.sub(r"//+", "/", path)
    if " => " in path:
        return path.split(" => ", 1)[1]
    return path


def _excluded(rel: str) -> bool:
    return any(part in EXCLUDE_DIRS for part in Path(rel).parts)


def _read_text(p: Path, cap: int = 2_000_000) -> str | None:
    try:
        data = p.read_bytes()[:cap]
    except OSError:
        return None
    if b"\x00" in data[:8192]:
        return None
    return data.decode("utf-8", "replace")


def measure_file(root: Path, rel: str, st: FileStat) -> None:
    p = root / rel
    st.language = LANG_BY_EXT.get(p.suffix.lower(), "Other")
    st.is_test = bool(TEST_RE.search(rel))
    try:
        st.bytes = p.stat().st_size
    except OSError:
        st.tracked = False
        return
    text = _read_text(p)
    if text is None:
        st.binary = True
        return
    lines = text.splitlines()
    st.lines = len(lines)
    st.todos = len(TODO_RE.findall(text))
    st.long_lines = sum(1 for ln in lines if len(ln) > 120)
    st.max_indent = max((len(ln) - len(ln.lstrip()) for ln in lines if ln.strip()),
                        default=0)
    branches = len(BRANCH_RE.findall(text))
    # Complexity proxy: size + branching density + nesting + debt markers.
    st.complexity = round(min(100.0,
        math.log1p(st.lines) * 10
        + min(40.0, branches / max(1, st.lines) * 200)
        + min(20.0, st.max_indent / 2)
        + min(15.0, st.todos * 2)
        + min(10.0, st.long_lines / 5)), 1)


# ---------------------------------------------------------------- import graph
JS_IMPORT_RE = re.compile(
    r"""(?:import\s+(?:[^'"]*?\sfrom\s+)?|export\s+[^'"]*?\sfrom\s+|require\(\s*|import\(\s*)['"]([^'"]+)['"]""")
GO_IMPORT_RE = re.compile(r'^\s*(?:[\w.]+\s+)?"([^"]+)"', re.M)


def _py_imports(text: str) -> list[tuple[int, str, tuple]]:
    """(relative_level, module, imported_names) via AST — never executes code."""
    out = []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        for m in re.finditer(r"^\s*(?:from\s+(\.+)([\w.]*)|from\s+([\w.]+)|import\s+([\w.]+))",
                             text, re.M):
            if m.group(1) is not None:
                out.append((len(m.group(1)), m.group(2) or "", ()))
            else:
                out.append((0, m.group(3) or m.group(4) or "", ()))
        return out
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [(0, a.name, ()) for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            out.append((node.level, node.module or "",
                        tuple(a.name for a in node.names)))
    return out


def build_graph(root: Path, files: list[str]) -> dict:
    """Resolve local imports to files. Returns edges/degrees/cycles/externals."""
    file_set = set(files)
    # module name -> file, for Python (pkg.mod and mod, src/ stripped)
    py_mod: dict[str, str] = {}
    for f in files:
        if f.endswith(".py"):
            mod = f[:-3].replace("/", ".")
            for cand in (mod, mod.removeprefix("src.")):
                py_mod.setdefault(cand, f)
                if cand.endswith(".__init__"):
                    py_mod.setdefault(cand[:-9], f)
    edges: set[tuple[str, str]] = set()
    external: Counter = Counter()

    def add(src: str, dst: str | None, ext: str = "") -> None:
        if dst and dst != src and dst in file_set:
            edges.add((src, dst))
        elif ext:
            external[ext.split("/")[0].split(".")[0]] += 1

    for rel in files:
        ext = Path(rel).suffix.lower()
        if ext not in (".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go"):
            continue
        text = _read_text(root / rel)
        if text is None:
            continue
        if ext == ".py":
            pkg = Path(rel).parent.parts
            for level, mod, names in _py_imports(text):
                # `from pkg import util` may mean pkg/util.py, not pkg/__init__.py
                mods = [f"{mod}.{n}" if mod else n for n in names] + [mod]
                target = None
                for cand_mod in mods:
                    if level:  # relative import
                        base = pkg[:len(pkg) - level + 1] if level <= len(pkg) else ()
                        cand = ".".join(
                            base + tuple(cand_mod.split(".")) if cand_mod else base)
                        target = py_mod.get(cand) or py_mod.get(
                            cand.removeprefix("src."))
                    else:
                        parts = cand_mod.split(".")
                        for i in range(len(parts), 0, -1):
                            target = py_mod.get(".".join(parts[:i]))
                            if target:
                                break
                    if target and target != rel:
                        break
                add(rel, target, "" if level else mod)
        elif ext == ".go":
            for m in GO_IMPORT_RE.finditer(text):
                imp = m.group(1)
                # local if it maps onto a directory in the repo
                hits = [f for f in files if f.startswith(imp.split("/")[-1] + "/")
                        and f.endswith(".go")]
                add(rel, hits[0] if hits else None, imp)
        else:  # JS/TS
            for m in JS_IMPORT_RE.finditer(text):
                spec = m.group(1)
                if not spec.startswith("."):
                    add(rel, None, spec)
                    continue
                base = os.path.normpath(str(Path(rel).parent / spec))
                cands = [base] + [base + e for e in
                                  (".js", ".jsx", ".ts", ".tsx", ".mjs", ".json")]
                cands += [base + "/index" + e for e in (".js", ".ts", ".tsx")]
                add(rel, next((c for c in cands if c in file_set), None))

    out_deg, in_deg = Counter(), Counter()
    adj: dict[str, list[str]] = defaultdict(list)
    for a, b in edges:
        out_deg[a] += 1
        in_deg[b] += 1
        adj[a].append(b)
    return {
        "edges": sorted([list(e) for e in edges]),
        "nodes": len({x for e in edges for x in e}),
        "most_depended_on": [{"file": f, "dependents": n}
                             for f, n in in_deg.most_common(15)],
        "most_dependencies": [{"file": f, "dependencies": n}
                              for f, n in out_deg.most_common(15)],
        "cycles": _cycles(adj),
        "external_packages": [{"name": n, "imports": c}
                              for n, c in external.most_common(20)],
    }


def _cycles(adj: dict[str, list[str]]) -> list[list[str]]:
    """Tarjan SCC; SCCs of size>1 (or self-loop) are import cycles."""
    index, low, on_stack, stack, result = {}, {}, set(), [], []
    counter = [0]

    def strong(v: str) -> None:
        # iterative to survive deep graphs
        work = [(v, iter(adj.get(v, [])))]
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on_stack.add(v)
        while work:
            node, it = work[-1]
            advanced = False
            for w in it:
                if w not in index:
                    index[w] = low[w] = counter[0]
                    counter[0] += 1
                    stack.append(w)
                    on_stack.add(w)
                    work.append((w, iter(adj.get(w, []))))
                    advanced = True
                    break
                elif w in on_stack:
                    low[node] = min(low[node], index[w])
            if advanced:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                comp = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp.append(w)
                    if w == node:
                        break
                if len(comp) > 1:
                    result.append(sorted(comp))

    for v in list(adj):
        if v not in index:
            strong(v)
    return sorted(result, key=len, reverse=True)[:20]


# ------------------------------------------------------------------- analysis
def analyze(path: str | Path, since: str = "", max_commits: int = 5000,
            top: int = 20, now: int | None = None) -> dict:
    root = find_root(Path(path))
    now = now or int(datetime.now(timezone.utc).timestamp())
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD",
                  check=False).strip() or "?"
    head = _git(root, "rev-parse", "--short", "HEAD", check=False).strip()
    tracked = [f for f in _git(root, "ls-files").splitlines()
               if f and not _excluded(f)]

    args = ["log", "--no-merges", "--numstat",
            "--format=\x01%at\x1f%an", f"-n{max_commits}"]
    if since:
        args.append(f"--since={since}")
    commits = parse_log(_git(root, *args, check=False))

    stats: dict[str, FileStat] = {f: FileStat(f) for f in tracked}
    authors: Counter = Counter()
    author_last: dict[str, int] = {}
    months: Counter = Counter()
    cochange: Counter = Counter()
    total_add = total_del = 0
    for epoch, author, changes in commits:
        authors[author] += 1
        author_last[author] = max(author_last.get(author, 0), epoch)
        months[datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m")] += 1
        changed = []
        for add, dele, f in changes:
            total_add += add
            total_del += dele
            if _excluded(f):
                continue
            st = stats.setdefault(f, FileStat(f, tracked=f in tracked))
            st.commits += 1
            st.additions += add
            st.deletions += dele
            st.authors[author] += 1
            st.last_touch = max(st.last_touch, epoch)
            st.first_touch = epoch if not st.first_touch else min(st.first_touch, epoch)
            changed.append(f)
        if 1 < len(changed) <= 30:  # skip mega-commits: coupling noise
            for a, b in combinations(sorted(set(changed)), 2):
                cochange[(a, b)] += 1

    live = []
    for rel in tracked:
        st = stats[rel]
        measure_file(root, rel, st)
        live.append(st)

    max_churn = max((s.churn for s in live), default=1) or 1
    max_cx = max((s.complexity for s in live), default=1) or 1
    max_commits_f = max((s.commits for s in live), default=1) or 1
    test_stems = {Path(s.path).stem.replace("test_", "").replace("_test", "")
                  for s in live if s.is_test}

    def score(s: FileStat) -> dict:
        age_days = (now - s.last_touch) // 86400 if s.last_touch else None
        recency = 1.0 if age_days is None else max(0.15, math.exp(-age_days / 365))
        # Confidence damping: one giant initial-import commit is not a
        # hotspot. Full confidence needs ~10 touches.
        confidence = 0.30 + 0.70 * min(1.0, max(0, s.commits - 1) / 9)
        hotspot = round(100 * recency * confidence * (
            0.45 * math.log1p(s.churn) / math.log1p(max_churn)
            + 0.30 * s.complexity / max_cx
            + 0.25 * math.log1p(s.commits) / math.log1p(max_commits_f)), 1)
        reasons = []
        risk = hotspot
        if s.bus_factor == 1 and s.commits >= 3:
            risk += 12
            reasons.append(f"bus factor 1 ({s.owner[0]} owns {s.owner[1]:.0%})")
        if s.lines > 800:
            risk += 8
            reasons.append(f"{s.lines} lines")
        if s.todos >= 5:
            risk += 5
            reasons.append(f"{s.todos} TODO/FIXME")
        if (Path(s.path).suffix.lower() in CODE_EXTS and not s.is_test
                and Path(s.path).stem not in test_stems and s.lines > 200):
            risk += 6
            reasons.append("no matching test file")
        if SECRET_NAME_RE.search(s.path) and ".example" not in s.path:
            risk += 40
            reasons.append("secret-like file tracked in git")
        if s.binary and s.bytes > 5_000_000:
            risk += 10
            reasons.append(f"large binary ({s.bytes // 1_000_000} MB)")
        if age_days is not None and age_days > 730 and s.lines > 300:
            risk += 5
            reasons.append(f"untouched {age_days}d but {s.lines} lines")
        if hotspot >= 50:
            reasons.insert(0, f"hotspot {hotspot}: churn {s.churn} in {s.commits} "
                              f"commit{'s' if s.commits != 1 else ''}, complexity {s.complexity}")
        return {"hotspot": hotspot, "risk": round(min(100.0, risk), 1),
                "age_days": age_days, "reasons": reasons}

    rows = []
    for s in live:
        sc = score(s)
        owner, share = s.owner
        rows.append({
            "path": s.path, "language": s.language, "lines": s.lines,
            "bytes": s.bytes, "binary": s.binary, "is_test": s.is_test,
            "commits": s.commits, "churn": s.churn,
            "additions": s.additions, "deletions": s.deletions,
            "authors": len(s.authors), "owner": owner,
            "owner_share": round(share, 3), "bus_factor": s.bus_factor,
            "concentration": round(s.concentration, 3),
            "complexity": s.complexity, "todos": s.todos,
            "last_touch_days_ago": sc["age_days"],
            "hotspot": sc["hotspot"], "risk": sc["risk"],
            "reasons": sc["reasons"],
        })
    by_hot = sorted(rows, key=lambda r: -r["hotspot"])
    by_risk = sorted(rows, key=lambda r: -r["risk"])
    by_churn = sorted(rows, key=lambda r: -r["churn"])

    coupling = []
    commit_of = {r["path"]: r["commits"] for r in rows}
    for (a, b), n in cochange.most_common(200):
        if n < 3:
            break
        union = commit_of.get(a, 0) + commit_of.get(b, 0) - n
        coupling.append({"files": [a, b], "together": n,
                         "jaccard": round(n / union, 3) if union else 0})
    coupling.sort(key=lambda c: -c["jaccard"])

    graph = build_graph(root, tracked)
    langs: Counter = Counter()
    lang_lines: Counter = Counter()
    for s in live:
        langs[s.language] += 1
        lang_lines[s.language] += s.lines
    code = [s for s in live if Path(s.path).suffix.lower() in CODE_EXTS]
    silos = [r for r in by_risk if r["bus_factor"] == 1 and r["commits"] >= 3]
    health = round(max(0.0, 100
                       - min(35, sum(r["risk"] for r in by_risk[:10]) / 10 * 0.35)
                       - min(20, len(silos) / max(1, len(code)) * 60)
                       - min(15, len(graph["cycles"]) * 5)
                       - min(15, sum(1 for r in rows
                                     if "secret-like" in " ".join(r["reasons"])) * 15)
                       - min(15, (1 - (sum(1 for s in code if s.is_test)
                                       / max(1, len(code)))) * 15)), 1)

    return {
        "repo": root.name, "root": str(root), "branch": branch, "head": head,
        "generated_at": datetime.fromtimestamp(now, timezone.utc).isoformat(),
        "window": {"since": since or "all history", "max_commits": max_commits,
                   "commits_analyzed": len(commits)},
        "summary": {
            "tracked_files": len(tracked),
            "total_lines": sum(s.lines for s in live),
            "commits": len(commits), "authors": len(authors),
            "additions": total_add, "deletions": total_del,
            "repo_bus_factor": bus_factor_of(authors),
            "health_score": health,
            "health_grade": ("A" if health >= 85 else "B" if health >= 70 else
                             "C" if health >= 55 else "D" if health >= 40 else "F"),
            "knowledge_silos": len(silos),
            "import_cycles": len(graph["cycles"]),
            "test_files": sum(1 for s in live if s.is_test),
        },
        "languages": [{"language": l, "files": langs[l], "lines": lang_lines[l]}
                      for l, _ in lang_lines.most_common()],
        "authors": [{"name": n, "commits": c,
                     "share": round(c / max(1, len(commits)), 3),
                     "last_active_days_ago": (now - author_last.get(n, now)) // 86400}
                    for n, c in authors.most_common(top)],
        "activity_by_month": [{"month": m, "commits": months[m]}
                              for m in sorted(months)],
        "hotspots": by_hot[:top],
        "risky_files": [r for r in by_risk if r["reasons"]][:top],
        "churn_leaders": by_churn[:top],
        "ownership": sorted(
            [r for r in rows if r["commits"] >= 3],
            key=lambda r: (-r["concentration"], -r["churn"]))[:top],
        "coupling": coupling[:top],
        "dependency_graph": graph,
        "files": rows,
    }
