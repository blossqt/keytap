r"""Keytap's vault window, offscreen, on a made-up vault.

    %LOCALAPPDATA%\KeytapBuild\venv\Scripts\python.exe tests\test_vault_window.py

Nothing is shown on screen and no real vault is read.
"""

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import shiboken6

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
# Windows' own fonts: offscreen Qt otherwise has none, and draws every letter as a wide box.
os.environ.setdefault('QT_QPA_FONTDIR', str(Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QAbstractButton, QApplication, QComboBox, QDialogButtonBox,  # noqa: E402
                               QKeySequenceEdit, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
                               QStyle, QStyleOptionButton, QTextEdit, QWidget)

app = QApplication.instance() or QApplication([])

from keytap import app as app_module  # noqa: E402
from keytap import items  # noqa: E402
from keytap.ui import suitebar, tools  # noqa: E402
from keytap.ui.editor import ItemEditor  # noqa: E402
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

    def test_filter_search_and_sync_return_to_the_same_item_and_scroll_position(self):
        w = self.window
        logins = [Login(str(i), f'Account {i:03}', f'user{i}', favorite=i % 2 == 0) for i in range(100)]
        self.controller.items = sample_controller(logins).items
        w.refresh()
        w.show()
        app.processEvents()
        w.list.setCurrentRow(61)
        bar = w.list.verticalScrollBar()
        bar.setValue(bar.value() + 15)
        place = w.list.position()
        self.assertGreater(bar.value(), 0)
        w.filters.setCurrentRow(1)
        w.list.setCurrentRow(12)
        favorite = w.details.item.id
        w.filters.setCurrentRow(0)
        self.assertEqual(w.list.position(), place)
        w.search.setText('user93')
        self.assertEqual(w.details.item.id, '93')
        w.filters.setCurrentRow(1)
        self.assertEqual(w.search.text(), 'user93')
        self.assertIsNone(w.details.item)
        w.search.clear()
        self.assertEqual(w.details.item.id, favorite)
        w.filters.setCurrentRow(0)
        self.assertEqual(w.list.position(), place)
        self.controller.items = sample_controller([Login('extra', 'AAA'), *logins]).items
        w.refresh()
        app.processEvents()
        self.assertEqual(w.list.position(), place)
        self.assertIs(w.details.item, self.controller.items[62])
        w.search.setText('user6')
        self.controller.unlocked = False
        self.controller.status.state = 'locked'
        w.refresh()
        self.assertFalse(w._positions)
        self.assertIsNone(w._view)
        self.assertFalse(w.search.text())
        self.assertFalse(w.list.count())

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
        row = next(i for i in range(picker.model.rowCount())
                   if picker.model.index(i, 0).data(Qt.UserRole)[0].id == login_id)
        picker.list.setCurrentIndex(picker.model.index(row, 0))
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
        from unittest import mock
        told = []
        with mock.patch.object(dialogs, 'tell', lambda parent, title, text='': told.append(title)):
            page._links_to_sites()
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

    def test_back_and_esc_leave_and_save_what_was_typed(self):
        ways = {'back': lambda page: self.window.back_button.click(),
                'esc': lambda page: QTest.keyClick(app.focusWidget(), Qt.Key_Escape),
                'esc on Back': lambda page: QTest.keyClick(self.window.back_button, Qt.Key_Escape),
                'close': lambda page: self.window.close()}
        for number, (name, leave) in enumerate(ways.items()):
            with self.subTest(name):
                page = self.open()
                self.assertIsNone(page.findChild(QDialogButtonBox), 'no OK or Cancel')
                page._sequence.setText('{USERNAME}' + 'x' * number)
                leave(page)
                self.assert_left()
                self.assertEqual(len(self.finished), 1)
                self.assertEqual(self.controller.settings.sequence, '{USERNAME}' + 'x' * number)

    def test_an_invalid_box_is_not_saved_on_leaving(self):
        page = self.open()
        page._sequence.setText('{NOPE')
        page.reject()
        self.assert_left()
        self.assertEqual(self.controller.settings.sequence, '{PASSWORD}')

    def test_enter_saves_the_box_and_stays(self):
        page = self.open()
        said = []
        page.changed.connect(said.append)
        page.focusProxy().choose(1)
        page._sequence.setFocus()
        page._sequence.setText('{USERNAME}')
        QTest.keyClick(page._sequence, Qt.Key_Return)
        self.assertEqual((self.controller.settings.sequence, said), ('{USERNAME}', ['sequence']))
        page._sequence.setText('{NOPE')
        QTest.keyClick(page._sequence, Qt.Key_Return)
        self.assertEqual((self.controller.settings.sequence, said), ('{USERNAME}', ['sequence']))
        self.assertTrue(page._sequence_problem.isVisible())
        self.assertIn('Still using', page._sequence_problem.text())
        page._delay.setFocus()
        page._delay.selectAll()
        QTest.keyClicks(page._delay, '42')
        self.assertEqual(self.controller.settings.key_delay, 10, 'not by the digit')
        QTest.keyClick(page._delay, Qt.Key_Return)
        self.assertEqual((self.controller.settings.key_delay, said[-1]), (42, 'delay'))
        self.assertIs(self.window.settings_page, page)

    def test_switches_and_choices_save_at_once_and_say_only_what_changed(self):
        page = self.open()
        said = []
        page.changed.connect(said.append)
        page._compat.click()
        page._with_windows.click()
        page._inline.click()
        page._idle.setCurrentIndex(0)
        settings = self.controller.settings
        self.assertEqual((settings.compat_typing, settings.lock_with_windows, settings.inline, settings.idle_minutes),
                         (True, True, True, 5))
        self.assertEqual(said, ['compat', 'lock', 'inline', 'idle'])
        page.reject()
        self.assertEqual(len(said), 4, 'leaving saves nothing more')

    def record(self, page, action, key, modifiers=Qt.ControlModifier | Qt.AltModifier):
        page.focusProxy().choose(1)
        box = page._keys[action]
        box.setFocus()
        app.processEvents()
        QTest.keyClick(box, key, modifiers)
        box.editingFinished.emit()
        return box, page._key_lines[action]

    def test_a_hotkey_is_saved_when_recorded(self):
        page = self.open()
        said = []
        page.changed.connect(said.append)
        _, line = self.record(page, 'type', Qt.Key_K)
        self.assertEqual(self.controller.settings.hotkeys, {'type': 'Ctrl+Alt+K', 'pick': 'Ctrl+Alt+Shift+A'})
        self.assertEqual((said, line.isVisible()), (['hotkeys'], False))

    def test_a_hotkey_that_cannot_be_keeps_the_old_one(self):
        page = self.open()
        said = []
        page.changed.connect(said.append)
        before = dict(self.controller.settings.hotkeys)
        for key, modifiers, why in ((Qt.Key_A, Qt.ControlModifier | Qt.AltModifier | Qt.ShiftModifier, 'different'),
                                    (Qt.Key_K, Qt.ShiftModifier, 'requires')):
            with self.subTest(why):
                _, line = self.record(page, 'type', key, modifiers)
                self.assertTrue(line.isVisible())
                self.assertIn(why, line.text())
                self.assertIn('Still using Ctrl+Alt+A.', line.text())
                self.assertEqual((self.controller.settings.hotkeys, said), (before, []))

    def test_a_hotkey_windows_refuses_keeps_the_old_one(self):
        page = self.open()
        tried = []

        def apply(what):
            keys = self.controller.settings.hotkeys
            tried.append(keys['type'])
            self.controller.hotkey_problems = ({'type': 'Ctrl+Alt+K is already taken by another program'}
                                               if keys['type'] == 'Ctrl+Alt+K' else {})
        page.changed.connect(apply)
        _, line = self.record(page, 'type', Qt.Key_K)
        self.assertEqual(tried, ['Ctrl+Alt+K', 'Ctrl+Alt+A'])
        self.assertEqual(self.controller.settings.hotkeys['type'], 'Ctrl+Alt+A')
        self.assertIn('already taken', line.text())
        self.assertIn('Still using Ctrl+Alt+A.', line.text())
        page.reject()
        self.assertEqual(len(tried), 2, 'not tried again on leaving')

    def test_ctrl_alone_does_not_clear_a_hotkey_but_the_clear_button_does(self):
        page = self.open()
        page.focusProxy().choose(1)
        box = page._keys['type']
        box.setFocus()
        app.processEvents()
        QTest.keyPress(box, Qt.Key_Control, Qt.ControlModifier)
        QTest.keyRelease(box, Qt.Key_Control)
        box.editingFinished.emit()
        self.assertEqual(self.controller.settings.hotkeys['type'], 'Ctrl+Alt+A')
        self.assertEqual(box.keySequence().toString(), 'Ctrl+Alt+A')
        box.findChild(QAbstractButton).click()
        self.assertEqual(self.controller.settings.hotkeys['type'], '')

    def test_esc_and_enter_in_a_hotkey_box_are_not_recorded(self):
        page = self.open()
        page.focusProxy().choose(1)
        box = page._keys['type']
        box.setFocus()
        app.processEvents()
        QTest.keyClick(box, Qt.Key_Return)
        self.assertIs(self.window.settings_page, page)
        self.assertEqual(box.keySequence().toString(), 'Ctrl+Alt+A')
        QTest.keyClick(box, Qt.Key_Escape)
        self.assert_left()
        self.assertEqual(self.controller.settings.hotkeys['type'], 'Ctrl+Alt+A')

    def test_forgetting_a_program_asks_first(self):
        from unittest import mock

        from keytap.ui import dialogs
        self.controller.settings.links = {'game.exe': '2'}
        page = self.open()
        page._links.item(0).setSelected(True)
        forget = next(b for b in page.findChildren(QPushButton) if b.text() == 'Forget')
        for answer, left in ((False, {'game.exe': '2'}), (True, {})):
            with mock.patch.object(dialogs, 'ask', return_value=answer):
                forget.click()
            self.assertEqual(self.controller.settings.links, left)
        self.assertEqual(page._links.count(), 0)

    def test_pop_up_again_keeps_what_was_muted_meanwhile(self):
        self.controller.settings.inline_muted = ['a.exe']
        page = self.open()
        self.controller.settings.inline_muted = ['a.exe', 'b.exe']
        page._muted.item(0).setSelected(True)
        next(b for b in page.findChildren(QPushButton) if b.text() == 'Pop up again').click()
        self.assertEqual(self.controller.settings.inline_muted, ['b.exe'])

    def test_the_tray_and_starting_with_windows_save_at_once(self):
        from unittest import mock

        from keytap.ui import dialogs
        shown = []
        self.controller.set_tray_shown = shown.append
        page = self.open()
        page._tray.click()
        self.assertEqual(shown, [False])
        with mock.patch.object(dialogs.win32, 'set_start_with_windows', side_effect=OSError('refused')) as put:
            page._startup.click()
        put.assert_called_once_with(True)
        self.assertFalse(page._startup.isChecked(), 'not shown as on')
        self.assertIn('refused', page._startup_problem.text())

    def test_quitting_saves_the_box_being_typed_in(self):
        from keytap.app import Controller
        page = self.open()
        page._sequence.setText('{USERNAME}')
        owner = SimpleNamespace(_windows={'vault': self.window})
        Controller._open_settings(owner).commit()          # what quit() does first
        self.assertEqual(self.controller.settings.sequence, '{USERNAME}')

    def test_swapping_the_two_hotkeys_saves_both(self):
        page = self.open()
        said = []
        page.changed.connect(said.append)
        shift = Qt.ControlModifier | Qt.AltModifier | Qt.ShiftModifier
        _, type_line = self.record(page, 'type', Qt.Key_A, shift)
        self.assertFalse(type_line.isHidden())
        _, pick_line = self.record(page, 'pick', Qt.Key_A)
        self.assertEqual(self.controller.settings.hotkeys, {'type': 'Ctrl+Alt+Shift+A', 'pick': 'Ctrl+Alt+A'})
        self.assertEqual((said, type_line.isHidden(), pick_line.isHidden()), (['hotkeys'], True, True))

    def test_a_duplicate_is_saved_once_the_other_box_moves(self):
        from PySide6.QtGui import QKeySequence

        for when in ('at once', 'on leaving'):
            with self.subTest(when):
                self.controller.settings.hotkeys = {'type': 'Ctrl+Alt+A', 'pick': 'Ctrl+Alt+Shift+A'}
                page = self.open()
                _, line = self.record(page, 'type', Qt.Key_A, Qt.ControlModifier | Qt.AltModifier | Qt.ShiftModifier)
                if when == 'at once':
                    self.record(page, 'pick', Qt.Key_P)
                    self.assertTrue(line.isHidden())
                else:                               # moved behind the box's back
                    self.controller.settings.hotkeys = {'type': 'Ctrl+Alt+A', 'pick': 'Ctrl+Alt+P'}
                    page._keys['pick'].setKeySequence(QKeySequence('Ctrl+Alt+P'))
                    page._seen['pick'] = 'Ctrl+Alt+P'
                page.reject()
                self.assertEqual(self.controller.settings.hotkeys,
                                 {'type': 'Ctrl+Alt+Shift+A', 'pick': 'Ctrl+Alt+P'})

    def disk(self):
        """Real settings in a folder that a file can stand in the way of."""
        import os
        import tempfile
        from pathlib import Path
        from unittest import mock

        from keytap.settings import Settings
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        blocker = Path(folder.name, 'blocker')
        with mock.patch.dict(os.environ, {'KEYTAP_SETTINGS': str(blocker / 'settings.ini')}):
            self.controller.settings = Settings()
        self.controller.set_tray_shown = lambda on: setattr(self.controller.settings, 'tray_shown', on)
        return blocker

    def test_a_failed_save_is_undone_on_the_page(self):
        blocker = self.disk()
        blocker.write_text('')
        page = self.open()
        said = []
        page.changed.connect(said.append)
        settings = self.controller.settings
        page._compat.click()
        page._tray.click()
        page._idle.setCurrentIndex(0)
        page._delay.setValue(99)
        page._sequence.setText('{USERNAME}')
        page._save_sequence()
        self.record(page, 'type', Qt.Key_K)
        self.assertEqual((page._compat.isChecked(), page._tray.isChecked(), page._idle.currentData(),
                          page._delay.value(), page._sequence.text(), page._keys['type'].keySequence().toString()),
                         (False, True, 30, 10, '{USERNAME}{TAB}{PASSWORD}{ENTER}', 'Ctrl+Alt+A'))
        self.assertEqual((settings.compat_typing, settings.tray_shown, settings.idle_minutes, said),
                         (False, True, 30, []))
        self.assertIn('not changed', page._save_problem.text())

    def test_a_save_works_again_once_the_disk_does(self):
        blocker = self.disk()
        blocker.write_text('')
        page = self.open()
        page._compat.click()
        self.assertFalse(page._save_problem.isHidden())
        blocker.unlink()
        page._compat.click()
        self.assertTrue(page._save_problem.isHidden())
        self.assertTrue(page._compat.isChecked() and self.controller.settings.compat_typing)

    def test_any_login_for_the_website_leaves_a_newer_choice(self):
        from keytap import matching
        self.controller.settings.links = {'steam.exe': '1'}
        self.controller.login_site = lambda value: 'steampowered.com'
        page = self.open()
        self.controller.settings.links = {'steam.exe': '2'}             # chosen in the picker since
        page._links.item(0).setSelected(True)
        page._whole_site()
        self.assertEqual(self.controller.settings.links, {'steam.exe': '2'})
        self.assertEqual(page._links.item(0).data(Qt.UserRole), ('steam.exe', '2'))
        page._links.item(0).setSelected(True)
        page._whole_site()
        self.assertEqual(self.controller.settings.links, {'steam.exe': matching.SITE_LINK + 'steampowered.com'})

    def test_start_with_windows_that_stays_on_says_so(self):
        from unittest import mock

        from keytap.ui import dialogs

        def at_once(work, done=None):
            if done:
                done(work(), None)
        with mock.patch.object(dialogs.win32, 'starts_with_windows', return_value=True):
            page = self.open()
            with mock.patch.object(dialogs.win32, 'set_start_with_windows') as put, \
                    mock.patch.object(dialogs.background, 'run', at_once):
                page._startup.click()
        put.assert_called_once_with(False)
        self.assertTrue(page._startup.isChecked())
        self.assertIn('still starts', page._startup_problem.text())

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
        c._generation, c.card = 0, None
        c.load_extras, c.unlock_in = mock.Mock(), mock.Mock()
        c.apply_hotkeys, c.apply_inline, c._update_tray = mock.Mock(), mock.Mock(), mock.Mock()
        with mock.patch.object(keytap_app, 'bring_up', lambda w: w.show()):
            c.show_settings()
            window = c._windows['vault']
            self.addCleanup(lambda: shiboken6.isValid(window) and window.close())
            self.assertIsInstance(window, VaultWindow)
            page = window.settings_page
            c.show_settings()                               # again: the same page, wired once
            self.assertIs(window.settings_page, page)
            c.show_vault()                                  # only brings it up
            self.assertIs(window.settings_page, page)
        app.processEvents()
        c.unlock_in.assert_not_called()
        c.load_extras.assert_called()
        for leaving, quiet in ((False, True), (True, False)):     # the page says it, until it is left
            c.apply_hotkeys.reset_mock()
            page.leaving = leaving
            page.changed.emit('hotkeys')
            c.apply_hotkeys.assert_called_once_with(quiet=quiet)
        page.leaving = False
        c.hotkeys, c.toasts = mock.Mock(), mock.Mock()
        c.hotkeys.set.return_value = {'type': 'taken'}
        keytap_app.Controller.apply_hotkeys(c, quiet=True)
        c.toasts.later.assert_not_called()
        keytap_app.Controller.apply_hotkeys(c)
        c.toasts.later.assert_called_once()
        for what, ran in (('sequence', (0, 0, 0)), ('hotkeys', (1, 0, 1)), ('inline', (0, 1, 1)), ('tray', (0, 0, 1))):
            with self.subTest(what):
                for wired in (c.apply_hotkeys, c.apply_inline, c._update_tray):
                    wired.reset_mock()
                page.changed.emit(what)
                self.assertEqual((c.apply_hotkeys.call_count, c.apply_inline.call_count, c._update_tray.call_count), ran)
        c.settings.inline = True                        # turned on from the tray
        c._show_switches()
        self.assertTrue(page._inline.isChecked())
        window.close()
        # Settings opened over the lock screen before Windows Hello comes up: it stays away.
        c._windows = {}
        with mock.patch.object(keytap_app, 'bring_up', lambda w: w.show()):
            c.show_vault()
            self.addCleanup(c._windows['vault'].close)
            c.show_settings()
        app.processEvents()
        app.processEvents()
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


class Registry:
    """Stands in for Windows' RegisterHotKey: a combination has one holder, who is given its
    presses, so the window with the keyboard never sees them."""

    def __init__(self):
        self.held = {}                  # (modifiers, key) -> id, or 'another program'

    def RegisterHotKey(self, window, number, modifiers, key):
        combination = (modifiers & ~0x4000, key)                    # MOD_NOREPEAT aside
        if combination in self.held or number in self.held.values():
            return 0
        self.held[combination] = number
        return 1

    def UnregisterHotKey(self, window, number):
        for combination, holder in list(self.held.items()):
            if holder == number:
                del self.held[combination]
        return 1


class HotkeyReleaseTest(unittest.TestCase):
    """Keytap's own hotkeys are let go while a hotkey box has the keyboard (2026-12)."""
    CTRL_ALT = Qt.ControlModifier | Qt.AltModifier
    SHIFT = CTRL_ALT | Qt.ShiftModifier

    def setUp(self):
        from unittest import mock

        from keytap import app as keytap_app
        from keytap import hotkeys
        from keytap.ui import dialogs
        self.hotkeys = hotkeys
        self.windows = Registry()
        for patch in (mock.patch.object(dialogs.background, 'run'),
                      mock.patch.object(dialogs.win32, 'starts_with_windows', return_value=False),
                      mock.patch.object(hotkeys.win32, 'user32', self.windows),
                      mock.patch.object(keytap_app, 'bring_up', lambda w: w.show())):
            patch.start()
            self.addCleanup(patch.stop)
        source = settings_controller()
        c = self.c = keytap_app.Controller.__new__(keytap_app.Controller)
        c.__dict__.update({name: value for name, value in vars(source).items()
                           if not hasattr(keytap_app.Controller, name)})
        c.status, c.logins, c.items, c._windows, c.hotkey_problems = source.status, source.logins, source.items, {}, {}
        c.has_extras = source.has_extras
        c.load_extras, c._update_tray, c.toasts = mock.Mock(), mock.Mock(), mock.Mock()
        c.hotkeys = hotkeys.Hotkeys()
        self.pressed = []
        c.hotkeys.pressed.connect(self.pressed.append)
        c.apply_hotkeys()
        c.show_settings()
        self.window = c._windows['vault']
        self.addCleanup(self.shut, self.window)
        self.window.activateWindow()
        self.page = self.window.settings_page
        self.page.focusProxy().choose(1)
        app.processEvents()

    @staticmethod
    def shut(window):
        try:
            window.close()
            window.deleteLater()
        except RuntimeError:        # the test closed it
            pass

    def ours(self):
        """What Keytap holds: {action: combination}."""
        return {self.c.hotkeys._ids[number]: combination for combination, number in self.windows.held.items()
                if number != 'another program'}

    def saved(self):
        return {action: self.hotkeys.parse(key) for action, key in self.c.settings.hotkeys.items()}

    def focus(self, widget):
        widget.setFocus()
        app.processEvents()

    def press(self, letter, modifiers):
        """A real press: to the hotkey's holder if it has one, else to the widget with the keyboard."""
        names = [name for bit, name in ((Qt.ControlModifier, 'Ctrl'), (Qt.AltModifier, 'Alt'),
                                        (Qt.ShiftModifier, 'Shift')) if modifiers & bit]
        holder = self.windows.held.get(self.hotkeys.parse('+'.join(names + [letter])))
        if holder is None:
            QTest.keyClick(app.focusWidget(), getattr(Qt, f'Key_{letter}'), modifiers)
        elif holder != 'another program':
            self.c.hotkeys._message(SimpleNamespace(message=0x0312, hWnd=None, wParam=holder))
        app.processEvents()

    def test_the_two_hotkeys_are_swapped_by_pressing_them(self):
        self.press('A', self.CTRL_ALT)
        self.assertEqual(self.pressed, ['type'], 'outside a box it is a hotkey')
        type_box, pick_box = self.page._keys['type'], self.page._keys['pick']
        self.focus(type_box)
        self.assertEqual(self.ours(), {})
        self.press('A', self.SHIFT)
        self.focus(pick_box)
        self.assertEqual(self.ours(), {})
        self.press('A', self.CTRL_ALT)
        self.assertEqual(self.c.settings.hotkeys, {'type': 'Ctrl+Alt+Shift+A', 'pick': 'Ctrl+Alt+A'})
        self.assertEqual((self.ours(), self.pressed), ({}, ['type']), 'saved, and still free')
        self.focus(self.page._sequence)
        self.assertEqual(self.ours(), self.saved())
        self.press('A', self.CTRL_ALT)
        self.assertEqual(self.pressed[-1], 'pick')

    def test_they_are_not_taken_between_one_box_and_the_next(self):
        self.focus(self.page._keys['type'])
        calls = []
        register = self.windows.RegisterHotKey
        self.windows.RegisterHotKey = lambda *a: calls.append(a) or register(*a)
        self.focus(self.page._keys['pick'])
        self.assertEqual((calls, self.ours()), ([], {}))

    def test_they_come_back_however_the_box_loses_the_keyboard(self):
        from PySide6.QtWidgets import QWidget as Other

        def elsewhere():
            other = self.other = Other()
            self.addCleanup(other.deleteLater)
            other.show()
            other.activateWindow()

        ways = {'another widget': lambda: self.page._sequence.setFocus(),
                'another section': lambda: self.page.focusProxy().choose(0),
                'another window': elsewhere,
                'minimised': lambda: self.window.showMinimized(),
                'hidden': lambda: self.window.hide(),
                'locked': self.lock,
                'Settings left': lambda: self.window.close_settings(),
                'closed': lambda: self.window.close()}
        for name, leave in ways.items():
            with self.subTest(name):
                self.shut(self.window)              # each way from a window of its own
                app.processEvents()
                self.c._windows.clear()
                self.c.show_settings()
                self.window = self.c._windows['vault']
                self.addCleanup(self.shut, self.window)
                self.window.activateWindow()
                app.processEvents()
                self.page = self.window.settings_page
                self.page.focusProxy().choose(1)
                self.focus(self.page._keys['type'])
                self.assertEqual(self.ours(), {})
                leave()
                app.processEvents()
                self.assertEqual(self.ours(), self.saved())
                self.c._follow_hotkey_boxes()                   # asked again: nothing changes
                self.assertEqual(self.ours(), self.saved())
                self.c.toasts.show.assert_not_called()
                if name == 'another window':                    # and back: free again
                    self.window.activateWindow()
                    app.processEvents()
                    self.assertEqual(self.ours(), {})

    def lock(self):
        from unittest import mock

        from keytap import app as keytap_app
        self.c.vault = SimpleNamespace(unlocked=True, take_session=lambda: None, lock=lambda session: None,
                                       available=True, version=lambda: '1.0')
        with mock.patch.object(keytap_app.Controller, 'unlocked', True), \
                mock.patch.object(self.c, '_forget_vault', create=True), \
                mock.patch.object(self.c, '_set_state', create=True), \
                mock.patch.object(keytap_app.background, 'run'):
            self.c.lock()

    def test_one_taken_meanwhile_by_another_program_is_reported(self):
        self.focus(self.page._keys['type'])
        self.windows.held[self.hotkeys.parse('Ctrl+Alt+A')] = 'another program'
        self.focus(self.page._sequence)
        self.assertIn('already taken', self.page._hotkey_problems.text())
        self.c.toasts.show.assert_not_called()
        self.assertEqual(list(self.ours()), ['pick'])

    def test_one_taken_while_settings_closes_is_said_in_a_card(self):
        self.focus(self.page._keys['type'])
        self.windows.held[self.hotkeys.parse('Ctrl+Alt+A')] = 'another program'
        self.window.close()
        app.processEvents()
        self.c.toasts.later.assert_called_once()

    def test_another_programs_hotkey_is_still_refused(self):
        self.windows.held[self.hotkeys.parse('Ctrl+Alt+K')] = 'another program'
        box = self.page._keys['type']
        self.focus(box)
        box.setKeySequence('Ctrl+Alt+K')            # its press would never reach the box
        box.editingFinished.emit()
        self.assertEqual(self.c.settings.hotkeys['type'], 'Ctrl+Alt+A')
        self.assertIn('already taken', self.page._key_lines['type'].text())
        self.assertEqual(self.ours(), {})
        self.focus(self.page._sequence)
        self.assertEqual(self.ours(), self.saved())

    def test_quitting_never_takes_them_again(self):
        self.focus(self.page._keys['type'])
        self.c._quitting = True                     # as quit() does, before it saves and hides
        self.page._keys['type'].setKeySequence('Ctrl+Alt+K')
        self.page.commit()
        self.c.hotkeys.clear()
        self.window.hide()
        app.processEvents()
        self.assertEqual((self.c.settings.hotkeys['type'], self.ours()), ('Ctrl+Alt+K', {}))

    def test_the_line_about_silent_hotkeys_moves_nothing(self):
        from keytap.ui import suitesettings
        self.focus(self.page._sequence)
        hint, at = self.page._silent_hint, self.page._sequence.mapTo(self.window, self.page._sequence.rect().topLeft())
        self.assertTrue(hint.isHidden())
        off = suitesettings.misaligned(self.window)         # the line adds nothing to it
        for box in self.page._keys.values():
            self.focus(box)
            self.assertTrue(hint.isVisible())
            self.assertEqual(self.page._sequence.mapTo(self.window, self.page._sequence.rect().topLeft()), at)
            self.assertEqual(suitesettings.misaligned(self.window), off)
        self.focus(self.page._sequence)
        self.assertTrue(hint.isHidden())
        self.assertEqual(self.page._sequence.mapTo(self.window, self.page._sequence.rect().topLeft()), at)


class PickerSearchTest(unittest.TestCase):
    def test_search_keeps_explicit_selection_even_beyond_the_old_cutoff(self):
        from keytap.ui.picker import Picker
        rows = [Login(str(i), f'Account {i:04}', 'member', 'sample') for i in range(1000)]
        picker = Picker(rows, [], 'example.org', 'Always use this login')
        self.addCleanup(picker.close)
        self.assertEqual(picker.model.rowCount(), 1000)
        picker.list.setCurrentIndex(picker.model.index(845, 0))
        picker.search.setText('account 08')
        self.assertEqual(picker.current().id, '845')
        picker.search.clear()
        self.assertEqual(picker.current().id, '845')
        picker.remember.setChecked(True)
        picker.search.setText('account 0910')
        self.assertEqual(picker.current().id, '910')
        self.assertFalse(picker.remember.isChecked())
        picker.search.clear()
        self.assertEqual(picker.current().id, '0')
        picker.search.setText('missing')
        self.assertIsNone(picker.current())
        self.assertFalse(picker.fill_button.isEnabled())
        self.assertFalse(picker.more_button.isEnabled())
        self.assertFalse(picker.new_button.isHidden())
        picker.clear_button.click()
        self.assertEqual(picker.model.rowCount(), 1000)
        self.assertEqual(picker.current().id, '0')

    def test_a_mouse_click_leaves_the_keyboard_in_search(self):
        from keytap.ui.picker import Picker
        rows = [Login('a', 'Alpha', 'name', 'pw', uris=('https://alpha.example',)),
                Login('b', 'Beta', 'name', 'pw', uris=('https://beta.example',))]
        picker = Picker(rows, [], 'app.exe', 'Always use this login in app.exe', site_choice=True)
        self.addCleanup(picker.close)
        chosen = []
        picker.chosen.connect(lambda login, action, remember: chosen.append((login.id, action, remember)))
        picker.show()
        picker.activateWindow()
        app.processEvents()
        self.assertIs(picker.focusWidget(), picker.search)
        with mock.patch.object(picker, '_open_menu'):
            for part in (picker.more_button, picker.remember, picker.whole_site):
                spot = part.rect().center()
                if part.isCheckable():
                    # The box itself: beside the label, a click does nothing in Windows' style.
                    option = QStyleOptionButton()
                    part.initStyleOption(option)
                    spot = part.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, part).center()
                QTest.mouseClick(part, Qt.LeftButton, Qt.NoModifier, spot)
                self.assertEqual(part.isChecked(), part.isCheckable(), part.text())
                self.assertIs(picker.focusWidget(), picker.search, part.text())
                self.assertTrue(part.focusPolicy() & Qt.TabFocus, 'still reached with Tab')
        QTest.keyClick(picker.focusWidget(), Qt.Key_Return)
        self.assertEqual(chosen, [('a', 'all', 'site')])

    def test_actions_follow_selection_and_send_only_once(self):
        from keytap.ui.picker import Picker
        picker = Picker([Login('a', 'Alpha', 'name'), Login('b', 'Beta', 'name', 'pw', totp=SECRET)],
                        [], 'example.org')
        self.addCleanup(picker.close)
        got = []
        picker.chosen.connect(lambda login, what, remember: got.append((login.id, what)))
        self.assertTrue(picker.code_button.isHidden())
        self.assertFalse(picker.password_button.isEnabled())
        picker._choose('copy_totp')
        picker._choose('password')
        self.assertEqual(got, [])
        QTest.keyClick(picker.search, Qt.Key_Down)
        self.assertFalse(picker.code_button.isHidden())
        self.assertTrue(picker.password_button.isEnabled())
        picker.code_button.click()
        picker.fill_button.click()
        self.assertEqual(got, [('b', 'totp')])

    def test_search_stays_put_and_remembering_does_not_follow_a_different_login(self):
        from keytap.ui.picker import Picker
        picker = Picker(LOGINS, [], 'example.org', 'Always use this login', site_choice=True)
        self.addCleanup(picker.close)
        picker.show()
        app.processEvents()
        y = picker.search.y()
        picker.whole_site.setChecked(True)
        self.assertTrue(picker.remember.isChecked())
        QTest.keyClick(picker.search, Qt.Key_Down)
        self.assertFalse(picker.whole_site.isChecked())
        self.assertFalse(picker.remember.isChecked())
        picker.search.setText('no matches here')
        app.processEvents()
        self.assertEqual(picker.search.y(), y)
        picker.clear_button.click()
        app.processEvents()
        self.assertEqual(picker.search.y(), y)

    def test_enter_fills_the_selected_result_after_narrowing(self):
        from keytap.ui.picker import Picker
        picker = Picker(LOGINS, [], 'example.org')
        self.addCleanup(picker.close)
        chosen = []
        picker.chosen.connect(lambda login, what, remember: chosen.append((login.id, what)))
        picker.search.setText('steam')
        QTest.keyClick(picker.search, Qt.Key_Down)
        picker.search.setText('steam ')
        QTest.keyClick(picker.search, Qt.Key_Return)
        self.assertEqual(chosen, [('2', 'all')])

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
        return sorted(picker.model.index(i, 0).data(Qt.UserRole)[0].id for i in range(picker.model.rowCount()))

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
        from keytap.ui.suitetoast import ToastStack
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


class WelcomeTest(unittest.TestCase):
    def welcome(self, **how):
        from unittest import mock

        from keytap.ui import dialogs
        with mock.patch.object(dialogs.win32, 'starts_with_windows', return_value=False):
            made = dialogs.WelcomeDialog({}, **how)
        self.addCleanup(made.deleteLater)
        return made, {b.text(): b for b in made.findChildren(QPushButton)}

    def test_it_says_where_keytap_is(self):
        made, buttons = self.welcome(signed_in=True)
        self.assertEqual(made.where.text(), 'It runs in the tray.')
        self.assertEqual(list(buttons), ['Start using Keytap'])
        made.set_where(True)
        self.assertEqual(made.where.text(), "It is in Hanami's tray icon.")
        self.assertIn('Hanami', self.welcome(signed_in=True, in_hanami=True)[0].where.text())
        self.assertIn('hidden', self.welcome(signed_in=True, in_tray=False)[0].where.text())

    def test_signed_out_it_offers_to_sign_in_or_not_yet(self):
        for press, asked in (('Sign in to Bitwarden…', [True]), ('Later', [])):
            made, buttons = self.welcome(signed_in=False)
            said = []
            made.sign_in.connect(lambda: said.append(True))
            buttons[press].click()
            self.assertEqual(said, asked, press)


class SuiteBarTest(unittest.TestCase):
    def setUp(self):
        self.window = VaultWindow(sample_controller(list(LOGINS), {}))
        self.addCleanup(self.window.deleteLater)

    def test_a_hanami_that_will_not_start_is_said(self):
        said = []
        self.window.controller.toasts = SimpleNamespace(show=lambda *a, **k: said.append((a, k)))
        with mock.patch.object(suitebar, 'open_hanami', return_value=False):
            self.window.bar.hanami_button.click()
        self.assertEqual(said[0][0][0], "Hanami couldn't be opened")
        self.assertTrue(said[0][1]['error'])

    def test_the_logo_has_the_screens_own_pixels(self):
        shown = self.window.bar.logo.pixmap()
        self.assertEqual(shown.width(), round(suitebar.LOGO * shown.devicePixelRatio()))
        self.assertEqual(shown.devicePixelRatio(), app.primaryScreen().devicePixelRatio())


class LockedWhileAskingTest(unittest.TestCase):
    """A lock takes the window that asked, and its question with it."""

    def test_the_editor_asking_to_discard(self):
        window = VaultWindow(sample_controller(list(LOGINS), {}))
        self.addCleanup(window.deleteLater)
        editor = ItemEditor(window.controller, items.blank(items.LOGIN, 'Example'), '', parent=window)
        editor.setAttribute(Qt.WA_DeleteOnClose)
        editor.show()
        editor.name.setText('Changed')
        QTimer.singleShot(50, editor.discard)           # as the window does when Keytap locks
        editor.reject()
        self.assertFalse(shiboken6.isValid(editor))

    def test_deleting_a_send(self):
        ran = []
        controller = sample_controller(list(LOGINS), {})
        controller.run_vault = lambda work, ok, done: ran.append(done)
        controller.vault = SimpleNamespace(sends=None)
        window = tools.SendsWindow(controller)
        window.setAttribute(Qt.WA_DeleteOnClose)
        window.show()
        window.current = {'id': 's1', 'name': 'Door code'}
        ran.clear()
        QTimer.singleShot(50, window.close)             # as locking does with the tool windows
        window._delete()
        self.assertFalse(shiboken6.isValid(window))
        self.assertEqual(ran, [], 'nothing was deleted')


class PasskeysToldTest(unittest.TestCase):
    """Told only once a card was on screen, or was clicked."""

    def told(self, card):
        offered, opened = [], []
        controller = SimpleNamespace(
            settings=SimpleNamespace(passkeys_told=False), open_passkey_settings=lambda: opened.append(True),
            toasts=SimpleNamespace(later=lambda *a, **k: offered.append(k['action'][1]) or card))
        with mock.patch.object(app_module.provider, 'state', return_value='disabled'):
            app_module.Controller._passkeys_registered(controller, None, None)
        return controller, offered, opened

    def test_a_card_shown(self):
        controller, _, _ = self.told(card=object())
        self.assertTrue(controller.settings.passkeys_told)

    def test_a_card_held_back_until_it_is_clicked(self):
        controller, offered, opened = self.told(card=None)
        self.assertFalse(controller.settings.passkeys_told)
        offered[0]()
        self.assertTrue(controller.settings.passkeys_told)
        self.assertEqual(opened, [True])


if __name__ == '__main__':
    unittest.main(verbosity=2)
