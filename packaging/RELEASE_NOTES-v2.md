Test build of **Othello v2**, with Clavis built in. It has Stage 1 (news outlets), Stage 2 (social media) and Stage 3 (review and writing).
Its results must be checked by a person before any use. It is a separate program from Othello (v1): both can be
installed, and neither touches the other's data.

**New since v2.0.0-test.1**

* Sign-in for the whole app. The first account made on a computer is the admin account, which can change Settings.
* Stage 1 is now "News outlets", with four guided steps. Outlets keep the names you gave them.
* Stage 2 is now "Social media", with six platforms: X, TikTok, YouTube, Instagram, Facebook and Reddit.
* Stage 3, "Review and writing", is new. It helps you choose sources, write a fact sheet or a story draft, check it,
  and export it once you have marked it as checked.
* Settings has tabs for the whole pipeline, each stage, the models on this computer, and accounts. An admin can add
  model files of their own (GGUF format).
* The Windows portable copy now opens from a downloaded .zip (see below).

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
* Windows, portable .zip: extract it, then open `Othello v2.exe` inside. This build carries a settings file beside
  the program, so it opens even though Windows marks files taken out of a downloaded .zip as coming from the
  internet. The earlier portable copy (v2.0.0-test.1) can fail with "Failed to resolve
  Python.Runtime.Loader.Initialize": right-click the .zip, choose Properties, tick Unblock, press OK, and extract it
  again; or use the installer.

**First start.**

* Create the first account when Othello v2 asks. It becomes the admin account.
* Settings, "Models on this computer": download the models once. Stage 1 uses Qwen3 4B Instruct 2507 (about 2.3 GB) and Stage 2 uses Qwen3-VL 4B Instruct (about 2.8 GB). Models already downloaded by Othello v1 are used as they are. Ollama or an API can be chosen instead.
* Clavis starts by itself. In the background it downloads GDELT's 15-minute lists of news articles in English and other languages (the last 12 hours at first, then about 9 MB every 15 minutes while Othello v2 is open). Settings, on the "1 · News outlets" tab, can switch it to English only, or off.
* Stage 1: add news outlets (a site's address is enough when it lists a feed), then follow the steps at the top of the page: 1 Collect headlines, 2 Find events, 3 Research (press Research through Clavis on an event), 4 Send to Stage 2.
* Stage 2: each platform's button opens its own search in a research window inside Othello v2. You can sign in there with your own account and look at posts yourself. Othello does not scrape or collect posts on its own.
* Stage 3: choose an event, note your thoughts, then follow the five steps at the top of the page.

**Not yet tried on a real computer.** The Windows window fix was checked on GitHub's Windows machine, not on a
person's computer. The six platforms' search addresses were checked only for their form; Instagram's may need a
sign-in or may change. "Choose a file…" in Settings was not opened on a Mac or Windows computer; typing or pasting
the file's path always works.

Your data stays in the OthelloData folder in your home folder (OthelloData/v2); updating or removing the app does not touch it.

**Credits.** News data from [The GDELT Project](https://www.gdeltproject.org/). Clavis: Copyright (c) 2026 Yannie D. Forest, all rights reserved; its notice is inside the app and in THIRD_PARTY_NOTICES-v2.txt.

`SHA256SUMS.txt` lists each file's SHA-256, so you can check a download. The `selftest-v2-….json` files are the reports of the checks each build ran on GitHub's machines before it was published.
