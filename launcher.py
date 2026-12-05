"""Загрузчик Voice с безопасным применением скачанных обновлений исходного кода."""
import json
import os
import re
import runpy
import sys
import traceback

# Импорты нужны PyInstaller для включения библиотек в единый EXE.
import argparse, collections, ctypes, hashlib, importlib.util, platform, queue, socket, struct, wave  # noqa: F401
import subprocess, tkinter.filedialog, threading, time, urllib.request  # noqa: F401
import customtkinter, numpy, opuslib, sounddevice, imageio_ffmpeg  # noqa: F401
from PIL import Image, ImageEnhance, ImageOps, ImageTk  # noqa: F401
try:
    import pyogg  # noqa: F401
except Exception:
    pass


def data_dir():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "Voice")


def version_of(path):
    try:
        with open(path, encoding="utf-8") as f:
            match = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', f.read(), re.M)
        return tuple(int(x) for x in match.group(1).split(".")) if match else ()
    except (OSError, ValueError):
        return ()


def main():
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    bundled = os.path.join(base, "voicechat.py")
    data = data_dir()
    settings_path = os.path.join(data, "settings.json")
    pending = os.path.join(data, "app", "voicechat.py.pending")
    enabled = True
    try:
        with open(settings_path, encoding="utf-8") as f:
            enabled = bool(json.load(f).get("auto_install_updates", True))
    except (OSError, ValueError, AttributeError):
        pass

    if enabled and os.path.isfile(pending):
        bundled_version = version_of(bundled)
        pending_version = version_of(pending)
        bad_file = os.path.join(data, "app", "bad_update.txt")
        try:
            with open(bad_file, encoding="utf-8") as f:
                bad_version = f.read().strip()
        except OSError:
            bad_version = ""
        version_text = ".".join(map(str, pending_version))
        if pending_version > bundled_version and version_text != bad_version:
            try:
                runpy.run_path(pending, run_name="__main__")
                return
            except (SystemExit, KeyboardInterrupt):
                raise
            except BaseException:
                os.makedirs(os.path.dirname(bad_file), exist_ok=True)
                with open(bad_file, "w", encoding="utf-8") as f:
                    f.write(version_text)
                with open(os.path.join(data, "error.log"), "a", encoding="utf-8") as f:
                    f.write("Не удалось запустить обновление; включена встроенная версия.\n")
                    f.write(traceback.format_exc() + "\n")

    runpy.run_path(bundled, run_name="__main__")


if __name__ == "__main__":
    try:
        main()
    except (SystemExit, KeyboardInterrupt):
        raise
    except BaseException:
        try:
            os.makedirs(data_dir(), exist_ok=True)
            with open(os.path.join(data_dir(), "error.log"), "a", encoding="utf-8") as f:
                f.write(traceback.format_exc() + "\n")
        except OSError:
            pass
        raise
