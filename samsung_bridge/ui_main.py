from __future__ import annotations

import datetime
import subprocess
import sys
from pathlib import Path
from typing import Callable, List, Optional

from PyQt5 import QtCore, QtGui, QtWidgets

from .clipboard_sync import ClipboardSyncEngine
from .config import BridgeConfig
from .http_receiver import FileReceiverServer
from .ssh_client import DeviceInfo, RemoteEntry, SSHBridgeClient, human_size


APP_STYLE = """
QMainWindow, QWidget {
    background-color: #0f172a;
    color: #e2e8f0;
    font-family: "Inter", "Ubuntu", "Segoe UI", sans-serif;
    font-size: 13px;
}
QLabel {
    background-color: transparent;
}
QFrame#HeaderCard, QFrame#PanelCard {
    background-color: #1e293b;
    border: 1px solid #334155;
    border-radius: 10px;
}
QFrame#DropZone {
    background-color: #162238;
    border: 2px dashed #3b82f6;
    border-radius: 10px;
}
QFrame#DropZone[dragActive="true"] {
    background-color: #1d3557;
    border: 2px dashed #38bdf8;
}
QTabWidget::pane {
    border: 1px solid #334155;
    border-radius: 10px;
    background-color: #1e293b;
    top: -1px;
}
QTabBar::tab {
    background-color: #0f172a;
    color: #94a3b8;
    padding: 9px 18px;
    margin-right: 4px;
    border: 1px solid #334155;
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #1e293b;
    color: #f8fafc;
    border-bottom: 2px solid #3b82f6;
}
QPushButton {
    background-color: #334155;
    color: #f8fafc;
    border: 1px solid #475569;
    border-radius: 7px;
    padding: 7px 14px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #475569;
}
QPushButton:disabled {
    background-color: #1e293b;
    color: #64748b;
    border-color: #334155;
}
QPushButton#PrimaryBtn {
    background-color: #2563eb;
    border-color: #3b82f6;
    color: #ffffff;
}
QPushButton#PrimaryBtn:hover {
    background-color: #1d4ed8;
}
QPushButton#DangerBtn {
    background-color: #7f1d1d;
    border-color: #991b1b;
    color: #fecaca;
}
QPushButton#DangerBtn:hover {
    background-color: #991b1b;
}
QPushButton#PillBtn {
    background-color: #0f172a;
    border: 1px solid #334155;
    border-radius: 14px;
    padding: 4px 12px;
    font-size: 12px;
    color: #cbd5e1;
}
QPushButton#PillBtn:hover {
    background-color: #334155;
    color: #ffffff;
}
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit {
    background-color: #0f172a;
    color: #f8fafc;
    border: 1px solid #334155;
    border-radius: 7px;
    padding: 6px 10px;
}
QLineEdit:focus, QPlainTextEdit:focus {
    border-color: #3b82f6;
}
QTableWidget, QListWidget {
    background-color: #0f172a;
    color: #e2e8f0;
    border: 1px solid #334155;
    border-radius: 8px;
    gridline-color: #1e293b;
    selection-background-color: #1d4ed8;
    selection-color: #ffffff;
}
QHeaderView::section {
    background-color: #1e293b;
    color: #94a3b8;
    border: none;
    border-bottom: 1px solid #334155;
    padding: 6px 8px;
    font-weight: 600;
}
QProgressBar {
    background-color: #0f172a;
    border: 1px solid #334155;
    border-radius: 6px;
    text-align: center;
    color: #f8fafc;
    height: 18px;
}
QProgressBar::chunk {
    background-color: #2563eb;
    border-radius: 5px;
}
QCheckBox {
    spacing: 8px;
    color: #e2e8f0;
}
"""


def build_app_icon() -> QtGui.QIcon:
    svg_path = Path(__file__).resolve().parent / "assets" / "icon.svg"
    if svg_path.exists():
        icon = QtGui.QIcon(str(svg_path))
        if not icon.isNull():
            return icon

    pm = QtGui.QPixmap(64, 64)
    pm.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.setBrush(QtGui.QColor("#1e293b"))
    p.setPen(QtGui.QPen(QtGui.QColor("#3b82f6"), 3))
    p.drawRoundedRect(4, 4, 56, 56, 12, 12)
    p.setPen(QtGui.QPen(QtGui.QColor("#38bdf8"), 4))
    p.drawLine(18, 26, 42, 26)
    p.drawLine(22, 38, 46, 38)
    p.end()
    return QtGui.QIcon(pm)


class TaskWorker(QtCore.QThread):
    finished_ok = QtCore.pyqtSignal(object)
    failed = QtCore.pyqtSignal(str)
    progress = QtCore.pyqtSignal(int, str)

    def __init__(self, fn: Callable[..., object], *args: object, pass_progress: bool = False) -> None:
        super().__init__()
        self._fn = fn
        self._args = args
        self._pass_progress = pass_progress

    def run(self) -> None:
        try:
            if self._pass_progress:
                res = self._fn(*self._args, progress_cb=self.progress.emit)
            else:
                res = self._fn(*self._args)
            self.finished_ok.emit(res)
        except Exception as exc:
            self.failed.emit(str(exc))


class DropZoneFrame(QtWidgets.QFrame):
    paths_dropped = QtCore.pyqtSignal(list)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("DropZone")
        self.setAcceptDrops(True)
        self.setProperty("dragActive", False)

    def _set_drag(self, active: bool) -> None:
        self.setProperty("dragActive", active)
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, event: QtGui.QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            urls = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            if urls:
                self._set_drag(True)
                event.acceptProposedAction()
                return
        event.ignore()

    def dragLeaveEvent(self, event: QtGui.QDragLeaveEvent) -> None:
        self._set_drag(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QtGui.QDropEvent) -> None:
        self._set_drag(False)
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.paths_dropped.emit(paths)
            event.acceptProposedAction()
        else:
            event.ignore()


class BridgeSignals(QtCore.QObject):
    pc_clip = QtCore.pyqtSignal(str)
    phone_clip = QtCore.pyqtSignal(str, str)
    sync_status = QtCore.pyqtSignal(str)
    log_msg = QtCore.pyqtSignal(str)


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, config: BridgeConfig, start_minimized: bool = False) -> None:
        super().__init__()
        self.config = config
        self.ssh = SSHBridgeClient(config)
        self.device_info = DeviceInfo(connected=False)
        self.current_remote_dir = config.phone_inbox or "/sdcard/Download"
        self._remote_entries: List[RemoteEntry] = []
        self._active_workers: List[QtCore.QThread] = []
        self._tray_notified = False
        self._quitting = False
        self._qt_clip_cache: Optional[str] = None

        self.signals = BridgeSignals()
        self.signals.pc_clip.connect(self._on_pc_clip_signal)
        self.signals.phone_clip.connect(self._on_phone_clip_signal)
        self.signals.sync_status.connect(self._on_sync_status_signal)
        self.signals.log_msg.connect(self._append_log)

        self.clip_engine = ClipboardSyncEngine(
            self.ssh,
            on_pc_clip=self.signals.pc_clip.emit,
            on_phone_clip=self.signals.phone_clip.emit,
            on_status=self.signals.sync_status.emit,
            on_log=self.signals.log_msg.emit,
        )
        self.file_receiver = FileReceiverServer(
            self.config,
            on_log=self.signals.log_msg.emit,
        )
        self.file_receiver.start()

        self.setWindowTitle("Phone Bridge — PC ↔ Phone File & Clipboard Sync")
        self.resize(980, 700)
        self.setWindowIcon(build_app_icon())
        self.setStyleSheet(APP_STYLE)

        self._build_ui()
        self._build_tray()

        self._status_timer = QtCore.QTimer(self)
        self._status_timer.setInterval(20000)
        self._status_timer.timeout.connect(self.refresh_connection)
        self._status_timer.start()

        if self.config.auto_connect:
            QtCore.QTimer.singleShot(150, self.connect_and_start)

        if not start_minimized:
            self.show()

    def _build_ui(self) -> None:
        central = QtWidgets.QWidget()
        root = QtWidgets.QVBoxLayout(central)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(12)

        # Header card
        header = QtWidgets.QFrame()
        header.setObjectName("HeaderCard")
        hl = QtWidgets.QHBoxLayout(header)
        hl.setContentsMargins(14, 10, 14, 10)

        title_col = QtWidgets.QVBoxLayout()
        title_lbl = QtWidgets.QLabel("Phone Bridge")
        title_lbl.setStyleSheet("font-size: 17px; font-weight: 700; color: #f8fafc;")
        self.device_subtitle = QtWidgets.QLabel(
            f"Target: {self.config.user}@{self.config.host}:{self.config.port}"
        )
        self.device_subtitle.setStyleSheet("color: #94a3b8; font-size: 12px;")
        title_col.addWidget(title_lbl)
        title_col.addWidget(self.device_subtitle)
        hl.addLayout(title_col, 1)

        self.battery_lbl = QtWidgets.QLabel("Battery: --")
        self.battery_lbl.setStyleSheet(
            "background:#0f172a; border:1px solid #334155; border-radius:12px; padding:4px 10px; font-size:12px;"
        )
        self.storage_lbl = QtWidgets.QLabel("Storage: --")
        self.storage_lbl.setStyleSheet(
            "background:#0f172a; border:1px solid #334155; border-radius:12px; padding:4px 10px; font-size:12px;"
        )
        self.conn_badge = QtWidgets.QLabel("Disconnected")
        self.conn_badge.setStyleSheet(
            "background:#451a03; color:#fde68a; border:1px solid #92400e; border-radius:12px; padding:4px 12px; font-weight:600; font-size:12px;"
        )
        self.reconnect_btn = QtWidgets.QPushButton("Reconnect")
        self.reconnect_btn.clicked.connect(self.connect_and_start)

        hl.addWidget(self.battery_lbl)
        hl.addWidget(self.storage_lbl)
        hl.addWidget(self.conn_badge)
        hl.addWidget(self.reconnect_btn)
        root.addWidget(header)

        # Tabs
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setUsesScrollButtons(False)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.addTab(self._build_files_tab(), "File Share (PC ↔ Phone)")
        self.tabs.addTab(self._build_clipboard_tab(), "Clipboard Sync")
        self.tabs.addTab(self._build_settings_tab(), "Settings && Logs")
        root.addWidget(self.tabs, 1)

        self.setCentralWidget(central)

    def _build_files_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        # Dropzone
        self.drop_zone = DropZoneFrame()
        self.drop_zone.paths_dropped.connect(self.send_paths_to_phone)
        dz_lay = QtWidgets.QVBoxLayout(self.drop_zone)
        dz_lay.setContentsMargins(16, 14, 16, 14)
        dz_lay.setSpacing(8)

        dz_title = QtWidgets.QLabel("Drag & Drop Files or Folders Here to Send to Phone")
        dz_title.setAlignment(QtCore.Qt.AlignCenter)
        dz_title.setStyleSheet("font-size: 14px; font-weight: 600; color: #93c5fd;")
        dz_lay.addWidget(dz_title)

        dest_row = QtWidgets.QHBoxLayout()
        dest_row.addWidget(QtWidgets.QLabel("Phone Destination:"))
        self.phone_dest_combo = QtWidgets.QComboBox()
        self.phone_dest_combo.setEditable(True)
        for p in (
            self.config.phone_inbox,
            "/sdcard/Download",
            "/sdcard/Documents",
            "/sdcard/Pictures",
            "/sdcard/Movies",
            "/sdcard/DCIM/Camera",
        ):
            if self.phone_dest_combo.findText(p) == -1:
                self.phone_dest_combo.addItem(p)
        self.phone_dest_combo.setCurrentText(self.config.phone_inbox)
        dest_row.addWidget(self.phone_dest_combo, 1)

        send_files_btn = QtWidgets.QPushButton("Send Files...")
        send_files_btn.setObjectName("PrimaryBtn")
        send_files_btn.clicked.connect(self._pick_and_send_files)
        send_dir_btn = QtWidgets.QPushButton("Send Folder...")
        send_dir_btn.clicked.connect(self._pick_and_send_folder)
        dest_row.addWidget(send_files_btn)
        dest_row.addWidget(send_dir_btn)
        dz_lay.addLayout(dest_row)
        lay.addWidget(self.drop_zone)

        # Progress bar
        prog_row = QtWidgets.QHBoxLayout()
        self.transfer_status_lbl = QtWidgets.QLabel("Ready")
        self.transfer_status_lbl.setStyleSheet("color: #94a3b8;")
        self.transfer_prog = QtWidgets.QProgressBar()
        self.transfer_prog.setValue(0)
        open_inbox_btn = QtWidgets.QPushButton("Open PC Downloads")
        open_inbox_btn.clicked.connect(self._open_pc_inbox)
        prog_row.addWidget(self.transfer_status_lbl, 1)
        prog_row.addWidget(self.transfer_prog, 2)
        prog_row.addWidget(open_inbox_btn)
        lay.addLayout(prog_row)

        # Phone browser header
        browser_panel = QtWidgets.QFrame()
        browser_panel.setObjectName("PanelCard")
        bp_lay = QtWidgets.QVBoxLayout(browser_panel)
        bp_lay.setContentsMargins(10, 10, 10, 10)
        bp_lay.setSpacing(8)

        pills_row = QtWidgets.QHBoxLayout()
        pills_row.addWidget(QtWidgets.QLabel("Phone Browser:"))
        for label, path in (
            ("Download", "/sdcard/Download"),
            ("DCIM", "/sdcard/DCIM"),
            ("Pictures", "/sdcard/Pictures"),
            ("Documents", "/sdcard/Documents"),
            ("Movies", "/sdcard/Movies"),
            ("/sdcard", "/sdcard"),
        ):
            btn = QtWidgets.QPushButton(label)
            btn.setObjectName("PillBtn")
            btn.clicked.connect(lambda _=False, p=path: self.browse_remote(p))
            pills_row.addWidget(btn)
        pills_row.addStretch(1)
        bp_lay.addLayout(pills_row)

        nav_row = QtWidgets.QHBoxLayout()
        up_btn = QtWidgets.QPushButton("Up")
        up_btn.clicked.connect(self._browse_up)
        self.remote_path_edit = QtWidgets.QLineEdit(self.current_remote_dir)
        self.remote_path_edit.returnPressed.connect(lambda: self.browse_remote(self.remote_path_edit.text()))
        go_btn = QtWidgets.QPushButton("Go")
        go_btn.clicked.connect(lambda: self.browse_remote(self.remote_path_edit.text()))
        mkdir_btn = QtWidgets.QPushButton("New Folder")
        mkdir_btn.clicked.connect(self._create_remote_folder)
        refresh_btn = QtWidgets.QPushButton("Refresh")
        refresh_btn.clicked.connect(lambda: self.browse_remote(self.current_remote_dir))
        nav_row.addWidget(up_btn)
        nav_row.addWidget(self.remote_path_edit, 1)
        nav_row.addWidget(go_btn)
        nav_row.addWidget(mkdir_btn)
        nav_row.addWidget(refresh_btn)
        bp_lay.addLayout(nav_row)

        self.remote_table = QtWidgets.QTableWidget(0, 4)
        self.remote_table.setHorizontalHeaderLabels(["Name", "Size", "Modified", "Type"])
        self.remote_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.remote_table.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.remote_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.remote_table.verticalHeader().setVisible(False)
        hdr = self.remote_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeToContents)
        self.remote_table.cellDoubleClicked.connect(self._on_remote_double_click)
        self.remote_table.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.remote_table.customContextMenuRequested.connect(self._on_remote_context_menu)
        bp_lay.addWidget(self.remote_table, 1)

        act_row = QtWidgets.QHBoxLayout()
        dl_btn = QtWidgets.QPushButton("Download Selected to PC")
        dl_btn.setObjectName("PrimaryBtn")
        dl_btn.clicked.connect(self._download_selected)
        up_here_btn = QtWidgets.QPushButton("Upload Files to Current Folder...")
        up_here_btn.clicked.connect(self._upload_to_current_browser_dir)
        del_btn = QtWidgets.QPushButton("Delete Selected")
        del_btn.setObjectName("DangerBtn")
        del_btn.clicked.connect(self._delete_selected)
        act_row.addWidget(dl_btn)
        act_row.addWidget(up_here_btn)
        act_row.addStretch(1)
        act_row.addWidget(del_btn)
        bp_lay.addLayout(act_row)

        lay.addWidget(browser_panel, 1)
        return w

    def _build_clipboard_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        top_bar = QtWidgets.QFrame()
        top_bar.setObjectName("PanelCard")
        tb_lay = QtWidgets.QHBoxLayout(top_bar)
        tb_lay.setContentsMargins(12, 10, 12, 10)

        self.auto_clip_chk = QtWidgets.QCheckBox("Auto-Sync Clipboard (PC ↔ Phone)")
        self.auto_clip_chk.setChecked(self.config.auto_sync_clipboard)
        self.auto_clip_chk.toggled.connect(self._toggle_clipboard_sync)

        self.clip_status_lbl = QtWidgets.QLabel("Idle")
        self.clip_status_lbl.setStyleSheet("color: #38bdf8; font-weight: 600;")

        push_now_btn = QtWidgets.QPushButton("Push PC → Phone")
        push_now_btn.setObjectName("PrimaryBtn")
        push_now_btn.clicked.connect(self.push_pc_clipboard_now)

        pull_now_btn = QtWidgets.QPushButton("Pull Phone → PC")
        pull_now_btn.clicked.connect(self.pull_phone_clipboard_now)

        tb_lay.addWidget(self.auto_clip_chk)
        tb_lay.addWidget(self.clip_status_lbl, 1)
        tb_lay.addWidget(push_now_btn)
        tb_lay.addWidget(pull_now_btn)
        lay.addWidget(top_bar)

        cols = QtWidgets.QHBoxLayout()
        # Left: PC clipboard preview
        pc_box = QtWidgets.QFrame()
        pc_box.setObjectName("PanelCard")
        pc_lay = QtWidgets.QVBoxLayout(pc_box)
        pc_hdr = QtWidgets.QHBoxLayout()
        pc_hdr.addWidget(QtWidgets.QLabel("PC Clipboard Preview"))
        ref_pc_btn = QtWidgets.QPushButton("Read PC Clipboard")
        ref_pc_btn.clicked.connect(self._refresh_pc_preview)
        pc_hdr.addStretch(1)
        pc_hdr.addWidget(ref_pc_btn)
        pc_lay.addLayout(pc_hdr)
        self.pc_clip_edit = QtWidgets.QPlainTextEdit()
        self.pc_clip_edit.setPlaceholderText("Latest text copied on your Linux PC appears here...")
        pc_lay.addWidget(self.pc_clip_edit, 1)
        send_pc_txt_btn = QtWidgets.QPushButton("Send Above Text → Phone Clipboard")
        send_pc_txt_btn.setObjectName("PrimaryBtn")
        send_pc_txt_btn.clicked.connect(lambda: self._send_custom_text(self.pc_clip_edit.toPlainText()))
        pc_lay.addWidget(send_pc_txt_btn)
        cols.addWidget(pc_box, 1)

        # Right: Phone clipboard / quick send
        ph_box = QtWidgets.QFrame()
        ph_box.setObjectName("PanelCard")
        ph_lay = QtWidgets.QVBoxLayout(ph_box)
        ph_hdr = QtWidgets.QHBoxLayout()
        ph_hdr.addWidget(QtWidgets.QLabel("Phone Clipboard / Quick Send"))
        copy_ph_btn = QtWidgets.QPushButton("Copy to PC")
        copy_ph_btn.clicked.connect(self._copy_phone_preview_to_pc)
        ph_hdr.addStretch(1)
        ph_hdr.addWidget(copy_ph_btn)
        ph_lay.addLayout(ph_hdr)
        self.phone_clip_edit = QtWidgets.QPlainTextEdit()
        self.phone_clip_edit.setPlaceholderText("Latest text synced from your Samsung phone appears here (or type text to send)...")
        ph_lay.addWidget(self.phone_clip_edit, 1)
        send_ph_txt_btn = QtWidgets.QPushButton("Send Text to Phone Clipboard")
        send_ph_txt_btn.clicked.connect(lambda: self._send_custom_text(self.phone_clip_edit.toPlainText()))
        ph_lay.addWidget(send_ph_txt_btn)
        cols.addWidget(ph_box, 1)
        lay.addLayout(cols, 1)

        # History
        hist_box = QtWidgets.QFrame()
        hist_box.setObjectName("PanelCard")
        hb_lay = QtWidgets.QVBoxLayout(hist_box)
        hb_hdr = QtWidgets.QHBoxLayout()
        hb_hdr.addWidget(QtWidgets.QLabel("Synced Clipboard History (double-click to copy to PC & push to Phone)"))
        clear_hist_btn = QtWidgets.QPushButton("Clear History")
        clear_hist_btn.clicked.connect(lambda: self.clip_history.clear())
        hb_hdr.addStretch(1)
        hb_hdr.addWidget(clear_hist_btn)
        hb_lay.addLayout(hb_hdr)

        self.clip_history = QtWidgets.QListWidget()
        self.clip_history.itemDoubleClicked.connect(self._on_history_double_click)
        hb_lay.addWidget(self.clip_history, 1)
        lay.addWidget(hist_box, 1)
        return w

    def _build_settings_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        form_card = QtWidgets.QFrame()
        form_card.setObjectName("PanelCard")
        form = QtWidgets.QFormLayout(form_card)
        form.setContentsMargins(14, 14, 14, 14)
        form.setSpacing(10)

        self.host_edit = QtWidgets.QLineEdit(self.config.host)
        self.port_spin = QtWidgets.QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(self.config.port)
        self.user_edit = QtWidgets.QLineEdit(self.config.user)
        self.phone_inbox_edit = QtWidgets.QLineEdit(self.config.phone_inbox)

        pc_row = QtWidgets.QHBoxLayout()
        self.pc_inbox_edit = QtWidgets.QLineEdit(self.config.pc_inbox)
        browse_pc_btn = QtWidgets.QPushButton("Browse...")
        browse_pc_btn.clicked.connect(self._pick_pc_inbox)
        pc_row.addWidget(self.pc_inbox_edit, 1)
        pc_row.addWidget(browse_pc_btn)

        self.media_scan_chk = QtWidgets.QCheckBox("Trigger Android MediaStore scan after uploading files")
        self.media_scan_chk.setChecked(self.config.media_scan_after_upload)
        self.auto_conn_chk = QtWidgets.QCheckBox("Connect automatically on startup")
        self.auto_conn_chk.setChecked(self.config.auto_connect)
        self.start_min_chk = QtWidgets.QCheckBox("Start minimized to system tray")
        self.start_min_chk.setChecked(self.config.start_minimized)

        form.addRow("Phone SSH Host:", self.host_edit)
        form.addRow("Phone SSH Port:", self.port_spin)
        form.addRow("Phone SSH User:", self.user_edit)
        form.addRow("Default Phone Inbox:", self.phone_inbox_edit)
        form.addRow("PC Download Folder:", pc_row)
        form.addRow("", self.media_scan_chk)
        form.addRow("", self.auto_conn_chk)
        form.addRow("", self.start_min_chk)

        save_btn = QtWidgets.QPushButton("Save Settings & Reconnect")
        save_btn.setObjectName("PrimaryBtn")
        save_btn.clicked.connect(self._save_settings)
        form.addRow("", save_btn)
        lay.addWidget(form_card)

        log_card = QtWidgets.QFrame()
        log_card.setObjectName("PanelCard")
        ll = QtWidgets.QVBoxLayout(log_card)
        lh = QtWidgets.QHBoxLayout()
        lh.addWidget(QtWidgets.QLabel("Activity & Diagnostics Log"))
        clr_log = QtWidgets.QPushButton("Clear Log")
        clr_log.clicked.connect(lambda: self.log_view.clear())
        lh.addStretch(1)
        lh.addWidget(clr_log)
        ll.addLayout(lh)

        self.log_view = QtWidgets.QPlainTextEdit()
        self.log_view.setReadOnly(True)
        ll.addWidget(self.log_view, 1)
        lay.addWidget(log_card, 1)
        return w

    def _build_tray(self) -> None:
        self.tray = QtWidgets.QSystemTrayIcon(build_app_icon(), self)
        menu = QtWidgets.QMenu()

        show_act = menu.addAction("Open Samsung Bridge")
        show_act.triggered.connect(self._restore_from_tray)

        self.tray_sync_act = menu.addAction("Auto-Sync Clipboard")
        self.tray_sync_act.setCheckable(True)
        self.tray_sync_act.setChecked(self.config.auto_sync_clipboard)
        self.tray_sync_act.triggered.connect(lambda checked: self.auto_clip_chk.setChecked(checked))

        send_act = menu.addAction("Send File to Phone...")
        send_act.triggered.connect(lambda: (self._restore_from_tray(), self._pick_and_send_files()))

        pull_act = menu.addAction("Pull Phone Clipboard")
        pull_act.triggered.connect(self.pull_phone_clipboard_now)

        menu.addSeparator()
        quit_act = menu.addAction("Quit")
        quit_act.triggered.connect(self._quit_app)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        if QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def _read_qt_clipboard(self) -> Optional[str]:
        app = QtWidgets.QApplication.instance()
        if app is None:
            return None
        # Must read QClipboard on main thread via blocking queued invoke or direct if safe;
        # QApplication.clipboard().text() is safe to read, or use cached signal text.
        return self._qt_clip_cache

    def _on_qt_clipboard_changed(self) -> None:
        cb = QtWidgets.QApplication.clipboard()
        if cb is not None:
            txt = cb.text()
            if txt:
                self._qt_clip_cache = txt

    def _on_tray_activated(self, reason: QtWidgets.QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QtWidgets.QSystemTrayIcon.Trigger, QtWidgets.QSystemTrayIcon.DoubleClick):
            self._restore_from_tray()

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        if not self._quitting and QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
            event.ignore()
            self.hide()
            if not self._tray_notified:
                self._tray_notified = True
                self.tray.showMessage(
                    "Samsung Bridge",
                    "Running in background for clipboard sync. Use the tray icon to reopen or quit.",
                    QtWidgets.QSystemTrayIcon.Information,
                    2500,
                )
            return
        self.clip_engine.stop()
        super().closeEvent(event)

    def _quit_app(self) -> None:
        self._quitting = True
        self.clip_engine.stop()
        self.file_receiver.stop()
        self.tray.hide()
        QtWidgets.QApplication.quit()

    def _run_worker(
        self,
        fn: Callable[..., object],
        *args: object,
        on_ok: Optional[Callable[[object], None]] = None,
        on_err: Optional[Callable[[str], None]] = None,
        on_prog: Optional[Callable[[int, str], None]] = None,
        pass_progress: bool = False,
    ) -> None:
        worker = TaskWorker(fn, *args, pass_progress=pass_progress)
        self._active_workers.append(worker)

        def _cleanup() -> None:
            if worker in self._active_workers:
                self._active_workers.remove(worker)
            worker.deleteLater()

        if on_ok:
            worker.finished_ok.connect(on_ok)
        if on_err:
            worker.failed.connect(on_err)
        if on_prog:
            worker.progress.connect(on_prog)
        worker.finished.connect(_cleanup)
        worker.start()

    def _append_log(self, msg: str) -> None:
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        self.log_view.appendPlainText(f"[{ts}] {msg}")

    def connect_and_start(self) -> None:
        self.conn_badge.setText("Connecting...")
        self.conn_badge.setStyleSheet(
            "background:#451a03; color:#fde68a; border:1px solid #92400e; border-radius:12px; padding:4px 12px; font-weight:600; font-size:12px;"
        )
        self._append_log(f"Connecting to {self.config.user}@{self.config.host}:{self.config.port}...")

        def _task() -> DeviceInfo:
            info = self.ssh.check_connection()
            if info.connected:
                self.ssh.ensure_clipbridge_deployed()
            return info

        def _ok(res: object) -> None:
            info = res  # type: ignore[assignment]
            assert isinstance(info, DeviceInfo)
            self._apply_device_info(info)
            if info.connected:
                self.browse_remote(self.current_remote_dir)
                if self.auto_clip_chk.isChecked():
                    self.clip_engine.start(info)

        def _err(err: str) -> None:
            self._apply_device_info(DeviceInfo(connected=False, error=err))

        self._run_worker(_task, on_ok=_ok, on_err=_err)

    def refresh_connection(self) -> None:
        self._run_worker(self.ssh.check_connection, on_ok=lambda r: self._apply_device_info(r))  # type: ignore[arg-type]

    def _apply_device_info(self, info: DeviceInfo) -> None:
        self.device_info = info
        if info.connected:
            self.conn_badge.setText("Connected")
            self.conn_badge.setStyleSheet(
                "background:#064e3b; color:#a7f3d0; border:1px solid #059669; border-radius:12px; padding:4px 12px; font-weight:600; font-size:12px;"
            )
            self.device_subtitle.setText(
                f"{info.model} · Android {info.android_version} (SDK {info.sdk}) · {self.config.user}@{self.config.host}:{self.config.port}"
            )
            if info.battery_level is not None:
                chg = " (Charging)" if info.battery_charging else ""
                self.battery_lbl.setText(f"Battery: {info.battery_level}%{chg}")
            if info.storage_summary:
                self.storage_lbl.setText(f"Storage: {info.storage_summary}")
            self.tray.setToolTip(f"Samsung Bridge — {info.model} Connected")
        else:
            self.conn_badge.setText("Offline")
            self.conn_badge.setStyleSheet(
                "background:#7f1d1d; color:#fecaca; border:1px solid #dc2626; border-radius:12px; padding:4px 12px; font-weight:600; font-size:12px;"
            )
            self.device_subtitle.setText(
                f"Disconnected ({self.config.user}@{self.config.host}:{self.config.port})"
            )
            if info.error:
                self._append_log(f"Connection failed: {info.error}")
            self.tray.setToolTip("Samsung Bridge — Offline")

    # ---- File Share & Remote Browser ----

    def browse_remote(self, path: str) -> None:
        target = path.strip() or "/sdcard"
        self.remote_path_edit.setText(target)

        def _ok(res: object) -> None:
            entries = res  # type: ignore[assignment]
            assert isinstance(entries, list)
            self.current_remote_dir = target
            self.remote_path_edit.setText(target)
            self._remote_entries = entries
            self.remote_table.setRowCount(len(entries))
            for row, entry in enumerate(entries):
                icon_prefix = "[DIR] " if entry.is_dir else ""
                name_item = QtWidgets.QTableWidgetItem(f"{icon_prefix}{entry.name}")
                size_item = QtWidgets.QTableWidgetItem("--" if entry.is_dir else human_size(entry.size))
                mod_item = QtWidgets.QTableWidgetItem(entry.modified)
                kind_item = QtWidgets.QTableWidgetItem("Folder" if entry.is_dir else (Path(entry.name).suffix.upper().lstrip(".") or "File"))
                self.remote_table.setItem(row, 0, name_item)
                self.remote_table.setItem(row, 1, size_item)
                self.remote_table.setItem(row, 2, mod_item)
                self.remote_table.setItem(row, 3, kind_item)

        self._run_worker(
            self.ssh.list_dir,
            target,
            on_ok=_ok,
            on_err=lambda e: self._append_log(f"Browse failed ({target}): {e}"),
        )

    def _browse_up(self) -> None:
        p = Path(self.current_remote_dir.rstrip("/") or "/")
        parent = str(p.parent) if str(p) != "/" else "/"
        self.browse_remote(parent)

    def _on_remote_double_click(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._remote_entries):
            entry = self._remote_entries[row]
            if entry.is_dir:
                self.browse_remote(entry.path)

    def _on_remote_context_menu(self, pos: QtCore.QPoint) -> None:
        selected = self._selected_remote_entries()
        menu = QtWidgets.QMenu(self)
        if selected:
            if len(selected) == 1 and selected[0].is_dir:
                open_act = menu.addAction("Open Folder")
                open_act.triggered.connect(lambda: self.browse_remote(selected[0].path))
            send_pc_act = menu.addAction(f"Send to PC ({len(selected)} item{'s' if len(selected) > 1 else ''})")
            send_pc_act.triggered.connect(self._download_selected)
            menu.addSeparator()
            del_act = menu.addAction("Delete on Phone")
            del_act.triggered.connect(self._delete_selected)
            menu.addSeparator()
        ref_act = menu.addAction("Refresh")
        ref_act.triggered.connect(lambda: self.browse_remote(self.current_remote_dir))
        menu.exec_(self.remote_table.viewport().mapToGlobal(pos))

    def _selected_remote_entries(self) -> List[RemoteEntry]:
        rows = sorted({idx.row() for idx in self.remote_table.selectionModel().selectedRows()})
        return [self._remote_entries[r] for r in rows if 0 <= r < len(self._remote_entries)]

    def _pick_and_send_files(self) -> None:
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(self, "Select Files to Send to Samsung Phone")
        if files:
            self.send_paths_to_phone(files, self.phone_dest_combo.currentText().strip())

    def _pick_and_send_folder(self) -> None:
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Select Folder to Send to Samsung Phone")
        if folder:
            self.send_paths_to_phone([folder], self.phone_dest_combo.currentText().strip())

    def _upload_to_current_browser_dir(self) -> None:
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, f"Upload Files to {self.current_remote_dir}"
        )
        if files:
            self.send_paths_to_phone(files, self.current_remote_dir)

    def send_paths_to_phone(self, paths: List[str], remote_dir: Optional[str] = None) -> None:
        dest = (remote_dir or self.phone_dest_combo.currentText()).strip() or "/sdcard/Download"
        self.transfer_prog.setValue(0)
        self.transfer_status_lbl.setText(f"Sending {len(paths)} item(s) -> {dest}...")
        self._append_log(f"Sending {len(paths)} item(s) to {dest}")

        def _prog(pct: int, speed: str) -> None:
            self.transfer_prog.setValue(pct)
            self.transfer_status_lbl.setText(f"Uploading to phone: {pct}% ({speed})")

        def _ok(_res: object) -> None:
            self.transfer_prog.setValue(100)
            self.transfer_status_lbl.setText(f"Sent {len(paths)} item(s) to {dest}")
            self._append_log(f"Upload complete -> {dest}")
            if self.current_remote_dir.rstrip("/") == dest.rstrip("/"):
                self.browse_remote(self.current_remote_dir)

        def _err(err: str) -> None:
            self.transfer_status_lbl.setText("Upload failed")
            self._append_log(f"Upload error: {err}")
            QtWidgets.QMessageBox.warning(self, "Upload Error", err)

        self._run_worker(
            self.ssh.send_to_phone,
            paths,
            dest,
            media_scan=self.config.media_scan_after_upload,
            pass_progress=True,
            on_prog=_prog,
            on_ok=_ok,
            on_err=_err,
        )

    def _download_selected(self) -> None:
        selected = self._selected_remote_entries()
        if not selected:
            QtWidgets.QMessageBox.information(self, "Download", "Select one or more files/folders in the Phone Browser first.")
            return

        dest = self.config.pc_inbox
        remote_paths = [e.path for e in selected]
        self.transfer_prog.setValue(0)
        self.transfer_status_lbl.setText(f"Downloading {len(remote_paths)} item(s) -> {dest}...")
        self._append_log(f"Downloading {remote_paths} to {dest}")

        def _prog(pct: int, speed: str) -> None:
            self.transfer_prog.setValue(pct)
            self.transfer_status_lbl.setText(f"Downloading to PC: {pct}% ({speed})")

        def _ok(_res: object) -> None:
            self.transfer_prog.setValue(100)
            self.transfer_status_lbl.setText(f"Downloaded {len(remote_paths)} item(s) to {dest}")
            self._append_log(f"Download complete -> {dest}")

        def _err(err: str) -> None:
            self.transfer_status_lbl.setText("Download failed")
            self._append_log(f"Download error: {err}")
            QtWidgets.QMessageBox.warning(self, "Download Error", err)

        self._run_worker(
            self.ssh.download_from_phone,
            remote_paths,
            dest,
            pass_progress=True,
            on_prog=_prog,
            on_ok=_ok,
            on_err=_err,
        )

    def _create_remote_folder(self) -> None:
        name, ok = QtWidgets.QInputDialog.getText(self, "New Folder on Phone", "Folder name:")
        if ok and name.strip():
            target = f"{self.current_remote_dir.rstrip('/')}/{name.strip()}"
            self._run_worker(
                self.ssh.mkdir_remote,
                target,
                on_ok=lambda _: self.browse_remote(self.current_remote_dir),
                on_err=lambda e: QtWidgets.QMessageBox.warning(self, "Error", e),
            )

    def _delete_selected(self) -> None:
        selected = self._selected_remote_entries()
        if not selected:
            return
        names = ", ".join(e.name for e in selected[:5])
        if len(selected) > 5:
            names += f" (+{len(selected) - 5} more)"
        reply = QtWidgets.QMessageBox.question(
            self,
            "Delete on Phone",
            f"Permanently delete {len(selected)} item(s) from phone?\n\n{names}",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
        )
        if reply == QtWidgets.QMessageBox.Yes:
            paths = [e.path for e in selected]
            self._run_worker(
                self.ssh.delete_remote,
                paths,
                on_ok=lambda _: self.browse_remote(self.current_remote_dir),
                on_err=lambda e: QtWidgets.QMessageBox.warning(self, "Delete Error", e),
            )

    def _open_pc_inbox(self) -> None:
        p = Path(self.config.pc_inbox)
        p.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["xdg-open", str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # ---- Clipboard Sync ----

    def _toggle_clipboard_sync(self, enabled: bool) -> None:
        self.config.auto_sync_clipboard = enabled
        self.config.save()
        if hasattr(self, "tray_sync_act"):
            self.tray_sync_act.setChecked(enabled)
        if enabled:
            self.clip_engine.start(self.device_info)
        else:
            self.clip_engine.stop()

    def _on_sync_status_signal(self, status: str) -> None:
        self.clip_status_lbl.setText(status)

    def _on_pc_clip_signal(self, text: str) -> None:
        self.pc_clip_edit.setPlainText(text)
        self._add_history_item("PC → Phone", text)

    def _on_phone_clip_signal(self, text: str, src: str) -> None:
        self.phone_clip_edit.setPlainText(text)
        self._add_history_item(f"Phone → PC ({src})", text)

    def _add_history_item(self, direction: str, text: str) -> None:
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        preview = text.replace("\n", " ").strip()
        if len(preview) > 90:
            preview = preview[:87] + "..."
        item = QtWidgets.QListWidgetItem(f"[{ts}] [{direction}] {preview}")
        item.setData(QtCore.Qt.UserRole, text)
        self.clip_history.insertItem(0, item)
        while self.clip_history.count() > 30:
            self.clip_history.takeItem(self.clip_history.count() - 1)

    def _on_history_double_click(self, item: QtWidgets.QListWidgetItem) -> None:
        text = item.data(QtCore.Qt.UserRole)
        if isinstance(text, str) and text:
            self.clip_engine.pc.write_text(text)
            self.pc_clip_edit.setPlainText(text)
            self._send_custom_text(text)

    def _refresh_pc_preview(self) -> None:
        text = self.clip_engine.pc.read_text() or ""
        self.pc_clip_edit.setPlainText(text)

    def _copy_phone_preview_to_pc(self) -> None:
        text = self.phone_clip_edit.toPlainText()
        if text:
            self.clip_engine.pc.write_text(text)
            self._append_log("Copied phone preview text to PC clipboard")

    def _send_custom_text(self, text: str) -> None:
        if not text:
            return
        self._run_worker(
            self.clip_engine.push_to_phone,
            text,
            on_ok=lambda status: (
                self.phone_clip_edit.setPlainText(text),
                self._append_log(f"Pushed text to phone clipboard ({status})"),
            ),
            on_err=lambda e: QtWidgets.QMessageBox.warning(self, "Clipboard Push Error", e),
        )

    def push_pc_clipboard_now(self) -> None:
        text = self.clip_engine.pc.read_text()
        if not text:
            self._append_log("PC clipboard is empty or non-text")
            return
        self.pc_clip_edit.setPlainText(text)
        self._send_custom_text(text)

    def pull_phone_clipboard_now(self) -> None:
        def _ok(res: object) -> None:
            if not res:
                self._append_log("Phone clipboard is empty or screen is locked")
            else:
                self.phone_clip_edit.setPlainText(str(res))

        self._run_worker(
            self.clip_engine.pull_from_phone_now,
            on_ok=_ok,
            on_err=lambda e: self._append_log(f"Pull clipboard error: {e}"),
        )

    # ---- Settings ----

    def _pick_pc_inbox(self) -> None:
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Select PC Download Folder", self.pc_inbox_edit.text())
        if folder:
            self.pc_inbox_edit.setText(folder)

    def _save_settings(self) -> None:
        self.config.host = self.host_edit.text().strip() or "192.168.1.23"
        self.config.port = int(self.port_spin.value())
        self.config.user = self.user_edit.text().strip() or "root"
        self.config.phone_inbox = self.phone_inbox_edit.text().strip() or "/sdcard/Download"
        self.config.pc_inbox = self.pc_inbox_edit.text().strip() or str(Path.home() / "Downloads" / "SamsungBridge")
        self.config.media_scan_after_upload = self.media_scan_chk.isChecked()
        self.config.auto_connect = self.auto_conn_chk.isChecked()
        self.config.start_minimized = self.start_min_chk.isChecked()
        self.config.save()

        self.ssh.update_config(self.config)
        self.clip_engine.stop()
        self.connect_and_start()


def launch_gui(config: BridgeConfig, start_minimized: bool = False) -> int:
    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName("Phone Bridge")
    app.setDesktopFileName("samsung-bridge")
    app.setQuitOnLastWindowClosed(False)
    win = MainWindow(config, start_minimized=start_minimized)
    win._qt_clip_cache = QtWidgets.QApplication.clipboard().text() or None
    QtWidgets.QApplication.clipboard().dataChanged.connect(win._on_qt_clipboard_changed)
    return app.exec_()
