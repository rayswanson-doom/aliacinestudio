# -*- mode: python ; coding: utf-8 -*-
# Build:  pyinstaller --noconfirm --clean packaging/windows/aliacinestudio.spec
# Default: ONE self-contained AliaCineStudio.exe (needs no Python, Node or system FFmpeg).
# Set ONEFILE=0 for a folder build (starts faster, fewer antivirus false positives).
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).resolve().parents[1]
BACKEND = ROOT / "backend"
UPSTREAM = BACKEND / "upstream"
ONEFILE = os.environ.get("ONEFILE", "1") != "0"

if not (UPSTREAM / "server.py").is_file():
    raise SystemExit("backend/upstream missing - run scripts/fetch_upstream.py first")

sys.path.insert(0, str(BACKEND))
from studio.modules import DEFAULT_PACKAGES, SKIP_PARTS, discover_modules  # noqa: E402

# 1. Upstream's own modules, found by walking files (no import side effects at analysis time).
upstream_modules = discover_modules(UPSTREAM)
build_dir = ROOT / "build"
build_dir.mkdir(exist_ok=True)
module_list = build_dir / "upstream_modules.txt"
module_list.write_text("\n".join(upstream_modules) + "\n", encoding="utf-8")  # read back by `--check`


def data_tree(folder, only_non_python):
    out = []
    base = UPSTREAM / folder
    if not base.is_dir():
        return out
    for f in base.rglob("*"):
        if not f.is_file() or SKIP_PARTS & set(f.relative_to(UPSTREAM).parts):
            continue
        if only_non_python and f.suffix in (".py", ".pyc"):
            continue
        out.append((str(f), str(f.parent.relative_to(UPSTREAM))))
    return out


# 2. Data files: the served web UI, bundled fonts/assets, non-Python files inside packages.
datas = [(str(BACKEND / ".env.template"), "."), (str(module_list), ".")]
datas += data_tree("static", only_non_python=False)
datas += data_tree("resource", only_non_python=False)
for pkg in DEFAULT_PACKAGES:
    datas += data_tree(pkg, only_non_python=True)
if (UPSTREAM / "LICENSE").is_file():
    datas.append((str(UPSTREAM / "LICENSE"), "licenses"))  # keep the MIT notice with the binary

# 3. Third-party packages with data files, native binaries or plugin-style dynamic imports.
#    imageio_ffmpeg carries the static FFmpeg executable. Packages not installed are skipped.
# 2b. The Studio workspace UI (served at /studio/) and the modules that are imported lazily by the launcher.
STUDIO_UI = BACKEND / "studio" / "ui"
for required in ("index.html", "studio.css", "studio.js", "favicon.svg"):
    if not (STUDIO_UI / required).is_file():
        raise SystemExit(f"Studio UI file missing: {STUDIO_UI / required}")
datas += [(str(f), "studio/ui") for f in STUDIO_UI.iterdir() if f.is_file()]
STUDIO_MODULES = ["studio.routes", "studio.api", "studio.lang", "studio.references", "studio.characters",
                  "studio.multishot", "studio.frames", "studio.errors"]

binaries, hiddenimports = [], list(upstream_modules) + STUDIO_MODULES
for pkg in (
    "imageio_ffmpeg", "imageio", "moviepy", "proglog", "decorator", "tqdm",
    "edge_tts", "aiohttp", "aiosignal", "frozenlist", "multidict", "yarl", "certifi",
    "mishkal", "pyarabic", "tashaphyne", "naftawayh", "alyahmor", "qalsadi",
    "arabic_reshaper", "bidi", "json_repair", "srt", "PIL",
    "uvicorn", "starlette", "fastapi", "anyio", "h11", "websockets", "multipart", "python_multipart",
    "pydantic", "pydantic_core", "pydantic_settings", "dotenv", "yaml", "tenacity",
    "requests", "urllib3", "charset_normalizer", "idna",
):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as exc:  # noqa: BLE001
        print(f"[spec] skipping optional package {pkg}: {exc}")

a = Analysis(
    [str(BACKEND / "launcher.py")],
    pathex=[str(BACKEND), str(UPSTREAM)],
    binaries=binaries,
    datas=datas,
    hiddenimports=sorted(set(hiddenimports)),
    excludes=["tkinter", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)

if ONEFILE:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="AliaCineStudio",
              console=True, upx=False)
else:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="AliaCineStudio",
              console=True, upx=False)
    coll = COLLECT(exe, a.binaries, a.datas, name="AliaCineStudio", upx=False)
