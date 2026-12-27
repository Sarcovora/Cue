# Where the time goes, and what makes it shorter (2026-12-26)

Measured on the development Mac (M2 Max, 32 GB), sample text and synthetic speech.

| Part of the delay, one phrase | Time |
|---|---|
| Waiting for enough words (Balanced) | about 1,200 ms |
| Translation (Gemma 4 E4B, ~6-word phrase) | about 240 ms, half of it reading the prompt |
| Speech recognition, per 560 ms chunk | 67 ms on 2 threads, 48 ms on 4 |
| Cue's own Python, per speech update | 0.08 ms (0.21 before) |

- **Cue's own code** (`python -m cue.tools flame`): most of it was Bible reference patterns run on speech
  without any number. They are skipped now; same results on about 20,000 texts, old code against new.
  Further work here cannot be felt.
- **Recognizer threads**: 1 / 2 / 3 / 4 / 6 threads took 104 / 67 / 54 / 48 / 48 ms per chunk with identical
  text. Four use about two thirds more CPU than two. The shipped default stays 2; set `asr_threads`.
- **Drafting off** (`cue-gemma4-e4b`): on Ollama 0.35.1 whole phrases took 646 ms against 974 ms (one run
  each). After Ollama updated to 0.40.25: 496 and 480 ms against 488 and 498 ms, so no difference
  through Cue, and about 10% faster generation in a direct test. It has not been slower.
- **Natural pace**: about 0.4 s more waiting than Balanced (1.6 s against 1.2 s per word on average) for
  pieces that make sense alone. Judged only by Claude so far, on written passages.

Not tried: arranging the prompt so Ollama can reuse more of it between phrases. Reading the prompt
takes about 120 ms per phrase, so that is the most it could save.
