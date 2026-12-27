import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from repo_xray.cli import main
from repo_xray.core import XrayError, _cycles, analyze, bus_factor_of, parse_log
from repo_xray.render import dot, html_report, markdown, table
from collections import Counter


def git(repo, *args, author="Alice <a@x.dev>", date="2026-01-01T10:00:00"):
    env = {**os.environ, "GIT_AUTHOR_NAME": author.split(" <")[0],
           "GIT_AUTHOR_EMAIL": author.split("<")[1].rstrip(">"),
           "GIT_COMMITTER_NAME": author.split(" <")[0],
           "GIT_COMMITTER_EMAIL": author.split("<")[1].rstrip(">"),
           "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True, env=env)


def make_repo(tmp_path):
    repo = tmp_path / "demo"
    (repo / "pkg").mkdir(parents=True)
    git(repo, "init", "-q")
    (repo / "pkg" / "__init__.py").write_text("")
    (repo / "pkg" / "core.py").write_text(
        "from pkg import util\n\ndef run(x):\n    if x and x > 1:\n"
        "        return util.help(x)\n    return 0  # TODO tighten\n")
    (repo / "pkg" / "util.py").write_text(
        "from pkg import core\n\ndef help(x):\n    return x * 2\n")
    (repo / "app.js").write_text(
        "import {x} from './lib.js';\nconsole.log(x);\n")
    (repo / "lib.js").write_text("export const x = 1;\n")
    (repo / ".env").write_text("SECRET=do-not-print-this-value\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "init")
    for i in range(4):  # core.py churns, always with util.py (coupling)
        with open(repo / "pkg" / "core.py", "a") as f:
            f.write(f"# change {i}\n")
        with open(repo / "pkg" / "util.py", "a") as f:
            f.write(f"# change {i}\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", f"change {i}",
            date=f"2026-06-0{i + 1}T10:00:00")
    (repo / "lib.js").write_text("export const x = 2;\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "bob tweak", author="Bob <b@x.dev>",
        date="2026-06-10T10:00:00")
    return repo


def test_parse_log_and_renames():
    text = "\x011700000000\x1fAlice\n3\t1\tsrc/a.py\n-\t-\timg.png\n"
    commits = parse_log(text)
    assert commits[0][1] == "Alice"
    assert commits[0][2] == [(3, 1, "src/a.py"), (0, 0, "img.png")]
    assert parse_log("\x011\x1fA\n1\t0\tdir/{old.py => new.py}\n")[0][2][0][2] \
        == "dir/new.py"


def test_bus_factor_math():
    assert bus_factor_of(Counter({"a": 10})) == 1
    assert bus_factor_of(Counter({"a": 5, "b": 5})) == 1  # 50% reached by one
    assert bus_factor_of(Counter({"a": 4, "b": 3, "c": 3})) == 2
    assert bus_factor_of(Counter()) == 0


def test_cycles_tarjan():
    adj = {"a": ["b"], "b": ["a", "c"], "c": ["d"], "d": []}
    assert _cycles(adj) == [["a", "b"]]


def test_analyze_end_to_end(tmp_path):
    r = analyze(make_repo(tmp_path))
    s = r["summary"]
    assert s["commits"] == 6 and s["authors"] == 2
    assert s["repo_bus_factor"] == 1
    assert 0 <= s["health_score"] <= 100
    hot = r["hotspots"][0]
    assert hot["path"] in ("pkg/core.py", "pkg/util.py")
    assert hot["churn"] >= 4 and hot["bus_factor"] == 1
    # secret-like tracked file flagged, value never in any output
    risky = {f["path"]: f for f in r["risky_files"]}
    assert ".env" in risky
    assert any("secret-like" in why for why in risky[".env"]["reasons"])
    for out in (table(r), markdown(r), html_report(r), json.dumps(r), dot(r)):
        assert "do-not-print-this-value" not in out
    # python import cycle core <-> util detected; JS edge resolved
    assert ["pkg/core.py", "pkg/util.py"] in r["dependency_graph"]["cycles"]
    assert ["app.js", "lib.js"] in r["dependency_graph"]["edges"]
    # coupling: core+util changed together 5 times
    pair = [c for c in r["coupling"]
            if set(c["files"]) == {"pkg/core.py", "pkg/util.py"}]
    assert pair and pair[0]["together"] >= 4 and pair[0]["jaccard"] > 0.5
    assert r["activity_by_month"]
    assert {l["language"] for l in r["languages"]} >= {"Python", "JavaScript"}


def test_cli_formats_and_gates(tmp_path, capsys):
    repo = str(make_repo(tmp_path))
    assert main([repo]) == 0
    assert "HOTSPOTS" in capsys.readouterr().out
    assert main([repo, "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["repo"] == "demo"
    out = tmp_path / "report.html"
    assert main([repo, "--format", "html", "-o", str(out)]) == 0
    assert "<svg" in out.read_text()
    assert main([repo, "--fail-on-risk", "10"]) == 1     # .env trips it
    assert main([repo, "--min-health", "99.9"]) == 1
    assert main([repo, "--fail-on-risk", "101"]) == 0


def test_not_a_repo(tmp_path):
    assert main([str(tmp_path)]) == 2
    try:
        analyze(tmp_path)
        raise AssertionError("should raise")
    except XrayError:
        pass


def test_since_window(tmp_path):
    repo = make_repo(tmp_path)
    r = analyze(repo, since="2026-06-05")
    assert r["summary"]["commits"] == 1  # only Bob's commit in window
