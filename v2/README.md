# Othello v2: Stages 1 to 3

Othello v2 is a rebuild with an HTML base. Each pipeline stage runs in its own sandbox. It now contains Stage 1
(news outlets), Stage 2 (social media) and Stage 3 (review and writing). Stage 3 takes the place of v1's "Review
and writing" stage; publishing still happens outside Othello, as in v1. Everyone signs in when Othello opens. Settings chooses models for the whole pipeline or for one stage, holds each stage's own settings, and takes model
files you add.

To try it, download the test build for your computer from the repository's Releases page (a pre-release named
"Othello v2 … (test build)"); see "The installable app" below. To start it from the repository folder instead
(after `git submodule update --init`, which fetches Clavis):

```bash
python -m v2.host
```

Add `--browser` to open it in your web browser instead of its own window. Data is kept in `~/OthelloData/v2`,
or in the folder named by `--data-dir`.

## How the stages are kept apart

* The host (`v2/host.py`) opens one window with a side menu. Each stage's page sits in a sandboxed frame.
* Each stage is a **separate program** (its "helper"). It runs on its own local port, so its page is a separate
  web origin: the shell cannot read a stage's page, and one stage cannot read another's.
* Each helper writes only inside **its own folder** (`stage1/`, `stage2/`, `stage3/`), each with `inbox`, `outbox`
  and `data`.
* Each helper may contact only the **addresses on its own list**. Stage 1 may reach Clavis, the host's model gateway
  and the news feeds a person added. Stage 2 may reach Clavis and the gateway only, so it never contacts a social
  media site itself. Stage 3 may reach the gateway only. Every request and every socket connection is checked
  against the list.
* Each helper has its **own key**. Its page receives the key, and its API refuses calls without it or from another site.
* Stages pass results only through **hand-over files**. Stage 1 writes `outbox/handover.json`. The host copies it,
  read-only, to `stage2/inbox/stage1.json` and `stage3/inbox/stage1.json`. Stage 2's hand-over is copied the same
  way to `stage3/inbox/stage2.json`.
* Stages **never see API keys**. They ask the host for a task (for example "extract"), and the host uses the model
  chosen for that task in Settings. The host records which stage asked for each model call. A stage also asks the
  host for its own settings (see "Settings" below), and it is given only its own.
* Each stage keeps its own **record**. It is a chained log, so a changed or deleted line is noticed.

## Signing in

Othello asks everyone to sign in when it opens, so each stage's record shows who did what. The first account made on
a computer is an **admin** account. An admin can change Settings, download models, change the Clavis setting, and add
or remove accounts (Settings, "Accounts"). Other accounts are **editors**: they do all the work in the stages but
cannot change Settings. Anyone can change their own password there.

* Passwords are kept only as scrypt hashes in `host/accounts.json`, readable by your user account only. Five wrong
  passwords in a row lock that account for five minutes.
* Who is signed in is kept in memory only, so Othello asks again each time it opens. "Sign out" is at the bottom of
  the side menu.
* The host tells each stage who is signed in, using a key only the host and that stage hold. Until someone signs in,
  each stage refuses a person's actions. Each stage's record names the person, for example "Sam Writer (sam)".
* This protects against someone at the same computer using Othello under another person's name. It is not
  encryption: the stages' files on disk are not protected by the password.

**Limits.** These rules are enforced inside the programs. They are not an operating-system sandbox such as macOS
App Sandbox or a Windows AppContainer. A determined program on the same computer could ignore them. Moving each
helper into an operating-system sandbox would be a later step.

## Settings

Settings has a tab for the whole pipeline, one for each stage, one for the models on this computer, and one for
accounts. Everyone can see Settings; only an admin can change them, and the host refuses anyone else. Every save is
in the host's record, with who made it.

* **Whole pipeline.** One model for text tasks and one for picture tasks (Stage 2's, which can be given screenshots).
  Every task follows these unless its stage gives it its own model. "Apply to every stage" saves them; ticking "Also
  replace the stages' own choices" puts every task back on the pipeline's models. A table shows which stages have
  their own choices. Connections (Ollama, an OpenAI-compatible server) and keys (kept encrypted) are saved here too.
* **Each stage's tab.** Each of the stage's tasks says "Same as the pipeline" or "Its own model". The stage's own
  settings are below it. Each starts at the value chosen in testing, and has a range:

  | Stage | Setting | Tested value | Allowed |
  |---|---|---|---|
  | 1 | Extra sources read per event (each one costs a model call) | 4 | 0 to 12 |
  | 1 | Reports asked of Clavis's news search, for each search | 50 | 10 to 100 |
  | 1 | Match reports within | 72 hours | 12 to 168 hours |
  | 1 | How alike two headlines must be | 30% | 10% to 90% |
  | 2 | Platforms shown in step 2 | all six | at least one |
  | 3 | Writers may pick another model in step 3 | on | on or off |
  | 3 | Mark sentences longer than | 35 words | 15 to 80 |
  | 3 | Warn about quotes longer than | 25 words | 10 to 60 |
  | 3 | First export format | Markdown | Markdown, plain text, web page |

  Stage 1's limits are under "More: research limits", with "Put back the tested values". The news search choice
  (GDELT's files) moved to Stage 1's tab. A stage asks for its settings each time it starts a piece of work, so a
  change applies from the next one without a restart. If it cannot ask, it uses the tested values, and its record
  says which values it used.
* **Models on this computer.** The built-in models, with Download, as before. **Your own model files** adds a model
  file you already have, in GGUF format (the format the built-in engine, llama.cpp, reads):
  * Give it a name, and choose the file. In Othello's own window, "Choose a file…" opens the computer's file window
    (pywebview's file dialog); the full path can also be typed or pasted. A model that sees pictures also needs its
    projector file (often named `mmproj….gguf`). The context length is 8,192 tokens unless you change it.
  * Othello reads the start of each file. It refuses a file that is not GGUF, a projector given as the model file, a
    model given as the projector, and a context length longer than the file says the model was made for. It shows
    the name and licence the file gives for itself, where it gives them.
  * The file stays where it is: Othello keeps its path, size and fingerprint (SHA-256), and the record says who added
    it. If the file moves or changes size, Othello says so and stops offering it. "Try it" loads it in the engine and
    asks one short question. "Remove from Othello" leaves the file where it is, and is refused while Settings uses it.
  * Once added, it appears in every model list as `builtin/<name>`, and in Stage 3's list of models to pick.
  * **Only add files from sources you trust, and whose licence lets you use them.** The engine runs whatever model it
    is given; Othello checks the file's form, not whether it is safe.
* **Accounts.** As before (see "Signing in").

**Not tested on a real desktop yet.** The "Choose a file…" window was checked against pywebview 6.2.1's own code,
the version the app builds use, but not opened on a Mac or Windows computer. On Windows, pywebview opens it from the
calling thread, and I am not certain that works there. Typing or pasting the path always works.

## Draft with AI

Every box in which a person writes words of their own has a "Draft with AI" button: an outlet's notes, an article's claim, a
folder's name and a headline's corrected English in Stage 1, search words, a post's note and a new event's title in Stage 2, and the thoughts, fact sheet and story in Stage 3. The
draft appears in the box as the model writes it. Nothing is saved until the person saves it, and it can be changed first. The
button uses the text model chosen in Settings. The record keeps every draft with the model's name, its version, the whole prompt
and the text (`v2/common/drafting.py`). A model that does not answer says why, beside the button.

Facts have no such button, because a model would invent them: a post's own words, names, dates, addresses, figures and a
headline typed by hand. An article's text is never given to the model for a draft.

## Saved posts, the small window

The sidebar in the Clavis tab and in Social Sources has **Saved posts** and **Save this page**. The first opens a small window
over the page, which stays as it is. It is carried by its top, sized by its edges, folded and closed as Clavis's sticky notes are,
because both use the same code (`src/floating.js` in Clavis Othello) and the same look. "Save this page" keeps the open page's
title, source, platform, date and address with one press; results in Clavis have a "Save post" key that does the same. A link in
the list opens in the Clavis tab. The posts saved in Stage 2 are listed too, and only Stage 2 changes them.

The source and date are asked for after saving, and are said to be unknown when nobody gives them. The date is the one the page
gives for itself, which may be the day it was first made. The article's text is not kept. The window is a view of its own
(`v2/saved.py`), so nothing is put into a news site's or a platform's page. Saving and removing are recorded.

## Stage 1: news outlets

The page shows the four steps in a bar above its tabs: Collect headlines, Find events, Research, and Send to Stage 2.
Each step says when it last ran and what it found, and the next step is highlighted. A short line explains the page;
"How this works" opens the full explanation. Events are listed newest first, by each story's latest report, and each
event shows how many different outlets published it, with their names. When Clavis's news search found reports from
other outlets that are not read into the event, the card says how many. The name you give a feed is the name shown for
its outlet everywhere in both stages: on the cards, in the comparison, in the outlet profiles and in Stage 2. An outlet
with no feed of yours, such as one found by search, is shown by its web address, which also appears when you point at a
name. When a model misspells an outlet's address in a comparison (one wrote "cpphpost.dk" for "cphpost.dk"), Othello
matches it to the address it was given, so the outlet's flag is still recorded for you to review.

1. **Collect headlines.** Collect headlines from news sites and from GDELT searches. Give a site's address or its feed's;
   Othello finds the feed and shows which one it reads (see "How a site's feed is found" below).
   While it runs, a panel shows the source being read ("BBC News RSS, 4 of 10"), a bar for the whole run, and the headlines
   collected, duplicates skipped and errors so far. At the end it gives a summary and names any source that failed. The rest
   of Othello can be used meanwhile.
   **Folders.** Under Headlines, each headline goes by itself into the folder of its day, inside its month: the day it was
   published or, when its source gives no usable date, the day it was collected (the list then says "collected"). Days are those of
   your computer's clock. You can make folders of your own, rename, merge and delete them, and move headlines between them. A
   headline you moved stays where you put it. A day or month can be merged into a folder of yours, but not renamed or deleted.
   Deleting a folder deletes no headline: they go back to their days. "By event" shows each event's headlines together; they
   also stay in their own folders. The search looks through every folder, in the original and in English, with filters for source,
   country, language, date and event. A page holds 100 headlines. Every change to a folder is in the record (`v2/stage1/folders.py`).
2. **Find events.** Headlines from two or more outlets are grouped when their wording is
   similar and they appeared within 72 hours of each other (both can be changed in Settings). The grouping can be wrong, so each article has a
   "Remove from this event" button.
3. **Research through Clavis.** Each article is read through Clavis's research service. Clavis honours robots.txt,
   waits between requests to one site and keeps nothing. Clavis then looks for other outlets' reports of
   the same event (50 for each of its searches, unless Settings says otherwise), inside the event's dates (from a day before its first report to two days after its last): GDELT's
   15-minute files kept on your computer (see below), GDELT's news search, Wikipedia's daily Current events pages (each item there names the outlets that reported it), and the
   news sitemaps of the outlets you follow that are not in the event yet. Every report found is listed under
   "Other reports found", with its outlet, language and date. The first four from new outlets (another number if Settings says so) are read
   automatically (each read uses the model once); "Read and add" reads any other. Anything a
   search could not do (for example "gdelt: HTTP 429") is shown after the run as a search note, so an empty result
   always says why. A model lists each article's claims. Only claims, quotes of at most about 25 words and links are kept:
   **article text is never stored or handed on**. Each claim is checked, and a figure or quote that is not in the
   article is marked "check".
4. **Compare outlets.** A model sorts the claims into three groups: reported the same way by several outlets;
   conflicting accounts, with every outlet's version side by side; and reported by one outlet only. Two fixed rules
   then run, whatever the model: an outlet is flagged only on a point where it gave its own version, and only when
   fewer than half of the outlets gave that version (so one account against one other is never an "outlier"); and a
   claim marked "check" is left out, so it cannot get an outlet flagged.
5. **Outlet profiles.** Each outlet's profile builds up as events are researched. It shows articles, events,
   "first to report", agreement, and the points where the outlet's account differed from most others. Each point is
   listed with the other versions, and a person can keep the flag or mark it "not a real difference". Following your
   choice, nothing is hidden: an outlier is flagged, not removed. A flag raised by a model is shown at once as "to
   review", but it counts in the outlet's figures only after a person keeps it, because models can be wrong (see the
   live test in `v2/eval/RESULTS.md`). A difference is not proof of error.
6. **Send to Stage 2.** The hand-over notes each event's outlet count.

### Headlines in other languages

Every source shows four things together: its headline in English, the original, the original's language, and the outlet's country.
Only headlines are translated. Nothing else is, for now.

* **Language.** The feed's or GDELT's own word is used when the headline's letters agree with it. Otherwise py3langid (BSD
  licence) detects it on this computer. Written Chinese is called "Chinese (simplified)" or "Chinese (traditional)", because a headline cannot show
  whether its writer speaks Mandarin. A headline too short to tell is called "unknown language".
* **Translation.** MADLAD-400 3B (Google, Apache 2.0) works on this computer's processor. An admin downloads it once in
  Settings, "Models on this computer" (3.0 GB). It runs as its own program, only while there are new headlines, and never
  together with the writing model. Until it is downloaded, headlines keep their language and wait.
* **Country.** It comes from the outlet, never from the language: `v2/stage1/countries.json` holds what Wikidata (CC0)
  records for each outlet's site (about 40,700 sites; five more are written by hand). In one quarter hour of English world news on
  25 December 2026, 68 of 170 sites were in it. `packaging/make_countries.py` renews it. An outlet that is not listed is "country unknown" until a person
  types it under Outlet profiles.
* **Mistakes.** Translations are marked "machine translation". A figure that differs from the original is pointed out, and a person can correct any
  translation; theirs is then kept.

In a check on 240 real headlines in 20 languages, 227 were given exactly the right language. The other 13 were closely related languages: Serbian, Croatian and
Bosnian, Indonesian and Malay, and one Hausa headline. The three South Slavic languages are now shown together when written in Latin letters.

Every step works without a model. When no model is chosen, pages are still read and claims can be added and compared
by hand.

## Stage 2: social media

Stage 2 has two ways in. **From an event** begins with an event from Stage 1. **Social Sources** needs no event: X, TikTok
and YouTube each open on their own page inside Othello's window, where a person signs in with their own account, searches
and reads. This part is called Othello Social.

* **Saving.** Select the words to keep and press **Save to Othello**. Othello keeps the address, the author, the selected
  words and a note. Words that are not in the post itself are asked about, so that a comment is never credited to the
  post's author. The same post is kept once, even from another form of its link.
* **One request for each saved post.** With "embed" on (Settings, 2 · Social media), Clavis Othello asks the platform's public
  embed address for the author, title and date. It needs no key. X, TikTok and YouTube have such an address. No search
  results are read by a program, nothing is collected in the background, and no video is downloaded.
* **Saved posts.** A post can belong to no event, to one or to several. A new event can begin from posts. Stage 1 gives it its
  number and marks it "began from social media", and Stage 3 says that a post is not news evidence while no report is found.
* **One view for each platform.** Each has its own folder for its sign-in (`host/social/<platform>`). A view that is not on
  screen is silent, and is closed after ten minutes. "Sign out and forget" removes that platform's folder. Links to other
  websites open in the Clavis tab.
* **Faults stay apart.** A crashed page, a faulty or switched-off connector, or Clavis Othello being away does not stop
  the other platforms or Othello. A post can still be saved while Clavis Othello is away.

The connectors (`platforms/othello/social` in Clavis Othello) turn each platform's links into one form. Instagram, Facebook
and Reddit have none, and open in a research window from an event, as described below.

**Limits.** Othello does not present itself as another browser, so a platform may refuse to sign a person in; "Sign in with
Google" is the likeliest to be refused. On macOS before 14 a sign-in lasts only while Othello is open.

### From an event

The page lists the events from Stage 1, newest first, with each event's outlet count, saved posts and brief. Opening an
event shows its workspace, with four steps above: Choose an event, Search and save posts, Read the saved posts, and
Write the brief. The workspace shows what Stage 1 found in the news, so posts can be compared with it, and says when
an event was not researched in Stage 1. The brief shows its main finding first; every other section opens on a click.

Posts are **never collected by a program**. Step 2 has one button per platform: **X, TikTok, YouTube, Instagram,
Facebook and Reddit** (Settings can hide any of them; a hidden one is refused, and its posts can still be added by link). X, TikTok and YouTube open the event's
search under Social Sources, with the event already chosen. Each of the others opens its own search in a research window.
Opening the same one again reuses its window; the others stay open. You can sign in there with your own
account. You read and choose. When you select the words you want to keep (a caption, a comment, a transcript line) and press **Save to
Othello**, only these are sent to Stage 2: the address, the page title, the words you selected and your note. The
Save panel is closed to the page's own scripts, and it uses a key that only Othello and Clavis know. You can also add
a post by hand: a link, pasted words or a screenshot.

Othello reads the author's handle from the address where the address shows it: X, TikTok, Instagram, YouTube
"@" channel pages, Facebook pages and Reddit user pages. Where it does not (a YouTube video, a Reddit thread), Stage 2
asks you to type the author as the post shows it. Step 5, "Send to Stage 3", sends the saved posts on.

Every post keeps its author's handle and link and is shown as theirs. Posts are gathered for information only, to see
how different people react and to link reactions to what the news reported. They are never republished as Othello's
work.

A reader model then reads each saved post. It notes the post's stance towards the news accounts, whose point of view
it is, its mood, whether the author says they saw the event, and which Stage 1 claims it supports, contradicts or adds
to. A **social listening brief** is then written for the event. It follows the layout of the open
`social-listening-brief` skill (ScrapeCreators, MIT licence): summary, themes with evidence, notable posts and
caveats. It also adds different perspectives side by side, where people back or dispute the news reports, and new
leads to check. Post numbers the model invents are dropped. The brief always carries these caveats: the sample is only
what a person saved; communities are not averaged together; engagement is not truth; posts belong to their authors.

The skill itself fetches posts through a paid scraping API. Othello does not use that API. Following your choice,
posts come only from your own browsing.

**Not verified yet.** The search addresses were not tried with a signed-in account. Instagram's keyword search address in particular may change or need a sign-in. Some sites,
Google sign-in among them, may refuse to sign in inside an app window; you can still sign in to those sites
directly with their own password where they allow it.

## Stage 3: review and writing

Stage 3 lists the events from Stage 1, newest first, with their outlet counts, saved posts and your work so far.
Opening an event shows its workspace, with five steps above:

1. **Choose an event and note your thoughts.** A free draft of how you want to approach the event: the angle, what
   matters, what you want to find out. You can type it or speak it with Handy (the box says which). Nothing here is
   published. It guides your choice of sources, which are marked "matches your thoughts", and a model that writes
   for you follows it. The marker compares words, not meaning: it leaves out the words in the event's headline and
   words about writing ("source", "outlet"), and a few words mark a whole group ("differ" marks the points where
   outlets differ; "residents" or "witnesses" marks posts). Something marked may not fit, and something unmarked may.
2. **Choose sources and labels.** This step opens once your thoughts are saved, even as a single line; the Stage 3
   helper refuses sources before then. Everything Stages 1 and 2 found can be cited: points several outlets reported the
   same way, where outlets differ, points only one outlet reported, every claim, saved posts and videos, and whole
   articles. Each source you choose gets a number, [1], [2] and so on, and a label suggested from Stage 1's
   comparison: "Two or more independent sources", "Single source", "Conflicting accounts" or "Social media, not
   confirmed". Outlets with the same owner count once. Owners come from Stage 1's outlet profiles, where they are
   optional: an outlet with no owner entered counts as its own owner, and the page says "no owner entered" beside any
   point marked independent for that reason. You can change any label. Every work behind a source has its
   link, so each article, post and video can be opened from the workspace. You can add a reporter's name or a date.
3. **Choose what to write, and write it.** First choose a full story draft, a fact sheet, or both.
   Whatever a model writes appears in the box as it is written. If it cannot write, the reason stands beside the button.
   * **Fact sheet:** a model writes it, from your chosen sources only, following your thoughts. Whoever writes picks
     the model in this step, from the models already set up: every model Settings names for a text task, the
     built-in models downloaded on this computer, and model files an admin added. Left alone, it is the model Settings
     gives for "Stage 3: write the fact sheet". An admin adds other models in Settings; the gateway refuses any model
     that is not set up. An admin can also turn picking off, and then Settings' choice is always used. Any item
     that cites a number that is not one of your sources is dropped. You can correct it afterwards.
   * **Full story draft:** you write it, typed or spoken with Handy, with your sources beside it. "Cite" puts a
     source's number where your cursor is.
   * **Both:** you choose who writes the story: you, or a model that drafts it from the fact sheet and your sources.
     When a model drafts it, you pick that model in the same way.
   Each save keeps a version, with who made it and how (typed, spoken, by a model). Any version can be restored.
4. **Check.** A writing check and a citation check run on every save. The writing check finds doubled words, stray
   spaces, missing capital letters and very long sentences; a model can be asked to look for spelling, grammar and
   clarity too. Each suggestion shows the change; you accept or ignore it. A model's suggestion is left out if it
   would change a figure, a citation mark, quoted words or a name. The citation check finds marks that are not your
   sources (these must be fixed), and warns about sentences with no source, figures or quotes that are not in the
   cited sources, long quotes, social media posts stated as fact, conflicting sources stated as one, and
   single-source points not named in the sentence. Then you read the whole text yourself and mark it as checked.
5. **Export** as Markdown, plain text or a web page (the format chosen in Settings comes first), into `stage3/outbox/exports`. The export opens only once every
   text you chose to make is written and checked by you; a change after the check closes it again until you check
   once more. "Download a copy" saves one where you choose. Each export says it is a draft, who checked each part
   and when, and whether a model helped.

**Citations** follow the author and date style used in research papers (APA). Your [n] marks become (Author, Year),
for example "(BBC News, 2026)". When you name the outlet or author in the sentence, the citation joins the sentence:
"BBC News [2] reported" becomes "BBC News (2026) reported". An alphabetical reference list follows, for example:

```
BBC News. (2026, December 20). Storm floods harbour. https://…
@quaywatch. (n.d.). Our whole street flooded [Post]. X. Retrieved December 24, 2026, from https://…
```

Stage 1 does not keep reporters' names, so an article's author is its outlet until you add a reporter. With a
reporter, the outlet becomes the site: "Doe, J. (2026, December 20). *Title*. BBC News. https://…". Posts with no
date are "n.d." with the day they were saved. These patterns follow APA 7 as far as I know them; please check them
against the APA's own guidance before relying on them for publication.

## Clavis Othello, the plugin

**Clavis Othello** is a separate program that comes with Othello. Othello starts it as a plugin, and it also opens by itself.
Its code comes from DevGroup2313/Clavis-Othello, included as a git submodule at `vendor/clavis-othello` and pinned to one
commit. The original Clavis repository is not changed. Clavis is "All rights reserved"; its author's permission for this
work was given on 25 December 2026. After cloning Othello, fetch it with:

```bash
git submodule update --init
```

**The Clavis tab** stands under the three stages in the sidebar, above Settings. It shows the plugin's own page, and any website
opened from Othello, in a browser view inside Othello's window (`v2/webtab.py`: WebView2 on Windows, WKWebView on a Mac). It
has Back, Forward, Reload, an address box that also searches, Copy link and Clavis home. It keeps its sign-ins and
cookies apart from Othello's own page.

**Links.** Every link in an event opens there. The page gives a link no address of its own, so a browser has nothing to
follow; it asks Othello, Othello asks the plugin to check the address (`POST /v1/open`), and the tab opens it. A new window
asked for by a page goes to the same tab. `v2/tests/test_links.py` fails if any page or helper could open another
browser. Links inside a text exported from Stage 3 are different: that file leaves Othello, so its reader's browser opens them.

**If the plugin crashes or freezes**, Othello goes on. It looks at the plugin every 3 seconds, waits at most 4 seconds for an
answer, replaces a plugin that ended or stopped answering, and gives up after four starts in five minutes. The tab says
in plain words what happened. If the plugin is missing, the tab says so.

**Its web search** needs no key. Results from Wikipedia, Marginalia, Mwmbl, the official sites Wikidata records and the news
reports kept on this computer are put in order of relevance (`src/rank.js` in Clavis-Othello says how). In a test of 14
searches kept aside until the end (25 December 2026), the page wanted was in the first ten for all 14, and first for 7. When the page
listed Wikipedia alone, those figures were 5 and 5. The test is small, and the wanted pages were chosen by the builder. The free
indexes are far smaller than Google's, so some pages will not be found. A Brave Search key can be added in Clavis; it is optional.

The host starts Clavis's research service on 127.0.0.1 with a key made new at every start, written to
`clavis/service.json` in Othello's data folder (readable by your user only) and handed to the stages. It uses no AI:

| Ability | What it does |
|---|---|
| news | Other outlets' reports of one event, inside a date window: GDELT's 15-minute files kept on this computer (below), GDELT's search (one request every 5.5 seconds, as GDELT asks), Wikipedia's Current events pages for those days (seven at most, asked in series), and outlets' news sitemaps, only as their robots.txt lists them. Only headlines, links and dates come back. |
| search | Asks GDELT, Wikipedia, Hacker News and Marginalia, the same open indexes as Clavis's page. |
| read | Fetches one page if robots.txt allows. Returns its main text, headline, date, authors and cited links; keeps nothing. Refuses local addresses. |
| open | Checks a link for the Clavis tab: web pages only, nothing on this computer or its network. |
| browse | Opens a research window for a person, with the Save to Othello panel. |

Clavis names itself with a contact address, as Wikimedia's API rules ask ("Clavis (https://github.com/DevGroup2313/Clavis-Othello; reads pages for a person)"),
and waits out a "too many requests" answer once, for as long as the site asks, before giving up.

### GDELT's 15-minute files

GDELT publishes, every 15 minutes, a file of the articles it saw in English: about a thousand rows, each with the
article's address, the outlet, the time and the page title. A second file lists news in other languages (about 1,350
articles from some 250 outlets in each file): each headline stays in its own language, and GDELT lists the people,
places and organisations named in the article in English. While Othello is open, Clavis downloads each new file
(about 4 MB for English and 5 MB for other languages, so roughly 900 MB a day for both), checks it against the
checksum GDELT publishes, and keeps only each article's address, outlet, title, time, language and those names
(about 4 MB an hour for both), for 4 days. On first start it fills the last 12 hours, one file at a time.
Settings, on the "1 · News outlets" tab, chooses all languages (the default), English only, or off; the choice takes effect
when Othello next starts.

An article in another language is found when its headline and names share at least two of the search's words, and
most of them, and at least one shared name is uncommon in those days (so "Russia" or "United States" alone never
match). Such a match is less certain than an English headline, so the list says the language and that it matched on
names. In a test on 23 December 2026, 90 minutes of files gave 10,526 articles from 1,914 outlets in 51 languages;
a story about SpaceX found 77 outlets, including reports in Greek and French. Translation of the articles is not
done: GDELT's names are used only to find them. The news search looks here first, with no request to anyone, so it still works when GDELT's search service
refuses a busy shared address. Distinct headlines come before copies of one agency story, and each find says how many
other outlets carried the same headline.

GDELT's terms allow "unlimited and unrestricted use" of its data with "a citation to the GDELT Project and a link"
(gdeltproject.org/about.html). Othello shows "The GDELT Project" with its link on Stage 1, and after any research that
used GDELT's data, and in Settings. `OTHELLO_GDELT_FILES` (`0`, `english` or `all`) overrides the choice in Settings;
`OTHELLO_GDELT_HOURS` sets how far back the first start fills (12 by default, 96 at most).

**Why this was added.** From the cloud computer used to build Othello, GDELT's search and Wikipedia's API refused
almost every request (429, "too many requests"), because that computer's internet address is shared with many other
users; Wikimedia's own limiter said so in its replies. Nothing was done to hide or change the address. On 22 December
2026, the same computer downloaded 4 GDELT files in 13 seconds (4,067 articles), and research on a real story from that
hour found 4 other outlets (The Boston Globe, Vibe, the Pasadena Star-News, the Hexham Courant) where it had always
found none. Three pages from one newspaper group gave almost no text (probably a consent page); Clavis reports that
and does not work around it. On your own computer, whose address is not shared, GDELT's search and Wikipedia should
also answer; that is still to be confirmed. A later run on 23 December 2026, on a story from that hour, listed 43
reports from 43 outlets; most were one agency's story printed by many local papers, which the list marks.

The research window for X and TikTok opens inside Othello's own window system, so your sign-ins are kept in
Othello's browser storage, beside the main window's. It is not available when Othello runs in a web browser
(`--browser`); Stage 2 says so. If the submodule was not fetched, the Clavis tab says that the plugin is not
installed, and the stages use a separate Clavis app if one is open.

What was taken from ScrapeGraphAI (MIT licence), after reading its code: the order of the steps (search, fetch, clean,
split, extract with a model, merge). What was deliberately **not** taken: its `force_scraping` setting (on by default)
that overrides robots.txt; its prompt line telling the model to ignore text that asks it not to extract; and its
anti-bot browser services. Othello's model sees only the text Clavis was allowed to read.

## The installable app

`packaging/build_v2.py` builds "Othello v2" for the computer it runs on, with PyInstaller and the recipe
`packaging/othello_v2.spec`. The workflow `.github/workflows/build-v2.yml` runs it on GitHub's machines for a Mac
with an Apple chip, an Intel Mac and Windows, whenever this branch changes, and publishes the downloads as a
**pre-release** (a test build, as Othello v1's releases are), under its own tag. A new test build is published when `RELEASE` in
`v2/__init__.py` is raised (for example from `test.3` to `test.4`).

* **Clavis Othello is a second program in the same download.** It shares Othello's libraries, so little is packed twice. On Windows it has its
  own entry in the Start menu. On a Mac the download also holds `Clavis Othello.app`, for opening it alone. Its files go in at
  `clavis-othello/`, with its copyright notice, and the build opens its window once to check it. The build also uses the Clavis tab in
  Othello's real window on Windows and on both kinds of Mac (`v2/tab_check.py`).
* **Each stage is still its own program.** A packaged app has no Python to run `python -m v2.stage1.helper`, so the
  app's own program runs one stage when started with `--stage v2.stage1.helper`
  (`packaging/othello_v2_app.py`); only Othello's three stages and its headline translator can be started this way.
* **The built-in engine** (llama.cpp's llama-server, the same pinned build as v1) is put inside the app after
  PyInstaller. AI models are not inside the app: Settings downloads them once, and models already downloaded by
  Othello v1 are used as they are.
* **Before each download is made, the build runs the app's self-test** (`--selftest`): its pages, both stages
  started in their own processes by the app's own program, the built-in Clavis (its service and its GDELT file
  reader) and the engine answering a question with a tiny model. On Windows the installed copy is tested too. The
  reports are published beside the downloads.
* **On Windows the build also checks the window** (`--check-window`): it loads the window library (pywebview,
  pythonnet and the .NET Framework, Windows Forms and Edge WebView2), then opens a small window and reads text from
  its page. It does this for the built folder, for a copy taken out of the portable .zip and marked the way Windows
  marks a download, and for the installed copy. Windows refuses to load .NET files marked as coming from the
  internet, so the app carries `Othello v2.exe.config` beside its program, with Microsoft's `loadFromRemoteSources`
  setting. The marked copy is also tried once without that file, to show that the mark is what stops it. On
  24 December 2026, without the file it failed with "Failed to resolve Python.Runtime.Loader.Initialize" (the error
  Othello 0.2.0's portable copy gave); with it, the window opened. If the window cannot open on someone's computer,
  Othello says why in a plain Windows message and opens in the web browser instead.
* It is a separate program from v1 (its own name, installer id and Mac bundle id), so installing one never replaces
  the other.

A Linux build made on the cloud computer used to build Othello (23 December 2026) passed the self-test: both stages
started from the app's own program, Clavis answered as service 4, and the engine answered "Paris." with the tiny
model. Started without a window, that app's Clavis downloaded GDELT's two newest English files (2,005 articles
from 409 outlets). GDELT's newest files in other languages were not online yet; it publishes them later, and the
12-hour back-fill of a first start reaches older ones. The Mac and Windows builds run only on GitHub's machines.

## The feed error

The message `error: Could not read the feed: <unknown>:10:65835: not well-formed (invalid token)` comes from Python's
XML reader. It means: at line 10, character 65,835 of what the address sent, there is something that is not allowed
in XML. A line that long is almost never a news feed. It is usually a web page. The address most likely sent an HTML
page (a cookie or consent page, a bot check, a page that replaced a moved feed, or the site's home page), and the
feed reader tried to read it as XML. I could not confirm which feed caused it without knowing the address.

The fix (on `claude/othello-v1`, commit e758d7d, and used by v2 Stage 1) does three things. It recognises a web page
and says so in plain words. It follows the feed link that the page itself advertises, if there is one. It removes
characters that XML forbids before giving up. The source's status then says what happened and which address to use
instead.

## How a site's feed is found

Up to v2.0.0-test.2, Stage 1 often said "This address sent a web page, not a news feed" for a news site's address. There
were three causes: the page named its feed on another host (Fox News: `moxie.foxnews.com`), which the sandbox refused;
the page named no feed; or the site refused automated readers. `v2/stage1/feeds.py` now looks, in this order, for a feed
at the address, a feed the page names, the outlet's public feed (a short list, each read on 24 December 2026), a feed the
page links to, a feed at a usual address (`/rss`, `/rss.xml`, `/feed`), and the news sitemap that robots.txt names.

* The feed found is kept, shown under Sources and written in the record. If it stops working, Othello looks again.
* A site that refuses (HTTP 401, 402, 403, 451, 429) is asked nothing more, and Othello does not work around it. Only a
  feed that the outlet publishes for everyone at another address is used. Any address Othello guesses follows robots.txt.
* Stage 1 may contact the site you add and the public address it names or forwards to. An address on this computer or its
  local network is refused, whatever a page says.
* A feed with no new story for 30 days is used only if nothing newer is found, and the page says so.

On 24 December 2026, 29 of 32 news addresses gave headlines. CNN's old feed (`rss.cnn.com`) is one of the 29, but its
newest story is from April 2024: use `www.cnn.com`. Reuters and AP refuse automated readers, and no feed was found for ITV
News. GDELT's files of two hours that day held no article from Reuters or AP either. Sites change, so these results may too.

## Tests

```bash
python -m pytest v2/tests
```

One hundred and three tests run. One test covers the whole path: real helper programs, the real Clavis service, three stand-in news
sites and a stand-in model. It signs in, goes from collection to the Stage 2 brief, then through Stage 3 (thoughts,
sources, fact sheet, story, checks, export), and checks the keys, the hand-over files, that no article text is
stored and that each record names the person. `v2/tests/test_stage3.py` checks the citations, the reference list,
the writing and citation checks, sources and labels, accounts, and Stage 2's search addresses. `v2/tests/test_social.py` checks Othello Social: saved posts, comments, events begun from posts, data carried over, and the platforms' views. `v2/tests/test_settings.py` checks Settings: tasks following the pipeline or having their own model, a profile
saved by an earlier Othello, each stage's settings and their ranges, that a stage reads only its own, and model files
a person adds (checked, fingerprinted, run in a stand-in engine from where they are, refused while in use). Others check
that research adds other outlets found by the news search (one per
outlet, inside the event's dates) that the host starts Clavis Othello, starts it again after a crash or a freeze, and removes its key file when it stops. `test_links.py`
checks that no event link can open another browser, and `test_headlines.py` checks languages, translations and countries.
Clavis's own tests run inside `vendor/clavis-othello`: `python3 -I tests/t_news.py`, `t_gdelt_files.py`, `t_service.py`,
`t_research.py`, `t_web_get.py` and `t_othello.py`, and `node tests/t_rank.js`.

## Model tests and default models

Stage 1 was tested with Claude Haiku, Claude Sonnet and Claude Opus (low effort), and with open models from Hugging
Face, from Qwen3 0.6B up to 4B. It was tested on fictional articles with known answers, and on one real event read
from start to finish. Qwen3 1.7B did well on the fictional articles but misread facts and flagged outlets wrongly
on real news. The smallest open model that kept quality was **Qwen3 4B Instruct 2507**, with its answers kept to
each task's JSON shape (Othello now asks local models for this). It is the default for the Stage 1 tasks. Claude
Haiku was the smallest Claude model tested, and it got the real event fully right. Stage 2 uses Qwen3-VL 4B by
default, because saved posts can include screenshots. Both open models are in Settings, under "Built-in AI", with
a Download button. Every task can be given another model in Settings. The method, the scores and the limits of the
test are in `v2/eval/RESULTS.md`.

Stage 3's three tasks (the fact sheet, the story draft and the writing check) also use Qwen3 4B Instruct 2507 by
default. They have **not** been through the model tests yet: that model was chosen because it did well on Stage 1's
reading tasks. To use another local model, add its GGUF file in Settings ("Models on this computer", "Your own model
files"), or run it with Ollama or another OpenAI-compatible server and choose it for a task in Settings.
