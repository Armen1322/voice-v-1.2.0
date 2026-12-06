"""Голосовой чат с шумоподавлением, текстовым чатом и панелью администратора.

Клиент:   python voicechat.py
Сервер без окна (например, на VPS):
          python voicechat.py --server --port 40000 --password МОЙПАРОЛЬ
Установка клиента:
          pip install customtkinter sounddevice numpy opuslib pyogg imageio-ffmpeg
          pip install pyrnnoise --no-deps     (шумоподавление, необязательно)
Для режима --server ничего устанавливать не нужно.
Играйте в наушниках, иначе будет эхо.
"""
import collections
import base64
import ctypes
import hashlib
import io
import wave
import shutil
import importlib.util
import json
import os
import platform
import queue
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import uuid
import mimetypes
import tkinter as tk
from PIL import Image, ImageEnhance, ImageOps, ImageTk, ImageGrab

# Версия программы. Увеличивайте её при каждом обновлении (1.1.0 -> 1.1.1 -> 1.2.0).
APP_VERSION = "1.6.3"
# Автообновления внутри Voice отключены. Выпуск и установка обновлений — отдельными скриптами.
GITHUB_REPO = "Armen1322/voice-v-1.2.0"  # только URL фонового изображения; автообновлений нет

def resource_path(name):
    """Путь к ресурсу как при обычном запуске, так и внутри PyInstaller."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def process_memory_mb():
    """Возвращает текущую физическую память процесса Voice в МБ (Windows)."""
    if os.name != "nt":
        return None

    class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong),
            ("PageFaultCount", ctypes.c_ulong),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        get_current_process = kernel32.GetCurrentProcess
        get_current_process.restype = ctypes.c_void_p
        get_memory_info = psapi.GetProcessMemoryInfo
        get_memory_info.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX),
            ctypes.c_ulong,
        ]
        get_memory_info.restype = ctypes.c_int
        counters = PROCESS_MEMORY_COUNTERS_EX()
        counters.cb = ctypes.sizeof(counters)
        if not get_memory_info(get_current_process(), ctypes.byref(counters), counters.cb):
            return None
        return counters.WorkingSetSize / (1024 * 1024)
    except Exception:
        return None


# ---------------------------------------------------------------- протокол (UDP)
# Старые типы пакетов остаются совместимыми со старыми версиями клиента.
HELLO, AUDIO, OK, BAD_PASSWORD, BYE = 0, 1, 2, 3, 4
STATE, HELLO2, CHAT_SEND, CHAT, KICKED, SOUND = 5, 6, 7, 8, 9, 10
AVATAR_SET, AVATAR = 11, 12
CHAT_DELETE, CHAT_DELETED = 13, 14
AVATAR_MAX_BYTES = 6000
SOUND_EXTENSIONS = (".wav", ".mp3", ".ogg", ".flac", ".m4a", ".aac", ".opus", ".wma", ".aiff")
SOUND_CHUNK = 2800
SOUND_MAX_BYTES = 180_000
SYSTEM_SID = 255
KIND_USER, KIND_SYSTEM, KIND_ANNOUNCE, KIND_FILE, KIND_DELETED = 0, 1, 2, 3, 4
CHAT_LIMIT = 300
CHAT_MEMORY_MODES = {
    "Экономия": {"messages": 50, "thumbnail": (160, 110), "background": (900, 600)},
    "Баланс": {"messages": 100, "thumbnail": (220, 150), "background": (1200, 800)},
    "Больше истории": {"messages": 200, "thumbnail": (300, 200)},
}
DEFAULT_CHAT_MEMORY_MODE = "Баланс"
FILE_MAX_BYTES = 250 * 1024 * 1024
FILE_MAGIC = b"VUP1"


def _data_dir():
    custom = os.environ.get("VOICE_DATA_DIR")
    if custom:
        return custom
    if platform.system() == "Windows":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "Voice")


DATA_DIR = _data_dir()                              # настройки и обновления (переживают обновление программы)
UPDATE_DIR = os.path.join(DATA_DIR, "app")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
STATE_FILE = os.path.join(DATA_DIR, "server_state.json")   # баны и история чата сервера
_LEGACY = [os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.json")]
if getattr(sys, "frozen", False):
    _LEGACY.append(os.path.join(os.path.dirname(sys.executable), "settings.json"))




OWNER_LOGIN = "Armen1322"
UPDATE_POLICY_URL = f"https://raw.githubusercontent.com/{GITHUB_REPO}/main/update_policy.json"
UPDATE_POLICY_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/contents/update_policy.json"
OWNER_TOKEN_FILE = os.path.join(DATA_DIR, "update_owner.dpapi")


def read_update_policy():
    """Читает актуальное общее разрешение владельца без использования старой CDN-копии."""
    # Уникальный query-параметр не даёт CDN вернуть закэшированное старое значение.
    url = f"{UPDATE_POLICY_URL}?v={time.time_ns()}"
    req = urllib.request.Request(url, headers={
        "User-Agent": "Voice-Updater",
        "Cache-Control": "no-cache, no-store",
        "Pragma": "no-cache",
    })
    with urllib.request.urlopen(req, timeout=12) as response:
        policy = json.loads(response.read(100_001).decode("utf-8"))
    if not isinstance(policy, dict) or not isinstance(policy.get("enabled"), bool):
        raise ValueError("Некорректный файл update_policy.json")
    return policy


def _owner_dpapi(data, protect):
    """Шифрует токен Windows DPAPI, привязанным к текущей учётной записи Windows."""
    if platform.system() != "Windows":
        raise OSError("Настройка владельца доступна только в Windows")

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", ctypes.c_uint32),
            ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
        ]

    raw = ctypes.create_string_buffer(data)
    input_blob = DATA_BLOB(len(data), ctypes.cast(raw, ctypes.POINTER(ctypes.c_ubyte)))
    output_blob = DATA_BLOB()
    crypt32 = ctypes.WinDLL("Crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("Kernel32", use_last_error=True)

    if protect:
        func = crypt32.CryptProtectData
        func.argtypes = [
            ctypes.POINTER(DATA_BLOB), ctypes.c_wchar_p, ctypes.POINTER(DATA_BLOB),
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(DATA_BLOB)
        ]
        ok = func(ctypes.byref(input_blob), "Voice update owner token", None,
                  None, None, 0, ctypes.byref(output_blob))
    else:
        func = crypt32.CryptUnprotectData
        func.argtypes = [
            ctypes.POINTER(DATA_BLOB), ctypes.c_void_p, ctypes.POINTER(DATA_BLOB),
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(DATA_BLOB)
        ]
        ok = func(ctypes.byref(input_blob), None, None, None, None, 0, ctypes.byref(output_blob))

    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(output_blob.pbData, output_blob.cbData)
    finally:
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        kernel32.LocalFree(ctypes.cast(output_blob.pbData, ctypes.c_void_p))


def load_update_owner_token():
    try:
        with open(OWNER_TOKEN_FILE, "rb") as file:
            return _owner_dpapi(file.read(), False).decode("utf-8")
    except (OSError, ValueError, UnicodeError):
        return ""


def save_update_owner_token(token):
    encrypted = _owner_dpapi(token.encode("utf-8"), True)
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = OWNER_TOKEN_FILE + ".tmp"
    with open(tmp, "wb") as file:
        file.write(encrypted)
    os.replace(tmp, OWNER_TOKEN_FILE)


def verify_update_owner_token(token):
    req = urllib.request.Request(
        "https://api.github.com/user",
        headers={
            "User-Agent": "Voice-Updater",
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as response:
        profile = json.loads(response.read(100_001).decode("utf-8"))
    return str(profile.get("login", "")).casefold() == OWNER_LOGIN.casefold()


def write_update_policy(token, enabled):
    """Меняет общий флаг в репозитории. Для записи нужен токен владельца с Contents: read/write."""
    headers = {
        "User-Agent": "Voice-Updater",
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    get_req = urllib.request.Request(UPDATE_POLICY_API_URL + "?ref=main", headers=headers)
    with urllib.request.urlopen(get_req, timeout=15) as response:
        current = json.loads(response.read(500_001).decode("utf-8"))
    sha = current.get("sha")
    if not sha:
        raise ValueError("GitHub не вернул SHA файла update_policy.json")

    policy = {
        "enabled": bool(enabled),
        "message": "Автообновления разрешены владельцем" if enabled
                   else "Автообновления временно запрещены владельцем",
    }
    content = base64.b64encode(
        (json.dumps(policy, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    ).decode("ascii")
    body = json.dumps({
        "message": "Изменение политики автообновлений Voice",
        "content": content,
        "sha": sha,
        "branch": "main",
    }).encode("utf-8")
    put_req = urllib.request.Request(
        UPDATE_POLICY_API_URL, data=body, headers=headers, method="PUT"
    )
    with urllib.request.urlopen(put_req, timeout=20) as response:
        result = json.loads(response.read(500_001).decode("utf-8"))
    if not result.get("content", {}).get("sha"):
        raise ValueError("GitHub не подтвердил сохранение политики")
    return policy


ADMIN_FLAG = os.path.join(DATA_DIR, "admin.flag")   # файл есть = на этом компьютере доступна панель администратора


def admin_allowed():
    return os.path.exists(ADMIN_FLAG)


def grant_admin():
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        open(ADMIN_FLAG, "w", encoding="utf-8").close()
        return True
    except OSError:
        return False


_note_times = collections.deque(maxlen=30)


def log_note(text):
    """Запись в error.log (не чаще 30 раз в минуту, чтобы файл не разрастался)."""
    now = time.time()
    if len(_note_times) == _note_times.maxlen and now - _note_times[0] < 60:
        return
    _note_times.append(now)
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(os.path.join(DATA_DIR, "error.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------- сервер

class VoiceServer:
    """Сервер: пересылает голос, ведёт общий чат, даёт администратору управление участниками."""

    HISTORY_MAX = 200
    IDLE = 10.0

    def __init__(self, port=40000, password=""):
        self.port = int(port)
        self.password = password.encode("utf-8")
        self.sock = None
        self.running = False
        self.thread = None
        self.started = None
        self.clients = {}     # (ip, порт) -> данные участника
        self.lock = threading.RLock()
        self.history = []     # последние сообщения чата
        self.next_id = 1
        self.bans = set()     # заблокированные IP
        self.blocked = {}     # IP -> время, до которого вход закрыт (после «Выгнать»)
        self.locked = False   # вход новым участникам закрыт
        self.events = collections.deque(maxlen=500)   # журнал для панели администратора
        self.event_seq = 0
        self._unsaved = 0
        self.sound_times = {}
        self.sound_transfers = {}
        self.saved_avatars = {}
        self.file_sock = None
        self.file_thread = None
        self.file_dir = os.path.join(DATA_DIR, "attachments")
        os.makedirs(self.file_dir, exist_ok=True)
        self._load_state()

    # -- журнал и сохранение
    def log(self, text):
        with self.lock:
            self.event_seq += 1
            self.events.append((self.event_seq, time.time(), text))

    def events_since(self, seq):
        with self.lock:
            return [e for e in self.events if e[0] > seq]

    def _load_state(self):
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                data = json.load(f)
            self.bans = {str(ip) for ip in data.get("bans", [])}
            self.history = [m for m in data.get("history", []) if isinstance(m, dict)][-self.HISTORY_MAX:]
            self.next_id = max([int(m["id"]) for m in self.history], default=0) + 1
            self.saved_avatars = {str(k): bytes.fromhex(v) for k, v in data.get("avatars", {}).items() if isinstance(v, str)}
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def _save_state(self):
        self._unsaved = 0
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            tmp = STATE_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"bans": sorted(self.bans), "history": self.history,
                           "avatars": {k: v.hex() for k, v in self.saved_avatars.items()}}, f, ensure_ascii=False)
            os.replace(tmp, STATE_FILE)
        except OSError:
            pass

    # -- запуск и остановка
    def start(self):
        if self.running:
            return
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        file_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("0.0.0.0", self.port))
            file_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            file_sock.bind(("0.0.0.0", self.port))
            file_sock.listen(16)
            file_sock.settimeout(0.5)
        except OSError:
            sock.close()
            file_sock.close()
            raise
        sock.settimeout(0.5)
        self.sock = sock
        self.file_sock = file_sock
        self.running = True
        self.started = time.time()
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.file_thread = threading.Thread(target=self._file_loop, daemon=True)
        self.thread.start()
        self.file_thread.start()
        self.log(f"Сервер запущен, UDP/TCP-порт {self.port}")

    def stop(self):
        if not self.running:
            return
        with self.lock:
            for addr in list(self.clients):
                self._send(addr, bytes([KICKED]) + "Сервер остановлен".encode("utf-8"))
        self.running = False
        if self.thread is not None:
            self.thread.join(timeout=2.0)
        try:
            self.sock.close()
        except OSError:
            pass
        try:
            if self.file_sock:
                self.file_sock.close()
        except OSError:
            pass
        if self.file_thread is not None:
            self.file_thread.join(timeout=2.0)
        with self.lock:
            self.clients.clear()
            self._save_state()
        self.log("Сервер остановлен")

    # -- передача вложений по TCP (надёжно, в отличие от UDP-пакетов чата)
    @staticmethod
    def _recv_exact(conn, size):
        chunks = []
        left = size
        while left:
            part = conn.recv(min(left, 1024 * 1024))
            if not part:
                raise ConnectionError("Соединение прервано")
            chunks.append(part)
            left -= len(part)
        return b"".join(chunks)

    def _file_loop(self):
        while self.running:
            try:
                conn, addr = self.file_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._file_client, args=(conn, addr), daemon=True).start()

    def _file_client(self, conn, addr):
        temp_path = None
        try:
            conn.settimeout(600)
            if self._recv_exact(conn, 4) != FILE_MAGIC:
                return
            op = self._recv_exact(conn, 1)[0]
            sid = self._recv_exact(conn, 1)[0]
            with self.lock:
                allowed = any(c.get("sid") == sid and c.get("ip") == addr[0]
                              for c in self.clients.values())
            if not allowed:
                conn.sendall(b"\x01")
                return
            if op == 1:  # upload
                size = struct.unpack("!Q", self._recv_exact(conn, 8))[0]
                name_len = struct.unpack("!H", self._recv_exact(conn, 2))[0]
                expected = self._recv_exact(conn, 64).decode("ascii", "ignore").lower()
                filename = os.path.basename(self._recv_exact(conn, name_len).decode("utf-8", "replace"))
                filename = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", filename).strip(" .")[:180] or "file"
                if not 0 < size <= FILE_MAX_BYTES or not 1 <= name_len <= 512:
                    conn.sendall(b"\x01")
                    return
                file_id = uuid.uuid4().hex
                final_path = os.path.join(self.file_dir, file_id + ".bin")
                temp_path = final_path + ".part"
                digest = hashlib.sha256()
                left = size
                with open(temp_path, "wb") as f:
                    while left:
                        block = conn.recv(min(1024 * 1024, left))
                        if not block:
                            raise ConnectionError("Файл передан не полностью")
                        f.write(block)
                        digest.update(block)
                        left -= len(block)
                actual = digest.hexdigest()
                if actual != expected:
                    raise ValueError("Контрольная сумма файла не совпала")
                os.replace(temp_path, final_path)
                meta = {"id": file_id, "name": filename, "size": size,
                        "sha256": actual, "mime": mimetypes.guess_type(filename)[0] or "application/octet-stream"}
                with open(os.path.join(self.file_dir, file_id + ".json"), "w", encoding="utf-8") as f:
                    json.dump(meta, f, ensure_ascii=False)
                conn.sendall(b"\x00")
                with self.lock:
                    sender = next((c for c in self.clients.values() if c.get("sid") == sid), None)
                    if sender:
                        self._add_message(KIND_FILE, sid, sender["name"], json.dumps(meta, ensure_ascii=False))
                        self._save_state()
                        self.log(f"[файл] {sender['name']}: {filename} ({size} байт)")
            elif op == 2:  # download
                id_len = self._recv_exact(conn, 1)[0]
                file_id = self._recv_exact(conn, id_len).decode("ascii", "ignore")
                if not re.fullmatch(r"[0-9a-f]{32}", file_id):
                    conn.sendall(b"\x01")
                    return
                meta_path = os.path.join(self.file_dir, file_id + ".json")
                file_path = os.path.join(self.file_dir, file_id + ".bin")
                with open(meta_path, encoding="utf-8") as f:
                    meta = json.load(f)
                if not os.path.isfile(file_path):
                    conn.sendall(b"\x01")
                    return
                name = meta["name"].encode("utf-8")
                conn.sendall(b"\x00" + struct.pack("!QH", int(meta["size"]), len(name)) +
                             str(meta["sha256"]).encode("ascii") + name)
                with open(file_path, "rb") as f:
                    for block in iter(lambda: f.read(1024 * 1024), b""):
                        conn.sendall(block)
            else:
                conn.sendall(b"\x01")
        except Exception as ex:
            log_note("Ошибка передачи файла: " + str(ex))
            try:
                conn.sendall(b"\x01")
            except OSError:
                pass
        finally:
            if temp_path:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
            try:
                conn.close()
            except OSError:
                pass

    # -- сеть
    def _send(self, addr, data):
        try:
            self.sock.sendto(data, addr)
        except (OSError, AttributeError):
            pass

    def _loop(self):
        sock = self.sock
        while self.running:
            data = None
            try:
                data, addr = sock.recvfrom(8192)
            except socket.timeout:
                pass
            except ConnectionResetError:  # Windows: клиент пропал, это нормально
                continue
            except OSError:
                if not self.running:
                    break
                continue
            now = time.time()
            with self.lock:
                try:
                    if data:
                        self._handle(data, addr, now)
                    self._cleanup(now)
                except Exception as ex:  # noqa: BLE001  один плохой пакет не должен ронять сервер
                    self.log(f"Ошибка обработки пакета: {ex}")

    def _handle(self, data, addr, now):
        kind = data[0]
        if kind in (HELLO, HELLO2):
            self._hello(data, addr, now)
            return
        c = self.clients.get(addr)
        if c is None:
            return
        c["last"] = now
        if kind == AUDIO:
            c["bytes_in"] += len(data) + 28
            if c["muted"]:
                return  # администратор заглушил этого участника
            c["last_audio"] = now
            out = bytes([AUDIO, c["sid"]]) + data[1:]
            for other, oc in self.clients.items():
                if other != addr:
                    self._send(other, out)
                    oc["bytes_out"] += len(out) + 28
        elif kind == CHAT_SEND:
            self._chat_in(c, data, now)
        elif kind == CHAT_DELETE:
            self._delete_chat_message(c, data)
        elif kind == SOUND:
            # Пакет звуковой панели: сервер пересылает его всем остальным участникам.
            if c["legacy"] or len(data) < 10 or len(data) > SOUND_CHUNK + 9:
                return
            transfer_id, total, index = struct.unpack("!IHH", data[1:9])
            if not 1 <= total <= 80 or index >= total:
                return
            active = self.sound_transfers.get(c["sid"])
            if index == 0:
                if now - self.sound_times.get(c["sid"], 0) < 1.0:
                    return
                self.sound_times[c["sid"]] = now
                self.sound_transfers[c["sid"]] = (transfer_id, total, now + 12)
            elif not active or active[0] != transfer_id or active[1] != total or active[2] < now:
                return
            if index == total - 1:
                self.sound_transfers.pop(c["sid"], None)
            packet = bytes([SOUND, c["sid"]]) + data[1:]
            for other, oc in self.clients.items():
                if other != addr and not oc["legacy"]:
                    self._send(other, packet)
                    oc["bytes_out"] += len(packet) + 28
        elif kind == AVATAR_SET:
            raw = data[1:]
            if 16 <= len(raw) <= AVATAR_MAX_BYTES:
                c["avatar"] = raw
                self.saved_avatars[c["name"]] = raw
                self._save_state()
                self._broadcast_avatar(c["sid"], raw)
        elif kind == BYE:
            self._remove(addr, "вышел")

    def _hello(self, data, addr, now):
        new = data[0] == HELLO2
        if len(data) < (13 if new else 9):
            return
        ip = addr[0]
        if ip in self.bans:
            self._send(addr, bytes([KICKED]) + "Вы заблокированы администратором".encode("utf-8"))
            return
        if self.blocked.get(ip, 0) > now:
            self._send(addr, bytes([KICKED]) + "Вас отключил администратор".encode("utf-8"))
            return
        stamp = data[1:9]
        if new:
            last_chat = struct.unpack("!I", data[9:13])[0]
            rest = data[13:]
        else:
            last_chat = 0
            rest = data[9:]
        name_b, _, pw = rest.partition(b"\x00")
        if pw != self.password:
            self._send(addr, bytes([BAD_PASSWORD]))
            return
        name = name_b.decode("utf-8", "replace").strip()[:20] or "Игрок"
        c = self.clients.get(addr)
        old_addr = None
        if c is None:  # тот же человек мог переподключиться с нового порта: сохраняем его место
            old_addr = next((a for a, x in self.clients.items() if x["ip"] == ip and x["name"] == name), None)
        if c is None and old_addr is not None:
            c = dict(self.clients.pop(old_addr), port=addr[1], last=now, legacy=not new)
            self.clients[addr] = c
            self.log(f"~ {name} переподключился ({ip})")
        elif c is None:
            if self.locked:
                self._send(addr, bytes([KICKED]) + "Вход в канал закрыт администратором".encode("utf-8"))
                return
            used = {x["sid"] for x in self.clients.values()}
            sid = next(i for i in range(250) if i not in used)
            c = dict(sid=sid, name=name, ip=ip, port=addr[1], joined=now, last=now, legacy=not new,
                     muted=False, avatar=self.saved_avatars.get(name, b""), bytes_in=0, bytes_out=0, last_audio=0.0,
                     times=collections.deque(maxlen=8), cids=collections.deque(maxlen=32))
            self.clients[addr] = c
            self.log(f"+ {name} подключился ({ip})")
            self._add_message(KIND_SYSTEM, SYSTEM_SID, "", f"В канале новый участник: {name}")
            self._push_state()
        else:
            c["last"] = now
            c["legacy"] = not new
            if c["name"] != name:
                c["name"] = name
                self._push_state()
        if new:
            self._send(addr, self._state_packet(c, stamp))
            for x in self.clients.values():
                if x.get("avatar"):
                    self._send_avatar(addr, x["sid"], x["avatar"])
            self._send_missing(addr, last_chat, now)
        else:  # старый клиент: прежний формат ответа
            roster = json.dumps([[x["sid"], x["name"]] for x in self.clients.values()],
                                ensure_ascii=False).encode("utf-8")
            self._send(addr, bytes([OK, c["sid"]]) + stamp + roster)

    def _send_avatar(self, addr, sid, raw):
        if raw and len(raw) <= AVATAR_MAX_BYTES:
            self._send(addr, bytes([AVATAR, sid]) + raw)

    def _broadcast_avatar(self, sid, raw):
        for addr in self.clients:
            self._send_avatar(addr, sid, raw)

    def set_avatar(self, sid, raw):
        """Установка аватара из локальной панели администратора."""
        if not isinstance(raw, bytes) or not 16 <= len(raw) <= AVATAR_MAX_BYTES:
            return False
        with self.lock:
            addr, c = self._find(sid)
            if c is None:
                return False
            c["avatar"] = raw
            self.saved_avatars[c["name"]] = raw
            self._save_state()
            self._broadcast_avatar(sid, raw)
        return True

    def _state_packet(self, c, stamp=None):
        ts = struct.unpack("!d", stamp)[0] if stamp else 0.0
        users = [{"id": x["sid"], "name": x["name"], "muted": x["muted"]} for x in self.clients.values()]
        body = json.dumps({"you": c["sid"], "ts": ts, "users": users, "locked": self.locked},
                          ensure_ascii=False).encode("utf-8")
        return bytes([STATE]) + body

    def _push_state(self):
        for addr, c in self.clients.items():
            if not c["legacy"]:
                self._send(addr, self._state_packet(c))

    def _cleanup(self, now):
        for addr in [a for a, c in self.clients.items() if now - c["last"] > self.IDLE]:
            self._remove(addr, "отключился (нет связи)")
        for ip in [ip for ip, until in self.blocked.items() if until <= now]:
            del self.blocked[ip]

    def _remove(self, addr, why):
        c = self.clients.pop(addr, None)
        if c is None:
            return
        self.log(f"- {c['name']} {why}")
        self._add_message(KIND_SYSTEM, SYSTEM_SID, "", f"Участник вышел: {c['name']}")
        self._push_state()

    # -- чат
    def _pack_chat(self, m, replay=False):
        name_b = m["name"].encode("utf-8")[:80]
        kind = m["kind"] | (0x80 if replay else 0)
        head = struct.pack("!BIdBBIB", CHAT, m["id"], m["t"], kind, m["sid"], m.get("cid", 0), len(name_b))
        return head + name_b + m["text"].encode("utf-8")

    def _add_message(self, kind, sid, name, text, cid=0):
        m = dict(id=self.next_id, t=time.time(), kind=kind, sid=sid, name=name, text=text, cid=cid)
        self.next_id += 1
        self.history.append(m)
        del self.history[:-self.HISTORY_MAX]
        pkt = self._pack_chat(m)
        for addr, c in self.clients.items():
            if not c["legacy"]:
                self._send(addr, pkt)
        self._unsaved += 1
        if self._unsaved >= 10:
            self._save_state()
        return m

    def _send_missing(self, addr, last_chat, now):
        """Досылаем сообщения, которых у клиента ещё нет (так чат переживает потерю пакетов)."""
        missing = [m for m in self.history if m["id"] > last_chat][-30:]
        for m in missing:
            self._send(addr, self._pack_chat(m, replay=(now - m["t"] > 20)))

    def _delete_chat_message(self, c, data):
        if len(data) != 5:
            return
        mid = struct.unpack("!I", data[1:5])[0]
        message = next((m for m in self.history if int(m.get("id", 0)) == mid), None)
        if not message or message.get("kind") not in (KIND_USER, KIND_FILE) or int(message.get("sid", -1)) != int(c["sid"]):
            return
        message["kind"] = KIND_DELETED
        message["text"] = "Сообщение удалено"
        packet = bytes([CHAT_DELETED]) + struct.pack("!I", mid)
        for addr, client in self.clients.items():
            if not client.get("legacy"):
                self._send(addr, packet)
        self._save_state()
        self.log(f"[чат] сообщение {mid} удалено автором {c['name']}")

    def _chat_in(self, c, data, now):
        if len(data) < 6:
            return
        cid = struct.unpack("!I", data[1:5])[0]
        if cid in c["cids"]:  # повтор: клиент не получил подтверждение, шлём его сообщение ещё раз
            for m in reversed(self.history[-60:]):
                if m["sid"] == c["sid"] and m["cid"] == cid and m["kind"] == KIND_USER:
                    self._send((c["ip"], c["port"]), self._pack_chat(m))
                    break
            return
        text = data[5:].decode("utf-8", "replace").strip()[:CHAT_LIMIT]
        if not text:
            return
        if len(c["times"]) == c["times"].maxlen and now - c["times"][0] < 5:
            return  # слишком часто: защита от флуда
        c["times"].append(now)
        c["cids"].append(cid)
        self._add_message(KIND_USER, c["sid"], c["name"], text, cid)
        self.log(f"[чат] {c['name']}: {text}")

    # -- управление (панель администратора)
    def snapshot(self):
        with self.lock:
            now = time.time()
            return [dict(sid=c["sid"], name=c["name"], ip=c["ip"], muted=c["muted"], legacy=c["legacy"],
                         joined=c["joined"], bytes_in=c["bytes_in"], bytes_out=c["bytes_out"],
                         speaking=now - c["last_audio"] < 0.4)
                    for c in self.clients.values()]

    def _find(self, sid):
        for addr, c in self.clients.items():
            if c["sid"] == sid:
                return addr, c
        return None, None

    def kick(self, sid, reason="Вас отключил администратор"):
        with self.lock:
            addr, c = self._find(sid)
            if c is None:
                return
            self._send(addr, bytes([KICKED]) + reason.encode("utf-8"))
            if c["legacy"]:  # старый клиент не понимает «отключён» и тут же вернулся бы; новый отключится сам
                self.blocked[c["ip"]] = time.time() + 60
            self._remove(addr, "выгнан администратором")

    def ban(self, sid):
        with self.lock:
            addr, c = self._find(sid)
            if c is None:
                return
            self.bans.add(c["ip"])
            self._save_state()
            self.log(f"Заблокирован IP {c['ip']} ({c['name']})")
        self.kick(sid, "Вы заблокированы администратором")

    def unban(self, ip):
        with self.lock:
            self.bans.discard(ip)
            self._save_state()
            self.log(f"Разблокирован IP {ip}")

    def set_muted(self, sid, flag):
        with self.lock:
            addr, c = self._find(sid)
            if c is None:
                return
            c["muted"] = bool(flag)
            self.log(f"{'Заглушён' if flag else 'Заглушка снята'}: {c['name']}")
            self._push_state()

    def set_locked(self, flag):
        with self.lock:
            self.locked = bool(flag)
            self.log("Вход закрыт" if flag else "Вход открыт")
            self._push_state()

    def set_password(self, password):
        self.password = password.encode("utf-8")

    def announce(self, text):
        text = text.strip()[:CHAT_LIMIT]
        if not text:
            return
        with self.lock:
            self._add_message(KIND_ANNOUNCE, SYSTEM_SID, "Сервер", text)
            self.log(f"[объявление] {text}")


def _run_headless():
    """Сервер без окна: python voicechat.py --server --port 40000 --password ПАРОЛЬ"""
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", action="store_true")
    ap.add_argument("--port", type=int, default=40000)
    ap.add_argument("--password", default="")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(line_buffering=True)  # чтобы журнал сразу попадал в файл при nohup/systemd
    except Exception:  # noqa: BLE001
        pass
    srv = VoiceServer(args.port, args.password)
    try:
        srv.start()
    except OSError as ex:
        print(f"Не удалось запустить сервер: {ex}")
        return
    print("Остановить: Ctrl+C")
    seen = 0
    try:
        while True:
            time.sleep(0.5)
            for seq, t, text in srv.events_since(seen):
                print(time.strftime("%H:%M:%S", time.localtime(t)), text)
                seen = seq
    except KeyboardInterrupt:
        srv.stop()
        print("Сервер остановлен")


if __name__ == "__main__" and "--server" in sys.argv:
    _run_headless()
    sys.exit(0)

# ---------------------------------------------------------------- клиент
# pyogg привозит opus.dll для Windows; подсказываем opuslib, где её искать
# (в собранном exe эта папка лежит рядом с программой)
_extra = []
if getattr(sys, "_MEIPASS", None):
    _extra.append(os.path.join(sys._MEIPASS, "pyogg"))
try:
    import pyogg
    _extra.append(os.path.dirname(pyogg.__file__))
except Exception:
    pass
os.environ["PATH"] = os.pathsep.join(_extra + [os.environ.get("PATH", "")])

import customtkinter as ctk
import numpy as np
import opuslib
import sounddevice as sd

FS = 48000            # частота звука, Гц (полный диапазон слуха)
OUT_BLOCK = 960       # блок воспроизведения, 20 мс
MAX_PACKET = 5760     # максимум отсчётов в одном пакете Opus
RN_FRAME = 480        # кадр RNNoise, 10 мс

PROFILES = {
    "Экономный": dict(bitrate=16000, frame_ms=40, app=opuslib.APPLICATION_VOIP),
    "Хороший":   dict(bitrate=32000, frame_ms=40, app=opuslib.APPLICATION_VOIP),
    "Студийный": dict(bitrate=64000, frame_ms=20, app=opuslib.APPLICATION_AUDIO),
}
DEFAULT_PROFILE = "Хороший"


def wire_kbps(p):
    """Примерный трафик на проводе при разговоре (с заголовками IP/UDP)."""
    pps = 1000 / p["frame_ms"]
    return (p["bitrate"] / 8 / pps + 31) * pps * 8 / 1000


# ---------------------------------------------------------------- шумоподавление

_RN = {"lib": None, "err": None}


def load_rnnoise():
    """Подключает rnnoise.dll из пакета pyrnnoise напрямую (его тяжёлые зависимости не нужны)."""
    if _RN["lib"] is not None or _RN["err"] is not None:
        return
    try:
        fname = {"Windows": "rnnoise.dll", "Darwin": "librnnoise.dylib"}.get(
            platform.system(), "librnnoise.so")
        folders = []
        if getattr(sys, "_MEIPASS", None):
            folders.append(os.path.join(sys._MEIPASS, "pyrnnoise"))
        try:
            spec = importlib.util.find_spec("pyrnnoise")
            if spec is not None and spec.submodule_search_locations:
                folders += list(spec.submodule_search_locations)
        except Exception:  # noqa: BLE001
            pass
        path = next((os.path.join(f, fname) for f in folders
                     if os.path.exists(os.path.join(f, fname))), None)
        if path is None:
            raise ImportError("пакет pyrnnoise не установлен")
        lib = ctypes.CDLL(path)
        fp = ctypes.POINTER(ctypes.c_float)
        lib.rnnoise_create.argtypes = [ctypes.c_void_p]
        lib.rnnoise_create.restype = ctypes.c_void_p
        lib.rnnoise_destroy.argtypes = [ctypes.c_void_p]
        lib.rnnoise_process_frame.argtypes = [ctypes.c_void_p, fp, fp]
        lib.rnnoise_process_frame.restype = ctypes.c_float
        lib.rnnoise_get_frame_size.restype = ctypes.c_int
        if lib.rnnoise_get_frame_size() != RN_FRAME:
            raise OSError("неожиданный размер кадра RNNoise")
        _RN["lib"] = lib
    except Exception as ex:  # noqa: BLE001
        _RN["err"] = str(ex)


class Denoiser:
    def __init__(self):
        self.lib = _RN["lib"]
        self.state = self.lib.rnnoise_create(None)
        self.fp = ctypes.POINTER(ctypes.c_float)

    def process(self, pcm, amount):
        """pcm: bytes int16. amount 0..1 — доля обработанного звука (1 = полностью)."""
        x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
        out = np.empty_like(x)
        for i in range(0, len(x), RN_FRAME):
            chunk = np.zeros(RN_FRAME, dtype=np.float32)
            n = min(RN_FRAME, len(x) - i)
            chunk[:n] = x[i:i + n]
            res = np.empty(RN_FRAME, dtype=np.float32)
            self.lib.rnnoise_process_frame(self.state, res.ctypes.data_as(self.fp),
                                           chunk.ctypes.data_as(self.fp))
            out[i:i + n] = res[:n]
        mixed = x * (1.0 - amount) + out * amount
        return np.clip(mixed, -32768, 32767).astype(np.int16).tobytes()

    def close(self):
        if self.state:
            self.lib.rnnoise_destroy(self.state)
            self.state = None


# ---------------------------------------------------------------- звук и сеть

class Stream:
    """Входящий звук одного собеседника: декодер + джиттер-буфер + учёт потерь."""

    def __init__(self):
        self.dec = opuslib.Decoder(FS, 1)
        self.buf = bytearray()
        self.playing = False
        self.last = None
        self.last_n = 1920
        self.level = 0.0
        self.t = 0.0
        self.expected = 0
        self.got = 0

    @property
    def loss(self):
        """Доля потерянных пакетов в процентах (None, пока мало данных)."""
        if self.expected < 15:
            return None
        return max(0.0, 100.0 * (1 - self.got / self.expected))

    def push(self, seq, opus, max_bytes):
        gap = 1
        if self.last is not None:
            gap = (seq - self.last) & 0xFFFF
            if gap == 0 or gap > 0xFFF0:  # дубль или опоздавший пакет
                return
            if 1 < gap <= 3:  # потеряно 1-2 пакета: Opus «додумывает» звук
                for _ in range(gap - 1):
                    self.buf += self.dec.decode(b"", self.last_n)
        self.last = seq
        self.expected += min(gap, 50)
        self.got += 1
        if self.expected >= 300:  # скользящее окно
            self.expected //= 2
            self.got //= 2
        pcm = self.dec.decode(opus, MAX_PACKET)
        self.last_n = len(pcm) // 2
        self.buf += pcm
        over = len(self.buf) - max_bytes
        if over > 0:  # не копим задержку
            del self.buf[:over]
        x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
        self.level = float(np.sqrt(np.mean(x * x))) if len(x) else 0.0
        self.t = time.time()

    def pull(self, n_bytes, pre_bytes):
        if not self.playing:
            if len(self.buf) < pre_bytes:
                return None
            self.playing = True
        if len(self.buf) < n_bytes:
            self.playing = False
            return None
        out = bytes(self.buf[:n_bytes])
        del self.buf[:n_bytes]
        return out


SOUNDS = {  # (частота Гц, длительность с)
    "join":    [(659.25, 0.09), (880.00, 0.14)],
    "leave":   [(659.25, 0.09), (440.00, 0.15)],
    "message": [(988.00, 0.07)],
    "alert":   [(523.25, 0.10), (392.00, 0.20)],
}
_FX_CACHE = {}


def make_tone(notes):
    """Короткая мелодия из нескольких нот с плавным стартом и затуханием."""
    parts = []
    for freq, dur in notes:
        t = np.arange(int(FS * dur)) / FS
        wave = np.sin(2 * np.pi * freq * t) + 0.35 * np.sin(4 * np.pi * freq * t)
        env = np.clip(np.minimum(t / 0.008, (dur - t) / 0.05), 0.0, 1.0)
        parts.append(wave * env)
    x = np.concatenate(parts)
    return (x / np.max(np.abs(x)) * 0.5 * 32767).astype(np.int16)


def fx_wave(name):
    if name not in _FX_CACHE:
        _FX_CACHE[name] = make_tone(SOUNDS[name])
    return _FX_CACHE[name]


def _convert_audio_to_wav(path):
    """Декодирует MP3/WAV/OGG/FLAC/M4A и другие форматы через FFmpeg в компактный WAV."""
    ffmpeg = None
    try:
        import imageio_ffmpeg
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg не найден. Переустановите Voice из полного архива или установите FFmpeg.")
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-i", path, "-t", "8",
           "-vn", "-ac", "1", "-ar", "11025", "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"]
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20, check=False)
    if result.returncode != 0 or not result.stdout:
        raise ValueError(result.stderr.decode("utf-8", "replace")[-300:] or "формат не распознан")
    if len(result.stdout) > SOUND_MAX_BYTES - 44:
        raise ValueError("файл слишком длинный или тяжёлый; максимум около 8 секунд")
    out = io.BytesIO()
    with wave.open(out, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(11025)
        wf.writeframes(result.stdout)
    return out.getvalue()


def _decode_sound_wav(raw):
    """WAV PCM 16-bit -> mono float samples at 48 kHz for the existing mixer."""
    with wave.open(io.BytesIO(raw), "rb") as wf:
        channels, width, rate, frames, comp = (wf.getnchannels(), wf.getsampwidth(),
                                                wf.getframerate(), wf.getnframes(), wf.getcomptype())
        if comp != "NONE" or width != 2 or channels not in (1, 2) or not 8000 <= rate <= 96000:
            raise ValueError("нужен обычный WAV PCM 16-bit, mono или stereo")
        if frames <= 0 or frames > rate * 8:
            raise ValueError("длительность должна быть не больше 8 секунд")
        arr = np.frombuffer(wf.readframes(frames), dtype="<i2").astype(np.float32)
    if channels == 2:
        arr = arr.reshape(-1, 2).mean(axis=1)
    if rate != FS:
        new_len = max(1, int(len(arr) * FS / rate))
        old_x = np.arange(len(arr), dtype=np.float64)
        new_x = np.linspace(0, max(0, len(arr)-1), new_len)
        arr = np.interp(new_x, old_x, arr).astype(np.float32)
    return arr


class Engine:
    def __init__(self):
        self.muted = False
        self.deaf = False
        self.threshold = 0.25    # 0..1, шкала как у индикатора микрофона
        self.jitter_ms = 100
        self.ns_amount = 1.0     # сила шумоподавления 0..1
        self.peer_gain = {}      # имя -> громкость (1.0 = как есть)
        self.peer_muted = set()  # имена, которых заглушили
        self.fx_enabled = True   # звуки входа/выхода/сообщений
        self.fx_volume = 0.6
        self.fx_list = []
        self.fx_lock = threading.Lock()
        self.status = "Не подключено"
        self.connected = False
        self.running = False
        self.mic_level = 0.0
        self.sending = False
        self.rtt_ms = None
        self.roster = {}         # id -> имя
        self.users = {}          # id -> данные участника (имя, заглушён ли администратором)
        self.my_sid = None
        self.my_muted = False    # администратор заглушил нас
        self.locked = False
        self.streams = {}
        self.lock = threading.Lock()
        self.bytes_in = 0
        self.bytes_out = 0
        self.denoiser = None
        self.sock = self.in_stream = self.out_stream = None
        self.threads = []
        self.events = collections.deque(maxlen=512)   # ограничиваем очередь, чтобы память не росла без границ
        self.heal_count = 0      # сколько раз программа сама «вылечила» звук или связь
        self.host, self.port = "", 0
        self.mic_dev = self.spk_dev = None
        self.last_in_cb = self.last_out_cb = 0.0
        self.last_rebind = 0.0
        self._seq = self._hang = 0
        self._last_hello = self._last_resend = 0.0
        self._reset_chat()
        self.sound_parts = {}
        self.avatars = {}
        self.sound_counter = int(time.time() * 1000) & 0xFFFFFFFF

    def _reset_chat(self):
        self.chat_last = 0       # номер последнего сообщения, до которого у нас всё получено подряд
        self.chat_seen = set()
        self.outbox = {}         # номер -> [текст, время, число повторов]
        self.cid = 0
        self._first_state = True

    # -- запуск / остановка
    def start(self, host, port, name, password, profile, mic, spk):
        self.stop()
        try:
            self.host, self.port = host, port
            self.addr = (socket.gethostbyname(host), port)
            self._open_net()
            self.enc = opuslib.Encoder(FS, 1, profile["app"])
            self.enc.bitrate = profile["bitrate"]
            self.frame = FS * profile["frame_ms"] // 1000
            self.hang_frames = max(1, 300 // profile["frame_ms"])
            self.name_b = name.encode("utf-8")[:20]
            self.pass_b = password.encode("utf-8")
            self.q = queue.Queue(maxsize=100)
            self.denoiser = Denoiser() if _RN["lib"] is not None else None
            self.mic_dev, self.spk_dev = mic, spk
            self._open_audio()
        except Exception as e:  # noqa: BLE001
            self._close()
            self.status = f"Ошибка: {e}"
            return False
        self.running = True
        self.connected = False
        self.roster, self.users, self.streams, self.avatars = {}, {}, {}, {}
        self.my_sid, self.rtt_ms, self.my_muted, self.locked = None, None, False, False
        self._reset_chat()
        self.events.clear()
        self.bytes_in = self.bytes_out = 0
        self.heal_count = 0
        self._seq = self._hang = 0
        self._last_hello = self._last_resend = 0.0
        self.last_ok = self.started = self.last_rebind = time.time()
        self.status = "Подключение…"
        self.threads = [threading.Thread(target=self._sender, daemon=True),
                        threading.Thread(target=self._receiver, daemon=True),
                        threading.Thread(target=self._watchdog, daemon=True)]
        for t in self.threads:
            t.start()
        return True

    def stop(self):
        if self.running and self.sock is not None:
            try:
                self.sock.sendto(bytes([BYE]), self.addr)  # сообщить серверу, что вышли
            except OSError:
                pass
        self.running = False
        for t in self.threads:
            t.join(timeout=1.0)
        self.threads = []
        self._close()
        self.connected = False
        self.sending = False
        self.mic_level = 0.0
        self.rtt_ms = None
        self.roster, self.users, self.streams = {}, {}, {}
        self.status = "Не подключено"

    def _close(self):
        self._close_audio()
        s, self.sock = self.sock, None
        try:
            if s is not None:
                s.close()
        except Exception:  # noqa: BLE001
            pass
        if self.denoiser is not None:
            self.denoiser.close()
            self.denoiser = None

    # -- звуковые устройства
    def _open_audio(self):
        self._close_audio()
        self.in_stream = sd.RawInputStream(
            samplerate=FS, channels=1, dtype="int16", blocksize=self.frame,
            device=self.mic_dev, callback=self._in_cb)
        self.out_stream = sd.RawOutputStream(
            samplerate=FS, channels=1, dtype="int16", blocksize=OUT_BLOCK,
            device=self.spk_dev, callback=self._out_cb)
        self.last_in_cb = self.last_out_cb = time.time()
        self.in_stream.start()
        self.out_stream.start()

    def _close_audio(self):
        streams = [self.in_stream, self.out_stream]
        self.in_stream = self.out_stream = None

        def work():
            for s in streams:
                try:
                    if s is not None:
                        getattr(s, "abort", s.stop)()
                        s.close()
                except Exception:  # noqa: BLE001
                    pass
        # зависшее устройство не должно подвесить программу: ждём не дольше 2 секунд
        t = threading.Thread(target=work, daemon=True)
        t.start()
        t.join(2.0)

    def _open_net(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.5)
        old, self.sock = self.sock, s
        if old is not None:
            try:
                old.close()
            except OSError:
                pass

    # -- звуки уведомлений
    def play_fx(self, name):
        if not self.fx_enabled or self.deaf or not self.running:
            return
        arr = fx_wave(name).astype(np.float32) * float(self.fx_volume)
        with self.fx_lock:
            if len(self.fx_list) >= 8:
                self.fx_list.pop(0)
            self.fx_list.append([arr, 0])

    # -- колбэки звуковых карт
    def _in_cb(self, indata, frames, t, status):
        self.last_in_cb = time.time()
        try:
            self.q.put_nowait(bytes(indata))
        except queue.Full:
            pass

    def _out_cb(self, outdata, frames, t, status):
        self.last_out_cb = time.time()
        mix = np.zeros(frames, dtype=np.float32)
        try:
            if not self.deaf:
                pre = int(FS * self.jitter_ms / 1000) * 2
                with self.lock:
                    items = list(self.streams.items())
                    for sid, s in items:
                        b = s.pull(frames * 2, pre)
                        if b is None:
                            continue
                        name = self.roster.get(sid, "")
                        g = 0.0 if name in self.peer_muted else self.peer_gain.get(name, 1.0)
                        if g > 0:
                            mix += np.frombuffer(b, dtype=np.int16).astype(np.float32) * g
                with self.fx_lock:
                    for item in self.fx_list:
                        chunk = item[0][item[1]:item[1] + frames]
                        mix[:len(chunk)] += chunk
                        item[1] += frames
                    self.fx_list = [it for it in self.fx_list if it[1] < len(it[0])]
        except Exception:  # noqa: BLE001  исключение в колбэке остановило бы звук навсегда
            log_note("Ошибка воспроизведения (звук продолжает работать):\n" + traceback.format_exc())
        np.clip(mix, -32768, 32767, out=mix)
        outdata[:] = mix.astype(np.int16).tobytes()

    # -- отправка
    def _sendto(self, data):
        try:
            self.sock.sendto(data, self.addr)
            self.bytes_out += len(data) + 28
            return True
        except (OSError, AttributeError):
            return False

    # -- чат
    def send_chat(self, text):
        text = text.strip()[:CHAT_LIMIT]
        if not text or not self.connected:
            return False
        self.cid += 1
        self.outbox[self.cid] = [text, time.time(), 0]
        self._send_chat_packet(self.cid, text)
        return True

    def _send_chat_packet(self, cid, text):
        self._sendto(bytes([CHAT_SEND]) + struct.pack("!I", cid) + text.encode("utf-8"))

    def delete_chat_message(self, message_id):
        # SID 0 — полноценный идентификатор первого участника, а не признак
        # отсутствия подключения. Проверять нужно именно None.
        if not self.connected or self.my_sid is None:
            return False
        try:
            packet = bytes([CHAT_DELETE]) + struct.pack("!I", int(message_id))
        except (TypeError, ValueError, struct.error):
            return False
        return self._sendto(packet)

    def upload_attachment(self, path):
        if not self.connected or self.my_sid is None:
            return False, "Сначала подключитесь к серверу"
        try:
            size = os.path.getsize(path)
            if not 0 < size <= FILE_MAX_BYTES:
                return False, f"Размер файла должен быть не больше {FILE_MAX_BYTES // (1024 * 1024)} МБ"
            filename = os.path.basename(path)
            name = filename.encode("utf-8")
            if len(name) > 512:
                return False, "Слишком длинное имя файла"
            digest = hashlib.sha256()
            with open(path, "rb") as f:
                for block in iter(lambda: f.read(1024 * 1024), b""):
                    digest.update(block)
            sock = socket.create_connection((self.host, self.port), timeout=30)
            try:
                sock.settimeout(600)
                sock.sendall(FILE_MAGIC + bytes([1, int(self.my_sid)]) +
                             struct.pack("!QH", size, len(name)) +
                             digest.hexdigest().encode("ascii") + name)
                with open(path, "rb") as f:
                    for block in iter(lambda: f.read(1024 * 1024), b""):
                        sock.sendall(block)
                result = sock.recv(1)
                if result != b"\x00":
                    return False, "Сервер не принял файл"
            finally:
                sock.close()
            return True, "Файл отправлен"
        except Exception as ex:
            return False, f"Не удалось отправить файл: {ex}"

    def download_attachment(self, meta, destination):
        if not self.connected or self.my_sid is None:
            return False, "Сначала подключитесь к серверу"
        try:
            file_id = str(meta.get("id", ""))
            if not re.fullmatch(r"[0-9a-f]{32}", file_id):
                return False, "Некорректный идентификатор файла"
            sock = socket.create_connection((self.host, self.port), timeout=30)
            try:
                sock.settimeout(600)
                raw_id = file_id.encode("ascii")
                sock.sendall(FILE_MAGIC + bytes([2, int(self.my_sid), len(raw_id)]) + raw_id)
                status = sock.recv(1)
                if status != b"\x00":
                    return False, "Файл недоступен на сервере"
                header = self._recv_exact(sock, 8 + 2 + 64)
                size, name_len = struct.unpack("!QH", header[:10])
                expected = header[10:74].decode("ascii", "ignore").lower()
                filename = self._recv_exact(sock, name_len).decode("utf-8", "replace")
                if size > FILE_MAX_BYTES:
                    return False, "Файл превышает допустимый размер"
                digest = hashlib.sha256()
                left = size
                temp = destination + ".part"
                try:
                    with open(temp, "wb") as f:
                        while left:
                            block = sock.recv(min(1024 * 1024, left))
                            if not block:
                                raise ConnectionError("Загрузка прервалась")
                            f.write(block)
                            digest.update(block)
                            left -= len(block)
                    if digest.hexdigest() != expected:
                        raise ValueError("Контрольная сумма не совпала")
                    os.replace(temp, destination)
                except Exception:
                    try:
                        os.remove(temp)
                    except OSError:
                        pass
                    raise
            finally:
                sock.close()
            return True, f"Файл сохранён: {destination}"
        except Exception as ex:
            return False, f"Не удалось скачать файл: {ex}"

    @staticmethod
    def _recv_exact(sock, size):
        chunks = []
        left = size
        while left:
            block = sock.recv(min(left, 65536))
            if not block:
                raise ConnectionError("Соединение прервано")
            chunks.append(block)
            left -= len(block)
        return b"".join(chunks)

    def set_avatar(self, path):
        try:
            with Image.open(path) as im:
                im = ImageOps.fit(im.convert("RGB"), (64, 64))
                buf = io.BytesIO()
                im.save(buf, format="JPEG", quality=72, optimize=True)
                raw = buf.getvalue()
            if len(raw) > AVATAR_MAX_BYTES:
                return False, "Не удалось уменьшить изображение"
            if not self.connected or not self._sendto(bytes([AVATAR_SET]) + raw):
                return False, "Сначала подключитесь к серверу"
            return True, "Аватар отправлен"
        except Exception as ex:
            return False, f"Не удалось открыть изображение: {ex}"

    def send_sound(self, path):
        """Преобразует распространённые аудиоформаты в компактный WAV и рассылает его."""
        if not self.connected:
            return False, "Сначала подключитесь к серверу"
        try:
            raw = _convert_audio_to_wav(path)
            if len(raw) > SOUND_MAX_BYTES:
                return False, "После преобразования файл слишком большой. Выберите звук короче 8 секунд."
            samples = _decode_sound_wav(raw)
            total = (len(raw) + SOUND_CHUNK - 1) // SOUND_CHUNK
            if not total or total > 80:
                return False, "Слишком большой звуковой файл"
            self.sound_counter = (self.sound_counter + 1) & 0xFFFFFFFF
            tid = self.sound_counter
            for index in range(total):
                chunk = raw[index * SOUND_CHUNK:(index + 1) * SOUND_CHUNK]
                packet = bytes([SOUND]) + struct.pack("!IHH", tid, total, index) + chunk
                if not self._sendto(packet):
                    return False, "Не удалось отправить звук"
                time.sleep(0.008)
            with self.fx_lock:
                self.fx_list.append([samples.astype(np.float32) * 0.8, 0])
            return True, "Звук отправлен всем участникам"
        except Exception as ex:
            return False, f"Не удалось обработать звук: {ex}"

    def stop_sounds(self):
        with self.fx_lock:
            self.fx_list.clear()

    def _on_avatar(self, data):
        if len(data) < 18 or len(data) > AVATAR_MAX_BYTES + 2:
            return
        sid, raw = data[1], data[2:]
        if sid not in self.users:
            return
        self.avatars[sid] = raw
        self.events.append(("avatar", sid))

    def _on_sound(self, data):
        if len(data) < 10:
            return
        sid = data[1]
        tid, total, index = struct.unpack("!IHH", data[2:10])
        if sid == self.my_sid or not 1 <= total <= 80 or index >= total:
            return
        key = (sid, tid)
        if key not in self.sound_parts and len(self.sound_parts) >= 16:
            oldest_key = min(self.sound_parts, key=lambda candidate: self.sound_parts[candidate]["time"])
            self.sound_parts.pop(oldest_key, None)
        item = self.sound_parts.setdefault(key, {"total": total, "parts": {}, "time": time.time()})
        if item["total"] != total:
            self.sound_parts.pop(key, None)
            return
        item["parts"][index] = data[10:]
        # Удаляем старые/неполные передачи, чтобы память не росла бесконечно.
        now = time.time()
        for old_key, old in list(self.sound_parts.items()):
            if now - old["time"] > 12:
                self.sound_parts.pop(old_key, None)
        if len(item["parts"]) == total:
            raw = b"".join(item["parts"][i] for i in range(total))
            self.sound_parts.pop(key, None)
            try:
                samples = _decode_sound_wav(raw)
                with self.fx_lock:
                    if len(self.fx_list) >= 8:
                        self.fx_list.pop(0)
                    self.fx_list.append([samples.astype(np.float32) * 0.8, 0])
                self.events.append(("sound", self.roster.get(sid, "Участник")))
            except Exception as ex:
                log_note("Не удалось воспроизвести общий звук: " + str(ex))

    def _on_chat(self, data):
        try:
            _k, mid, t, kind, sid, cid, nl = struct.unpack("!BIdBBIB", data[:20])
        except struct.error:
            return
        replay = bool(kind & 0x80) or time.time() - self.started < 3.0  # история при входе
        kind &= 0x7F
        name = data[20:20 + nl].decode("utf-8", "replace")
        text = data[20 + nl:].decode("utf-8", "replace")
        mine = kind in (KIND_USER, KIND_FILE) and sid == self.my_sid
        if mine:
            self.outbox.pop(cid, None)  # эхо сервера = подтверждение доставки
        if mid <= self.chat_last or mid in self.chat_seen:
            return
        self.chat_seen.add(mid)
        if self.chat_last == 0:
            self.chat_last = mid - 1
        while self.chat_last + 1 in self.chat_seen:
            self.chat_seen.remove(self.chat_last + 1)
            self.chat_last += 1
        if len(self.chat_seen) > 512:
            self.chat_seen = set(sorted(self.chat_seen)[-512:])
        self.events.append(("chat", dict(id=mid, t=t, kind=kind, sid=sid, name=name, text=text,
                                         mine=mine, replay=replay)))

    # -- состояние канала
    def _on_state(self, st):
        now = time.time()
        self.last_ok = now
        self.my_sid = int(st["you"])
        ts = float(st.get("ts", 0))
        if ts > 0:
            rtt = (now - ts) * 1000
            if 0 <= rtt < 5000:
                self.rtt_ms = rtt if self.rtt_ms is None else self.rtt_ms * 0.7 + rtt * 0.3
        users = {int(u["id"]): u for u in st.get("users", [])}
        old = self.users
        if not self._first_state:
            for sid, u in users.items():
                if sid not in old and sid != self.my_sid:
                    self.events.append(("join", u["name"]))
            for sid, u in old.items():
                if sid not in users and sid != self.my_sid:
                    self.events.append(("leave", u["name"]))
        self._first_state = False
        self.users = users
        self.roster = {sid: u["name"] for sid, u in users.items()}
        with self.lock:  # вышедших забываем: их место может занять другой человек
            for sid in [s for s in self.streams if s not in users]:
                del self.streams[sid]
        muted = bool(users.get(self.my_sid, {}).get("muted"))
        if muted != self.my_muted:
            self.my_muted = muted
            self.events.append(("muted", muted))
        self.locked = bool(st.get("locked"))
        if not self.connected:
            self.connected = True
            self.status = "Подключено"

    # -- сетевые потоки
    def _sender(self):
        while self.running:
            try:
                self._sender_step()
            except Exception:  # noqa: BLE001  поток не должен умирать из-за одной ошибки
                log_note("Ошибка отправки (поток продолжает работу):\n" + traceback.format_exc())
                time.sleep(0.3)

    def _sender_step(self):
        now = time.time()
        if now - self._last_hello > 2:  # «я здесь» + время (для пинга) + номер чата + имя + пароль
            hello = (bytes([HELLO2]) + struct.pack("!d", now) + struct.pack("!I", self.chat_last)
                     + self.name_b + b"\x00" + self.pass_b)
            self._sendto(hello)
            self._last_hello = now
        if self.outbox and now - self._last_resend > 0.6:  # повторяем неподтверждённые сообщения
            self._last_resend = now
            for cid, item in list(self.outbox.items()):
                if item[2] >= 6:
                    del self.outbox[cid]
                    self.events.append(("chat_failed", item[0]))
                else:
                    item[2] += 1
                    self._send_chat_packet(cid, item[0])
        if self.connected and now - self.last_ok > 6:
            self.connected = False
            self.status = "Нет ответа от сервера…"
        elif not self.connected and self.status == "Подключение…" and now - self.started > 5:
            self.status = "Сервер не отвечает: проверьте адрес и VPN"
        try:
            raw = self.q.get(timeout=0.3)
        except queue.Empty:
            return
        dn = self.denoiser
        if dn is not None and self.ns_amount > 0.01:
            raw = dn.process(raw, self.ns_amount)
        x = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
        rms = float(np.sqrt(np.mean(x * x)))
        lvl = min(1.0, (rms / 6000.0) ** 0.5)
        self.mic_level = lvl
        if self.muted or self.my_muted or not self.connected:
            self.sending = False
            self._hang = 0
            return
        if lvl > self.threshold:
            self._hang = self.hang_frames
        if self._hang <= 0:
            self.sending = False
            return  # тишина: ничего не отправляем
        self._hang -= 1
        self.sending = True
        packet = bytes([AUDIO]) + struct.pack("!H", self._seq) + self.enc.encode(raw, self.frame)
        self._sendto(packet)
        self._seq = (self._seq + 1) & 0xFFFF

    def _receiver(self):
        while self.running:
            sock = self.sock
            if sock is None:
                time.sleep(0.1)
                continue
            try:
                data, _ = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:  # Windows: ICMP «порт недоступен» / сокет закрыт или заменён
                time.sleep(0.1)
                continue
            if not data:
                continue
            self.bytes_in += len(data) + 28
            try:
                self._handle_packet(data)
            except Exception:  # noqa: BLE001
                log_note("Ошибка приёма (поток продолжает работу):\n" + traceback.format_exc())

    def _handle_packet(self, data):
        kind = data[0]
        try:
            if kind == STATE:
                self._on_state(json.loads(data[1:].decode("utf-8")))
            elif kind == CHAT:
                self._on_chat(data)
            elif kind == CHAT_DELETED and len(data) == 5:
                self.events.append(("chat_deleted", struct.unpack("!I", data[1:5])[0]))
            elif kind == SOUND:
                self._on_sound(data)
            elif kind == AVATAR:
                self._on_avatar(data)
            elif kind == BAD_PASSWORD:
                self.status = "Неверный пароль"
            elif kind == KICKED:
                self.events.append(("kicked", data[1:].decode("utf-8", "replace")))
            elif kind == AUDIO and len(data) > 4:
                sid = data[1]
                seq = struct.unpack("!H", data[2:4])[0]
                max_bytes = int(FS * (self.jitter_ms + 250) / 1000) * 2
                with self.lock:
                    if sid not in self.streams:
                        self.streams[sid] = Stream()
                    self.streams[sid].push(seq, data[4:], max_bytes)
        except (opuslib.OpusError, ValueError, KeyError, TypeError):
            pass  # битый пакет

    # -- самолечение: сторож следит, что звук, потоки и связь живы
    def _watchdog(self):
        last_try = 0.0
        while self.running:
            time.sleep(1.0)
            try:
                now = time.time()
                for i, target in enumerate((self._sender, self._receiver)):
                    if i < len(self.threads) and not self.threads[i].is_alive() and self.running:
                        self.threads[i] = threading.Thread(target=target, daemon=True)
                        self.threads[i].start()
                        self.heal_count += 1
                        log_note("Сетевой поток остановился и был перезапущен")
                stalled = now - self.last_in_cb > 3.0 or now - self.last_out_cb > 3.0
                try:
                    inactive = not (self.in_stream.active and self.out_stream.active)
                except Exception:  # noqa: BLE001
                    inactive = True
                if (stalled or inactive) and now - last_try > 4.0:
                    last_try = now
                    self._heal_audio()
                if not self.connected and now - self.last_ok > 15.0 and now - self.last_rebind > 15.0:
                    self._rebind()
            except Exception:  # noqa: BLE001
                log_note("Ошибка сторожа:\n" + traceback.format_exc())

    def _heal_audio(self):
        self.heal_count += 1
        log_note("Микрофон или наушники перестали отвечать, перезапускаю звук")
        try:
            self._open_audio()
        except Exception as ex:  # noqa: BLE001
            log_note(f"Выбранные устройства недоступны ({ex}), пробую устройства по умолчанию")
            try:
                self.mic_dev = self.spk_dev = None
                self._open_audio()
            except Exception as ex2:  # noqa: BLE001
                log_note(f"Не удалось открыть звук: {ex2}")

    def _rebind(self):
        self.heal_count += 1
        self.last_rebind = time.time()
        log_note("Сервер не отвечает 15 секунд, открываю новое сетевое соединение")
        try:
            try:
                self.addr = (socket.gethostbyname(self.host), self.port)
            except OSError:
                pass
            self._open_net()
            if not self.connected:
                self.status = "Переподключение…"
        except OSError as ex:
            log_note(f"Не удалось открыть сеть: {ex}")


# ---------------------------------------------------------------- окно

BG, CARD, FIELD, FIELD_HOVER = "#14151a", "#202229", "#2c2f38", "#3a3e4a"
ACCENT, ACCENT_HOVER = "#5b8cff", "#4777e8"
GREEN, GRAY, RED, YELLOW = "#3ecf8e", "#454956", "#e5534b", "#f0b232"
RED_HOVER = "#c9453e"
TEXT, MUTED = "#f2f3f5", "#8b90a0"
AVATARS = ["#5b8cff", "#e5778b", "#f0a04b", "#8c7ae6", "#2ec4b6", "#d4a5ff", "#7bc86c", "#e2c044"]
METER_W = 340
BAD_STATUS = ("Ошибка", "Неверный", "Порт", "Введите", "Вас ", "Вы ", "Вход", "Сервер остановлен")


def load_settings():
    for path in [SETTINGS_FILE] + _LEGACY:  # старые версии хранили файл рядом с программой
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            continue
    return {}


def find_radmin():
    """Ищем Radmin VPN в обычных местах установки."""
    for key in ("ProgramFiles(x86)", "ProgramFiles", "ProgramW6432"):
        base = os.environ.get(key)
        if not base:
            continue
        folder = os.path.join(base, "Radmin VPN")
        path = os.path.join(folder, "RvRvpnGui.exe")
        if os.path.exists(path):
            return path
        try:
            for fn in os.listdir(folder):
                if fn.lower().startswith("rv") and fn.lower().endswith("gui.exe"):
                    return os.path.join(folder, fn)
        except OSError:
            pass
    return ""


def process_running(image):
    try:
        if platform.system() == "Windows":
            out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {image}", "/NH"], capture_output=True,
                                 text=True, timeout=6, creationflags=0x08000000).stdout
            return image.lower() in out.lower()
        return subprocess.run(["pgrep", "-f", image], capture_output=True, timeout=6).returncode == 0
    except Exception:  # noqa: BLE001
        return False


def launch_program(path):
    """Запускает программу (например, Radmin VPN), если она ещё не запущена. Возвращает пояснение."""
    if not path or not os.path.exists(path):
        return "не найден"
    image = os.path.basename(path)
    if not image.lower().endswith(".exe") and platform.system() == "Windows":
        image = "RvRvpnGui.exe"
    if process_running(image):
        return "уже запущен"
    try:
        if platform.system() == "Windows":
            os.startfile(path)  # noqa: S606  запуск как из проводника, программа не привязана к нашему окну
        else:
            subprocess.Popen([path], cwd=os.path.dirname(path) or None, start_new_session=True)
        return "запущен"
    except Exception as ex:  # noqa: BLE001
        return f"не удалось запустить: {ex}"


def open_folder(path):
    try:
        os.makedirs(path, exist_ok=True)
        if platform.system() == "Windows":
            os.startfile(path)  # noqa: S606
        else:
            subprocess.Popen(["xdg-open", path], start_new_session=True)
    except Exception:  # noqa: BLE001
        pass


def device_list(kind):
    names, ids = ["По умолчанию"], [None]
    try:
        api = sd.default.hostapi
        for i, d in enumerate(sd.query_devices()):
            if d["hostapi"] == api and d[f"max_{kind}_channels"] > 0:
                names.append(d["name"])
                ids.append(i)
    except Exception:  # noqa: BLE001
        pass
    return names, ids



_logged = set()


def log_error(text):
    """Ошибки интерфейса пишем в файл (по одному разу), чтобы программа не падала молча."""
    if text in _logged:
        return
    _logged.add(text)
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(os.path.join(DATA_DIR, "error.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
    except OSError:
        pass


def fmt_clock(t):
    return time.strftime("%H:%M", time.localtime(t))


def fmt_dur(sec):
    sec = int(max(0, sec))
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def addr_label(ip):
    if ip.startswith("26."):
        return "Radmin VPN"
    if ip.startswith("25."):
        return "Hamachi"
    try:
        a, b = (int(x) for x in ip.split(".")[:2])
    except ValueError:
        return ""
    if a == 100 and 64 <= b <= 127:
        return "Tailscale"
    if a == 10 or (a == 192 and b == 168) or (a == 172 and 16 <= b <= 31):
        return "локальная сеть"
    if a == 169 and b == 254:
        return None
    return "интернет"


def local_addresses():
    """IPv4-адреса этого компьютера с пометкой, где они работают (VPN, домашняя сеть, интернет)."""
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))  # пакеты не отправляются, так узнаём основной адрес
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    out = []
    for ip in sorted(ips):
        if ip.startswith("127."):
            continue
        label = addr_label(ip)
        if label is not None:
            out.append((ip, label))
    return out


def _no_activate(win):
    """Всплывающее окно не должно забирать фокус у игры (только Windows)."""
    if platform.system() != "Windows":
        return
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
        style = user32.GetWindowLongW(hwnd, -20)
        user32.SetWindowLongW(hwnd, -20, style | 0x08000000 | 0x00000080)  # NOACTIVATE | TOOLWINDOW
    except Exception:  # noqa: BLE001
        pass


class Toast(ctk.CTkToplevel):
    """Маленькое всплывающее уведомление в правом нижнем углу экрана."""
    W, H = 330, 76

    def __init__(self, app, title, text, accent, slot, on_click=None, ms=5000):
        super().__init__(app)
        self.withdraw()
        self.slot, self.closed, self.on_click = slot, False, on_click
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.configure(fg_color=CARD)
        try:
            sc = self._get_window_scaling()
        except Exception:  # noqa: BLE001
            sc = 1.0
        x = int(self.winfo_screenwidth() - (self.W + 20) * sc)
        y = int(self.winfo_screenheight() - (self.H + 70 + slot * (self.H + 8)) * sc)
        self.geometry(f"{self.W}x{self.H}+{x}+{y}")
        bar = ctk.CTkFrame(self, width=5, fg_color=accent, corner_radius=0)
        bar.pack(side="left", fill="y")
        box = ctk.CTkFrame(self, fg_color="transparent")
        box.pack(side="left", fill="both", expand=True, padx=12, pady=8)
        t1 = ctk.CTkLabel(box, text=title, font=app.f_head, text_color=TEXT, anchor="w")
        t1.pack(anchor="w")
        body = text if len(text) <= 90 else text[:87] + "…"
        t2 = ctk.CTkLabel(box, text=body, font=app.f_text, text_color=MUTED, anchor="w",
                          justify="left", wraplength=270)
        t2.pack(anchor="w")
        for w in (self, bar, box, t1, t2):
            w.bind("<Button-1>", lambda _e: self._click())
        self.update_idletasks()
        self.deiconify()
        _no_activate(self)
        self.after(ms, self.close)

    def _click(self):
        cb = self.on_click
        self.close()
        if cb:
            cb()

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                self.destroy()
            except Exception:  # noqa: BLE001
                pass




class ReleaseUpdater:
    """Скачивает исходник новой версии только при разрешении владельца."""
    REPO = "Armen1322/voice-v-1.2.0"

    def __init__(self, app):
        self.app = app

    @staticmethod
    def _version(value):
        try:
            return tuple(int(x) for x in str(value).split("."))
        except ValueError:
            return ()

    @staticmethod
    def _download(url, limit):
        req = urllib.request.Request(url, headers={
            "User-Agent": "Voice-Updater",
            "Accept": "application/vnd.github+json"
        })
        with urllib.request.urlopen(req, timeout=20) as response:
            data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Файл обновления слишком большой")
        return data

    def start(self):
        threading.Thread(target=self._run, daemon=True, name="VoiceUpdater").start()

    def _set_status(self, text):
        try:
            self.app.after(0, lambda: self.app.ver_lbl.configure(
                text=f"Voice {APP_VERSION} · {text}"))
        except Exception:
            pass

    def _run(self):
        try:
            self._set_status("проверяю разрешение владельца…")
            policy = read_update_policy()
            if not policy["enabled"]:
                self._set_status("автообновления запрещены владельцем")
                return
            self._set_status("проверяю обновления…")
            api = f"https://api.github.com/repos/{self.REPO}/releases/latest"
            release = json.loads(self._download(api, 2_000_000).decode("utf-8"))
            assets = {a.get("name"): a.get("browser_download_url")
                      for a in release.get("assets", [])}
            if not assets.get("version.json") or not assets.get("voicechat.py"):
                raise ValueError("В релизе нет файлов встроенного обновления")
            info = json.loads(self._download(assets["version.json"], 100_000).decode("utf-8"))
            remote = str(info.get("version", ""))
            if self._version(remote) <= self._version(APP_VERSION):
                self._set_status("установлена последняя версия")
                return
            source = self._download(assets["voicechat.py"], 2_000_000)
            digest = hashlib.sha256(source).hexdigest()
            if digest != str(info.get("sha256", "")).lower():
                raise ValueError("контрольная сумма обновления не совпала")
            code = source.decode("utf-8").replace("\r\n", "\n")
            match = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', code, re.M)
            if not match or match.group(1) != remote:
                raise ValueError("номер версии в файле не совпадает")
            compile(code, "voicechat.py", "exec")
            os.makedirs(UPDATE_DIR, exist_ok=True)
            tmp = os.path.join(UPDATE_DIR, "voicechat.py.pending.tmp")
            pending = os.path.join(UPDATE_DIR, "voicechat.py.pending")
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.write(code)
            os.replace(tmp, pending)
            self._set_status(f"доступна версия {remote} · будет установлена при следующем запуске")
        except Exception as ex:
            log_note("Проверка обновлений: " + str(ex))
            self._set_status("не удалось проверить обновления")


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        self.title("Voice")
        try:
            _icon = resource_path("voice.ico")
            if os.path.exists(_icon):
                self.iconbitmap(_icon)
        except Exception:
            pass
        cfg = load_settings()
        self._set_chat_memory_profile(str(cfg.get("chat_memory_mode", DEFAULT_CHAT_MEMORY_MODE)))
        size = str(cfg.get("size", ""))
        self.geometry(size if re.fullmatch(r"\d{3,4}x\d{3,4}", size) else "480x800")
        self.minsize(440, 640)
        self.configure(fg_color=BG)
        self._ready = False
        self._save_job = None
        self._last_snap = None
        self._snap_t = 0.0
        self.save_msg = ""
        self._last_save_msg = None
        self._last_status = None
        self._meter_state = None
        self._unlock_clicks = []
        load_rnnoise()
        self.engine = e = Engine()
        self.server = None
        self.toasts = []
        self.unread = 0
        self.last_bytes = (0, 0, time.time())
        self._stats_t = 0.0
        self.rows = {}
        self.roster_key = None
        self.admin_built = False
        self.cfg_admin = dict(cfg.get("admin", {})) if isinstance(cfg.get("admin"), dict) else {}
        self._adm_t = 0.0
        self._adm_key = None
        self._adm_ban_key = None
        self._adm_prev = {}
        self._adm_rows = {}
        self._ev_seen = 0
        self._ext_ip = None
        e.peer_gain = {str(k): float(v) for k, v in cfg.get("gains", {}).items()}
        e.peer_muted = set(cfg.get("muted", []))
        e.fx_enabled = bool(cfg.get("fx", True))
        e.fx_volume = float(cfg.get("fx_volume", 0.6))

        self.f_title = ctk.CTkFont(family="Segoe UI", size=24, weight="bold")
        self.f_head = ctk.CTkFont(family="Segoe UI", size=14, weight="bold")
        self.f_text = ctk.CTkFont(family="Segoe UI", size=13)
        self.f_small = ctk.CTkFont(family="Segoe UI", size=11)

        # верхняя строка
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=20, pady=(16, 4))
        ctk.CTkLabel(top, text="Voice", font=self.f_title, text_color=TEXT).pack(side="left")
        pill = ctk.CTkFrame(top, fg_color=CARD, corner_radius=14)
        pill.pack(side="right")
        self.status_lbl = ctk.CTkLabel(pill, text="● Не подключено", font=self.f_small, text_color=MUTED)
        self.status_lbl.pack(padx=14, pady=4)
        self.unread_btn = ctk.CTkButton(top, text="", width=60, height=28, corner_radius=14,
                                        fg_color=ACCENT, hover_color=ACCENT_HOVER, font=self.f_small,
                                        command=lambda: self.tabs.set("Чат"))
        self.top = top
        self.pill = pill

        # нижняя строка: трафик и пинг
        self.traffic_lbl = ctk.CTkLabel(self, text="", font=self.f_small, text_color=MUTED)
        self.traffic_lbl.pack(side="bottom", anchor="w", padx=22, pady=(2, 8))

        # вкладки
        self.tabs = ctk.CTkTabview(
            self, fg_color=BG, corner_radius=12, text_color=TEXT, command=self.on_tab,
            segmented_button_fg_color=CARD, segmented_button_selected_color=ACCENT,
            segmented_button_selected_hover_color=ACCENT_HOVER,
            segmented_button_unselected_color=CARD, segmented_button_unselected_hover_color=FIELD)
        self.tabs.pack(fill="both", expand=True, padx=10, pady=(0, 0))
        tab_chan = self.tabs.add("Канал")
        tab_chat = self.tabs.add("Чат")
        tab_set = self.tabs.add("Настройки")

        self.build_channel(tab_chan)
        self.build_chat(tab_chat, cfg)
        self.build_settings(tab_set, cfg)

        if cfg.get("admin_mode") and not admin_allowed():
            grant_admin()  # владелец включил режим в прошлой версии: оставляем ему доступ
        self.admin_mode = bool(cfg.get("admin_mode", False)) and admin_allowed()
        if self.admin_mode:
            self.build_admin(self.tabs.add("Админ"))

        e.threshold = self.thr_s.get()
        e.jitter_ms = int(self.jit_s.get())
        e.ns_amount = float(self.ns_s.get()) if _RN["lib"] is not None else 0.0
        self.on_profile()
        self.on_jitter(self.jit_s.get())
        self.on_ns(self.ns_s.get())
        self.on_fxvol(self.fxvol_s.get())
        if not cfg.get("server") and not self.admin_mode:
            self.tabs.set("Настройки")
        self.protocol("WM_DELETE_WINDOW", self.close)
        self._ready = True
        try:
            with open(os.path.join(DATA_DIR, "started_version.txt"), "w", encoding="utf-8") as f:
                f.write(APP_VERSION)
        except OSError:
            pass
        if self.admin_mode and self.cfg_admin.get("autostart"):
            self.admin_start()
        self.vpn_result = None
        if cfg.get("vpn", True) and self.vpn_path:  # Radmin запускаем в фоне, окно не ждёт
            threading.Thread(target=lambda: setattr(self, "vpn_result", launch_program(self.vpn_path)),
                             daemon=True).start()
        self.after(2200, lambda: ReleaseUpdater(self).start())
        if cfg.get("auto_connect"):
            self.after(1500, self.autoconnect)
        self.tick()

    # ---------------------------------------------------------------- построение окна
    def build_channel(self, tab):
        bar = ctk.CTkFrame(tab, fg_color="transparent")
        bar.pack(side="bottom", fill="x", pady=(6, 4))
        bar.grid_columnconfigure((0, 1, 2), weight=1, uniform="b")
        self.mic_btn = self.big_button(bar, "Микрофон", self.on_mute, 0)
        self.deaf_btn = self.big_button(bar, "Звук", self.on_deaf, 1)
        self.conn_btn = self.big_button(bar, "Подключиться", self.toggle, 2, accent=True)
        self.people = ctk.CTkScrollableFrame(tab, fg_color="transparent")
        self.people.pack(fill="both", expand=True)

    def build_chat(self, tab, cfg):
        self.chat_bg_path = cfg.get("chat_bg") or resource_path("chat_background.jpg")
        self.chat_bg_image = None
        self.chat_bg_photo = None
        self.chat_bg_items = []
        self._chat_bg_item = None
        self._chat_y = 14
        self._chat_select = None
        self._chat_file_meta = {}
        self._chat_image_photos = {}  # удерживаем ссылки на миниатюры Tk
        self._chat_image_paths = {}   # локальный кэш полученных изображений
        self._chat_image_loading = set()
        self._chat_rendered_messages = []
        self._chat_hidden_ids = set()
        self._chat_hidden_file = os.path.join(DATA_DIR, "chat_hidden.json")
        try:
            with open(self._chat_hidden_file, encoding="utf-8") as f:
                self._chat_hidden_ids = {int(x) for x in json.load(f)}
        except (OSError, ValueError, TypeError):
            self._chat_hidden_ids = set()
        self._first_unread_id = None
        self._chat_unread_marker = None
        self.chat_attachment_dir = os.path.join(DATA_DIR, "attachments")
        os.makedirs(self.chat_attachment_dir, exist_ok=True)

        tools = ctk.CTkFrame(tab, fg_color="transparent")
        tools.pack(fill="x", padx=2, pady=(2, 4))
        ctk.CTkButton(tools, text="Выбрать фон чата", width=140, height=28,
                      corner_radius=9, fg_color=FIELD, hover_color=FIELD_HOVER,
                      font=self.f_small, text_color=TEXT,
                      command=self.choose_chat_background).pack(side="left")
        ctk.CTkButton(tools, text="Сбросить", width=72, height=28,
                      corner_radius=9, fg_color=FIELD, hover_color=FIELD_HOVER,
                      font=self.f_small, text_color=TEXT,
                      command=self.reset_chat_background).pack(side="left", padx=5)
        self.chat_unread_jump_btn = ctk.CTkButton(
            tools, text="Новые сообщения", width=125, height=28, corner_radius=9,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, font=self.f_small,
            command=self.jump_to_unread)
        self.chat_unread_jump_btn.pack(side="left", padx=(4, 0))
        ctk.CTkButton(tools, text="↓ Вниз", width=68, height=28, corner_radius=9,
                      fg_color=FIELD, hover_color=FIELD_HOVER, font=self.f_small,
                      command=self.chat_scroll_bottom).pack(side="left", padx=(5, 0))
        ctk.CTkButton(tools, text="Папка звуков", width=100, height=28,
                      corner_radius=9, fg_color=FIELD, hover_color=FIELD_HOVER,
                      font=self.f_small, text_color=TEXT,
                      command=self.open_sounds_folder).pack(side="right")
        self.sound_folder = os.path.join(DATA_DIR, "sounds")
        os.makedirs(self.sound_folder, exist_ok=True)
        self.sound_panel = ctk.CTkScrollableFrame(tab, height=86, fg_color="#171D2A", corner_radius=14,
                                                  orientation="horizontal")
        self.refresh_sound_buttons()
        self.sound_toggle_btn = ctk.CTkButton(
            tools, text="♫ Звуки ▸", width=92, height=28, corner_radius=9,
            fg_color=FIELD, hover_color=FIELD_HOVER, font=self.f_small, text_color=TEXT,
            command=self.toggle_sound_panel)
        self.sound_toggle_btn.pack(side="right", padx=(0, 6))
        ctk.CTkButton(tools, text="＋ Добавить звук", width=112, height=28,
                      corner_radius=9, fg_color=FIELD, hover_color=FIELD_HOVER,
                      font=self.f_small, text_color=TEXT,
                      command=self.add_sound_file).pack(side="right", padx=(0, 6))
        self.sound_panel_visible = False

        self.reactions = ctk.CTkFrame(tab, fg_color="transparent")
        ctk.CTkLabel(self.reactions, text="Смайлики:", font=self.f_small, text_color=MUTED).pack(side="left", padx=(2, 6))
        for emoji in ("👍", "😂", "❤️", "🔥", "👀", "😊", "🎉", "🤔", "👏", "😎"):
            ctk.CTkButton(self.reactions, text=emoji, width=32, height=28, corner_radius=8,
                          fg_color=FIELD, hover_color=FIELD_HOVER, font=self.f_text,
                          command=lambda value=emoji: self.send_reaction(value)).pack(side="left", padx=2)
        self.emoji_toggle_btn = ctk.CTkButton(
            tools, text="☺ Смайлы ▸", width=96, height=28, corner_radius=9,
            fg_color=FIELD, hover_color=FIELD_HOVER, font=self.f_small, text_color=TEXT,
            command=self.toggle_emoji_panel)
        self.emoji_toggle_btn.pack(side="right", padx=(0, 6))
        self.emoji_panel_visible = False

        chat_area = ctk.CTkFrame(tab, fg_color="transparent")
        chat_area.pack(fill="both", expand=True, padx=2, pady=(2, 6))
        self.chat_canvas = tk.Canvas(chat_area, bg=BG, highlightthickness=0, bd=0, takefocus=True)
        self.chat_canvas.pack(side="left", fill="both", expand=True)
        chat_scroll = ctk.CTkScrollbar(chat_area, command=self._chat_scroll_command)
        chat_scroll.pack(side="right", fill="y")
        self._chat_scrollbar = chat_scroll
        self.chat_canvas.configure(yscrollcommand=self._chat_yscroll)
        self.chat_canvas.bind("<Configure>", self._chat_resize)
        self.chat_canvas.bind("<MouseWheel>", lambda e: self._chat_scroll_command("scroll", int(-e.delta / 120), "units"))
        self.chat_canvas.bind("<Button-1>", self._chat_select_start)
        self.chat_canvas.bind("<B1-Motion>", self._chat_select_drag)
        self.chat_canvas.bind("<Control-c>", self._copy_chat_selection)
        self.chat_canvas.bind("<Control-C>", self._copy_chat_selection)
        self.chat_canvas.bind("<Control-a>", self._select_all_chat_text)
        self.chat_canvas.bind("<Control-A>", self._select_all_chat_text)
        self.refresh_chat_background()

        row = ctk.CTkFrame(tab, fg_color="transparent")
        row.pack(fill="x", pady=(0, 4))
        row.grid_columnconfigure(1, weight=1)
        self.chat_plus_btn = ctk.CTkButton(
            row, text="+", width=42, height=40, corner_radius=12, fg_color=FIELD,
            hover_color=FIELD_HOVER, font=ctk.CTkFont(family="Segoe UI", size=22, weight="bold"),
            text_color=TEXT, command=self.open_attach_menu)
        self.chat_plus_btn.grid(row=0, column=0, padx=(2, 6))
        self.chat_e = ctk.CTkEntry(row, placeholder_text="Сообщение…", height=40, corner_radius=12,
                                   fg_color=FIELD, border_width=0, font=self.f_text)
        self.chat_e.grid(row=0, column=1, sticky="ew", padx=(0, 6))
        self.chat_e.bind("<Return>", lambda _e: self.send_chat())
        # CTkEntry содержит настоящий Tk Entry внутри себя. Горячие клавиши
        # назначаем именно ему, чтобы они не терялись на внутреннем виджете.
        self._chat_entry_widget = getattr(self.chat_e, "_entry", self.chat_e)
        # Используем физические клавиши Ctrl+C/V/X/A, а не символы раскладки.
        # Поэтому сочетания работают и при русской, и при английской раскладке.
        self._chat_entry_widget.bind("<KeyPress>", self._entry_shortcut_dispatch, add="+")
        self.chat_canvas.bind("<KeyPress>", self._chat_shortcut_dispatch, add="+")
        ctk.CTkButton(row, text="Отправить", width=100, height=40, corner_radius=12, fg_color=ACCENT,
                      hover_color=ACCENT_HOVER, font=self.f_head, command=self.send_chat).grid(row=0, column=2)

    def _entry_shortcut_dispatch(self, event):
        if not (event.state & 0x4):
            return
        key = int(getattr(event, "keycode", 0))
        # Windows virtual-key codes остаются одинаковыми при смене раскладки.
        if key == 86:       # физическая V
            return self._entry_paste(event)
        if key == 67:       # физическая C
            return self._entry_copy(event)
        if key == 88:       # физическая X
            return self._entry_cut(event)
        if key == 65:       # физическая A
            return self._entry_select_all(event)

    def _chat_shortcut_dispatch(self, event):
        if event.state & 0x4 and int(getattr(event, "keycode", 0)) == 67:
            return self._copy_chat_selection(event)

    def _entry_paste(self, _event=None):
        entry = getattr(self, "_chat_entry_widget", self.chat_e)

        # Сначала проверяем, не находится ли в буфере изображение или файл картинки.
        try:
            clipboard_data = ImageGrab.grabclipboard()
        except Exception:
            clipboard_data = None

        if isinstance(clipboard_data, Image.Image):
            try:
                os.makedirs(self.chat_attachment_dir, exist_ok=True)
                path = os.path.join(self.chat_attachment_dir, f"clipboard_{uuid.uuid4().hex}.png")
                clipboard_data.save(path, format="PNG")
                self._send_pasted_image(path)
            except Exception as exc:
                self.chat_local(f"Не удалось вставить изображение: {exc}")
            return "break"

        if isinstance(clipboard_data, (list, tuple)):
            image_extensions = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
            image_paths = [str(item) for item in clipboard_data
                           if isinstance(item, (str, os.PathLike))
                           and str(item).lower().endswith(image_extensions)
                           and os.path.isfile(item)]
            if image_paths:
                self._send_pasted_image(image_paths[0])
                return "break"

        # Обычный текст вставляем напрямую в настоящий Tk Entry.
        # event_generate("<<Paste>>") здесь ненадёжен: у CTkEntry собственные
        # bindtags, из-за которых виртуальное событие иногда не доходит до
        # стандартного обработчика Tk.
        try:
            value = self.clipboard_get()
        except (tk.TclError, TypeError):
            value = None
        if value is not None:
            try:
                if entry.selection_present():
                    entry.delete("sel.first", "sel.last")
                entry.insert("insert", value)
            except tk.TclError:
                pass
        return "break"

    def _send_pasted_image(self, path):
        if not self.engine.connected:
            self.chat_local("Сначала подключитесь к серверу")
            return
        try:
            size = os.path.getsize(path)
        except OSError:
            self.chat_local("Не удалось прочитать изображение из буфера обмена")
            return
        if size > FILE_MAX_BYTES:
            self.chat_local(f"Изображение слишком большое. Максимум {FILE_MAX_BYTES // (1024 * 1024)} МБ")
            return
        self.chat_local("Отправляю изображение: " + os.path.basename(path))
        threading.Thread(target=self._upload_attachment_worker, args=(path,), daemon=True).start()

    def _entry_copy(self, _event=None):
        entry = getattr(self, "_chat_entry_widget", self.chat_e)
        try:
            if entry.selection_present():
                value = entry.selection_get()
                self.clipboard_clear()
                self.clipboard_append(value)
                self.update()
        except tk.TclError:
            pass
        return "break"

    def _entry_cut(self, _event=None):
        entry = getattr(self, "_chat_entry_widget", self.chat_e)
        try:
            if entry.selection_present():
                value = entry.selection_get()
                self.clipboard_clear()
                self.clipboard_append(value)
                self.update()
                entry.delete("sel.first", "sel.last")
        except tk.TclError:
            pass
        return "break"

    def _entry_select_all(self, _event=None):
        entry = getattr(self, "_chat_entry_widget", self.chat_e)
        entry.selection_range(0, "end")
        entry.icursor("end")
        return "break"

    def toggle_sound_panel(self):
        if self.sound_panel_visible:
            self.sound_panel.pack_forget()
            self.sound_panel_visible = False
            self.sound_toggle_btn.configure(text="♫ Звуки ▸")
        else:
            self.sound_panel.pack(fill="x", padx=2, pady=(0, 5), before=self.reactions if self.emoji_panel_visible else self.chat_canvas.master)
            self.sound_panel_visible = True
            self.sound_toggle_btn.configure(text="♫ Звуки ▾")

    def toggle_emoji_panel(self):
        if self.emoji_panel_visible:
            self.reactions.pack_forget()
            self.emoji_panel_visible = False
            self.emoji_toggle_btn.configure(text="☺ Смайлы ▸")
        else:
            self.reactions.pack(fill="x", padx=2, pady=(0, 2), before=self.chat_canvas.master)
            self.emoji_panel_visible = True
            self.emoji_toggle_btn.configure(text="☺ Смайлы ▾")

    def open_attach_menu(self):
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="Фото / видео", command=lambda: self.choose_attachment("media"))
        menu.add_command(label="Отправить файл", command=lambda: self.choose_attachment("all"))
        try:
            x = self.chat_plus_btn.winfo_rootx()
            y = self.chat_plus_btn.winfo_rooty() + self.chat_plus_btn.winfo_height()
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def choose_attachment(self, mode="all"):
        from tkinter import filedialog
        if mode == "media":
            kinds = [("Фото и видео", "*.png *.jpg *.jpeg *.webp *.bmp *.gif *.mp4 *.mov *.mkv *.avi *.webm"),
                     ("Все файлы", "*.*")]
        else:
            kinds = [("Все файлы", "*.*")]
        path = filedialog.askopenfilename(title="Выберите вложение", filetypes=kinds)
        if not path:
            return
        if not self.engine.connected:
            self.chat_local("Сначала подключитесь к серверу")
            return
        size = os.path.getsize(path)
        if size > FILE_MAX_BYTES:
            self.chat_local(f"Файл слишком большой. Максимум {FILE_MAX_BYTES // (1024 * 1024)} МБ")
            return
        self.chat_local("Отправляю файл: " + os.path.basename(path))
        threading.Thread(target=self._upload_attachment_worker, args=(path,), daemon=True).start()

    def _upload_attachment_worker(self, path):
        ok, message = self.engine.upload_attachment(path)
        self.after(0, lambda: self.chat_local(message))

    def download_attachment(self, meta):
        from tkinter import filedialog
        name = os.path.basename(str(meta.get("name", "file")))
        path = filedialog.asksaveasfilename(title="Сохранить вложение", initialfile=name)
        if not path:
            return
        self.chat_local("Скачиваю: " + name)
        threading.Thread(target=self._download_attachment_worker, args=(meta, path), daemon=True).start()

    def _download_attachment_worker(self, meta, path):
        ok, message = self.engine.download_attachment(meta, path)
        self.after(0, lambda: self.chat_local(message))

    def _chat_text_items(self):
        return sorted(
            (item for item in self.chat_canvas.find_all()
             if self.chat_canvas.type(item) == "text"),
            key=lambda item: (self.chat_canvas.coords(item)[1], self.chat_canvas.coords(item)[0])
        )

    def _chat_item_at(self, x, y):
        items = self._chat_text_items()
        if not items:
            return None, 0
        best = min(items, key=lambda item: abs(self.chat_canvas.coords(item)[1] - y))
        try:
            index = self.chat_canvas.index(best, f"@{x},{y}")
        except tk.TclError:
            index = 0
        text = self.chat_canvas.itemcget(best, "text")
        return best, max(0, min(len(text), index))

    def _clear_chat_selection_marks(self):
        for item in getattr(self, "_chat_selection_marks", []):
            self.chat_canvas.delete(item)
        self._chat_selection_marks = []

    def _update_chat_selection_marks(self):
        self._clear_chat_selection_marks()
        if not self._chat_select:
            return
        items = self._chat_text_items()
        first, first_pos, last, last_pos = self._chat_select
        try:
            a, b = items.index(first), items.index(last)
        except ValueError:
            return
        if a > b:
            a, b = b, a
        for item in items[a:b + 1]:
            box = self.chat_canvas.bbox(item)
            if not box:
                continue
            mark = self.chat_canvas.create_rectangle(
                box[0] - 2, box[1] - 1, box[2] + 2, box[3] + 1,
                fill="#33445F", outline=""
            )
            self.chat_canvas.tag_lower(mark, item)
            self._chat_selection_marks.append(mark)

    def _chat_select_start(self, event):
        canvas = self.chat_canvas
        canvas.focus_set()
        cx, cy = canvas.canvasx(event.x), canvas.canvasy(event.y)
        item, index = self._chat_item_at(cx, cy)
        self._clear_chat_selection_marks()
        canvas.select_clear()
        if item is None:
            self._chat_select = None
            return
        try:
            canvas.select_from(item, index)
            self._chat_select = (item, index, item, index)
        except tk.TclError:
            self._chat_select = None

    def _chat_select_drag(self, event):
        if not self._chat_select:
            return
        first, first_pos, _last, _last_pos = self._chat_select
        cx = self.chat_canvas.canvasx(event.x)
        cy = self.chat_canvas.canvasy(event.y)
        last, last_pos = self._chat_item_at(cx, cy)
        if last is None:
            return
        self._chat_select = (first, first_pos, last, last_pos)
        if first == last:
            try:
                self.chat_canvas.select_clear()
                self.chat_canvas.select_from(first, first_pos)
                self.chat_canvas.select_to(first, last_pos)
            except tk.TclError:
                pass
        self._update_chat_selection_marks()

    def _select_all_chat_text(self, _event=None):
        items = self._chat_text_items()
        self._clear_chat_selection_marks()
        self.chat_canvas.select_clear()
        if items:
            first, last = items[0], items[-1]
            last_text = self.chat_canvas.itemcget(last, "text")
            self._chat_select = (first, 0, last, len(last_text))
            self._update_chat_selection_marks()
        else:
            self._chat_select = None
        return "break"

    def _copy_chat_selection(self, _event=None):
        if not self._chat_select:
            return "break"
        first, first_pos, last, last_pos = self._chat_select
        items = self._chat_text_items()
        try:
            a, b = items.index(first), items.index(last)
        except ValueError:
            return "break"
        if a > b:
            a, b = b, a
            first_pos, last_pos = last_pos, first_pos
        chunks = []
        for i in range(a, b + 1):
            item = items[i]
            value = self.chat_canvas.itemcget(item, "text")
            if i == a and i == b:
                lo, hi = sorted((first_pos, last_pos))
                chunks.append(value[lo:hi])
            elif i == a:
                chunks.append(value[first_pos:])
            elif i == b:
                chunks.append(value[:last_pos])
            else:
                chunks.append(value)
        try:
            self.clipboard_clear()
            self.clipboard_append("\n".join(chunks))
            self.update_idletasks()
        except tk.TclError:
            pass
        return "break"

    def add_sound_file(self):
        from tkinter import filedialog
        path = filedialog.askopenfilename(title="Добавить звук", filetypes=[("Аудиофайлы", "*.wav *.mp3 *.ogg *.flac *.m4a *.aac *.opus *.wma *.aiff"), ("Все файлы", "*.*")])
        if not path:
            return
        try:
            name = os.path.basename(path)
            dest = os.path.join(self.sound_folder, name)
            if os.path.abspath(path) != os.path.abspath(dest):
                shutil.copy2(path, dest)
            self.refresh_sound_buttons()
            self.chat_local("Добавлен звук: " + name)
        except Exception as ex:
            self.chat_local(f"Не удалось добавить файл: {ex}")

    def open_sounds_folder(self):
        os.makedirs(self.sound_folder, exist_ok=True)
        try:
            if sys.platform == "win32":
                os.startfile(self.sound_folder)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", self.sound_folder])
            else:
                subprocess.Popen(["xdg-open", self.sound_folder])
        except Exception as ex:
            self.chat_local(f"Не удалось открыть папку звуков: {ex}")

    def refresh_sound_buttons(self):
        if not hasattr(self, "sound_panel"):
            return
        files = sorted(f for f in os.listdir(self.sound_folder)
                       if f.lower().endswith(SOUND_EXTENSIONS) and os.path.isfile(os.path.join(self.sound_folder, f)))
        if files == getattr(self, "_sound_files_cache", None):
            return
        self._sound_files_cache = files
        for child in self.sound_panel.winfo_children():
            child.destroy()
        if not files:
            ctk.CTkLabel(self.sound_panel, text="Добавьте MP3, WAV, OGG, FLAC, M4A и другие аудиофайлы (до 8 секунд)",
                         text_color=MUTED, font=self.f_small).pack(side="left", padx=10, pady=14)
            ctk.CTkButton(self.sound_panel, text="■ Стоп", width=75, height=34, corner_radius=9,
                          fg_color=RED, hover_color=RED_HOVER, font=self.f_small,
                          command=self.stop_shared_sounds).pack(side="left", padx=6, pady=8)
            return
        for filename in files:
            label = os.path.splitext(filename)[0][:22]
            ctk.CTkButton(self.sound_panel, text="♫  " + label, width=132, height=40,
                          corner_radius=12, border_width=1, border_color="#35445D",
                          fg_color="#242F43", hover_color="#34445F",
                          font=self.f_small, text_color=TEXT,
                          command=lambda f=filename: self.play_shared_sound(f)).pack(side="left", padx=4, pady=8)
        ctk.CTkButton(self.sound_panel, text="■  Стоп звук", width=105, height=40, corner_radius=12,
                      fg_color="#8F3448", hover_color=RED_HOVER, font=self.f_small,
                      command=self.stop_shared_sounds).pack(side="left", padx=6, pady=8)

    def stop_shared_sounds(self):
        self.engine.stop_sounds()
        self.chat_local("Воспроизведение звуков остановлено")

    def play_shared_sound(self, filename):
        path = os.path.join(self.sound_folder, filename)
        ok, message = self.engine.send_sound(path)
        self.chat_local(message)

    def refresh_chat_background(self):
        try:
            path = self.chat_bg_path
            if not path or not os.path.isfile(path):
                path = resource_path("chat_background.jpg")
            if not os.path.isfile(path):
                # Download default background for users receiving a code-only GitHub update.
                os.makedirs(DATA_DIR, exist_ok=True)
                path = os.path.join(DATA_DIR, "chat_background.jpg")
                url = f"https://raw.githubusercontent.com/{GITHUB_REPO}/main/chat_background.jpg"
                try:
                    with urllib.request.urlopen(url, timeout=12) as response, open(path, "wb") as target:
                        target.write(response.read())
                except Exception:
                    pass
            with Image.open(path) as source:
                background = source.convert("RGB")
                background.thumbnail(self.chat_background_max_size, Image.Resampling.LANCZOS)
            self._chat_bg_original = background
            self._draw_chat_background()
        except Exception as ex:
            log_note("Не удалось загрузить фон чата: " + str(ex))
            self._chat_bg_original = None
            self.chat_canvas.configure(bg=BG)

    def _draw_chat_background(self):
        """Рисует один фон, закреплённый в видимой области чата.

        Раньше фон размножался плитками на всю высоту истории и заново
        создавался после каждого сообщения. Теперь один элемент остаётся
        на экране при прокрутке и не порождает следующую копию картинки.
        """
        if self._chat_bg_original is None or not hasattr(self, "chat_canvas"):
            return
        w = max(320, self.chat_canvas.winfo_width())
        h = max(240, self.chat_canvas.winfo_height())
        img = ImageOps.fit(self._chat_bg_original, (w, h), method=Image.Resampling.LANCZOS)
        img = ImageEnhance.Brightness(img).enhance(0.42)
        self.chat_bg_photo = ImageTk.PhotoImage(img)
        y = self.chat_canvas.canvasy(0)
        if getattr(self, "_chat_bg_item", None) is not None:
            try:
                self.chat_canvas.delete(self._chat_bg_item)
            except tk.TclError:
                pass
        self._chat_bg_item = self.chat_canvas.create_image(
            0, y, image=self.chat_bg_photo, anchor="nw", tags=("chat_bg",))
        self.chat_canvas.tag_lower(self._chat_bg_item)

    def _chat_yscroll(self, first, last):
        if hasattr(self, "_chat_scrollbar"):
            self._chat_scrollbar.set(first, last)
        # При прокрутке двигаем единственный фон вслед за верхней границей окна.
        item = getattr(self, "_chat_bg_item", None)
        if item is not None:
            try:
                self.chat_canvas.coords(item, 0, self.chat_canvas.canvasy(0))
                self.chat_canvas.tag_lower(item)
            except tk.TclError:
                pass

    def _chat_scroll_command(self, *args):
        self.chat_canvas.yview(*args)
        item = getattr(self, "_chat_bg_item", None)
        if item is not None:
            try:
                self.chat_canvas.coords(item, 0, self.chat_canvas.canvasy(0))
                self.chat_canvas.tag_lower(item)
            except tk.TclError:
                pass

    def _chat_resize(self, _event=None):
        self._draw_chat_background()

    def choose_chat_background(self):
        from tkinter import filedialog
        path = filedialog.askopenfilename(
            title="Выберите фон чата",
            filetypes=[("Изображения", "*.png *.jpg *.jpeg *.webp"), ("Все файлы", "*.*")])
        if path:
            self.chat_bg_path = path
            self.refresh_chat_background()
            self.schedule_save()

    def reset_chat_background(self):
        self.chat_bg_path = resource_path("chat_background.jpg")
        self.refresh_chat_background()
        self.schedule_save()

    def _set_chat_memory_profile(self, mode):
        if mode not in CHAT_MEMORY_MODES:
            mode = DEFAULT_CHAT_MEMORY_MODE
        profile = CHAT_MEMORY_MODES[mode]
        self.chat_memory_mode = mode
        self.chat_ui_max_messages = profile["messages"]
        self.chat_thumbnail_size = profile["thumbnail"]
        self.chat_background_max_size = profile.get("background", (1600, 1000))

    def on_chat_memory_mode(self, *_):
        self._set_chat_memory_profile(self.chat_memory_var.get())
        if hasattr(self, "_chat_rendered_messages") and hasattr(self, "chat_canvas"):
            self._chat_rendered_messages = self._chat_rendered_messages[-self.chat_ui_max_messages:]
            self._rebuild_chat_view()
        if hasattr(self, "chat_bg_path"):
            self.refresh_chat_background()
        self.schedule_save()

    def build_settings(self, tab, cfg):
        self.body = ctk.CTkScrollableFrame(tab, fg_color="transparent")
        self.body.pack(fill="both", expand=True)

        c = self.card("Подключение")
        self.name_e = self.entry(c, "Ваше имя", cfg.get("name", ""))
        self.server_e = self.entry(c, "Адрес сервера (например 26.1.2.3:40000)", cfg.get("server", ""))
        self.pass_e = self.entry(c, "Пароль", cfg.get("password", ""), show="•")
        ctk.CTkFrame(c, fg_color="transparent", height=8).pack()

        c = self.card("Качество звука")
        self.profile_var = ctk.StringVar(value=cfg.get("profile", DEFAULT_PROFILE))
        if self.profile_var.get() not in PROFILES:
            self.profile_var.set(DEFAULT_PROFILE)
        self.profile_btn = ctk.CTkSegmentedButton(
            c, values=list(PROFILES), variable=self.profile_var, command=self.on_profile,
            selected_color=ACCENT, selected_hover_color=ACCENT_HOVER,
            unselected_color=FIELD, unselected_hover_color=FIELD_HOVER, font=self.f_text,
            text_color=TEXT)
        self.profile_btn.pack(fill="x", padx=14, pady=(2, 4))
        self.profile_lbl = self.hint(c, "")
        self.jit_lbl = self.hint(c, "")
        self.jit_s = self.slider(c, 40, 400, 36, self.on_jitter)
        self.jit_s.set(cfg.get("jitter", 100))
        ctk.CTkFrame(c, fg_color="transparent", height=8).pack()

        c = self.card("Устройства")
        in_names, self.in_ids = device_list("input")
        out_names, self.out_ids = device_list("output")
        self.mic_var = ctk.StringVar(value=cfg.get("mic", in_names[0]))
        self.spk_var = ctk.StringVar(value=cfg.get("spk", out_names[0]))
        if self.mic_var.get() not in in_names:
            self.mic_var.set(in_names[0])
        if self.spk_var.get() not in out_names:
            self.spk_var.set(out_names[0])
        self.mic_var.trace_add("write", lambda *_: self.schedule_save())
        self.spk_var.trace_add("write", lambda *_: self.schedule_save())
        self.mic_menu = self.menu(c, "Микрофон", in_names, self.mic_var)
        self.spk_menu = self.menu(c, "Наушники", out_names, self.spk_var)
        ctk.CTkFrame(c, fg_color="transparent", height=8).pack()

        c = self.card("Микрофон и шум")
        self.meter = ctk.CTkCanvas(c, width=METER_W, height=14, bg=CARD, highlightthickness=0)
        self.meter.pack(padx=14, pady=(2, 2), anchor="w")
        self.thr_s = self.slider(c, 0, 1, None, self.on_thr)
        self.thr_s.set(cfg.get("threshold", 0.25))
        self.hint(c, "Зелёная полоска — вас слышно. Белая черта — порог: что тише, то не отправляется.")
        self.ns_lbl = self.hint(c, "")
        self.ns_s = self.slider(c, 0, 1, 20, self.on_ns)
        self.ns_s.set(cfg.get("noise", 1.0))
        if _RN["lib"] is None:
            self.ns_s.configure(state="disabled")
        ctk.CTkFrame(c, fg_color="transparent", height=8).pack()

        c = self.card("Звуки и уведомления")
        self.fx_sw = self.switch(c, "Звуки входа, выхода и сообщений", self.engine.fx_enabled, self.on_fx)
        self.fxvol_lbl = self.hint(c, "")
        self.fxvol_s = self.slider(c, 0, 1, 20, self.on_fxvol)
        self.fxvol_s.set(self.engine.fx_volume)
        self.toast_sw = self.switch(c, "Всплывающие уведомления", cfg.get("toasts", True), self.schedule_save)
        self.hint(c, "Появляются, когда окно свёрнуто или не в фокусе. В играх «на весь экран» "
                     "могут не показываться, тогда помогут звуки.")
        ctk.CTkButton(c, text="Проверить звук и уведомление", height=34, corner_radius=10,
                      fg_color=FIELD, hover_color=FIELD_HOVER, font=self.f_text, text_color=TEXT,
                      command=self.test_notify).pack(fill="x", padx=14, pady=(6, 14))

        c = self.card("Экономия памяти")
        self.chat_memory_var = ctk.StringVar(value=self.chat_memory_mode)
        self.chat_memory_var.trace_add("write", lambda *_: self.on_chat_memory_mode())
        self.menu(c, "Режим истории и миниатюр", list(CHAT_MEMORY_MODES), self.chat_memory_var)
        self.hint(
            c,
            "Уменьшает только кэш интерфейса: число сообщений в окне чата, миниатюры и фон. "
            "Это не жёсткий лимит всей ОЗУ. Обработка микрофона, кодек и аудиобуферы не меняются."
        )
        ctk.CTkFrame(c, fg_color="transparent", height=8).pack()

        c = self.card("Запуск")
        self.auto_sw = self.switch(c, "Подключаться автоматически при запуске",
                                   cfg.get("auto_connect", False), self.schedule_save)
        self.vpn_sw = self.switch(c, "Запускать Radmin VPN вместе с программой", cfg.get("vpn", True),
                                  self.schedule_save)
        self.vpn_path = cfg.get("vpn_path") or find_radmin()
        self.vpn_lbl = self.hint(c, "")
        self.refresh_vpn_label()
        ctk.CTkButton(c, text="Выбрать файл Radmin VPN…", height=30, corner_radius=8, fg_color=FIELD,
                      hover_color=FIELD_HOVER, font=self.f_small, text_color=TEXT,
                      command=self.pick_vpn).pack(fill="x", padx=14, pady=(4, 6))
        self.admin_sw = None
        self.admin_slot = ctk.CTkFrame(c, fg_color="transparent", height=0)
        self.admin_slot.pack(fill="x")
        if admin_allowed():
            self.add_admin_switch(cfg.get("admin_mode", False))
        self.save_lbl = self.hint(c, f"Всё, что вы вводите, сохраняется автоматически в папку:\n{DATA_DIR}")
        ctk.CTkButton(c, text="Открыть папку с настройками", height=30, corner_radius=8, fg_color=FIELD,
                      hover_color=FIELD_HOVER, font=self.f_small, text_color=TEXT,
                      command=lambda: open_folder(DATA_DIR)).pack(fill="x", padx=14, pady=(6, 14))

        c = self.card("Версия")
        c = self.card("Обновления")
        self.update_owner_hint = self.hint(
            c, "Автообновлениями для всех пользователей управляет владелец программы."
        )
        self.update_owner_slot = ctk.CTkFrame(c, fg_color="transparent")
        self.update_owner_slot.pack(fill="x", padx=0, pady=(0, 2))
        self.update_owner_sw = None
        self.update_owner_status = self.hint(
            c, "Переключатель владельца скрыт. Семь раз нажмите на строку версии для входа."
        )
        self.ver_lbl = self.hint(c, f"Voice {APP_VERSION} · проверка при запуске")
        self.ver_lbl.bind("<Button-1>", lambda _e: self.unlock_click())
        self.after(600, self.check_update_owner_access)

    def build_admin(self, tab):
        a = self.cfg_admin
        self.admin_built = True
        self.adm_body = ctk.CTkScrollableFrame(tab, fg_color="transparent")
        self.adm_body.pack(fill="both", expand=True)
        parent = self.adm_body

        c = self.card("Сервер", parent)
        self.srv_status = ctk.CTkLabel(c, text="● Остановлен", font=self.f_text, text_color=MUTED, anchor="w")
        self.srv_status.pack(anchor="w", padx=16, pady=(0, 4))
        row = ctk.CTkFrame(c, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=4)
        row.grid_columnconfigure(1, weight=1)
        self.srv_port_e = ctk.CTkEntry(row, width=84, height=36, corner_radius=10, fg_color=FIELD,
                                       border_width=0, font=self.f_text, placeholder_text="Порт")
        self.srv_port_e.grid(row=0, column=0, padx=(0, 6))
        self.srv_port_e.insert(0, str(a.get("port", 40000)))
        self.srv_pass_e = ctk.CTkEntry(row, height=36, corner_radius=10, fg_color=FIELD, border_width=0,
                                       font=self.f_text, placeholder_text="Пароль сервера")
        self.srv_pass_e.grid(row=0, column=1, sticky="ew")
        self.srv_pass_e.insert(0, a.get("password", ""))
        for w in (self.srv_port_e, self.srv_pass_e):
            w.bind("<KeyRelease>", lambda _e: self.admin_fields_changed())
        self.srv_auto_sw = self.switch(c, "Запускать сервер вместе с программой", a.get("autostart", False),
                                       self.schedule_save)
        self.srv_lock_sw = self.switch(c, "Закрыть вход новым участникам", a.get("locked", False),
                                       self.admin_lock)
        brow = ctk.CTkFrame(c, fg_color="transparent")
        brow.pack(fill="x", padx=10, pady=(4, 6))
        brow.grid_columnconfigure((0, 1), weight=1, uniform="x")
        self.srv_btn = ctk.CTkButton(brow, text="Запустить сервер", height=38, corner_radius=10,
                                     fg_color=ACCENT, hover_color=ACCENT_HOVER, font=self.f_head,
                                     command=self.admin_toggle)
        self.srv_btn.grid(row=0, column=0, padx=4, sticky="ew")
        ctk.CTkButton(brow, text="Подключить меня", height=38, corner_radius=10, fg_color=FIELD,
                      hover_color=FIELD_HOVER, font=self.f_head, text_color=TEXT,
                      command=self.admin_connect_me).grid(row=0, column=1, padx=4, sticky="ew")
        self.addr_lbl = self.hint(c, "")
        self.srv_msg = self.hint(c, "")
        row2 = ctk.CTkFrame(c, fg_color="transparent")
        row2.pack(fill="x", padx=10, pady=(4, 12))
        row2.grid_columnconfigure((0, 1), weight=1, uniform="y")
        ctk.CTkButton(row2, text="Показать адреса", height=30, corner_radius=8, fg_color=FIELD,
                      hover_color=FIELD_HOVER, font=self.f_small, text_color=TEXT,
                      command=self.admin_refresh_addresses).grid(row=0, column=0, padx=4, sticky="ew")
        ctk.CTkButton(row2, text="Узнать внешний IP", height=30, corner_radius=8, fg_color=FIELD,
                      hover_color=FIELD_HOVER, font=self.f_small, text_color=TEXT,
                      command=self.admin_external_ip).grid(row=0, column=1, padx=4, sticky="ew")

        c = self.card("Участники", parent)
        self.adm_people = ctk.CTkFrame(c, fg_color="transparent")
        self.adm_people.pack(fill="x", padx=12, pady=(0, 10))

        c = self.card("Сообщение от сервера", parent)
        row = ctk.CTkFrame(c, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=(0, 12))
        row.grid_columnconfigure(0, weight=1)
        self.ann_e = ctk.CTkEntry(row, height=36, corner_radius=10, fg_color=FIELD, border_width=0,
                                  font=self.f_text, placeholder_text="Объявление для всех в чате")
        self.ann_e.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.ann_e.bind("<Return>", lambda _e: self.admin_announce())
        ctk.CTkButton(row, text="Отправить", width=96, height=36, corner_radius=10, fg_color=ACCENT,
                      hover_color=ACCENT_HOVER, font=self.f_head, command=self.admin_announce).grid(row=0, column=1)

        c = self.card("Чёрный список", parent)
        self.ban_box = ctk.CTkFrame(c, fg_color="transparent")
        self.ban_box.pack(fill="x", padx=12, pady=(0, 10))

        c = self.card("Журнал", parent)
        self.log_box = ctk.CTkTextbox(c, height=170, fg_color=FIELD, corner_radius=10, font=self.f_small,
                                      text_color=TEXT, wrap="word", border_width=0)
        self.log_box.pack(fill="x", padx=12, pady=(0, 6))
        self.log_box.tag_config("time", foreground=MUTED)
        self.log_box.configure(state="disabled")
        ctk.CTkButton(c, text="Очистить журнал", height=30, corner_radius=8, fg_color=FIELD,
                      hover_color=FIELD_HOVER, font=self.f_small, text_color=TEXT,
                      command=self.admin_clear_log).pack(fill="x", padx=14, pady=(0, 12))
        self._adm_key = None
        self._adm_ban_key = None
        self.admin_refresh_addresses()

    # ---------------------------------------------------------------- помощники интерфейса
    def big_button(self, parent, text, command, col, accent=False):
        b = ctk.CTkButton(parent, text=text, height=44, corner_radius=12, font=self.f_head,
                          fg_color=ACCENT if accent else FIELD,
                          hover_color=ACCENT_HOVER if accent else FIELD_HOVER,
                          text_color=TEXT, command=command)
        b.grid(row=0, column=col, padx=4, sticky="ew")
        return b

    def card(self, title, parent=None):
        frame = ctk.CTkFrame(parent or self.body, fg_color=CARD, corner_radius=14)
        frame.pack(fill="x", padx=2, pady=6)
        ctk.CTkLabel(frame, text=title, font=self.f_head, text_color=TEXT).pack(
            anchor="w", padx=16, pady=(12, 6))
        return frame

    def entry(self, parent, placeholder, value, show=None):
        e = ctk.CTkEntry(parent, placeholder_text=placeholder, height=36, corner_radius=10,
                         fg_color=FIELD, border_width=0, font=self.f_text, show=show)
        e.pack(fill="x", padx=14, pady=4)
        if value:
            e.insert(0, value)
        e.bind("<KeyRelease>", lambda _ev: self.schedule_save())
        return e

    def hint(self, parent, text):
        lbl = ctk.CTkLabel(parent, text=text, font=self.f_small, text_color=MUTED,
                           wraplength=360, justify="left", anchor="w")
        lbl.pack(anchor="w", padx=16, pady=(2, 0))
        return lbl

    def slider(self, parent, lo, hi, steps, command):
        s = ctk.CTkSlider(parent, from_=lo, to=hi, number_of_steps=steps, command=command,
                          progress_color=ACCENT, button_color=ACCENT, button_hover_color=ACCENT_HOVER)
        s.pack(fill="x", padx=14, pady=(2, 2))
        return s

    def switch(self, parent, text, value, command):
        sw = ctk.CTkSwitch(parent, text=text, font=self.f_text, progress_color=ACCENT, command=command)
        if value:
            sw.select()
        sw.pack(anchor="w", padx=16, pady=6)
        return sw

    def small_button(self, parent, text, command, col, danger=False):
        b = ctk.CTkButton(parent, text=text, height=28, corner_radius=8, font=self.f_small, text_color=TEXT,
                          fg_color=RED if danger else FIELD_HOVER,
                          hover_color=RED_HOVER if danger else GRAY, command=command)
        b.grid(row=0, column=col, padx=3, sticky="ew")
        return b

    def menu(self, parent, label, values, var):
        ctk.CTkLabel(parent, text=label, font=self.f_small, text_color=MUTED).pack(
            anchor="w", padx=16, pady=(4, 0))
        m = ctk.CTkOptionMenu(parent, values=values, variable=var, height=32, corner_radius=10,
                              fg_color=FIELD, button_color=FIELD, button_hover_color=FIELD_HOVER,
                              dropdown_fg_color=FIELD, font=self.f_text, dynamic_resizing=False)
        m.pack(fill="x", padx=14, pady=(2, 2))
        return m

    # ---------------------------------------------------------------- события настроек
    def on_tab(self):
        if self.tabs.get() == "Чат" and not self.background():
            if self._first_unread_id is not None:
                self.after(80, self.jump_to_unread)
            else:
                self.unread = 0

    def on_profile(self, *_):
        p = PROFILES[self.profile_var.get()]
        self.profile_lbl.configure(
            text=f"≈ {wire_kbps(p):.0f} кбит/с, пока вы говорите (в тишине почти 0). "
                 f"Каждый выбирает качество своего голоса.")
        self.schedule_save()

    def on_jitter(self, v):
        self.engine.jitter_ms = int(v)
        self.jit_lbl.configure(
            text=f"Защита от рывков: {int(v)} мс. Если звук заикается, увеличьте (вырастет задержка).")
        self.schedule_save()

    def on_thr(self, v):
        self.engine.threshold = float(v)
        self.schedule_save()

    def on_ns(self, v):
        if _RN["lib"] is None:
            self.ns_lbl.configure(
                text="Шумоподавление недоступно: выполните  pip install pyrnnoise --no-deps  "
                     f"({_RN['err']})", text_color=YELLOW)
            return
        self.engine.ns_amount = float(v)
        label = "выключено" if v < 0.01 else f"{int(round(v * 100))}%"
        self.ns_lbl.configure(
            text=f"Шумоподавление (клавиши, вентилятор, фон): {label}", text_color=MUTED)
        self.schedule_save()

    def on_fx(self):
        self.engine.fx_enabled = bool(self.fx_sw.get())
        self.schedule_save()

    def on_fxvol(self, v):
        self.engine.fx_volume = float(v)
        self.fxvol_lbl.configure(text=f"Громкость звуков: {int(round(float(v) * 100))}%")
        self.schedule_save()

    def test_notify(self):
        e = self.engine
        if e.running:
            e.play_fx("join")
        else:
            try:  # без подключения звуковой поток закрыт, играем напрямую
                sd.play((fx_wave("join").astype(np.float32) * e.fx_volume).astype(np.int16), FS)
            except Exception:  # noqa: BLE001
                pass
        self.notify("Проверка", "Так выглядят уведомления", GREEN, None, force=True)

    def add_admin_switch(self, value):
        if self.admin_sw is not None:
            return
        self.admin_sw = self.switch(self.admin_slot, "Режим администратора", value, self.on_admin_mode)
        self.hint(self.admin_slot, "Добавляет вкладку «Админ»: свой сервер прямо в программе, управление "
                                   "участниками, объявления, чёрный список и журнал.")

    def check_update_owner_access(self):
        """Показывает управление только после проверки токена GitHub владельца."""
        token = load_update_owner_token()
        if not token:
            return

        def worker():
            try:
                if not verify_update_owner_token(token):
                    raise PermissionError("Токен принадлежит не владельцу репозитория")
                policy = read_update_policy()
                self.after(0, lambda: self.show_update_owner_control(token, policy))
            except Exception as ex:
                log_note("Проверка владельца автообновлений: " + str(ex))
                try:
                    self.after(0, lambda: self.update_owner_hint.configure(
                        text="Не удалось подтвердить владельца GitHub. Управление скрыто."
                    ))
                except Exception:
                    pass

        threading.Thread(target=worker, daemon=True, name="VoiceOwnerCheck").start()

    def setup_update_owner(self):
        prompt = (
            "Введите GitHub Fine-grained token для аккаунта Armen1322. "
            "Токену нужны права Contents: Read and write только для репозитория "
            "Armen1322/voice-v-1.2.0. Токен хранится в Windows DPAPI."
        )
        token = ctk.CTkInputDialog(text=prompt, title="Вход владельца обновлений").get_input()
        token = (token or "").strip()
        if not token:
            return
        self.update_owner_hint.configure(text="Проверяю GitHub-аккаунт…")

        def worker():
            try:
                if not verify_update_owner_token(token):
                    raise PermissionError("GitHub подтвердил другой аккаунт. Нужен Armen1322.")
                save_update_owner_token(token)
                policy = read_update_policy()
                self.after(0, lambda: self.show_update_owner_control(token, policy))
            except Exception as ex:
                message = str(ex)
                try:
                    self.after(0, lambda: self.update_owner_hint.configure(
                        text="Вход не выполнен: " + message
                    ))
                except Exception:
                    pass
                log_note("Вход владельца автообновлений: " + message)

        threading.Thread(target=worker, daemon=True, name="VoiceOwnerLogin").start()

    def show_update_owner_control(self, token, policy):
        self._update_owner_token = token
        self.update_owner_hint.configure(
            text=f"Владелец подтверждён: @{OWNER_LOGIN}. Переключатель управляет всеми пользователями."
        )
        if self.update_owner_sw is None:
            self.update_owner_sw = self.switch(
                self.update_owner_slot,
                "Разрешить автообновления всем пользователям",
                bool(policy.get("enabled", False)),
                self.on_update_policy_change,
            )
        elif policy.get("enabled", False):
            self.update_owner_sw.select()
        else:
            self.update_owner_sw.deselect()
        state = "разрешены" if policy.get("enabled", False) else "запрещены"
        self.update_owner_status.configure(
            text=f"Сейчас автообновления {state}. Изменение действует при следующей проверке."
        )

    def on_update_policy_change(self):
        if self.update_owner_sw is None or not getattr(self, "_update_owner_token", None):
            return
        enabled = bool(self.update_owner_sw.get())
        self.update_owner_sw.configure(state="disabled")
        self.update_owner_status.configure(text="Сохраняю общее разрешение на GitHub…")

        def worker():
            try:
                policy = write_update_policy(self._update_owner_token, enabled)
                error = None
            except Exception as ex:
                policy = {"enabled": not enabled}
                error = str(ex)

            def finish():
                if error:
                    if policy["enabled"]:
                        self.update_owner_sw.select()
                    else:
                        self.update_owner_sw.deselect()
                    self.update_owner_status.configure(
                        text="Не удалось сохранить настройку: " + error
                    )
                else:
                    state = "разрешены" if enabled else "запрещены"
                    self.update_owner_status.configure(
                        text=f"Готово. Автообновления {state} для всех пользователей."
                    )
                self.update_owner_sw.configure(state="normal")

            try:
                self.after(0, finish)
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True, name="VoicePolicyWrite").start()

    def unlock_click(self):
        """Семь быстрых нажатий открывают локальный режим администратора и вход владельца обновлений."""
        now = time.time()
        self._unlock_clicks = [t for t in self._unlock_clicks if now - t < 4] + [now]
        if len(self._unlock_clicks) >= 7:
            self._unlock_clicks = []
            if self.admin_sw is None and grant_admin():
                self.add_admin_switch(False)
                self.notify("Администратор", "Режим администратора разблокирован.", GREEN, None, force=True)
            if not getattr(self, "_update_owner_token", None):
                self.setup_update_owner()

    def refresh_vpn_label(self):
        if self.vpn_path and os.path.exists(self.vpn_path):
            self.vpn_lbl.configure(text=f"Radmin VPN: {self.vpn_path}", text_color=MUTED)
        else:
            self.vpn_lbl.configure(
                text="Radmin VPN не найден. Укажите файл RvRvpnGui.exe кнопкой ниже или выключите переключатель.",
                text_color=YELLOW)

    def pick_vpn(self):
        try:
            from tkinter import filedialog
            path = filedialog.askopenfilename(title="Выберите программу VPN (Radmin VPN)",
                                              filetypes=[("Программы", "*.exe *.lnk"), ("Все файлы", "*.*")])
        except Exception:  # noqa: BLE001
            return
        if path:
            self.vpn_path = path
            self.refresh_vpn_label()
            self.schedule_save()

    def on_admin_mode(self):
        self.set_admin_mode(bool(self.admin_sw.get()))
        self.schedule_save()

    def set_admin_mode(self, on):
        if on and not self.admin_built:
            self.admin_mode = True
            self.build_admin(self.tabs.add("Админ"))
            self.tabs.set("Админ")
        elif not on and self.admin_built:
            self.admin_mode = False
            self.cfg_admin = self.admin_settings()
            if self.server is not None:
                self.server.stop()
                self.server = None
            self.admin_built = False
            self.tabs.delete("Админ")
            for name in ("srv_port_e", "srv_pass_e", "srv_auto_sw", "srv_lock_sw"):
                setattr(self, name, None)

    # ---------------------------------------------------------------- подключение
    def on_mute(self):
        e = self.engine
        e.muted = not e.muted
        self.refresh_buttons()

    def on_deaf(self):
        e = self.engine
        e.deaf = not e.deaf
        self.refresh_buttons()

    def refresh_buttons(self):
        e = self.engine
        self.mic_btn.configure(text="Микр. выкл" if e.muted else "Микрофон",
                               fg_color=RED if e.muted else FIELD,
                               hover_color=RED_HOVER if e.muted else FIELD_HOVER)
        self.deaf_btn.configure(text="Звук выкл" if e.deaf else "Звук",
                                fg_color=RED if e.deaf else FIELD,
                                hover_color=RED_HOVER if e.deaf else FIELD_HOVER)

    def set_gain(self, name, v):
        self.engine.peer_gain[name] = float(v)
        self.schedule_save()

    def toggle_peer(self, name):
        e = self.engine
        if name in e.peer_muted:
            e.peer_muted.discard(name)
        else:
            e.peer_muted.add(name)
        self.schedule_save()

    def lock_inputs(self, locked):
        state = "disabled" if locked else "normal"
        for w in (self.name_e, self.server_e, self.pass_e):
            w.configure(state=state)
        self.profile_btn.configure(state=state)
        self.mic_menu.configure(state=state)
        self.spk_menu.configure(state=state)

    def toggle(self):
        if self.engine.running:
            self.disconnect()
        else:
            self.connect()

    def disconnect(self):
        self.engine.stop()
        self.lock_inputs(False)
        self.conn_btn.configure(text="Подключиться", fg_color=ACCENT, hover_color=ACCENT_HOVER)

    def connect(self):
        e = self.engine
        host, _, port = self.server_e.get().strip().partition(":")
        try:
            port = int(port or 40000)
        except ValueError:
            e.status = "Порт должен быть числом"
            self.tabs.set("Настройки")
            return
        if not host:
            e.status = "Введите адрес сервера"
            self.tabs.set("Настройки")
            return
        names_in, names_out = self.mic_menu.cget("values"), self.spk_menu.cget("values")
        mic = self.in_ids[names_in.index(self.mic_var.get())]
        spk = self.out_ids[names_out.index(self.spk_var.get())]
        name = self.name_e.get().strip() or "Игрок"
        self.save_settings()
        self.chat_clear()
        if e.start(host, port, name, self.pass_e.get(), PROFILES[self.profile_var.get()], mic, spk):
            self.lock_inputs(True)
            self.conn_btn.configure(text="Отключиться", fg_color=FIELD, hover_color=FIELD_HOVER)

    def autoconnect(self):
        if self.engine.running:
            return
        if self.server is not None and self.server.running and not self.server_e.get().strip():
            self.fill_local_server()
        if self.server_e.get().strip():
            self.connect()

    def fill_local_server(self):
        for w, text in ((self.server_e, f"127.0.0.1:{self.server.port}"),
                        (self.pass_e, self.srv_pass_e.get() if self.srv_pass_e else "")):
            w.configure(state="normal")
            w.delete(0, "end")
            w.insert(0, text)

    # ---------------------------------------------------------------- сохранение
    def admin_settings(self):
        if self.admin_built and self.srv_port_e is not None:
            try:
                port = int(self.srv_port_e.get())
            except ValueError:
                port = self.cfg_admin.get("port", 40000)
            return dict(port=port, password=self.srv_pass_e.get(), autostart=bool(self.srv_auto_sw.get()),
                        locked=bool(self.srv_lock_sw.get()))
        return self.cfg_admin

    def schedule_save(self):
        """Сохраняем через 0,8 с после последнего изменения (не на каждую букву)."""
        if not self._ready:
            return
        if self._save_job is not None:
            self.after_cancel(self._save_job)
        self._save_job = self.after(800, self.save_settings)

    def collect_settings(self):
        e = self.engine
        return dict(name=self.name_e.get(), server=self.server_e.get(), password=self.pass_e.get(),
                    profile=self.profile_var.get(), mic=self.mic_var.get(), spk=self.spk_var.get(),
                    threshold=round(float(self.thr_s.get()), 3), jitter=int(self.jit_s.get()),
                    noise=round(float(self.ns_s.get()), 3), gains=dict(e.peer_gain),
                    muted=sorted(e.peer_muted), fx=bool(self.fx_sw.get()),
                    fx_volume=round(float(self.fxvol_s.get()), 3), toasts=bool(self.toast_sw.get()),
                    auto_connect=bool(self.auto_sw.get()), vpn=bool(self.vpn_sw.get()),
                    vpn_path=self.vpn_path, chat_bg=self.chat_bg_path,
                    chat_memory_mode=self.chat_memory_var.get(),
                    admin_mode=self.admin_built, admin=dict(self.admin_settings()))

    def save_settings(self):
        self._save_job = None
        snap = self.collect_settings()
        cfg = dict(snap, size=f"{self.winfo_width()}x{self.winfo_height()}")
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            tmp = SETTINGS_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=1)
            os.replace(tmp, SETTINGS_FILE)  # файл не повредится, даже если выключат свет
            self._last_snap = snap
            self.save_msg = "Сохранено в " + time.strftime("%H:%M:%S")
        except OSError as ex:
            self.save_msg = f"Не удалось сохранить настройки: {ex}"
            log_note(self.save_msg)

    def close(self):
        self.save_settings()
        if self.server is not None:
            self.server.stop()
        self.engine.stop()
        self.destroy()

    # ---------------------------------------------------------------- чат
    def chat_clear(self):
        self.chat_canvas.delete("all")
        self._chat_file_meta = {}
        self._chat_select = None
        self._clear_chat_selection_marks()
        self._chat_image_photos.clear()
        self._chat_image_paths.clear()
        self._chat_rendered_messages.clear()
        self._chat_image_loading.clear()
        self.chat_bg_items = []
        self._chat_y = 14
        self._draw_chat_background()
        self.chat_canvas.configure(scrollregion=(0, 0, self.chat_canvas.winfo_width(), self._chat_y))

    def chat_add(self, m):
        canvas = self.chat_canvas
        if m.get("id") is not None and int(m["id"]) in self._chat_hidden_ids:
            return
        self._chat_rendered_messages.append(dict(m))
        if len(self._chat_rendered_messages) > self.chat_ui_max_messages:
            self._chat_rendered_messages = self._chat_rendered_messages[-self.chat_ui_max_messages:]
            self._rebuild_chat_view()
            return
        at_bottom = canvas.yview()[1] > 0.98
        stamp = fmt_clock(m["t"]) + "  "
        if self._first_unread_id is not None and m.get("id") == self._first_unread_id:
            marker = canvas.create_text(14, self._chat_y, text="────────  НОВЫЕ СООБЩЕНИЯ  ────────",
                                        anchor="nw", fill=YELLOW, font=("Segoe UI", 10, "bold"))
            marker_box = canvas.bbox(marker)
            self._chat_y = (marker_box[3] if marker_box else self._chat_y + 20) + 10
            self._chat_unread_marker = marker
        tags = ()
        if m["kind"] == KIND_SYSTEM:
            message = stamp + m["text"]
            color = MUTED
        elif m["kind"] == KIND_ANNOUNCE:
            message = stamp + "Объявление: " + m["text"]
            color = YELLOW
        elif m["kind"] == KIND_DELETED:
            message = stamp + m.get("name", "") + ": Сообщение удалено"
            color = MUTED
        elif m["kind"] == KIND_FILE:
            try:
                meta = json.loads(m["text"])
                file_id = str(meta["id"])
                meta["_message_id"] = m.get("id")
                meta["_mine"] = bool(m.get("mine"))
                self._chat_file_meta[file_id] = meta
                size = int(meta.get("size", 0))
                if size >= 1024 * 1024:
                    size_text = f"{size / (1024 * 1024):.1f} МБ"
                else:
                    size_text = f"{max(1, size // 1024)} КБ"
                mime = str(meta.get("mime", ""))
                is_image = mime.startswith("image/")
                icon = "🖼" if is_image else ("🎬" if mime.startswith("video/") else "📎")
                message = f"{stamp}{m['name']}: {icon} {meta.get('name', 'Файл')} · {size_text}"
                if is_image:
                    message += " · загружаю изображение…"
                else:
                    message += " · нажмите, чтобы сохранить"
                color = ACCENT
                tags = (f"attachment_{file_id}",)
            except Exception:
                message = stamp + "Вложение (не удалось прочитать описание)"
                color = YELLOW
        else:
            message = stamp + m["name"] + ": " + m["text"]
            color = ACCENT if m.get("mine") else AVATARS[m["sid"] % len(AVATARS)]
        width = max(260, canvas.winfo_width() - 30)
        message_tags = tuple(tags) + ((f"message_{m['id']}",) if m.get("id") is not None else ())
        item = canvas.create_text(14, self._chat_y, text=message, anchor="nw",
                                  width=width, fill=color, font=("Segoe UI", 11), tags=message_tags)
        if m.get("id") is not None:
            canvas.tag_bind(f"message_{m['id']}", "<Button-3>",
                            lambda event, msg=dict(m): self._chat_message_menu(event, msg))
        if m["kind"] == KIND_FILE and tags:
            file_id = tags[0].replace("attachment_", "")
            canvas.tag_bind(tags[0], "<Button-1>",
                            lambda _e, fid=file_id: self.download_attachment(self._chat_file_meta.get(fid, {})))
            canvas.tag_bind(tags[0], "<Enter>", lambda _e: canvas.configure(cursor="hand2"))
            canvas.tag_bind(tags[0], "<Leave>", lambda _e: canvas.configure(cursor=""))
        canvas.update_idletasks()
        bounds = canvas.bbox(item)
        bottom = bounds[3] if bounds else self._chat_y + 24
        if m["kind"] == KIND_FILE and tags:
            file_id = tags[0].replace("attachment_", "")
            meta = self._chat_file_meta.get(file_id, {})
            if str(meta.get("mime", "")).startswith("image/"):
                cached = self._chat_image_paths.get(file_id)
                if cached and os.path.isfile(cached):
                    bottom = self._draw_chat_image(file_id, cached, bottom + 6)
                else:
                    self._queue_chat_image_download(file_id, meta)
                    # Если файл уже был в кеше с прошлого запуска, сразу
                    # вставляем миниатюру в правильное место под сообщением.
                    cached = self._chat_image_paths.get(file_id)
                    if cached and os.path.isfile(cached):
                        bottom = self._draw_chat_image(file_id, cached, bottom + 6)
        self._chat_y = bottom + 12
        canvas.configure(scrollregion=(0, 0, max(width + 28, canvas.winfo_width()), self._chat_y))
        if at_bottom:
            canvas.yview_moveto(1.0)

    def _queue_chat_image_download(self, file_id, meta):
        if file_id in self._chat_image_loading:
            return
        self._chat_image_loading.add(file_id)
        name = os.path.basename(str(meta.get("name", "image")))
        ext = os.path.splitext(name)[1] or ".img"
        destination = os.path.join(self.chat_attachment_dir, file_id + ext)
        if os.path.isfile(destination):
            self._chat_image_loading.discard(file_id)
            self._chat_image_paths[file_id] = destination
            return
        def worker():
            ok, _message = self.engine.download_attachment(meta, destination)
            def finish():
                self._chat_image_loading.discard(file_id)
                if ok and os.path.isfile(destination):
                    self._chat_image_paths[file_id] = destination
                    self._rebuild_chat_view()
                else:
                    self.chat_local("Не удалось загрузить предпросмотр изображения")
            try:
                self.after(0, finish)
            except tk.TclError:
                pass
        threading.Thread(target=worker, daemon=True).start()

    def _draw_chat_image(self, file_id, path, y):
        try:
            with Image.open(path) as source:
                image = source.convert("RGB")
                image.thumbnail(self.chat_thumbnail_size, Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(image)
            x = 18
            item = self.chat_canvas.create_image(x, y, image=photo, anchor="nw",
                                                 tags=(f"chat_image_{file_id}",))
            self._chat_image_photos[file_id] = photo
            self._chat_image_paths[file_id] = path
            self.chat_canvas.tag_bind(f"chat_image_{file_id}", "<Button-1>",
                lambda _e, fid=file_id: self._open_chat_image(fid))
            self.chat_canvas.tag_bind(f"chat_image_{file_id}", "<Button-3>",
                lambda e, fid=file_id: self._chat_image_menu(e, fid))
            self.chat_canvas.tag_bind(f"chat_image_{file_id}", "<Enter>",
                lambda _e: self.chat_canvas.configure(cursor="hand2"))
            self.chat_canvas.tag_bind(f"chat_image_{file_id}", "<Leave>",
                lambda _e: self.chat_canvas.configure(cursor=""))
            box = self.chat_canvas.bbox(item)
            return box[3] if box else y + 180
        except Exception as ex:
            log_note(f"Не удалось показать изображение в чате: {ex}")
            return y

    def _rebuild_chat_view(self):
        # Запоминаем конкретное сообщение у верхнего края окна, а не долю
        # прокрутки. Доля меняется при удалении сообщения/изображения и
        # поэтому визуально сдвигала чат даже при сохранении old_fraction.
        canvas = self.chat_canvas
        messages = list(self._chat_rendered_messages)
        old_view = canvas.yview()
        at_bottom = bool(old_view and old_view[1] >= 0.985)
        top_y = canvas.canvasy(0)
        anchor_id = None
        anchor_offset = 0
        anchor_candidates = []
        for message in messages:
            mid = message.get("id")
            if mid is None:
                continue
            box = canvas.bbox(f"message_{mid}")
            if box and box[3] >= top_y:
                anchor_candidates.append((int(mid), top_y - box[1]))
        if anchor_candidates:
            anchor_id, anchor_offset = anchor_candidates[0]

        retained_file_ids = set()
        for message in messages:
            if message.get("kind") == KIND_FILE:
                try:
                    file_meta = json.loads(message.get("text", ""))
                    if isinstance(file_meta, dict) and file_meta.get("id") is not None:
                        retained_file_ids.add(str(file_meta["id"]))
                except (ValueError, TypeError, AttributeError):
                    pass
        cached_paths = {
            file_id: path for file_id, path in self._chat_image_paths.items()
            if file_id in retained_file_ids
        }
        self.chat_clear()
        self._chat_image_paths.update(cached_paths)
        for message in messages:
            self.chat_add(message)
        canvas.update_idletasks()
        if at_bottom:
            canvas.yview_moveto(1.0)
            return

        # Если якорное сообщение удалили, берём следующее сохранившееся,
        # затем предыдущее. Так удаление не заставляет экран прыгать.
        offsets = {mid: offset for mid, offset in anchor_candidates}
        ordered_ids = [mid for mid, _offset in anchor_candidates]
        if anchor_id is not None:
            start = ordered_ids.index(anchor_id)
            ordered_ids = ordered_ids[start:] + list(reversed(ordered_ids[:start]))
        target_box = None
        target_offset = 0
        for mid in ordered_ids:
            target_box = canvas.bbox(f"message_{mid}")
            if target_box:
                target_offset = offsets.get(mid, 0)
                break
        if target_box:
            region = canvas.cget("scrollregion").split()
            total_height = float(region[3]) if len(region) == 4 else float(self._chat_y)
            # yview_moveto принимает долю прокручиваемой области, то есть
            # высоту содержимого минус высоту видимой части Canvas.
            viewport_height = max(1, canvas.winfo_height())
            scrollable_height = max(1.0, total_height - viewport_height)
            desired_top = max(0.0, target_box[1] + target_offset)
            canvas.yview_moveto(min(1.0, desired_top / scrollable_height))
        else:
            canvas.yview_moveto(0.0)

    def _open_chat_image(self, file_id):
        path = self._chat_image_paths.get(file_id)
        if not path or not os.path.isfile(path):
            return
        win = ctk.CTkToplevel(self)
        win.title("Просмотр изображения")
        win.geometry("820x640")
        win.transient(self)
        try:
            with Image.open(path) as source:
                image = source.convert("RGB")
                image.thumbnail((780, 530), Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(image)
            label = ctk.CTkLabel(win, text="", image=photo)
            label.image = photo
            label.pack(fill="both", expand=True, padx=12, pady=12)
            ctk.CTkButton(win, text="Сохранить изображение…", command=lambda: self._save_chat_image(file_id)).pack(pady=(0, 12))
        except Exception as ex:
            win.destroy()
            self.chat_local(f"Не удалось открыть изображение: {ex}")

    def _chat_image_menu(self, event, file_id):
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="Открыть", command=lambda: self._open_chat_image(file_id))
        menu.add_command(label="Сохранить как…", command=lambda: self._save_chat_image(file_id))
        meta = self._chat_file_meta.get(file_id, {})
        message_id = meta.get("_message_id")
        if message_id is not None:
            message = next((m for m in self._chat_rendered_messages
                            if int(m.get("id", -1)) == int(message_id)), None)
            if message is not None:
                menu.add_command(label="Копировать", command=lambda msg=dict(message): self._copy_chat_message(msg))
            menu.add_separator()
            menu.add_command(label="Удалить у себя", command=lambda: self._hide_chat_message(message_id))
            if meta.get("_mine"):
                menu.add_command(label="Удалить у всех", command=lambda: self._delete_chat_for_all(message_id))
        menu.tk_popup(event.x_root, event.y_root)
        menu.grab_release()

    def _save_chat_image(self, file_id):
        from tkinter import filedialog
        path = self._chat_image_paths.get(file_id)
        if not path or not os.path.isfile(path):
            return
        meta = self._chat_file_meta.get(file_id, {})
        name = os.path.basename(str(meta.get("name", "image")))
        destination = filedialog.asksaveasfilename(title="Сохранить изображение", initialfile=name)
        if destination:
            try:
                shutil.copy2(path, destination)
                self.chat_local("Изображение сохранено: " + destination)
            except OSError as ex:
                self.chat_local(f"Не удалось сохранить изображение: {ex}")

    def _copy_chat_message(self, message):
        """Копирует содержимое сообщения в системный буфер обмена."""
        try:
            kind = message.get("kind")
            if kind == KIND_FILE:
                meta = json.loads(message.get("text", "{}"))
                value = str(meta.get("name", "Вложение"))
            elif kind == KIND_DELETED:
                value = "Сообщение удалено"
            else:
                value = str(message.get("text", ""))
            if not value:
                return
            self.clipboard_clear()
            self.clipboard_append(value)
            self.update()
            self.chat_local("Текст сообщения скопирован")
        except Exception as ex:
            self.chat_local("Не удалось скопировать сообщение: " + str(ex))

    def _chat_message_menu(self, event, message):
        mid = message.get("id")
        if mid is None:
            return
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="Копировать", command=lambda msg=dict(message): self._copy_chat_message(msg))
        menu.add_separator()
        menu.add_command(label="Удалить у себя", command=lambda: self._hide_chat_message(mid))
        if message.get("mine") and message.get("kind") in (KIND_USER, KIND_FILE):
            menu.add_command(label="Удалить у всех", command=lambda: self._delete_chat_for_all(mid))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _save_hidden_chat_ids(self):
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            tmp = self._chat_hidden_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(sorted(self._chat_hidden_ids), f)
            os.replace(tmp, self._chat_hidden_file)
        except OSError as ex:
            log_note("Не удалось сохранить скрытые сообщения: " + str(ex))

    def _hide_chat_message(self, message_id):
        self._chat_hidden_ids.add(int(message_id))
        self._save_hidden_chat_ids()
        self._chat_rendered_messages = [m for m in self._chat_rendered_messages
                                         if int(m.get("id", -1)) != int(message_id)]
        self._rebuild_chat_view()

    def _delete_chat_for_all(self, message_id):
        if not self.engine.delete_chat_message(message_id):
            self.chat_local("Не удалось отправить запрос на удаление. Проверьте подключение.")

    def _apply_chat_deleted(self, message_id):
        for message in self._chat_rendered_messages:
            if int(message.get("id", -1)) == int(message_id):
                message["kind"] = KIND_DELETED
                message["text"] = "Сообщение удалено"
                message["mine"] = False
                break
        self._rebuild_chat_view()

    def chat_scroll_bottom(self):
        self.chat_canvas.update_idletasks()
        self.chat_canvas.yview_moveto(1.0)

    def jump_to_unread(self):
        if self._first_unread_id is None:
            self.chat_scroll_bottom()
            return
        tag = f"message_{self._first_unread_id}"
        boxes = self.chat_canvas.bbox(tag)
        if boxes:
            self.chat_canvas.yview_moveto(max(0.0, boxes[1] / max(1, self._chat_y)))
        else:
            self.chat_scroll_bottom()
        self.unread = 0
        self._first_unread_id = None
        self.chat_unread_jump_btn.configure(text="Новые сообщения")

    def chat_local(self, text):
        self.chat_add(dict(t=time.time(), kind=KIND_SYSTEM, text=text, sid=0, name=""))

    def send_reaction(self, emoji):
        if not self.engine.send_chat(emoji):
            self.chat_local("Сначала подключитесь к серверу")

    def send_chat(self):
        text = self.chat_e.get().strip()
        if not text:
            return
        if not self.engine.connected:
            self.chat_local("Подключитесь к серверу, чтобы писать в чат")
            return
        if self.engine.send_chat(text):
            self.chat_e.delete(0, "end")

    # ---------------------------------------------------------------- уведомления
    def background(self):
        try:
            return self.state() == "iconic" or self.focus_displayof() is None
        except Exception:  # noqa: BLE001
            return False

    def show_tab(self, tab):
        try:
            self.deiconify()
            self.lift()
            if tab:
                self.tabs.set(tab)
        except Exception:  # noqa: BLE001
            pass

    def notify(self, title, text, accent, tab, force=False):
        if not self.toast_sw.get():
            return
        if not force and not self.background():
            return
        self.toasts = [t for t in self.toasts if not t.closed]
        if len(self.toasts) >= 4:
            return
        used = {t.slot for t in self.toasts}
        slot = next(i for i in range(5) if i not in used)
        self.toasts.append(Toast(self, title, text, accent, slot, on_click=lambda: self.show_tab(tab)))

    def handle_event(self, ev):
        e = self.engine
        kind = ev[0]
        if kind == "join":
            e.play_fx("join")
            self.notify("В канале", f"{ev[1]} подключился", GREEN, "Канал")
        elif kind == "leave":
            e.play_fx("leave")
            self.notify("Участник вышел", ev[1], GRAY, "Канал")
        elif kind == "chat":
            m = ev[1]
            chat_visible = self.tabs.get() == "Чат" and not self.background()
            try:
                chat_at_bottom = self.chat_canvas.yview()[1] >= 0.985
            except Exception:
                chat_at_bottom = True
            is_away = not chat_visible or not chat_at_bottom
            if is_away and not m["replay"] and not m["mine"] and m["kind"] not in (KIND_SYSTEM, KIND_DELETED):
                if self._first_unread_id is None:
                    self._first_unread_id = m.get("id")
                self.unread += 1
            self.chat_add(m)
            if m["replay"] or m["mine"] or m["kind"] == KIND_SYSTEM:
                return
            e.play_fx("message")
            if m["kind"] == KIND_ANNOUNCE:
                self.notify("Объявление", m["text"], YELLOW, "Чат")
            else:
                self.notify(m["name"], m["text"], ACCENT, "Чат")
        elif kind == "chat_deleted":
            self._apply_chat_deleted(ev[1])
        elif kind == "chat_failed":
            self.chat_local(f"Сообщение не доставлено: {ev[1]}")
        elif kind == "avatar":
            self.refresh_avatar(ev[1])
        elif kind == "sound":
            self.chat_local(f"{ev[1]} включил общий звук")
        elif kind == "muted":
            text = "Администратор выключил вам микрофон" if ev[1] else "Администратор вернул вам микрофон"
            self.chat_local(text)
            self.notify("Администратор", text, YELLOW, "Канал")
        elif kind == "kicked":
            reason = ev[1] or "Вас отключили"
            self.disconnect()
            self.engine.status = reason
            self.chat_local(reason)
            self.notify("Отключено", reason, RED, "Канал", force=True)

    # ---------------------------------------------------------------- панель администратора
    def admin_fields_changed(self):
        if self.server is not None and self.server.running and self.srv_pass_e is not None:
            self.server.set_password(self.srv_pass_e.get())  # пароль меняется «на лету»
        self.schedule_save()

    def admin_toggle(self):
        if self.server is not None and self.server.running:
            self.admin_stop()
        else:
            self.admin_start()

    def admin_start(self):
        if not self.admin_built or (self.server is not None and self.server.running):
            return
        try:
            port = int(self.srv_port_e.get())
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            self.srv_msg.configure(text="Порт должен быть числом от 1 до 65535", text_color=RED)
            return
        srv = VoiceServer(port, self.srv_pass_e.get())
        srv.locked = bool(self.srv_lock_sw.get())
        try:
            srv.start()
        except OSError as ex:
            self.srv_msg.configure(
                text=f"Не удалось запустить: {ex.strerror or ex}. Возможно, порт занят другой программой.",
                text_color=RED)
            return
        self.server = srv
        self._ev_seen = 0
        self._adm_key = None
        self.srv_msg.configure(text="", text_color=MUTED)
        self.admin_refresh_addresses()
        self.schedule_save()

    def admin_stop(self):
        if self.server is not None:
            self.server.stop()

    def admin_lock(self):
        if self.server is not None and self.server.running:
            self.server.set_locked(bool(self.srv_lock_sw.get()))
        self.schedule_save()

    def admin_connect_me(self):
        if self.server is None or not self.server.running:
            self.admin_start()
        if self.server is None or not self.server.running:
            return
        if self.engine.running:
            self.disconnect()
        self.fill_local_server()
        self.connect()
        self.tabs.set("Канал")

    def admin_announce(self):
        text = self.ann_e.get().strip()
        if not text:
            return
        if self.server is None or not self.server.running:
            self.srv_msg.configure(text="Сначала запустите сервер", text_color=YELLOW)
            return
        self.server.announce(text)
        self.ann_e.delete(0, "end")

    def admin_refresh_addresses(self):
        try:
            port = int(self.srv_port_e.get())
        except (ValueError, AttributeError):
            port = 40000
        lines = [f"{ip}:{port}  ({label})" for ip, label in local_addresses()]
        text = "Адреса, по которым друзья могут подключиться:\n" + ("\n".join(lines) if lines else "не найдено")
        if self._ext_ip:
            text += f"\nВнешний IP: {self._ext_ip}:{port}  (работает, если на роутере проброшен порт {port}/UDP)"
        self.addr_lbl.configure(text=text)

    def admin_external_ip(self):
        self.addr_lbl.configure(text="Узнаю внешний IP…")

        def work():
            try:
                with urllib.request.urlopen("https://api.ipify.org", timeout=6) as r:
                    self._ext_result = r.read(64).decode("ascii", "ignore").strip()
            except Exception:  # noqa: BLE001
                self._ext_result = ""
        self._ext_result = None
        threading.Thread(target=work, daemon=True).start()

    def admin_clear_log(self):
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def admin_log(self, t, text):
        box = self.log_box
        at_bottom = box.yview()[1] > 0.98
        box.configure(state="normal")
        box.insert("end", time.strftime("%H:%M:%S", time.localtime(t)) + "  ", "time")
        box.insert("end", text + "\n")
        box.configure(state="disabled")
        if at_bottom:
            box.see("end")

    def rebuild_admin_rows(self, snap):
        srv = self.server
        for w in self.adm_people.winfo_children():
            w.destroy()
        self._adm_rows = {}
        if not snap:
            ctk.CTkLabel(self.adm_people, text="Сейчас никого нет", font=self.f_text,
                         text_color=MUTED).pack(anchor="w", pady=4)
        for c in snap:
            sid = c["sid"]
            row = ctk.CTkFrame(self.adm_people, fg_color=FIELD, corner_radius=10)
            row.pack(fill="x", pady=3)
            ctk.CTkLabel(row, text=c["name"], font=self.f_head, text_color=TEXT, anchor="w").pack(
                anchor="w", padx=12, pady=(8, 0))
            ctk.CTkButton(row, text="Изменить аватар", width=125, height=25, corner_radius=8,
                          font=self.f_small, fg_color=FIELD_HOVER, hover_color=GRAY,
                          command=lambda s=sid: self.choose_avatar(s)).pack(anchor="w", padx=10, pady=(3, 2))
            info = ctk.CTkLabel(row, text="", font=self.f_small, text_color=MUTED, anchor="w")
            info.pack(anchor="w", padx=12)
            self._adm_rows[sid] = info
            if c["ip"].startswith("127."):  # это вы сами (подключение с этого же компьютера)
                ctk.CTkLabel(row, text="Это вы: управлять собой не нужно", font=self.f_small,
                             text_color=MUTED, anchor="w").pack(anchor="w", padx=12, pady=(0, 8))
                continue
            btns = ctk.CTkFrame(row, fg_color="transparent")
            btns.pack(fill="x", padx=8, pady=(4, 8))
            btns.grid_columnconfigure((0, 1, 2), weight=1, uniform="a")
            self.small_button(btns, "Выгнать", lambda s=sid: srv.kick(s), 0)
            self.small_button(btns, "Снять заглушку" if c["muted"] else "Заглушить",
                              lambda s=sid, m=c["muted"]: srv.set_muted(s, not m), 1)
            self.small_button(btns, "Бан по IP", lambda s=sid: srv.ban(s), 2, danger=True)

    def rebuild_ban_list(self, bans):
        srv = self.server
        for w in self.ban_box.winfo_children():
            w.destroy()
        if not bans:
            ctk.CTkLabel(self.ban_box, text="Пусто", font=self.f_text, text_color=MUTED).pack(anchor="w", pady=4)
        for ip in bans:
            row = ctk.CTkFrame(self.ban_box, fg_color=FIELD, corner_radius=10)
            row.pack(fill="x", pady=3)
            row.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(row, text=ip, font=self.f_text, text_color=TEXT, anchor="w").grid(
                row=0, column=0, sticky="w", padx=12, pady=6)
            ctk.CTkButton(row, text="Разблокировать", width=110, height=26, corner_radius=8, font=self.f_small,
                          fg_color=FIELD_HOVER, hover_color=GRAY, text_color=TEXT,
                          command=lambda i=ip: srv.unban(i)).grid(row=0, column=1, padx=8)

    def update_admin(self, now):
        if now - self._adm_t < 0.5:
            return
        self._adm_t = now
        if getattr(self, "_ext_result", None) is not None:  # ответ на «Узнать внешний IP»
            self._ext_ip = self._ext_result or None
            if not self._ext_result:
                self.srv_msg.configure(text="Не удалось узнать внешний IP (нет интернета?)", text_color=YELLOW)
            self._ext_result = None
            self.admin_refresh_addresses()
        srv = self.server
        running = bool(srv and srv.running)
        snap = srv.snapshot() if running else []
        if running:
            self.srv_status.configure(
                text=f"● Работает · UDP/TCP {srv.port} · участников: {len(snap)} · {fmt_dur(now - srv.started)}",
                text_color=GREEN)
            self.srv_btn.configure(text="Остановить сервер", fg_color=FIELD, hover_color=FIELD_HOVER)
        else:
            self.srv_status.configure(text="● Остановлен", text_color=MUTED)
            self.srv_btn.configure(text="Запустить сервер", fg_color=ACCENT, hover_color=ACCENT_HOVER)
        key = tuple((c["sid"], c["name"], c["muted"]) for c in snap)
        if key != self._adm_key:
            self._adm_key = key
            self.rebuild_admin_rows(snap)
        for c in snap:
            prev = self._adm_prev.get(c["sid"])
            kbps = 0.0
            if prev and now > prev[1]:
                kbps = (c["bytes_in"] - prev[0]) * 8 / (now - prev[1]) / 1000
            self._adm_prev[c["sid"]] = (c["bytes_in"], now)
            parts = [c["ip"], f"в канале {fmt_dur(now - c['joined'])}", f"↑ {kbps:.0f} кбит/с"]
            if c["speaking"]:
                parts.append("говорит")
            if c["muted"]:
                parts.append("заглушён")
            if c["legacy"]:
                parts.append("старая версия (без чата)")
            info = self._adm_rows.get(c["sid"])
            if info is not None:
                info.configure(text=" · ".join(parts))
        if srv is not None:
            bkey = tuple(sorted(srv.bans))
            if bkey != self._adm_ban_key:
                self._adm_ban_key = bkey
                self.rebuild_ban_list(bkey)
            for seq, t, text in srv.events_since(self._ev_seen):
                self._ev_seen = seq
                self.admin_log(t, text)
        elif self._adm_ban_key is None:
            self._adm_ban_key = ()
            self.rebuild_ban_list(())

    # ---------------------------------------------------------------- список участников
    def choose_avatar(self, sid=None):
        from tkinter import filedialog
        path = filedialog.askopenfilename(
            title="Выберите аватар",
            filetypes=[("Изображения", "*.png *.jpg *.jpeg *.webp *.bmp"), ("Все файлы", "*.*")])
        if not path:
            return
        try:
            with Image.open(path) as im:
                preview = ImageOps.fit(im.convert("RGBA"), (128, 128))
            mask = Image.new("L", (128, 128), 0)
            from PIL import ImageDraw
            ImageDraw.Draw(mask).ellipse((1, 1, 127, 127), fill=255)
            preview.putalpha(mask)
            photo = ImageTk.PhotoImage(preview)
        except Exception as ex:
            self.chat_local(f"Не удалось открыть изображение: {ex}")
            return

        win = ctk.CTkToplevel(self)
        win.title("Предпросмотр аватара")
        win.geometry("270x250")
        win.resizable(False, False)
        win.transient(self)
        win.grab_set()
        ctk.CTkLabel(win, text="Так будет выглядеть ваш аватар",
                     font=self.f_head, text_color=TEXT).pack(pady=(18, 8))
        preview_label = ctk.CTkLabel(win, text="", image=photo)
        preview_label.image = photo
        preview_label.pack(pady=4)

        def apply_avatar():
            if sid is None:
                ok, message = self.engine.set_avatar(path)
            else:
                try:
                    with Image.open(path) as im:
                        im = ImageOps.fit(im.convert("RGB"), (64, 64))
                        buf = io.BytesIO()
                        im.save(buf, format="JPEG", quality=72, optimize=True)
                        ok = self.server.set_avatar(sid, buf.getvalue())
                        message = "Аватар участника изменён" if ok else "Не удалось установить аватар"
                except Exception as ex:
                    ok, message = False, str(ex)
            self.chat_local(message)
            win.destroy()

        buttons = ctk.CTkFrame(win, fg_color="transparent")
        buttons.pack(fill="x", padx=16, pady=(8, 14))
        ctk.CTkButton(buttons, text="Отмена", fg_color=FIELD, hover_color=FIELD_HOVER,
                      command=win.destroy).pack(side="left", expand=True, fill="x", padx=(0, 5))
        ctk.CTkButton(buttons, text="Установить", fg_color=ACCENT, hover_color=ACCENT_HOVER,
                      command=apply_avatar).pack(side="left", expand=True, fill="x", padx=(5, 0))

    def refresh_avatar(self, sid):
        row = self.rows.get(sid)
        raw = self.engine.avatars.get(sid)
        if not row or not raw:
            return
        try:
            im = Image.open(io.BytesIO(raw)).convert("RGBA")
            im = ImageOps.fit(im, (40, 40))
            mask = Image.new("L", (40, 40), 0)
            from PIL import ImageDraw
            ImageDraw.Draw(mask).ellipse((0, 0, 40, 40), fill=255)
            im.putalpha(mask)
            photo = ImageTk.PhotoImage(im)
            row["av"].delete("avatar")
            row["av"].create_image(27, 27, image=photo, tags="avatar")
            row["avatar_photo"] = photo
        except Exception as ex:
            log_note("Не удалось отобразить аватар: " + str(ex))

    def build_row(self, sid, name):
        e = self.engine
        me = sid == e.my_sid
        row = ctk.CTkFrame(self.people, fg_color=CARD, corner_radius=14)
        row.pack(fill="x", pady=4, padx=2)
        row.grid_columnconfigure(1, weight=1)
        av = ctk.CTkCanvas(row, width=54, height=54, bg=CARD, highlightthickness=0)
        av.grid(row=0, column=0, rowspan=2, padx=(12, 10), pady=10)
        ring = av.create_oval(3, 3, 51, 51, outline=GRAY, width=3)
        av.create_oval(9, 9, 45, 45, fill=AVATARS[sid % len(AVATARS)], outline="")
        av.create_text(27, 27, text=(name[:1].upper() or "?"), fill="white",
                       font=("Segoe UI", 15, "bold"))
        ctk.CTkLabel(row, text=name + ("  (вы)" if me else ""), font=self.f_head,
                     text_color=TEXT, anchor="w").grid(row=0, column=1, sticky="sw", pady=(12, 0))
        sub = ctk.CTkLabel(row, text="", font=self.f_small, text_color=MUTED, anchor="w")
        sub.grid(row=1, column=1, sticky="nw", pady=(0, 10))
        info = dict(av=av, ring=ring, sub=sub, mute=None, name=name, me=me)
        if me:
            ctk.CTkButton(row, text="Аватар", width=68, height=25, corner_radius=8,
                          font=self.f_small, fg_color=FIELD, hover_color=FIELD_HOVER,
                          command=lambda: self.choose_avatar()).grid(row=0, column=2, padx=(4, 12), pady=8)
        if not me:
            vol = ctk.CTkSlider(row, from_=0, to=2, number_of_steps=40, width=110,
                                progress_color=ACCENT, button_color=ACCENT,
                                button_hover_color=ACCENT_HOVER,
                                command=lambda v, n=name: self.set_gain(n, v))
            vol.set(e.peer_gain.get(name, 1.0))
            vol.grid(row=0, column=2, padx=(4, 12), pady=(12, 0))
            mute = ctk.CTkButton(row, text="Заглушить", width=110, height=26, corner_radius=8,
                                 font=self.f_small, fg_color=FIELD, hover_color=FIELD_HOVER,
                                 command=lambda n=name: self.toggle_peer(n))
            mute.grid(row=1, column=2, padx=(4, 12), pady=(0, 10))
            info["mute"] = mute
        self.rows[sid] = info
        self.refresh_avatar(sid)

    def update_rows(self, now):
        e = self.engine
        for sid, r in self.rows.items():
            sub, color, speaking = r["sub"], MUTED, False
            admin_muted = bool(e.users.get(sid, {}).get("muted"))
            if r["me"]:
                speaking = e.sending and not e.muted
                if e.my_muted:
                    text, color = "вас заглушил администратор", RED
                elif e.muted:
                    text = "микрофон выключен"
                elif speaking:
                    text, color = "говорите", GREEN
                else:
                    text = "тишина"
            else:
                s = e.streams.get(sid)
                speaking = bool(s and now - s.t < 0.35)
                muted = r["name"] in e.peer_muted
                if r.get("mute_state") != muted:
                    r["mute_state"] = muted
                    r["mute"].configure(text="Включить" if muted else "Заглушить",
                                        fg_color=RED if muted else FIELD,
                                        hover_color=RED_HOVER if muted else FIELD_HOVER)
                loss = s.loss if s else None
                if admin_muted:
                    text, color = "заглушён администратором", YELLOW
                elif muted:
                    text = "звук выключен"
                elif loss is None:
                    text = "ещё не говорил(а)" if s is None else "проверяю связь…"
                else:
                    if loss < 2:
                        q, color = "хорошая", GREEN
                    elif loss < 8:
                        q, color = "нестабильная", YELLOW
                    else:
                        q, color = "плохая", RED
                    text = f"{q} · потери {loss:.0f}%"
            if r.get("txt") != (text, color):
                r["txt"] = (text, color)
                sub.configure(text=text, text_color=color)
            ring = RED if (not r["me"] and r["name"] in e.peer_muted) else (GREEN if speaking else GRAY)
            if r.get("ring_state") != (ring, speaking):
                r["ring_state"] = (ring, speaking)
                r["av"].itemconfig(r["ring"], outline=ring, width=4 if speaking else 3)

    # ---------------------------------------------------------------- обновление экрана
    def tick(self):
        try:
            self._tick()
        except Exception as ex:  # noqa: BLE001  ошибка в одном тике не должна останавливать программу
            import traceback
            log_error(traceback.format_exc())
        finally:
            self.after(200, self.tick)

    def _tick(self):
        e = self.engine
        if not hasattr(self, "_sound_scan_t") or time.time() - self._sound_scan_t > 2:
            self._sound_scan_t = time.time()
            self.refresh_sound_buttons()
        while e.events:
            try:
                self.handle_event(e.events.popleft())
            except Exception:  # noqa: BLE001
                import traceback
                log_error(traceback.format_exc())

        # непрочитанные сообщения чата
        if self.unread and self.tabs.get() == "Чат" and not self.background():
            self.unread = 0
        if self.unread:
            self.unread_btn.configure(text=f"Чат: {self.unread}")
            if hasattr(self, "chat_unread_jump_btn"):
                self.chat_unread_jump_btn.configure(text=f"Новые: {self.unread}")
            if not self.unread_btn.winfo_ismapped():
                self.unread_btn.pack(side="right", padx=(0, 8), after=self.pill)
        elif self.unread_btn.winfo_ismapped():
            self.unread_btn.pack_forget()

        if e.connected:
            color, text = GREEN, "● Подключено"
        elif e.running:
            color, text = YELLOW, "● " + e.status
        else:
            color, text = (RED if e.status.startswith(BAD_STATUS) else MUTED), "● " + e.status
        if self._last_status != (text, color):
            self._last_status = (text, color)
            self.status_lbl.configure(text=text, text_color=color)

        # индикатор микрофона (после шумоподавления); перерисовываем, только если картинка изменилась
        lvl, thr = e.mic_level, e.threshold
        live = lvl > thr and not e.muted
        state = (int(METER_W * lvl), int(METER_W * thr), live)
        if state != self._meter_state:
            self._meter_state = state
            self.meter.delete("all")
            self.meter.create_rectangle(0, 0, METER_W, 14, fill=FIELD, outline="")
            self.meter.create_rectangle(0, 0, state[0], 14, fill=(GREEN if live else GRAY), outline="")
            self.meter.create_line(state[1], 0, state[1], 14, fill="#ffffff", width=2)

        # участники
        roster = dict(e.roster)
        key = (tuple(sorted(roster.items())), e.my_sid)
        if key != self.roster_key:
            self.roster_key = key
            for w in self.people.winfo_children():
                w.destroy()
            self.rows = {}
            if not roster:
                ctk.CTkLabel(self.people, text="Здесь появятся участники,\nкогда вы подключитесь",
                             font=self.f_text, text_color=MUTED, justify="center").pack(pady=60)
            for sid, name in sorted(roster.items(), key=lambda kv: (kv[0] != e.my_sid, kv[0])):
                self.build_row(sid, name)
        now = time.time()
        self.update_rows(now)

        # автосохранение: сверяем значения полей раз в 1,5 секунды (ловит и вставку мышью, и любые другие правки)
        if self._ready and now - self._snap_t > 1.5:
            self._snap_t = now
            if self.collect_settings() != self._last_snap:
                self.save_settings()
        if self.save_msg != self._last_save_msg:
            self._last_save_msg = self.save_msg
            self.save_lbl.configure(
                text=f"Всё, что вы вводите, сохраняется автоматически в папку:\n{DATA_DIR}\n{self.save_msg}",
                text_color=RED if self.save_msg.startswith("Не удалось") else MUTED)
        res, self.vpn_result = self.vpn_result, None
        if res:
            self.vpn_lbl.configure(text=f"Radmin VPN: {res}. {self.vpn_path}" if self.vpn_path else
                                   "Radmin VPN не найден", text_color=MUTED if res in ("запущен", "уже запущен") else YELLOW)

        # Сетевой трафик и память процесса обновляются раз в секунду.
        if now - self._stats_t >= 1.0:
            bi, bo, t0 = self.last_bytes
            if e.running:
                if t0 > 0:
                    dt = max(0.05, now - t0)
                    up_kbps = (e.bytes_out - bo) * 8 / dt / 1000
                    down_kbps = (e.bytes_in - bi) * 8 / dt / 1000
                else:
                    up_kbps = down_kbps = 0.0
                ping = f" · пинг {e.rtt_ms:.0f} мс" if e.rtt_ms is not None else ""
                traffic_text = f"Трафик: ↑ {up_kbps:.0f} кбит/с  ↓ {down_kbps:.0f} кбит/с{ping}"
                self.last_bytes = (e.bytes_in, e.bytes_out, now)
            else:
                traffic_text = "Трафик: —"
                self.last_bytes = (0, 0, 0)

            memory_mb = process_memory_mb()
            memory_text = f"{memory_mb:.0f} МБ" if memory_mb is not None else "н/д"
            self.traffic_lbl.configure(text=f"{traffic_text}   ·   ОЗУ: {memory_text}")
            self._stats_t = now

        if self.admin_built:
            self.update_admin(now)


if __name__ == "__main__":
    App().mainloop()
