r"""Locking closes everything open over the vault, however it locks, and nothing runs afterwards.

    %LOCALAPPDATA%\KeytapBuild\venv\Scripts\python.exe tests\test_locking.py

Nothing is shown on screen and no real vault is read.
"""

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QPA_FONTDIR', str(Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import QObject, QPoint, Qt, QTimer  # noqa: E402
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFileDialog, QInputDialog, QLabel,  # noqa: E402
                               QMenu, QWidget)

app = QApplication.instance() or QApplication([])

from keytap import app as app_module  # noqa: E402
from keytap.items import Item  # noqa: E402
from keytap.ui import dialogs, tools  # noqa: E402
from keytap.ui.accounts import AccountCard  # noqa: E402
from keytap.ui.editor import ItemEditor  # noqa: E402
from keytap.ui.inline import InlineMenu  # noqa: E402
from keytap.ui.picker import Picker  # noqa: E402
from keytap.ui.suitetoast import Question, Toast, ToastStack, ask, tell  # noqa: E402
from keytap.ui.unlock import UnlockCard  # noqa: E402
from keytap.ui.vault_window import CollectionsDialog, VaultWindow  # noqa: E402
from keytap.vault import Login, NotSignedIn, Status  # noqa: E402

LOGIN = Login('1', 'Gamma', 'blossqt', 'pw-one', uris=('https://example.org',), folder_id='g')
Controller = app_module.Controller


def shown() -> list:
    """Every window on screen that doesn't say it holds nothing of the vault - nor is the word, sent after
    the lock, that Bitwarden ended it."""
    return [w for w in QApplication.topLevelWidgets() if w.isVisible() and not w.property('stays_on_lock')
            and not (isinstance(w, Toast) and w.title == 'Keytap is locked')]


def make_controller():
    """The real Controller, without its start-up: no tray, hotkeys or bw."""
    c = Controller.__new__(Controller)
    QObject.__init__(c)
    vault = mock.MagicMock()
    vault.unlocked, vault.writing, vault.locking = True, 0, 0
    c.vault = vault
    c.settings = SimpleNamespace(hotkeys={'type': 'Ctrl+Alt+A', 'pick': 'Ctrl+Alt+S'}, lock_with_windows=True,
                                 idle_minutes=5, links={}, inline=False, inline_muted=[], tray_shown=True,
                                 generator={}, sequence='{USERNAME}', compat_typing=False, key_delay=0,
                                 welcomed=True)
    c.status = Status('unlocked', 'someone@example.com')
    c.logins, c.items = [LOGIN], [Item({'id': '1', 'type': 1, 'name': 'Gamma', 'folderId': 'g',
                                         'login': {'username': 'blossqt', 'password': 'pw-one'}})]
    c.hotkey_problems = {}
    c.trash, c.archive, c.collections, c.generated = [], [], [], []
    c.folders, c.organizations = {'g': 'Games'}, {}
    c.can_archive, c.extras_have, c.extras_failed = True, set(app_module.items.EXTRAS), set()
    c._extras_todo, c._extras_loading, c._extras_edits, c._sync_due = [], False, 0, False
    c.card, c.typing, c._check, c._logins_key, c._generation, c._pending = None, False, None, None, 0, None
    c._windows, c._copied, c.cli_version, c.passkeys_on = {}, '', 'test', False
    c.field = c._just_typed = None
    c.hello_supported, c.toasts = False, ToastStack()
    c.tray = SimpleNamespace(set_menu=lambda *a: None, in_suite=False)
    c.hotkeys = SimpleNamespace(take_escape=lambda on: None)
    c.fields = SimpleNamespace(page=lambda window: '')
    c.inline = SimpleNamespace(isVisible=lambda: False, hide=lambda: None, forget=lambda: None)
    c._inline_watch, c._syncer = QTimer(c), QTimer(c)
    c._clipboard = QTimer(c, singleShot=True)
    c.hello_on = lambda: False
    return c


def by_hand(c):
    c.lock()


def by_command(c):
    c.command('lock')


def by_idle(c):
    with mock.patch.object(app_module.win32, 'idle_seconds', return_value=3600):
        c._check_idle()


def by_windows(c):
    c._windows_locking()


def by_sign_out(c):
    c.sign_out()


def by_session_lost(c):
    c._status_known(Status('unauthenticated'), None, False)


def by_bitwarden_saying_signed_out(c):
    c._session_lost()


CAUSES = (by_hand, by_command, by_idle, by_windows, by_sign_out, by_session_lost, by_bitwarden_saying_signed_out)


class AutofillTests(unittest.TestCase):
    def setUp(self):
        self.c = make_controller()
        self.window = SimpleNamespace(hwnd=42, pid=123456, is_shell=False)
        foreground = mock.patch.object(app_module.win32, 'foreground_window', return_value=self.window)
        self.foreground = foreground.start()
        self.addCleanup(foreground.stop)
        self.held = []
        self.c.fields.hold = lambda window, then: self.held.append(then)
        self.c.begin = mock.Mock()

    def test_one_capture_per_press_burst_and_no_toast_for_a_fast_answer(self):
        c = self.c
        c.toasts.show = mock.Mock()
        c.hotkey('type')
        c.hotkey('type')
        c._hold_target(self.window, mock.Mock())
        self.assertEqual(len(self.held), 1)
        self.held.pop()()
        c.begin.assert_called_once_with('type', self.window)
        c.toasts.show.assert_not_called()
        c.hotkey('pick')
        self.assertEqual(len(self.held), 1)

    def test_no_delayed_fill_after_focus_change_or_lock(self):
        c = self.c
        c.hotkey('type')
        self.foreground.return_value = SimpleNamespace(hwnd=43, pid=self.window.pid)
        self.held.pop()()
        c.begin.assert_not_called()
        self.foreground.return_value = self.window
        c.hotkey('type')
        c._generation += 1
        self.held.pop()()
        c.begin.assert_not_called()

    def test_slow_capture_has_feedback_until_ready(self):
        c = self.c
        toast = mock.Mock()
        c.toasts.show = mock.Mock(return_value=toast)
        with mock.patch.object(app_module.theme, 'quiet_now', return_value=False), \
                mock.patch.object(app_module, 'QTimer') as timer:
            c.hotkey('type')
            timer.singleShot.call_args.args[-1]()
            c.toasts.show.assert_called_once()
            self.held.pop()()
            toast.close_toast.assert_called_once()
            c.begin.assert_called_once()

    def test_hello_waits_for_activation_and_asks_only_once(self):
        c = self.c
        c.logins = c.items = None
        c.status = Status('locked')
        c.hello_on = lambda: True
        c.load_extras, c.unlock_in = mock.Mock(), mock.Mock()
        with mock.patch.object(app_module, 'bring_up', lambda window: window.show()):
            c.show_vault()
        window = c._windows['vault']
        self.addCleanup(window.close)
        c.unlock_in.assert_not_called()
        for _ in range(3):
            app.processEvents()
        c.unlock_in.assert_called_once_with(window.lock_page, None)
        window.hide()
        window.show()
        app.processEvents()
        c.unlock_in.assert_called_once()

    def test_hello_on_the_card_yields_to_manual_entry_and_lock(self):
        for scenario in ('ready', 'typing', 'locked', 'closed'):
            with self.subTest(scenario=scenario):
                c = make_controller()
                c.logins = c.items = None
                c.status = Status('locked')
                c.hello_on = lambda: True
                c._unlock = mock.Mock()
                with mock.patch.object(UnlockCard, 'present', lambda card, hwnd: card.show()):
                    card = c.show_unlock(None)
                if scenario == 'typing':
                    card.password.setText('sample')
                elif scenario == 'locked':
                    c._generation += 1
                elif scenario == 'closed':
                    card.close()
                for _ in range(3):
                    app.processEvents()
                if scenario == 'ready':
                    c._unlock.assert_called_once_with(card, None)
                else:
                    c._unlock.assert_not_called()
                if scenario != 'closed':
                    card.close()


class LockingTests(unittest.TestCase):
    def setUp(self):
        for patcher in (mock.patch.object(app_module.background, 'run'),
                        mock.patch.object(app_module, 'DEV', False)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def controller(self):
        c = make_controller()
        self.window = c._windows['vault'] = VaultWindow(c)
        self.window.refresh()
        self.window.show()
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close)
        return c

    def while_open(self, c, cause, open_it, answer=None):
        """open_it() waits in exec(); meanwhile Keytap locks. What it then returns."""
        seen = []

        def lock():
            seen.extend(shown())
            if answer is not None:
                answer()                # given, but its caller not yet told
            cause(c)
            seen.append(shown())

        def give_up():
            for window in shown():
                window.close()
        QTimer.singleShot(0, lock)
        guard = QTimer(singleShot=True)
        guard.timeout.connect(give_up)
        guard.start(3000)
        result = open_it()
        self.assertTrue(guard.isActive(), 'the lock did not end it')
        guard.stop()
        self.assertGreater(len(seen), 1, 'nothing was open')
        self.assertEqual(seen[-1], [], 'left on screen')
        return result

    def test_every_question_of_the_window_is_cancelled(self):
        for cause in CAUSES:
            for name in ('delete', 'delete_forever', 'delete_attachment', 'attach', 'save_attachment',
                         'new_folder', 'rename', 'delete_folder'):
                with self.subTest(f'{cause.__name__} {name}'):
                    c = self.controller()
                    item = c.items[0]
                    open_it = {'new_folder': self.window.new_folder,
                               'rename': lambda: self.window._rename_folder('g', 'Games'),
                               'delete_folder': lambda: self.window._delete_folder('g', 'Games')}.get(
                                   name, lambda: self.window.act(name, item, {'id': 'a', 'fileName': 'a.txt'}))
                    with mock.patch.object(c, '_vault_job') as job:
                        self.while_open(c, cause, open_it)
                    job.assert_not_called()

    def test_a_question_answered_as_keytap_locked_runs_nothing(self):
        c = self.controller()

        def press_delete():
            box = next(w for w in shown() if isinstance(w, Question))
            box.buttons[1].click()
        with mock.patch.object(c, '_vault_job') as job:
            self.while_open(c, by_hand, lambda: self.window.act('delete', c.items[0]), answer=press_delete)
        job.assert_not_called()

    def test_nothing_is_asked_of_bitwarden_once_locked(self):
        c = self.controller()
        item = c.items[0]
        c.lock()
        app_module.background.run.reset_mock()
        done = mock.Mock()
        c.delete_item(item, True, done)
        c.run_vault(lambda: None, None, done)
        app_module.background.run.assert_not_called()
        done.assert_not_called()

    def test_sign_out_and_settings_questions(self):
        for cause in CAUSES:
            with self.subTest(cause.__name__):
                c = self.controller()
                c.settings.links = {'a.exe': '1'}
                with mock.patch.object(app_module.win32, 'starts_with_windows', return_value=False), \
                        mock.patch.object(c, 'passkey_status'):
                    page = self.window.show_settings()
                with mock.patch.object(c, 'sign_out', wraps=c.sign_out) as signed_out:
                    self.while_open(c, lambda c: cause(c), page._sign_out)
                self.assertEqual(signed_out.call_count, 1 if cause is by_sign_out else 0)

    def test_the_editor_its_discard_question_and_other_dialogs(self):
        for cause in CAUSES:
            with self.subTest(cause.__name__):
                c = self.controller()
                editor = ItemEditor(c, c.items[0].editable(), '1', parent=self.window)
                editor.show()
                editor._original = {}
                with mock.patch.object(c, 'save_item') as save:
                    self.while_open(c, cause, editor.reject)
                save.assert_not_called()
                self.assertFalse(editor.isVisible())

    def test_dialogs_of_any_kind(self):
        def new_kind(c):
            box = QDialog()                 # one nobody has told the Controller of
            QLabel(LOGIN.name, box)
            return box.exec()

        def menu(c):
            made = QMenu(self.window)
            made.addAction(f'Copy {LOGIN.name}')
            return made.exec(QPoint(5, 5))
        kinds = {
            'new': (new_kind, 0),
            'tell': (lambda c: tell(self.window, LOGIN.name, 'x'), None),
            'ask': (lambda c: ask(self.window, LOGIN.name, 'x', 'Go'), False),
            'menu': (menu, None),
            'name': (lambda c: QInputDialog.getText(self.window, LOGIN.name, 'Name:', text='a')[1], False),
            'open': (lambda c: QFileDialog.getOpenFileName(self.window, LOGIN.name)[0], ''),
            'save': (lambda c: QFileDialog.getSaveFileName(self.window, LOGIN.name, 'a.txt')[0], ''),
            'collections': (lambda c: CollectionsDialog(c, c.items[0], False, self.window).exec(), 0),
        }
        for cause in CAUSES:
            for name, (open_it, safe) in kinds.items():
                with self.subTest(f'{cause.__name__} {name}'):
                    c = self.controller()
                    self.assertEqual(self.while_open(c, cause, lambda: open_it(c)), safe)

    def test_windows_cards_popups_and_messages(self):
        for cause in CAUSES:
            with self.subTest(cause.__name__):
                c = self.controller()
                c._tool_window('generator', lambda: tools.GeneratorWindow(c))
                c._tool_window('export', lambda: tools.ExportDialog(c))
                c._tool_window('import', lambda: tools.ImportDialog(c))
                picker = Picker([LOGIN], [], 'a.exe', '')
                c.show_card(picker, None)
                popup = QWidget(None, Qt.Popup)
                popup.show()
                loose = QWidget(None, Qt.ToolTip)
                loose.show()
                combo = QComboBox(self.window)
                combo.addItem(LOGIN.name)
                combo.showPopup()
                c.toasts.show('Password copied', LOGIN.name)
                c.toasts._held.append((LOGIN.name, '', {}))
                self.assertGreaterEqual(len(shown()), 7)
                cause(c)
                self.assertEqual(shown(), [])
                self.assertEqual(c.toasts._held, [])

    def test_a_confirm_card_is_cancelled_and_its_answer_dropped(self):
        for cause in CAUSES:
            with self.subTest(cause.__name__):
                c = self.controller()
                then, cancelled = mock.Mock(), mock.Mock()
                card = c.confirm(LOGIN, then, None, cancelled)
                self.assertIsInstance(card, UnlockCard)
                cause(c)
                app.processEvents()
                then.assert_not_called()
                cancelled.assert_called_once()

    def test_confirmed_just_before_the_lock(self):
        c = self.controller()
        c._check = app_module._verifier('right')
        then, cancelled = mock.Mock(), mock.Mock()
        card = c.confirm(LOGIN, then, None, cancelled)
        app_module.background.run.side_effect = lambda work, done=None: done(work(), None) if done else None
        card.submitted.emit('right')
        c.lock()
        app.processEvents()
        then.assert_not_called()
        cancelled.assert_called_once()

    def test_nothing_is_typed_or_copied_once_locked(self):
        c = self.controller()
        c.lock()
        with mock.patch.object(c, 'copy') as copy, mock.patch.object(c, '_keys') as keys, \
                mock.patch.object(c, '_fill') as fill:
            window = SimpleNamespace(hwnd=1, exe='a.exe', pid=1, title='a')
            c.use(LOGIN, 'copy_password', window)
            c.use(LOGIN, 'all', window)
            c._choose('pick', window)
        for spy in (copy, keys, fill):
            spy.assert_not_called()
        self.assertIsNone(c.card)

    def test_the_picker_passkey_card_and_login_box_popups(self):
        def picker_menu(c):
            picker = Picker([LOGIN], [], 'a.exe', '')
            c.show_card(picker, None)
            picker._menu(picker.list.visualRect(picker.model.index(0, 0)).center())

        def popup_menu(c):
            c.inline = inline = InlineMenu()
            self.addCleanup(inline.deleteLater)
            field = SimpleNamespace(rect=(10, 10, 200, 30), kind='password', page='', key=1,
                                    window=SimpleNamespace(hwnd=1, exe='a.exe'))
            inline.present(field, [(LOGIN, '')], 'a.exe', 'a.exe')
            where = inline._row_rect(0).center().toPoint()
            inline.contextMenuEvent(SimpleNamespace(pos=lambda: where, globalPos=lambda: inline.mapToGlobal(where)))
        for cause in CAUSES:
            for open_it in (picker_menu, popup_menu):
                with self.subTest(f'{cause.__name__} {open_it.__name__}'):
                    c = self.controller()
                    with mock.patch.object(c, 'use') as use:
                        self.while_open(c, cause, lambda: open_it(c))
                    use.assert_not_called()
            with self.subTest(f'{cause.__name__} passkey card'):
                c = self.controller()
                key = SimpleNamespace(user_name=LOGIN.username, user_display_name='', login_id='1')
                card = AccountCard('example.org', [key], {'1': LOGIN.name})
                chosen, closed = mock.Mock(), mock.Mock()
                card.chosen.connect(chosen)
                card.closed.connect(closed)
                c.show_card(card, None)
                cause(c)
                self.assertEqual(shown(), [])
                chosen.assert_not_called()
                closed.assert_called()

    def test_typing_under_way_stops_at_the_lock(self):
        c = self.controller()
        c.settings.compat_typing, c.settings.key_delay = False, 0
        waiting = []
        c.fields = SimpleNamespace(give_back=lambda window, then, page: waiting.append(then),
                                   fill=lambda *a: waiting.append(a[5]))
        window = SimpleNamespace(hwnd=1, exe='a.exe', pid=1)
        with mock.patch.object(app_module.win32.user32, 'IsWindow', return_value=True), \
                mock.patch.object(app_module.win32, 'set_foreground'), \
                mock.patch.object(app_module.win32, 'runs_above_us', return_value=False):
            c._type([], window, LOGIN)
            c._fill(window, LOGIN, 'all', '', (True, True, True), False)
        c.lock()
        app_module.background.run.reset_mock()
        c.toasts.close_all()
        waiting[0](True)
        waiting[1](None)
        app_module.background.run.assert_not_called()
        self.assertEqual(c.toasts.titles(), [])
        self.assertFalse(c.typing)

    def test_bitwarden_signing_keytap_out_during_work_locks_it(self):
        for work in (lambda c: c.sync(), lambda c: c.run_vault(lambda: None)):
            c = self.controller()
            app_module.background.run.side_effect = \
                lambda job, done=None: done and done(None, NotSignedIn('You are not logged in.'))
            work(c)
            app_module.background.run.side_effect = None
            self.assertFalse(c.unlocked)
            self.assertEqual(c.status.state, 'unauthenticated')

    def test_what_holds_nothing_of_the_vault_stays(self):
        c = self.controller()
        with mock.patch.object(dialogs.win32, 'starts_with_windows', return_value=False):
            welcome = dialogs.WelcomeDialog(c.settings.hotkeys, True)
        welcome.show()
        self.addCleanup(welcome.close)
        c.lock()
        self.assertTrue(welcome.isVisible())
        self.assertTrue(self.window.isVisible())



class MeanwhileTest(unittest.TestCase):
    """A lock while something is still under way with Bitwarden or Windows Hello."""

    def setUp(self):
        self.jobs = []
        patch = mock.patch.object(app_module.background, 'run', lambda work, done=None: self.jobs.append((work, done)))
        patch.start()
        self.addCleanup(patch.stop)
        self.c = make_controller()
        self.window = self.c._windows['vault'] = VaultWindow(self.c)
        self.window.show()
        self.addCleanup(self.window.close)
        self.addCleanup(self.c.toasts.close_all)

    def test_an_unlock_under_way_comes_to_nothing(self):
        c = self.c
        for card in (False, True):
            c.logins = c.items = None
            c.vault.unlocked = False
            c._set_state('locked')
            c.vault.unlock.return_value = 'key'
            c.vault.items.return_value = []
            self.jobs.clear()
            if card:
                c.show_unlock(None).submitted.emit('pw')
            else:
                c.unlock_in(self.window.lock_page, 'pw')
            work, done = self.jobs[-1]
            result = work()
            c._windows_locking()
            done(result, None)
            self.assertFalse(c.unlocked)
            c.vault.use_session.assert_not_called()
            self.jobs[-1][0]()
            c.vault.lock.assert_called_with('key')      # and bw forgets its key
            # A lock earlier still: bw's key is given back at once.
            with self.assertRaises(app_module.VaultError):
                work()
            if c.card is not None:
                c.card.close()

    def test_an_unlock_left_alone_unlocks(self):
        c = self.c
        c.logins = c.items = None
        c.vault.unlocked = False
        c._set_state('locked')
        c.vault.unlock.return_value = 'key'
        c.vault.items.return_value = []
        c.sync = lambda **_: None
        c.unlock_in(self.window.lock_page, 'pw')
        work, done = self.jobs[-1]
        done(work(), None)
        self.assertTrue(c.unlocked)
        c.vault.use_session.assert_called_once_with('key')

    def test_told_signed_out_while_saving_says_so_and_asks_again(self):
        self.c.save_item({}, '1')
        self.jobs[-1][1](None, NotSignedIn('You are not logged in.'))
        self.assertFalse(self.c.unlocked)
        self.assertIn('Keytap is locked', self.c.toasts.titles())
        self.assertIs(self.jobs[-1][0], self.c.vault.status)

    def test_an_answer_from_before_the_last_lock_does_not_lock_again(self):
        c = self.c
        c.run_vault(lambda: None)
        old = self.jobs[-1][1]
        c.lock()
        c.logins, c.items = [LOGIN], []
        old(None, NotSignedIn('You are not logged in.'))
        self.assertTrue(c.unlocked)

    def test_a_passkey_asked_for_is_refused_with_no_card_or_word(self):
        from keytap import provider, signins
        passkeys = signins.PasskeySignIns(self.c)
        self.c.lock()
        self.c.toasts.close_all()
        for ask_for in (passkeys._password, lambda job: passkeys._choose(job, True)):
            job = mock.MagicMock(cancelled=False)
            ask_for(job)
            job.refuse.assert_called_once_with(provider.NTE_USER_CANCELLED)
            self.assertIsNone(self.c.card)
            self.assertEqual(self.c.toasts.titles(), [])

    def test_the_login_box_pop_up_forgets_the_logins_it_listed(self):
        self.c.inline = InlineMenu()
        field = SimpleNamespace(rect=(10, 10, 200, 30), kind='password', page='', key=1,
                                window=SimpleNamespace(hwnd=1, exe='a.exe'))
        self.c.inline.present(field, [(LOGIN, '')], 'a', 'a')
        self.c.lock()
        self.assertEqual(self.c.inline._rows, [])


if __name__ == '__main__':
    unittest.main()
