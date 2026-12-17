from __future__ import annotations

import base64
import hashlib
import os
import shlex
import shutil
import subprocess
import threading
import time
from typing import Callable, Optional

from .ssh_client import CLIPBRIDGE_REMOTE, DeviceInfo, SSHBridgeClient


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


class PCClipboardBackend:
    """Reads, writes, and watches the Linux PC clipboard (Wayland wl-clipboard or X11 xclip)."""

    def __init__(self) -> None:
        self.has_wayland = bool(os.environ.get("WAYLAND_DISPLAY")) and bool(shutil.which("wl-paste")) and bool(shutil.which("wl-copy"))
        self.has_xclip = bool(shutil.which("xclip"))

    def read_text(self) -> Optional[str]:
        if self.has_xclip:
            try:
                res = subprocess.run(
                    ["xclip", "-o", "-selection", "clipboard"],
                    capture_output=True,
                    timeout=2,
                    check=False,
                )
                if res.returncode == 0:
                    return res.stdout.decode("utf-8", errors="replace")
            except Exception:
                pass
            # Never fall back to wl-paste in polling loops on GNOME Wayland,
            # because wl-paste creates a transient Wayland window ("Unknown" gear in Dock).
            return None
        if self.has_wayland:
            try:
                res = subprocess.run(
                    ["wl-paste", "--no-newline", "--type", "text/plain"],
                    capture_output=True,
                    timeout=2,
                    check=False,
                )
                if res.returncode == 0:
                    return res.stdout.decode("utf-8", errors="replace")
            except Exception:
                pass
        return None

    def write_text(self, text: str) -> bool:
        data = text.encode("utf-8")
        if self.has_wayland:
            try:
                subprocess.run(
                    ["wl-copy"],
                    input=data,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=2,
                    check=True,
                )
                return True
            except Exception:
                pass
        if self.has_xclip:
            try:
                subprocess.run(
                    ["xclip", "-i", "-selection", "clipboard"],
                    input=data,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=2,
                    check=True,
                )
                return True
            except Exception:
                pass
        return False


class ClipboardSyncEngine:
    """Bidirectional PC <-> Samsung Phone clipboard synchronizer."""

    def __init__(
        self,
        ssh_client: SSHBridgeClient,
        on_pc_clip: Optional[Callable[[str], None]] = None,
        on_phone_clip: Optional[Callable[[str, str], None]] = None,
        on_status: Optional[Callable[[str], None]] = None,
        on_log: Optional[Callable[[str], None]] = None,
        pc_reader: Optional[Callable[[], Optional[str]]] = None,
    ) -> None:
        self.ssh = ssh_client
        self.pc = PCClipboardBackend()
        self.on_pc_clip = on_pc_clip
        self.on_phone_clip = on_phone_clip
        self.on_status = on_status
        self.on_log = on_log
        self._pc_reader = pc_reader

        self._running = False
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []

        self._writer_lock = threading.Lock()
        self._writer_proc: Optional[subprocess.Popen[bytes]] = None
        self._pc_watch_proc: Optional[subprocess.Popen[bytes]] = None
        self._phone_watch_proc: Optional[subprocess.Popen[bytes]] = None

        self._ime_pkg = "com.samsung.android.honeyboard"
        self._ime_uid = 10185

        # Loop prevention hashes + timestamps
        self._state_lock = threading.Lock()
        self._ignore_pc_hash: Optional[str] = None
        self._ignore_pc_until: float = 0.0
        self._ignore_phone_hash: Optional[str] = None
        self._ignore_phone_until: float = 0.0
        self._last_pc_text: Optional[str] = None
        self._last_phone_text: Optional[str] = None

    def _log(self, msg: str) -> None:
        if self.on_log:
            self.on_log(msg)

    def _set_status(self, msg: str) -> None:
        if self.on_status:
            self.on_status(msg)

    def start(self, device_info: Optional[DeviceInfo] = None) -> None:
        if self._running:
            return
        if device_info and device_info.connected:
            self._ime_pkg = device_info.ime_pkg
            self._ime_uid = device_info.ime_uid

        self._stop_event.clear()
        self._running = True
        self._set_status("Starting clipboard sync...")

        t_pc = threading.Thread(target=self._pc_watch_loop, name="PCClipWatch", daemon=True)
        t_phone = threading.Thread(target=self._phone_watch_loop, name="PhoneClipWatch", daemon=True)
        self._threads = [t_pc, t_phone]
        t_pc.start()
        t_phone.start()

    def stop(self) -> None:
        self._running = False
        self._stop_event.set()
        if self._writer_proc is not None:
            if self._writer_proc.stdin is not None:
                try:
                    self._writer_proc.stdin.write(b"QUIT\n")
                    self._writer_proc.stdin.flush()
                    self._writer_proc.stdin.close()
                except Exception:
                    pass
            try:
                self._writer_proc.wait(timeout=1.5)
            except Exception:
                pass
        if self._phone_watch_proc is not None:
            if self._phone_watch_proc.stdin is not None:
                try:
                    self._phone_watch_proc.stdin.close()
                except Exception:
                    pass
            try:
                self._phone_watch_proc.wait(timeout=1.5)
            except Exception:
                pass
        for proc in (self._pc_watch_proc, self._phone_watch_proc, self._writer_proc):
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
        self._pc_watch_proc = None
        self._phone_watch_proc = None
        self._writer_proc = None
        self._set_status("Clipboard sync paused")

    def is_running(self) -> bool:
        return self._running

    def _ensure_writer_locked(self) -> Optional[subprocess.Popen[bytes]]:
        if self._writer_proc is not None and self._writer_proc.poll() is None:
            return self._writer_proc

        self.ssh.ensure_clipbridge_deployed()
        cmd = (
            f"su 2000 -c {shlex.quote(f'CLASSPATH={CLIPBRIDGE_REMOTE} app_process64 /system/bin ClipBridge writer com.android.shell')}"
        )
        proc = self.ssh.popen_remote(cmd, stdin_pipe=True)
        assert proc.stdout is not None
        ready_line = proc.stdout.readline().decode("utf-8", errors="replace").strip()
        if ready_line != "READY":
            err = proc.stderr.read().decode("utf-8", errors="replace").strip() if proc.stderr else ""
            proc.terminate()
            raise RuntimeError(f"ClipBridge writer failed to start ({ready_line}): {err}")
        self._writer_proc = proc
        return proc

    def push_to_phone(self, text: str) -> str:
        if not text:
            return "EMPTY"
        b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
        h = _sha256(text)
        with self._state_lock:
            self._ignore_phone_hash = h
            self._ignore_phone_until = time.monotonic() + 5.0
            self._last_phone_text = text

        with self._writer_lock:
            for attempt in range(2):
                try:
                    proc = self._ensure_writer_locked()
                    assert proc is not None and proc.stdin is not None and proc.stdout is not None
                    proc.stdin.write(f"SET:{b64}\n".encode("ascii"))
                    proc.stdin.flush()
                    resp = proc.stdout.readline().decode("utf-8", errors="replace").strip()
                    if resp in ("OK", "QUEUED"):
                        return resp
                    raise RuntimeError(f"Unexpected writer response: {resp}")
                except Exception as exc:
                    if self._writer_proc is not None:
                        try:
                            self._writer_proc.terminate()
                        except Exception:
                            pass
                        self._writer_proc = None
                    if attempt == 1:
                        raise exc
        return "ERR"

    def pull_from_phone_now(self) -> Optional[str]:
        self.ssh.ensure_clipbridge_deployed()
        cmd = (
            f"su {int(self._ime_uid)} -c "
            f"{shlex.quote(f'CLASSPATH={CLIPBRIDGE_REMOTE} app_process64 /system/bin ClipBridge get {self._ime_pkg}')}"
        )
        res = self.ssh.run_remote(cmd, timeout=10)
        b64 = res.stdout.strip()
        if not b64:
            # Fallback to shell UID
            cmd2 = f"su 2000 -c {shlex.quote(f'CLASSPATH={CLIPBRIDGE_REMOTE} app_process64 /system/bin ClipBridge get com.android.shell')}"
            res2 = self.ssh.run_remote(cmd2, timeout=10)
            b64 = res2.stdout.strip()
        if not b64:
            return None
        text = base64.b64decode(b64).decode("utf-8", errors="replace")
        if text:
            self._apply_phone_text_to_pc(text, "manual-pull")
        return text

    def _apply_phone_text_to_pc(self, text: str, source: str) -> None:
        h = _sha256(text)
        with self._state_lock:
            if self._ignore_phone_hash == h and time.monotonic() < self._ignore_phone_until:
                return
            if text == self._last_pc_text:
                return
            self._ignore_pc_hash = h
            self._ignore_pc_until = time.monotonic() + 3.0
            self._last_pc_text = text
            self._last_phone_text = text

        if self.pc.write_text(text):
            self._log(f"Clipboard Phone -> PC ({len(text)} chars, src={source})")
        if self.on_phone_clip:
            self.on_phone_clip(text, source)

    def _handle_pc_clipboard_event(self, text: str) -> None:
        if not text:
            return
        h = _sha256(text)
        with self._state_lock:
            if self._ignore_pc_hash == h and time.monotonic() < self._ignore_pc_until:
                return
            if text == self._last_pc_text:
                return
            self._last_pc_text = text

        if self.on_pc_clip:
            self.on_pc_clip(text)
        try:
            status = self.push_to_phone(text)
            if status == "QUEUED":
                self._log(f"Clipboard PC -> Phone queued until phone unlocks ({len(text)} chars)")
            else:
                self._log(f"Clipboard PC -> Phone synced ({len(text)} chars)")
        except Exception as exc:
            self._log(f"Clipboard PC -> Phone error: {exc}")

    def _pc_watch_loop(self) -> None:
        # Use injected Qt clipboard reader when available (avoids spawning wl-paste,
        # which creates a brief "Unknown" Wayland surface in GNOME Dock).
        read_fn = self._pc_reader or self.pc.read_text
        last_seen: Optional[str] = read_fn()
        if last_seen:
            with self._state_lock:
                self._last_pc_text = last_seen

        while not self._stop_event.is_set():
            try:
                text = read_fn()
                if text and text != last_seen:
                    last_seen = text
                    self._handle_pc_clipboard_event(text)
            except Exception as exc:
                self._log(f"PC clipboard watch error: {exc}")
            self._stop_event.wait(0.6)

    def _phone_watch_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.ssh.ensure_clipbridge_deployed()
                cmd = (
                    f"su {int(self._ime_uid)} -c "
                    f"{shlex.quote(f'CLASSPATH={CLIPBRIDGE_REMOTE} app_process64 /system/bin ClipBridge watch {self._ime_pkg}')}"
                )
                proc = self.ssh.popen_remote(cmd, stdin_pipe=True)
                self._phone_watch_proc = proc
                assert proc.stdout is not None
                for raw_line in proc.stdout:
                    if self._stop_event.is_set():
                        break
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if line == "WATCHING":
                        self._set_status("Clipboard sync active (PC <-> Phone)")
                        self._log("Phone clipboard watcher active")
                        continue
                    if line.startswith("CLIP:"):
                        # CLIP:<ts>:<src>:<b64>
                        parts = line.split(":", 3)
                        if len(parts) == 4:
                            _, _ts, src, b64 = parts
                            try:
                                text = base64.b64decode(b64).decode("utf-8", errors="replace")
                                if text:
                                    self._apply_phone_text_to_pc(text, src)
                            except Exception:
                                pass
                proc.wait()
            except Exception as exc:
                self._set_status(f"Clipboard reconnecting ({exc})")
                self._log(f"Phone clipboard watch reconnecting: {exc}")
            if not self._stop_event.is_set():
                self._stop_event.wait(2.5)
