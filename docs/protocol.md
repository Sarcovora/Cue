# Shell and engine protocol

The desktop app (the "shell", Rust, `app/`) runs the engine (Python, `cue/`) as a separate
process and talks to it only through what this page describes. A future engine written in another
language must honour the same contract, so the shell never needs to know which one it runs.

## Launch

```
<engine> --asr pcm --watch-parent --token-stdin --quit-token-stdin --host 127.0.0.1 --port 0
```

- `--port 0`: the engine picks a free local port itself, binds it at once (before loading any
  model, so the port is never left unreserved) and reports it in the ready line.
- `--token-stdin`: the first line the shell writes to the engine's stdin is the token, a random
  secret made for this launch (32 hex characters). It is not passed in argv, where other local
  users could read it. An empty first line stops the engine. (`--token <TOKEN>` still exists for
  the command line.)
- `--quit-token-stdin`: the second line on stdin is the quit token, another random secret made for
  this launch, independent of the first (32 hex characters). It allows [the cleanup at
  quit](#quitting-post-apiquit-cleanup) and nothing else. The engine stops with an error, before
  opening its port, unless `--token-stdin`, `--watch-parent`, `--asr pcm` and a loopback `--host`
  are given too. It also stops if the line is empty or the same as the first, or if stdin ends
  before the line arrives. A line that is merely late is not an error: the engine waits for it, with no time
  limit and its port still closed, for as long as stdin stays open. Without this flag
  nothing reads a second line and the cleanup is always refused. There is no way to pass this
  token in argv or `config.toml`.
- `--model <ID>` (optional, added at the end): the translation model chosen in Settings > Display. Left out
  when none was chosen; an id the engine does not know is ignored and its own default is used.
- In development `<engine>` is `.venv/bin/python -m cue.server` (Windows:
  `.venv\Scripts\python.exe -m cue.server`), run from the repository root. The environment variable
  `CUE_ENGINE_CMD` overrides it.
- `--watch-parent`: after the token lines the shell holds the engine's stdin open and writes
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
| `scripture` | `ref` (e.g. `Romans 8:2`), `id`, `url` (publisher's page), `near` (chapter URLs either side), `zh: {text, hans}`, `verse?` (only if local verse text is installed). Ambiguous speech also supplies `alternatives` (ranked reference keys excluding the default) and `choices` (matching `{ref, url, near, zh}` objects in order). Show the default immediately. A choice is local to the reader, not a new spoken citation. |
| `scripture_clear` | No fields. The final transcript withdrew a provisional citation and there is no earlier passage to restore. Clear the scripture panel, not the transcript. A reconnect snapshot with `scripture: null` also means no passage is active. |
| `scripture_preload` | `urls` (chapters to load before they are cited) |
| `clear` | (none) |

A later `scripture` event can refine a chapter to a verse or restore a previous passage after a
correction. Do not deduplicate by segment ID alone. On reconnect, preserve manual navigation if the
latest citation is unchanged. A missing `scripture` field is not an explicit null. Desktop offline
chapters and notes come from the native reader, not the WebSocket `verse` field. Speech timing
used to resolve references stays inside the engine.

## Translation model

- `GET /api/model`: `{model, choices: [{id, name, pull, installed}]}`. `pull` is the Ollama model to
  download when `installed` is false. `model` is null and `choices` empty for a translator without a choice.
- `POST /api/model` with `{model}`: loads that model, then switches to it, and answers `{model}` when it is in
  use (a few seconds, longer for a large one). Phrases go to the current model until then. 400 for
  an unknown model, 502 if it cannot be loaded; both leave the current model in place. The engine
  does not remember the choice: the shell saves it and passes `--model` at the next launch.

## Quitting: `POST /api/quit-cleanup`

On a normal exit only, the shell may ask the engine to take the translation model out of Ollama's
memory before it stops the engine. This is not for the end of a meeting: work under way is
cancelled and the engine translates nothing afterwards.

- No body. Both headers are required: `X-Cue-Token: <TOKEN>` and `X-Cue-Quit-Token: <QUIT TOKEN>`.
  Neither counts in the address (`?token=`).
- If a model switch is under way, it is stopped (its request answers 502) and the model it had begun to
  load is taken out of memory too, at the same time as the current one. A switch still waiting its
  turn never starts, and nothing is downloaded or made at quit.
- 200 `{"unloaded": true}`: Ollama confirmed it for every model concerned. A new model that has not
  answered yet is first looked up in Ollama's list of loaded models; if it is not there, there is
  nothing to give back. 503 `{"unloaded": false}`: at least one was not confirmed (the others may
  still have been unloaded), or there was nothing Cue may unload (another translator, a model Cue
  did not use, an Ollama on another computer). The engine answers within a second. The cleanup runs once: asking again
  returns the same result, and it goes on if the caller leaves. The shell quits either way.
- 403 and nothing changes: a missing or wrong header, a caller on another computer, an engine
  whose audio is not `pcm`, or one launched without `--quit-token-stdin`.
- `admin_token` in `config.toml` is neither needed nor enough here. The quit token opens no other
  endpoint; those keep their own admin check.
- The shell sends the quit token only in this request, never to a window or a log. The engine
  does not log or return it, and cross-origin rules do not let a web page send it.

## Other HTTP

The existing `/api/*` endpoints (state, profile, context glossary, session, speech corrections,
prompt preview) keep their current shapes; see `cue/server.py`.
