"""How a page snapshot finds the page's passwords, and what it shows in their place."""

from __future__ import annotations

BROWSER_LINE_PATTERN = (
    r"^(?P<start>\s*- '?(?P<role>[a-z]+)(?: (?=\"))?)(?P<name>\"(?:[^\"\\]|\\.)*\")?"
    r"(?P<attributes>(?: \[[^\]]*\])*'?:?)(?: (?P<text>.+))?$"
)
"""A snapshot line: an element's role, name and attributes, then the text it holds."""

BROWSER_FIELD_ROLES = frozenset({"textbox", "searchbox", "combobox", "spinbutton"})
"""The roles of an element a person fills in."""

BROWSER_PLACEHOLDER_PREFIX = "- /placeholder:"
"""The line between a field and what it holds, when it has a placeholder too."""

BROWSER_HIDDEN_VALUE = "(hidden)"
"""What a snapshot shows in place of a password."""

BROWSER_SHORT_PASSWORD_CHARS = 4
"""Below this many characters, a password is matched in names as a whole word: one digit must not blank every name."""

BROWSER_FRAME_SELECTOR = "aria-ref={ref} >> internal:control=enter-frame >> :root"
"""The document in a frame, by its iframe's ref: how Playwright itself reads that frame for a snapshot."""

BROWSER_FRAME_SECONDS = 1.0
"""How long a snapshot waits for one frame to say what its fields hold: a frame that reloads never does."""

BROWSER_LEAST_SECONDS = 0.25
"""What the page and each frame get all the same, once a frame that hangs has used up the whole snapshot's time."""

LOG_SNAPSHOT_FRAME_SILENT = "a snapshot hides the text of a page or frame it could not check: %s"
"""Logged with the error's type only: its text can quote the page."""

BROWSER_FIELDS_JS = r"""() => {
  const seen = Symbol.for('seen');
  const roles = '[role=textbox], [role=searchbox], [role=combobox], [role=spinbutton]';
  const fields = `input, textarea, ${roles}`;
  const named = ['button', 'cell', 'checkbox', 'columnheader', 'gridcell', 'heading', 'link', 'menuitem',
    'menuitemcheckbox', 'menuitemradio', 'option', 'radio', 'row', 'rowheader', 'switch', 'tab', 'tooltip', 'treeitem'];
  const labels = 'a, button, caption, figcaption, h1, h2, h3, h4, h5, h6, legend, summary, tr, '
    + named.map((role) => `[role=${role}]`);
  const found = [];
  const css = (at, side) => {
    const style = getComputedStyle(at, side);
    const [drawn, spoken] = style.display === 'none' ? [''] : style.content.split(' / ');
    const texts = (spoken || drawn).matchAll(/"((?:[^"\\]|\\.)*)"/g);
    return [...texts].map((text) => text[1].replace(/\\(.)/g, '$1')).join('');
  };
  // Inside aria-hidden, a snapshot prints only what has a size: an icon's <title> has none.
  const printed = (at) => {
    const { display, visibility } = getComputedStyle(at);
    if (visibility !== 'visible') return false;
    if (display === 'contents' || !at.closest('[aria-hidden=true i]')) return true;
    const { width, height } = at.getBoundingClientRect();
    return width > 0 && height > 0;
  };
  const words = (at) => {
    if (at.nodeType === Node.TEXT_NODE) return printed(at.parentElement) ? at.data : '';
    if (at.nodeType !== Node.ELEMENT_NODE || getComputedStyle(at).display === 'none') return '';
    return css(at, '::before') + [...at.childNodes].map(words).join('') + css(at, '::after');
  };
  const labelled = (field) => {
    for (let at = field; at; at = at.assignedSlot || at.parentElement || at.getRootNode().host) {
      if (at.matches(labels) || (at.control && at.control !== field)) return true;
      if (at.id && at.getRootNode().querySelector(`[aria-labelledby~="${CSS.escape(at.id)}"]`)) return true;
    }
    return false;
  };
  const read = (scope) => {
    for (const at of scope.querySelectorAll('*')) {
      if (at.shadowRoot) read(at.shadowRoot);
      if (!at.matches(fields)) continue;
      if (at.type === 'password' || /password/i.test(at.autocomplete)) at[seen] = true;
      const typed = at.matches('input, textarea');
      const text = typed ? at.value : at.textContent;
      const drawn = typed ? text + css(at, '::before') + css(at, '::after') : words(at);
      const repeated = () => text.length > 3 && [at.ariaLabel, at.title].some((name) => name?.includes(text));
      found.push([text, drawn, !!at[seen], !!at[seen] && (repeated() || labelled(at))]);
    }
  };
  read(document);
  return found;
}"""
"""What each field in a frame holds: alone, with what CSS draws around it (printed after it), and whether it is a
password inside an element that is named by its contents, that names another, or whose own ``aria-label`` or ``title``
repeats it.

A password field is marked, empty or not, so it is still known once the page's
"show password" turns it into a text field. One that asks the browser to fill
in a password is known by that, whatever its type.
"""
