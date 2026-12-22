r"""The flower in the vault window's corner: under everything, never in the way, and when it moves -
offscreen.

    %LOCALAPPDATA%\KeytapBuild\venv\Scripts\python.exe tests\test_blossom.py

Nothing is shown on screen and no real vault is read.
"""

import os
import sys
import unittest
from pathlib import Path

os.environ.update(QT_QPA_PLATFORM='offscreen', SUITE_MOTION='1')
os.environ.setdefault('QT_QPA_FONTDIR', str(Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import QEventLoop, QPoint, Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QAbstractButton, QApplication, QLabel, QLineEdit, QScrollBar, QTextEdit,  # noqa: E402
                               QWidget)

app = QApplication.instance() or QApplication([])

from keytap.ui import suitebloom, suitetheme  # noqa: E402
from keytap.ui.vault_window import VaultWindow, sample_controller  # noqa: E402
from keytap.vault import Login  # noqa: E402

LOGINS = [Login('1', 'GitHub', 'sakura', 'pw-one', uris=tuple(f'https://site{n}.example.com' for n in range(8)))]


def run(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


class BlossomTest(unittest.TestCase):
    def setUp(self):
        self.battery, self.motion, self.used, self.front = False, True, True, True
        for owner, name, stand_in in ((suitebloom, 'on_battery', lambda: self.battery),
                                      (suitebloom, 'in_front', lambda window: self.front),
                                      (suitetheme, 'motion_on', lambda: self.motion)):
            self.addCleanup(setattr, owner, name, getattr(owner, name))
            setattr(owner, name, stand_in)
        self.controller = sample_controller(list(LOGINS))
        self.copied = []
        self.controller.copy = lambda value, label: self.copied.append(label)
        self.window = VaultWindow(self.controller)
        self.addCleanup(self.window.close)
        self.blossom = self.window.blossom
        # which window is in use, said here: offscreen, that is up to the platform
        self.window.isActiveWindow = lambda: self.used
        self.window.show()
        run(150)

    def spots(self, petals=True):
        """Spots of the window on the flower (or in its place, beside it), with what a click there lands on."""
        place = self.blossom.rect() & self.window.rect()
        for y in range(place.top() + 2, place.bottom(), 7):
            for x in range(place.left() + 2, place.right(), 7):
                spot = QPoint(x, y)
                if self.blossom.petal_at(spot) == petals:
                    yield spot, self.window.childAt(spot) or self.window

    def click(self, spot, target):
        QTest.mouseClick(target, Qt.LeftButton, Qt.NoModifier, target.mapFrom(self.window, spot))

    def toggles(self, spot, target) -> bool:
        """Whether a click there closes or opens the flower (with motion off, at once)."""
        before = self.blossom.clip
        self.click(spot, target)
        return self.blossom.clip != before

    @staticmethod
    def kind(widget) -> str:
        if isinstance(widget, QAbstractButton):
            return 'button'
        if isinstance(widget, QScrollBar):
            return 'scroll bar'
        if isinstance(widget, QLineEdit) or isinstance(widget, QTextEdit) or isinstance(widget.parent(), QTextEdit):
            return 'text'
        if isinstance(widget, QLabel):
            return 'label'
        return 'ground'

    def test_it_is_under_everything_and_takes_no_mouse(self):
        bed = self.blossom._bed
        self.assertIs([w for w in self.window.children() if isinstance(w, QWidget)][0], bed)
        self.assertTrue(bed.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertEqual(bed.focusPolicy(), Qt.NoFocus)
        self.assertEqual(bed.geometry(), self.blossom.rect())
        self.assertTrue(self.blossom.turns)

    def test_a_click_on_the_flower_where_nothing_else_is_toggles_it(self):
        self.motion = False
        seen = set()
        for spot, target in self.spots():
            kind = self.kind(target)
            if kind in ('ground', 'label') and seen.issuperset({kind}) is False:
                self.assertTrue(self.toggles(spot, target), (kind, target, spot))
                seen.add(kind)
        self.assertEqual(seen, {'ground', 'label'})
        self.assertEqual(self.copied, [])

    def test_the_locked_page_lets_it_be_clicked_too(self):
        self.motion = False
        self.controller.status.state, self.controller.unlocked = 'locked', False
        self.window.refresh()
        run(600)                        # the pages' change
        spot, target = next(self.spots())
        self.assertTrue(self.toggles(spot, target))

    def test_what_is_over_it_keeps_its_clicks(self):
        self.motion = False
        seen = set()
        page = self.window.details.verticalScrollBar()
        for spot, _ in list(self.spots()):
            page.setValue(0)                            # a click on the scroll bar scrolls the page
            target = self.window.childAt(spot) or self.window
            kind = self.kind(target)
            if kind in ('button', 'text', 'scroll bar') and target.isEnabled():
                if kind == 'button':
                    target.clicked.disconnect()         # nothing is to be opened in a browser
                    pressed = []
                    target.clicked.connect(lambda *_: pressed.append(True))
                    self.assertFalse(self.toggles(spot, target), (target.toolTip(), spot))
                    self.assertEqual(pressed, [True])
                else:
                    self.assertFalse(self.toggles(spot, target), (kind, target, spot))
                seen.add(kind)
        self.assertEqual(seen, {'button', 'text', 'scroll bar'})

    def test_a_press_on_something_disabled_does_nothing(self):
        """Qt passes it on to the window."""
        self.motion = False
        spot, button = next((s, t) for s, t in self.spots() if self.kind(t) == 'button')
        button.setEnabled(False)
        self.assertFalse(self.toggles(spot, button))

    def test_a_press_in_a_texts_margin_does_nothing(self):
        """Qt passes that on to the window too."""
        self.motion = False
        spot = next(s for s, t in self.spots() if self.kind(t) == 'ground')
        note = QTextEdit(self.window)
        note.setGeometry(spot.x() - 100, spot.y() - 5, 300, 200)
        note.setViewportMargins(120, 40, 10, 10)
        note.show()
        self.assertIs(self.window.childAt(spot), note)
        self.assertFalse(self.toggles(spot, note))

    def test_a_row_and_the_glass_beside_the_petals_do_nothing(self):
        self.motion = False
        view = self.window.list
        row = view.visualRect(view.model().index(0, 0)).center()
        self.assertFalse(self.toggles(view.viewport().mapTo(self.window, row), view.viewport()))
        spot, target = next((s, t) for s, t in self.spots(petals=False) if self.kind(t) == 'ground')
        self.assertFalse(self.toggles(spot, target))

    def turn(self, way: str, then: str):
        """One click: closing or opening, a second click midway doing nothing, then the other loop."""
        blossom = self.blossom
        blossom.toggle()
        blossom._timer.stop()           # stepped by hand from here
        for _ in range(500):
            if blossom.clip.startswith(way):
                break
            blossom.step()
        self.assertTrue(blossom.clip.startswith(way), blossom.clip)
        k = int(blossom.clip[-1])
        blossom.step()
        midway = (blossom.clip, blossom.at)
        blossom.toggle()
        self.assertEqual((blossom.clip, blossom.at, blossom._asked), (*midway, False))
        for _ in range(500):
            if blossom.clip == then:
                break
            blossom.step()
        drawings = blossom.drawings
        self.assertEqual((blossom.clip, blossom.at), (then, (k + 1) * drawings.turn % drawings.clips[then][1]))

    def test_it_closes_then_opens(self):
        self.turn('close', 'shut')
        self.turn('open', 'loop')

    def moved(self, ms=500):
        before = (self.blossom.clip, self.blossom.at)
        run(ms)
        return (self.blossom.clip, self.blossom.at) != before

    def test_it_sways_while_the_window_is_in_use(self):
        self.assertTrue(self.blossom.moving())
        self.assertTrue(self.moved())

    def test_still_when_not_in_front_or_on_battery(self):
        for what, value in (('front', False), ('battery', True), ('used', False)):
            with self.subTest(what):
                setattr(self, what, value)
                self.blossom._check()
                run(100)
                self.assertFalse(self.blossom.moving())
                self.assertFalse(self.moved())
                setattr(self, what, not value)
                self.blossom._check()
                self.assertTrue(self.moved())

    def test_still_with_animations_off(self):
        self.motion = False
        self.blossom._check()
        run(100)
        self.assertFalse(self.moved())


if __name__ == '__main__':
    unittest.main(verbosity=2)
