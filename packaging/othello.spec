# PyInstaller recipe for the Othello app (run by build_app.py on each kind of computer).
#   macOS: dist/Othello.app       Windows and Linux: dist/Othello/ (Othello.exe beside _internal)
# The built-in engine (llama-server) is added after this step by build_app.py, so its
# libraries keep their own layout.
# -*- mode: python ; coding: utf-8 -*-

import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent
ICONS = Path(os.environ.get("OTHELLO_ICONS", ROOT / "build" / "icons"))
VERSION = os.environ.get("OTHELLO_VERSION", "0.2.0")
BUILD = os.environ.get("OTHELLO_BUILD", "0")

datas = [
    (str(ROOT / "othello" / "web" / "static"), "othello/web/static"),
    (str(ROOT / "othello" / "migrations"), "othello/migrations"),
    (str(ROOT / "build" / "THIRD_PARTY_NOTICES.txt"), "."),
]
binaries = []
hiddenimports = collect_submodules("othello") + collect_submodules("uvicorn")

# Packages without a PyInstaller hook, or with files a hook leaves out: the voice detector
# model inside faster-whisper, trafilatura's settings and word lists, the HEIC plugin's library.
for package in ("faster_whisper", "ctranslate2", "trafilatura", "htmldate", "justext", "courlan", "pillow_heif",
                "tokenizers", "webview", "certifi", "tld", "lxml_html_clean", "dateparser"):
    try:
        d, b, h = collect_all(package)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as exc:  # a package that is not installed is skipped
        print(f"othello.spec: nothing collected for {package} ({exc})")

# Some packages read their own version number while running.
for dist in ("fastapi", "starlette", "uvicorn", "httpx", "anthropic", "pydantic", "pydantic_core", "huggingface_hub",
             "tokenizers", "tqdm", "regex", "requests", "packaging", "filelock", "numpy", "faster_whisper",
             "ctranslate2", "onnxruntime", "av", "pypdf", "python-docx", "trafilatura", "pillow", "pywebview"):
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
            print(f"othello.spec: nothing collected for {package} ({exc})")
else:
    hiddenimports += ["webview.platforms.gtk", "webview.platforms.qt"]

a = Analysis(
    [str(ROOT / "packaging" / "othello_app.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "pytest", "playwright", "llama_cpp", "IPython", "matplotlib"],
    noarchive=False,
)
pyz = PYZ(a.pure)
icon = str(ICONS / ("othello.icns" if sys.platform == "darwin" else "othello.ico"))
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Othello",
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    icon=icon,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Othello", upx=False)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Othello.app",
        icon=icon,
        bundle_identifier="com.devgroup2313.othello",
        version=VERSION,
        info_plist={
            "CFBundleName": "Othello",
            "CFBundleDisplayName": "Othello",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": BUILD,
            "LSMinimumSystemVersion": "13.3",
            "NSHighResolutionCapable": True,
            "LSApplicationCategoryType": "public.app-category.productivity",
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
            "NSHumanReadableCopyright": "Othello story workbench. Drafts must be checked by a person.",
        },
    )
