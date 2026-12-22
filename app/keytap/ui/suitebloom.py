"""An app's own cherry blossom, up close behind its window's contents, in fine pixel art and moving
gently: Hanami's Somei Yoshino, Keytap's Kikuzakura, Grabbit's weeping cherry, Keyglow's Kawazu (the
user's choice, 2026-12-22, in place of the photos). Written in Hanami and copied into the others.

The drawings are made beforehand (Hanami's build/blossoms) and unpacked one at a time, so little is
kept. The flower dims wherever the window's words run over it. It moves only while the window is the
one in use (so never behind a game, nor from the tray) and the PC is on mains power; otherwise it
holds still and costs nothing.

    Blossom(window, file, ...)                a flower under everything in the window
    Blossom(window, file, bed=False, ...)     ...painted by the window's own paintEvent: paint(painter, region)
"""

from __future__ import annotations

import ctypes
import json
import struct
import sys
import time
import zlib
from pathlib import Path

from PySide6.QtCore import QAbstractListModel, QEvent, QObject, QPoint, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap, QRegion
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QHeaderView, QLabel, QLineEdit, QPlainTextEdit,
                               QRadioButton, QStyle, QTextEdit, QWidget)

from . import suitetheme as theme

CELL = 1.5                  # px: a pixel of the art
WAIT_MS = 5000              # between looks at whether it may move: on battery, or with another window in front
HURRY_MS = 25               # between frames when a click has to wait for the loop to come round to a turn
WORDS_S = 1.0               # between looks at where the words are, while it moves
_DIM = (0.28, 0.5)          # how much of the flower is left under words: in a dark window, a light one
_WHOLE = (0.5, 0.75)        # ...and of all of it, once words run over a good part (patches of it looked like boxes)
_MUCH = 0.12                # that part, of its petals
_ROOM = 6                   # px round words that dim with them
_SOFT = 12                  # px: the dimming is drawn this coarse and smoothed, so it has no edges


class _Power(ctypes.Structure):
    _fields_ = [('mains', ctypes.c_ubyte), ('flag', ctypes.c_ubyte), ('percent', ctypes.c_ubyte),
                ('saver', ctypes.c_ubyte), ('left', ctypes.c_uint32), ('full', ctypes.c_uint32)]


if sys.platform == 'win32':
    _user32 = ctypes.WinDLL('user32')           # its own, so that the restype is only ours
    _user32.GetForegroundWindow.restype = ctypes.c_void_p


def on_battery() -> bool:
    if sys.platform != 'win32':
        return False
    power = _Power()
    return bool(ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(power))) and power.mains == 0


def in_front(window: QWidget) -> bool:
    """As Windows has it: Qt can take a window that opened without the focus for the active one."""
    if sys.platform != 'win32':
        return True
    return (_user32.GetForegroundWindow() or 0) == int(window.winId())


class _Drawings:
    """A .bloom file (what is in one: build/blossoms/pack.py)."""

    def __init__(self, file: str):
        data = Path(file).read_bytes()
        if data[:4] != b'BLM1':
            raise ValueError(f'not a blossom: {file}')
        size = struct.unpack_from('<I', data, 4)[0]
        head = json.loads(data[8:8 + size])
        self.width, self.height, self.fps = head['width'], head['height'], head['fps']
        self.clips = {name: tuple(place) for name, place in head['clips'].items()}
        self.turn = head['turn']
        self.margins = head['margins']
        self._data, self._starts = data, [8 + size]
        for packed in head['sizes']:
            self._starts.append(self._starts[-1] + packed)

    def image(self, clip: str, at: int, dark: bool) -> QImage:
        n = self.clips[clip][0] + at
        raw = zlib.decompress(self._data[self._starts[n]:self._starts[n + 1]])
        count = struct.unpack_from('<H', raw)[0]
        colours = struct.unpack_from(f'<{count}I', raw, 2 if dark else 2 + 4 * count)
        image = QImage(raw[2 + 8 * count:], self.width, self.height, self.width, QImage.Format_Indexed8)
        image.setColorTable(list(colours))
        return image.convertToFormat(QImage.Format_ARGB32_Premultiplied)     # its own copy, not raw's memory


class _Bed(QWidget):
    """Where the flower lies: under the window's other contents, and nothing to the mouse."""

    def __init__(self, blossom: 'Blossom', window: QWidget):
        super().__init__(window)
        self._blossom = blossom
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.NoFocus)
        self.lower()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.translate(-self.pos())
        self._blossom.paint(painter, event.region().translated(self.pos()))
        painter.end()


class Blossom(QObject):
    """corner: which corner of the window it grows from, 0 or 1 across and down; nudge: px from there
    (the drawing's own empty margins count); strength: its opacity in a dark window and in a light
    one; turns: a click on it closes or opens it, if it has the drawings for that."""

    def __init__(self, window: QWidget, file: str, corner=(1, 1), nudge=(0, 0), strength=(0.95, 0.8),
                 turns: bool = False, bed: bool = True):
        super().__init__(window)
        self._window, self._corner, self._nudge, self._strength = window, corner, nudge, strength
        self.drawings = _Drawings(file)
        self.turns = turns and 'close0' in self.drawings.clips
        self.clip, self.at = 'loop', 0
        self._asked = False                     # a click waits for the loop to come round to a turn
        self._picture: QPixmap | None = None    # the frame shown, dimmed under the words
        self._picture_key = None
        self._words: tuple = ()                 # the places of the words over it, in the window
        self._mask: QImage | None = None
        self._mask_key = None
        self._looked = 0.0
        self._bed = _Bed(self, window) if bed else None
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        window.installEventFilter(self)
        self._settle()

    # ---------------------------------------------------------------- when it moves
    def _in_use(self) -> bool:
        window = self._window
        return window.isVisible() and not window.isMinimized() and window.isActiveWindow()

    def _allowed(self) -> bool:
        return theme.motion_on() and in_front(self._window) and not on_battery()

    def _turning(self) -> bool:
        return self._asked or self.clip not in ('loop', 'shut')

    def moving(self) -> bool:
        return self._timer.isActive() and self._timer.interval() != WAIT_MS

    def _check(self) -> None:
        if not self._in_use():
            self._timer.stop()
            return
        if self._asked:
            every = HURRY_MS
        elif self._turning() or self._allowed():     # what a click started is finished, on battery too
            every = round(1000 / self.drawings.fps)
        else:
            every = WAIT_MS
        if not self._timer.isActive() or self._timer.interval() != every:
            self._timer.start(every)

    def _tick(self) -> None:
        moving = self.moving()
        self._check()
        if moving and self.moving():
            self.step()
        elif time.perf_counter() - self._looked > WORDS_S:
            self._find_words()                  # still, but the words may have moved

    def step(self) -> None:
        self.at += 1
        if self.at >= self.drawings.clips[self.clip][1]:
            if self.clip in ('loop', 'shut'):
                self.at = 0
            else:                               # turned: on where the other loop is by now
                way, k = self.clip[:-1], int(self.clip[-1])
                self.clip = 'shut' if way == 'close' else 'loop'
                self.at = (k + 1) * self.drawings.turn % self.drawings.clips[self.clip][1]
        if self._asked and self.at % self.drawings.turn == 0:
            self._asked = False
            self.clip = ('close' if self.clip == 'loop' else 'open') + str(self.at // self.drawings.turn)
            self.at = 0
        if time.perf_counter() - self._looked > WORDS_S:
            self._find_words()
        self._show()

    def toggle(self) -> None:
        """Closes the flower, or opens it again; asked in the middle of that, nothing."""
        if not self.turns or self._turning():
            return
        if not theme.motion_on():
            self.clip = 'shut' if self.clip == 'loop' else 'loop'
            self._show()
            return
        self._asked = True
        self._check()

    # ---------------------------------------------------------------- where it is
    def rect(self) -> QRect:
        """Its place in the window, on whole pixels of the screen."""
        ratio = self._window.devicePixelRatioF()
        left, top, right, foot = (m * CELL for m in self.drawings.margins)
        width, height = self._size(ratio)
        width, height = width / ratio, height / ratio
        x = self._window.width() - width - right if self._corner[0] else left
        y = self._window.height() - height - foot if self._corner[1] else top
        x, y = x + self._nudge[0], y + self._nudge[1]
        return QRectF(round(x * ratio) / ratio, round(y * ratio) / ratio, width, height).toAlignedRect()

    def _size(self, ratio: float) -> tuple[int, int]:
        """In pixels of the screen: a whole number of them to a pixel of the art, unless that makes it
        far bigger or smaller than it should be (at 100%)."""
        cell = max(1, round(CELL * ratio))
        if abs(cell / (CELL * ratio) - 1) > 0.2:
            cell = CELL * ratio
        return round(self.drawings.width * cell), round(self.drawings.height * cell)

    def _settle(self) -> None:
        if self._bed is not None:
            self._bed.setGeometry(self.rect())
        self._looked = 0.0
        self._picture_key = None

    def _show(self) -> None:
        if self._bed is not None:
            self._bed.update()
        else:
            self._window.update(self.rect())

    def eventFilter(self, obj, event) -> bool:
        kind = event.type()
        if kind in (QEvent.Show, QEvent.Hide, QEvent.WindowActivate, QEvent.WindowDeactivate, QEvent.WindowStateChange):
            QTimer.singleShot(0, self, self._check)         # once the window is as the event says
            if kind == QEvent.Show:
                self._settle()
                if self._bed is not None and not event.spontaneous():
                    # not one of the parts that rise into place as the window opens (it is only restored
                    # when Windows says so, and would blink)
                    self._bed.hide()
                    QTimer.singleShot(0, self._bed, self._bed.show)
                QTimer.singleShot(0, self, self._find_words)
            elif kind == QEvent.Hide:
                self._picture = self._mask = self._picture_key = self._mask_key = None
        elif kind in (QEvent.Resize, QEvent.DevicePixelRatioChange):      # or on a screen of another scale
            self._settle()
            self._show()
            QTimer.singleShot(0, self, self._find_words)    # once the contents are laid out
        elif kind == QEvent.MouseButtonPress and self.turns and event.button() == Qt.LeftButton \
                and self._free(event.position().toPoint()) and self.petal_at(event.position().toPoint()):
            # Only a press nothing in the window took comes here: buttons, lists and fields keep theirs.
            self.toggle()
            return True
        return False

    def _free(self, spot: QPoint) -> bool:
        """Nothing disabled there, nor the margin of a text: Qt passes a press on those on to the window."""
        there = self._window.childAt(spot)
        return there is None or (there.isEnabled() and not isinstance(there, (QTextEdit, QPlainTextEdit)))

    def petal_at(self, spot: QPoint) -> bool:
        """Whether that spot of the window is on the flower itself, not on the glass beside it."""
        place = self.rect()
        if not place.contains(spot):
            return False
        image = self.drawings.image(self.clip, self.at, theme.is_dark())
        x = (spot.x() - place.x()) * image.width() // place.width()
        y = (spot.y() - place.y()) * image.height() // place.height()
        return image.pixelColor(x, y).alpha() == 255

    # ---------------------------------------------------------------- the words over it
    def _find_words(self) -> None:
        self._looked = time.perf_counter()
        if not self._window.isVisible():
            return
        found = tuple(words_over(self._window, self.rect(), self._bed))
        if found != self._words:
            self._words = found
            self._picture_key = None
            self._show()

    def _shade(self, place: QRect) -> QImage:
        """How much of the flower is left where, small: it is smoothed as it is laid over it."""
        shut = self.clip == 'shut' or self.clip.startswith('close')       # or about to be
        key = (place, theme.is_dark(), shut, self._words)
        if key != self._mask_key:
            self._mask_key = key
            dark = 0 if theme.is_dark() else 1
            small = QSize(place.width() // _SOFT + 1, place.height() // _SOFT + 1)
            under = QRegion()
            for words in self._words:
                near = words.adjusted(-_ROOM, -_ROOM, _ROOM, _ROOM).translated(-place.topLeft())
                under += QRect(QPoint(near.left() // _SOFT, near.top() // _SOFT),
                               QPoint(near.right() // _SOFT, near.bottom() // _SOFT))
            flower = self.drawings.image('shut' if shut else 'loop', 0, not dark).scaled(small)
            petals = [QPoint(x, y) for y in range(small.height()) for x in range(small.width())
                      if flower.pixelColor(x, y).alpha() == 255]
            much = sum(under.contains(spot) for spot in petals) > _MUCH * max(1, len(petals))
            whole = _WHOLE[dark] if much else 1.0
            image = QImage(small, QImage.Format_ARGB32_Premultiplied)
            image.fill(QColor(255, 255, 255, round(255 * whole)))
            painter = QPainter(image)
            painter.setCompositionMode(QPainter.CompositionMode_Source)
            for box in under:
                painter.fillRect(box, QColor(255, 255, 255, round(255 * _DIM[dark])))
            painter.end()
            self._mask = image
        return self._mask

    # ---------------------------------------------------------------- drawing
    def _frame(self, place: QRect, ratio: float) -> QPixmap:
        dark = theme.is_dark()
        key = (self.clip, self.at, dark, ratio, place.size())
        if key != self._picture_key:
            width, height = self._size(ratio)
            image = self.drawings.image(self.clip, self.at, dark)
            whole = width % image.width() == 0
            if whole:
                image = image.scaled(width, height)
            else:                               # each pixel of the art made whole pixels, then to size
                image = image.scaled(image.width() * 3, image.height() * 3).scaled(
                    width, height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            if self._words:
                painter = QPainter(image)
                painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
                painter.setRenderHint(QPainter.SmoothPixmapTransform)
                shade = self._shade(place)
                painter.drawImage(QRectF(0, 0, shade.width() * _SOFT * ratio, shade.height() * _SOFT * ratio), shade)
                painter.end()
            self._picture = QPixmap.fromImage(image)
            self._picture.setDevicePixelRatio(ratio)
            self._picture_key = key
        return self._picture

    def paint(self, painter: QPainter, region: QRegion) -> None:
        place = self.rect()
        if not region.intersects(place):
            return
        ratio = self._window.devicePixelRatioF()
        painter.save()
        painter.setOpacity(self._strength[0 if theme.is_dark() else 1])
        painter.drawPixmap(place.topLeft(), self._frame(place, ratio))
        painter.restore()


_WORDED = (QLabel, QLineEdit, QTextEdit, QPlainTextEdit, QCheckBox, QRadioButton, QAbstractItemView)


def words_over(window: QWidget, place: QRect, bed: QWidget | None = None) -> list[QRect]:
    """Where in the window words are shown within that place: labels, fields, the rows of
    lists and tables, and any widget that paints words of its own and says so (its property
    'bloom_words'). A button has a ground of its own."""
    found = []
    for widget in window.findChildren(QWidget):
        if widget is bed or not widget.isVisible() or widget.window() is not window \
                or not (isinstance(widget, _WORDED) or widget.property('bloom_words')):
            continue                                        # (a dialog of the window's is a child of it too)
        seen = widget.visibleRegion().boundingRect()        # what a scrolled page shows of it
        if seen.isEmpty():
            continue
        seen.translate(widget.mapTo(window, QPoint(0, 0)))
        if not seen.intersects(place):
            continue
        at = widget.mapTo(window, QPoint(0, 0))
        for words in _words_in(widget, (seen & place).translated(-at)):
            words = words.translated(at) & seen & place
            if not words.isEmpty():
                found.append(words)
    return found


def _words_in(widget: QWidget, near: QRect) -> list[QRect]:
    if isinstance(widget, QAbstractItemView) and not isinstance(widget, QHeaderView):
        return _rows_in(widget, near)
    if isinstance(widget, QLabel):
        text = widget.text()
        if not text:
            return []
        room = widget.rect()
        if '<' in text and '>' in text:         # rich text, laid out by the label itself
            size = widget.sizeHint().boundedTo(room.size())
            return [QStyle.alignedRect(widget.layoutDirection(), widget.alignment(), size, room)]
        flags = widget.alignment().value | (Qt.TextWordWrap.value if widget.wordWrap() else 0)
        return [widget.fontMetrics().boundingRect(room, flags, text) & room]
    return [widget.rect()]


def _rows_in(view: QAbstractItemView, near: QRect) -> list[QRect]:
    """The cells near there that say something, or whose words the app paints itself."""
    model, port = view.model(), view.viewport()
    if model is None:
        return []
    off = port.mapTo(view, QPoint(0, 0))
    near = near.translated(-off) & port.rect()
    found, y, foot_of_all = [], max(0, near.top()), near.bottom()
    while y <= foot_of_all:
        index = view.indexAt(QPoint(4, y))
        if not index.isValid():
            y += 8
            continue
        foot = y
        # a list model keeps columnCount to itself: it has one
        for column in range(1 if isinstance(model, QAbstractListModel) else model.columnCount(index.parent())):
            cell = index.siblingAtColumn(column)
            box = view.visualRect(cell)
            foot = max(foot, box.bottom())
            if not box.intersects(near):
                continue
            words = cell.data(Qt.DisplayRole)
            if words is None or str(words):
                found.append((box & port.rect()).translated(off))
        y = foot + 1
    return found
