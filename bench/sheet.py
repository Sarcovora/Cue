"""The blind sheet: an interpreter compares two setups sentence by sentence without knowing which
is which, and the key turns the answers into a result."""
from __future__ import annotations

import json
import random

from cue.segmenter import is_sentence_end


def sentences(run: dict) -> list[dict]:
    """Phrases joined back into English sentences, which are the same whatever the cuts were."""
    out: list[dict] = []
    new = lambda: {"en": "", "cuts": [], "zh": [], "errors": 0}
    cur = new()
    for p in run["phrases"]:
        cur["cuts"].append(p["en"])
        cur["zh"].append(p["zh"])
        cur["errors"] += bool(p["error"])
        if is_sentence_end(p["en"].split()[-1]):
            out.append(cur)
            cur = new()
    if cur["cuts"]:
        out.append(cur)
    for s in out:
        s["en"] = " ".join(s["cuts"])
    return out


def _reference(msg, en: str) -> str:
    """The official Chinese paragraph, when the two texts have the same number of paragraphs."""
    if msg is None or not msg.zh_paragraphs or len(msg.zh_paragraphs) != len(msg.en_paragraphs):
        return ""
    return next((z for e, z in zip(msg.en_paragraphs, msg.zh_paragraphs) if en in e), "")


def build(a: dict, b: dict, n: int, rng: random.Random, same: int = 5, again: int = 5,
          msgs: dict | None = None) -> tuple[list[dict], dict]:
    """Up to n sentences, mostly ones the setups translated differently, plus a few identical ones
    and a few shown twice, to see how steady the rater is."""
    first = lambda r: {x["message"]: sentences(x) for x in r["runs"] if not x["repeat"]}
    ra, rb = first(a), first(b)
    pairs = []
    for name in ra.keys() & rb.keys():
        if [s["en"] for s in ra[name]] != [s["en"] for s in rb[name]]:
            raise SystemExit(f"{name}: the two runs do not have the same English")
        pairs += [(name, i, x, y) for i, (x, y) in enumerate(zip(ra[name], rb[name]))]
    pairs.sort(key=lambda p: p[:2])
    differ = [p for p in pairs if p[2]["zh"] != p[3]["zh"]]
    equal = [p for p in pairs if p[2]["zh"] == p[3]["zh"]]
    same, again = min(same, len(equal)), min(again, len(differ))
    chosen = rng.sample(differ, min(len(differ), max(1, n - same - again))) + rng.sample(equal, same)
    rng.shuffle(chosen)
    items, key = [], []

    def add(p, twice_of=None):
        name, i, x, y = p
        flip = rng.random() < .5
        left, right = (y, x) if flip else (x, y)
        id_ = f"s{len(items) + 1}"
        items.append({"id": id_, "en": x["en"], "left": left["zh"], "right": right["zh"],
                      "official": _reference((msgs or {}).get(name), x["en"])})
        key.append({"id": id_, "message": name, "n": i, "left": "b" if flip else "a", "again": twice_of})

    for p in chosen:
        add(p)
    ids = {(k["message"], k["n"]): k["id"] for k in key}
    for p in rng.sample([p for p in chosen if p[2]["zh"] != p[3]["zh"]], min(again, len(chosen))):
        add(p, ids[p[0], p[1]])
    return items, {"a": a["setup"], "b": b["setup"], "items": key}


def score(key: dict, ratings: dict) -> dict:
    """Wins per setup for meaning and for reading aloud, overall and by message."""
    zero = lambda: {"meaning": dict(a=0, b=0, tie=0), "live": dict(a=0, b=0, tie=0)}
    out = {**zero(), "by_message": {}, "average": {}, "rated": 0, "steady": [0, 0]}
    sums: dict[tuple, list[int]] = {}
    where = {k["id"]: k for k in key["items"]}

    def answer(k, q):
        r = ratings.get(k["id"], {})
        l, rr = r.get(f"{q}_left"), r.get(f"{q}_right")
        if l is None or rr is None:
            return None
        return (l, rr) if k["left"] == "a" else (rr, l)

    for k in key["items"]:
        for q in ("meaning", "live"):
            v = answer(k, q)
            if v is None:
                continue
            if k["again"]:
                if old := answer(where[k["again"]], q):
                    out["steady"][0] += old == v
                    out["steady"][1] += 1
                continue
            win = "a" if v[0] > v[1] else "b" if v[1] > v[0] else "tie"
            out[q][win] += 1
            out["by_message"].setdefault(k["message"], zero())[q][win] += 1
            out["rated"] += q == "meaning"
            for side, x in zip("ab", v):
                sums.setdefault((q, side), []).append(x)
    out["average"] = {f"{q}_{s}": round(sum(x) / len(x), 2) for (q, s), x in sums.items()}
    return out


def page(items: list[dict]) -> str:
    data = json.dumps(items, ensure_ascii=False).replace("<", "\\u003c")
    return _PAGE.replace("__DATA__", data)


_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Which translation is better?</title><style>
:root{color-scheme:light dark}body{font:17px/1.5 system-ui,"PingFang TC","Microsoft JhengHei",sans-serif;max-width:940px;
margin:0 auto;padding:24px 20px 110px}h1{font-size:24px}.item{border-top:1px solid #8886;padding:22px 0}
.en{font-size:18px}.two{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-top:12px}
.zh{font-size:22px;line-height:1.6;min-height:2em}.cut{color:#c33;padding:0 4px}
.q{margin:12px 0 4px;font-size:15px}button{font:inherit;font-size:15px;padding:5px 12px;margin:0 6px 6px 0;border:1px solid #8888;
border-radius:8px;background:none;color:inherit;cursor:pointer}button.on{background:#b83b78;border-color:#b83b78;color:#fff}
details{margin-top:8px;font-size:16px}#bar{position:fixed;inset:auto 0 0 0;padding:12px 20px;background:Canvas;border-top:1px solid #8886;
text-align:center}@media(max-width:640px){.two{grid-template-columns:1fr}}</style>
<h1>Which translation is better?</h1>
<p>Each English sentence has two Chinese translations, in random order. First say whether the <b>meaning</b> is right.
Then the same Chinese appears as an interpreter would get it, piece by piece (red marks): could you <b>read it aloud</b>
without waiting or going back? Answers are kept on this computer. When you finish, press Save answers and send the file back.</p>
<div id="list"></div><div id="bar"><span id="n"></span> <button id="save">Save answers</button></div>
<script>
const D=__DATA__,K="cue-bench-"+D.map(d=>d.en).join("").split("").reduce((h,c)=>(h*31+c.charCodeAt(0))|0,D.length);
let R={};try{R=JSON.parse(localStorage.getItem(K))||{}}catch{}
const Q={meaning:["Is the meaning right?",["Wrong","Partly","Right"]],live:["Could you read it aloud, piece by piece?",["No","With effort","Yes"]]};
const el=(t,c,x)=>{const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e};
const cell=(d,s)=>R[d.id]||(R[d.id]={});
function draw(d,box){box.replaceChildren(el("div","en",d.en));const r=cell(d),two=el("div","two"),
 second=r.meaning_left!=null&&r.meaning_right!=null;
 for(const s of["left","right"]){const c=el("div"),z=el("div","zh");
  d[s].forEach((p,i)=>{if(i&&second)z.append(el("span","cut","｜"));z.append(p)});c.append(z);
  for(const q of second?["meaning","live"]:["meaning"]){c.append(el("div","q",Q[q][0]));
   Q[q][1].forEach((t,v)=>{const b=el("button",r[q+"_"+s]===v?"on":"",t);
    b.onclick=()=>{r[q+"_"+s]=v;try{localStorage.setItem(K,JSON.stringify(R))}catch{}draw(d,box);count()};c.append(b)})}
  two.append(c)}
 box.append(two);if(d.official){const o=el("details");o.append(el("summary","","Published Chinese of this paragraph"),el("p","",d.official));box.append(o)}}
const done=d=>["meaning_left","meaning_right","live_left","live_right"].every(k=>cell(d)[k]!=null);
function count(){document.getElementById("n").textContent=D.filter(done).length+" of "+D.length+" done"}
for(const d of D){const b=el("div","item");document.getElementById("list").append(b);draw(d,b)}count();
document.getElementById("save").onclick=()=>{const a=el("a");a.href=URL.createObjectURL(new Blob([JSON.stringify(R)],{type:"application/json"}));
 a.download="answers.json";a.click()};
</script></html>"""
