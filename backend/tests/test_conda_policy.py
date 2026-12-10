import pytest

from app.conda import environment_policy_problems

CHANNELS = ["conda-forge", "bioconda", "defaults"]
GIT_SOURCES = ["https://github.com/MDU-PHL/", "https://github.com/jodyphelan"]


def problems(env: dict) -> list[str]:
    return environment_policy_problems(
        env, allowed_channels=CHANNELS, allowed_git_sources=GIT_SOURCES
    )


def test_allowed_environment_passes() -> None:
    env = {
        "channels": ["conda-forge", "bioconda", "defaults", "nodefaults"],
        "dependencies": [
            "python=3.11",
            "bioconda::kraken2={{version}}",
            "https://conda.anaconda.org/conda-forge::openjdk>=17",
            {
                "pip": [
                    "barbet=={{version}}",
                    "pysam",
                    'tqdm>=4; python_version >= "3.8"',
                    "git+https://github.com/MDU-PHL/salmonella_typing",
                    "git+https://github.com/jodyphelan/pathogen-profiler@v4.3.0",
                ]
            },
        ],
    }
    assert problems(env) == []


@pytest.mark.parametrize(
    "env",
    [
        {"channels": ["attacker"]},
        {"channels": ["https://conda.anaconda.org/attacker"]},
        {"channels": ["https://attacker.example/conda-forge"]},
        {"dependencies": ["attacker::numpy"]},
        {"dependencies": [{"pip": ["git+https://github.com/attacker/pkg"]}]},
        # a lookalike organisation must not pass as a prefix of an allowed one
        {"dependencies": [{"pip": ["git+https://github.com/MDU-PHL-evil/pkg"]}]},
        {"dependencies": [{"pip": ["git+ssh://git@github.com/MDU-PHL/pkg"]}]},
        {"dependencies": [{"pip": ["pkg @ https://attacker.example/pkg.whl"]}]},
        {"dependencies": [{"pip": ["https://attacker.example/pkg.tar.gz"]}]},
        {"dependencies": [{"pip": ["./local/pkg"]}]},
        {"dependencies": [{"pip": ["--index-url https://attacker.example/simple"]}]},
        {"dependencies": [{"pip": ["-e ."]}]},
        {"dependencies": [{"npm": ["left-pad"]}]},
    ],
)
def test_disallowed_sources_are_reported(env: dict) -> None:
    assert problems(env)
