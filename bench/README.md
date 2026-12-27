# Translation testbench

Feeds written messages through Cue's real chunking, prompt, glossary and model, and shows how fast and
how good the Chinese is. Speech recognition is assumed perfect. A developer tool: the app never uses it.
Run it from the repository root, with Ollama running.

```bash
python -m bench check                                   # the messages, and any quoted verses in them
python -m bench run --quick --pace balanced natural     # a first look, under a minute per pace
python -m bench run --pace balanced natural --repeat 3  # real time: for speed, and for decisions
python -m bench run --quick --model gemma4:26b          # another model
python -m bench report RESULTS                          # write a report again
python -m bench sheet A.json B.json                     # blind sheet for an interpreter
python -m bench score SHEET_FOLDER answers.json         # their answers, with the key
```

Paces are the app's (`fast`, `balanced`, `natural`, `flow-fast`, `flow`, `accurate`; judge the speed of the flow
paces on live runs only) plus `sentence`: whole sentences, far too
slow for a meeting. The difference between it and a real pace is what the chunking costs; what is still wrong
with whole sentences is the model or the glossary.

## Adding a message

Make a folder in `packs/user/bench/messages/` (never committed) with:

- `en.txt`: the English. A blank line is a long pause, `[pause 0.8]` a short one, `#` starts a comment line.
- `zh.txt` (optional): the published Chinese, with the same paragraphs. The rater can open it; nothing is
  scored against it, because published text is often edited or freely worded.
- `terms.txt` (optional): this meeting's terms, one per line, `English = 中文`.
- `message.toml` (optional): `held_out = true` keeps it out of normal runs, for final decisions
  (`--held-out`). `quotes_checked = true` if a quotation that was refused is not a Bible verse.

**No Recovery Version text.** It is copyrighted and must not be stored, not even for tests: cut each quoted
verse down to its reference. A run refuses long quotations next to a reference, but it cannot see a verse that is
not in quotation marks, so look yourself. Spoken messages suit this better than books or outlines.

`bench/samples/` holds messages written for the bench. `coal` and `dry-season` were used to design the
Natural pace, so they are not a fair test of it.

## What the results mean

- Results are saved in `packs/user/bench/results/`, with the commit, glossary, model and Ollama version.
- **Quick runs** wait for every translation, so each phrase sees the finished one before it. In a **live run** it
  may see half of it, as in the app. The cuts are the same in both.
- **Wait for words**: from a word being spoken to its phrase being sent, averaged. The other times start there.
- **Warnings** are places to read, not a score. Wrong meaning usually gives no warning.
- Every message starts without the last meeting's title, notes and terms, and with the app's default settings, not
  `config.toml`. Speech corrections of your own (`packs/user/asr_fixes.txt`) are left out.
- Decide on the interpreter's sheet, on several messages agreeing, not on one or two sentences.

## Later

A local model as judge, if rating by hand takes too long; and messages with a misheard word or two.
