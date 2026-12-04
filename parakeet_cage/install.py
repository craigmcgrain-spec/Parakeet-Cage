"""Interactive CLI installer for Parakeet Cage.

Started by `./install.sh` inside a git clone, and afterwards available as the
`parakeet-cage-install` console script. Standard library plus
`parakeet_cage.model_store` only: it must run in a fresh clone, before any
dependency (or this package) has been installed.

The app goes into its own virtual environment (`~/.local/share/parakeet-cage/venv`)
created from the system `python3` with `--system-site-packages`, so PyGObject and
dbus-python still come from the distribution. A venv records the interpreter it was
built for: when the distribution moves to a new Python (Fedora 44 -> 45 moved from
3.14 to 3.15), re-running the installer notices and rebuilds it.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import importlib.util
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from typing import Any, Callable, List, Optional, Sequence, Tuple

from parakeet_cage import desktop, model_store


PYTHON_MIN = (3, 11)

# Distro packages for the bits pip cannot provide: GTK/PyGObject and dbus-python
# are compiled against the system interpreter. Keyed by /etc/os-release ID.
SYSTEM_PACKAGES = {
    "fedora": ("sudo", "dnf", "install", "python3-gobject", "gtk3", "dbus-python", "wl-clipboard", "portaudio"),
    "rhel": ("sudo", "dnf", "install", "python3-gobject", "gtk3", "dbus-python", "wl-clipboard", "portaudio"),
    "centos": ("sudo", "dnf", "install", "python3-gobject", "gtk3", "dbus-python", "wl-clipboard", "portaudio"),
    "debian": ("sudo", "apt-get", "install", "python3-gi", "gir1.2-gtk-3.0", "python3-dbus", "python3-venv",
               "wl-clipboard", "libportaudio2"),
    "ubuntu": ("sudo", "apt-get", "install", "python3-gi", "gir1.2-gtk-3.0", "python3-dbus", "python3-venv",
               "wl-clipboard", "libportaudio2"),
    "arch": ("sudo", "pacman", "-S", "--needed", "python-gobject", "gtk3", "python-dbus", "wl-clipboard", "portaudio"),
    "manjaro": ("sudo", "pacman", "-S", "--needed", "python-gobject", "gtk3", "python-dbus", "wl-clipboard",
                "portaudio"),
}


@dataclass
class Requirement:
    """One preflight line."""

    label: str
    ok: bool
    detail: str
    system: bool = False      # comes from a distro package, not pip
    required: bool = True     # False: reported, never a failure


def _module_available(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def distro_id() -> str:
    """`ID` from /etc/os-release, lowercased, or "" when unreadable."""
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == "ID":
                return value.strip().strip('"').lower()
    except OSError:
        pass
    return ""


def system_package_command() -> Optional[Tuple[str, ...]]:
    """The distro command that installs the system-level dependencies."""
    return SYSTEM_PACKAGES.get(distro_id())


def _library_available(name: str) -> bool:
    import ctypes.util

    return ctypes.util.find_library(name) is not None


def _portal_keyboard_available(run: Callable[..., Any]) -> bool:
    if shutil.which("busctl") is None:
        return False
    try:
        completed = run(
            [
                "busctl", "--user", "introspect",
                "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
            ],
            capture_output=True, text=True, timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.returncode == 0 and "RemoteDesktop" in (completed.stdout or "")


def collect_requirements(run: Callable[..., Any] = subprocess.run) -> List[Requirement]:
    """Preflight checks, without importing anything that needs a display."""
    python_ok = sys.version_info >= PYTHON_MIN
    return [
        Requirement("Python", python_ok, platform.python_version(), required=True),
        Requirement("pip", _module_available("pip"), "python3 -m pip", required=True),
        Requirement(
            "venv", _module_available("venv") and _module_available("ensurepip"),
            "python3 -m venv (python3-venv on Debian/Ubuntu)", system=True, required=True,
        ),
        Requirement("git", shutil.which("git") is not None, "git clone support"),
        Requirement(
            "PyGObject (GTK 3)", _module_available("gi"),
            "python3-gobject - tray icon and settings dialog",
            system=True,
        ),
        Requirement(
            "dbus-python", _module_available("dbus"),
            "dbus-python - Klipper clipboard, portal virtual keyboard",
            system=True,
        ),
        Requirement(
            "PortAudio", _library_available("portaudio"),
            "portaudio - microphone capture",
            system=True,
        ),
        Requirement(
            "wl-clipboard", shutil.which("wl-copy") is not None,
            "wl-clipboard - clipboard on Wayland",
            system=True, required=False,
        ),
        Requirement(
            "xdg-desktop-portal keyboard",
            _portal_keyboard_available(run),
            "portal RemoteDesktop - keystroke injection on Wayland",
            system=True, required=False,
        ),
        Requirement(
            "graphical session",
            bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
            "DISPLAY or WAYLAND_DISPLAY",
            required=False,
        ),
    ]


def venv_dir() -> Path:
    """The app's own virtual environment."""
    return model_store.data_dir() / "venv"


def venv_python(venv: Optional[Path] = None) -> Path:
    return (venv or venv_dir()) / "bin" / "python"


def venv_version(venv: Path) -> Optional[str]:
    """`major.minor` of the interpreter a venv was built for, from its pyvenv.cfg."""
    try:
        for line in (venv / "pyvenv.cfg").read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip() in ("version", "version_info"):
                return ".".join(value.strip().split(".")[:2])
    except OSError:
        return None
    return None


def current_version() -> str:
    return f"{sys.version_info[0]}.{sys.version_info[1]}"


def user_bin_dir() -> Path:
    return Path.home() / ".local" / "bin"


SCRIPTS = ("parakeet-cage", "parakeet-cage-install")


def console_script_path() -> Optional[Path]:
    """The `parakeet-cage` script inside the app's venv, if it is installed.

    A GUI session's PATH need not contain ~/.local/bin, which is why the menu
    entry gets the absolute path rather than the bare command name.
    """
    candidate = venv_dir() / "bin" / "parakeet-cage"
    if candidate.is_file():
        return candidate
    found = shutil.which("parakeet-cage")
    return Path(found) if found else None


def launch_command() -> Tuple[str, str]:
    """The `Exec=` command for the menu entry, and a `TryExec=` path when it is one."""
    script = console_script_path()
    if script is not None:
        return str(script), str(script)
    return f"{sys.executable} -m parakeet_cage.app", ""


class Installer:
    """The whole installation, with its side effects injected for testing."""

    def __init__(
        self,
        repo_root: Path,
        *,
        assume_yes: bool = False,
        skip_model: bool = False,
        skip_app: bool = False,
        skip_desktop: bool = False,
        interactive: bool = True,
        log: Callable[[str], None] = print,
        ask_fn: Optional[Callable[[str], str]] = None,
        run: Callable[..., Any] = subprocess.run,
        fetch: Callable[..., Any] = model_store.fetch_model,
        requirements: Optional[Callable[[], List[Requirement]]] = None,
    ):
        self.repo_root = Path(repo_root)
        self.assume_yes = assume_yes
        self.skip_model = skip_model
        self.skip_app = skip_app
        self.skip_desktop = skip_desktop
        self.interactive = interactive
        self.log = log
        self.ask_fn = ask_fn or input
        self.run = run
        self.fetch = fetch
        self.requirements = requirements or (lambda: collect_requirements(run))

    # -- helpers ------------------------------------------------------------
    def ask(self, question: str, *, default: bool = True) -> bool:
        """Yes/no question; `--yes` answers yes, a blank line takes the default."""
        if self.assume_yes:
            self.log(f"{question} [auto-yes]")
            return True
        answered = self.ask_fn(f"{question} [{'Y/n' if default else 'y/N'}] ").strip().lower()
        if not answered:
            return default
        return answered in ("y", "yes")

    def model_skip_note(self) -> None:
        self.log("  Skipped. Parakeet Cage needs the speech model to transcribe; install it later:")
        for line in model_store.WEIGHTS_HINT.splitlines():
            self.log("  " + line.strip())

    # -- stages -------------------------------------------------------------
    def preflight(self) -> int:
        self.log("\nPreflight")
        requirements = self.requirements()
        for req in requirements:
            if req.ok:
                self.log(f"  [ok  ] {req.label}")
            else:
                mark = "warn" if not req.required else "MISS"
                self.log(f"  [{mark}] {req.label}: {req.detail}")

        if any(not r.ok and r.system for r in requirements):
            command = system_package_command()
            if command:
                self.log(f"\n  System packages for '{distro_id()}':")
                self.log("    " + " ".join(command))
                if self.interactive and not self.assume_yes and self.ask("Run that now?", default=False):
                    if self.run(command).returncode == 0:
                        still_missing = [
                            r.label for r in self.requirements()
                            if not r.ok and r.system and r.required
                        ]
                        self.log(
                            "  Installed." if not still_missing
                            else f"  Still missing: {', '.join(still_missing)}"
                        )
                    else:
                        self.log("  ... the command failed; install those packages yourself.")
            else:
                self.log("\n  Install these with your distribution's package manager:")
                self.log("    PyGObject (GTK 3), python3-dbus, wl-clipboard")

        essential = {"Python", "pip", "venv"}
        if any(not r.ok and r.label in essential for r in requirements):
            self.log("  Python >= 3.11 with pip and venv is required; install it and re-run.")
            return 1
        return 0

    def ensure_venv(self) -> int:
        """Create the venv, or rebuild it when it belongs to another Python version."""
        venv = venv_dir()
        built_for = venv_version(venv)
        if built_for is not None and built_for != current_version():
            self.log(f"  {venv} was built for Python {built_for}; this is {current_version()}. Rebuilding it.")
            shutil.rmtree(venv)
            built_for = None
        if built_for is not None and venv_python(venv).exists():
            self.log(f"  Using {venv} (Python {built_for})")
            return 0
        venv.parent.mkdir(parents=True, exist_ok=True)
        command = [sys.executable, "-m", "venv", "--system-site-packages", str(venv)]
        self.log("  " + " ".join(command))
        if self.run(command).returncode != 0:
            self.log("\n  Could not create the virtual environment. On Debian/Ubuntu: sudo apt install python3-venv")
            return 1
        return 0

    def link_scripts(self) -> None:
        """Point ~/.local/bin at the venv's scripts so 'parakeet-cage' works in a terminal.

        Replaces only our own scripts: symlinks into an old venv, or the scripts an
        older `pip install --user` wrote (which run whatever `python3` is now).
        """
        bindir = user_bin_dir()
        bindir.mkdir(parents=True, exist_ok=True)
        for name in SCRIPTS:
            target = venv_dir() / "bin" / name
            link = bindir / name
            if not target.exists():
                continue
            if link.is_symlink() or link.exists():
                ours = link.is_symlink()
                if not ours:
                    try:
                        ours = "parakeet_cage" in link.read_text(encoding="utf-8", errors="replace")[:2000]
                    except OSError:
                        ours = False
                if not ours:
                    self.log(f"  Left {link} alone (not ours); run {target} directly.")
                    continue
                link.unlink()
            link.symlink_to(target)
        if str(bindir) not in os.environ.get("PATH", "").split(os.pathsep):
            self.log(f"\n  Note: {bindir} is not on PATH, so 'parakeet-cage' will not be found:")
            self.log(f'    export PATH="{bindir}:$PATH"')

    def install_app(self) -> int:
        if self.skip_app:
            self.log("\nApp install: skipped (--skip-app)")
            return 0
        self.log(f"\nApp install: virtual environment in {venv_dir()}")
        if self.ensure_venv():
            return 1
        command = [str(venv_python()), "-m", "pip", "install", "--upgrade", "-e", str(self.repo_root)]
        self.log("  " + " ".join(command))
        if self.run(command).returncode != 0:
            self.log("\n  pip failed. Re-run by hand to see the error:")
            self.log("    " + " ".join(command))
            self.log("  A dependency that fails to compile -> install python3-devel and gcc.")
            return 1
        self.link_scripts()
        return 0

    def install_launcher(self) -> int:
        """Menu entry plus icon, so the app is launchable without a terminal."""
        if self.skip_desktop:
            self.log("\nDesktop entry: skipped (--no-desktop)")
            return 0

        exec_path, tryexec = launch_command()
        applications = desktop.applications_dir()
        applications.mkdir(parents=True, exist_ok=True)
        entry = applications / "parakeet-cage.desktop"
        entry.write_text(
            desktop.render_entry(exec_path, tryexec=tryexec), encoding="utf-8"
        )
        entry.chmod(0o644)

        icon = desktop.icon_dir(Path(applications.parent)) / f"{desktop.ICON_NAME}.png"
        try:
            desktop.write_icon(icon, desktop.ICON_SIZE)
            icon_note = str(icon)
        except ImportError:
            icon_note = "not installed (pillow missing) - the menu shows a generic icon"

        self.log("\nDesktop entry:")
        self.log(f"  {entry}")
        self.log(f"  Exec={exec_path}")
        self.log(f"  icon: {icon_note}")
        self.log("  Launch it from the application menu, or run 'parakeet-cage' in a terminal.")

        refresh = shutil.which("update-desktop-database")
        if refresh:
            self.run([refresh, str(applications)], capture_output=True)
        return 0

    def install_model(self) -> int:
        self.log(f"\nSpeech model: {model_store.MODEL_DESCRIPTION} (CC-BY-4.0)")
        in_clone = self.repo_root / "models" / model_store.MODEL_DIR_NAME
        for candidate, where in ((in_clone, "clone"), (model_store.user_model_dir(), "user data")):
            check = model_store.check_weights(candidate)
            if check.ok:
                self.log(f"  Already installed ({where}): {check.detail}")
                return 0

        if self.skip_model:
            self.model_skip_note()
            return 0
        if not self.ask(
            f"Download the speech model now (~{model_store.DOWNLOAD_MB} MB, one time,"
            f" ~{model_store.INSTALLED_MB} MB on disk, sha256-verified, from github.com)?"
        ):
            self.model_skip_note()
            return 0

        dest = model_store.user_model_dir()
        self.log(f"  Fetching {model_store.ARCHIVE_URL}")
        self.log(f"  into {dest}")
        try:
            self.fetch(dest, on_progress=model_store.print_progress)
        except model_store.ModelFetchError as exc:
            self.log(f"\n  error: {exc}")
            self.log("  Nothing partial was kept. Re-run ./install.sh to try again.")
            return 3

        check = model_store.check_weights(dest)
        if not check.ok:
            self.log(f"\n  error: {check.detail}")
            return 3
        self.log(f"  Installed {check.detail}")
        return 0

    # -- entry --------------------------------------------------------------
    def run_all(self) -> int:
        self.log(f"Parakeet Cage installer\n  clone: {self.repo_root}")
        if self.preflight():
            return 1
        for stage in (self.install_app, self.install_launcher, self.install_model):
            code = stage()
            if code:
                return code
        self.log("\nDone. Next steps")
        self.log("  Launch: application menu -> Parakeet Cage, or 'parakeet-cage' in a terminal.")
        self.log("  Hold F9 in any text field, speak, release; the text appears at the cursor.")
        self.log("  Tray icon: green idle, red recording, amber transcribing.")
        self.log("  parakeet-cage --dictionary   manage your word list")
        self.log("  parakeet-cage --bench-record ~/parakeet-bench   measure accuracy on your voice")
        self.log("  The app reads the model from disk and makes no network calls while running.")
        old = model_store.data_dir() / "models" / "parakeet-redux"
        if old.is_dir():
            self.log(f"  The old Parakeet Redux weights are no longer used; free ~178 MB with: rm -r '{old}'")
        return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="parakeet-cage-install",
        description="Install Parakeet Cage from a git clone, optionally downloading the speech model.",
    )
    parser.add_argument("--yes", "-y", action="store_true", help="non-interactive: accept the model download")
    parser.add_argument("--no-model", action="store_true", help="install the app only; never download the model")
    parser.add_argument("--skip-app", action="store_true", help="skip the venv; install the launcher and model only")
    parser.add_argument("--no-desktop", action="store_true", help="do not install the application menu entry")
    args = parser.parse_args(argv)
    if args.yes and args.no_model:
        parser.error("--yes and --no-model contradict each other")

    repo_root = Path(__file__).resolve().parent.parent
    if not (repo_root / "pyproject.toml").is_file():
        print(
            "This installer must run from a Parakeet Cage git clone:\n"
            "  git clone https://github.com/craigmcgrain-spec/Parakeet-Cage.git\n"
            "  cd Parakeet-Cage && ./install.sh",
            file=sys.stderr,
        )
        return 2

    interactive = sys.stdin.isatty()
    if not interactive and not (args.yes or args.no_model):
        print(
            "No terminal to ask the model question on. Pass --yes to download it"
            " or --no-model to skip it.",
            file=sys.stderr,
        )
        return 2

    installer = Installer(
        repo_root,
        assume_yes=args.yes,
        skip_model=args.no_model,
        skip_app=args.skip_app,
        skip_desktop=args.no_desktop,
        interactive=interactive,
    )
    return installer.run_all()


if __name__ == "__main__":
    sys.exit(main())
