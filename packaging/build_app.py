"""Build the Othello app for the computer this runs on, test it, and package it.

    python packaging/build_app.py --platform macos-arm64 --version 0.2.0 --build 17

Steps: icons, licence list, the engine (llama-server), PyInstaller, the engine put in
place (and the Mac app signed ad hoc), a self-test of the built app with a tiny model,
then the download: a .dmg for a Mac, an installer and a portable .zip for Windows.
Everything lands in out/.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata as md
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
DIST = ROOT / "dist"
OUT = ROOT / "out"
sys.path.insert(0, str(ROOT / "packaging"))

# A tiny vision model (about 280 MB) that the self-test runs in the built app's own engine.
TEST_MODEL_REV = "b9e4379657e1450d04d02eec8e345667265b0a00"
TEST_MODEL = [
    ("SmolVLM-256M-Instruct-Q8_0.gguf", "2a31195d3769c0b0fd0a4906201666108834848db768af11de1d2cef7cd35e65"),
    ("mmproj-SmolVLM-256M-Instruct-Q8_0.gguf", "7e943f7c53f0382a6fc41b6ee0c2def63ba4fded9ab8ed039cc9e2ab905e0edd"),
]
NAMES = {"macos-arm64": "mac-apple-chip", "macos-x64": "mac-intel", "windows-x64": "windows", "linux-x64": "linux"}


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    print("+", " ".join(str(c) for c in cmd), flush=True)
    return subprocess.run([str(c) for c in cmd], check=True, **kw)


def make_dmg(volume: str, staging: Path, dmg: Path, attempts: int = 5) -> None:
    """Make the disk image, trying again if macOS says "Resource busy".

    On GitHub's Mac machines hdiutil sometimes fails with "create failed - Resource busy" although the app is
    finished (seen on 24 December 2026, after the app had passed its self-test). The cause is not known for
    certain, so the step is simply tried again after a pause; any other failure still stops the build.
    """
    import time
    cmd = ["hdiutil", "create", "-volname", volume, "-srcfolder", staging, "-ov", "-format", "UDZO", dmg]
    for attempt in range(1, attempts + 1):
        print("+", " ".join(str(c) for c in cmd), flush=True)
        done = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
        print(done.stdout, end="", flush=True)
        print(done.stderr, end="", file=sys.stderr, flush=True)
        if done.returncode == 0:
            return
        if "Resource busy" not in done.stderr or attempt == attempts:
            raise subprocess.CalledProcessError(done.returncode, cmd, done.stdout, done.stderr)
        print(f"hdiutil said the disk was busy (attempt {attempt} of {attempts}); trying again in {attempt * 15} s",
              flush=True)
        time.sleep(attempt * 15)


def notices(path: Path) -> None:
    """The licence of every package inside the app, read from the packages themselves."""
    lines = ["Othello carries the following software. Each keeps its own licence.", "",
             "llama.cpp (the built-in engine, llama-server): MIT licence, https://github.com/ggml-org/llama.cpp", ""]
    for dist in sorted(md.distributions(), key=lambda d: (d.metadata["Name"] or "").lower()):
        meta = dist.metadata
        name = meta["Name"]
        if not name or name.lower() in ("pip", "setuptools", "wheel", "pyinstaller", "pyinstaller-hooks-contrib",
                                         "altgraph", "macholib", "pefile", "pywin32-ctypes", "othello"):
            continue
        licence = meta.get("License-Expression") or ""
        if not licence:
            classifiers = [c.split("::")[-1].strip() for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
            licence = "; ".join(classifiers)
        if not licence:
            raw = (meta.get("License") or "").strip().splitlines()
            licence = raw[0][:100] if raw else ""
        lines.append(f"{name} {dist.version}: {licence or 'see the package'}")
    lines += ["", "The AI models are not inside the app. They are downloaded on request from Hugging Face:",
              "Qwen3-VL and Qwen3-Embedding (Apache-2.0, Qwen), Whisper small converted by Systran (MIT)."]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_model(folder: Path) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, sha in TEST_MODEL:
        path = folder / name
        if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            url = f"https://huggingface.co/ggml-org/SmolVLM-256M-Instruct-GGUF/resolve/{TEST_MODEL_REV}/{name}"
            print("downloading", url, flush=True)
            with urllib.request.urlopen(url, timeout=600) as response, open(path, "wb") as out:
                shutil.copyfileobj(response, out)
            if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
                raise SystemExit(f"{name} does not match its pinned SHA-256")
        paths.append(path)
    return paths


def place_engine(platform: str, engine: Path) -> Path:
    if platform.startswith("macos"):
        app = DIST / "Othello.app"
        target = app / "Contents" / "Frameworks" / "engine"
        licences = app / "Contents" / "Resources" / "engine-licences"
    else:
        target = DIST / "Othello" / "engine"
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


def app_program(platform: str) -> Path:
    if platform.startswith("macos"):
        return DIST / "Othello.app" / "Contents" / "MacOS" / "Othello"
    return DIST / "Othello" / ("Othello.exe" if platform.startswith("windows") else "Othello")


def selftest(program: Path, model: list[Path], label: str) -> dict:
    report = BUILD / f"selftest-{label}.json"
    report.unlink(missing_ok=True)
    cmd = [program, "--selftest", "--engine-chat", *model, "--engine-embed", model[0], "--report", report]
    print("+", " ".join(str(c) for c in cmd), flush=True)
    result = subprocess.run([str(c) for c in cmd], timeout=900)
    data = json.loads(report.read_text()) if report.exists() else {"ok": False, "error": "no report written"}
    print(json.dumps(data, indent=2))
    if result.returncode != 0 or not data.get("ok"):
        raise SystemExit(f"the self-test of the {label} app failed")
    OUT.mkdir(parents=True, exist_ok=True)
    shutil.copy2(report, OUT / f"selftest-{NAMES.get(label, label)}.json")  # published beside the downloads
    return data


def place_windows_config(program: Path) -> Path:
    """Put the .NET Framework's settings beside the Windows program (see packaging/windows/app.exe.config)."""
    target = program.with_name(program.name + ".config")
    shutil.copy2(ROOT / "packaging" / "windows" / "app.exe.config", target)
    return target


def as_downloaded(portable: Path, folder: Path) -> Path:
    """Take the app out of the portable .zip and mark every file the way Windows marks files taken out of a downloaded
    .zip (a Zone.Identifier mark, zone 3: the internet). Returns the folder the app is in."""
    if folder.exists():
        shutil.rmtree(folder)
    with zipfile.ZipFile(portable) as z:
        z.extractall(folder)
    for path in [p for p in folder.rglob("*") if p.is_file()]:
        if path.is_file():
            with open(str(path) + ":Zone.Identifier", "w", encoding="ascii", newline="\r\n") as f:
                f.write("[ZoneTransfer]\nZoneId=3\n")
    return folder


def check_window(program: Path, label: str, must_work: bool = True) -> dict:
    """Run the app's --check-window: load the window library, then open a small window and read its page.
    GitHub's Windows machines can draw windows (checked on 24 December 2026), so both must work."""
    report = BUILD / f"selftest-window-{label}.json"
    report.unlink(missing_ok=True)
    cmd = [program, "--check-window", "--report", report]
    print("+", " ".join(str(c) for c in cmd), flush=True)
    try:
        subprocess.run([str(c) for c in cmd], timeout=300)
    except subprocess.TimeoutExpired:
        pass
    data = json.loads(report.read_text(encoding="utf-8")) if report.exists() else {"ok": False, "error": "no report written"}
    print(f"window check, {label}:", json.dumps(data, indent=2), flush=True)
    if must_work and not data.get("library_loads"):
        raise SystemExit(f"the window library did not load in the {label} app: {data.get('error')}")
    if must_work and not data.get("window_opens"):
        raise SystemExit(f"no window opened in the {label} app: {data.get('window_error') or data.get('error')}")
    return data


def windows_window_checks(program: Path, portable: Path, label: str) -> None:
    """The checks 0.2.0 lacked: the window library loads in the built app and in a copy marked as downloaded.
    The marked copy is also tried once without the settings file, to show that the mark is what stops it."""
    check_window(program, label)
    folder = as_downloaded(portable, BUILD / f"downloaded-{label}")
    copy = folder / program.parent.name / program.name
    config = copy.with_name(copy.name + ".config")
    aside = config.with_name(config.name + ".aside")
    config.rename(aside)
    without = check_window(copy, f"{label}-downloaded-without-settings", must_work=False)
    aside.rename(config)
    if without.get("library_loads"):   # then the mark no longer stops it here, and the check below proves less
        print("WARNING: without the settings file the marked copy's window library loaded anyway, so this machine "
              "no longer shows the problem 0.2.0 had", flush=True)
    else:
        print(f"as expected, without the settings file the marked copy's window library does not load "
              f"({without.get('error')})", flush=True)
    check_window(copy, f"{label}-downloaded")
    shutil.rmtree(folder, ignore_errors=True)


def package_mac(version: str, platform: str) -> Path:
    staging = BUILD / "dmg"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    run(["ditto", DIST / "Othello.app", staging / "Othello.app"])
    (staging / "Applications").symlink_to("/Applications")
    dmg = OUT / f"Othello-{version}-{NAMES[platform]}.dmg"
    make_dmg("Othello", staging, dmg)
    return dmg


def package_windows(version: str, model: list[Path]) -> list[Path]:
    portable = OUT / f"Othello-{version}-windows-portable.zip"
    with zipfile.ZipFile(portable, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for path in sorted((DIST / "Othello").rglob("*")):
            if path.is_file():
                z.write(path, Path("Othello") / path.relative_to(DIST / "Othello"))
    iscc = shutil.which("iscc") or next((str(p) for p in (Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 6" / "ISCC.exe",
                                                         Path(os.environ.get("ProgramFiles", "")) / "Inno Setup 6" / "ISCC.exe")
                                        if p.is_file()), None)
    if not iscc:
        raise SystemExit("Inno Setup (ISCC.exe) is not installed")
    run([iscc, "/Qp", f"/DAppVersion={version}", f"/DSourceDir={DIST / 'Othello'}", f"/DOutputDir={OUT}",
         f"/DIconFile={BUILD / 'icons' / 'othello.ico'}", ROOT / "packaging" / "windows" / "othello.iss"])
    windows_window_checks(DIST / "Othello" / "Othello.exe", portable, "windows")
    setup = OUT / f"Othello-Setup-{version}.exe"
    # Install it for this user, test the installed copy, then remove it again.
    place = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Othello"
    run([setup, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/TASKS=", "/LOG=" + str(BUILD / "install.log")])
    installed = place / "Othello.exe"
    if not (installed.exists() and (place / "engine" / "llama-server.exe").exists()):
        raise SystemExit(f"the installer did not put the app and its engine in {place}")
    selftest(installed, model, "windows-installed")
    check_window(installed, "windows-installed")
    uninstaller = place / "unins000.exe"
    run([uninstaller, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"])
    return [setup, portable]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--platform", required=True, choices=sorted(NAMES))
    parser.add_argument("--version", default=None)
    parser.add_argument("--build", default=os.environ.get("GITHUB_RUN_NUMBER", "0"))
    parser.add_argument("--skip-package", action="store_true")
    args = parser.parse_args()
    import get_engine
    import make_icons

    sys.path.insert(0, str(ROOT))
    from othello import __version__
    version = args.version or __version__
    for folder in (DIST, OUT):
        if folder.exists():
            shutil.rmtree(folder)
    OUT.mkdir(parents=True)
    make_icons.main(BUILD / "icons")
    notices(BUILD / "THIRD_PARTY_NOTICES.txt")
    engine = get_engine.fetch(args.platform, BUILD / "engine" / args.platform, BUILD)
    env = {**os.environ, "OTHELLO_VERSION": version, "OTHELLO_BUILD": str(args.build), "OTHELLO_ICONS": str(BUILD / "icons")}
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", DIST, "--workpath", BUILD / "pyinstaller",
         ROOT / "packaging" / "othello.spec"], env=env)
    place_engine(args.platform, engine)
    if args.platform.startswith("windows"):
        place_windows_config(app_program(args.platform))
    model = test_model(BUILD / "test-model")
    selftest(app_program(args.platform), model, args.platform)
    if args.skip_package:
        return
    if args.platform.startswith("macos"):
        made = [package_mac(version, args.platform)]
    elif args.platform.startswith("windows"):
        made = package_windows(version, model)
    else:
        archive = shutil.make_archive(str(OUT / f"Othello-{version}-linux"), "gztar", DIST, "Othello")
        made = [Path(archive)]
    sums = OUT / f"SHA256SUMS-{NAMES[args.platform]}.txt"
    sums.write_text("".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in made))
    for path in made:
        print(f"made {path.name}: {path.stat().st_size / 1024 ** 2:.1f} MB")


if __name__ == "__main__":
    main()
