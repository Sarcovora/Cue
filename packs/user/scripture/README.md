# Verse text (optional)

If verse text files are placed here, the interpreter screen shows the verse itself when the
speaker cites a reference. Without them it shows only the reference (e.g. 以弗所書 3:8-11).

The Recovery Version text is copyrighted by Living Stream Ministry, so it is not included. If the
church has permission to use it, save it as JSON objects keyed by English reference:

    recv_zh_hant.json   {"John 3:16": "…", "John 3:17": "…"}
    recv_zh_hans.json   optional; otherwise converted from Traditional
    recv_es.json        optional

Keys use the English book names in cue/context/books.py ("1 Corinthians 15:45", "Psalms 23:1").
Then press "reload" (POST /api/context/reload) or restart.
