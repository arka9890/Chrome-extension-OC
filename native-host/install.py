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
import subprocess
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


def loaded_extension_ids(ext_dir: Path) -> list:
    """ID extension ini yang benar-benar sudah di-Load unpacked di Chrome/Chromium/
    Brave/Edge (Windows), dicocokkan dari manifest.json pada path yang tercatat
    di profil browser. ID unpacked berubah mengikuti folder asal, jadi installer
    yang dijalankan dari copy lain tetap bisa mengizinkan extension yang dimuat."""
    if os.name != "nt":
        return []
    try:
        our_name = json.loads((ext_dir / "manifest.json").read_text(encoding="utf-8")).get("name")
    except Exception:
        return []
    if not our_name:
        return []
    local = Path(os.environ.get("LOCALAPPDATA", str(HOME / "AppData" / "Local")))
    roots = [
        local / "Google" / "Chrome" / "User Data",
        local / "Chromium" / "User Data",
        local / "BraveSoftware" / "Brave-Browser" / "User Data",
        local / "Microsoft" / "Edge" / "User Data",
    ]
    ids = []
    for root in roots:
        for pattern in ("*/Secure Preferences", "*/Preferences"):
            for prefs in root.glob(pattern):
                try:
                    settings = json.loads(prefs.read_text(encoding="utf-8")).get("extensions", {}).get("settings", {})
                except Exception:
                    continue
                for ext_id, info in settings.items():
                    if ext_id in ids or info.get("from_webstore") or not info.get("path"):
                        continue
                    try:
                        other = json.loads((Path(info["path"]) / "manifest.json").read_text(encoding="utf-8"))
                    except Exception:
                        continue
                    if other.get("name") == our_name:
                        ids.append(ext_id)
    return ids


def build_windows_launcher(host_dir: Path, host_path: Path) -> Path:
    """Buat .exe launcher kecil untuk host.

    Manifest native messaging Chrome tidak punya field `args` — Chrome
    mengabaikannya dan meluncurkan binary `path` dengan argumennya sendiri
    (origin, --parent-window=...). python.exe yang diluncurkan seperti itu
    mencoba membuka origin sebagai file script dan langsung keluar.
    Launcher ini mengabaikan argumen Chrome, menjalankan python.exe dengan
    native_host.py, dan mewariskan stdin/stdout apa adanya.
    """
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    csc = next(
        (c for c in (
            windir / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe",
            windir / "Microsoft.NET" / "Framework" / "v4.0.30319" / "csc.exe",
        ) if c.is_file()),
        None,
    )
    if csc is None:
        raise SystemExit(
            "csc.exe (.NET Framework) tidak ditemukan — tidak bisa membuat launcher native host. "
            "Pasang .NET Framework 4.x atau jalankan host manual dari terminal."
        )
    exe_path = host_dir / "native_host_launcher.exe"
    cs_path = host_dir / "Launcher.cs"
    cs_path.write_text(
        "using System;\n"
        "using System.Diagnostics;\n"
        "class Launcher {\n"
        "  static int Main(string[] args) {\n"
        f'    var psi = new ProcessStartInfo(@"{sys.executable}");\n'
        f'    psi.Arguments = "\\"" + @"{host_path}" + "\\"";\n'
        "    psi.UseShellExecute = false;\n"
        "    var p = Process.Start(psi);\n"
        "    p.WaitForExit();\n"
        "    return p.ExitCode;\n"
        "  }\n"
        "}\n"
    )
    result = subprocess.run(
        [str(csc), "/nologo", "/out:" + str(exe_path), str(cs_path)],
        capture_output=True, text=True,
    )
    if result.returncode != 0 or not exe_path.is_file():
        raise SystemExit(f"Gagal mengompilasi launcher native host:\n{result.stderr or result.stdout}")
    return exe_path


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

    allowed_ids = [ext_id] + [i for i in loaded_extension_ids(EXT_DIR) if i != ext_id]
    manifest = {
        "name": NAME,
        "description": "OpenCode Chrome extension: start/stop local opencode serve",
        "type": "stdio",
        "allowed_origins": [f"chrome-extension://{i}/" for i in allowed_ids],
    }
    written = []
    if os.name == "nt":
        # Chrome di Windows tidak membaca ~/.config/... — lokasi manifest ditentukan
        # registry HKCU\...\NativeMessagingHosts\<name> (value Default = path .json).
        # Path harus menunjuk binary .exe asli (manifest tidak mengenal `args`).
        import winreg

        manifest["path"] = str(build_windows_launcher(host_dir, host_path))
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
    if len(allowed_ids) > 1:
        print(f"               (+ ID yang sedang dimuat Chrome: {', '.join(allowed_ids[1:])})")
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
