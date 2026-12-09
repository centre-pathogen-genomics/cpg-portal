import pytest

from app.core.email_policy import (
    canonicalize_email,
    is_allowlisted,
    normalize_pattern,
    pattern_matches,
)


@pytest.mark.parametrize(
    ("email", "canonical"),
    [
        ("Alice@Example.ORG", "alice@example.org"),
        ("alice+bugs@example.org", "alice@example.org"),
        ("a.lice+x@gmail.com", "alice@gmail.com"),
        ("A.Lice@GoogleMail.com", "alice@gmail.com"),
        # dots matter outside Gmail
        ("a.lice@example.org", "a.lice@example.org"),
        # nothing left before the tag: keep the address as it is
        ("+tag@example.org", "+tag@example.org"),
    ],
)
def test_canonicalize_email(email: str, canonical: str) -> None:
    assert canonicalize_email(email) == canonical


@pytest.mark.parametrize(
    ("pattern", "email", "expected"),
    [
        ("@unimelb.edu.au", "Bob@UniMelb.edu.au", True),
        ("@unimelb.edu.au", "bob@student.unimelb.edu.au", False),
        ("@unimelb.edu.au", "bob@notunimelb.edu.au", False),
        (".unimelb.edu.au", "bob@unimelb.edu.au", True),
        (".unimelb.edu.au", "bob@student.unimelb.edu.au", True),
        (".unimelb.edu.au", "bob@evilunimelb.edu.au", False),
        (".edu", "bob@mit.edu", True),
        (".edu", "bob@mit.edu.au", False),
        ("alice@gmail.com", "a.lice+portal@gmail.com", True),
        ("alice@gmail.com", "alice2@gmail.com", False),
        ("*.edu", "bob@mit.edu", True),
        ("*.edu", "bob@unimelb.edu.au", False),
        (".edu.*", "bob@mit.edu", True),
        (".edu.*", "bob@cs.mit.edu", True),
        (".edu.*", "bob@notedu", False),
        ("@*.edu.au", "bob@student.unimelb.edu.au", True),
    ],
)
def test_pattern_matches(pattern: str, email: str, expected: bool) -> None:
    assert pattern_matches(normalize_pattern(pattern), email) is expected


def test_empty_allowlist_admits_nobody() -> None:
    assert not is_allowlisted("alice@example.org", [])


@pytest.mark.parametrize(
    "pattern",
    ["example.org", "@", ".", "@a..b", "@a@b", ".org.", "*", ".*", "@*", "*..edu"],
)
def test_normalize_pattern_rejects_malformed(pattern: str) -> None:
    with pytest.raises(ValueError):
        normalize_pattern(pattern)


def test_normalize_pattern_canonicalises_emails() -> None:
    assert normalize_pattern(" A.Lice+x@Gmail.com ") == "alice@gmail.com"
    assert normalize_pattern("@UniMelb.edu.au") == "@unimelb.edu.au"
    assert normalize_pattern("*.EDU") == "*.edu"
    assert normalize_pattern(".EDU.*") == ".edu.*"
