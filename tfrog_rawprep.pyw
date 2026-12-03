# -*- coding: utf-8 -*-
"""
RawPrep  (by tfrog - formerly MOV Maker / StemMOV)
--------------------------------------------------
Raws -> edit-ready MOVs: videos and Blu-ray folders (BDMV) to MOV for Premiere / After Effects,
with the audio you need - the original channels, or dialogue / effects / music separated by AI
(MVSEP CDX23 models, Demucs 4).

Installed and started via "RawPrep.exe" (own Python environment in %LOCALAPPDATA%\\tfrog_rawprep).
Source + updates: https://github.com/TFrogVFX/rawprep  (built from src/ with tools/build.py)
"""

import os
import sys
import re
import json
import math
import time
import shutil
import tempfile
import threading
import traceback
import subprocess
import importlib.util
import urllib.request
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
LOG_PATH = APP_DIR / "rawprep.log"

# pythonw.exe has no stdout/stderr -> write to a log file
if sys.stdout is None or sys.stderr is None:
    _logfile = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = _logfile
    if sys.stderr is None:
        sys.stderr = _logfile

# import torch BEFORE PySide6 (otherwise DLL errors around c10.dll on some Windows PCs)
try:
    import torch  # noqa: F401
    TORCH_OK = True
except Exception:
    TORCH_OK = False

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402
from PySide6.QtCore import Qt, Signal  # noqa: E402

try:
    from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
    QTMM_OK = True
except Exception:
    QTMM_OK = False
try:
    from PySide6.QtMultimediaWidgets import QVideoWidget
    QVW_OK = QTMM_OK
except Exception:
    QVW_OK = False


# ----------------------------------------------------------------------------
# Constants
# ----------------------------------------------------------------------------

APP_NAME = "RawPrep"
APP_VERSION = "3.3.0"
APP_TAGLINE = "Raws → edit-ready videos  ·  pick the audio you need, or split dialogue, effects and music with AI"
ORG_NAME = "tfrog"
SETTINGS_APP = "RawPrep"
OLD_SETTINGS_APPS = ("MOVMaker", "StemMOV")   # settings of the old names are copied over once
APP_ID = "tfrog.RawPrep"       # Windows AppUserModelID (own taskbar entry)
WIN = os.name == "nt"

UPDATE_REPO = "TFrogVFX/rawprep"     # "Update app" loads the newest version from this GitHub repo
UPDATE_BASE = f"https://raw.githubusercontent.com/{UPDATE_REPO}/main/"
REPO_PAGE = f"https://github.com/{UPDATE_REPO}"
APP_CHECK_EVERY = 2 * 3600           # app update check: on start + every 2 hours

VIDEO_EXTS = {".mkv", ".mp4", ".mov", ".m2ts", ".mts", ".ts", ".avi", ".webm", ".m4v", ".mpg", ".vob"}

MODEL_DIR = APP_DIR / "models"
MODEL_REPO = "ZFTurbo/MVSEP-CDX23-Cinematic-Sound-Demixing"
MODEL_TAG = "v.1.0.0"
MODEL_URL = f"https://github.com/{MODEL_REPO}/releases/download/{MODEL_TAG}/"
MODEL_PAGE = f"https://github.com/{MODEL_REPO}/releases"
MODELS_FAST = ["97d170e1-dbb4db15.th"]
MODELS_HQ = ["97d170e1-a778de4a.th", "97d170e1-dbb4db15.th", "97d170e1-e41a5468.th"]
OVERLAP = 0.8
CHUNK_SEC = 300      # AI separation works on 5-minute pieces -> RAM stays small even for long movies
PAD_SEC = 6.0        # context on both sides of a piece
XFADE_SEC = 1.0      # crossfade between pieces

SHORT_TITLE = 60.0   # Blu-ray titles shorter than this (menus, logos, trailers) are hidden by default

# order of the model outputs (as in ZFTurbo's inference.py)
STEM_INDEX = {"music": 0, "effect": 1, "dialog": 2}
STEMS = [("dialog", "Dialogue"), ("effect", "Effects"), ("music", "Music")]
# what an output audio track contains: the original sound, or a mix of AI stems
CONTENTS = [("orig", "Original sound"), ("dialog+effect", "AI · No music"), ("dialog", "AI · Dialogue"),
            ("effect", "AI · Effects"), ("music", "AI · Music"), ("effect+music", "AI · No dialogue"),
            ("dialog+music", "AI · Dialogue + music")]
CONTENT_TIP = {"orig": "The sound of the source track (with the channels you picked).",
               "dialog+effect": "Dialogue + effects – the music is removed by the AI.",
               "dialog": "Only the voices.", "effect": "Only sound effects, ambience, foley.",
               "music": "Only score and songs.", "effect+music": "Effects + music – the voices are removed.",
               "dialog+music": "Voices + music – the effects are removed."}
CONTENT_SHORT = {"orig": "Original", "dialog+effect": "No music", "dialog": "Dialogue", "effect": "Effects",
                 "music": "Music", "effect+music": "No dialogue", "dialog+music": "Dialogue + music"}
# quick setups (Audio card): ('base', content) = the file's first track with its channels, ('full', ...) = all channels
QUICK_SETUPS = [("orig", "Original", [("base", "orig")]),
                ("nomusic", "No music", [("base", "dialog+effect")]),
                ("dialog", "Dialogue only", [("base", "dialog")]),
                ("nomusic_orig", "No music + Original", [("base", "dialog+effect"), ("full", "orig")]),
                ("stems", "Stems (3 tracks)", [("base", "dialog"), ("base", "effect"), ("base", "music")]),
                ("stems_orig", "Stems + Original", [("base", "dialog"), ("base", "effect"), ("base", "music"),
                                                    ("full", "orig")])]
DEFAULT_TEMPLATE = [{"a": 0, "lang": "jpn", "ch": None, "content": "dialog+effect"}]
STEM_LABEL = dict(STEMS)
ALL_STEMS = {"dialog", "effect", "music"}

VIDEO_MODES = [
    ("copy", "Copy (no re-encode)"),
    ("prores1", "ProRes 422 LT"),
    ("prores2", "ProRes 422"),
    ("prores3", "ProRes 422 HQ"),
]
COPY_OK = {"h264", "hevc", "prores", "mpeg2video", "mjpeg", "dnxhd"}   # can go into a MOV 1:1

CREATE_NO_WINDOW = 0x08000000 if WIN else 0
CREATE_NEW_CONSOLE = 0x00000010 if WIN else 0

UPDATE_PACKAGES = ["torch", "demucs", "PySide6", "numpy", "soundfile"]
PINNED_TORCH = ("cu126", "cu124", "cu121", "cu118")   # builds for older GPUs stay on their version
UPDATE_EVERY = 7 * 86400
TORCH_INDEX = "https://download.pytorch.org/whl/"

# ---- appearance
# the 6 colors you can set yourself (Settings -> Appearance -> Your colors); the rest is derived from them
BASE_KEYS = [("bg", "Background"), ("panel", "Panels"), ("field", "Fields & lists"), ("border", "Lines"),
             ("text", "Text"), ("muted", "Secondary text")]
THEMES = {
    "Dark": dict(bg="#0d0e10", panel="#15161a", field="#111216", border="#272a31", text="#ececee", muted="#8b8f99"),
    "Graphite": dict(bg="#18191c", panel="#212226", field="#1a1b1e", border="#313339", text="#efeff1",
                     muted="#9a9da6"),
    "Black": dict(bg="#000000", panel="#0b0b0c", field="#060607", border="#1f2023", text="#f2f2f2", muted="#85888f"),
    "Midnight": dict(bg="#0a0f1c", panel="#101829", field="#0c1323", border="#22304a", text="#e6ebf5",
                     muted="#8792aa"),
    "Forest": dict(bg="#0b100d", panel="#121a15", field="#0e1511", border="#223028", text="#e8efe9",
                   muted="#86978b"),
    "Light": dict(bg="#eef0f3", panel="#ffffff", field="#f7f8fa", border="#dcdfe5", text="#16181d", muted="#6b7280"),
}
CUSTOM_THEME = "Custom"
ACCENTS = [("Lime", "#c4f240"), ("Mint", "#3ddc97"), ("Cyan", "#22d3ee"), ("Blue", "#4d8bff"),
           ("Violet", "#a78bfa"), ("Pink", "#ff5fa2"), ("Red", "#ff4d4d"), ("Orange", "#ff9f43"),
           ("Yellow", "#ffd43b")]
DEFAULT_THEME = "Dark"
DEFAULT_ACCENT = "#c4f240"
THEME_CODE_PREFIX = "rawprep-colors:"
WARN_COLOR = "#f0b429"
ERR_COLOR = "#ff6b6b"

LANG_NAMES = {"jpn": "Japanese", "eng": "English", "ger": "German", "deu": "German", "fre": "French",
              "fra": "French", "spa": "Spanish", "ita": "Italian", "chi": "Chinese", "zho": "Chinese",
              "kor": "Korean", "rus": "Russian", "por": "Portuguese", "und": "undefined"}

# ---- hover help (Settings -> "Show help when hovering")
HELP = {
    "files": ("Add files", "Video files: MKV, MP4, MOV, M2TS, TS, … Several at once is fine."),
    "folder": ("Add folder", "All videos in a folder. A Blu-ray folder (with BDMV inside) opens the "
                             "title picker instead."),
    "bluray": ("Add Blu-ray", "Pick a Blu-ray folder (disc root, BDMV, or a folder with DISC1, DISC2 …). "
                              "You then choose which titles you want – menus and trailers are filtered out."),
    "apply_all": ("Same audio for all", "Copies the audio track and channel selection of the selected row "
                                            "to all other rows (matched by language)."),
    "remove": ("Remove", "Removes the selected rows from the list (Del)."),
    "clear": ("Clear list", "Removes everything from the list."),
    "tree": ("Sources", "One row per file or Blu-ray title. Select a row to set up its audio tracks under the list. "
                        "Double-click the OUTPUT name to rename it."),
    "ai": ("Use AI separation", "Splits the audio into dialogue, effects and music. "
                                "Without it, the selected channels are just mixed – very fast."),
    "dialog": ("Dialogue", "Voices."),
    "effect": ("Effects", "Sound effects, ambience, foley."),
    "music": ("Music", "Score and songs."),
    "no_music": ("No music", "Dialogue + effects – the classic 'music removed' version."),
    "dialog_only": ("Dialogue only", "Just the voices."),
    "all": ("All", "Dialogue + effects + music."),
    "mix": ("One track", "The chosen stems are mixed into a single stereo track."),
    "sep": ("Separate tracks", "Every chosen stem becomes its own track in the MOV – "
                               "mix them yourself in Premiere / After Effects."),
    "hq": ("High quality", "Uses 3 models instead of 1 and averages them. Cleaner separation, "
                           "about 3× slower. The 2 extra models are downloaded the first time (~ 0.5 GB)."),
    "lang": ("Audio language", "Each row picks the first audio track in this language. "
                               "You can still change it per row. Type any 3-letter code (jpn, ger, eng …)."),
    "video": ("Video", "Copy keeps the picture 1:1 – fast, no quality loss. ProRes is smoother to edit in "
                       "Premiere / After Effects but the files are much larger. Copy falls back to ProRes "
                       "automatically if the video can't go into a MOV (e.g. VC-1)."),
    "sr": ("Sample rate", "48 kHz is the video standard. 'Original' keeps the rate of the source track."),
    "ch": ("Output channels", "Stereo or mono. 'Original' keeps e.g. 5.1 – only without AI and with all "
                              "channels selected, otherwise stereo."),
    "preset": ("Format", "What the files are for: editing (MOV), small files (MP4) or AMVerge. "
                         "Everything can be changed in the Advanced tab."),
    "container": ("Container", "MOV: Premiere / After Effects / Resolve. MP4: plays everywhere, small. "
                               "MKV: takes every codec, subtitles and chapters."),
    "vcodec": ("Video codec", "Copy keeps the picture 1:1 (fast, no loss). H.264 / H.265 make small files. "
                              "ProRes / DNxHR are smooth to edit but big."),
    "encoder": ("Encoder", "CPU: best quality per MB. NVIDIA GPU (NVENC): much faster, a bit bigger files. "
                           "If the GPU encoder fails, RawPrep switches to the CPU by itself."),
    "qmode": ("Quality or bitrate", "Quality (CRF) keeps the picture quality the same and lets the size follow. "
                                    "Bitrate fixes the size per second."),
    "crf": ("Quality (CRF)", "Lower = better and bigger. 16–18 looks like the source, 20–23 is small, "
                             "28+ visibly worse."),
    "bitrate": ("Bitrate", "Mbit/s on average. 1080p: 8–15 good, 20+ very good."),
    "speed": ("Encoder speed", "Slower = a bit smaller at the same quality. Medium is a good balance."),
    "depth": ("Bit depth", "10-bit avoids banding in gradients (skies, dark scenes). H.264 10-bit isn't "
                           "supported everywhere – fine with H.265."),
    "height": ("Size", "Scales the picture to this height (width follows). Only when re-encoding."),
    "fps": ("Frame rate", "Changes the frame rate (frames are dropped or repeated). Only when re-encoding."),
    "keyframes": ("Keyframes", "At scene cuts: a keyframe at every cut – AMVerge's keyframe detection then splits "
                               "the video exactly at the scenes. Every second: easy scrubbing. Every frame: "
                               "like ProRes, big."),
    "deint": ("Deinterlace", "Interlaced sources (some DVDs / TV Blu-rays) are turned into full frames when "
                             "re-encoding."),
    "acodec": ("Audio codec", "PCM: uncompressed, best for editing. AAC: small. FLAC / ALAC: lossless and smaller "
                              "than PCM. Opus: very small (MKV / MP4)."),
    "abitrate": ("Audio bitrate", "256–320 kbps sounds like the source."),
    "loudness": ("Loudness", "Brings every file to the same loudness (EBU R128). −14 LUFS like YouTube / Spotify. "
                             "Not used for separate stem tracks."),
    "chapters": ("Chapters", "Copies the chapters of the source (Blu-ray / MKV) into the file."),
    "subs": ("Subtitles", "Copies the subtitle tracks of the source – MKV only."),
    "wav": ("Extra WAV", "Saves the audio a second time as WAV next to the video (one file per track)."),
    "out": ("Output folder", "Where the MOV files are saved."),
    "out_pick": ("Choose folder", "Pick the output folder."),
    "out_open": ("Open", "Opens the output folder in Explorer."),
    "pattern": ("File name", "{name} original name · {ep} E01 · {se} S01E01 · {idx} 01, 02 … · "
                             "{ch} channels, e.g. C · {stems} e.g. dialog-effect, orig. "
                             "Single rows can be renamed by double-clicking the OUTPUT column."),
    "skip": ("Skip existing", "Files that already exist in the output folder are not created again."),
    "tracks": ("Audio tracks", "The audio tracks of the selected file, in this order. Each track: which audio of the "
                               "source, which channels, and the original sound or an AI version. Premiere shows "
                               "every track separately."),
    "track_src": ("Source audio", "Which audio track of the source this track is made from (language, format)."),
    "track_ch": ("Channels", "Click channels off / on – e.g. only C (center, usually the dialogue)."),
    "track_content": ("Content", "Original sound, or what the AI keeps: no music, only dialogue, only effects …"),
    "track_add": ("Add track", "One more audio track for this file – e.g. the original next to the AI version, or "
                               "another language."),
    "track_all": ("Use for all files", "Gives every file in the list these tracks (matched by language and track "
                                       "number) – and new files you add later."),
    "quick": ("Quick setup", "Sets the audio tracks of every file in the list (keeps each file's chosen source "
                             "track and channels). Fine-tune per file under the list."),
    "audio_col": ("Audio tracks", "The audio tracks this file gets. Select the row to change them under the list."),
    "repair": ("Repair", "Checks the app file, the Python packages, FFmpeg, the AI models and the settings, "
                         "fixes what it can and cleans up leftovers. Your files and settings stay."),
    "keep": ("Keep stems", "Saves all three stems as WAV (_stems folder). Exporting another combination later "
                           "then skips the AI. Needs about 1.5 GB per 25 minutes."),
    "start": ("Start", "Creates a file for every row in the list."),
    "cancel": ("Cancel", "Stops after the current step. Finished files are kept."),
    "prev_src": ("Preview source", "Which row the preview uses (same as selecting it in the list)."),
    "prev_track": ("Audio track", "The audio track of this row."),
    "strip": ("Timeline", "Click or drag to choose where the preview starts. The bright box is the part "
                          "that will be played."),
    "prev_len": ("Length", "How long the preview clip is."),
    "prev_video": ("With video", "Plays the picture too. Without it the preview is ready faster."),
    "prev_loop": ("Loop", "Plays the clip again and again."),
    "mode_sel": ("Channels", "The selected channels of this row, without AI – exactly what goes into the "
                             "AI (or the MOV, when AI is off)."),
    "mode_res": ("Result", "How the MOV will sound with the current settings, incl. AI separation. "
                           "Use A/B to compare it with the original while playing."),
    "listen": ("Preview", "Renders a short clip at the chosen position and plays it (Space)."),
    "solo": ("Solo channel", "Listen to a single channel – handy to find the dialogue channel (usually C)."),
    "play": ("Play / pause", "Space"),
    "stop": ("Stop", ""),
    "ab": ("A/B", "Switches between the AI result and the original while the clip keeps playing."),
    "vol": ("Volume", ""),
    "details": ("Details", "Shows the full log."),
    "settings": ("Settings", "Colors, hover help and updates."),
    "updates_dot": ("Updates available", "Open Settings → Updates."),
    "app_update": ("Update app", f"Loads the newest version of RawPrep from github.com/{UPDATE_REPO} and restarts. "
                                 "Your settings, models and files stay."),
}


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------

class Cancelled(Exception):
    pass


def refresh_path():
    """Reload PATH from the registry so tools installed via winget are found
    without logging off (e.g. right after the setup)."""
    if not WIN:
        return
    import winreg
    dirs = []
    for hive, key in (
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
        (winreg.HKEY_CURRENT_USER, "Environment"),
    ):
        try:
            with winreg.OpenKey(hive, key) as k:
                dirs += os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]).split(";")
        except OSError:
            pass
    dirs += [os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links"),
             os.path.expandvars(r"%ProgramFiles%\WinGet\Links")]
    seen, merged = set(), []
    for d in os.environ.get("PATH", "").split(os.pathsep) + dirs:
        if d and d.lower() not in seen:
            seen.add(d.lower())
            merged.append(d)
    os.environ["PATH"] = os.pathsep.join(merged)


def find_tool(name):
    exe = name + (".exe" if WIN else "")
    local = APP_DIR / exe
    if local.is_file():
        return str(local)
    hit = shutil.which(name)
    if hit or not WIN:
        return hit
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    for p in base.glob(f"Gyan.FFmpeg*/*/bin/{exe}"):
        return str(p)
    return None


refresh_path()
FFMPEG = find_tool("ffmpeg")
FFPROBE = find_tool("ffprobe")
FFPLAY = find_tool("ffplay")

_ENCODERS = None


def has_encoder(name):
    global _ENCODERS
    if _ENCODERS is None:
        try:
            r = subprocess.run([FFMPEG, "-hide_banner", "-encoders"], capture_output=True,
                               text=True, encoding="utf-8", errors="replace",
                               creationflags=CREATE_NO_WINDOW, timeout=20)
            _ENCODERS = r.stdout
        except Exception:
            _ENCODERS = ""
    return f" {name} " in _ENCODERS


def write_log_file(text):
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + text + "\n")
    except Exception:
        pass


def fmt_time(sec):
    sec = int(max(0, sec or 0))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_size(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return ""


def _float(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def natural_key(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", str(s))]


def safe_filename(name, fallback="output"):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name)).strip(" .")
    return name or fallback


# ----------------------------------------------------------------------------
# Channels
# ----------------------------------------------------------------------------

DEFAULT_LAYOUTS = {1: "mono", 2: "stereo", 3: "3.0", 4: "quad", 5: "5.0(side)",
                   6: "5.1(side)", 7: "6.1", 8: "7.1"}

# channel layouts in FFmpeg order
CH_LAYOUTS = {
    "mono": ["FC"],
    "stereo": ["FL", "FR"],
    "2.1": ["FL", "FR", "LFE"],
    "3.0": ["FL", "FR", "FC"],
    "3.0(back)": ["FL", "FR", "BC"],
    "3.1": ["FL", "FR", "FC", "LFE"],
    "4.0": ["FL", "FR", "FC", "BC"],
    "quad": ["FL", "FR", "BL", "BR"],
    "quad(side)": ["FL", "FR", "SL", "SR"],
    "4.1": ["FL", "FR", "FC", "LFE", "BC"],
    "5.0": ["FL", "FR", "FC", "BL", "BR"],
    "5.0(side)": ["FL", "FR", "FC", "SL", "SR"],
    "5.1": ["FL", "FR", "FC", "LFE", "BL", "BR"],
    "5.1(side)": ["FL", "FR", "FC", "LFE", "SL", "SR"],
    "6.0": ["FL", "FR", "FC", "BC", "SL", "SR"],
    "6.1": ["FL", "FR", "FC", "LFE", "BC", "SL", "SR"],
    "7.0": ["FL", "FR", "FC", "BL", "BR", "SL", "SR"],
    "7.1": ["FL", "FR", "FC", "LFE", "BL", "BR", "SL", "SR"],
    "7.1(wide)": ["FL", "FR", "FC", "LFE", "BL", "BR", "FLC", "FRC"],
    "7.1(wide-side)": ["FL", "FR", "FC", "LFE", "FLC", "FRC", "SL", "SR"],
}
CH_SHORT = {"FL": "L", "FR": "R", "FC": "C", "LFE": "LFE", "BL": "Lb", "BR": "Rb",
            "SL": "Ls", "SR": "Rs", "BC": "Cb", "FLC": "Lc", "FRC": "Rc"}
CH_LONG = {"FL": "Front left", "FR": "Front right", "FC": "Center (usually dialogue)",
           "LFE": "Subwoofer (LFE)", "BL": "Back left", "BR": "Back right",
           "SL": "Surround left", "SR": "Surround right", "BC": "Back center",
           "FLC": "Front left-center", "FRC": "Front right-center"}
# share (left, right) in the stereo downmix of the selected channels
CH_DOWNMIX = {"FL": (1, 0), "FR": (0, 1), "FC": (0.707, 0.707), "LFE": (0.5, 0.5),
              "BL": (0.707, 0), "BR": (0, 0.707), "SL": (0.707, 0), "SR": (0, 0.707),
              "BC": (0.5, 0.5), "FLC": (1, 0), "FRC": (0, 1)}


def channel_names(layout, n):
    names = CH_LAYOUTS.get((layout or "").lower())
    if names and len(names) == n:
        return list(names)
    if n == 1:
        return ["FC"]
    if n == 2:
        return ["FL", "FR"]
    return [f"c{i}" for i in range(n)]


def ch_short(name):
    if name in CH_SHORT:
        return CH_SHORT[name]
    if re.fullmatch(r"c\d+", name):
        return f"Ch{int(name[1:]) + 1}"
    return name


def ch_tag(names, selected):
    return "-".join(ch_short(names[i]) for i in selected)


def pan_filter(names, selected):
    """Stereo from the selected channels. '<' normalizes -> no clipping,
    a single channel (e.g. center only) ends up at full level on L and R."""
    left, right = [], []
    for i in selected:
        gl, gr = CH_DOWNMIX.get(names[i], (0.707, 0.707))
        if gl:
            left.append(f"{gl:g}*c{i}")
        if gr:
            right.append(f"{gr:g}*c{i}")
    left = left or right
    right = right or left
    return f"pan=stereo|c0<{'+'.join(left)}|c1<{'+'.join(right)}"


def align_filter(track, vstart):
    """Puts the audio start exactly on the first video frame: a delay is filled with silence,
    a lead is cut off. The MOV then needs no edit list for the audio (Premiere & co. partly
    ignore it -> audio would be shifted)."""
    offset = track["start"] - vstart
    n = int(round(abs(offset) * track["sr"]))
    f = "asetpts=PTS-STARTPTS"
    if n > 0 and offset > 0:
        ch = max(1, int(track["channels"] or 2))
        f += ",adelay=delays=" + "|".join([f"{n}S"] * ch)
    elif n > 0:
        f += f",atrim=start_sample={n},asetpts=PTS-STARTPTS"
    return f


def join_filters(*parts):
    return ",".join(x for x in parts if x)


_PROGRESS_KEY = re.compile(r"^[a-z_0-9]+=")


def run_ffmpeg(args, duration, on_progress=None, cancel_event=None, loglevel="error", on_line=None):
    """Runs ffmpeg, reports progress 0..1, stops when cancel_event is set. on_line gets the other output lines."""
    cmd = [FFMPEG, "-hide_banner", "-nostdin", "-v", loglevel, "-nostats",
           "-progress", "pipe:1", "-y"] + [str(a) for a in args]
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
        creationflags=CREATE_NO_WINDOW,
    )
    errors = []
    try:
        for line in proc.stdout:
            if cancel_event is not None and cancel_event.is_set():
                proc.kill()
                proc.wait()
                raise Cancelled()
            line = line.strip()
            if not line:
                continue
            if line.startswith(("out_time_us=", "out_time_ms=")):
                val = line.split("=", 1)[1]
                if val.isdigit() and duration and duration > 0 and on_progress:
                    on_progress(min(1.0, int(val) / 1e6 / duration))
            elif _PROGRESS_KEY.match(line):
                continue
            else:
                if on_line is not None:
                    on_line(line)
                errors.append(line)
                if len(errors) > 400:
                    del errors[:200]
        proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    if cancel_event is not None and cancel_event.is_set():
        raise Cancelled()
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg error:\n" + "\n".join(errors[-15:]))


class _SafeDict(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def episode_tokens(base):
    m = re.search(r"S(\d{1,2})[ ._-]?E(\d{1,3})", base, re.I)
    if m:
        s, e = int(m.group(1)), int(m.group(2))
        return f"E{e:02d}", f"S{s:02d}E{e:02d}"
    m = re.search(r"(?:\bE|\bEP|Episode|Folge)[ ._-]?(\d{1,3})\b", base, re.I)
    if m:
        e = int(m.group(1))
        return f"E{e:02d}", f"E{e:02d}"
    return "", ""


def make_out_name(pattern, stem, idx, stems_tag, ch="all", ext="mov"):
    ep, se = episode_tokens(stem)
    try:
        name = pattern.format_map(_SafeDict(
            name=stem, ep=ep, se=se, stems=stems_tag, idx=f"{idx:02d}", ch=ch))
    except (ValueError, IndexError):
        name = stem
    return safe_filename(name, stem) + "." + ext


# ----------------------------------------------------------------------------
# Blu-ray folders (BDMV)
# ----------------------------------------------------------------------------

BD_AUDIO = {0x80: "LPCM", 0x81: "AC-3", 0x82: "DTS", 0x83: "TrueHD", 0x84: "E-AC-3", 0x85: "DTS-HD HRA",
            0x86: "DTS-HD MA", 0xA1: "E-AC-3", 0xA2: "DTS-HD", 0x03: "MPEG audio", 0x04: "MPEG audio"}
BD_VIDEO = {0x01: "MPEG-1", 0x02: "MPEG-2", 0x1B: "H.264", 0x20: "H.264 MVC", 0xEA: "VC-1", 0x24: "HEVC"}
BD_LAYOUT = {1: "mono", 3: "stereo", 6: "multichannel", 12: "stereo + multichannel"}
BD_RES = {1: "480i", 2: "576i", 3: "480p", 4: "1080i", 5: "720p", 6: "1080p", 7: "576p", 8: "2160p"}
GENERIC_DISC = re.compile(r"^(disc|disk|dvd|bd|cd|d|vol|volume)[ ._-]*\d+$", re.I)


def _u16(b, o):
    return int.from_bytes(b[o:o + 2], "big")


def _u32(b, o):
    return int.from_bytes(b[o:o + 4], "big")


def _lang(raw):
    s = bytes(raw).decode("ascii", "replace").strip().lower()
    return s if re.fullmatch(r"[a-z]{3}", s) else "und"


def _parse_stn(b, p):
    """STN table of a play item -> (audio, subtitles, video)."""
    counts = b[p + 4:p + 11]
    q = p + 16
    audio, subs, video = [], [], {}
    for kind, cnt in zip(("video", "audio", "pg", "ig", "audio2", "video2", "pip"), counts):
        for _ in range(cnt):
            elen, etype = b[q], b[q + 1]
            pid = {1: _u16(b, q + 2), 2: _u16(b, q + 4), 3: _u16(b, q + 3), 4: _u16(b, q + 3)}.get(etype)
            q += 1 + elen
            alen, coding = b[q], b[q + 1]
            a = b[q + 1:q + 1 + alen]
            q += 1 + alen
            if kind == "video" and not video:
                video = {"codec": BD_VIDEO.get(coding, f"0x{coding:02X}"),
                         "res": BD_RES.get(a[1] >> 4, "") if len(a) > 1 else ""}
            elif kind == "audio":
                audio.append({"pid": pid, "codec": BD_AUDIO.get(coding, f"0x{coding:02X}"),
                              "layout": BD_LAYOUT.get(a[1] >> 4, "") if len(a) > 1 else "",
                              "lang": _lang(a[2:5])})
            elif kind == "pg":
                subs.append({"pid": pid, "lang": _lang(a[2:5] if coding == 0x92 else a[1:4])})
    return audio, subs, video


def parse_mpls(path):
    """Blu-ray playlist (.mpls) -> dict(items=[(clip, t_in, t_out)], duration, audio, subs, video)
    Times are in seconds on the clip's own clock (same as the PTS in the .m2ts)."""
    try:
        b = Path(path).read_bytes()
    except OSError:
        return None
    if b[:4] != b"MPLS" or len(b) < 48:
        return None
    try:
        pl = _u32(b, 8)
        n = _u16(b, pl + 6)
        pos = pl + 10
        items, audio, subs, video = [], [], [], {}
        for k in range(n):
            ln = _u16(b, pos)
            clip = b[pos + 2:pos + 7].decode("ascii", "replace")
            multi = bool(_u16(b, pos + 11) & 0x10)
            t_in, t_out = _u32(b, pos + 14) / 45000, _u32(b, pos + 18) / 45000
            items.append((clip, t_in, t_out))
            if k == 0:
                p = pos + 34
                if multi:
                    p += 2 + 10 * max(0, b[p] - 1)
                try:
                    audio, subs, video = _parse_stn(b, p)
                except (IndexError, ValueError):
                    pass
            pos += 2 + ln
    except (IndexError, ValueError):
        return None
    if not items:
        return None
    return {"items": items, "duration": sum(max(0.0, o - i) for _, i, o in items),
            "audio": audio, "subs": subs, "video": video}


def _child(p, name):
    """Case-insensitive child folder/file (BDMV vs bdmv on some rips)."""
    q = p / name
    if q.exists():
        return q
    try:
        for c in p.iterdir():
            if c.name.lower() == name.lower():
                return c
    except OSError:
        pass
    return None


def _is_bdmv(p):
    return p.is_dir() and (_child(p, "STREAM") is not None or _child(p, "PLAYLIST") is not None)


def find_bdmv(path, depth=3):
    """BDMV folders in / under / above `path`: disc root, the BDMV folder itself, a file inside it,
    or a parent folder with DISC1, DISC2 … in it."""
    p = Path(path)
    if p.is_file():
        for parent in p.parents:
            if parent.name.upper() == "BDMV" and _is_bdmv(parent):
                return [parent]
        return []
    if not p.is_dir():
        return []
    if p.name.upper() == "BDMV" and _is_bdmv(p):
        return [p]
    b = _child(p, "BDMV")
    if b is not None and _is_bdmv(b):
        return [b]
    if p.name.upper() in ("STREAM", "PLAYLIST") and _is_bdmv(p.parent):
        return [p.parent]
    if depth <= 0:
        return []
    out = []
    try:
        subs = sorted((d for d in p.iterdir() if d.is_dir() and not d.name.startswith(".")),
                      key=lambda d: natural_key(d.name))
    except OSError:
        return []
    for d in subs:
        out += find_bdmv(d, depth - 1)
    return out


def _clean_label(s):
    t = re.sub(r"^(\s*\[[^\]]*\])+\s*", "", s).strip()
    return t or s


def disc_labels(bdmv):
    """-> (long label for file names, short label for the list)"""
    root = Path(bdmv).parent
    name = root.name or "Blu-ray"
    if GENERIC_DISC.match(name) and root.parent.name:
        return f"{_clean_label(root.parent.name)} {name}", name
    lab = _clean_label(name)
    return lab, (lab if len(lab) <= 28 else lab[:26] + "…")


def _probe_duration(path):
    try:
        r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of",
                            "default=nw=1:nk=1", str(path)], capture_output=True, text=True,
                           timeout=60, creationflags=CREATE_NO_WINDOW)
        return _float(r.stdout.strip(), 0.0) or 0.0
    except Exception:
        return 0.0


def scan_disc(bdmv):
    """Reads all playlists of a Blu-ray folder -> dict(bdmv, label, short, titles)."""
    bdmv = Path(bdmv)
    label, short = disc_labels(bdmv)
    stream = _child(bdmv, "STREAM")
    clips = {}
    if stream is not None:
        try:
            clips = {f.stem: f for f in stream.iterdir()
                     if f.is_file() and f.suffix.lower() in (".m2ts", ".mts")}
        except OSError:
            clips = {}
    sizes = {k: (f.stat().st_size if f.exists() else 0) for k, f in clips.items()}
    titles = []
    plist = _child(bdmv, "PLAYLIST")
    if plist is not None:
        for f in sorted(plist.iterdir(), key=lambda x: x.name):
            if f.suffix.lower() != ".mpls":
                continue
            pl = parse_mpls(f)
            if pl is None:
                continue
            missing = [c for c, _, _ in pl["items"] if c not in clips]
            if missing:   # e.g. 3D-only (SSIF) playlists
                continue
            used = list(dict.fromkeys(c for c, _, _ in pl["items"]))
            titles.append({"id": f.stem, "items": [(str(clips[c]), i, o) for c, i, o in pl["items"]],
                           "clips": used, "duration": pl["duration"], "audio": pl["audio"],
                           "subs": pl["subs"], "video": pl["video"],
                           "size": sum(sizes.get(c, 0) for c in used)})
    if not titles:   # no playlists (incomplete rip) -> every clip is a title
        for name in sorted(clips):
            titles.append({"id": name, "items": [(str(clips[name]), None, None)], "clips": [name],
                           "duration": _probe_duration(clips[name]), "audio": [], "subs": [], "video": {},
                           "size": sizes.get(name, 0), "no_playlist": True})
    classify_titles(titles)
    return {"bdmv": str(bdmv), "label": label, "short": short, "titles": titles}


def classify_titles(titles):
    """Marks duplicates, short titles, 'play all' playlists, episodes and the main feature."""
    seen = {}
    for t in titles:
        key = tuple((Path(p).name, round(i or 0, 2), round(o or 0, 2)) for p, i, o in t["items"])
        if key in seen:
            t["dup_of"] = seen[key]
        else:
            seen[key] = t["id"]
        t["short"] = t["duration"] < SHORT_TITLE
        t["kind"] = ""
    real = [t for t in titles if not t.get("dup_of") and not t["short"]]
    for p in real:
        if len(p["clips"]) < 2:
            continue
        parts = [t for t in real if t is not p and set(t["clips"]) <= set(p["clips"])
                 and len(t["clips"]) < len(p["clips"])]
        if len(parts) >= 2 and abs(sum(t["duration"] for t in parts) - p["duration"]) <= 0.1 * p["duration"]:
            p["kind"] = "playall"
            for t in parts:
                t["kind"] = "episode"
    if not any(t["kind"] == "episode" for t in real):
        cand = [t for t in real if t["kind"] != "playall"]
        if cand:
            max(cand, key=lambda t: t["duration"])["kind"] = "main"
    return titles


def title_tag(t):
    if t.get("dup_of"):
        return f"same as {t['dup_of']}"
    return {"main": "Main feature", "playall": "Play all", "episode": "Episode"}.get(t.get("kind"), "")


def bd_audio_summary(t, limit=4):
    parts = [f"{a['lang']} {a['codec']}" + (" surround" if a["layout"] == "multichannel" else "")
             for a in t.get("audio", [])]
    more = len(parts) - limit
    return ", ".join(parts[:limit]) + (f" +{more}" if more > 0 else "")


def write_concat(items, dst):
    """ffconcat list: one entry per clip, cut to the playlist's in/out points."""
    def q(s):
        return "'" + s.replace("'", "'\\''") + "'"
    lines = ["ffconcat version 1.0"]
    for path, t_in, t_out in items:
        lines.append("file " + q(Path(path).as_posix()))
        if t_in is not None:
            lines.append(f"inpoint {t_in:.6f}")
        if t_out is not None:
            lines.append(f"outpoint {t_out:.6f}")
    Path(dst).write_text("\n".join(lines) + "\n", encoding="utf-8")


def bd_clip_audio(path):
    """Language info for a single .m2ts that sits in BDMV/STREAM (taken from the longest playlist using it)."""
    p = Path(path)
    if p.suffix.lower() not in (".m2ts", ".mts") or p.parent.name.upper() != "STREAM":
        return None
    plist = _child(p.parent.parent, "PLAYLIST")
    if plist is None:
        return None
    best = None
    try:
        for f in plist.iterdir():
            if f.suffix.lower() != ".mpls":
                continue
            pl = parse_mpls(f)
            if pl and any(c == p.stem for c, _, _ in pl["items"]) and pl["audio"]:
                if best is None or pl["duration"] > best["duration"]:
                    best = pl
    except OSError:
        return None
    return best["audio"] if best else None


# ----------------------------------------------------------------------------
# Sources (a file, or a Blu-ray title made of one or more clips)
# ----------------------------------------------------------------------------

def file_source(path):
    p = Path(path)
    return {"key": str(p), "kind": "file", "name": p.name, "stem": p.stem, "path": str(p),
            "pre": [], "url": str(p), "bd_audio": bd_clip_audio(p), "duration": None,
            "tip": str(p), "tag": ""}


def bd_source(disc, t, list_dir):
    key = f"bd:{disc['bdmv']}#{t['id']}"
    items = t["items"]
    if len(items) == 1 and items[0][1] is None:
        pre, url = [], items[0][0]
    else:
        lst = Path(list_dir) / f"{safe_filename(disc['short'])}_{t['id']}_{abs(hash(key)) % 10 ** 8}.ffconcat"
        write_concat(items, lst)
        pre, url = ["-f", "concat", "-safe", "0"], str(lst)
    main = t.get("kind") == "main"
    stem = disc["label"] if main else f"{disc['label']} {t['id']}"
    clips = ", ".join(Path(p).name for p in dict.fromkeys(p for p, _, _ in items))
    return {"key": key, "kind": "bd", "name": f"{disc['short']} · {t['id']}", "stem": stem,
            "path": items[0][0], "pre": pre, "url": url, "bd_audio": t.get("audio") or None,
            "segments": [(p, i, o) for p, i, o in items if i is not None] or None,
            "duration": t["duration"] or None, "size": t.get("size", 0), "tag": title_tag(t),
            "tip": f"{disc['bdmv']}\nPlaylist {t['id']}.mpls · {fmt_time(t['duration'])} · {clips}"}


def inp(src, ss=None, t=None):
    """ffmpeg input arguments for a source (optionally seeking)."""
    a = []
    if ss:
        a += ["-ss", f"{ss:.3f}"]
    if t:
        a += ["-t", f"{t:.3f}"]
    return a + list(src["pre"]) + ["-i", src["url"]]


def inp_at(src, t, length=None):
    """Input arguments starting exactly at `t` on the source's timeline.
    Blu-ray titles seek inside the right clip directly (the concat demuxer only seeks roughly);
    a preview window that crosses a clip change uses the concat list instead.
    No input -t on purpose: FFmpeg 6.x mixes up -ss/-t on Blu-ray files whose streams start at
    slightly different times -> callers reset timestamps with (a)setpts and cut with an output -t."""
    segs = src.get("segments")
    starts = src.get("clip_start") or {}
    if not segs or not all(p in starts for p, _, _ in segs):
        return inp(src, ss=t)
    cum = 0.0
    for k, (path, a, b) in enumerate(segs):
        d = b - a
        if t < cum + d or k == len(segs) - 1:
            if length and k < len(segs) - 1 and cum + d - t < length - 0.05:
                return inp(src, ss=t)
            return inp({"pre": [], "url": path}, ss=max(0.0, a - starts[path] + (t - cum)))
        cum += d
    return inp(src, ss=t)


def _clip_bounds(path):
    """(start_time, end_time) of a clip as ffmpeg sees it."""
    try:
        r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=start_time,duration", "-of", "json",
                            str(path)], capture_output=True, text=True, timeout=60, creationflags=CREATE_NO_WINDOW)
        f = json.loads(r.stdout or "{}").get("format", {})
        st = _float(f.get("start_time"), 0.0) or 0.0
        return st, st + (_float(f.get("duration"), 0.0) or 0.0)
    except Exception:
        return None


def prepare_bd(src):
    """Reads where each clip starts/ends and rewrites the concat list: in/out points that cover a whole
    clip are dropped (the concat demuxer would otherwise lose the last frames at every clip change)."""
    segs = src.get("segments")
    if not segs or src.get("clip_start") is not None:
        return
    bounds = {}
    for p in dict.fromkeys(p for p, _, _ in segs):
        b = _clip_bounds(p)
        if b:
            bounds[p] = b
    src["clip_start"] = {p: b[0] for p, b in bounds.items()}
    if src["pre"] and len(bounds) == len(set(p for p, _, _ in segs)):
        items = []
        for p, a, b in segs:
            st, en = bounds[p]
            items.append((p, None if a <= st + 0.05 else a, None if b >= en - 0.05 else b))
        write_concat(items, src["url"])


CODEC_LABEL = {"pcm_bluray": "LPCM", "pcm_dvd": "LPCM", "pcm_s16le": "PCM", "pcm_s24le": "PCM",
               "pcm_s32le": "PCM", "truehd": "TrueHD", "ac3": "AC-3", "eac3": "E-AC-3", "aac": "AAC",
               "flac": "FLAC", "opus": "Opus", "mp3": "MP3", "mp2": "MP2", "vorbis": "Vorbis", "alac": "ALAC"}


def _codec_label(s):
    c = s.get("codec_name", "?")
    if c == "dts":
        prof = str(s.get("profile") or "")
        return prof if prof.startswith("DTS") else "DTS"
    return CODEC_LABEL.get(c, c.upper() if len(c) <= 5 else c)


def probe(src):
    """Reads video / audio streams via ffprobe. src: source dict (or a plain path)."""
    if not isinstance(src, dict):
        src = file_source(src)
    prepare_bd(src)
    r = subprocess.run(
        [FFPROBE, "-v", "error", "-print_format", "json", "-show_streams", "-show_format",
         *src["pre"], src["url"]],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=CREATE_NO_WINDOW,
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or "ffprobe error")
    data = json.loads(r.stdout or "{}")
    fmt = data.get("format", {})
    info = {"duration": src.get("duration") or _float(fmt.get("duration"), 0.0) or 0.0,
            "fps": None, "vcodec": None, "vstart": 0.0, "width": 0, "height": 0, "interlaced": False,
            "audio": [], "subs": 0,
            "size": src.get("size") or int(_float(fmt.get("size"), 0) or 0)}
    if not info["size"] and Path(src["path"]).is_file():
        info["size"] = Path(src["path"]).stat().st_size

    for s in data.get("streams", []):
        ctype = s.get("codec_type")
        tags = {k.lower(): v for k, v in (s.get("tags") or {}).items()}
        if ctype == "video" and info["vcodec"] is None \
                and not (s.get("disposition") or {}).get("attached_pic"):
            info["vcodec"] = s.get("codec_name")
            fr = s.get("r_frame_rate") or s.get("avg_frame_rate")
            if fr and fr not in ("0/0", "0/1"):
                info["fps"] = fr
            info["vstart"] = _float(s.get("start_time"), 0.0) or 0.0
            info["width"], info["height"] = int(s.get("width") or 0), int(s.get("height") or 0)
            info["interlaced"] = str(s.get("field_order") or "progressive") not in ("progressive", "unknown")
            if not info["duration"]:
                info["duration"] = _float(s.get("duration"), 0.0) or 0.0
        elif ctype == "audio":
            pid = None
            try:
                pid = int(str(s.get("id", "")), 16) if str(s.get("id", "")).startswith("0x") else None
            except ValueError:
                pid = None
            info["audio"].append({
                "a": len(info["audio"]),
                "codec": s.get("codec_name", "?"),
                "label": _codec_label(s),
                "channels": s.get("channels", 0),
                "lang": (tags.get("language") or "und").lower(),
                "title": tags.get("title", ""),
                "start": _float(s.get("start_time"), 0.0) or 0.0,
                "sr": int(_float(s.get("sample_rate"), 48000) or 48000),
                "layout": "" if str(s.get("channel_layout", "")).startswith("unknown")
                          else (s.get("channel_layout", "") or ""),
                "pid": pid,
            })
        elif ctype == "subtitle":
            info["subs"] += 1

    # languages of Blu-ray streams come from the playlist (m2ts files have none)
    bd = src.get("bd_audio") or []
    if bd:
        by_pid = {x["pid"]: x for x in bd if x.get("pid") is not None}
        for k, a in enumerate(info["audio"]):
            ref = by_pid.get(a["pid"]) if a["pid"] is not None else None
            if ref is None and a["pid"] is None and k < len(bd):
                ref = bd[k]
            if ref is not None and a["lang"] == "und":
                a["lang"] = ref["lang"]

    # missing channel layout in the container -> decode the first frames
    for a in info["audio"]:
        if not a["layout"]:
            a["layout"] = _frame_layout(src, a["a"])
        if not a["layout"]:
            guess = DEFAULT_LAYOUTS.get(int(a["channels"] or 0), "")
            if guess:
                a["layout"] = guess
                a["guessed"] = int(a["channels"] or 0) > 2   # mono/stereo are unambiguous
        a["names"] = channel_names(a["layout"], int(a["channels"] or 0))

    if info["vcodec"] is None:
        raise RuntimeError("No video stream found")
    if not info["audio"]:
        raise RuntimeError("No audio stream found")
    return info


def _frame_layout(src, a_index):
    try:
        r = subprocess.run(
            [FFPROBE, "-v", "error", "-select_streams", f"a:{a_index}",
             "-read_intervals", "%+#5", "-show_entries", "frame=channel_layout",
             "-of", "json", *src["pre"], src["url"]],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=CREATE_NO_WINDOW, timeout=30)
        for f in json.loads(r.stdout or "{}").get("frames", []):
            lay = f.get("channel_layout") or ""
            if lay and not lay.startswith("unknown"):
                return lay
    except Exception:
        pass
    return ""


def audio_label(a):
    lay = a.get("layout") or f"{a['channels']}ch"
    if a.get("guessed"):
        lay += "?"
    txt = f"#{a['a'] + 1} · {a['lang']} · {a.get('label') or a['codec']} · {lay}"
    if a["title"]:
        txt += f" · {a['title']}"
    return txt


def video_summary(info):
    v = (info.get("vcodec") or "?").upper().replace("H264", "H.264").replace("HEVC", "HEVC")
    res = f"{info['width']}×{info['height']}{'i' if info.get('interlaced') else ''}" if info.get("width") else ""
    fps = ""
    if info.get("fps"):
        try:
            n, d = info["fps"].split("/")
            fps = f"{float(n) / float(d):.3f}".rstrip("0").rstrip(".") + " fps"
        except (ValueError, ZeroDivisionError):
            fps = ""
    return " · ".join(x for x in (v, res, fps, fmt_time(info.get("duration")), fmt_size(info.get("size"))) if x)


def deint_scale(width, interlaced=True):
    """Filter for preview pictures: deinterlace if needed, square pixels, width."""
    f = "yadif=deint=interlaced," if interlaced else ""
    return f + f"scale=trunc(iw*sar/2)*2:ih,setsar=1,scale={width}:-2"


def grab_frame(src, t, width=480, timeout=25):
    """One video frame as JPEG bytes (or None)."""
    if not FFMPEG:
        return None
    cmd = [FFMPEG, "-v", "error", "-nostdin", *inp_at(src, max(0.0, t)), "-map", "0:v:0", "-frames:v", "1",
           "-vf", deint_scale(width), "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "4", "pipe:1"]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 and r.stdout else None


def collect_inputs(paths):
    """-> (video files, BDMV folders) for dropped / picked paths."""
    files, discs = [], []
    for p in paths:
        p = Path(p)
        if p.is_dir():
            found = find_bdmv(p)
            if found:
                discs += found
                continue
            files.extend(sorted((f for f in p.iterdir() if f.is_file() and f.suffix.lower() in VIDEO_EXTS),
                                key=lambda f: natural_key(f.name)))
        elif p.is_file() and p.suffix.lower() in (".mpls", ".bdmv"):
            discs += find_bdmv(p)
        elif p.is_file() and p.suffix.lower() in VIDEO_EXTS:
            files.append(p)
    return files, list(dict.fromkeys(discs))


# ----------------------------------------------------------------------------
# AI separation
# ----------------------------------------------------------------------------

def model_files(hq):
    return MODELS_HQ if hq else MODELS_FAST


def download_file(url, dst, on_progress=None, cancel_event=None):
    """Download to dst (via .part, so a broken download never looks complete)."""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": f"tfrog-{APP_NAME}/{APP_VERSION}"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise Cancelled()
            block = r.read(1 << 20)
            if not block:
                break
            f.write(block)
            done += len(block)
            if on_progress and total:
                on_progress(done / total)
    if total and tmp.stat().st_size != total:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("Download incomplete – check your internet connection.")
    os.replace(tmp, dst)


class Separator:
    """Loads the CDX23 models once and keeps them in memory."""

    def __init__(self):
        self.models = []
        self.hq = None
        self.device = "cpu"
        self.samplerate = 44100
        self.lock = threading.Lock()

    def unload(self):
        with self.lock:
            self.models = []
            self.hq = None

    def load(self, hq, log):
        with self.lock:
            if self.models and self.hq == hq:
                return
            import torch
            from demucs.states import load_model

            self.models = []
            if torch.cuda.is_available():
                try:
                    # quick test: older GPUs are "available" but have no kernels in current wheels
                    (torch.ones(8, device="cuda") * 2).sum().item()
                    torch.cuda.empty_cache()
                    self.device = "cuda"
                    log(f"GPU: {torch.cuda.get_device_name(0)}")
                except Exception as e:
                    self.device = "cpu"
                    log(f"WARNING: GPU not usable ({str(e).splitlines()[0][:120]}) – "
                        "falling back to the CPU (very slow).")
            else:
                self.device = "cpu"
                log("WARNING: No CUDA GPU found – separation runs on the CPU (very slow).")

            MODEL_DIR.mkdir(exist_ok=True)
            models = []
            for name in model_files(hq):
                path = MODEL_DIR / name
                if not path.is_file():
                    log(f"Downloading model (first use only): {name} …")
                    download_file(MODEL_URL + name, path)
                model = load_model(str(path))
                model.to(self.device)
                model.eval()
                models.append(model)
            self.models = models
            self.hq = hq
            self.samplerate = int(models[0].samplerate)
            log(f"Model loaded ({'high quality, 3 checkpoints' if hq else 'standard'}).")

    def separate(self, audio, on_progress, cancel_event):
        """audio: numpy (samples, 2) float32 -> dict stem -> numpy (samples, 2)"""
        import inspect
        import numpy as np
        import torch
        from demucs.apply import apply_model

        has_cb = "callback" in inspect.signature(apply_model).parameters
        mix = torch.from_numpy(np.ascontiguousarray(audio.T)).unsqueeze(0).float()
        n_models = len(self.models)
        acc = None
        for mi, model in enumerate(self.models):
            if cancel_event.is_set():
                raise Cancelled()
            sr = model.samplerate
            seg_len = int(sr * float(model.segment))
            stride = max(1, int((1 - OVERLAP) * seg_len))
            total = max(1, math.ceil((mix.shape[-1] + 0.25 * sr) / stride))
            done = [0]

            def cb(d, mi=mi, total=total, done=done):
                if cancel_event.is_set():
                    raise Cancelled()
                if d.get("state") == "end":
                    done[0] += 1
                    on_progress((mi + min(1.0, done[0] / total)) / n_models)

            kwargs = dict(shifts=1, overlap=OVERLAP, split=True, device=self.device)
            if has_cb:
                kwargs["callback"] = cb   # progress + cancel (demucs >= 4.1)
            with torch.no_grad():
                out = apply_model(model, mix, **kwargs)[0]
            on_progress((mi + 1) / n_models)
            out = out.cpu().numpy()
            if acc is None:
                acc = out
            else:
                acc += out
            del out
            if self.device == "cuda":
                torch.cuda.empty_cache()
        if n_models > 1:
            acc /= n_models
        return {name: acc[idx].T for name, idx in STEM_INDEX.items()}

    def separate_file(self, src_wav, targets, on_progress, cancel_event):
        """Separates a WAV in pieces (CHUNK_SEC, with context + crossfade) and streams the stems
        into WAV files -> memory use stays the same for a 20-minute episode and a 3-hour movie.
        targets: {stem: output path}"""
        import numpy as np
        import soundfile as sf

        with sf.SoundFile(str(src_wav)) as f:
            sr, total = f.samplerate, f.frames
            chunk, pad, xf = int(CHUNK_SEC * sr), int(PAD_SEC * sr), int(XFADE_SEC * sr)
            n = max(1, math.ceil(total / chunk))
            fmt = "RF64" if total * 8 > 3.8e9 else "WAV"
            outs = {s: sf.SoundFile(str(p), "w", sr, 2, subtype="FLOAT", format=fmt) for s, p in targets.items()}
            try:
                tail = None
                for k in range(n):
                    if cancel_event.is_set():
                        raise Cancelled()
                    c0, c1 = k * chunk, min(total, (k + 1) * chunk)
                    r0, r1 = max(0, c0 - pad), min(total, c1 + pad)
                    f.seek(r0)
                    data = f.read(r1 - r0, dtype="float32", always_2d=True)
                    if data.shape[1] == 1:
                        data = np.repeat(data, 2, axis=1)
                    elif data.shape[1] > 2:
                        data = data[:, :2]
                    res = self.separate(data, lambda x, k=k: on_progress((k + x) / n), cancel_event)
                    nxt = {}
                    for s in targets:
                        y = res[s]
                        core = np.array(y[c0 - r0:c1 - r0], dtype=np.float32)
                        if tail is not None:
                            m = min(xf, len(core), len(tail[s]))
                            if m > 0:
                                w = np.linspace(0.0, 1.0, m, dtype=np.float32)[:, None]
                                core[:m] = tail[s][:m] * (1 - w) + core[:m] * w
                        outs[s].write(core)
                        nxt[s] = np.array(y[c1 - r0:c1 - r0 + xf], dtype=np.float32)
                    tail = nxt if c1 < total else None
                    del res, data
                    on_progress((k + 1) / n)
            finally:
                for o in outs.values():
                    o.close()
        return sr


def mix_wavs(paths, out, log=None):
    """Adds WAV files block by block (two passes: peak, then write) -> no clipping, little memory."""
    import numpy as np
    import soundfile as sf

    files = [sf.SoundFile(str(p)) for p in paths]
    try:
        sr = files[0].samplerate
        n = min(f.frames for f in files)
        block = sr * 30
        peak = 0.0
        for pos in range(0, n, block):
            m = sum(f.read(min(block, n - pos), dtype="float32", always_2d=True) for f in files)
            if m.size:
                peak = max(peak, float(np.max(np.abs(m))))
        gain = 0.999 / peak if peak > 0.999 else 1.0
        if gain < 1.0 and log:
            log(f"  Level lowered by {-20 * math.log10(gain):.1f} dB (avoided clipping)")
        for f in files:
            f.seek(0)
        fmt = "RF64" if n * 8 > 3.8e9 else "WAV"
        with sf.SoundFile(str(out), "w", sr, 2, subtype="FLOAT", format=fmt) as o:
            for pos in range(0, n, block):
                m = sum(f.read(min(block, n - pos), dtype="float32", always_2d=True) for f in files)
                o.write(m * gain if gain < 1.0 else m)
    finally:
        for f in files:
            f.close()
    return out


def ai_missing():
    missing = [m for m in ("torch", "demucs", "numpy", "soundfile") if importlib.util.find_spec(m) is None]
    if not TORCH_OK and "torch" not in missing:
        missing.append("torch (import failed)")
    return missing


def video_mode_for(mode, info):
    """Copy only works if the codec can go into a MOV as it is."""
    if mode == "copy" and (info.get("vcodec") or "") not in COPY_OK:
        return "prores2", f"{(info.get('vcodec') or '?').upper()} can't be copied into a MOV – using ProRes 422"
    return mode, ""


# ----------------------------------------------------------------------------
# Output formats (container, video, audio) - Format card (presets) and the Advanced tab
# ----------------------------------------------------------------------------

CONTAINERS = [("mov", "MOV"), ("mp4", "MP4"), ("mkv", "MKV")]
MUXER = {"mov": "mov", "mp4": "mp4", "mkv": "matroska"}
VCODECS = [("copy", "Copy (no re-encode)"), ("h264", "H.264"), ("hevc", "H.265 (HEVC)"),
           ("prores0", "ProRes 422 Proxy"), ("prores1", "ProRes 422 LT"), ("prores2", "ProRes 422"),
           ("prores3", "ProRes 422 HQ"), ("dnxhr_lb", "DNxHR LB"), ("dnxhr_sq", "DNxHR SQ"),
           ("dnxhr_hq", "DNxHR HQ"), ("dnxhr_hqx", "DNxHR HQX (10-bit)")]
VCODEC_LABEL = dict(VCODECS)
ACODECS = [("pcm16", "PCM 16-bit (WAV quality)"), ("pcm24", "PCM 24-bit"), ("aac", "AAC"), ("flac", "FLAC (lossless)"),
           ("alac", "ALAC (Apple lossless)"), ("opus", "Opus")]
ACODEC_SHORT = {"pcm16": "PCM 16-bit", "pcm24": "PCM 24-bit", "aac": "AAC", "flac": "FLAC", "alac": "ALAC",
                "opus": "Opus"}
_ALL_V = {k for k, _ in VCODECS}
CONTAINER_V = {"mov": _ALL_V, "mp4": {"copy", "h264", "hevc"}, "mkv": _ALL_V}
CONTAINER_A = {"mov": {"pcm16", "pcm24", "aac", "alac"}, "mp4": {"aac", "alac", "flac", "opus"},
               "mkv": {"pcm16", "pcm24", "aac", "flac", "opus"}}
COPY_IN = {"mov": COPY_OK, "mp4": {"h264", "hevc", "av1", "mpeg4"}, "mkv": None}   # None = anything
SPEEDS = [("veryfast", "Very fast"), ("faster", "Faster"), ("fast", "Fast"), ("medium", "Medium"),
          ("slow", "Slow (smaller)"), ("slower", "Slower")]
NVENC_PRESET = {"veryfast": "p2", "faster": "p3", "fast": "p4", "medium": "p5", "slow": "p6", "slower": "p7"}
HEIGHTS = [(0, "Original"), (2160, "2160p (4K)"), (1440, "1440p"), (1080, "1080p"), (720, "720p"), (576, "576p"),
           (480, "480p")]
FPS_LIST = [("", "Original"), ("24000/1001", "23.976"), ("24", "24"), ("25", "25"), ("30000/1001", "29.97"),
            ("30", "30"), ("50", "50"), ("60000/1001", "59.94"), ("60", "60")]
KEYFRAMES = [("auto", "Encoder default"), ("scene", "At scene cuts (AMVerge)"), ("1s", "Every second"),
             ("intra", "Every frame")]
LOUDNESS = [(0, "Off"), (-14, "−14 LUFS (YouTube, social)"), (-16, "−16 LUFS"), (-23, "−23 LUFS (broadcast)")]
ABITRATES = [128, 160, 192, 256, 320]

DEFAULT_FORMAT = dict(container="mov", vcodec="copy", encoder="cpu", qmode="crf", crf=18, bitrate=12.0,
                      speed="medium", height=0, fps="", deint="auto", keyframes="auto", depth=8,
                      acodec="pcm16", abitrate=256, samplerate=48000, channels=2, loudness=0,
                      chapters=False, subs=False, wav=False)

FORMAT_PRESETS = [
    ("edit", "Editing · MOV · original video", {}),
    ("prores_lt", "Editing · MOV · ProRes 422 LT", dict(vcodec="prores1")),
    ("prores", "Editing · MOV · ProRes 422", dict(vcodec="prores2")),
    ("prores_hq", "Editing · MOV · ProRes 422 HQ", dict(vcodec="prores3")),
    ("mp4", "Small · MP4 · H.264", dict(container="mp4", vcodec="h264", crf=20, acodec="aac", abitrate=256)),
    ("mp4_hevc", "Smaller · MP4 · H.265", dict(container="mp4", vcodec="hevc", crf=22, depth=10, acodec="aac",
                                               abitrate=192)),
    ("amverge", "AMVerge · MP4 · H.264, keyframes at scene cuts",
     dict(container="mp4", vcodec="h264", crf=16, keyframes="scene", acodec="aac", abitrate=320)),
]
PRESET_HELP = {
    "edit": "Picture copied 1:1 (no quality loss, fast), audio as PCM – the classic for Premiere / After Effects.",
    "prores_lt": "Smooth to edit, big files (~ 40 GB per hour at 1080p).",
    "prores": "Smooth to edit, bigger files (~ 60 GB per hour at 1080p).",
    "prores_hq": "Highest ProRes quality, very big files (~ 90 GB per hour at 1080p).",
    "mp4": "Small files for watching, sharing or keeping – H.264 plays everywhere.",
    "mp4_hevc": "About half the size of H.264 at the same quality; slower to encode, heavier to edit.",
    "amverge": "For AMVerge's keyframe scene detection: every scene cut becomes a keyframe, so AMVerge splits "
               "the video at the real cuts (fast, no AI needed there).",
    "custom": "Your own settings from the Advanced tab.",
}
CUSTOM_PRESET = "custom"


def preset_format(key):
    for k, _, over in FORMAT_PRESETS:
        if k == key:
            return dict(DEFAULT_FORMAT, **over)
    return dict(DEFAULT_FORMAT)


def normalize_format(f):
    """Fills missing keys, fixes values that don't fit together (e.g. PCM in MP4)."""
    out = dict(DEFAULT_FORMAT)
    if isinstance(f, dict):
        for k in out:
            if k in f and f[k] is not None:
                try:
                    out[k] = type(DEFAULT_FORMAT[k])(f[k]) if not isinstance(DEFAULT_FORMAT[k], bool) \
                        else (f[k] in (True, "true", "1", 1))
                except (TypeError, ValueError):
                    pass
    if out["container"] not in MUXER:
        out["container"] = "mov"
    if out["vcodec"] not in CONTAINER_V[out["container"]]:
        out["vcodec"] = "h264" if out["container"] == "mp4" else "copy"
    if out["acodec"] not in CONTAINER_A[out["container"]]:
        out["acodec"] = "aac" if out["container"] == "mp4" else "pcm16"
    if out["encoder"] not in ("cpu", "nvenc"):
        out["encoder"] = "cpu"
    if out["vcodec"] not in ("h264", "hevc"):
        out["encoder"] = "cpu"
    if out["depth"] not in (8, 10):
        out["depth"] = 8
    if out["vcodec"] == "h264" and out["encoder"] == "nvenc":
        out["depth"] = 8                  # NVENC has no 10-bit H.264
    out["crf"] = max(0, min(51, int(out["crf"])))
    out["bitrate"] = max(0.5, min(400.0, float(out["bitrate"])))
    if out["speed"] not in dict(SPEEDS):
        out["speed"] = "medium"
    if out["keyframes"] not in dict(KEYFRAMES):
        out["keyframes"] = "auto"
    if out["deint"] not in ("auto", "off"):
        out["deint"] = "auto"
    if out["fps"] not in dict(FPS_LIST):
        out["fps"] = ""
    if out["height"] not in dict(HEIGHTS):
        out["height"] = 0
    if out["samplerate"] not in (0, 44100, 48000):
        out["samplerate"] = 48000
    if out["channels"] not in (0, 1, 2):
        out["channels"] = 2
    if out["loudness"] not in dict(LOUDNESS):
        out["loudness"] = 0
    if out["container"] != "mkv":
        out["subs"] = False
    return out


def match_preset(f):
    f = normalize_format(f)
    for k, _, _ in FORMAT_PRESETS:
        if normalize_format(preset_format(k)) == f:
            return k
    return CUSTOM_PRESET


def fps_float(fr, default=24.0):
    try:
        if not fr:
            return default
        if "/" in str(fr):
            a, b = str(fr).split("/", 1)
            return float(a) / float(b) if float(b) else default
        return float(fr)
    except (TypeError, ValueError):
        return default


def is_reencode(f):
    return f["vcodec"] != "copy"


def format_summary(f):
    f = normalize_format(f)
    v = VCODEC_LABEL[f["vcodec"]].replace(" (no re-encode)", " video").replace(" (HEVC)", "")
    if f["vcodec"] in ("h264", "hevc"):
        q = f"CRF {f['crf']}" if f["qmode"] == "crf" else f"{f['bitrate']:g} Mbit/s"
        v += f" {q}" + (" · NVIDIA" if f["encoder"] == "nvenc" else "") + (" · 10-bit" if f["depth"] == 10 else "")
    if is_reencode(f) and f["height"]:
        v += f" · {f['height']}p"
    if is_reencode(f) and f["fps"]:
        v += f" · {dict(FPS_LIST)[f['fps']]} fps"
    if is_reencode(f) and f["keyframes"] != "auto" and f["vcodec"] in ("h264", "hevc"):
        v += " · " + {"scene": "keyframes at cuts", "1s": "keyframe every second", "intra": "all keyframes"}[f["keyframes"]]
    a = ACODEC_SHORT[f["acodec"]]
    if f["acodec"] in ("aac", "opus"):
        a += f" {f['abitrate']} kbps"
    sr = {0: "orig. rate", 44100: "44.1 kHz", 48000: "48 kHz"}[f["samplerate"]]
    ch = {0: "orig. channels", 1: "mono", 2: "stereo"}[f["channels"]]
    extra = [x for x, on in (("chapters", f["chapters"]), ("subtitles", f["subs"]), ("+ WAV", f["wav"])) if on]
    if f["loudness"]:
        extra.insert(0, f"{f['loudness']} LUFS")
    return f"{f['container'].upper()} · {v} · {a} · {sr} {ch}" + ("  ·  " + ", ".join(extra) if extra else "")


def copy_possible(f, info):
    ok = COPY_IN[f["container"]]
    return ok is None or (info.get("vcodec") or "") in ok


MAX_CUTS = 3200     # keeps the command line short enough for Windows (~ 9 characters per cut)


def detect_scene_cuts(src, duration, on_progress=None, cancel_event=None, threshold=0.3):
    """Times (s, source timeline) where the picture changes a lot - scene cuts. Decodes the whole video once
    (small, so it's quick)."""
    cuts = []

    def line(text):
        m = re.search(r"pts_time:\s*([0-9]+(?:\.[0-9]+)?)", text)
        if m:
            cuts.append(float(m.group(1)))
    run_ffmpeg([*inp(src), "-map", "0:v:0", "-an", "-sn", "-dn",
                "-vf", f"scale=320:-2,select='gt(scene,{threshold})',metadata=print", "-f", "null", "-"],
               duration, on_progress, cancel_event, loglevel="info", on_line=line)
    return sorted(set(round(c, 3) for c in cuts))


def thin_cuts(cuts, limit=MAX_CUTS):
    """Fewer cuts if there are too many: drops the ones closest to the one before."""
    gap = 0.25
    while len(cuts) > limit and gap < 30:
        out, last = [], -1e9
        for c in cuts:
            if c - last >= gap:
                out.append(c)
                last = c
        cuts = out
        gap *= 1.6
    return cuts[:limit]


def video_args(f, info, encoder_ok=has_encoder, cuts=None):
    """-> (ffmpeg args for the picture, note for the log). Copy that can't work falls back to a re-encode.
    cuts: scene cut times on the output timeline - get a keyframe each (keyframes 'At scene cuts')."""
    f = dict(f)
    note = ""
    if f["vcodec"] == "copy":
        if copy_possible(f, info):
            return ["-c:v", "copy"] + (["-tag:v", "hvc1"] if info.get("vcodec") == "hevc"
                                       and f["container"] in ("mov", "mp4") else []), ""
        alt = "prores2" if f["container"] == "mov" else "h264"
        note = (f"{(info.get('vcodec') or '?').upper()} can't be copied into {f['container'].upper()} – "
                f"using {VCODEC_LABEL[alt]}")
        f["vcodec"] = alt
        if alt == "h264":
            f["crf"] = min(f["crf"], 18)
    vc = f["vcodec"]
    fps = fps_float(f["fps"] or info.get("fps"))
    vf = []
    if f["deint"] == "auto" and info.get("interlaced"):
        vf.append("bwdif=mode=send_frame:deint=interlaced")
    if f["height"] and int(info.get("height") or 0) != f["height"]:
        vf.append(f"scale=-2:{f['height']}:flags=lanczos")
    if f["fps"]:
        vf.append(f"fps={f['fps']}")
    args = []
    if vf:
        args += ["-vf", ",".join(vf)]
    if not f["fps"] and info.get("fps"):
        args += ["-r", info["fps"]]           # constant frame rate for editing programs
    if vc.startswith("prores"):
        return args + ["-c:v", "prores_ks", "-profile:v", vc[-1], "-pix_fmt", "yuv422p10le", "-vendor", "apl0"], note
    if vc.startswith("dnxhr"):
        return args + ["-c:v", "dnxhd", "-profile:v", vc, "-pix_fmt",
                       "yuv422p10le" if vc == "dnxhr_hqx" else "yuv422p"], note
    key = round(fps * 10)
    one = max(1, round(fps))
    nvenc = f["encoder"] == "nvenc" and encoder_ok(f"{vc}_nvenc")
    if f["encoder"] == "nvenc" and not nvenc:
        note = (note + " · " if note else "") + "NVIDIA encoder not available – using the CPU"
    ten = f["depth"] == 10 and not (vc == "h264" and nvenc)
    if nvenc:
        args += ["-c:v", f"{vc}_nvenc", "-preset", NVENC_PRESET[f["speed"]]]
        if f["qmode"] == "crf":
            args += ["-rc", "vbr", "-cq", str(f["crf"]), "-b:v", "0"]
        else:
            br = f["bitrate"]
            args += ["-rc", "vbr", "-b:v", f"{br:g}M", "-maxrate", f"{br * 1.5:g}M", "-bufsize", f"{br * 2:g}M"]
        args += ["-pix_fmt", "p010le" if ten else "yuv420p"]
        if vc == "hevc" and ten:
            args += ["-profile:v", "main10"]
        kf = f["keyframes"]
        if kf == "scene":
            args += ["-g", str(key), "-rc-lookahead", "20", "-no-scenecut", "0", "-forced-idr", "1"]
            if cuts:
                args += ["-force_key_frames", ",".join(f"{t:.3f}" for t in cuts)]
        elif kf == "1s":
            args += ["-g", str(one), "-no-scenecut", "1"]
        elif kf == "intra":
            args += ["-g", "1"]
    else:
        lib = "libx264" if vc == "h264" else "libx265"
        args += ["-c:v", lib, "-preset", f["speed"]]
        if f["qmode"] == "crf":
            args += ["-crf", str(f["crf"])]
        else:
            br = f["bitrate"]
            args += ["-b:v", f"{br:g}M", "-maxrate", f"{br * 1.5:g}M", "-bufsize", f"{br * 2:g}M"]
        args += ["-pix_fmt", "yuv420p10le" if ten else "yuv420p"]
        params = {"auto": [], "scene": [f"keyint={key}", "min-keyint=1", "scenecut=40"],
                  "1s": [f"keyint={one}", f"min-keyint={one}", "scenecut=0"], "intra": ["keyint=1"]}[f["keyframes"]]
        if lib == "libx265":
            params = ["log-level=error"] + params
            if f["keyframes"] == "scene":
                params.append("open-gop=0")
        if params:
            args += [f"-{lib[3:]}-params", ":".join(params)]
        if f["keyframes"] == "scene" and cuts:
            args += ["-force_key_frames", ",".join(f"{t:.3f}" for t in cuts), "-forced-idr", "1"]
    if vc == "hevc" and f["container"] in ("mov", "mp4"):
        args += ["-tag:v", "hvc1"]            # so Apple / Premiere read it
    return args, note


def audio_codec_args(f):
    ac = f["acodec"]
    if ac == "pcm16":
        return ["-c:a", "pcm_s16le"]
    if ac == "pcm24":
        return ["-c:a", "pcm_s24le"]
    if ac == "aac":
        return ["-c:a", "aac", "-b:a", f"{int(f['abitrate'])}k"]
    if ac == "flac":
        return ["-c:a", "flac"]
    if ac == "alac":
        return ["-c:a", "alac"]
    if ac == "opus":
        return ["-c:a", "libopus", "-b:a", f"{int(f['abitrate'])}k"]
    return ["-c:a", "pcm_s16le"]


def loudness_filter(f):
    return f"loudnorm=I={int(f['loudness'])}:TP=-1.5:LRA=11" if f.get("loudness") else ""


def out_samplerate(f, track_sr):
    if f["acodec"] == "opus":
        return 48000                          # Opus only knows 48 kHz
    return f["samplerate"] or int(track_sr or 48000)


# ----------------------------------------------------------------------------
# Export worker
# ----------------------------------------------------------------------------

class ProbeThread(QtCore.QThread):
    result = Signal(str, object, str)   # key, info|None, error
    done = Signal(object)

    def __init__(self, sources, parent=None):
        super().__init__(parent)
        self.sources = list(sources)

    def run(self):
        for src in self.sources:
            try:
                self.result.emit(src["key"], probe(src), "")
            except Exception as e:
                self.result.emit(src["key"], None, str(e))
        self.done.emit(self)


class Worker(QtCore.QThread):
    sig_log = Signal(str)
    sig_status = Signal(int, str, str)
    sig_file_progress = Signal(float)
    sig_overall = Signal(float)
    sig_done = Signal(int, int, int, bool)

    def __init__(self, jobs, opts, separator, parent=None):
        super().__init__(parent)
        self.jobs = jobs
        self.opts = opts
        self.separator = separator
        self.cancel_event = threading.Event()
        self._i = 0
        self._n = max(1, len(jobs))
        self._last_emit = 0.0

    def cancel(self):
        self.cancel_event.set()

    def prog(self, frac, force=False):
        now = time.monotonic()
        if not force and now - self._last_emit < 0.1:
            return
        self._last_emit = now
        frac = max(0.0, min(1.0, frac))
        self.sig_file_progress.emit(frac)
        self.sig_overall.emit((self._i + frac) / self._n)

    def log(self, text):
        self.sig_log.emit(text)

    def run(self):
        ok = skipped = failed = 0
        cancelled = False
        for i, job in enumerate(self.jobs):
            if self.cancel_event.is_set():
                cancelled = True
                break
            self._i = i
            self.prog(0.0, force=True)
            row = job["row"]
            t0 = time.monotonic()
            workdir = Path(self.opts["out_dir"]) / ".rawprep_tmp" / f"job_{i:03d}"
            try:
                res = self.process(job, workdir)
                if res == "skipped":
                    skipped += 1
                    self.sig_status.emit(row, "Skipped", "muted")
                else:
                    ok += 1
                    self.sig_status.emit(row, "Done", "ok")
                    self.log(f"  ✓ {job['out_name']}  ({fmt_time(time.monotonic() - t0)})")
            except Cancelled:
                cancelled = True
                self.sig_status.emit(row, "Cancelled", "warn")
                self.log("Cancelled.")
                break
            except Exception as e:
                failed += 1
                self.sig_status.emit(row, "Error", "err")
                self.log(f"  ✗ ERROR in {job['name']}: {e}")
                write_log_file(f"Error in {job['src']['key']}\n{traceback.format_exc()}")
            finally:
                shutil.rmtree(workdir, ignore_errors=True)
                try:
                    workdir.parent.rmdir()
                except OSError:
                    pass
            self.prog(1.0, force=True)
        self.sig_done.emit(ok, skipped, failed, cancelled)

    def process(self, job, workdir):
        """One file: every audio track of job['tracks'] (original or AI stems of a source track + channels)."""
        o = self.opts
        row = job["row"]
        info = job["info"]
        out_path = Path(o["out_dir"]) / job["out_name"]

        if out_path.exists() and o["skip_existing"]:
            self.log(f"• {job['name']} → already exists, skipped")
            return "skipped"

        out_path.parent.mkdir(parents=True, exist_ok=True)
        workdir.mkdir(parents=True, exist_ok=True)
        fmt = o["fmt"]
        loud = loudness_filter(fmt)
        self.log(f"▶ {job['name']}  ·  {len(job['tracks'])} audio track(s)")

        # AI: one separation per source track + channel choice, shared by all tracks that use it
        groups = {}
        for t in job["tracks"]:
            if t["content"] != "orig":
                g = groups.setdefault((t["audio"], tuple(t["channels"])), {"t": t, "stems": set()})
                g["stems"] |= set(t["content"].split("+"))
        stems_of = {}
        n = len(groups)
        for k, (gkey, g) in enumerate(groups.items()):
            t = g["t"]
            sub = dict(job, audio=t["audio"], ch_names=t["ch_names"], channels=t["channels"], all_ch=t["all_ch"])
            afilter = None if t["all_ch"] else pan_filter(t["ch_names"], t["channels"])
            chdesc = "" if t["all_ch"] else ch_tag(t["ch_names"], t["channels"])
            if n > 1:
                self.log(f"  AI {k + 1}/{n}: track #{t['audio'] + 1}" + (f" · channels {chdesc}" if chdesc else ""))
            stems_of[gkey] = self.get_stems(sub, [x for x, _ in STEMS if x in g["stems"]], workdir, afilter, chdesc,
                                            lo=0.85 * k / n, hi=0.85 * (k + 1) / n)
        # several AI tracks of one separation (e.g. the 3 stems) are meant to be mixed -> they keep their levels
        ai_count = {}
        for t in job["tracks"]:
            if t["content"] != "orig":
                key = (t["audio"], tuple(t["channels"]))
                ai_count[key] = ai_count.get(key, 0) + 1
        if loud and any(c > 1 for c in ai_count.values()):
            self.log("  Loudness: not used for AI tracks of the same source (they keep their levels for mixing)")
        langs = {info["audio"][t["audio"]]["lang"] for t in job["tracks"]}

        tracks = []
        for k, t in enumerate(job["tracks"]):
            a = info["audio"][t["audio"]]
            chdesc = "" if t["all_ch"] else ch_tag(t["ch_names"], t["channels"])
            parts = t["content"].split("+")
            name = "Original" if t["content"] == "orig" else " + ".join(STEM_LABEL[x] for x, _ in STEMS if x in parts)
            twin = sum(1 for x in info["audio"] if x["lang"] == a["lang"]) > 1
            src_name = f" – {a['title']}" if a.get("title") else (f" #{t['audio'] + 1}" if twin and len(
                {x["audio"] for x in job["tracks"] if info["audio"][x["audio"]]["lang"] == a["lang"]}) > 1 else "")
            title = ((f"{LANG_NAMES.get(a['lang'], a['lang'])} · " if len(langs) > 1 else "") + name
                     + (f" ({chdesc})" if chdesc else "") + src_name)
            if t["content"] == "orig":
                pan = None if t["all_ch"] else pan_filter(t["ch_names"], t["channels"])
                ch = fmt["channels"] or (None if t["all_ch"] else 2)
                tracks.append({"src": "map", "val": f"0:a:{t['audio']}", "title": title, "lang": a["lang"], "ch": ch,
                               "filter": join_filters(align_filter(a, info["vstart"]), pan, loud)})
            else:
                key = (t["audio"], tuple(t["channels"]))
                paths = stems_of[key]
                want = [x for x, _ in STEMS if x in parts]
                if len(want) == 1:
                    wav = paths[want[0]]
                else:
                    self.sig_status.emit(row, "Mixing …", "run")
                    wav = mix_wavs([paths[x] for x in want], workdir / f"mix_{k}.wav", self.log)
                tracks.append({"src": "file", "val": wav, "title": title, "lang": a["lang"],
                               "ch": fmt["channels"] or 2, "filter": loud if ai_count[key] == 1 else None})
            self.log(f"  {track_num(k)} {title}  [#{t['audio'] + 1} {audio_label(a)}]")
        self.sig_status.emit(row, f"Exporting {fmt['container'].upper()} …", "run")
        self.mux(job, tracks, out_path, base=0.85 if groups else 0.0)
        if fmt["wav"]:
            self.write_wavs(job, tracks, out_path)
        return "ok"

    def get_stems(self, job, needed, workdir, afilter=None, chdesc="", lo=0.0, hi=0.85):
        o = self.opts
        row = job["row"]
        info = job["info"]
        src = job["src"]
        a = job["audio"]
        cache = (Path(o["out_dir"]) / "_stems" /
                 safe_filename(f"{src['stem']}__v2_a{a + 1}{('_ch-' + chdesc) if chdesc else ''}"
                               f"{'_hq' if o['hq'] else ''}"))
        cached = {s: cache / f"{s}.wav" for s in ("dialog", "effect", "music")}
        if all(cached[s].is_file() for s in needed):
            self.log("  Stems from cache (_stems)")
            self.prog(hi, force=True)
            return cached

        self.sig_status.emit(row, "Loading model …", "run")
        self.separator.load(o["hq"], self.log)
        sr = self.separator.samplerate

        self.sig_status.emit(row, "Extracting audio …", "run")
        src_wav = workdir / "source.wav"
        align = align_filter(info["audio"][a], info["vstart"])
        chan_args = (["-af", join_filters(align, afilter)] if afilter else ["-af", align, "-ac", "2"])
        run_ffmpeg([*inp(src), "-map", f"0:a:{a}", "-vn", *chan_args, "-ar", sr,
                    "-c:a", "pcm_f32le", "-rf64", "auto", src_wav],
                   info["duration"], lambda f: self.prog(lo + (hi - lo) * 0.06 * f), self.cancel_event)

        self.sig_status.emit(row, "Separating stems (AI) …", "run")
        target = cache if o["keep_stems"] else workdir
        target.mkdir(parents=True, exist_ok=True)
        to_write = ("dialog", "effect", "music") if o["keep_stems"] else tuple(needed)
        parts = {s: target / f"{s}.part.wav" for s in to_write}
        t0 = time.monotonic()
        try:
            self.separator.separate_file(src_wav, parts, lambda f: self.prog(lo + (hi - lo) * (0.06 + 0.94 * f)), self.cancel_event)
        except BaseException:
            for p in parts.values():
                p.unlink(missing_ok=True)
            raise
        finally:
            src_wav.unlink(missing_ok=True)
        paths = {}
        for s, p in parts.items():
            final = target / f"{s}.wav"
            os.replace(p, final)
            paths[s] = final
        self.log(f"  Separation: {fmt_time(time.monotonic() - t0)}")
        self.prog(hi, force=True)
        return paths

    def mux(self, job, tracks, out_path, base=0.85):
        """tracks: [{'src': 'map' | 'file', 'val': '0:a:N' | wav path, 'filter', 'title', 'lang', 'ch'}]"""
        o = self.opts
        info = job["info"]
        src = job["src"]
        # first video frame -> 0. The audio is already aligned to it (align_filter).
        args = []
        if abs(info["vstart"]) > 0.0005:
            args += ["-itsoffset", f"{-info['vstart']:.6f}"]
        args += inp(src)
        files = [t["val"] for t in tracks if t["src"] == "file"]
        for p in files:
            args += ["-i", p]
        args += ["-map", "0:v:0"]
        for t in tracks:
            args += ["-map", t["val"] if t["src"] == "map" else f"{files.index(t['val']) + 1}:a:0"]

        fmt = o["fmt"]
        cuts = None
        if fmt["keyframes"] == "scene" and (fmt["vcodec"] in ("h264", "hevc")
                                            or (fmt["vcodec"] == "copy" and not copy_possible(fmt, info))):
            self.sig_status.emit(job["row"], "Finding scene cuts …", "run")
            span = (1 - base) * 0.3
            found = detect_scene_cuts(src, info["duration"], lambda f: self.prog(base + span * f), self.cancel_event)
            half = 0.5 / fps_float(info.get("fps"))     # a keyframe goes on the first frame at / after the time
            cuts = thin_cuts([round(c - info["vstart"] - half, 3) for c in found if c - info["vstart"] > 0.1])
            self.log(f"  Scene cuts: {len(found)} found" + (f", {len(cuts)} used" if len(cuts) != len(found) else "")
                     + " – each gets a keyframe")
            base += span
            self.sig_status.emit(job["row"], f"Exporting {fmt['container'].upper()} …", "run")
        vargs, note = video_args(fmt, info, cuts=cuts)
        if note:
            self.log(f"  {note}")
        nvenc = any(str(x).endswith("_nvenc") for x in vargs)
        vpos = len(args)
        args += vargs
        track_sr = info["audio"][job["tracks"][0]["audio"]]["sr"]
        args += audio_codec_args(fmt) + ["-ar", out_samplerate(fmt, track_sr)]
        for k, t in enumerate(tracks):
            if t.get("filter"):
                args += [f"-filter:a:{k}", t["filter"]]
            if t.get("ch"):
                args += [f"-ac:a:{k}", t["ch"]]
            # MOV stores track names as handler_name, MKV / MP4 as title
            args += [f"-metadata:s:a:{k}", f"handler_name={t['title']}", f"-metadata:s:a:{k}", f"title={t['title']}",
                     f"-metadata:s:a:{k}", f"language={t['lang']}"]
        if fmt["subs"] and fmt["container"] == "mkv":
            args += ["-map", "0:s?", "-c:s", "copy"]
        ext = fmt["container"]
        tmp_out = out_path.with_name(out_path.stem + ".part." + ext)
        args += ["-map_metadata", "-1", "-map_chapters", "0" if fmt["chapters"] else "-1"]
        if ext in ("mov", "mp4"):
            args += ["-movflags", "+faststart"]
        args += ["-f", MUXER[ext], tmp_out]
        try:
            try:
                run_ffmpeg(args, info["duration"], lambda f: self.prog(base + (1 - base) * f), self.cancel_event)
            except Cancelled:
                raise
            except Exception as e:
                if not nvenc:
                    raise
                self.log(f"  NVIDIA encoder failed ({str(e).splitlines()[0][:120]}) – trying again on the CPU")
                cpu = dict(fmt, encoder="cpu")
                args = args[:vpos] + video_args(cpu, info, cuts=cuts)[0] + args[vpos + len(vargs):]
                run_ffmpeg(args, info["duration"], lambda f: self.prog(base + (1 - base) * f), self.cancel_event)
            os.replace(tmp_out, out_path)
        finally:
            if tmp_out.exists():
                try:
                    tmp_out.unlink()
                except OSError:
                    pass

    def write_wavs(self, job, tracks, out_path):
        """The audio tracks as WAV files next to the video (Advanced -> Extras)."""
        fmt = self.opts["fmt"]
        info = job["info"]
        sr = out_samplerate(dict(fmt, acodec="pcm16"), info["audio"][job["tracks"][0]["audio"]]["sr"])
        codec = "pcm_s24le" if fmt["acodec"] == "pcm24" else "pcm_s16le"
        used = set()
        for t in tracks:
            suffix = f"_{safe_filename(t['title'])}" if len(tracks) > 1 else ""
            name = out_path.stem + suffix
            while name.lower() in used:
                name += "_2"
            used.add(name.lower())
            dst = out_path.with_name(name + ".wav")
            if t["src"] == "map":
                args = [*inp(job["src"]), "-map", t["val"]]
            else:
                args = ["-i", t["val"], "-map", "0:a:0"]
            if t.get("filter"):
                args += ["-af", t["filter"]]
            args += ["-vn", "-c:a", codec, "-ar", sr]
            if t.get("ch"):
                args += ["-ac", t["ch"]]
            args += ["-rf64", "auto", dst]
            run_ffmpeg(args, info["duration"], None, self.cancel_event)
            self.log(f"  + {dst.name}")


# ----------------------------------------------------------------------------
# Preview rendering
# ----------------------------------------------------------------------------

class PreviewThread(QtCore.QThread):
    """Renders a short clip: one channel solo, the selected channels, or the export result
    (incl. AI). The result also carries the original as a 2nd audio track for A/B."""
    ready = Signal(int, str, str, bool, bool)   # req, file, description, with video, A/B
    failed = Signal(int, str)
    progress = Signal(int, str, float)          # req, text, fraction (-1 = unknown)
    log = Signal(str)
    done = Signal(object)

    def __init__(self, req, job, start, length, mode, solo_idx, opts, separator, out_base,
                 with_video, parent=None):
        super().__init__(parent)
        self.req, self.job, self.start_t, self.length = req, job, start, length
        self.mode, self.solo_idx, self.opts = mode, solo_idx, opts
        self.separator = separator
        self.base = Path(out_base)
        self.with_video = with_video
        self.cancel_event = threading.Event()

    def cancel(self):
        self.cancel_event.set()

    def _p(self, text, frac=-1.0):
        self.progress.emit(self.req, text, frac)

    def run(self):
        try:
            desc, tracks, titles = self._render_audio()
            ab = len(tracks) == 2
            if self.with_video or ab:
                out = self._mux(tracks, titles)
            else:
                out = tracks[0]
            self.ready.emit(self.req, str(out), desc, self.with_video, ab)
        except Cancelled:
            pass
        except Exception as e:
            write_log_file("Preview error\n" + traceback.format_exc())
            self.failed.emit(self.req, str(e))
        self.done.emit(self)

    def _mux(self, tracks, titles):
        j = self.job
        out = self.base.with_suffix(".mp4")
        args = []
        if self.with_video:
            args += inp_at(j["src"], self.start_t, self.length)
        for t in tracks:
            args += ["-i", t]
        k0 = 1 if self.with_video else 0
        if self.with_video:
            if has_encoder("libx264"):
                vcodec = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "22", "-tune", "fastdecode"]
            else:
                vcodec = ["-c:v", "mpeg4", "-q:v", "4"]
            args += ["-map", "0:v:0", "-vf", "setpts=PTS-STARTPTS," + deint_scale(960) + ",format=yuv420p", *vcodec]
        for k in range(len(tracks)):
            args += ["-map", f"{k0 + k}:a:0"]
        for k, t in enumerate(titles):
            args += [f"-metadata:s:a:{k}", f"title={t}", f"-metadata:s:a:{k}", f"handler_name={t}"]
        args += ["-c:a", "aac", "-b:a", "256k", "-t", f"{self.length:.3f}", "-shortest", "-movflags", "+faststart", out]
        self._p("Preparing video …" if self.with_video else "Preparing …", 0.0)
        run_ffmpeg(args, self.length, lambda f: self._p("Preparing video …", f), self.cancel_event)
        for t in tracks:
            Path(t).unlink(missing_ok=True)
        return out

    def _render_audio(self):
        j, o = self.job, self.opts
        names, sel = j["ch_names"], j["channels"]
        base = inp_at(j["src"], self.start_t, self.length) + ["-map", f"0:a:{j['audio']}", "-vn"]
        cut = ["-t", f"{self.length:.3f}"]
        reset = "asetpts=PTS-STARTPTS"
        span = f"{fmt_time(self.start_t)}–{fmt_time(self.start_t + self.length)}"
        wav = self.base.with_suffix(".wav")
        self._p("Reading audio …")

        if self.mode == "solo":
            i = self.solo_idx
            run_ffmpeg(base + ["-af", f"{reset},pan=stereo|c0=c{i}|c1=c{i}", "-ar", 48000, "-c:a", "pcm_s16le",
                               *cut, wav],
                       self.length, cancel_event=self.cancel_event)
            n = names[i]
            return f"Solo {ch_short(n)} · {CH_LONG.get(n, 'Channel')} · {span}", [wav], ["Solo"]

        chan = ["-af", reset, "-ac", "2"] if j["all_ch"] else ["-af", f"{reset},{pan_filter(names, sel)}"]
        chan += cut
        chdesc = "all channels" if j["all_ch"] else f"channels {ch_tag(names, sel)}"
        stems = o["stems"]
        passthrough = (not o["ai"]) or set(stems) == ALL_STEMS

        if self.mode == "sel" or passthrough:
            run_ffmpeg(base + chan + ["-ar", 48000, "-c:a", "pcm_s16le", wav], self.length,
                       cancel_event=self.cancel_event)
            return f"{chdesc} · without AI · {span}", [wav], ["Original"]

        import numpy as np
        import soundfile as sf
        self._p("Loading AI model …")
        self.separator.load(o["hq"], self.log.emit)
        sr = self.separator.samplerate
        orig = self.base.with_name(self.base.name + "_orig.wav")
        run_ffmpeg(base + chan + ["-ar", sr, "-c:a", "pcm_f32le", orig], self.length,
                   cancel_event=self.cancel_event)
        audio, _ = sf.read(str(orig), dtype="float32", always_2d=True)
        if audio.shape[1] == 1:
            audio = np.repeat(audio, 2, axis=1)
        self._p("AI separation …", 0.0)
        res = self.separator.separate(audio, lambda f: self._p("AI separation …", f), self.cancel_event)
        mix = None
        for st in stems:
            mix = np.array(res[st]) if mix is None else mix + res[st]
        peak = float(np.max(np.abs(mix))) if mix.size else 0.0
        if peak > 0.999:
            mix *= 0.999 / peak
        sf.write(str(wav), mix, sr, subtype="PCM_16")
        what = " + ".join(STEM_LABEL[st] for st in stems)
        return f"AI: {what} · {chdesc} · {span}", [wav, orig], ["Result", "Original"]


class FrameThread(QtCore.QThread):
    """Grabs frames in the background: a list of (tag, time) -> frame(tag, jpeg bytes)."""
    frame = Signal(int, object, object)   # req, tag, bytes|None

    def __init__(self, req, src, jobs, width=320, parent=None):
        super().__init__(parent)
        self.req, self.src, self.jobs, self.width = req, src, list(jobs), width
        self.stop = threading.Event()

    def run(self):
        for tag, t in self.jobs:
            if self.stop.is_set():
                return
            self.frame.emit(self.req, tag, grab_frame(self.src, t, self.width))


# ----------------------------------------------------------------------------
# Updates (Python packages, AI models, FFmpeg)
# ----------------------------------------------------------------------------

def installed_version(pkg):
    try:
        import importlib.metadata as md
        return md.version(pkg)
    except Exception:
        return None


def ver_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v or "").split("+")[0])[:4])


def _get_json(url, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": f"tfrog-{APP_NAME}/{APP_VERSION}",
                                               "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def latest_pypi(pkg):
    return _get_json(f"https://pypi.org/pypi/{pkg}/json")["info"]["version"]


def torch_variant():
    v = installed_version("torch") or ""
    try:
        import torch as _t
        v = _t.__version__
    except Exception:
        pass
    return v.split("+", 1)[1] if "+" in v else "cpu"


def model_release():
    """Latest release of the separation models on GitHub -> dict(tag, url, date, assets{name: size})."""
    d = _get_json(f"https://api.github.com/repos/{MODEL_REPO}/releases/latest")
    return {"tag": d.get("tag_name", ""), "url": d.get("html_url") or MODEL_PAGE,
            "date": (d.get("published_at") or "")[:10],
            "assets": {a["name"]: int(a.get("size") or 0) for a in d.get("assets", [])}}


def model_state(sizes=None):
    """-> [(file, 'ok' | 'missing' | 'damaged', local size, used for)]"""
    out = []
    for name in MODELS_HQ:
        p = MODEL_DIR / name
        size = p.stat().st_size if p.is_file() else 0
        if not size:
            st = "missing"
        elif sizes and sizes.get(name) and sizes[name] != size:
            st = "damaged"
        else:
            st = "ok"
        out.append((name, st, size, "standard + high quality" if name in MODELS_FAST else "high quality"))
    return out


def ffmpeg_version():
    try:
        r = subprocess.run([FFMPEG, "-version"], capture_output=True, text=True, timeout=15,
                           creationflags=CREATE_NO_WINDOW)
        m = re.search(r"ffmpeg version (\S+)", r.stdout)
        return m.group(1) if m else "?"
    except Exception:
        return None


def check_updates():
    """Everything the Updates page shows. Network errors are reported per item, never raised."""
    res = {"time": time.time(), "packages": [], "models": None, "release": None, "errors": []}
    variant = torch_variant()
    for pkg in UPDATE_PACKAGES:
        cur = installed_version(pkg)
        row = {"name": pkg, "installed": cur, "latest": None, "update": False, "note": ""}
        try:
            row["latest"] = latest_pypi(pkg)
        except Exception as e:
            row["note"] = "could not check"
            res["errors"].append(f"{pkg}: {e}")
        if pkg == "torch":
            row["note"] = row["note"] or ("GPU build " + variant if variant != "cpu" else "CPU build")
            if variant in PINNED_TORCH:
                row["note"] = f"{variant} – kept for your graphics card"
                row["latest"] = row["latest"] and cur
        if cur and row["latest"] and ver_tuple(row["latest"]) > ver_tuple(cur):
            row["update"] = True
        res["packages"].append(row)
    try:
        res["release"] = model_release()
    except Exception as e:
        res["errors"].append(f"models: {e}")
    sizes = (res["release"] or {}).get("assets") if res["release"] and res["release"]["tag"] == MODEL_TAG else None
    res["models"] = model_state(sizes)
    res["ffmpeg"] = ffmpeg_version()
    return res


def updates_available(res):
    if not res:
        return False
    rel = res.get("release")
    return (any(p["update"] for p in res.get("packages", []))
            or any(st == "damaged" for _, st, _, _ in res.get("models") or [])
            or bool(rel and rel.get("tag") and rel["tag"] != MODEL_TAG))


class UpdateCheckThread(QtCore.QThread):
    result = Signal(object)

    def run(self):
        try:
            self.result.emit(check_updates())
        except Exception as e:
            self.result.emit({"time": time.time(), "packages": [], "models": model_state(), "release": None,
                              "errors": [str(e)]})


class ModelDownloadThread(QtCore.QThread):
    progress = Signal(str, float)     # text, fraction
    finished_ok = Signal(bool, str)

    def __init__(self, names, parent=None):
        super().__init__(parent)
        self.names = list(names)
        self.cancel_event = threading.Event()

    def run(self):
        try:
            for k, name in enumerate(self.names):
                label = f"Downloading {name} ({k + 1}/{len(self.names)}) …"
                self.progress.emit(label, 0.0)
                download_file(MODEL_URL + name, MODEL_DIR / name,
                              lambda f, label=label: self.progress.emit(label, f), self.cancel_event)
            self.finished_ok.emit(True, f"{len(self.names)} model file(s) downloaded.")
        except Cancelled:
            self.finished_ok.emit(False, "Download cancelled.")
        except Exception as e:
            self.finished_ok.emit(False, f"Download failed: {e}")


UPDATER_PY = r'''# RawPrep updater - started by the app, runs after the app has closed.
import json, os, subprocess, sys, time

cfg = json.load(open(sys.argv[1], encoding="utf-8"))


def wait_pid(pid, timeout=120):
    if os.name == "nt":
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x00100000, False, pid)   # SYNCHRONIZE
        if h:
            ctypes.windll.kernel32.WaitForSingleObject(h, int(timeout * 1000))
            ctypes.windll.kernel32.CloseHandle(h)
        return
    t = time.time()
    while time.time() - t < timeout:
        try:
            os.kill(pid, 0)
        except OSError:
            return
        time.sleep(0.3)


ok = True


def run(args, label, must_succeed=True):
    global ok
    print()
    print("== " + label)
    sys.stdout.flush()
    r = subprocess.call(args)
    if r != 0 and must_succeed:
        ok = False
        print("   failed (exit code %d)" % r)
    return r


print("RawPrep - installing updates")
print()
print("Waiting for RawPrep to close ...")
sys.stdout.flush()
wait_pid(cfg["pid"])
time.sleep(1)
py = cfg["python"]
pip = [py, "-m", "pip", "install", "--upgrade", "--disable-pip-version-check"]
if cfg.get("torch"):
    run(pip + ["torch", "--index-url", cfg["torch_index"]], "PyTorch (large download)")
    v = subprocess.run([py, "-c", "import torch; print(torch.__version__.split('+')[0])"],
                       capture_output=True, text=True).stdout.strip()
    if v:
        with open(cfg["constraints"], "w", encoding="ascii") as f:   # keep pip from swapping the GPU build
            f.write("torch==%s\n" % v)
if cfg.get("packages"):
    args = pip + list(cfg["packages"])
    if os.path.isfile(cfg["constraints"]):
        args += ["-c", cfg["constraints"]]
    if cfg.get("torch_index"):
        args += ["--extra-index-url", cfg["torch_index"]]
    run(args, "Python packages: " + ", ".join(cfg["packages"]))
if cfg.get("ffmpeg"):
    r = run(["winget", "upgrade", "-e", "--id", "Gyan.FFmpeg", "--silent", "--accept-source-agreements",
             "--accept-package-agreements"], "FFmpeg", must_succeed=False)
    if r != 0:
        print("   (no newer FFmpeg, or winget could not update it)")
print()
print("All updates installed." if ok else "Finished with errors - see above. RawPrep still works with the old versions.")
sys.stdout.flush()
if cfg.get("restart"):
    try:
        subprocess.Popen([cfg["pythonw"], cfg["script"]], cwd=cfg["cwd"])
    except OSError as e:
        print("Could not restart RawPrep: %s" % e)
if ok:
    time.sleep(3)
else:
    input("Press Enter to close ...")
'''


def launch_updater(packages, torch_up=False, ffmpeg_up=False, restart=True):
    """Writes updater.py + its settings and starts it in its own console window.
    The caller has to quit the app right after (packages in use can't be replaced on Windows)."""
    exe = Path(sys.executable)
    py = exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" else exe
    pyw = exe.with_name("pythonw.exe") if WIN else exe
    variant = torch_variant()
    cfg = {"pid": os.getpid(), "python": str(py), "pythonw": str(pyw if pyw.exists() else exe),
           "script": str(Path(__file__).resolve()), "cwd": str(APP_DIR),
           "packages": [p for p in packages if p != "torch"], "torch": bool(torch_up),
           "torch_index": TORCH_INDEX + variant, "constraints": str(APP_DIR / "constraints.txt"),
           "ffmpeg": bool(ffmpeg_up), "restart": bool(restart)}
    upd = APP_DIR / "updater.py"
    upd.write_text(UPDATER_PY, encoding="utf-8")
    cfg_path = APP_DIR / "updater.json"
    cfg_path.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
    return subprocess.Popen([str(py), "-I", str(upd), str(cfg_path)], cwd=str(APP_DIR),
                            creationflags=CREATE_NEW_CONSOLE)




# ----------------------------------------------------------------------------
# App update from GitHub ("Update app": the newest RawPrep from github.com/TFrogVFX/rawprep)
# ----------------------------------------------------------------------------

def fetch_bytes(url, timeout=15.0, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": f"tfrog-{APP_NAME}/{APP_VERSION}", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _latest_base(timeout=8.0):
    """Raw address of the newest commit. 'main' itself comes through GitHub's cache, which can show the old
    version for ~5 minutes after an update - the commit's own address is always right."""
    if UPDATE_BASE != f"https://raw.githubusercontent.com/{UPDATE_REPO}/main/":
        return UPDATE_BASE
    try:
        sha = fetch_bytes(f"https://api.github.com/repos/{UPDATE_REPO}/commits/main", timeout=timeout,
                          headers={"Accept": "application/vnd.github.sha"}).decode("ascii", "replace").strip()
        if re.fullmatch(r"[0-9a-f]{40}", sha):
            return f"https://raw.githubusercontent.com/{UPDATE_REPO}/{sha}/"
    except Exception:   # GitHub API limit / offline -> the normal address
        pass
    return UPDATE_BASE


def check_app_update(timeout=15.0):
    """version.json of the repo -> {'version', 'newer': bool, 'notes', 'base', ...}"""
    base = _latest_base()
    data = fetch_bytes(base + f"version.json?t={int(time.time())}", timeout=timeout)
    info = json.loads(data.decode("utf-8-sig"))
    info["newer"] = ver_tuple(info.get("version")) > ver_tuple(APP_VERSION)
    info["base"] = base
    return info


def _console_python():
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe" and py.with_name("python.exe").exists():
        py = py.with_name("python.exe")
    return py


def install_app_update(info, script, on_status=None):
    """Downloads the new app file, checks it (checksum + Python syntax), installs packages that are missing
    (never upgrades - PyTorch keeps the build for this GPU), keeps the old file as .bak and puts the new one
    in place. The app restarts afterwards."""
    import hashlib
    say = on_status or (lambda _t: None)
    script = Path(script)
    name = info.get("file") or "tfrog_rawprep.pyw"
    if "/" in name or "\\" in name:
        raise RuntimeError("Invalid update file name.")
    base = info.get("base") or UPDATE_BASE
    if not str(base).startswith(f"https://raw.githubusercontent.com/{UPDATE_REPO}/"):
        base = UPDATE_BASE
    say(f"Downloading RawPrep {info.get('version')} …")
    data = fetch_bytes(base + f"{name}?t={int(time.time())}", timeout=60)
    if info.get("sha256") and hashlib.sha256(data).hexdigest() != info["sha256"]:
        raise RuntimeError("The download doesn't match the checksum – try again in a few minutes.")
    compile(data.decode("utf-8"), name, "exec")         # never install a broken file
    extra = {}
    for f in info.get("extra") or []:
        if isinstance(f, str) and re.fullmatch(r"[\w.-]+", f) and f != name:
            try:
                extra[f] = fetch_bytes(base + f, timeout=60)
            except Exception:   # optional files (icon ...)
                pass
    pip = [x for x in info.get("pip") or [] if isinstance(x, str) and re.fullmatch(r"[\w.\[\],<>=!-]+", x)]
    missing = [x for x in pip if installed_version(re.split(r"[\[<>=!]", x)[0]) is None]
    if missing:
        say("Installing " + ", ".join(missing) + " …")
        args = [str(_console_python()), "-m", "pip", "install", "-q", "--disable-pip-version-check", *missing]
        cons = APP_DIR / "constraints.txt"
        if cons.is_file():
            args += ["-c", str(cons)]
        variant = torch_variant()
        if variant != "cpu":
            args += ["--extra-index-url", TORCH_INDEX + variant]
        r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=CREATE_NO_WINDOW)
        if r.returncode != 0:
            raise RuntimeError("Installing packages failed:\n" + (r.stderr or r.stdout).strip()[-500:])
    if script.exists():
        shutil.copyfile(script, script.with_name(script.name + ".bak"))
    target = script.with_name(name)
    tmp = target.with_name(name + ".new")
    tmp.write_bytes(data)
    os.replace(tmp, target)
    for f, b in extra.items():
        try:
            (target.parent / f).write_bytes(b)
        except OSError:
            pass
    return target


class AppUpdateThread(QtCore.QThread):
    """mode 'check' -> checked(info) | failed(msg); mode 'install' -> installed(path) | failed(msg)"""
    checked = Signal(object)
    installed = Signal(str)
    failed = Signal(str)
    status = Signal(str)

    def __init__(self, mode, info=None, parent=None):
        super().__init__(parent)
        self.mode, self.info = mode, info

    def run(self):
        try:
            if self.mode == "check":
                self.checked.emit(check_app_update())
            else:
                self.installed.emit(str(install_app_update(self.info, Path(__file__).resolve(), self.status.emit)))
        except Exception as e:
            msg = str(e).strip() or e.__class__.__name__
            if "HTTP Error 404" in msg:
                msg = "nothing found on GitHub yet (404)."
            elif "urlopen error" in msg or "timed out" in msg:
                msg = "no connection to GitHub – are you online?"
            self.failed.emit(msg)


# ----------------------------------------------------------------------------
# Repair (Settings -> Repair): checks everything the app needs, fixes what it can in place
# ----------------------------------------------------------------------------

REPAIR_CHECKS = [("app", "App file"), ("packages", "Python packages"), ("gpu", "Graphics card"),
                 ("ffmpeg", "FFmpeg"), ("models", "AI models"), ("start", "Shortcuts + launcher"),
                 ("settings", "Settings"), ("leftovers", "Leftovers")]


def _dir_size(p):
    try:
        return sum(f.stat().st_size for f in Path(p).rglob("*") if f.is_file())
    except OSError:
        return 0


def _run_quiet(args, timeout=180):
    return subprocess.run([str(a) for a in args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", creationflags=CREATE_NO_WINDOW, timeout=timeout)


def _write_launcher(pyw, script):
    """launcher.txt for RawPrep.exe (UTF-16LE, no BOM): line 1 pythonw.exe, line 2 the app file."""
    (APP_DIR / "launcher.txt").write_bytes(f"{pyw}\r\n{script}\r\n".encode("utf-16-le"))


def _make_shortcuts(pyw, script, icon):
    q = lambda x: str(x).replace("'", "''")   # noqa: E731 - PowerShell single quotes
    pyw, script, icon, app_dir = q(pyw), q(script), q(icon), q(APP_DIR)
    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        "foreach ($d in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) { "
        f"$l = $ws.CreateShortcut((Join-Path $d '{APP_NAME}.lnk')); $l.TargetPath = '{pyw}'; "
        f"$l.Arguments = '\"{script}\"'; $l.WorkingDirectory = '{app_dir}'; "
        f"$l.IconLocation = '{icon},0'; $l.Description = 'Raws to edit-ready MOVs'; $l.Save() }}")
    r = _run_quiet(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps], 60)
    return r.returncode == 0


class RepairThread(QtCore.QThread):
    item = Signal(str, str, str)        # check key, state (run / ok / fixed / warn / err), text
    done = Signal(object)               # {"restart": bool, "setup": bool, "fixed": int, "problems": int}

    def __init__(self, session_dir=None, out_dir="", parent=None):
        super().__init__(parent)
        self.session_dir = Path(session_dir) if session_dir else None
        self.out_dir = out_dir
        self.res = {"restart": False, "setup": False, "fixed": 0, "problems": 0}

    def say(self, key, state, text):
        if state in ("fixed",):
            self.res["fixed"] += 1
        if state in ("warn", "err"):
            self.res["problems"] += 1
        self.item.emit(key, state, text)

    def run(self):
        for key, _ in REPAIR_CHECKS:
            self.item.emit(key, "run", "checking …")
            try:
                getattr(self, "_" + key)()
            except Exception as e:
                self.say(key, "warn", f"check failed: {str(e).splitlines()[0][:160] if str(e) else e}")
                write_log_file(f"Repair {key}:\n{traceback.format_exc()}")
        self.done.emit(self.res)

    # -- the checks
    def _app(self):
        import hashlib
        script = Path(__file__).resolve()
        data = script.read_bytes()
        try:
            compile(data.decode("utf-8"), script.name, "exec")
        except (SyntaxError, UnicodeDecodeError):
            pass   # can't really happen while it runs - the GitHub copy below fixes it anyway
        try:
            info = check_app_update()
        except Exception:
            self.say("app", "warn", f"{APP_VERSION} – could not reach GitHub to compare (offline?)")
            return
        if info.get("newer"):
            self.say("app", "warn", f"{APP_VERSION} is fine – version {info.get('version')} is available "
                                    "(Update app, bottom right)")
            return
        if info.get("version") == APP_VERSION and info.get("sha256") \
                and hashlib.sha256(data).hexdigest() != info["sha256"]:
            install_app_update(info, script)
            self.res["restart"] = True
            self.say("app", "fixed", f"{APP_VERSION} was changed or damaged – loaded again from GitHub "
                                     "(restart RawPrep)")
            return
        if not (APP_DIR / "icon.ico").is_file():
            try:
                (APP_DIR / "icon.ico").write_bytes(fetch_bytes(info.get("base", UPDATE_BASE) + "icon.ico", timeout=30))
                self.say("app", "fixed", f"{APP_VERSION} OK – icon restored")
                return
            except Exception:
                pass
        self.say("app", "ok", f"{APP_VERSION} – same as on GitHub")

    def _packages(self):
        py = _console_python()
        mods = [("numpy", "numpy"), ("soundfile", "soundfile"), ("demucs", "demucs.apply"), ("torch", "torch")]
        bad = []
        for pkg, mod in mods:
            r = _run_quiet([py, "-c", f"import {mod}"], 240)
            if r.returncode != 0:
                bad.append(pkg)
        if not bad:
            vers = ", ".join(f"{p} {installed_version(p) or '?'}" for p in ("torch", "demucs"))
            self.say("packages", "ok", vers)
            return
        if "torch" in bad:
            self.res["setup"] = True
            self.say("packages", "err", "PyTorch missing or broken – needs “Run full setup”")
            return
        args = [py, "-m", "pip", "install", "-q", "--disable-pip-version-check", "--force-reinstall", *bad]
        cons = APP_DIR / "constraints.txt"
        if cons.is_file():
            args += ["-c", cons]
        variant = torch_variant()
        if variant != "cpu":
            args += ["--extra-index-url", TORCH_INDEX + variant]
        r = _run_quiet(args, 900)
        if r.returncode == 0:
            self.say("packages", "fixed", "reinstalled: " + ", ".join(bad))
        else:
            self.res["setup"] = True
            self.say("packages", "err", "could not reinstall " + ", ".join(bad) + " – needs “Run full setup”")

    def _gpu(self):
        py = _console_python()
        r = _run_quiet([py, "-c", "import torch; ok = torch.cuda.is_available(); "
                                  "print(torch.__version__, ok, torch.cuda.get_device_name(0) if ok else '')"], 240)
        if r.returncode != 0:
            self.say("gpu", "warn", "unknown (PyTorch not usable)")
            return
        parts = (r.stdout.strip().splitlines() or [""])[-1].split(" ", 2)
        ver = parts[0] if parts else "?"
        ok = len(parts) > 1 and parts[1] == "True"
        name = parts[2] if len(parts) > 2 else ""
        smi = shutil.which("nvidia-smi")
        if ok:
            self.say("gpu", "ok", f"{name} · torch {ver}")
        elif "+cu" in ver:
            self.say("gpu", "warn", "GPU build, but the card doesn't answer – update the NVIDIA driver")
        elif smi:
            self.res["setup"] = True
            self.say("gpu", "warn", "NVIDIA card, but CPU build of PyTorch – “Run full setup” (AI much faster)")
        else:
            self.say("gpu", "ok", "no NVIDIA card – the AI runs on the CPU (slower)")

    def _ffmpeg(self):
        global FFMPEG, FFPROBE, FFPLAY, _ENCODERS
        refresh_path()
        FFMPEG, FFPROBE, FFPLAY = find_tool("ffmpeg"), find_tool("ffprobe"), find_tool("ffplay")
        _ENCODERS = None
        v = ffmpeg_version() if FFMPEG else None
        if FFMPEG and FFPROBE and v:
            extra = " · NVIDIA encoder" if has_encoder("h264_nvenc") else ""
            self.say("ffmpeg", "ok", f"{v}{extra}")
        else:
            self.res["setup"] = True
            self.say("ffmpeg", "err", "FFmpeg / FFprobe not found – needs “Run full setup”")

    def _models(self):
        sizes = None
        try:
            rel = model_release()
            if rel.get("tag") == MODEL_TAG:
                sizes = rel.get("assets")
        except Exception:
            pass
        state = model_state(sizes)
        fix = [n for n, st, _, _ in state if st == "damaged" or (st == "missing" and n in MODELS_FAST)]
        if fix:
            MODEL_DIR.mkdir(parents=True, exist_ok=True)
            for n in fix:
                self.item.emit("models", "run", f"downloading {n} …")
                (MODEL_DIR / n).unlink(missing_ok=True)
                download_file(MODEL_URL + n, MODEL_DIR / n)
            self.say("models", "fixed", f"downloaded again: {len(fix)} file(s)")
            return
        have = sum(1 for _, st, _, _ in state if st == "ok")
        hq = "all 3 (standard + high quality)" if have == len(MODELS_HQ) else \
            "standard model OK (high quality models come on first use)"
        self.say("models", "ok", hq + ("" if sizes else " · sizes not compared (offline)"))

    def _start(self):
        if not WIN:
            self.say("start", "ok", "only needed on Windows")
            return
        exe = Path(sys.executable)
        pyw = exe.with_name("pythonw.exe") if exe.with_name("pythonw.exe").exists() else exe
        script = Path(__file__).resolve()
        lt = APP_DIR / "launcher.txt"
        fixed = []
        want = f"{pyw}\r\n{script}\r\n"
        try:
            cur = lt.read_bytes().decode("utf-16-le") if lt.is_file() else ""
        except (OSError, UnicodeDecodeError):
            cur = ""
        if cur != want:
            _write_launcher(pyw, script)
            fixed.append("launcher")
        desk = Path(os.environ.get("USERPROFILE", "")) / "Desktop" / f"{APP_NAME}.lnk"
        try:
            import ctypes.wintypes
            buf = ctypes.create_unicode_buffer(260)
            ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf)   # CSIDL_DESKTOPDIRECTORY
            if buf.value:
                desk = Path(buf.value) / f"{APP_NAME}.lnk"
        except Exception:
            pass
        if not desk.is_file():
            if _make_shortcuts(pyw, script, APP_DIR / "icon.ico"):
                fixed.append("shortcuts")
            else:
                self.say("start", "warn", "could not create the shortcuts – “Run full setup” does it")
                return
        if fixed:
            self.say("start", "fixed", "made again: " + ", ".join(fixed))
        else:
            self.say("start", "ok", "desktop shortcut and RawPrep.exe launcher OK")

    def _settings(self):
        s = QtCore.QSettings(ORG_NAME, SETTINGS_APP)
        fixed = []
        theme = s.value("theme", DEFAULT_THEME)
        try:
            custom = valid_base(json.loads(s.value("custom_colors", "") or "null"))
        except (TypeError, ValueError):
            custom = None
            s.remove("custom_colors")
            fixed.append("own colors")
        if theme not in THEMES and not (theme == CUSTOM_THEME and custom):
            s.setValue("theme", DEFAULT_THEME)
            fixed.append("theme")
        acc = str(s.value("accent", DEFAULT_ACCENT) or "")
        if not re.match(r"^#[0-9a-fA-F]{6}$", acc):
            s.setValue("accent", DEFAULT_ACCENT)
            fixed.append("accent color")
        try:
            fmt = json.loads(s.value("format", "") or "null")
        except (TypeError, ValueError):
            fmt = None
            fixed.append("format")
        if fmt is not None and normalize_format(fmt) != fmt:
            s.setValue("format", json.dumps(normalize_format(fmt)))
            fixed.append("format")
        try:
            raw = s.value("update_result", "")
            if raw:
                json.loads(raw)
        except (TypeError, ValueError):
            s.remove("update_result")
            fixed.append("update info")
        s.sync()
        if fixed:
            self.say("settings", "fixed", "reset: " + ", ".join(sorted(set(fixed))))
        else:
            self.say("settings", "ok", "everything valid")

    def _leftovers(self):
        freed = 0
        n = 0
        tmp = Path(tempfile.gettempdir())
        now = time.time()
        for pat in ("rawprep_*", "movmaker_*"):
            for d in tmp.glob(pat):
                if not d.is_dir() or (self.session_dir and d.resolve() == self.session_dir.resolve()):
                    continue
                try:
                    if now - d.stat().st_mtime < 6 * 3600:
                        continue
                except OSError:
                    continue
                freed += _dir_size(d)
                shutil.rmtree(d, ignore_errors=True)
                n += 1
        for f in ("updater.py", "updater.json", "movmaker.log"):
            p = APP_DIR / f
            if p.is_file():
                freed += p.stat().st_size
                p.unlink(missing_ok=True)
                n += 1
        for p in APP_DIR.glob("*.new"):
            freed += p.stat().st_size
            p.unlink(missing_ok=True)
            n += 1
        ui = APP_DIR / "ui"
        if ui.is_dir():
            shutil.rmtree(ui, ignore_errors=True)     # style pictures, made again right away
        if self.out_dir:
            t = Path(self.out_dir) / ".rawprep_tmp"
            if t.is_dir():
                freed += _dir_size(t)
                shutil.rmtree(t, ignore_errors=True)
                n += 1
        if LOG_PATH.is_file() and LOG_PATH.stat().st_size > 20 * 1024 * 1024:
            try:
                tail = LOG_PATH.read_bytes()[-2 * 1024 * 1024:]
                LOG_PATH.write_bytes(tail)
                n += 1
            except OSError:
                pass
        if n:
            self.say("leftovers", "fixed", f"removed {n} item(s) · {fmt_size(freed)} freed")
        else:
            self.say("leftovers", "ok", "nothing to clean up")


def launch_full_setup(info=None):
    """Downloads setup/RawPrep.exe of the newest version from GitHub (checksum), starts it with /repair
    as soon as this app has closed. The caller closes the app right after."""
    import hashlib
    info = info or check_app_update()
    base = info.get("base") or UPDATE_BASE
    if not str(base).startswith(f"https://raw.githubusercontent.com/{UPDATE_REPO}/") and base != UPDATE_BASE:
        base = UPDATE_BASE
    data = fetch_bytes(base + "setup/RawPrep.exe", timeout=120)
    if info.get("setup_sha256") and hashlib.sha256(data).hexdigest() != info["setup_sha256"]:
        raise RuntimeError("The setup download doesn't match its checksum – try again in a few minutes.")
    exe = Path(tempfile.gettempdir()) / "RawPrep-Setup.exe"
    exe.write_bytes(data)
    if not WIN:
        return exe
    cmd = (f"Wait-Process -Id {os.getpid()} -Timeout 90 -ErrorAction SilentlyContinue; "
           f"Start-Process -FilePath '{exe}' -ArgumentList '/repair'")
    subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", cmd],
                     creationflags=CREATE_NO_WINDOW)
    return exe


class FullSetupThread(QtCore.QThread):
    ok = Signal(str)
    failed = Signal(str)

    def run(self):
        try:
            self.ok.emit(str(launch_full_setup()))
        except Exception as e:
            self.failed.emit(str(e).strip() or e.__class__.__name__)
# ----------------------------------------------------------------------------
# Logo (app icon, header mark): a timeline - three clips (picture, dialogue, the rest) and a playhead.
# Plain QPainter vectors, so the .ico (tools/make_icon.py) and the header use the same drawing.
# ----------------------------------------------------------------------------

LOGO_COLORS = {"bg": "#0d0e10", "bg2": "#1b1d22", "line": "#2a2d34", "accent": "#c4f240",
               "clip2": "#f2f2f0", "clip3": "#5f646e"}


def paint_logo(p, rect, colors=None, plate=True):
    """Draws the RawPrep mark into rect (square). colors: LOGO_COLORS keys; plate=False -> glyph only."""
    from PySide6 import QtCore as _C, QtGui as _G
    c = dict(LOGO_COLORS, **(colors or {}))
    s = min(rect.width(), rect.height())
    x0 = rect.x() + (rect.width() - s) / 2
    y0 = rect.y() + (rect.height() - s) / 2
    u = s / 100.0
    p.save()
    p.setRenderHint(_G.QPainter.RenderHint.Antialiasing)
    if plate:
        m = s * 0.06
        path = _G.QPainterPath()
        path.addRoundedRect(_C.QRectF(x0 + m, y0 + m, s - 2 * m, s - 2 * m), s * 0.23, s * 0.23)
        g = _G.QLinearGradient(0, y0, 0, y0 + s)
        g.setColorAt(0, _G.QColor(c["bg2"]))
        g.setColorAt(1, _G.QColor(c["bg"]))
        p.setPen(_G.QPen(_G.QColor(c["line"]), max(1.0, s / 90)))
        p.setBrush(g)
        p.drawPath(path)
    else:   # glyph fills the rect a bit more
        u = s / 76.0
        x0 -= 12 * u
        y0 -= 12 * u
    p.setPen(_C.Qt.PenStyle.NoPen)

    def bar(a, b, y, h, col):
        p.setBrush(_G.QColor(col))
        p.drawRoundedRect(_C.QRectF(x0 + a * u, y0 + (y - h / 2) * u, (b - a) * u, h * u), h * u / 2, h * u / 2)

    bar(21, 58, 38, 11.5, c["accent"])
    bar(33, 79, 53, 11.5, c["clip2"])
    bar(21, 55, 68, 11.5, c["clip3"])
    # playhead: line + rounded head
    x, top, bot, w = 66.5, 30, 80, 3.4
    p.setBrush(_G.QColor(c["accent"]))
    p.drawRoundedRect(_C.QRectF(x0 + (x - w / 2) * u, y0 + top * u, w * u, (bot - top) * u), w * u / 2, w * u / 2)
    head = _G.QPainterPath()
    hw, ht = 7.0, 22.0
    head.moveTo(x0 + (x - hw) * u, y0 + ht * u)
    head.lineTo(x0 + (x + hw) * u, y0 + ht * u)
    head.lineTo(x0 + (x + hw) * u, y0 + (ht + 6) * u)
    head.lineTo(x0 + x * u, y0 + (ht + 12) * u)
    head.lineTo(x0 + (x - hw) * u, y0 + (ht + 6) * u)
    head.closeSubpath()
    stroke = _G.QPainterPathStroker(_G.QPen(_G.QColor(c["accent"]), 3.2 * u, _C.Qt.PenStyle.SolidLine,
                                            _C.Qt.PenCapStyle.RoundCap, _C.Qt.PenJoinStyle.RoundJoin))
    p.drawPath(stroke.createStroke(head).united(head))
    p.restore()


# ----------------------------------------------------------------------------
# UI: theme
# ----------------------------------------------------------------------------

AA = QtGui.QPainter.RenderHint.Antialiasing
SMOOTH = QtGui.QPainter.RenderHint.SmoothPixmapTransform


def _rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _lum(h):
    def f(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = _rgb(h)
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def _mix(a, b, t):
    return "#%02x%02x%02x" % tuple(int(round(x + (y - x) * t)) for x, y in zip(_rgb(a), _rgb(b)))


_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def valid_base(d):
    """A full, valid set of the 6 base colors (or None)."""
    if not isinstance(d, dict):
        return None
    out = {}
    for k, _ in BASE_KEYS:
        v = str(d.get(k) or "")
        if not _HEX.match(v):
            return None
        out[k] = v.lower()
    return out


def theme_base(theme, custom=None):
    if theme == CUSTOM_THEME and valid_base(custom):
        return valid_base(custom)
    return dict(THEMES.get(theme, THEMES[DEFAULT_THEME]))


def theme_colors(theme, accent, custom=None):
    """The full color set of the UI from the 6 base colors + the accent."""
    c = theme_base(theme, custom)
    if not _HEX.match(str(accent or "")):
        accent = DEFAULT_ACCENT
    dark = _lum(c["bg"]) < 0.25
    c["dark"] = dark
    c["panel2"] = _mix(c["panel"], c["text"], 0.05 if dark else 0.035)
    c["border_hi"] = _mix(c["border"], c["text"], 0.13 if dark else 0.12)
    c["accent"] = accent
    c["accent_text"] = readable_on(accent, c["panel"])
    c["on_accent"] = "#0b0b0c" if _lum(accent) > 0.35 else "#ffffff"
    c["accent_hover"] = _mix(accent, "#ffffff" if dark else "#000000", 0.15)
    c["accent_soft"] = _mix(c["panel"], accent, 0.14)
    c["accent_line"] = _mix(c["panel"], accent, 0.45)
    c["sel"] = _mix(c["field"], accent, 0.13)
    c["hover"] = _mix(c["field"], c["text"], 0.04)
    c["alt"] = _mix(c["field"], c["panel2"], 0.5)
    c["video_bg"] = _mix(c["bg"], "#000000", 0.6) if dark else "#16181d"
    c["warn"], c["err"] = WARN_COLOR, ERR_COLOR
    return c


def _contrast(a, b):
    la, lb = _lum(a), _lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def readable_on(col, bg, need=3.2):
    """col, made darker (light background) or lighter (dark background) until it can be read on bg."""
    target = "#000000" if _lum(bg) > 0.4 else "#ffffff"
    t = 0.0
    out = col
    while _contrast(out, bg) < need and t < 0.9:
        t += 0.06
        out = _mix(col, target, t)
    return out


def theme_code(base, accent):
    """Short text to share a color set: rawprep-colors:bg,panel,field,border,text,muted,accent"""
    return THEME_CODE_PREFIX + ",".join([base[k] for k, _ in BASE_KEYS] + [accent])


def parse_theme_code(text):
    """-> (base, accent) or None"""
    t = str(text or "").strip()
    if t.lower().startswith(THEME_CODE_PREFIX):
        t = t[len(THEME_CODE_PREFIX):]
    parts = [x.strip() for x in re.split(r"[,\s;]+", t) if x.strip()]
    parts = [x if x.startswith("#") else "#" + x for x in parts]
    if len(parts) != len(BASE_KEYS) + 1 or not all(_HEX.match(x) for x in parts):
        return None
    return {k: parts[i].lower() for i, (k, _) in enumerate(BASE_KEYS)}, parts[-1].lower()


def _ui_file(name, svg):
    d = APP_DIR / "ui"
    p = d / name
    try:
        d.mkdir(parents=True, exist_ok=True)
        if not p.exists():
            p.write_text(svg, encoding="utf-8")
    except OSError:
        pass
    return str(p).replace("\\", "/")


def _arrow_svg(color):
    return _ui_file(f"arrow_{color.lstrip('#')}.svg",
                    '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="6" viewBox="0 0 10 6">'
                    f'<path d="M1 1l4 4 4-4" fill="none" stroke="{color}" stroke-width="1.6" '
                    'stroke-linecap="round" stroke-linejoin="round"/></svg>')


def _check_svg(color):
    return _ui_file(f"check_{color.lstrip('#')}.svg",
                    '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 12 12">'
                    f'<path d="M2.5 6.2l2.4 2.4 4.6-5" fill="none" stroke="{color}" stroke-width="1.8" '
                    'stroke-linecap="round" stroke-linejoin="round"/></svg>')


def _switch_svg(on, track, knob):
    name = f"switch_{'on' if on else 'off'}_{track.lstrip('#')}_{knob.lstrip('#')}.svg"
    cx = 23 if on else 11
    return _ui_file(name, '<svg xmlns="http://www.w3.org/2000/svg" width="34" height="22" viewBox="0 0 34 22">'
                          f'<rect x="1" y="2" width="32" height="18" rx="9" fill="{track}"/>'
                          f'<circle cx="{cx}" cy="11" r="6.5" fill="{knob}"/></svg>')


def build_qss(c):
    arrow = _arrow_svg(c["muted"])
    check = _check_svg(c["on_accent"])
    sw_on = _switch_svg(True, c["accent"], c["on_accent"])
    sw_off = _switch_svg(False, c["border_hi"], c["text"])
    sw_dis = _switch_svg(False, c["border"], c["muted"])
    sw_on_dis = _switch_svg(True, c["accent_soft"], c["muted"])
    mono = "'JetBrains Mono', 'Cascadia Mono', Consolas, monospace"
    return f"""
QWidget {{ color: {c['text']}; font-size: 13px; }}
QMainWindow, QDialog, QWidget#root {{ background: {c['bg']}; }}
QToolTip {{ background: {c['panel2']}; color: {c['text']}; border: 1px solid {c['border_hi']}; padding: 7px 10px;
    border-radius: 8px; }}
QFrame#card {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 14px; }}
QFrame#card QWidget#cardInner, QScrollArea#side, QScrollArea#side > QWidget > QWidget {{ background: transparent; }}
QFrame#statusbar {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 12px; }}
QFrame#subpanel {{ background: {c['field']}; border: 1px solid {c['border']}; border-radius: 12px; }}
QFrame#trackrow {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 9px; }}
QFrame#trackrow:hover {{ border-color: {c['border_hi']}; }}
QLabel#tracknum {{ color: {c['accent_text']}; font-size: 15px; font-weight: 700; }}
QPushButton#rowbtn {{ background: transparent; border: none; color: {c['muted']}; padding: 2px 6px; min-width: 14px;
    font-size: 13px; }}
QPushButton#rowbtn:hover {{ color: {c['text']}; }}
QPushButton#rowbtn:disabled {{ color: {c['border_hi']}; }}
QPushButton#tile {{ background: {c['field']}; border: 1px solid {c['border']}; border-radius: 10px; padding: 8px 6px;
    color: {c['muted']}; font-weight: 600; font-size: 12px; }}
QPushButton#tile:hover {{ border-color: {c['border_hi']}; color: {c['text']}; }}
QPushButton#tile:checked {{ background: {c['accent_soft']}; border-color: {c['accent']}; color: {c['accent_text']}; }}
QPushButton#tile:disabled {{ color: {c['border_hi']}; }}
QFrame#vline {{ background: {c['border']}; min-width: 1px; max-width: 1px; margin: 4px 2px; }}
QFrame#hline {{ background: {c['border']}; min-height: 1px; max-height: 1px; }}
QLabel {{ background: transparent; }}
QLabel#title {{ font-size: 21px; font-weight: 800; letter-spacing: 0.2px; }}
QLabel#tagline {{ color: {c['muted']}; font-size: 12px; }}
QLabel#h2 {{ font-size: 18px; font-weight: 700; }}
QLabel#sub {{ color: {c['muted']}; }}
QLabel#section {{ color: {c['muted']}; font-size: 11px; font-weight: 700; letter-spacing: 1.2px; }}
QLabel#count {{ color: {c['muted']}; font-size: 12px; background: {c['panel2']}; border-radius: 9px;
    padding: 1px 8px; }}
QLabel#muted, QLabel#field {{ color: {c['muted']}; }}
QLabel#hint {{ color: {c['muted']}; font-size: 12px; }}
QLabel#hint[state="warn"] {{ color: {c['warn']}; }}
QLabel#hint[state="error"] {{ color: {c['err']}; }}
QLabel#hint[state="ok"] {{ color: {c['accent_text']}; }}
QLabel#info {{ color: {c['muted']}; font-size: 12px; }}
QLabel#mono {{ color: {c['muted']}; font-family: {mono}; font-size: 12px; }}
QLabel#state {{ color: {c['text']}; font-size: 12px; }}
QLabel#brand {{ color: {c['border_hi']}; font-size: 10px; font-weight: 800; letter-spacing: 2.4px; }}
QLabel#version {{ color: {c['border_hi']}; font-size: 11px; }}
QLineEdit {{ background: {c['field']}; border: 1px solid {c['border']}; border-radius: 9px; padding: 7px 10px;
    selection-background-color: {c['accent']}; selection-color: {c['on_accent']}; }}
QLineEdit:hover {{ border-color: {c['border_hi']}; }}
QLineEdit:focus {{ border-color: {c['accent']}; }}
QLineEdit:disabled {{ color: {c['muted']}; }}
QLineEdit#mono {{ font-family: {mono}; font-size: 12px; }}
QComboBox {{ background: {c['field']}; border: 1px solid {c['border']}; border-radius: 9px; padding: 6px 10px; }}
QAbstractSpinBox {{ background: {c['field']}; border: 1px solid {c['border']}; border-radius: 9px; padding: 6px 10px;
    selection-background-color: {c['accent']}; selection-color: {c['on_accent']}; }}
QAbstractSpinBox:hover {{ border-color: {c['border_hi']}; }}
QAbstractSpinBox:focus {{ border-color: {c['accent']}; }}
QAbstractSpinBox:disabled {{ color: {c['muted']}; }}
QComboBox QAbstractItemView::item:disabled {{ color: {c['border_hi']}; }}
QComboBox:hover {{ border-color: {c['border_hi']}; }}
QComboBox:focus, QComboBox:on {{ border-color: {c['accent']}; }}
QComboBox:disabled {{ color: {c['muted']}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url("{arrow}"); width: 10px; height: 6px; }}
QComboBox QAbstractItemView {{ background: {c['panel2']}; border: 1px solid {c['border_hi']}; padding: 4px;
    outline: none; selection-background-color: {c['accent']}; selection-color: {c['on_accent']}; }}
QComboBox#cell {{ padding: 2px 8px; margin: 4px 8px 4px 0; border-radius: 7px; background: transparent;
    border-color: {c['border']}; }}
QComboBox#cell:hover {{ border-color: {c['border_hi']}; background: {c['panel2']}; }}
QPushButton {{ background: {c['panel2']}; border: 1px solid {c['border']}; border-radius: 9px; padding: 7px 13px; }}
QPushButton:hover {{ border-color: {c['border_hi']}; background: {c['hover']}; }}
QPushButton:pressed {{ background: {c['border']}; }}
QPushButton:disabled {{ color: {c['muted']}; border-color: {c['border']}; background: {c['panel']}; }}
QPushButton#primary {{ background: {c['accent']}; color: {c['on_accent']}; border: none; border-radius: 11px;
    padding: 12px 18px; font-size: 15px; font-weight: 800; }}
QPushButton#primary:hover {{ background: {c['accent_hover']}; }}
QPushButton#primary:disabled {{ background: {c['panel2']}; color: {c['muted']}; }}
QPushButton#secondary {{ background: transparent; border: 1px solid {c['border']}; border-radius: 11px;
    padding: 12px 16px; color: {c['muted']}; font-weight: 600; }}
QPushButton#secondary:hover {{ border-color: {c['err']}; color: {c['err']}; }}
QPushButton#secondary:disabled {{ color: {c['border_hi']}; border-color: {c['border']}; }}
QPushButton#accent {{ background: {c['accent']}; color: {c['on_accent']}; border: none; font-weight: 700;
    padding: 9px 14px; }}
QPushButton#accent:hover {{ background: {c['accent_hover']}; }}
QPushButton#accent:disabled {{ background: {c['panel2']}; color: {c['muted']}; }}
QPushButton#soft {{ background: {c['accent_soft']}; color: {c['accent_text']}; border: 1px solid {c['accent_line']};
    font-weight: 700; padding: 9px 14px; }}
QPushButton#soft:hover {{ background: {c['accent']}; color: {c['on_accent']}; border-color: {c['accent']}; }}
QPushButton#soft:disabled {{ background: {c['panel2']}; color: {c['muted']}; border-color: {c['border']}; }}
QPushButton#add {{ background: {c['panel2']}; border: 1px solid {c['border']}; border-radius: 9px;
    padding: 6px 12px 6px 9px; font-weight: 600; }}
QPushButton#add:hover {{ border-color: {c['accent']}; color: {c['accent_text']}; }}
QPushButton#ghost {{ background: transparent; border: none; color: {c['muted']}; padding: 6px 8px; }}
QPushButton#ghost:hover {{ color: {c['text']}; }}
QPushButton#ghost:disabled {{ color: {c['border_hi']}; }}
QPushButton#ghost[state="update"] {{ color: {c['accent_text']}; font-weight: 700; }}
QPushButton#ghost[state="new"] {{ background: {c['accent']}; color: {c['on_accent']}; border-radius: 9px;
    padding: 5px 11px; font-weight: 700; }}
QPushButton#iconbtn {{ background: transparent; border: 1px solid transparent; border-radius: 9px; padding: 6px 10px;
    color: {c['muted']}; font-weight: 600; }}
QPushButton#iconbtn:hover {{ background: {c['panel2']}; border-color: {c['border']}; color: {c['text']}; }}
QPushButton#iconbtn[state="update"] {{ color: {c['accent_text']}; }}
QPushButton#chip {{ background: transparent; border: 1px solid {c['border']}; border-radius: 11px;
    padding: 3px 11px; font-size: 12px; min-height: 16px; color: {c['muted']}; }}
QPushButton#chip:hover {{ border-color: {c['accent']}; color: {c['accent_text']}; }}
QPushButton#chip:checked {{ background: {c['accent']}; color: {c['on_accent']}; border-color: {c['accent']}; }}
QPushButton#chip:disabled {{ color: {c['border_hi']}; }}
QPushButton#link {{ background: transparent; border: none; padding: 2px 5px; color: {c['text']}; font-size: 12px;
    font-weight: 600; }}
QPushButton#link:hover {{ color: {c['accent_text']}; }}
QPushButton#link:disabled {{ color: {c['border_hi']}; }}
QPushButton#stem {{ background: {c['field']}; border: 1px solid {c['border']}; border-radius: 10px;
    padding: 9px 6px; color: {c['muted']}; font-weight: 600; }}
QPushButton#stem:hover {{ border-color: {c['border_hi']}; color: {c['text']}; }}
QPushButton#stem:checked {{ background: {c['accent_soft']}; border-color: {c['accent']}; color: {c['accent_text']}; }}
QPushButton#stem:disabled {{ color: {c['border_hi']}; background: {c['panel']}; }}
QPushButton#stem:checked:disabled {{ color: {c['muted']}; border-color: {c['border_hi']}; background: {c['panel2']}; }}
QPushButton#chan {{ padding: 1px 0; min-width: 32px; max-width: 36px; font-size: 11px; border-radius: 6px;
    background: transparent; color: {c['muted']}; border: 1px solid {c['border']}; font-weight: 600; }}
QPushButton#chan:hover {{ border-color: {c['border_hi']}; color: {c['text']}; }}
QPushButton#chan:checked {{ background: {c['accent_soft']}; color: {c['accent_text']}; border-color: {c['accent_line']}; }}
QPushButton#chan:disabled {{ color: {c['border_hi']}; }}
QPushButton#chan:checked:disabled {{ background: {c['panel2']}; color: {c['muted']}; border-color: {c['border']}; }}
QPushButton#transport {{ padding: 0; min-width: 34px; max-width: 34px; min-height: 30px; max-height: 30px;
    font-size: 13px; border-radius: 9px; }}
QPushButton#swatch {{ border-radius: 15px; min-width: 24px; max-width: 24px; min-height: 24px; max-height: 24px;
    padding: 0; border: 3px solid {c['bg']}; }}
QPushButton#swatch:checked {{ border: 3px solid {c['text']}; }}
QPushButton#swatch:hover {{ border: 3px solid {c['border_hi']}; }}
QPushButton#swatch:checked:hover {{ border: 3px solid {c['text']}; }}
QPushButton#colorbtn {{ text-align: left; padding: 6px 10px 6px 8px; background: {c['field']}; }}
QToolButton#themecard {{ background: transparent; border: 2px solid transparent; border-radius: 12px; padding: 5px;
    color: {c['muted']}; font-size: 12px; font-weight: 600; }}
QToolButton#themecard:hover {{ border-color: {c['border_hi']}; color: {c['text']}; }}
QToolButton#themecard:checked {{ border-color: {c['accent']}; color: {c['text']}; }}
QScrollArea#plain, QScrollArea#plain > QWidget, QScrollArea#plain > QWidget > QWidget {{ background: transparent; }}
QFrame#segmented {{ background: {c['field']}; border: 1px solid {c['border']}; border-radius: 10px; }}
QFrame#segInd {{ background: {c['accent']}; border: none; border-radius: 7px; }}
QPushButton#segBtn {{ background: transparent; border: none; color: {c['muted']}; padding: 6px 10px; font-weight: 600; }}
QPushButton#segBtn:checked {{ color: {c['on_accent']}; }}
QPushButton#segBtn:hover:!checked {{ color: {c['text']}; }}
QPushButton#segBtn:disabled {{ color: {c['border_hi']}; }}
QProgressBar {{ background: {c['border']}; border: none; border-radius: 2px; min-height: 4px; max-height: 4px; }}
QProgressBar::chunk {{ background: {c['accent']}; border-radius: 2px; }}
QPlainTextEdit {{ background: {c['field']}; border: 1px solid {c['border']}; border-radius: 12px; color: {c['muted']};
    font-family: {mono}; font-size: 11px; padding: 6px; }}
QCheckBox, QRadioButton {{ spacing: 9px; background: transparent; }}
QCheckBox:disabled, QRadioButton:disabled {{ color: {c['muted']}; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 5px; border: 1px solid {c['border_hi']};
    background: {c['field']}; }}
QCheckBox::indicator:hover {{ border-color: {c['accent']}; }}
QCheckBox::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']}; image: url("{check}"); }}
QCheckBox::indicator:disabled {{ background: {c['panel']}; border-color: {c['border']}; }}
QCheckBox::indicator:checked:disabled {{ background: {c['accent_soft']}; border-color: {c['border']}; }}
QCheckBox#switch {{ spacing: 10px; font-weight: 700; }}
QCheckBox#switch::indicator {{ width: 34px; height: 22px; border: none; border-radius: 0; background: transparent;
    image: url("{sw_off}"); }}
QCheckBox#switch::indicator:checked {{ image: url("{sw_on}"); background: transparent; }}
QCheckBox#switch::indicator:disabled {{ image: url("{sw_dis}"); background: transparent; }}
QCheckBox#switch::indicator:checked:disabled {{ image: url("{sw_on_dis}"); background: transparent; }}
QRadioButton::indicator {{ width: 16px; height: 16px; border-radius: 9px; border: 1px solid {c['border_hi']};
    background: {c['field']}; }}
QRadioButton::indicator:hover {{ border-color: {c['accent']}; }}
QRadioButton::indicator:checked {{ border: 1px solid {c['accent']}; background: qradialgradient(cx:0.5, cy:0.5,
    radius:0.5, fx:0.5, fy:0.5, stop:0 {c['accent']}, stop:0.55 {c['accent']}, stop:0.6 {c['field']}, stop:1 {c['field']}); }}
QTreeWidget {{ background: {c['field']}; border: 1px solid {c['border']}; border-radius: 12px;
    alternate-background-color: {c['field']}; outline: none; }}
QTreeWidget::item {{ padding: 3px 2px; border: none; border-bottom: 1px solid {c['panel2']}; }}
QTreeWidget::item:selected {{ background: {c['sel']}; color: {c['text']}; }}
QTreeWidget::item:hover:!selected {{ background: {c['hover']}; }}
QTreeWidget::indicator {{ width: 15px; height: 15px; border-radius: 4px; border: 1px solid {c['border_hi']};
    background: {c['field']}; }}
QTreeWidget::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']}; image: url("{check}"); }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{ background: {c['field']}; color: {c['muted']}; border: none;
    border-bottom: 1px solid {c['border']}; padding: 8px 8px; font-size: 11px; font-weight: 700; }}
QHeaderView::section:first {{ border-top-left-radius: 12px; }}
QHeaderView::section:last {{ border-top-right-radius: 12px; }}
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:vertical {{ height: 12px; }}
QSlider::groove:horizontal {{ height: 4px; background: {c['border']}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {c['accent']}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {c['text']}; width: 12px; height: 12px; margin: -4px 0; border-radius: 6px; }}
QSlider::handle:horizontal:hover {{ background: {c['accent']}; }}
QTabWidget::pane {{ border: none; top: -1px; }}
QTabBar::tab {{ background: transparent; color: {c['muted']}; padding: 8px 14px; margin-right: 4px;
    border: none; border-bottom: 2px solid transparent; font-weight: 600; }}
QTabBar::tab:selected {{ color: {c['text']}; border-bottom: 2px solid {c['accent']}; }}
QTabBar::tab:hover:!selected {{ color: {c['text']}; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 4px 2px; }}
QScrollBar::handle:vertical {{ background: {c['border_hi']}; border-radius: 3px; min-height: 30px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px 4px; }}
QScrollBar::handle:horizontal {{ background: {c['border_hi']}; border-radius: 3px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QMenu {{ background: {c['panel2']}; border: 1px solid {c['border_hi']}; border-radius: 10px; padding: 5px; }}
QMenu::item {{ padding: 7px 18px 7px 12px; border-radius: 6px; }}
QMenu::item:selected {{ background: {c['accent']}; color: {c['on_accent']}; }}
QMessageBox QLabel {{ color: {c['text']}; }}
"""


def set_dark_titlebar(widget, dark):
    if not WIN:
        return
    try:
        import ctypes
        hwnd = int(widget.winId())
        val = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):   # DWMWA_USE_IMMERSIVE_DARK_MODE (Win11 / older Win10)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)) == 0:
                break
    except Exception:
        pass


def repolish(w):
    w.style().unpolish(w)
    w.style().polish(w)


def set_state(w, state):
    if w.property("state") != state:
        w.setProperty("state", state)
        repolish(w)


# ----------------------------------------------------------------------------
# UI: hover help
# ----------------------------------------------------------------------------

def _esc(t):
    return str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def tip_html(title, text=""):
    """Rich-text tooltip (wraps nicely instead of one endless line)."""
    if not text:
        return f"<div>{_esc(title)}</div>"
    return f"<b>{_esc(title)}</b><br>{_esc(text)}"


def tip(w, key_or_title, text=None):
    if text is None and key_or_title in HELP:
        title, text = HELP[key_or_title]
    else:
        title, text = key_or_title, text or ""
    w.setToolTip(tip_html(title, text))
    return w


class TipFilter(QtCore.QObject):
    """App-wide switch for the hover help (Settings)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.enabled = True

    def eventFilter(self, obj, ev):
        return ev.type() == QtCore.QEvent.Type.ToolTip and not self.enabled


# ----------------------------------------------------------------------------
# UI: widgets
# ----------------------------------------------------------------------------

def section(text):
    lbl = QtWidgets.QLabel(text.upper())
    lbl.setObjectName("section")
    return lbl


def label(text, name=None):
    lbl = QtWidgets.QLabel(text)
    if name:
        lbl.setObjectName(name)
    return lbl


def font_delta(f, px=0.0, bold=None):
    """Copy of a font, px pixels bigger/smaller - works for fonts set in pixels (style sheet) or points."""
    f = QtGui.QFont(f)
    if f.pixelSize() > 0:
        f.setPixelSize(max(7, int(round(f.pixelSize() + px))))
    else:
        f.setPointSizeF(max(5.5, f.pointSizeF() + px * 0.75))
    if bold is not None:
        f.setBold(bold)
    return f


def card(margins=(16, 14, 16, 16), spacing=10):
    f = QtWidgets.QFrame()
    f.setObjectName("card")
    lay = QtWidgets.QVBoxLayout(f)
    lay.setContentsMargins(*margins)
    lay.setSpacing(spacing)
    return f, lay


def vline():
    f = QtWidgets.QFrame()
    f.setObjectName("vline")
    return f


def hline():
    f = QtWidgets.QFrame()
    f.setObjectName("hline")
    return f


def make_icon(kind, color, size=16):
    """Small painted icons: disc (Blu-ray), film (file), file, folder, gear, dot, update."""
    pm = QtGui.QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.GlobalColor.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(AA)
    col = QtGui.QColor(color)
    pen = QtGui.QPen(col, 1.4)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    s = float(size)
    if kind == "disc":
        r = QtCore.QRectF(1.5, 1.5, s - 3, s - 3)
        p.drawEllipse(r)
        p.drawEllipse(r.center(), 2.2, 2.2)
        p.drawArc(r.adjusted(3, 3, -3, -3), 30 * 16, 60 * 16)
    elif kind == "film":
        r = QtCore.QRectF(2, 3, s - 4, s - 6)
        p.drawRoundedRect(r, 2, 2)
        for x in (r.left() + 3, r.right() - 3):
            for y in (r.top() + 2.5, r.center().y(), r.bottom() - 2.5):
                p.drawPoint(QtCore.QPointF(x, y))
    elif kind == "file":
        path = QtGui.QPainterPath()
        path.moveTo(3.5, 1.5)
        path.lineTo(s - 6, 1.5)
        path.lineTo(s - 3, 4.5)
        path.lineTo(s - 3, s - 1.5)
        path.lineTo(3.5, s - 1.5)
        path.closeSubpath()
        p.drawPath(path)
        tri = QtGui.QPainterPath()
        tri.moveTo(s * 0.42, s * 0.40)
        tri.lineTo(s * 0.68, s * 0.57)
        tri.lineTo(s * 0.42, s * 0.74)
        tri.closeSubpath()
        p.setBrush(col)
        p.drawPath(tri)
    elif kind == "folder":
        path = QtGui.QPainterPath()
        path.moveTo(1.5, 3.5)
        path.lineTo(6, 3.5)
        path.lineTo(7.5, 5.2)
        path.lineTo(s - 1.5, 5.2)
        path.lineTo(s - 1.5, s - 2.5)
        path.lineTo(1.5, s - 2.5)
        path.closeSubpath()
        p.drawPath(path)
    elif kind == "gear":
        c = QtCore.QPointF(s / 2, s / 2)
        p.drawEllipse(c, s * 0.16, s * 0.16)
        p.drawEllipse(c, s * 0.33, s * 0.33)
        for k in range(8):
            a = math.radians(k * 45)
            p.drawLine(QtCore.QPointF(c.x() + math.cos(a) * s * 0.33, c.y() + math.sin(a) * s * 0.33),
                       QtCore.QPointF(c.x() + math.cos(a) * s * 0.45, c.y() + math.sin(a) * s * 0.45))
    elif kind == "dot":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawEllipse(QtCore.QPointF(s / 2, s / 2), s * 0.2, s * 0.2)
    elif kind == "update":
        p.drawArc(QtCore.QRectF(2.5, 2.5, s - 5, s - 5), 60 * 16, 270 * 16)
        p.drawLine(QtCore.QPointF(s / 2, s * 0.32), QtCore.QPointF(s / 2, s * 0.68))
        p.drawLine(QtCore.QPointF(s * 0.36, s * 0.55), QtCore.QPointF(s / 2, s * 0.68))
        p.drawLine(QtCore.QPointF(s * 0.64, s * 0.55), QtCore.QPointF(s / 2, s * 0.68))
    p.end()
    return QtGui.QIcon(pm)


class LogoMark(QtWidgets.QWidget):
    """The RawPrep mark in the header - drawn in the current accent and panel colors."""

    def __init__(self, size=38, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.colors = {}

    def set_colors(self, c):
        self.colors = {"bg": c["panel"], "bg2": c["panel2"], "line": c["border"], "accent": c["accent"],
                       "clip2": c["text"], "clip3": c["border_hi"] if c["dark"] else c["muted"]}
        self.update()

    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        paint_logo(p, QtCore.QRectF(self.rect()), self.colors)
        p.end()


class Segmented(QtWidgets.QFrame):
    """Segmented control with a sliding highlight."""
    changed = Signal(str)

    def __init__(self, items, parent=None):
        super().__init__(parent)
        self.setObjectName("segmented")
        self._ind = QtWidgets.QFrame(self)
        self._ind.setObjectName("segInd")
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(3)
        self._btns = {}
        for key, text in items:
            b = QtWidgets.QPushButton(text)
            b.setObjectName("segBtn")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.set_value(k, animate=True, emit=True))
            lay.addWidget(b, 1)
            self._btns[key] = b
        self._ind.lower()
        self._value = items[0][0]
        self._btns[self._value].setChecked(True)
        self._anim = QtCore.QPropertyAnimation(self._ind, b"geometry", self)
        self._anim.setDuration(220)
        self._anim.setEasingCurve(QtCore.QEasingCurve.Type.OutCubic)

    def value(self):
        return self._value

    def button(self, key):
        return self._btns.get(key)

    def set_tips(self, tips):
        for k, v in tips.items():
            if k in self._btns:
                if isinstance(v, str):
                    tip(self._btns[k], v)
                else:
                    tip(self._btns[k], v[0], v[1])

    def set_value(self, key, animate=False, emit=False):
        if key not in self._btns:
            return
        changed = key != self._value
        self._value = key
        for k, b in self._btns.items():
            b.setChecked(k == key)
        self._place(animate)
        if emit and changed:
            self.changed.emit(key)

    def _place(self, animate):
        target = self._btns[self._value].geometry()
        if not target.isValid():
            return
        if animate and self.isVisible():
            self._anim.stop()
            self._anim.setStartValue(self._ind.geometry())
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._ind.setGeometry(target)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        QtCore.QTimer.singleShot(0, lambda: self._place(False))

    def showEvent(self, e):
        super().showEvent(e)
        QtCore.QTimer.singleShot(0, lambda: self._place(False))


class PosterView(QtWidgets.QWidget):
    """Video area when nothing plays: a still frame (aspect-fit), placeholder text, and a busy overlay
    with spinner + progress while a preview is rendered."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.img = None
        self.text = "No preview yet"
        self.sub = ""
        self.badge = ""
        self.busy = None        # (text, fraction or -1)
        self.c = theme_colors(DEFAULT_THEME, DEFAULT_ACCENT)
        self._angle = 0
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._spin)
        self.setMinimumSize(320, 180)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Expanding)

    def set_colors(self, c):
        self.c = c
        self.update()

    def set_image(self, data, badge=""):
        img = QtGui.QImage()
        if data and img.loadFromData(data):
            self.img = img
        else:
            self.img = None
        self.badge = badge
        self.update()

    def set_text(self, text, sub=""):
        self.text, self.sub = text, sub
        self.update()

    def clear(self, text="No preview yet", sub=""):
        self.img = None
        self.badge = ""
        self.set_text(text, sub)

    def set_busy(self, text=None, frac=-1.0):
        self.busy = (text, frac) if text else None
        if self.busy and not self._timer.isActive():
            self._timer.start()
        elif not self.busy:
            self._timer.stop()
        self.update()

    def _spin(self):
        self._angle = (self._angle + 9) % 360
        self.update()

    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        p.setRenderHint(AA)
        p.setRenderHint(SMOOTH)
        r = QtCore.QRectF(self.rect())
        path = QtGui.QPainterPath()
        path.addRoundedRect(r, 12, 12)
        p.setClipPath(path)
        p.fillRect(r, QtGui.QColor(self.c["video_bg"]))
        if self.img is not None:
            s = self.img.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            tgt = QtCore.QRectF((r.width() - s.width()) / 2, (r.height() - s.height()) / 2, s.width(), s.height())
            p.drawImage(tgt, self.img)
        else:
            p.setPen(QtGui.QColor(self.c["muted"]))
            f = font_delta(self.font(), 2)
            p.setFont(f)
            p.drawText(r.adjusted(20, 0, -20, -14 if self.sub else 0), Qt.AlignmentFlag.AlignCenter, self.text)
            if self.sub:
                f = font_delta(f, -3)
                p.setFont(f)
                p.drawText(r.adjusted(20, 34, -20, 0), Qt.AlignmentFlag.AlignCenter, self.sub)
        if self.badge and self.img is not None:
            f = font_delta(self.font(), -1, True)
            p.setFont(f)
            fm = QtGui.QFontMetrics(f)
            w, h = fm.horizontalAdvance(self.badge) + 14, fm.height() + 6
            br = QtCore.QRectF(r.right() - w - 10, r.bottom() - h - 10, w, h)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QtGui.QColor(0, 0, 0, 170))
            p.drawRoundedRect(br, 6, 6)
            p.setPen(QtGui.QColor("#ffffff"))
            p.drawText(br, Qt.AlignmentFlag.AlignCenter, self.badge)
        if self.busy:
            text, frac = self.busy
            p.fillRect(r, QtGui.QColor(0, 0, 0, 150 if self.img is not None else 90))
            cx, cy = r.center().x(), r.center().y() - 14
            pen = QtGui.QPen(QtGui.QColor(255, 255, 255, 40), 4)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QtCore.QPointF(cx, cy), 16, 16)
            pen.setColor(QtGui.QColor(self.c["accent"]))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawArc(QtCore.QRectF(cx - 16, cy - 16, 32, 32), -self._angle * 16, 100 * 16)
            p.setPen(QtGui.QColor("#ffffff"))
            f = self.font()
            p.setFont(f)
            p.drawText(QtCore.QRectF(r.left(), cy + 24, r.width(), 22), Qt.AlignmentFlag.AlignCenter, text)
            if frac is not None and frac >= 0:
                bw = min(220.0, r.width() * 0.5)
                bar = QtCore.QRectF(cx - bw / 2, cy + 52, bw, 4)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QtGui.QColor(255, 255, 255, 50))
                p.drawRoundedRect(bar, 2, 2)
                p.setBrush(QtGui.QColor(self.c["accent"]))
                p.drawRoundedRect(QtCore.QRectF(bar.left(), bar.top(), bw * max(0.0, min(1.0, frac)), 4), 2, 2)
        p.end()


class Filmstrip(QtWidgets.QWidget):
    """Timeline made of thumbnails. The bright box marks the part that the preview plays;
    click or drag to move it. Shows the playhead while a clip plays."""
    startChanged = Signal(float)
    released = Signal(float)

    N = 12

    def __init__(self, parent=None):
        super().__init__(parent)
        self.duration = 0.0
        self.start = 0.0
        self.length = 20.0
        self.playhead = None
        self.thumbs = [None] * self.N
        self.hover_x = None
        self.c = theme_colors(DEFAULT_THEME, DEFAULT_ACCENT)
        self._drag = False
        self.setMouseTracking(True)
        self.setFixedHeight(66)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_colors(self, c):
        self.c = c
        self.update()

    def reset(self, duration):
        self.duration = max(0.0, float(duration or 0))
        self.thumbs = [None] * self.N
        self.playhead = None
        self.start = min(self.start, max(0.0, self.duration - self.length))
        self.update()

    def set_thumb(self, i, data):
        if 0 <= i < self.N and data:
            img = QtGui.QImage()
            if img.loadFromData(data):
                self.thumbs[i] = img
                self.update()

    def thumb_times(self):
        return [(i, (i + 0.5) / self.N * self.duration) for i in range(self.N)]

    def set_window(self, start, length=None):
        if length is not None:
            self.length = float(length)
        self.start = max(0.0, min(float(start), max(0.0, self.duration - self.length)))
        self.update()

    def set_playhead(self, t):
        self.playhead = t
        self.update()

    def _inner(self):
        return QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)

    def _x(self, t):
        r = self._inner()
        return r.left() + (t / self.duration * r.width() if self.duration else 0)

    def _t(self, x):
        r = self._inner()
        return max(0.0, min(self.duration, (x - r.left()) / max(1.0, r.width()) * self.duration))

    def _set_from_x(self, x):
        if not self.duration:
            return
        t = self._t(x) - min(self.length, self.duration) / 2
        self.set_window(t)
        self.startChanged.emit(self.start)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self._drag = True
            self._set_from_x(e.position().x())

    def mouseMoveEvent(self, e):
        self.hover_x = e.position().x()
        if self._drag:
            self._set_from_x(self.hover_x)
        self.update()

    def mouseReleaseEvent(self, e):
        if self._drag:
            self._drag = False
            self.released.emit(self.start)

    def leaveEvent(self, _e):
        self.hover_x = None
        self.update()

    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        p.setRenderHint(AA)
        p.setRenderHint(SMOOTH)
        r = self._inner()
        path = QtGui.QPainterPath()
        path.addRoundedRect(r, 9, 9)
        p.setClipPath(path)
        p.fillRect(r, QtGui.QColor(self.c["video_bg"]))
        if self.duration:
            sw = r.width() / self.N
            for i, img in enumerate(self.thumbs):
                slot = QtCore.QRectF(r.left() + i * sw, r.top(), sw + 0.5, r.height())
                if img is None:
                    p.fillRect(slot.adjusted(1, 1, -1, -1), QtGui.QColor(self.c["panel2"]))
                    continue
                s = img.size().scaled(slot.size().toSize(), Qt.AspectRatioMode.KeepAspectRatioByExpanding)
                src = QtCore.QRectF((s.width() - slot.width()) / 2 * img.width() / s.width(),
                                    (s.height() - slot.height()) / 2 * img.height() / s.height(),
                                    slot.width() * img.width() / s.width(), slot.height() * img.height() / s.height())
                p.drawImage(slot, img, src)
            x0, x1 = self._x(self.start), self._x(min(self.duration, self.start + self.length))
            x1 = max(x1, x0 + 4)
            shade = QtGui.QColor(0, 0, 0, 150)
            p.fillRect(QtCore.QRectF(r.left(), r.top(), x0 - r.left(), r.height()), shade)
            p.fillRect(QtCore.QRectF(x1, r.top(), r.right() - x1, r.height()), shade)
            p.setClipping(False)
            pen = QtGui.QPen(QtGui.QColor(self.c["accent"]), 2.5)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QtCore.QRectF(x0 + 1, r.top() + 1, x1 - x0 - 2, r.height() - 2), 6, 6)
            if self.playhead is not None:
                xp = self._x(self.playhead)
                p.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 2))
                p.drawLine(QtCore.QPointF(xp, r.top() + 3), QtCore.QPointF(xp, r.bottom() - 3))
            label_t = self._t(self.hover_x) if self.hover_x is not None else self.start
            txt = fmt_time(label_t)
            f = font_delta(self.font(), -2, True)
            p.setFont(f)
            fm = QtGui.QFontMetrics(f)
            w, h = fm.horizontalAdvance(txt) + 12, fm.height() + 4
            xl = self.hover_x if self.hover_x is not None else x0
            bx = max(r.left() + 2, min(r.right() - w - 2, xl - w / 2))
            br = QtCore.QRectF(bx, r.top() + 4, w, h)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QtGui.QColor(0, 0, 0, 185))
            p.drawRoundedRect(br, 5, 5)
            p.setPen(QtGui.QColor("#ffffff"))
            p.drawText(br, Qt.AlignmentFlag.AlignCenter, txt)
        else:
            p.setPen(QtGui.QColor(self.c["muted"]))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, "Timeline")
        p.end()


class DropTree(QtWidgets.QTreeWidget):
    paths_dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.empty_color = "#6b7078"
        self.text_color = "#ececee"
        self.line_color = "#272a31"
        self.logo_colors = {}

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            e.ignore()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.paths_dropped.emit(paths)
        e.acceptProposedAction()

    def paintEvent(self, e):
        super().paintEvent(e)
        if self.topLevelItemCount() == 0:
            p = QtGui.QPainter(self.viewport())
            p.setRenderHint(AA)
            r = QtCore.QRectF(self.viewport().rect())
            box = r.adjusted(14, 12, -14, -14)
            if box.height() > 90:
                pen = QtGui.QPen(QtGui.QColor(self.line_color), 1.2, Qt.PenStyle.DashLine)
                pen.setDashPattern([4, 4])
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(box, 12, 12)
            cy = r.center().y()
            mk = QtCore.QRectF(r.center().x() - 20, cy - 52, 40, 40)
            if box.height() > 150:
                paint_logo(p, mk, self.logo_colors, plate=False)
            p.setPen(QtGui.QColor(self.text_color))
            f = font_delta(self.font(), 3, True)
            p.setFont(f)
            p.drawText(QtCore.QRectF(r.left(), cy - 6, r.width(), 26), Qt.AlignmentFlag.AlignCenter,
                       "Drop your raws here")
            f = font_delta(self.font(), -1, False)
            p.setFont(f)
            p.setPen(QtGui.QColor(self.empty_color))
            p.drawText(QtCore.QRectF(r.left(), cy + 22, r.width(), 20), Qt.AlignmentFlag.AlignCenter,
                       "Videos (MKV · MP4 · M2TS …), folders, or a Blu-ray folder with BDMV inside")
            p.end()


class ChannelChips(QtWidgets.QWidget):
    """One toggle button per channel of the selected audio track."""
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lay = QtWidgets.QHBoxLayout(self)
        self.lay.setContentsMargins(0, 3, 4, 3)
        self.lay.setSpacing(3)
        self.names = []
        self.buttons = []

    def set_channels(self, names):
        while self.lay.count():
            item = self.lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self.names = list(names)
        self.buttons = []
        for n in self.names:
            b = QtWidgets.QPushButton(ch_short(n))
            b.setObjectName("chan")
            b.setCheckable(True)
            b.setChecked(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            tip(b, CH_LONG.get(n, "Channel") + f"  ({n})", "Click to leave this channel out (or back in).")
            b.toggled.connect(self._on_toggle)
            self.lay.addWidget(b)
            self.buttons.append(b)
        self.lay.addStretch(1)
        self.changed.emit()

    def _on_toggle(self, checked):
        if not checked and not any(b.isChecked() for b in self.buttons):
            btn = self.sender()
            btn.blockSignals(True)
            btn.setChecked(True)
            btn.blockSignals(False)
            return
        self.changed.emit()

    def selected(self):
        return [i for i, b in enumerate(self.buttons) if b.isChecked()]

    def all_selected(self):
        return len(self.selected()) == len(self.buttons)

    def selected_names(self):
        return {self.names[i] for i in self.selected()}

    def set_selected_names(self, names):
        for b, n in zip(self.buttons, self.names):
            b.blockSignals(True)
            b.setChecked(n in names)
            b.blockSignals(False)
        if not self.selected():
            for b in self.buttons:
                b.blockSignals(True)
                b.setChecked(True)
                b.blockSignals(False)
        self.changed.emit()

    def set_locked(self, locked):
        for b in self.buttons:
            b.setEnabled(not locked)




# ----------------------------------------------------------------------------
# UI: audio tracks of one file (editor under the list)
# ----------------------------------------------------------------------------

CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"


def track_num(i):
    return CIRCLED[i] if 0 <= i < len(CIRCLED) else f"{i + 1}."


class TrackRow(QtWidgets.QFrame):
    changed = Signal()
    remove = Signal(object)
    up = Signal(object)
    focused = Signal(object)

    def __init__(self, info, track, parent=None):
        super().__init__(parent)
        self.setObjectName("trackrow")
        self.info = info
        self._busy = True
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(8, 3, 4, 3)
        lay.setSpacing(6)
        self.num = label("", "tracknum")
        self.num.setFixedWidth(20)
        lay.addWidget(self.num)
        self.src = tip(QtWidgets.QComboBox(), "track_src")
        self.src.setObjectName("cell")
        for a in info["audio"]:
            self.src.addItem(f"#{a['a'] + 1} · {LANG_NAMES.get(a['lang'], a['lang'])} · {audio_label(a).split(' · ', 2)[-1]}",
                             a["a"])
        self.src.setFixedWidth(262)
        lay.addWidget(self.src)
        self.chips = ChannelChips()
        tip(self.chips, "track_ch")
        lay.addWidget(self.chips, 1)
        self.content = tip(QtWidgets.QComboBox(), "track_content")
        self.content.setObjectName("cell")
        for k, text in CONTENTS:
            self.content.addItem(text, k)
            self.content.setItemData(self.content.count() - 1, CONTENT_TIP[k], Qt.ItemDataRole.ToolTipRole)
        self.content.setFixedWidth(190)
        lay.addWidget(self.content)
        self.btn_up = tip(QtWidgets.QPushButton("↑"), "Move up", "Puts this track one place earlier in the file.")
        self.btn_del = tip(QtWidgets.QPushButton("✕"), "Remove track", "")
        for b in (self.btn_up, self.btn_del):
            b.setObjectName("rowbtn")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            sp = b.sizePolicy()
            sp.setRetainSizeWhenHidden(True)      # rows stay aligned
            b.setSizePolicy(sp)
            lay.addWidget(b)
        self.btn_up.clicked.connect(lambda: self.up.emit(self))
        self.btn_del.clicked.connect(lambda: self.remove.emit(self))
        self.set_track(track)
        self.src.currentIndexChanged.connect(self._src_changed)
        self.chips.changed.connect(self._changed)
        self.content.currentIndexChanged.connect(self._changed)
        for w in (self.src, self.content):
            w.installEventFilter(self)
        self._busy = False

    def eventFilter(self, obj, ev):
        if ev.type() == QtCore.QEvent.Type.FocusIn:
            self.focused.emit(self)
        return False

    def mousePressEvent(self, e):
        self.focused.emit(self)
        super().mousePressEvent(e)

    def set_track(self, t):
        self._busy = True
        a = max(0, min(int(t.get("a", 0)), len(self.info["audio"]) - 1))
        self.src.setCurrentIndex(a)
        self.chips.set_channels(self.info["audio"][a]["names"])
        if t.get("ch"):
            self.chips.set_selected_names(set(t["ch"]))
        i = self.content.findData(t.get("content", "orig"))
        self.content.setCurrentIndex(max(0, i))
        self._busy = False

    def track(self):
        names = self.chips.names
        sel = self.chips.selected_names()
        return {"a": int(self.src.currentData()), "ch": None if len(sel) == len(names) else
                [n for n in names if n in sel], "content": self.content.currentData()}

    def _src_changed(self, _i):
        if self._busy:
            return
        self._busy = True
        self.chips.set_channels(self.info["audio"][int(self.src.currentData())]["names"])
        self._busy = False
        self.changed.emit()

    def _changed(self, *_):
        if not self._busy:
            self.changed.emit()

    def set_locked(self, locked):
        for w in (self.src, self.content, self.btn_up, self.btn_del):
            w.setEnabled(not locked)
        self.chips.set_locked(locked)


class TrackEditor(QtWidgets.QFrame):
    """The output audio tracks of the selected file: source track + channels + original / AI each."""
    changed = Signal()
    use_all = Signal()
    focused = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("subpanel")
        self.info = None
        self.rows = []
        self._locked = False
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(12, 9, 10, 10)
        v.setSpacing(6)
        h = QtWidgets.QHBoxLayout()
        h.setSpacing(8)
        h.addWidget(tip(section("Audio tracks"), "tracks"))
        self.lbl_name = label("", "muted")
        self.lbl_name.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        h.addWidget(self.lbl_name, 1)
        self.btn_add = tip(QtWidgets.QPushButton("+ Add track"), "track_add")
        self.btn_all = tip(QtWidgets.QPushButton("Use for all files"), "track_all")
        for b in (self.btn_add, self.btn_all):
            b.setObjectName("chip")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            h.addWidget(b)
        v.addLayout(h)
        self.box = QtWidgets.QVBoxLayout()
        self.box.setSpacing(4)
        v.addLayout(self.box)
        self.lbl_empty = label("Select a file in the list to set up its audio tracks.", "hint")
        v.addWidget(self.lbl_empty)
        self.btn_add.clicked.connect(self._add)
        self.btn_all.clicked.connect(self.use_all.emit)
        self._sync()

    def set_tracks(self, info, tracks, name=""):
        self.info = info
        for r in self.rows:
            r.hide()
            r.setParent(None)
            r.deleteLater()
        self.rows = []
        if info is not None:
            for t in tracks:
                self._make_row(t)
        self.lbl_name.setText(name)
        self._sync()

    def _make_row(self, t):
        r = TrackRow(self.info, t)
        r.changed.connect(self.changed.emit)
        r.remove.connect(self._remove)
        r.up.connect(self._up)
        r.focused.connect(lambda row: self.focused.emit(self.rows.index(row)) if row in self.rows else None)
        r.set_locked(self._locked)
        self.rows.append(r)
        self.box.addWidget(r)
        return r

    def tracks(self):
        return [r.track() for r in self.rows]

    def _add(self):
        if self.info is None:
            return
        last = self.rows[-1].track() if self.rows else {"a": 0, "ch": None, "content": "orig"}
        used = {(r.track()["a"], r.track()["content"]) for r in self.rows}
        t = dict(last, ch=None, content="orig")
        if (t["a"], "orig") in used:      # original of this track is there -> next audio track of the source
            for a in self.info["audio"]:
                if (a["a"], "orig") not in used:
                    t["a"] = a["a"]
                    break
        self._make_row(t)
        self._sync()
        self.changed.emit()

    def _remove(self, row):
        if len(self.rows) <= 1 or row not in self.rows:
            return
        self.rows.remove(row)
        row.hide()
        row.setParent(None)
        row.deleteLater()
        self._sync()
        self.changed.emit()

    def _up(self, row):
        i = self.rows.index(row) if row in self.rows else 0
        if i <= 0:
            return
        self.rows[i - 1], self.rows[i] = self.rows[i], self.rows[i - 1]
        for r in self.rows:
            self.box.removeWidget(r)
        for r in self.rows:
            self.box.addWidget(r)
        self._sync()
        self.changed.emit()

    def _sync(self):
        has = self.info is not None
        for i, r in enumerate(self.rows):
            r.num.setText(track_num(i))
            r.btn_up.setVisible(i > 0)
            r.btn_del.setVisible(len(self.rows) > 1)
        self.lbl_empty.setVisible(not has)
        self.btn_add.setEnabled(has and not self._locked)
        self.btn_all.setEnabled(has and not self._locked)

    def set_locked(self, locked):
        self._locked = locked
        for r in self.rows:
            r.set_locked(locked)
        self._sync()
# ----------------------------------------------------------------------------
# UI: Blu-ray title picker
# ----------------------------------------------------------------------------

class ScanThread(QtCore.QThread):
    scanned = Signal(object, object)   # discs, errors

    def __init__(self, bdmvs, parent=None):
        super().__init__(parent)
        self.bdmvs = list(bdmvs)

    def run(self):
        discs, errors = [], []
        for b in self.bdmvs:
            try:
                d = scan_disc(b)
                if d["titles"]:
                    discs.append(d)
                else:
                    errors.append(f"{b}: no titles found")
            except Exception as e:
                errors.append(f"{b}: {e}")
                write_log_file(f"Blu-ray scan failed: {b}\n{traceback.format_exc()}")
        self.scanned.emit(discs, errors)


def _title_order(t):
    kind = t.get("kind")
    hidden = 1 if (t.get("short") or t.get("dup_of")) else 0
    rank = {"main": 0, "episode": 1, "playall": 2}.get(kind, 3)
    return (hidden, rank, t["id"] if rank in (1,) else "", -t["duration"], t["id"])


class BluRayDialog(QtWidgets.QDialog):
    """Lists the playlists of one or more Blu-ray folders; the user ticks the titles to convert."""
    C_TITLE, C_LEN, C_AUDIO, C_SUBS, C_CLIPS, C_SIZE = range(6)

    def __init__(self, parent, discs, list_dir, colors):
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} – Blu-ray titles")
        self.resize(1180, 660)
        self.discs, self.list_dir, self.c = discs, Path(list_dir), colors
        self.srcs = {}
        self._req = 0
        self._threads = []
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(12)
        lay.addWidget(label("Blu-ray titles", "h2"))
        n_disc = len(discs)
        sub = (f"{discs[0]['label']}" if n_disc == 1 else f"{n_disc} discs") + \
            "  ·  Tick what you want to convert. Menus, logos and copies are hidden."
        sl = label(sub, "sub")
        sl.setWordWrap(True)
        lay.addWidget(sl)

        body = QtWidgets.QHBoxLayout()
        body.setSpacing(14)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setColumnCount(6)
        self.tree.setHeaderLabels(["TITLE", "LENGTH", "AUDIO", "SUBS", "CLIPS", "SIZE"])
        self.tree.setRootIsDecorated(n_disc > 1)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        hdr = self.tree.header()
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(self.C_TITLE, QtWidgets.QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(self.C_AUDIO, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.tree.setColumnWidth(self.C_TITLE, 260)
        self.tree.setColumnWidth(self.C_LEN, 76)
        self.tree.setColumnWidth(self.C_SUBS, 90)
        self.tree.setColumnWidth(self.C_CLIPS, 120)
        self.tree.setColumnWidth(self.C_SIZE, 80)
        tip(self.tree, "Titles", "Each title is a playlist of the disc. 'Main feature' is the longest one. "
                                 "Click a row to see a frame of it on the right.")
        body.addWidget(self.tree, 1)

        side = QtWidgets.QVBoxLayout()
        side.setSpacing(10)
        self.poster = PosterView()
        self.poster.set_colors(colors)
        self.poster.setFixedSize(340, 191)
        self.poster.set_text("Select a title")
        side.addWidget(self.poster)
        self.info = label("", "info")
        self.info.setWordWrap(True)
        self.info.setTextFormat(Qt.TextFormat.RichText)
        self.info.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.info.setFixedWidth(340)
        side.addWidget(self.info, 1)
        body.addLayout(side)
        lay.addLayout(body, 1)

        bot = QtWidgets.QHBoxLayout()
        self.cb_all = QtWidgets.QCheckBox("Show short titles and copies")
        tip(self.cb_all, "Show everything", f"Also lists titles shorter than {int(SHORT_TITLE)} s (menus, logos, "
                                            "trailers) and playlists that are exact copies of another one.")
        self.cb_all.toggled.connect(self._apply_filter)
        bot.addWidget(self.cb_all)
        bot.addStretch(1)
        self.lbl_sel = label("", "muted")
        bot.addWidget(self.lbl_sel)
        bot.addSpacing(10)
        cancel = QtWidgets.QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.btn_add = QtWidgets.QPushButton("Add")
        self.btn_add.setObjectName("primary")
        self.btn_add.setMinimumWidth(170)
        self.btn_add.clicked.connect(self.accept)
        bot.addWidget(cancel)
        bot.addWidget(self.btn_add)
        lay.addLayout(bot)

        self._fill()
        self.tree.itemChanged.connect(self._count)
        self.tree.currentItemChanged.connect(self._on_current)
        self._apply_filter()
        first = self._first_checked()
        if first is not None:
            self.tree.setCurrentItem(first)
        self._count()

    # -- content
    def _fill(self):
        episodes = any(t.get("kind") == "episode" for d in self.discs for t in d["titles"])
        longest = None
        if not episodes:
            mains = [(di, t) for di, d in enumerate(self.discs) for t in d["titles"] if t.get("kind") == "main"]
            if mains:
                longest = max(mains, key=lambda x: x[1]["duration"])
        self.tree.blockSignals(True)
        multi = len(self.discs) > 1
        for di, d in enumerate(self.discs):
            parent = None
            if multi:
                parent = QtWidgets.QTreeWidgetItem([d["label"]])
                f = parent.font(0)
                f.setBold(True)
                parent.setFont(0, f)
                parent.setFlags(parent.flags() | Qt.ItemFlag.ItemIsAutoTristate | Qt.ItemFlag.ItemIsUserCheckable)
                parent.setToolTip(0, d["bdmv"])
                self.tree.addTopLevelItem(parent)
                parent.setFirstColumnSpanned(True)
                parent.setExpanded(True)
            for ti in sorted(range(len(d["titles"])), key=lambda i: _title_order(d["titles"][i])):
                t = d["titles"][ti]
                tag = title_tag(t)
                it = QtWidgets.QTreeWidgetItem([
                    f"{t['id']}" + (f"   ·  {tag}" if tag else ""), fmt_time(t["duration"]),
                    bd_audio_summary(t), ", ".join(dict.fromkeys(s["lang"] for s in t["subs"])) or "–",
                    ", ".join(t["clips"][:3]) + (f" +{len(t['clips']) - 3}" if len(t["clips"]) > 3 else ""),
                    fmt_size(t.get("size"))])
                it.setData(0, Qt.ItemDataRole.UserRole, (di, ti))
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                pre = (t.get("kind") == "episode") if episodes else (longest is not None and longest == (di, t))
                it.setCheckState(0, Qt.CheckState.Checked if pre else Qt.CheckState.Unchecked)
                if t.get("kind") in ("main", "episode"):
                    it.setForeground(0, QtGui.QBrush(QtGui.QColor(self.c["accent_text"])))
                if t.get("short") or t.get("dup_of"):
                    for col in range(6):
                        it.setForeground(col, QtGui.QBrush(QtGui.QColor(self.c["muted"])))
                for col in range(1, 6):
                    it.setTextAlignment(col, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                it.setToolTip(self.C_AUDIO, "<br>".join(
                    f"{k + 1} · {a['lang']} ({LANG_NAMES.get(a['lang'], a['lang'])}) · {a['codec']} · {a['layout']}"
                    for k, a in enumerate(t["audio"])) or "")
                if parent is not None:
                    parent.addChild(it)
                else:
                    self.tree.addTopLevelItem(it)
        self.tree.blockSignals(False)

    def _title_items(self):
        out = []
        it = QtWidgets.QTreeWidgetItemIterator(self.tree)
        while it.value():
            item = it.value()
            if item.data(0, Qt.ItemDataRole.UserRole) is not None:
                out.append(item)
            it += 1
        return out

    def _first_checked(self):
        for it in self._title_items():
            if it.checkState(0) == Qt.CheckState.Checked:
                return it
        items = [i for i in self._title_items() if not i.isHidden()]
        return items[0] if items else None

    def _apply_filter(self, *_):
        show = self.cb_all.isChecked()
        for it in self._title_items():
            di, ti = it.data(0, Qt.ItemDataRole.UserRole)
            t = self.discs[di]["titles"][ti]
            hide = (t.get("short") or t.get("dup_of")) and not show
            if hide and it.checkState(0) == Qt.CheckState.Checked:
                hide = False
            it.setHidden(bool(hide))
        for i in range(self.tree.topLevelItemCount()):   # disc rows without visible titles
            top = self.tree.topLevelItem(i)
            if top.data(0, Qt.ItemDataRole.UserRole) is None and top.childCount():
                top.setHidden(all(top.child(k).isHidden() for k in range(top.childCount())))
        self._count()

    def _count(self, *_):
        sel = self.selected()
        total = sum(t["duration"] for _, t in sel)
        hidden = sum(1 for i in self._title_items() if i.isHidden())
        self.lbl_sel.setText(f"{len(sel)} selected · {fmt_time(total)}" + (f"  ·  {hidden} hidden" if hidden else ""))
        self.btn_add.setText(f"Add {len(sel)} title{'s' if len(sel) != 1 else ''}")
        self.btn_add.setEnabled(bool(sel))

    def selected(self):
        out = []
        for it in self._title_items():
            if it.checkState(0) == Qt.CheckState.Checked:
                di, ti = it.data(0, Qt.ItemDataRole.UserRole)
                out.append((self.discs[di], self.discs[di]["titles"][ti]))
        return out

    def source_for(self, disc, t):
        key = (disc["bdmv"], t["id"])
        if key not in self.srcs:
            self.srcs[key] = bd_source(disc, t, self.list_dir)
        return self.srcs[key]

    # -- side panel
    def _on_current(self, cur, _prev=None):
        data = cur.data(0, Qt.ItemDataRole.UserRole) if cur is not None else None
        if data is None:
            return
        di, ti = data
        d, t = self.discs[di], self.discs[di]["titles"][ti]
        tag = title_tag(t)
        lines = [f"<span style='font-size:15px; color:{self.c['text']}'><b>Title {t['id']}</b></span>"
                 + (f" &nbsp;·&nbsp; <span style='color:{self.c['accent_text']}'>{_esc(tag)}</span>" if tag else ""),
                 f"{fmt_time(t['duration'])} &nbsp;·&nbsp; {fmt_size(t.get('size'))} &nbsp;·&nbsp; "
                 f"{len(t['clips'])} clip{'s' if len(t['clips']) != 1 else ''} ({_esc(', '.join(t['clips'][:6]))})"]
        if t.get("video"):
            lines.append(f"<br><b>Video</b> &nbsp;{_esc(t['video'].get('codec', ''))} {_esc(t['video'].get('res', ''))}")
        if t["audio"]:
            lines.append("<br><b>Audio</b>")
            for k, a in enumerate(t["audio"]):
                lines.append(f"{k + 1} &nbsp;·&nbsp; {_esc(LANG_NAMES.get(a['lang'], a['lang']))} "
                             f"<span style='color:{self.c['muted']}'>({a['lang']})</span> &nbsp;·&nbsp; "
                             f"{_esc(a['codec'])} &nbsp;·&nbsp; {_esc(a['layout'])}")
        if t["subs"]:
            lines.append(f"<br><b>Subtitles</b> &nbsp;{_esc(', '.join(s['lang'] for s in t['subs']))}")
        if t.get("no_playlist"):
            lines.append("<br>No playlist found – this is a single clip.")
        lines.append(f"<br><span style='color:{self.c['muted']}'>{_esc(d['label'])}</span>")
        self.info.setText("<br>".join(lines))
        self._req += 1
        self.poster.img = None
        self.poster.set_busy("Loading frame …")
        th = FrameThread(self._req, self.source_for(d, t), [(0, max(0.0, t["duration"] * 0.3))], 480, self)
        th.frame.connect(self._on_frame)
        th.finished.connect(lambda th=th: self._threads.remove(th) if th in self._threads else None)
        self._threads.append(th)
        th.start()

    def _on_frame(self, req, _tag, data):
        if req != self._req:
            return
        self.poster.set_busy(None)
        if data:
            self.poster.set_image(data)
        else:
            self.poster.clear("No picture")

    def done(self, r):
        for th in list(self._threads):
            th.wait(3000)
        super().done(r)

    def showEvent(self, e):
        super().showEvent(e)
        set_dark_titlebar(self, self.c["dark"])


# ----------------------------------------------------------------------------
# UI: settings (appearance, help, updates)
# ----------------------------------------------------------------------------

def theme_preview(base, accent, w=96, h=58):
    """Small picture of a color set for the theme cards."""
    c = theme_colors(CUSTOM_THEME, accent, base)
    pm = QtGui.QPixmap(w * 2, h * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.GlobalColor.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(AA)
    r = QtCore.QRectF(0.5, 0.5, w - 1, h - 1)
    p.setPen(QtGui.QPen(QtGui.QColor(c["border"]), 1))
    p.setBrush(QtGui.QColor(c["bg"]))
    p.drawRoundedRect(r, 8, 8)
    p.setBrush(QtGui.QColor(c["panel"]))
    p.drawRoundedRect(QtCore.QRectF(7, 7, w * 0.55, h - 14), 5, 5)
    p.drawRoundedRect(QtCore.QRectF(w * 0.55 + 12, 7, w * 0.45 - 19, h - 14), 5, 5)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QtGui.QColor(c["text"]))
    p.drawRoundedRect(QtCore.QRectF(12, 13, w * 0.3, 4), 2, 2)
    p.setBrush(QtGui.QColor(c["muted"]))
    p.drawRoundedRect(QtCore.QRectF(12, 22, w * 0.42, 3), 1.5, 1.5)
    p.drawRoundedRect(QtCore.QRectF(12, 29, w * 0.36, 3), 1.5, 1.5)
    p.setBrush(QtGui.QColor(c["accent"]))
    p.drawRoundedRect(QtCore.QRectF(w * 0.55 + 16, h - 20, w * 0.45 - 27, 8), 4, 4)
    p.end()
    return QtGui.QIcon(pm)


def color_icon(col, size=16):
    pm = QtGui.QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.GlobalColor.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(AA)
    p.setPen(QtGui.QPen(QtGui.QColor(127, 127, 127, 120), 1))
    p.setBrush(QtGui.QColor(col))
    p.drawRoundedRect(QtCore.QRectF(0.5, 0.5, size - 1, size - 1), 4, 4)
    p.end()
    return QtGui.QIcon(pm)


class RepairDialog(QtWidgets.QDialog):
    """Settings -> Repair: runs RepairThread, shows every check with its result."""

    def __init__(self, main, parent=None):
        super().__init__(parent or main)
        self.main = main
        self.setWindowTitle(f"{APP_NAME} – Repair")
        self.setModal(True)
        self.resize(720, 480)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 18)
        lay.setSpacing(10)
        hd = QtWidgets.QHBoxLayout()
        hd.setSpacing(10)
        logo = LogoMark(30)
        logo.set_colors(main.c)
        hd.addWidget(logo)
        hd.addWidget(label("Repair", "h2"))
        hd.addStretch(1)
        lay.addLayout(hd)
        intro = label("RawPrep checks its own file, the Python packages, FFmpeg, the AI models, shortcuts and "
                      "settings, fixes what it can and cleans up leftovers. Your videos, exports and settings stay.",
                      "hint")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(["CHECK", "RESULT"])
        self.tree.setRootIsDecorated(False)
        self.tree.setColumnWidth(0, 190)
        self.tree.setWordWrap(True)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.items = {}
        for key, text in REPAIR_CHECKS:
            it = QtWidgets.QTreeWidgetItem([text, "waiting"])
            it.setIcon(0, make_icon("dot", main.c["border_hi"], 12))
            it.setForeground(1, QtGui.QBrush(QtGui.QColor(main.c["muted"])))
            self.tree.addTopLevelItem(it)
            self.items[key] = it
        lay.addWidget(self.tree, 1)
        self.pb = QtWidgets.QProgressBar()
        self.pb.setRange(0, 0)
        self.pb.setTextVisible(False)
        lay.addWidget(self.pb)
        self.lbl = label("Checking …", "hint")
        self.lbl.setWordWrap(True)
        lay.addWidget(self.lbl)
        bot = QtWidgets.QHBoxLayout()
        self.btn_setup = tip(QtWidgets.QPushButton("Run full setup …"), "Run full setup",
                             "Downloads the newest setup from GitHub and runs it: Python environment, PyTorch for "
                             "your graphics card, packages, FFmpeg, model and shortcuts are checked and put in again "
                             "where needed. Settings, models and exports stay.")
        self.btn_setup.setObjectName("chip")
        self.btn_setup.clicked.connect(self._full_setup)
        bot.addWidget(self.btn_setup)
        bot.addStretch(1)
        self.btn_restart = QtWidgets.QPushButton("Restart RawPrep")
        self.btn_restart.setObjectName("accent")
        self.btn_restart.clicked.connect(self._restart)
        self.btn_restart.hide()
        bot.addWidget(self.btn_restart)
        self.btn_close = QtWidgets.QPushButton("Close")
        self.btn_close.setObjectName("primary")
        self.btn_close.setMinimumWidth(110)
        self.btn_close.clicked.connect(self.accept)
        bot.addWidget(self.btn_close)
        lay.addLayout(bot)
        self.res = None
        self.th = RepairThread(main.session_dir, main.ed_out.text().strip() if main.worker is None else "", self)
        self.th.item.connect(self._on_item)
        self.th.done.connect(self._on_done)
        QtCore.QTimer.singleShot(150, self.th.start)

    def _on_item(self, key, state, text):
        it = self.items.get(key)
        if it is None:
            return
        c = self.main.c
        col = {"run": c["warn"], "ok": c["accent_text"], "fixed": c["accent_text"], "warn": c["warn"],
               "err": c["err"]}.get(state, c["muted"])
        mark = {"ok": "✓  ", "fixed": "✓  fixed – ", "warn": "!  ", "err": "✗  "}.get(state, "")
        it.setText(1, mark + text)
        it.setToolTip(1, text)
        it.setIcon(0, make_icon("dot", col, 12))
        it.setForeground(1, QtGui.QBrush(QtGui.QColor(col if state != "ok" else c["text"])))

    def _on_done(self, res):
        self.res = res
        self.pb.setRange(0, 1)
        self.pb.setValue(1)
        n_fix, n_bad = res.get("fixed", 0), res.get("problems", 0)
        if res.get("setup"):
            txt = ("Some things can only be fixed by the full setup – click “Run full setup …”. It loads the newest "
                   "setup from GitHub and puts in again what is missing (PyTorch for your graphics card, packages, "
                   "FFmpeg, shortcuts).")
            state = "warn"
            self.btn_setup.setObjectName("accent")
            repolish(self.btn_setup)
        elif n_fix:
            txt = f"Done – {n_fix} thing{'s' if n_fix != 1 else ''} fixed."
            state = "ok"
        elif n_bad:
            txt = "Done – see the notes above."
            state = "warn"
        else:
            txt = "Everything is fine."
            state = "ok"
        if res.get("restart"):
            txt += " Restart RawPrep to use the repaired app file."
            self.btn_restart.show()
        self.lbl.setText(txt)
        set_state(self.lbl, state)
        self.main.apply_theme(self.main.theme, self.main.accent, save=False)   # style pictures again

    def _full_setup(self):
        if self.main.worker is not None:
            QtWidgets.QMessageBox.information(self, APP_NAME, "Please wait until the export is finished.")
            return
        q = QtWidgets.QMessageBox.question(
            self, APP_NAME, "RawPrep closes, loads the newest setup from GitHub and runs it.\n\n"
                            "It keeps your settings, AI models and the Python environment and only puts in again "
                            "what is missing or broken (PyTorch for your graphics card, packages, FFmpeg, shortcuts)."
                            "\n\nContinue?")
        if q != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        self.btn_setup.setEnabled(False)
        self.lbl.setText("Downloading the setup …")
        set_state(self.lbl, "")
        th = FullSetupThread(self)
        th.ok.connect(self._setup_started)
        th.failed.connect(lambda msg: (self.btn_setup.setEnabled(True), self.lbl.setText("Setup download failed: " + msg),
                                       set_state(self.lbl, "error")))
        self._setup_th = th
        th.start()

    def _setup_started(self, path):
        self.lbl.setText("The setup starts as soon as RawPrep has closed …")
        self.accept()
        QtCore.QTimer.singleShot(200, self.main.close)

    def _restart(self):
        self.main._restart_path = str(Path(__file__).resolve())
        self.accept()
        QtCore.QTimer.singleShot(200, self.main.close)

    def done(self, r):
        if self.th.isRunning():
            if QtWidgets.QMessageBox.question(self, APP_NAME, "The repair is still running. Close anyway?") \
                    != QtWidgets.QMessageBox.StandardButton.Yes:
                return
            self.th.wait(3000)
        super().done(r)

    def showEvent(self, e):
        super().showEvent(e)
        set_dark_titlebar(self, self.main.c["dark"])


class SettingsDialog(QtWidgets.QDialog):
    def __init__(self, main, page=0):
        super().__init__(main)
        self.main = main
        self.setWindowTitle(f"{APP_NAME} – Settings")
        self.setModal(True)
        self.resize(680, 640)
        self.theme, self.accent = main.theme, main.accent
        self.custom = dict(main.custom) if main.custom else None
        self._threads = []
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 18)
        lay.setSpacing(10)
        hd = QtWidgets.QHBoxLayout()
        hd.setSpacing(10)
        self.logo = LogoMark(30)
        self.logo.set_colors(main.c)
        hd.addWidget(self.logo)
        hd.addWidget(label("Settings", "h2"))
        hd.addStretch(1)
        lay.addLayout(hd)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.addTab(self._appearance(), "Appearance")
        self.tabs.addTab(self._general(), "General")
        self.tabs.addTab(self._updates(), "Updates")
        lay.addWidget(self.tabs, 1)
        bot = QtWidgets.QHBoxLayout()
        bot.addWidget(label(f"{APP_NAME} {APP_VERSION}  ·  tfrog", "muted"))
        bot.addStretch(1)
        done = QtWidgets.QPushButton("Done")
        done.setObjectName("primary")
        done.setMinimumWidth(120)
        done.clicked.connect(self.accept)
        bot.addWidget(done)
        lay.addLayout(bot)
        self._sync()
        self.tabs.setCurrentIndex(page)
        if main.update_result:
            self.show_result(main.update_result)
        else:
            QtCore.QTimer.singleShot(200, self._check)

    # -- appearance
    def _appearance(self):
        outer = QtWidgets.QScrollArea()
        outer.setObjectName("plain")
        outer.setWidgetResizable(True)
        outer.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        w = QtWidgets.QWidget()
        w.setObjectName("cardInner")
        outer.setWidget(w)
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(2, 14, 8, 2)
        lay.setSpacing(10)

        lay.addWidget(section("Theme"))
        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)
        self.theme_group = QtWidgets.QButtonGroup(self)
        self.theme_cards = {}
        names = list(THEMES) + [CUSTOM_THEME]
        for i, name in enumerate(names):
            b = QtWidgets.QToolButton()
            b.setText(name)
            b.setObjectName("themecard")
            b.setCheckable(True)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setIconSize(QtCore.QSize(96, 58))
            b.setFixedSize(112, 96)
            b.clicked.connect(lambda _=False, n=name: self._pick_theme(n))
            self.theme_group.addButton(b)
            grid.addWidget(b, i // 5, i % 5)
            self.theme_cards[name] = b
        tip(self.theme_cards[CUSTOM_THEME], "Custom", "Your own colors – change any of them below.")
        gw = QtWidgets.QHBoxLayout()
        gw.addLayout(grid)
        gw.addStretch(1)
        lay.addLayout(gw)

        lay.addSpacing(4)
        lay.addWidget(section("Accent color"))
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(8)
        self.group = QtWidgets.QButtonGroup(self)
        self.swatches = {}
        for name, col in ACCENTS:
            b = QtWidgets.QPushButton()
            b.setObjectName("swatch")
            b.setCheckable(True)
            tip(b, name)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(f"background: {col};")
            b.clicked.connect(lambda _=False, c=col: self._accent(c))
            self.group.addButton(b)
            row.addWidget(b)
            self.swatches[col.lower()] = b
        row.addSpacing(6)
        self.btn_custom = tip(QtWidgets.QPushButton("Own …"), "Own accent color",
                              "Pick any color for buttons, highlights, progress bars and the logo.")
        self.btn_custom.setObjectName("chip")
        self.btn_custom.clicked.connect(self._custom)
        row.addWidget(self.btn_custom)
        self.lbl_hex = label("", "mono")
        row.addWidget(self.lbl_hex)
        row.addStretch(1)
        lay.addLayout(row)

        lay.addSpacing(4)
        head = QtWidgets.QHBoxLayout()
        head.addWidget(section("Your colors"))
        head.addStretch(1)
        self.btn_copy = tip(QtWidgets.QPushButton("Copy"), "Copy colors",
                            "Copies your colors as a short text – send it to a friend, they paste it here.")
        self.btn_paste = tip(QtWidgets.QPushButton("Paste"), "Paste colors",
                             "Uses colors that someone copied in RawPrep (text starting with “rawprep-colors:”).")
        for b in (self.btn_copy, self.btn_paste):
            b.setObjectName("chip")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            head.addWidget(b)
        self.btn_copy.clicked.connect(self._copy_colors)
        self.btn_paste.clicked.connect(self._paste_colors)
        lay.addLayout(head)
        cg = QtWidgets.QGridLayout()
        cg.setHorizontalSpacing(10)
        cg.setVerticalSpacing(8)
        self.color_btns = {}
        for i, (key, text) in enumerate(BASE_KEYS):
            b = QtWidgets.QPushButton()
            b.setObjectName("colorbtn")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setMinimumWidth(130)
            tip(b, text, "Click to change. The theme switches to “Custom”, lighter / darker shades follow by themselves.")
            b.clicked.connect(lambda _=False, k=key, t=text: self._edit_color(k, t))
            cg.addWidget(label(text, "field"), i // 2, (i % 2) * 2)
            cg.addWidget(b, i // 2, (i % 2) * 2 + 1)
            self.color_btns[key] = b
        cg.setColumnStretch(1, 1)
        cg.setColumnStretch(3, 1)
        lay.addLayout(cg)
        self.lbl_colors = label("", "hint")
        self.lbl_colors.setWordWrap(True)
        lay.addWidget(self.lbl_colors)
        lay.addStretch(1)
        reset = tip(QtWidgets.QPushButton("Reset appearance"), "Reset", "Dark theme, lime accent.")
        reset.setObjectName("ghost")
        reset.clicked.connect(self._reset)
        rr = QtWidgets.QHBoxLayout()
        rr.addWidget(reset)
        rr.addStretch(1)
        lay.addLayout(rr)
        self._refresh_cards()
        return outer

    def _base(self):
        return theme_base(self.theme, self.custom)

    def _refresh_cards(self):
        for name, b in self.theme_cards.items():
            base = (self.custom or self._base()) if name == CUSTOM_THEME else THEMES[name]
            b.setIcon(theme_preview(base, self.accent))

    def _apply(self):
        self.main.apply_theme(self.theme, self.accent, custom=self.custom if self.theme == CUSTOM_THEME else None)
        self.logo.set_colors(self.main.c)
        set_dark_titlebar(self, self.main.c["dark"])
        self._sync()

    def _pick_theme(self, name):
        if name == CUSTOM_THEME and not self.custom:
            self.custom = dict(self._base())        # start from the colors you see now
        self.theme = name
        self._apply()

    def _edit_color(self, key, text):
        base = dict(self._base())
        col = QtWidgets.QColorDialog.getColor(QtGui.QColor(base[key]), self, text)
        if not col.isValid():
            return
        base[key] = col.name().lower()
        self.custom = base
        self.theme = CUSTOM_THEME
        self._apply()

    def _copy_colors(self):
        QtWidgets.QApplication.clipboard().setText(theme_code(self._base(), self.accent))
        self.lbl_colors.setText("Copied – paste it anywhere (chat, notes …).")
        set_state(self.lbl_colors, "ok")

    def _paste_colors(self):
        res = parse_theme_code(QtWidgets.QApplication.clipboard().text())
        if not res:
            self.lbl_colors.setText("The clipboard has no RawPrep colors (“rawprep-colors:#…,#…”).")
            set_state(self.lbl_colors, "warn")
            return
        self.custom, self.accent = res
        self.theme = CUSTOM_THEME
        self._apply()
        self.lbl_colors.setText("Colors pasted.")
        set_state(self.lbl_colors, "ok")

    def _reset(self):
        self.theme, self.accent = DEFAULT_THEME, DEFAULT_ACCENT
        self._apply()

    def _sync(self):
        for name, b in self.theme_cards.items():
            b.setChecked(name == self.theme)
        b = self.swatches.get(self.accent.lower())
        self.group.setExclusive(False)
        for s in self.swatches.values():
            s.setChecked(False)
        self.group.setExclusive(True)
        if b:
            b.setChecked(True)
        self.lbl_hex.setText(self.accent.upper())
        base = self._base()
        for k, btn in self.color_btns.items():
            btn.setIcon(color_icon(base[k]))
            btn.setText("  " + base[k].upper())
        self._refresh_cards()
        if not self.lbl_colors.property("state"):
            self.lbl_colors.setText("Theme: " + self.theme + ("  ·  your own colors" if self.theme == CUSTOM_THEME
                                                              else "  ·  change any color to make it yours"))

    def _accent(self, col):
        self.accent = col
        self._apply()

    def _custom(self):
        col = QtWidgets.QColorDialog.getColor(QtGui.QColor(self.accent), self, "Accent color")
        if col.isValid():
            self._accent(col.name())

    # -- general
    def _general(self):
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(2, 14, 2, 2)
        lay.setSpacing(12)
        lay.addWidget(section("Repair"))
        rr = QtWidgets.QHBoxLayout()
        rt = label("Something doesn't work? Repair checks the app, the packages, FFmpeg, the AI models, shortcuts and "
                   "settings and fixes them.", "hint")
        rt.setWordWrap(True)
        rr.addWidget(rt, 1)
        b = tip(QtWidgets.QPushButton("Repair …"), "repair")
        b.setObjectName("accent")
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(self._repair)
        rr.addWidget(b, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(rr)
        lay.addSpacing(6)
        lay.addWidget(section("Help"))
        self.cb_tips = QtWidgets.QCheckBox("Show help when hovering over buttons and options")
        tip(self.cb_tips, "Hover help", "Short explanations like this one. Turn off once you know the app.")
        self.cb_tips.setChecked(self.main.tip_filter.enabled)
        self.cb_tips.toggled.connect(self.main.set_tooltips)
        lay.addWidget(self.cb_tips)
        lay.addSpacing(6)
        lay.addWidget(section("Updates"))
        self.cb_app_auto = QtWidgets.QCheckBox("Look for new RawPrep versions (on start and every 2 hours)")
        tip(self.cb_app_auto, "New app versions", "If there is one, the button at the bottom right lights up. "
                                                  "Nothing is installed without asking.")
        self.cb_app_auto.setChecked(self.main.settings.value("auto_app_update", "true") == "true")
        self.cb_app_auto.toggled.connect(self._app_auto)
        lay.addWidget(self.cb_app_auto)
        self.cb_auto = QtWidgets.QCheckBox("Look for updates of PyTorch, Demucs, FFmpeg and the AI models (weekly)")
        tip(self.cb_auto, "Automatic update check", "Checks in the background. If something can be updated, "
                                                    "the Settings button lights up – nothing is installed "
                                                    "without asking.")
        self.cb_auto.setChecked(self.main.settings.value("auto_update", "true") == "true")
        self.cb_auto.toggled.connect(lambda on: self.main.settings.setValue("auto_update", "true" if on else "false"))
        lay.addWidget(self.cb_auto)
        lay.addSpacing(6)
        lay.addWidget(section("About"))
        about = label(f"{APP_NAME} {APP_VERSION} by tfrog – formerly MOV Maker / StemMOV.<br>"
                      f"Separation models: MVSEP CDX23 by ZFTurbo (Demucs 4).", "hint")
        about.setWordWrap(True)
        lay.addWidget(about)
        links = QtWidgets.QHBoxLayout()
        for text, url in ((f"github.com/{UPDATE_REPO}", REPO_PAGE), ("tfrog.de", "https://tfrog.de")):
            b = QtWidgets.QPushButton(text)
            b.setObjectName("link")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, u=url: QtGui.QDesktopServices.openUrl(QtCore.QUrl(u)))
            links.addWidget(b)
        links.addStretch(1)
        lay.addLayout(links)
        lay.addStretch(1)
        return w

    def _repair(self):
        if self.main.worker is not None:
            QtWidgets.QMessageBox.information(self, APP_NAME, "Please wait until the export is finished.")
            return
        RepairDialog(self.main, self).exec()

    def _app_auto(self, on):
        self.main.settings.setValue("auto_app_update", "true" if on else "false")
        if on:
            self.main._app_timer.start()
        else:
            self.main._app_timer.stop()

    # -- updates
    def _updates(self):
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(2, 14, 2, 2)
        lay.setSpacing(10)
        lay.addWidget(section("App"))
        arow = QtWidgets.QHBoxLayout()
        info = self.main.app_update
        self.lbl_app = label(f"RawPrep {APP_VERSION}" + (f"  ·  {info.get('version')} is available"
                                                          if info and info.get("newer") else ""), "hint")
        set_state(self.lbl_app, "ok" if info and info.get("newer") else "")
        arow.addWidget(self.lbl_app, 1)
        b = tip(QtWidgets.QPushButton("Update app" if info and info.get("newer") else "Check for new version"),
                "app_update")
        b.setObjectName("chip")
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(lambda: (self.accept(), self.main._check_app_update(manual=True)))
        arow.addWidget(b)
        rb = tip(QtWidgets.QPushButton("Repair …"), "repair")
        rb.setObjectName("chip")
        rb.setCursor(Qt.CursorShape.PointingHandCursor)
        rb.clicked.connect(self._repair)
        arow.addWidget(rb)
        lay.addLayout(arow)
        lay.addSpacing(6)
        head = QtWidgets.QHBoxLayout()
        head.addWidget(section("Components"))
        head.addStretch(1)
        self.lbl_checked = label("", "muted")
        head.addWidget(self.lbl_checked)
        self.btn_check = tip(QtWidgets.QPushButton("Check now"), "Check now",
                             "Asks PyPI and GitHub for newer versions. Nothing is installed yet.")
        self.btn_check.setObjectName("chip")
        self.btn_check.clicked.connect(self._check)
        head.addWidget(self.btn_check)
        lay.addLayout(head)
        self.comp = QtWidgets.QTreeWidget()
        self.comp.setHeaderLabels(["COMPONENT", "INSTALLED", "AVAILABLE", ""])
        self.comp.setRootIsDecorated(False)
        self.comp.setUniformRowHeights(True)
        self.comp.setColumnWidth(0, 170)
        self.comp.setColumnWidth(1, 120)
        self.comp.setColumnWidth(2, 120)
        self.comp.setMinimumHeight(170)
        tip(self.comp, "Components", "Tick what you want to update. Updates are installed in a separate window "
                                     "after RawPrep closes; the app restarts by itself.")
        self.comp.itemChanged.connect(self._sync_install)
        lay.addWidget(self.comp)
        row = QtWidgets.QHBoxLayout()
        self.lbl_upd = label("", "hint")
        self.lbl_upd.setWordWrap(True)
        row.addWidget(self.lbl_upd, 1)
        self.btn_install = tip(QtWidgets.QPushButton("Install selected"), "Install selected",
                               "RawPrep closes, a window installs the updates, then RawPrep starts again.")
        self.btn_install.setObjectName("accent")
        self.btn_install.clicked.connect(self._install)
        row.addWidget(self.btn_install, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(row)

        lay.addSpacing(6)
        lay.addWidget(section("AI models"))
        self.models = QtWidgets.QTreeWidget()
        self.models.setHeaderLabels(["MODEL FILE", "USED FOR", "STATUS", "SIZE"])
        self.models.setRootIsDecorated(False)
        self.models.setUniformRowHeights(True)
        self.models.setColumnWidth(0, 190)
        self.models.setColumnWidth(1, 170)
        self.models.setColumnWidth(2, 110)
        self.models.setFixedHeight(118)
        lay.addWidget(self.models)
        mrow = QtWidgets.QHBoxLayout()
        self.btn_dl = tip(QtWidgets.QPushButton("Download missing"), "Download missing models",
                          "Gets the 2 extra models for 'High quality' now instead of at the first export.")
        self.btn_repair = tip(QtWidgets.QPushButton("Repair"), "Repair",
                              "Downloads model files again whose size doesn't match the official release.")
        self.btn_page = tip(QtWidgets.QPushButton("Release page"), "Release page",
                            "Opens the GitHub page of the separation models.")
        for b in (self.btn_dl, self.btn_repair, self.btn_page):
            b.setObjectName("chip")
            mrow.addWidget(b)
        self.btn_dl.clicked.connect(lambda: self._download("missing"))
        self.btn_repair.clicked.connect(lambda: self._download("damaged"))
        self.btn_page.clicked.connect(self._open_release)
        mrow.addStretch(1)
        lay.addLayout(mrow)
        self.lbl_models = label("", "hint")
        self.lbl_models.setWordWrap(True)
        lay.addWidget(self.lbl_models)
        self.pb = QtWidgets.QProgressBar()
        self.pb.setRange(0, 1000)
        self.pb.setTextVisible(False)
        self.pb.hide()
        lay.addWidget(self.pb)
        lay.addStretch(1)
        self.show_models(model_state())
        self._sync_install()
        return w

    def _open_release(self):
        rel = (self.main.update_result or {}).get("release") or {}
        QtGui.QDesktopServices.openUrl(QtCore.QUrl(rel.get("url") or MODEL_PAGE))

    def _check(self):
        if any(isinstance(t, UpdateCheckThread) for t in self._threads):
            return
        self.btn_check.setEnabled(False)
        self.lbl_checked.setText("checking …")
        th = UpdateCheckThread(self)
        th.result.connect(self._on_result)
        th.finished.connect(lambda th=th: self._threads.remove(th) if th in self._threads else None)
        self._threads.append(th)
        th.start()

    def _on_result(self, res):
        self.btn_check.setEnabled(True)
        self.main.set_update_result(res)
        self.show_result(res)

    def show_result(self, res):
        self.comp.blockSignals(True)
        self.comp.clear()
        for p in res.get("packages", []):
            it = QtWidgets.QTreeWidgetItem([p["name"], p["installed"] or "not installed", p["latest"] or "–",
                                            "update" if p["update"] else (p["note"] or "up to date")])
            it.setData(0, Qt.ItemDataRole.UserRole, p["name"])
            if p["update"]:
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(0, Qt.CheckState.Checked)
                it.setForeground(3, QtGui.QBrush(QtGui.QColor(self.main.c["accent_text"])))
                if p["name"] == "torch":
                    it.setToolTip(0, tip_html("PyTorch", "Large download (2–3 GB for the GPU build)."))
            else:
                it.setForeground(3, QtGui.QBrush(QtGui.QColor(self.main.c["muted"])))
            self.comp.addTopLevelItem(it)
        ff = res.get("ffmpeg")
        it = QtWidgets.QTreeWidgetItem(["FFmpeg", ff or "not found", "via winget", "check & update"])
        it.setData(0, Qt.ItemDataRole.UserRole, "ffmpeg")
        it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        it.setCheckState(0, Qt.CheckState.Unchecked)
        it.setForeground(3, QtGui.QBrush(QtGui.QColor(self.main.c["muted"])))
        it.setToolTip(0, tip_html("FFmpeg", "Tick to let winget look for a newer FFmpeg and install it."))
        self.comp.addTopLevelItem(it)
        self.comp.blockSignals(False)
        when = time.strftime("%d.%m. %H:%M", time.localtime(res.get("time", time.time())))
        self.lbl_checked.setText(f"checked {when}")
        n = sum(1 for p in res.get("packages", []) if p["update"])
        errs = res.get("errors") or []
        if n:
            self.lbl_upd.setText(f"{n} update{'s' if n != 1 else ''} available.")
            set_state(self.lbl_upd, "ok")
        elif errs and not any(p.get("latest") for p in res.get("packages", [])):
            self.lbl_upd.setText("Could not check – no internet connection?")
            set_state(self.lbl_upd, "warn")
        else:
            self.lbl_upd.setText("Everything is up to date.")
            set_state(self.lbl_upd, "")
        self.show_models(res.get("models") or model_state(), res.get("release"))
        self._sync_install()

    def show_models(self, state, release=None):
        self.models.clear()
        self._model_state = state
        for name, st, size, use in state:
            it = QtWidgets.QTreeWidgetItem([name, use, {"ok": "installed", "missing": "not downloaded",
                                                        "damaged": "damaged"}[st], fmt_size(size) if size else "–"])
            col = {"ok": self.main.c["accent_text"], "missing": self.main.c["muted"], "damaged": self.main.c["err"]}[st]
            it.setForeground(2, QtGui.QBrush(QtGui.QColor(col)))
            self.models.addTopLevelItem(it)
        missing = [n for n, st, _, _ in state if st == "missing"]
        damaged = [n for n, st, _, _ in state if st == "damaged"]
        self.btn_dl.setEnabled(bool(missing))
        self.btn_repair.setEnabled(bool(damaged))
        msg = []
        if release and release.get("tag") and release["tag"] != MODEL_TAG:
            msg.append(f"A new model release is out: {release['tag']} ({release.get('date', '')}). "
                       "It needs a new RawPrep version to be used – see the release page.")
        if damaged:
            msg.append(f"{len(damaged)} model file(s) look damaged – click Repair.")
        if not msg:
            msg.append(f"Models: CDX23 {MODEL_TAG}" + (" – latest release." if release and release.get("tag") == MODEL_TAG
                                                       else "."))
        self.lbl_models.setText(" ".join(msg))
        set_state(self.lbl_models, "warn" if damaged or (release and release.get("tag") not in (None, "", MODEL_TAG))
                  else "")

    def _sync_install(self, *_):
        sel = self._selected_components()
        self.btn_install.setEnabled(bool(sel) and self.main.worker is None)

    def _selected_components(self):
        out = []
        for i in range(self.comp.topLevelItemCount()):
            it = self.comp.topLevelItem(i)
            if it.flags() & Qt.ItemFlag.ItemIsUserCheckable and it.checkState(0) == Qt.CheckState.Checked:
                out.append(it.data(0, Qt.ItemDataRole.UserRole))
        return out

    def _install(self):
        sel = self._selected_components()
        if not sel:
            return
        if self.main.worker is not None:
            QtWidgets.QMessageBox.information(self, APP_NAME, "Please wait until the export is finished.")
            return
        names = ", ".join("FFmpeg" if s == "ffmpeg" else s for s in sel)
        r = QtWidgets.QMessageBox.question(
            self, APP_NAME, f"Install updates for: {names}?\n\nRawPrep closes now, a window shows the "
                            "installation, and RawPrep starts again when it's done.")
        if r != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        if self.main.run_updater([s for s in sel if s != "ffmpeg"], "torch" in sel, "ffmpeg" in sel):
            self.accept()

    def _download(self, which):
        names = [n for n, st, _, _ in self._model_state if st == which]
        if not names or any(isinstance(t, ModelDownloadThread) for t in self._threads):
            return
        if which == "damaged":
            self.main.separator.unload()
            for n in names:
                (MODEL_DIR / n).unlink(missing_ok=True)
        th = ModelDownloadThread(names, self)
        th.progress.connect(lambda text, f: (self.lbl_models.setText(text), self.pb.setValue(int(f * 1000))))
        th.finished_ok.connect(self._downloaded)
        th.finished.connect(lambda th=th: self._threads.remove(th) if th in self._threads else None)
        self._threads.append(th)
        self.pb.show()
        self.pb.setValue(0)
        self.btn_dl.setEnabled(False)
        self.btn_repair.setEnabled(False)
        th.start()

    def _downloaded(self, ok, msg):
        self.pb.hide()
        rel = (self.main.update_result or {}).get("release")
        sizes = rel.get("assets") if rel and rel.get("tag") == MODEL_TAG else None
        self.show_models(model_state(sizes), rel)
        self.lbl_models.setText(msg)
        set_state(self.lbl_models, "ok" if ok else "error")

    def done(self, r):
        for th in list(self._threads):
            if isinstance(th, ModelDownloadThread) and th.isRunning():
                th.cancel_event.set()
            th.wait(5000)
        super().done(r)

    def showEvent(self, e):
        super().showEvent(e)
        set_dark_titlebar(self, self.main.c["dark"])


# ----------------------------------------------------------------------------
# UI: main window
# ----------------------------------------------------------------------------

def migrate_settings(s):
    """Settings of MOV Maker / StemMOV (theme, folders, options) are copied over once."""
    try:
        if s.allKeys():
            return
        for old in OLD_SETTINGS_APPS:
            o = QtCore.QSettings(ORG_NAME, old)
            keys = [k for k in o.allKeys() if k not in ("update_result", "last_update_check")]
            if keys:
                for k in keys:
                    s.setValue(k, o.value(k))
                s.setValue("migrated_from", old)
                s.sync()
                return
    except Exception as e:
        write_log_file(f"Settings migration failed: {e}")


class MainWindow(QtWidgets.QMainWindow):
    C_FILE, C_LEN, C_AUDIO, C_OUT, C_STATUS = range(5)

    def __init__(self):
        super().__init__()
        self.settings = QtCore.QSettings(ORG_NAME, SETTINGS_APP)
        migrate_settings(self.settings)
        self.setWindowTitle(APP_NAME)
        icon = APP_DIR / "icon.ico"
        if icon.is_file():
            self.setWindowIcon(QtGui.QIcon(str(icon)))
        self.resize(1500, 960)
        self.setMinimumSize(1180, 760)

        self.items = {}            # key -> QTreeWidgetItem
        self.infos = {}            # key -> probe info
        self.sources = {}          # key -> source dict
        self.probe_threads = []
        self.scan_threads = []
        self.worker = None
        self.separator = Separator()
        self.preview_threads = []
        self.frame_threads = []
        self._prev_req = 0
        self._frame_req = 0
        self._ffplay = None
        self._strip_cache = {}     # key -> {i: jpeg}
        self._strip_key = None
        self._prev_key = None
        self._names_busy = False
        self.update_result = None
        self.session_dir = Path(tempfile.mkdtemp(prefix="rawprep_"))
        self.prev_dir = self.session_dir / "preview"
        self.list_dir = self.session_dir / "lists"
        self.prev_dir.mkdir(parents=True, exist_ok=True)
        self.list_dir.mkdir(parents=True, exist_ok=True)
        self.player = None
        self.audio_out = None

        self.tip_filter = TipFilter(self)
        self.tip_filter.enabled = self.settings.value("tooltips", "true") == "true"
        QtWidgets.QApplication.instance().installEventFilter(self.tip_filter)
        try:
            self.custom = valid_base(json.loads(self.settings.value("custom_colors", "") or "null"))
        except (TypeError, ValueError):
            self.custom = None
        self.theme = self.settings.value("theme", DEFAULT_THEME)
        if self.theme not in THEMES and not (self.theme == CUSTOM_THEME and self.custom):
            self.theme = DEFAULT_THEME
        self.accent = self.settings.value("accent", DEFAULT_ACCENT) or DEFAULT_ACCENT
        self.c = theme_colors(self.theme, self.accent, self.custom)
        self.app_update = None          # info of a newer app version on GitHub
        self.fmt = dict(DEFAULT_FORMAT)  # output format (Format card / Advanced tab)
        self.rtracks = {}                # key -> audio tracks of the file [{'a', 'ch', 'content'}]
        self.template = [dict(t) for t in DEFAULT_TEMPLATE]   # tracks for new files ('Use for all files')
        self._editor_key = None
        self._app_threads = []

        self._poster_timer = QtCore.QTimer(self)
        self._poster_timer.setSingleShot(True)
        self._poster_timer.setInterval(140)
        self._poster_timer.timeout.connect(self._grab_poster)

        self._build_ui()
        self.apply_theme(self.theme, self.accent, save=False)
        self._load_settings()
        self._sync_quick()
        self._update_mode_hint()
        self._refresh_names()
        self._update_buttons()
        self._load_update_result()

        if not FFMPEG or not FFPROBE:
            self.log("ERROR: ffmpeg/ffprobe not found. Run the RawPrep setup again, or put ffmpeg.exe "
                     "and ffprobe.exe into the app folder.")
        QtCore.QTimer.singleShot(5000, self._auto_update_check)
        self._app_timer = QtCore.QTimer(self)
        self._app_timer.setInterval(APP_CHECK_EVERY * 1000)
        self._app_timer.timeout.connect(lambda: self._check_app_update(manual=False))
        if self.settings.value("auto_app_update", "true") == "true":
            QtCore.QTimer.singleShot(2500, lambda: self._check_app_update(manual=False))
            self._app_timer.start()

    # ------------------------------------------------------------------ layout
    def _build_ui(self):
        root = QtWidgets.QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        v = QtWidgets.QVBoxLayout(root)
        v.setContentsMargins(20, 14, 20, 8)
        v.setSpacing(12)

        # ---- header: mark + name, settings on the right
        head = QtWidgets.QHBoxLayout()
        head.setSpacing(12)
        self.logo = LogoMark(40)
        head.addWidget(self.logo, 0, Qt.AlignmentFlag.AlignVCenter)
        tl = QtWidgets.QVBoxLayout()
        tl.setSpacing(0)
        tl.addWidget(label(APP_NAME, "title"))
        tl.addWidget(label(APP_TAGLINE, "tagline"))
        head.addLayout(tl)
        head.addStretch(1)
        self.btn_settings = tip(QtWidgets.QPushButton("Settings"), "settings")
        self.btn_settings.setObjectName("iconbtn")
        self.btn_settings.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_settings.clicked.connect(lambda: self._open_settings())
        head.addWidget(self.btn_settings, 0, Qt.AlignmentFlag.AlignVCenter)
        v.addLayout(head)

        body = QtWidgets.QHBoxLayout()
        body.setSpacing(14)
        v.addLayout(body, 1)
        left = QtWidgets.QVBoxLayout()
        left.setSpacing(10)
        body.addLayout(left, 1)

        # ---- sources
        src_card, sl = card((14, 12, 14, 12), 10)
        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(6)
        bar.addWidget(section("Sources"))
        bar.addSpacing(4)
        self.lbl_count = label("", "count")
        self.lbl_count.hide()
        bar.addWidget(self.lbl_count)
        bar.addStretch(1)
        self.btn_add_files = tip(QtWidgets.QPushButton("Files"), "files")
        self.btn_add_folder = tip(QtWidgets.QPushButton("Folder"), "folder")
        self.btn_add_bd = tip(QtWidgets.QPushButton("Blu-ray"), "bluray")
        for b in (self.btn_add_files, self.btn_add_folder, self.btn_add_bd):
            b.setObjectName("add")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            bar.addWidget(b)
        bar.addWidget(vline())
        self.btn_remove = tip(QtWidgets.QPushButton("Remove"), "remove")
        self.btn_clear = tip(QtWidgets.QPushButton("Clear"), "clear")
        for b in (self.btn_remove, self.btn_clear):
            b.setObjectName("ghost")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            bar.addWidget(b)
        sl.addLayout(bar)

        self.tree = DropTree()
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels(["SOURCE", "LENGTH", "AUDIO TRACKS", "OUTPUT", "STATUS"])
        self.tree.setRootIsDecorated(False)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.tree.setAlternatingRowColors(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tree.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setIconSize(QtCore.QSize(16, 16))
        tip(self.tree, "tree")
        hdr = self.tree.header()
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(self.C_FILE, QtWidgets.QHeaderView.ResizeMode.Stretch)
        for col, w in ((self.C_LEN, 64), (self.C_AUDIO, 380), (self.C_OUT, 230), (self.C_STATUS, 96)):
            hdr.setSectionResizeMode(col, QtWidgets.QHeaderView.ResizeMode.Interactive)
            self.tree.setColumnWidth(col, w)
        hdr.model().setHeaderData(self.C_OUT, Qt.Orientation.Horizontal,
                                  tip_html("Output", "Double-click a name to rename that file."), Qt.ItemDataRole.ToolTipRole)
        hdr.model().setHeaderData(self.C_AUDIO, Qt.Orientation.Horizontal, tip_html(*HELP["audio_col"]),
                                  Qt.ItemDataRole.ToolTipRole)
        sl.addWidget(self.tree, 1)
        self.editor = TrackEditor()
        sl.addWidget(self.editor)

        # ---- preview
        pv_card, pl = card((14, 12, 14, 12), 10)
        ph = QtWidgets.QHBoxLayout()
        ph.addWidget(section("Preview"))
        ph.addSpacing(10)
        self.lbl_prev_state = label("Select a row, pick a spot on the timeline, then press Play preview.", "hint")
        ph.addWidget(self.lbl_prev_state, 1)
        pl.addLayout(ph)

        prow = QtWidgets.QHBoxLayout()
        prow.setSpacing(16)
        self.video_stack = QtWidgets.QStackedWidget()
        self.video_stack.setMinimumSize(400, 225)
        self.video_stack.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Expanding)
        self.poster = PosterView()
        self.video_stack.addWidget(self.poster)
        self.video_widget = None
        if QVW_OK:
            try:
                self.video_widget = QVideoWidget()
                self.video_widget.setStyleSheet("background: #000;")
                self.video_stack.addWidget(self.video_widget)
            except Exception:
                self.video_widget = None
        prow.addWidget(self.video_stack, 3)

        ctl_w = QtWidgets.QWidget()
        ctl_w.setMinimumWidth(310)
        ctl_w.setMaximumWidth(400)
        ctl = QtWidgets.QVBoxLayout(ctl_w)
        ctl.setContentsMargins(0, 0, 0, 0)
        ctl.setSpacing(9)
        g = QtWidgets.QGridLayout()
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(7)
        self.cmb_prev_file = tip(QtWidgets.QComboBox(), "prev_src")
        self.cmb_prev_track = tip(QtWidgets.QComboBox(), "prev_track")
        for cmb in (self.cmb_prev_file, self.cmb_prev_track):
            cmb.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cmb.setMinimumContentsLength(16)
        g.addWidget(label("Source", "field"), 0, 0)
        g.addWidget(self.cmb_prev_file, 0, 1)
        g.addWidget(label("Audio", "field"), 1, 0)
        g.addWidget(self.cmb_prev_track, 1, 1)
        self.seg_mode = Segmented([("sel", "Channels"), ("result", "Result")])
        self.seg_mode.set_tips({"sel": HELP["mode_sel"], "result": HELP["mode_res"]})
        g.addWidget(label("Listen to", "field"), 2, 0)
        g.addWidget(self.seg_mode, 2, 1)
        g.setColumnStretch(1, 1)
        ctl.addLayout(g)
        self.lbl_src_info = label("", "info")
        self.lbl_src_info.setWordWrap(True)
        ctl.addWidget(self.lbl_src_info)
        solo = QtWidgets.QHBoxLayout()
        solo.setSpacing(4)
        solo.addWidget(label("Solo", "field"))
        solo.addSpacing(6)
        self.prev_solo_box = QtWidgets.QHBoxLayout()
        self.prev_solo_box.setSpacing(4)
        self.prev_solo_btns = []
        solo.addLayout(self.prev_solo_box)
        solo.addStretch(1)
        ctl.addLayout(solo)
        orow = QtWidgets.QHBoxLayout()
        self.cmb_prev_len = tip(QtWidgets.QComboBox(), "prev_len")
        for sec in (10, 20, 30, 60):
            self.cmb_prev_len.addItem(f"{sec} s", sec)
        self.cmb_prev_len.setCurrentIndex(1)
        self.cb_prev_video = tip(QtWidgets.QCheckBox("Video"), "prev_video")
        self.cb_prev_video.setChecked(True)
        self.cb_prev_video.setEnabled(bool(self.video_widget is not None or FFPLAY))
        self.cb_prev_loop = tip(QtWidgets.QCheckBox("Loop"), "prev_loop")
        orow.addWidget(label("Length", "field"))
        orow.addWidget(self.cmb_prev_len)
        orow.addSpacing(8)
        orow.addWidget(self.cb_prev_video)
        orow.addWidget(self.cb_prev_loop)
        orow.addStretch(1)
        ctl.addLayout(orow)
        ctl.addStretch(1)
        self.btn_listen = tip(QtWidgets.QPushButton("▶   Play preview"), "listen")
        self.btn_listen.setObjectName("soft")
        self.btn_listen.setCursor(Qt.CursorShape.PointingHandCursor)
        ctl.addWidget(self.btn_listen)
        prow.addWidget(ctl_w, 2)
        pl.addLayout(prow, 1)

        self.strip = tip(Filmstrip(), "strip")
        pl.addWidget(self.strip)

        trow = QtWidgets.QHBoxLayout()
        trow.setSpacing(6)
        self.btn_prev_play = tip(QtWidgets.QPushButton("▶"), "play")
        self.btn_prev_stop = tip(QtWidgets.QPushButton("■"), "stop")
        for b in (self.btn_prev_play, self.btn_prev_stop):
            b.setObjectName("transport")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sl_clip = QtWidgets.QSlider(Qt.Orientation.Horizontal)
        self.sl_clip.setRange(0, 0)
        self.lbl_clip = label("–:–– / –:––", "mono")
        self.seg_ab = Segmented([("0", "Result"), ("1", "Original")])
        self.seg_ab.set_tips({"0": HELP["ab"], "1": HELP["ab"]})
        self.seg_ab.setFixedWidth(170)
        self.seg_ab.hide()
        self.sl_vol = tip(QtWidgets.QSlider(Qt.Orientation.Horizontal), "vol")
        self.sl_vol.setRange(0, 100)
        self.sl_vol.setValue(80)
        self.sl_vol.setFixedWidth(80)
        trow.addWidget(self.btn_prev_play)
        trow.addWidget(self.btn_prev_stop)
        trow.addSpacing(4)
        trow.addWidget(self.sl_clip, 1)
        trow.addWidget(self.lbl_clip)
        trow.addSpacing(6)
        trow.addWidget(self.seg_ab)
        trow.addSpacing(6)
        trow.addWidget(label("Vol", "field"))
        trow.addWidget(self.sl_vol)
        pl.addLayout(trow)

        self.split = QtWidgets.QSplitter(Qt.Orientation.Vertical)
        self.split.addWidget(src_card)
        self.split.addWidget(pv_card)
        self.split.setChildrenCollapsible(False)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([440, 400])
        left.addWidget(self.split, 1)

        # ---- status bar: what happens, progress, details
        sb = QtWidgets.QFrame()
        sb.setObjectName("statusbar")
        srow = QtWidgets.QHBoxLayout(sb)
        srow.setContentsMargins(12, 7, 8, 7)
        srow.setSpacing(10)
        self.lbl_state = label("Ready.", "state")
        self.lbl_state.setMinimumWidth(120)
        self.lbl_state.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        self.pb_file = QtWidgets.QProgressBar()
        self.pb_total = QtWidgets.QProgressBar()
        for pb in (self.pb_file, self.pb_total):
            pb.setTextVisible(False)
            pb.setRange(0, 1000)
        self.pb_file.setFixedWidth(110)
        self.pb_total.setMinimumWidth(160)
        tip(self.pb_file, "File", "Progress of the current file.")
        tip(self.pb_total, "Total", "Progress of the whole list.")
        self.lbl_eta = label("", "mono")
        self.btn_details = tip(QtWidgets.QPushButton("▸  Details"), "details")
        self.btn_details.setObjectName("ghost")
        self.btn_details.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_details.clicked.connect(self._toggle_log)
        srow.addWidget(self.lbl_state, 3)
        srow.addWidget(label("File", "field"))
        srow.addWidget(self.pb_file)
        srow.addWidget(label("Total", "field"))
        srow.addWidget(self.pb_total, 2)
        srow.addWidget(self.lbl_eta)
        srow.addWidget(self.btn_details)
        left.addWidget(sb)
        self.log_view = QtWidgets.QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        self.log_view.setFixedHeight(120)
        self.log_view.hide()
        left.addWidget(self.log_view)

        # ---- right: options
        opts_widget = QtWidgets.QWidget()
        opts = QtWidgets.QVBoxLayout(opts_widget)
        opts.setContentsMargins(0, 0, 6, 0)
        opts.setSpacing(12)

        p, lay = card()
        top = QtWidgets.QHBoxLayout()
        top.addWidget(section("Audio"))
        top.addStretch(1)
        top.addWidget(label("quick setup for all files", "field"))
        lay.addLayout(top)
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(6)
        self.quick_btns = {}
        for i, (key, text, _) in enumerate(QUICK_SETUPS):
            b = tip(QtWidgets.QPushButton(text), "quick")
            b.setObjectName("tile")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self._quick_setup(k))
            grid.addWidget(b, i // 2, i % 2)
            self.quick_btns[key] = b
        lay.addLayout(grid)
        self.cb_hq = tip(QtWidgets.QCheckBox("High quality AI  (3 models, ~3× slower)"), "hq")
        lay.addWidget(self.cb_hq)
        self.lbl_mode = label("", "hint")
        self.lbl_mode.setWordWrap(True)
        lay.addWidget(self.lbl_mode)
        opts.addWidget(p)

        p, lay = card()
        fh = QtWidgets.QHBoxLayout()
        fh.addWidget(section("Format"))
        fh.addStretch(1)
        self.btn_adv_link = tip(QtWidgets.QPushButton("Advanced  ›"), "Advanced",
                                "All video and audio settings: container, codec, quality, size, frame rate, "
                                "keyframes, audio codec, loudness, chapters …")
        self.btn_adv_link.setObjectName("link")
        self.btn_adv_link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_adv_link.clicked.connect(lambda: self.seg_side.set_value("adv", animate=True, emit=True))
        fh.addWidget(self.btn_adv_link)
        lay.addLayout(fh)
        self.cmb_preset = tip(QtWidgets.QComboBox(), "preset")
        for key, text, _ in FORMAT_PRESETS:
            self.cmb_preset.addItem(text, key)
        self.cmb_preset.addItem("Custom (Advanced tab)", CUSTOM_PRESET)
        lay.addWidget(self.cmb_preset)
        self.lbl_fmt = label("", "hint")
        self.lbl_fmt.setWordWrap(True)
        lay.addWidget(self.lbl_fmt)
        opts.addWidget(p)

        p, lay = card()
        lay.addWidget(section("Output"))
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(6)
        self.ed_out = tip(QtWidgets.QLineEdit(), "out")
        self.ed_out.setPlaceholderText("Choose output folder …")
        self.btn_out = tip(QtWidgets.QPushButton("…"), "out_pick")
        self.btn_out.setFixedWidth(38)
        self.btn_open_out = tip(QtWidgets.QPushButton("Open"), "out_open")
        row.addWidget(self.ed_out, 1)
        row.addWidget(self.btn_out)
        row.addWidget(self.btn_open_out)
        lay.addLayout(row)
        lay.addWidget(label("File name", "field"))
        self.ed_pattern = tip(QtWidgets.QLineEdit(), "pattern")
        self.ed_pattern.setObjectName("mono")
        lay.addWidget(self.ed_pattern)
        self.lbl_preview = label("", "hint")
        self.lbl_preview.setWordWrap(True)
        lay.addWidget(self.lbl_preview)
        self.cb_skip = tip(QtWidgets.QCheckBox("Skip files that already exist"), "skip")
        self.cb_keep = tip(QtWidgets.QCheckBox("Keep stems as WAV (_stems)"), "keep")
        lay.addWidget(self.cb_skip)
        lay.addWidget(self.cb_keep)
        opts.addWidget(p)
        opts.addStretch(1)

        def side_scroll(w):
            sc = QtWidgets.QScrollArea()
            sc.setObjectName("side")
            sc.setWidgetResizable(True)
            sc.setWidget(w)
            sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            return sc

        self.side_stack = QtWidgets.QStackedWidget()
        self.side_stack.addWidget(side_scroll(opts_widget))
        self.adv_widget = self._build_advanced()
        self.side_stack.addWidget(side_scroll(self.adv_widget))
        self.seg_side = Segmented([("basic", "Basic"), ("adv", "Advanced")])
        self.seg_side.set_tips({"basic": ("Basic", "Audio, format preset and output folder."),
                                "adv": ("Advanced", "Every video and audio setting of the export.")})
        self.seg_side.changed.connect(lambda k: self.side_stack.setCurrentIndex(1 if k == "adv" else 0))
        side_w = QtWidgets.QWidget()
        side_w.setFixedWidth(384)
        sv = QtWidgets.QVBoxLayout(side_w)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.setSpacing(10)
        sv.addWidget(self.seg_side)
        sv.addWidget(self.side_stack, 1)
        right = QtWidgets.QVBoxLayout()
        right.setSpacing(10)
        right.addWidget(side_w, 1)
        self.btn_cancel = tip(QtWidgets.QPushButton("Cancel"), "cancel")
        self.btn_cancel.setObjectName("secondary")
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_start = tip(QtWidgets.QPushButton("Start"), "start")
        self.btn_start.setObjectName("primary")
        self.btn_start.setCursor(Qt.CursorShape.PointingHandCursor)
        btns = QtWidgets.QHBoxLayout()
        btns.addWidget(self.btn_cancel)
        btns.addWidget(self.btn_start, 1)
        right.addLayout(btns)
        body.addLayout(right)

        # ---- footer: tfrog small bottom left, app version + update bottom right
        foot = QtWidgets.QHBoxLayout()
        foot.setSpacing(6)
        brand = tip(label("TFROG", "brand"), "made by tfrog", "tfrog.de")
        foot.addWidget(brand, 0, Qt.AlignmentFlag.AlignVCenter)
        foot.addStretch(1)
        self.lbl_version = label(f"{APP_NAME} {APP_VERSION}", "version")
        foot.addWidget(self.lbl_version)
        self.btn_app_upd = tip(QtWidgets.QPushButton("Update app"), "app_update")
        self.btn_app_upd.setObjectName("ghost")
        self.btn_app_upd.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_app_upd.clicked.connect(lambda: self._check_app_update(manual=True))
        foot.addWidget(self.btn_app_upd)
        v.addLayout(foot)

        # signals
        self.btn_add_files.clicked.connect(self._pick_files)
        self.btn_add_folder.clicked.connect(self._pick_folder)
        self.btn_add_bd.clicked.connect(self._pick_bluray)
        self.btn_remove.clicked.connect(self._remove_selected)
        self.btn_clear.clicked.connect(self._clear)
        self.editor.changed.connect(self._editor_changed)
        self.editor.use_all.connect(self._use_for_all)
        self.editor.focused.connect(self._editor_focused)
        self.tree.paths_dropped.connect(self.add_paths)
        self.tree.itemSelectionChanged.connect(self._update_buttons)
        self.tree.currentItemChanged.connect(self._update_preview_panel)
        self.tree.itemDoubleClicked.connect(self._on_double_click)
        self.tree.itemChanged.connect(self._on_item_changed)
        del_sc = QtGui.QShortcut(QtGui.QKeySequence(Qt.Key.Key_Delete), self.tree)
        del_sc.activated.connect(self._remove_selected)
        self.strip.startChanged.connect(self._on_strip_moved)
        self.strip.released.connect(lambda _t: self._grab_poster())
        self.cmb_prev_len.currentIndexChanged.connect(
            lambda _i: self.strip.set_window(self.strip.start, float(self.cmb_prev_len.currentData())))
        self.sl_vol.valueChanged.connect(self._on_volume)
        self.btn_listen.clicked.connect(lambda: self._preview(self.seg_mode.value()))
        self.btn_prev_stop.clicked.connect(self._stop_preview)
        self.btn_prev_play.clicked.connect(self._toggle_play)
        self.sl_clip.sliderMoved.connect(self._seek_clip)
        self.cb_prev_loop.toggled.connect(self._apply_loop)
        self.seg_ab.changed.connect(self._ab_changed)
        self.cmb_prev_file.currentIndexChanged.connect(self._on_prev_file_changed)
        self.cmb_prev_track.currentIndexChanged.connect(self._on_prev_track_changed)
        sc = QtGui.QShortcut(QtGui.QKeySequence(Qt.Key.Key_Space), self)
        sc.activated.connect(self._toggle_play)
        self.btn_out.clicked.connect(self._pick_out)
        self.btn_open_out.clicked.connect(self._open_out)
        self.btn_start.clicked.connect(self._start)
        self.btn_cancel.clicked.connect(self._cancel)
        self.cb_hq.toggled.connect(self._on_options_changed)
        self.ed_pattern.textChanged.connect(self._refresh_names)
        self.ed_out.textChanged.connect(self._update_buttons)
        self.cmb_preset.currentIndexChanged.connect(self._preset_changed)

    # ------------------------------------------------------------------ audio tracks per file
    def _resolve(self, template, info):
        """Template tracks -> tracks of this source: same language (and track number if it fits), the same
        channels where the source has them."""
        audio = info["audio"]
        out = []
        for t in template or []:
            a, lang = t.get("a"), t.get("lang")
            if lang:
                if a is not None and 0 <= a < len(audio) and audio[a]["lang"] == lang:
                    pass
                else:
                    a = next((x["a"] for x in audio if x["lang"] == lang), None)
            elif a is None or not (0 <= a < len(audio)):
                a = 0
            if a is None:
                continue
            names = audio[a]["names"]
            ch = [n for n in (t.get("ch") or []) if n in names] or None
            new = {"a": a, "ch": ch if ch and len(ch) < len(names) else None,
                   "content": t.get("content") if t.get("content") in CONTENT_SHORT else "orig"}
            if new not in out:       # e.g. a commentary track the other file doesn't have -> no double track
                out.append(new)
        if not out:      # no track of the language -> the first template track on track 1 / its number
            t = (template or DEFAULT_TEMPLATE)[0]
            a = t.get("a") if t.get("a") is not None and 0 <= t.get("a") < len(audio) else 0
            names = audio[a]["names"]
            ch = [n for n in (t.get("ch") or []) if n in names] or None
            out.append({"a": a, "ch": ch if ch and len(ch) < len(names) else None, "content": t.get("content", "orig")})
        return out

    def _to_template(self, key):
        info = self.infos[key]
        return [dict(t, lang=info["audio"][t["a"]]["lang"]) for t in self.rtracks.get(key, [])]

    def _set_template(self, template):
        self.template = template
        self.settings.setValue("template", json.dumps(template))

    def _row_tracks(self, key):
        if key not in self.rtracks and key in self.infos:
            self.rtracks[key] = self._resolve(self.template, self.infos[key])
        return self.rtracks.get(key, [])

    def _job_tracks(self, key):
        """Tracks of a row in the form the export / preview use."""
        info = self.infos[key]
        out = []
        for t in self._row_tracks(key):
            names = info["audio"][t["a"]]["names"]
            sel = [i for i, n in enumerate(names) if not t["ch"] or n in t["ch"]]
            out.append({"audio": t["a"], "ch_names": names, "channels": sel, "all_ch": len(sel) == len(names),
                        "content": t["content"]})
        return out

    def _track_text(self, key, t, i, short=False):
        info = self.infos[key]
        a = info["audio"][t["a"]]
        names = a["names"]
        ch = "" if not t["ch"] else ch_tag(names, [k for k, n in enumerate(names) if n in t["ch"]])
        same_lang = sum(1 for x in info["audio"] if x["lang"] == a["lang"]) > 1
        src = f"#{t['a'] + 1} {a['lang']}" if same_lang else a["lang"]
        return f"{track_num(i)} {src}" + (f" {ch}" if ch else "") + f" · {CONTENT_SHORT.get(t['content'], t['content'])}"

    def _refresh_row(self, it):
        key = it.data(self.C_FILE, Qt.ItemDataRole.UserRole)
        if key not in self.infos:
            return
        tracks = self._row_tracks(key)
        self.tree.blockSignals(True)
        it.setText(self.C_AUDIO, "   ".join(self._track_text(key, t, i) for i, t in enumerate(tracks)))
        lines = [f"{track_num(i)}  #{t['a'] + 1} · {audio_label(self.infos[key]['audio'][t['a']])}"
                 f"{' · channels ' + ', '.join(t['ch']) if t['ch'] else ''} · "
                 f"{dict(CONTENTS)[t['content']]}" for i, t in enumerate(tracks)]
        it.setToolTip(self.C_AUDIO, tip_html("Audio tracks of this file", "  |  ".join(lines)))
        self.tree.blockSignals(False)

    def _refresh_rows(self):
        for it in self.items.values():
            self._refresh_row(it)
        self._sync_quick()
        self._refresh_names()
        self._update_mode_hint()

    def _show_editor(self, *_):
        it = self.tree.currentItem()
        key = it.data(self.C_FILE, Qt.ItemDataRole.UserRole) if it is not None else None
        if key in self.infos:
            self.editor.set_tracks(self.infos[key], self._row_tracks(key), self.sources[key]["name"])
            self._editor_key = key
        else:
            self.editor.set_tracks(None, [], "")
            self._editor_key = None
        self.editor.set_locked(self.worker is not None)

    def _editor_changed(self):
        key = getattr(self, "_editor_key", None)
        if key not in self.infos:
            return
        self.rtracks[key] = self.editor.tracks()
        it = self.items.get(key)
        if it is not None:
            self._refresh_row(it)
        self._sync_quick()
        self._refresh_names()
        self._update_mode_hint()
        self._fill_prev_tracks()

    def _editor_focused(self, i):
        if 0 <= i < self.cmb_prev_track.count() and self.cmb_prev_track.currentIndex() != i:
            self.cmb_prev_track.setCurrentIndex(i)

    def _use_for_all(self):
        key = getattr(self, "_editor_key", None)
        if key not in self.infos:
            return
        tpl = self._to_template(key)
        self._set_template(tpl)
        n = 0
        for k in self.infos:
            if k != key:
                self.rtracks[k] = self._resolve(tpl, self.infos[k])
                n += 1
        self._refresh_rows()
        self.log(f"Audio tracks of “{self.sources[key]['name']}” used for {n} other file(s) and new files.")

    def _quick_setup(self, kind):
        pattern = dict((k, v) for k, _, v in QUICK_SETUPS)[kind]

        def build(base):
            return [{"a": base["a"], "ch": base["ch"] if which == "base" else None, "content": content}
                    for which, content in pattern]
        for key in self.infos:
            first = self._row_tracks(key)[0] if self._row_tracks(key) else {"a": 0, "ch": None}
            self.rtracks[key] = build(first)
        cur = getattr(self, "_editor_key", None)
        ref = cur if cur in self.infos else next(iter(self.infos), None)
        if ref is not None:
            self._set_template(self._to_template(ref))
        else:
            base = dict(self.template[0]) if self.template else dict(DEFAULT_TEMPLATE[0])
            self._set_template([dict(base, ch=base.get("ch") if which == "base" else None, content=content)
                                for which, content in pattern])
        self._refresh_rows()
        self._show_editor()
        self._fill_prev_tracks()

    def _pattern_of(self, tracks):
        return [("base" if (k == 0 or t["ch"] == tracks[0]["ch"]) and t["a"] == tracks[0]["a"] else "full",
                 t["content"]) for k, t in enumerate(tracks)]

    def _sync_quick(self):
        rows = [self._row_tracks(k) for k in self.infos] or [self.template]
        hit = None
        for key, _, pat in QUICK_SETUPS:
            ok = True
            for tr in rows:
                if [c for _, c in pat] != [t["content"] for t in tr] or any(
                        t["a"] != tr[0]["a"] for t in tr):
                    ok = False
                    break
            if ok:
                hit = key
                break
        for k, b in self.quick_btns.items():
            b.setChecked(k == hit)

    def _uses_ai(self):
        rows = [self._row_tracks(k) for k in self.infos] or [self.template]
        return any(t["content"] != "orig" for tr in rows for t in tr)

    def _row_tag(self, key):
        """{stems} + {ch} of the file name: e.g. dialog-effect+orig, C."""
        tracks = self._row_tracks(key) if key in self.infos else self.template
        tags = []
        for t in tracks:
            x = "orig" if t["content"] == "orig" else t["content"].replace("+", "-")
            if x not in tags:
                tags.append(x)
        tag = "+".join(tags[:4]) + (f"+{len(tags) - 4}" if len(tags) > 4 else "")
        ch = "all"
        if key in self.infos and tracks and tracks[0]["ch"]:
            names = self.infos[key]["audio"][tracks[0]["a"]]["names"]
            ch = ch_tag(names, [k for k, n in enumerate(names) if n in tracks[0]["ch"]])
        return tag, ch

    # ------------------------------------------------------------------ advanced tab
    def _build_advanced(self):
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        v.setContentsMargins(0, 0, 6, 0)
        v.setSpacing(12)

        def combo(items, key):
            c = tip(QtWidgets.QComboBox(), key)
            for data, text in items:
                c.addItem(text, data)
            c.currentIndexChanged.connect(self._fmt_changed)
            return c

        def grid_card(title):
            p, lay = card()
            lay.addWidget(section(title))
            g = QtWidgets.QGridLayout()
            g.setHorizontalSpacing(10)
            g.setVerticalSpacing(8)
            g.setColumnStretch(1, 1)
            lay.addLayout(g)
            v.addWidget(p)
            return lay, g

        def row(g, text, widget):
            r = g.rowCount()
            lb = label(text, "field")
            lb.setMinimumWidth(84)
            g.addWidget(lb, r, 0)
            g.addWidget(widget, r, 1)
            return lb

        # video
        lay, g = grid_card("Video")
        self.cmb_container = combo(CONTAINERS, "container")
        self.cmb_vcodec = combo(VCODECS, "vcodec")
        self.cmb_encoder = combo([("cpu", "CPU (x264 / x265)"), ("nvenc", "NVIDIA GPU (NVENC)")], "encoder")
        row(g, "Container", self.cmb_container)
        row(g, "Codec", self.cmb_vcodec)
        self.lbl_encoder = row(g, "Encoder", self.cmb_encoder)
        qw = QtWidgets.QWidget()
        qh = QtWidgets.QHBoxLayout(qw)
        qh.setContentsMargins(0, 0, 0, 0)
        qh.setSpacing(6)
        self.cmb_qmode = combo([("crf", "Quality"), ("bitrate", "Bitrate")], "qmode")
        self.sp_crf = tip(QtWidgets.QSpinBox(), "crf")
        self.sp_crf.setRange(0, 51)
        self.sp_br = tip(QtWidgets.QDoubleSpinBox(), "bitrate")
        self.sp_br.setRange(0.5, 400)
        self.sp_br.setDecimals(1)
        self.sp_br.setSuffix(" Mbit/s")
        for sp in (self.sp_crf, self.sp_br):
            sp.setButtonSymbols(QtWidgets.QAbstractSpinBox.ButtonSymbols.NoButtons)
            sp.setKeyboardTracking(False)
            sp.valueChanged.connect(self._fmt_changed)
        qh.addWidget(self.cmb_qmode)
        qh.addWidget(self.sp_crf, 1)
        qh.addWidget(self.sp_br, 1)
        self.lbl_quality = row(g, "Quality", qw)
        self.qw = qw
        self.cmb_speed = combo(SPEEDS, "speed")
        self.lbl_speed = row(g, "Speed", self.cmb_speed)
        self.cmb_depth = combo([(8, "8-bit"), (10, "10-bit")], "depth")
        self.lbl_depth = row(g, "Bit depth", self.cmb_depth)
        self.cmb_height = combo(HEIGHTS, "height")
        self.lbl_height = row(g, "Size", self.cmb_height)
        self.cmb_fps = combo(FPS_LIST, "fps")
        self.lbl_fps = row(g, "Frame rate", self.cmb_fps)
        self.cmb_keyframes = combo(KEYFRAMES, "keyframes")
        self.lbl_keyframes = row(g, "Keyframes", self.cmb_keyframes)
        self.cb_deint = tip(QtWidgets.QCheckBox("Deinterlace interlaced sources"), "deint")
        self.cb_deint.toggled.connect(self._fmt_changed)
        lay.addWidget(self.cb_deint)
        self.lbl_vnote = label("", "hint")
        self.lbl_vnote.setWordWrap(True)
        lay.addWidget(self.lbl_vnote)

        # audio
        lay, g = grid_card("Audio")
        self.cmb_acodec = combo(ACODECS, "acodec")
        row(g, "Codec", self.cmb_acodec)
        self.cmb_abitrate = combo([(b, f"{b} kbps") for b in ABITRATES], "abitrate")
        self.lbl_abitrate = row(g, "Bitrate", self.cmb_abitrate)
        self.cmb_sr = combo([(48000, "48 kHz"), (44100, "44.1 kHz"), (0, "Original")], "sr")
        row(g, "Sample rate", self.cmb_sr)
        self.cmb_ch = combo([(2, "Stereo"), (1, "Mono"), (0, "Original")], "ch")
        row(g, "Channels", self.cmb_ch)
        self.cmb_loud = combo(LOUDNESS, "loudness")
        row(g, "Loudness", self.cmb_loud)

        # extras
        p, lay = card()
        lay.addWidget(section("Extras"))
        self.cb_chapters = tip(QtWidgets.QCheckBox("Keep chapters"), "chapters")
        self.cb_subs = tip(QtWidgets.QCheckBox("Keep subtitles (MKV)"), "subs")
        self.cb_wav = tip(QtWidgets.QCheckBox("Also save the audio as WAV"), "wav")
        for cb in (self.cb_chapters, self.cb_subs, self.cb_wav):
            cb.toggled.connect(self._fmt_changed)
            lay.addWidget(cb)
        rr = QtWidgets.QHBoxLayout()
        b = tip(QtWidgets.QPushButton("Back to “Editing” default"), "Reset",
                "MOV, picture copied 1:1, PCM audio, 48 kHz stereo.")
        b.setObjectName("link")
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(lambda: self._set_format(preset_format("edit")))
        rr.addWidget(b)
        rr.addStretch(1)
        lay.addLayout(rr)
        v.addWidget(p)
        v.addStretch(1)
        self._fmt_busy = False
        return w

    def _set_format(self, f, save=True):
        """Puts a format into the Advanced widgets + the preset box."""
        f = normalize_format(f)
        self.fmt = f
        self._fmt_busy = True
        try:
            for c, val in ((self.cmb_container, f["container"]), (self.cmb_vcodec, f["vcodec"]),
                           (self.cmb_encoder, f["encoder"]), (self.cmb_qmode, f["qmode"]),
                           (self.cmb_speed, f["speed"]), (self.cmb_depth, f["depth"]),
                           (self.cmb_height, f["height"]), (self.cmb_fps, f["fps"]),
                           (self.cmb_keyframes, f["keyframes"]), (self.cmb_acodec, f["acodec"]),
                           (self.cmb_abitrate, f["abitrate"]), (self.cmb_sr, f["samplerate"]),
                           (self.cmb_ch, f["channels"]), (self.cmb_loud, f["loudness"])):
                self._set_combo_data(c, val)
            self.sp_crf.setValue(f["crf"])
            self.sp_br.setValue(f["bitrate"])
            self.cb_deint.setChecked(f["deint"] == "auto")
            self.cb_chapters.setChecked(f["chapters"])
            self.cb_subs.setChecked(f["subs"])
            self.cb_wav.setChecked(f["wav"])
            self._set_combo_data(self.cmb_preset, match_preset(f))
        finally:
            self._fmt_busy = False
        self._fmt_ui()
        self.lbl_fmt.setText(PRESET_HELP.get(match_preset(f), "") + "<br><span style='color:"
                             f"{self.c['text']}'>{_esc(format_summary(f))}</span>")
        if save:
            self.settings.setValue("format", json.dumps(f))
        self._refresh_names()

    def _fmt_from_widgets(self):
        d = lambda c: c.currentData()   # noqa: E731
        return {"container": d(self.cmb_container), "vcodec": d(self.cmb_vcodec), "encoder": d(self.cmb_encoder),
                "qmode": d(self.cmb_qmode), "crf": self.sp_crf.value(), "bitrate": self.sp_br.value(),
                "speed": d(self.cmb_speed), "depth": d(self.cmb_depth), "height": d(self.cmb_height),
                "fps": d(self.cmb_fps), "keyframes": d(self.cmb_keyframes),
                "deint": "auto" if self.cb_deint.isChecked() else "off", "acodec": d(self.cmb_acodec),
                "abitrate": d(self.cmb_abitrate), "samplerate": d(self.cmb_sr), "channels": d(self.cmb_ch),
                "loudness": d(self.cmb_loud), "chapters": self.cb_chapters.isChecked(),
                "subs": self.cb_subs.isChecked(), "wav": self.cb_wav.isChecked()}

    def _fmt_changed(self, *_):
        if getattr(self, "_fmt_busy", True):
            return
        self._set_format(self._fmt_from_widgets())

    def _preset_changed(self, _i=None):
        if getattr(self, "_fmt_busy", True):
            return
        key = self.cmb_preset.currentData()
        if key == CUSTOM_PRESET:
            self.seg_side.set_value("adv", animate=True, emit=True)
            self._set_combo_data(self.cmb_preset, match_preset(self.fmt))
            return
        self._set_format(preset_format(key))

    def _fmt_ui(self):
        """Enables what fits the container / codec, shows what matters."""
        f = self.fmt
        cont = f["container"]
        for c, allowed in ((self.cmb_vcodec, CONTAINER_V[cont]), (self.cmb_acodec, CONTAINER_A[cont])):
            m = c.model()
            for i in range(c.count()):
                it = m.item(i)
                if it is not None:
                    it.setEnabled(c.itemData(i) in allowed)
        nv_ok = bool(FFMPEG) and (has_encoder("h264_nvenc") or has_encoder("hevc_nvenc"))
        m = self.cmb_encoder.model()
        if m.item(1) is not None:
            m.item(1).setEnabled(nv_ok)
        x26x = f["vcodec"] in ("h264", "hevc")
        enc = is_reencode(f)
        for lb, wd in ((self.lbl_encoder, self.cmb_encoder), (self.lbl_quality, self.qw),
                       (self.lbl_speed, self.cmb_speed), (self.lbl_depth, self.cmb_depth),
                       (self.lbl_keyframes, self.cmb_keyframes)):
            lb.setVisible(x26x)
            wd.setVisible(x26x)
        for lb, wd in ((self.lbl_height, self.cmb_height), (self.lbl_fps, self.cmb_fps)):
            lb.setEnabled(enc)
            wd.setEnabled(enc)
        self.cb_deint.setEnabled(enc)
        self.sp_crf.setVisible(f["qmode"] == "crf")
        self.sp_br.setVisible(f["qmode"] != "crf")
        m = self.cmb_depth.model()
        if m.item(1) is not None:
            m.item(1).setEnabled(not (f["vcodec"] == "h264" and f["encoder"] == "nvenc"))
        aq = f["acodec"] in ("aac", "opus")
        self.lbl_abitrate.setVisible(aq)
        self.cmb_abitrate.setVisible(aq)
        self.cb_subs.setEnabled(cont == "mkv")
        notes = []
        if f["vcodec"] == "copy":
            notes.append("Copy keeps the picture exactly as it is – size, frame rate and keyframes can't change. "
                         + ("Sources that can't go into this container are re-encoded." if cont != "mkv" else ""))
        if f["vcodec"].startswith(("prores", "dnxhr")):
            notes.append("Every frame is a keyframe – best for editing, big files. AMVerge: use its AI scene "
                         "detection with these files, not keyframe detection.")
        if x26x and f["qmode"] == "crf":
            notes.append(f"Quality {f['crf']}: lower = better and bigger (16–18 ≈ visually lossless, 20–23 small).")
        if f["keyframes"] == "scene" and x26x:
            notes.append("A keyframe at every scene cut (at most 10 s apart) – AMVerge's keyframe detection then "
                         "cuts exactly at the scenes.")
        if f["acodec"] == "pcm24" and cont == "mov":
            notes.append("24-bit PCM in MOV: some Premiere versions refuse it – 16-bit is the safe choice.")
        self.lbl_vnote.setText("  ".join(notes))
        self.lbl_vnote.setVisible(bool(notes))

    # ------------------------------------------------------------------ theme / settings
    def apply_theme(self, theme, accent, save=True, custom=None):
        if custom is not None:
            self.custom = valid_base(custom) or self.custom
        self.theme, self.accent = theme, accent
        self.c = c = theme_colors(theme, accent, self.custom)
        QtWidgets.QApplication.instance().setStyleSheet(build_qss(c))
        self.poster.set_colors(c)
        self.strip.set_colors(c)
        self.logo.set_colors(c)
        self.tree.empty_color = c["muted"]
        self.tree.text_color = c["text"]
        self.tree.line_color = c["border_hi"]
        self.tree.logo_colors = {"accent": c["accent"], "clip2": c["text"], "clip3": c["border_hi"]}
        self.btn_add_files.setIcon(make_icon("file", c["accent_text"]))
        self.btn_add_folder.setIcon(make_icon("folder", c["accent_text"]))
        self.btn_add_bd.setIcon(make_icon("disc", c["accent_text"]))
        self._show_update_flag()
        if self.app_update:
            self._show_app_update(self.app_update)
        set_dark_titlebar(self, c["dark"])
        for key, it in self.items.items():
            self._set_icon(it, self.sources.get(key))
            st = it.data(self.C_STATUS, Qt.ItemDataRole.UserRole)
            if st:
                self._set_status(it, it.text(self.C_STATUS), st)
        self._refresh_names()
        if hasattr(self, "lbl_fmt"):
            self._set_format(self.fmt, save=False)
        if hasattr(self, "editor"):
            for it in self.items.values():
                self._refresh_row(it)
        self.tree.viewport().update()
        if save:
            self.settings.setValue("theme", theme)
            self.settings.setValue("accent", accent)
            if self.custom:
                self.settings.setValue("custom_colors", json.dumps(self.custom))

    def set_tooltips(self, on):
        self.tip_filter.enabled = bool(on)
        if not on:
            QtWidgets.QToolTip.hideText()
        self.settings.setValue("tooltips", "true" if on else "false")

    def _state_color(self, state):
        c = self.c
        return {"idle": c["muted"], "run": c["warn"], "ok": c["accent_text"], "muted": c["border_hi"],
                "warn": c["warn"], "err": c["err"]}.get(state, c["muted"])

    def _open_settings(self, page=0):
        dlg = SettingsDialog(self, page)
        dlg.exec()

    def _load_settings(self):
        s = self.settings
        stems = s.value("stems", "dialog,effect")
        stems = stems if isinstance(stems, str) else ",".join(stems)
        try:
            tpl = json.loads(s.value("template", "") or "null")
        except (TypeError, ValueError):
            tpl = None
        if not isinstance(tpl, list) or not tpl:      # MOV Maker / 3.x: AI on/off, stems, one or separate tracks
            lang = str(s.value("lang", "jpn") or "jpn")
            st = [x for x in stems.split(",") if x in ALL_STEMS] or ["dialog", "effect"]
            if s.value("ai", "true") != "true" or set(st) == ALL_STEMS and s.value("separate", "false") != "true":
                cont = ["orig"]
            elif s.value("separate", "false") == "true":
                cont = [x for x, _ in STEMS if x in st]
            else:
                cont = ["+".join(x for x, _ in STEMS if x in st)]
            tpl = [{"a": 0, "lang": lang, "ch": None, "content": c if c in CONTENT_SHORT else "dialog+effect"}
                   for c in cont]
        self.template = tpl
        self.cb_hq.setChecked(s.value("hq", "false") == "true")
        fmt = None
        try:
            fmt = json.loads(s.value("format", "") or "null")
        except (TypeError, ValueError):
            fmt = None
        if not isinstance(fmt, dict):     # MOV Maker: video mode + sample rate + channels
            old_v = s.value("video", "copy")
            fmt = dict(DEFAULT_FORMAT, vcodec=old_v if old_v in dict(VCODECS) else "copy")
            try:
                fmt["samplerate"] = int(s.value("samplerate", 48000))
                fmt["channels"] = int(s.value("channels", 2))
            except (TypeError, ValueError):
                pass
        self._set_format(fmt, save=False)
        self.seg_side.set_value("adv" if s.value("side_tab", "basic") == "adv" else "basic", emit=True)
        self.ed_out.setText(s.value("out_dir", ""))
        self.ed_pattern.setText(s.value("pattern", "{name}_{stems}"))
        self.cb_skip.setChecked(s.value("skip", "true") == "true")
        self.cb_keep.setChecked(s.value("keep", "false") == "true")
        self._set_combo_data(self.cmb_prev_len, int(s.value("prev_len", 20)))
        self.strip.set_window(0, float(self.cmb_prev_len.currentData()))
        geo = s.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)

    def _save_settings(self):
        s = self.settings
        s.setValue("template", json.dumps(self.template))
        s.setValue("hq", "true" if self.cb_hq.isChecked() else "false")
        s.setValue("format", json.dumps(self.fmt))
        s.setValue("side_tab", self.seg_side.value())
        s.setValue("out_dir", self.ed_out.text().strip())
        s.setValue("pattern", self.ed_pattern.text())
        s.setValue("skip", "true" if self.cb_skip.isChecked() else "false")
        s.setValue("keep", "true" if self.cb_keep.isChecked() else "false")
        s.setValue("prev_len", self.cmb_prev_len.currentData())
        s.setValue("geometry", self.saveGeometry())
        s.sync()

    @staticmethod
    def _set_combo_data(combo, value):
        for i in range(combo.count()):
            if str(combo.itemData(i)) == str(value):
                combo.setCurrentIndex(i)
                return

    # ------------------------------------------------------------------ updates
    def _load_update_result(self):
        raw = self.settings.value("update_result", "")
        try:
            self.update_result = json.loads(raw) if raw else None
        except (TypeError, ValueError):
            self.update_result = None
        if self.update_result:
            # model files may have changed since -> recompute locally
            rel = self.update_result.get("release")
            sizes = rel.get("assets") if rel and rel.get("tag") == MODEL_TAG else None
            self.update_result["models"] = model_state(sizes)
            for p in self.update_result.get("packages", []):
                cur = installed_version(p["name"])
                p["installed"] = cur
                p["update"] = bool(cur and p.get("latest") and ver_tuple(p["latest"]) > ver_tuple(cur)
                                   and not (p["name"] == "torch" and torch_variant() in PINNED_TORCH))
        self._show_update_flag()

    def set_update_result(self, res):
        self.update_result = res
        try:
            self.settings.setValue("update_result", json.dumps(res))
            self.settings.setValue("last_update_check", float(res.get("time", time.time())))
        except (TypeError, ValueError):
            pass
        self._show_update_flag()

    def _show_update_flag(self):
        on = updates_available(self.update_result)
        self.btn_settings.setText("Settings  ·  Updates" if on else "Settings")
        self.btn_settings.setIcon(make_icon("gear", self.c["accent_text"] if on else self.c["muted"]))
        set_state(self.btn_settings, "update" if on else "")
        tip(self.btn_settings, "updates_dot" if on else "settings")

    def _auto_update_check(self):
        if self.settings.value("auto_update", "true") != "true":
            return
        last = float(self.settings.value("last_update_check", 0) or 0)
        if time.time() - last < UPDATE_EVERY:
            return
        th = UpdateCheckThread(self)
        th.result.connect(self.set_update_result)
        th.finished.connect(lambda th=th: th.deleteLater())
        self._auto_th = th
        th.start()

    # -- app update (GitHub)
    def _check_app_update(self, manual=True):
        if any(t.mode == "check" for t in self._app_threads):
            return
        if manual and self.app_update and self.app_update.get("newer"):
            return self._ask_app_update(self.app_update)
        if manual:
            self.btn_app_upd.setEnabled(False)
            self.lbl_state.setText("Looking for a new RawPrep version …")
        th = AppUpdateThread("check", parent=self)
        th.checked.connect(lambda info, m=manual: self._on_app_checked(info, m))
        th.failed.connect(lambda msg, m=manual: self._on_app_failed(msg, m))
        self._start_app_thread(th)

    def _start_app_thread(self, th):
        th.finished.connect(lambda th=th: (self._app_threads.remove(th) if th in self._app_threads else None,
                                           th.deleteLater()))
        self._app_threads.append(th)
        th.start()

    def _on_app_checked(self, info, manual):
        self.btn_app_upd.setEnabled(True)
        self.settings.setValue("last_app_check", time.time())
        if info.get("newer"):
            first = (self.app_update or {}).get("version") != info.get("version")
            self.app_update = info
            self._show_app_update(info)
            if first:
                self.log(f"RawPrep {info.get('version')} is available (you have {APP_VERSION}) – "
                         "click “Update” at the bottom right.")
            if manual:
                self._ask_app_update(info)
        elif manual:
            self.lbl_state.setText(f"✓  You have the newest version ({APP_VERSION}).")

    def _on_app_failed(self, msg, manual):
        self.btn_app_upd.setEnabled(True)
        if manual:
            self.lbl_state.setText("Update check failed.")
            QtWidgets.QMessageBox.warning(self, APP_NAME, f"Could not check for a new version:\n{msg}")
        else:
            self.log(f"App update check: {msg}")

    def _show_app_update(self, info):
        """The update button lights up in the accent color with the new version number."""
        notes = str(info.get("notes") or "").strip()
        self.btn_app_upd.setText(f"●  Update to {info.get('version')}")
        set_state(self.btn_app_upd, "new")
        tip(self.btn_app_upd, f"RawPrep {info.get('version')} is ready",
            f"You have {APP_VERSION}. Click to update – RawPrep restarts afterwards."
            + (f"\n\nNew: {notes[:400]}" if notes else ""))

    def _ask_app_update(self, info):
        if self.worker is not None:
            QtWidgets.QMessageBox.information(self, APP_NAME, "Please wait until the export is finished.")
            return
        notes = str(info.get("notes") or "").strip()
        q = QtWidgets.QMessageBox.question(
            self, "Update app", f"RawPrep {info.get('version')} is available (you have {APP_VERSION})."
            + (f"\n\n{notes[:600]}" if notes else "") + "\n\nUpdate now? RawPrep restarts afterwards.")
        if q != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        self.btn_app_upd.setEnabled(False)
        self.btn_start.setEnabled(False)
        self.lbl_state.setText(f"Updating to {info.get('version')} …")
        QtWidgets.QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
        th = AppUpdateThread("install", info, self)
        th.status.connect(self.lbl_state.setText)
        th.installed.connect(self._on_app_installed)
        th.failed.connect(self._on_app_install_failed)
        self._start_app_thread(th)

    def _on_app_install_failed(self, msg):
        QtWidgets.QApplication.restoreOverrideCursor()
        self.btn_app_upd.setEnabled(True)
        self._update_buttons()
        self.lbl_state.setText("Update failed.")
        self.log(f"App update failed: {msg}")
        QtWidgets.QMessageBox.warning(self, APP_NAME, f"The update failed:\n{msg}\n\nRawPrep keeps working "
                                                      "with the current version.")

    def _on_app_installed(self, path):
        QtWidgets.QApplication.restoreOverrideCursor()
        self.log(f"✓ RawPrep updated – restarting …")
        self._restart_path = path
        self.close()

    def run_updater(self, packages, torch_up, ffmpeg_up):
        if self.worker is not None:
            return False
        try:
            launch_updater(packages, torch_up, ffmpeg_up)
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, APP_NAME, f"Could not start the updater:\n{e}")
            return False
        self._closing_for_update = True
        QtCore.QTimer.singleShot(150, self.close)
        return True

    # ------------------------------------------------------------------ options
    def _on_options_changed(self, *_):
        self._update_mode_hint()
        self._refresh_names()
        self._update_buttons()

    def _update_mode_hint(self):
        ai = self._uses_ai()
        n = len(self.template)
        txt = ("Every file: " + "  ·  ".join(f"{track_num(i)} {t.get('lang') or ''} "
                                              f"{'/'.join(t['ch']) + ' ' if t.get('ch') else ''}"
                                              f"{CONTENT_SHORT.get(t['content'], t['content'])}"
                                              for i, t in enumerate(self.template))
               + ".  Select a file to change its tracks (source, channels, AI) under the list.")
        if ai and self.cb_hq.isChecked():
            missing = [x for x in MODELS_HQ if not (MODEL_DIR / x).is_file()]
            if missing:
                txt += f"  {len(missing)} extra model(s) are downloaded on first use."
        if not ai:
            txt += "  No AI needed – very fast."
        self.lbl_mode.setText(txt if n else "")
        self.cb_hq.setEnabled(ai and self.worker is None)

    def _collect_opts(self):
        return {

            "hq": self.cb_hq.isChecked(),
            "fmt": dict(self.fmt),
            "out_dir": self.ed_out.text().strip(),
            "skip_existing": self.cb_skip.isChecked(),
            "keep_stems": self.cb_keep.isChecked(),
        }

    # ------------------------------------------------------------------ adding sources
    def _pick_files(self):
        start = self.settings.value("last_in", "")
        exts = " ".join(f"*{e}" for e in sorted(VIDEO_EXTS))
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Choose video files", start, f"Video ({exts});;All files (*.*)")
        if files:
            self.settings.setValue("last_in", str(Path(files[0]).parent))
            self.add_paths(files)

    def _pick_folder(self):
        start = self.settings.value("last_in", "")
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Choose folder", start)
        if folder:
            self.settings.setValue("last_in", folder)
            self.add_paths([folder])

    def _pick_bluray(self):
        start = self.settings.value("last_bd", "") or self.settings.value("last_in", "")
        folder = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Choose the Blu-ray folder (disc folder, BDMV, or a folder with DISC1, DISC2 …)", start)
        if not folder:
            return
        self.settings.setValue("last_bd", folder)
        discs = find_bdmv(folder)
        if not discs:
            QtWidgets.QMessageBox.information(
                self, APP_NAME, "No Blu-ray found in this folder.\n\nPick the folder that contains BDMV "
                                "(or BDMV itself).")
            return
        self._scan_discs(discs)

    def add_paths(self, paths):
        if self.worker is not None:
            return
        files, discs = collect_inputs(paths)
        if discs:
            self._scan_discs(discs)
        if files:
            self.add_sources([file_source(f) for f in files])
        elif not discs and paths:
            self.log("No (new) video files found.")

    def _scan_discs(self, bdmvs):
        if not FFPROBE:
            self.log("ERROR: ffprobe not found.")
            return
        self.lbl_state.setText(f"Reading Blu-ray ({len(bdmvs)} disc{'s' if len(bdmvs) != 1 else ''}) …")
        QtWidgets.QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
        th = ScanThread(bdmvs, self)
        th.scanned.connect(self._on_scanned)
        th.finished.connect(lambda th=th: (self.scan_threads.remove(th) if th in self.scan_threads else None,
                                           th.deleteLater()))
        self.scan_threads.append(th)
        th.start()

    def _on_scanned(self, discs, errors):
        QtWidgets.QApplication.restoreOverrideCursor()
        self.lbl_state.setText("Ready.")
        for e in errors:
            self.log(f"Blu-ray: {e}")
        if not discs:
            if errors:
                QtWidgets.QMessageBox.warning(self, APP_NAME, "Could not read the Blu-ray:\n\n" + "\n".join(errors[:5]))
            return
        dlg = BluRayDialog(self, discs, self.list_dir, self.c)
        if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        srcs = [dlg.source_for(d, t) for d, t in dlg.selected()]
        self.add_sources(srcs)
        self.log(f"Blu-ray: {len(srcs)} title(s) added.")

    def add_sources(self, srcs):
        srcs = [s for s in srcs if s["key"] not in self.items]
        if not srcs:
            return
        if not FFPROBE:
            self.log("ERROR: ffprobe not found.")
            return
        if not self.ed_out.text().strip():
            first = Path(srcs[0]["path"])
            base = first.parent
            if srcs[0]["kind"] == "bd":   # next to the disc folder, not inside BDMV/STREAM
                base = Path(srcs[0]["key"][3:].split("#")[0]).parent.parent
            self.ed_out.setText(str(base / "out"))
        self.tree.blockSignals(True)
        for src in srcs:
            it = QtWidgets.QTreeWidgetItem(["", "", "", "", "", "", ""])
            short = {"Main feature": "main", "Episode": "episode", "Play all": "play all"}.get(src.get("tag"), "")
            it.setText(self.C_FILE, src["name"] + (f"  ({short})" if short else ""))
            it.setToolTip(self.C_FILE, tip_html(src["name"] + (f"  ·  {src['tag']}" if src.get("tag") else ""),
                                                src.get("tip") or src["path"]))
            it.setData(self.C_FILE, Qt.ItemDataRole.UserRole, src["key"])
            it.setSizeHint(self.C_FILE, QtCore.QSize(0, 34))
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsEditable)
            self._set_icon(it, src)
            if src.get("duration"):
                it.setText(self.C_LEN, fmt_time(src["duration"]))
            self.tree.addTopLevelItem(it)
            self.items[src["key"]] = it
            self.sources[src["key"]] = src
            self._set_status(it, "Analyzing …", "run")
        self.tree.blockSignals(False)
        th = ProbeThread(srcs, self)
        th.result.connect(self._on_probe)
        th.done.connect(self._probe_finished)
        self.probe_threads.append(th)
        th.start()
        self.log(f"{len(srcs)} source(s) added.")
        self._refresh_names()
        self._update_buttons()

    def _set_icon(self, it, src):
        if src is not None:
            it.setIcon(self.C_FILE, make_icon("disc" if src["kind"] == "bd" else "film",
                                              self.c["accent_text"] if src["kind"] == "bd" else self.c["muted"]))

    def _probe_finished(self, th):
        th.wait()
        if th in self.probe_threads:
            self.probe_threads.remove(th)
        th.deleteLater()
        self._update_buttons()

    def _on_probe(self, key, info, err):
        it = self.items.get(key)
        if it is None:
            return
        if info is None:
            self._set_status(it, "Error", "err")
            it.setToolTip(self.C_STATUS, err)
            self.log(f"Analysis failed: {self.sources[key]['name']}: {err}")
            return
        self.infos[key] = info
        self.tree.blockSignals(True)
        it.setText(self.C_LEN, fmt_time(info["duration"]))
        it.setToolTip(self.C_LEN, video_summary(info))
        self.tree.blockSignals(False)
        self._row_tracks(key)
        self._refresh_row(it)
        self._set_status(it, "Ready", "idle")
        self._rebuild_prev_files()
        self._sync_quick()
        self._refresh_names()
        if self.tree.currentItem() is None:
            self.tree.setCurrentItem(it)
        elif self.tree.currentItem() is it:
            self._update_preview_panel()
        self._update_buttons()

    def _remove_selected(self):
        if self.worker is not None:
            return
        for it in self.tree.selectedItems():
            key = it.data(self.C_FILE, Qt.ItemDataRole.UserRole)
            self.items.pop(key, None)
            self.infos.pop(key, None)
            self.sources.pop(key, None)
            self.rtracks.pop(key, None)
            self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(it))
        self._rebuild_prev_files()
        self._update_preview_panel()
        self._refresh_names()
        self._update_buttons()

    def _clear(self):
        if self.worker is not None:
            return
        self.tree.clear()
        self.items.clear()
        self.infos.clear()
        self.sources.clear()
        self.rtracks.clear()
        self._stop_preview()
        self._rebuild_prev_files()
        self._update_preview_panel()
        self._refresh_names()
        self._update_buttons()

    def _set_status(self, it, text, state):
        self.tree.blockSignals(True)
        col = self._state_color(state)
        it.setText(self.C_STATUS, text)
        it.setData(self.C_STATUS, Qt.ItemDataRole.UserRole, state)
        it.setForeground(self.C_STATUS, QtGui.QBrush(QtGui.QColor(col)))
        it.setIcon(self.C_STATUS, make_icon("dot", col, 12))
        self.tree.blockSignals(False)

    # -- output names (pattern, or renamed by double-click)
    def _on_double_click(self, it, col):
        if col == self.C_OUT and self.worker is None:
            self.tree.editItem(it, self.C_OUT)

    def _on_item_changed(self, it, col):
        if col != self.C_OUT or self._names_busy:
            return
        text = it.text(self.C_OUT).strip()
        if re.search(r"\.(mov|mp4|mkv)$", text, re.I):
            text = text[:-4]
        auto = it.data(self.C_OUT, Qt.ItemDataRole.ToolTipRole)
        ext = "." + self.fmt["container"]
        it.setData(self.C_OUT, Qt.ItemDataRole.UserRole, safe_filename(text) if text and
                   (safe_filename(text) + ext) != auto else None)
        self._refresh_names()

    def _refresh_names(self, *_):
        pattern = self.ed_pattern.text() or "{name}"
        first = None
        self._names_busy = True
        self.tree.blockSignals(True)
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            key = it.data(self.C_FILE, Qt.ItemDataRole.UserRole)
            src = self.sources.get(key)
            tag, ch = self._row_tag(key)
            row_tag = tag if ch == "all" else f"{tag}_{ch}"
            ext = self.fmt["container"]
            auto = make_out_name(pattern, src["stem"] if src else "output", i + 1, row_tag, ch, ext)
            custom = it.data(self.C_OUT, Qt.ItemDataRole.UserRole)
            if custom and re.search(r"\.(mov|mp4|mkv)$", custom, re.I):    # renamed in an older version
                custom = custom[:-4]
            name = f"{custom}.{ext}" if custom else auto
            it.setText(self.C_OUT, name)
            it.setData(self.C_OUT, Qt.ItemDataRole.ToolTipRole, auto)
            f = it.font(self.C_OUT)
            f.setItalic(bool(custom))
            it.setFont(self.C_OUT, f)
            it.setForeground(self.C_OUT, QtGui.QBrush(QtGui.QColor(self.c["text"] if custom else self.c["muted"])))
            if first is None:
                first = name
        self.tree.blockSignals(False)
        self._names_busy = False
        acc = self.c["accent_text"]
        if first:
            self.lbl_preview.setText(f"First file: <span style='color:{acc}'>{_esc(first)}</span>")
        else:
            example = make_out_name(pattern, "Show.S01E01.1080p", 1, self._row_tag(None)[0], ext=self.fmt["container"])
            self.lbl_preview.setText(f"Example: <span style='color:{acc}'>{_esc(example)}</span>")

    def _update_buttons(self, *_):
        running = self.worker is not None
        probing = bool(self.probe_threads)
        n = self.tree.topLevelItemCount()
        ready = sum(1 for k in self.items if k in self.infos)
        n_bd = sum(1 for s in self.sources.values() if s["kind"] == "bd")
        self.lbl_count.setText("" if not n else f"{n} row{'s' if n != 1 else ''}" +
                               (f" · {n_bd} Blu-ray title{'s' if n_bd != 1 else ''}" if n_bd else ""))
        self.lbl_count.setVisible(bool(n))
        for w in (self.btn_add_files, self.btn_add_folder, self.btn_add_bd, self.btn_clear, self.ed_out,
                  self.btn_out, self.ed_pattern, self.cmb_preset, self.adv_widget,
                  self.cb_skip, *self.quick_btns.values()):
            w.setEnabled(not running)
        ai = self._uses_ai()
        self.cb_keep.setEnabled(not running and ai)
        self.cb_hq.setEnabled(not running and ai)
        self.editor.set_locked(running)
        self.btn_remove.setEnabled(not running and bool(self.tree.selectedItems()))
        self.tree.setAcceptDrops(not running)
        prev_busy = bool(self.preview_threads)
        job = self._current_job()
        cur_ok = job is not None
        for b in self.prev_solo_btns:
            b.setEnabled(cur_ok)
        ai_prev = self.seg_mode.value() == "result" and job is not None and job["content"] != "orig"
        self.btn_listen.setEnabled(cur_ok and not (ai_prev and running))
        self.strip.setEnabled(cur_ok)
        self.cmb_prev_file.setEnabled(self.cmb_prev_file.count() > 0)
        self.cmb_prev_track.setEnabled(cur_ok and not running)
        self.btn_start.setEnabled(not running and not probing and not prev_busy and ready > 0
                                  and bool(self.ed_out.text().strip()) and bool(FFMPEG))
        self.btn_cancel.setEnabled(running)

    # ------------------------------------------------------------------ output folder
    def _pick_out(self):
        start = self.ed_out.text().strip() or self.settings.value("last_in", "")
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Choose output folder", start)
        if folder:
            self.ed_out.setText(folder)

    def _open_out(self):
        folder = self.ed_out.text().strip()
        if folder and Path(folder).is_dir():
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(folder))

    # ------------------------------------------------------------------ start / stop
    def _start(self):
        opts = self._collect_opts()
        if self._uses_ai():
            missing = ai_missing()
            if missing:
                QtWidgets.QMessageBox.critical(
                    self, APP_NAME, "Python packages for the AI separation are missing: " + ", ".join(missing)
                    + "\n\nPlease run the RawPrep setup again.")
                return
        self._stop_preview()
        jobs = []
        names = {}
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            key = it.data(self.C_FILE, Qt.ItemDataRole.UserRole)
            info = self.infos.get(key)
            if info is None:
                continue
            out_name = it.text(self.C_OUT)
            k = out_name.lower()
            if k in names:
                QtWidgets.QMessageBox.warning(
                    self, APP_NAME, f"Two rows would create the same file:\n{out_name}\n\nRename one of them "
                                    "(double-click the OUTPUT name) or use {idx} in the file name pattern.")
                return
            names[k] = True
            src = self.sources[key]
            jobs.append({"row": i, "src": src, "name": src["name"], "info": info, "tracks": self._job_tracks(key),
                         "out_name": out_name})
            self._set_status(it, "Waiting", "muted")
        if not jobs:
            return
        try:
            Path(opts["out_dir"]).mkdir(parents=True, exist_ok=True)
        except OSError as e:
            QtWidgets.QMessageBox.critical(self, APP_NAME, f"Invalid output folder:\n{e}")
            return
        self._save_settings()
        self.pb_file.setValue(0)
        self.pb_total.setValue(0)
        self.log("─" * 60)
        self.log(f"Start · {len(jobs)} file(s) · {format_summary(self.fmt)} → {opts['out_dir']}")
        self._t_start = time.monotonic()
        self.worker = Worker(jobs, opts, self.separator, self)
        self.worker.sig_log.connect(self.log)
        self.worker.sig_status.connect(self._on_job_status)
        self.worker.sig_file_progress.connect(lambda f: self.pb_file.setValue(int(f * 1000)))
        self.worker.sig_overall.connect(self._on_overall)
        self.worker.sig_done.connect(self._on_done)
        self.worker.finished.connect(self._on_worker_finished)
        self._update_buttons()
        self.worker.start()

    def _cancel(self):
        if self.worker is not None:
            self.worker.cancel()
            self.lbl_state.setText("Cancelling …")

    def _on_job_status(self, row, text, state):
        it = self.tree.topLevelItem(row)
        if it is not None:
            self._set_status(it, text, state)
            if state == "run":
                self.tree.scrollToItem(it)
                self.lbl_state.setText(f"{self.sources[it.data(self.C_FILE, Qt.ItemDataRole.UserRole)]['name']} · {text}")

    def _on_overall(self, frac):
        self.pb_total.setValue(int(frac * 1000))
        elapsed = time.monotonic() - self._t_start
        self.setWindowTitle(f"{int(frac * 100)}% · {APP_NAME}")
        if frac > 0.02:
            remaining = elapsed / frac - elapsed
            self.lbl_eta.setText(f"{fmt_time(elapsed)} elapsed · about {fmt_time(remaining)} left")
        else:
            self.lbl_eta.setText(f"{fmt_time(elapsed)} elapsed")

    def _on_done(self, ok, skipped, failed, cancelled):
        total = fmt_time(time.monotonic() - self._t_start)
        msg = f"{'Cancelled' if cancelled else 'Done'} · {ok} created"
        if skipped:
            msg += f" · {skipped} skipped"
        if failed:
            msg += f" · {failed} failed (details: Details / rawprep.log)"
        msg += f" · {total}"
        self.log(msg)
        self.lbl_state.setText(msg)
        self.lbl_eta.setText("")
        self.setWindowTitle(APP_NAME)
        if not cancelled:
            self.pb_total.setValue(1000)
        if failed and self.log_view.isHidden():
            self._toggle_log()
        QtWidgets.QApplication.alert(self)

    def _on_worker_finished(self):
        if self.worker is not None:
            self.worker.deleteLater()
        self.worker = None
        self._update_buttons()

    # ------------------------------------------------------------------ log
    def log(self, text):
        self.log_view.appendPlainText(text)
        sb = self.log_view.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _toggle_log(self):
        show = self.log_view.isHidden()
        self.log_view.setVisible(show)
        self.btn_details.setText(("▾" if show else "▸") + "  Details")

    # ------------------------------------------------------------------ preview
    def _current_job(self):
        """The selected row + the output track picked under Preview -> Audio."""
        it = self.tree.currentItem()
        if it is None:
            return None
        key = it.data(self.C_FILE, Qt.ItemDataRole.UserRole)
        info = self.infos.get(key)
        if info is None:
            return None
        tracks = self._job_tracks(key)
        if not tracks:
            return None
        i = max(0, min(self.cmb_prev_track.currentIndex(), len(tracks) - 1))
        return dict(tracks[i], key=key, src=self.sources[key], info=info, track_i=i)

    def _rebuild_prev_files(self):
        cur = self.tree.currentItem()
        cur_key = cur.data(self.C_FILE, Qt.ItemDataRole.UserRole) if cur is not None else None
        self.cmb_prev_file.blockSignals(True)
        self.cmb_prev_file.clear()
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            key = it.data(self.C_FILE, Qt.ItemDataRole.UserRole)
            if key in self.infos:
                self.cmb_prev_file.addItem(self.sources[key]["name"], key)
                self.cmb_prev_file.setItemData(self.cmb_prev_file.count() - 1,
                                               self.sources[key].get("tip") or key, Qt.ItemDataRole.ToolTipRole)
        self.cmb_prev_file.setCurrentIndex(self.cmb_prev_file.findData(cur_key) if cur_key else -1)
        self.cmb_prev_file.blockSignals(False)

    def _on_prev_file_changed(self, idx):
        key = self.cmb_prev_file.itemData(idx)
        it = self.items.get(key)
        if it is not None and self.tree.currentItem() is not it:
            self.tree.setCurrentItem(it)
            self.tree.scrollToItem(it)

    def _on_prev_track_changed(self, idx):
        self._update_solo_buttons()
        self._update_buttons()

    def _update_solo_buttons(self):
        while self.prev_solo_box.count():
            item = self.prev_solo_box.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self.prev_solo_btns = []
        job = self._current_job()
        if job is None:
            return
        for i, n in enumerate(job["ch_names"]):
            b = tip(QtWidgets.QPushButton(ch_short(n)), f"Solo: {CH_LONG.get(n, 'channel')}",
                    "Plays only this channel – handy to find the dialogue (usually C).")
            b.setObjectName("chip")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, idx=i: self._preview("solo", idx))
            self.prev_solo_box.addWidget(b)
            self.prev_solo_btns.append(b)

    def _fill_prev_tracks(self):
        """Preview -> Audio lists the output tracks of the selected file."""
        it = self.tree.currentItem()
        key = it.data(self.C_FILE, Qt.ItemDataRole.UserRole) if it is not None else None
        cur = max(0, self.cmb_prev_track.currentIndex())
        self.cmb_prev_track.blockSignals(True)
        self.cmb_prev_track.clear()
        if key in self.infos:
            for i, t in enumerate(self._row_tracks(key)):
                self.cmb_prev_track.addItem(self._track_text(key, t, i))
            self.cmb_prev_track.setCurrentIndex(min(cur, self.cmb_prev_track.count() - 1))
        self.cmb_prev_track.blockSignals(False)
        self._update_solo_buttons()

    def _update_preview_panel(self, *_):
        self._show_editor()
        job = self._current_job()
        self.cmb_prev_file.blockSignals(True)
        self.cmb_prev_file.setCurrentIndex(self.cmb_prev_file.findData(job["key"]) if job else -1)
        self.cmb_prev_file.blockSignals(False)
        self._fill_prev_tracks()
        job = self._current_job()
        self._update_solo_buttons()
        if job is None:
            self.lbl_src_info.setText("")
            if self._prev_key is not None:
                self._stop_preview()
                self.poster.clear()
                self.strip.reset(0)
            self._prev_key = None
            self._update_buttons()
            return
        info = job["info"]
        self.lbl_src_info.setText(video_summary(info))
        if self._prev_key != job["key"]:
            self._stop_preview()
            self._prev_key = job["key"]
            dur = info["duration"] or 0
            self.strip.reset(dur)
            self.strip.set_window(dur / 3 if dur > 90 else 0, float(self.cmb_prev_len.currentData()))
            self._load_strip(job)
            self._grab_poster()
        self._update_buttons()

    def _load_strip(self, job):
        key = job["key"]
        cache = self._strip_cache.setdefault(key, {})
        for i, data in cache.items():
            self.strip.set_thumb(i, data)
        todo = [(i, t) for i, t in self.strip.thumb_times() if i not in cache]
        if not todo:
            return
        for th in self.frame_threads:
            if getattr(th, "kind", "") == "strip":
                th.stop.set()
        self._frame_req += 1
        th = FrameThread(self._frame_req, job["src"], todo, 200, self)
        th.kind = "strip"
        th.key = key
        th.frame.connect(lambda req, i, data, key=key: self._on_strip_frame(key, i, data))
        th.finished.connect(lambda th=th: self.frame_threads.remove(th) if th in self.frame_threads else None)
        self.frame_threads.append(th)
        th.start()

    def _on_strip_frame(self, key, i, data):
        if data:
            self._strip_cache.setdefault(key, {})[i] = data
        if key == self._prev_key:
            self.strip.set_thumb(i, data)

    def _on_strip_moved(self, start):
        if self.player is not None and self.video_stack.currentWidget() is not self.poster:
            self._stop_preview()
        self._poster_timer.start()

    def _grab_poster(self):
        job = self._current_job()
        if job is None:
            return
        t = self.strip.start
        self._frame_req += 1
        req = self._frame_req
        self._poster_req = req
        th = FrameThread(req, job["src"], [("poster", t)], 960, self)
        th.kind = "poster"
        th.frame.connect(lambda r, _tag, data, t=t: self._on_poster(r, data, t))
        th.finished.connect(lambda th=th: self.frame_threads.remove(th) if th in self.frame_threads else None)
        self.frame_threads.append(th)
        th.start()

    def _on_poster(self, req, data, t):
        if req != getattr(self, "_poster_req", None) or self.preview_threads:
            return
        if data:
            self.poster.set_image(data, fmt_time(t))
        else:
            self.poster.clear("No picture at this position")
        if self.video_stack.currentWidget() is not self.poster and (
                self.player is None or self.player.source().isEmpty()):
            self.video_stack.setCurrentWidget(self.poster)

    def _on_volume(self, v):
        if self.audio_out is not None:
            self.audio_out.setVolume(v / 100.0)

    def _ensure_player(self):
        if self.player is None and QTMM_OK:
            try:
                self.audio_out = QAudioOutput(self)
                self.audio_out.setVolume(self.sl_vol.value() / 100.0)
                self.player = QMediaPlayer(self)
                self.player.setAudioOutput(self.audio_out)
                if self.video_widget is not None:
                    self.player.setVideoOutput(self.video_widget)
                self.player.positionChanged.connect(self._on_player_pos)
                self.player.durationChanged.connect(self._on_player_dur)
                self.player.playbackStateChanged.connect(self._on_player_state)
                self.player.errorOccurred.connect(self._on_player_error)
            except Exception as e:
                self.player = None
                self.log(f"QtMultimedia not usable ({e}), using ffplay.")
        return self.player

    def _preview(self, mode, solo_idx=None):
        job = self._current_job()
        if job is None:
            return
        if not FFMPEG:
            self.log("ERROR: ffmpeg not found.")
            return
        if not QTMM_OK and not FFPLAY:
            self.lbl_prev_state.setText("Playback not possible (QtMultimedia and ffplay missing).")
            return
        opts = self._collect_opts()
        opts["ai"] = job["content"] != "orig"
        opts["stems"] = [x for x in job["content"].split("+") if x in ALL_STEMS] if opts["ai"] else []
        needs_ai = mode == "result" and opts["ai"]
        if needs_ai and self.worker is not None:
            self.lbl_prev_state.setText("The AI preview is possible again after the export.")
            return
        if needs_ai:
            missing = ai_missing()
            if missing:
                self.lbl_prev_state.setText("AI preview not possible: packages missing (run the setup again).")
                return
        dur = job["info"]["duration"] or float(self.cmb_prev_len.currentData())
        length = min(float(self.cmb_prev_len.currentData()), dur)
        start = float(min(self.strip.start, max(0.0, dur - length)))
        with_video = self.cb_prev_video.isChecked() and self.cb_prev_video.isEnabled()
        self._stop_preview()
        for th in self.preview_threads:
            th.cancel()
        self._prev_req += 1
        self._prev_clip_start = start
        self._prev_len = length
        out = self.prev_dir / f"prev_{self._prev_req}"
        self.lbl_prev_state.setText("AI separation …" if needs_ai else "Preparing …")
        set_state(self.lbl_prev_state, "")
        self.video_stack.setCurrentWidget(self.poster)
        self.poster.set_busy("AI separation …" if needs_ai else "Preparing preview …", 0.0 if needs_ai else -1)
        th = PreviewThread(self._prev_req, job, start, length, mode, solo_idx, opts, self.separator, out,
                           with_video, self)
        th.ready.connect(self._on_preview_ready)
        th.failed.connect(self._on_preview_failed)
        th.progress.connect(self._on_preview_progress)
        th.log.connect(self.log)
        th.done.connect(self._on_preview_thread_done)
        self.preview_threads.append(th)
        self._update_buttons()
        th.start()

    def _on_preview_progress(self, req, text, frac):
        if req == self._prev_req:
            pct = f" {int(frac * 100)} %" if frac is not None and frac >= 0 else ""
            self.lbl_prev_state.setText(text + pct)
            self.poster.set_busy(text, frac)

    def _on_preview_thread_done(self, th):
        th.wait()
        if th in self.preview_threads:
            self.preview_threads.remove(th)
        th.deleteLater()
        if not self.preview_threads:
            self.poster.set_busy(None)
        self._update_buttons()

    def _on_preview_ready(self, req, path, desc, has_video, ab):
        if req != self._prev_req:
            return
        self._cleanup_preview_files(keep=path)
        self.poster.set_busy(None)
        loop = self.cb_prev_loop.isChecked()
        self.seg_ab.setVisible(ab)
        self.seg_ab.set_value("0")
        if self._ensure_player() is not None:
            if has_video and self.video_widget is not None:
                self.video_stack.setCurrentWidget(self.video_widget)
            else:
                self.video_stack.setCurrentWidget(self.poster)
            self.player.setLoops(-1 if loop else 1)
            self.player.setSource(QtCore.QUrl.fromLocalFile(path))
            if ab and hasattr(self.player, "setActiveAudioTrack"):
                try:
                    self.player.setActiveAudioTrack(0)
                except Exception:
                    pass
            elif ab:
                self.seg_ab.hide()
            self.player.play()
        elif FFPLAY:
            args = [FFPLAY, "-autoexit", "-loglevel", "quiet", "-window_title", f"{APP_NAME} preview"]
            if not has_video:
                args.append("-nodisp")
            if loop:
                args += ["-loop", "0"]
            self.seg_ab.hide()
            self._ffplay = subprocess.Popen(args + [path], creationflags=CREATE_NO_WINDOW)
        self.lbl_prev_state.setText(f"▶ {desc}")
        set_state(self.lbl_prev_state, "ok")

    def _on_preview_failed(self, req, msg):
        if req == self._prev_req:
            self.poster.set_busy(None)
            self.lbl_prev_state.setText("Preview failed (see Details)")
            set_state(self.lbl_prev_state, "error")
            self.log(f"Preview error: {msg}")

    def _ab_changed(self, key):
        if self.player is not None and hasattr(self.player, "setActiveAudioTrack"):
            try:
                self.player.setActiveAudioTrack(int(key))
            except Exception as e:
                self.log(f"A/B switch failed: {e}")

    def _toggle_play(self):
        fw = QtWidgets.QApplication.focusWidget()
        if isinstance(fw, (QtWidgets.QLineEdit, QtWidgets.QPlainTextEdit)) or (
                isinstance(fw, QtWidgets.QComboBox) and fw.isEditable()):
            return
        if self.player is None or self.player.source().isEmpty():
            if self.btn_listen.isEnabled():
                self._preview(self.seg_mode.value())
            return
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def _seek_clip(self, ms):
        if self.player is not None:
            self.player.setPosition(ms)

    def _apply_loop(self, on):
        if self.player is not None:
            self.player.setLoops(-1 if on else 1)

    def _on_player_pos(self, ms):
        if not self.sl_clip.isSliderDown():
            self.sl_clip.setValue(ms)
        start = getattr(self, "_prev_clip_start", 0.0)
        total = self.player.duration() if self.player is not None else 0
        self.lbl_clip.setText(f"{fmt_time(start + ms / 1000)} / {fmt_time(start + total / 1000)}")
        if self.player is not None and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.strip.set_playhead(start + ms / 1000)

    def _on_player_dur(self, ms):
        self.sl_clip.setRange(0, max(0, ms))
        self._on_player_pos(self.player.position() if self.player is not None else 0)

    def _on_player_state(self, state):
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.btn_prev_play.setText("❚❚" if playing else "▶")
        if not playing:
            self.strip.set_playhead(None)

    def _on_player_error(self, *args):
        if self.player is not None and self.player.errorString():
            self.log(f"Playback error: {self.player.errorString()}")

    def _stop_preview(self):
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QtCore.QUrl())
        if self._ffplay is not None and self._ffplay.poll() is None:
            self._ffplay.kill()
        self._ffplay = None
        self.sl_clip.setRange(0, 0)
        self.lbl_clip.setText("–:–– / –:––")
        self.seg_ab.hide()
        self.strip.set_playhead(None)
        self.video_stack.setCurrentWidget(self.poster)
        if not self.preview_threads:
            self.poster.set_busy(None)
            if self.lbl_prev_state.text().startswith("▶"):
                self.lbl_prev_state.setText("■ Stopped")
                set_state(self.lbl_prev_state, "")

    def _cleanup_preview_files(self, keep=None):
        for f in self.prev_dir.glob("prev_*"):
            if keep and str(f) == str(keep):
                continue
            try:
                f.unlink()
            except OSError:
                pass

    def showEvent(self, e):
        super().showEvent(e)
        set_dark_titlebar(self, self.c["dark"])

    def closeEvent(self, e):
        if self.worker is not None:
            r = QtWidgets.QMessageBox.question(self, APP_NAME, "An export is still running. Cancel it and close?")
            if r != QtWidgets.QMessageBox.StandardButton.Yes:
                e.ignore()
                return
            self.worker.cancel()
            self.worker.wait(15000)
        for th in list(self.probe_threads) + list(self.scan_threads):
            th.wait(5000)
        for th in list(self.preview_threads):
            th.cancel()
            th.wait(30000)
        for th in list(self.frame_threads):
            th.stop.set()
            th.wait(5000)
        self._stop_preview()
        if self.player is not None:
            self.player.setSource(QtCore.QUrl())
        shutil.rmtree(self.session_dir, ignore_errors=True)
        self._save_settings()
        e.accept()
        restart = getattr(self, "_restart_path", None)
        if restart:
            try:
                subprocess.Popen([sys.executable, restart], cwd=str(Path(restart).parent), close_fds=True)
            except OSError as ex:
                write_log_file(f"Restart after update failed: {ex}")


def _excepthook(etype, value, tb):
    text = "".join(traceback.format_exception(etype, value, tb))
    write_log_file("Unexpected error:\n" + text)
    try:
        QtWidgets.QMessageBox.critical(None, APP_NAME, f"Unexpected error:\n{value}\n\nDetails in {LOG_PATH.name}")
    except Exception:
        pass


def setup_cli(argv):
    """Used by the setup: '--check' prints the environment, '--download-model'
    fetches the standard model so the first run does not have to."""
    if "--check" in argv:
        import torch
        import demucs.apply  # noqa: F401
        import demucs.states  # noqa: F401
        import soundfile  # noqa: F401
        gpu = "none"
        if torch.cuda.is_available():
            try:
                (torch.ones(8, device="cuda") * 2).sum().item()
                gpu = torch.cuda.get_device_name(0)
            except Exception as e:
                gpu = f"not usable ({str(e).splitlines()[0][:80]})"
        print(f"torch {torch.__version__} · GPU: {gpu} · ffmpeg: {'ok' if FFMPEG else 'MISSING'}")
        return 0
    if "--download-model" in argv:
        MODEL_DIR.mkdir(exist_ok=True)
        for name in MODELS_FAST:
            path = MODEL_DIR / name
            if path.is_file():
                print(f"{name}: already there")
                continue
            print(f"Downloading {name} …")
            download_file(MODEL_URL + name, path)
        return 0
    return None


def main():
    rc = setup_cli(sys.argv[1:])
    if rc is not None:
        sys.exit(rc)
    sys.excepthook = _excepthook
    if WIN:
        try:   # own taskbar entry instead of being grouped with other pythonw apps
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except Exception:
            pass
    app = QtWidgets.QApplication(sys.argv)
    app.setOrganizationName(ORG_NAME)
    app.setApplicationName(APP_NAME)
    icon = APP_DIR / "icon.ico"
    if icon.is_file():
        app.setWindowIcon(QtGui.QIcon(str(icon)))
    app.setStyle("Fusion")
    font = QtGui.QFont()
    font.setFamilies(["Segoe UI Variable Text", "Segoe UI", "Inter", "Arial"])
    font.setPointSize(10)
    app.setFont(font)
    win = MainWindow()
    win.show()
    if len(sys.argv) > 1:
        win.add_paths(sys.argv[1:])
    rc = app.exec()
    # quit right away: background checks (PyPI / GitHub) may still be waiting for the network
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    os._exit(rc)


if __name__ == "__main__":
    main()
