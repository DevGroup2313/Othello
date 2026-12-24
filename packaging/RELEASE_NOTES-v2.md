Test build of **Othello v2**, with Clavis built in. It has Stage 1 (news outlets), Stage 2 (social media) and Stage 3 (review and writing).
Its results must be checked by a person before any use. It is a separate program from Othello (v1): both can be
installed, and neither touches the other's data.

**Which file to download**

| Your computer | File |
|---|---|
| Mac with an Apple chip (M1 or later) | `Othello-v2-…-mac-apple-chip.dmg` |
| Mac with an Intel chip | `Othello-v2-…-mac-intel.dmg` |
| Windows 10 or 11 (64-bit) | `Othello-v2-Setup-….exe` (installer), or `Othello-v2-…-windows-portable.zip` |

On a Mac, choose Apple menu, About This Mac: "Chip: Apple M…" means an Apple chip. macOS 13.3 or later is needed.

**Opening it the first time.** These test builds are not signed by Apple or Microsoft, so the system warns once.

* Mac: open the .dmg, drag Othello v2 into Applications, then open it. When macOS says it cannot check the app, open System Settings, Privacy & Security, scroll down and click Open Anyway, then confirm.
* Windows: run the installer. If SmartScreen says "Windows protected your PC", click More info, then Run anyway. It installs for your user only and needs no administrator password.
* Windows, portable .zip: extract it, then open `Othello v2.exe` inside. Builds from 24 December 2026 on carry a settings
  file beside the program, so they open even though Windows marks files taken out of a downloaded .zip as coming
  from the internet. An earlier portable copy (v2.0.0-test.1) can fail with "Failed to resolve
  Python.Runtime.Loader.Initialize": right-click the .zip, choose Properties, tick Unblock, press OK, and extract it
  again; or use the installer.

**First start.**

* Settings, Built-in AI: download the models once. Stage 1 uses Qwen3 4B Instruct 2507 (about 2.3 GB) and Stage 2 uses Qwen3-VL 4B Instruct (about 2.8 GB). Models already downloaded by Othello v1 are used as they are. Ollama or an API can be chosen instead.
* Clavis starts by itself. In the background it downloads GDELT's 15-minute lists of news articles in English and other languages (the last 12 hours at first, then about 9 MB every 15 minutes while Othello v2 is open). Settings, "News search (Clavis)" shows what it holds and can switch to English only, or off.
* Stage 1: add news outlets (a site's address is enough when it lists a feed), then follow the steps at the top of the page: 1 Collect headlines, 2 Find events, 3 Research (press Research through Clavis on an event), 4 Send to Stage 2.
* Stage 2: the research window opens inside Othello v2 for you to sign in to your own X or TikTok account and look at posts yourself. Othello does not scrape or collect posts on its own.

Your data stays in the OthelloData folder in your home folder (OthelloData/v2); updating or removing the app does not touch it.

**Credits.** News data from [The GDELT Project](https://www.gdeltproject.org/). Clavis: Copyright (c) 2026 Yannie D. Forest, all rights reserved; its notice is inside the app and in THIRD_PARTY_NOTICES-v2.txt.

`SHA256SUMS.txt` lists each file's SHA-256, so you can check a download. The `selftest-v2-….json` files are the reports of the checks each build ran on GitHub's machines before it was published.
