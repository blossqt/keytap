"""The bar along the top of every app's window: its logo, its name, the app's own buttons, then the
way back to Hanami and Settings, in the same places in each app.

Written once, here in Hanami, and copied into each Qt app's ui\\ folder (tests\\check_copies.py
keeps them the same); it uses only suitetheme.py, suitesettings.py and suiteicons.py, shared the
same way.

    bar = TopBar('Keytap', icons.render_app_icon(30))
    bar.settings.connect(self.show_settings)
    bar.back.connect(self.close_settings)
    bar.add(self.new_button)                    # the app's own, left of the suite's two
    bar.show_back(True)                         # Settings is open: Back, and no other buttons
"""

from __future__ import annotations

import ctypes
import os
from pathlib import Path

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from . import suiteicons
from . import suitesettings
from . import suitetheme as theme

BUTTON = 34             # a button's side, and the row's height with or without any
LOGO = 30               # the logo's
GAP = 12                # between the row's parts
MARK = 18               # a button's icon


def _hanami_server() -> str:
    """Where a running Hanami listens (app.py's SERVER_NAME)."""
    return os.environ.get('HANAMI_INSTANCE') or f'hanami-{os.environ.get("USERNAME", "user")}'


def _hanami_places() -> list[Path]:
    """Where Hanami is on this PC, if it is: its own folder, else its Start menu shortcut."""
    local = os.environ.get('HANAMI_PROGRAMS') or os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Programs')
    menu = os.environ.get('HANAMI_START_MENU') or os.path.join(
        os.environ.get('APPDATA', ''), 'Microsoft', 'Windows', 'Start Menu', 'Programs')
    return [Path(local) / 'Hanami' / 'Hanami.exe', Path(menu) / 'Hanami.lnk']


def _find_hanami() -> Path | None:
    for place in _hanami_places():
        try:
            if place.is_absolute() and place.is_file():
                return place
        except OSError:
            continue
    return None


def _ask_hanami() -> bool:
    """A Hanami that is running, asked to show its window. Whether there was one."""
    try:
        ctypes.windll.user32.AllowSetForegroundWindow(-1)      # or its window opens behind this one
    except (AttributeError, OSError):
        pass
    from PySide6.QtNetwork import QLocalSocket      # only when asked: Keyglow starts without it
    socket = QLocalSocket()
    socket.connectToServer(_hanami_server())
    if not socket.waitForConnected(400):
        return False
    socket.write(b'show')
    sent = socket.waitForBytesWritten(500)
    socket.disconnectFromServer()
    return sent


def open_hanami() -> bool:
    """Hanami's window in front, started first if it isn't running. False if it couldn't be."""
    if _ask_hanami():
        return True
    place = _find_hanami()
    if place is None:
        return False
    try:
        os.startfile(place)                                    # noqa: S606 - the suite's own launcher
    except (AttributeError, OSError):
        return False
    return True


class BarButton(QToolButton):
    """One of the bar's buttons: a line icon that keeps to the look's colour."""

    def __init__(self, mark: str, tip: str, action=None):
        super().__init__()
        self._mark = mark
        self._inked = None
        self.setIconSize(QSize(MARK, MARK))
        self.setFixedSize(BUTTON, BUTTON)
        self.setToolTip(tip)
        self.setAccessibleName(tip.split(' (')[0])
        self.setCursor(Qt.PointingHandCursor)
        self._ink()
        if action is not None:
            self.clicked.connect(lambda: action())

    def set_mark(self, mark: str) -> None:
        self._mark = mark
        self._ink()

    def _ink(self) -> None:
        with theme.mode_of(self):
            color = theme.colors().text
        wanted = (self._mark, color.rgba(), self.devicePixelRatioF())
        if wanted != self._inked:                              # setting an icon asks for a style again
            self._inked = wanted
            self.setIcon(suiteicons.icon(self._mark, color, MARK, 1.7))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.StyleChange, QEvent.PaletteChange):
            self._ink()

    def showEvent(self, event):
        self._ink()
        super().showEvent(event)


class TopBar(QWidget):
    back = Signal()             # leave Settings
    settings = Signal()         # open it
    hanami_missing = Signal()   # the way to Hanami led nowhere: it was removed meanwhile

    def __init__(self, name: str, logo: QPixmap, with_settings: bool = True, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName('topbar')
        self._own: list[QWidget] = []
        self._shown: dict[QWidget, bool] = {}
        self._back_on = False
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(16)                   # a serif title and the line under it: 16, as everywhere
        self.row = row = QHBoxLayout()
        row.setSpacing(GAP)
        row.addStrut(BUTTON)                    # its buttons' height, shown or not
        self.back_button = QPushButton('‹  Back')
        self.back_button.setToolTip('Back (Esc)')
        self.back_button.setAccessibleName('Back')
        self.back_button.setCursor(Qt.PointingHandCursor)
        self.back_button.clicked.connect(lambda: self.back.emit())
        self.back_button.hide()
        row.addWidget(self.back_button)
        self.logo = QLabel()
        self.logo.setPixmap(logo)
        row.addWidget(self.logo)
        # The name fills the row, so its letters are centred on the logo and the buttons.
        self.name = suitesettings.heading(name, theme.TYPE['title'])
        self.name.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        row.addWidget(self.name, 1)
        column.addLayout(row)
        self._under: QWidget | None = None
        self._indent = None
        self.hanami_button = BarButton('blossom', 'Open Hanami', self._to_hanami)
        self.hanami_button.hide()
        row.addWidget(self.hanami_button)
        self.settings_button = BarButton('sliders', 'Settings', self.settings.emit)
        self.settings_button.setVisible(with_settings)
        self._with_settings = with_settings
        row.addWidget(self.settings_button)

    def add(self, widget: QWidget) -> QWidget:
        """One of the app's own buttons, left of Hanami's; each new one goes right of the last."""
        self.row.insertWidget(self.row.indexOf(self.hanami_button), widget)
        self._own.append(widget)
        QWidget.setTabOrder(widget, self.hanami_button)         # Tab goes left to right
        QWidget.setTabOrder(self.hanami_button, self.settings_button)
        return widget

    def add_tool(self, mark: str, tip: str, action=None) -> BarButton:
        button = BarButton(mark, tip, action)
        self.add(button)
        return button

    def set_under(self, line: QWidget) -> None:
        """A line under the name (who is signed in, say), starting where the name does."""
        row = QHBoxLayout()
        row.setSpacing(0)
        row.addSpacing(0)
        row.addWidget(line, 1)
        self._under, self._indent = row, row.itemAt(0).spacerItem()
        self.layout().addLayout(row)
        self._place_under()

    def _place_under(self) -> None:
        if self._under is None:
            return
        left = self.logo.sizeHint().width() + GAP
        if self._back_on:
            left += self.back_button.sizeHint().width() + GAP
        self._indent.changeSize(left, 0)
        self._under.invalidate()

    def show_back(self, on: bool) -> None:
        """Settings is open: Back at the left, and none of the buttons that act on what is under it."""
        if on == self._back_on:
            return
        self._back_on = on
        self.back_button.setVisible(on)
        if on:
            self._shown = {widget: not widget.isHidden() for widget in self._own}
        for widget in self._own:
            widget.setVisible(not on and self._shown.get(widget, True))
        self.settings_button.setVisible(not on and self._with_settings)
        self._look_for_hanami()
        self._place_under()

    def _look_for_hanami(self) -> None:
        """Its button only where there is a Hanami to go to."""
        self.hanami_button.setVisible(not self._back_on and _find_hanami() is not None)

    def showEvent(self, event):
        self._look_for_hanami()                 # it may have come or gone since
        super().showEvent(event)

    def _to_hanami(self) -> None:
        if not open_hanami():
            self._look_for_hanami()
            self.hanami_missing.emit()
