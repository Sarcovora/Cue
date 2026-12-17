# Shell and engine protocol

The desktop app (the "shell", Rust, `app/`) runs the engine (Python, `cue/`) as a separate
process and talks to it only through what this page describes. A future engine written in another
language must honour the same contract, so the shell never needs to know which one it runs.

## Launch

```
<engine> --asr pcm --watch-parent --host 127.0.0.1 --port <PORT> --token <TOKEN>
```

- `PORT`: a free local port the shell picked for this launch.
- `TOKEN`: a random secret the shell made for this launch (32 hex characters).
- In development `<engine>` is `.venv/bin/python -m cue.server` (Windows:
  `.venv\Scripts\python.exe -m cue.server`), run from the repository root. The environment variable
  `CUE_ENGINE_CMD` overrides it.
- `--watch-parent`: the shell holds the engine's stdin open and never writes to it. When the shell
  ends for any reason, including a crash, the pipe closes and the engine exits at once, so it never
  keeps a model in memory on its own.
- Stdout: the ready line, plus log lines, which the shell passes through to its own log.

## Ready

When the translation model is warmed up and the audio source is listening, the engine prints one
line to stdout and flushes it:

```
CUE_ENGINE_READY {"port": 51234, "version": "0.1.0"}
```

If the audio source cannot start (for example the speech model is missing), the engine does not
print the line; it fails startup and exits, so the shell never shows "listening" for an engine
that cannot hear. The shell waits up to 180 s for it (a first model load can take 20 s or more), then connects.
If the engine exits, the shell restarts it once with a new port; a second exit is reported as a
failure.

## Token

With a token set, every HTTP request and WebSocket must carry it, either as `?token=<TOKEN>` or as
the header `X-Cue-Token: <TOKEN>`. Without it, HTTP answers 403 and a WebSocket is closed with
code 4403. When no token is given at launch (the command-line server), nothing is required.

## Audio: `WS /audio`

The shell streams the meeting microphone feed after its own gain and noise gate:

- binary messages only; each is 16 kHz, mono, 32-bit float, little-endian samples;
- any whole number of samples per message (the shell sends 1600 samples = 100 ms);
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
| `delta` | `id`, `target`, `text` (translation so far), `done`, `hans` (Simplified, for `zh`), `error?` |
| `partial` | `text` (what is being heard right now, not yet committed) |
| `scripture` | `ref` (e.g. `Romans 8:2`), `id`, `url` (publisher's page), `near` (chapter URLs either side), `zh: {text, hans}`, `verse?` (only if local verse text is installed) |
| `scripture_preload` | `urls` (chapters to load before they are cited) |
| `clear` | (none) |

## Other HTTP

The existing `/api/*` endpoints (state, profile, context glossary, session, speech corrections,
prompt preview) keep their current shapes; see `cue/server.py`.
