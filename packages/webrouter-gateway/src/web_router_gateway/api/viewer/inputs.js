// What a person does to the picture of a page, told as the live view's messages.

const MAC = navigator.platform.startsWith("Mac");
const BUTTONS = ["left", "middle", "right"];
const LONGEST_PASTE = 100_000;

const modifiersOf = (event) =>
  (event.altKey ? 1 : 0) | (event.ctrlKey || (MAC && event.metaKey) ? 2 : 0) |
  (event.metaKey && !MAC ? 4 : 0) | (event.shiftKey ? 8 : 0);

/** The message for a key. A Mac's Command key is the page's Ctrl, as its browser runs on Linux. */
export function keyMessage(event, down) {
  const third = event.getModifierState("AltGraph") || (MAC && event.altKey && !event.ctrlKey);  // types a sign
  const shortcut = !third && (event.ctrlKey || event.metaKey || event.altKey);
  const types = [...event.key].length === 1 && !shortcut;
  return {
    type: "key", down, key: event.key, code: event.code, number: Math.min(event.keyCode, 255),
    text: !down ? "" : types ? event.key : event.key === "Enter" ? "\r" : "",
    modifiers: types ? modifiersOf(event) & 8 : modifiersOf(event),
  };
}

export function sendKeys(keys, send) {
  const held = new Map();
  const typed = () => {
    if (keys.value) send({type: "paste", text: keys.value.slice(0, LONGEST_PASTE).toWellFormed()});
    keys.value = "";
  };
  keys.addEventListener("input", (event) => { if (!event.isComposing) typed(); });
  keys.addEventListener("compositionend", typed);
  keys.addEventListener("keydown", (event) => {
    const command = MAC ? event.metaKey : event.ctrlKey;
    if (event.key === "F6") return;  // leads out of the page
    if (event.isComposing || event.keyCode === 229 || event.key === "Dead") return;  // its text comes as an input
    if (command && !event.altKey && event.key.toLowerCase() === "v") return;  // and so does what is pasted
    event.preventDefault();
    if (MAC && event.key === "Meta") return;
    const message = keyMessage(event, true);
    send(message);
    if (MAC && event.metaKey) send({...message, down: false, text: ""});  // a Mac never tells of this one's end
    else held.set(event.code, message);
  });
  keys.addEventListener("keyup", (event) => {
    if (held.delete(event.code)) send(keyMessage(event, false));
  });
  keys.addEventListener("blur", () => {
    for (const message of held.values()) send({...message, down: false, text: ""});
    held.clear();
  });
}

/** `size` gives the page's own width and height, which the picture may be drawn smaller than. */
export function sendMouse(screen, keys, size, send) {
  let move = null, wheel = null, pressed = false;
  const at = (event) => {
    const box = screen.getBoundingClientRect(), {width, height} = size();
    return {
      x: (event.clientX - box.left) * width / box.width,
      y: (event.clientY - box.top) * height / box.height,
      modifiers: modifiersOf(event),
    };
  };
  const flush = () => {
    if (move) send(move);
    if (wheel) send(wheel);
    move = wheel = null;
  };
  const later = () => { if (!move && !wheel) requestAnimationFrame(flush); };
  const mouse = (event, kind) => ({
    type: "mouse", event: kind, ...at(event), buttons: event.buttons & 7,
    button: kind === "mouseMoved" ? BUTTONS[[1, 4, 2].findIndex((bit) => event.buttons & bit)] ?? "none" : BUTTONS[event.button],
    clicks: kind === "mouseMoved" ? 0 : Math.min(Math.max(event.detail, 1), 3),
  });
  screen.addEventListener("mousedown", (event) => {
    event.preventDefault();
    keys.focus();
    if (event.button > 2) return;
    pressed = true;
    flush();
    send(mouse(event, "mousePressed"));
  });
  window.addEventListener("mouseup", (event) => {  // wherever the button is let go
    if (!pressed || event.button > 2) return;
    pressed = (event.buttons & 7) !== 0;
    flush();
    send(mouse(event, "mouseReleased"));
  });
  window.addEventListener("mousemove", (event) => {
    if (!pressed && event.target !== screen) return;
    later();
    move = mouse(event, "mouseMoved");
  });
  screen.addEventListener("wheel", (event) => {
    event.preventDefault();
    const unit = [1, 40, size().height][event.deltaMode];
    later();
    wheel = {type: "wheel", ...at(event), dx: (wheel?.dx ?? 0) + event.deltaX * unit, dy: (wheel?.dy ?? 0) + event.deltaY * unit};
  }, {passive: false});
  screen.addEventListener("contextmenu", (event) => event.preventDefault());
}
