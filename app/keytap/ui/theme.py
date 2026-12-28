"""Colours for Keytap's own painted cards, following Windows' light or dark mode.

They are the suite's, from suitetheme.py - the shared file Hanami keeps in
step across the suite's apps - plus the one Keytap adds below.
"""

from __future__ import annotations

import html
import weakref
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon
from PySide6.QtGui import Qt as GuiQt
from PySide6.QtWidgets import QMessageBox

from . import suitetheme
from .suitetheme import *  # noqa: F401,F403 - the suite's look, used as theme.<name>
from .suitetheme import is_dark


BLOSSOM = str(Path(__file__).with_name('blossom.bloom'))     # the windows' flower (made in Hanami's build/blossoms)


@dataclass(frozen=True)
class Colors(suitetheme.Colors):
    hover: QColor       # a row of a list under the pointer: grey, as the pink means chosen


def colors() -> Colors:
    """Kept for each mode and glass, as suitetheme's are: copy one before changing it."""
    key = (is_dark(), suitetheme.glass_on())
    kept = _kept.get(key)
    if kept is None:
        if key[1]:
            hover = QColor(255, 255, 255, 24) if key[0] else QColor(0, 0, 0, 14)
        else:
            hover = QColor('#2c2d35') if key[0] else QColor('#f1f2f6')
        kept = _kept[key] = Colors(**vars(suitetheme.colors()), hover=hover)
    return kept


_kept: dict = {}


class Label(suitetheme.Label):
    """The suite's label, showing its text as it is: names, addresses and errors come from
    outside Keytap and are never read as markup. rich=True for a label of Keytap's own markup,
    with anything from outside escaped."""

    def __init__(self, text: str = '', parent=None, *, rich: bool = False):
        super().__init__(parent)
        self.setTextFormat(Qt.RichText if rich else Qt.PlainText)
        if text:
            self.setText(text)

    def setTextFormat(self, format) -> None:
        super().setTextFormat(format)
        self._fit_rich()


_marked = weakref.WeakSet()          # the buttons whose icon follows light and dark


def mark(button, glyph: str, size: int = 16, weight: float = 1.7) -> None:
    """Give a button its icon in the colour of its words, and again whenever light or dark changes: a
    main button's words are white in light and deep rose in dark."""
    button._mark = (glyph, size, weight)
    _marked.add(button)
    _draw_mark(button)


def _draw_mark(button) -> None:
    from . import icons
    glyph, size, weight = button._mark
    ink = primary_ink() if button.property('role') == 'primary' else colors().text
    button.setIcon(QIcon(icons.glyph(glyph, ink, size, weight)))


def _draw_marks() -> None:
    for button in list(_marked):
        try:
            _draw_mark(button)
        except RuntimeError:            # gone
            _marked.discard(button)


suitetheme.on_restyle(_draw_marks)


def plain_tip(text: str) -> str:
    """A tooltip that shows text as it is. Qt guesses a tooltip's format, so one that looks
    like markup is escaped."""
    if not GuiQt.mightBeRichText(text):
        return text
    return f'<p style="white-space: pre-wrap">{html.escape(text)}</p>'


def message_box(icon, text: str, buttons=QMessageBox.Ok, parent=None) -> QMessageBox:
    """A message box of Keytap's whose words are shown as they are."""
    box = QMessageBox(icon, 'Keytap', '', buttons, parent)
    box.setTextFormat(Qt.PlainText)
    box.setText(text)
    return box
