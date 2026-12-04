# Credits and third-party notices

## Parakeet TDT 0.6b v2 (speech recognition model)

All speech recognition is performed by NVIDIA's Parakeet TDT 0.6b v2.

- Model: **NVIDIA `parakeet-tdt-0.6b-v2`** — <https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2>
- Author: **NVIDIA**
- License: **CC-BY-4.0** (<https://creativecommons.org/licenses/by/4.0/>)
- Export used: **`sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8`** by the
  [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) project — the original `.nemo` checkpoint
  exported to ONNX and quantised to int8. NVIDIA does not endorse this package.

Attribution required by CC-BY-4.0: the model name, its author (NVIDIA), a link to the license and
an indication of changes (the int8 ONNX export above). Parakeet Cage does not modify the files: it
downloads the pinned release archive at install time, verifies it, and runs inference on the CPU.
The model card (`README.md` from the archive) is installed next to the weights. The model is not
redistributed by this repository; an AppImage built with `PARAKEET_BUNDLE_MODEL=1` carries the
model and this file together.

## Parakeet Redux (rarity tokenizer; the model of versions 1.x)

- **Moondream Parakeet Redux** — <https://huggingface.co/moondream/parakeet-redux>, by
  [Moondream](https://moondream.ai), **CC-BY-4.0**, based on NVIDIA `parakeet-tdt-0.6b-v3`.
- Versions 1.x ran all recognition on it. Since 2.0 only its unmodified `tokenizer.json` is
  redistributed, as `parakeet_cage/data/rarity-tokenizer.json`: the personal dictionary uses its
  subword piece counts to tell common words from misheard rare ones.

## Inference engine

- **sherpa-onnx** by the k2-fsa project — <https://github.com/k2-fsa/sherpa-onnx>, Apache-2.0,
  installed from PyPI (it bundles ONNX Runtime, MIT). `parakeet_cage/transcriber.py` builds an
  `OfflineRecognizer` for the NeMo transducer model, with hotword-biased beam search.

## Third-party software used at runtime

Licenses as published by the respective projects at the time of writing; consult each project for
the authoritative text.

| Project | Used for | License |
|---|---|---|
| [sounddevice](https://python-sounddevice.readthedocs.io) | microphone capture (PortAudio) | MIT |
| [numpy](https://numpy.org) | resampling, signal chain, buffer handling | BSD-3-Clause |
| [tokenizers](https://github.com/huggingface/tokenizers) | dictionary rarity guard | Apache-2.0 |
| [python-xlib](https://github.com/python-xlib/python-xlib) | global hotkey grabs | LGPL-2.1+ |
| [pystray](https://github.com/moses-palmer/pystray) | system tray icon | LGPL-3.0 |
| [Pillow](https://python-pillow.org) | tray icon rendering | MIT-CMU |
| [pynput](https://github.com/moses-palmer/pynput) | X11-only keystroke fallback | LGPL-3.0 |
| [PyGObject](https://pygobject.gnome.org) / GTK 3 | settings dialog, tray main loop | LGPL-2.1+ |
| [dbus-python](https://gitlab.freedesktop.org/dbus/dbus-python) | Klipper clipboard, portal virtual keyboard | MIT (Expat) |
| *github.com* (sherpa-onnx releases) | hosts the model archive `install.sh` / `--fetch-model` download (plain `urllib`) | model CC-BY-4.0 |
| [wl-clipboard](https://github.com/bugaevc/wl-clipboard) | clipboard on Wayland | MIT |

## System interfaces

`org.kde.klipper` (KDE clipboard), `org.freedesktop.portal.RemoteDesktop` and
`org.freedesktop.portal.GlobalShortcuts` (XDG desktop portals), X11 `XGrabKey` — documented by the
KDE, freedesktop.org and X.Org projects respectively.
