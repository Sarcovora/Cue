# Offline scripture (Traditional Chinese)

`cue/offline_scripture.py` turns an authorized local export of the Traditional Chinese Recovery
Version into a private, verified folder that the desktop app can read without a network.

The desktop app (Tauri) has an optional reader for that folder. It is off by default and is turned on
separately on each approved device. Importing does not turn it on. Without it, Cue links to the
publisher's site. The tests use made-up text; no scripture text ships with Cue.

## Reading and spoken references

After verifying the local copy, open **Settings → Display**. Enable **Scripture panel** and
**Offline scripture (繁體)**. Wait for the saved choice. A missing or damaged chapter should show a
local error, not open a website. Turning offline mode off restores publisher pages and preloading.
This choice applies to the desktop reader, not the separate browser client or inline verse packs.

- Adjust **Offline scripture size** (16–80 px) independently of translation text. Resizing should
  keep your place. **Show footnotes** starts off. Hover over a raised number or tab to it and
  press Enter or Space. Choose **Inline under each verse** to read notes without opening a popup.
- For the clearest result, say “John chapter twenty one” or “John twenty verse one.” By itself,
  “John twenty one” usually means John 21. With John 20 already open, or a clear pause before
  “one” in aligned speech, Cue can choose John 20:1. Written `21` is not split. Recognition can
  lose the pause or change the words. Use explicit wording when the distinction matters.
- Cue checks chapter and verse bounds. It briefly holds a tentative trailing number such as
  “twenty” (about 450 ms after the phrase commits) to hear a possible “one.” Translation does not
  wait for the panel. The final transcript can correct or withdraw a citation without changing
  committed translation. Repeating a passage after another one brings it back.

## Permission

Do not assume any device, source or use is approved. Neither Cue nor possession of a cache grants
permission. Confirm written authorization from the rights holder or an authorized representative
before processing any content. Local use does not imply permission to redistribute, bundle, publish
or commit the text. Check the scope for each device:

- storage of the full **verse text** on named or counted devices, for the interpreters' use;
- storage and display of **full footnotes**, separately from verses. Neither glossary extraction nor
  permission to use a publisher export authorizes reuse of a different source such as a local cache;
- which edition, for how long, and what to do when permission ends;
- whether backups and copies to a replacement device are allowed.

Keep the permission itself, and the names of people and devices in it, outside this public repository.
The importer cannot check any of this: it does not know which devices are approved, and does not
encrypt or expire the text.

## What to ask for in the export

1. **Verses**: one UTF-8 JSON file (no byte order mark), the same keys as `ScriptureStore`: the
   English book names in `cue/context/books.py`, then `chapter:verse`.

       {"Genesis 1:1": "…", "1 Corinthians 15:45": "…", "Psalms 23:1": "…"}

   All 66 books in Traditional Chinese, one verse per key. No ranges, aliases ("Psalm") or leading
   zeros. Plain text exactly as printed, without HTML or note markers. A line break inside a verse
   is `\n`; other control characters are refused.
2. **Notes** (optional, only if permitted): a separate file, notes in printed order.

       {"Genesis 1:1": ["first note", "second note"], "Psalms 3:0": ["note on the heading"]}

   `Psalms N:0`, with N from 1 to 150, holds the notes on that psalm's heading. Zero is never a verse.
3. **Psalm headings** (optional, only if permitted): a separate UTF-8 JSON object, for example:

       {"Psalms 3:0": "synthetic heading"}

   Use only `Psalms N:0` (1–150, no leading zeros), once per supplied heading, with a nonblank
   string, not a list. Omit absent headings. Heading text and heading notes are independent.
4. **Verse inventory**: how many verses each chapter of *this edition* has, from the publisher or
   counted from the printed edition. Never generate it from the export: it would then agree with any
   gap. The tool cannot tell where the counts came from, so `source` has to say.

       {
         "schema": 1,
         "edition": "name, year and printing",
         "source": "who counted what, and when",
         "verses": {"Genesis": [<last verse of ch. 1>, <last verse of ch. 2>, …], …},
         "omitted": {"Book 1:2": "why this edition does not print that number"}
       }

   `verses` needs all 66 books, with one count per chapter, from 1 to 176. Differences between editions
   go in `omitted`, each with a reason. Cue never guesses versification from another Bible.
5. Also ask how the edition treats bracketed verses, joined verses and notes on omitted verses (see Limits).

## Use

The desktop reader looks only in **`app_config_dir/scripture-zh-Hant`**, where `app_config_dir`
is the directory Tauri resolves for this app and user. Set `APP_CONFIG_DIR` to that actual path
and `INPUT` to the private folder containing the authorized files. These are shell variables for
the examples, not app settings. A successful import elsewhere will not be discovered.

Run each command only after the previous one succeeds. Omit `--notes` or `--headings` and its
argument throughout if that file is unavailable or not authorized.

```sh
DIR="${APP_CONFIG_DIR:?}/scripture-zh-Hant"
V="${INPUT:?}/verses.json"
I="$INPUT/inventory.json"
N="$INPUT/notes.json"
H="$INPUT/headings.json"
python -m cue.offline_scripture check --verses "$V" --inventory "$I" --notes "$N" --headings "$H"
python -m cue.offline_scripture import --verses "$V" --inventory "$I" --notes "$N" --headings "$H" --out "$DIR"
python -m cue.offline_scripture verify "$DIR" --inventory "$I" --verses "$V" --notes "$N" --headings "$H"
```

Exit code 0 is success, 1 is failure and 2 indicates invalid arguments. Validation messages give
references, entry numbers and counts, not text. `--all` lists every problem instead of the first 10 of each kind.

`verify` alone checks files, format and completeness, not wording. Give it the original authorized
export files to compare every verse (`--verses`), every note in order (`--notes`) and the exact set
and text of headings (`--headings`), including whitespace. An empty headings object requires no
installed headings. Each file is optional, and the result says which were not compared.

| Problem | Meaning |
|---|---|
| `missing_chapter`, `missing_verse` | in the inventory, not in the export |
| `extra_chapter`, `extra_verse`, `wrong_bounds` | beyond the canon or inventory, or numbered 0 |
| `unexpected_verse` | present, but the inventory says it is omitted |
| `duplicate_key`, `bad_key` | a repeated reference, or not a reference in the form above |
| `empty_text`, `not_text`, `damaged_text`, `no_chinese` | blank, wrong type, unreadable characters, no Chinese |
| `not_traditional` | the whole file is Simplified |
| `orphan_note` | a note on a verse that is not in the export |
| `too_large` | a chapter or manifest is larger than the desktop app reads |
| `bad_inventory`, `bad_file`, `bad_destination` | that input or location can't be used |
| `write_mismatch` | the copy read back from disk differs from the export |
| `verse_mismatch`, `note_mismatch`, `heading_mismatch` | `verify` found a difference from the original export |
| `bad_manifest`, `bad_chapter`, `missing_file`, `unexpected_file`, `symlink`, `not_private` | damage found in a published folder |

Any problem refuses the whole import. There is no option to install a partial one.

`DIR` must not exist. Its parent must already exist, belong to you and not be writable by others.
Use a path outside repositories, without symlinks or `..`. Keep all input and output out of cloud
sync and exclude them from backups unless expressly permitted.

On macOS, import rejects an extended access control list (ACL) on the immediate parent, or an
inability to establish that it has none. This is not a ban on ACLs farther up the path. Import and
`verify` also check the database folders and files for ownership, private modes and, on macOS,
absence of ACLs. Linux uses the mode bits rather than a separate ACL query.

The importer writes a hidden sibling, reads it back against the export and rechecks the destination.
It publishes locally with an exclusive rename (`RENAME_EXCL` on macOS, `RENAME_NOREPLACE` on Linux).
Even an empty directory created at the last moment blocks publication. If the system or filesystem
lacks this operation, import fails rather than falling back to an overwriting rename. After an
interruption, remove any abandoned `.scripture-zh-Hant.partial-…` folder; it may contain text.

### Optional: convert an existing local footnote cache

Use `cue.offline_notes` only with **separate authorization** covering the specific cache, device
and intended operations, including audit, conversion and offline use as applicable. This includes
any proposed use of `packs/user/footnotes-cache/`; there is no blanket approval. If unsure, skip
the adapter. It fetches nothing and does not supply verses or an inventory.

Set `CACHE` to the authorized local `<book>/<chapter>.json` cache root and `INPUT` as above.
Audit first. Only after a clean audit and authorization to export, run the second command:

```sh
python -m cue.offline_notes "${CACHE:?}" --audit-only
python -m cue.offline_notes "${CACHE:?}" --output "${INPUT:?}/notes.json"
```

Audit reports counts and chapter identifiers without writing notes. Exit codes are 0 for success,
1 for gaps or validation problems and 2 for refusal or invalid arguments. Export requires a new
file outside the cache and all repositories, with the same parent privacy and symlink restrictions
as above. It checks the new file is private (0600, no macOS ACL) before writing. Pass the resulting
JSON, not the cache directory, to `--notes` in all three scripture commands.

The adapter checks all 1,189 chapter files and note numbering, preserving note order and Psalm
heading references. Individual chapters may be empty; an entirely empty set cannot be exported.
A clean audit cannot establish that every printed note is present, correctly worded or from the
right edition. Compare with an independent source and run the scripture checks too.

## Contract with the desktop app

```
DIR/manifest.json                    {"schema":1,"language":"zh-Hant","complete":true,"books":66,
                                      "chapters":1189,"verses":<int>,"notes":<int>}
DIR/chapters/<book>/<chapter>.json   {"book":<int>,"chapter":<int>,
                                      "heading":"…",              (some psalms only)
                                      "heading_notes":["…"],      (some psalms only)
                                      "verses":[{"verse":<int>,"text":"…","notes":["…"]}]}
```

- Book 1 is Genesis and 66 is Revelation; numbers in paths are plain decimals, no padding.
- Files are UTF-8, readable only by the owner (folders 0700, files 0600). No other files are allowed.
- `notes` in the manifest counts single notes, including heading notes, not the places that have them. A
  verse without notes has `[]`.
- `heading` is optional in book 19 only. It counts toward chapter size but neither verse nor note totals.
- `heading_notes` is only in book 19, in printed order, and only when that psalm's heading has notes. It is
  left out otherwise, never empty, so a database made before this field existed is still valid.
- Limits: 4 MiB (4,194,304 bytes) per chapter file, 64 KiB (65,536 bytes) for the manifest, and verse
  numbers from 1 to 176. The importer refuses to write more, and `verify` refuses to accept more.
- Verses ascend but **may skip numbers** (declared omissions), so look them up by `verse`, never by
  position. The manifest has no field for the omissions.
- Text is exactly what the export held: not trimmed, normalized or converted. Show it as text, not HTML.
- `complete: true` means it matched the inventory at import time. Run `verify` after copying.

Turn the reader on in the desktop app only on an approved device, after `verify` succeeds there.

## Acquisition plan

1. Check that the permission above covers this device and this content. If not, keep the reader off; Cue
   links to the publisher's site.
2. Ask the publisher for an export file. This is the preferred route: complete, no scraping, and
   the edition is known.
3. Get the inventory separately, and have a second person spot-check it against the printed edition.
4. Run `check`, send the list of problems back to whoever made the export, and repeat until clean.
   Correct the source; don't patch text by hand to get past a check.
5. Run `import` on an approved device, then have a native reader compare a sample with print,
   including psalms, poetry, long chapters and every omission.
6. For each further device, confirm authorization for that device, content and transfer method.
   Import or copy only as permitted, then `verify` at the fixed destination against the originals.
7. When permission ends or a device is retired, turn the reader off and delete the folder, the export and
   any copies.

### Only if the publisher permits retrieval instead

Not built, and not to be built without written permission that names the endpoint, the request rate and
the content (verses, notes or both). That the site is reachable, or that glossary work once read notes from
it, is not permission. If it is granted, retrieval should be a separate tool that feeds this importer:

- **Queue**: the fixed list of 1189 chapters, one request at a time, at the agreed rate.
- **Private cache**: outside the repository, owner-only, one raw response per chapter, written to a
  temporary file and renamed, with its time, status and SHA-256.
- **Resume**: skip chapters whose cached file still matches its hash; never fetch those again.
- **Stop, don't push**: honour `Retry-After`; back off on 429 and 5xx, with a retry limit; stop the
  whole run on 401, 403, a challenge page or an unexpected format. Never work around a block.
- **Identity**: a generic client name, plus contact details only if the maintainer agrees to send them.
- **Edition**: record its version at the start and end; if it changed, start again rather than mix two.
- **Finish**: check retrieval coverage separately, then convert to the export files above. The independent
  verse inventory does not establish footnote completeness.
- **Logs**: chapter numbers and status only, never bodies. Delete the cache once the import is verified,
  unless the permission says otherwise.

## Limits

- It proves the export is complete against the inventory, not that the wording is right. A wrong or
  swapped verse with plausible Chinese text passes; so does a wrong inventory that matches the export.
- Without the original files, `verify` can't find altered wording: the agreed manifest has no checksum.
  With them, it proves the folder equals the export, not that the export is right.
- A file that is only partly Simplified is not detected. HTML tags and note markers are not detected.
- The inventory cannot establish heading completeness. Range keys and notes on omitted verses are
  refused, but the importer cannot recognize a heading or joined text embedded in a valid verse.
  Resolve these cases before import.
- Privacy checks are point-in-time checks, not encryption or protection from administrators, other
  processes running as you, later permission changes or backups. Protect the source files separately.
- Database publication and notes export require macOS or Linux. Windows can audit a notes cache,
  but cannot export it or install the database with these tools.
- `verify` also refuses stray files such as `.DS_Store`, which Finder can leave. Delete those and rerun.
