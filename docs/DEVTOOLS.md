# How to capture info from Chrome DevTools

Do this in the **same Chrome window** you use for SimTrade (the one started with `--remote-debugging-port=9222`).

---

## A. Run `diagnose` (preferred — no DevTools)

1. **Terminal A** — start Chrome (from project root):

   ```bash
   "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
     --remote-debugging-port=9222 \
     --user-data-dir="$PWD/.chrome-profile"
   ```

2. In that Chrome: log in → start a simulation → stay on the **Trading** page (`Passer un ordre`, `Carnet d'ordres` visible).

3. **Terminal B** — fix venv once if diagnose crashes on `typing_extensions`:

   ```bash
   cd /path/to/simtrade-bot
   rm -rf .venv
   python3.12 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   python -m playwright install chromium
   ```

4. Run diagnose and copy the whole output:

   ```bash
   python -m bot.diagnose
   ```

5. Check the **DIAGNOSE CHECKLIST** at the end — all items should be `[OK]` before `dry_run: false`.

Paste the JSON block (starts with `{ "last_price": ...`) into chat or save as `docs/samples/diagnose-output.txt`. A machine-readable checklist is also written to `artifacts/diagnose_*/checklist.json`.

---

## B. News lines (easy — no DevTools)

While the simulation runs and the **top news bar** shows text:

1. Select the text in the bar with your mouse.
2. Copy (Cmd+C).
3. Paste into a file `docs/samples/news-lines.txt` — **one headline per line**.

Collect **5–10 lines** from one or more runs (different headlines if possible).

For **BioCellTech**: note if the line is **blue** (private / inside info) or **black** (public).

---

## C. News bar HTML (only if we ask — DevTools)

Use this when the bot cannot find the ticker automatically.

### Steps (Chrome on Mac)

1. Open the **Trading** page with the simulation **running**.
2. Wait until the **news bar** under “Marché” has visible text (not empty).
3. Open DevTools: **Cmd + Option + I** (or right-click → **Inspect**).
4. Click the **element picker** (top-left of DevTools, icon like a cursor in a box) — shortcut **Cmd + Shift + C**.
5. Move the mouse over the **news text bar** (the horizontal strip with headlines) and click it once.
6. In the **Elements** panel, the matching `<div>`, `<marquee>`, `<span>`, etc. should be highlighted.
7. **Right-click that highlighted node** in the HTML tree (left side of Elements).
8. Choose **Copy** → **Copy outerHTML**.
9. Paste into `docs/samples/news-ticker.html` (or paste in chat).

### Tips

- Click the **smallest** element that still contains the full scrolling text — not the whole page.
- If the bar is empty, speed up the timeline or wait for the next headline, then repeat.
- You can also try: right-click the news text on the page → **Inspect** — then Copy outerHTML on the highlighted node.

### Confirmed selector (Trading page)

SimTrade uses this structure (your capture is correct):

```html
<div id="simulation_bandeau_Defilant">
  <div class="tickercontainer">
    <div class="mask">
      <ul id="ticker01" class="newsticker">…<li>…</li>…</ul>
    </div>
  </div>
</div>
```

The bot reads `#ticker01` / `#simulation_bandeau_Defilant`. Only 1–3 `<li>` are in the DOM at once (marquee scroll); poll frequently and treat **fingerprint changes** as new headlines.

Example lines (vary by simulation):

```
00:00 Début de la simulation - Ouverture du marché
04:00 Note technique : le prix du blé
09:00 Rappel : Blé de France : AG aujourd'hui à 11h00
18:10 Statistiques : nouvelle baisse des stocks de blé mondial
06:00 Weather market : prévisions alarmistes de sécheresse prolongée aux Etats-Unis
```

BioCellTech: some lines use `<font color="blue">` (inside info) vs black (public) — note color when pasting samples.

---

## D. Intro page HTML (optional)

Only needed if we cannot scrape presentation text reliably.

1. Open the **Présentation** page (before or after launch — text is the same).
2. **Cmd + Option + I** → Elements.
3. Find the main content block (starts around **“Scénario de la simulation”**).
4. In the tree, right-click the parent `<table>` or `<div>` that wraps the scenario sections.
5. **Copy** → **Copy outerHTML** (or **Copy element** if outerHTML is huge — then copy the largest single block you can).
6. Save as `docs/samples/intro-fragment.html`.

Usually **pasting the intro as plain text** (like you already did) is enough.

---

## E. What you do **not** need to copy

| Skip | Why |
|------|-----|
| Full page source (Ctrl+U) | Too large, noisy |
| Network tab / HAR | Not used for UI bot |
| htttrack / site mirror | Breaks login and JS |
| Every simulation’s HTML | Intro text or URL is enough |

---

## Checklist to send

- [ ] `python -m bot.diagnose` output (Trading tab open, Chrome on :9222)
- [ ] `news-lines.txt` — 5–10 pasted headlines
- [ ] `news-ticker.html` — only if asked after diagnose
