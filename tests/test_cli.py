"""The mcp-server-romm command line and the packaging around it."""

import subprocess
import sys
from importlib.metadata import entry_points, version

import pytest

from romm_mcp import __version__, cli


def test_version_is_the_packages(capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out.strip() == f"mcp-server-romm {__version__}"
    # pyproject.toml reads the version from romm_mcp/__init__.py; the installed metadata agrees.
    assert version("mcp-server-romm") == __version__


def test_help_lists_serve(capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--help"])
    assert exit_info.value.code == 0
    assert "serve" in capsys.readouterr().out


@pytest.mark.parametrize("argv", [["serve", "--help"], ["--http", "--help"]])
def test_serve_options_with_or_without_the_command(capsys, argv):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(argv)
    assert exit_info.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith("usage: mcp-server-romm serve")
    assert "--http" in out
    assert "--insecure-no-auth" in out


def test_unknown_command_is_refused(capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["bogus"])
    assert exit_info.value.code == 2
    assert "invalid choice: 'bogus'" in capsys.readouterr().err


def test_bad_serve_option_is_refused_before_anything_runs(capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["serve", "--http", "--port", "carrier-pigeon"])
    assert exit_info.value.code == 2
    assert "--port" in capsys.readouterr().err


def test_python_dash_m_runs_the_same_command_line():
    result = subprocess.run(
        [sys.executable, "-m", "romm_mcp", "--version"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == f"mcp-server-romm {__version__}"


def test_console_scripts():
    scripts = {ep.name: ep.value for ep in entry_points(group="console_scripts")}
    assert scripts["mcp-server-romm"] == "romm_mcp.cli:main"
    assert scripts["romm-mcp"] == "romm_mcp.server:main"  # upstream's name, kept
