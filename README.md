<p align="center"><img src="assets/icon.png" width="112" alt="RawPrep"></p>

# RawPrep (by tfrog)

Windows app that turns your raws – videos and Blu-ray folders – into edit-ready MOV files for Premiere and After Effects, with exactly the audio you need: some channels of a track (e.g. only the center channel of a 5.1 track), or dialogue / effects / music separated by AI.

*Formerly MOV Maker / StemMOV – installing RawPrep takes over an existing install (Python environment, AI models and settings stay).*

- Videos (MKV, MP4, M2TS, TS, …), whole folders, or Blu-ray folders (BDMV) with a title picker: the main movie is ticked, menus, logos and duplicate playlists are hidden
- Per row: pick the audio track and click channels off / on, rename the output with a double-click
- AI separation (MVSEP CDX23 / Demucs 4): dialogue, effects, music – as one track or as separate tracks, standard or high quality (3 models)
- Preview before you export: timeline of thumbnails, short clips of the channels or the AI result, A/B against the original while it plays, solo single channels
- Video: copy 1:1 (no re-encode) or ProRes 422 LT / 422 / HQ, 48 / 44.1 kHz, stereo / mono / original channels
- Themes, accent colors and your own colors (shareable as a short text), hover help

## Install

**Without warnings (recommended):** press Start, type `PowerShell`, press Enter, paste this line and press Enter:

```powershell
irm https://raw.githubusercontent.com/TFrogVFX/rawprep/main/installer/web-install.ps1 | iex
```

It loads the newest setup from this repository, checks it and opens the setup window. Shortcuts go on the desktop and into the Start menu.

**Or with the setup file:** download [`setup/RawPrep.exe`](setup/RawPrep.exe) and start it. The file isn't signed, so the browser asks whether to keep it (*Keep*) and Windows shows "Windows protected your PC" – click *More info* → *Run anyway*. After the first start the same exe just starts the app (`RawPrep.exe /repair` runs the setup again).

The first setup installs Python 3.12, FFmpeg, PyTorch (the build that fits your graphics card), Demucs, PySide6 and the AI model – about 6 GB, 10–20 minutes.

**Requirements:** Windows 10 / 11 with winget ("App Installer" from the Microsoft Store). An NVIDIA graphics card is strongly recommended for the AI (RTX 20xx or newer is best, GTX 9xx / 10xx work too) – without one the AI runs on the CPU, much slower.

## Updates

**Update app** (bottom right in the app) loads the newest version from this repository and restarts – it lights up when there is one. **Settings → Updates** updates PyTorch, Demucs, FFmpeg and the AI models.

## Troubleshooting

- Error details: *Details* at the bottom, or `%LOCALAPPDATA%\tfrog_rawprep\rawprep.log`
- "No CUDA GPU found": update your NVIDIA driver, then run `RawPrep.exe /repair`
- Uninstall: Windows Settings → Apps → *RawPrep* (your videos and MOV files are not touched)

## Development

The app is one file, `tfrog_rawprep.pyw`, built from the parts in `src/`:

```
python tools/build.py "What changed"
```

This writes `tfrog_rawprep.pyw`, `version.json` and – if NSIS (`makensis`) is installed – `setup/RawPrep.exe`. Raise `APP_VERSION` in `src/header.py.part` before you push – installed apps only update to a higher version number. `tools/make_icon.py` draws `icon.ico` and `assets/icon.png` from `src/logo.py.part`.

Separation models: [MVSEP-CDX23 Cinematic Sound Demixing](https://github.com/ZFTurbo/MVSEP-CDX23-Cinematic-Sound-Demixing) by ZFTurbo (Demucs 4).
