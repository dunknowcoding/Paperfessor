"""Paperfessor GUI - a single-file PyQt6 window with the essentials:

- Token dashboard (per-agent usage with live updates)
- Settings (provider, model, thinking, max input/output tokens)
- A simple "Direction" tab that kicks off a run in a background thread
- Console tab that streams the run log

Tab splitting into separate files was tried and reverted; the GUI
is small enough to live in one place. Add more tabs here as needed.
"""

from __future__ import annotations

from contextlib import closing
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QMainWindow, QPlainTextEdit, QProgressBar, QPushButton,
    QScrollArea, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from paperfessor._meta import __version__
from paperfessor.config import Depth, Settings, Theme, load_settings
from paperfessor.gui.theme import palette_for, stylesheet
from paperfessor.i18n import t

logger = logging.getLogger(__name__)


class _Tab(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self._build()

    def _build(self) -> None:  # pragma: no cover - subclasses override
        ...


class _DirectionTab(_Tab):
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        title = QLabel("Paperfessor")
        title.setObjectName("sectionTitle")
        title.setStyleSheet("font-size: 18pt; font-weight: 600;")
        layout.addWidget(title)

        sub = QLabel(t("app.tagline"))
        sub.setObjectName("muted")
        layout.addWidget(sub)

        form = QFormLayout()
        self._direction = QLineEdit()
        self._direction.setPlaceholderText(t("direction.placeholder"))
        form.addRow(QLabel("Direction:"), self._direction)

        self._depth = QComboBox()
        for v, lbl in (("shallow", "Shallow"), ("normal", "Normal"), ("deep", "Deep")):
            self._depth.addItem(lbl, v)
        form.addRow(QLabel("Depth:"), self._depth)

        layout.addLayout(form)
        self._start = QPushButton("Generate")
        layout.addWidget(self._start)
        layout.addStretch(1)
        self._feedback = QLabel()
        layout.insertWidget(layout.count() - 1, self._feedback)

    def get_direction(self) -> str:
        return self._direction.text().strip()

    def get_depth(self) -> str:
        return self._depth.currentData() or "normal"


class _ConsoleTab(_Tab):
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        self._console = QPlainTextEdit()
        self._console.setReadOnly(True)
        self._console.setStyleSheet(
            "font-family: 'Cascadia Code', 'Consolas', monospace;"
        )
        layout.addWidget(self._console, 1)

    def log(self, line: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self._console.appendPlainText(f"[{ts}] {line}")


class _SettingsTab(_Tab):
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        s = load_settings()

        # Provider + model
        provider_box = QGroupBox("LLM provider")
        pf = QFormLayout(provider_box)
        self._provider = QComboBox()
        from paperfessor.llm.providers import list_providers
        for info in list_providers():
            self._provider.addItem(f"{info.name} ({info.slug})", info.slug)
        # Select the configured provider.
        idx = self._provider.findData(s.provider.value)
        if idx >= 0:
            self._provider.setCurrentIndex(idx)
        pf.addRow(QLabel("Provider:"), self._provider)

        self._model = QLineEdit(s.model)
        pf.addRow(QLabel("Default model:"), self._model)
        self._phd = QLineEdit(s.phd_model)
        pf.addRow(QLabel("PhD model:"), self._phd)
        self._ms = QLineEdit(s.ms_model)
        pf.addRow(QLabel("MS model:"), self._ms)
        self._ug = QLineEdit(s.ug_model)
        pf.addRow(QLabel("UG model:"), self._ug)

        # Switching provider defaults every model field to that
        # provider's latest catalogue model, so the user always starts
        # from a valid, current model and can then edit it.
        def _on_provider_changed() -> None:
            from paperfessor.llm.providers import get_provider_info
            info = get_provider_info(self._provider.currentData() or "")
            if info:
                for w in (self._model, self._phd, self._ms, self._ug):
                    w.setText(info.default_model)
                self._base_url.setPlaceholderText(info.base_url_hint or "")
        self._provider.currentIndexChanged.connect(lambda _i: _on_provider_changed())

        self._base_url = QLineEdit(s.base_url or "")
        pf.addRow(QLabel("Base URL:"), self._base_url)

        self._thinking = QComboBox()
        self._thinking.addItem("Thinking on (adaptive)", True)
        self._thinking.addItem("Thinking off (disabled)", False)
        self._thinking.setCurrentIndex(0 if s.thinking_mode else 1)
        pf.addRow(QLabel("Thinking mode:"), self._thinking)

        self._max_input = QSpinBox()
        self._max_input.setRange(1024, 1_000_000)
        self._max_input.setSingleStep(10_000)
        self._max_input.setValue(s.max_input_tokens)
        pf.addRow(QLabel("Max input tokens:"), self._max_input)

        self._max_output = QSpinBox()
        self._max_output.setRange(256, 128_000)
        self._max_output.setSingleStep(1024)
        self._max_output.setValue(s.default_max_tokens)
        pf.addRow(QLabel("Max output tokens:"), self._max_output)

        layout.addWidget(provider_box)

        # Coordination bounds — full user control over every agent
        # loop (mirrors the CLI --max-* flags).
        coord_box = QGroupBox("Coordination")
        cf = QFormLayout(coord_box)
        self._max_llm_calls = QSpinBox()
        self._max_llm_calls.setRange(5, 1000)
        self._max_llm_calls.setValue(getattr(s, "max_llm_calls", 80))
        cf.addRow(QLabel("LLM call budget / run:"), self._max_llm_calls)
        self._max_method_rounds = QSpinBox()
        self._max_method_rounds.setRange(1, 10)
        self._max_method_rounds.setValue(getattr(s, "max_method_rounds", 3))
        cf.addRow(QLabel("Method improvement rounds:"), self._max_method_rounds)
        self._max_ug_rounds = QSpinBox()
        self._max_ug_rounds.setRange(1, 10)
        self._max_ug_rounds.setValue(getattr(s, "max_ug_rounds", 4))
        cf.addRow(QLabel("UG code-fix rounds:"), self._max_ug_rounds)
        self._max_inspection_rounds = QSpinBox()
        self._max_inspection_rounds.setRange(1, 10)
        self._max_inspection_rounds.setValue(getattr(s, "max_inspection_rounds", 3))
        cf.addRow(QLabel("Paper self-inspection rounds:"), self._max_inspection_rounds)
        layout.addWidget(coord_box)

        layout.addStretch(1)
        self._apply_button = QPushButton("Apply to this session")
        layout.insertWidget(layout.count() - 1, self._apply_button)

    def apply(self) -> Settings:
        from paperfessor.config import ProviderName
        s = load_settings()
        try:
            s.provider = ProviderName(self._provider.currentData() or "minimax")
        except ValueError:
            pass
        s.model = self._model.text().strip() or "MiniMax-M3"
        s.phd_model = self._phd.text().strip() or "MiniMax-M3"
        s.ms_model = self._ms.text().strip() or "MiniMax-M3"
        s.ug_model = self._ug.text().strip() or "MiniMax-M3"
        s.base_url = self._base_url.text().strip() or None
        s.thinking_mode = bool(self._thinking.currentData())
        s.disable_reasoning = not s.thinking_mode
        s.max_input_tokens = self._max_input.value()
        s.default_max_tokens = self._max_output.value()
        s.max_llm_calls = self._max_llm_calls.value()
        s.max_method_rounds = self._max_method_rounds.value()
        s.max_ug_rounds = self._max_ug_rounds.value()
        s.max_inspection_rounds = self._max_inspection_rounds.value()
        return s


class _TokensTab(_Tab):
    """Real-time token dashboard."""

    _ROLE_LABELS = (
        ("director", "Director"), ("innovator", "Innovator"),
        ("scout", "Scout"), ("surveyor", "Surveyor"), ("writer", "Writer"),
        ("architect", "Architect"), ("coder", "Coder"),
        ("experimenter", "Experimenter"), ("optimizer", "Optimizer"),
        ("comparator", "Comparator"), ("visualizer", "Visualizer"),
        ("data_curator", "Data Curator"), ("reviewer", "Reviewer"),
        ("memory_curator", "Memory Curator"), ("integrator", "Integrator"),
    )
    _GROUP_LABELS = {"phd": "PhD", "ms": "MS", "ug": "UG"}

    def _build(self) -> None:
        outer = QVBoxLayout(self)

        # Aggregate
        self._agg_box = QGroupBox(t("tokens.aggregate"))
        agg = QFormLayout(self._agg_box)
        self._agg: dict[str, QLabel] = {}
        for k in ("prompt", "completion", "total", "calls"):
            v = QLabel("0")
            v.setStyleSheet("font-size: 18pt; font-weight: 600;")
            self._agg[k] = v
            agg.addRow(QLabel(t(f"tokens.col_{k}")), v)
        outer.addWidget(self._agg_box)

        # By group
        self._group_box = QGroupBox(t("tokens.by_group"))
        gv = QVBoxLayout(self._group_box)
        self._group_rows: dict[str, tuple[QLabel, QProgressBar, QLabel]] = {}
        for g in ("phd", "ms", "ug"):
            row = QHBoxLayout()
            name = QLabel(self._GROUP_LABELS[g])
            name.setMinimumWidth(80)
            name.setStyleSheet("font-weight: 600;")
            bar = QProgressBar()
            bar.setRange(0, 100)
            note = QLabel("0 tok")
            row.addWidget(name)
            row.addWidget(bar, 1)
            row.addWidget(note)
            wrap = QWidget()
            wrap.setLayout(row)
            gv.addWidget(wrap)
            self._group_rows[g] = (name, bar, note)
        outer.addWidget(self._group_box)

        # Per-role
        self._role_box = QGroupBox(t("tokens.by_role"))
        rv = QVBoxLayout(self._role_box)
        self._role_rows: dict[str, tuple[QLabel, QProgressBar, QLabel]] = {}
        for role_key, role_label in self._ROLE_LABELS:
            row = QHBoxLayout()
            name = QLabel(role_label)
            name.setMinimumWidth(120)
            bar = QProgressBar()
            bar.setRange(0, 100)
            note = QLabel("0 calls")
            row.addWidget(name)
            row.addWidget(bar, 1)
            row.addWidget(note)
            wrap = QWidget()
            wrap.setLayout(row)
            rv.addWidget(wrap)
            self._role_rows[role_key] = (name, bar, note)
        outer.addWidget(self._role_box, 1)

        # Reset button
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self._reset = QPushButton(t("tokens.reset_button"))
        bottom.addWidget(self._reset)
        outer.addLayout(bottom)

    def apply_snapshot(self, snap: dict[str, Any]) -> None:
        totals = snap.get("totals") or {}
        for k, label in self._agg.items():
            v = int(totals.get(k, 0))
            label.setText(f"{v:,}")
        groups = snap.get("groups") or {}
        max_total = max(
            (int(g.get("total", 0)) for g in groups.values()), default=0
        )
        for g, (_, bar, note) in self._group_rows.items():
            bucket = groups.get(g) or {}
            t_total = int(bucket.get("total", 0))
            calls = int(bucket.get("calls", 0))
            bar.setRange(0, max(max_total, 1))
            bar.setValue(t_total)
            note.setText(f"{t_total:,} tok / {calls} calls")
        roles = snap.get("roles") or {}
        max_role = max(
            (int(r.get("total", 0)) for r in roles.values()), default=0
        )
        for r, (_, bar, note) in self._role_rows.items():
            bucket = roles.get(r) or {}
            t_total = int(bucket.get("total", 0))
            calls = int(bucket.get("calls", 0))
            bar.setRange(0, max(max_role, 1))
            bar.setValue(t_total)
            note.setText(f"{calls} calls")


class _PaperTab(_Tab):
    """Renders the generated paper PDF page by page (pypdfium2).

    Falls back to showing ``paper.md`` as text when no PDF exists.
    """

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        self._path_label = QLabel("(no paper loaded)")
        self._path_label.setObjectName("muted")
        self._refresh = QPushButton("Reload paper")
        self._refresh.clicked.connect(self.reload)
        bar.addWidget(self._path_label, 1)
        bar.addWidget(self._refresh)
        layout.addLayout(bar)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._pages_holder = QWidget()
        self._pages_layout = QVBoxLayout(self._pages_holder)
        self._pages_layout.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self._scroll.setWidget(self._pages_holder)
        layout.addWidget(self._scroll, 1)

    def _clear(self) -> None:
        while self._pages_layout.count():
            item = self._pages_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def reload(self) -> None:
        from paperfessor.workspace import workspace_dir
        body = workspace_dir() / "paper" / "body"
        pdf = body / "paper.pdf"
        md = body / "paper.md"
        self._clear()
        failed_pdf = False
        if pdf.is_file():
            self._path_label.setText(str(pdf))
            try:
                import pypdfium2 as pdfium
                with closing(pdfium.PdfDocument(str(pdf))) as doc:
                    if not len(doc):
                        raise ValueError("Empty PDF")
                    for i in range(len(doc)):
                        pil = doc[i].render(scale=1.5).to_pil()
                        img = QImage(
                            pil.tobytes("raw", "RGB"), pil.width, pil.height,
                            pil.width * 3, QImage.Format.Format_RGB888,
                        )
                        page_label = QLabel()
                        page_label.setPixmap(QPixmap.fromImage(img))
                        page_label.setStyleSheet(
                            "background: white; border: 1px solid #888; margin: 6px;"
                        )
                        self._pages_layout.addWidget(page_label)
                return
            except Exception as exc:  # noqa: BLE001
                self._clear()
                failed_pdf = True
                logger.warning("PDF render failed: %s", exc)
        if md.is_file():
            self._path_label.setText("PDF unavailable. Showing paper.md" if failed_pdf else str(md))
            viewer = QPlainTextEdit()
            viewer.setReadOnly(True)
            try:
                viewer.setPlainText(md.read_text(encoding="utf-8"))
            except (OSError, UnicodeError) as exc:
                self._path_label.setText("Cannot read paper.md. Check the file and reload.")
                logger.warning("Markdown preview failed: %s", exc)
                viewer.deleteLater()
                return
            self._pages_layout.addWidget(viewer)
        elif failed_pdf:
            self._path_label.setText("Cannot open paper.pdf. Check the file and reload.")
        else:
            self._path_label.setText("(no paper yet — run a direction first)")


class _ProgressTab(_Tab):
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        title = QLabel("Live progress")
        title.setObjectName("sectionTitle")
        title.setStyleSheet("font-size: 14pt; font-weight: 600;")
        layout.addWidget(title)
        self._lines = QPlainTextEdit()
        self._lines.setReadOnly(True)
        layout.addWidget(self._lines, 1)

    def log(self, line: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self._lines.appendPlainText(f"[{ts}] {line}")


class _PaperfessorWindow(QMainWindow):
    """Top-level window: tab widget, status bar, live token dashboard."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"Paperfessor {__version__}")
        area = self.screen().availableGeometry()
        self.resize(min(1320, area.width() - 32), min(840, area.height() - 64))
        s = load_settings()
        self._settings = s
        self.setStyleSheet(stylesheet(palette_for(s.theme.value if hasattr(s.theme, "value") else str(s.theme)), s.font_size))

        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)

        self.direction_tab = _DirectionTab()
        self.tokens_tab = _TokensTab()
        self.settings_tab = _SettingsTab()
        self.console_tab = _ConsoleTab()
        self.progress_tab = _ProgressTab()
        self.paper_tab = _PaperTab()

        self._tab_indices: dict[str, int] = {}
        for key, widget, label in (
            ("direction", self.direction_tab, t("tabs.direction")),
            ("paper", self.paper_tab, t("tabs.paper")),
            ("tokens", self.tokens_tab, t("tabs.tokens")),
            ("progress", self.progress_tab, t("tabs.progress")),
            ("console", self.console_tab, t("tabs.console")),
            ("settings", self.settings_tab, t("tabs.settings")),
        ):
            # A hidden tab's minimum height also constrains the main window.
            if key in ("tokens", "settings"):
                scroll = QScrollArea()
                scroll.setWidgetResizable(True)
                scroll.setWidget(widget)
                widget = scroll
            self._tab_indices[key] = self.tabs.addTab(widget, label)

        self.direction_tab._depth.setCurrentIndex(self.direction_tab._depth.findData(s.depth.value))
        self.direction_tab._start.clicked.connect(self._on_start)
        self.settings_tab._apply_button.clicked.connect(
            lambda: self._on_settings_applied(self.settings_tab.apply())
        )

        # Cross-thread handoff: the pipeline runs in a worker thread
        # and posts (kind, payload) events here; the 500ms timer
        # drains them on the GUI thread (Qt widgets are not
        # thread-safe).
        import queue
        self._events: "queue.Queue[tuple[str, str]]" = queue.Queue()
        self._run_thread: Any = None

        # 500ms polling: token dashboard + worker-thread events.
        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

        # Show the last run's paper (if any) on startup.
        self.paper_tab.reload()

    def _tick(self) -> None:
        self._refresh_tokens()
        self._drain_events()

    def _refresh_tokens(self) -> None:
        try:
            from paperfessor.llm.router import get_default_router
            snap = get_default_router().usage_snapshot()
        except Exception:  # noqa: BLE001
            return
        self.tokens_tab.apply_snapshot(snap)

    def _drain_events(self) -> None:
        while True:
            try:
                kind, payload = self._events.get_nowait()
            except Exception:  # noqa: BLE001
                break
            if kind == "log":
                self.progress_tab.log(payload)
                self.console_tab.log(payload)
            elif kind in ("done", "error"):
                self.direction_tab._start.setEnabled(True)
                self.settings_tab._apply_button.setEnabled(True)
                self.progress_tab.log(payload)
                self.console_tab.log(payload)
                if kind == "done":
                    self.paper_tab.reload()
                    self.tabs.setCurrentIndex(self._tab_indices["paper"])
                else:
                    self.tabs.setCurrentIndex(self._tab_indices["progress"])
                self._run_thread = None

    def _on_start(self) -> None:
        direction = self.direction_tab.get_direction()
        if not direction:
            self.direction_tab._feedback.setText("Enter a research direction first.")
            self.direction_tab._direction.setFocus()
            return
        self.direction_tab._feedback.clear()
        if self._run_thread is not None and self._run_thread.is_alive():
            self.console_tab.log("a run is already in progress")
            return
        self.tabs.setCurrentIndex(self._tab_indices["progress"])
        self.progress_tab.log(f"starting run for: {direction}")
        self.console_tab.log(f"starting run: {direction}")

        import threading

        settings = self._settings.model_copy(
            update={"depth": Depth(self.direction_tab.get_depth())}
        )
        self.direction_tab._start.setEnabled(False)
        self.settings_tab._apply_button.setEnabled(False)

        def _worker() -> None:
            try:
                from paperfessor.llm.router import get_default_router
                from paperfessor.runner.pipeline import run as pipeline_run
                router = get_default_router()
                router._settings = settings  # type: ignore[attr-defined]
                result = pipeline_run(direction, settings=settings, router=router)
                self._events.put((
                    "done",
                    f"run finished: {result.status} ({result.note or 'no issues'}); "
                    f"paper: {result.paper_path or '-'}",
                ))
            except Exception as exc:  # noqa: BLE001
                self._events.put(("error", f"ERROR: {exc}"))

        self._run_thread = threading.Thread(
            target=_worker, name="paperfessor-gui-run", daemon=True
        )
        self._run_thread.start()

    def _on_settings_applied(self, new_settings: Settings) -> None:
        self._settings = new_settings
        from paperfessor.llm.router import get_default_router
        get_default_router()._settings = new_settings  # type: ignore[attr-defined]
        self.setStyleSheet(stylesheet(
            palette_for(new_settings.theme.value if hasattr(new_settings.theme, "value") else str(new_settings.theme)),
            new_settings.font_size,
        ))
        self.console_tab.log("settings applied")


def main() -> int:
    """Launch the GUI. Returns the Qt exit code."""
    try:
        from PyQt6 import QtCore, QtGui, QtWidgets
    except ImportError as exc:
        print(
            f"PyQt6 is not installed: {exc}\n"
            "Install with: pip install 'paperfessor[gui]'",
            file=sys.stderr,
        )
        return 1
    app = QApplication(sys.argv)
    app.setApplicationName("Paperfessor")
    app.setOrganizationName("Paperfessor")
    win = _PaperfessorWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
