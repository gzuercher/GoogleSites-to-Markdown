# GoogleSites-to-Markdown – Claude Code Playbook

Scraper that converts a private Google Site into Markdown using Playwright for browser automation.

## Grundhaltung

- Frage nach, statt zu raten. Unsicherheit offen kommunizieren.
- Keine irreversiblen Aktionen ohne explizite Bestätigung (Dateien löschen, pushen, deployen).
- Keine Secrets, Passwörter oder API-Keys in Dateien speichern.
- Änderungen beschreiben bevor sie gemacht werden, wenn sie grösseren Umfang haben.

## Sprache

- Kommunikation mit dem Benutzer: Deutsch
- Entwicklung (Code, Kommentare, Dokumentation, README, Variablen, Funktionen, technische Bezeichner): Englisch
- Commit-Messages: Deutsch, Imperativ ("Füge Validierung hinzu")

## Tech Stack

- **Runtime:** Python 3.10+
- **Browser automation:** Playwright (Chromium)
- **HTML to Markdown:** markdownify
- **Config:** YAML (config.yaml)

## Build & Run

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
python scrape.py
```

## Project layout

```
scrape.py          # Main scraper script
config.yaml        # All configuration
requirements.txt   # Python dependencies
output/            # Generated output (git-ignored)
├── markdown/      # .md files + INDEX.md
├── images/        # Downloaded images
├── files/         # Downloaded documents
└── logs/          # Crawl logs + JSON reports
```

## Key decisions

- Google Sites loads content lazily via JS — the correct content selector is `div[jsname='ZBtY8b']`, not `[role='main']`
- Login uses `page.pause()` (Playwright Inspector) since `input()` does not work in non-interactive shells
- URL normalization with `unquote()` prevents duplicate crawls of percent-encoded URLs
- Flat file naming joins path segments with `-` (configurable via `flat_output`)

## Fehler-Lernen

Wenn du korrigiert wirst, dokumentiere die Lektion in `lessons.md`:
`- [Datum]: [Was falsch war] → [Korrekte Vorgehensweise]`

## Eskalation

Gib eine sichtbare Warnung bei:
- Authentifizierung und Zugriffsrechte
- Personendaten (DSG/DSGVO)
- Umgang mit heruntergeladenen Firmendaten
