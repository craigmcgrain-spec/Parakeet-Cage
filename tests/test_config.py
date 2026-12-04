"""Tests for parakeet_cage.config."""

from pathlib import Path
import tempfile

from parakeet_cage.config import Config, TextConfig, load_config, save_config


def test_load_config_returns_defaults():
    cfg = load_config(Path("/nonexistent/config.toml"))
    assert cfg.record_hotkey == "f9"
    assert cfg.quit_hotkey == "ctrl+shift+q"
    assert cfg.speech_model == ""
    assert cfg.audio_device == ""
    assert cfg.hotwords is True and cfg.audio_keep_open is True
    assert cfg.audio_preroll_ms == 400 and cfg.audio_tail_ms == 250


def test_legacy_redux_model_path_means_the_default(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[model]\npath = "models/parakeet-redux"\ndevice = "cpu"\n', encoding="utf-8")
    assert load_config(path).speech_model == ""


def test_model_and_audio_options_roundtrip(tmp_path):
    path = tmp_path / "config.toml"
    cfg = Config(num_threads=2, hotwords=False, hotwords_score=2.5, audio_keep_open=False,
                 audio_preroll_ms=300, audio_tail_ms=100, audio_normalize=False)
    save_config(cfg, path)
    loaded = load_config(path)
    assert (loaded.num_threads, loaded.hotwords, loaded.hotwords_score) == (2, False, 2.5)
    assert (loaded.audio_keep_open, loaded.audio_preroll_ms, loaded.audio_tail_ms, loaded.audio_normalize) == (
        False, 300, 100, False)


def test_save_then_load_roundtrip():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "config.toml"
        cfg = Config(
            record_hotkey="alt+f9",
            quit_hotkey="alt+f10",
            model_path="/tmp/m",
            audio_device="usb",
        )
        save_config(cfg, path)
        loaded = load_config(path)
        assert loaded.record_hotkey == "alt+f9"
        assert loaded.quit_hotkey == "alt+f10"
        assert loaded.speech_model == "/tmp/m"
        assert loaded.audio_device == "usb"


# --- [text] section: spoken punctuation + personal dictionary ----------------


def test_text_processing_defaults_are_on():
    cfg = load_config(Path("/nonexistent/config.toml"))
    assert cfg.text.punctuation is True
    assert cfg.text.lexicon is True
    assert cfg.text.lexicon_max_distance == 2
    assert cfg.text.punctuation_extra == {}


def test_load_config_reads_text_section(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        "[text]\n"
        "punctuation = false\n"
        "lexicon = false\n"
        "lexicon_max_distance = 3\n"
        "\n"
        "[text.punctuation_extra]\n"
        '"winky face" = ";-)"\n',
        encoding="utf-8",
    )
    cfg = load_config(path)

    assert cfg.text.punctuation is False
    assert cfg.text.lexicon is False
    assert cfg.text.lexicon_max_distance == 3
    assert cfg.text.punctuation_extra == {"winky face": ";-)"}


def test_save_then_load_roundtrip_keeps_text_settings(tmp_path):
    path = tmp_path / "config.toml"
    cfg = Config(
        text=TextConfig(
            punctuation=False,
            lexicon=True,
            lexicon_max_distance=1,
            lexicon_path="/tmp/lexicon.toml",
            punctuation_extra={"period": "!"},
        )
    )
    save_config(cfg, path)
    loaded = load_config(path)

    assert loaded.text == cfg.text
