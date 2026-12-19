/* FindThat: the record room. Python (desktop/webview.py) owns searching, voice,
 * commands and opening; this page only draws and forwards what you do.
 * Everything from the index is inserted with textContent, never as HTML. */
"use strict";

const $ = (id) => document.getElementById(id);
const frame = $("win");
const room = $("room");
const q = $("q");
const reduced = matchMedia("(prefers-reduced-motion: reduce)");

const EASE_OUT = "cubic-bezier(0.16, 1, 0.3, 1)";
const EASE_ROOM = "cubic-bezier(0.2, 0.8, 0.2, 1)";
const EASE_IN = "cubic-bezier(0.7, 0, 0.84, 0)";
const HUES = { screenshot: 256, file: 173, history: 36, bookmark: 4 };
const GLYPHS = { screenshot: "S", file: "F", history: "H", bookmark: "B" };
const EXAMPLES = ["hackathon prize money", "that job posting needing LangGraph", "invoices from last month"];
const FILLER = ["#C9C4D9", "#D8D3E4", "#BDB7CF", "#E1DDEA", "#CFCADC", "#B3ADC6", "#DAD6E5"];
const SHELF_WIDTH = 862;
const SPINE_WIDTH = 19;

let api = null;               // the Python bridge
let results = [];
let selected = -1;
let info = { loaded: false, total: 0 };
let searchingTimer = 0;
let pullToken = 0;

/* ---- helpers ----------------------------------------------------------- */
function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

function hash(text) {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619);
  return h >>> 0;
}

function luminance(hue, sat, light) {
  const s = sat / 100, l = light / 100, a = s * Math.min(l, 1 - l);
  const f = (n) => { const k = (n + hue / 30) % 12; return l - a * Math.max(-1, Math.min(k - 3, 9 - k, 1)); };
  const lin = (c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  return 0.2126 * lin(f(0)) + 0.7152 * lin(f(8)) + 0.0722 * lin(f(4));
}
const contrast = (a, b) => (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);

/* One hue per source; lightness varies by title so a run of files is not one
 * block. Text goes dark or white, whichever reads better on that colour. */
function colourOf(hit) {
  const h = hash(hit.id || hit.title);
  const hue = (HUES[hit.source] ?? 250) + ((h >> 9) % 13) - 6;
  const sat = 50 + ((h >> 5) % 14);
  const light = hit.source === "history" ? 56 + (h % 10) : 34 + (h % 14);
  const lum = luminance(hue, sat, light);
  return { css: `hsl(${hue} ${sat}% ${light}%)`, hue, ink: contrast(lum, 0.0072) > contrast(lum, 1) };
}

function animate(node, frames, options) {
  if (!node || !node.animate) return null;
  if (reduced.matches) return node.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 120, fill: "both" });
  return node.animate(frames, { fill: "both", ...options });
}

/* ---- the room fits the window ------------------------------------------ */
function fit() {
  const scale = Math.min(frame.clientWidth / 1600, frame.clientHeight / 893);
  const x = (frame.clientWidth - 1600 * scale) / 2;
  const y = (frame.clientHeight - 893 * scale) / 2;
  room.style.transform = `translate(${x}px, ${y}px) scale(${scale})`;
}

function tick() {
  const now = new Date();
  $("clock").textContent = now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
  $("date").textContent = now.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" });
}

/* ---- the glass text box --------------------------------------------------- */
function openGlass() {
  frame.classList.add("typing");
  $("glass").setAttribute("aria-hidden", "false");
  q.tabIndex = 0;
  q.focus();
}

function closeGlass() {
  frame.classList.remove("typing");
  $("glass").setAttribute("aria-hidden", "true");
  q.tabIndex = -1;
  q.blur();
  frame.focus();
}

/* ---- state ------------------------------------------------------------- */
function setState() {
  const query = q.value.trim();
  let state = "results";
  if (!info.loaded) state = "loading";
  else if (!info.total) state = "empty";
  else if (!query) state = "idle";
  else if (!results.length) state = frame.classList.contains("searching") ? frame.dataset.state : "none";
  frame.dataset.state = state;
  frame.classList.toggle("has-query", Boolean(query));
  $("queryText").textContent = query;
  $("count").textContent = info.loaded ? `${info.total.toLocaleString()} memories` : "Getting ready…";
  $("hintText").textContent = state !== "results" ? ""
    : frame.dataset.view === "wall" ? "Pull a memory from the shelf" : "← → choose · Enter open";

  const title = $("msgTitle"), text = $("msgText"), examples = $("examples");
  examples.replaceChildren();
  if (state === "loading") {
    title.textContent = "Getting ready…";
    text.textContent = "Loading the search model. The first time takes a few seconds.";
  } else if (state === "empty") {
    title.textContent = "Nothing on the shelf yet";
    text.textContent = "Add folders, files, screenshots or Chrome history, or try the sample data.";
    const add = el("button", "solid", "Add files or sample data");
    add.type = "button";
    add.addEventListener("click", () => api && api.settings());
    examples.append(add);
  } else if (state === "idle") {
    title.textContent = "What are you trying to remember?";
    text.textContent = "Use the turntable to say it, or the CD on the table to type it. Screenshots, files, history and bookmarks, all at once.";
    for (const example of EXAMPLES) {
      const b = el("button", "", example);
      b.type = "button";
      b.addEventListener("click", () => { openGlass(); q.value = example; typed(); });
      examples.append(b);
    }
  } else if (state === "none") {
    title.textContent = "Nothing matches yet";
    text.textContent = "Try other words you remember: a place, a colour, a name, or roughly when.";
  }
  if (state !== "results") {
    drawShelf([]);
    document.documentElement.style.setProperty("--tint", "#FFFFFF");
  }
}

/* ---- the shelf ---------------------------------------------------------- */
function drawShelf(list) {
  const spines = $("spines");
  spines.replaceChildren();
  const top = Math.max(...list.map((r) => r.score), 0.0001);
  list.forEach((hit, i) => {
    const { css, ink } = colourOf(hit);
    const spine = el("button", "spine" + (ink ? " ink" : ""));
    spine.type = "button";
    spine.setAttribute("role", "option");
    spine.setAttribute("aria-label", `${hit.title}, ${hit.label}`);
    spine.style.setProperty("--c", css);
    spine.style.height = `${86 + Math.round(28 * (hit.score / top))}px`;
    spine.append(el("span", "label", hit.title), el("span", "glyph", GLYPHS[hit.source] || "•"));
    spine.addEventListener("click", () => choose(i));
    spine.addEventListener("dblclick", () => api && api.open(i));
    spine.addEventListener("mouseenter", () => showTip(spine, hit));
    spine.addEventListener("mouseleave", hideTip);
    spine.addEventListener("focus", () => showTip(spine, hit));
    spine.addEventListener("blur", hideTip);
    spines.append(spine);
    if (i < 30) {
      animate(spine, [{ transform: "scaleY(0)", opacity: 0 }, { transform: "scaleY(1)", opacity: 1 }],
              { duration: 600, delay: i * 18, easing: EASE_OUT, fill: "backwards" });
    }
  });
  // The rest of the shelf holds the rest of your memory, quietly.
  const loading = frame.dataset.state === "loading";
  const spare = Math.max(0, Math.floor(SHELF_WIDTH / SPINE_WIDTH) - list.length);
  for (let i = 0; i < spare; i++) {
    const h = hash(`filler${i}`);
    const filler = el("div", loading ? "filler ghost-spine" : "filler");
    filler.style.setProperty("--h", `${84 + (h % 26)}px`);
    filler.style.setProperty("--c", FILLER[h % FILLER.length]);
    if (list.length && i % 2 === 0) spines.prepend(filler); else spines.append(filler);
  }
}

function showTip(spine, hit) {
  const tip = $("tip");
  tip.replaceChildren(document.createTextNode(hit.title), el("span", "", hit.label));
  tip.style.left = `${Math.max(120, Math.min(SHELF_WIDTH - 120, spine.offsetLeft + spine.offsetWidth / 2))}px`;
  tip.classList.add("show");
}
function hideTip() { $("tip").classList.remove("show"); }

/* ---- covers (wall and sleeves) ----------------------------------------- */
function picture(hit, size) {
  const img = el("img");
  img.alt = "";
  img.decoding = "async";
  img.src = hit.src || `picture/${encodeURIComponent(hit.id)}?w=${size}&h=${size}`;
  return img;
}

function face(hit, size) {
  const { css, hue, ink } = colourOf(hit);
  if (hit.picture) {
    const f = el("div", "face");
    const img = picture(hit, size);
    img.addEventListener("error", () => f.replaceWith(textFace(hit, css)));
    f.append(img);
    return f;
  }
  if (hit.kind === "audio") return coverFace(css, hue, ink, hit.ext || "Audio", hit.title);
  if (hit.kind === "doc") {
    const f = el("div", "face face-paper");
    const ext = el("span", "ext", hit.ext || "DOC");
    ext.style.background = css;
    f.append(ext, el("p", "name", hit.title), el("div", "body", hit.text));
    return f;
  }
  if (hit.web) return coverFace(css, hue, ink, hit.label, hit.site || hit.title, hit.title);
  return textFace(hit, css);
}

function coverFace(css, hue, ink, kind, big, small) {
  const f = el("div", "face face-web" + (ink ? " dark-ink" : ""));
  f.style.background = `linear-gradient(160deg, ${css}, hsl(${hue + 24} 45% 28%))`;
  f.append(el("span", "kind", kind), el("span", "site", big));
  if (small) f.append(el("span", "page", small));
  return f;
}

function textFace(hit, css) {
  const f = el("div", "face face-text");
  f.style.background = `linear-gradient(160deg, ${css}, #2A2440)`;
  f.append(el("span", "kind", hit.label), el("div", "body", hit.text));
  return f;
}

/* ---- the deck: the memory drawn as the thing it is ---------------------- */
/* image → a photo print; doc → sheets of paper; audio → a CD and its case;
 * web page → a record and its sleeve, with the tonearm. */
function buildDeck(hit) {
  const deck = $("deck");
  deck.style.setProperty("--deck-c", colourOf(hit).css);
  deck.replaceChildren();
  const kind = hit.picture ? "image" : hit.kind;
  frame.dataset.kind = kind;

  if (kind === "image" || kind === "text") {
    const back = el("div", "photo rear");
    back.append(el("div", "pic"));
    const front = el("div", "photo");
    const pic = el("div", "pic");
    pic.append(face(hit, 520));
    front.append(pic, el("span", "note", [hit.label, hit.age].filter(Boolean).join(" · ")));
    deck.append(back, front);
    return { front, back, out: { x: 78, y: 14, r: 8 } };
  }
  if (kind === "doc") {
    const back = el("div", "paper rear");
    const front = el("div", "paper");
    front.append(el("span", "ext", hit.ext || "DOC"), el("p", "name", hit.title), el("div", "body", hit.text));
    deck.append(back, front);
    return { front, back, out: { x: 76, y: 10, r: 6 } };
  }
  if (kind === "audio") {
    const cd = el("div", "cd");
    cd.append(el("span", "hole"));
    const front = el("div", "case");
    front.append(face(hit, 500));
    deck.append(cd, front);
    return { front, back: cd, out: { x: 128, y: 0, r: 0 }, spin: true };
  }
  const vinyl = el("div", "vinyl");
  const label = el("div", "label");
  label.append(el("span", "", hit.strength.replace(" match", "")));
  vinyl.append(label);
  const front = el("div", "sleeve");
  front.append(face(hit, 500));
  const arm = el("div", "arm");
  arm.append(el("i", "pv"), el("i", "rd"), el("i", "hd"));
  deck.append(vinyl, front, arm);
  return { front, back: vinyl, out: { x: 128, y: 0, r: 0 }, spin: true, arm };
}

function fillInfo(hit) {
  $("eyebrow").replaceChildren(el("span", "dot s-" + hit.source),
                               document.createTextNode([hit.label, hit.age].filter(Boolean).join(" · ")));
  const title = $("title");
  title.replaceChildren();
  hit.title.split(/\s+/).filter(Boolean).forEach((word, i) => {
    if (i) title.append(" ");
    title.append(el("span", "w", word));
  });
  fitTitle(title);
  $("sub").textContent = [hit.strength, hit.where].filter(Boolean).join(" · ");

  $("reasons").replaceChildren(...(hit.reasons.length ? hit.reasons : ["Close in meaning to what you typed"])
    .map((r) => el("li", "", r)));
  const facts = $("facts");
  facts.replaceChildren();
  for (const [k, v] of [["Where", hit.folder || hit.site], ["Part", hit.location], ["When", hit.age]]) {
    if (v) facts.append(el("dt", "", k), el("dd", "", v));
  }
  $("open").firstChild.textContent = hit.web ? "Open page " : hit.source === "file" ? "Open file " : "Open ";
  document.documentElement.style.setProperty("--tint", `hsl(${colourOf(hit).hue} 70% 97.5%)`);
}

/* Long single words ("HACKATHON", file names) shrink to fit rather than being cut. */
function fitTitle(title) {
  title.style.fontSize = "";
  let size = parseFloat(getComputedStyle(title).fontSize);
  const words = [...title.children];
  const tooBig = () => words.some((w) => w.offsetWidth > title.clientWidth + 1) || title.scrollHeight > title.clientHeight + 2;
  while (size > 22 && tooBig()) {
    size -= 2;
    title.style.fontSize = `${size}px`;
  }
}

function pull(index) {
  const hit = results[index];
  if (!hit) return;
  const token = ++pullToken;
  const pulled = $("pulled");
  const enter = () => {
    if (token !== pullToken) return;
    fillInfo(hit);
    const parts = buildDeck(hit);
    pulled.dataset.id = hit.id;
    animate(parts.front, [{ translate: "0 40px", opacity: 0 }, { translate: "0 0", opacity: 1 }],
            { duration: 600, easing: EASE_OUT });
    const { x, y, r } = parts.out;
    const out = animate(parts.back, [{ translate: "0 0", rotate: "0deg", opacity: 0 },
                                     { translate: `${x}px ${y}px`, rotate: `${r}deg`, opacity: 1 }],
                        { duration: 800, delay: 180, easing: EASE_ROOM });
    if (out && parts.spin && !reduced.matches) {
      out.finished.then(() => {
        if (token !== pullToken) return;
        parts.back.style.translate = `${x}px ${y}px`;
        out.cancel();
        parts.back.animate([{ rotate: "0deg" }, { rotate: "360deg" }], { duration: 6000, iterations: Infinity });
      }, () => {});
    }
    if (parts.arm) setTimeout(() => token === pullToken && parts.arm.classList.add("on"), 650);
    [...$("title").children].forEach((w, i) =>
      animate(w, [{ translate: "0 16px", opacity: 0 }, { translate: "0 0", opacity: 1 }],
              { duration: 600, delay: 150 + i * 50, easing: EASE_OUT }));
    animate($("eyebrow"), [{ opacity: 0 }, { opacity: 1 }], { duration: 500, delay: 150, easing: EASE_OUT });
    animate($("sub"), [{ opacity: 0 }, { opacity: 1 }], { duration: 500, delay: 300, easing: EASE_OUT });
    animate($("why"), [{ translate: "0 14px", opacity: 0 }, { translate: "0 0", opacity: 1 }],
            { duration: 700, delay: 250, easing: EASE_ROOM });
  };
  if (pulled.dataset.id && pulled.dataset.id !== hit.id && !reduced.matches) {
    const leaving = [$("deck"), $("why"), pulled.querySelector(".info")];
    const anims = leaving.map((p) => p.animate([{ opacity: 1, translate: "0 0" }, { opacity: 0, translate: "0 24px" }],
                                               { duration: 200, easing: EASE_IN, fill: "forwards" }));
    anims[0].finished.then(() => { anims.forEach((a) => a.cancel()); enter(); }, () => {});
  } else {
    enter();
  }
}

/* ---- the wall ----------------------------------------------------------- */
function drawWall() {
  const track = $("track");
  track.replaceChildren();
  results.slice(0, 30).forEach((hit, i) => {
    const cover = el("button", "cover");
    cover.type = "button";
    cover.setAttribute("aria-label", `${hit.title}, ${hit.label}`);
    cover.append(face(hit, 280));
    cover.addEventListener("click", () => { choose(i); setView("shelf"); });
    cover.addEventListener("mouseenter", () => caption(hit));
    cover.addEventListener("mouseleave", () => caption(results[selected]));
    track.append(cover);
  });
  focusWall();
}

function caption(hit) {
  $("capTitle").textContent = hit ? hit.title : "";
  $("capMeta").textContent = hit ? [hit.label, hit.age].filter(Boolean).join(" · ") : "";
}

function focusWall() {
  const covers = [...$("track").children];
  covers.forEach((c, i) => c.classList.toggle("focus", i === selected));
  caption(results[selected]);
  const cover = covers[selected];
  if (cover) $("track").style.transform = `translateX(${1025 / 2 - (cover.offsetLeft + cover.offsetWidth / 2)}px)`;
}

function setView(view) {
  frame.dataset.view = view;
  document.querySelectorAll(".mode button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.view === view)));
  setState();
  if (view === "wall") requestAnimationFrame(focusWall);
}

/* ---- talking to Python -------------------------------------------------- */
function typed() {
  clearTimeout(searchingTimer);
  searchingTimer = setTimeout(() => frame.classList.add("searching"), 150);
  if (api) api.typed(q.value);
  if (!q.value.trim()) frame.classList.remove("searching");
  setState();
}

function choose(index) {
  if (api && index >= 0 && index < results.length) api.choose(index);
}

const on = {
  results(json) {
    clearTimeout(searchingTimer);
    frame.classList.remove("searching");
    results = JSON.parse(json);
    selected = -1;
    $("pulled").dataset.id = "";
    setState();
    if (results.length) { drawShelf(results); drawWall(); }
  },
  selected(index) {
    [...$("spines").querySelectorAll(".spine")].forEach((s, i) => {
      s.classList.toggle("picked", i === index);
      if (i === index) s.setAttribute("aria-selected", "true"); else s.removeAttribute("aria-selected");
    });
    selected = index;
    pull(index);
    focusWall();
  },
  status(json) {
    const { text, kind } = JSON.parse(json);
    $("status").textContent = text;
    frame.classList.toggle("error", kind === "error");
  },
  listening(state) {
    frame.dataset.voice = state;
    $("mic").setAttribute("aria-pressed", String(state === "on"));
    $("mic").setAttribute("aria-label", state === "on" ? "Stop listening" : "Speak");
    $("voiceTag").textContent = state === "on" ? "Listening… pause to finish" : state === "busy" ? "Writing it down…" : "Speak";
    q.placeholder = state === "on" ? "Listening… speak, then pause"
      : state === "busy" ? "Writing down what you said…" : "What are you trying to remember?";
  },
  query(text) { if (q.value !== text) { q.value = text; setState(); } },
  source(source) {
    document.querySelectorAll("#chips button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.source === source)));
  },
  info(json) { info = JSON.parse(json); setState(); },
  summoned() {
    document.body.classList.remove("hidden");
    fit();
    if (frame.classList.contains("typing")) { q.focus(); q.select(); } else { frame.focus(); }
  },
  hidden() { document.body.classList.add("hidden"); hideTip(); closeGlass(); },
};

function wire(bridge) {
  api = bridge;
  for (const [name, handler] of Object.entries(on)) bridge[name].connect(handler);
  bridge.ready();
}

/* ---- keys and clicks ---------------------------------------------------- */
q.addEventListener("input", typed);
document.addEventListener("keydown", (e) => {
  const mod = e.ctrlKey || e.metaKey;
  const inBox = document.activeElement === q;
  const onButton = !inBox && e.target.closest && e.target.closest("button");
  if (e.key === "Escape") {
    e.preventDefault();
    if (frame.classList.contains("typing") && frame.dataset.voice === "off") closeGlass();
    else if (api) api.escape();
  } else if (mod && (e.key === "m" || e.key === "M")) { e.preventDefault(); api && api.voice(); }
  else if (mod && e.key === ",") { e.preventDefault(); api && api.settings(); }
  else if (e.key === "ArrowDown" || e.key === "ArrowUp" || (!inBox && (e.key === "ArrowRight" || e.key === "ArrowLeft"))) {
    e.preventDefault();
    if (api) api.key(e.key === "ArrowDown" || e.key === "ArrowRight" ? "down" : "up");
  } else if (e.key === "Enter" && !onButton) {
    e.preventDefault();
    if (api) api.key("enter");
  } else if (!inBox && !onButton && !mod && !e.altKey && e.key.length === 1) {
    // Typing anywhere opens the glass box; "/" opens it without typing.
    if (e.key === "/") e.preventDefault();
    else if (!frame.classList.contains("typing")) q.value = "";
    openGlass();
  }
});
$("mic").addEventListener("click", () => api && api.voice());
$("cdbox").addEventListener("click", () => (frame.classList.contains("typing") ? closeGlass() : openGlass()));
$("queryPill").addEventListener("click", () => { openGlass(); q.select(); });
$("settings").addEventListener("click", () => api && api.settings());
$("close").addEventListener("click", () => api && api.hide());
$("open").addEventListener("click", () => api && api.open(selected));
$("remove").addEventListener("click", () => api && api.remove(selected));
$("deck").addEventListener("dblclick", () => api && api.open(selected));
document.querySelectorAll("#chips button").forEach((b) =>
  b.addEventListener("click", () => { api && api.setSource(b.dataset.source); q.focus(); }));
document.querySelectorAll(".mode button").forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));
$("drag").addEventListener("mousedown", (e) => { if (e.button === 0 && !e.target.closest("button") && api) api.drag(); });
room.addEventListener("mousedown", (e) => {
  // Clicking the empty room closes the glass box, as clicking outside a dialog does.
  if (frame.classList.contains("typing") && !e.target.closest(".glass, button")) closeGlass();
});
addEventListener("resize", fit);
document.addEventListener("contextmenu", (e) => { if (e.target !== q) e.preventDefault(); });

frame.tabIndex = -1;
fit();
tick();
setInterval(tick, 15000);
setState();
if (typeof qt !== "undefined" && qt.webChannelTransport) {
  new QWebChannel(qt.webChannelTransport, (channel) => wire(channel.objects.bridge));
} else if (location.search.includes("demo")) {
  const s = document.createElement("script");
  s.src = "demo.js";
  s.onload = () => wire(window.demoBridge());
  document.body.append(s);
}
