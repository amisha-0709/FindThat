# FindThat design: the record room

The desktop search window, in `desktop/web/`. It follows a record-room
reference: a pale lilac listening room with a long shelf of records, a
turntable on the cabinet to the right, and a round table with a CD on it. Your
memories are the records. The shelf lists results by relevance, and the player
in the middle shows the one you picked, with a short note on why it was picked.

Direction: **calm, tactile, exact.** Light and soft, one purple accent, and
motion only where something changes state.

## The room's objects

| Object | Where | What it does |
|---|---|---|
| Turntable | cabinet, right wall | the voice button (`Ctrl+M`): click to speak |
| CD on the table | round table, front | opens the glass text box (or just start typing, or `/`) |
| Player | middle of the back wall | the picked result; its look follows the kind of item |
| Shelf | ledge along the back wall | one spine per result, best on the left |
| ← button | bottom left | hides the window (`Esc`) |
| Wall / Shelf | top bar | Wall shows the top results as large covers in a row |

The player changes with the kind of item:

| Kind | Shown as |
|---|---|
| Image (screenshot, PNG, JPG…) | the picture as a photo print, a second print behind it |
| Document (PDF, DOCX, text, code) | a paper sheet with the first lines, a second sheet behind |
| Audio (MP3, WAV, FLAC…) | a CD in its case; the disc spins out of the case |
| Web page (history, bookmark) | a record sleeve with the site; the vinyl slides out and the tonearm drops on |

## User journey

1. A hotkey (`Ctrl+Shift+Space`) opens the room. Typing anywhere opens the
   glass box; clicking the turntable starts listening.
2. Searching starts while you type, 150 ms after the last key.
3. Results go on the shelf: the colour is the source, the height the match
   strength. The best one is pulled into the player straight away.
4. Hover a spine for its title; click it, or use ← →, to pull it out.
5. The info block shows the source, age and title. The **Why this** card lists
   the reasons, the folder, the page or part, and when.
6. **Open** (`Enter`) launches the original and hides the window. **Remove**
   takes it out of the index only.

## Tokens

### Colour

The room is drawn in SVG, not photographed: the lilac wall (`#E9E6F3` to
`#DCD8EA`), the darker side walls and the floor, the chrome chair and table.
A multiply tint layer washes the room in the picked item's hue
(`hsl(hue 70% 97.5%)`).

| Token | Value | Use |
|---|---|---|
| `--ink` | `#17181C` | titles, text |
| `--soft` | `rgba(23,24,28,.52)` | meta and hints |
| `--line` | `rgba(23,24,28,.10)` | borders |
| `--accent` | `#6E56CF` (hover `#5B45B8`) | Open, focus ring |
| `--rec` | `#D8443C` | listening |
| glass | `rgba(255,255,255,.5)` + blur 22px, saturate 170% | text box, Why card |

| Source | Base |
|---|---|
| Screenshot | `#7A5CE0` |
| File | `#1F9C8E` |
| History | `#E39A2D` |
| Bookmark | `#E2574C` |

Spines vary the lightness by a hash of the title. Text on them is white or
`--ink`, whichever has the better contrast.

### Type

- **Manrope** (variable 200-800) for everything; the title is 800, tracking
  -0.035em, line height 0.95, upper case, and shrinks to fit.
- **JetBrains Mono** for labels, 10-11 px, upper case, tracking 0.08em.
- Both are bundled under `desktop/web/fonts/` (SIL Open Font License, files
  included). Nothing is downloaded.

### Size

- Window 1440 × 804, or smaller to fit the screen. The room is laid out in
  1600 × 893 units and scaled to fit, so every object keeps its place.

### Motion

| Token | Duration | Use |
|---|---|---|
| `--t-micro` | 160 ms | hover, press |
| `--t-standard` | 280 ms | view switch, glass box, tooltip |
| `--t-emphasis` | 600 ms | the pull-out |
| `--t-cinematic` | 900 ms | first results after opening |

Easings: out `cubic-bezier(0.16,1,0.3,1)` for entering, in
`cubic-bezier(0.7,0,0.84,0)` for leaving (70% of the entry time), room
`cubic-bezier(0.2,0.8,0.2,1)` for objects sliding out.

A pull-out, 1 s or less:

1. The old object leaves (200 ms, ease in).
2. The front object rises 40 px into place (600 ms).
3. The back object slides out from behind it (800 ms, 180 ms delay): the disc,
   the vinyl or the second print. Discs then spin slowly; the tonearm drops on
   after 650 ms.
4. Title words rise 50 ms apart; the Why card fades in last.

Listening: the turntable's LED and tag turn red, the arm swings onto the
platter and it spins. Transcribing: the LED turns amber and the platter slows.

Only opacity, transform and filter are animated. With `prefers-reduced-motion`
everything becomes a 120 ms fade and nothing spins.

## States

| State | What shows |
|---|---|
| Loading | pale spines shimmer; "Getting your memory ready…" |
| Empty index | "Your memory is empty." and a button to Settings |
| No query | pale spines fill the shelf; three example searches |
| Results | shelf plus the pulled-out best result |
| No results | "Nothing matches yet. Try other words you remember." |
| Listening / transcribing | turntable states above; the hint line says what to do |
| Error | the message in the hint line, in `--rec` |

## Rules

- Titles and text come from web pages and files. They're inserted with
  `textContent` only. The Content Security Policy allows only the page's own
  scripts, styles and fonts, and pictures from the app or `data:` URLs.
- The page never navigates; the app opens links and files itself.
- Every control works from the keyboard and has a visible focus ring.
- Text contrast is at least 4.5:1, including on the glass.
- `FINDTHAT_CLASSIC_UI=1` brings back the plain search bar, which is also used
  where Qt WebEngine isn't installed.
