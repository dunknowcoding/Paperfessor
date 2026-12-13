"""Offline desktop behavior. Use QT_QPA_PLATFORM=offscreen on headless runners."""
from unittest.mock import patch

from PIL import Image
from PyQt6.QtWidgets import QApplication

from paperfessor.gui.app import _PaperfessorWindow
from paperfessor.workspace import workspace_dir


def test_offline_navigation_and_recovery(tmp_path, monkeypatch):
    monkeypatch.setenv("PAPERFESSOR_WORKSPACE", str(tmp_path))
    app = QApplication.instance() or QApplication([])
    win = _PaperfessorWindow()
    win.show()
    try:
        app.processEvents()
        assert win.height() <= win.screen().availableGeometry().height()
        assert win.width() <= win.screen().availableGeometry().width()
        with patch("threading.Thread") as thread:
            win.direction_tab._start.click()
            assert win.direction_tab._feedback.text()
            thread.assert_not_called()
            win.direction_tab._direction.setText("Offline fixture")
            win.direction_tab._start.click()
            thread.return_value.start.assert_called_once()
            assert win.tabs.currentIndex() == win._tab_indices["progress"]
            assert not win.direction_tab._start.isEnabled()
            win._events.put(("error", "Offline failure"))
            win._drain_events()
            assert win.direction_tab._start.isEnabled()
            assert "Offline failure" in win.progress_tab._lines.toPlainText()

        win.tabs.setCurrentIndex(win._tab_indices["settings"])
        win.settings_tab._model.setText("offline-model")
        win.settings_tab._apply_button.click()
        assert win._settings.model == "offline-model"
        win.tabs.setCurrentIndex(win._tab_indices["paper"])
        paper = win.paper_tab
        assert "no paper" in paper._path_label.text()
        body = workspace_dir() / "paper" / "body"
        body.mkdir(parents=True, exist_ok=True)
        (body / "paper.pdf").write_bytes(b"Invalid PDF")
        paper._refresh.click()
        assert "Cannot open" in paper._path_label.text()
        (body / "paper.md").write_text("Local preview", encoding="utf-8")
        paper._refresh.click()
        assert paper._pages_layout.itemAt(0).widget().toPlainText() == "Local preview"
        (body / "paper.md").write_bytes(b"\xff")
        paper._refresh.click()
        assert "Cannot read" in paper._path_label.text()
        assert paper._pages_layout.count() == 0
        Image.new("RGB", (60, 40), "white").save(body / "paper.pdf", "PDF")
        paper._refresh.click()
        assert paper._pages_layout.count() == 1
        assert not paper._pages_layout.itemAt(0).widget().pixmap().isNull()
    finally:
        win.close()
