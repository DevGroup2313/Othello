# Othello

Othello is a workbench for turning news and social media data into story drafts. It collects headlines, finds copies, translates, groups articles that report the same event, ranks social posts against each event, and helps you write a story from sources you have approved. Every step can be done by hand or automatically, and the result is always a draft that a person must check.

Othello runs on your own computer. It works without internet, and it uses the internet only when you choose to fetch news sources or to call a frontier model API (Claude, Gemini or OpenAI). Local models are the default.

## Contents

1. [What Othello does](#what-othello-does)
2. [Install and start](#install-and-start)
3. [Local models with Ollama](#local-models-with-ollama)
4. [Speaking your angle with Handy](#speaking-your-angle-with-handy)
5. [Frontier model APIs](#frontier-model-apis)
6. [Working by hand or with AI](#working-by-hand-or-with-ai)
7. [The record](#the-record)
8. [Offline mode, backups and your data](#offline-mode-backups-and-your-data)
9. [Your answers and where they are built](#your-answers-and-where-they-are-built)
10. [What has been tested](#what-has-been-tested)
11. [Limits and next steps](#limits-and-next-steps)
12. [For developers](#for-developers)

## What Othello does

| Stage | What happens | Where in the app |
|---|---|---|
| 1. Collection | RSS feeds, GDELT searches, and imports of articles and social posts (CSV or a form). Run now, or on a schedule. | Sources |
| 2. Processing | Headline, link and metadata only (no article text). Times in UTC. Exact copies removed by link; near copies found by headline. Translation into your working language. Entity tagging (people, places, organisations). | Processing |
| 3. Event grouping | Articles that share entities or words within a time window become candidates; a similarity check confirms them. People accept, reject, merge and split. | Events |
| 4. Social ranking | Posts are scored against each event on shared entities, shared words (caption and transcript) and time. The best 30 per event are kept for review. | Events, inside each event |
| 5. Review and writing | Choose citations and labels, give your angle (typed or spoken with Handy), write the draft yourself or have a model draft it from your approved citations only, run the citation check, keep every version, mark the draft as checked, export. | Stories |
| 6. Publishing | Not part of Othello. Exports are drafts for your own publishing tools. | Stories, Export |

The Pipeline page shows every stage, its mode, what is waiting for a person, and the progress of a run.

## Install and start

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

## Local models with Ollama

Local models are the default for translation, entity tagging, embeddings (event grouping) and drafting. Othello talks to [Ollama](https://ollama.com), which runs models on your computer.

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

## Frontier model APIs

API models are optional. To use them:

1. An admin opens Settings, API keys, and pastes a key for Anthropic (Claude), Gemini or OpenAI. Keys are encrypted before they are stored. The encryption key is the file `secret.key` in your data folder; keep a copy of it with your backups. Othello never shows a saved key again, only its last four characters.
2. Choose the provider and model for each task in your profile. The "AI with frontier model APIs" preset uses Claude for translation, entities and drafting, and OpenAI for embeddings (Anthropic offers no embeddings API).
3. Spending is tracked for every call. API calls stop when the monthly cap is reached; it starts at $10 and an admin can change it in Settings. Local models are never limited.

Claude prices are built in from Anthropic's price table as cached on 2026-11-03. Othello ships no Gemini or OpenAI prices, because they could not be verified when this was written; add them in Settings from each provider's pricing page. Model names change over time, so please check them against each provider's current documentation.

When drafting with Claude, Othello asks the API to retry on a substitute model if the chosen model declines for policy reasons (Anthropic's server-side fallback). The record shows which model actually answered.

## Working by hand or with AI

A profile decides how each stage runs. Othello ships four read-only presets; copy one to make your own.

| Preset | What it does |
|---|---|
| Local AI with review checkpoints | Recommended start. Local models do the routine work. A person tags entities. The run pauses after entities, grouping and social ranking for review. |
| Entirely manual | A person does every step: translating, tagging, grouping, attaching posts and writing. No model is used. |
| Entirely AI (local models) | Every stage runs automatically without pauses and drafts the five largest events. Drafts still need a person to check them. |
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
| M5 Video | Caption plus transcript | Optional transcript field used for matching; nothing is downloaded. |
| M6 Privacy | Flag only | Posts are marked public figure or private person; warnings in events and the citation check. |
| M7 Test set | Tuning tool | Tuning page: label a sample, test thresholds, apply the best. |
| M8 Costs | Track and cap | Cost per call, $10 monthly cap by default. |
| M9 Backups | Scheduled and manual | Daily backups (keep 14) and "Back up now". |
| M10 Versions | Keep every version | Numbered versions with compare and restore. |

## What has been tested

* 92 automated tests cover collection, normalisation, copies, translation, entities, event grouping, social ranking, independence labels, the tuning tool, stories, the citation check, versions, export, accounts, encrypted keys, backups, the pipeline with checkpoints, and the web API with its security checks.
* The full interface was driven in a real browser (Chromium): sign-up, imports, a pipeline run that paused at three checkpoints and continued, event review, a story written by hand, checked and exported, and the record verified as intact. The script is in `tests/e2e/ui_smoke.js`.
* Live RSS feeds (BBC World and The Guardian) were fetched and parsed correctly, including the "unchanged since last fetch" check.
* A real local model was run through the app: Qwen3 0.6B and bge-small (embeddings) behind llama-cpp-python's OpenAI-compatible server, on a 4-core computer without a graphics card. Translation, automatic entity tagging, grouping with real embeddings (two earthquake reports grouped; a football report about the same city kept apart) and an AI draft (about 30 seconds) all worked. This run found two faults that were then fixed: a broken batch reply from the small model, and embeddings returned per word instead of per headline. Such a small model is only a test; its translations and drafts were weak, which is why the presets use larger models.
* Each other connector (Ollama, Claude, Gemini, OpenAI) was tested against the request and reply formats in that provider's documentation, using simulated replies.

Not tested here: a live GDELT search (the build environment's network proxy reset the connection; the request follows GDELT's documented format), real Claude, Gemini or OpenAI calls (no keys were used), Ollama itself, and Handy (a desktop app). Please try these on your own computer first.

## Limits and next steps

* Thresholds for grouping are starting points. Use the Tuning page on your own data before relying on automatic grouping.
* Only the headline (or, for posts, the caption excerpt) is translated. Transcripts in other languages help matching only through entity names.
* The citation check compares numbers, quotations and names with the cited headlines and notes. It cannot read the articles, so a person must still check facts against the sources.
* Schedules and automatic backups run only while Othello is open.
* Ideas for later: topic sections (the event topic field is reserved for them), a corrections log for a future website, and a packaged desktop app.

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

Layout: `othello/collectors` (RSS, GDELT, imports), `othello/processing` (copies, translation, entities), `othello/clustering.py`, `othello/social_rank.py`, `othello/stories.py`, `othello/pipeline.py`, `othello/jobs.py`, `othello/models` (connectors, keys, prices), `othello/web` (API and the HTML interface), `othello/migrations` (database schema), `tests`.
