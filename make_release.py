"""Подготавливает EXE и проверенный пакет исходного кода для встроенного обновления."""
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
exe = ROOT / "dist" / "Voice.exe"
source = ROOT / "voicechat.py"
if not exe.is_file() or not source.is_file():
    raise SystemExit("Не найдены dist/Voice.exe или voicechat.py")

code = source.read_text(encoding="utf-8").replace("\r\n", "\n")
match = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', code, re.M)
if not match:
    raise SystemExit("В voicechat.py не найдена APP_VERSION")
version = match.group(1)

(ROOT / "dist" / "voicechat.py").write_text(code, encoding="utf-8", newline="\n")
info = {
    "version": version,
    "file": "voicechat.py",
    "sha256": hashlib.sha256(code.encode("utf-8")).hexdigest()
}
(ROOT / "dist" / "version.json").write_text(
    json.dumps(info, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8"
)
digest = hashlib.sha256(exe.read_bytes()).hexdigest()
(ROOT / "dist" / "Voice.exe.sha256").write_text(
    f"{digest}  Voice.exe\n", encoding="ascii", newline="\n"
)
print(f"Подготовлены Voice {version}, voicechat.py, version.json и SHA-256")
