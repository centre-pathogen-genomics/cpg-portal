import pytest
from jinja2.exceptions import SecurityError
from pydantic import ValidationError

from app.models import SetupFile
from app.run_spec import (
    render_command,
    render_target_path,
    render_template,
    setup_file_values,
)

ESCAPE = "{{ cpus.__class__.__mro__[1].__subclasses__() }}"


@pytest.mark.parametrize(
    "render",
    [
        lambda: render_command(ESCAPE, {}, 1),
        lambda: render_template(ESCAPE.replace("cpus", "x"), {"x": 1}),
        lambda: render_target_path(ESCAPE.replace("cpus", "''"), {}),
    ],
)
def test_tool_templates_cannot_reach_python_internals(render) -> None:
    with pytest.raises(SecurityError):
        render()


def test_tool_templates_cannot_mutate_values() -> None:
    with pytest.raises(SecurityError):
        render_command("{{ reads.append('x') }}", {"reads": ["a"]}, 1)


def test_tool_templates_keep_working() -> None:
    sheet = (
        "{% for read in reads %}{{ read.split('.')[0] }},"
        "{{ scheme | replace('_', '/') }}\n{% endfor %}"
    )
    assert (
        render_template(sheet, {"reads": ["a.fq", "b.fq"], "scheme": "x_y"})
        == "a,x/y\nb,x/y\n"
    )
    assert (
        render_command("run {{ files | flatten | join(' ') }}", {"files": [["a"]]}, 1)
        == "run a"
    )


def test_setup_files_get_declared_values_without_control_characters() -> None:
    params = [
        {"name": "accessions", "param_type": "str"},
        {"name": "mode", "param_type": "enum"},
        {"name": "threads", "param_type": "int"},
    ]
    values = setup_file_values(
        params,
        {
            "accessions": "SRR28588231, ERR1018173\nPRJNA675068\tx",
            "mode": "a/b",
            "threads": 4,
            "undeclared": "$(id)",
        },
    )
    assert values == {
        "accessions": "SRR28588231, ERR1018173PRJNA675068x",
        "mode": "a/b",
        "threads": 4,
    }
    # A comma-separated list a template splits keeps working (sracha).
    sheet = "{% for a in accessions.split(',') %}{{ a | trim }}\n{% endfor %}"
    assert render_template(sheet, {"accessions": "SRR1, ERR2"}) == "SRR1\nERR2\n"


@pytest.mark.parametrize(
    "name", ["", ".", "..", "../evil.pth", "/etc/cron.d/x", "a/b", "a\\b", "a\x00"]
)
def test_setup_file_names_cannot_leave_the_work_dir(name: str) -> None:
    with pytest.raises(ValidationError):
        SetupFile(name=name, content="")
