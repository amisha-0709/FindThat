"""Adding files, watched folders and privacy controls, kept out of the search bar."""

from __future__ import annotations

from concurrent.futures import Future
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFileDialog, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from app_support import ACCEPTED_UPLOADS, ImportReport, import_upload, load_demo
from desktop.library import Library


def import_files(library: Library, paths: list[str], consent: bool) -> ImportReport:
    total = ImportReport()
    for path in map(Path, paths):
        try:
            data = path.read_bytes()
        except OSError as exc:
            total.errors[path.name] = str(exc)
            continue
        total.merge(import_upload(library.engine, path.name, data, screenshot_consent=consent))
    return total


class SettingsDialog(QDialog):
    def __init__(self, library: Library, run, parent=None) -> None:
        super().__init__(parent)
        self.library, self.run = library, run
        self.setWindowTitle("FindThat settings")
        self.resize(520, 600)
        layout = QVBoxLayout(self)

        def heading(text: str) -> None:
            label = QLabel(f"<b>{text}</b>")
            layout.addWidget(label)

        def button(text: str, action) -> QPushButton:
            widget = QPushButton(text, autoDefault=False)
            widget.clicked.connect(lambda: action())
            layout.addWidget(widget)
            return widget

        heading("Add to your memory")
        self.consent = QCheckBox("Describe screenshots with Gemini (sends images to Google)")
        self.consent.setChecked(library.consent)
        self.consent.toggled.connect(self._set_consent)
        layout.addWidget(self.consent)
        self.answers = QCheckBox("Answer questions with Gemini (sends your question and short "
                                 "passages from the top results to Google)")
        self.answers.setChecked(library.answer_consent)
        self.answers.toggled.connect(lambda value: setattr(self.library, "answer_consent", value))
        layout.addWidget(self.answers)
        self.add_button = button("Add files…", self.add_files)
        self.demo_button = button("Load sample data", self.load_samples)
        self.message = QLabel(wordWrap=True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)  # may hold file names
        layout.addWidget(self.message)

        heading("Watch folders (one per line)")
        self.folders = QPlainTextEdit("\n".join(library.folders))
        self.folders.setMaximumHeight(90)
        layout.addWidget(self.folders)
        self.watch_button = button("", self.toggle_watching)
        self._show_watching()

        heading("Never index (one per line, e.g. *bank*)")
        self.exclusions = QPlainTextEdit("\n".join(library.engine.exclusions))
        self.exclusions.setMaximumHeight(70)
        layout.addWidget(self.exclusions)
        button("Save exclusions", self.save_exclusions)

        heading("Delete")
        button("Delete the index…", self.delete_index)
        note = QLabel("Your index lives in the data folder on this computer. Voice is transcribed "
                      "here too. Nothing is uploaded unless you tick a Gemini box.", wordWrap=True)
        layout.addWidget(note)
        self.quit_button = button("Quit FindThat", QApplication.quit)

    def _say(self, text: str) -> None:
        self.message.setText(text)

    def _set_consent(self, value: bool) -> None:
        self.library.consent = value

    def _import(self, work) -> None:
        self.add_button.setEnabled(False)
        self.demo_button.setEnabled(False)
        self._say("Reading and indexing…")

        def done(future: Future) -> None:
            self.add_button.setEnabled(True)
            self.demo_button.setEnabled(True)
            if future.exception():
                self._say(f"Import failed: {future.exception()}")
                return
            report = future.result()
            problems = [f"{n}: {t}" for n, t in {**report.errors, **report.warnings}.items()]
            self._say("\n".join([report.summary(), *problems[:5]]))

        self.run(work, done)

    def add_files(self) -> None:
        patterns = " ".join(f"*{ext}" for ext in ACCEPTED_UPLOADS)
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Add to your memory", "", f"Chrome exports, documents, screenshots ({patterns})")
        if paths:
            consent = self.consent.isChecked()
            self._import(lambda: import_files(self.library, paths, consent))

    def load_samples(self) -> None:
        self._import(lambda: load_demo(self.library.engine))

    def _show_watching(self) -> None:
        on = self.library.watching
        self.watch_button.setText("Stop watching" if on else "Start watching")
        self.folders.setReadOnly(on)

    def toggle_watching(self) -> None:
        if self.library.watching:
            self.library.stop_watching()
        elif not self.library.start_watching(self.folders.toPlainText().splitlines()):
            self._say("None of those folders exist.")
        self._show_watching()

    def save_exclusions(self) -> None:
        patterns = [p.strip() for p in self.exclusions.toPlainText().splitlines() if p.strip()]
        removed = self.library.engine.set_exclusions(patterns)
        self._say(f"Saved. Removed {removed} matching items.")

    def delete_index(self) -> None:
        answer = QMessageBox.question(
            self, "Delete the index",
            "Remove the whole index from this computer? Your original files stay.")
        if answer == QMessageBox.StandardButton.Yes:
            self.library.delete_everything()
            self._show_watching()
            self._say("Index deleted.")
