import argparse
import os
import random
import shutil
import sqlite3
import subprocess
import sys
import urllib.parse
import webbrowser
from datetime import datetime, timedelta

DB_FILE = "outreach.db"

NUDGE_TEMPLATES = [
    "Hey {brand} team! Just sent a quick collab pitch over to your email ({email}) about featuring a guitar in my upcoming Reels. Would love if you could pass it along to whoever handles creator collabs!",
    "Hi {brand}! Dropped a short creator collab inquiry in your team's inbox ({email}) - would love to shoot a tone demo and playing Reels for you guys. Mind pointing me to the right person?",
    "Hey {brand} team! Sent over a quick email to {email} pitching a guitar demo collab. Figured I'd drop a quick note here too in case it gets buried in the inbox!"
]

COLD_BRAND_TEMPLATES = [
    "Hey {brand} team! Big fan of the {model}. I'm a guitarist creating short-form playing/tone demo Reels ({portfolio}) and would love to collaborate. Are you open to creator gear partnerships right now?",
    "Hi {brand}! I've been eyeing the {model} for my upcoming guitar demos and live performance clips. Would love to pitch a barter collab for Reels + ad-ready clips - who's the best person to reach out to?",
    "Hello {brand} team! Love the look and tone of the {model}. I shoot clean/high-gain guitar demos and performance Reels ({portfolio}). Open to a creator sponsorship chat?"
]

COLD_STORE_TEMPLATES = [
    "Hey {brand} team! I'm a guitarist{city_phrase} ({portfolio}) shooting tone demos and playing Reels. Would love to pitch a barter collab where I showcase an electric or acoustic from your store and tag you for local buyers. Open to chatting?",
    "Hi {brand}! Love your guitar lineup. I create guitar performance and gear demo Reels{city_phrase} and would love to feature a model you're pushing right now in exchange for Reels + store shoutouts. Who handles collabs on your team?",
    "Hello {brand} team! Guitarist{city_phrase} here ({portfolio}). Looking to partner with music stores for unboxing + tone test Reels with buyer tags pointing straight to your store. Open to a quick collab?"
]


def load_env(path=".env"):
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


def get_config():
    load_env()
    return {
        "name": os.getenv("YOUR_NAME", ""),
        "portfolio": os.getenv("PORTFOLIO_URL", ""),
        "city": os.getenv("YOUR_CITY", ""),
    }


def init_db():
    if not os.path.exists(DB_FILE):
        sys.exit(f"{DB_FILE} not found. Run 'python pitch_bot.py sync' first.")
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(outreach)").fetchall()}
    if "target_type" not in cols:
        conn.execute("ALTER TABLE outreach ADD COLUMN target_type TEXT DEFAULT 'brand'")
    if "ig_dm_at" not in cols:
        conn.execute("ALTER TABLE outreach ADD COLUMN ig_dm_at TEXT")
    conn.commit()
    return conn


def copy_to_clipboard(text):
    try:
        if sys.platform == "win32":
            subprocess.run(["clip"], input=text, text=True, check=True)
            return True
        if shutil.which("termux-clipboard-set"):
            subprocess.run(["termux-clipboard-set"], input=text, text=True, check=True)
            return True
        if sys.platform == "darwin":
            subprocess.run(["pbcopy"], input=text, text=True, check=True)
            return True
        for cmd in (["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
            if shutil.which(cmd[0]):
                subprocess.run(cmd, input=text, text=True, check=True)
                return True
    except Exception:
        pass
    return False


def open_url(url):
    if shutil.which("termux-open-url"):
        subprocess.run(["termux-open-url", url], check=False)
    else:
        webbrowser.open(url)


def build_dm(row, cfg, mode):
    city_phrase = f" based in {cfg['city']}" if cfg["city"] else ""
    fields = {
        "brand": row["brand"],
        "email": row["email"],
        "model": row["model_interest"] or "Electric Guitar",
        "portfolio": cfg["portfolio"] or "my page",
        "city_phrase": city_phrase,
    }
    if mode == "nudge":
        template = random.choice(NUDGE_TEMPLATES)
    elif row["target_type"] == "store":
        template = random.choice(COLD_STORE_TEMPLATES)
    else:
        template = random.choice(COLD_BRAND_TEMPLATES)
    return template.format(**fields)


def add_ig_only(conn, brand, handle, model, target_type):
    clean_handle = handle.strip().lstrip("@")
    fake_email = f"ig-only:@{clean_handle.lower()}"
    cur = conn.execute(
        """
        INSERT OR IGNORE INTO outreach (brand, email, ig_handle, model_interest, target_type, status)
        VALUES (?, ?, ?, ?, ?, 'ig_only')
        """,
        (brand.strip(), fake_email, clean_handle, model.strip(), target_type),
    )
    conn.commit()
    if cur.rowcount:
        print(f"Added IG-only target: {brand} (@{clean_handle})")
    else:
        print(f"@{clean_handle} already exists in {DB_FILE}.")


def show_ig_status(conn):
    total = conn.execute("SELECT COUNT(*) FROM outreach").fetchone()[0]
    dm_sent = conn.execute("SELECT COUNT(*) FROM outreach WHERE ig_dm_at IS NOT NULL").fetchone()[0]
    nudge_ready = conn.execute(
        "SELECT COUNT(*) FROM outreach WHERE status = 'sent' AND ig_dm_at IS NULL"
    ).fetchone()[0]
    with_handle = conn.execute(
        "SELECT COUNT(*) FROM outreach WHERE ig_handle IS NOT NULL AND ig_handle != ''"
    ).fetchone()[0]

    print(f"\nIG Outreach Summary ({DB_FILE})")
    print("-" * 40)
    print(f"Total targets      : {total}")
    print(f"Saved IG handles   : {with_handle}")
    print(f"DMs sent           : {dm_sent}")
    print(f"Emailed & un-nudged: {nudge_ready}\n")


def run_session(conn, cfg, mode, limit, target_type, min_days):
    clauses = ["ig_dm_at IS NULL"]
    params = []

    if mode == "nudge":
        clauses.append("status = 'sent'")
        if min_days > 0:
            cutoff = (datetime.now() - timedelta(days=min_days)).isoformat(timespec="seconds")
            clauses.append("sent_at <= ?")
            params.append(cutoff)
    else:
        clauses.append("status IN ('pending', 'ig_only')")

    if target_type in {"brand", "store"}:
        clauses.append("target_type = ?")
        params.append(target_type)

    query = f"""
        SELECT * FROM outreach
        WHERE {' AND '.join(clauses)}
        ORDER BY CASE WHEN ig_handle != '' AND ig_handle IS NOT NULL THEN 0 ELSE 1 END, id
        LIMIT ?
    """
    params.append(limit)
    rows = conn.execute(query, params).fetchall()

    if not rows:
        print(f"No targets ready for mode='{mode}' (type='{target_type}').")
        return

    sent_count = 0
    for idx, row in enumerate(rows, 1):
        handle = (row["ig_handle"] or "").strip().lstrip("@")
        msg = build_dm(row, cfg, mode)
        copied = copy_to_clipboard(msg)

        print(f"\n[{idx}/{len(rows)}] {row['brand']} ({row['target_type'].upper()} | email status: {row['status']})")
        if handle:
            url = f"https://www.instagram.com/{handle}/"
            print(f"IG Profile: @{handle} -> {url}")
        else:
            q = urllib.parse.quote(f'site:instagram.com "{row["brand"]}" guitar')
            url = f"https://www.google.com/search?q={q}"
            print(f"No saved @handle -> Opening search: {url}")

        print(f"\nDM ({'copied to clipboard' if copied else 'copy manually'}):\n{msg}\n")
        open_url(url)

        while True:
            action = input("[Enter] Sent | [r] Reword | [@handle] Save & open IG | [s] Skip | [q] Quit: ").strip()

            if action == "":
                conn.execute(
                    "UPDATE outreach SET ig_dm_at = ? WHERE id = ?",
                    (datetime.now().isoformat(timespec="seconds"), row["id"]),
                )
                conn.commit()
                sent_count += 1
                print(f"Marked DM sent for {row['brand']}.")
                break
            elif action.lower() == "r":
                msg = build_dm(row, cfg, mode)
                copied = copy_to_clipboard(msg)
                print(f"\nNew DM ({'copied' if copied else 'copy manually'}):\n{msg}\n")
            elif action.startswith("@") and len(action) > 1:
                new_handle = action.lstrip("@")
                conn.execute("UPDATE outreach SET ig_handle = ? WHERE id = ?", (new_handle, row["id"]))
                conn.commit()
                ig_url = f"https://www.instagram.com/{new_handle}/"
                print(f"Saved @{new_handle} -> Opening {ig_url}")
                open_url(ig_url)
            elif action.lower() == "s":
                print(f"Skipped {row['brand']}.")
                break
            elif action.lower() == "q":
                print(f"\nStopped. DMs logged this session: {sent_count}")
                return
            else:
                print("Press Enter, 'r', 's', 'q', or enter @handle.")

    print(f"\nSession complete. DMs logged: {sent_count}")


def main():
    parser = argparse.ArgumentParser(description="Safe Semi-Auto Instagram DM Helper")
    parser.add_argument(
        "--mode",
        choices=["nudge", "cold"],
        default="nudge",
        help="'nudge' = DM brands already emailed (default); 'cold' = pitch any un-DMed brand",
    )
    parser.add_argument("--limit", type=int, default=12, help="Max DMs per session (default: 12)")
    parser.add_argument("--type", dest="target_type", choices=["all", "brand", "store"], default="all")
    parser.add_argument("--min-days", type=int, default=0, help="Only nudge emails sent N+ days ago")
    parser.add_argument("--status", action="store_true", help="Show IG DM outreach stats")
    parser.add_argument(
        "--add",
        nargs=3,
        metavar=("BRAND", "HANDLE", "MODEL"),
        help="Add an IG-only brand (ignored by pitch_bot.py emailer)",
    )
    args = parser.parse_args()

    conn = init_db()
    if args.status:
        show_ig_status(conn)
    elif args.add:
        add_ig_only(conn, args.add[0], args.add[1], args.add[2], args.target_type if args.target_type != "all" else "brand")
    else:
        cfg = get_config()
        run_session(conn, cfg, args.mode, args.limit, args.target_type, args.min_days)


if __name__ == "__main__":
    main()