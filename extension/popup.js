// FindThat extension popup: export history or bookmarks to a JSON file that
// the FindThat app imports (see ingestion/history.py and ingestion/bookmarks.py).

const EXPORT_VERSION = 1;
const MAX_HISTORY_ITEMS = 5000;
const SKIP = /^(chrome|chrome-extension|about|edge|file|javascript|data):/i;

const statusEl = document.getElementById("status");
const buttons = [...document.querySelectorAll("button")];

function setStatus(text, isError = false) {
  statusEl.textContent = text;
  statusEl.className = isError ? "error" : "";
}

function busy(on) {
  buttons.forEach((b) => (b.disabled = on));
}

// Ask for the permission only when the user clicks: no access before that.
async function ensurePermission(permission) {
  if (await chrome.permissions.contains({ permissions: [permission] })) return true;
  return chrome.permissions.request({ permissions: [permission] });
}

async function collectHistory(days) {
  const startTime = Date.now() - days * 24 * 60 * 60 * 1000;
  const results = await chrome.history.search({ text: "", startTime, maxResults: MAX_HISTORY_ITEMS });
  return results
    .filter((h) => h.url && !SKIP.test(h.url))
    .map((h) => ({
      url: h.url,
      title: h.title || "",
      lastVisitTime: Math.round(h.lastVisitTime || 0),
      visitCount: h.visitCount || 1,
    }));
}

function flattenBookmarks(nodes, path = [], out = []) {
  for (const node of nodes) {
    if (node.url) {
      if (!SKIP.test(node.url)) {
        out.push({ url: node.url, title: node.title || "", dateAdded: node.dateAdded || 0, folder: path.join(" / ") });
      }
    } else if (node.children) {
      flattenBookmarks(node.children, node.title ? [...path, node.title] : path, out);
    }
  }
  return out;
}

async function collectBookmarks() {
  return flattenBookmarks(await chrome.bookmarks.getTree());
}

async function saveExport(kind, entries) {
  const payload = {
    type: "findthat-export",
    version: EXPORT_VERSION,
    exported_at: new Date().toISOString(),
    [kind]: entries,
  };
  // A data: URL survives the popup closing, unlike a blob: URL.
  const json = JSON.stringify(payload);
  const url = "data:application/json;charset=utf-8," + encodeURIComponent(json);
  const date = new Date().toISOString().slice(0, 10);
  await chrome.downloads.download({ url, filename: `findthat-export-${kind}-${date}.json`, saveAs: false });
}

async function run(kind) {
  busy(true);
  try {
    const permission = kind === "history" ? "history" : "bookmarks";
    if (!(await ensurePermission(permission))) {
      setStatus(`Permission to read ${kind} was not granted. Nothing was exported.`, true);
      return;
    }
    setStatus(`Reading ${kind}…`);
    const entries =
      kind === "history"
        ? await collectHistory(Number(document.getElementById("days").value))
        : await collectBookmarks();
    if (!entries.length) {
      setStatus(`No ${kind} found to export.`);
      return;
    }
    await saveExport(kind, entries);
    const noun = kind === "history" ? "page" : "bookmark";
    const plural = entries.length === 1 ? noun : noun + "s";
    setStatus(`Saved ${entries.length} ${plural} to Downloads. Import the file in FindThat.`);
  } catch (err) {
    setStatus(`Export failed: ${err.message || err}`, true);
  } finally {
    busy(false);
  }
}

document.getElementById("history").addEventListener("click", () => run("history"));
document.getElementById("bookmarks").addEventListener("click", () => run("bookmarks"));
