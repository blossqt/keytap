r"""Keytap's pop-ups are drawn at the scale of the screen they show on, on every screen, whichever
screen they showed on before (the user's fill pop-up came out zoomed on 0.2.61: sized while Windows still
had it on a screen at another scale).

    %LOCALAPPDATA%\KeytapBuild\venv\Scripts\python.exe tests\test_popup_scale.py

Real windows are shown, briefly, on each screen in turn and back again. With one screen, or all
at one scale, it still checks each screen but cannot catch the mix-up.
"""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'app'))

from PySide6.QtCore import QPoint, QRect, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

app = QApplication.instance() or QApplication([])

from keytap import win32  # noqa: E402
from keytap.ui import card  # noqa: E402
from keytap.ui.inline import InlineMenu  # noqa: E402


def settle():
    for _ in range(20):
        app.processEvents()


def tour():
    """Every screen, then back the other way: each move goes to a screen at another scale."""
    screens = app.screens()
    return screens + screens[-2::-1] if len(screens) > 1 else screens


def field_on(screen):
    """A login box 300 by 40 (logical) in the middle of a screen, as focus.py gives one: in
    Windows' own pixels."""
    middle = screen.availableGeometry().center()
    left, top = card.to_physical(middle - QPoint(150, 120))
    ratio = screen.devicePixelRatio()
    return SimpleNamespace(rect=(left, top, left + round(300 * ratio), top + round(40 * ratio)),
                           kind='username', page='https://account.example.com/')


class PopupScaleTests(unittest.TestCase):
    def check_true_to(self, window, screen):
        name = screen.name()
        self.assertIs(window.screen(), screen, f'on {name}')
        self.assertAlmostEqual(window.devicePixelRatioF(), screen.devicePixelRatio(), 3,
                               f'drawn at {name}\'s scale')
        left, top, right, bottom = win32.window_rect(int(window.winId()))
        ratio = screen.devicePixelRatio()
        self.assertLessEqual(abs((right - left) - window.width() * ratio), 2,
                             f'as wide on {name} as it is drawn ({right - left} px for {window.width()})')
        self.assertLessEqual(abs((bottom - top) - window.height() * ratio), 2,
                             f'as tall on {name} as it is drawn ({bottom - top} px for {window.height()})')

    def test_fill_popup_on_every_screen(self):
        menu = InlineMenu()
        menu.grab()                     # as Keytap warms it up: painted, never shown
        try:
            for screen in tour():
                menu.present(field_on(screen), [], 'account.example.com', 'Browser')
                settle()
                with self.subTest(screen=screen.name()):
                    self.check_true_to(menu, screen)
                    self.assertGreaterEqual(menu.width(), 290)
                    self.assertTrue(screen.availableGeometry().contains(menu.geometry().center()))
                menu.hide()             # as it is between boxes: Esc, a click elsewhere, the box left
                settle()
            for screen in tour():           # and moved while it is still up, box to box
                menu.present(field_on(screen), [], 'account.example.com', 'Browser')
                settle()
                with self.subTest(screen=screen.name(), shown=True):
                    self.check_true_to(menu, screen)
        finally:
            menu.hide()
            menu.deleteLater()
            settle()

    def test_place_on_every_screen(self):
        window = QWidget(None, Qt.FramelessWindowHint | Qt.Tool)     # no border to measure
        window.resize(320, 200)
        try:
            for screen in tour():
                area = screen.availableGeometry()
                card.place(window, QRect(area.center().x() - 160, area.center().y() - 100, 320, 200))
                window.show()
                settle()
                with self.subTest(screen=screen.name()):
                    self.check_true_to(window, screen)
                    self.assertEqual((window.width(), window.height()), (320, 200))
                window.hide()           # moved while hidden next time, as the pop-up is
                settle()
        finally:
            window.hide()
            window.deleteLater()
            settle()

    def test_stale_scale_is_made_afresh(self):
        """A pop-up Qt draws at another scale than Windows gives its screen (a Keytap running for
        days, 2026-12-11) gets a new native window, and still shows, painted, where it should."""
        menu = InlineMenu()
        screen = app.screens()[0]
        try:
            menu.present(field_on(screen), [], 'account.example.com', 'Browser')
            settle()
            before = int(menu.winId())
            real = card._scale_at
            calls = []

            def stale_once(geometry):
                calls.append(geometry)
                return menu.devicePixelRatioF() + 0.25 if len(calls) == 1 else real(geometry)
            with mock.patch.object(card, '_scale_at', stale_once):
                menu.present(field_on(screen), [], 'account.example.com', 'Browser')
                settle()
            self.assertNotEqual(int(menu.winId()), before, 'a new native window')
            self.assertTrue(menu.isVisible())
            self.check_true_to(menu, screen)
            self.assertFalse(menu.grab().isNull())
        finally:
            menu.hide()
            menu.deleteLater()
            settle()


if __name__ == '__main__':
    unittest.main()
