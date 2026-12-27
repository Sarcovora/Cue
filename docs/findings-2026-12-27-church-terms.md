# Church terms and pace, checked without an interpreter (2026-12-27)

Evan asked for this to be settled from the Chinese footnotes, without waiting for interpreters.

**Method.** For each English term, the verses whose English note uses it (6,719 verses have notes in both languages), and
how often the Chinese note on the same verse has a given wording. The notes stay on the machine; only term pairs are
committed. Scripts: `packs/user/experiments/2026-12-27-terms/` (conc.py, audit.py, vet.py).

**Shipped terms that were wrong:** organic 有機的 -> 生機的 (0 of 36 had the old wording), the Lord's table 主的桌子 -> 主的筵席
(0 of 11), glorification 榮化 -> 得榮 (1 of 50). "Our spirit" was sent as 人的靈; it now has its own entry, 我們的靈.

**Added:** terms Cue got wrong on the test messages (recovery_terms.yaml, last section) and terms picked by hand
from the footnote suggestions (packs/base/footnote_terms.yaml). 551 of the 1,417 suggestions passed the verse check, but many
are fragments of sentences, so they were not added in bulk. Entries with little evidence are `review: true`;
`discretion` 明辨 is not in the notes at all and is a plain dictionary choice.

**Result, Natural pace, quick runs:** 35 of 110 sentences changed on the first pass. Fixed: revere (was 敬拜, worship), discretion (was
審判, judgment), terminate, germinate, natural man, person, positive and negative side, mind. A second pass fixed fellowship (團契 ->
交通), meetings (召會 -> 聚會), processed and all-inclusive, and undid one regression ("to revere God is to fear God" said 敬畏 twice).
Time per phrase on the held-out messages: 0.29 s before, 0.31 s after.

**Balanced or Natural:** Claude rated 81 sentences blind (random order, cut marks removed): Natural better 35, Balanced 12, same 34.
One rater, who is not a native speaker or an interpreter, and quick runs.

**Still wrong:** sentences broken where Chinese needs another word order ("a life of both divinity and humanity"), a person taken
for the Lord ("he calls me now" -> 呼召), "call" on the phone, "ethical mind" -> 心. More glossary will not fix the first two.

**Simplified Chinese costs nothing:** the model writes only Traditional; the conversion takes about 0.001 ms.
