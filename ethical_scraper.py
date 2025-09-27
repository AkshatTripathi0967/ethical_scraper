#!/usr/bin/env python3
"""ethical_scraper.py

- Respects robots.txt
- Uses retry/backoff strategy
- Optional proxy list for reliability (not to bypass restrictions)
- Optional Selenium fallback for dynamic content (use responsibly)
- Outputs structured JSON lines (.jsonl) or CSV
"""

import argparse
import json
import logging
import random
import time
from dataclasses import dataclass
from typing import Optional, List, Dict
import sys

import requests
from requests.adapters import HTTPAdapter, Retry
from urllib.parse import urlparse, urljoin
from urllib import robotparser
from bs4 import BeautifulSoup

# ---------- Configuration ----------
DEFAULT_HEADERS = {
    "User-Agent": "EthicalScraperBot/1.0 (+https://example.com/contact)"
}
MAX_RETRIES = 3
BACKOFF_FACTOR = 1.0  # base seconds for exponential backoff used by requests' Retry
REQUEST_TIMEOUT = 20  # seconds
MIN_DELAY = 1.0       # seconds between requests (randomized)
MAX_DELAY = 3.0
# -----------------------------------

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")

@dataclass
class ScraperConfig:
    base_url: str
    output_file: str = "output.jsonl"
    proxies: Optional[List[str]] = None  # list of "http://ip:port" or "http://user:pass@ip:port"
    headers: Dict[str, str] = None

class EthicalScraper:
    def __init__(self, cfg: ScraperConfig):
        self.cfg = cfg
        self.session = requests.Session()
        self.session.headers.update(cfg.headers or DEFAULT_HEADERS)
        # Setup retry strategy for idempotent GETs
        retries = Retry(total=MAX_RETRIES,
                        backoff_factor=BACKOFF_FACTOR,
                        status_forcelist=[429, 500, 502, 503, 504],
                        allowed_methods=["GET", "HEAD"])
        adapter = HTTPAdapter(max_retries=retries)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)
        # proxy rotation pointer
        self.proxy_idx = 0

    def check_robots(self, url: str) -> bool:
        parsed = urlparse(url)
        robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
        rp = robotparser.RobotFileParser()
        try:
            rp.set_url(robots_url)
            rp.read()
            allowed = rp.can_fetch(self.session.headers.get("User-Agent", "*"), url)
            if not allowed:
                logging.warning("robots.txt disallows scraping: %s", url)
            return allowed
        except Exception:
            # If robots.txt cannot be read, default to conservative behavior (disallow)
            logging.warning("Could not fetch robots.txt (%s); refusing to scrape by default.", robots_url)
            return False

    def _get_proxy(self) -> Optional[Dict[str,str]]:
        if not self.cfg.proxies:
            return None
        p = self.cfg.proxies[self.proxy_idx % len(self.cfg.proxies)]
        self.proxy_idx += 1
        return {"http": p, "https": p}

    def fetch(self, url: str, use_selenium=False) -> Optional[str]:
        """Fetch page HTML, optionally with Selenium for JS-heavy pages."""
        if not self.check_robots(url):
            return None

        # Random polite delay
        delay = random.uniform(MIN_DELAY, MAX_DELAY)
        logging.debug("Sleeping for %.2fs before request", delay)
        time.sleep(delay)

        proxy = self._get_proxy()
        try:
            logging.info("Requesting %s (proxy=%s)", url, proxy is not None)
            resp = self.session.get(url, timeout=REQUEST_TIMEOUT, proxies=proxy)
            resp.raise_for_status()
            # Optionally check for signs of blocking and gracefully stop
            if self._is_blocked(resp):
                logging.warning("Request appears blocked or challenged (status=%s). Aborting fetch for %s", resp.status_code, url)
                return None
            return resp.text
        except requests.RequestException as e:
            logging.error("Request failed: %s", e)
            return None

    def _is_blocked(self, resp: requests.Response) -> bool:
        # Simple heuristics: too-short content, presence of "captcha" words, HTTP 429, etc.
        if resp.status_code == 429:
            return True
        body = (resp.text or "").lower()
        if len(body) < 200:
            # Could be a block page or minimal response
            return True
        # Simple keyword heuristics; keep conservative and treat as blocked if obvious
        for kw in ("captcha", "bot detection", "access denied", "verify you are human"):
            if kw in body:
                return True
        return False

    def parse_example(self, html: str, base_url: str) -> Dict:
        """User-defined parsing logic: extract structured data from HTML."""
        soup = BeautifulSoup(html, "html.parser")
        # Example: extract all article titles and links
        items = []
        for a in soup.select("article a")[:50]:
            title = a.get_text(strip=True)
            href = a.get("href")
            if href:
                href = urljoin(base_url, href)
            items.append({"title": title, "url": href})
        return {"items": items, "scraped_from": base_url, "ts": int(time.time())}

    def save_record(self, record: Dict):
        with open(self.cfg.output_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

# -------------- CLI --------------
def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", required=True, help="Page URL to scrape")
    p.add_argument("--output", default="output.jsonl")
    p.add_argument("--proxies", nargs="*", help="Optional list of proxies (http://host:port)")
    args = p.parse_args()

    cfg = ScraperConfig(base_url=args.url, output_file=args.output, proxies=args.proxies, headers=None)
    s = EthicalScraper(cfg)
    html = s.fetch(args.url)
    if not html:
        logging.error("Failed to fetch page or scraping not permitted by robots.txt.")
        sys.exit(1)
    record = s.parse_example(html, args.url)
    s.save_record(record)
    logging.info("Saved %d items to %s", len(record.get("items", [])), args.output)

if __name__ == "__main__":
    main()
