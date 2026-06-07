#!/usr/bin/env python3
"""
GitDorker — Multi-engine dorking tool for exposed .git and .env files.

Searches DuckDuckGo, Google, Bing, and Startpage for exposed:
  • .git repositories  (dumpable with git-dumper / gitdump)
  • .env files         (credentials, API keys, secrets)

Each dork query is expanded into 2–3 concatenation variants (AND/OR/bracket
syntax, implicit-AND, bare keywords) to maximise coverage.

Usage:
  python gitdorker.py --site example.com
  python gitdorker.py                              # web-wide
  python gitdorker.py --search-query "secret" -q   # quiet mode

Scrapes public search pages with cloudscraper; no API keys required.
"""
import argparse
import concurrent.futures
import random
import re
import sys
import threading
import time
from urllib.parse import urlparse

import requests
try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None


# ---------------------------------------------------------------------------
# Dork queries — 12 .git + 12 .env = 24
# ---------------------------------------------------------------------------

GIT_DORKS = [
    'inurl:.git AND ("HEAD" OR "config")',
    'inurl:.git AND ("index" OR "description" OR "hooks")',
    'inurl:.git/config AND ("[core]" OR "repositoryformatversion")',
    'inurl:.git/HEAD AND "ref:"',
    'intitle:"index of" ".git"',
    'inurl:.git AND "refs/heads"',
    'inurl:.gitignore AND ("node_modules" OR "vendor" OR ".env")',
    'ext:git AND "[core]" AND "repositoryformatversion"',
    'inurl:.git AND "objects" AND "pack"',
    'inurl:"/.git/" AND ("HEAD" OR "config")',
    'inurl:.git AND "logs" AND "HEAD"',
    'inurl:.git/info/refs',
]

ENV_DORKS = [
    'inurl:.env AND ("DB_" OR "DATABASE" OR "PASSWORD")',
    'inurl:.env AND ("API_KEY" OR "SECRET" OR "TOKEN")',
    'inurl:.env AND ("APP_KEY" OR "APP_SECRET" OR "APP_ENV")',
    'ext:env AND ("DB_PASSWORD" OR "DB_HOST" OR "DB_USERNAME")',
    'intitle:"index of" ".env"',
    'inurl:.env AND "AWS_"',
    'inurl:.env.example AND ("DB_" OR "API_KEY" OR "SECRET")',
    'inurl:.env AND ("production" OR "development" OR "staging")',
    'inurl:.env.bak OR inurl:.env.old OR inurl:.env.save OR inurl:.env.local',
    'inurl:.env AND ("MAIL_" OR "EMAIL_" OR "SMTP")',
    'inurl:.env AND ("STRIPE" OR "PAYPAL" OR "TOKEN")',
    'ext:env AND ("APP_KEY" OR "APP_ENV" OR "APP_DEBUG")',
]

DEFAULT_DORKS = GIT_DORKS + ENV_DORKS


# Bare-keyword equivalents for DuckDuckGo
GIT_DDG = [
    '.git HEAD config',
    '.git index description hooks',
    '.git config core repositoryformatversion',
    '.git HEAD ref',
    'index of .git',
    '.git refs heads',
    '.gitignore node_modules .env',
    '.git core repositoryformatversion',
    '.git objects pack',
    '.git HEAD config directory',
    '.git logs HEAD',
    '.git info refs',
]

ENV_DDG = [
    '.env DB DATABASE PASSWORD',
    '.env API KEY SECRET TOKEN',
    '.env APP KEY APP SECRET',
    'DB PASSWORD DB HOST env',
    'index of .env',
    '.env AWS secret',
    '.env example DB API KEY',
    '.env production development',
    '.env backup old local',
    '.env MAIL SMTP config',
    '.env STRIPE PAYPAL TOKEN',
    'APP KEY APP ENV config',
]

DDG_DORKS = GIT_DDG + ENV_DDG


USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:126.0) Gecko/20100101 Firefox/126.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:126.0) Gecko/20100101 Firefox/126.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Edg/125.0.2535.92",
]

# No API keys needed — all engines scraped via cloudscraper

STARTPAGE_ONION = "http://startpagel6srwcjlue4zgq3zevrujfaow726kjytqbbjyrswwmjzcqd.onion"
STARTPAGE_CLEARNET = "https://www.startpage.com"

_QUIET = False
_TOR = False
_PROXIES = None
_STARTPAGE_BASE = STARTPAGE_CLEARNET


# ---------------------------------------------------------------------------
# Query variant generators
# ---------------------------------------------------------------------------

def strip_operators(text):
    """Remove AND / OR operators and outer brackets for implicit-AND style."""
    s = text.replace(" AND ", " ").replace(" OR ", " ")
    s = re.sub(r'\(([^)]+)\)', r'\1', s)
    return s


def strip_standalone_quotes(text):
    """Remove quotes from standalone terms, but keep quotes inside operator
    values (intitle:, inurl:, ext:, etc.) so multi-word operator arguments
    remain valid."""
    # Negative lookbehind: if the opening " is preceded by word-char + colon
    # (e.g. intitle:"index of") the quotes are kept.
    return re.sub(r'(?<!\w:)"([^"]*)"', r'\1', text)


def gen_variants(base_dork, base_ddg, site=None, inurl=None, custom=None):
    """Produce 2–3 query variants for a single dork.

    Returns a list of (query_string, engine_filter) tuples where
    engine_filter is a set of engine names the variant applies to,
    or None for all engines.
    """
    variants = []
    prefix = f"site:{site}" if site else ""

    # -- Variant A: full AND/OR/bracket syntax (for Google/Bing/Startpage) --
    parts_a = []
    if prefix:
        parts_a.append(prefix)
    parts_a.append(base_dork)
    if inurl:
        parts_a.append(f"AND inurl:{inurl}")
    if custom:
        parts_a.append(custom)
    variants.append((" ".join(parts_a), {"google", "bing", "startpage"}))

    # -- Variant B: implicit-AND (strip operators, keep quoted phrases) --
    implicit = strip_operators(base_dork)
    parts_b = []
    if prefix:
        parts_b.append(prefix)
    parts_b.append(implicit)
    if inurl:
        parts_b.append(f'inurl:{inurl}')
    if custom:
        parts_b.append(custom)
    variants.append((" ".join(parts_b), {"google", "bing", "startpage"}))

    # -- Variant C: bare keywords, quotes kept only inside operator values --
    bare = strip_standalone_quotes(implicit)
    parts_c = []
    if prefix:
        parts_c.append(prefix)
    parts_c.append(bare)
    if inurl:
        parts_c.append(inurl)
    if custom:
        parts_c.append(custom)
    variants.append((" ".join(parts_c), None))   # all engines

    # -- Variant D: DDG keyword-only (replaces C for duckduckgo) --
    parts_d = []
    if prefix:
        parts_d.append(prefix)
    parts_d.append(base_ddg)
    if inurl:
        parts_d.append(inurl)
    if custom:
        parts_d.append(custom)
    variants.append((" ".join(parts_d), {"duckduckgo"}))

    return variants


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def normalize_url(url):
    return url.split("#")[0].rstrip("/")


def is_ignored_domain(url):
    domain = urlparse(url).netloc.lower()
    ignored = [
        "google.com", "bing.com", "startpage.com", "duckduckgo.com",
        "microsoft.com", "msn.com", "accounts.google",
        "go.microsoft.com",
    ]
    return any(d in domain for d in ignored)


# ---------------------------------------------------------------------------
# DuckDuckGo  (keyword-based, no API key)
# ---------------------------------------------------------------------------

def search_duckduckgo(query, max_results, timeout=15):
    import cloudscraper
    collected = set()
    payload = {"q": query}
    req_kw = dict(timeout=timeout)
    if _PROXIES:
        req_kw["proxies"] = _PROXIES

    for attempt in range(2):
        scraper = cloudscraper.create_scraper(browser="chrome")
        if _PROXIES:
            scraper.proxies.update(_PROXIES)
        time.sleep(random.uniform(3.0, 5.0))
        try:
            r = scraper.post(
                "https://html.duckduckgo.com/html/",
                data=payload, **req_kw,
            )
        except Exception as e:
            if not _QUIET:
                print(f"[!] DDG error: {e}", file=sys.stderr)
            return collected

        if r.status_code != 200:
            if attempt == 0:
                if not _QUIET:
                    print(f"[!] DDG challenge, retrying...", file=sys.stderr)
                time.sleep(8)
                continue
            return collected

        soup = BeautifulSoup(r.text, "lxml")
        page_urls = set()
        for a in soup.select("a.result__a[href]"):
            href = a["href"]
            if href.startswith("http") and not is_ignored_domain(href):
                page_urls.add(normalize_url(href))

        if not page_urls:
            return collected

        collected.update(page_urls)
        next_link = (
            soup.select_one("a.btn--alt.next[href]")
            or soup.select_one("a[rel='next'][href]")
        )
        if next_link and len(collected) < max_results:
            s_param = next_link.get("href", "").split("s=")[-1]
            payload = {"q": query, "s": s_param}
            time.sleep(random.uniform(3.0, 5.0))
            continue
        break

    return collected


# ---------------------------------------------------------------------------
# Google  (scrape public page with cloudscraper)
# ---------------------------------------------------------------------------

def search_google(query, max_results, timeout=15, delay=2.0):
    import cloudscraper
    scraper = cloudscraper.create_scraper(browser="chrome")
    if _PROXIES:
        scraper.proxies.update(_PROXIES)

    try:
        scraper.get("https://www.google.com/", timeout=timeout)
    except Exception:
        pass

    collected = set()
    start = 0
    retried_429 = False

    while len(collected) < max_results:
        params = {"q": query, "start": start, "num": 10, "hl": "en"}
        headers = {
            "User-Agent": random.choice(USER_AGENTS),
            "Accept-Language": "en-US,en;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Referer": "https://www.google.com/",
        }
        try:
            r = scraper.get(
                "https://www.google.com/search",
                params=params,
                headers=headers,
                timeout=timeout,
            )
        except Exception as e:
            if not _QUIET:
                print(f"[!] Google error: {e}", file=sys.stderr)
            break

        if r.status_code == 429 and not retried_429:
            if not _QUIET:
                print(f"[429] rate limited, waiting {delay}s and retrying", file=sys.stderr)
            retried_429 = True
            time.sleep(delay)
            continue

        if r.status_code != 200:
            if not _QUIET:
                print(f"[!] Google returned {r.status_code}", file=sys.stderr)
            break

        soup = BeautifulSoup(r.text, "lxml")
        page_urls = set()
        for a in soup.select("a[href]"):
            href = a.get("href", "")
            m = re.search(r"/url\?q=([^&]+)", href)
            if m:
                url = m.group(1)
                if url.startswith("http"):
                    page_urls.add(normalize_url(url))
            elif href.startswith("http") and not is_ignored_domain(href):
                page_urls.add(normalize_url(href))

        if not page_urls:
            if not _QUIET:
                print(f"[!] Google returned no results (blocked)", file=sys.stderr)
            break

        before = len(collected)
        collected.update(page_urls)
        if len(collected) == before:
            break

        start += 10
        time.sleep(random.uniform(delay * 0.5, delay * 1.5))

    return collected


# ---------------------------------------------------------------------------
# Bing  (scrape public page with cloudscraper)
# ---------------------------------------------------------------------------

def search_bing(query, max_results, timeout=15):
    import cloudscraper
    scraper = cloudscraper.create_scraper(browser="chrome")
    if _PROXIES:
        scraper.proxies.update(_PROXIES)

    collected = set()
    first = 1

    while len(collected) < max_results:
        params = {"q": query, "first": first, "count": 10, "mkt": "en-US"}
        try:
            r = scraper.get(
                "https://www.bing.com/search",
                params=params,
                timeout=timeout,
            )
        except Exception as e:
            if not _QUIET:
                print(f"[!] Bing error: {e}", file=sys.stderr)
            break

        if r.status_code != 200:
            if not _QUIET:
                print(f"[!] Bing returned {r.status_code}", file=sys.stderr)
            break

        soup = BeautifulSoup(r.text, "lxml")
        page_urls = set()
        for a in soup.select("a[href]"):
            href = a.get("href", "").strip()
            if href.startswith("http") and not is_ignored_domain(href):
                page_urls.add(normalize_url(href))

        if not page_urls:
            if not _QUIET:
                print(f"[!] Bing returned no results (blocked)", file=sys.stderr)
            break

        before = len(collected)
        collected.update(page_urls)
        if len(collected) == before:
            break

        first += 10
        time.sleep(random.uniform(2.0, 4.0))

    return collected


# ---------------------------------------------------------------------------
# Startpage  (scrape only)
# ---------------------------------------------------------------------------

def search_startpage(query, max_results, timeout=15):
    collected = set()
    page = 1
    req_kw = dict(timeout=timeout)
    if _PROXIES:
        req_kw["proxies"] = _PROXIES
    try:
        import cloudscraper
        scraper = cloudscraper.create_scraper()
        if _PROXIES:
            scraper.proxies.update(_PROXIES)
        getfn = scraper.get
    except ImportError:
        getfn = requests.get

    while len(collected) < max_results:
        params = {
            "query": query, "page": page, "num": 10,
            "language": "en", "cat": "web",
        }
        headers = {
            "User-Agent": random.choice(USER_AGENTS),
            "Referer": f"{_STARTPAGE_BASE}/",
        }
        try:
            r = getfn(
                f"{_STARTPAGE_BASE}/do/dsearch",
                params=params, headers=headers, **req_kw,
            )
            r.raise_for_status()
            soup = BeautifulSoup(r.text, "lxml")
            page_urls = set()
            sp_domain = urlparse(_STARTPAGE_BASE).netloc
            for a in soup.select("a[href]"):
                href = a.get("href", "").strip()
                if href.startswith("https://") and sp_domain not in href:
                    page_urls.add(normalize_url(href))
                elif href.startswith("//") and sp_domain not in href:
                    page_urls.add(normalize_url("https:" + href))
                elif href.startswith("http://") and sp_domain not in href:
                    page_urls.add(normalize_url(href))
            if not page_urls:
                break
            before = len(collected)
            collected.update(page_urls)
            if len(collected) == before:
                break
            page += 1
        except Exception as e:
            print(f"[!] Startpage error: {e}", file=sys.stderr)
            break
        time.sleep(random.uniform(1.0, 3.0))
    return collected


ENGINES = {
    "duckduckgo": search_duckduckgo,
    "google": search_google,
    "bing": search_bing,
    "startpage": search_startpage,
}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="GitDorker — find exposed .git and .env files via search engines"
    )
    parser.add_argument(
        "--site",
        help="Target site/domain (e.g. example.com). Bare --site for web-wide.",
    )
    parser.add_argument(
        "-e", "--engines",
        nargs="+",
        choices=list(ENGINES.keys()),
        default=list(ENGINES.keys()),
        help=f"Search engines (default: all {len(ENGINES)}; no API keys needed)",
    )
    parser.add_argument(
        "--search-query",
        metavar="TERMS",
        help="Extra search terms appended to each query",
    )
    parser.add_argument(
        "--inurl",
        nargs="?",
        const="",
        default=None,
        help="AND inurl:[value] filter. Use bare --inurl or --inurl VALUE",
    )
    parser.add_argument(
        "--git-only",
        action="store_true",
        help="Only .git dork queries (skip .env)",
    )
    parser.add_argument(
        "--env-only",
        action="store_true",
        help="Only .env dork queries (skip .git)",
    )
    parser.add_argument(
        "--max-results",
        type=int,
        default=0,
        help="Max URLs per engine per query (0 = unlimited)",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=2.0,
        help="Base delay between queries in seconds (default: 2.0)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=15,
        help="Request timeout in seconds (default: 15)",
    )
    parser.add_argument(
        "--threads",
        type=int,
        default=4,
        help="Number of parallel worker threads (default: 4; 1 = sequential)",
    )
    parser.add_argument(
        "--tor",
        action="store_true",
        help="Route requests through SOCKS5 proxy at socks5h://127.0.0.1:9050 and use Startpage .onion",
    )
    parser.add_argument(
        "-q", "--quiet",
        action="store_true",
        help="Suppress progress output (URLs only)",
    )
    parser.add_argument(
        "-o", "--output",
        metavar="FILE",
        help="Write discovered URLs to FILE instead of stdout",
    )

    args = parser.parse_args()
    global _QUIET, _TOR, _PROXIES, _STARTPAGE_BASE
    _QUIET = args.quiet
    _TOR = args.tor
    if _TOR:
        _PROXIES = {
            "http": "socks5h://127.0.0.1:9050",
            "https": "socks5h://127.0.0.1:9050",
        }
        _STARTPAGE_BASE = STARTPAGE_ONION
    else:
        _PROXIES = None
        _STARTPAGE_BASE = STARTPAGE_CLEARNET

    if args.inurl is not None and args.inurl == "":
        args.inurl = None   # bare --inurl = no filter
    max_results = args.max_results if args.max_results > 0 else 999999

    if args.git_only and args.env_only:
        print("[!] --git-only and --env-only are mutually exclusive", file=sys.stderr)
        sys.exit(1)
    elif args.git_only:
        active_dorks, active_ddg = GIT_DORKS, GIT_DDG
        label = ".git"
    elif args.env_only:
        active_dorks, active_ddg = ENV_DORKS, ENV_DDG
        label = ".env"
    else:
        active_dorks, active_ddg = DEFAULT_DORKS, DDG_DORKS
        label = ".git + .env"

    # Pre-generate all query variants  (dork_index, variant_label, query, engine_filter)
    jobs = []
    for idx, dork in enumerate(active_dorks):
        variants = gen_variants(
            dork, active_ddg[idx],
            site=args.site,
            inurl=args.inurl,
            custom=args.search_query,
        )
        for vix, (q, filt) in enumerate(variants):
            label_v = ["AND/OR", "implicit", "bare", "ddg-keyword"][vix]
            jobs.append((idx, label_v, q, filt))

    total_jobs = sum(
        1 for j in jobs
        if j[3] is None or any(e in args.engines for e in j[3])
    )
    engine_count = sum(
        1 for e in args.engines
        for j in jobs
        if j[3] is None or e in j[3]
    )

    if not args.quiet:
        print(
            f"[*] {len(active_dorks)} dorks × variants = {len(jobs)} query templates, "
            f"{engine_count} engine executions",
            file=sys.stderr,
        )
        combined = []
        if args.site:
            combined.append(f"site:{args.site}")
        if args.inurl:
            combined.append(f"inurl:{args.inurl}")
        if args.search_query:
            combined.append(f"custom:{args.search_query}")
        if combined:
            print(f"[*] Filters: {', '.join(combined)}", file=sys.stderr)
        print(file=sys.stderr)

    all_urls = {}
    lock = threading.Lock()
    progress_done = 0

    def process_query(engine_name, query, vlabel):
        nonlocal progress_done
        try:
            kwargs = dict(timeout=args.timeout)
            if engine_name == "google":
                kwargs["delay"] = args.delay
            urls = ENGINES[engine_name](query, max_results, **kwargs)
            new_count = 0
            with lock:
                for url in urls:
                    key = url.lower().rstrip("/")
                    if key not in all_urls:
                        all_urls[key] = url
                        new_count += 1
                progress_done += 1
                if not args.quiet:
                    display = query[:90] + ("..." if len(query) > 90 else "")
                    print(
                        f"  [{progress_done}/{engine_count}] {engine_name}/{vlabel}: {display}"
                        f"  {len(urls)} URLs ({new_count} new)",
                        file=sys.stderr,
                    )
        except Exception as e:
            with lock:
                progress_done += 1
                if not args.quiet:
                    print(
                        f"  [{progress_done}/{engine_count}] {engine_name}/{vlabel}: error: {e}",
                        file=sys.stderr,
                    )

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.threads) as executor:
        futures = []
        for idx, vlabel, query, engine_filter in jobs:
            applicable = [e for e in args.engines if engine_filter is None or e in engine_filter]
            for engine_name in applicable:
                futures.append(
                    executor.submit(process_query, engine_name, query, vlabel)
                )
        for future in concurrent.futures.as_completed(futures):
            pass

    out = open(args.output, "w") if args.output else sys.stdout
    try:
        for key in sorted(all_urls):
            print(all_urls[key], file=out)
    finally:
        if args.output:
            out.close()
            count = len(all_urls)
            if not args.quiet:
                print(f"[*] Wrote {count} unique URLs to {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
