"""Загрузчик: запускает самую новую версию voicechat.py.
Встроенная версия лежит внутри exe, скачанные обновления - в %APPDATA%\\Voice\\app.
Если обновлённая версия не запустилась, загрузчик откатывается на встроенную."""
import os
import re
import runpy
import sys
import traceback

# Эти импорты нужны сборщику exe: он должен положить библиотеки внутрь,
# хотя сама программа запускается из отдельного файла.
import argparse, collections, ctypes, hashlib, importlib.util, json, platform, queue, socket, struct, wave  # noqa: E401,F401
import subprocess, tkinter.filedialog  # noqa: E401,F401
import threading, time, urllib.error, urllib.request  # noqa: E401,F401
import customtkinter, numpy, opuslib, sounddevice, imageio_ffmpeg  # noqa: E401,F401
from PIL import Image, ImageEnhance, ImageOps, ImageTk  # noqa: F401
try:
    import pyogg  # noqa: F401
except Exception:  # noqa: BLE001
    pass


def data_dir():
    custom = os.environ.get("VOICE_DATA_DIR")
    if custom:
        return custom
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "Voice")


UPDATE_DIR = os.path.join(data_dir(), "app")
HERE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def version_of(path):
    try:
        with open(path, encoding="utf-8") as f:
            m = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', f.read(), re.M)
        return tuple(int(x) for x in m.group(1).split(".")) if m else None
    except (OSError, ValueError):
        return None


def log(text):
    try:
        os.makedirs(os.path.dirname(UPDATE_DIR), exist_ok=True)
        with open(os.path.join(os.path.dirname(UPDATE_DIR), "error.log"), "a", encoding="utf-8") as f:
            f.write(text + "\n")
    except OSError:
        pass


def main():
    bundled = os.path.join(HERE, "voicechat.py")
    updated = os.path.join(UPDATE_DIR, "voicechat.py")
    vb, vu = version_of(bundled), version_of(updated)
    use_updated = vu is not None and (vb is None or vu > vb)
    if not use_updated:
        runpy.run_path(bundled, run_name="__main__")
        return
    try:
        runpy.run_path(updated, run_name="__main__")
    except (SystemExit, KeyboardInterrupt):
        raise
    except BaseException:  # noqa: BLE001  обновление сломалось: откат
        log("Обновлённая версия не запустилась:\n" + traceback.format_exc())
        try:
            with open(os.path.join(UPDATE_DIR, "bad.txt"), "w", encoding="utf-8") as f:
                f.write(".".join(map(str, vu)))
            os.remove(updated)
        except OSError:
            pass
        runpy.run_path(bundled, run_name="__main__")


if __name__ == "__main__":
    try:
        main()
    except (SystemExit, KeyboardInterrupt):
        raise
    except BaseException:  # noqa: BLE001
        log(traceback.format_exc())
        raise
