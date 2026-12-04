# AGENTS.md — Parakeet Cage

Router, not spec. Read the doc a task needs, when it needs it. If anything here disagrees with `docs/superpowers/specs/2026-10-06-parakeet-cage-design.md`, the spec wins.

**What it is:** push-to-talk dictation for the Linux desktop (Wayland and X11). Hold a hotkey, speak, release; NVIDIA Parakeet TDT 0.6b v2 runs locally on CPU via sherpa-onnx and the text is pasted at the focused cursor. Python, GTK3 tray app.

## Commands

- `python3 -m pytest -q`: tests (real-model tests run only when the model is installed).
- `parakeet-cage`: run the daemon (tray + global hotkeys). `--fetch-model`, `--dictionary`, `--pending`, `--bench-record DIR`, `--bench DIR`.
- `./install.sh`: user install (venv in `~/.local/share/parakeet-cage/`).
- `./packaging/build_appimage.sh`: AppImage into `dist/`.

## Docs — read when

| File | Read it when |
| --- | --- |
| `README.md` | Install, usage, text injection backends, troubleshooting |
| `docs/superpowers/specs/2026-10-06-parakeet-cage-design.md` | Changing architecture or behaviour |
| `docs/superpowers/plans/2026-10-06-parakeet-cage.md` | Picking up planned work |
| `docs/lexicon.md` | Touching the dictionary, hotwords or Auto suggestions |
| `CHANGELOG.md` | Cutting a release |

## Layout

`parakeet_cage/` the app: `audio` (pre-roll capture), `transcriber` (sherpa-onnx), `postprocess`/`textnorm` (spoken punctuation), `lexicon`/`auto_dictionary` (personal words), `clipboard`/`desktop` (injection), `hotkey`, `tray`, `ui`/`dictionary_ui`. `tests/` pytest. `packaging/` AppImage. The model lives outside the repo.

## Non-negotiables

- Fully offline: no network calls at runtime, no telemetry. The model is fetched only by `install.sh` / `--fetch-model`, after asking, sha256-verified.
- Never commit the model, user lexicons or recordings (`docs/medical-lexicon.toml`, `hotkey-log.txt` are local).
- Fuzzy corrections only touch words the model doesn't know well; uncertain guesses become Auto candidates, never silent rewrites.
- If a paste can't be delivered, leave the text on the clipboard.
