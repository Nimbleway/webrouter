// The page a person takes a browser session over on. It keeps the link's code and its token in memory alone.

import {sendKeys, sendMouse} from "./inputs.js";

const find = (id) => document.getElementById(id);
const [screen, keys, question, start, notice] = ["screen", "keys", "question", "start", "notice"].map(find);
const bar = document.querySelector("header");
const RETRY_SECONDS = 2;
const ENDED = {
  1003: "The page was closed after a message it could not read.",
  1008: "This link does not work. It may have been opened before, or be too old. Ask for a new one.",
  4001: "You no longer have the page. Your time is over, the session ended, or it was opened elsewhere.",
};

let code = location.hash.slice(1);
let token = null, socket = null, until = 0, over = false;
let state = {url: "", width: 0, height: 0, tabs: 1, tab: null, dialog: null};

const send = (message) => {
  if (socket?.readyState === WebSocket.OPEN && token) socket.send(JSON.stringify(message));
};
// Nothing goes to a page the person does not see: its tab has no picture yet, or a question is in front of it.
const act = (message) => {
  if (!screen.classList.contains("waiting") && !state.dialog) send({...message, tab: state.tab});
};
const parsed = (url) => URL.canParse(url) ? new URL(url) : null;

function say(text, button = "") {
  notice.querySelector("p").textContent = text;
  start.textContent = button;
  start.hidden = !button;
  notice.hidden = !text;
}

function connect() {
  const address = new URL("live-view", location.href);
  address.protocol = address.protocol.replace("http", "ws");
  address.hash = "";
  socket = new WebSocket(address);
  socket.binaryType = "blob";
  socket.onopen = () => socket.send(JSON.stringify(token ? {token} : {code}));
  socket.onmessage = ({data}) => typeof data === "string" ? told(JSON.parse(data)) : draw(data);
  socket.onclose = ({code: reason}) => ended(reason);
}

function told(message) {
  if (message.token) {
    ({token} = message);
    code = "";
    until = Date.now() + message.seconds_left * 1000;
    return;
  }
  if (message.tab !== state.tab) screen.classList.add("waiting");  // until a picture of this tab is drawn
  state = message;
  show();
}

function show() {
  const url = parsed(state.url);
  const [host, rest] = url?.host ? [url.host, `${url.pathname}${url.search}${url.hash}`] : ["", state.url];
  document.querySelector("#address bdi").textContent = host;
  document.querySelector("#address span").textContent = rest;
  document.querySelector("#address i").hidden = url?.protocol !== "http:";
  find("close-tab").hidden = state.tabs < 2;
  bar.hidden = false;
  ask(state.dialog);
}

let asked = null;  // the question shown last, which may be answered already
function ask(dialog) {
  if (dialog?.id === asked?.id) return;
  asked = dialog;
  if (!dialog) {
    question.close();
    return;
  }
  find("asker").textContent = `A page in the tab of ${parsed(dialog.url)?.host || dialog.url} says`;
  find("message").textContent = dialog.kind === "beforeunload" ? "Leave this page? What you typed may be lost." : dialog.message;
  find("answer").hidden = dialog.kind !== "prompt";
  find("answer").value = dialog.text;
  find("no").hidden = dialog.kind === "alert";
  question.close();
  question.show();  // not as a modal one, which would keep the person from handing the page back
  question.focus();  // and not its field, as the person may be typing into a page of another site
}

function answer(accept) {
  send({type: "answer", id: asked.id, accept, text: find("answer").value});
  question.close();
  keys.focus();
}

let waiting = null, drawing = false;
async function draw(picture) {
  waiting = {picture, from: socket, tab: state.tab};
  if (drawing) return;
  drawing = true;
  while (waiting) {  // only the latest, when they come faster than they are drawn
    const {picture: next, from, tab} = waiting;
    waiting = null;
    const image = await createImageBitmap(next).catch(() => null);
    if (!image || from !== socket || tab !== state.tab) continue;  // another is shown by now
    [screen.width, screen.height] = [image.width, image.height];
    screen.getContext("2d").drawImage(image, 0, 0);
    image.close();
    screen.classList.remove("waiting");
    screen.hidden = false;
    if (notice.hidden) continue;
    say("");
    if (!question.open) keys.focus();
  }
  drawing = false;
}

function ended(reason) {
  if (over) return;
  state = {...state, tab: null, dialog: null};
  ask(null);
  screen.classList.add("waiting");
  if (reason in ENDED || reason === 1000) return finish(ENDED[reason] ?? "You handed the page back. You can close this window.");
  if (!token) return say("The connection failed.", "Try again");
  if (reason === 4002) return say("The page is busy and could not be handed to you yet.", "Try again");
  if (Date.now() >= until) return finish(ENDED[4001]);
  say("The connection was lost. Connecting again…");
  setTimeout(connect, RETRY_SECONDS * 1000);
}

function finish(text) {
  over = true;
  token = null;
  bar.hidden = screen.hidden = true;
  say(text);
}

setInterval(() => {
  const seconds = Math.max(0, Math.round((until - Date.now()) / 1000));
  find("left").textContent = token ? `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")} left` : "";
}, 500);
start.addEventListener("click", () => {
  history.replaceState(null, "", location.pathname);  // so the code does not stay in the address
  say("Connecting…");
  connect();
});
find("hand-back").addEventListener("click", () => send({type: "hand_back"}));
find("close-tab").addEventListener("click", () => {
  if (state.tab !== null) send({type: "close_tab", tab: state.tab});  // else the page is yet to come back
  keys.focus();
});
find("yes").addEventListener("click", () => answer(true));
find("no").addEventListener("click", () => answer(false));
find("answer").addEventListener("keydown", (event) => { if (event.key === "Enter") answer(true); });
question.addEventListener("keydown", (event) => { if (event.key === "Escape") answer(false); });
keys.addEventListener("keydown", (event) => {
  if (event.key !== "F6") return;
  event.preventDefault();
  find("hand-back").focus();
});
window.addEventListener("hashchange", () => location.reload());  // another link, opened in this window
sendKeys(keys, act);
sendMouse(screen, keys, () => state, act);
if (!code) say(ENDED[1008]);
