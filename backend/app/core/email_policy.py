"""Email canonicalisation and signup-allowlist matching.

Pure helpers: no FastAPI, settings or database imports.

The canonical form identifies a mailbox rather than an address, so aliases of
one inbox cannot each enroll: it is lowercase, drops a ``+tag`` from the local
part (Gmail, Outlook, iCloud and Fastmail all deliver ``user+tag`` to
``user``), and for Gmail also drops dots and folds ``googlemail.com`` into
``gmail.com``.

Allowlist patterns come in three shapes:

- ``alice@example.org``: that mailbox (compared canonically, so
  ``a.lice+x@gmail.com`` matches ``alice@gmail.com``);
- ``@example.org``: any address at exactly that domain;
- ``.example.org``: any address at that domain or one of its subdomains. A
  pattern like ``.edu`` matches a whole public suffix; callers should make the
  admin confirm those.
"""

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


def normalize_pattern(pattern: str) -> str:
    """Return the stored form of an allowlist pattern, or raise ValueError."""
    p = pattern.strip().lower()
    if p.startswith("@") or p.startswith("."):
        domain = p[1:]
        labels = domain.split(".")
        if not domain or "@" in domain or any(not label for label in labels):
            raise ValueError(f"Not a valid domain pattern: {pattern!r}")
        return p
    if "@" in p:
        return canonicalize_email(p)
    raise ValueError(
        "Use an email address, @domain for one domain, "
        "or .domain for a domain and its subdomains"
    )


def pattern_matches(pattern: str, email: str) -> bool:
    """Whether a normalised pattern admits the address."""
    canonical = canonicalize_email(email)
    domain = canonical.rpartition("@")[2]
    if pattern.startswith("@"):
        return domain == pattern[1:]
    if pattern.startswith("."):
        return domain == pattern[1:] or domain.endswith(pattern)
    return canonical == pattern


def is_allowlisted(email: str, patterns: list[str]) -> bool:
    return any(pattern_matches(p, email) for p in patterns)
