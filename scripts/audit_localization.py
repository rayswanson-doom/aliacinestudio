"""Scan a source tree for non-English text and report how the interface language is wired.

    python scripts/audit_localization.py [--root backend/upstream] [--out localization-report] [--strict]

Upstream ships 22 interface languages on purpose, so translation catalogs are EXPECTED to hold
non-English text. This report separates catalogs from hard-coded text and shows where the language is
chosen, so English can be made the default without breaking the language switcher.
Exit code is 1 only with --strict and hard-coded non-English text outside catalogs.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List, Tuple

TEXT_EXT = {".py", ".js", ".mjs", ".html", ".htm", ".css", ".json", ".txt", ".yml", ".yaml", ".xml", ".java",
            ".kt", ".md", ".toml", ".ini", ".cfg"}
SKIP = {"tests", "__pycache__", "node_modules", ".git", "venv", ".venv", "dist", "build"}
CATALOG_HINT = re.compile(r"(i18n|locale|lang|translat|message|catalog|strings)", re.IGNORECASE)
RANGES: List[Tuple[str, List[Tuple[int, int]]]] = [
    ("CJK", [(0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF), (0x3000, 0x303F), (0xFF00, 0xFFEF)]),
    ("Kana", [(0x3040, 0x30FF)]),
    ("Hangul", [(0x1100, 0x11FF), (0xAC00, 0xD7AF)]),
    ("Cyrillic", [(0x0400, 0x04FF)]),
    ("Arabic-script", [(0x0600, 0x06FF), (0x0750, 0x077F), (0xFB50, 0xFDFF), (0xFE70, 0xFEFF)]),
    ("Thai", [(0x0E00, 0x0E7F)]),
    ("Indic", [(0x0900, 0x0DFF)]),
    ("Latin-extended", [(0x00C0, 0x024F), (0x1E00, 0x1EFF)]),
]
WORD_SCRIPTS = {name for name, _ in RANGES if name != "Latin-extended"}
LANG_KEY = re.compile(r"""localStorage\.(?:get|set)Item\(\s*['"]([^'"]*(?:lang|locale)[^'"]*)['"]""", re.IGNORECASE)


def classify(ch: str) -> str:
    code = ord(ch)
    for name, spans in RANGES:
        if any(lo <= code <= hi for lo, hi in spans):
            return name
    return "Symbols/punctuation"


def scan_text(text: str) -> Counter:
    return Counter(classify(ch) for ch in text if ord(ch) > 127)


def is_catalog(rel: Path) -> bool:
    return bool(CATALOG_HINT.search(rel.as_posix()))


def scan_tree(root: Path, exclude: Tuple[Path, ...] = ()) -> dict:
    files: Dict[str, dict] = {}
    probes = {"ui_lang_header": [], "storage_keys": defaultdict(list), "navigator_language": [], "env_language": []}
    top = Counter()
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if not path.is_file() or SKIP & set(rel.parts) or path.suffix.lower() not in TEXT_EXT:
            continue
        if path.resolve() in exclude:  # never scan this tool's own report files
            continue
        try:
            if path.stat().st_size > 6 * 1024 * 1024:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        low = text.lower()
        if "ui-lang" in low:
            probes["ui_lang_header"].append(rel.as_posix())
        for key in LANG_KEY.findall(text):
            probes["storage_keys"][key].append(rel.as_posix())
        if "navigator.language" in text:
            probes["navigator_language"].append(rel.as_posix())
        if path.suffix == ".py" and re.search(r"(environ|getenv)[^\n]*(LANG|LOCALE)", text):
            probes["env_language"].append(rel.as_posix())
        counts = scan_text(text)
        if counts:
            sample = next((ln.strip()[:100] for ln in text.splitlines() if any(ord(c) > 127 for c in ln)), "")
            files[rel.as_posix()] = {"catalog": is_catalog(rel), "counts": dict(counts), "sample": sample}
            top[rel.parts[0]] += 1
    hard = {f: d for f, d in files.items()
            if not d["catalog"] and any(k in WORD_SCRIPTS for k in d["counts"])}
    return {"files": files, "hard_coded": hard, "probes": {k: (dict(v) if isinstance(v, defaultdict) else v) for k, v in probes.items()},
            "by_top_folder": dict(top)}


def render(result: dict, root: Path) -> str:
    files, hard = result["files"], result["hard_coded"]
    cats = [f for f, d in files.items() if d["catalog"]]
    probes = result["probes"]
    lines = [f"## Localization scan of `{root}`", "",
             f"Files containing non-ASCII text: **{len(files)}** (translation catalogs: {len(cats)}, "
             f"hard-coded outside catalogs: **{len(hard)}**)", "",
             "Non-English text inside catalogs is expected: upstream offers 22 interface languages.", ""]
    for folder in ("static", "web", "core", "utils", "models"):
        lines.append(f"- `{folder}/`: {result['by_top_folder'].get(folder, 0)} file(s) with non-ASCII text")
    lines += ["", "### How the language is chosen", "",
              f"- Files mentioning a UI-language header: {', '.join(f'`{p}`' for p in probes['ui_lang_header'][:8]) or 'none found'}",
              "- Browser storage keys that look language-related: " +
              (", ".join(f"`{k}` ({len(v)} file(s))" for k, v in probes["storage_keys"].items()) or "none found"),
              f"- Uses `navigator.language`: {', '.join(f'`{p}`' for p in probes['navigator_language'][:6]) or 'no'}",
              f"- Python reads a language env var: {', '.join(f'`{p}`' for p in probes['env_language'][:6]) or 'no'}", ""]
    if hard:
        lines += [f"### Hard-coded non-English text ({len(hard)} files)", ""]
        for f, d in sorted(hard.items()):
            scripts = ", ".join(f"{k}:{v}" for k, v in sorted(d["counts"].items()))
            lines.append(f"- `{f}` [{scripts}] e.g. {d['sample']!r}")
    else:
        lines.append("### No hard-coded non-English text found outside catalogs.")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent / "backend" / "upstream"))
    ap.add_argument("--out", default="localization-report")
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args()
    root = Path(args.root)
    if not root.is_dir():
        print(f"no such directory: {root}", file=sys.stderr)
        return 2
    own = tuple(Path(args.out + ext).resolve() for ext in (".json", ".md"))
    result = scan_tree(root, own)
    Path(args.out + ".json").write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    report = render(result, root)
    Path(args.out + ".md").write_text(report, encoding="utf-8")
    sys.stdout.buffer.write(report[:6000].encode("utf-8", "replace"))
    return 1 if (args.strict and result["hard_coded"]) else 0


if __name__ == "__main__":
    sys.exit(main())
