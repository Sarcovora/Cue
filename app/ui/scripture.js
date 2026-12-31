// Offline scripture: chapters from the private database on this computer, read by the shell
// (offline_chapter). Everything is written as plain text, and nothing here is logged.

/** May a window load the publisher's pages? `settings` is null until the shell has answered: then
 * no, since offline may be on. No as well while the settings file is damaged: the choice in it is
 * lost, not made. A plain browser (no shell) has no such setting. */
export function publisherAllowed(settings, hasShell) {
  return settings ? !settings.settings_damaged && settings.scripture_offline === false : !hasShell;
}

/** May a window ask for chapters from this computer? Only when that was chosen and could be read. */
export function offlineAllowed(settings) {
  return !!settings && !settings.settings_damaged && settings.scripture_offline === true;
}

/**
 * A window's copy of the settings, which decide the above. `send(patch)` saves in the shell and
 * answers with all settings; `changed()` runs whenever there is something new to show. Saves go one
 * at a time, so two quick changes cannot be saved in the wrong order; changes made meanwhile are
 * sent together next. An answer older than what is already here (a lower `revision`) is dropped.
 */
export function settingsSync(send, changed) {
  let confirmed = null;                 // as the shell last reported them
  let sending = null, queued = null;    // {patch, promise, resolve, reject}
  const failed = new Set();             // keys whose last save did not work

  const newer = (s) => { if (!(s.revision < confirmed?.revision)) confirmed = s; };

  async function pump() {
    while (queued) {
      const job = sending = queued;
      queued = null;
      let answer, error, ok = false;
      try { answer = await send(job.patch); ok = true; } catch (e) { error = e; }
      sending = null;                   // from here on only what the shell confirmed counts
      for (const k of Object.keys(job.patch)) { if (ok) failed.delete(k); else failed.add(k); }
      if (ok) newer(answer);
      changed();
      if (ok) job.resolve(answer); else job.reject(error);
    }
  }

  return {
    /** Settings from the shell: an event, or the answer to get_settings. */
    take(s) { newer(s); changed(); },
    // Events can be lost. A stale or unreadable reply cannot authorize a page.
    async checkPublisher(read, active) {
      let s;
      try { s = await read(); } catch { return false; }
      if (!active() || !s || (confirmed?.revision != null &&
          (!Number.isSafeInteger(s.revision) || s.revision < confirmed.revision))) return false;
      if (s.revision !== confirmed?.revision || s.scripture_offline !== confirmed?.scripture_offline ||
          s.settings_damaged !== confirmed?.settings_damaged) {
        newer(s);
        changed();
      }
      return publisherAllowed(s, true);
    },
    /** Resolves when saved; rejects when not, and then the change is no longer shown. */
    save(patch) {
      if (!queued) {
        queued = { patch: {} };
        queued.promise = new Promise((resolve, reject) => Object.assign(queued, { resolve, reject }));
      }
      Object.assign(queued.patch, patch);
      const { promise } = queued;
      if (!sending) pump();
      changed();
      return promise;
    },
    /** null until the shell has answered. */
    confirmed: () => confirmed,
    pending: (key) => Object.hasOwn(sending?.patch ?? {}, key) || Object.hasOwn(queued?.patch ?? {}, key),
    /** The settings with the changes still being saved. */
    shown: () => ({ ...confirmed, ...sending?.patch, ...queued?.patch }),
    /** Is there a failed change that was neither saved since nor dismissed? */
    failed: () => failed.size > 0,
    dismiss() { failed.clear(); changed(); },
  };
}

/** What a window tells the interpreter about trouble with the settings: {kind, title, text}, or
 * null. The most important first: a damaged file, then no settings at all, then a failed save. */
export function settingsProblem({ settings, loadFailed, saveFailed }) {
  if (settings?.settings_damaged) {
    return { kind: "damaged", title: "Settings could not be read",
      text: "Cue could not read its saved settings. Scripture is closed and changes are not saved until you choose "
        + "where scripture comes from, at the top of the Settings window."
        + (saveFailed ? " A change was not saved. If choosing does not work, check that this computer's disk is not full." : "") };
  }
  if (!settings && loadFailed) {
    return { kind: "load", title: "Settings did not load",
      text: "The settings could not be loaded, so scripture stays closed. Try again. If that does not help, close Cue "
        + "and open it again." };
  }
  if (saveFailed) {
    return { kind: "save", title: "Change not saved",
      text: "A change was not saved, so that setting is as it was. Try again. If it keeps happening, "
        + "check that this computer's disk is not full." };
  }
  return null;
}

const PAGE =/^https:\/\/www\.recoveryversion\.com\.tw\/verse\/(\d{1,2})\/(\d{1,3})(?:\?verse=(\d{1,3}))?$/;

/** {book, chapter, from, to} of an engine reference (`ref`, `url`), or null. `from` and `to` are
 * null for a whole chapter. The address has the numbers; only `ref` has the end of a range. */
export function parseReference({ ref, url }) {
  const m = PAGE.exec(url || "");
  if (!m) return null;
  const from = m[3] ? +m[3] : null;
  const range = from && /:\d+-(\d+)$/.exec(ref || "");
  return { book: +m[1], chapter: +m[2], from, to: range ? +range[1] : from };
}

const MESSAGES = {
  "not-installed": "Offline scripture is not installed on this computer.",
  "invalid-database": "The offline scripture on this computer is damaged or incomplete.",
  "missing-chapter": "This chapter is missing from the offline scripture.",
  "invalid-chapter": "This chapter of the offline scripture is damaged.",
};

/** What the interpreter reads for a problem code from the shell. */
export function offlineMessage(code) {
  return (typeof code === "string" && MESSAGES[code]) || "Offline scripture could not be opened.";
}

/**
 * The panel's offline text inside `box`. `load(book, chapter)` gives a chapter, or rejects with a
 * problem code. Only the newest reference is ever shown, however the loads finish.
 */
export function offlineView({ box, load, doc = document }) {
  let want = null;       // the reference to show
  let chapter = null;    // the chapter on screen
  let turn = 0;          // the newest request
  let notes = false, inline = false;

  const line = (cls, text) => {
    const el = doc.createElement("div");
    el.className = cls;
    el.textContent = text;
    return el;
  };

  /** The notes on a psalm's heading, under a title of their own. Not a verse, so never marked. */
  function headingNotes(list) {
    const el = line("headnotes", ""), title = doc.createElement("h3");
    title.textContent = "Heading notes";
    el.append(title, ...list.map((n) => line("vnote", n)));
    return el;
  }

  // One nonmodal note per panel. Mount outside the scrolling chapter so it cannot clip it.
  let active = null, leaveTimer;
  function dismiss(restore = false) {
    clearTimeout(leaveTimer);
    if (!active) return;
    const { button, popup, pinned } = active;
    active = null;
    popup.remove();
    button.setAttribute("aria-expanded", "false");
    if (restore && pinned) button.focus();
  }

  function leave() {
    clearTimeout(leaveTimer);
    if (active && !active.pinned) leaveTimer = setTimeout(() => dismiss(), 250);
  }

  function position() {
    if (!active) return;
    const { button, popup } = active;
    const { clientWidth: w, clientHeight: h } = doc.documentElement;
    const { left, top, bottom } = button.getBoundingClientRect();
    const gap = 8, above = top > h - bottom;
    const space = (above ? top : h - bottom) - 2 * gap;
    const style = popup.style;
    style.left = Math.max(gap, Math.min(left, w - popup.offsetWidth - gap)) + "px";
    // On a very short screen allow overlap rather than leaving a sliver of text.
    const overlap = space < 120;
    style.maxHeight = Math.max(0, overlap ? h - 2 * gap : space) + "px";
    style.top = overlap ? gap + "px" : above ? "auto" : bottom + gap + "px";
    style.bottom = above && !overlap ? h - top + gap + "px" : "auto";
  }

  function open(button, label, note, pin) {
    if (!pin && active?.pinned) return;
    clearTimeout(leaveTimer);
    if (active?.button !== button) {
      dismiss();
      const popup = line("note-popup", ""), close = doc.createElement("button");
      popup.setAttribute("role", "dialog");
      popup.setAttribute("aria-label", label);
      popup.tabIndex = -1;
      close.type = "button";
      close.className = "note-close";
      close.textContent = "Close";
      close.addEventListener("click", () => dismiss(true));
      popup.append(close, line("note-text", note));
      popup.addEventListener("mouseenter", () => clearTimeout(leaveTimer));
      popup.addEventListener("mouseleave", leave);
      doc.body.append(popup);
      active = { button, popup, pinned: false };
      button.setAttribute("aria-expanded", "true");
      position();
    }
    if (pin) {
      if (active.pinned) return dismiss(true);
      active.pinned = true;
      active.popup.focus();
    }
  }

  doc.addEventListener("keydown", e => {
    if (active && e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      dismiss(true);
    }
  }, true);
  function outside(e) {
    if (active && e.target !== active.button && !active.popup.contains(e.target)) dismiss();
  }
  doc.addEventListener("click", outside, true);
  doc.addEventListener("focusin", outside);
  box.addEventListener("scroll", () => dismiss());
  doc.defaultView?.addEventListener("resize", position);

  function markers(el, list, context) {
    list.forEach((note, index) => {
      const button = doc.createElement("button");
      button.type = "button";
      button.className = "note-marker";
      button.textContent = index + 1;
      const label = `${context}, note ${index + 1}`;
      button.setAttribute("aria-label", label);
      button.setAttribute("aria-expanded", "false");
      button.setAttribute("aria-haspopup", "dialog");
      button.addEventListener("mouseenter", () => open(button, label, note, false));
      button.addEventListener("mouseleave", leave);
      button.addEventListener("click", () => open(button, label, note, true));
      const sup = doc.createElement("sup");
      sup.append(button);
      el.append(sup);
    });
  }

  function draw() {
    const head = [];
    if (chapter.heading) head.push(line("heading", chapter.heading));
    if (notes && chapter.heading_notes?.length) {
      if (inline) head.push(headingNotes(chapter.heading_notes));
      else {
        if (!head.length) head.push(line("heading", "Heading notes"));
        markers(head[0], chapter.heading_notes, "Heading");
      }
    }
    box.replaceChildren(...head, ...chapter.verses.map((v) => {
      const el = line("verse", "");
      el.dataset.verse = String(v.verse);
      const no = doc.createElement("span"), text = doc.createElement("span");
      no.className = "no"; no.textContent = v.verse;
      text.textContent = v.text;
      el.append(no, text);
      if (notes && inline) el.append(...v.notes.map((n) => line("vnote", n)));
      else if (notes) markers(el, v.notes, `Verse ${v.verse}`);
      return el;
    }));
    mark();
  }

  const citationInset = 12;

  function resize(size) {
    const top = box.scrollTop;
    const rows = top > 0 ? Array.from(box.children) : [];
    const cited = rows.find(el => el.classList.contains("hit"));
    // Follow the citation only if the reader hasn't scrolled away.
    const anchor = cited && Math.abs(cited.offsetTop - top - citationInset) <= 1
      ? cited : rows.find(el => el.offsetTop + el.offsetHeight > top);
    const inset = anchor && top - anchor.offsetTop;
    // Keep gaps in pixels, but scale progress within a row as its text wraps.
    const progress = inset > 0 ? inset / anchor.offsetHeight : 0;
    doc.body.style.setProperty("--scripture-size", size);
    if (anchor) box.scrollTop = anchor.offsetTop + (inset > 0 ? progress * anchor.offsetHeight : inset);
  }

  /** Mark the cited verses and bring the first one to the top (also after the panel was hidden). */
  function mark() {
    if (!chapter) return;
    let first = null;
    for (const el of box.children) {
      if (!el.dataset.verse) continue;     // a psalm's heading and its notes
      const n = +el.dataset.verse, hit = want.from !== null && n >= want.from && n <= want.to;
      el.classList.toggle("hit", hit);
      if (hit) first ||= el;
    }
    box.scrollTop = first ? Math.max(0, first.offsetTop - citationInset) : 0;
  }

  async function show(ref) {
    dismiss();
    const mine = ++turn;
    want = ref;
    if (chapter && chapter.book === ref.book && chapter.chapter === ref.chapter) { mark(); return; }
    chapter = null;
    box.replaceChildren();     // never the old chapter under the new reference
    let got;
    try { got = await load(ref.book, ref.chapter); } catch (code) {
      if (mine === turn) box.replaceChildren(line("empty", offlineMessage(code)));
      return;
    }
    if (mine !== turn) return;
    chapter = got;
    draw();
  }

  return {
    show,
    resize,
    scroll: mark,
    dismiss() { dismiss(); },
    clear() { dismiss(); turn++; want = chapter = null; box.replaceChildren(); },
    setNotes(on, style = "tooltip") {
      if (on === notes && inline === (style === "inline")) return;
      dismiss();
      notes = on;
      inline = style === "inline";
      if (chapter) draw();
    },
  };
}
