"""Seed the signup blocklist from a disposable-email-domain list.

By default the upstream disposable-email-domains list is fetched; pass a local
file instead for an offline run. Each domain becomes a `.domain` suffix entry,
so subdomains are covered too. Existing patterns are left untouched.

    uv run python scripts/seed_signup_blocklist.py
    uv run python scripts/seed_signup_blocklist.py path/to/list.conf --dry-run
"""

import argparse
import urllib.request
from pathlib import Path

from sqlmodel import Session, select

from app.core.db import engine
from app.core.email_policy import normalize_pattern
from app.models import SignupBlocklistEntry

DEFAULT_SOURCE = (
    "https://raw.githubusercontent.com/disposable-email-domains/"
    "disposable-email-domains/master/disposable_email_blocklist.conf"
)
NOTE = "disposable-email-domains"


def _read_lines(source: str) -> list[str]:
    if source.startswith(("http://", "https://")):
        with urllib.request.urlopen(source, timeout=30) as response:  # noqa: S310
            text = response.read().decode("utf-8")
    else:
        text = Path(source).read_text()
    return [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def _patterns(domains: list[str]) -> list[str]:
    patterns: set[str] = set()
    for domain in domains:
        domain = domain.lower().strip().rstrip(".")
        # The list is literal domains; skip wildcard or malformed entries.
        if not domain or "*" in domain:
            continue
        try:
            patterns.add(normalize_pattern(f".{domain}"))
        except ValueError:
            continue
    return sorted(patterns)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "source",
        nargs="?",
        default=DEFAULT_SOURCE,
        help="Local list file or URL (default: disposable-email-domains upstream)",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Report without writing rows"
    )
    args = parser.parse_args()

    patterns = _patterns(_read_lines(args.source))
    with Session(engine) as session:
        existing = set(session.exec(select(SignupBlocklistEntry.pattern)).all())
        new = [pattern for pattern in patterns if pattern not in existing]
        print(f"{len(patterns)} patterns in source, {len(new)} new")
        if new and not args.dry_run:
            session.add_all(
                SignupBlocklistEntry(pattern=pattern, note=NOTE) for pattern in new
            )
            session.commit()
            print(f"seeded {len(new)} blocklist entries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
