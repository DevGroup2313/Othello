Test build of Othello. It writes drafts only: a person must check every story before any use.

**Which file to download**

| Your computer | File |
|---|---|
| Mac with an Apple chip (M1 or later) | `Othello-…-mac-apple-chip.dmg` |
| Mac with an Intel chip | `Othello-…-mac-intel.dmg` |
| Windows 10 or 11 (64-bit) | `Othello-Setup-….exe` (installer), or `Othello-…-windows-portable.zip` |

On a Mac, choose Apple menu, About This Mac: "Chip: Apple M…" means an Apple chip. macOS 13.3 or later is needed.

**Opening it the first time.** These test builds are not signed by Apple or Microsoft, so the system warns once.

* Mac: open the .dmg, drag Othello into Applications, then open it. When macOS says it cannot check the app, open System Settings, Privacy & Security, scroll down and click Open Anyway, then confirm.
* Windows: run the installer. If SmartScreen says "Windows protected your PC", click More info, then Run anyway. It installs for your user only and needs no administrator password.
* Windows, portable .zip: extract it, then open `Othello.exe` inside. Builds from 24 December 2026 on carry a settings
  file beside the program, so they open even though Windows marks files taken out of a downloaded .zip as coming
  from the internet. An earlier portable copy (0.2.0) can fail with "Failed to resolve
  Python.Runtime.Loader.Initialize": right-click the .zip, choose Properties, tick Unblock, press OK, and extract it
  again; or use the installer.

**First start.** Create the first account (it becomes the admin). Then Othello offers to download its AI models once (about 4 GB). After that, everything works offline. Your data stays in the OthelloData folder in your home folder; updating or removing the app does not touch it.

`SHA256SUMS.txt` lists each file's SHA-256, so you can check a download.

The `selftest-….json` files are the reports of the checks each build ran on GitHub's machines before it was published.
