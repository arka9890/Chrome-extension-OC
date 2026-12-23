#!/usr/bin/env python3
"""Native messaging host: menyalakan/mematikan `opencode serve` dari ekstensi Chrome.

Protokol Chrome native messaging: pesan JSON dibingkai 4 byte little-endian + isi.
Aksi: {"action":"start","origin":"chrome-extension://<id>"} | "status" | "stop"
Server yang dijalankan terlepas (session sendiri) — host boleh mati, server tetap jalan.
Env opsional dibaca dari ~/.config/opencode-chrome-extension.env (OPENCODE_SERVER_PASSWORD, OPENCODE_BIN).
"""
import base64
import json
import os
import secrets
import shutil
import signal
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HOME = Path.home()
STATE = HOME / ".local" / "state" / "opencode-chrome-extension"
PIDFILE = STATE / "serve.pid"
LOGFILE = STATE / "serve.log"
ENVFILE = HOME / ".config" / "opencode-chrome-extension.env"
PORT = os.environ.get("OPENCODE_CHROME_PORT", "4096")
URL = f"http://127.0.0.1:{PORT}/api/session"


def load_env():
    env = dict(os.environ)
    try:
        for line in ENVFILE.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    except OSError:
        pass
    global PORT, URL
    if env.get("OPENCODE_CHROME_PORT"):
        PORT = env["OPENCODE_CHROME_PORT"]
        URL = f"http://127.0.0.1:{PORT}/api/session"
    return env


def healthy(env):
    """True bila ada server OpenCode yang menjawab di port (401 = menjawab, cuma butuh login)."""
    headers = {}
    pw = env.get("OPENCODE_SERVER_PASSWORD", "")
    if pw:
        headers["Authorization"] = "Basic " + base64.b64encode(f"opencode:{pw}".encode()).decode()
    try:
        urllib.request.urlopen(urllib.request.Request(URL, headers=headers), timeout=2)
        return True
    except urllib.error.HTTPError:
        return True
    except Exception:
        return False


def read_pid():
    try:
        return int(PIDFILE.read_text().strip())
    except Exception:
        return None


def ensure_secret(env):
    """Password server v2 selalu wajib. Pakai yang ada di env/file; kalau belum ada,
    buat satu dan simpan di file env (0600) supaya panel bisa login tanpa diketik user."""
    pw = env.get("OPENCODE_SERVER_PASSWORD")
    if pw:
        return pw
    pw = secrets.token_urlsafe(32)
    try:
        lines = {}
        if ENVFILE.exists():
            for line in ENVFILE.read_text().splitlines():
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    lines[k.strip()] = v.strip()
        lines["OPENCODE_SERVER_PASSWORD"] = pw
        ENVFILE.parent.mkdir(parents=True, exist_ok=True)
        ENVFILE.write_text("".join(f"{k}={v}\n" for k, v in lines.items()))
        ENVFILE.chmod(0o600)
    except OSError:
        pass
    return pw


def do_start(origin, env):
    if healthy(env):
        return {"ok": True, "running": True, "already": True, "pid": read_pid(),
                "password": env.get("OPENCODE_SERVER_PASSWORD") or None}
    pw = ensure_secret(env)
    env = dict(env, OPENCODE_SERVER_PASSWORD=pw)
    binary = env.get("OPENCODE_BIN") or shutil.which("opencode") or "/opt/arka/opencode"
    if Path(binary).suffix.lower() in (".cmd", ".bat"):
        # Shim npm: utamakan opencode.exe asli di node_modules sebelahnya.
        sibling = Path(binary).parent / "node_modules" / "@opencode" / "cli" / "bin" / "opencode.exe"
        if sibling.is_file():
            binary = str(sibling)
    if not Path(binary).exists():
        return {"ok": False, "running": False, "error": f"binary opencode tidak ditemukan: {binary}"}
    STATE.mkdir(parents=True, exist_ok=True)
    cmd = [binary, "serve", "--port", PORT, "--hostname", "127.0.0.1"]
    if origin and origin.startswith("chrome-extension://"):
        cmd += ["--cors", origin]
    log = open(LOGFILE, "ab")
    try:
        proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, cwd=str(HOME),
                                env=env, start_new_session=True)
    except Exception as e:
        return {"ok": False, "running": False, "error": str(e)}
    PIDFILE.write_text(str(proc.pid))
    for _ in range(25):
        if healthy(env):
            return {"ok": True, "running": True, "pid": proc.pid, "password": pw}
        if proc.poll() is not None:
            return {"ok": False, "running": False,
                    "error": f"server berhenti sendiri (exit {proc.returncode}), lihat {LOGFILE}"}
        time.sleep(0.4)
    return {"ok": False, "running": False, "error": f"server tidak merespons dalam 10 detik, lihat {LOGFILE}"}


def port_pids():
    """PID proses yang mendengarkan di port server (untuk server manual)."""
    if os.name == "nt":
        # Windows: tidak ada /proc — parse `netstat -ano` baris LISTENING di port ini.
        pids = set()
        try:
            out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=5).stdout
            for line in out.splitlines():
                f = line.split()
                if len(f) >= 5 and f[3] == "LISTENING" and f[1].rsplit(":", 1)[-1] == PORT:
                    pids.add(int(f[4]))
        except Exception:
            pass
        return pids
    # POSIX: /proc/net/tcp baris LISTEN (st=0A) di port ini -> inode socket -> cocokkan fd tiap proses.
    inodes = set()
    hexport = format(int(PORT), "04X")
    for fn in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            for line in Path(fn).read_text().splitlines()[1:]:
                f = line.split()
                if len(f) > 9 and f[3] == "0A" and f[1].rsplit(":", 1)[-1] == hexport:
                    inodes.add(f[9])
        except Exception:
            pass
    if not inodes:
        return set()
    targets = {f"socket:[{i}]" for i in inodes}
    pids = set()
    try:
        proc_names = [d for d in os.listdir("/proc") if d.isdigit()]
    except Exception:
        return set()
    for name in proc_names:
        fd_dir = Path("/proc") / name / "fd"
        try:
            for fd in fd_dir.iterdir():
                try:
                    if os.readlink(fd) in targets:
                        pids.add(int(name))
                        break
                except OSError:
                    continue
        except Exception:
            continue
    return pids


def do_stop():
    pid = read_pid()
    stopped = False
    if pid:
        try:
            if os.name == "nt":
                raise AttributeError("killpg tidak ada di Windows")
            os.killpg(pid, signal.SIGTERM)
            stopped = True
        except Exception:
            try:
                os.kill(pid, signal.SIGTERM)
                stopped = True
            except Exception:
                pass
    if healthy(load_env()):
        for p in port_pids():
            try:
                os.kill(p, signal.SIGTERM)
                stopped = True
            except Exception:
                pass
    try:
        PIDFILE.unlink()
    except OSError:
        pass
    for _ in range(15):
        if not healthy(load_env()):
            break
        time.sleep(0.3)
    running = healthy(load_env())
    return {"ok": not running, "running": running, "pid": pid, "stopped": stopped}


def read_exact(n):
    buf = b""
    while len(buf) < n:
        chunk = sys.stdin.buffer.read(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return buf


def send(obj):
    data = json.dumps(obj).encode()
    sys.stdout.buffer.write(struct.pack("<I", len(data)) + data)
    sys.stdout.buffer.flush()


def main():
    if os.name == "nt":
        # Protokol native messaging adalah biner (docs Chrome: O_BINARY di Windows).
        import msvcrt

        for stream in (sys.stdin, sys.stdout):
            try:
                msvcrt.setmode(stream.fileno(), os.O_BINARY)
            except Exception:
                pass
    while True:
        header = read_exact(4)
        if header is None:
            break
        (length,) = struct.unpack("<I", header)
        raw = read_exact(length)
        if raw is None:
            break
        try:
            msg = json.loads(raw)
        except Exception:
            continue
        action = msg.get("action")
        env = load_env()
        try:
            if action == "start":
                resp = do_start(msg.get("origin", ""), env)
            elif action == "stop":
                resp = do_stop()
            elif action == "status":
                resp = {"ok": True, "running": healthy(env), "pid": read_pid(),
                        "password": env.get("OPENCODE_SERVER_PASSWORD") or None}
            else:
                resp = {"ok": False, "error": f"aksi tidak dikenal: {action}"}
        except Exception as e:
            resp = {"ok": False, "error": str(e)}
        resp["id"] = msg.get("id")
        send(resp)


if __name__ == "__main__":
    main()
