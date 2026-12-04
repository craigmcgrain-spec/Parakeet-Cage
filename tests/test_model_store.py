"""Tests for parakeet_cage.model_store"""
import hashlib
import io
from pathlib import Path
import tarfile

import pytest

from parakeet_cage import model_store


def _sparse(path: Path, size: int) -> Path:
    """A file of exactly `size` bytes that costs no disk space."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as handle:
        handle.truncate(size)
    return path


def _full_model(directory: Path) -> Path:
    """A directory that passes the size checks of the real pinned manifest."""
    for spec in model_store.MODEL_FILES:
        _sparse(directory / spec.name, spec.size)
    return directory


def _spec(name: str, payload: bytes) -> model_store.ModelFile:
    return model_store.ModelFile(name, len(payload), hashlib.sha256(payload).hexdigest())


FILES = {"a.bin": b"hello world", "b.txt": b"abcd"}
SPECS = tuple(_spec(name, payload) for name, payload in FILES.items())


def _archive(tmp_path: Path, files=FILES, prefix="pkg", extra=None) -> Path:
    """A .tar.bz2 shaped like the release asset: files under one top-level folder."""
    path = tmp_path / "model.tar.bz2"
    with tarfile.open(path, "w:bz2") as tar:
        for name, payload in {**files, **(extra or {})}.items():
            info = tarfile.TarInfo(f"{prefix}/{name}" if prefix else name)
            info.size = len(payload)
            tar.addfile(info, io.BytesIO(payload))
    return path


def _fetch(tmp_path, archive: Path, dest=None, specs=SPECS, **kwargs):
    data = archive.read_bytes()
    options = dict(
        files=specs,
        url=archive.as_uri(),
        archive_size=len(data),
        archive_sha256=hashlib.sha256(data).hexdigest(),
        member_prefix="pkg",
    )
    options.update(kwargs)
    return model_store.fetch_model(dest or tmp_path / "dest", **options)


def test_check_weights_ok_on_pinned_sizes(tmp_path):
    check = model_store.check_weights(_full_model(tmp_path / "w"))
    assert check.ok and check.status == model_store.OK
    assert model_store.MODEL_NAME in check.detail


def test_check_weights_missing_directory(tmp_path):
    assert model_store.check_weights(tmp_path / "nope").status == model_store.MISSING


def test_check_weights_missing_file(tmp_path):
    directory = _full_model(tmp_path / "w")
    (directory / "tokens.txt").unlink()
    check = model_store.check_weights(directory)
    assert check.status == model_store.MISSING
    assert "tokens.txt" in check.detail


def test_check_weights_detects_truncated_file(tmp_path):
    directory = _full_model(tmp_path / "w")
    _sparse(directory / "encoder.int8.onnx", 4096)
    check = model_store.check_weights(directory)
    assert check.status == model_store.CORRUPT
    assert "expected 652282309 B" in check.detail


def test_fetch_extracts_only_the_listed_files_and_verifies_them(tmp_path):
    archive = _archive(tmp_path, extra={"test_wavs/0.wav": b"RIFF"})
    progress = []
    dest = _fetch(tmp_path, archive, on_progress=lambda *args: progress.append(args))
    assert (dest / "a.bin").read_bytes() == b"hello world"
    assert (dest / "b.txt").read_bytes() == b"abcd"
    assert not (dest / "test_wavs").exists()
    assert progress and progress[-1][1] == progress[-1][2]
    assert not [p for p in dest.parent.iterdir() if p.name.startswith(".fetch-")]


def test_fetch_skips_a_model_that_is_already_installed(tmp_path):
    archive = _archive(tmp_path)
    calls = []

    def opener(url, timeout=None):
        calls.append(url)
        import urllib.request
        return urllib.request.urlopen(url, timeout=timeout)

    _fetch(tmp_path, archive, opener=opener)
    _fetch(tmp_path, archive, opener=opener)
    assert len(calls) == 1


def test_fetch_rejects_an_archive_with_the_wrong_hash(tmp_path):
    archive = _archive(tmp_path)
    dest = tmp_path / "dest"
    with pytest.raises(model_store.ModelFetchError) as excinfo:
        _fetch(tmp_path, archive, dest=dest, archive_sha256="0" * 64)
    assert "sha256" in str(excinfo.value)
    assert not (dest / "a.bin").exists()


def test_fetch_rejects_an_oversized_download(tmp_path):
    archive = _archive(tmp_path)
    with pytest.raises(model_store.ModelFetchError) as excinfo:
        _fetch(tmp_path, archive, archive_size=10)
    assert "more than the expected" in str(excinfo.value)


def test_fetch_rejects_a_file_that_does_not_match_its_pin(tmp_path):
    archive = _archive(tmp_path, files={"a.bin": b"hello WORLD", "b.txt": b"abcd"})
    dest = tmp_path / "dest"
    with pytest.raises(model_store.ModelFetchError) as excinfo:
        _fetch(tmp_path, archive, dest=dest)
    assert "a.bin" in str(excinfo.value)
    assert not (dest / "a.bin").exists() and not (dest / "b.txt").exists()


def test_fetch_reports_a_file_missing_from_the_archive(tmp_path):
    archive = _archive(tmp_path, files={"a.bin": b"hello world"})
    with pytest.raises(model_store.ModelFetchError) as excinfo:
        _fetch(tmp_path, archive)
    assert "b.txt: not in the archive" in str(excinfo.value)


def test_fetch_reports_an_unreachable_url(tmp_path):
    with pytest.raises(model_store.ModelFetchError):
        model_store.fetch_model(tmp_path / "dest", files=SPECS, url=(tmp_path / "absent").as_uri())


def test_fetch_ignores_path_tricks_in_the_archive(tmp_path):
    archive = _archive(tmp_path, extra={"../../evil.txt": b"x"})
    _fetch(tmp_path, archive)
    assert not (tmp_path.parent / "evil.txt").exists()


def test_user_model_dir_follows_xdg_data_home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert model_store.user_model_dir() == tmp_path / "parakeet-cage" / "models" / model_store.MODEL_DIR_NAME


def test_pinned_manifest_matches_the_release():
    names = [spec.name for spec in model_store.MODEL_FILES]
    assert names[:4] == ["encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt"]
    assert model_store.ARCHIVE_URL.endswith(f"{model_store.MODEL_NAME}.tar.bz2")
    assert len(model_store.ARCHIVE_SHA256) == 64
