"""Build the Othello v2 app (with Clavis built in) for the computer this runs on, test it, and package it.

    python packaging/build_v2.py --platform macos-arm64 --build 17

Steps: icons, licence list, the engine (llama-server), PyInstaller with packaging/othello_v2.spec, the engine put in
place (and the Mac app signed ad hoc), a self-test of the built app (its pages, both stages in their own processes,
the built-in Clavis, and the engine answering with a tiny model), then the download: a .dmg for a Mac, an installer
and a portable .zip for Windows, a .tar.gz for Linux. Everything lands in out-v2/. The parts shared with v1's build
(icons, engine, test model, licence list) come from build_app.py, unchanged.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "packaging"))
sys.path.insert(0, str(ROOT))


from build_app import (BUILD, NAMES, check_window, make_dmg, notices, place_windows_config, run, test_model,  # noqa: E402
                       windows_window_checks)

NAME = "Othello v2"
DIST = ROOT / "dist-v2"
OUT = ROOT / "out-v2"


def label() -> str:
    from v2 import RELEASE, __version__
    return f"{__version__}-{RELEASE}"


def app_dir(platform: str) -> Path:
    return DIST / (f"{NAME}.app" if platform.startswith("macos") else NAME)


def app_program(platform: str) -> Path:
    if platform.startswith("macos"):
        return app_dir(platform) / "Contents" / "MacOS" / NAME
    return app_dir(platform) / (f"{NAME}.exe" if platform.startswith("windows") else NAME)


def place_engine(platform: str, engine: Path) -> Path:
    app = app_dir(platform)
    if platform.startswith("macos"):
        target = app / "Contents" / "Frameworks" / "engine"
        licences = app / "Contents" / "Resources" / "engine-licences"
    else:
        target = app / "engine"
        licences = target
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    licences.mkdir(parents=True, exist_ok=True)
    for item in sorted(engine.iterdir()):
        dest = (licences if item.name.startswith("LICENSE") else target) / item.name
        if item.is_symlink():
            dest.symlink_to(os.readlink(item))
        else:
            shutil.copy2(item, dest)
    if platform.startswith("macos"):
        # Sign each engine file, then the app again so its seal covers them (ad hoc: no Apple account).
        for item in sorted(target.iterdir()):
            if not item.is_symlink():
                run(["codesign", "--force", "--sign", "-", "--timestamp=none", item])
        run(["codesign", "--force", "--sign", "-", "--timestamp=none", app])
        run(["codesign", "--verify", "--deep", "--strict", "--verbose=2", app])
    return target


def selftest(program: Path, model: list[Path], name: str) -> dict:
    import json
    report = BUILD / f"selftest-v2-{name}.json"
    report.unlink(missing_ok=True)
    cmd = [program, "--selftest", *(["--engine-chat", *model] if model else []), "--report", report]
    print("+", " ".join(str(c) for c in cmd), flush=True)
    result = subprocess.run([str(c) for c in cmd], timeout=900)
    data = json.loads(report.read_text()) if report.exists() else {"ok": False, "error": "no report written"}
    print(json.dumps(data, indent=2))
    if result.returncode != 0 or not data.get("ok"):
        raise SystemExit(f"the self-test of the {name} app failed")
    OUT.mkdir(parents=True, exist_ok=True)
    shutil.copy2(report, OUT / f"selftest-v2-{NAMES.get(name, name)}.json")  # published beside the downloads
    return data


def clavis_icons(out: Path) -> None:
    """Clavis's own seal, in the two forms Windows and a Mac ask for."""
    from PIL import Image
    seal = Image.open(ROOT / "vendor" / "clavis-othello" / "icons" / "seal-512.png").convert("RGBA")
    seal.save(out / "clavis.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
    seal.save(out / "clavis.icns")


def clavis_window(program: Path, name: str) -> None:
    """Clavis Othello opened by itself: does its own window show its page, ready to use?"""
    report = BUILD / f"clavis-window-{name}.json"
    report.unlink(missing_ok=True)
    result = subprocess.run([str(program), "--check-window", str(report)], timeout=180)
    print("Clavis Othello's own window:", report.read_text() if report.exists() else "no report", flush=True)
    if result.returncode != 0:
        raise SystemExit("Clavis Othello did not open on its own")


def clavis_tab(program: Path, name: str) -> None:
    """Othello's real window: the Clavis tab shows the plugin and a website, takes links and new windows, and Othello
    goes on when the plugin is ended (v2/tab_check.py)."""
    report = BUILD / f"clavis-tab-{name}.json"
    report.unlink(missing_ok=True)
    result = subprocess.run([str(program), "--check-tab", str(report)], timeout=300)
    print("the Clavis tab in Othello's window:", report.read_text(encoding="utf-8") if report.exists() else "no report", flush=True)
    if result.returncode != 0:
        raise SystemExit("the Clavis tab did not work in the built app")


def v2_notices(path: Path) -> None:
    """v1's licence list, with Clavis's notice added."""
    notices(path)
    text = path.read_text(encoding="utf-8").replace("Othello carries", "Othello v2 carries", 1)
    clavis = (ROOT / "vendor" / "clavis-othello" / "README.md").read_text(encoding="utf-8").split("\n\n", 1)[0]
    text += ("\nClavis (built in, at clavis-othello/ inside the app; https://github.com/DevGroup2313/Clavis-Othello):\n"
             + clavis + "\n\nNews data from The GDELT Project (https://www.gdeltproject.org/), whose terms ask for this"
             " citation and link.\n"
             "\nOfficial site addresses and outlets' countries from Wikidata (CC0). Site popularity from The Majestic Million"
             " (https://majestic.com/reports/majestic-million), CC BY 3.0.\n"
             "\nThe headline translator is downloaded on request from Hugging Face: MADLAD-400 3B, by Google (Apache-2.0),"
             " converted to CTranslate2 int8 by Nextcloud.\n")
    path.write_text(text, encoding="utf-8")


def package_mac(platform: str) -> Path:
    staging = BUILD / "dmg-v2"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    run(["ditto", app_dir(platform), staging / f"{NAME}.app"])
    run(["ditto", DIST / "Clavis Othello.app", staging / "Clavis Othello.app"])
    (staging / "Applications").symlink_to("/Applications")
    dmg = OUT / f"Othello-v2-{label()}-{NAMES[platform]}.dmg"
    make_dmg(NAME, staging, dmg)
    return dmg


def package_windows(model: list[Path]) -> list[Path]:
    from v2 import __version__
    portable = OUT / f"Othello-v2-{label()}-windows-portable.zip"
    with zipfile.ZipFile(portable, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for path in sorted(app_dir("windows-x64").rglob("*")):
            if path.is_file():
                z.write(path, Path(NAME) / path.relative_to(app_dir("windows-x64")))
    windows_window_checks(app_program("windows-x64"), portable, "v2-windows")
    iscc = shutil.which("iscc") or next((str(p) for p in (Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 6" / "ISCC.exe",
                                                         Path(os.environ.get("ProgramFiles", "")) / "Inno Setup 6" / "ISCC.exe")
                                        if p.is_file()), None)
    if not iscc:
        raise SystemExit("Inno Setup (ISCC.exe) is not installed")
    run([iscc, "/Qp", f"/DAppVersion={__version__}", f"/DAppLabel={label()}", f"/DSourceDir={app_dir('windows-x64')}",
         f"/DOutputDir={OUT}", f"/DIconFile={BUILD / 'icons' / 'othello.ico'}", ROOT / "packaging" / "windows" / "othello-v2.iss"])
    setup = OUT / f"Othello-v2-Setup-{label()}.exe"
    # Install it for this user, test the installed copy, then remove it again.
    place = Path(os.environ["LOCALAPPDATA"]) / "Programs" / NAME
    run([setup, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/TASKS=", "/LOG=" + str(BUILD / "install-v2.log")])
    installed = place / f"{NAME}.exe"
    if not (installed.exists() and (place / "Clavis Othello.exe").exists() and (place / "engine" / "llama-server.exe").exists()
            and (place / "_internal" / "clavis-othello" / "platforms" / "desktop" / "service.py").exists()):
        raise SystemExit(f"the installer did not put the app, its engine and Clavis in {place}")
    selftest(installed, model, "windows-installed")
    check_window(installed, "v2-windows-installed")
    run([place / "unins000.exe", "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"])
    return [setup, portable]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--platform", required=True, choices=sorted(NAMES))
    parser.add_argument("--build", default=os.environ.get("GITHUB_RUN_NUMBER", "0"))
    parser.add_argument("--skip-package", action="store_true")
    parser.add_argument("--no-model", action="store_true", help="self-test without running the tiny model")
    args = parser.parse_args()
    import get_engine
    import make_icons
    from v2 import __version__

    for folder in (DIST, OUT):
        if folder.exists():
            shutil.rmtree(folder)
    OUT.mkdir(parents=True)
    make_icons.main(BUILD / "icons")
    clavis_icons(BUILD / "icons")
    v2_notices(BUILD / "THIRD_PARTY_NOTICES-v2.txt")
    engine = get_engine.fetch(args.platform, BUILD / "engine" / args.platform, BUILD)
    env = {**os.environ, "OTHELLO_VERSION": __version__, "OTHELLO_BUILD": str(args.build), "OTHELLO_ICONS": str(BUILD / "icons")}
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", DIST, "--workpath", BUILD / "pyinstaller-v2",
         ROOT / "packaging" / "othello_v2.spec"], env=env)
    place_engine(args.platform, engine)
    if args.platform.startswith("windows"):
        place_windows_config(app_program(args.platform))
        place_windows_config(app_dir(args.platform) / "Clavis Othello.exe")
    model = [] if args.no_model else test_model(BUILD / "test-model")
    selftest(app_program(args.platform), model, args.platform)
    if args.platform.startswith("windows"):
        clavis_window(app_dir(args.platform) / "Clavis Othello.exe", args.platform)
    elif args.platform.startswith("macos"):
        clavis_window(DIST / "Clavis Othello.app" / "Contents" / "MacOS" / "Clavis Othello", args.platform)
    if not args.platform.startswith("linux"):
        clavis_tab(app_program(args.platform), args.platform)
    if args.skip_package:
        return
    if args.platform.startswith("macos"):
        made = [package_mac(args.platform)]
    elif args.platform.startswith("windows"):
        made = package_windows(model)
    else:
        made = [Path(shutil.make_archive(str(OUT / f"Othello-v2-{label()}-linux"), "gztar", DIST, NAME))]
    sums = OUT / f"SHA256SUMS-v2-{NAMES[args.platform]}.txt"
    sums.write_text("".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in made), newline="\n")
    for path in made:
        print(f"made {path.name}: {path.stat().st_size / 1024 ** 2:.1f} MB")


if __name__ == "__main__":
    main()
