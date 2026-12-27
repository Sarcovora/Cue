# Better live translation: whole sentences, and no lost words (2026-12-27)

Measured on the development Mac (M2 Max, 32 GB), `cue-gemma4-e4b`, Ollama 0.40, 150 words a minute. All judging
was done by Claude and by an automatic metric; no interpreter has seen it yet, and there was no recording of
a real meeting to test on.

## 1. The recognizer lost words every 30 seconds (all paces, fixed)

Cue ended every utterance by restarting the recognizer: after a 1.2 s pause, and every 30 s of continuous
speech. A restart loses what has been heard but not yet reported, and often the first word after it.

| Synthetic speech | Words lost before | Now |
|---|---|---|
| 4 minutes without pauses, 939 words | 27, about 3 at every cut | 0 |
| 45 sentences with 1.7 s pauses, 632 words | 8 | 0 |

Utterances are now cut out of one running recognition. It restarts only in a pause, every 10 minutes, and starts with
0.6 s of silence. A chunk takes as long after 4 minutes as at the start.

## 2. The Flowing paces (`flow`, `flow-fast`)

A phrase translated alone cannot be put right when the rest of the sentence arrives. Now the whole sentence so far is
translated again at every recognizer update, forced to begin with the Chinese already shown, and more is shown
only where 3 updates in a row agree (`flow`) or 2 (`flow-fast`). Shown text never changes.

Six held-out messages (76 sentences; three never translated before), in real time through the engine:

| Pace | Estimated errors | Behind the speaker | Wrong or broken, blind reading |
|---|---|---|---|
| Balanced (the default until 2026-12-27) | 2.86 | 1.80 s | 19 of 36 |
| Natural | 2.38 | 1.79 s | 10 of 36 |
| Flowing fast | 2.06 | 1.41 s | 6 of 36 |
| Flowing | 1.84 | 1.96 s | 2 of 36 |

Errors: MetricX-24 (hybrid, large), without references, 0 is perfect and 25 the worst. Flowing against Natural: -0.54
(95% interval -0.81 to -0.24). Flowing fast against Natural: -0.32 (-0.60 to -0.06). The delay includes 0.2 s for the
microphone and recognizer.

With synthetic speech through the real recognizer the difference looks larger, because missing full stops hurt
short phrases more. A sentence that never ends is split at the next comma after 30 words.

The method needs Ollama and one of the models in Settings; with others, these paces behave like Natural.

## 3. Church terms

14 more terms were checked in the publisher's Chinese notes and added: abide 住在 (安住 never occurs), corporate 團體的,
wrought into 作到……裡面, conformed to 模成, natural 天然的, doctrine 道理, ministry 職事 and others. Read before and after: every
sentence they touch improved or stayed the same. The metric does not notice (it does not know church wording).

## What was tried and not kept (163 development sentences)

| Idea | Errors | Delay | |
|---|---|---|---|
| **3 updates agree** | 1.80 | 1.88 s | Flowing |
| **2 agree** | 2.06 | 1.27 s | Flowing fast |
| Whole finished sentences only | 1.66 | 4.82 s | the ceiling for this model |
| Gemma 4 26B, 3 agree | 1.64 | 2.29 s | works with Settings > Large; 18 GB |
| Gemma 4 26B, 2 agree | 1.77 | 1.57 s | as good as Flowing and 0.3 s sooner; 18 GB |
| Guessing 3 continuations, keeping what agrees | 1.79 | 3.54 s | no better, 1.7 s per update |
| Showing only what the model is sure of | 1.79 to 1.94 | 2.3 to 3.3 s | slower for the same quality |
| Showing whole clauses | 1.80 | 2.04 s | no better |
| 0, 1 or 6 previous sentences instead of 3 | 1.79 to 1.83 | same | no difference |
| Four other prompts, with or without examples | 1.79 to 1.85 | same | no difference; the one with natural word order is used |
| Half-spoken words left in | 1.83 | same | harmless |
| Traditional only, no Simplified | | 0.001 ms | nothing to gain |

The delays in this table do not include the 0.2 s.

## Is there more to gain?

Not measurably from the method. On 40 random sentences the metric gave Flowing 2.40 and Claude's own careful, unhurried
translation 2.24, a difference within the noise (-0.16 to +0.51); Natural got 3.18 and Balanced 3.32. What is left needs
something this setup cannot give: a larger model, real recordings (accents, hall noise, misheard words), and
interpreters pointing out wording that is correct but not how the saints speak.

Known faults: full stops the recognizer misses run two sentences together; the start of a sentence sometimes
commits before a later description is known; `the wonderful, marvelous` lists get a 那 before each word.

## Sources

- AlignAtt4LLM (Gemma 4 E4B for simultaneous translation): <https://arxiv.org/abs/2606.03967>
- MLLP-VRAIN, IWSLT: <https://arxiv.org/abs/2606.17255>
- SnakeTranslate: <https://arxiv.org/abs/2611.28055>
- Simultaneous translation with LLMs: <https://arxiv.org/abs/2402.10552>, <https://arxiv.org/abs/2504.09570>
