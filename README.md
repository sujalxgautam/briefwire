# briefwire

A lightweight, deterministic personal news-briefing ETL pipeline that collects RSS/Atom feeds across multiple channels, clusters duplicate stories across outlets, extracts real article lead excerpts, and delivers clean HTML cards to Telegram.

No LLM summarization is used by default—every excerpt comes straight from the source to avoid hallucinations.

## Features

- **Multi-channel coverage:** Configurable categories (`World`, `Nepal`, `AI & Tech`, `Cybersecurity`, `Business`) with source tiers and round-robin balancing.
- **Deduplication & story clustering:**
  - SHA-256 hash tracking (`seen.json`) skips already-delivered items.
  - Jaccard headline-similarity clustering merges overlapping coverage across outlets and labels multi-source stories (`2 sources`, etc.).
- **Deterministic lead extraction:** Pulls `og:description` / meta descriptions or the first substantial paragraph via `beautifulsoup4`, with an explicit `RSS snippet` label when scraping falls back.
- **Watchlist highlighting:** Flags priority stories matching configured keywords with `★`.
- **Resilient Telegram delivery:**
  - Sends one compact header notification followed by silent individual story cards (`disable_notification: true`).
  - Handles `429` rate limits (`retry_after`), `5xx` retries with backoff, and plain-text fallback on HTML parse errors (`400`).

## Architecture

    feeds.json (multi-channel RSS/Atom)
            |
            v
      Round-robin Fetch --> seen.json (SHA-256 dedupe)
            |
            v
      Jaccard Clustering (cross-source dedupe)
            |
            v
      Lead Excerpt Scraper (og:description / <p> / RSS fallback)
            |
            v
      HTML Card Renderer --> digests/*.html (local archive)
                         --> Telegram Bot API (1 story/msg)

## Setup

    git clone https://github.com/YOUR_USERNAME/briefwire.git
    cd briefwire

    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt

    cp .env.example .env
    cp feeds.example.json feeds.json

Edit `.env` with your Telegram bot token and chat ID:

    TELEGRAM_BOT_TOKEN=your_bot_token_here
    TELEGRAM_CHAT_ID=your_chat_id_here

Restrict permissions on `.env`:

    chmod 600 .env

## Usage

Preview locally without updating `seen.json` or sending to Telegram:

    .venv/bin/python news_digest.py --dry-run

Preview in Telegram without updating `seen.json`:

    .venv/bin/python news_digest.py --dry-run --send-telegram

Full scheduled run (updates `seen.json` and sends to Telegram):

    .venv/bin/python news_digest.py --send-telegram

## Automation (systemd user timer)

Example `~/.config/systemd/user/news-brief.timer`:

    [Unit]
    Description=Run briefwire twice daily

    [Timer]
    OnCalendar=*-*-* 08:00:00
    OnCalendar=*-*-* 20:00:00
    RandomizedDelaySec=2m
    Persistent=true

    [Install]
    WantedBy=timers.target

Enable with:

    systemctl --user daemon-reload
    systemctl --user enable --now news-brief.timer

## Screenshot

Add a screenshot of a Telegram brief card here (`docs/screenshot.png`).

## Project Structure

    briefwire/
    ├── news_digest.py        # Main ETL, clustering, HTML rendering, and Telegram delivery
    ├── feeds.example.json    # Sample multi-channel feed configuration
    ├── .env.example          # Required environment variables template
    ├── requirements.txt      # Pinned Python dependencies
    ├── .gitignore            # Excludes .env, .venv, seen.json, digests/
    └── README.md

## License

MIT
