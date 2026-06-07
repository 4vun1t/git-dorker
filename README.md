# GitDorker

Multi-engine search dorking tool for finding exposed `.git` repositories and `.env` files via DuckDuckGo, Google, Bing, and Startpage.

## Install

```bash
pip install -r requirements.txt
# or
pip install .
```

## Quick start

```bash
# Find .git and .env exposures for a target domain
python gitdorker.py --site example.com

# With custom delay/timeout for speed
python gitdorker.py --site example.com --delay 0.5 --timeout 2

# Pipe URLs to git-dumper
python gitdorker.py --site example.com --git-only | xargs -I{} git-dumper {} ./dumps/
```

## Usage

```
python gitdorker.py --site <domain> [options]
```

| Flag | Default | Description |
|------|---------|-------------|
| `--site` | — | **Target domain** (prepended as `site:` to every query) |
| `-e` / `--engines` | `duckduckgo` | Search engines: `duckduckgo`, `google`, `bing`, `startpage` |
| `-q` / `--search-query` | — | Extra search terms appended to each dork |
| `--inurl` | — | `AND inurl:<value>` filter |
| `--git-only` | — | Only run `.git` dork queries (skip `.env`) |
| `--env-only` | — | Only run `.env` dork queries (skip `.git`) |
| `--max-results` | `0` (unlimited) | Max URLs per engine per query |
| `--delay` | `2.0` | Base delay (seconds) between queries |
| `--timeout` | `15` | HTTP request timeout |
| `-v` / `--verbose` | — | Show progress and each dork query |

## Examples

```bash
# Default: find .git AND .env for a site
python gitdorker.py --site target.tld

# Narrow to .git only
python gitdorker.py --site target.tld --git-only

# Narrow to .env only
python gitdorker.py --site target.tld --env-only

# Add custom terms
python gitdorker.py --site target.tld -q "password"

# Filter by inurl
python gitdorker.py --site target.tld --inurl admin

# Use all engines (set API keys first)
export GITDORKER_GOOGLE_API_KEY="..."
export GITDORKER_GOOGLE_CX="..."
export GITDORKER_BING_API_KEY="..."
python gitdorker.py --site target.tld -e google bing duckduckgo

# Fast scanning (low delay + low timeout)
python gitdorker.py --site target.tld --delay 0.5 --timeout 3
```

## Queries

**12 .git dorks** — `inurl:.git AND ("HEAD" OR "config")`, `intitle:"index of" ".git"`, git/config, git/HEAD, gitignore, objects, refs, logs, info/refs, etc.

**12 .env dorks** — `inurl:.env AND ("DB_" OR "PASSWORD")`, `ext:env AND ("APP_KEY" OR "APP_ENV")`, .env.example, .env.bak, etc.

Each query gets proper `AND`/`OR`/bracket syntax for Google/Bing/Startpage, and a keyword-equivalent for DuckDuckGo.

## API keys

Google and Bing APIs are recommended for reliable results. Without API keys the tool falls back to HTML scraping (may be rate-limited or blocked in some environments).

| Variable | Source |
|----------|--------|
| `GITDORKER_GOOGLE_API_KEY` | [Google Custom Search API](https://developers.google.com/custom-search/v1/overview) |
| `GITDORKER_GOOGLE_CX` | [Google Programmable Search Engine](https://programmablesearchengine.google.com/) |
| `GITDORKER_BING_API_KEY` | [Azure Bing Search API](https://www.microsoft.com/en-us/bing/apis/bing-web-search-api) |
