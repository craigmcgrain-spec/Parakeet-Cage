"""Pinned speech model: verification, location and one-shot download.

The model is NVIDIA's Parakeet TDT 0.6b v2 (English), exported to ONNX and
quantised to int8 by the sherpa-onnx project. It is published as one
``.tar.bz2`` release asset; the installer and ``parakeet-cage --fetch-model``
download exactly that archive, check its size and sha256, extract only the
files listed below, and check each of those again before moving it into place.

The application never fetches anything while running. ``transcriber`` reuses
:func:`check_weights` so a truncated or half-extracted directory can never be
mistaken for a usable model.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import tarfile
import tempfile
from typing import Callable, NamedTuple, Optional, Sequence, Tuple
import urllib.error
import urllib.request


MODEL_NAME = "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
MODEL_DIR_NAME = MODEL_NAME
MODEL_DESCRIPTION = "NVIDIA Parakeet TDT 0.6b v2 (English, int8 ONNX via sherpa-onnx)"
ARCHIVE_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
    f"{MODEL_NAME}.tar.bz2"
)
ARCHIVE_SIZE = 482440461
ARCHIVE_SHA256 = "6fc4426b54aa549a0019b8a75b8dea59164e71790a37ac56a045ad57f915f714"
DOWNLOAD_MB = round(ARCHIVE_SIZE / 1e6)
INSTALLED_MB = 661

OK, MISSING, CORRUPT = "ok", "missing", "corrupt"

# Printed when the model is absent: every sanctioned way to get it.
WEIGHTS_HINT = (
    "Install the speech model once with either of:\n"
    "  ./install.sh                        (from a git clone; it asks first)\n"
    f"  parakeet-cage --fetch-model         (~{DOWNLOAD_MB} MB download, sha256-verified)"
)


class ModelFile(NamedTuple):
    """One file of the pinned model: name, exact size in bytes, sha256."""

    name: str
    size: int
    sha256: str


MODEL_FILES: Tuple[ModelFile, ...] = (
    ModelFile("encoder.int8.onnx", 652282309, "92a10bd9c23936ea0566c29f963bc57c2a5df4261b6a8921c39abea66557ca8b"),
    ModelFile("decoder.int8.onnx", 7257753, "4d097bae3bac5c96018d5293ba39f1b657296102b142affda40378f38b020f41"),
    ModelFile("joiner.int8.onnx", 1739080, "77a29f3e5ac7d37074e0af465391b80f314015d5b97f0f90c6c7767f1d56f428"),
    ModelFile("tokens.txt", 9384, "ec182b70dd42113aff6c5372c75cac58c952443eb22322f57bbd7f53977d497d"),
    # The model card: license (CC-BY-4.0) and attribution travel with the weights.
    ModelFile("README.md", 4736, "4843729c2dda1634a44fbca7be2d01dc69c4c1ccc7cbd76d9c72435a236cb513"),
)


class ModelFetchError(RuntimeError):
    """A download failed, or the bytes did not match the pinned size and sha256."""


class Check(NamedTuple):
    """Verdict for one candidate model directory."""

    status: str
    detail: str

    @property
    def ok(self) -> bool:
        return self.status == OK


def data_dir() -> Path:
    """`$XDG_DATA_HOME/parakeet-cage`, the per-user home of the model and the venv."""
    root = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(root) / "parakeet-cage"


def user_model_dir() -> Path:
    """Where --fetch-model and the installer put the model."""
    return data_dir() / "models" / MODEL_DIR_NAME


def check_weights(directory, files: Sequence[ModelFile] = MODEL_FILES) -> Check:
    """Classify a model directory by file size only; hashing happens on download."""
    directory = Path(directory)
    if not directory.is_dir():
        return Check(MISSING, f"{directory}: no such directory")
    for spec in files:
        path = directory / spec.name
        if not path.is_file():
            return Check(MISSING, f"{path}: missing")
        try:
            size = path.stat().st_size
        except OSError as exc:
            return Check(CORRUPT, f"{path}: unreadable ({exc})")
        if size != spec.size:
            return Check(CORRUPT, f"{path}: {size} B, expected {spec.size} B")
    return Check(OK, f"{directory}: {MODEL_NAME}")


def weights_status(directory) -> str:
    """Just the status of `check_weights(directory)`."""
    return check_weights(directory).status


def print_progress(name: str, written: int, total: int) -> None:
    """Progress callback for `fetch_model`: one rewriting line."""
    percent = 100.0 * written / total if total else 100.0
    print(
        f"    {name:<24} {percent:5.1f}%  {written / 1e6:6.1f}/{total / 1e6:.1f} MB",
        end="\n" if written >= total else "\r",
        flush=True,
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(4 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch_model(
    dest,
    *,
    files: Sequence[ModelFile] = MODEL_FILES,
    url: str = ARCHIVE_URL,
    archive_size: int = ARCHIVE_SIZE,
    archive_sha256: str = ARCHIVE_SHA256,
    member_prefix: str = MODEL_NAME,
    opener: Optional[Callable[..., object]] = None,
    on_progress: Optional[Callable[[str, int, int], None]] = None,
) -> Path:
    """Install the pinned model into `dest`.

    A directory that already passes :func:`check_weights` is left alone. Otherwise
    the archive is downloaded to a temporary file next to `dest`, checked against
    the pinned size and sha256, and only the listed files are extracted; each one
    is hashed again before it is moved into place. Nothing partial is ever left in
    `dest`.
    """
    dest = Path(dest)
    if check_weights(dest, files).ok:
        return dest
    dest.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix=".fetch-", dir=dest.parent) as tmp:
        archive = Path(tmp) / "model.tar.bz2"
        _download(url, archive, archive_size, archive_sha256, opener=opener, on_progress=on_progress)
        staged = Path(tmp) / "files"
        staged.mkdir()
        _extract(archive, staged, files, member_prefix)
        for spec in files:
            os.replace(staged / spec.name, dest / spec.name)
    return dest


def _download(url, target: Path, size: int, sha256: str, *, opener, on_progress) -> None:
    opener = opener or urllib.request.urlopen
    digest = hashlib.sha256()
    written = 0
    label = url.rsplit("/", 1)[-1]
    try:
        with opener(url, timeout=60) as response, open(target, "wb") as out:
            while True:
                chunk = response.read(4 << 20)
                if not chunk:
                    break
                out.write(chunk)
                digest.update(chunk)
                written += len(chunk)
                if written > size:
                    raise ModelFetchError(f"{url}: more than the expected {size} B")
                if on_progress is not None:
                    on_progress(label, written, size)
    except (OSError, urllib.error.URLError) as exc:
        raise ModelFetchError(f"{url}: {exc}") from exc
    if written != size or digest.hexdigest() != sha256:
        raise ModelFetchError(
            f"{url}: got {written} B sha256 {digest.hexdigest()[:16]}...;"
            f" expected {size} B sha256 {sha256[:16]}..."
        )


def _extract(archive: Path, out_dir: Path, files: Sequence[ModelFile], prefix: str) -> None:
    """Extract exactly the listed regular files, by name, and verify each one."""
    wanted = {f"{prefix}/{spec.name}" if prefix else spec.name: spec for spec in files}
    found = set()
    try:
        with tarfile.open(archive, "r:*") as tar:
            for member in tar:
                spec = wanted.get(member.name)
                if spec is None:
                    continue
                if not member.isfile():
                    raise ModelFetchError(f"{member.name}: not a regular file in the archive")
                source = tar.extractfile(member)
                if source is None:
                    raise ModelFetchError(f"{member.name}: unreadable in the archive")
                with source, open(out_dir / spec.name, "wb") as out:
                    shutil.copyfileobj(source, out, 4 << 20)
                found.add(spec.name)
    except (tarfile.TarError, OSError) as exc:
        raise ModelFetchError(f"cannot unpack {archive.name}: {exc}") from exc

    for spec in files:
        if spec.name not in found:
            raise ModelFetchError(f"{spec.name}: not in the archive")
        path = out_dir / spec.name
        actual = path.stat().st_size
        if actual != spec.size or _sha256_file(path) != spec.sha256:
            raise ModelFetchError(f"{spec.name}: size or sha256 does not match the pinned model")
