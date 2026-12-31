"""Offscreen picker, actions and offline identity checks using synthetic logins."""

import os
from pathlib import Path
import sys
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QPA_FONTDIR', str(Path(os.environ['WINDIR']) / 'Fonts'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QMenu

app = QApplication.instance() or QApplication([])

from keytap import matching, typer, win32
from keytap.login_search import LoginIndex, website
from keytap.ui import icons, site_marks
from keytap.ui.picker import Picker
from keytap.vault import Login
from test_locking import make_controller


class QuickPickerTests(unittest.TestCase):
    def setUp(self):
        self.one = Login('a', 'GitHub', 'first', 'example', uris=('https://github.com',), folder_id='1')
        self.two = Login('b', 'GitHub', 'second', 'example', uris=('https://github.com',))
        self.other = Login('c', 'GitLab', 'third', 'example', uris=('https://gitlab.com',))
        self.logins = [self.one, self.two, self.other]
        self.index = LoginIndex(self.logins)
        self.window = win32.WindowInfo(1, 'Example', '', 123, '')
        self.picker = Picker()

    def tearDown(self):
        self.picker.close()

    def test_suggestions_are_explicit_and_never_extend_domain_or_password_search(self):
        self.picker.prepare(self.index, [], 'github.com')
        for query in ('githbu', 'githb', 'gitthub', 'githob'):
            self.picker.search.setText(query)
            self.assertEqual(self.picker.model.rows, self.logins[:2])
            self.assertTrue(self.picker.model.similar)
        for query in ('githbu.com', 'example', 'gitzzzz', 'gitlba.con'):
            self.picker.search.setText(query)
            self.assertFalse(self.picker.model.rows, query)
        # The existing site-name search can find "GitLab" on another suffix.
        self.picker.search.setText('gitlab.con')
        self.assertFalse(self.picker.model.similar)
        self.assertEqual(self.picker.model.rows, [self.other])
        self.picker.search.setText('github')
        self.assertFalse(self.picker.model.similar)

    def test_frequency_breaks_ties_only_in_search_and_preserves_site_matches(self):
        matches = [matching.Match(login, matching.PAGE) for login in self.logins[:2]]
        self.picker.prepare(self.index, matches, 'github.com', uses={'b': 2, 'c': 40}, folders={'1': 'Work'})
        self.assertIn('Work', self.picker.model.index(0, 0).data(Qt.AccessibleTextRole))
        self.picker.search.setText('git')
        self.assertEqual(self.picker.model.rows, [self.two, self.one, self.other])
        self.assertIsNone(matching.sure_choice(matches))
        self.picker.search.clear()
        self.assertIs(self.picker.current(), self.one)

    def test_offline_marks_follow_domains_not_names(self):
        ink = QColor('red')
        for domain in site_marks.SITES:
            login = Login('0', 'Title', uris=(f'https://www.{domain}',))
            icon = icons.site_icon(login, 18, ink)
            self.assertIsNotNone(icon, domain)
            self.assertIs(icon, icons.site_icon(login, 18, ink))
        self.assertIsNone(icons.site_icon(Login('0', 'GitHub', uris=('https://github.com.example.org',)), 18, ink))

    def test_launch_only_saved_websites(self):
        for uri in ('file:///C:/a', 'javascript:alert(1)', 'app://game.exe', 'https://user:pw@example.org',
                    'x.exe', 'ftp://example.org', 'https://example.org\\path'):
            self.assertIsNone(website(Login('0', 'Title', uris=(uri,))), uri)
        login = Login('0', 'Title', uris=('https://ignored.org', 'https://never.org', 'example.org'),
                      uri_match=(matching.REGEX, matching.NEVER, None))
        self.assertEqual(website(login).toString(), 'https://example.org')

    def test_menu_and_generator_do_not_change_the_remembered_account(self):
        p = self.picker
        p.prepare(self.index, [], 'github.com', 'Always use this login')
        p.remember.setChecked(True)
        generated, chosen, menu = [], [], []
        p.generator.connect(lambda: generated.append(True))
        p.chosen.connect(lambda *args: chosen.append(args))

        def inspect():
            popup = p.findChild(QMenu)
            menu.extend(action.text() for action in popup.actions())
            popup.close()
        QTimer.singleShot(0, inspect)
        p._more()
        for label in ('Copy password', 'Open website', 'Generate password', 'New login'):
            self.assertIn(label, menu)
        p._generate()
        self.assertEqual((generated, chosen), ([True], []))

    def test_reprompt_and_stale_picker(self):
        c = make_controller()
        c._confirm = mock.Mock()
        protected = Login('x', 'Private', uris=('https://example.org',), reprompt=True)
        c.logins = [protected]
        with mock.patch('keytap.app.QDesktopServices.openUrl') as opened:
            c._picked(self.window, protected, 'website', '')
            c._confirm.assert_called_once()
            opened.assert_not_called()
            c._confirm.call_args.args[1]()
            opened.assert_called_once()
            c.toasts.show = mock.Mock()
            c.logins = []
            c._picked(self.window, protected, 'all', 'login')
            self.assertFalse(c.settings.links)
            c._confirm.assert_called_once()

    def test_blank_card_is_used_once_and_lock_clears_usage_and_index(self):
        c = make_controller()
        c._show_card = mock.Mock()
        with mock.patch('keytap.app.theme.quiet_now', return_value=False):
            c._warm_up()
        blank = c._spare_picker
        self.assertIsNone(blank._index)
        self.assertFalse(blank.model.rows)
        c._choose('pick', self.window)
        self.assertIs(c._show_card.call_args.args[0], blank)
        self.assertIsNone(c._spare_picker)
        c._typed(typer.DONE, None, self.window, c.logins[0], False)
        self.assertTrue(c._uses)
        with mock.patch.object(c, '_close_windows'):
            c._forget_vault()
        self.assertIsNone(c._login_index)
        self.assertIsNone(c._uses)
        self.assertIsNone(c._just_typed)
        blank.deleteLater()


if __name__ == '__main__':
    unittest.main()
