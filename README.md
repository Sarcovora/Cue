# Cue

A live helper for church interpreters. It listens to the hall microphones, transcribes the English
speaker as they talk, and shows a running Chinese (or Spanish) translation on the interpreter's
screen, so one interpreter per language can read it aloud and correct it on the fly.

Everything runs on one computer. No internet connection or API key is needed for transcription or
translation.

Cue was made for churches in the Lord's recovery (Recovery Version Bible, ministry of Watchman Nee
and Witness Lee), and its glossary reflects that. It is a prompter for a human interpreter, not an
automatic interpreter: a person always speaks the output.

> **Status: early.** Used so far on one Apple Silicon Mac with English to Chinese. Windows, Spanish
> and real-meeting accuracy are not yet proven. Feedback from interpreters is very welcome.

```
hall mic ─► Nemotron streaming ASR ─► segmenter ─► local translator (with church context) ─► interpreter screens
             (local, CPU)              (latency      (Gemma 4 via Ollama)                      (browser; 繁體 / 简体
                                        profiles)                                                toggle per screen)
```

* **Speech recognition** runs locally: NVIDIA Nemotron Speech Streaming (0.6B, English) as an ONNX
  model through sherpa-onnx, on the CPU. About 0.13x real time on an M2 Max (2 threads).
* **Translation** runs locally: Gemma 4 E4B through Ollama, streamed word by word. About 0.3 s to
  the first Chinese characters and under 1 s per phrase on an M2 Max. Any OpenAI-compatible local
  server works (Ollama, LM Studio, llama.cpp, mlx-lm).
* **Context**: a starter glossary for the Lord's recovery (召會, 神的經綸, 禱讀, 申言, Recovery
  Version book names, Watchman Nee / Witness Lee titles…), per-meeting notes, quick terms, and
  corrections for words the recognizer mishears. Everything can be edited at `/context`.
* **Scripture**: references are detected however they are said ("Romans 8:2", "chapter eight of
  Romans, verse two", "verse 2 of Romans 8", "Paul says in chapter 8…", or a follow-up like "verse
  6" once a passage is open). They appear on screen at once as 羅馬書 8:2, are fed to the
  translator as 羅馬書八章二節, and open in the 經文 sidebar (see below).
* **Traditional and Simplified**: the translator writes Taiwan Traditional; Simplified is converted
  instantly (OpenCC, Taiwan to mainland phrasing, plus your own overrides). Each interpreter picks
  繁體 or 简体 on their own screen.

## Setup (Mac)

You need Python 3.11, 3.12 or 3.13 (3.14 is too new for some dependencies) and
[Ollama](https://ollama.com).

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e .
python -m cue.tools get-model        # downloads the speech model (about 460 MB) into ./models
ollama pull gemma4:e4b               # the translation model (about 6.6 GB)
cp config.example.toml config.toml
```

## Setup (Windows)

The tests run on Windows for every change, but nobody has used Cue there in a meeting yet: please
report what goes wrong. You need 64-bit Windows 10 or 11, [Python 3.12](https://www.python.org/downloads/)
and [Ollama](https://ollama.com). In PowerShell:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
python -m cue.tools get-model
ollama pull gemma4:e4b
copy config.example.toml config.toml
```

* If PowerShell refuses to run `Activate.ps1`, run
  `Set-ExecutionPolicy -Scope Process RemoteSigned` in that window first.
* The desktop app also needs [Rust](https://rustup.rs), Node.js, and "Desktop development with C++"
  from the [Visual Studio Build Tools](https://visualstudio.microsoft.com/visual-cpp-build-tools/).
  It uses WebView2, which Windows 11 already has.
* No suitable graphics card? Everything except real translation still works with
  `python -m cue.server --asr replay --translator mock`; skip the two model downloads.

## Try it

```bash
# 1. No microphone: replays samples/sermon_en.txt through the real translator
python -m cue.server --asr replay

# 2. No microphone and no translation model: a fake translator, for testing the screens
python -m cue.server --asr replay --translator mock

# 3. Live microphone
python -m cue.tools devices          # find your input; put part of its name in audio_device
python -m cue.server                 # uses config.toml (asr = "sherpa")
```

Open <http://127.0.0.1:8765/> for the interpreter screen and <http://127.0.0.1:8765/context> for
the context editor.

**Microphone permission (Mac):** macOS grants the microphone to the terminal app Cue is started
from (Terminal, iTerm, Ghostty, VS Code…), and asks the first time. If the server says `listening`
but nothing is transcribed, check System Settings → Privacy & Security → Microphone. A denied
microphone gives silence, not an error.

**Microphone permission (Windows):** turn on Settings > Privacy & security > Microphone, including
"Let desktop apps access your microphone".

**Pick the input by name.** Set `audio_device` in `config.toml` to part of the device name (for
example `"MacBook Pro Microphone"`). Following the system default is risky: AirPods or an iPhone
can become the default whenever they connect.

To let interpreters use their own tablets or laptops on the church Wi-Fi, set `host = "0.0.0.0"` and
an `admin_token` in `config.toml`, then open `http://<this computer's IP>:8765/` on each device.

## The interpreter screen

* The translation streams in line by line; the English it came from is shown small underneath
  (toggle with **EN**). The grey line at the bottom is what the recognizer is hearing right now.
* **繁體 / 简体**, **A− / A+** (text size) and **Light / Dark** are per screen and remembered on
  that device.
* The number at the top right is the measured time from a phrase being committed to its first
  translated characters.
* In the desktop app, **Start meeting / End meeting** opens and closes the microphone; Start also
  clears the screen from last time. The round microphone button at the bottom mutes during a
  meeting (for singing or announcements): Cue then hears silence, so the phrase in progress still
  finishes, and the pill reads "Muted".
* **Scripture** (經文 in the browser version) opens the scripture sidebar: the cited passage on the publisher's own site
  (網上聖經恢復本, recoveryversion.com.tw), with the cited verse highlighted, and a list of every
  reference cited in this meeting. Cue copies no verse text; the page comes straight from their site,
  so the sidebar needs internet. Their page takes about 2.5 s to load, so Cue loads chapters ahead
  of time: as soon as a book and chapter are heard (before the verse number), and the chapters
  either side of each cited one.

## Desktop app (in development)

A native app (Tauri, in `app/`) is replacing the browser screen. It starts the engine itself and
captures audio in Rust. To run it from source you also need [Rust](https://rustup.rs) and Node.js:

```bash
cd app
npm install
npx tauri dev          # uses the repository's .venv to run the engine
```

## Useful commands

```bash
python -m cue.tools bench-asr recording.wav     # can this machine keep up? (real-time factor)
python -m cue.tools bench-translate             # translation latency and output on the sample sermon
python -m cue.tools bench-translate --model gemma4:26b   # compare another Ollama model
python -m cue.tools flame            # flame graph: where Cue's own code spends its time
python -m cue.tools transcribe recording.wav --translate   # whole pipeline on a recording
python -m pytest                                   # tests
```

Recording a couple of real meetings (16-bit WAV) and running `transcribe` on them is the best way to
tune the glossary and the speech corrections before going live. You can also set `asr = "wav"` and
`asr_wav = "meeting.wav"` to play a recording through the live screens in real time.

## Latency vs. accuracy

| Profile    | Sends to the translator                          | Feels like                               |
|------------|--------------------------------------------------|------------------------------------------|
| `fast`     | every ~3 words, splits at any comma               | lowest lag, choppier phrasing            |
| `balanced` | every ~6 words, or at a clause/sentence end       | short phrases, more of them wrong         |
| `natural`  | breaks in the sentence, 4 to 10 words             | reads better, ~0.4 s more lag            |
| `flow-fast` | nothing is cut: one growing line per sentence    | quicker and better than `balanced`       |
| `flow`     | the same, but surer before it shows a word        | default; reads best, about as quick as `natural` |
| `accurate` | sentence ends (or ~12 words)                      | best phrasing, roughly 2 s more lag      |

Switch live from the `/context` page. The speech model adds about 0.6 s (it works in 560 ms chunks).

## Translation models

Choose the model in the desktop app under Settings > Display > Translation model. It switches while
Cue runs; for the command line, set `openai_model` in `config.toml`.

| Choice | Ollama model | |
|---|---|---|
| Fast (default) | `cue-gemma4-e4b` | `gemma4:e4b` with drafting off. Cue makes it from `gemma4:e4b` the first time it starts, with no extra download |
| Standard | `gemma4:e4b` | as published; nearly identical translations |
| Large | `gemma4:26b` | about 18 GB of memory, slower; `ollama pull gemma4:26b` first |

The default is **Gemma 4 E4B** (`gemma4:e4b`) with its thinking mode switched off
(`openai_extra = { reasoning_effort = "none" }`). On the sample sermon it matched the much larger
Gemma 4 26B (`gemma4:26b`) on quality and was faster. It follows Cue's standing instructions
(spoken chapter and verse, Taiwan vocabulary, the glossary), which translation-only models such as
Tencent Hy-MT2 could not.

When Cue starts it loads the model into memory, and it keeps it loaded, so a long pause in the
meeting never causes a slow reload.

An optional cloud translator (`translator = "anthropic"`) is still in the code for anyone who wants
it: `pip install -e ".[anthropic]"` and set `ANTHROPIC_API_KEY`.

## Hardware

| | |
|---|---|
| Measured | Apple Silicon Mac, M2 Max, 32 GB: about 8 GB of memory for both models, translation in under 1 s per phrase |
| Likely fine | Any Apple Silicon Mac with 16 GB or more (speed on base chips not yet measured) |
| Windows | Not measured yet. Estimate for live translation: an NVIDIA GPU with 8 GB of video memory at the least, 12 GB or more preferred. Development without real translation needs no GPU |
| Disk | About 8 GB for the two models |
| Audio | A USB audio interface fed from the sound desk is better than a laptop microphone |

## Context

```
packs/base/recovery_terms.yaml    starter glossary (church, truth, practice, exclamations)
packs/base/people_and_works.yaml  people, publications, book titles
packs/base/style.yaml             standing instructions per language
packs/base/asr_fixes.txt          recognizer corrections ("pray, read = pray-read")
packs/user/                       everything edited from /context lives here
```

Each glossary entry has English variants, 繁體, optional 简体 (only if it differs from automatic
conversion), Español, and a note. Entries marked `always` go into every request; the rest are added
only when their English appears in the current phrase, which keeps requests small and fast. Edits
from `/context` are saved to `packs/user/glossary.yaml` and override the base entry with the same id,
so the base pack can be updated later without losing local changes.

**Entries marked `review: true` are a first pass and need checking by a native-speaking saint**,
especially book titles and less common terms. Use the "needs review" filter on `/context`.

The "This service" box takes the message title, speaker, notes, and quick terms
(`English = 中文`). Title, speaker and notes are sent as background with every phrase; quick terms
act like glossary entries and are used only when their English is heard. Changes apply from the
next phrase.

### Recovery Version verse text

Not included, because the text is copyrighted. The 經文 sidebar shows it from the publisher's own
site instead. If the church has permission to keep the text locally, see
`packs/user/scripture/README.md`; verses then also appear inline on the interpreter screen.

## Known limits / next steps

* Tested so far on synthetic speech, the sample sermon and a little live speech from a laptop
  microphone. Real meetings will show which words the recognizer mishears; add them as corrections.
* Translation is phrase by phrase and never revises what is already on screen (by design), so a
  term split across two phrases can come out awkwardly. Glossary entries help, because terms are
  matched across the previous and current phrase.
* Spanish is wired through (`targets = ["zh", "es"]`) but the starter glossary is thinner.
* Planned: a native desktop app for the operator (input choice, gain, noise gate, room
  calibration), a recording light, silence filtering, meeting transcript history with low-confidence
  items flagged, and switching speech and translation models from settings.

## Contributing

Glossary corrections from interpreters are the most valuable help. See
[CONTRIBUTING.md](CONTRIBUTING.md). Please never commit recordings, transcripts or Recovery Version
text.

## Credits and licenses

Cue downloads these at setup; they are not part of this repository and each has its own license:

* Speech recognition: [NVIDIA Nemotron Speech Streaming 0.6B](https://huggingface.co/nvidia/nemotron-speech-streaming-en-0.6b)
  (see its license on that page), converted and run with
  [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) (Apache 2.0).
* Translation: [Gemma 4](https://ai.google.dev/gemma) through [Ollama](https://ollama.com), under the
  Gemma Terms of Use.
* Chinese conversion: [OpenCC](https://github.com/BYVoid/OpenCC) via `opencc-python-reimplemented`.
* Icons in the desktop app: [Lucide](https://lucide.dev) (ISC license). The look follows
  [Handy](https://handy.computer) (MIT).

The Recovery Version text is copyrighted by Living Stream Ministry and is not included. The 經文
sidebar shows the publisher's own website (網上聖經恢復本, recoveryversion.com.tw).

## License

The code is released under the [MIT License](LICENSE). The models Cue downloads and the Recovery
Version text keep their own licenses (see above).
