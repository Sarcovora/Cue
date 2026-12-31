// A very small stand-in for the browser, so the windows' own scripts can run under `node --test`.
// It loads nothing: an iframe or link is only an object here, and `created` lists every one made.
// Setting innerHTML throws, so a test fails if content is ever rendered as markup.

export class El {
  constructor(tag, doc) {
    this.tagName = tag.toUpperCase();
    this.doc = doc;
    this.children = [];
    this.parent = null;
    this.text = "";
    this.className = "";
    this.dataset = {};
    this.attributes = {};
    this.listeners = {};
    this.style = { setProperty(k, v) { this[k] = v; } };
    this.scrollTop = 0; this.scrollHeight = 0; this.clientHeight = 0; this.offsetTop = 0;
    this.hidden = false; this.disabled = false; this.checked = false; this.value = "";
    this.found = new Map();
    const names = () => new Set(this.className.split(/\s+/).filter(Boolean));
    this.classList = {
      contains: (n) => names().has(n),
      add: (n) => { this.className = [...names().add(n)].join(" "); },
      remove: (n) => { const s = names(); s.delete(n); this.className = [...s].join(" "); },
      toggle: (n, on = !names().has(n)) => { this.classList[on ? "add" : "remove"](n); return on; },
    };
  }
  set innerHTML(_v) { throw new Error("content must be plain text"); }
  get textContent() { return this.text + this.children.map((c) => c.textContent).join(""); }
  set textContent(v) { this.replaceChildren(); this.text = String(v); }
  get firstChild() { return this.children[0] || null; }
  get lastChild() { return this.children.at(-1) || null; }
  get isConnected() { return this === this.doc.head || this === this.doc.body || !!this.parent?.isConnected || this.doc.byId.has(this.id); }
  append(...els) { for (const e of els) { e.remove(); e.parent = this; this.children.push(e); } }
  appendChild(e) { this.append(e); return e; }
  replaceChildren(...els) { for (const c of this.children) c.parent = null; this.children = []; this.text = ""; this.append(...els); }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter((c) => c !== this); this.parent = null; }
  setAttribute(k, v) { this.attributes[k] = v; }
  addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }
  querySelector(sel) { if (!this.found.has(sel)) this.found.set(sel, new El("div", this.doc)); return this.found.get(sel); }
  querySelectorAll() { return []; }
  focus() {} blur() {} scrollIntoView() {}
  /** Everything below this element with this class. */
  withClass(name) { return this.children.flatMap((c) => [...(c.classList.contains(name) ? [c] : []), ...c.withClass(name)]); }
}

export class Doc {
  constructor() {
    this.created = [];
    this.byId = new Map();
    this.listeners = {};
    this.head = new El("head", this);
    this.body = new El("body", this);
    this.documentElement = new El("html", this);
    this.visibilityState = "visible";
    this.activeElement = null;
  }
  createElement(tag) { const e = new El(tag, this); this.created.push(e); return e; }
  getElementById(id) {
    if (!this.byId.has(id)) this.byId.set(id, Object.assign(new El("div", this), { id }));
    return this.byId.get(id);
  }
  querySelectorAll() { return []; }
  addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }
  frames() { return this.created.filter((e) => e.tagName === "IFRAME"); }
}

export const tick = () => new Promise((r) => setImmediate(r));

/** Put a fake window in place. `commands` answers the shell's commands: name -> fn(args). */
export function install(commands = {}, { hash = "" } = {}) {
  const doc = new Doc(), events = {}, calls = [], sockets = [];
  const TAURI = {
    core: { invoke: async (cmd, args) => {
      calls.push({ cmd, args });
      if (!commands[cmd]) throw "unknown command";
      return commands[cmd](args);
    } },
    event: { listen: (ev, fn) => { (events[ev] ||= []).push(fn); } },
  };
  Object.assign(globalThis, {
    window: { __TAURI__: TAURI, addEventListener() {} },
    document: doc,
    location: { search: "", hash },
    WebSocket: class { constructor() { sockets.push(this); } close() {} },
    fetch: async () => { throw new Error("no network in tests"); },
    setInterval: () => 0,          // the page's clocks would keep the test process alive
  });
  return { doc, calls, sockets,
    /** An event from the shell. */
    emit: (ev, payload) => { for (const fn of events[ev] || []) fn({ payload }); },
    /** A message on the engine's feed. */
    feed: (ev) => sockets.at(-1).onmessage({ data: JSON.stringify(ev) }) };
}
