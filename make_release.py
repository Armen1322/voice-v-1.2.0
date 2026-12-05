"""Подготовка SHA-256 файла для ручного обновления Voice."""
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
exe = ROOT / "dist" / "Voice.exe"
if not exe.is_file():
    raise SystemExit("Сначала соберите Voice.exe")
digest = hashlib.sha256(exe.read_bytes()).hexdigest()
checksum = ROOT / "dist" / "Voice.exe.sha256"
checksum.write_text(f"{digest}  Voice.exe\n", encoding="ascii", newline="\n")
print("SHA-256:", digest)
print("Создан:", checksum)
