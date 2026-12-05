"""Проверка локальной Windows-сборки Voice перед публикацией."""
import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
source = (ROOT / "voicechat.py").read_bytes().replace(b"\r\n", b"\n")
exe_path = ROOT / "dist" / "Voice.exe"
hash_path = ROOT / "dist" / "Voice.exe.sha256"
if not exe_path.is_file() or not hash_path.is_file():
    raise SystemExit("Сначала запустите build_exe.bat")

exe_hash = hashlib.sha256(exe_path.read_bytes()).hexdigest()
expected = hash_path.read_text(encoding="ascii").strip().split()[0].lower()
match = re.search(rb'^APP_VERSION\s*=\s*"([^"]+)"', source, re.M)
source_version = match.group(1).decode("ascii") if match else None
marker = (ROOT / "build_version.txt").read_text(encoding="utf-8").strip()

checks = {
    "EXE SHA-256": exe_hash == expected,
    "source version": source_version == marker,
}
print("Version:", source_version)
print("EXE SHA-256:", exe_hash)
for name, ok in checks.items():
    print(("OK   " if ok else "FAIL ") + name)
if not all(checks.values()):
    raise SystemExit(1)
