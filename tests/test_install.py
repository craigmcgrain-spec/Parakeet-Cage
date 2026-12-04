"""Tests for parakeet_cage.install - the CLI installer's decisions, not its side effects."""
import io
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from parakeet_cage import install, model_store


def _sparse(path: Path, size: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as handle:
        handle.truncate(size)
    return path


def _weights_in(directory: Path) -> Path:
    for spec in model_store.MODEL_FILES:
        _sparse(directory / spec.name, spec.size)
    return directory


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Never touch the real ~/.local: the installer writes into HOME and XDG_DATA_HOME."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    return home


class Recorder:
    """Fake subprocess.run and fetch, with the calls they received."""

    def __init__(self, returncode: int = 0, writes_weights: bool = True, raises=None):
        self.returncode = returncode
        self.writes_weights = writes_weights
        self.raises = raises
        self.commands = []
        self.fetches = []

    def run(self, command, **kwargs):
        self.commands.append(list(command))
        return SimpleNamespace(returncode=self.returncode, stdout="", stderr="")

    def fetch(self, dest, **kwargs):
        self.fetches.append((str(dest), kwargs.get("on_progress")))
        if self.raises is not None:
            raise self.raises
        if self.writes_weights:
            _weights_in(Path(dest))
        return Path(dest)


def _installer(tmp_path, recorder, *, answers=(), interactive=True, skip_desktop=True, **kwargs):
    """Installer with stubbed side effects; the launcher is off unless a test wants it."""
    answer_iter = iter(answers)
    lines = []
    installer = install.Installer(
        tmp_path,
        interactive=interactive,
        skip_desktop=skip_desktop,
        log=lines.append,
        ask_fn=lambda prompt: next(answer_iter, ""),
        run=recorder.run,
        fetch=recorder.fetch,
        requirements=lambda: [],
        **kwargs,
    )
    return installer, lines


def test_non_tty_without_flags_refuses(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert install.main([]) == 2
    assert "--no-model" in capsys.readouterr().err


def test_conflicting_flags_are_rejected():
    with pytest.raises(SystemExit) as excinfo:
        install.main(["--yes", "--no-model"])
    assert excinfo.value.code == 2


def test_download_question_defaults_to_yes(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    recorder = Recorder()
    installer, lines = _installer(tmp_path, recorder, answers=[""])
    assert installer.run_all() == 0
    assert len(recorder.fetches) == 1
    dest = recorder.fetches[0][0]
    assert dest == str(model_store.user_model_dir())
    assert recorder.fetches[0][1] is model_store.print_progress
    assert any("Installed" in line for line in lines)


def test_declining_the_download_leaves_instructions(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    recorder = Recorder()
    installer, lines = _installer(tmp_path, recorder, answers=["n"])
    assert installer.run_all() == 0
    assert recorder.fetches == []
    text = "\n".join(lines)
    assert "parakeet-cage --fetch-model" in text
    assert "./install.sh" in text


def test_model_already_in_the_clone_is_not_asked_about(tmp_path):
    _weights_in(tmp_path / "models" / model_store.MODEL_DIR_NAME)
    recorder = Recorder()
    installer, lines = _installer(tmp_path, recorder)
    assert installer.run_all() == 0
    assert recorder.fetches == []
    assert any("Already installed (clone)" in line for line in lines)


def test_old_redux_weights_are_pointed_out(tmp_path, monkeypatch):
    old = model_store.data_dir() / "models" / "parakeet-redux"
    old.mkdir(parents=True)
    recorder = Recorder()
    installer, lines = _installer(tmp_path, recorder, skip_model=True)
    assert installer.run_all() == 0
    assert any("no longer used" in line and str(old) in line for line in lines)


def test_skip_model_never_asks_and_never_fetches(tmp_path):
    recorder = Recorder()
    installer, lines = _installer(tmp_path, recorder, skip_model=True)
    assert installer.run_all() == 0
    assert recorder.fetches == []
    assert any("--fetch-model" in line for line in lines)


def test_skip_app_skips_pip_only(tmp_path):
    recorder = Recorder()
    installer, _ = _installer(tmp_path, recorder, skip_app=True, answers=["n"])
    assert installer.run_all() == 0
    assert recorder.commands == []


def test_pip_failure_aborts_before_the_model(tmp_path):
    recorder = Recorder(returncode=1)
    installer, lines = _installer(tmp_path, recorder, answers=[""])
    assert installer.run_all() == 1
    assert recorder.fetches == []
    assert any("Could not create the virtual environment" in line for line in lines)


def test_app_install_builds_a_venv_with_system_packages(tmp_path):
    recorder = Recorder()
    installer, _ = _installer(tmp_path, recorder, answers=["n"])
    assert installer.install_app() == 0
    venv = install.venv_dir()
    assert recorder.commands == [
        [install.sys.executable, "-m", "venv", "--system-site-packages", str(venv)],
        [str(venv / "bin" / "python"), "-m", "pip", "install", "--upgrade", "-e", str(tmp_path)],
    ]


def _fake_venv(version: str):
    venv = install.venv_dir()
    (venv / "bin").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text(f"home = /usr/bin\nversion = {version}.2\n")
    (venv / "bin" / "python").write_text("")
    return venv


def test_an_existing_venv_for_this_python_is_reused(tmp_path):
    _fake_venv(install.current_version())
    recorder = Recorder()
    installer, _ = _installer(tmp_path, recorder)
    installer.install_app()
    assert [cmd[1:3] for cmd in recorder.commands] == [["-m", "pip"]]


def test_a_venv_for_an_older_python_is_rebuilt(tmp_path):
    """Fedora 44 -> 45 moved python3 from 3.14 to 3.15; the old venv must not survive."""
    venv = _fake_venv("3.1")
    (venv / "stale").write_text("x")
    recorder = Recorder()
    installer, lines = _installer(tmp_path, recorder)
    installer.install_app()
    assert not (venv / "stale").exists()
    assert recorder.commands[0][1:3] == ["-m", "venv"]
    assert any("Rebuilding" in line for line in lines)


def test_scripts_are_linked_and_old_user_pip_scripts_replaced(tmp_path, isolated_home):
    venv = _fake_venv(install.current_version())
    (venv / "bin" / "parakeet-cage").write_text("#!venv\n")
    bindir = isolated_home / ".local" / "bin"
    bindir.mkdir(parents=True)
    (bindir / "parakeet-cage").write_text("#!/usr/bin/python3\nfrom parakeet_cage.app import main\n")
    (bindir / "parakeet-cage-install").write_text("#!/bin/sh\necho someone else's\n")
    installer, _ = _installer(tmp_path, Recorder())
    installer.link_scripts()
    assert (bindir / "parakeet-cage").resolve() == (venv / "bin" / "parakeet-cage").resolve()
    assert not (bindir / "parakeet-cage-install").is_symlink()


def test_fetch_failure_is_reported_and_not_retried(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    recorder = Recorder(raises=model_store.ModelFetchError("boom: connection reset"))
    installer, lines = _installer(tmp_path, recorder, answers=[""])
    assert installer.run_all() == 3
    assert any("connection reset" in line for line in lines)
    assert any("Re-run ./install.sh" in line for line in lines)


def test_fetch_that_writes_nothing_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    recorder = Recorder(writes_weights=False)
    installer, lines = _installer(tmp_path, recorder, answers=[""])
    assert installer.run_all() == 3
    assert any("error:" in line for line in lines)


def test_launcher_writes_a_menu_entry_and_icon(tmp_path, monkeypatch, capsys):
    pytest.importorskip("PIL")
    data_home = tmp_path / "xdg"
    monkeypatch.setenv("XDG_DATA_HOME", str(data_home))
    monkeypatch.setattr(install, "console_script_path", lambda: install.venv_dir() / "bin" / "parakeet-cage")
    recorder = Recorder()
    installer, lines = _installer(tmp_path, recorder, skip_model=True, skip_desktop=False)
    assert installer.run_all() == 0

    entry = data_home / "applications" / "parakeet-cage.desktop"
    fields = dict(
        line.split("=", 1) for line in entry.read_text().splitlines() if "=" in line
    )
    assert fields["Exec"].endswith("/parakeet-cage") and fields["Exec"].startswith("/")
    assert fields["TryExec"] == fields["Exec"]
    assert fields["Icon"] == "parakeet-cage"
    assert fields["Terminal"] == "false"
    assert (data_home / "icons" / "hicolor" / "256x256" / "apps" / "parakeet-cage.png").read_bytes()[:4] == b"\x89PNG"
    assert any("application menu" in line for line in lines)


def test_launcher_overwrites_a_stale_entry(tmp_path, monkeypatch):
    data_home = tmp_path / "xdg"
    monkeypatch.setenv("XDG_DATA_HOME", str(data_home))
    entry = data_home / "applications" / "parakeet-cage.desktop"
    entry.parent.mkdir(parents=True)
    entry.write_text("Exec=/old/parakeet-cage\n")
    recorder = Recorder()
    installer, _ = _installer(tmp_path, recorder, skip_model=True, skip_desktop=False)
    installer.run_all()
    assert "/old/parakeet-cage" not in entry.read_text()
    assert "Name=Parakeet Cage" in entry.read_text()


def test_launcher_can_be_skipped(tmp_path, monkeypatch):
    data_home = tmp_path / "xdg"
    monkeypatch.setenv("XDG_DATA_HOME", str(data_home))
    recorder = Recorder()
    installer, lines = _installer(tmp_path, recorder, skip_model=True, skip_desktop=True)
    assert installer.run_all() == 0
    assert not (data_home / "applications").exists()
    assert any("--no-desktop" in line for line in lines)


def test_launcher_falls_back_to_the_module_when_the_script_is_gone(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(install, "console_script_path", lambda: None)
    recorder = Recorder()
    installer, _ = _installer(tmp_path, recorder, skip_model=True, skip_desktop=False)
    assert installer.run_all() == 0
    text = (tmp_path / "xdg" / "applications" / "parakeet-cage.desktop").read_text()
    assert f"Exec={install.sys.executable} -m parakeet_cage.app" in text
    assert "TryExec" not in text


def test_preflight_blocks_when_pip_is_absent(tmp_path):
    recorder = Recorder()
    lines = []
    installer = install.Installer(
        tmp_path,
        skip_desktop=True,
        log=lines.append,
        ask_fn=lambda prompt: "",
        run=recorder.run,
        fetch=recorder.fetch,
        requirements=lambda: [install.Requirement("pip", False, "python3 -m pip")],
    )
    assert installer.run_all() == 1
    assert recorder.commands == [] and recorder.fetches == []
    assert any("Python >= 3.11 with pip and venv is required" in line for line in lines)


def test_assume_yes_answers_the_question(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    recorder = Recorder()
    installer = install.Installer(
        tmp_path,
        assume_yes=True,
        skip_desktop=True,
        log=lambda line: None,
        ask_fn=lambda prompt: pytest.fail("must not prompt with --yes"),
        run=recorder.run,
        fetch=recorder.fetch,
        requirements=lambda: [],
    )
    assert installer.run_all() == 0
    assert len(recorder.fetches) == 1


def test_installer_requires_a_git_clone(tmp_path, monkeypatch):
    monkeypatch.setattr(install, "__file__", str(tmp_path / "parakeet_cage" / "install.py"))
    output = io.StringIO()
    monkeypatch.setattr("sys.stderr", output)
    assert install.main([]) == 2
    assert "git clone" in output.getvalue()


def test_requirements_report_the_running_system():
    reported = {req.label for req in install.collect_requirements()}
    assert {"Python", "pip", "venv", "git", "PyGObject (GTK 3)", "PortAudio"} <= reported


def test_fedora_has_a_package_command(monkeypatch):
    monkeypatch.setattr(install, "distro_id", lambda: "fedora")
    assert install.system_package_command() == install.SYSTEM_PACKAGES["fedora"]


def test_unknown_distro_has_no_command(monkeypatch):
    monkeypatch.setattr(install, "distro_id", lambda: "plan9")
    assert install.system_package_command() is None
