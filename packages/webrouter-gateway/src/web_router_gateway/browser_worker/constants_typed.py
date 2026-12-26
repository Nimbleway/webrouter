"""What is known of the fields a person typed in, and the scripts that find and cover them."""

from __future__ import annotations

LEAST_TYPED_CHARS = 6
"""From how many characters on, what a person typed is replaced wherever it stands: less is also part of other words."""
MOST_TYPED_FIELDS = 500
LONGEST_TYPED_LINE = 500
"""A longer line is replaced piece by piece, so what looks for it stays small."""
TOLD = "__webrouter_typed_"
"""Begins the name of the function a page tells the worker through. Each connection has one of its own."""

WATCH_JS = r"""(told) => {
  const watch = Symbol.for('webrouter.watch');
  const seen = Symbol.for('seen');  // the mark a snapshot knows password fields by
  const other = ['button', 'checkbox', 'color', 'file', 'hidden', 'image', 'radio', 'range', 'reset', 'submit'];
  const before = window[watch] ? window[watch]() : [];
  const fields = new Map();
  const stop = new AbortController();
  const text = (at) => at.matches('input, textarea') ? at.value : at.innerText || '';
  const typed = (event) => {
    const at = event.composedPath()[0];
    if (!event.isTrusted || !at.matches || at.matches('select') || other.includes(at.type)) return;
    at[seen] = true;
    if (!fields.has(at)) fields.set(at, Math.random().toString(36).slice(2));
    try { window[told]([fields.get(at), text(at)]).catch(() => 0); } catch { /* nobody listens any more */ }
  };
  const left = (event) => fields.delete(event.composedPath()[0]);  // what is typed there next is another text
  const options = {capture: true, signal: stop.signal};
  window.addEventListener('input', typed, options);
  for (const kind of ['change', 'blur']) window.addEventListener(kind, left, options);
  window[watch] = () => {
    stop.abort();
    delete window[watch];
    return [...fields].map(([at, id]) => [id, text(at)]);
  };
  return before;
}"""
"""Marks each field a person types in, and tells what it holds after each change. Returns what a watch before it knew.

A field the page keeps to itself, in a closed shadow root, is marked by the element around it.
"""

UNWATCH_JS = "() => window[Symbol.for('webrouter.watch')]?.() ?? []"
"""Ends the watch, so what the agent types is not taken for a person's. Returns what the fields last held."""

COVER_JS = r"""() => {
  const seen = Symbol.for('seen');
  const covered = [];
  const cover = (scope) => {
    for (const at of scope.querySelectorAll('*')) {
      if (at.shadowRoot) cover(at.shadowRoot);
      if (!at[seen] || !at.style) continue;
      covered.push([at, at.getAttribute('style')]);
      at.style.setProperty('transition', 'none', 'important');
      at.style.setProperty('-webkit-text-fill-color', 'transparent', 'important');
      at.style.setProperty('text-shadow', 'none', 'important');
    }
  };
  cover(document);
  window[Symbol.for('webrouter.uncover')] = () => {
    for (const [at, style] of covered) style === null ? at.removeAttribute('style') : at.setAttribute('style', style);
  };
}"""
"""Draws marked fields without their text, which a screenshot then does not show, nor how long it is."""

UNCOVER_JS = "() => window[Symbol.for('webrouter.uncover')]?.()"
