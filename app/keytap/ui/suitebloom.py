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

import base64
import ctypes
import json
import struct
import sys
import time
import weakref
import zlib
from pathlib import Path

from PySide6.QtCore import QAbstractListModel, QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap, QRegion
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QHeaderView, QLabel, QLineEdit, QPlainTextEdit,
                               QRadioButton, QScrollArea, QStyle, QTextEdit, QWidget)

from . import suitetheme as theme

CELL = 1.5                  # px: a pixel of the art
WAIT_MS = 5000              # between looks at whether it may move: on battery, or with another window in front
WORDS_S = 1.0               # between looks at where the words are, while it moves
SCROLL_MS = 80              # ...and while a page is scrolled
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
        self.margins = head['margins']
        self._data, self._starts = data, [8 + size]
        for packed in head['sizes']:
            self._starts.append(self._starts[-1] + packed)
        self.moves = [QRect(*box) for box in head.get('moves', ())]
        self.middle = head.get('middle')
        self._tile, squares = head.get('changes', (0, ''))
        self._squares = zlib.decompress(base64.b64decode(squares)) if squares else b''

    def changes(self, n: int) -> list[QRect]:
        """The squares of frame n that differ from the frame before it, joined along each row of them: each
        petal sways a little, so they are far less than the box round them all. None in a file without."""
        if not self._squares:
            return []
        tile, across, down = self._tile, -(-self.width // self._tile), -(-self.height // self._tile)
        size = (across * down + 7) // 8
        bits = int.from_bytes(self._squares[n * size:(n + 1) * size], 'little')
        mask = (1 << across) - 1
        found = []
        # Blossom caches the final QRegion. Keep these source rectangles only
        # while building it, visiting each run of changed tiles once.
        for top in range(0, self.height, tile):
            row = bits & mask
            bits >>= across
            while row:
                first = row & -row
                rest = row & (row + first)         # clear the lowest run of set bits
                left = (first.bit_length() - 1) * tile
                right = min(self.width, (row ^ rest).bit_length() * tile)
                found.append(QRect(left, top, right - left, min(tile, self.height - top)))
                row = rest
        return found

    def image(self, clip: str, at: int, dark: bool, box: QRect | None = None) -> QImage:
        """A frame, or the part of it in that box: unpacked no further down than that."""
        n = self.clips[clip][0] + at
        rows = self.height if box is None else box.y() + box.height()
        # Past zlib's two bytes of head: its sum over what it unpacks took longer than the unpacking.
        packed = memoryview(self._data)[self._starts[n] + 2:self._starts[n + 1]]
        raw = zlib.decompressobj(-zlib.MAX_WBITS).decompress(packed, 2 + 8 * 256 + self.width * rows)
        count = struct.unpack_from('<H', raw)[0]
        if len(raw) < 2 + 8 * count + self.width * rows:                # Qt would read on past its end
            raise ValueError(f'a frame of {len(raw)} bytes')
        colours = struct.unpack_from(f'<{count}I', raw, 2 if dark else 2 + 4 * count)
        image = QImage(memoryview(raw)[2 + 8 * count:], self.width, rows, self.width, QImage.Format_Indexed8)
        if box is not None:
            image = image.copy(box)
        image.setColorTable(list(colours))
        return image.convertToFormat(QImage.Format_ARGB32_Premultiplied)     # its own copy, not raw's memory


_sources: weakref.WeakValueDictionary = weakref.WeakValueDictionary()


def _drawings(file: str) -> _Drawings:
    """Share packed art across open windows, never their playback or rendered frames."""
    path = Path(file).absolute()
    info = path.stat()
    key = (path, info.st_mtime_ns, info.st_size)
    source = _sources.get(key)
    if source is None:
        source = _sources[key] = _Drawings(str(path))
    return source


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
    one; dims: under words, to that much of it (under: in a dark window, a light one). A drawing with a middle lies in the window's middle instead, and corner says
    which edges its branch has to reach (None: neither). focused: False for a window that never takes
    the focus (Hanami's edge panel): it moves whenever that is shown."""

    def __init__(self, window: QWidget, file: str, corner=(1, 1), nudge=(0, 0), strength=(0.95, 0.8),
                 dims: bool = True, bed: bool = True, focused: bool = True, under: tuple = _DIM):
        super().__init__(window)
        self._window, self._corner, self._nudge, self._strength = window, corner, nudge, strength
        self._dims, self._focused, self._under = dims, focused, under
        self.drawings = _drawings(file)
        self.clip, self.at = 'loop', 0
        self._picture: QPixmap | None = None    # the frame shown, dimmed under the words
        self._picture_key = None
        self._words: tuple = ()                 # the places of the words over it, in the window
        self._mask: QImage | None = None
        self._mask_key = None
        self._coverage_key = None
        self._regions: dict[int, QRegion] = {}
        self.covered = None  # optional callback for opaque overlays, in window coordinates
        self._looked = 0.0
        self._much, self._held = None, False    # words over a good part of it; kept as it was, a button being down
        self._bed = _Bed(self, window) if bed else None
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._scrolled = QTimer(self, singleShot=True, interval=SCROLL_MS)
        self._scrolled.timeout.connect(self._find_words)
        self._pages: set = set()                # the scroll bars it listens to
        window.installEventFilter(self)
        self._settle()

    # ---------------------------------------------------------------- when it moves
    def _in_use(self) -> bool:
        window = self._window
        return window.isVisible() and not window.isMinimized() \
            and (window.isActiveWindow() or not self._focused)

    def _allowed(self) -> bool:
        return theme.motion_on() and (in_front(self._window) or not self._focused) and not on_battery()

    def moving(self) -> bool:
        return self._timer.isActive() and self._timer.interval() != WAIT_MS

    def _check(self) -> None:
        if not self._in_use():
            self._timer.stop()
            return
        if self._allowed():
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
        self.at = (self.at + 1) % self.drawings.clips[self.clip][1]
        if time.perf_counter() - self._looked > WORDS_S:
            self._find_words()
        self._show(step=True)

    # ---------------------------------------------------------------- where it is
    def rect(self) -> QRect:
        """Its place in the window, on whole pixels of the screen."""
        ratio = self._window.devicePixelRatioF()
        left, top, right, foot = (m * CELL for m in self.drawings.margins)
        width, height = self._size(ratio)
        width, height = width / ratio, height / ratio
        far = self._window.width() - width - right, self._window.height() - height - foot
        if self.drawings.middle is None:
            x, y = (far[i] if self._corner[i] else (left, top)[i] for i in (0, 1))
        else:                                   # in the middle, but never so that its branch ends inside the window
            size = self._window.width(), self._window.height()
            cell = width / self.drawings.width
            x, y = (size[i] / 2 - self.drawings.middle[i] * cell for i in (0, 1))
            x, y = (at if side is None else max(at, end) if side else min(at, 0)
                    for at, end, side in zip((x, y), far, self._corner))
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
        self._regions.clear()
        if self._bed is not None:
            self._bed.setGeometry(self.rect())
        self._looked = 0.0
        self._picture_key = None

    def _show(self, step: bool = False) -> None:
        """step: all that changed is that it went on to its next frame."""
        shown, place = self._bed or self._window, self.rect()
        corner = QPoint(0, 0) if self._bed is not None else place.topLeft()
        if not step or not self.drawings.moves:
            shown.update(QRect(corner, place.size()))
            return
        n = self.drawings.clips[self.clip][0] + self.at
        # The loop repeats the same damage. Cache geometry, never a window snapshot.
        if n not in self._regions:
            across, down = place.width() / self.drawings.width, place.height() / self.drawings.height
            region = QRegion()
            for box in self._squares() or [self.drawings.moves[n]]:
                box = QRectF(box.x() * across, box.y() * down, box.width() * across, box.height() * down)
                region += box.toAlignedRect().adjusted(-1, -1, 1, 1)
            self._regions[n] = region
        region = self._regions[n].translated(corner)
        if self.covered is not None and self._bed is None:
            for rect in self.covered():
                region -= QRegion(rect)
        shown.update(region)

    def _squares(self) -> list[QRect]:
        """What this frame changes, in squares, where drawing them one by one is cheaper than the box round
        them: not between whole pixels of the screen (100%), where sizing each costs more than it saves."""
        if self._size(self._window.devicePixelRatioF())[0] % self.drawings.width:
            return []
        return self.drawings.changes(self.drawings.clips[self.clip][0] + self.at)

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
        return False

    # ---------------------------------------------------------------- the words over it
    def turned(self, *_) -> None:
        """A page of the window was turned: look for the words over it again, once the new one is laid out."""
        QTimer.singleShot(0, self, self._find_words)

    def _follow_pages(self) -> None:
        """Have a page that is scrolled say so (the rows of a list are found again each second)."""
        for page in self._window.findChildren(QScrollArea):
            bar = page.verticalScrollBar()
            if bar not in self._pages:
                self._pages.add(bar)
                bar.valueChanged.connect(self._page_scrolled)

    def _page_scrolled(self, _value: int) -> None:
        if not self._scrolled.isActive():       # not put off by each next notch
            self._scrolled.start()

    def _find_words(self) -> None:
        self._looked = time.perf_counter()
        if not self._dims or not self._window.isVisible():
            return
        self._follow_pages()
        found = tuple(words_over(self._window, self.rect(), self._bed))
        if found != self._words or self._held and not QApplication.mouseButtons():
            self._words, self._mask_key = found, None
            self._picture_key = None
            self._show()

    def _shade(self, place: QRect) -> QImage:
        """How much of the flower is left where, small: it is smoothed as it is laid over it."""
        key = (place, theme.is_dark(), self._words)
        if key != self._mask_key:
            self._mask_key = key
            dark = 0 if theme.is_dark() else 1
            small = QSize(place.width() // _SOFT + 1, place.height() // _SOFT + 1)
            under = QRegion()
            for words in self._words:
                near = words.adjusted(-_ROOM, -_ROOM, _ROOM, _ROOM).translated(-place.topLeft())
                under += QRect(QPoint(near.left() // _SOFT, near.top() // _SOFT),
                               QPoint(near.right() // _SOFT, near.bottom() // _SOFT))
            # Text can move on every scroll. The flower silhouette does not.
            if self._coverage_key != (small, dark):
                flower = self.drawings.image('loop', 0, not dark).scaled(small)
                self._coverage = [QPoint(x, y) for y in range(small.height()) for x in range(small.width())
                                  if flower.pixelColor(x, y).alpha() == 255]
                self._coverage_key = (small, dark)
            petals = self._coverage
            # Not while a mouse button is held: a column dragged wider and narrower took its words over
            # that part and back, and all of the flower turned stronger and dimmed again (2026-12-28)
            self._held = self._much is not None and bool(QApplication.mouseButtons())
            if not self._held:
                self._much = sum(under.contains(spot) for spot in petals) > _MUCH * max(1, len(petals))
            much = self._much
            whole = _WHOLE[dark] if much else 1.0
            image = QImage(small, QImage.Format_ARGB32_Premultiplied)
            image.fill(QColor(255, 255, 255, round(255 * whole)))
            painter = QPainter(image)
            painter.setCompositionMode(QPainter.CompositionMode_Source)
            for box in under:
                painter.fillRect(box, QColor(255, 255, 255, round(255 * self._under[dark])))
            painter.end()
            self._mask = image
        return self._mask

    # ---------------------------------------------------------------- drawing
    def _frame(self, place: QRect, ratio: float) -> QPixmap:
        dark = theme.is_dark()
        key = (self.clip, self.at, dark, ratio, place.size())
        if key != self._picture_key:
            before = self.clip, (self.at - 1) % self.drawings.clips[self.clip][1], *key[2:]
            box = self._moved(ratio) if before == self._picture_key else None
            if box is None:
                self._picture = QPixmap.fromImage(self._drawn(place, ratio))
                self._picture.setDevicePixelRatio(ratio)
            else:                               # the last frame, with only what moved drawn again
                self._draw_moved(place, ratio, box)
            self._picture_key = key
        return self._picture

    def _moved(self, ratio: float) -> QRect | None:
        """What of the drawing differs from the frame before, in whole pixels of the screen too, if it can be."""
        whole = QRect(0, 0, self.drawings.width, self.drawings.height)
        width, height = self._size(ratio)
        step = next((n for n in (1, 2) if n * width % whole.width() == 0 and n * height % whole.height() == 0
                     and whole.width() % n == 0 and whole.height() % n == 0), None)
        if step is None or not self.drawings.moves:
            return None
        box = self.drawings.moves[self.drawings.clips[self.clip][0] + self.at]
        left, top = box.x() // step * step, box.y() // step * step
        return QRect(left, top, -((left - box.x() - box.width()) // step) * step,
                     -((top - box.y() - box.height()) // step) * step) & whole

    def _draw_moved(self, place: QRect, ratio: float, around: QRect) -> None:
        cell = self._size(ratio)[0] / self.drawings.width
        image = self.drawings.image(self.clip, self.at, theme.is_dark(), around)
        self._picture.setDevicePixelRatio(1)
        painter = QPainter(self._picture)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        # Keep the small screen updates, but let Qt scale the source in a single
        # raster pass. Splitting it into tiles copied and scaled dozens of images.
        target = QRect(round(around.x() * cell), round(around.y() * cell),
                       round(around.width() * cell), round(around.height() * cell))
        if cell.is_integer():
            painter.drawImage(target, image)
        else:
            painter.drawImage(target.topLeft(), self._sized(image, cell, cell))
        if self._words:
            painter.setClipRect(target)
            self._dim(painter, place, ratio)
        painter.end()
        self._picture.setDevicePixelRatio(ratio)

    def _drawn(self, place: QRect, ratio: float) -> QImage:
        """The frame in pixels of the screen, dimmed under the words."""
        width, height = self._size(ratio)
        image = self._sized(self.drawings.image(self.clip, self.at, theme.is_dark()),
                            width / self.drawings.width, height / self.drawings.height)
        if self._words:
            painter = QPainter(image)
            self._dim(painter, place, ratio)
            painter.end()
        return image

    @staticmethod
    def _sized(image: QImage, across: float, down: float) -> QImage:
        size = QSize(round(image.width() * across), round(image.height() * down))
        if across % 1 == 0:
            return image.scaled(size)
        # each pixel of the art made whole pixels, then to size
        return image.scaled(image.size() * 3).scaled(size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)

    def _dim(self, painter: QPainter, place: QRect, ratio: float) -> None:
        painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        shade = self._shade(place)
        painter.drawImage(QRectF(0, 0, shade.width() * _SOFT * ratio, shade.height() * _SOFT * ratio), shade)

    def paint(self, painter: QPainter, region: QRegion) -> None:
        with theme.mode_of(self._window):       # a pop-up may be dark where Windows is light
            self._paint(painter, region)

    def _paint(self, painter: QPainter, region: QRegion) -> None:
        place = self.rect()
        if not region.intersects(place):
            return
        ratio = self._window.devicePixelRatioF()
        painter.save()
        painter.setOpacity(self._strength[0 if theme.is_dark() else 1])
        # On whole pixels of the screen: between them, Qt would lay a part of it elsewhere than the whole.
        at, on = QPointF(place.topLeft()), painter.deviceTransform().map(QPointF(place.topLeft()))
        at += QPointF(round(on.x()) - on.x(), round(on.y()) - on.y()) / ratio
        painter.drawPixmap(at, self._frame(place, ratio))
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
