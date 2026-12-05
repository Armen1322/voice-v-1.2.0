@echo off
cd /d "%~dp0"
echo === Installing build dependencies ===
py -m pip install --upgrade pyinstaller pillow customtkinter sounddevice numpy opuslib pyogg pyrnnoise imageio-ffmpeg
if errorlevel 1 goto error

echo === Preparing version marker ===
py -c "from pathlib import Path; s=Path('voicechat.py').read_text(encoding='utf-8'); v=next(x.split('=',1)[1].strip().strip(chr(34)) for x in s.splitlines() if x.startswith('APP_VERSION')); Path('build_version.txt').write_text(v + chr(10), encoding='utf-8')"
if errorlevel 1 goto error
echo === Building Voice (single EXE) ===
py -m PyInstaller --noconfirm --clean --onefile --windowed --name Voice --icon=voice.ico --add-data "voicechat.py;." --add-data "chat_background.jpg;." --add-data "voice.ico;." --add-data "build_version.txt;." --collect-all customtkinter --collect-all pyogg --collect-all pyrnnoise --collect-all imageio_ffmpeg --collect-all _sounddevice_data --collect-all PIL --hidden-import=wave launcher.py
if errorlevel 1 goto error
py make_release.py
if errorlevel 1 goto error

echo.
echo Done. Single program: dist\Voice.exe
echo SHA-256 sidecar: dist\Voice.exe.sha256
echo Publish the release with Publish_Voice_Update.bat.
pause
exit /b 0
:error
echo.
echo Build failed. Check the error above.
pause
exit /b 1
