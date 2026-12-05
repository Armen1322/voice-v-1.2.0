"""Запускает только встроенную версию Voice; внешние файлы обновления не используются."""
import os
import runpy
import sys

# Импорты ниже нужны PyInstaller для включения зависимостей в единый EXE.
import argparse, collections, ctypes, hashlib, importlib.util, json, platform, queue, socket, struct, wave  # noqa: F401
import subprocess, tkinter.filedialog, threading, time, urllib.request  # noqa: F401
import customtkinter, numpy, opuslib, sounddevice, imageio_ffmpeg  # noqa: F401
from PIL import Image, ImageEnhance, ImageOps, ImageTk  # noqa: F401
try:
    import pyogg  # noqa: F401
except Exception:  # noqa: BLE001
    pass


def main():
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    bundled = os.path.join(base, "voicechat.py")
    runpy.run_path(bundled, run_name="__main__")


if __name__ == "__main__":
    main()
