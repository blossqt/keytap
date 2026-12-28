r"""Keytap's vault window, offscreen, on a made-up vault.

    %LOCALAPPDATA%\KeytapBuild\venv\Scripts\python.exe tests\test_vault_window.py

Nothing is shown on screen and no real vault is read.
"""

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
# Windows' own fonts: offscreen Qt otherwise has none, and draws every letter as a wide box.
os.environ.setdefault('QT_QPA_FONTDIR', str(Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QAbstractButton, QApplication, QComboBox, QDialogButtonBox,  # noqa: E402
                               QKeySequenceEdit, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
                               QTextEdit, QWidget)

app = QApplication.instance() or QApplication([])

from keytap.ui.vault_window import DOTS, VaultWindow, sample_controller, spaced, web_vault  # noqa: E402
from keytap.vault import Login  # noqa: E402

SECRET = 'JBSWY3DPEHPK3PXP'
ANDROID = 'android://TaLviCw10Tcjk_stQJrL0-uOoXrTtEcKX9q5DFB329e7as4oeNxHU0QgqH9uZtNdK2Qx@com.instagram.android'
LOGINS = [
    Login('1', 'store.steampowered.com', 'viridaria', 'pw-one', uris=('https://store.steampowered.com',),
          favorite=True, folder_id='g'),
    Login('2', 'Steam Community', 'smurf', 'pw-two', uris=('https://steamcommunity.com',), folder_id='g'),
    Login('3', 'GitHub', 'blossqt', 'pw-three', totp=SECRET, folder_id='w', fields=(('PIN', '2468'),),
          hidden=frozenset({'PIN'}), notes='Work account.'),
    Login('4', 'Bank', 'me', 'pw-four', reprompt=True),
    Login('5', 'android.instagram.com', 'sam_example', 'pw-five-' + 'x' * 60, uris=(
        ANDROID, 'https://www.instagram.com/accounts/login/?next=https%3A%2F%2Fwww.instagram.com%2Fdirect%2F')),
]


def texts(widget) -> str:
    return '\n'.join([label.text() for label in widget.findChildren(QLabel)] +
                     [text.text() for text in widget.findChildren(QTextEdit)])


class VaultWindowTest(unittest.TestCase):
    def setUp(self):
        self.controller = sample_controller(list(LOGINS), {'g': 'Games', 'w': 'Work'})
        self.copied = []
        self.confirmations = []
        self.controller.copy = lambda value, label: self.copied.append((label, value))
        self.controller.confirm = lambda login, then, near: self.confirmations.append((login.id, then))
        self.window = VaultWindow(self.controller)

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()

    def names(self) -> list[str]:
        return [self.window.list.item(i).data(0x0100).name for i in range(self.window.list.count())]

    def select(self, name: str) -> None:
        self.window.list.setCurrentRow(self.names().index(name))

    def test_lists_sorted_with_filters_and_folders(self):
        self.assertEqual(self.names(), ['android.instagram.com', 'Bank', 'GitHub', 'Steam Community',
                                        'store.steampowered.com'])
        filters = filter_rows(self.window.filters)
        self.assertEqual(filters, ['All items   5', 'Favourites   1', 'Verification codes   1', 'Types', 'Logins   5',
                                   'Cards   0', 'Identities   0', 'Notes   0', 'SSH keys   0', 'Folders',
                                   'Games   2', 'Work   1', 'No folder   2', '', 'Archive   0', 'Trash   0'])
        self.window.filters.setCurrentRow(10)                # Games
        self.assertEqual(self.names(), ['Steam Community', 'store.steampowered.com'])
        self.window.filters.setCurrentRow(1)                 # Favourites
        self.assertEqual(self.names(), ['store.steampowered.com'])

    def test_rows_fit_the_list_as_it_narrows(self):
        """A row was as wide as the list first measured, so a narrower list (or its scroll bar
        coming) left rows running under the bar, names cut off unshortened (2026-11-30)."""
        self.window.resize(1200, 600)
        self.window.show()
        app.processEvents()
        self.window.resize(820, 600)
        app.processEvents()
        viewport = self.window.list.viewport().width()
        for row in range(self.window.list.count()):
            rect = self.window.list.visualRect(self.window.list.model_.index(row, 0))
            self.assertLessEqual(rect.right(), viewport, f'row {row} runs past the list')
        self.assertEqual(self.window.list.horizontalScrollBar().maximum(), 0, 'nothing to scroll sideways')

    def test_search_matches_name_username_and_website(self):
        self.window.search.setText('steam')
        self.assertEqual(self.names(), ['Steam Community', 'store.steampowered.com'])
        self.window.search.setText('blossqt')
        self.assertEqual(self.names(), ['GitHub'])
        self.window.search.setText('steamcommunity.com smurf')
        self.assertEqual(self.names(), ['Steam Community'])
        self.assertEqual(self.window.count.text(), '1 of 5 items')

    def test_secrets_stay_hidden_until_shown(self):
        self.select('GitHub')
        shown = texts(self.window.details)
        self.assertIn('blossqt', shown)
        self.assertNotIn('pw-three', shown)
        self.assertNotIn('2468', shown, 'a hidden custom field is hidden too')
        self.assertIn(DOTS, shown)
        self.assertIn('Work account.', shown)
        masked = [text for text in self.window.details.widget().findChildren(QTextEdit) if text.text() == DOTS]
        reveal = masked[0].parentWidget().reveal         # the password's field comes first
        reveal.click()
        self.assertIn('pw-three', texts(self.window.details))
        # Copying goes through the controller, which keeps it out of the clipboard history.
        self.window._copy_part('password')
        self.assertEqual(self.copied[-1], ('password', 'pw-three'))

    def test_a_right_click_offers_what_bitwarden_does(self):
        self.select('GitHub')
        actions = dict((name, then) for name, then in self.window.item_menu_actions() if name)
        self.assertEqual(list(actions), ['Copy username', 'Copy password', 'Copy verification code'],
                         'the sample is still unlocking: no Edit or Favourite yet')
        actions['Copy username']()
        self.assertEqual(self.copied[-1], ('username', 'blossqt'))
        self.window.details.item.partial = False
        names = [name for name, _ in self.window.item_menu_actions() if name]
        self.assertEqual(names[-2:], ['Edit', 'Favourite'])
        self.select('store.steampowered.com')
        self.window.details.item.partial = False
        names = [name for name, _ in self.window.item_menu_actions() if name]
        self.assertNotIn('Copy verification code', names, 'only what the login has')
        self.assertIn('Unfavourite', names)
        self.select('Bank')                     # asks for the master password first, as its buttons do
        dict(self.window.item_menu_actions())['Copy password']()
        self.assertEqual(self.confirmations[-1][0], '4')
        self.assertNotEqual(self.copied[-1][1], 'pw-four')

    def test_verification_code_counts_down(self):
        self.select('GitHub')
        code = self.window.details._code.value.text()
        self.assertRegex(code, r'^\d{3} \d{3}\s+·\s+\d{1,2}s$')

    def test_a_login_that_asks_for_the_password_shows_nothing_until_given(self):
        self.select('Bank')
        self.assertNotIn('pw-four', texts(self.window.details))
        self.assertNotIn('me', texts(self.window.details).split('\n'), 'not even the username')
        self.window._copy_part('password')
        self.assertEqual(self.copied, [], 'copying asks first')
        self.assertEqual(self.confirmations[-1][0], '4')
        self.confirmations[-1][1]()                         # the master password was right
        self.assertIn('me', texts(self.window.details).split('\n'))
        self.window._copy_part('password')
        self.assertEqual(self.copied[-1], ('password', 'pw-four'))
        # Opened again later: asked again.
        self.select('GitHub')
        self.select('Bank')
        self.assertNotIn('me', texts(self.window.details).split('\n'))

    def test_locking_releases_sidebar_text_and_pictures(self):
        from unittest.mock import patch
        from keytap.ui import suitesettings, suitetheme
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QPainter, QPixmap
        from PySide6.QtWidgets import QStyleOptionViewItem
        view = self.window.filters
        option = QStyleOptionViewItem()
        option.widget, option.rect = view, QRect(0, 0, 240, 44)
        image = QPixmap(option.rect.size())
        with patch.object(suitetheme, 'glass_on', return_value=True), QPainter(image) as painter:
            view.itemDelegate().paint(painter, option, view.model().index(10, 0))
        self.assertTrue(any(key[0] == 'Games' for key in suitesettings._rows))
        self.controller.unlocked = False
        self.controller.logins = None
        self.controller.status.state = 'locked'
        self.window.refresh()
        self.assertFalse(any(key[0] == 'Games' for key in suitesettings._rows))
        self.assertFalse(any('Games' in key for key in suitetheme._rises))

    def test_a_main_buttons_icon_follows_light_and_dark(self):
        from unittest.mock import patch
        from keytap.ui import suitetheme, theme
        button = self.window.new_button

        def ink():
            picture = button.icon().pixmap(16, 16).toImage()
            return max((picture.pixelColor(x, y) for x in range(picture.width()) for y in range(picture.height())),
                       key=lambda c: c.alpha()).lightness()
        self.addCleanup(theme._draw_marks)
        for dark in (True, False):              # deep rose on the pale pink, white on the rose
            with patch.object(suitetheme, 'is_dark', return_value=dark):
                suitetheme._suite_changed()
                self.assertEqual(ink() < 100, dark)

    def test_locking_clears_the_window(self):
        self.select('GitHub')
        self.controller.unlocked = False
        self.controller.logins = None
        self.controller.status.state = 'locked'
        self.window.refresh()
        self.assertIs(self.window.pages.currentWidget(), self.window.lock_page)
        self.assertEqual(self.window.list.count(), 0)
        self.assertEqual(self.window.filters.count(), 0, 'folder names and counts go too')
        everything = texts(self.window)
        for login in LOGINS:
            self.assertNotIn(login.username, everything.split('\n'))
            self.assertNotIn(login.password, everything)
        self.assertIn('Signed in as someone@example.com', everything)

    def test_text_is_centred_on_what_is_beside_it(self):
        """The title sat 17 px above the logo beside it, centred as a pair with the account under
        it (the user, 2026-12-16: "why is the keytap title so high and not centered relative to
        the logo"): every line, the title included, is centred on its logo, button or box."""
        from keytap.ui import suitesettings
        self.window.resize(900, 600)
        self.window.show()
        app.processEvents()
        self.assertEqual(suitesettings.misaligned(self.window), [])
        self.select('GitHub')                               # an item open, with its buttons
        app.processEvents()
        self.assertEqual(suitesettings.misaligned(self.window), [])

    def test_long_values_wrap_instead_of_widening_the_window(self):
        self.window.resize(740, 520)                       # the smallest it goes
        self.window.show()                                 # offscreen: laid out as on screen
        try:
            self.select('android.instagram.com')
            self.window.details.widget().findChildren(QTextEdit)[2].parentWidget().reveal.click()   # the password
            for _ in range(10):        # the layout settles, as it does between frames on screen
                app.processEvents()
            page = self.window.details.widget()
            self.assertLessEqual(page.minimumSizeHint().width(), self.window.details.viewport().width(),
                                 'nothing in the login is wider than its pane')
            shown = texts(self.window.details)
            self.assertIn('com.instagram.android', shown.split('\n'), 'an Android app by its name')
            self.assertNotIn(ANDROID, shown.split('\n'))
            self.assertIn('pw-five-' + 'x' * 60, shown, 'the whole password, wrapped')
            for text in page.findChildren(QTextEdit):      # each row is as tall as its wrapped text
                self.assertGreaterEqual(text.parentWidget().height(), text.height())
                # (less the room above its first line's letters, which a field's value leaves out)
                self.assertLessEqual(text.document().size().height() + text.viewportMargins().top(), text.height() + 1)
            self.assertLessEqual(self.window.sidebar.width() + self.window.middle.width(), 740 - 300)
            # Copying a selection by hand keeps it out of the clipboard history too.
            name = page.findChildren(QTextEdit)[0]
            name.selectAll()
            mime = name.createMimeDataFromSelection()
            self.assertEqual(mime.text(), 'android.instagram.com', 'without the places a line may break')
            self.assertIn('application/x-qt-windows-mime;value="CanIncludeInClipboardHistory"', mime.formats())
        finally:
            self.window.hide()

    def test_helpers(self):
        self.assertEqual(spaced('123456'), '123 456')
        self.assertEqual(spaced('ABCDE'), 'ABCDE')
        self.assertEqual(web_vault(''), 'https://vault.bitwarden.com')
        self.assertEqual(web_vault('https://vault.bitwarden.eu'), 'https://vault.bitwarden.eu')
        self.assertEqual(web_vault('https://bw.example.org/'), 'https://bw.example.org')


class RememberTests(unittest.TestCase):
    """The picker's 'Always use', for the login chosen or for any login on its website."""

    def pick(self, login_id: str, ticks: str, site_choice: bool = True) -> str:
        from PySide6.QtCore import Qt

        from keytap import matching
        from keytap.ui.picker import Picker
        picker = Picker(LOGINS, matching.find(matching_window(), LOGINS, {}), 'steam.exe',
                        'Always use this login in steam.exe', site_choice=site_choice)
        picker.list.setCurrentRow(next(i for i in range(picker.list.count())
                                       if picker.list.item(i).data(Qt.UserRole)[0].id == login_id))
        if 'login' in ticks:
            picker.remember.setChecked(True)
        if 'site' in ticks:
            self.assertTrue(picker.whole_site.isVisibleTo(picker), 'offered for a login with a website')
            picker.whole_site.setChecked(True)
        got = []
        picker.chosen.connect(lambda login, action, remember: got.append((login.id, remember)))
        picker._choose('all')
        return got[0]

    def test_remember_a_login_or_its_website(self):
        self.assertEqual(self.pick('1', ''), ('1', ''))
        self.assertEqual(self.pick('1', 'login'), ('1', 'login'))
        self.assertEqual(self.pick('1', 'site'), ('1', 'site'), 'ticking it ticks "Always use" too')
        self.assertEqual(self.pick('1', 'login site'), ('1', 'site'))
        self.assertEqual(self.pick('2', 'site'), ('2', 'site'))

    def test_not_offered_without_a_website_or_on_a_web_page(self):
        from keytap import matching
        from keytap.ui.picker import Picker
        picker = Picker(LOGINS, [], 'steam.exe', 'Always use this login in steam.exe', site_choice=True)
        picker.search.setText('Bank')                      # no website saved for it
        self.assertFalse(picker.whole_site.isVisibleTo(picker))
        picker = Picker(LOGINS, matching.find(matching_window(), LOGINS, {}), 'steampowered.com',
                        'Always use this login on steampowered.com', site_choice=False)
        self.assertFalse(picker.whole_site.isVisibleTo(picker))

    def test_settings_turn_a_remembered_login_into_its_website(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QListWidget, QListWidgetItem

        from keytap import matching
        from keytap.app import Controller
        from keytap.ui import dialogs

        class Owner:                        # the controller, as far as remembered programs go
            logins, unlocked = list(LOGINS), True
            link_target, login_site, login_name = Controller.link_target, Controller.login_site, Controller.login_name

        class Page:                         # the settings dialog's remembered programs, alone
            controller, _links = Owner(), QListWidget()
            _show_link, _links_to_sites = dialogs.SettingsDialog._show_link, dialogs.SettingsDialog._links_to_sites

        page = Page()
        page._links.setSelectionMode(QListWidget.ExtendedSelection)        # as in the dialog
        for key, value in {'steam.exe': '1', 'notepad.exe': '4'}.items():
            item = QListWidgetItem()
            item.setData(Qt.UserRole, (key, value))
            page._show_link(item)
            page._links.addItem(item)
            item.setSelected(True)
        told, information = [], dialogs.QMessageBox.information
        dialogs.QMessageBox.information = lambda *args: told.append(args[2])
        try:
            page._links_to_sites()
        finally:
            dialogs.QMessageBox.information = information
        items = [page._links.item(i) for i in range(page._links.count())]
        self.assertEqual(dict(item.data(Qt.UserRole) for item in items),
                         {'steam.exe': matching.SITE_LINK + 'steampowered.com', 'notepad.exe': '4'})
        self.assertEqual(items[0].text(), 'steam.exe  →  any login for steampowered.com')
        self.assertEqual(items[1].text(), 'notepad.exe  →  Bank')
        self.assertIn('no website', told[0], 'the Bank login has none')


def settings_controller():
    """A sample controller with what Settings asks of one."""
    controller = sample_controller(list(LOGINS), {'g': 'Games', 'w': 'Work'})
    settings = controller.settings
    settings.links, settings.inline_muted, settings.sequence = {}, [], '{PASSWORD}'
    settings.key_delay, settings.idle_minutes, settings.tray_shown = 10, 30, True
    settings.compat_typing = settings.inline = settings.lock_with_windows = False
    controller.hotkey_problems, controller.cli_version, controller.hello_supported = {}, '1.0', False
    controller.passkey_status, controller.card = lambda: None, None
    controller.show_welcome = controller.open_passkey_settings = lambda: None
    controller.link_target = lambda value: next(
        (login.name for login in controller.logins or [] if login.id == value), 'a login (unlock to see which)')
    return controller


def lock(controller) -> None:
    """As Controller.lock leaves it: nothing of the vault left."""
    controller.status.state, controller.unlocked = 'locked', False
    controller.logins = controller.items = None


def every_word(widget) -> str:
    """All a page's widgets and list rows hold, shown or not."""
    words = []
    for part in [widget, *widget.findChildren(QWidget)]:
        words += [part.toolTip(), part.accessibleName(), part.windowTitle()]
        if isinstance(part, (QLabel, QLineEdit, QAbstractButton, QTextEdit)):
            words.append(part.toPlainText() if isinstance(part, QTextEdit) else part.text())
        if isinstance(part, QComboBox):
            words += [part.itemText(i) for i in range(part.count())]
        if isinstance(part, QListWidget):
            for i in range(part.count()):
                item = part.item(i)
                words += [item.text(), item.toolTip(), str(item.data(Qt.UserRole))]
    return '\n'.join(words)


class SettingsPageTest(unittest.TestCase):
    """Settings is a page of the vault window (2026-12)."""

    def setUp(self):
        from unittest import mock

        from keytap.ui import dialogs
        for patch in (mock.patch.object(dialogs.background, 'run'),
                      mock.patch.object(dialogs.win32, 'starts_with_windows', return_value=False)):
            patch.start()
            self.addCleanup(patch.stop)
        self.controller = settings_controller()
        self.copied, self.locked = [], []
        self.controller.copy = lambda value, label: self.copied.append(label)
        self.controller.lock = lambda: self.locked.append(True)
        self.window = VaultWindow(self.controller)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close)
        self.window.show()
        self.window.activateWindow()
        app.processEvents()

    def open(self):
        page = self.window.show_settings()
        self.finished, self.accepted = [], []
        page.finished.connect(self.finished.append)
        page.accepted.connect(lambda: self.accepted.append(True))
        app.processEvents()
        return page

    def assert_left(self):
        app.processEvents()
        self.assertIsNone(self.window.settings_page)
        self.assertIs(self.window.body.currentWidget(), self.window.pages)
        self.assertEqual(self.window.body.count(), 1)
        self.assertTrue(self.window.back_button.isHidden())
        self.assertFalse(self.window.new_button.isHidden())

    def test_it_opens_inside_the_window(self):
        windows = [w for w in app.topLevelWidgets() if w.isVisible()]
        height = self.window.body.y()
        page = self.open()
        self.assertFalse(page.isWindow())
        self.assertIs(page.window(), self.window)
        self.assertEqual([w for w in app.topLevelWidgets() if w.isVisible()], windows)
        self.assertIs(self.window.body.currentWidget(), page)
        self.assertEqual(page.geometry(), self.window.body.rect())
        self.assertEqual(self.window.body.y(), height, 'the header keeps its height')
        self.assertFalse(self.window.back_button.isHidden())
        for button in (self.window.new_button, self.window.tools_button, self.window.sync_button,
                       self.window.lock_button, self.window.settings_button):
            self.assertTrue(button.isHidden())
        self.assertTrue(page.isAncestorOf(app.focusWidget()), 'the keyboard is in Settings')
        from keytap.ui import suitesettings
        self.assertEqual(suitesettings.misaligned(self.window), [])

    def test_back_cancel_and_esc_discard(self):
        def cancel(page):
            page.findChild(QDialogButtonBox).button(QDialogButtonBox.Cancel).click()

        ways = {'back': lambda page: self.window.back_button.click(), 'cancel': cancel,
                'esc': lambda page: QTest.keyClick(app.focusWidget(), Qt.Key_Escape),
                'esc on Back': lambda page: QTest.keyClick(self.window.back_button, Qt.Key_Escape)}
        for name, leave in ways.items():
            with self.subTest(name):
                page = self.open()
                page._sequence.setText('{USERNAME}')
                leave(page)
                self.assert_left()
                self.assertEqual((len(self.finished), self.accepted), (1, []))
                self.assertEqual(self.controller.settings.sequence, '{PASSWORD}')
                self.assertIs(app.focusWidget(), self.window.search)

    def test_ok_and_enter_save(self):
        def ok(page):
            page.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()

        def enter(page):
            QTest.keyClick(page._sequence, Qt.Key_Return)

        def enter_after_ok_had_the_keyboard(page):
            page.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).setFocus()
            enter_in = page._delay
            enter_in.setFocus()
            QTest.keyClick(enter_in, Qt.Key_Return)

        for text, leave in (('{USERNAME}', ok), ('{TOTP}', enter), ('{TAB}', enter_after_ok_had_the_keyboard)):
            with self.subTest(text):
                page = self.open()
                page._sequence.setText(text)
                leave(page)
                self.assert_left()
                self.assertEqual(self.accepted, [True])
                self.assertEqual(self.controller.settings.sequence, text)

    def test_locking_underneath_keeps_settings_and_clears_the_vault(self):
        self.controller.settings.links = {'game.exe': '2'}
        page = self.open()
        page._sequence.setText('{USERNAME}')
        focused = app.focusWidget()
        self.assertIn('Steam Community', every_word(page))
        logins = self.controller.logins
        for state in ('locked', 'unauthenticated'):             # a lock, then signing out
            with self.subTest(state):
                lock(self.controller)
                self.controller.status.state = state
                self.window.refresh()
                app.processEvents()
                self.assertNotIn('Steam Community', every_word(page))
                self.assertIn('unlock to see which', page._links.item(0).text())
        self.assertIs(self.window.body.currentWidget(), page)
        self.assertIs(app.focusWidget(), focused, 'the keyboard stays in Settings')
        self.assertEqual((self.window.list.count(), self.window.filters.count()), (0, 0))
        self.assertNotIn('pw-', texts(self.window.details))
        self.assertEqual(page._sequence.text(), '{USERNAME}')
        self.controller.status.state, self.controller.unlocked = 'unlocked', True
        self.controller.logins, self.controller.items = logins, []
        self.window.refresh()
        self.assertIn('Steam Community', page._links.item(0).text())
        lock(self.controller)
        self.window.refresh()
        page.reject()
        self.assert_left()
        self.assertIs(app.focusWidget(), self.window.lock_page.password)

    def test_the_vaults_shortcuts_are_off_meanwhile(self):
        def press():
            for key in (Qt.Key_P, Qt.Key_U, Qt.Key_L):
                QTest.keyClick(app.focusWidget(), key, Qt.ControlModifier)

        self.window.list.setFocus()
        press()
        self.assertEqual((self.copied, self.locked), (['password', 'username'], [True]))
        page = self.open()
        press()
        self.assertEqual((self.copied, self.locked), (['password', 'username'], [True]))
        hotkey = page.findChildren(QKeySequenceEdit)[0]
        page.focusProxy().choose(1)
        hotkey.setFocus()
        app.processEvents()
        QTest.keyClick(app.focusWidget(), Qt.Key_L, Qt.ControlModifier)
        self.assertEqual(hotkey.keySequence().toString(), 'Ctrl+L')
        page.reject()
        self.window.list.setFocus()
        press()
        self.assertEqual(len(self.copied), 4)

    def test_asking_again_keeps_what_was_changed(self):
        page = self.open()
        page._sequence.setText('{USERNAME}')
        self.assertIs(self.window.show_settings(), page)
        self.assertEqual(page._sequence.text(), '{USERNAME}')
        self.assertEqual(self.window.body.count(), 2)

    def test_closing_the_window_discards_it(self):
        page = self.open()
        page._sequence.setText('{USERNAME}')
        self.window.close()
        self.assert_left()
        self.assertEqual((len(self.finished), self.accepted), (1, []))
        self.assertEqual(self.controller.settings.sequence, '{PASSWORD}')

    def test_unlock_goes_to_the_lock_screen_with_no_card(self):
        lock(self.controller)
        self.controller.hello_on = lambda: True
        asked = []
        self.controller.unlock_in = lambda page, password: asked.append((page, password))
        self.window.refresh()
        page = self.open()
        next(b for b in page.findChildren(QPushButton) if b.text() == 'Unlock…').click()
        self.assert_left()
        self.assertEqual(asked, [(self.window.lock_page, None)])

    def test_enter_on_cancel_cancels(self):
        page = self.open()
        page._sequence.setText('{USERNAME}')
        cancel = page.findChild(QDialogButtonBox).button(QDialogButtonBox.Cancel)
        cancel.setFocus()
        QTest.keyClick(cancel, Qt.Key_Return)
        self.assert_left()
        self.assertEqual((self.accepted, self.controller.settings.sequence), ([], '{PASSWORD}'))

    def test_unlock_brings_back_a_card_that_waits(self):
        lock(self.controller)
        self.controller.hello_on = lambda: True
        back, asked = [], []
        self.controller.card = SimpleNamespace(bring_back=lambda: back.append(True))
        self.controller.unlock_in = lambda *a: asked.append(a)
        self.window.refresh()
        page = self.open()
        next(b for b in page.findChildren(QPushButton) if b.text() == 'Unlock…').click()
        self.assertEqual((back, asked), ([True], []), 'what waits on that card would be dropped')

    def test_an_item_of_the_health_report_is_not_left_behind_it(self):
        from keytap.ui.tools import HealthWindow
        self.open()
        self.controller.show_vault = lambda: None
        self.controller._windows = {'vault': self.window}
        entry = QListWidgetItem()
        entry.setData(Qt.UserRole, '1')
        HealthWindow._open(SimpleNamespace(controller=self.controller), entry)
        self.assert_left()
        self.assertEqual(self.window.details.item.id, '1')

    def test_the_controller_opens_it_without_windows_hello(self):
        from unittest import mock

        from keytap import app as keytap_app
        controller = settings_controller()
        lock(controller)
        c = keytap_app.Controller.__new__(keytap_app.Controller)
        c.__dict__.update({name: value for name, value in vars(controller).items()
                           if not hasattr(keytap_app.Controller, name)})
        c.status, c.logins, c.items, c._windows = controller.status, None, None, {}
        c.hello_on = lambda: True
        c.load_extras, c.unlock_in = mock.Mock(), mock.Mock()
        c.apply_hotkeys, c.apply_inline, c._update_tray = mock.Mock(), mock.Mock(), mock.Mock()
        timer = mock.Mock()                             # Windows Hello's wait, held back
        with mock.patch.object(keytap_app, 'bring_up', lambda w: w.show()), \
                mock.patch.object(keytap_app, 'QTimer', timer):
            c.show_settings()
            window = c._windows['vault']
            self.addCleanup(window.close)
            self.assertIsInstance(window, VaultWindow)
            page = window.settings_page
            c.show_settings()                               # again: the same page, wired once
            self.assertIs(window.settings_page, page)
            c.show_vault()                                  # only brings it up
            self.assertIs(window.settings_page, page)
        timer.singleShot.assert_not_called()
        c.load_extras.assert_called()
        page.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
        for wired in (c.apply_hotkeys, c.apply_inline, c._update_tray):
            wired.assert_called_once_with()
        window.close()
        # Settings opened over the lock screen before Windows Hello comes up: it stays away.
        c._windows = {}
        with mock.patch.object(keytap_app, 'bring_up', lambda w: w.show()), \
                mock.patch.object(keytap_app, 'QTimer', timer):
            c.show_vault()
            self.addCleanup(c._windows['vault'].close)
            c.show_settings()
        timer.singleShot.assert_called_once()
        timer.singleShot.call_args.args[1]()
        c.unlock_in.assert_not_called()


def filter_rows(filters) -> list[str]:
    """The sidebar's rows as they read: a name, and its count after it."""
    from keytap.ui.suitesettings import COUNT
    rows = []
    for i in range(filters.count()):
        item = filters.item(i)
        count = item.data(COUNT)
        rows.append(item.text() if count is None else f'{item.text()}   {count}')
    return rows


def matching_window():
    from keytap.win32 import WindowInfo
    return WindowInfo(hwnd=1, title='Steam', class_name='X', pid=1, exe_path='C:\\Steam\\steam.exe')


class PickerSearchTest(unittest.TestCase):
    # Searching "gmail.com" on Google's sign-in listed every login with a gmail.com username.
    MAIL = [
        Login('g', 'Google', 'me@gmail.com', 'pw', uris=('https://accounts.google.com',)),
        Login('y', 'YouTube', 'me@gmail.com', 'pw', uris=('https://www.youtube.com',)),
        Login('m', 'Gmail', 'me@gmail.com', 'pw'),
        Login('t', 'account.tracker.gg', 'me@gmail.com', 'pw', uris=('https://account.tracker.gg',)),
        Login('u', 'Ubisoft', 'me@gmail.com', 'pw', uris=('https://account.ubisoft.com',)),
    ]

    def ids(self, query: str) -> list[str]:
        from keytap.ui.picker import Picker
        picker = Picker(self.MAIL, [], 'msedge.exe')
        picker.search.setText(query)
        return sorted(picker.list.item(i).data(0x0100)[0].id for i in range(picker.list.count()))

    def test_a_website_finds_its_logins(self):
        self.assertEqual(self.ids('gmail.com'), ['g', 'm', 'y'], "Google's names, and a login named Gmail")
        self.assertEqual(self.ids('tracker.gg'), ['t'])
        self.assertEqual(self.ids('ubisoft.com'), ['u'])

    def test_a_username_is_still_found(self):
        self.assertEqual(self.ids('me@gmail.com'), ['g', 'm', 't', 'u', 'y'])
        self.assertEqual(self.ids('gmail'), ['g', 'm', 't', 'u', 'y'], 'a word, not a website')


class HotkeyPageTest(unittest.TestCase):
    # A browser's boxes are not watched (Bitwarden's extension has them), so the hotkey's picker
    # went by Edge's window title, "Gmail and 2 more pages", instead of the page.
    def test_the_noted_page_decides(self):
        from PySide6.QtCore import QCoreApplication

        from keytap.focus import FieldWatcher
        from keytap.win32 import WindowInfo
        edge = WindowInfo(hwnd=7, title='Gmail and 2 more pages - Microsoft Edge', class_name='Chrome_WidgetWin_1',
                          pid=1, exe_path='C:\\Edge\\msedge.exe')
        watcher = FieldWatcher(lambda window: False)
        watcher._held_address = lambda automation, window, held: (None, 'https://accounts.google.com/v3/signin')
        done = []
        watcher.hold(edge, lambda: done.append(watcher.page(edge)))
        for _ in range(200):
            QCoreApplication.processEvents()
            if done:
                break
            import time
            time.sleep(0.01)
        if watcher.failed:
            self.skipTest(f'no UI Automation here: {watcher.failed}')
        self.assertEqual(done, ['https://accounts.google.com/v3/signin'])
        other = WindowInfo(hwnd=8, title='x', class_name='X', pid=1, exe_path='C:\\x.exe')
        self.assertEqual(watcher.page(other), '', 'only for the window it was noted in')



class ToastTest(unittest.TestCase):
    def test_a_fifth_toast_doesnt_hang_keytap(self):
        # The oldest of five only starts fading; counted until it had faded, the stack went round
        # for ever, and Keytap hung (until 2026-10-26). Should that come back, the test is stopped.
        import faulthandler
        from unittest import mock
        from keytap.ui import suitetheme
        from keytap.ui.toast import ToastStack
        faulthandler.dump_traceback_later(20, exit=True)
        try:
            with mock.patch.object(suitetheme, 'motion_on', lambda: True):
                stack = ToastStack()
                for n in range(7):
                    stack.show(f'Toast {n}')
                self.assertEqual(stack.titles(), ['Toast 3', 'Toast 4', 'Toast 5', 'Toast 6'])
                for toast in list(stack._toasts):
                    toast.close_toast()
        finally:
            faulthandler.cancel_dump_traceback_later()


if __name__ == '__main__':
    unittest.main(verbosity=2)
