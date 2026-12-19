/* A stand-in for the Python bridge, to look at the page in a browser:
 *   python -m http.server -d desktop/web 8765   then open  http://localhost:8765/?demo
 * Made-up items on example domains; nothing here is real data. */
"use strict";

function shot(a, b, label) {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="420" height="420" viewBox="0 0 420 420">
<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${a}"/><stop offset="1" stop-color="${b}"/></linearGradient></defs>
<rect width="420" height="420" fill="url(#g)"/><rect x="28" y="28" width="364" height="34" rx="8" fill="#fff" opacity=".85"/>
<rect x="28" y="84" width="230" height="16" rx="4" fill="#fff" opacity=".7"/><rect x="28" y="112" width="300" height="12" rx="4" fill="#fff" opacity=".45"/>
<rect x="28" y="134" width="260" height="12" rx="4" fill="#fff" opacity=".45"/><rect x="28" y="190" width="364" height="190" rx="12" fill="#fff" opacity=".22"/>
<text x="46" y="300" font-family="Helvetica, Arial" font-weight="800" font-size="44" fill="#fff">${label}</text></svg>`;
  return "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
}

const DEMO = [
  { source: "screenshot", title: "Hackathon prize money ₹50,000", age: "2 days ago", score: .74, strength: "Strong match",
    reasons: ["Mentions hackathon", "Mentions prize", "From the last week"], folder: "~/Pictures/Screenshots", picture: true, src: shot("#6B4FD8", "#E2574C", "₹50,000"),
    text: "Build Week hackathon · First prize ₹50,000 · Submissions close Friday" },
  { source: "history", title: "Acme Labs – AI Engineer Intern (LangGraph)", age: "5 days ago", score: .61, strength: "Strong match", web: true, site: "jobs.example.com",
    reasons: ["Mentions hackathon in the page", "Visited 3 times"], text: "Internship working with LangGraph agents and retrieval." },
  { source: "file", title: "Team notes – hackathon plan.docx", age: "1 week ago", score: .55, strength: "Strong match", ext: "DOCX", folder: "~/Documents/Hackathon",
    location: "page 2", reasons: ["Mentions hackathon", "Mentions plan"], text: "Day 1: ingestion for screenshots and files. Day 2: search and ranking. Day 3: the desktop app, demo and the pitch. Prize pool and judging criteria are in the email from the organisers." },
  { source: "bookmark", title: "Build Week — rules and judging", age: "3 weeks ago", score: .49, strength: "Good match", web: true, site: "buildweek.example.org",
    reasons: ["Saved as a bookmark", "Mentions judging"], text: "Rules, judging criteria and the prize pool." },
  { source: "screenshot", title: "Whiteboard: architecture diagram", age: "yesterday", score: .44, strength: "Good match", picture: true, src: shot("#1F9C8E", "#16131F", "infra"),
    reasons: ["Read from the picture: search, index"], folder: "~/Desktop", text: "Chrome extension → ingestion → SQLite + vectors → hybrid ranking" },
  { source: "file", title: "Invoice March 2026.pdf", age: "1 month ago", score: .38, strength: "Good match", ext: "PDF", folder: "~/Downloads",
    location: "page 1", reasons: ["Close in meaning"], text: "Invoice #2026-031 · Total due ₹12,400 · Due 31 March" },
  { source: "history", title: "Model2Vec: fast static embeddings", age: "4 days ago", score: .33, strength: "Possible match", web: true, site: "docs.example.com",
    reasons: ["Close in meaning"], text: "Distilled sentence embeddings that run on a CPU in microseconds." },
  { source: "bookmark", title: "Design inspiration – record shelves", age: "2 months ago", score: .3, strength: "Possible match", web: true, site: "gallery.example.net",
    reasons: ["Saved as a bookmark"], text: "A wall of record sleeves." },
  { source: "screenshot", title: "Flight confirmation BLR → DEL", age: "3 weeks ago", score: .27, strength: "Possible match", picture: true, src: shot("#E39A2D", "#E2574C", "BLR→DEL"),
    reasons: ["Read from the picture"], folder: "~/Pictures/Screenshots", text: "Booking reference QX7P2L · 14 Jan · Seat 14C" },
  { source: "file", title: "Pitch deck draft.pptx", age: "6 days ago", score: .25, strength: "Possible match", ext: "PPTX", folder: "~/Documents/Hackathon",
    location: "slide 4", reasons: ["Close in meaning"], text: "Problem: you saw it somewhere, you can't find it. Solution: one search over everything you've seen." },
  { source: "history", title: "Whisper on-device speech recognition", age: "1 week ago", score: .22, strength: "Possible match", web: true, site: "blog.example.com",
    reasons: ["Close in meaning"], text: "Running speech to text locally." },
  { source: "file", title: "Demo day pitch music.mp3", age: "3 days ago", score: .21, strength: "Possible match", ext: "MP3", folder: "~/Music",
    reasons: ["Mentions demo day"], text: "Background track for the pitch video." },
  { source: "file", title: "Receipts 2026.xlsx", age: "2 weeks ago", score: .2, strength: "Possible match", ext: "XLSX", folder: "~/Documents/Money",
    reasons: ["Close in meaning"], text: "Coffee 180 · Cab 420 · Domain 899" },
].map((r, i) => ({ id: "demo" + i,
                   kind: r.web || r.source === "history" || r.source === "bookmark" ? "web"
                     : r.source === "screenshot" ? (r.picture ? "image" : "text")
                     : /^(MP3|M4A|WAV|FLAC|OGG|AAC)$/.test(r.ext || "") ? "audio" : "doc", label: { screenshot: "Screenshot", file: "File", history: "Chrome history", bookmark: "Bookmark" }[r.source],
                   where: r.location || "", web: false, picture: false, location: "", ...r }));

window.demoBridge = function demoBridge() {
  const signal = () => { const fns = []; return { connect: (f) => fns.push(f), emit: (...a) => fns.forEach((f) => f(...a)) }; };
  const b = {};
  for (const name of ["results", "selected", "status", "listening", "query", "source", "info", "summoned", "hidden"]) b[name] = signal();
  let shown = [], row = -1, source = "", text = "", voice = "off";
  const status = (t, kind = "") => b.status.emit(JSON.stringify({ text: t, kind }));
  const search = () => {
    const words = text.toLowerCase().split(/\s+/).filter(Boolean);
    shown = !words.length ? [] : DEMO.filter((r) => !source || r.source === source);
    b.results.emit(JSON.stringify(shown));
    row = shown.length ? 0 : -1;
    if (shown.length) b.selected.emit(0);
    status(shown.length ? `${shown.length} matches · 6 ms` : words.length ? "Nothing matches yet." : "");
  };
  Object.assign(b, {
    ready() {
      b.info.emit(JSON.stringify({ loaded: true, total: 1482 }));
      b.summoned.emit();
      const start = new URLSearchParams(location.search).get("q");
      if (start) { text = start; b.query.emit(text); search(); }
    },
    typed(t) { text = t; clearTimeout(this._t); this._t = setTimeout(search, 150); },
    key(k) {
      if (k === "enter") return status(`Would open: ${shown[row]?.title ?? "nothing"}`);
      if (!shown.length) return;
      row = (row + (k === "down" ? 1 : -1) + shown.length) % shown.length;
      b.selected.emit(row);
    },
    choose(i) { row = i; b.selected.emit(i); },
    open(i) { status(`Would open: ${shown[i]?.title ?? "nothing"}`); },
    remove(i) { shown.splice(i, 1); b.results.emit(JSON.stringify(shown)); if (shown.length) b.selected.emit(0); },
    setSource(s) { source = s; b.source.emit(s); search(); },
    voice() {
      voice = voice === "off" ? "on" : "off";
      b.listening.emit(voice);
      status(voice === "on" ? "Listening… speak, then pause. Esc cancels." : "");
    },
    escape() { if (voice !== "off") { voice = "off"; b.listening.emit("off"); status("Voice cancelled."); } },
    settings() { status("Settings would open here."); },
    hide() { status("The window would hide."); },
    drag() {},
  });
  return b;
};
