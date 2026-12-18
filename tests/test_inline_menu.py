r"""Right-clicking a login in the fill pop-up gives a menu to fill one part of it or copy one
(the user, 2026-12-16: Discord's password box wouldn't fill, so copying the password had to be one
click away, without opening the vault).

    %LOCALAPPDATA%\KeytapBuild\venv\Scripts\python.exe tests\test_inline_menu.py

A real pop-up and menu are shown, briefly, on the main screen.
"""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'app'))

from PySide6.QtCore import QDeadlineTimer, QPoint, QTimer  # noqa: E402
from PySide6.QtGui import QContextMenuEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from keytap.matching import PAGE  # noqa: E402
from keytap.ui import card  # noqa: E402
from keytap.ui.inline import InlineMenu  # noqa: E402
from keytap.vault import Login  # noqa: E402


def settle():
    for _ in range(20):
        app.processEvents()


def field():
    screen = app.primaryScreen()
    middle = screen.availableGeometry().center()
    left, top = card.to_physical(middle - QPoint(150, 120))
    ratio = screen.devicePixelRatio()
    return SimpleNamespace(rect=(left, top, left + round(300 * ratio), top + round(40 * ratio)),
                           kind='password', page='https://discord.com/login')


FULL = Login(id='a', name='discord.com', username='someone@example.com', password='hunter2', totp='JBSWY3DPEHPK3PXP')
BARE = Login(id='b', name='discord.com', username='other@example.com')      # no password, no code


class InlineMenuTests(unittest.TestCase):
    def setUp(self):
        self.menu = InlineMenu()
        self.menu.present(field(), [(FULL, PAGE), (BARE, PAGE)], 'discord.com', 'Discord.exe')
        settle()
        self.acted = []
        self.chosen = []
        self.menu.acted.connect(lambda login, what: self.acted.append((login.id, what)))
        self.menu.chosen.connect(lambda login: self.chosen.append(login.id))
        self.timers = []

    def later(self, ms: int, then):
        """Run then in ms, within this test only: a timer left running once its test is over went
        off in the next one, and closed that test's menu before it was looked at (2026-12-18:
        test_hiding_closes_menu's pick, due at 150 ms, shut test_menu_offers_each_part's menu)."""
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(then)
        timer.start(ms)
        self.timers.append(timer)

    def tearDown(self):
        for timer in self.timers:
            timer.stop()
        self.menu.hide()
        self.menu.deleteLater()
        settle()

    def right_click(self, row: int, pick: str | None):
        """Right-click a row; once its menu is up, pick the entry with this label (None: Esc).

        Returns only once its own pick has run, even if the menu went early (the pop-up was hidden
        under it): a pick left waiting would go off in the next test and close that test's menu."""
        seen = {}
        tries = QDeadlineTimer(2000)

        def choose():
            popup = QApplication.activePopupWidget()
            if popup is None and self.menu._menu is not None and not tries.hasExpired():
                QTimer.singleShot(10, choose)       # made but not up yet (a busy PC): look again
                return
            seen['picked'] = True
            seen['menu'] = popup
            if popup is None:
                return
            seen['labels'] = [(a.text(), a.isEnabled()) for a in popup.actions() if not a.isSeparator()]
            seen['row_lit'] = self.menu._menu_row == row
            entry = next((a for a in popup.actions() if a.text() == pick), None)
            if entry is not None:
                entry.trigger()
            popup.close()
        self.later(150, choose)
        local = self.menu._row_rect(row).center().toPoint()
        event = QContextMenuEvent(QContextMenuEvent.Mouse, local, self.menu.mapToGlobal(local))
        QApplication.sendEvent(self.menu, event)
        settle()
        deadline = QDeadlineTimer(4000)
        while 'picked' not in seen and not deadline.hasExpired():
            QTest.qWait(10)
        self.assertIn('picked', seen, 'the pick ran')
        return seen

    def test_menu_offers_each_part(self):
        seen = self.right_click(0, None)
        self.assertIsNotNone(seen.get('menu'), 'a menu opened')
        self.assertTrue(seen['row_lit'], 'the login right-clicked stays lit while its menu is up')
        self.assertEqual([label for label, _ in seen['labels']],
                         ['Fill it in', 'Fill the username', 'Fill the password', 'Fill the verification code',
                          'Copy the username', 'Copy the password', 'Copy the verification code'])
        self.assertTrue(all(enabled for _, enabled in seen['labels']))
        self.assertEqual(self.acted, [])
        self.assertIsNone(self.menu._menu_row, 'unlit once the menu has gone')

    def test_missing_parts_are_greyed(self):
        self.assertEqual(dict(self.menu.menu_actions(1)),
                         {'inline': True, 'username': True, 'password': False, 'totp': False,
                          'copy_username': True, 'copy_password': False, 'copy_totp': False})

    def test_copy_password(self):
        self.right_click(0, 'Copy the password')
        self.assertEqual(self.acted, [('a', 'copy_password')])
        self.assertEqual(self.chosen, [], 'a right-click never fills the whole login by itself')

    def test_fill_username(self):
        self.right_click(1, 'Fill the username')
        self.assertEqual(self.acted, [('b', 'username')])

    def test_no_menu_on_search_row(self):
        seen = self.right_click(2, 'Copy the password')
        self.assertIsNone(seen.get('menu'))
        self.assertEqual(self.acted, [])
        self.assertEqual(self.menu.menu_actions(2), [])

    def test_hiding_closes_menu(self):
        def hide_under_it():
            self.menu.hide()        # as the app does when the box loses the keyboard
        self.later(100, hide_under_it)
        seen = self.right_click(0, None)
        self.assertIsNone(seen.get('menu'), 'the menu went with the pop-up')
        self.assertIsNone(QApplication.activePopupWidget())


if __name__ == '__main__':
    unittest.main()
