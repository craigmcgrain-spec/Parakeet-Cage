# Parakeet Cage

Push-to-talk dictation for the Linux desktop. Hold a hotkey, speak, release — the transcription
lands in whatever text field currently has focus. Inference is **fully local**: no network calls,
no telemetry, no cloud, no API keys.

Powered by NVIDIA's [**Parakeet TDT 0.6b v2**](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2)
English speech model, run on the CPU through [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx)
(int8 ONNX, no PyTorch, no GPU needed).

```mermaid
flowchart LR
  K[hold hotkey] --> R[record 16 kHz mono, from a 0.4 s pre-roll] --> P[clean: high-pass, normalise, pad] --> A[local Parakeet ASR, biased to your words] --> T[spoken punctuation + personal dictionary] --> V[Ctrl+V at the focused cursor]
```

## Features

- **Push-to-talk** global hotkey, rebindable from the tray menu.
- **Fully offline** ASR — the model is loaded from local files by sherpa-onnx, which has no
  network code path, and the running app makes no network calls at all (the model is fetched
  once, by `install.sh` or `--fetch-model`, after asking).
- **English**, with punctuation and capitalisation from the model.
- **No clipped words**: the microphone stays open with a short pre-roll buffer, so the first
  syllable is captured even though the hotkey is pressed as you start speaking, and recording
  continues for a quarter second after release.
- **Your words are recognised, not just corrected**: dictionary words are passed to the decoder
  as hotwords, so beam search is biased toward them while it decodes.
- **Measure it**: `parakeet-cage --bench-record DIR` / `--bench DIR` score word error rate on
  your own voice.
- **Tray status icon**: green = idle, red = recording, amber = transcribing.
- **Works on Wayland, including native Wayland clients** — text is injected through the
  `xdg-desktop-portal` RemoteDesktop virtual keyboard, with `wtype`, `xdotool` and `pynput`
  fallbacks. See [Text injection](#text-injection).
- **Clipboard friendly**: your previous clipboard is restored after a successful paste, and if the
  keystroke cannot be delivered the transcription is deliberately *left on the clipboard* so you
  can paste it by hand.
- **GTK3 settings dialog** for hotkeys (interactive capture, `Esc` to cancel) and the input device.
- **Spoken punctuation**: say "question mark", "comma", "new paragraph" and the symbol is typed —
  the model's own punctuation around the command is cleaned up rather than doubled.
- **Personal dictionary**, kept in two stores: **your** words (`lexicon.toml`) and **Auto**
  (what the app proposed — accepted suggestions stay there until you promote them). Fuzzy matches
  apply only to words the model does *not* know well, so "our" is never rewritten into "OAuth";
  uncertain guesses become Auto candidates instead of touching your text. Undo is one tray click.
- CPU inference, single process, no persistent window.

## Requirements

| Component | Notes |
|---|---|
| Linux | X11 or Wayland. Developed on Fedora 44 / KDE Plasma 6.7 Wayland; Fedora 45 (Python 3.15) supported. |
| Python | 3.11 or newer (`tomllib`). The installer builds a private venv for whatever `python3` is. |
| GTK 3 + PyGObject | tray icon and settings dialog |
| dbus-python | KDE Klipper clipboard access and the portal virtual keyboard |
| sounddevice / PortAudio | microphone capture (`portaudio` package) |
| sherpa-onnx | speech recognition runtime; pip installs it into the venv (wheels for 3.11–3.15) |
| `wl-clipboard` (`wl-copy`/`wl-paste`) | clipboard on Wayland (or Klipper via D-Bus) |
| `xdg-desktop-portal` (with RemoteDesktop support) | keystroke injection on Wayland |
| `pynput` (optional) | extra X11 keystroke fallback: `pip install --user -e '.[x11]'` (needs `python3-devel` + `gcc`) |
| Speech model | ~482 MB download, ~661 MB on disk; `./install.sh` asks, then fetches it — see [Speech model](#speech-model) |

## Install

```bash
git clone https://github.com/craigmcgrain-spec/Parakeet-Cage.git
cd Parakeet-Cage
./install.sh
```

`install.sh` is the whole installation. It never uses `sudo` on its own, and it never downloads
anything without asking:

| Stage | What it does |
|---|---|
| preflight | python ≥ 3.11, pip, venv, git, PyGObject, dbus-python, PortAudio, wl-clipboard and the portal; prints the `dnf`/`apt`/`pacman` line for anything missing, and offers to run it on a known distribution |
| app | creates `~/.local/share/parakeet-cage/venv` (`--system-site-packages`, so PyGObject and dbus-python come from your distribution), `pip install -e .` into it, and links `~/.local/bin/parakeet-cage` to it. A venv built for an older Python (after a Fedora upgrade) is rebuilt automatically |
| desktop | writes `~/.local/share/applications/parakeet-cage.desktop` with an **absolute** `Exec` (a GUI session's `PATH` need not contain `~/.local/bin`) and the icon into the hicolor theme, so the app appears in your application menu |
| model | **asks** whether to download the speech model (~482 MB from the sherpa-onnx GitHub releases), then verifies the archive and every extracted file by sha256 |
| finish | next steps, and the command to re-run any part |

Non-interactive use: `./install.sh --yes` (accept the download), `./install.sh --no-model`,
`./install.sh --no-desktop`, `./install.sh --skip-app`. After the first install,
`parakeet-cage-install` re-runs the same installer, and `parakeet-cage --fetch-model` fetches just
the weights.

### Speech model

The model is pinned: one release archive of
[`sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8`](https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models)
with a known size and sha256, and a known size and sha256 for each of the five files taken from it
(`encoder.int8.onnx`, `decoder.int8.onnx`, `joiner.int8.onnx`, `tokens.txt`, `README.md`). It is
installed into `~/.local/share/parakeet-cage/models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8`.

**The app never uses the network while it runs.** The download happens only at install time or
with `parakeet-cage --fetch-model`.

Search order, first *usable* directory wins: the path in your config (`[model] path`, empty by
default), `models/<model>` inside the clone (for development), then the per-user directory above.
A directory is usable only when every file has its pinned size, so a half-finished copy can never
shadow a working one.

Why this model: on the sherpa-onnx project's FLEURS English test, Parakeet TDT 0.6b **v2** scores
6.5% WER against 11.2% for the multilingual v3 that Parakeet Redux was compressed from, and
sherpa-onnx ships wheels for current Python releases, where the Redux runtime (kestrel) stops at
Python 3.14.

### Manual install

Same thing, by hand:

```bash
sudo dnf install python3-gobject gtk3 dbus-python wl-clipboard portaudio   # Fedora
python3 -m venv --system-site-packages ~/.local/share/parakeet-cage/venv
~/.local/share/parakeet-cage/venv/bin/pip install -e .
~/.local/share/parakeet-cage/venv/bin/pip install -e '.[x11]'   # optional XTest fallback (python3-devel, gcc)
ln -sf ~/.local/share/parakeet-cage/venv/bin/parakeet-cage ~/.local/bin/
parakeet-cage --fetch-model            # ~482 MB, sha256-verified
```

### AppImage

```bash
./packaging/build_appimage.sh          # -> dist/Parakeet-Cage-<version>-x86_64.AppImage
chmod +x dist/Parakeet-Cage-*-x86_64.AppImage
./dist/Parakeet-Cage-*-x86_64.AppImage
```

The AppImage bundles the application (and, with `PARAKEET_BUNDLE_MODEL=1`, the speech model); it uses the host's
Python 3, PyGObject and dbus-python (see [AppImage packaging](#appimage-packaging)).

## Usage

Start it from your application menu (**Parakeet Cage** — the entry `install.sh` writes), or from a
terminal:

```bash
parakeet-cage          # start the daemon (tray icon + global hotkeys)
```

Either way the daemon runs in the **foreground** and stays in your session: the tray icon is its
status display and its menu, and it must keep running for the hotkey to work. Quit it from the tray
menu or with the quit hotkey. Only one instance can hold the record hotkey, so a second one (say a
terminal launch while the menu-launched copy is running) will log `the X server refused the grab`
and stay silent until the first exits.

`parakeet-cage` is a console script in `~/.local/bin` — the installer warns if that directory is
missing from your `PATH`. The menu entry does not depend on `PATH`: the installer puts the absolute
path in `Exec=`.

1. Focus the text field you want to dictate into.
2. **Hold** the record hotkey (default `F9`), speak, **release**.
3. The tray turns amber while the model runs, then the text appears at your cursor.
4. `Shift+F9` (configurable) or the tray menu quits the app.

Watch the tray icon: it is the primary status display. Run the daemon from a terminal to see logs.

### Default hotkeys

| Action | Default | Config key |
|---|---|---|
| Push-to-talk (hold) | `F9` | `hotkeys.record` |
| Quit | `Ctrl+Shift+Q` | `hotkeys.quit` |

Hotkeys are parsed by `parakeet_cage/hotkey.py` and grabbed on the X display (Xwayland on Wayland
sessions). On KWin the grab fires regardless of which client has focus; compositors that do not
forward X11 grabs to focused native Wayland windows need a compositor-side binding instead.

## Configuration

`~/.config/parakeet-cage/config.toml` (created by **Settings** in the tray menu):

```toml
[hotkeys]
record = "F9"
quit = "ctrl+shift+q"

[model]
path = ""                         # "" = the installed model; or a local model directory
device = "cpu"
num_threads = 0                   # 0 = up to 4
hotwords = true                   # bias decoding toward your dictionary words (beam search)
hotwords_score = 1.5              # higher = stronger bias; too high adds false matches

[audio]
device = ""                       # "" = system default input, or a device name/index
keep_open = true                  # keep the mic open while idle, for the pre-roll (KDE shows it in use)
preroll_ms = 400                  # audio kept from before the hotkey press
tail_ms = 250                     # keep recording this long after release
normalize = true                  # lift quiet microphones to a steady level

[text]
punctuation = true                # spoken commands -> symbols
lexicon = true                    # your dictionary (lexicon.toml)
lexicon_path = ""                 # "" = ~/.config/parakeet-cage/lexicon.toml
lexicon_max_distance = 2          # edit distance for semi-confident matches
auto_dictionary = true            # what the app proposes (auto.toml)
auto_path = ""                    # "" = ~/.local/share/parakeet-cage/learning/auto.toml

[text.punctuation_extra]          # add commands, or disable one with ""
"winky face" = ";-)"
# period = "!"
```

## Spoken punctuation and your own words

Two stages run on every transcript, before it is pasted. Both are on by default and both can be
switched off in `[text]`.

### Spoken punctuation

Say a command and the symbol is typed: `question mark` → `?`, `period` / `full stop` → `.`,
`comma`, `semicolon`, `colon`, `exclamation mark` / `exclamation point` → `!`, `ellipsis`,
`dash`, `hyphen`, `dot`, `at sign`, `underscore`, `slash`, `backslash`, `plus sign`, brackets,
quotes, `new line`, `new paragraph`. Add your own in `[text.punctuation_extra]`; disable a
built-in one by setting it to `""`.

The model punctuates as it sees fit, so mapping the words is only half the job. Measured real
outputs drive the repair rules:

| The model produces | You get |
|---|---|
| `How are you question mark? See you tomorrow.` | `How are you? See you tomorrow.` |
| `I sent the file period did you get it, question mark.` | `I sent the file. Did you get it?` |
| `Is it Reddy question Mark?` | `Is it Reddy?` (commands match case-insensitively) |
| `wow exclamation mark!` | `wow!` |

Say `literal` before a command to leave it alone: `a literal period of time` stays a period.

### Personal dictionary

Two stores, deliberately kept apart:

| Store | File | Holds |
|---|---|---|
| **Your dictionary** | `~/.config/parakeet-cage/lexicon.toml` | only words you added |
| **Auto** | `~/.local/share/parakeet-cage/learning/auto.toml` | candidates the app observed, and the ones you accepted from them |

```toml
# lexicon.toml - yours
schema_version = 1

[[word]]
word = "kestrel"                  # what gets typed
aliases = ["castrell", "kestral"] # spellings the model produces instead
enabled = true
hits = 0                          # maintained by the app
```

```toml
# auto.toml - the app's proposals, never mixed into your file
[[candidate]]                     # heard, not applied: yours to accept or ignore
heard = "castle"
suggested = "kestrel"
method = "phonetic"
distance = 1
count = 3

[[word]]                          # accepted from a candidate
word = "kestrel"
aliases = ["castle"]
```

Both are applied when dictating: your entries first, then Auto's. Edit either with any editor —
comments, spacing and ordering in your file are preserved (the app rewrites only `hits = N`, in
place) and both files are re-read whenever they change, so edits apply to the **next dictation**
with no restart. See [docs/lexicon.md](docs/lexicon.md) for the full lifecycle.

Matching is case-insensitive and whole-word only, and it is deliberately tiered:

| tier | when it applies |
|---|---|
| exact / alias | always |
| edit distance ≤ `lexicon_max_distance` | only when the heard word is *rare* |
| phonetic (consonant skeleton, *exactly* equal) | only when the heard word is *rare* |
| one skeleton edit away, or blocked by the rarity guard | never applied — becomes an Auto candidate |

Rarity is measured with a subword tokenizer shipped in the package (`parakeet_cage/data/rarity-tokenizer.json`,
the 8192-piece vocabulary the guard was calibrated on): common words cost one or two subword pieces
(`our` 1, `socket` 2) while misheard rare words are spelled out (`castrell` 4, `parakita` 3). That
is what stops `our → OAuth` and `Socket → WebSocket` from corrupting ordinary sentences — they land
in Auto as candidates instead. Skeleton *equality* is required for the same reason: `castle` is one
skeleton edit from `kestrel` and was rewritten to it during end-to-end testing, so looser matches
are only ever proposals.

```bash
parakeet-cage --pending        # list Auto's candidates with how often each was seen
parakeet-cage --dictionary     # open the dictionary window (also in the tray menu)
parakeet-cage --fetch-model    # download and verify the speech model (~482 MB), then exit
parakeet-cage --bench-record ~/parakeet-bench   # record your own benchmark phrases
parakeet-cage --bench ~/parakeet-bench          # word error rate on them, per setting
```

The window shows both stores: **Your dictionary** (spelling, aliases, on/off, hit count) and
**Auto** (accepted proposals, plus pending candidates with *Add as alias* / *Ignore*). Buttons move
an accepted proposal into your own list (*→ mine*) or drop the whole store (*Clear auto*); `Save`
writes both files and the daemon uses them on your next dictation; `Esc` closes. Nothing here ever
interrupts dictation — after a change, the tray menu offers **Undo last correction**, which
re-pastes the transcript exactly as the model heard it.

**Hotwords.** Since 2.0 every enabled word in both stores (the spelling, never the aliases) is also
handed to the decoder: sherpa-onnx's beam search gives it a bonus while decoding, so a rare word can
be recognised outright instead of repaired afterwards. Turn it off with `[model] hotwords = false`
(greedy decoding, slightly faster), or tune `hotwords_score`. The rewriting described above stays
as a second line of defence. Under Parakeet Redux (1.x), which accepted no hints, 7 of 12
rare/technical words were recovered this way (2 already correct, 2 by edit distance, 3 by
phonetics alone); the rest came back as unrelated real words and need review, not matching.

## How it works

Single Python process, four threads:

| Thread | Role | Module |
|---|---|---|
| Main | tray icon + GLib main loop (also dispatches portal replies) | `tray.py` |
| Hotkey | X11 key grab loop, state machine | `hotkey.py` |
| Audio | `sounddevice` InputStream callback: pre-roll ring buffer while idle, recording buffer while held | `audio.py` |
| ASR | background model warm-up and inference/paste job | `transcriber.py`, `app.py` |

State machine: `IDLE → RECORDING → TRANSCRIBING → IDLE`, driven by key press/release with an
auto-repeat debounce. Presses during `TRANSCRIBING` are ignored.

Audio is captured as 16-bit mono at 16 kHz when the device accepts it (PipeWire resamples well),
otherwise at the device's native rate and resampled with a band-limited FFT resampler. Before
inference the DC offset and rumble below ~80 Hz are removed, the peak is normalised to about
-3 dBFS (at most +26 dB of gain), and 0.3 s of silence is padded on both ends. Recordings longer
than 20 s are split at the quietest point between words, since Parakeet degrades on very long
single clips.

### Text injection

`parakeet_cage/clipboard.py` tries, in order:

| # | Backend | Reaches |
|---|---|---|
| 1 | `xdg-desktop-portal` RemoteDesktop virtual keyboard (`NotifyKeyboardKeycode`, evdev codes) | all Wayland clients, incl. native Wayland — no root, no `/dev/uinput`, no helper binary |
| 2 | `wtype` | compositors implementing `zwp_virtual_keyboard_v1` |
| 3 | `xdotool` | X11 / Xwayland windows |
| 4 | `pynput` (XTest) | X11 only; skipped on Wayland, where it can never reach a native Wayland window. **Optional**: the `x11` extra, `pip install --user -e '.[x11]'` |

Backends report success or failure explicitly. If none succeeds, the transcription stays on the
clipboard and an actionable error is logged instead of failing silently.

## Troubleshooting

**Nothing appears at the cursor.** The transcription is on your clipboard (check with `wl-paste`);
an `ERROR` line names the reason. On Wayland you need `xdg-desktop-portal` with RemoteDesktop
keyboard support — verify with:

```bash
busctl --user introspect org.freedesktop.portal.Desktop /org/freedesktop/portal/desktop \
  | grep -E "RemoteDesktop|NotifyKeyboardKeycode"
```

**First dictation is slow (~2 s) and/or asks for permission.** The portal session is created once
per run; afterwards pastes are immediate.

**Hotkey does nothing.** The grab happens on `$DISPLAY` (Xwayland on Wayland). Check the daemon
log for `Registered global record hotkey`; if instead it reports
`Could not register the record hotkey 'F9': the X server refused the grab (BadAccess…)`, another
application already holds that key — usually a second Parakeet Cage instance (the AppImage plus a
source checkout, for example). Only one instance can own a global hotkey, and the second one will
not dictate until the first exits.

**`The speech model is not installed`.** The error lists every path it tried and why each failed
(missing, wrong size). Fix it with `./install.sh` from the clone, or `parakeet-cage --fetch-model`.

**It stopped working after a distribution upgrade.** Re-run `./install.sh` from the clone: it
notices that the venv was built for the previous Python and rebuilds it. (Versions before 2.0 were
installed with `pip install --user`, which a new Python cannot see; Fedora 45's move to Python
3.15 broke them, and their runtime, kestrel, does not support 3.15 at all.)

**KDE shows the microphone as in use.** That is the pre-roll: the input stream stays open while the
app runs so the first syllable is not lost. Set `[audio] keep_open = false` to open the microphone
only while the hotkey is held, at the cost of clipped first words.

**Quit hotkey conflicts.** Release the record hotkey before pressing the quit combination; only one
hotkey is handled at a time.

**A word keeps coming out wrong.** Add it to `~/.config/parakeet-cage/lexicon.toml`
(`word` + the misspelling as an `alias`), or run `parakeet-cage --pending` to see what the app
nearly corrected, and copy the entries you agree with. Run the daemon from a terminal to watch
`Corrected transcript: ...` lines, or disable the stages entirely with `[text] punctuation = false`
/ `lexicon = false`.

**A correction landed that I did not want.** Tray menu → *Undo last correction* re-pastes the
transcript as the model heard it, and the lexicon entry can be deleted or set `enabled = false`.
Every queued guess lives in `pending.toml`; nothing is rewritten without either an exact match or a
rarity-checked fuzzy match.

## Development

```bash
python3 -m pytest -q          # 200 tests; the real-model tests run when the model is installed
                              # (or PARAKEET_TEST_MODEL_DIR points at it)
```

| Path | Contents |
|---|---|
| `parakeet_cage/` | application package (config, audio, ASR, hotkeys, clipboard, tray, GTK settings, text post-processing) |
| `parakeet_cage/model_store.py` | pinned weights: size/sha256 checks, the only downloader (`--fetch-model`, installer) |
| `parakeet_cage/install.py` | the CLI installer behind `install.sh` / `parakeet-cage-install` |
| `parakeet_cage/desktop.py` | the `.desktop` template and icon shared by the installer and the AppImage build |
| `install.sh` | one-command install for a fresh clone; asks before downloading the model |
| `tests/` | pytest suite, including a fake-bus portal session harness |
| `packaging/` | AppImage build script and desktop entry |
| `docs/superpowers/` | design spec and implementation plan |

The speech model is never committed: `models/` is ignored, and `tests/test_model_store.py` exercises
the archive download and verification with a tiny synthetic archive.

### AppImage packaging

`packaging/build_appimage.sh` builds an AppDir (application code, optionally the speech model, attribution files,
desktop entry, generated icon) and runs `appimagetool` (downloaded automatically if absent) to
produce `dist/Parakeet-Cage-<version>-x86_64.AppImage`.

It is a **thin** bundle: Python 3, PyGObject, dbus-python and the pip dependencies come from the
host, because GTK/PyGObject extensions are compiled against the host interpreter and cannot be made
portable by copying them. The spec's "bundle every pip dependency" goal is therefore only partially
met (see `CHANGELOG.md`). The ~661 MB model is not bundled by default; the image finds it in the
usual search paths (`parakeet-cage --fetch-model`).

```bash
PARAKEET_BUNDLE_MODEL=1 ./packaging/build_appimage.sh   # self-contained image with the model inside
```

## Credits and license

**Parakeet TDT 0.6b v2** — the speech model that does the actual work — was trained by
[NVIDIA](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2) and is licensed **CC-BY-4.0**; the
int8 ONNX export used here is by the [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) project
(Apache-2.0), which also provides the inference runtime. Versions 1.x used Moondream's
[Parakeet Redux](https://huggingface.co/moondream/parakeet-redux); its tokenizer still powers the
dictionary's rarity guard. See [CREDITS.md](CREDITS.md) for the full attribution and third-party
notices.

Application code is MIT licensed — see [LICENSE](LICENSE). The model is **not** covered by that
license; it remains CC-BY-4.0 by NVIDIA.
