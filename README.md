# GoogleSites-to-Markdown

Scrape a private Google Site into clean Markdown files, including images and linked documents.

## How it works

```
┌──────────────┐      ┌──────────────┐      ┌─────────────────────────┐
│  Google Site  │ ───► │  Playwright   │ ───► │  output/                │
│  (private)    │      │  (Chromium)   │      │  ├── markdown/  (.md)   │
│               │      │  manual login │      │  ├── images/            │
└──────────────┘      └──────────────┘      │  ├── files/    (PDF…)   │
                                             │  └── logs/     (.json)  │
                                             └─────────────────────────┘
```

1. Opens a Chromium browser and redirects to Google login
2. You log in manually (supports 2FA)
3. The script crawls all pages (BFS) within the site
4. Each page is saved as Markdown with parent navigation links
5. Images and linked files (PDF, DOCX, etc.) are downloaded locally

## Quick Start

```bash
python3 -m venv .venv
source .venv/bin/activate      # bash/zsh
# source .venv/bin/activate.fish  # fish
pip install -r requirements.txt
playwright install chromium
```

Edit `config.yaml` to set your site URL, then:

```bash
python scrape.py
```

## Configuration

All settings are in `config.yaml`:

| Setting | Description | Default |
|---|---|---|
| `site_url` | URL of the Google Site | *(required)* |
| `output_dir` | Root output directory | `output` |
| `download_images` | Save images locally | `true` |
| `download_files` | Save linked files (PDF, DOCX…) | `true` |
| `max_depth` | Crawl depth (`-1` = unlimited) | `-1` |
| `request_delay` | Seconds between requests | `1.5` |
| `flat_output` | Flat file naming (`regeln-sicherheit-passwoerter.md`) | `true` |
| `file_naming` | `"path"` or `"title"` | `"path"` |
| `include_metadata` | YAML frontmatter in Markdown | `false` |

## Output structure

```
output/
├── markdown/          # All .md files + INDEX.md
│   ├── INDEX.md       # Overview grouped by section
│   ├── index.md       # Homepage
│   ├── regeln-sicherheit-passwoerter.md
│   └── …
├── images/            # Downloaded images
├── files/             # Downloaded documents (PDF, DOCX, XLSX…)
└── logs/              # Crawl logs and JSON reports
    ├── crawl_20260420_160209.log
    └── report_20260420_161104.json
```

## Login flow

The script uses Playwright Inspector for the login step:

1. A browser window and the Playwright Inspector open
2. Log in to Google in the browser (2FA supported)
3. Click the green **Resume** button in the Inspector
4. To cancel, close the browser window

## Scope

The crawler stays strictly within the configured Google Site. External links are preserved in Markdown but not followed or downloaded.

## License

[MIT](LICENSE) — Raptus AG
