# 🎸 Guitar Outreach & Deliverability Automation (`pitch-bot`)

A zero-cost, Python + SQLite cold-outreach and deliverability pipeline built to automate creator collaboration pitches to guitar brands and music retailers—complete with pacing, automated Day-7 follow-ups, IMAP reply & bounce detection, and live Gmail sender-health monitoring.

## Why I Built This
Managing 300+ brand and music-store outreach threads manually in spreadsheets quickly breaks down—follow-ups get missed, dead emails get re-sent, and burst sending wrecks personal Gmail deliverability. I built a lightweight, ₹0 local automation stack to handle the entire workflow safely.

## Key Features
- **CSV-to-SQLite Sync (`pitch_bot.py sync`)**: Deduplicates targets by email, auto-classifies contacts into `brand` vs. `store` templates, and preserves send history across CSV updates.
- **Reputation-Safe Pacing (`send`)**: Enforces daily send caps (10–15/day) and randomized delays between SMTP requests to protect personal Gmail sender reputation.
- **Automated Day-7 Follow-Ups (`followup`)**: Automatically queues follow-ups only for delivered, non-replied, non-bounced threads.
- **IMAP Reply & Bounce Detection (`check-replies`)**:
  - Scans `INBOX` for real replies while filtering out `noreply` and newsletter senders.
  - Parses `mailer-daemon` notices to distinguish **permanent hard bounces (`550`)** from **temporary deferrals (`4xx` / Delivery Incomplete)** so dead addresses are marked `bounced` and excluded from follow-ups.
  - Computes a live **Gmail Health Score** (`<3% Healthy`, `3–5% Caution`, `>5% At Risk`).
- **Reply Sentiment Analyzer (`analyze_replies.py`)**: Scans active threads and classifies responses into `POSITIVE`, `REVIEW`, `REJECTION`, and `AUTO_REPLY`.
- **Instagram DM Nudger (`ig_dm.py`)**: Pairs email outreach with targeted Instagram follow-up nudges.

## Tech Stack
- **Language:** Python 3
- **Database:** SQLite (`outreach.db`)
- **Protocols:** SMTP (`smtplib`) & IMAP (`imaplib`) via Gmail App Passwords
- **Cost:** ₹0 (100% local, zero paid APIs or SaaS CRMs)

## Quick Start
1. Clone the repo and install dependencies (standard library only for `pitch_bot.py` and `analyze_replies.py`).
2. Copy `brands.example.csv` to `brands.csv` and add your targets.
3. Create a `.env` file:
   ```env
   GMAIL_ADDRESS=your_email@gmail.com
   GMAIL_APP_PASSWORD=your_16_char_app_password