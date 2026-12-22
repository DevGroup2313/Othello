# Stage 1 and Stage 2 model tests

This file reports which language models can do Othello v2's reading tasks, and how well. The aim, set by the
project owner, was to find the weakest model that still does Stage 1 without losing too much quality.

All figures come from one run per model on a small test set (described below). They show a pattern. They are
not precise measures, and a second run could move a score by a few points.

## What was tested

**Tasks.** Each task is the exact prompt Othello sends (v2/stage1/prompts.py and v2/stage2/core.py).

| Task | What the model must do | How it was scored |
|---|---|---|
| Extract | Read one article and list its claims as JSON | Share of hand-labelled key claims found; figures not in the article; quotes not word for word |
| Compare | Compare three outlets' claims on one event | Planted conflict found; the right outlet named as the outlier; outlets wrongly flagged; agreed points found; points only one outlet reported |
| Read (Stage 2) | Read one saved post about an event | Stance, first-hand or not, and whether it links to a point already in the news, against hand labels |
| Live extract | Extract claims from three real articles | Figures and quotes that are not in the article (there are no hand labels for recall) |

**Test set** (v2/eval/cases.json). Three fictional events, each reported by three fictional outlets. The articles
were written for this test, so no real outlet's work is used and the right answers are known. Two events contain a
planted outlier (one outlet gives a figure far from the other two). One event has a one against one conflict, where
no outlet should be called an outlier. There are also six fictional social posts with labels.

**Live articles.** Three real articles, read through the Clavis service in this session: BBC (the Maradona medical
team verdict), The Guardian (the death of Mohamed Mounir) and Fox News (Gadi Eisenkot). They were used only inside
this test and are not stored in the repository.

**Open models.** GGUF files from Hugging Face, run with llama.cpp's llama-server (release b12832) on this session's
computer: 4 processor cores (Intel Xeon, 2.3 GHz), 15 GB of memory, no graphics card. Temperature 0.1. Qwen3 0.6B
and 1.7B were run with thinking turned off. Speeds on a Mac with an Apple chip are likely to be higher, because
llama.cpp can use its graphics cores. I did not measure that.

**Claude models.** Claude Haiku, Claude Sonnet and Claude Opus at low effort. These were run as Claude Code
subagents, which is not the same as calling the plain API. Each subagent had Claude Code's own instructions, did
several tasks in one run, and could read files. For that reason no speeds or token counts are given for them, and
their scores may differ slightly from the plain API. Only Claude Haiku was given the Stage 2 reading task.

**JSON schema.** Othello now asks models that run on the computer to keep each task's answer shape
(v2/common/schemas.py). llama.cpp turns the schema into a grammar, so the model cannot write broken JSON. Models
marked "+ schema" were tested this way.

**The app's fixed rules.** Two checks now run after the model, whatever model is used:

1. An outlet is flagged as an outlier only on a point where it gave its own version, and only when fewer than half
   of the outlets gave that version. Leaving something out is never counted as disagreeing (prompts.check_comparison).
2. A claim whose figure or quote is not found in the article is marked "check" and is left out of the automatic
   comparison, so it can never get an outlet flagged (pipeline.compare).

The "false flags in app" column is the count after rule 1. Without it, every open model except Gemma flagged at
least one outlet wrongly.

## Results

### Stage 1: listing claims

| Model | Valid JSON | Key claims found | Figures not in article | Quotes not word for word | Live: claims | Live: figures not in article | Live: quotes not word for word | Median seconds per article |
|---|---|---|---|---|---|---|---|---|
| Claude Haiku | 9/9 | 1.00 | 0 | 0 | 36 | 0 | 0 | not measured |
| Claude Sonnet | 9/9 | 1.00 | 0 | 0 | 36 | 0 | 0 | not measured |
| Claude Opus, low effort | 9/9 | 1.00 | 0 | 0 | 36 | 0 | 0 | not measured |
| Qwen3 0.6B | 9/9 | 0.52 | 2 | 7 | 14 | 4 | 3 | 9 |
| Qwen3 0.6B + schema | 9/9 | 0.63 | 8 | 9 | 14 | 3 | 4 | 9 |
| Gemma 3 1B | 6/9 | 0.65 | 2 | 11 | 16 | 0 | 9 | 28 |
| Qwen3 1.7B | 6/9 | 0.59 | 1 | 0 | 31 | 1 | 0 | 26 |
| **Qwen3 1.7B + schema** | **9/9** | **0.91** | **0** | **0** | **33** | **1** | **0** | **25** |
| Llama 3.2 3B + schema | 9/9 | 0.63 | 1 | 1 | 35 | 0 | 0 | 61 |
| Qwen3 4B Instruct 2507 + schema | 9/9 | 0.97 | 0 | 1 | 36 | 0 | 0 | 88 |
| Qwen3-VL 4B + schema | 9/9 | 0.98 | 0 | 0 | not run | not run | not run | 97 |

The live articles are longer, so they take about three to four times as long as the test articles.

### Stage 1: comparing outlets

| Model | Conflict found | Right outlier (after rule 1) | False flags (model alone) | False flags in app | Agreed points | Single-outlet points | Median seconds |
|---|---|---|---|---|---|---|---|
| Claude Haiku | 1.00 | 1.00 | 0 | 0 | 1.00 | 1.00 | not measured |
| Claude Sonnet | 1.00 | 1.00 | 0 | 0 | 1.00 | 1.00 | not measured |
| Claude Opus, low effort | 1.00 | 1.00 | 0 | 0 | 1.00 | 1.00 | not measured |
| Qwen3 0.6B + schema | 0.67 | 0.67 | 1 | 0 | 1.00 | 0.00 | 14 |
| Gemma 3 1B | 0.33 | 0.33 | 1 | 0 | 0.33 | 0.00 | 17 |
| **Qwen3 1.7B + schema** | **1.00** | **1.00** | **1** | **0** | **1.00** | **0.22** | **41** |
| Llama 3.2 3B + schema | 1.00 | 0.67 | 6 | 2 | 0.50 | 0.11 | 92 |
| Qwen3 4B Instruct 2507 + schema | 1.00 | 1.00 | 3 | 0 | 1.00 | 0.78 | 129 |
| Qwen3-VL 4B + schema | 1.00 | 1.00 | 3 | 0 | 1.00 | 0.44 | 88 |

### Stage 2: reading a saved post (six posts)

| Model | Valid | Stance right | First-hand right | Link to the news right |
|---|---|---|---|---|
| Claude Haiku | 6/6 | 1.00 | 1.00 | 1.00 |
| Qwen3 0.6B + schema | 6/6 | 0.50 | 0.60 | 0.17 |
| Qwen3 1.7B + schema | 6/6 | 0.83 | 0.80 | 0.83 |
| Llama 3.2 3B + schema | 6/6 | 0.67 | 1.00 | 0.67 |
| Qwen3 4B Instruct 2507 + schema | 6/6 | 0.67 | 0.80 | 0.83 |
| Qwen3-VL 4B + schema | 6/6 | 0.83 | 1.00 | 0.83 |

Six posts are too few to rank these models with confidence. One post more or less right moves a score by 0.17.

## Live news test: one real event, read end to end

The fictional set was too tidy, so every model was also given one real event from start to finish. The event was
the US strike that killed three Iranians and an Iraqi on the Basra to Baghdad highway (22 December 2026). It was
reported by The Guardian, Fox News and CBS News. Al Jazeera also covered it, but its robots.txt asks robots not to
read the page, so Clavis did not read it. Each model listed the claims in all three articles, then compared its own
claims, as the app does. The right answers below are my own reading of the three articles. A person may weigh them
differently.

**What a careful reading finds.** All three outlets agree that three Iranians were killed (The Guardian and CBS add
an Iraqi). There is one real difference. The Guardian says the US "has claimed responsibility". CBS says the US "has
not officially claimed responsibility", although a US official told Axios that it was responsible. Fox credits the
US role to Axios. This is one account against another, so no outlet should be called an outlier.

| Model | Claims marked "check" | Read CBS's point on responsibility correctly | Found the responsibility difference | Outlets wrongly flagged | Seconds to compare (this computer) |
|---|---|---|---|---|---|
| Claude Haiku | 0 of 35 | Yes | Yes | 0 | not measured |
| Claude Sonnet | 0 of 36 | Yes | Yes | 0 | not measured |
| Qwen3 1.7B (2 reading runs, 4 comparing runs) | 4 to 6 of about 24 | No ("U.S. claims responsibility") | No | 0 to 3 per run | 44 to 74 |
| Qwen3-VL 4B | 0 of 36 | Yes | No | 2 | 445 |
| Qwen3 4B Instruct 2507 | 2 of 34 | Yes | No | 0 | 350 |

What this shows:

* **Qwen3 1.7B does not hold up on real news.** It reversed one fact ("the US and Israel accuse Iran of terrorism",
  when the article says Iran accused the US). The quote check caught that one, because the quote was not in the
  article. It also misread CBS on responsibility, which no check can catch. In every run its comparison set claims
  about different incidents side by side as if they conflicted. In three of its four comparing runs it flagged Fox
  News or CBS wrongly.
* **A weak reader misleads even a strong comparer.** When Claude Haiku and Claude Sonnet were given Qwen3 1.7B's
  claims instead of their own, both flagged Fox News wrongly. The error came from the misread CBS claim. Claim
  listing therefore matters as much as comparison.
* **Of the open models, only Qwen3 4B Instruct 2507 flagged no outlet wrongly.** It read every article accurately,
  but it missed the responsibility difference and listed some points as conflicts that are not. Qwen3-VL 4B read
  accurately too, but it flagged Fox News twice without reason.
* **Two faults in the app were found and fixed.** First, the 4B models' comparisons were longer than the answer
  limit and were cut off. The app would have shown an empty comparison without saying why. The limit is now higher,
  the answer's lists are capped, and a cut-off answer is reported so a person can compare by hand. Second, the claim
  check now accepts figures written as words ("three" for 3) and quotes taken from the headline.
* **One event is not enough to rank the 4B models.** Their difference here (0 against 2 wrong flags) could be
  chance. It is consistent with the fictional set, where Qwen3 4B Instruct 2507 also did slightly better at
  comparing.

## What the results show

1. **On tidy fictional articles, every Claude model scored full marks.** That set is too easy to separate Haiku,
   Sonnet and Opus at low effort. On the live event, Claude Haiku, the smallest Claude model tested, was as accurate
   as Claude Sonnet. Claude Opus was not run on the live event.
2. **Qwen3 0.6B and Gemma 3 1B are not suitable.** They changed many quotes and added figures that were not in the
   article, even on the tidy set. The schema made their JSON valid but did not stop them inventing.
3. **Qwen3 1.7B passed the tidy set but failed on real news.** With the schema it found about nine in ten key claims
   on the fictional articles. On the live event it misread facts in both reading runs and flagged outlets wrongly in three of four comparing
   runs. It is
   not recommended for Stage 1.
4. **The weakest open model that kept quality was Qwen3 4B Instruct 2507.** It was accurate in both tests and
   flagged no outlet wrongly on the live event. Its weakness is that it misses some real differences and lists some
   false ones. A person should still review its comparisons.
5. **The schema matters for mid-size models.** Without it, Qwen3 1.7B wrote broken JSON for three of nine fictional
   articles. With it, all nine were valid.
6. **The checks catch real mistakes, but not all of them.** The quote check caught a joined quote, reported speech
   turned into a direct quote, and a reversed accusation. It cannot catch a wrong summary that contains no figure or
   quote, such as the misread CBS claim.

## Safeguards added because of these tests

* A flag raised by a model is shown at once as "to review". It counts in the outlet's profile only after a person
  keeps it. Nothing is hidden: every flag stays visible with every outlet's version.
* An outlet is flagged only on a point where it gave its own version, and never when it is one against one.
* A claim marked "check" is left out of the automatic comparison.
* A comparison that comes back cut off or incomplete is reported, not shown as empty.

## Default models chosen

| Task | Default | Reason |
|---|---|---|
| Stage 1: list claims | Qwen3 4B Instruct 2507 (built in) | Weakest open model that read the live articles accurately |
| Stage 1: compare outlets | Qwen3 4B Instruct 2507 (built in) | The only open model with no wrong flags on the live event |
| Stage 1: choose searches | Qwen3 4B Instruct 2507 (built in) | Not scored (there is no single right answer) |
| Stage 2: read a post | Qwen3-VL 4B (built in) | Posts can include screenshots, and this model can see pictures |
| Stage 2: write the brief | Qwen3-VL 4B (built in) | Not scored in this test |

Each task can be changed in Settings. For the most reliable comparisons, Claude Haiku (with an Anthropic key) was
the weakest model that got the live event fully right. Qwen3 4B Instruct 2507 is about 2.5 GB to download once.
Settings has a Download button for it.

## Limits

* The fictional set is small: nine articles, three comparisons and six posts. It was written for this test and is
  tidier than real reporting.
* The live test is one event read by each model, plus three single articles. The right answers are my reading, not
  an independent panel's.
* "Choose searches" and "write the brief" were not scored for any model.
* Each model was run once, except Qwen3 1.7B on the live event (two reading runs and four comparing runs). Speeds are from a computer with no
  graphics card; a Mac with an Apple chip is likely to be faster, but I did not measure it.
* Gemma 3 1B was not tested with the schema or on Stage 2 reading, because it had already changed too many quotes.
* The comparison prompt was tightened after the fictional runs ("a conflict is two or more versions of the same
  point"). The live comparisons used the new prompt. Qwen3 4B Instruct 2507's three
  fictional comparisons were run again with the new prompt and gave the same scores; the other models' fictional
  comparisons were not re-run.

## How to run the test again

```bash
python -m v2.eval.evaluate tasks --out tasks
```

```bash
python -m v2.eval.evaluate local --url http://127.0.0.1:8080/v1 --name my-model --out results/my-model.json --schema
```

```bash
python -m v2.eval.evaluate score results/*.json
```

The first command writes each task's exact prompt to its own file in the folder "tasks", so it can be given to
any model by hand. The second runs a
model served by llama-server (add `--no-think` for Qwen3 models that think by default, and `--live live.json` to
add live articles). The third prints the tables above.
