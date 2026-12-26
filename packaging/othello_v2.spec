# PyInstaller recipe for the Othello v2 app (run by build_v2.py on each kind of computer).
#   macOS: dist-v2/Othello v2.app       Windows and Linux: dist-v2/Othello v2/ (the program beside _internal)
# The app's own program also runs each stage when given --stage (packaging/othello_v2_app.py).
# Clavis Othello is a second program beside it: Othello starts it as its plugin, and on Windows it also has a place of
# its own in the Start menu. On a Mac an app is one program, so Clavis Othello.app is made as well, for opening it alone.
# Its files go in as they are, at clavis-othello/, because it reads them by path; the modules they import are listed
# below so PyInstaller packs them too.
# The built-in engine (llama-server) is added after this step by build_v2.py.
# -*- mode: python ; coding: utf-8 -*-

import ast
import os
import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent
NAME = "Othello v2"
ICONS = Path(os.environ.get("OTHELLO_ICONS", ROOT / "build" / "icons"))
VERSION = os.environ.get("OTHELLO_VERSION", "2.0.0")
BUILD = os.environ.get("OTHELLO_BUILD", "0")
CLAVIS = ROOT / "vendor" / "clavis-othello"
CLAVIS_NAME = "Clavis Othello"
CLAVIS_CODE = [CLAVIS / "platforms" / "desktop" / f for f in ("service.py", "research.py", "app.py")] \
    + [CLAVIS / "platforms" / "othello" / "clavis_othello.py"] \
    + sorted((CLAVIS / "platforms" / "othello" / "social").glob("*.py"))      # the connectors, read from this folder
if len(CLAVIS_CODE) < 8:
    raise SystemExit("Clavis Othello's social connectors are missing: run  git submodule update --init  first")
CLAVIS_FILES = CLAVIS_CODE + [CLAVIS / f for f in ("platforms/othello/bridge.js", "clavis.html", "sw.js", "app.json",
                                                  "icons/seal-32.png", "icons/seal-192.png", "README.md",
                                                  "platforms/othello/saved/index.html", "platforms/othello/saved/note.css",
                                                  "platforms/othello/saved/saved.css", "platforms/othello/saved/saved.js",
                                                  "platforms/othello/saved/floating.js")]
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
    (str(ROOT / "v2" / "stage1" / "countries.json"), "v2/stage1"),
]
# README.md carries Clavis's copyright notice
clavis_datas = [(str(f), str(Path("clavis-othello") / f.parent.relative_to(CLAVIS)).replace("\\", "/")) for f in CLAVIS_FILES]
datas += clavis_datas
binaries = []


def imports_of(path: Path) -> set[str]:
    """Every module a file imports, at its top or inside a function."""
    found = set()
    # Clavis's app.py has places to fill in, such as @@PORT@@
    for node in ast.walk(ast.parse(re.sub(r"@@[A-Z_]+@@", "othello", path.read_text(encoding="utf-8")))):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.add(node.module)
    return found


hiddenimports = [m for m in collect_submodules("v2") if not m.startswith(("v2.tests", "v2.eval"))]
hiddenimports += ["othello.engine", "othello.models.builtin", "othello.models.providers", "othello.collectors.rss",
                  "othello.window_check"]
clavis_imports = sorted(set().union(*(imports_of(f) for f in CLAVIS_CODE)) - {"__future__", "webview", "othello_service"})
hiddenimports += clavis_imports

for package in ("webview", "certifi", "ctranslate2", "sentencepiece", "py3langid"):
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
              "starlette", "faster_whisper", "onnxruntime", "av", "torch", "othello.web"],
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

# Clavis Othello, from the same parts: what both programs use is packed once
clavis_a = Analysis(
    [str(CLAVIS / "platforms" / "othello" / "clavis_othello.py")],
    pathex=[],
    binaries=[],
    datas=clavis_datas,
    hiddenimports=clavis_imports + [h for h in hiddenimports if h.split(".")[0] in ("webview", "objc", "Foundation", "AppKit", "WebKit",
                                    "Quartz", "Security", "UniformTypeIdentifiers", "clr", "clr_loader", "pythonnet")],
    excludes=["tkinter", "pytest", "playwright", "IPython", "matplotlib", "numpy", "torch", "ctranslate2", "othello", "v2"],
    noarchive=False,
)
clavis_icon = str(ICONS / ("clavis.icns" if sys.platform == "darwin" else "clavis.ico"))
clavis_exe = EXE(PYZ(clavis_a.pure), clavis_a.scripts, [], exclude_binaries=True, name=CLAVIS_NAME, console=False,
                 disable_windowed_traceback=False, argv_emulation=False, icon=clavis_icon, upx=False)
coll = COLLECT(exe, clavis_exe, a.binaries, a.datas, clavis_a.binaries, clavis_a.datas, name=NAME, upx=False)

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
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True, "NSAllowsArbitraryLoadsInWebContent": True},
            "NSHumanReadableCopyright": "Othello v2 test build. Results must be checked by a person.",
        },
    )
    BUNDLE(
        COLLECT(clavis_exe, clavis_a.binaries, clavis_a.datas, name=CLAVIS_NAME, upx=False),
        name=f"{CLAVIS_NAME}.app",
        icon=clavis_icon,
        bundle_identifier="com.devgroup2313.clavis-othello",
        version=VERSION,
        info_plist={
            "CFBundleName": CLAVIS_NAME,
            "CFBundleDisplayName": CLAVIS_NAME,
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": BUILD,
            "LSMinimumSystemVersion": "13.3",
            "NSHighResolutionCapable": True,
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True, "NSAllowsArbitraryLoadsInWebContent": True},
            "NSHumanReadableCopyright": "Copyright (c) 2026 Yannie D. Forest. All rights reserved.",
        },
    )
