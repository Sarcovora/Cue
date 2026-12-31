import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';

const html = readFileSync(new URL('../../../cue/web/interpreter.html', import.meta.url), 'utf8');
const handlers = html.slice(html.indexOf('function handle(ev)'), html.indexOf('// ---------- latency readout'));
function screen() {
  const state = {
    feed: {textContent: 'live'}, partialEl: {textContent: 'partial'}, nodes: new Map(), segs: new Map(),
    refList: [], shownUrl: '', scripture: null, pool: new Map(), nearBottom: () => false,
    preload() {}, renderSide() {}, renderScripture() {}, markLive() {}, scrollDown() {},
    addRef(event) { state.refList.unshift(event); state.shownUrl = event.url; },
    document: {getElementById: () => ({replaceChildren() {}})},
  };
  runInNewContext(handlers, state);
  return state;
}
const a = {type:'scripture', ref:'John 3:16', id:1, url:'a'};
const b = {type:'scripture', ref:'Romans 8:2', id:2, url:'b'};
test('web interpreter clears a withdrawn citation without clearing speech', () => {
  const s = screen(); s.handle(a); s.handle({type:'scripture_clear'});
  assert.equal(s.scripture, null); assert.equal(s.refList.length, 0); assert.equal(s.shownUrl, '');
  assert.equal(s.feed.textContent, 'live'); assert.equal(s.partialEl.textContent, 'partial');
});
test('web reconnect follows a return but preserves manual selection on unchanged snapshots', () => {
  const s = screen(); s.handle(a); s.handle(b);
  const snapshot = {type:'snapshot', segments:[], scripture:{...a, id:3}};
  s.handle(snapshot); assert.equal(s.shownUrl, 'a');
  s.shownUrl = 'b'; s.handle({type:'snapshot', segments:[]});
  assert.equal(s.scripture.ref, a.ref);
  s.handle(snapshot); assert.equal(s.shownUrl, 'b');
  s.handle({...snapshot, scripture:null}); assert.equal(s.shownUrl, '');
});
