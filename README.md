<p align="center"><img src="assets/icon.png" width="112" alt="RawPrep"></p>

# RawPrep (by tfrog)

Windows app that turns your raws – videos and Blu-ray folders – into edit-ready files for Premiere, After Effects or AMVerge, with exactly the audio you need: some channels of a track (e.g. only the center channel of a 5.1 track), or dialogue / effects / music separated by AI.

*Formerly MOV Maker / StemMOV – installing RawPrep takes over an existing install (Python environment, AI models and settings stay).*

- Videos (MKV, MP4, M2TS, TS, …), whole folders, or Blu-ray folders (BDMV) with a title picker: the main movie is ticked, menus, logos and duplicate playlists are hidden
- **Audio tracks per file:** as many tracks as you like, each made of one audio track of the source, the channels you want and the original sound or an AI version – e.g. ① Japanese, only C, AI no music ② Japanese original ③ German original. Premiere shows each one separately.
- **Quick setup** for all files (Original, No music, Dialogue only, No music + Original, Stems, Stems + Original) and **Use for all files** to copy one file's tracks to the whole list (matched by language)
- Rename the output with a double-click
- AI separation (MVSEP CDX23 / Demucs 4): dialogue, effects, music – standard or high quality (3 models); one separation per source track serves all its AI tracks
- Preview before you export: timeline of thumbnails, short clips of the channels or the AI result, A/B against the original while it plays, solo single channels
- Format presets: **Editing** (MOV, picture copied 1:1 or ProRes), **Small** (MP4 H.264), **Smaller** (MP4 H.265), **AMVerge** (MP4 H.264 with a keyframe at every scene cut)
- **Advanced** tab: MOV / MP4 / MKV, copy, H.264, H.265, ProRes, DNxHR, CPU or NVIDIA encoder, quality / bitrate, size, frame rate, keyframes, 8 / 10-bit, PCM / AAC / FLAC / ALAC / Opus, sample rate, channels, loudness (LUFS), chapters, subtitles, extra WAV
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

## AMVerge

[AMVerge](https://github.com/AMVerge-team/AMVerge) splits videos into scenes. Its fast *keyframe detection* can only cut where the file has keyframes – Blu-ray video has one about every second, ProRes on every frame, so the cuts don't match the scenes. The **AMVerge** preset finds the scene cuts and puts a keyframe on each one (H.264, MP4), so keyframe detection in AMVerge cuts exactly at the scenes. With ProRes / DNxHR files use AMVerge's AI scene detection instead.

## Updates

**Update app** (bottom right in the app) loads the newest version from this repository and restarts – it lights up when there is one. **Settings → Updates** updates PyTorch, Demucs, FFmpeg and the AI models.

## Troubleshooting

- **Settings → General → Repair …** checks the app file (against GitHub), the Python packages, the graphics card, FFmpeg, the AI models, shortcuts and settings, fixes what it can and cleans up leftovers. *Run full setup …* there loads the newest setup from GitHub and runs it (PyTorch for your graphics card, packages, FFmpeg, shortcuts).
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
