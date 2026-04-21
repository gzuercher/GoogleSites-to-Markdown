#!/usr/bin/env python3
"""
Google Sites to Markdown Scraper

Opens a browser for manual Google login, then crawls all pages
of a Google Site and saves them as Markdown files.

Usage:
    python scrape.py [--config config.yaml]
"""

import argparse
import hashlib
import json
import logging
import re
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse, unquote

import yaml
from markdownify import markdownify as md
from playwright.sync_api import sync_playwright

# File extensions considered downloadable
FILE_EXTENSIONS = {
    '.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx',
    '.odt', '.ods', '.odp', '.csv', '.tsv', '.txt', '.rtf',
    '.zip', '.gz', '.tar', '.7z', '.rar',
}

# Google Drive/Docs export patterns
GDRIVE_PATTERNS = [
    r'drive\.google\.com/file/d/',
    r'docs\.google\.com/(document|spreadsheets|presentation)/d/',
    r'drive\.google\.com/open\?id=',
]


def setup_logging(log_dir: Path) -> logging.Logger:
    """Configure logging to both file and console."""
    log_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_file = log_dir / f"crawl_{timestamp}.log"

    logger = logging.getLogger("gsites_scraper")
    logger.setLevel(logging.DEBUG)

    # File handler — verbose
    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)-7s] %(message)s", datefmt="%H:%M:%S"
    ))

    # Console handler — concise
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    ch.setFormatter(logging.Formatter("%(message)s"))

    logger.addHandler(fh)
    logger.addHandler(ch)

    logger.info(f"Log file: {log_file}")
    return logger


def load_config(config_path: str) -> dict:
    try:
        with open(config_path) as f:
            config = yaml.safe_load(f)
    except FileNotFoundError:
        raise SystemExit(f"Config file not found: {config_path}")

    required = ['site_url', 'output_dir', 'dirs', 'selectors', 'browser', 'max_depth',
                'file_naming', 'request_delay', 'login_wait_timeout']
    missing = [k for k in required if k not in config]
    if missing:
        raise SystemExit(f"Config missing required keys: {', '.join(missing)}")

    return config


def sanitize_filename(name: str) -> str:
    """Convert a string to a safe filename."""
    name = unquote(name)  # Decode %C3%B6 -> ö etc.
    name = re.sub(r'[^\w\s-]', '', name)
    name = re.sub(r'[\s]+', '-', name.strip())
    return name.lower() or "untitled"


def url_to_filepath(url: str, site_url: str, flat: bool = True) -> str:
    """Convert a URL to a relative file path.

    If flat=True, joins path segments with '-' for a flat directory structure.
    E.g. /regeln/auftraege/offerten -> regeln-auftraege-offerten
    """
    site_path = urlparse(site_url).path.rstrip('/')
    page_path = unquote(urlparse(url).path.rstrip('/'))

    # Remove the site base path
    relative = page_path[len(site_path):]
    relative = relative.strip('/')

    if not relative:
        return "index"

    # Sanitize each path segment
    parts = [sanitize_filename(p) for p in relative.split('/')]

    if flat:
        return '-'.join(parts)
    return '/'.join(parts)


def normalize_url(url: str, site_url: str) -> str:
    """Normalize a URL for deduplication (decode percent-encoding, strip trailing slash)."""
    parsed = urlparse(url)
    decoded_path = unquote(parsed.path).rstrip('/')
    return f"{parsed.scheme}://{parsed.netloc}{decoded_path}"


def is_downloadable_file(url: str) -> bool:
    """Check if a URL points to a downloadable file."""
    parsed = urlparse(url)
    path_lower = parsed.path.lower()

    # Check file extension
    for ext in FILE_EXTENSIONS:
        if path_lower.endswith(ext):
            return True

    # Check Google Drive patterns
    for pattern in GDRIVE_PATTERNS:
        if re.search(pattern, url):
            return True

    return False


def discover_pages(page, site_url: str, selectors: dict, logger: logging.Logger) -> set[str]:
    """Find all internal page links on the current page."""
    links = set()
    site_parsed = urlparse(site_url)
    site_base = unquote(site_parsed.path.rstrip('/'))

    elements = page.query_selector_all("a[href]")
    for el in elements:
        href = el.get_attribute("href")
        if not href:
            continue

        full_url = urljoin(page.url, href)
        parsed = urlparse(full_url)

        # Only follow links within the same site
        if parsed.netloc and parsed.netloc != site_parsed.netloc:
            continue

        decoded_path = unquote(parsed.path)
        if not decoded_path.startswith(site_base):
            continue

        # Strip fragments and query params, normalize
        clean_url = normalize_url(full_url, site_url)
        current_normalized = normalize_url(page.url, site_url)
        if clean_url != current_normalized:
            links.add(clean_url)

    logger.debug(f"  Found {len(links)} internal links")
    return links


def extract_content(page, selectors: dict, logger: logging.Logger) -> tuple[str, str]:
    """Extract the page title and main content HTML."""
    title = None
    for sel in [selectors['title'], "h1", "title"]:
        title_el = page.query_selector(sel)
        if title_el:
            title = title_el.inner_text().strip()
            if title:
                break
    title = title or page.title()

    # Google Sites: content is in div[jsname='ZBtY8b'] containing <section> elements.
    # We extract only the sections (excluding footer) for clean content.
    content_html = None
    content_selector_used = None

    # Try the configured selector first
    content_el = page.query_selector(selectors['content'])
    if content_el:
        # Get only the main content sections, exclude footer
        sections = page.query_selector_all(f"{selectors['content']} > section")
        if sections:
            parts = [s.inner_html() for s in sections]
            content_html = "\n".join(parts)
            content_selector_used = f"{selectors['content']} > section ({len(sections)} sections)"
        else:
            content_html = content_el.inner_html()
            content_selector_used = selectors['content']

    # Fallbacks
    if not content_html:
        for sel in ["[role='main']", "main", "#sites-canvas", "article"]:
            el = page.query_selector(sel)
            if el:
                content_html = el.inner_html()
                content_selector_used = sel
                break

    if not content_html:
        content_html = page.query_selector("body").inner_html()
        content_selector_used = "body (fallback)"

    logger.debug(f"  Title: '{title}' | Selector: '{content_selector_used}' | HTML length: {len(content_html)}")
    return title, content_html


def download_image(page, img_url: str, images_dir: Path, logger: logging.Logger) -> str | None:
    """Download an image and return the local filename."""
    try:
        response = page.request.get(img_url)
        if response.status != 200:
            logger.warning(f"  Image HTTP {response.status}: {img_url}")
            return None

        parsed = urlparse(img_url)
        ext = Path(parsed.path).suffix or '.png'
        if len(ext) > 5:
            ext = '.png'

        name_hash = hashlib.md5(img_url.encode()).hexdigest()[:12]
        filename = f"{name_hash}{ext}"

        filepath = images_dir / filename
        body = response.body()
        filepath.write_bytes(body)
        logger.debug(f"  Image saved: {filename} ({len(body)} bytes)")
        return filename

    except Exception as e:
        logger.warning(f"  Image download failed: {img_url} — {e}")
        return None


def download_file(page, file_url: str, files_dir: Path, logger: logging.Logger) -> str | None:
    """Download a linked file and return the local filename."""
    try:
        # For Google Drive links, convert to direct download URL
        download_url = file_url
        gdrive_match = re.search(r'drive\.google\.com/file/d/([^/]+)', file_url)
        if gdrive_match:
            file_id = gdrive_match.group(1)
            download_url = f"https://drive.google.com/uc?export=download&id={file_id}"

        response = page.request.get(download_url)
        if response.status != 200:
            logger.warning(f"  File HTTP {response.status}: {file_url}")
            return None

        # Google Drive returns an HTML warning page for large files
        content_type = response.headers.get('content-type', '')
        if 'text/html' in content_type and gdrive_match:
            logger.warning(f"  Google Drive large-file warning page — skipped: {file_url}")
            return None

        # Try to get filename from Content-Disposition header
        content_disp = response.headers.get('content-disposition', '')
        filename = None
        if 'filename=' in content_disp:
            match = re.search(r'filename[*]?=["\']?(?:UTF-8\'\')?([^"\';\n]+)', content_disp)
            if match:
                filename = unquote(match.group(1).strip())

        # Fallback: derive from URL
        if not filename:
            parsed = urlparse(file_url)
            url_filename = Path(parsed.path).name
            if url_filename and '.' in url_filename:
                filename = unquote(url_filename)
            else:
                # Use hash + guess extension from content type
                content_type = response.headers.get('content-type', '')
                ext_map = {
                    'application/pdf': '.pdf',
                    'application/vnd.openxmlformats-officedocument.wordprocessingml': '.docx',
                    'application/vnd.openxmlformats-officedocument.spreadsheetml': '.xlsx',
                    'application/vnd.openxmlformats-officedocument.presentationml': '.pptx',
                    'text/csv': '.csv',
                }
                ext = '.bin'
                for ct_prefix, ct_ext in ext_map.items():
                    if content_type.startswith(ct_prefix):
                        ext = ct_ext
                        break
                name_hash = hashlib.md5(file_url.encode()).hexdigest()[:12]
                filename = f"{name_hash}{ext}"

        # Ensure unique filename
        filepath = files_dir / filename
        if filepath.exists():
            stem = filepath.stem
            suffix = filepath.suffix
            name_hash = hashlib.md5(file_url.encode()).hexdigest()[:6]
            filepath = files_dir / f"{stem}_{name_hash}{suffix}"

        body = response.body()
        filepath.write_bytes(body)
        logger.info(f"  File saved: {filepath.name} ({len(body)} bytes)")
        return filepath.name

    except Exception as e:
        logger.warning(f"  File download failed: {file_url} — {e}")
        return None


def process_images_in_html(page, html: str, images_dir: Path, download: bool, logger: logging.Logger) -> str:
    """Download images and rewrite src attributes to local paths."""
    if not download:
        return html

    images_dir.mkdir(parents=True, exist_ok=True)
    img_pattern = re.compile(r'<img[^>]+src=["\']([^"\']+)["\']', re.IGNORECASE)

    def replace_src(match):
        full_match = match.group(0)
        img_url = match.group(1)
        absolute_url = urljoin(page.url, img_url)
        local_file = download_image(page, absolute_url, images_dir, logger)
        if local_file:
            # Relative path from markdown/ to images/
            return full_match.replace(img_url, f"../images/{local_file}")
        return full_match

    return img_pattern.sub(replace_src, html)


def process_files_in_html(page, html: str, files_dir: Path, download: bool, logger: logging.Logger) -> str:
    """Download linked files and rewrite href attributes to local paths."""
    if not download:
        return html

    files_dir.mkdir(parents=True, exist_ok=True)
    link_pattern = re.compile(r'<a[^>]+href=["\']([^"\']+)["\']', re.IGNORECASE)

    def replace_href(match):
        full_match = match.group(0)
        href = match.group(1)
        absolute_url = urljoin(page.url, href)

        if not is_downloadable_file(absolute_url):
            return full_match

        local_file = download_file(page, absolute_url, files_dir, logger)
        if local_file:
            # Relative path from markdown/ to files/
            return full_match.replace(href, f"../files/{local_file}")
        return full_match

    return link_pattern.sub(replace_href, html)


def html_to_markdown(html: str, title: str, url: str, include_metadata: bool, filepath_stem: str = "") -> str:
    """Convert HTML to Markdown with optional metadata header and parent link."""
    markdown = md(
        html,
        heading_style="atx",
        bullets="-",
        strip=['script', 'style', 'nav'],
    )

    # Clean up excessive whitespace
    markdown = re.sub(r'\n{3,}', '\n\n', markdown)
    markdown = markdown.strip()

    if include_metadata:
        header = f"""---
title: "{title}"
source: "{url}"
---

"""
        markdown = header + markdown

    # Add parent navigation link at the top
    if filepath_stem and '-' in filepath_stem:
        parent_stem = filepath_stem.rsplit('-', 1)[0]
        parent_parts = parent_stem.split('-')
        parent_label = parent_parts[-1].title()
        markdown = f"[← {parent_label}]({parent_stem}.md)\n\n{markdown}"
    elif filepath_stem and filepath_stem != "index":
        markdown = f"[← Index](INDEX.md)\n\n{markdown}"

    return markdown


def wait_for_login(page, site_url: str, timeout: int):
    """Wait for the user to complete login and reach the site."""
    print("\n" + "=" * 60)
    print("MANUAL LOGIN REQUIRED")
    print("=" * 60)
    print(f"\nPlease log in to your Google account in the browser window.")
    print(f"The script will continue automatically once the site loads.")
    print(f"\nTarget: {site_url}")
    print(f"Timeout: {timeout} seconds")
    print("=" * 60)
    print("\n  A Playwright Inspector window has appeared.")
    print("  1. Log in to Google in the browser window")
    print("  2. Once you see the Google Site, click the green \u25b6 Resume button")
    print("     in the Playwright Inspector.")
    print("  3. To CANCEL, simply close the browser window.\n")
    page.pause()

    # Check if browser was closed (login aborted)
    if page.is_closed():
        raise SystemExit("Login aborted — browser was closed.")

    # Check if still on login page (user clicked Resume without completing login)
    if "accounts.google.com" in page.url:
        print(f"  Still on login page. Navigating to site...")
        page.goto(site_url, wait_until="networkidle", timeout=30000)

    # Final check — if still not on the site, abort
    if "sites.google.com" not in page.url:
        raise SystemExit(f"Login failed — not on site. Current URL: {page.url}")

    print(f"  Resumed! Current URL: {page.url}")
    print(f"  Continuing with crawl...\n")


def generate_index(md_dir: Path, all_pages: list, logger: logging.Logger):
    """Generate INDEX.md grouped by section (first path segment), with links."""
    sections = defaultdict(list)
    root_pages = []

    for title, url, filepath in all_pages:
        filename = filepath.stem
        parts = filename.split('-', 1)
        if len(parts) > 1 and filename != "index":
            section = parts[0]
            sections[section].append((title, filepath.name))
        else:
            root_pages.append((title, filepath.name))

    lines = ["# Site Index\n\n"]
    lines.append(f"*Crawled: {datetime.now().strftime('%Y-%m-%d %H:%M')} — {len(all_pages)} Seiten total*\n\n")

    if root_pages:
        for title, filename in sorted(root_pages, key=lambda x: x[0]):
            lines.append(f"- [{title}]({filename})\n")
        lines.append("\n")

    for section in sorted(sections.keys()):
        section_title = section.replace('-', ' ').title()
        lines.append(f"## {section_title}\n\n")
        for title, filename in sorted(sections[section], key=lambda x: x[0]):
            lines.append(f"- [{title}]({filename})\n")
        lines.append("\n")

    index_path = md_dir / "INDEX.md"
    index_path.write_text(''.join(lines), encoding='utf-8')
    logger.info(f"Index: {index_path} ({len(sections)} sections)")


def write_crawl_report(log_dir: Path, results: list, logger: logging.Logger):
    """Write a JSON report of the crawl for programmatic analysis."""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = log_dir / f"report_{timestamp}.json"

    successes = [r for r in results if r['status'] == 'ok']
    errors = [r for r in results if r['status'] == 'error']
    skipped = [r for r in results if r['status'] == 'skipped']

    report = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "summary": {
            "total_visited": len(results),
            "success": len(successes),
            "errors": len(errors),
            "skipped": len(skipped),
        },
        "pages": results,
    }

    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    logger.info(f"Crawl report: {report_path}")

    # Print summary
    logger.info("")
    logger.info("=" * 50)
    logger.info(f"CRAWL COMPLETE")
    logger.info(f"  Success: {len(successes)}")
    if errors:
        logger.info(f"  Errors:  {len(errors)}")
        for e in errors:
            logger.info(f"    - {e['url']}: {e['error']}")
    if skipped:
        logger.info(f"  Skipped: {len(skipped)} (duplicates/redirects)")
    logger.info("=" * 50)


def crawl(config: dict):
    """Main crawl function."""
    site_url = config['site_url'].rstrip('/')
    output_dir = Path(config['output_dir'])
    dirs = config['dirs']
    md_dir = output_dir / dirs['markdown']
    images_dir = output_dir / dirs['images']
    files_dir = output_dir / dirs['files']
    log_dir = output_dir / dirs['logs']
    selectors = config['selectors']
    max_depth = config['max_depth']

    # Create all directories
    for d in [md_dir, images_dir, files_dir, log_dir]:
        d.mkdir(parents=True, exist_ok=True)

    logger = setup_logging(log_dir)

    logger.info(f"Site:     {site_url}")
    logger.info(f"Output:   {output_dir.resolve()}")
    logger.info(f"  markdown: {md_dir.relative_to(output_dir)}/")
    logger.info(f"  images:   {images_dir.relative_to(output_dir)}/")
    logger.info(f"  files:    {files_dir.relative_to(output_dir)}/")
    logger.info(f"  logs:     {log_dir.relative_to(output_dir)}/")
    logger.info(f"Max depth: {'unlimited' if max_depth < 0 else max_depth}")
    logger.info("")

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            channel="chromium",
            slow_mo=config['browser']['slow_mo'],
            args=["--start-maximized"],
        )
        context = browser.new_context(
            viewport={"width": 1280, "height": 900},
            no_viewport=True,
        )
        page = context.new_page()

        page.goto(site_url, wait_until="networkidle")

        if "accounts.google.com" in page.url or "signin" in page.url:
            wait_for_login(page, site_url, config['login_wait_timeout'])
        else:
            page.wait_for_selector(selectors['content'], timeout=10000)

        # BFS crawl
        visited = set()
        queued = {normalize_url(site_url, site_url)}
        queue = [(site_url, 0)]  # (url, depth)
        all_pages = []
        crawl_results = []

        while queue:
            current_url, depth = queue.pop(0)
            normalized = normalize_url(current_url, site_url)

            if normalized in visited:
                continue
            if max_depth >= 0 and depth > max_depth:
                crawl_results.append({"url": normalized, "status": "skipped", "reason": "max_depth"})
                continue

            visited.add(normalized)

            logger.info(f"[{len(visited)}] {normalized}")
            logger.debug(f"  Depth: {depth} | Queue remaining: {len(queue)}")

            try:
                if page.is_closed():
                    logger.warning("Browser closed — aborting crawl.")
                    break
                page.goto(current_url, wait_until="networkidle", timeout=30000)

                # Detect session expiry (Google login redirect)
                if "accounts.google.com" in page.url:
                    logger.error("Session expired — Google login redirect detected. Aborting crawl.")
                    crawl_results.append({"url": normalized, "status": "error", "error": "session expired"})
                    break

                page.wait_for_selector(selectors['content'], timeout=10000)

                # Google Sites loads content lazily via JS.
                # Wait until the content container has any visible content.
                try:
                    page.wait_for_function(
                        """() => {
                            const container = document.querySelector("div[jsname='ZBtY8b']");
                            if (!container) return false;
                            const sections = container.querySelectorAll('section');
                            // Accept pages with sections (even short ones) or any text
                            return sections.length > 0 || container.innerText.trim().length > 0;
                        }""",
                        timeout=15000,
                    )
                except Exception:
                    # Timeout on JS wait — continue anyway and extract whatever is available
                    logger.warning(f"  JS content wait timed out — extracting available content")
            except Exception as e:
                error_msg = str(e).split('\n')[0]
                if "Target closed" in error_msg or "Browser closed" in error_msg:
                    logger.warning("Browser closed — aborting crawl.")
                    break
                logger.warning(f"  ERROR: {error_msg}")
                crawl_results.append({"url": normalized, "status": "error", "error": error_msg})
                continue

            # Extract content
            title, html = extract_content(page, selectors, logger)

            # Process images
            html = process_images_in_html(
                page, html, images_dir, config['download_images'], logger
            )

            # Process file downloads
            html = process_files_in_html(
                page, html, files_dir, config.get('download_files', False), logger
            )

            # Determine output path
            flat = config.get('flat_output', True)
            if config['file_naming'] == 'title':
                file_stem = sanitize_filename(title)
            else:
                file_stem = url_to_filepath(normalized, site_url, flat=flat)
            filepath = md_dir / f"{file_stem}.md"
            if filepath.exists():
                counter = 2
                while (md_dir / f"{file_stem}_{counter}.md").exists():
                    counter += 1
                filepath = md_dir / f"{file_stem}_{counter}.md"
                logger.warning(f"  Filename collision — using {filepath.name}")

            # Convert to markdown
            markdown = html_to_markdown(
                html, title, normalized, config['include_metadata'],
                filepath_stem=file_stem if flat else ""
            )
            filepath.parent.mkdir(parents=True, exist_ok=True)
            filepath.write_text(markdown, encoding='utf-8')
            all_pages.append((title, normalized, filepath))
            crawl_results.append({
                "url": normalized,
                "status": "ok",
                "title": title,
                "file": str(filepath.relative_to(output_dir)),
                "size_bytes": filepath.stat().st_size,
            })
            logger.info(f"  -> {filepath.relative_to(output_dir)}")

            # Discover linked pages
            new_links = discover_pages(page, site_url, selectors, logger)
            for link in new_links:
                norm_link = normalize_url(link, site_url)
                if norm_link not in visited and norm_link not in queued:
                    queue.append((link, depth + 1))
                    queued.add(norm_link)

            time.sleep(config['request_delay'])

        browser.close()

    # Generate navigation and report
    logger.info("")
    generate_index(md_dir, all_pages, logger)
    write_crawl_report(log_dir, crawl_results, logger)

    # Final stats
    img_count = len(list(images_dir.glob('*'))) if images_dir.exists() else 0
    file_count = len(list(files_dir.glob('*'))) if files_dir.exists() else 0
    logger.info(f"  Images:  {img_count}")
    logger.info(f"  Files:   {file_count}")


def main():
    parser = argparse.ArgumentParser(description="Scrape a Google Site to Markdown")
    parser.add_argument(
        "--config", default="config.yaml",
        help="Path to config file (default: config.yaml)"
    )
    args = parser.parse_args()

    config = load_config(args.config)
    crawl(config)


if __name__ == "__main__":
    main()
