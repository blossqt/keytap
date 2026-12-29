r"""The flower in the vault window's corner: under everything, never in the way, and when it moves -
offscreen.

    %LOCALAPPDATA%\KeytapBuild\venv\Scripts\python.exe tests\test_blossom.py

Nothing is shown on screen and no real vault is read.
"""

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.update(QT_QPA_PLATFORM='offscreen', SUITE_MOTION='1')
os.environ.setdefault('QT_QPA_FONTDIR', str(Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import QEventLoop, QPoint, Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QAbstractButton, QAbstractScrollArea, QApplication, QLineEdit,  # noqa: E402
                               QScrollBar, QWidget)

app = QApplication.instance() or QApplication([])

from keytap.ui import suitebloom, suitetheme  # noqa: E402
from keytap.ui import dialogs, theme  # noqa: E402
from keytap.ui.vault_window import VaultWindow, sample_controller  # noqa: E402
from keytap.vault import Login, Status  # noqa: E402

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

    def test_nothing_is_painted_between_the_flower_and_a_value(self):
        from keytap.ui.vault_window import _Text
        texts = [t for t in self.window.findChildren(_Text) if t.isVisible()]
        self.assertGreater(len(texts), 2)
        self.assertFalse([t.text() for t in texts if t.viewport().autoFillBackground()])
        suitetheme._suite_changed()                 # as when light or dark changes
        run(50)
        self.assertFalse([t.text() for t in texts if t.viewport().autoFillBackground()])

    def test_it_is_under_everything_and_takes_no_mouse(self):
        bed = self.blossom._bed
        self.assertIs([w for w in self.window.children() if isinstance(w, QWidget)][0], bed)
        self.assertTrue(bed.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertEqual(bed.focusPolicy(), Qt.NoFocus)
        self.assertEqual(bed.geometry(), self.blossom.rect())

    def petal(self) -> QPoint:
        """A spot of the window on the flower, with nothing there that takes a click of its own."""
        blossom = self.blossom
        place = blossom.rect()
        image = blossom.drawings.image(blossom.clip, blossom.at, suitetheme.is_dark())
        for y in range(place.top() + 2, min(place.bottom(), self.window.height()), 7):
            for x in range(place.left() + 2, min(place.right(), self.window.width()), 7):
                on = image.pixelColor((x - place.x()) * image.width() // place.width(),
                                      (y - place.y()) * image.height() // place.height())
                under = self.window.childAt(x, y) or self.window
                if on.alpha() == 255 and not isinstance(under, (QAbstractButton, QLineEdit, QScrollBar)) \
                        and not isinstance(under.parent(), QAbstractScrollArea):      # a list's or a text's
                    return QPoint(x, y)
        self.fail('no bare petal')

    def test_a_click_on_the_flower_changes_nothing(self):
        self.motion = False                 # it holds still, so any change would be the click's
        self.blossom._check()
        spot, pressed = self.petal(), []
        self.window.mousePressEvent = lambda event: pressed.append(event.position().toPoint())
        before = self.blossom.clip, self.blossom.at
        under = self.window.childAt(spot) or self.window
        QTest.mouseClick(under, Qt.LeftButton, Qt.NoModifier, under.mapFrom(self.window, spot))
        run(100)
        self.assertEqual(pressed, [spot], 'no event filter swallowed the press')
        self.assertEqual((self.blossom.clip, self.blossom.at), before)
        self.assertEqual(before[0], 'loop')
        self.assertEqual(self.copied, [])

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


class SettingsTest(unittest.TestCase):
    def dialog(self, **values):
        """The Settings page of a stand-in controller, its settings the ones given over these."""
        controller = mock.MagicMock()
        controller.unlocked = False
        controller.status = Status('locked', 'sakura@example.com', '')
        controller.hotkey_problems, controller.cli_version, controller.hello_supported = {}, '', False
        controller.hello_on.return_value = False
        settings = controller.settings
        settings.hotkeys = {'type': 'Ctrl+Alt+A', 'pick': 'Ctrl+Alt+Shift+A'}
        settings.links, settings.inline_muted, settings.sequence = {}, [], '{PASSWORD}'
        settings.key_delay, settings.idle_minutes = 10, 30
        for flag in ('compat_typing', 'inline', 'lock_with_windows', 'tray_shown'):
            setattr(settings, flag, False)
        for name, value in values.items():
            setattr(settings, name, value)
        with mock.patch.object(dialogs.background, 'run'), \
                mock.patch.object(dialogs.win32, 'starts_with_windows', return_value=False):
            window = VaultWindow(controller)
            page = window.show_settings()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        return page

    def test_locking_updates_open_settings_and_keeps_unsaved_choices(self):
        from keytap.app import Controller
        made = self.dialog(links={'example.exe': LOGINS[0].id, 'other.exe': '2'}, lock_with_windows=True)
        c = made.controller
        # (what a VaultWindow does for its Settings: tests/test_vault_window.py)
        c._windows = {'vault': SimpleNamespace(refresh=made.refresh)}
        c._generation, c.card, c.hello_supported, c.typing = 0, None, True, False
        for name in ('lock', '_forget_vault', '_close_windows', '_refresh_vault', 'link_target', 'login_name'):
            setattr(c, name, getattr(Controller, name).__get__(c))

        def set_state(state):
            c.unlocked = c.logins is not None
            Controller._set_state(c, state)
        c._set_state = set_state
        made._links.takeItem(1)
        made._delay.setValue(25)
        with mock.patch('keytap.app.background.run'), \
                mock.patch('keytap.app.win32.idle_seconds', return_value=36000):
            for action in (Controller.lock, Controller._check_idle, Controller._windows_locking, Controller.sign_out):
                with self.subTest(action.__name__):
                    c.logins = list(LOGINS)
                    set_state('unlocked')
                    shown = made._links.item(0).text()
                    self.assertIn(LOGINS[0].name, shown)
                    self.assertTrue(made._sync.isEnabled())
                    self.assertTrue(made._hello.isEnabled() or c.hello_on())
                    theme.suitetheme._laid['a login a pop-up listed'] = theme.suitetheme._rises['and'] = None
                    action(c)
                    self.assertNotIn('a login a pop-up listed', theme.suitetheme._laid)
                    self.assertNotIn('and', theme.suitetheme._rises)
                    self.assertNotIn(LOGINS[0].name, made._links.item(0).text())
                    self.assertIn('unlock to see which', made._links.item(0).text())
                    self.assertFalse(made._sync.isEnabled())
                    self.assertEqual(made._lock.text(), 'Unlock…')
                    self.assertEqual(made._state.text(), 'Not signed in to Bitwarden'
                                     if action is Controller.sign_out else 'Locked')
                    out = action is Controller.sign_out
                    self.assertEqual('sakura@example.com' in made._account.text(), not out)
                    self.assertEqual(made._sign.text(), 'Sign in…' if out else 'Sign out')
                    self.assertEqual((made._links.count(), made._delay.value()), (1, 25))

    def test_how_it_works_changes_starting_with_windows_only_when_asked(self):
        for before in (False, True):
            for way, toggle, change in (('close', True, False), ('reject', True, False), ('accept', False, False),
                                        ('accept', True, True)):
                with self.subTest(before=before, way=way, toggle=toggle), \
                        mock.patch.object(dialogs.win32, 'starts_with_windows', return_value=before), \
                        mock.patch.object(dialogs.win32, 'set_start_with_windows') as put:
                    made = dialogs.WelcomeDialog({}, signed_in=True)
                    self.addCleanup(made.deleteLater)
                    made.show()
                    self.assertEqual(made.startup.isChecked(), before)
                    if toggle:
                        made.startup.toggle()
                    getattr(made, way)()
                    self.assertEqual(put.call_args_list, [mock.call(not before)] if change else [])

    def test_the_first_time_starting_with_windows_is_suggested(self):
        with mock.patch.object(dialogs.win32, 'starts_with_windows', return_value=False), \
                mock.patch.object(dialogs.win32, 'set_start_with_windows') as put:
            made = dialogs.WelcomeDialog({}, signed_in=True, first=True)
            self.addCleanup(made.deleteLater)
            self.assertTrue(made.startup.isChecked())
            made.accept()
            put.assert_called_once_with(True)

    def test_settings_has_the_flower_in_place_of_the_photo(self):
        page = self.dialog()
        window = page.window()
        window.show()
        QApplication.processEvents()
        # Settings is a page of the vault window: the window's flower, and none of its own.
        self.assertFalse(hasattr(page, 'blossom'))
        bed = window.blossom._bed
        self.assertIs([w for w in window.children() if isinstance(w, QWidget)][0], bed)
        self.assertEqual(bed.geometry(), window.blossom.rect())
        window.blossom._find_words()
        self.assertTrue(window.blossom._words, 'dimmed under its words')
        window.close_settings()
        window.blossom._find_words()
        self.assertFalse(window.blossom._words, 'and as it was over the vault')
        self.assertEqual(list(Path(theme.__file__).parent.glob('*.jpg')), [])


class PickerBlossomTest(unittest.TestCase):
    def test_the_login_window_has_it_under_its_words(self):
        from keytap.matching import URI
        from keytap.ui.picker import Picker
        picker = Picker(LOGINS, [SimpleNamespace(login=LOGINS[0], strength=URI)], 'example.com')
        self.addCleanup(picker.close)
        picker.changeEvent = lambda event: None         # not closed for want of the focus
        picker.show()
        run(150)
        blossom = picker.blossom
        blossom._find_words()
        self.assertTrue(blossom._words, 'dimmed where its words are')
        with_it = picker.grab().toImage()
        picker.blossom = None
        without = picker.grab().toImage()
        self.assertNotEqual(with_it, without)
        ratio = with_it.devicePixelRatio()
        corner = with_it.pixelColor(round(ratio), round(ratio))
        self.assertEqual(corner, without.pixelColor(round(ratio), round(ratio)), 'nothing outside the rounded card')


if __name__ == '__main__':
    unittest.main(verbosity=2)
