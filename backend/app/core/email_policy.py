"""Email canonicalisation and signup-allowlist matching.

Pure helpers: no FastAPI, settings or database imports.

The canonical form identifies a mailbox rather than an address, so aliases of
one inbox cannot each enroll: it is lowercase, drops a ``+tag`` from the local
part (Gmail, Outlook, iCloud and Fastmail all deliver ``user+tag`` to
``user``), and for Gmail also drops dots and folds ``googlemail.com`` into
``gmail.com``.

Patterns come in these shapes:

- ``alice@example.org``: that mailbox (compared canonically, so
  ``a.lice+x@gmail.com`` matches ``alice@gmail.com``);
- ``@example.org``: any address at exactly that domain;
- ``.example.org``: any address at that domain or one of its subdomains. A
  pattern like ``.edu`` matches a whole public suffix; callers should make the
  admin confirm those;
- a domain pattern containing ``*``, where ``*`` matches any run of characters
  including dots: ``*.edu`` admits every address at a ``.edu`` domain, and
  ``.edu.*`` is its label-boundary spelling (the trailing ``.*`` is optional,
  so it admits ``mit.edu`` as well as ``cs.mit.edu``).
"""

import re

_GMAIL_DOMAINS = frozenset({"gmail.com", "googlemail.com"})


def _split(email: str) -> tuple[str, str]:
    local, sep, domain = email.strip().lower().rpartition("@")
    if not sep or not local or not domain:
        raise ValueError(f"Not an email address: {email!r}")
    return local, domain


def canonicalize_email(email: str) -> str:
    local, domain = _split(email)
    # Keep the local part as-is if stripping the tag would leave it empty.
    base = local.split("+", 1)[0] or local
    if domain in _GMAIL_DOMAINS:
        base = base.replace(".", "") or base
        domain = "gmail.com"
    return f"{base}@{domain}"


def _validate_domain_pattern(domain: str, pattern: str) -> None:
    labels = domain.split(".")
    if not domain or "@" in domain or any(not label for label in labels):
        raise ValueError(f"Not a valid domain pattern: {pattern!r}")
    # A pattern that is only wildcards (`*`, `.*`) would admit every domain;
    # require at least one literal label so that is never accidental.
    if not domain.replace("*", "").strip("."):
        raise ValueError(f"Not a valid domain pattern: {pattern!r}")


def normalize_pattern(pattern: str) -> str:
    """Return the stored form of an allowlist pattern, or raise ValueError."""
    p = pattern.strip().lower()
    if p.startswith("@"):
        _validate_domain_pattern(p[1:], pattern)
        return p
    if p.startswith(".") or "*" in p:
        domain = p[1:] if p.startswith(".") else p
        _validate_domain_pattern(domain, pattern)
        return p
    if "@" in p:
        return canonicalize_email(p)
    raise ValueError(
        "Use an email address, @domain for one domain, .domain for a domain "
        "and its subdomains, or a domain pattern with * wildcards"
    )


def _domain_pattern_matches(pattern: str, domain: str) -> bool:
    """Match a domain against a ``*`` wildcard pattern.

    ``*`` matches any run of characters including dots, so it can span labels.
    A leading dot anchors at a label boundary (``.edu`` must not match
    ``notedu``); a trailing ``.*`` is optional, because "this domain and
    anything below it" includes the domain itself.
    """
    anchored = pattern.startswith(".")
    body = pattern[1:] if anchored else pattern
    optional_suffix = ""
    if body.endswith(".*"):
        body = body[:-2]
        optional_suffix = r"(?:\..*)?"
    body = re.escape(body).replace(r"\*", ".*")
    prefix = r"(?:^|\.)" if anchored else ""
    return re.search(prefix + body + optional_suffix + r"$", domain) is not None


def _pattern_matches(pattern: str, canonical: str, domain: str) -> bool:
    if pattern.startswith("@"):
        target = pattern[1:]
        if "*" in target:
            return _domain_pattern_matches(target, domain)
        return domain == target
    if "*" in pattern:
        return _domain_pattern_matches(pattern, domain)
    if pattern.startswith("."):
        return domain == pattern[1:] or domain.endswith(pattern)
    return canonical == pattern


def pattern_matches(pattern: str, email: str) -> bool:
    """Whether a normalised pattern admits the address."""
    canonical = canonicalize_email(email)
    return _pattern_matches(pattern, canonical, canonical.rpartition("@")[2])


def is_allowlisted(email: str, patterns: list[str]) -> bool:
    """Canonicalise once, then test every pattern (blocklists are large)."""
    canonical = canonicalize_email(email)
    domain = canonical.rpartition("@")[2]
    return any(_pattern_matches(p, canonical, domain) for p in patterns)
