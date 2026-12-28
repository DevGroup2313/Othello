# Othello

Othello is a workbench for turning news and social media data into story drafts. It collects headlines, reads the documents, pictures and videos you add, finds copies, translates, groups articles that report the same event, ranks social posts and added files against each event, and helps you write a story from sources you have approved. Every step can be done by hand or automatically, and the result is always a draft that a person must check.

Othello runs on your own computer, as an app for Mac and Windows. It works without internet, and it uses the internet only when you choose to fetch news sources, to download its AI models once, or to call a frontier model API (Claude, Gemini or OpenAI). Its own built-in AI is the default.

## Contents

1. [What Othello does](#what-othello-does)
2. [Download the app (Mac and Windows)](#download-the-app-mac-and-windows)
3. [Built-in AI and its models](#built-in-ai-and-its-models)
4. [Run from the source code instead](#run-from-the-source-code-instead)
5. [Local models with Ollama (optional)](#local-models-with-ollama-optional)
6. [Speaking your angle with Handy](#speaking-your-angle-with-handy)
7. [Reading files: documents, pictures and videos](#reading-files-documents-pictures-and-videos)
8. [Frontier model APIs](#frontier-model-apis)
9. [Working by hand or with AI](#working-by-hand-or-with-ai)
10. [The record](#the-record)
11. [Offline mode, backups and your data](#offline-mode-backups-and-your-data)
12. [Your answers and where they are built](#your-answers-and-where-they-are-built)
13. [What has been tested](#what-has-been-tested)
14. [Limits and next steps](#limits-and-next-steps)
15. [For developers](#for-developers)

## What Othello does

| Stage | What happens | Where in the app |
|---|---|---|
| 1. Collection | RSS feeds, GDELT searches, imports of articles and social posts (CSV or a form), and files you add from this computer. Run now, or on a schedule. | Sources |
| 2. Processing | Readers turn added files into text: documents are read, pictures described and videos transcribed. Articles keep their headline, link and metadata; an article page is read only when you ask (off by default). Times in UTC. Exact copies removed by link; near copies found by headline. Translation into your working language. Entity tagging (people, places, organisations). | Processing |
| 3. Event grouping | Articles that share entities or words within a time window become candidates; a similarity check confirms them. People accept, reject, merge and split. | Events |
| 4. Social ranking | Posts and added files are scored against each event on shared entities, shared words (caption, transcript and what the readers found) and time. The best 30 per event are kept for review. | Events, inside each event |
| 5. Review and writing | Choose citations and labels, give your angle (typed or spoken with Handy), write the draft yourself or have a model draft it from your approved citations only, run the citation check, keep every version, mark the draft as checked, export. | Stories |
| 6. Publishing | Not part of Othello. Exports are drafts for your own publishing tools. | Stories, Export |

The Pipeline page shows every stage, its mode, what is waiting for a person, and the progress of a run.

## Download the app (Mac and Windows)

The apps are built on GitHub from this repository and published on its [Releases page](https://github.com/DevGroup2313/Othello/releases).
The newest build is [Othello v2 2.0.0-test.5](https://github.com/DevGroup2313/Othello/releases/tag/v2.0.0-test.5); from the next build on,
each new one is also marked as the latest release, at [releases/latest](https://github.com/DevGroup2313/Othello/releases/latest).
Download the file for your computer:

| Your computer | File |
|---|---|
| Mac with an Apple chip (M1 or later) | `Othello-v2-…-mac-apple-chip.dmg` |
| Mac with an Intel chip | `Othello-v2-…-mac-intel.dmg` |
| Windows 10 or 11, 64-bit | `Othello-v2-Setup-….exe` (installer) or `Othello-v2-…-windows-portable.zip` |

On a Mac, choose Apple menu, About This Mac: "Chip: Apple M…" means an Apple chip, "Processor: Intel" an Intel one. The Mac apps need macOS 13.3 or later, because the built-in engine needs it.

**Opening it the first time.** These are test builds, not signed by Apple or Microsoft, so each system warns once:

* **Mac:** open the .dmg and drag Othello into Applications. Open it. When macOS says it cannot check the app, open System Settings, Privacy & Security, scroll down and click Open Anyway, then confirm.
* **Windows:** run the installer. If SmartScreen says "Windows protected your PC", click More info, then Run anyway. It installs for your user only, needs no administrator password, and adds Othello to the Start menu (and, if you leave the box ticked, the desktop). Remove it in Settings, Apps. The window uses Microsoft Edge WebView2, which comes with Windows 11 and updated Windows 10.
* **Windows, portable .zip:** extract it and open `Othello.exe` inside. Windows marks files taken out of a downloaded
  .zip as coming from the internet, and the .NET Framework, which draws the window, refuses to load such files unless
  the program's settings file allows it. 0.2.0 had no such file, so its portable copy failed with "Failed to resolve
  Python.Runtime.Loader.Initialize". For 0.2.0: right-click the .zip, choose Properties, tick Unblock, press OK, and
  extract it again; or use the installer. Builds from 24 December 2026 on carry the file (`Othello.exe.config`), and
  if the window still cannot open, Othello says why and opens in the web browser instead.

**First start.** Othello opens in its own window. Create the first account; it becomes the admin. The Pipeline page then offers to download the AI models once (see the next section). Your data stays in the `OthelloData` folder in your home folder, so updating or removing the app never touches it. To update, install a newer version over the old one.

Each release also lists `SHA256SUMS.txt`, so you can check a download.

## Built-in AI and its models

The app carries llama.cpp's own engine (`llama-server`, release b12832). The models are not inside the app: the first time, press Download now on the Pipeline page (or in Settings, Built-in AI). Othello fetches them once from Hugging Face, checks each file against its fixed SHA-256 fingerprint, and keeps them in `OthelloData/models`. A download that stops carries on where it stopped. After that, everything works offline.

| Model | Used for | Download |
|---|---|---|
| Qwen3-VL 4B Instruct (Apache-2.0) | Translation, entity tagging, drafting, describing pictures | 2.95 GB |
| Qwen3-Embedding 0.6B (Apache-2.0) | Grouping articles into events, in over 100 languages | 0.64 GB |
| Whisper small, from faster-whisper (MIT) | Writing down speech in videos | 0.49 GB |
| Qwen3-VL 8B Instruct (optional) | Better translations and drafts; slower | 5.78 GB |

The recommended three come to about 4 GB (decimal gigabytes; the app shows binary units, about 3.8 GB). Settings, Built-in AI shows each model, its size and its status, and can delete one.

Each model runs in its own engine process on this computer, started when first needed. It listens only on 127.0.0.1 and answers only requests carrying a key that is made new each time Othello starts. On a Mac with an Apple chip the engine uses the graphics chip (Metal); on Windows it uses the graphics chip where its Vulkan drivers allow, otherwise the processor.

Memory: on a Linux test computer without a graphics chip, the two engine processes for the recommended models held about 7.7 GB once both had answered (6.3 GB for Qwen3-VL 4B, 1.4 GB for the embedding model). Part of that is the model files mapped into memory, which the system can release when it needs room. Macs and computers that use a graphics chip were not measured and will differ. 16 GB of memory is recommended; the 8B model needs more.

## Run from the source code instead

Othello needs Python 3.11 or newer. On a Mac, check in Terminal with `python3 --version`. If it is older or missing, install Python from [python.org/downloads](https://www.python.org/downloads/).

1. Download the code from GitHub, either with git or as a ZIP file (Code, Download ZIP).

   ```bash
   git clone https://github.com/DevGroup2313/othello.git
   ```

2. Start Othello.
   * **Mac:** double-click `start-othello.command` in Finder. If macOS blocks it the first time, right-click it, choose Open, then Open again.
   * **Windows:** double-click `start-othello.bat`.
   * **Linux:** run `./start-othello.sh` in a terminal.

   The first start creates a private Python environment in the `.venv` folder and installs the packages Othello needs. This needs the internet once and can take a few minutes. Later starts are quick.

3. Your browser opens at `http://127.0.0.1:8765`. Create the first account; it is an admin account. Keep the terminal window open while you use Othello, and close it to stop Othello.

Othello listens on this computer only. Other devices cannot reach it.

When run from the source code, Othello has no built-in engine unless you put llama.cpp's `llama-server` (and its library files) in `OthelloData/engine`, or on your PATH. Otherwise use Ollama, below.

## Local models with Ollama (optional)

The "Local AI with Ollama" profile uses [Ollama](https://ollama.com) instead of the built-in engine, for translation, entity tagging, embeddings (event grouping), pictures and drafting.

1. Install Ollama from [ollama.com](https://ollama.com) and start it.
2. Download the models the recommended profile uses:

   ```bash
   ollama pull qwen3:8b
   ```

   ```bash
   ollama pull qwen3:4b
   ```

   ```bash
   ollama pull bge-m3
   ```

   In November 2026 the Ollama library listed these at about 5.2 GB, 2.5 GB and 1.2 GB. Please check the [Ollama library](https://ollama.com/library) for current sizes.

   To have pictures and video frames described by a local model, also download the picture model the recommended profile uses (please check its current size in the Ollama library):

   ```bash
   ollama pull qwen3-vl:8b
   ```
3. In Othello, open Settings and press Check connections. Installed models appear there and in the profile editor.

On a 16 GB computer, models of about 7 to 8 billion parameters are a realistic ceiling. This is an estimate; test it on your machine. Othello runs one job at a time, so only one model works at once. A local draft can take a few minutes.

Othello can also use any server that speaks the OpenAI protocol on your computer, such as llama.cpp's server, LM Studio or vLLM. Set its address in Settings, then choose "OpenAI-compatible server" in your profile.

## Speaking your angle with Handy

[Handy](https://github.com/cjpais/Handy) is a free, open source speech to text app that works offline. According to its README, you press a shortcut, speak, and Handy pastes the words into whatever text field you are using. It runs on macOS, Windows and Linux.

1. Install Handy from its [releases page](https://github.com/cjpais/Handy/releases) or [handy.computer](https://handy.computer). On a Mac, Homebrew also works: `brew install --cask handy`.
2. Open Handy, allow microphone and accessibility access, and choose a keyboard shortcut.
3. In Othello, open a story, click in "Your angle and notes", press your Handy shortcut and speak.
4. Choose "Spoken with Handy" (or "Both") under the box, so the record shows how the angle was given.

The browser never uses the microphone itself; Handy does. Please check Handy's own documentation for its current settings.

Handy also works in the boxes where you describe a picture or type what is said in a video (see the next section).

## Reading files: documents, pictures and videos

Stage 2 has three readers. They turn the files you add into text, which Othello uses to match files to events and to check drafts.

| Reader | Files | How it reads |
|---|---|---|
| Text | PDF, Word (.docx), plain text (.txt, .md), saved web pages (.html, .htm) | Reads the text directly. No model is needed. A scanned PDF without a text layer cannot be read this way; add its pages as pictures instead. |
| Picture | JPEG, PNG, WebP, HEIC and HEIF (iPhone photos); GIF, BMP and TIFF can be turned on | The picture model describes the picture and copies any text it can see. It is told not to identify people and not to guess anything it cannot see. Pictures are made smaller (at most 1280 pixels on the longest side) before they are sent. The date a photo was taken is read from the file when it is there. |
| Video and audio | MP4, MOV, M4V and WebM; MKV, AVI, MP3, M4A, WAV, OGG and FLAC can be turned on | The speech model writes down what is said, with times. The picture model describes a few still frames (3 by default). |

**Adding files.** On the Sources page, either upload files or type the path of a folder on this computer. A folder is read where it is: Othello never changes, moves or deletes your files. To add the video of a social post, open the post on the Processing page and press "Add the video or picture"; its transcript then fills the post's transcript field (answer M5). Nothing is ever downloaded from social media platforms.

**What is kept.** Only what was read, plus a fingerprint of the file (a SHA-256 hash) so the same file is not added twice. An uploaded file waits in the `inbox` folder inside your data folder and is deleted once it has been read. It is kept while it waits for a person, so you can look at it.

**Settings.** Each profile has a Readers card. Turn each reader on or off, tick the file types to read, choose how many still frames to describe (0 to 8) and the longest video to read. "Fetch article pages" is off by default. When you set it to "When I ask", each article on the Processing page gets a "Read the full article" button, which fetches that one page and keeps only its text. Pages are never fetched in offline mode.

**Models.** The picture model and the speech model are chosen per profile, like the other models.
* Picture model: a local model through Ollama by default (`qwen3-vl:8b`), or Claude, Gemini or OpenAI.
* Speech model: faster-whisper by default, which runs Whisper models on this computer. The "small" model is downloaded once, the first time a video is read. Hugging Face listed it at approximately 480 MB in November 2026. After that it works offline. OpenAI's speech to text API is the other option.

**By hand.** In the "Entirely manual" preset, or when no model is set, pictures and videos wait on the Processing page under "Files and readers". Look at the picture or play the video, then type the description or transcript (or speak it with Handy). Text documents are always read automatically, because no model is involved. You can correct any reading there too.

**In drafts.** The drafting model sees a short excerpt (about 700 characters) of what was read from each cited file, chosen by how well it matches the story. The citation check compares numbers and quotations with everything that was read, not only the excerpt.

## Frontier model APIs

API models are optional. To use them:

1. An admin opens Settings, API keys, and pastes a key for Anthropic (Claude), Gemini or OpenAI. Keys are encrypted before they are stored. The encryption key is the file `secret.key` in your data folder; keep a copy of it with your backups. Othello never shows a saved key again, only its last four characters.
2. Choose the provider and model for each task in your profile. The "AI with frontier model APIs" preset uses Claude for translation, entities, drafting and describing pictures, and OpenAI for embeddings and speech to text (Anthropic offers neither).
3. Spending is tracked for every call. API calls stop when the monthly cap is reached; it starts at $10 and an admin can change it in Settings. Local models are never limited.

Claude prices are built in from Anthropic's price table as cached on 2026-11-03. Othello ships no Gemini or OpenAI prices, because they could not be verified when this was written; add them in Settings from each provider's pricing page. Model names change over time, so please check them against each provider's current documentation.

When drafting with Claude, Othello asks the API to retry on a substitute model if the chosen model declines for policy reasons (Anthropic's server-side fallback). The record shows which model actually answered.

## Working by hand or with AI

A profile decides how each stage runs. Othello ships four read-only presets; copy one to make your own.

| Preset | What it does |
|---|---|
| Local AI with review checkpoints | Recommended start. The built-in AI does the routine work, including reading files. A person tags entities. The run pauses after reading files, entities, grouping and social ranking when something needs review. |
| Local AI with Ollama | The same, with models you run in Ollama. |
| Entirely manual | A person does every step: describing pictures, transcribing videos, translating, tagging, grouping, attaching posts and writing. No model is used. |
| Entirely AI (local models) | Every stage runs automatically with the built-in AI, without pauses, and drafts the five largest events. Drafts still need a person to check them. |
| AI with frontier model APIs | Like the recommended preset, with Claude and OpenAI models. Needs the internet and API keys. |

Each stage has its own mode, so any mix is possible. A checkpoint pauses a run after its stage when something needs a person; the Pipeline page then shows what to review and a Continue button. Work queues for each stage are on the Processing, Events and Stories pages.

Verification labels are suggested and a person chooses the final one:

* **≥2 independent sources:** at least two independent outlets report the event. Outlets in the same owner group count as one, and copies of the same story (such as wire copy) count once. Set owner groups on the Sources page.
* **single source:** only one independent source.
* **social claim unconfirmed:** a social media post not confirmed by a news report.
* **conflicting accounts:** set by a person when sources disagree.

The citation check runs on every version. Errors (a citation number that is not approved) must be fixed before a draft can be marked as checked. Warnings (a sentence without a citation, a number or quotation not found in the sources, an unconfirmed claim stated as fact, or a private person's handle in the text) need a person's judgement.

## The record

Every decision at every stage is written to an append-only record: who made it, when, and the details. Model calls are recorded with the model name, version, full prompt, reply, tokens and estimated cost. Database triggers refuse any change or deletion, and each entry carries the hash of the one before, so tampering is detectable. Open the Record page and press "Verify the record", or run `othello verify-audit`.

## Offline mode, backups and your data

* **Data folder:** `~/OthelloData` by default (your home folder). It holds the database (`othello.sqlite3`), `secret.key` and the `backups` folder. To use another folder, set `OTHELLO_DATA_DIR` before starting.
* **Offline mode:** an admin can turn it on in Settings. Othello then refuses every connection that would leave this computer or your local network. Imports and local models keep working.
* **Backups:** a backup runs automatically every 24 hours while Othello is open, and the newest 14 are kept. "Back up now" in Settings makes one at any time. To restore, stop Othello and run:

  ```bash
  .venv/bin/python -m othello restore ~/OthelloData/backups/FILE.sqlite3
  ```

  The current database is kept beside it first, so a restore can be undone.
* **Other commands:** `othello create-user NAME`, `othello reset-password NAME`, `othello backup` and `othello verify-audit` (run them with `.venv/bin/python -m othello` inside the Othello folder).

## Your answers and where they are built

| Item | Your answer | How Othello does it |
|---|---|---|
| A1 Human check | The ending is only a draft | Stories end at "Draft, checked by a person". Every export says it is a draft. |
| A2 Models | Local and/or frontier | Ollama, OpenAI-compatible local servers, Claude, Gemini and OpenAI, chosen per task. |
| A3 Default | Local, API optional | Presets use local models; API models are an option per task. |
| A4 Speech to text | Handy | Handy types into the angle box; the input method is recorded. |
| A5 Entities | A person, with an optional small model or API | Tagging by hand by default; "automatic" uses the chosen model, and names not in the headline are dropped. |
| A6 Record | Implement it | Append-only, hash-chained record of every stage. |
| C1 Languages | Any, with a translator | Translation into the working language (by model, by hand, or off); originals kept. |
| C2 Users | Many users, own prebuilt settings | Accounts with admin and editor roles; presets copied into each user's own profiles. |
| C3 Database | SQLite | One SQLite file with migrations. |
| C4 Offline | Required as an option | Offline mode switch and a network guard. |
| C5 Takedown page | Ignore; no website | Publishing is out of scope; exports only. |
| C6 Hosting | Superseded by "local app, internet optional" | Runs on your computer at 127.0.0.1. |
| C7 Sources | Optional; you choose the location | Sources are optional; GDELT searches take a country, language, keywords or domain. |
| D9 Language | HTML interface with Python | HTML and JavaScript interface, Python server. C++ comes in through llama.cpp (inside Ollama) and Handy. |
| M1 Access | This computer only | Listens on 127.0.0.1, sign-in required, host and security token checks. |
| M2 API keys | Typed in Settings, encrypted | Fernet encryption with a separate key file. |
| M3 Independence | Owner groups and copies count once | Used for label suggestions. |
| M4 GDELT time | Seen date, flagged | Stored as the publication time and marked approximate. |
| M5 Video | Caption plus transcript | Optional transcript field used for matching; nothing is downloaded. A video file you add for a post is transcribed into that field. |
| M6 Privacy | Flag only | Posts are marked public figure or private person; warnings in events and the citation check. |
| M7 Test set | Tuning tool | Tuning page: label a sample, test thresholds, apply the best. |
| M8 Costs | Track and cap | Cost per call, $10 monthly cap by default. |
| M9 Backups | Scheduled and manual | Daily backups (keep 14) and "Back up now". |
| M10 Versions | Keep every version | Numbered versions with compare and restore. |
| D10 Readers | Text, picture and video readers in Stage 2, with settings for the document types | Three readers, each with on/off and file type settings in every profile. |
| D11 Media source | Files you add | Upload or a folder on this computer; nothing is downloaded from platforms. |
| D12 Keeping files | Only what was read | Text and a fingerprint are kept; uploads are deleted after reading; folder files are never changed. |
| D13 Text reader | Documents you add, plus headlines, metadata and links; article pages only when asked, off by default | "Fetch article pages" is off in every preset; "When I ask" adds a button per article. |
| D14 Use in drafts | Short excerpts | About 700 characters per cited file go to the drafting model; the check uses all of the text. |
| Apps: computers | Mac with an Apple chip, Intel Mac, Windows PC | Three builds, each made and self-tested on GitHub's matching machine. |
| Apps: local AI | Engine inside, models on first start | llama.cpp's llama-server inside the app; models downloaded once, checked, then offline. |
| Apps: repository | One repository for both | One set of code and tests; one workflow builds all three. |
| Apps: signing | Unsigned test builds | Each system warns once before the first opening (see above). |

## What has been tested

* 126 automated tests cover the built-in engine (resumable, fingerprint-checked downloads; engine processes with their per-run key; leftover processes stopped after a crash), the desktop app (saving files, one copy per data folder, the self-test), collection, normalisation, the three readers (PDF, Word, web page and plain text files, pictures with their dates, generated videos with sound, folders, duplicates, uploads being deleted, reading by hand, article pages on request and offline), copies, translation, entities, event grouping, social ranking, independence labels, the tuning tool, stories, excerpts in drafts, the citation check, versions, export, accounts, encrypted keys, backups, the pipeline with checkpoints, and the web API with its security checks.
* The full interface was driven in a real browser (Chromium): sign-up, imports, a PDF and a picture added, a pipeline run that paused at four checkpoints and continued, the PDF read automatically, the picture described by hand, event review, a story written by hand, checked and exported, and the record verified as intact. The script is in `tests/e2e/ui_smoke.js`.
* Real speech to text: a 9-second spoken clip (made with espeak-ng) inside an MP4 was read by the reading stage with faster-whisper's "small" model on a 4-core computer without a graphics card, in about 4 seconds, with timestamps. It worked again in offline mode once the model was downloaded, and offline mode with a model that was not downloaded stopped with a clear message. The transcript heard "quay" as "key", a reminder that a person should check transcripts. This test found a fault that was then fixed: faster-whisper 1.2.1 cannot decode sound with PyAV 19, so Othello now decodes the sound itself.
* The built-in engine with the real models, on a 4-core Linux computer without a graphics chip: Othello's own downloader fetched and checked all three recommended models (4.08 GB in about 3 minutes). llama.cpp's own llama-server (b12832) then translated "Tormenta inunda el puerto de Portsmouth" as "Storm floods the Portsmouth port" (about 5 seconds, including loading), read the words "QUAY STREET" in a test picture, and gave two English flood headlines an embedding similarity of 0.87, a Spanish one 0.79 and an unrelated budget headline 0.36. Whisper small then transcribed a clip offline from the checked download.
* The packaged app (PyInstaller) was built and self-tested on Linux: its interface, readers, voice detector and bundled engine all worked, and the engine answered with a tiny test model (SmolVLM 256M). The same self-test runs on GitHub's Mac and Windows machines for every build; on Windows it also installs the app, tests the installed copy and removes it. For version 0.2.0 all three builds passed every check (reports `selftest-….json` on the release page): on the Apple-chip Mac, the Intel Mac, Windows and the installed Windows copy, the bundled engine answered "Paris." to a test question, described a test picture and made embeddings. The first answer on the Apple-chip Mac took about 28 seconds including loading, on a virtual build machine; real Macs were not measured.
* Live RSS feeds (BBC World and The Guardian) were fetched and parsed correctly, including the "unchanged since last fetch" check.
* A real local model was run through the app: Qwen3 0.6B and bge-small (embeddings) behind llama-cpp-python's OpenAI-compatible server, on a 4-core computer without a graphics card. Translation, automatic entity tagging, grouping with real embeddings (two earthquake reports grouped; a football report about the same city kept apart) and an AI draft (about 30 seconds) all worked. This run found two faults that were then fixed: a broken batch reply from the small model, and embeddings returned per word instead of per headline. Such a small model is only a test; its translations and drafts were weak, which is why the presets use larger models.
* Each other connector (Ollama, Claude, Gemini, OpenAI) was tested against the request and reply formats in that provider's documentation, using simulated replies.

Not tested here: a live GDELT search (the build environment's network proxy reset the connection; the request follows GDELT's documented format), real Claude, Gemini or OpenAI calls (no keys were used, so picture descriptions by these APIs and OpenAI speech to text were tested with simulated replies only), Ollama itself (including its picture models), real HEIC photos from a phone, and Handy (a desktop app). The apps' own windows have not been opened on a real Mac or Windows computer (the build machines run the self-test without a window), and the unsigned-app warnings were not seen first hand. Please try these on your own computer first.

## Limits and next steps

* Thresholds for grouping are starting points. Use the Tuning page on your own data before relying on automatic grouping.
* Only the headline (or, for posts, the caption excerpt) is translated. Transcripts in other languages help matching only through entity names.
* The citation check compares numbers, quotations and names with the cited headlines, notes and anything the readers extracted. It does not read article pages unless you asked for them, so a person must still check facts against the sources.
* Picture and speech models make mistakes, such as words that sound alike or text misread in a photo. Check what was read on the Processing page before you rely on it.
* Numbers written as words ("three hundred") are not matched with figures ("300") by the citation check.
* Old Word files (.doc), scanned PDFs (without a picture reader pass) and pages behind a paywall are not read.
* Schedules and automatic backups run only while Othello is open.
* The apps are unsigned test builds. Signing with an Apple Developer account and a Windows certificate would remove the first-start warnings.
* The Intel Mac app is built on GitHub's `macos-15-intel` machine. GitHub has said it is the last Intel image, supported until about August 2027 (as reported in its changelog; please check GitHub's current documentation).
* Ideas for later: topic sections (the event topic field is reserved for them), a corrections log for a future website, and signed apps.

## For developers

```bash
python3 -m venv .venv
```

```bash
.venv/bin/pip install -r requirements.txt pytest
```

```bash
.venv/bin/python -m pytest -q
```

To build the app for the computer you are on (macOS, Windows or Linux), with `pyinstaller==6.22.3` and `pywebview==6.2.1` installed:

```bash
python packaging/build_app.py --platform macos-arm64
```

The platform is one of `macos-arm64`, `macos-x64`, `windows-x64` or `linux-x64`; Windows also needs Inno Setup 6. The result lands in `out/`. GitHub does the same in `.github/workflows/build-apps.yml` for every push. A push to the main branch also publishes a release, once for each version number in `othello/__init__.py`; raise the number to publish a new build.

Layout: `othello/desktop.py` (the app window and self-test), `othello/engine.py` (built-in engine and model downloads), `packaging` (build recipe, engine pins, installer), `othello/collectors` (RSS, GDELT, imports), `othello/readers` and `othello/reading.py` (text, picture and video readers), `othello/processing` (copies, translation, entities), `othello/clustering.py`, `othello/social_rank.py`, `othello/stories.py`, `othello/pipeline.py`, `othello/jobs.py`, `othello/models` (connectors, keys, prices), `othello/web` (API and the HTML interface), `othello/migrations` (database schema), `tests`.
