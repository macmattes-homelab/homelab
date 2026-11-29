# File: tests/test_cli_version.py
from typer.testing import CliRunner

from homelab import __version__
from homelab.cli import app

runner = CliRunner()

def test_version_command():
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert f"homelab v{__version__}" in result.stdout
