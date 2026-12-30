import argparse
import csv
import email
import imaplib
import os
import random
import smtplib
import sqlite3
import sys
import re
import time
from datetime import datetime, timedelta
from email.header import decode_header
from email.message import EmailMessage
from email.utils import make_msgid

DB_FILE = "outreach.db"
CSV_FILE = "brands.csv"

GENERIC_DOMAINS = {
    "gmail.com", "yahoo.com", "outlook.com", "hotmail.com",
    "icloud.com", "proton.me", "protonmail.com", "live.com"
}

GENERIC_INBOX_PREFIXES = {
    "support", "helpdesk", "cs", "info", "sales", "help",
    "service", "response", "hello", "customerservice",
    "customersupport", "contact"
}

STORE_KEYWORDS = {
    "bajaao", "procraft", "furtados", "musicians cart", "musicianscart",
    "bhargava", "john's music", "johnsmusic", "raj musicals", "rajmusicals",
    "musicstores", "musikwala", "7th chord", "7thchord", "dev musical",
    "devmusical", "saptaswara", "promusicals", "reynolds", "theme music",
    "thememusic", "musee musical", "museemusical", "alberto", "musicmajlis",
    "soundglitz", "musicians mall", "musiciansmall", "pulse musicals",
    "pulsemusicals", "shalu music", "shalumusic", "rdx music", "rdxmusicstore",
    "chennai musicals", "chennaimusicals", "aruna musicals", "arunamusicals",
    "guitar world", "guitarworld", "resonance musicals", "guitar hall",
    "guitar collective", "marik music", "divine music", "sharma muzik",
    "jubal store", "jubalstore", "jai malhar", "jaimalhar", "waves musicals",
    "wavesshashank", "vplak", "monkey music", "monkeymusicstore", "raga's",
    "ragas", "saz music", "sazpune", "mirajkar", "music lovers", "musiclovers",
    "nms musicals", "nmsmusicals", "braganza", "bhatia musicals",
    "bhatiamusicals", "winank", "dhwani sangeet", "dhwanisangeet", "raks music",
    "raksmusic", "musiczone", "wave music", "wavemusic", "stompbox",
    "saraswati music", "saraswatimusicals", "sargam musicals",
    "sargammusicalstores", "all music mart", "allmusicmart", "sabari musicals",
    "sabarimusicals", "master music", "mastermusic", "music house bangalore",
    "ceomusichouse", "suhavi mart", "suhavimart", "xpomusic", "taal musicals",
    "taalmusical", "shruthi musicals", "shruthimusicals", "six string",
    "sixstring", "royelite", "a.v. musicals", "rajumallak", "azad music",
    "azadmusic", "sharad music", "sharadmusicstore", "jyoti music", "jotimusic",
    "mehendale", "firstoctave", "calcutta musical", "calmusical", "sur-o-bani",
    "surobani", "manuel industries", "manuelib1951", "sangeeth mahal",
    "sangeethmahal", "thomson music", "thomsonmusichouse", "nadam musicals",
    "nadammusicals", "aurzart", "glory & faith", "gloryandfaith",
    "kalyani musical", "kalyanimusical", "kalaivani", "priyanka musical",
    "priyankamusical", "anjali musical", "anjalimusicals", "beats the musical",
    "gaurav_ishi", "ats store", "atsstore76", "yamuna musical", "yamunamusicals",
    "amanjot", "amancasio", "vivek marwadi", "marwadivivek", "music mall",
    "jitendramusical", "brothers guitars", "brothersguitars"
}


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
    required = ["GMAIL_ADDRESS", "GMAIL_APP_PASSWORD", "YOUR_NAME", "PORTFOLIO_URL"]
    missing = [k for k in required if not os.getenv(k)]
    if missing:
        sys.exit(f"Missing required .env keys: {', '.join(missing)}")
    return {
        "email": os.getenv("GMAIL_ADDRESS"),
        "password": os.getenv("GMAIL_APP_PASSWORD").replace(" ", ""),
        "name": os.getenv("YOUR_NAME"),
        "portfolio": os.getenv("PORTFOLIO_URL"),
        "sample": os.getenv("REEL_SAMPLE_URL", ""),
        "live_video": os.getenv("LIVE_VIDEO_URL", ""),
        "city": os.getenv("YOUR_CITY", ""),  # Optional: e.g. Mumbai
        "followup_days": int(os.getenv("FOLLOWUP_DAYS", "7")),
    }


def init_db():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS outreach (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            brand TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            ig_handle TEXT,
            model_interest TEXT,
            target_type TEXT DEFAULT 'brand',
            status TEXT DEFAULT 'pending',
            subject TEXT,
            message_id TEXT,
            sent_at TEXT,
            followup_due TEXT,
            followed_up_at TEXT,
            reply_info TEXT
        )
    """)
    # Auto-migrate existing DB if created with the previous version
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(outreach)").fetchall()}
    if "target_type" not in cols:
        conn.execute("ALTER TABLE outreach ADD COLUMN target_type TEXT DEFAULT 'brand'")
    conn.commit()
    return conn


def detect_target_type(brand, addr, explicit_type=""):
    explicit = (explicit_type or "").strip().lower()
    if explicit in {"brand", "store"}:
        return explicit
    haystack = f"{brand} {addr}".lower()
    if any(k in haystack for k in STORE_KEYWORDS):
        return "store"
    return "brand"


def sync_csv(conn, csv_path=CSV_FILE):
    if not os.path.exists(csv_path):
        sys.exit(f"CSV file not found: {csv_path}")
    added = 0
    updated = 0
    skipped = 0
    with open(csv_path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            brand = (row.get("brand") or "").strip()
            addr = (row.get("email") or "").strip().lower()
            handle = (row.get("ig_handle") or "").strip().lstrip("@")
            model = (row.get("model_interest") or "Electric Guitar").strip()
            target_type = detect_target_type(brand, addr, row.get("type") or "")

            # Ignore blank lines or accidentally pasted duplicate CSV headers
            if (not brand and not addr) or addr == "email":
                continue

            if (
                not brand
                or not addr
                or "@" not in addr
                or "." not in addr.split("@")[-1]
                or " " in addr
                or "/" in addr
            ):
                print(f"[SKIPPED INVALID EMAIL] {brand or 'Unknown'}: {addr}")
                skipped += 1
                continue

            cur = conn.execute(
                """
                INSERT OR IGNORE INTO outreach (brand, email, ig_handle, model_interest, target_type)
                VALUES (?, ?, ?, ?, ?)
                """,
                (brand, addr, handle, model, target_type),
            )
            if cur.rowcount:
                added += 1
            else:
                # Re-classify already-imported rows without overwriting sent history
                upd = conn.execute(
                    """
                    UPDATE outreach
                    SET target_type = ?, ig_handle = COALESCE(NULLIF(?, ''), ig_handle)
                    WHERE email = ? AND target_type != ?
                    """,
                    (target_type, handle, addr, target_type),
                )
                updated += upd.rowcount
    conn.commit()
    counts = dict(conn.execute("SELECT target_type, COUNT(*) FROM outreach GROUP BY target_type").fetchall())
    print(
        f"Synced {csv_path} -> {added} added, {updated} reclassified, {skipped} skipped. "
        f"Total: {counts.get('brand', 0)} brands, {counts.get('store', 0)} stores."
    )


def needs_routing_line(addr):
    local_part = addr.split("@")[0].lower()
    return local_part in GENERIC_INBOX_PREFIXES


def build_initial_pitch(row, cfg):
    links = []
    if cfg.get("sample"):
        links.append(f"Recent playing clip: {cfg['sample']}")
    if cfg.get("live_video"):
        links.append(f"Live competition performance: {cfg['live_video']}")
    sample_line = ("\n\n" + "\n".join(links)) if links else ""

    ig_tag = f"@{row['ig_handle']}" if row["ig_handle"] else row["brand"]
    city_phrase = f" based in {cfg['city']}" if cfg["city"] else ""

    if needs_routing_line(row["email"]):
        closing_ask = (
            "If someone else on your team handles creator partnerships or marketing, "
            "I'd really appreciate you forwarding this their way."
        )
    else:
        closing_ask = (
            "Are you currently open to creator gear partnerships? Happy to share "
            "audience insights or discuss deliverables over email."
        )

    if row["target_type"] == "store":
        subject = f"Creator Collab & Guitar Showcase Inquiry - {row['brand']}"
        body = f"""Hi {row['brand']} Team,

I'm {cfg['name']}, a guitarist and live performer{city_phrase} ({cfg['portfolio']}). I'm reaching out to pitch a barter/demo collaboration where I feature a guitar from your catalog—whether it's an electric or acoustic model you're currently promoting—in exchange for high-converting short-form video content.

Here's what I can deliver for {row['brand']}:
- 1 dedicated unboxing + raw tone test Reel (clean & distorted) tagged with {ig_tag}
- 2 performance/playing Reels with a clear "where to buy" shoutout pointing viewers to your store
- Raw vertical video cuts you can reuse on your Instagram page and product listings{sample_line}

{closing_ask}

Best,
{cfg['name']}
{cfg['portfolio']}
"""
    else:
        subject = f"Guitar Demo & Collab Inquiry - {row['brand']} {row['model_interest']}"
        body = f"""Hi {row['brand']} Team,

I'm {cfg['name']}, a guitarist and performer ({cfg['portfolio']}). I've been checking out the {row['model_interest']} and would love to pitch a content collaboration.

In exchange for featuring the {row['model_interest']}, I can deliver:
- 1 dedicated unboxing + raw tone test Reel (clean & high-gain)
- 2 playing/live performance clips tagging {ig_tag}
- Clean vertical video cuts you can reuse for product pages or ads{sample_line}

{closing_ask}

Best,
{cfg['name']}
{cfg['portfolio']}
"""
    return subject, body


def build_followup_pitch(row, cfg):
    subject = f"Re: {row['subject']}"
    if row["target_type"] == "store":
        pitch_ref = (
            f"Still keen to shoot a tone demo and store-tag showcase featuring any electric "
            f"or acoustic guitar {row['brand']} wants to spotlight right now."
        )
    else:
        pitch_ref = (
            f"Still really keen to shoot a tone test and performance showcase "
            f"with the {row['model_interest']}."
        )

    live_line = (
        f"\n\nHere's a quick live competition clip if you'd like to see my stage playing: {cfg['live_video']}"
        if cfg.get("live_video") else ""
    )

    body = f"""Hi {row['brand']} Team,

Just bumping this to the top of your inbox in case it got buried last week. {pitch_ref}{live_line}

If someone else on your team handles creator collaborations, I'd appreciate being pointed their way.

Thanks,
{cfg['name']}
{cfg['portfolio']}
"""
    return subject, body


def send_initial(conn, cfg, limit=10, target_type="all", dry_run=False):
    if target_type in {"brand", "store"}:
        rows = conn.execute(
            "SELECT * FROM outreach WHERE status = 'pending' AND target_type = ? ORDER BY id LIMIT ?",
            (target_type, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM outreach WHERE status = 'pending' ORDER BY id LIMIT ?",
            (limit,),
        ).fetchall()

    if not rows:
        print(f"No pending targets (filter: {target_type}). Add rows to brands.csv and run 'sync'.")
        return

    smtp = None
    if not dry_run:
        smtp = smtplib.SMTP_SSL("smtp.gmail.com", 465)
        smtp.login(cfg["email"], cfg["password"])

    try:
        for i, row in enumerate(rows):
            addr = (row["email"] or "").strip()
            if "@" not in addr or "." not in addr.split("@")[-1] or " " in addr or "/" in addr:
                if not dry_run:
                    conn.execute(
                        "UPDATE outreach SET status = 'failed', reply_info = ? WHERE id = ?",
                        ("Invalid email format", row["id"]),
                    )
                    conn.commit()
                print(f"[SKIPPED INVALID] {row['brand']} ({addr})")
                continue

            subject, body = build_initial_pitch(row, cfg)
            msg_id = make_msgid()

            if dry_run:
                print(
                    f"\n[DRY RUN | {row['target_type'].upper()}] "
                    f"To: {addr} | Subject: {subject}\n{body}"
                )
                continue

            msg = EmailMessage()
            msg["Subject"] = subject
            msg["From"] = f"{cfg['name']} <{cfg['email']}>"
            msg["To"] = addr
            msg["Message-ID"] = msg_id
            msg.set_content(body)

            try:
                smtp.send_message(msg)
            except smtplib.SMTPException as e:
                conn.execute(
                    "UPDATE outreach SET status = 'failed', reply_info = ? WHERE id = ?",
                    (str(e)[:120], row["id"]),
                )
                conn.commit()
                print(f"[FAILED] {row['brand']} ({addr}) -> {e}")
                continue

            now = datetime.now()
            due = now + timedelta(days=cfg["followup_days"])

            conn.execute(
                """
                UPDATE outreach
                SET status = 'sent', subject = ?, message_id = ?, sent_at = ?, followup_due = ?
                WHERE id = ?
                """,
                (subject, msg_id, now.isoformat(timespec="seconds"), due.isoformat(timespec="seconds"), row["id"]),
            )
            conn.commit()
            print(
                f"[SENT | {row['target_type'].upper()}] {row['brand']} ({addr}) "
                f"| Follow-up due: {due.strftime('%Y-%m-%d')}"
            )

            if i < len(rows) - 1:
                delay = random.randint(45, 75)
                print(f"Waiting {delay}s to protect sender reputation...")
                time.sleep(delay)
    finally:
        if smtp:
            try:
                smtp.quit()
            except Exception:
                pass


def decode_mime(val):
    if not val:
        return ""
    parts = decode_header(val)
    decoded = []
    for chunk, enc in parts:
        if isinstance(chunk, bytes):
            decoded.append(chunk.decode(enc or "utf-8", errors="ignore"))
        else:
            decoded.append(chunk)
    return "".join(decoded)


EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")


def check_bounces(mail, conn):
    rows = conn.execute(
        "SELECT id, brand, email FROM outreach WHERE status IN ('sent', 'followed_up')"
    ).fetchall()
    sent_map = {r["email"].strip().lower(): (r["id"], r["brand"]) for r in rows}
    if not sent_map:
        return 0

    status, data = mail.search(None, '(FROM "mailer-daemon")')
    if status != "OK" or not data or not data[0]:
        return 0

    msg_ids = data[0].split()[-200:]  # Latest 200 bounce notices
    bounced_now = 0

    for num in msg_ids:
        res, msg_data = mail.fetch(num, "(BODY.PEEK[])")
        if res != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
            continue

        msg = email.message_from_bytes(msg_data[0][1])
        subj = decode_mime(msg.get("Subject", "")).lower()

        # Skip temporary 4xx retries (Gmail is still trying to deliver)
        if "delay" in subj or "delivery incomplete" in subj:
            continue

        chunks = [msg.get("X-Failed-Recipients") or "", subj]
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype in ("text/plain", "message/delivery-status", "text/rfc822-headers"):
                payload = part.get_payload(decode=True)
                if payload:
                    chunks.append(payload.decode(errors="ignore"))
                else:
                    chunks.append(part.as_string())

        full_text = "\n".join(chunks)
        diag = re.search(r"Diagnostic-Code:\s*(.+)", full_text, re.IGNORECASE)
        reason = diag.group(1).strip()[:120] if diag else "Permanent delivery failure (bounce)"

        for addr in {a.lower() for a in EMAIL_RE.findall(full_text)}:
            if addr in sent_map:
                row_id, brand = sent_map.pop(addr)
                conn.execute(
                    "UPDATE outreach SET status = 'bounced', reply_info = ? WHERE id = ?",
                    (reason, row_id),
                )
                bounced_now += 1
                print(f"[BOUNCED] {brand} ({addr}) -> {reason}")

    conn.commit()
    return bounced_now


def check_replies(conn, cfg):
    rows = conn.execute(
        "SELECT * FROM outreach WHERE status IN ('sent', 'followed_up')"
    ).fetchall()

    if not rows:
        print("No active pitches to check for replies.")
        return

    mail = imaplib.IMAP4_SSL("imap.gmail.com", 993)
    mail.login(cfg["email"], cfg["password"])
    mail.select("INBOX", readonly=True)

    found = 0
    bounced_now = 0
    try:
        for row in rows:
            addr = row["email"]
            domain = addr.split("@")[-1].lower()
            sent_dt = datetime.fromisoformat(row["sent_at"])
            since_str = sent_dt.strftime("%d-%b-%Y")

            sender_filter = addr if domain in GENERIC_DOMAINS else f"@{domain}"
            status, data = mail.search(None, f'(FROM "{sender_filter}" SINCE "{since_str}")')
            if status != "OK" or not data[0]:
                continue

            msg_nums = data[0].split()
            for num in reversed(msg_nums):
                _, msg_data = mail.fetch(num, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
                if not msg_data or not isinstance(msg_data[0], tuple):
                    continue
                header_msg = email.message_from_bytes(msg_data[0][1])
                from_hdr = decode_mime(header_msg.get("From", ""))
                subj_hdr = decode_mime(header_msg.get("Subject", ""))

                if "noreply" in from_hdr.lower() or "newsletter" in from_hdr.lower():
                    continue

                info = f"{from_hdr} | {subj_hdr}"
                conn.execute(
                    "UPDATE outreach SET status = 'replied', reply_info = ? WHERE id = ?",
                    (info, row["id"]),
                )
                conn.commit()
                print(f"[REPLY DETECTED] {row['brand']} -> {info}")
                found += 1
                break

        bounced_now = check_bounces(mail, conn)
    finally:
        mail.logout()

    if found == 0:
        print("Checked inbox: no new replies yet.")

    bounced_total = conn.execute(
        "SELECT COUNT(*) FROM outreach WHERE status = 'bounced'"
    ).fetchone()[0]
    attempted_total = conn.execute(
        "SELECT COUNT(*) FROM outreach WHERE status IN ('sent', 'followed_up', 'replied', 'bounced')"
    ).fetchone()[0]

    rate = (bounced_total / attempted_total * 100) if attempted_total else 0.0
    health = "HEALTHY" if rate < 3 else ("CAUTION" if rate <= 5 else "AT RISK - PAUSE 48H")
    print(
        f"[GMAIL HEALTH] New bounces: {bounced_now} | "
        f"Total bounced: {bounced_total}/{attempted_total} ({rate:.1f}%) -> {health}"
    )
EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")

def check_bounces(imap, conn):
    rows = conn.execute(
        "SELECT id, brand, email FROM outreach WHERE status IN ('sent', 'followed_up')"
    ).fetchall()
    sent_map = {r["email"].strip().lower(): (r["id"], r["brand"]) for r in rows}
    if not sent_map:
        return 0

    status, data = imap.search(None, '(FROM "mailer-daemon")')
    if status != "OK" or not data or not data[0]:
        return 0

    msg_ids = data[0].split()[-200:]  # Cap to latest 200 bounce notices for speed
    bounced_now = 0

    for num in msg_ids:
        res, msg_data = imap.fetch(num, "(RFC822)")
        if res != "OK" or not msg_data or not msg_data[0]:
            continue

        msg = email.message_from_bytes(msg_data[0][1])
        subj = (msg.get("Subject") or "").lower()

        # Skip temporary 4xx retries (Gmail is still attempting delivery)
        if "delay" in subj or "delivery incomplete" in subj:
            continue

        chunks = [msg.get("X-Failed-Recipients") or "", msg.get("Subject") or ""]
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype in ("text/plain", "message/delivery-status", "text/rfc822-headers"):
                payload = part.get_payload(decode=True)
                if payload:
                    chunks.append(payload.decode(errors="ignore"))
                else:
                    chunks.append(part.as_string())

        full_text = "\n".join(chunks)

        # Grab short diagnostic reason if available
        diag = re.search(r"Diagnostic-Code:\s*(.+)", full_text, re.IGNORECASE)
        reason = diag.group(1).strip()[:120] if diag else "Permanent delivery failure (bounce)"

        found_addrs = {addr.lower() for addr in EMAIL_RE.findall(full_text)}
        for addr in found_addrs:
            if addr in sent_map:
                row_id, brand = sent_map.pop(addr)
                conn.execute(
                    "UPDATE outreach SET status = 'bounced', reply_info = ? WHERE id = ?",
                    (reason, row_id),
                )
                bounced_now += 1
                print(f"[BOUNCED] {brand} ({addr}) -> {reason}")

    conn.commit()
    return bounced_now

def send_followups(conn, cfg, dry_run=False):
    if not dry_run:
        print("Checking inbox for replies first...")
        check_replies(conn, cfg)

    now_iso = datetime.now().isoformat(timespec="seconds")
    rows = conn.execute(
        """
        SELECT * FROM outreach
        WHERE status = 'sent' AND followup_due <= ?
        ORDER BY followup_due
        """,
        (now_iso,),
    ).fetchall()

    if not rows:
        print("No follow-ups due right now.")
        return

    smtp = None
    if not dry_run:
        smtp = smtplib.SMTP_SSL("smtp.gmail.com", 465)
        smtp.login(cfg["email"], cfg["password"])

    try:
        for i, row in enumerate(rows):
            subject, body = build_followup_pitch(row, cfg)

            if dry_run:
                print(
                    f"\n[DRY RUN FOLLOW-UP | {row['target_type'].upper()}] "
                    f"To: {row['email']} | Subject: {subject}\n{body}"
                )
                continue

            msg = EmailMessage()
            msg["Subject"] = subject
            msg["From"] = f"{cfg['name']} <{cfg['email']}>"
            msg["To"] = row["email"]
            if row["message_id"]:
                msg["In-Reply-To"] = row["message_id"]
                msg["References"] = row["message_id"]
            msg.set_content(body)

            smtp.send_message(msg)
            conn.execute(
                "UPDATE outreach SET status = 'followed_up', followed_up_at = ? WHERE id = ?",
                (datetime.now().isoformat(timespec="seconds"), row["id"]),
            )
            conn.commit()
            print(f"[FOLLOWED UP | {row['target_type'].upper()}] {row['brand']} ({row['email']})")

            if i < len(rows) - 1:
                delay = random.randint(45, 75)
                time.sleep(delay)
    finally:
        if smtp:
            smtp.quit()


def show_status(conn):
    rows = conn.execute("SELECT * FROM outreach ORDER BY id").fetchall()
    if not rows:
        print("Database is empty. Run: python pitch_bot.py sync")
        return

    print(f"\n{'ID':<4} {'TYPE':<6} {'BRAND':<22} {'STATUS':<12} {'SENT':<12} {'FOLLOW-UP':<12} {'NOTES'}")
    print("-" * 96)
    for r in rows:
        sent = (r["sent_at"] or "-")[:10]
        due = (r["followup_due"] or "-")[:10] if r["status"] == "sent" else "-"
        note = (r["reply_info"] or "")[:25]
        print(
            f"{r['id']:<4} {r['target_type']:<6} {r['brand'][:21]:<22} "
            f"{r['status']:<12} {sent:<12} {due:<12} {note}"
        )

    summary = conn.execute(
        "SELECT target_type, status, COUNT(*) AS cnt FROM outreach "
        "GROUP BY target_type, status ORDER BY target_type, status"
    ).fetchall()

    delivered_total = sum(r["cnt"] for r in summary if r["status"] in ("sent", "followed_up", "replied"))
    replied_total = sum(r["cnt"] for r in summary if r["status"] == "replied")
    left_total = sum(r["cnt"] for r in summary if r["status"] == "pending")
    bounced_total = sum(r["cnt"] for r in summary if r["status"] == "bounced")
    failed_total = sum(r["cnt"] for r in summary if r["status"] == "failed")
    attempted_total = delivered_total + bounced_total

    rate = (bounced_total / attempted_total * 100) if attempted_total else 0.0
    health = "HEALTHY" if rate < 3 else ("CAUTION" if rate <= 5 else "AT RISK - PAUSE 48H")

    print("-" * 96)
    print(
        f"TOTAL ({len(rows)}) -> Delivered: {delivered_total} (Replied: {replied_total}) | "
        f"Left: {left_total} | Bounced: {bounced_total} | Failed: {failed_total}"
    )
    print(f"GMAIL HEALTH -> Bounce rate: {bounced_total}/{attempted_total} ({rate:.1f}%) [{health}]")
    for r in summary:
        print(f"  {r['target_type']:<6} | {r['status']:<12} : {r['cnt']}")
    print()


def main():
    parser = argparse.ArgumentParser(description="Automated Guitar Sponsorship Outreach CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("sync", help="Import and auto-classify brands/stores from brands.csv")

    p_send = sub.add_parser("send", help="Send initial pitches to pending targets")
    p_send.add_argument("--limit", type=int, default=10, help="Max emails per run (default: 10)")
    p_send.add_argument(
        "--type",
        dest="target_type",
        choices=["all", "brand", "store"],
        default="all",
        help="Filter by target type (default: all)",
    )
    p_send.add_argument("--dry-run", action="store_true", help="Preview emails without sending")

    sub.add_parser("check-replies", help="Scan Gmail inbox for replies")

    p_fu = sub.add_parser("followup", help="Send threaded 7-day follow-ups to non-responders")
    p_fu.add_argument("--dry-run", action="store_true", help="Preview follow-ups without sending")

    sub.add_parser("status", help="Display outreach tracker table")

    args = parser.parse_args()
    conn = init_db()

    if args.cmd == "sync":
        sync_csv(conn)
    elif args.cmd == "status":
        show_status(conn)
    else:
        cfg = get_config()
        if args.cmd == "send":
            send_initial(conn, cfg, limit=args.limit, target_type=args.target_type, dry_run=args.dry_run)
        elif args.cmd == "check-replies":
            check_replies(conn, cfg)
        elif args.cmd == "followup":
            send_followups(conn, cfg, dry_run=args.dry_run)


if __name__ == "__main__":
    main()