"""What is known of the fields a person typed in, and the scripts that find and cover them."""

from __future__ import annotations

LEAST_TYPED_CHARS = 6
"""From how many characters on, what a person typed is replaced wherever it stands: less is also part of other words."""
LEAST_TYPED_DIGITS = 3
"""From how many digits on, a number a person typed is replaced where it stands on its own."""
MOST_TYPED_CHARS = 20_000
"""How much is remembered in all. The longest texts are forgotten first: a password is a short one."""
MOST_TYPED_FIELDS = 500
LONGEST_FIELD_ID = 16
"""More than the scripts below give a field. A page can make one up."""
MARK_SECONDS = 1.0
"""How long a frame has to say what its fields hold. It is asked again once the agent's action is done."""
LONGEST_TYPED_LINE = 500
"""A longer line is replaced piece by piece, so a page that breaks it up shows only the piece it broke."""
TOLD = "__webrouter_typed"
"""The function a page tells the worker through."""

_FIELDS = r"""
  const seen = Symbol.for('seen');  // the mark a snapshot knows password fields by
  const its = (at, name) => Reflect.get(Object.getPrototypeOf(at), name, at);  // a form's field can take any name
  const is = (at, kinds) => !!its(at, 'matches')?.call(at, kinds);
  const text = (at) => is(at, 'input, textarea') ? at.value : its(at, 'innerText') || '';
  const each = (scope, visit) => {
    for (const at of its(scope, 'querySelectorAll').call(scope, '*')) {
      if (its(at, 'shadowRoot')) each(its(at, 'shadowRoot'), visit);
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
  const held = new WeakMap();
  const say = (at) => {
    held.set(at, text(at));
    try { window[told]([fields.get(at), text(at)]).catch(() => 0); } catch { /* read at the end */ }
  };
  const tell = (at) => {
    at[seen] = true;
    let id = Math.random().toString(36).slice(2);
    for (const [old, its] of fields) {
      if (old.isConnected) continue;
      if (text(old) !== held.get(old)) say(old);
      fields.delete(old);
      const same = (at.id || at.name) && at.id === old.id && at.name === old.name;
      if (same || Math.abs(text(at).length - text(old).length) < 2) id = its;  // drawn anew, as some do at every key
    }
    if (!fields.has(at)) fields.set(at, id);
    say(at);
  };
  const field = (event) => {
    const at = event.composedPath()[0];
    return event.isTrusted && is(at, ':not(select)') && !other.includes(at.type) ? at : null;
  };
  const typed = (event) => { if (field(event)) tell(field(event)); };
  const changed = (at) => { if (text(at) !== held.get(at)) tell(at); };
  const handled = (event) => {  // by the page itself, which then sets the text without an input event
    const at = field(event);
    if (!at || !(is(at, 'input, textarea') || at.isContentEditable)) return;
    if (held.has(at)) changed(at);  // a timer runs late while keys keep coming
    held.set(at, text(at));
    setTimeout(changed, 0, at);
  };
  const done = (event) => {  // told twice, a text is one to remember, whatever is deleted from it next
    const at = field(event);
    const drawn = at && text(at) && [...fields.keys()].some((old) => !old.isConnected && text(old) === text(at));
    if (!fields.has(at) && !drawn) return;
    if (event.key === 'Enter') tell(at);
    if (event.type === 'focusout') queueMicrotask(() => { if (at.isConnected) tell(at); });  // not one drawn anew
  };
  const options = {capture: true, signal: stop.signal};
  const listen = () => {
    window.addEventListener('input', typed, options);
    for (const kind of ['keydown', 'beforeinput']) window.addEventListener(kind, handled, options);
    for (const kind of ['keydown', 'focusout']) window.addEventListener(kind, done, options);
  };
  const lists = new CSSStyleSheet();
  const one = 'select:not([multiple]):is(:not([size]), [size="1"])';
  lists.replaceSync(`${one}, ::picker(select) { appearance: base-select !important; }`);
  const draw = () => {
    if (!document.adoptedStyleSheets.includes(lists)) document.adoptedStyleSheets.push(lists);
  };
  const begin = () => { listen(); draw(); };
  begin();
  const written = new MutationObserver(begin);  // document.open() takes every listener off
  written.observe(document, {childList: true});
  window[watch] = () => {
    stop.abort();
    written.disconnect();
    document.adoptedStyleSheets = document.adoptedStyleSheets.filter((sheet) => sheet !== lists);
    delete window[watch];
    return [...fields].map(([at, id]) => [id, text(at)]);
  };
}"""
)
"""Marks each field a person types in, and tells what it holds after each change.

A field the page keeps to itself, in a closed shadow root, is marked by the element around it. Meanwhile the page draws
its own dropdown lists: Chromium leaves the ones it draws out of a live view's picture.
"""

UNWATCH_JS = "() => window[Symbol.for('webrouter.watch')]?.() ?? []"
"""Ends the watch, so what the agent types is not taken for a person's. Returns what the fields last held."""

UNMARKED_JS = (
    "() => {"
    + _FIELDS
    + r"""
  const found = [];
  each(document, (at) => { if (!at[seen] && is(at, 'input, textarea, [contenteditable]')) found.push(at); });
  return found;
}"""
)
"""The fields without a mark: one the page drew anew, or filled in again after a load, has lost it."""
TEXTS_JS = "(fields) => {" + _FIELDS + "return fields.map(text); }"
MARK_JS = "(fields, known) => { for (const at of known) fields[at][Symbol.for('seen')] = true; }"

_OWN = r"""
  const own = (at) => is(at, 'script, style') ? '' : is(at, 'input, textarea') ? at.value || at.placeholder
    : is(at, 'select') ? [...at.selectedOptions].map((one) => one.label).join(' ')
    : [...its(at, 'childNodes')].map((one) => one.nodeType === Node.TEXT_NODE ? one.data : ' ').join('');
"""
SHOWN_JS = (
    "() => {"
    + _FIELDS
    + _OWN
    + "const shown = []; each(document, (at) => { if (own(at).trim()) shown.push(at); }); return shown; }"
)
"""What shows a text of its own."""
OWN_TEXTS_JS = "(shown) => {" + _FIELDS + _OWN + "return shown.map(own); }"

COVER_JS = (
    "(shown, repeats) => {"
    + _FIELDS
    + r"""
  const covered = [];
  window[Symbol.for('webrouter.uncover')] = () => {  // the last first: one can be covered twice
    for (const [at, style] of covered.splice(0).reverse()) {
      const hidden = its(at, 'style').cssText;
      if (style === null) { its(at, 'removeAttribute').call(at, 'style'); continue; }
      its(at, 'setAttribute').call(at, 'style', style);
      if (its(at, 'style').cssText === hidden) its(at, 'style').cssText = style;  // the page's policy refused the other
    }
  };
  const set = (at, name, value) => {
    covered.push([at, its(at, 'getAttribute').call(at, 'style')]);
    its(at, 'style').setProperty('transition', 'none', 'important');
    its(at, 'style').setProperty(name, value, 'important');
  };
  const styled = (at) =>  // an unknown kind of element has no style
    !at || its(at, 'style') ? at : styled(its(at, 'parentElement') || at.getRootNode().host);
  each(document, (at) => { if (at[seen] && its(at, 'style')) set(at, 'opacity', '0'); });
  for (const at of new Set(repeats.map((one) => styled(shown[one])))) {
    if (!at) continue;
    if (is(at, ':focus') || its(at, 'shadowRoot')) {  // hidden, it would lose the focus, or a slot could show it
      set(at, 'opacity', '0');
      continue;
    }
    const inside = [...its(at, 'children')].filter((one) => its(one, 'style'));
    const were = inside.map((one) => getComputedStyle(one).visibility);
    set(at, 'visibility', 'hidden');
    inside.forEach((one, nth) => set(one, 'visibility', were[nth]));  // what is in it may be the whole page
  }
}"""
)
"""Leaves marked fields, and what repeats a typed text, out of the picture. Their place stays empty."""

UNCOVER_JS = "() => window[Symbol.for('webrouter.uncover')]?.()"
