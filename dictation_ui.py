#!/home/deck/Dev/dictation/venv/bin/python3
"""
Dictation — tray-only app for Steam Deck.
Left-click tray icon to start/stop recording.
Right-click tray icon to open control panel (Ctrl+C sender + quit).
"""
import math
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time

from PyQt6.QtCore import QObject, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QBrush, QColor, QCursor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QMenu, QPushButton,
    QSystemTrayIcon, QVBoxLayout, QWidget,
)

MODEL_SIZE = "base"   # tiny | base | small
LANGUAGE   = "en"     # None = auto-detect
PID_FILE   = "/tmp/dictate.pid"
ICON_SIZE  = 22

# ---------------------------------------------------------------------------
# Worker threads
# ---------------------------------------------------------------------------

class RecordThread(QThread):
    def __init__(self, wav_path: str):
        super().__init__()
        self.wav_path = wav_path
        self._proc = None

    def run(self):
        self._proc = subprocess.Popen(
            ["arecord", "-f", "cd", "-r", "16000", "-c", "1", "-t", "wav", self.wav_path],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self._proc.wait()

    def stop(self):
        if self._proc:
            self._proc.terminate()


class TranscribeThread(QThread):
    finished = pyqtSignal(str)

    def __init__(self, model, wav_path: str):
        super().__init__()
        self.model    = model
        self.wav_path = wav_path

    def run(self):
        try:
            segs, _ = self.model.transcribe(
                self.wav_path, language=LANGUAGE, vad_filter=True
            )
            text = " ".join(s.text for s in segs).strip()
        except Exception as e:
            print(f"[dictate] transcribe error: {e}", flush=True)
            text = ""
        finally:
            try:
                os.unlink(self.wav_path)
            except OSError:
                pass
        self.finished.emit(text)


# ---------------------------------------------------------------------------
# Signal bridge
# ---------------------------------------------------------------------------

class SignalBridge(QObject):
    start_sig    = pyqtSignal()
    stop_sig     = pyqtSignal()
    model_loaded = pyqtSignal()


# ---------------------------------------------------------------------------
# Control panel (right-click popup)
# ---------------------------------------------------------------------------

PANEL_STYLE = """
QWidget {
    background: #2a2a35;
    color: #eeeeee;
    font-size: 13px;
}
QPushButton {
    background: #3a3a4a;
    color: #eeeeee;
    border: 1px solid #555;
    border-radius: 5px;
    padding: 5px 10px;
}
QPushButton:hover  { background: #4a4a5a; }
QPushButton:pressed { background: #222230; }
QPushButton#send {
    background: #8b2020;
    font-weight: bold;
}
QPushButton#send:hover  { background: #a02828; }
QPushButton#send:pressed { background: #601515; }
QLabel#count {
    font-size: 16px;
    font-weight: bold;
    min-width: 28px;
    qproperty-alignment: AlignCenter;
}
"""


class ControlPanel(QWidget):
    """Floating panel for sending common keyboard shortcuts. Closes on outside click."""

    toggle_dictation = pyqtSignal()
    quit_app         = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.WindowType.Popup)
        self.setStyleSheet(PANEL_STYLE)
        self._count_c = 1
        self._count_z = 1

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(8)

        # ── Ctrl+C row ──────────────────────────────────────────────
        ctrlc_row = QHBoxLayout()
        ctrlc_row.setSpacing(6)

        btn_c_minus = QPushButton("−")
        btn_c_minus.setFixedWidth(32)
        btn_c_minus.clicked.connect(lambda: self._adjust_count("c", -1))

        self._count_c_label = QLabel(str(self._count_c))
        self._count_c_label.setObjectName("count")

        btn_c_plus = QPushButton("+")
        btn_c_plus.setFixedWidth(32)
        btn_c_plus.clicked.connect(lambda: self._adjust_count("c", +1))

        btn_send_c = QPushButton("Send Ctrl+C")
        btn_send_c.setObjectName("send")
        btn_send_c.clicked.connect(lambda: self._send_key("ctrl+c", self._count_c))

        ctrlc_row.addWidget(btn_c_minus)
        ctrlc_row.addWidget(self._count_c_label)
        ctrlc_row.addWidget(btn_c_plus)
        ctrlc_row.addSpacing(6)
        ctrlc_row.addWidget(btn_send_c)

        # ── Ctrl+Z row ──────────────────────────────────────────────
        ctrlz_row = QHBoxLayout()
        ctrlz_row.setSpacing(6)

        btn_z_minus = QPushButton("−")
        btn_z_minus.setFixedWidth(32)
        btn_z_minus.clicked.connect(lambda: self._adjust_count("z", -1))

        self._count_z_label = QLabel(str(self._count_z))
        self._count_z_label.setObjectName("count")

        btn_z_plus = QPushButton("+")
        btn_z_plus.setFixedWidth(32)
        btn_z_plus.clicked.connect(lambda: self._adjust_count("z", +1))

        btn_send_z = QPushButton("Send Ctrl+Z")
        btn_send_z.setObjectName("send")
        btn_send_z.clicked.connect(lambda: self._send_key("ctrl+z", self._count_z))

        ctrlz_row.addWidget(btn_z_minus)
        ctrlz_row.addWidget(self._count_z_label)
        ctrlz_row.addWidget(btn_z_plus)
        ctrlz_row.addSpacing(6)
        ctrlz_row.addWidget(btn_send_z)

        # ── Shortcut row ─────────────────────────────────────────────
        shortcut_row = QHBoxLayout()
        shortcut_row.setSpacing(6)

        for label, key in [
            ("Ctrl+A", "ctrl+a"),
            ("Ctrl+L", "ctrl+l"),
            ("Escape", "Escape"),
            ("Enter",  "Return"),
        ]:
            btn = QPushButton(label)
            btn.clicked.connect(lambda _=False, k=key: self._send_key(k, 1))
            shortcut_row.addWidget(btn)

        # ── Bottom row ───────────────────────────────────────────────
        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(6)

        btn_dictation = QPushButton("Toggle Dictation")
        btn_dictation.clicked.connect(self._on_toggle_dictation)

        btn_quit = QPushButton("Quit")
        btn_quit.clicked.connect(self._on_quit)

        bottom_row.addWidget(btn_dictation)
        bottom_row.addWidget(btn_quit)

        outer.addLayout(ctrlc_row)
        outer.addLayout(ctrlz_row)
        outer.addLayout(shortcut_row)
        outer.addLayout(bottom_row)
        self.adjustSize()

    def _adjust_count(self, which: str, delta: int):
        if which == "c":
            self._count_c = max(1, min(9, self._count_c + delta))
            self._count_c_label.setText(str(self._count_c))
        else:
            self._count_z = max(1, min(9, self._count_z + delta))
            self._count_z_label.setText(str(self._count_z))

    def set_target(self, window_id: str):
        self._target_window = window_id

    def _send_key(self, key: str, count: int):
        target = getattr(self, "_target_window", None)
        self.hide()
        if target:
            subprocess.run(["xdotool", "windowfocus", "--sync", target])
        for i in range(count):
            if i:
                time.sleep(0.15)
            subprocess.run(["xdotool", "key", "--clearmodifiers", key])

    def _on_toggle_dictation(self):
        self.hide()
        self.toggle_dictation.emit()

    def _on_quit(self):
        self.hide()
        self.quit_app.emit()

    # -- show near tray icon -------------------------------------------------

    def popup(self, pos):
        self.adjustSize()
        screen = QApplication.primaryScreen().availableGeometry()
        x = min(pos.x(), screen.right()  - self.width())
        y = min(pos.y(), screen.bottom() - self.height())
        self.move(x, y)
        self.show()
        self.raise_()
        QApplication.instance().installEventFilter(self)



# ---------------------------------------------------------------------------
# Tray icon rendering
# ---------------------------------------------------------------------------

def _mic_icon(bg: QColor, pulse: float = 0.0) -> QIcon:
    s  = ICON_SIZE
    px = QPixmap(s, s)
    px.fill(Qt.GlobalColor.transparent)
    p  = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    c  = s // 2

    if pulse:
        r    = int(c * (0.92 + 0.08 * math.sin(pulse)))
        glow = QColor(bg.red(), bg.green(), bg.blue(), 60)
        p.setBrush(QBrush(glow))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(c - r, c - r, r * 2, r * 2)

    p.setBrush(QBrush(bg))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(1, 1, s - 2, s - 2)

    stroke = max(1, s // 11)
    bw, bh = max(3, s // 5), max(4, s * 2 // 5)
    body   = QPainterPath()
    body.addRoundedRect(c - bw // 2, c - bh, bw, bh, bw // 2, bw // 2)
    p.setBrush(QBrush(QColor(255, 255, 255, 220)))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPath(body)

    aw = bw + stroke * 3
    p.setPen(QPen(QColor(255, 255, 255, 220), stroke))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawArc(c - aw // 2, c - bh // 2, aw, bh // 2 + stroke, 0, -180 * 16)
    p.drawLine(c, c + stroke, c, c + stroke * 3)
    p.drawLine(c - stroke * 2, c + stroke * 3, c + stroke * 2, c + stroke * 3)

    p.end()
    return QIcon(px)


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

class DictationApp:
    def __init__(self):
        self.app = QApplication(sys.argv)
        self.app.setQuitOnLastWindowClosed(False)

        FRAMES = 20
        self._ICON = {
            "idle":         _mic_icon(QColor(55,  55,  65)),
            "transcribing": _mic_icon(QColor(40,  110, 215)),
        }
        self._rec_frames  = [
            _mic_icon(QColor(210, 40, 40), pulse=2 * math.pi * i / FRAMES)
            for i in range(FRAMES)
        ]
        self._load_frames = [
            _mic_icon(QColor(int(90 + 30 * math.sin(2 * math.pi * i / FRAMES)),
                             int(90 + 30 * math.sin(2 * math.pi * i / FRAMES)), 110))
            for i in range(FRAMES)
        ]
        self._frame_idx   = 0
        self._state       = "loading"
        self._last_window = ""

        self.model        = None
        self._model_ready = threading.Event()

        # Signal bridge
        self._bridge = SignalBridge()
        self._bridge.start_sig.connect(self._on_start_signal)
        self._bridge.stop_sig.connect(self._on_stop_signal)
        self._bridge.model_loaded.connect(self._on_model_loaded)
        signal.signal(signal.SIGUSR1, lambda *_: self._bridge.start_sig.emit())
        signal.signal(signal.SIGUSR2, lambda *_: self._bridge.stop_sig.emit())
        signal.signal(signal.SIGTERM, lambda *_: self.quit())

        # Control panel
        self._panel = ControlPanel()
        self._panel.toggle_dictation.connect(self.toggle)
        self._panel.quit_app.connect(self.quit)

        # Tray
        self._tray = self._make_tray()
        self._tray.show()

        # Animation timer
        self._anim = QTimer()
        self._anim.timeout.connect(self._tick)
        self._anim.start(50)

        # Track active window so Ctrl+C always targets the right place
        self._win_poll = QTimer()
        self._win_poll.timeout.connect(self._poll_active_window)
        self._win_poll.start(500)

        # Recording state
        self._record_thread:     RecordThread     | None = None
        self._transcribe_thread: TranscribeThread | None = None
        self._wav_path: str | None = None

        with open(PID_FILE, "w") as f:
            f.write(str(os.getpid()))

        threading.Thread(target=self._load_model, daemon=True).start()

    # -- model ---------------------------------------------------------------

    def _load_model(self):
        from faster_whisper import WhisperModel
        print(f"[dictate] Loading {MODEL_SIZE} model...", flush=True)
        self.model = WhisperModel(MODEL_SIZE, device="cpu", compute_type="int8")
        self._model_ready.set()
        print("[dictate] Model ready.", flush=True)
        self._bridge.model_loaded.emit()

    def _on_model_loaded(self):
        self._set_state("idle")

    # -- tray ----------------------------------------------------------------

    def _make_tray(self) -> QSystemTrayIcon:
        tray = QSystemTrayIcon(self._load_frames[0])
        tray.setToolTip("Dictation — loading model…")

        menu = QMenu()
        open_panel = QAction("Controls…", menu)
        open_panel.triggered.connect(self._open_panel)
        menu.addAction(open_panel)
        tray.setContextMenu(menu)

        tray.activated.connect(self._on_tray_activated)
        return tray

    def _poll_active_window(self):
        r = subprocess.run(["xdotool", "getactivewindow"], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            wid = r.stdout.strip()
            # Ignore our own panel
            if wid != str(int(self._panel.winId())):
                self._last_window = wid

    def _open_panel(self):
        self._panel.set_target(self._last_window)
        self._panel.popup(QCursor.pos())

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.toggle()

    def _tick(self):
        if self._state in ("recording", "loading"):
            self._frame_idx = (self._frame_idx + 1) % len(self._rec_frames)
            if self._state == "recording":
                self._tray.setIcon(self._rec_frames[self._frame_idx])
            else:
                self._tray.setIcon(self._load_frames[self._frame_idx])

    def _set_state(self, state: str):
        self._state     = state
        self._frame_idx = 0
        tooltips = {
            "loading":      "Dictation — loading model…",
            "idle":         "Dictation — ready  (click to record)",
            "recording":    "Dictation — recording…  (click to stop)",
            "transcribing": "Dictation — transcribing…",
        }
        self._tray.setToolTip(tooltips[state])
        if state not in ("recording", "loading"):
            self._tray.setIcon(self._ICON.get(state, self._ICON["idle"]))

    # -- recording flow ------------------------------------------------------

    def toggle(self):
        if not self._model_ready.is_set():
            self._notify("Still loading model, please wait…")
            return
        if self._state == "idle":
            self._start()
        elif self._state == "recording":
            self._stop()

    def _on_start_signal(self):
        if self._model_ready.is_set() and self._state == "idle":
            self._start()

    def _on_stop_signal(self):
        if self._state == "recording":
            self._stop()

    def _start(self):
        self._wav_path = tempfile.mktemp(suffix=".wav", prefix="dictate_")
        self._record_thread = RecordThread(self._wav_path)
        self._record_thread.start()
        self._set_state("recording")
        self._notify("Recording…")

    def _stop(self):
        if self._record_thread:
            self._record_thread.stop()
            self._record_thread.wait()
            self._record_thread = None
        self._set_state("transcribing")
        self._transcribe_thread = TranscribeThread(self.model, self._wav_path)
        self._transcribe_thread.finished.connect(self._on_result)
        self._transcribe_thread.start()

    def _on_result(self, text: str):
        self._set_state("idle")
        if text:
            subprocess.run(["xdotool", "type", "--clearmodifiers", "--delay", "20", text])
            self._notify(f'"{text}"')
        else:
            self._notify("(nothing heard)")

    # -- misc ----------------------------------------------------------------

    def _notify(self, msg: str):
        subprocess.Popen(["notify-send", "-t", "2500", "-i", "microphone", "Dictation", msg])

    def quit(self):
        try:
            os.unlink(PID_FILE)
        except OSError:
            pass
        self.app.quit()

    def run(self):
        sys.exit(self.app.exec())


if __name__ == "__main__":
    DictationApp().run()
