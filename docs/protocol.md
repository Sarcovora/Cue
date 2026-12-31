# Shell and engine protocol

The desktop app (the "shell", Rust, `app/`) runs the engine (Python, `cue/`) as a separate
process and talks to it only through what this page describes. A future engine written in another
language must honour the same contract, so the shell never needs to know which one it runs.

## Launch

```
<engine> --asr pcm --watch-parent --token-stdin --host 127.0.0.1 --port 0
```

- `--port 0`: the engine picks a free local port itself, binds it at once (before loading any
  model, so the port is never left unreserved) and reports it in the ready line.
- `--token-stdin`: the first line the shell writes to the engine's stdin is the token, a random
  secret made for this launch (32 hex characters). It is not passed in argv, where other local
  users could read it. An empty first line stops the engine. (`--token <TOKEN>` still exists for
  the command line.)
- `--model <ID>` (optional, added at the end): the translation model chosen in Settings > Display. Left out
  when none was chosen; an id the engine does not know is ignored and its own default is used.
- In development `<engine>` is `.venv/bin/python -m cue.server` (Windows:
  `.venv\Scripts\python.exe -m cue.server`), run from the repository root. The environment variable
  `CUE_ENGINE_CMD` overrides it.
- `--watch-parent`: after the token line the shell holds the engine's stdin open and writes
  nothing more. When the shell ends for any reason, including a crash, the pipe closes and the
  engine exits at once, so it never keeps a model in memory on its own.
- Stdout: the ready line, plus log lines, which the shell passes through to its own log. Always UTF-8, on Windows too.

## Ready

When the translation model is warmed up and the audio source is listening, the engine prints one
line to stdout and flushes it:

```
CUE_ENGINE_READY {"port": 51234, "version": "0.1.0"}
```

If the audio source cannot start (for example the speech model is missing), the engine does not
print the line; it fails startup and exits, so the shell never shows "listening" for an engine
that cannot hear. `port` is the port the engine bound; it already accepts connections when the
line is printed. The shell waits up to 180 s for it (a first model load can take 20 s or more), then
connects. If the engine exits, the shell starts it again, unless it has already stopped twice in
the last 5 minutes: then it reports a failure with the reason, and the user can restart it.

## Token

With a token set, every HTTP request and WebSocket must carry it, either as `?token=<TOKEN>` or as
the header `X-Cue-Token: <TOKEN>`. Without it, HTTP answers 403 and a WebSocket is closed with
code 4403. When no token is given at launch (the command-line server), nothing is required.

## Audio: `WS /audio`

The shell streams the meeting microphone feed after its own gain and noise gate:

- binary messages only; each is 16 kHz, mono, 32-bit float, little-endian samples;
- any whole number of samples per message (the shell sends 320 samples = 20 ms, to keep lag low);
- a message whose byte length is not a multiple of 4 is ignored;
- audio received while the engine's source is not `pcm` is dropped;
- silence produced by the noise gate is sent as zeros, so the recognizer still sees the pause.

The engine never writes this audio anywhere.

## Events: `WS /ws`

JSON messages from the engine to the window. Fields as they exist today:

| type | fields |
|---|---|
| `hello` | `targets` (list of language codes), `profile`, `source` |
| `snapshot` | `segments` (each `{id, src, out: {<target>: {text, hans?, done, error?}}}`), `partial`, `scripture` (last scripture event or null) |
| `segment` | `id`, `src` (the English phrase that was committed) |
| `delta` | `id`, `target`, `text` (translation so far), `done`, `hans` (Simplified, for `zh`), `error?`, `src?` (paces `flow`, `flow-fast`: the line's English so far; both only ever grow) |
| `partial` | `text` (what is being heard right now, not yet committed) |
| `scripture` | `ref` (e.g. `Romans 8:2`), `id`, `url` (publisher's page), `near` (chapter URLs either side), `zh: {text, hans}`, `verse?` (only if local verse text is installed) |
| `scripture_preload` | `urls` (chapters to load before they are cited) |
| `clear` | (none) |

## Translation model

- `GET /api/model`: `{model, choices: [{id, name, pull, installed}]}`. `pull` is the Ollama model to
  download when `installed` is false. `model` is null and `choices` empty for a translator without a choice.
- `POST /api/model` with `{model}`: loads that model, then switches to it, and answers `{model}` when it is in
  use (a few seconds, longer for a large one). Phrases go to the current model until then. 400 for
  an unknown model, 502 if it cannot be loaded; both leave the current model in place. The engine
  does not remember the choice: the shell saves it and passes `--model` at the next launch.

## Other HTTP

The existing `/api/*` endpoints (state, profile, context glossary, session, speech corrections,
prompt preview) keep their current shapes; see `cue/server.py`.
