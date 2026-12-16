from __future__ import annotations

import hashlib
import os
import re
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

from .config import BridgeConfig


ASSETS_DIR = Path(__file__).resolve().parent / "assets"
CLIPBRIDGE_LOCAL = ASSETS_DIR / "clipbridge.dex"
CLIPBRIDGE_REMOTE = "/data/local/tmp/clipbridge.dex"
CLIPBRIDGE_REMOTE_SHA = "/data/local/tmp/clipbridge.dex.sha256"

_LS_LINE_RE = re.compile(
    r"^([bcdlps\-][rwxstST\-]{9}[+@.]?)\s+\d+\s+\S+\s+\S+\s+(\d+)\s+(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2})\s+(.+)$"
)


@dataclass
class DeviceInfo:
    connected: bool
    model: str = ""
    android_version: str = ""
    sdk: str = ""
    battery_level: Optional[int] = None
    battery_charging: bool = False
    storage_summary: str = ""
    ime_pkg: str = "com.samsung.android.honeyboard"
    ime_uid: int = 10185
    error: str = ""


@dataclass
class RemoteEntry:
    name: str
    path: str
    is_dir: bool
    is_link: bool
    size: int
    modified: str
    permissions: str


def human_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    val = float(size_bytes)
    for unit in ("KB", "MB", "GB", "TB"):
        val /= 1024.0
        if val < 1024.0:
            return f"{val:.1f} {unit}"
    return f"{val:.1f} PB"


class SSHBridgeClient:
    def __init__(self, config: BridgeConfig) -> None:
        self.config = config
        self._ctl_dir = Path.home() / ".cache" / "samsung-bridge"
        self._ctl_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self._ctl_dir, 0o700)

    def update_config(self, config: BridgeConfig) -> None:
        self.config = config

    def _ctl_path(self) -> str:
        return str(self._ctl_dir / "ctl-%C")

    def ssh_base_args(self) -> List[str]:
        return [
            "ssh",
            "-p",
            str(self.config.port),
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=5",
            "-o",
            "ServerAliveInterval=15",
            "-o",
            "ServerAliveCountMax=3",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            "ControlMaster=auto",
            "-o",
            "ControlPersist=120s",
            "-o",
            f"ControlPath={self._ctl_path()}",
        ]

    def ssh_target(self) -> str:
        return f"{self.config.user}@{self.config.host}"

    def rsync_ssh_cmd(self) -> str:
        args = self.ssh_base_args()
        return " ".join(shlex.quote(a) for a in args)

    def run_remote(self, command: str, timeout: int = 15) -> subprocess.CompletedProcess[str]:
        cmd = [*self.ssh_base_args(), self.ssh_target(), command]
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def popen_remote(self, command: str, stdin_pipe: bool = False) -> subprocess.Popen[bytes]:
        cmd = [*self.ssh_base_args(), "-T", self.ssh_target(), command]
        return subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE if stdin_pipe else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    def check_connection(self) -> DeviceInfo:
        script = (
            'echo "MODEL=$(getprop ro.product.model)"; '
            'echo "ANDROID=$(getprop ro.build.version.release)"; '
            'echo "SDK=$(getprop ro.build.version.sdk)"; '
            'BAT=$(dumpsys battery 2>/dev/null); '
            'echo "BAT_LEVEL=$(printf "%s" "$BAT" | grep -m1 "level:" | awk "{print \\$2}")"; '
            'echo "BAT_STATUS=$(printf "%s" "$BAT" | grep -m1 "status:" | awk "{print \\$2}")"; '
            'echo "DF=$(df -h /sdcard 2>/dev/null | tail -n 1)"; '
            'IME=$(settings get secure default_input_method 2>/dev/null | cut -d/ -f1); '
            'echo "IME_PKG=$IME"; '
            'if [ -n "$IME" ]; then '
            '  UID_VAL=$(pm list packages -U "$IME" 2>/dev/null | head -n1 | sed -n "s/.*uid:\\([0-9]*\\).*/\\1/p"); '
            '  echo "IME_UID=$UID_VAL"; '
            'fi'
        )
        try:
            res = self.run_remote(script, timeout=8)
        except Exception as exc:
            return DeviceInfo(connected=False, error=str(exc))

        if res.returncode != 0:
            err = (res.stderr or res.stdout or f"SSH exit {res.returncode}").strip()
            return DeviceInfo(connected=False, error=err)

        kv = {}
        for line in res.stdout.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                kv[k.strip()] = v.strip()

        bat_level: Optional[int] = None
        if kv.get("BAT_LEVEL", "").isdigit():
            bat_level = int(kv["BAT_LEVEL"])
        bat_status = kv.get("BAT_STATUS", "")
        # Android BatteryManager: 2=CHARGING, 5=FULL
        charging = bat_status in ("2", "5")

        df_line = kv.get("DF", "")
        storage_summary = ""
        parts = df_line.split()
        if len(parts) >= 5:
            # Filesystem Size Used Avail Use% Mounted
            storage_summary = f"{parts[3]} free / {parts[1]} ({parts[4]} used)"

        ime_pkg = kv.get("IME_PKG") or "com.samsung.android.honeyboard"
        ime_uid = int(kv["IME_UID"]) if kv.get("IME_UID", "").isdigit() else 10185

        return DeviceInfo(
            connected=True,
            model=kv.get("MODEL") or "Samsung Android",
            android_version=kv.get("ANDROID") or "?",
            sdk=kv.get("SDK") or "?",
            battery_level=bat_level,
            battery_charging=charging,
            storage_summary=storage_summary,
            ime_pkg=ime_pkg,
            ime_uid=ime_uid,
        )

    def ensure_clipbridge_deployed(self) -> None:
        if not CLIPBRIDGE_LOCAL.exists():
            raise FileNotFoundError(f"Missing ClipBridge asset: {CLIPBRIDGE_LOCAL}")

        local_sha = hashlib.sha256(CLIPBRIDGE_LOCAL.read_bytes()).hexdigest()
        check_cmd = (
            f'if [ -f {shlex.quote(CLIPBRIDGE_REMOTE)} ] && [ -f {shlex.quote(CLIPBRIDGE_REMOTE_SHA)} ]; then '
            f'cat {shlex.quote(CLIPBRIDGE_REMOTE_SHA)}; fi'
        )
        res = self.run_remote(check_cmd, timeout=8)
        if res.returncode == 0 and res.stdout.strip() == local_sha:
            return

        scp_cmd = [
            "scp",
            "-P",
            str(self.config.port),
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            f"ControlPath={self._ctl_path()}",
            str(CLIPBRIDGE_LOCAL),
            f"{self.ssh_target()}:{CLIPBRIDGE_REMOTE}",
        ]
        up = subprocess.run(scp_cmd, capture_output=True, text=True, timeout=20, check=False)
        if up.returncode != 0:
            raise RuntimeError(f"Failed to deploy clipbridge.dex: {up.stderr.strip()}")

        fin = self.run_remote(
            f"chmod 644 {shlex.quote(CLIPBRIDGE_REMOTE)} && printf '%s' {shlex.quote(local_sha)} > {shlex.quote(CLIPBRIDGE_REMOTE_SHA)}",
            timeout=8,
        )
        if fin.returncode != 0:
            raise RuntimeError(f"Failed to finalize clipbridge.dex: {fin.stderr.strip()}")

    def list_dir(self, remote_path: str) -> List[RemoteEntry]:
        clean = remote_path.rstrip("/") or "/"
        target = clean if clean == "/" else f"{clean}/"
        res = self.run_remote(f"ls -la {shlex.quote(target)}", timeout=10)
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "Failed to list directory").strip())

        entries: List[RemoteEntry] = []
        for raw_line in res.stdout.splitlines():
            m = _LS_LINE_RE.match(raw_line.strip())
            if not m:
                continue
            perms, size_str, mod_time, name_part = m.groups()
            is_link = perms.startswith("l")
            is_dir = perms.startswith("d")
            name = name_part
            if is_link and " -> " in name_part:
                name = name_part.split(" -> ", 1)[0]
            if name in (".", ".."):
                continue

            full_path = f"/{name}" if clean == "/" else f"{clean}/{name}"
            if is_link and not is_dir:
                # Probe symlink directories cleanly when needed; assume link could be dir if common root link
                if name in ("sdcard",):
                    is_dir = True

            entries.append(
                RemoteEntry(
                    name=name,
                    path=full_path,
                    is_dir=is_dir,
                    is_link=is_link,
                    size=int(size_str),
                    modified=mod_time,
                    permissions=perms,
                )
            )

        entries.sort(key=lambda e: (not e.is_dir, e.name.lower()))
        return entries

    def mkdir_remote(self, remote_path: str) -> None:
        res = self.run_remote(f"mkdir -p {shlex.quote(remote_path)}", timeout=8)
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "mkdir failed").strip())

    def delete_remote(self, remote_paths: List[str]) -> None:
        if not remote_paths:
            return
        quoted = " ".join(shlex.quote(p) for p in remote_paths)
        res = self.run_remote(f"rm -rf {quoted}", timeout=20)
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "delete failed").strip())

    def send_to_phone(
        self,
        local_paths: List[str],
        remote_dir: str,
        progress_cb: Optional[Callable[[int, str], None]] = None,
        media_scan: bool = True,
    ) -> List[str]:
        if not local_paths:
            return []
        self.mkdir_remote(remote_dir)

        dest = remote_dir.rstrip("/") + "/"
        cmd = [
            "rsync",
            "-s",
            "-rt",
            "--no-o",
            "--no-g",
            "--no-p",
            "--omit-dir-times",
            "--inplace",
            "--no-inc-recursive",
            "--info=progress2",
            "-e",
            self.rsync_ssh_cmd(),
            *local_paths,
            f"{self.ssh_target()}:{dest}",
        ]
        self._run_rsync_with_progress(cmd, progress_cb)

        uploaded = [f"{remote_dir.rstrip('/')}/{Path(p).name}" for p in local_paths]
        if media_scan:
            self.media_scan(uploaded)
        return uploaded

    def download_from_phone(
        self,
        remote_paths: List[str],
        local_dir: str,
        progress_cb: Optional[Callable[[int, str], None]] = None,
    ) -> List[str]:
        if not remote_paths:
            return []
        local_dest = Path(local_dir)
        local_dest.mkdir(parents=True, exist_ok=True)

        sources = [f"{self.ssh_target()}:{p}" for p in remote_paths]
        cmd = [
            "rsync",
            "-s",
            "-rt",
            "--no-o",
            "--no-g",
            "--no-p",
            "--omit-dir-times",
            "--no-inc-recursive",
            "--info=progress2",
            "-e",
            self.rsync_ssh_cmd(),
            *sources,
            str(local_dest) + "/",
        ]
        self._run_rsync_with_progress(cmd, progress_cb)
        return [str(local_dest / Path(p).name) for p in remote_paths]

    def media_scan(self, remote_paths: List[str]) -> None:
        if not remote_paths:
            return
        cmds = []
        for p in remote_paths:
            qp = shlex.quote(p)
            cmds.append(
                f"content call --uri content://media/external/file --method scan_file --arg {qp} >/dev/null 2>&1 || "
                f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file://{qp} >/dev/null 2>&1"
            )
        self.run_remote(" ; ".join(cmds), timeout=10)

    def _run_rsync_with_progress(
        self,
        cmd: List[str],
        progress_cb: Optional[Callable[[int, str], None]],
    ) -> None:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        assert proc.stdout is not None
        pct_re = re.compile(r"(\d{1,3})%\s+([\d.]+\S+/s)")
        buf = ""
        while True:
            ch = proc.stdout.read(1)
            if not ch:
                break
            if ch in ("\r", "\n"):
                line = buf.strip()
                buf = ""
                if line and progress_cb:
                    m = pct_re.search(line)
                    if m:
                        progress_cb(min(100, int(m.group(1))), m.group(2))
            else:
                buf += ch
        stderr_out = proc.stderr.read() if proc.stderr else ""
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"rsync failed (exit {rc}): {stderr_out.strip()}")
        if progress_cb:
            progress_cb(100, "Done")
