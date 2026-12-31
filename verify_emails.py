import argparse
import csv
import os
import re
import sqlite3
import dns.resolver

EMAIL_RE = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")

BAD_EXTENSIONS = (
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg",
    ".js", ".css", ".woff", ".woff2", ".pdf", ".ico",
)

JUNK_DOMAINS = {
    "example.com", "domain.com", "email.com", "test.com", "yourdomain.com",
    "wixpress.com", "sentry.wixpress.com", "sentry-next.wixpress.com",
    "sentry.io", "squarespace.com", "godaddy.com", "localhost",
}

TYPO_DOMAINS = {
    "gamil.com", "gmial.com", "gnail.com", "gmal.com", "gmail.co", "gmail.con",
    "yaho.com", "yahoo.co", "yahoo.con", "hotmial.com", "outlok.com", "rediffmial.com",
}

BAD_PREFIXES = (
    "noreply", "no-reply", "donotreply", "do-not-reply", "mailer-daemon",
    "postmaster", "webmaster", "abuse", "privacy", "legal", "dmca", "unsubscribe",
)

resolver = dns.resolver.Resolver()
resolver.timeout = 4.0
resolver.lifetime = 4.0
mx_cache = {}


def has_mx(domain: str) -> bool:
    if domain in mx_cache:
        return mx_cache[domain]
    try:
        answers = resolver.resolve(domain, "MX")
        valid = any(str(r.exchange).strip(".") != "" for r in answers)
    except Exception:
        valid = False
    mx_cache[domain] = valid
    return valid


def load_existing_emails(brands_csv: str, db_path: str) -> set[str]:
    existing = set()
    if os.path.exists(brands_csv):
        with open(brands_csv, newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                em = (row.get("email") or "").strip().lower()
                if em:
                    existing.add(em)
    if os.path.exists(db_path):
        conn = sqlite3.connect(db_path)
        try:
            for (em,) in conn.execute("SELECT email FROM outreach"):
                if em:
                    existing.add(em.strip().lower())
        except sqlite3.Error:
            pass
        finally:
            conn.close()
    return existing


def check_email(addr: str, existing: set[str], seen_batch: set[str]) -> str | None:
    if not addr or not EMAIL_RE.match(addr):
        return "invalid_syntax"
    if addr.endswith(BAD_EXTENSIONS):
        return "asset_filename"
    local, domain = addr.rsplit("@", 1)
    if any(local.startswith(p) for p in BAD_PREFIXES):
        return "blocked_prefix"
    if domain in JUNK_DOMAINS or domain.endswith(".wixpress.com"):
        return "junk_domain"
    if domain in TYPO_DOMAINS:
        return "domain_typo"
    if addr in existing:
        return "duplicate_existing"
    if addr in seen_batch:
        return "duplicate_in_batch"
    if not has_mx(domain):
        return "no_mx_record"
    return None


def main():
    parser = argparse.ArgumentParser(description="Clean and MX-verify scraped emails.")
    parser.add_argument("input_csv", help="Path to raw scraped CSV (columns: brand,email,ig_handle,model_interest)")
    parser.add_argument("--brands", default="brands.csv", help="Existing brands.csv (default: brands.csv)")
    parser.add_argument("--db", default="outreach.db", help="Existing SQLite DB (default: outreach.db)")
    parser.add_argument("--out", default="verified_new.csv", help="Clean output CSV (default: verified_new.csv)")
    parser.add_argument("--rejected", default="rejected_emails.csv", help="Rejected rows log")
    parser.add_argument("--append", action="store_true", help="Directly append verified rows to brands.csv")
    args = parser.parse_args()

    existing = load_existing_emails(args.brands, args.db)
    seen_batch = set()
    kept, dropped = [], []
    reasons = {}

    with open(args.input_csv, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            brand = (row.get("brand") or "").strip().replace(",", "")
            addr = (row.get("email") or "").strip().lower()
            ig = (row.get("ig_handle") or "").strip()
            model = (row.get("model_interest") or "Electric or Acoustic Guitar Collab").strip().replace(",", "")

            reason = check_email(addr, existing, seen_batch)
            if reason:
                reasons[reason] = reasons.get(reason, 0) + 1
                dropped.append({"brand": brand, "email": addr, "reason": reason})
            else:
                seen_batch.add(addr)
                kept.append({
                    "brand": brand,
                    "email": addr,
                    "ig_handle": ig,
                    "model_interest": model,
                })

    fieldnames = ["brand", "email", "ig_handle", "model_interest"]
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(kept)

    with open(args.rejected, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["brand", "email", "reason"])
        writer.writeheader()
        writer.writerows(dropped)

    if args.append and kept:
        file_exists = os.path.exists(args.brands)
        with open(args.brands, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            if not file_exists:
                writer.writeheader()
            writer.writerows(kept)

    print(f"\nChecked: {len(kept) + len(dropped)} | Verified: {len(kept)} | Rejected: {len(dropped)}")
    if reasons:
        print("Rejection breakdown:")
        for k, v in sorted(reasons.items(), key=lambda x: -x[1]):
            print(f"  {k:<22}: {v}")
    print(f"Saved clean rows to: {args.out}")
    if args.append and kept:
        print(f"Appended {len(kept)} verified rows to {args.brands}. Run: python pitch_bot.py sync")


if __name__ == "__main__":
    main()