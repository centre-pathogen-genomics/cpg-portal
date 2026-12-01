import pytest

from app.run_spec import render_command


def _selection(name: str, version: str, path: str) -> dict[str, str]:
    return {"name": name, "version": version, "path": path}


def test_a_single_database_is_available_as_database() -> None:
    selection = _selection("mlst-db", "20260721", "/data/mlst-db")
    assert (
        render_command(
            "echo {{ database.path }} {{ database.version }} {{ database.name }}",
            {},
            1,
            [selection],
        )
        == "echo /data/mlst-db 20260721 mlst-db"
    )


def test_multiple_databases_are_available_by_name() -> None:
    selections = [
        _selection("mlst-db", "20260721", "/data/mlst-db"),
        _selection("blast-nt", "2025-01", "/data/blast-nt"),
    ]
    rendered = render_command(
        "echo {{ databases['mlst-db'].path }} {{ databases['blast-nt'].version }}",
        {},
        1,
        selections,
    )
    assert rendered == "echo /data/mlst-db 2025-01"


def test_a_missing_named_database_fails_loudly() -> None:
    with pytest.raises(ValueError, match="not selected"):
        render_command(
            "echo {{ databases['missing'].path }}",
            {},
            1,
            [_selection("mlst-db", "1", "/data/mlst-db")],
        )


def test_database_requires_exactly_one_selection() -> None:
    with pytest.raises(ValueError, match="selects 0"):
        render_command("echo {{ database.path }}", {}, 1, [])

    with pytest.raises(ValueError, match="selects 2"):
        render_command(
            "echo {{ database.path }}",
            {},
            1,
            [
                _selection("a", "1", "/data/a"),
                _selection("b", "1", "/data/b"),
            ],
        )


def test_database_paths_are_shell_quoted() -> None:
    assert (
        render_command(
            "echo {{ database.path }}",
            {},
            1,
            [_selection("my db", "1", "/data/my db")],
        )
        == "echo '/data/my db'"
    )


def test_a_guarded_database_renders_without_a_selection() -> None:
    template = "cat {% if database %}{{ database.path }}/README.txt{% endif %} hi"
    assert render_command(template, {}, 1, []) == "cat  hi"


def test_a_guarded_database_renders_with_several_selections() -> None:
    template = "cat {% if database %}{{ database.path }}/README.txt{% endif %} hi"
    assert (
        render_command(
            template,
            {},
            1,
            [_selection("a", "1", "/data/a"), _selection("b", "1", "/data/b")],
        )
        == "cat  hi"
    )


def test_database_is_undefined_when_not_selected() -> None:
    assert (
        render_command(
            "{% if database is defined %}yes{% else %}no{% endif %}", {}, 1, []
        )
        == "no"
    )
    with pytest.raises(ValueError, match="selects 0"):
        render_command("{{ database }}", {}, 1, [])
