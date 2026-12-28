"""How every app says something: a small card in the corner of the screen for what just happened,
and one question box for what needs an answer.

Written once, here in Hanami, and copied into each Qt app's ui\\ folder (tests\\check_copies.py
keeps them the same); it uses only suitetheme.py, suitesettings.py and suiteicons.py, shared the
same way.

    stack = ToastStack(icons.render_app_icon(20))
    stack.show('Saved', 'photo.png')                                # a card
    stack.show('Photo is ready', action=('Show in folder', show))   # with a button
    if ask(window, 'Delete this theme?', 'It cannot be brought back.', 'Delete'): ...
    tell(window, 'Could not save', 'The disk is full.')
"""

from __future__ import annotations

import ctypes
import re
from collections.abc import Callable

import shiboken6
from PySide6.QtCore import QObject, QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QFontMetrics, QGuiApplication, QPainter, QPixmap
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from . import suiteicons
from . import suitesettings
from . import suitetheme as theme

SHADOW = 0 if theme.glass_on() else 14       # on glass, Windows draws the shadow
WIDTH = 340
HEIGHT = 74
LINGER = 5000       # ms a card stays up (not counting while hovered); twice that with an error or a button
MOST = 4            # cards at once: a fifth sends the oldest away
# After a full-screen game, of what was kept back:
NEWS_MOST = 3       # the newest of the plain news shown as cards
ACTING_MOST = 8     # the newest with a button, a click or an error shown as cards: more would leave the screen
MARGIN = 8          # from the screen's edges
BOX = 420           # a question box's width
NAME_MOST = 160     # a longer run with no space in a question box is cut in its middle
NAME_WIDE = 300     # px: a run wider than this may be broken anywhere
WINDOW_NAME = 'Suite message'       # every app's cards, so one app's go above another's


class Toast(QWidget):
    closed = Signal(object)
    hovered = Signal(bool)          # the pointer came onto it (True) or left it

    TEXT_LEFT = 44                  # px into the card, past what is drawn at its left (paint_side)

    def __init__(self, title: str, detail: str = '', error: bool = False,
                 action: tuple[str, Callable[[], None]] | None = None, logo: QPixmap | None = None,
                 clicked: Callable[[], None] | None = None):
        """action: a button's words and what it does. clicked: what a click anywhere else on the
        card does, besides closing it. logo: the app's, about 20 px."""
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowTitle(WINDOW_NAME)
        theme.frost(self, own_mode=True)       # light or dark by what is behind it
        self.setMouseTracking(True)
        self.resize(WIDTH + 2 * SHADOW, HEIGHT + 2 * SHADOW)
        self.title, self.detail, self.error, self.action = title, detail, error, action
        self.clicked, self.logo = clicked, logo
        self.fraction: float | None = None      # a job's progress, drawn as a line; None for no job
        self._hover = ''
        self._leaving = False
        self.depth = 0              # in the stack: 0 in front, or how many are in front of it, folded
        self.waits = False          # news kept back during a game: its time runs only once it is in front
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.close_toast)
        self._linger()
        self._say_aloud()

    def _linger(self) -> None:
        if self.fraction is None and not self._leaving:
            self._timer.start(LINGER * (2 if self.error or self.action else 1))

    def hold(self, folded: bool) -> None:
        """For a card that waits: its time stops while it is behind others, and starts again in front."""
        if folded:
            self._timer.stop()
        elif not self._timer.isActive():
            self._linger()

    def _say_aloud(self) -> None:
        self.setAccessibleName(f'{self.title}. {self.detail}' if self.detail else self.title)

    @property
    def _card(self) -> QRectF:
        return QRectF(SHADOW, SHADOW, WIDTH, HEIGHT)

    @property
    def _close_rect(self) -> QRectF:
        return QRectF(self._card.right() - 30, self._card.top() + 8, 22, 22)

    @property
    def _action_rect(self) -> QRectF:
        """The button's, as wide as its words."""
        width = QFontMetrics(theme.font(9, QFont.DemiBold)).horizontalAdvance(self.action[0]) + 20 if self.action else 0
        return QRectF(self._card.right() - 12 - width, self._card.bottom() - 30, width, 22)

    def close_toast(self) -> None:
        if self._leaving:
            return
        self._leaving = True
        self._timer.stop()
        theme.fade_out(self, self._closed)

    def _closed(self) -> None:
        self.hide()
        self.closed.emit(self)
        self.deleteLater()

    # ------------------------------------------------------------------ mouse

    def enterEvent(self, event):
        self._timer.stop()
        self.hovered.emit(True)

    def leaveEvent(self, event):
        self._hover = ''
        self.update()
        self.hovered.emit(False)
        if self.fraction is None and not self._leaving:
            self._timer.start(LINGER // 2)

    def mouseMoveEvent(self, event):
        pos = event.position()
        hover = 'close' if self._close_rect.contains(pos) else (
            'action' if self.action and self._action_rect.contains(pos) else '')
        if hover != self._hover:
            self._hover = hover
            self.setCursor(Qt.PointingHandCursor if hover or self.clicked else Qt.ArrowCursor)
            self.update()

    def mouseReleaseEvent(self, event):
        pos = event.position()
        if self._leaving or not self._card.contains(pos):
            return
        if self._close_rect.contains(pos):
            done = None
        elif self.action and self._action_rect.contains(pos):
            done = self.action[1]
        else:
            done = self.clicked
            if done is None and self.fraction is not None:
                return                          # a job still going: only its × puts the card away
        self.close_toast()
        if done is not None:
            done()

    # ------------------------------------------------------------------ painting

    def paint_side(self, p: QPainter, card: QRectF) -> None:
        """What is at the card's left: the app's logo, or an app's own (Dropshift's flower)."""
        if self.logo is not None:
            p.drawPixmap(QRectF(card.left() + 14, card.top() + 12, 20, 20), self.logo, QRectF(self.logo.rect()))

    @theme.in_mode
    def paintEvent(self, event):
        c = theme.colors()
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        card = suitesettings.toast_card(self._card, self.depth)
        if theme.glass_on():
            theme.paint_glass(p, card)
        else:
            theme.paint_shadow(p, card, 12, SHADOW - 2, c.shadow)
            p.setPen(c.border)
            p.setBrush(c.card)
            p.drawRoundedRect(card.adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)
        if self.depth:                  # folded behind the one in front: only its edge shows
            p.end()
            return
        self.paint_side(p, card)
        left, width = card.left() + self.TEXT_LEFT, card.width() - self.TEXT_LEFT - 40
        p.setFont(theme.font(9.5, QFont.DemiBold))
        p.setPen(c.error if self.error else c.text)
        metrics = QFontMetrics(p.font())
        theme.draw_line(p, QRectF(left, card.top() + 11, width, 22), Qt.AlignVCenter,
                        metrics.elidedText(self.title, Qt.ElideMiddle, int(width)))
        self._paint_detail(p, card, left, c)
        if self.fraction is not None:
            track = QRectF(left, card.bottom() - 16, card.right() - 16 - left, 4)
            p.setPen(Qt.NoPen)
            p.setBrush(c.border)
            p.drawRoundedRect(track, 2, 2)
            p.setBrush(c.edge)
            done = QRectF(track)
            done.setWidth(max(4.0, track.width() * max(0.0, min(1.0, self.fraction))))
            p.drawRoundedRect(done, 2, 2)
        elif self.action:
            button = self._action_rect
            p.setPen(Qt.NoPen)
            p.setBrush(theme.ACCENT if self._hover == 'action' else c.chip)
            p.drawRoundedRect(button, 7, 7)
            p.setFont(theme.font(9, QFont.DemiBold))
            p.setPen(theme.ON_ACCENT if self._hover == 'action' else c.text)
            theme.draw_line(p, button, Qt.AlignCenter, self.action[0])
        p.drawPixmap(self._close_rect.adjusted(4, 4, -4, -4).toRect(),
                     suiteicons.pixmap('close_x', c.text if self._hover == 'close' else c.dim, 14, 2))
        p.end()

    def _paint_detail(self, p: QPainter, card: QRectF, left: float, c) -> None:
        """Under the title: two lines, or one beside a button or over a progress line."""
        p.setFont(theme.font(9))
        p.setPen(c.dim)
        metrics = QFontMetrics(p.font())
        width = card.right() - 14 - left
        if self.action or self.fraction is not None:
            if self.action:
                width = self._action_rect.left() - 10 - left
            theme.draw_line(p, QRectF(left, card.top() + (34 if self.fraction is None else 32), width, 18),
                            Qt.AlignVCenter, metrics.elidedText(self.detail, Qt.ElideRight, int(width)))
            return
        # two lines at most: the first broken between words, the second cut short if need be
        rows = _two_rows(self.detail, metrics, int(width))
        for row, words in enumerate(rows):
            theme.draw_line(p, QRectF(left, card.top() + 33 + row * 16, width, 16), Qt.AlignVCenter, words)


def _two_rows(text: str, metrics: QFontMetrics, width: int) -> list[str]:
    text = ' '.join(text.split())
    if not text:
        return []
    if metrics.horizontalAdvance(text) <= width:
        return [text]
    words, first = text.split(' '), ''
    while words and metrics.horizontalAdvance(f'{first} {words[0]}'.strip()) <= width:
        first = f'{first} {words.pop(0)}'.strip()
    if not first:                               # one long word: cut across both
        cut = len(text)
        while cut > 1 and metrics.horizontalAdvance(text[:cut]) > width:
            cut -= 1
        first, words = text[:cut], [text[cut:]]
    rest = ' '.join(words)
    cut = Qt.ElideRight if ' ' in rest else Qt.ElideMiddle      # a long name keeps its ending
    return [first] + ([metrics.elidedText(rest, cut, width)] if words else [])


class ToastStack(QObject):
    """Keeps an app's cards stacked upwards from the bottom-right corner, above any other app's."""

    idle = Signal()             # busy no more: the last card has gone, and none is held back

    def __init__(self, logo: QPixmap | None = None):
        super().__init__()
        self.logo = logo
        self._toasts: list[Toast] = []
        self._up: set[Toast] = set()            # the same, and those still fading away
        self._held: list[tuple] = []
        self._base = 0                  # px above the corner: over another app's cards
        self._spread = False
        self._fold = QTimer()           # the pointer gone from all of them: folded again, a moment later
        self._fold.setSingleShot(True)
        self._fold.setInterval(200)
        self._fold.timeout.connect(lambda: self._spread_out(False))
        self._watching = False

    @property
    def busy(self) -> bool:
        """Whether a card is up, or news is held back to be shown."""
        return bool(self._up or self._held)

    def show(self, title: str, detail: str = '', error: bool = False,
             action: tuple[str, Callable[[], None]] | None = None, logo: QPixmap | None = None,
             clicked: Callable[[], None] | None = None, waits: bool = False) -> Toast:
        toast = Toast(title, detail, error, action, logo if logo is not None else self.logo, clicked)
        toast.waits = waits
        return self.add(toast)

    def later(self, title: str, detail: str = '', **more) -> Toast | None:
        """The same, for news nobody asked for just now: kept back while a full-screen game is in
        front, and told when it is left. None if it was kept back."""
        if not theme.quiet_now():
            return self.show(title, detail, **more)
        if not self._watching:
            self._watching = True
            theme.on_game(self._game_changed)
        self._held.append((title, detail, more))
        return None

    def _game_changed(self, quiet: bool) -> None:
        """A game was left: what has a button, a click or an error, and the newest of the rest, as
        cards; one card more says how many others there were, and what they said."""
        if quiet or not self._held:
            return
        held, self._held = self._held, []
        acting = [n for n, (_, _, more) in enumerate(held)
                  if more.get('action') or more.get('clicked') or more.get('error')]
        news = [n for n in range(len(held)) if n not in acting]
        cards = set(acting[-ACTING_MOST:] + news[-NEWS_MOST:])
        rest = [held[n] for n in range(len(held)) if n not in cards]
        if rest:                                            # first, so it is behind the others
            words = '; '.join(f'{title}: {detail}' if detail else title for title, detail, _ in reversed(rest))
            self.show(f'and {len(rest)} more while you played', words, waits=True,
                      error=any(more.get('error') for _, _, more in rest))
        for n in sorted(cards):
            title, detail, more = held[n]
            self.show(title, detail, waits=True, **more)

    def add(self, toast: Toast) -> Toast:
        """A card of the app's own kind."""
        if not self._toasts:
            self._base = _others_above()
        toast.closed.connect(self._closed)
        toast.hovered.connect(self._hovered)
        self._toasts.append(toast)
        self._up.add(toast)
        counted = [t for t in self._toasts if not t.waits]        # those from a game all stay
        for old in [t for t in counted if t.fraction is None][:max(0, len(counted) - MOST)]:
            # Out of the stack at once: it only starts fading here, and while it was still counted
            # this went round for ever - Keytap hung at a fifth card (until 2026-10-26). One with a
            # job still going stays.
            if old is not toast:
                self._toasts.remove(old)
                old.close_toast()
        self._reflow()
        toast.show()
        return toast

    def _closed(self, toast: Toast) -> None:
        if toast in self._toasts:
            self._toasts.remove(toast)
        self._up.discard(toast)
        self._reflow()
        if not self.busy:
            self.idle.emit()

    def _hovered(self, on: bool) -> None:
        if on:
            self._fold.stop()
            self._spread_out(True)
        else:
            self._fold.start()

    def _spread_out(self, spread: bool) -> None:
        if spread != self._spread:
            self._spread = spread
            self._reflow()

    def _reflow(self) -> None:
        area = QGuiApplication.primaryScreen().availableGeometry()
        suitesettings.stack_toasts(self._toasts, QPoint(area.right() - MARGIN, area.bottom() - MARGIN - self._base),
                                   SHADOW, self._spread)
        for toast in self._toasts:
            if toast.waits:
                toast.hold(self._spread or toast.depth > 0)

    def titles(self) -> list[str]:
        return [toast.title for toast in self._toasts]

    def close_all(self) -> None:
        for toast in list(self._toasts):
            toast.close_toast()


class _Rect(ctypes.Structure):
    _fields_ = [(side, ctypes.c_int32) for side in ('left', 'top', 'right', 'bottom')]


def _others_above() -> int:
    """How far up from the corner other apps' cards reach now, in Qt's px: ours go above them."""
    screen = QGuiApplication.primaryScreen()
    if screen is None:
        return 0
    area, ratio = screen.availableGeometry(), screen.devicePixelRatio()
    highest = area.bottom()
    try:
        user32 = ctypes.WinDLL('user32')
        user32.FindWindowExW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p]
        user32.FindWindowExW.restype = ctypes.c_void_p
        user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
        user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Rect)]
        window, rect = None, _Rect()
        for _ in range(50):
            window = user32.FindWindowExW(None, window, None, WINDOW_NAME)
            if not window:
                break
            if user32.IsWindowVisible(window) and user32.GetWindowRect(window, ctypes.byref(rect)):
                top = area.top() + (rect.top - screen.geometry().top()) / ratio - (area.top() - screen.geometry().top())
                highest = min(highest, int(top) + SHADOW)
    except (AttributeError, OSError, TypeError):
        return 0
    up = area.bottom() - highest
    return up if 0 < up < area.height() // 2 else 0         # too far up: over them, rather than off the screen


# --------------------------------------------------------------------------- questions

def _breakable(text: str, font: QFont) -> str:
    """For a question box: a run with no space too wide for its line (a file's name) may break
    anywhere, so its ending shows; one over NAME_MOST characters is cut in its middle first."""
    metrics = QFontMetrics(font)

    def fit(found) -> str:
        run = found.group()
        if len(run) > NAME_MOST:
            run = f'{run[:NAME_MOST // 2]}…{run[1 - NAME_MOST // 2:]}'
        return '\u200b'.join(run) if metrics.horizontalAdvance(run) > NAME_WIDE else run

    return re.sub(r'\S+', fit, text)


class _Words(QLabel):
    """A question's words. What is drawn may hold places to break a long name; text() is as given."""

    def __init__(self, text: str, font: QFont):
        super().__init__()
        self.setTextFormat(Qt.PlainText)            # a file's or a login's name is never markup
        self.setFont(font)
        self.setWordWrap(True)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._given = text
        self.setText(_breakable(text, font))
        self.setAccessibleName(text)

    def text(self) -> str:
        return self._given


class Question(QDialog):
    """A question, or something that has to be read, in the suite's look: a title, a few words, and
    its buttons at the right, the one that goes ahead last."""

    def __init__(self, parent: QWidget | None, title: str, text: str, buttons: list[str], primary: int = -1,
                 safe: int = 0, extra: QWidget | None = None):
        """buttons: their words, left to right. primary: the one drawn in pink. safe: the one Enter,
        Esc and closing the box answer with. extra: a tick, say, under the words."""
        super().__init__(parent)
        theme.frost(self)
        theme.restyle(self, theme.card_style)
        self.setWindowTitle(QGuiApplication.applicationDisplayName() or title)
        self.setWindowModality(Qt.ApplicationModal)             # nothing else is used until it is answered
        self.setFont(theme.font(suitesettings.BODY))
        self.answer = self._safe = safe
        column = QVBoxLayout(self)
        column.setContentsMargins(24, 22, 24, 20)
        column.setSpacing(12)
        head = suitesettings.heading(title, theme.TYPE['heading'])
        head.setTextFormat(Qt.PlainText)
        head.setWordWrap(True)
        head.setText(_breakable(title, head.font()))
        head.setAccessibleName(title)
        column.addWidget(head)
        if text:
            column.addWidget(_Words(text, theme.font(suitesettings.BODY)))
        if extra is not None:
            column.addWidget(extra)
        column.addSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        self.buttons: list[QPushButton] = []
        for index, name in enumerate(buttons):
            button = QPushButton(name)
            button.setCursor(Qt.PointingHandCursor)
            button.setAutoDefault(True)                 # Enter presses the one Tab is on
            if index == primary % len(buttons):
                button.setProperty('role', 'primary')
            button.clicked.connect(lambda _=False, i=index: self._chosen(i))
            row.addWidget(button)
            self.buttons.append(button)
        self.buttons[safe].setDefault(True)
        self.buttons[safe].setFocus()
        column.addStretch(1)
        column.addLayout(row)
        self.setAccessibleDescription(text)
        self.setFixedWidth(BOX)
        self.setFixedHeight(column.totalHeightForWidth(BOX))        # a wrapped line asks for more than it needs

    def _chosen(self, index: int) -> None:
        self.answer = index
        self.accept()

    def reject(self) -> None:
        self.answer = self._safe
        super().reject()


def choose(parent: QWidget | None, title: str, text: str, buttons: list[str], primary: int = -1, safe: int = 0,
           extra: QWidget | None = None) -> int:
    """Which of the buttons was pressed; the safe one if the box was closed."""
    box = Question(parent, title, text, buttons, primary, safe, extra)
    box.exec()
    if not shiboken6.isValid(box):              # its window was destroyed under it, and it with that
        return safe
    if extra is not None:
        extra.setParent(None)                   # the caller reads it after the box has gone
    box.deleteLater()
    return box.answer


def ask(parent: QWidget | None, title: str, text: str, yes: str, no: str = 'Cancel', extra: QWidget | None = None) -> bool:
    """Whether to go ahead. The buttons say what they do ("Delete", not "Yes"). Esc doesn't go
    ahead, nor does Enter unless Tab has put the keyboard on that button."""
    return choose(parent, title, text, [no, yes], extra=extra) == 1


def tell(parent: QWidget | None, title: str, text: str = '', button: str = 'OK') -> None:
    """Something that has to be read before going on. What need not stop anyone is a card (ToastStack)."""
    choose(parent, title, text, [button])
