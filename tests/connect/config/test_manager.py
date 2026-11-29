from pathlib import Path

from homelab.connect.config.manager import find_project_root


def test_find_project_root_uses_override(monkeypatch, tmp_path: Path) -> None:
    override = tmp_path / "override-root"
    override.mkdir()
    monkeypatch.setenv("HOMELAB_PROJECT_ROOT", str(override))

    assert find_project_root() == override.resolve()


def test_find_project_root_uses_cwd_pyproject(monkeypatch, tmp_path: Path) -> None:
    repo_root = tmp_path / "repo"
    nested = repo_root / "nested" / "dir"
    nested.mkdir(parents=True)
    (repo_root / "pyproject.toml").write_text("[tool.poetry]\nname = \"demo\"\n", encoding="utf-8")

    monkeypatch.delenv("HOMELAB_PROJECT_ROOT", raising=False)
    monkeypatch.chdir(nested)

    assert find_project_root() == repo_root.resolve()
