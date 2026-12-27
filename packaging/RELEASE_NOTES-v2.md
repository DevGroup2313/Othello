Test build of **Othello v2**, which comes with **Clavis Othello**, a separate program that Othello uses as its plugin. It has Stage 1 (news outlets), Stage 2 (social media) and Stage 3 (review and writing).
Its results must be checked by a person before any use. It is a separate program from Othello (v1): both can be
installed, and neither touches the other's data.

**New since v2.0.0-test.4**

* **Writing in Stage 3.** The model's words appear in the box as they are written. If the model cannot answer, the reason stands
  beside the button. A key or server address changed in Settings is used at once; before, Othello had to be started again.
* **Draft with AI** in every box where a person writes. The draft can be changed before saving, and the record keeps the model, its version and the prompt.
* **Collecting headlines** shows the source being read, the whole run's progress, counts, and any source that failed.
* **Folders for headlines.** Each headline goes into the folder of its day. You can make folders of your own, move headlines, and search every
  folder at once. Headlines collected with an earlier test build are filed when Othello v2 first opens. "Find events" is much faster with many headlines.
* **Saved posts**, a small window over the page in the Clavis tab and Social Sources. One press keeps the page that is open.

**Which file to download**

| Your computer | File |
|---|---|
| Mac with an Apple chip (M1 or later) | `Othello-v2-…-mac-apple-chip.dmg` |
| Mac with an Intel chip | `Othello-v2-…-mac-intel.dmg` |
| Windows 10 or 11 (64-bit) | `Othello-v2-Setup-….exe` (installer), or `Othello-v2-…-windows-portable.zip` |

On a Mac, choose Apple menu, About This Mac: "Chip: Apple M…" means an Apple chip. macOS 13.3 or later is needed. The
language and translation of headlines need macOS 14 or later, by their libraries' own labels; on macOS 13 the rest should work without them (not tried).

**Opening it the first time.** These test builds are not signed by Apple or Microsoft, so the system warns once.

* Mac: open the .dmg, drag Othello v2 into Applications, then open it. When macOS says it cannot check the app, open System Settings, Privacy & Security, scroll down and click Open Anyway, then confirm.
* Windows: run the installer. If SmartScreen says "Windows protected your PC", click More info, then Run anyway. It installs for your user only and needs no administrator password.
* Windows, portable .zip: extract it, then open `Othello v2.exe` inside. This build carries a settings file beside
  the program, so it opens even though Windows marks files taken out of a downloaded .zip as coming from the
  internet. The earlier portable copy (v2.0.0-test.1) can fail with "Failed to resolve
  Python.Runtime.Loader.Initialize": right-click the .zip, choose Properties, tick Unblock, press OK, and extract it
  again; or use the installer.
* Mac: macOS may ask whether Othello v2 may "find devices on local networks". It asked on GitHub's Intel Mac, once with a YouTube page open and once with only example.com;
  the cause is not confirmed. Othello itself does not look for devices, so you can press Don't Allow, unless your models run on another computer in your network.

**First start.**

* Create the first account when Othello v2 asks. It becomes the admin account.
* Settings, "Models on this computer": download the models once. Stage 1 uses Qwen3 4B Instruct 2507 (about 2.3 GB) and Stage 2 uses Qwen3-VL 4B Instruct (about 2.8 GB). Models already downloaded by Othello v1 are used as they are. Ollama or an API can be chosen instead.
* To have headlines translated, an admin also downloads the translator there once (MADLAD-400 3B, 3.0 GB). It used about 5.4 GB of
  memory while translating in our test, so a computer with 8 GB of memory may be slow. Without it, everything else works.
* Clavis starts by itself. In the background it downloads GDELT's 15-minute lists of news articles in English and other languages (the last 12 hours at first, then about 9 MB every 15 minutes while Othello v2 is open). Settings, on the "1 · News outlets" tab, can switch it to English only, or off.
* Stage 1: add news outlets (a site's address is enough when it lists a feed), then follow the steps at the top of the page: 1 Collect headlines, 2 Find events, 3 Research (press Research through Clavis on an event), 4 Send to Stages 2 and 3.
* Stage 2: X, TikTok and YouTube open under Social Sources; Instagram, Facebook and Reddit open in a research window from an event. You can sign in there with your own account and look at posts yourself. Othello does not scrape or collect posts on its own.
* Stage 3: choose an event, note your thoughts, then follow the five steps at the top of the page.

**Not yet tried on a real computer.** The API services were not tried with a real key: writing was tested with a stand-in model. The headline folders were used in Othello's window on Linux only. The Saved posts window was opened on
GitHub's Windows and Mac machines, but moved and resized with a mouse on Linux only. GitHub's Windows and Mac machines opened the Clavis tab and a link in it, opened a
YouTube page under Stage 2, and ended the plugin while Othello went on. X and TikTok were opened on Linux only. The translator's model was tried on Linux only. Signing in to the social media platforms was not tried.
A platform may refuse it, and "Sign in with Google" is the likeliest to be refused. On macOS before 14 a sign-in lasts only while Othello is open. "Choose a file…" in Settings was not opened on a Mac or Windows
computer; typing or pasting the file's path always works. A machine translation can be wrong: read the original where it matters.

Your data stays in the OthelloData folder in your home folder (OthelloData/v2); updating or removing the app does not touch it.

**Credits.** News data from [The GDELT Project](https://www.gdeltproject.org/). Outlets' countries from [Wikidata](https://www.wikidata.org/) (CC0). Clavis: Copyright (c) 2026 Yannie D. Forest, all rights reserved, included with the author's permission; its notice is inside the app and in THIRD_PARTY_NOTICES-v2.txt.

`SHA256SUMS.txt` lists each file's SHA-256, so you can check a download. The `selftest-v2-….json` files are the reports of the checks each build ran on GitHub's machines before it was published.
