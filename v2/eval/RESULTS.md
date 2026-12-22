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

## What the results show

1. **The Claude models all scored full marks.** The test set is too easy to separate Haiku, Sonnet and Opus at low
   effort. The useful finding is that Claude Haiku, the smallest Claude model tested, did every Stage 1 task
   without error, including the three live articles.
2. **Qwen3 1.7B with the schema is the weakest model that kept quality.** It found about nine in ten key claims,
   invented no figures and changed no quotes on the test articles. It found every planted conflict and named the
   right outlier. With the app's rule 1 it flagged no outlet wrongly. Its main loss is that it lists few points
   that only one outlet reported (about one in five, against all of them for Claude).
3. **Below that size, quality drops too far.** Qwen3 0.6B and Gemma 3 1B changed many quotes, put in figures
   that were not in the article, and missed outliers. The schema made their JSON valid but did not stop them
   inventing. These models are not suitable for Stage 1.
4. **The schema matters most for mid-size models.** Without it, Qwen3 1.7B wrote broken JSON for three of the
   nine articles (quotation marks inside its answers). With it, all nine were valid, and the share of key claims
   found rose from about 0.59 to 0.91.
5. **The 4B models come closest to Claude Haiku on this set.** Qwen3 4B Instruct 2507 and Qwen3-VL 4B (the model
   Othello v1 already downloads) found almost every key claim. Qwen3 4B Instruct 2507 also found most
   single-outlet points. On this computer both were about three to four times slower than Qwen3 1.7B.
6. **The checks catch real mistakes.** The quotes still marked "not word for word" were genuine errors. One model
   joined two parts of a quote and dropped the words between them. Another turned reported speech ("she said she
   had never seen the water so high") into a direct quote that the article does not contain.

## Default models chosen

| Task | Default | Reason |
|---|---|---|
| Stage 1: list claims | Qwen3 1.7B (built in) | Weakest model that kept quality |
| Stage 1: compare outlets | Qwen3 1.7B (built in) | Finds conflicts and outliers; misses some single-outlet points |
| Stage 1: choose searches | Qwen3 1.7B (built in) | Not scored (there is no single right answer) |
| Stage 2: read a post | Qwen3-VL 4B (built in) | Posts can include screenshots, and this model can see pictures |
| Stage 2: write the brief | Qwen3-VL 4B (built in) | Not scored in this test |

Each task can be changed in Settings. A person who wants more single-outlet points can choose Qwen3 4B Instruct
2507 for "compare outlets", or a Claude model through an API key. Both open models are in the built-in list with
pinned file checksums, and Settings has a Download button for each.

## Limits

* The test set is small: nine articles, three comparisons, six posts and three live articles.
* The fictional articles were written for this test. Real reporting is often less tidy, so real scores may be lower.
* The live check counts only figures and quotes that are not in the article. It does not measure how many key
  claims were missed, because the live articles have no hand labels.
* "Choose searches" and "write the brief" were not scored for any model.
* Each model was run once. Speeds are from a computer with no graphics card.
* Gemma 3 1B was not tested with the schema or on Stage 2 reading, because it had already changed too many quotes.
* Qwen3-VL 4B was not run on the live articles, to save time; it ran last and is the slowest model tested.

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
