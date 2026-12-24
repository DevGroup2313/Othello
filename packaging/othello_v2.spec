# PyInstaller recipe for the Othello v2 app (run by build_v2.py on each kind of computer).
#   macOS: dist-v2/Othello v2.app       Windows and Linux: dist-v2/Othello v2/ (the program beside _internal)
# The app's own program also runs each stage when given --stage (packaging/othello_v2_app.py).
# Clavis-Othello (the vendor/clavis-othello submodule) goes in as files, at clavis-othello/, because Othello loads
# its service by path; the modules that service imports are listed below so PyInstaller packs them too.
# The built-in engine (llama-server) is added after this step by build_v2.py.
# -*- mode: python ; coding: utf-8 -*-

import ast
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent
NAME = "Othello v2"
ICONS = Path(os.environ.get("OTHELLO_ICONS", ROOT / "build" / "icons"))
VERSION = os.environ.get("OTHELLO_VERSION", "2.0.0")
BUILD = os.environ.get("OTHELLO_BUILD", "0")
CLAVIS = ROOT / "vendor" / "clavis-othello"
CLAVIS_FILES = [CLAVIS / "platforms" / "desktop" / "service.py", CLAVIS / "platforms" / "desktop" / "research.py"]
for f in CLAVIS_FILES:
    if not f.is_file():
        raise SystemExit(f"{f} is missing: run  git submodule update --init  first")

datas = [
    (str(ROOT / "v2" / "shell"), "v2/shell"),
    (str(ROOT / "v2" / "common" / "page"), "v2/common/page"),
    (str(ROOT / "v2" / "stage1" / "page"), "v2/stage1/page"),
    (str(ROOT / "v2" / "stage2" / "page"), "v2/stage2/page"),
    (str(ROOT / "v2" / "stage3" / "page"), "v2/stage3/page"),
    (str(ROOT / "build" / "THIRD_PARTY_NOTICES-v2.txt"), "."),
    (str(CLAVIS / "README.md"), "clavis-othello"),      # carries Clavis's copyright notice
] + [(str(f), "clavis-othello/platforms/desktop") for f in CLAVIS_FILES]
binaries = []


def imports_of(path: Path) -> set[str]:
    """Every module a file imports, at its top or inside a function."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.add(node.module)
    return found


hiddenimports = [m for m in collect_submodules("v2") if not m.startswith(("v2.tests", "v2.eval"))]
hiddenimports += ["othello.engine", "othello.models.builtin", "othello.models.providers", "othello.collectors.rss",
                  "othello.window_check"]
hiddenimports += sorted(set().union(*(imports_of(f) for f in CLAVIS_FILES)) - {"__future__", "webview"})

for package in ("webview", "certifi"):
    try:
        d, b, h = collect_all(package)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as exc:  # a package that is not installed is skipped
        print(f"othello_v2.spec: nothing collected for {package} ({exc})")

for dist in ("httpx", "anthropic", "pydantic", "pydantic_core", "feedparser", "cryptography", "pywebview"):
    try:
        datas += copy_metadata(dist)
    except Exception:
        pass

if sys.platform == "darwin":
    hiddenimports += ["webview.platforms.cocoa", "objc", "Foundation", "AppKit", "WebKit", "Quartz", "Security",
                      "UniformTypeIdentifiers"]
elif sys.platform == "win32":
    hiddenimports += ["webview.platforms.edgechromium", "webview.platforms.winforms", "clr", "clr_loader"]
    for package in ("clr_loader", "pythonnet"):
        try:
            d, b, h = collect_all(package)
            datas += d
            binaries += b
            hiddenimports += h
        except Exception as exc:
            print(f"othello_v2.spec: nothing collected for {package} ({exc})")
else:
    hiddenimports += ["webview.platforms.gtk", "webview.platforms.qt"]

a = Analysis(
    [str(ROOT / "packaging" / "othello_v2_app.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    # v2 uses none of v1's web server, readers or speech parts
    excludes=["tkinter", "pytest", "playwright", "llama_cpp", "IPython", "matplotlib", "fastapi", "uvicorn",
              "starlette", "faster_whisper", "ctranslate2", "onnxruntime", "av", "torch", "othello.web"],
    noarchive=False,
)
pyz = PYZ(a.pure)
icon = str(ICONS / ("othello.icns" if sys.platform == "darwin" else "othello.ico"))
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=NAME,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    icon=icon,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name=NAME, upx=False)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name=f"{NAME}.app",
        icon=icon,
        bundle_identifier="com.devgroup2313.othello-v2",
        version=VERSION,
        info_plist={
            "CFBundleName": NAME,
            "CFBundleDisplayName": NAME,
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": BUILD,
            "LSMinimumSystemVersion": "13.3",
            "NSHighResolutionCapable": True,
            "LSApplicationCategoryType": "public.app-category.productivity",
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
            "NSHumanReadableCopyright": "Othello v2 test build. Results must be checked by a person.",
        },
    )
