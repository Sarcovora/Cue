# Findings: ASR recovery of Recovery terms, and a custom Ollama Modelfile (2026-12-19)

Measured before building anything. Synthetic audio only (macOS `say`, voices Samantha and
Daniel, 40 sermon-style sentences dense with glossary terms, 1 s of silence before each clip);
real hall audio is the real test. Timings were taken while the footnote-terms run used Gemma,
so treat them as relative.

## A. ASR term recovery

| decoding (Nemotron 0.6B int8, 2 threads) | WER | glossary terms heard | worst chunk |
|---|---|---|---|
| greedy_search (today) | 1.5% | 199/206 | 109 ms |
| modified_beam_search, 4 paths | 1.5% | 199/206 | 334 ms |
| beam + hotwords (glossary English, score 1.5) | 1.5% | 199/206 | 252 ms |
| beam + hotwords (score 3.0) | 1.5% | 199/206 | 327 ms |

- Hotword biasing works mechanically (it changed one output) but fixed none of the misses and
  makes each chunk 2 to 3 times slower. **No.** (Needs `modeling_unit="bpe"`, a `bpe.vocab`
  made from tokens.txt, and lower-case hotwords; worth one retry on real audio, not now.)
- Generic fuzzy post-correction (difflib over 1 to 4 word windows against glossary English):
  85 to 189 false fixes on correct text ("prayed" -> "pray-read", "community" -> "new
  community") and it still missed the real errors. **No.** A wrong correction is worse than none.
- What the recognizer actually missed: "Watchman Nee" (Watchmani, Watchman Nay, Watchman knee),
  "Triune God is" (Triune Goddess), "oneness" (one is). Exact phrase fixes handle these with no
  false fixes: added to packs/base/asr_fixes.txt.
- Recommendation: keep exact `asr_fixes`, grow it from real meeting audio. The useful next step
  is roadmap item 3: flag low-confidence words (sherpa's per-token probabilities) so misheard
  terms are easy to find and add as fixes.

## B. Custom Ollama Modelfile

Built `cue-gemma` (FROM gemma4:e4b, SYSTEM = Cue's standing prompt, 3,464 characters,
temperature 0) and compared it with today's setup on 12 sermon phrases, streaming, reasoning
off, same user messages, two rounds each, first two phrases of a round left out as warm-up.

| setup | first token p50 | max |
|---|---|---|
| today: gemma4:e4b + Cue's system message | 375 / 390 ms | 577 / 616 ms |
| cue-gemma, no system message sent | 407 / 403 ms | 640 / 618 ms |

- **System prompt override:** a system message in the request REPLACES the Modelfile's SYSTEM
  (checked with a probe model: BANANA in the Modelfile, APPLE in the request -> APPLE). So the
  Modelfile prompt only applies if Cue stops sending its own.
- **Prefix caching:** Ollama already reuses the cached prefix when Cue's system prompt is the same
  each time, so baking it in saves nothing (no measurable difference, within noise).
- **Quality:** 12/12 outputs identical (same weights, same text).
- **Costs:** the standing prompt changes when the glossary's always-on terms or the style change
  in the app, which would mean rebuilding the model; a second model name can make Ollama keep
  two copies in memory; the planned llama.cpp backend (plan 3) has no Modelfiles.
- **Recommendation: no.** Keep the cached standing prompt and the per-phrase glossary hits.
