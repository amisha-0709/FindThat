# FindThat

**Find what you remember, even when you don't remember where you saw it.**

FindThat is a personal search engine that runs on your own computer. It searches
your screenshots, documents, browser history and bookmarks together, using plain
language. You describe what you remember instead of guessing a file name or an
exact keyword:

- "that purple project management website I saw last week"
- "hackathon prize I saw last week"
- "that job posting needing LangGraph"
- "an image with coffee on it"

[Quick start](#quick-start) · [Using it](#using-it) · [Privacy](#privacy) ·
[How it works](#how-it-works) · [Developer guide](docs/development.md)

## What it can search

| Source | How it gets in |
|---|---|
| Screenshots and images | Read with on-device text recognition (OCR); a local picture model also sees what is in them; optionally described by Google Gemini |
| Documents (PDF, DOCX, TXT) | Text is extracted, and results point to the matching page or section |
| Browser history and bookmarks | Exported from Chrome with the included extension |

Upload them by hand, or choose folders to watch and new files are indexed for you.

## Quick start

You need **Python 3.10 or newer**.

1. Get the code (or use **Code › Download ZIP** on GitHub and unzip it):

   ```bash
   git clone https://github.com/amisha-0709/FindThat.git
   ```

2. In the `FindThat` folder, start the launcher for your system:

   | System | Web app | Desktop search bar |
   |---|---|---|
   | Windows | double-click `run.bat` | double-click `desktop.bat` |
   | macOS | open `run.command` (first time: right-click › Open) | open `desktop.command` |
   | Linux | `./run.sh` | `./desktop.sh` |

3. Click **Load sample data** and try one of the searches above.
   In the desktop app, the button is under **Settings**.

The first start installs everything, which takes a few minutes. The web app then
opens in your browser at `http://localhost:8501`, reachable from your computer
only.

## Using it

### Web app

- **Search** by typing, or press the microphone, speak, and press it again. You
  can fix the transcribed words before they are searched.
- **Add files** in the sidebar under **Add to your memory**: Chrome exports,
  PDFs, DOCX, TXT or screenshots.
- **Watch folders** in the sidebar to index new files automatically while the
  app runs.
- **Read results**: each shows its source, date, why it matched and related
  items. Titles of Chrome pages are links. **Open original** opens the page or
  file; **Remove from index** forgets it and leaves the original alone.

### Desktop app

The same index in a search bar you can call up from anywhere. It waits in the
system tray.

The window is a record room (see `DESIGN.md`): results are records on the
shelf, the **turntable** on the right is the voice button, the **CD on the
table** opens a glass box to type in (or just start typing), and the player in
the middle shows the pick as a photo, a document, a CD or a record, depending
on what it is, with a note on why it matched.

The room needs Qt WebEngine (`PySide6-WebEngine`, installed by
`requirements.txt` on Windows, macOS 14 or later and 64-bit Intel/AMD Linux).
Elsewhere, or with `FINDTHAT_CLASSIC_UI=1`, the app uses the plain search bar.
To preview the room in a browser with made-up results, run
`python -m http.server -d desktop/web 8765` and open
`http://localhost:8765/?demo`.

| To do this | Use |
|---|---|
| Show or hide the search bar | `Ctrl+Shift+Space` |
| Open it and start listening | `Ctrl+Alt+F` |
| Speak while it is open | `Ctrl+M` or click the turntable |
| Choose, open, hide | `↑` `↓`, `Enter`, `Esc` |
| Quit | **Settings › Quit FindThat**, or the tray icon |

You can also say or type commands: "open", "open the second one",
"only screenshots" (or files, history, bookmarks), "show everything",
"settings", "clear search" and "close".

The player shows the selected result, and the **Why this** card next to it
says why it matched, where it is and when (in the plain search bar, a panel on
the right does this, with related items). When nothing matches well, it says so and
lists the three closest.

To change the shortcuts or speech model, set `FINDTHAT_HOTKEY`,
`FINDTHAT_VOICE_HOTKEY` or `FINDTHAT_WHISPER_MODEL` in `.env`. On macOS,
shortcuts need Accessibility permission for the terminal that starts the app. On
Linux, they need X11.

### Adding your Chrome history and bookmarks

1. Open `chrome://extensions`, turn on **Developer mode**, click
   **Load unpacked** and choose the `extension/` folder.
2. Click the FindThat icon and choose **Import browsing history** (7, 30 or 90
   days) or **Import bookmarks**. Chrome asks for your permission the first time.
3. Add the file it saves in Downloads to FindThat, or watch your Downloads folder.

History is searchable by page title, address and visit time, not by page
contents. If you'd rather not install the extension, copy the `Bookmarks` file
from your Chrome profile folder, rename the copy to `Bookmarks.json` and upload
that.

## Privacy

- Your index stays on your computer, in the `data/` folder.
- Screenshots go to Google Gemini **only if you tick the box** that allows it.
  This needs your own API key: copy `.env.example` to `.env` and add it.
- Pictures are understood by a model on your computer.
- Voice is transcribed on your computer. Recordings are never saved or sent.
- Only folders you choose are watched.
- In the web app, **Privacy** in the sidebar lets you list patterns that are
  never indexed, or delete the whole index.

The internet is used to install FindThat and to download its models once: about
30 MB for search, about 350 MB for pictures when the first one is added, and
about 150 MB for speech the first time you use voice.

## How it works

1. Every source is converted to one common item format and indexed on your computer.
2. A query is read for clues such as dates ("last week"), source type
   ("screenshot") and colours.
3. Matches are found by meaning, by keyword, by shared names, sites or topics,
   and by what a picture shows.
4. Results are ranked, weak ones are held back, and each one says why it matched.

In our [benchmark](docs/benchmark.md) (115 labelled queries over 10,000 items),
the default model puts a right item in the top five for 100 queries, with a
typical search time under 6 ms. Most misses are paraphrases. Details are in the
[developer guide](docs/development.md#search).

## Project

A hackathon MVP, built one pull request per feature.

| Area | Owner |
|---|---|
| Chrome extension, history and bookmarks | Amisha |
| Screenshots | Manish |
| Documents and background indexing | Justin |

To set up a development environment and run the tests, see the
[developer guide](docs/development.md#setup-and-tests).
