"""Подготовка метаданных автообновления после сборки dist/Voice.exe."""
import hashlib
import json
import re
from pathlib import Path
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent
source = (ROOT / "voicechat.py").read_text(encoding="utf-8").replace("\r\n", "\n")
match = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', source, re.M)
if not match:
    raise SystemExit("Не найдена APP_VERSION")
version = match.group(1)
repo_match = re.search(r'^GITHUB_REPO\s*=\s*"([^"]+)"', source, re.M)
repo = repo_match.group(1) if repo_match else ""
if not repo or "/" not in repo:
    raise SystemExit("Проверьте GITHUB_REPO в voicechat.py")
exe = ROOT / "dist" / "Voice.exe"
if not exe.is_file():
    raise SystemExit("Сначала запустите build_exe.bat: не найден dist/Voice.exe")
release_url = f"https://github.com/{repo}/releases/download/v{version}/Voice.exe"
release = ROOT / "release"
release.mkdir(exist_ok=True)
(release / "voicechat.py").write_text(source, encoding="utf-8", newline="\n")
info = {
    "version": version,
    "file": "voicechat.py",
    "sha256": hashlib.sha256(source.encode("utf-8")).hexdigest(),
    "exe_file": "Voice.exe",
    "exe_url": release_url,
    "exe_sha256": hashlib.sha256(exe.read_bytes()).hexdigest(),
}
(release / "version.json").write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("Done. Files for GitHub:")
print("  1) release/voicechat.py -> корень репозитория как voicechat.py")
print("  2) release/version.json -> корень репозитория как version.json")
print("  3) dist/Voice.exe -> GitHub Release с тегом v" + version)
