"""Static audit of the vendored upstream (read-only; stdlib only).

    python scripts/audit_upstream.py [--root backend/upstream] [--out audit-report] [--strict]

Writes <out>.md and <out>.json. Exit code is 1 only with --strict and at least one FAIL finding.
These are heuristics to direct a human review, not proof of safety or of a vulnerability.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import List

SKIP = {"tests", "__pycache__", "node_modules", ".venv", "venv"}
SUBPROC = {"subprocess.run", "subprocess.Popen", "subprocess.call", "subprocess.check_call",
           "subprocess.check_output", "Popen", "asyncio.create_subprocess_exec"}
SHELLY = {"os.system", "os.popen", "asyncio.create_subprocess_shell", "commands.getoutput",
          "subprocess.getoutput", "subprocess.getstatusoutput"}
DYNAMIC = {"importlib.import_module", "__import__", "pkgutil.iter_modules", "pkgutil.walk_packages",
           "importlib.util.spec_from_file_location"}
RISKY_SINKS = {"FileResponse", "open", "os.path.join", "Path", "shutil.rmtree", "os.remove",
               "os.unlink", "shutil.copy", "shutil.copyfile", "shutil.move", "send_file"}
SAFE_HINTS = ("realpath", "resolve", "is_relative_to", "commonpath", "safe", "valid", "sanit", "isalnum",
              "fullmatch", "basename", "uuid", "isidentifier")
ROUTE_METHODS = {"get", "post", "put", "delete", "patch", "api_route", "websocket"}
DATA_NAMES = re.compile(r"\.working_dir|\.agnes_config")


def dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = dotted(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    return ""


def snippet(node: ast.AST, limit: int = 140) -> str:
    try:
        text = ast.unparse(node)
    except Exception:  # noqa: BLE001
        text = "<unparseable>"
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "..."


class Auditor(ast.NodeVisitor):
    def __init__(self, rel: str):
        self.rel, self.items = rel, []

    def add(self, sev: str, cat: str, node: ast.AST, msg: str) -> None:
        self.items.append({"severity": sev, "category": cat, "where": f"{self.rel}:{getattr(node, 'lineno', 0)}",
                           "detail": msg})

    def visit_Name(self, node: ast.Name) -> None:
        if node.id == "__file__":
            self.add("INFO", "file-relative-path", node, "uses __file__ (check it is not a writable data location)")

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str):
            if "ffprobe" in node.value.lower():
                self.add("INFO", "ffprobe", node, f"mentions ffprobe: {node.value[:80]!r}")
            if DATA_NAMES.search(node.value):
                self.add("INFO", "data-dir", node, f"data directory constant: {node.value[:80]!r}")

    def visit_Call(self, node: ast.Call) -> None:
        name = dotted(node.func)
        kw = {k.arg: k.value for k in node.keywords if k.arg}
        if name in SHELLY:
            self.add("FAIL", "shell", node, f"{name} runs a shell: {snippet(node)}")
        elif name in SUBPROC:
            shell = kw.get("shell")
            if isinstance(shell, ast.Constant) and shell.value is True:
                self.add("FAIL", "shell", node, f"shell=True: {snippet(node)}")
            elif shell is not None and not isinstance(shell, ast.Constant):
                self.add("WARN", "shell", node, f"shell= is not a literal: {snippet(node)}")
            first = node.args[0] if node.args else kw.get("args")
            if isinstance(first, (ast.Constant, ast.JoinedStr, ast.BinOp)) or (
                    isinstance(first, ast.Call) and dotted(first.func).endswith("format")):
                self.add("WARN", "command-string", node, f"command is a string, not an argument list: {snippet(node)}")
            elif isinstance(first, (ast.List, ast.Tuple)):
                dyn = [snippet(e, 60) for e in first.elts if not isinstance(e, ast.Constant)]
                if dyn:
                    self.add("INFO", "command-args", node, "dynamic arguments: " + ", ".join(dyn[:8]))
            if first is not None and "ffprobe" in snippet(first, 400).lower():
                self.add("INFO", "ffprobe", node, f"runs ffprobe: {snippet(node)}")
        elif name in DYNAMIC:
            self.add("INFO", "dynamic-import", node, snippet(node))
        elif name in ("eval", "exec"):
            self.add("WARN", "eval", node, snippet(node))
        elif name in ("tempfile.mkdtemp", "tempfile.mkstemp", "tempfile.NamedTemporaryFile",
                      "tempfile.TemporaryDirectory", "tempfile.gettempdir"):
            self.add("INFO", "temp-dir", node, snippet(node))
        elif name in ("os.getcwd", "Path.cwd"):
            self.add("INFO", "cwd", node, snippet(node))
        self.generic_visit(node)


def route_checks(tree: ast.AST, rel: str) -> List[dict]:
    out = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        route = None
        for dec in fn.decorator_list:
            if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and dec.func.attr in ROUTE_METHODS:
                route = dec
        if route is None:
            continue
        params = {a.arg for a in fn.args.args + fn.args.kwonlyargs} - {"self", "request", "background_tasks"}
        body_src = snippet(fn, 100000).lower()
        validated = any(h in body_src for h in SAFE_HINTS)
        for call in sorted((n for n in ast.walk(fn) if isinstance(n, ast.Call)), key=lambda n: (n.lineno, n.col_offset)):
            if dotted(call.func) in RISKY_SINKS:
                used = {n.id for a in call.args for n in ast.walk(a) if isinstance(n, ast.Name)} & params
                if used and not validated:
                    out.append({"severity": "WARN", "category": "path-param",
                                "where": f"{rel}:{call.lineno}",
                                "detail": f"route parameter(s) {sorted(used)} reach {dotted(call.func)}() with no visible "
                                          f"validation in '{fn.name}'"})
                    break  # one finding per route function
    return out


def audit(root: Path) -> List[dict]:
    findings = []
    for py in sorted(root.rglob("*.py")):
        rel = py.relative_to(root)
        if SKIP & set(rel.parts):
            continue
        try:
            tree = ast.parse(py.read_text(encoding="utf-8", errors="replace"), filename=str(py))
        except SyntaxError as exc:
            findings.append({"severity": "WARN", "category": "parse", "where": str(rel), "detail": str(exc)})
            continue
        a = Auditor(rel.as_posix())
        a.visit(tree)
        findings += a.items
        if rel.parts[:2] == ("web", "routes") or rel.name == "server.py":
            findings += route_checks(tree, rel.as_posix())
    return findings


def render(findings: List[dict], root: Path) -> str:
    counts = Counter(f["severity"] for f in findings)
    cats = Counter((f["severity"], f["category"]) for f in findings)
    ffprobe_used = any(f["category"] == "ffprobe" and f["detail"].startswith("runs ffprobe") for f in findings)
    lines = [f"## Upstream audit of `{root}`", "",
             f"FAIL: **{counts['FAIL']}**, WARN: **{counts['WARN']}**, INFO: {counts['INFO']}  ",
             f"ffprobe executed by upstream code: **{'yes (shim is active)' if ffprobe_used else 'not found'}**", "",
             "Heuristic scan: it directs review, it does not prove safety.", "",
             "| Severity | Category | Count |", "|---|---|---|"]
    lines += [f"| {s} | {c} | {n} |" for (s, c), n in sorted(cats.items())]
    for sev in ("FAIL", "WARN", "INFO"):
        rows = [f for f in findings if f["severity"] == sev]
        if rows:
            lines += ["", f"### {sev} ({len(rows)})", ""]
            cap = 400 if sev != "INFO" else 150
            lines += [f"- `{f['where']}` [{f['category']}] {f['detail']}" for f in rows[:cap]]
            if len(rows) > cap:
                lines.append(f"- ... {len(rows) - cap} more in the JSON report")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent / "backend" / "upstream"))
    ap.add_argument("--out", default="audit-report")
    ap.add_argument("--strict", action="store_true", help="exit 1 when any FAIL finding exists")
    args = ap.parse_args()
    root = Path(args.root)
    if not root.is_dir():
        print(f"no such directory: {root}", file=sys.stderr)
        return 2
    findings = audit(root)
    Path(args.out + ".json").write_text(json.dumps(findings, indent=1), encoding="utf-8")
    report = render(findings, root)
    Path(args.out + ".md").write_text(report, encoding="utf-8")
    print(report[:6000])
    fails = sum(1 for f in findings if f["severity"] == "FAIL")
    for f in findings:
        if f["severity"] == "FAIL":
            print(f"::error file={f['where'].rsplit(':', 1)[0]}::{f['detail'][:200]}")
    return 1 if (args.strict and fails) else 0


if __name__ == "__main__":
    sys.exit(main())
