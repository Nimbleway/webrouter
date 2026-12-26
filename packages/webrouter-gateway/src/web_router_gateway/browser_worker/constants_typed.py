"""What is known of the fields a person typed in, and the scripts that find and cover them."""

from __future__ import annotations

LEAST_TYPED_CHARS = 6
"""From how many characters on, what a person typed is replaced wherever it stands: less is also part of other words."""
MOST_TYPED_CHARS = 20_000
"""How much is remembered in all. The longest texts are forgotten first: a password is a short one."""
MOST_TYPED_FIELDS = 500
LONGEST_FIELD_ID = 16
"""More than the scripts below give a field. A page can make one up."""
MARK_SECONDS = 1.0
"""How long a frame has to say what its fields hold. A snapshot shows no field of one that does not answer."""
LONGEST_TYPED_LINE = 500
"""A longer line is replaced piece by piece, so a page that breaks it up shows only the piece it broke."""
TOLD = "__webrouter_typed"
"""The function a page tells the worker through."""

_FIELDS = r"""
  const seen = Symbol.for('seen');  // the mark a snapshot knows password fields by
  const text = (at) => at.matches('input, textarea') ? at.value : at.innerText || '';
  const each = (scope, visit) => {
    for (const at of scope.querySelectorAll('*')) {
      if (at.shadowRoot) each(at.shadowRoot, visit);
      visit(at);
    }
  };
"""

WATCH_JS = (
    "(told) => {"
    + _FIELDS
    + r"""
  const watch = Symbol.for('webrouter.watch');
  const other = ['button', 'checkbox', 'color', 'file', 'hidden', 'image', 'radio', 'range', 'reset', 'submit'];
  window[watch]?.();  // of a takeover that failed
  const fields = new Map();
  const stop = new AbortController();
  const say = (at) => {
    try { window[told]([fields.get(at), text(at)]).catch(() => 0); } catch { /* nobody listens any more */ }
  };
  const tell = (at) => {
    at[seen] = true;
    for (const old of fields.keys()) if (!old.isConnected) { say(old); fields.delete(old); }  // the page drew it anew
    if (!fields.has(at)) fields.set(at, Math.random().toString(36).slice(2));
    say(at);
  };
  const field = (event) => {
    const at = event.composedPath()[0];
    return event.isTrusted && at.matches && !at.matches('select') && !other.includes(at.type) ? at : null;
  };
  const typed = (event) => { if (field(event)) tell(field(event)); };
  const held = new WeakMap();
  const changed = (at) => {
    if (text(at) !== held.get(at)) tell(at);
    held.set(at, text(at));
  };
  const handled = (event) => {  // by the page itself, which then sets the text without an input event
    const at = field(event);
    if (!at || !(at.matches('input, textarea') || at.isContentEditable)) return;
    if (held.has(at)) changed(at);  // a timer runs late while keys keep coming
    held.set(at, text(at));
    setTimeout(changed, 0, at);
  };
  const options = {capture: true, signal: stop.signal};
  const listen = () => {
    window.addEventListener('input', typed, options);
    for (const kind of ['keydown', 'beforeinput']) window.addEventListener(kind, handled, options);
  };
  listen();
  const written = new MutationObserver(listen);  // document.open() takes every listener off
  written.observe(document, {childList: true});
  window[watch] = () => {
    stop.abort();
    written.disconnect();
    delete window[watch];
    return [...fields].map(([at, id]) => [id, text(at)]);
  };
}"""
)
"""Marks each field a person types in, and tells what it holds after each change.

A field the page keeps to itself, in a closed shadow root, is marked by the element around it.
"""

UNWATCH_JS = "() => window[Symbol.for('webrouter.watch')]?.() ?? []"
"""Ends the watch, so what the agent types is not taken for a person's. Returns what the fields last held."""

UNMARKED_JS = (
    "() => {"
    + _FIELDS
    + r"""
  const found = [];
  each(document, (at) => { if (!at[seen] && at.matches('input, textarea, [contenteditable]')) found.push(at); });
  return found;
}"""
)
"""The fields without a mark: one the page drew anew, or filled in again after a load, has lost it."""
TEXTS_JS = "(fields) => {" + _FIELDS + "return fields.map(text); }"
MARK_JS = "(fields, known) => { for (const at of known) fields[at][Symbol.for('seen')] = true; }"

COVER_JS = (
    "() => {"
    + _FIELDS
    + r"""
  const covered = [];
  each(document, (at) => {
    if (!at[seen]) return;
    covered.push([at, at.getAttribute('style')]);
    at.style.setProperty('transition', 'none', 'important');
    at.style.setProperty('opacity', '0', 'important');
  });
  window[Symbol.for('webrouter.uncover')] = () => {
    for (const [at, style] of covered) style === null ? at.removeAttribute('style') : at.setAttribute('style', style);
  };
}"""
)
"""Leaves marked fields out of the picture. Their place stays empty."""

UNCOVER_JS = "() => window[Symbol.for('webrouter.uncover')]?.()"
