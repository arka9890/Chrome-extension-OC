#!/usr/bin/env python3
"""Pasang native messaging host sekali saja, supaya tombol Mulai/Berhenti di ekstensi
bisa menyalankan `opencode serve` tanpa terminal.

Jalankan:  python3 native-host/install.py            (ID dihitung dari folder ekstensi)
           python3 native-host/install.py <id>       (ID dari kartu ekstensi di chrome://extensions)
Sesudah itu ekstensi tidak butuh terminal lagi.
"""
import hashlib
import json
import os
import shutil
import stat
import sys
from pathlib import Path

NAME = "com.opencode.starter"
EXT_DIR = Path(__file__).resolve().parent.parent
HOME = Path.home()


def extension_id_from_path(path: str) -> str:
    """ID ekstensi unpacked di Chrome diturunkan dari path absolut foldernya.
    Chromium meng-hash string16 (UTF-16LE) di Windows, string UTF-8 di POSIX —
    salah encoding menghasilkan allowed_origins yang tidak cocok."""
    raw = path.encode("utf-16-le") if os.name == "nt" else path.encode()
    digest = hashlib.sha256(raw).digest()[:16]
    out = []
    for b in digest:
        out.append(chr(ord("a") + (b >> 4)))
        out.append(chr(ord("a") + (b & 15)))
    return "".join(out)


def resolve_opencode_binary():
    """Binary opencode asli. Di Windows `which` mengembalikan shim .CMD npm —
    utamakan opencode.exe di sebelahnya (node_modules/@opencode/cli/bin)."""
    found = shutil.which("opencode")
    candidates = []
    if found:
        p = Path(found)
        candidates.append(p.parent / "node_modules" / "@opencode" / "cli" / "bin" / "opencode.exe")
        candidates.append(p)
    candidates.append(HOME / ".opencode" / "bin" / "opencode.exe")
    for c in candidates:
        if c.is_file():
            return str(c)
    return found


def main():
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    ext_id = arg.replace("chrome-extension://", "").strip("/").strip() or extension_id_from_path(str(EXT_DIR))

    host_dir = HOME / ".local" / "lib" / "opencode-chrome-extension"
    host_dir.mkdir(parents=True, exist_ok=True)
    host_path = host_dir / "native_host.py"
    shutil.copy2(Path(__file__).resolve().parent / "native_host.py", host_path)
    if os.name != "nt":
        host_path.chmod(host_path.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)

    manifest = {
        "name": NAME,
        "description": "OpenCode Chrome extension: start/stop local opencode serve",
        "type": "stdio",
        "allowed_origins": [f"chrome-extension://{ext_id}/"],
    }
    written = []
    if os.name == "nt":
        # Chrome di Windows tidak membaca ~/.config/... — lokasi manifest ditentukan
        # registry HKCU\...\NativeMessagingHosts\<name> (value Default = path .json),
        # dan .py tidak bisa dieksekusi langsung: jalankan python.exe dengan args.
        import winreg

        manifest["path"] = sys.executable
        manifest["args"] = [str(host_path)]
        manifest_path = host_dir / f"{NAME}.json"
        manifest_path.write_text(json.dumps(manifest, indent=2))
        written.append(str(manifest_path))
        for subkey in (
            r"Software\Google\Chrome\NativeMessagingHosts",
            r"Software\Chromium\NativeMessagingHosts",
            r"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts",
            r"Software\Microsoft\Edge\NativeMessagingHosts",
        ):
            key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, subkey + "\\" + NAME, 0, winreg.KEY_SET_VALUE)
            winreg.SetValueEx(key, None, 0, winreg.REG_SZ, str(manifest_path))
            winreg.CloseKey(key)
            written.append(f"HKCU\\{subkey}\\{NAME}")
    else:
        manifest["path"] = str(host_path)
        targets = [
            HOME / ".config" / "google-chrome" / "NativeMessagingHosts",
            HOME / ".config" / "google-chrome-for-testing" / "NativeMessagingHosts",
            HOME / ".config" / "chromium" / "NativeMessagingHosts",
            HOME / ".config" / "BraveSoftware" / "Brave-Browser" / "NativeMessagingHosts",
        ]
        for d in targets:
            # Hanya tulis ke profil browser yang memang ada folder .config-nya / yang umum.
            if d.parent.parent.exists() or "google-chrome" in str(d) or "chromium" in str(d):
                d.mkdir(parents=True, exist_ok=True)
                (d / f"{NAME}.json").write_text(json.dumps(manifest, indent=2))
                written.append(str(d / f"{NAME}.json"))

    # File env untuk host: password server + lokasi binary (dibaca host saat start).
    cfg_dir = HOME / ".config"
    env_path = cfg_dir / "opencode-chrome-extension.env"
    lines = {}
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                lines[k.strip()] = v.strip()
    binary = resolve_opencode_binary()
    if binary:
        existing = lines.get("OPENCODE_BIN", "")
        # Ganti shim .CMD/.BAT lama dengan .exe asli hasil resolve; pertahankan pilihan user lain.
        if not existing or existing.lower().endswith((".cmd", ".bat")):
            lines["OPENCODE_BIN"] = binary
    if os.environ.get("OPENCODE_SERVER_PASSWORD"):
        lines["OPENCODE_SERVER_PASSWORD"] = os.environ["OPENCODE_SERVER_PASSWORD"]
    if lines:
        env_path.write_text("".join(f"{k}={v}\n" for k, v in lines.items()))
        env_path.chmod(0o600)

    (HOME / ".local" / "state" / "opencode-chrome-extension").mkdir(parents=True, exist_ok=True)

    print(f"Extension ID : {ext_id}")
    print(f"Host         : {host_path}")
    for w in written:
        print(f"Manifest     : {w}")
    if lines:
        print(f"Env file     : {env_path} ({', '.join(lines)})")
    print()
    print("Cek di chrome://extensions — ID pada kartu OpenCode harus sama dengan di atas.")
    print("Kalau beda (folder dipindah), jalankan ulang: python3 native-host/install.py <id-yang-benar>")
    print("Restart Chrome sekali bila tombol Mulai error 'host not found'.")


if __name__ == "__main__":
    main()
