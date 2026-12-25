# Plan: Othello Social

Status: **approved and built on 25 December 2026.** The six questions at the end were not answered one by one, so each
recommended answer was used. Not tried yet: signing in to any platform, which only a person with an account can do.

## 1. The plan in brief

Othello Social is a house with three rooms: X, TikTok and YouTube. In each room a person signs in and browses, as in any web browser. When a post matters, the person presses **Save to Othello**. Othello then keeps the link, the author, the words the person selected and a note.

- **No cost.** There are no paid services, no API keys and no polling. Nothing runs in the background.
- **Two ways in.** A person can begin from a Stage 1 event, as today, or from a new section called **Social Sources**, with no event at all.
- **Small.** I recommend building it inside Clavis Othello, as you suggested, and not as another program. Section 4 gives the reasons.

One point differs from your request. You asked for "search request in, normalised posts out". No program may read the search results for you, because all three platforms forbid it (section 3). The person reads the results, and Othello receives the posts the person saves. This also agrees with your last paragraph, which asks for a place to sign in and not for polling.

## 2. Points in the request that I settled or need you to confirm

| In the request | How I read it |
|---|---|
| "Step 1: verify access before designing" had no text under it | I checked each platform's rules, prices and sign-in limits. The results are in section 3. |
| "How API keys are stored securely", and also "no API cost" | There are no API keys at all. Section 9 covers what does need protection: the sign-ins. |
| "TikTok, X, and Twitter, etc." | X and Twitter are the same service. I read this as TikTok, X and YouTube. |
| "Its own plugin", and also "if it is easier to embed this into Clavis Othello do so" | Embed it (section 4). |
| Instagram, Facebook and Reddit are not mentioned | They stay as they are now: a research window opened from an event. |

## 3. Step 1: what each platform allows

I read these pages on 25 December 2026. Terms change, so please check them again before a public release. This is not legal advice.

| | X | TikTok | YouTube |
|---|---|---|---|
| May a program collect posts? | No. The terms forbid scraping without written permission, and forbid access by any means other than X's published interfaces. | No. The terms outside the United States forbid scraping "whether by hand or using automated tools". The United States terms forbid automated extraction. | No. The terms forbid access by "robots, botnets or scrapers", except public search engines. |
| Official search service | Paid: $0.005 for each post read. **Not used.** | The Research API is for approved, not-for-profit research projects. **Not used.** | Free, but needs a key, and allows 100 searches a day by default. **Not used.** |
| A person browsing while signed in | Ordinary use of the website | Ordinary use of the website | Ordinary use of the website |
| Free public "embed" address for one known post, without a key | Works: gives the author, words and date | Works, but gave no author or title in my test | Works: gives the title and the channel |

Three risks follow from this.

1. **Google sign-in may be refused.** Google says it may stop sign-ins from browsers that "are embedded in a different application". This may affect YouTube, and also the "Continue with Google" button on X and TikTok. I expect YouTube to remain searchable without signing in. For X and TikTok, the platform's own user name and password is the likely route. I will not disguise Othello as another browser to get around a refusal.
2. **I cannot test signing in from here**, because I have no accounts and should not have yours. You can test it today: the present test build already opens X, TikTok and YouTube in research windows from Stage 2 (question 1).
3. **TikTok's words "by hand".** Saving a link, an author and a short quotation that a person chose is much less than copying content in bulk. I cannot say how TikTok would judge it. The plan therefore keeps as little as possible, and never downloads a video.

Sources: [X terms](https://x.com/en/tos), [X prices](https://docs.x.com/x-api/getting-started/pricing), [X embed address](https://docs.x.com/x-for-websites/oembed-api), [TikTok terms](https://www.tiktok.com/legal/page/row/terms-of-service/en), [TikTok terms, United States](https://www.tiktok.com/legal/page/us/terms-of-service/en), [TikTok Research API](https://developers.tiktok.com/products/research-api), [YouTube terms](https://www.youtube.com/static?template=terms), [YouTube quota](https://developers.google.com/youtube/v3/determine_quota_cost), [Google on supported browsers](https://support.google.com/accounts/answer/7675428?hl=en).

## 4. Architecture

```
Othello (window, sign-in, record)
   |
   |-- Stage 2 helper            saves, removes duplicates, reads, writes the brief
   |
   |-- Clavis Othello            separate program, already watched and restarted by Othello
   |      |-- web search, news, links        (exists)
   |      '-- Othello Social                 (new, small)
   |              |-- connector: x
   |              |-- connector: tiktok
   |              '-- connector: youtube
   |
   '-- browser views             one for each platform, only while in use, with their own processes
```

**Why inside Clavis Othello.** It already runs apart from Othello, and Othello already replaces it when it crashes or freezes. I measured it at approximately 25 MB of memory when idle. A second program of the same kind would add about the same again, plus a second set of supervision code, and would do very little work.

The disadvantage is that one crash would stop both web search and the social connectors, until Othello restarts them. In my test that took a few seconds. The connectors stay in their own folder with their own interface, so they can become a separate program later without changing Stage 2.

**Where the weight is.** The memory goes to the social sites themselves, because each is a large web page. The plan limits this:

- a view is created only when a person opens that platform, and only the one on screen stays active;
- leaving Social Sources stops video and sound;
- a view that has been hidden for ten minutes is closed, and its sign-in is kept;
- no new browser engine is added to the download. The views use the engine Othello already uses.

**If something fails.**

| What fails | What the person sees |
|---|---|
| One platform's page crashes | "This page stopped working", with a Reload button. The other platforms continue. |
| One connector is faulty or switched off | That platform says so. The others continue. |
| Clavis Othello stops | A clear message and automatic restart. Posts can still be added by hand. |
| A platform refuses the sign-in | The platform's own message. Othello adds what can be done without signing in. |

## 5. The interface

Othello asks; the plugin answers. No answer ever contains search results.

| Question | Answer |
|---|---|
| `social/platforms` | The connectors: name, on or off, last problem |
| `social/search` with a platform and words | The address of that platform's own search page, which the view then opens |
| `social/post` with the address, title and selected words | One normalised post, or the reason it is not a post |

A normalised post holds: platform, the platform's own number for the post, a clean address, author, title, selected words, note, language when known, when it was posted if known, when it was saved, who saved it, and how each fact was learned (from the address, from the page, or from the person).

## 6. The connectors

Each connector is one small file with the same three duties: make a search address, recognise a post's address, and normalise it. An admin can switch each one off in Settings.

| Connector | Recognises | Author comes from | Without signing in |
|---|---|---|---|
| X | `x.com/name/status/number`, and old `twitter.com` links | The address | Search is likely to need a sign-in |
| TikTok | `tiktok.com/@name/video/number` | The address | Search may be limited |
| YouTube | `watch?v=`, `youtu.be`, `shorts` | Not in the address. The person types it, or the free embed address gives it (question 3) | Search is likely to work |

The last column is my expectation, not a test result.

## 7. How posts enter Stage 2

1. The person presses **Save to Othello**, in Othello's own bar above the page. Only then does Othello read three things: the address, the page's title and the words the person selected.
2. The connector normalises the post.
3. Stage 2 checks for duplicates by platform and post number. The same post saved twice, or through a different link, becomes one post.
4. The post is stored without an event, or with the event the person began from.
5. From there it follows the same steps as every other post: reading, brief and hand-over to Stage 3.

**A fault this will also correct.** Today, two identical posts saved without an event are both kept, because the present check only works for posts that have an event. I confirmed this with a small test of the same database rule.

**One post, several events.** Today a post belongs to one event. The plan lets it belong to several, through a list of links between posts and events. Existing posts are carried over unchanged.

**Attach or begin.** Each saved post, or several chosen together, has two buttons:

- **Attach to an event** shows the events from Stage 1.
- **Start a new event** asks for a title and creates the event. I recommend that Stage 1 creates it, marked "began from social media", so that it receives an ordinary number and can then be researched in the news. Stage 2 passes it on through Othello's existing hand-over, because the stages may not write in each other's files.

A post is not news evidence. An event that began from social media says so in every stage until Stage 1 finds news reports of it.

## 8. The screens

```
2 · Social media
[ From an event ]  [ Social Sources ]  [ Saved posts ]

Social Sources
  [ X ] [ TikTok ] [ YouTube ]      search: [ words............ ] [Search]
  +---------------------------------------------------------------+
  | <  >  reload    x.com/search                [ Save to Othello ] |
  |                                                               |
  |        the platform's own page, signed in as the person       |
  |                                                               |
  +---------------------------------------------------------------+
  Saved now: 3 posts   [Attach to an event]  [Start a new event]
```

- **From an event** keeps the present five steps. For X, TikTok and YouTube it opens the same view, with the event's words filled in and the event already attached.
- **Saved posts** lists every post, with a filter for posts that have no event yet.
- Links from a post to other websites open in the Clavis tab, never in another browser. Links within the platform stay in its view.

## 9. Security

- **No API keys exist**, so none are stored. If a paid service were ever wanted, it would need a new decision from you.
- **Passwords go only to the platform's own page.** Othello never reads or stores them.
- **Sign-ins are kept on this computer**, in a separate browser folder for each platform, readable only by the computer's user account. On a shared computer, anyone who uses the same computer account could open them. A **Sign out and forget** button removes that platform's folder.
- The social pages cannot call Othello. Othello reads the page only when the person presses Save.
- A test will fail if any connector contacts a paid or keyed address, such as `api.x.com` or `googleapis.com`.

## 10. The record

Stage 2's existing record, which shows if an entry was altered, will also note:

| Entry | Contains |
|---|---|
| Search made | Platform, words, who, when, and the event if there was one |
| Post saved, or found to be a duplicate | Platform, address, author, who |
| Post attached, detached or removed | Post, event, who |
| Event started from social media | Title, posts, who |
| Connector switched on or off | Platform, who |
| Signed out and forgotten | Platform, who |

The record will not follow what a person looks at inside a platform. Only searches typed in Othello's own box are noted.

## 11. Order of work, after approval

1. Connectors, normalising and their tests.
2. Stage 2: posts without events, duplicates, several events for one post, with existing data carried over.
3. The views, sign-in folders, Save button and closing of idle views.
4. The three tabs, and attaching or starting events.
5. Record, Settings, messages and the cost test.
6. Tests from end to end: both entry points, a crashed page, a crashed plugin, a switched-off connector, and no external browser. Then a report of what passed and what failed.

This depends on the Clavis tab, which is being finished now, because the views use the same mechanism. I can test the Linux window here. Windows and Mac windows can only be checked by GitHub's build machines, and signing in only by you.

## 12. Open questions

1. **Can you sign in today?** In the present test build, please open Stage 2, choose an event, and try X, TikTok and YouTube. Please tell me which sign-ins succeed. The answer may change the design for YouTube.
2. **Inside Clavis Othello, or a separate program?** I recommend inside.
3. **May Othello ask the free embed address once, when a post is saved?** It needs no key and has no charge today. It would fill in the author and title on YouTube, and the date and words on X. It is one request for each saved post, and never a poll. I recommend yes, with a switch in Settings. If you say no, the person types what is missing.
4. **Where should a new event begin?** I recommend Stage 1, marked "began from social media".
5. **Should searches be recorded with their words?** I recommend yes, because you asked for a record of searches. On a shared computer, colleagues with access to the record could read them.
6. **Should Instagram, Facebook and Reddit move to the new section later?** I recommend leaving them until the first three work.
