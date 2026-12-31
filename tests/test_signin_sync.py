"""Synthetic sign-in, retry and overlapping sync requests. No desktop input."""

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from test_locking import make_controller
from keytap import app as keytap, matching, sequence, typer
from keytap.filling import Filled
from keytap.ui.vault_window import VaultWindow
from keytap.vault import Login


class SignInTests(unittest.TestCase):
    def setUp(self):
        self.window = keytap.win32.WindowInfo(10, 'Sign in', 'Chrome_WidgetWin_1', 111, 'browser.exe')
        self.page = 'https://accounts.example.org/username'
        self.login = Login('a', 'Account', 'example', 'sample', totp='test', uris=(self.page,))
        c = self.c = make_controller()
        c.settings.sequence = sequence.DEFAULT
        c.settings.key_delay, c.settings.compat_typing = 10, False
        c.toasts.show = mock.Mock()
        c.copy = mock.Mock()
        c.logins = [self.login]
        for name, value in [('set_foreground', True), ('runs_above_us', False), ('foreground_window', self.window)]:
            patch = mock.patch.object(keytap.win32, name, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)
        check = mock.patch.object(keytap.win32.user32, 'IsWindow', return_value=True)
        check.start()
        self.addCleanup(check.stop)

    def fill(self, outcome):
        self.c.fields.fill = lambda window, user, password, send, keys, done, page: done(outcome)
        self.c._use(self.login, 'all', self.window, self.page)

    def test_browser_without_a_watched_field_retains_account_only_through_the_password_step(self):
        c = self.c
        self.assertIsNone(c.field)
        self.fill(Filled('filled', username=True, submitted='button'))
        c.copy.assert_not_called()
        page = 'https://accounts.example.org/password'
        self.assertEqual(c._just(self.window, page), 'a')
        self.assertEqual(c._just(self.window, 'https://example.com'), '')
        self.assertEqual(c._just(SimpleNamespace(hwnd=10, pid=112), page), '')
        self.assertEqual(c._just(SimpleNamespace(hwnd=11, pid=111), page), '')
        with mock.patch.object(keytap.time, 'monotonic', return_value=c._just_typed[3] + 301):
            self.assertEqual(c._just(self.window, page), '')
        with mock.patch.object(keytap.totp, 'code', return_value='123456'):
            self.fill(Filled('filled', password=True, submitted='button'))
        c.copy.assert_called_once_with('123456', 'verification code', quiet=True)
        self.assertIsNone(c._just_typed)

    def test_first_step_cannot_override_a_saved_address_rule(self):
        page = 'https://accounts.example.org/next'
        for rule in (matching.EXACT, matching.NEVER):
            login = Login('a', 'Account', uris=(self.page,), uri_match=(rule,))
            matches = matching.find(self.window, [login], {}, page, just='a')
            self.assertIsNone(matching.sure_choice(matches))

    def test_password_step_does_not_switch_to_a_different_account(self):
        c = self.c
        c._just_typed = keytap._first_step(self.window, self.page, self.login)
        c.fields.page = lambda _: 'https://accounts.example.org/next'
        c.logins = [Login('b', 'Other', 'another', 'sample', uris=(self.page,))]
        c.use, c._show_card = mock.Mock(), mock.Mock()
        c._choose('type', self.window)
        c.use.assert_not_called()
        c._show_card.assert_called_once()
        c._show_card.call_args.args[0].deleteLater()

    def test_protected_selection_opens_confirmation_and_cancel_does_not_remember(self):
        c = self.c
        c.logins = [Login('p', 'Protected', 'user', 'sample', uris=(self.page,), reprompt=True)]
        c.fields.page = lambda _: self.page
        c._use = mock.Mock()
        with mock.patch.object(keytap.Picker, 'present', lambda card, hwnd: card.show()), \
                mock.patch.object(keytap.UnlockCard, 'present', lambda card, hwnd: card.show()):
            c._choose('pick', self.window)
            c.card.remember.setChecked(True)
            c.card._choose('password')
            self.assertIsInstance(c.card, keytap.UnlockCard)
            c.card.close()
        self.assertFalse(c.settings.links)
        c._use.assert_not_called()

    def test_inline_login_replaced_during_confirmation_is_rejected(self):
        c = self.c
        protected = Login('p', 'Protected', reprompt=True)
        c.logins = [protected]
        c._confirm, c._use = mock.Mock(), mock.Mock()
        c.use(protected, 'inline', self.window, self.page)
        c.logins = [Login('p', 'Changed', reprompt=True)]
        c._confirm.call_args.args[1]()
        c._use.assert_not_called()

    def test_keyboard_fallback_remembers_only_a_successful_first_step(self):
        c = self.c
        c.field = SimpleNamespace(window=self.window, kind='identifier', page=self.page)
        c.fields.give_back = lambda window, done, page: done(True)
        with mock.patch.object(keytap.background, 'run') as job:
            for outcome in (typer.FOCUS_LOST, typer.DONE):
                self.fill(Filled('nothing'))
                self.assertIsNone(c._just_typed)
                job.call_args.args[1](outcome, None)
                self.assertEqual(c._just(self.window, self.page), 'a' if outcome == typer.DONE else '')
                c.copy.assert_not_called()

    def test_a_login_without_a_password_has_its_code_copied_after_the_username(self):
        c = self.c
        self.login = Login('a', 'Account', 'example', totp='test', uris=(self.page,))
        c.logins = [self.login]
        c.field = SimpleNamespace(window=self.window, kind='identifier', page=self.page)
        c.fields.give_back = lambda window, done, page: done(True)
        with (mock.patch.object(keytap.background, 'run') as job,
              mock.patch.object(keytap.totp, 'code', return_value='123456')):
            for typed_by_key in (False, True):
                with self.subTest(typed_by_key=typed_by_key):
                    c.copy.reset_mock()
                    self.fill(Filled('nothing') if typed_by_key else Filled('filled', username=True, submitted='button'))
                    if typed_by_key:
                        job.call_args.args[1](typer.DONE, None)
                    c.copy.assert_called_once_with('123456', 'verification code', quiet=True)
                    self.assertIsNone(c._just_typed)

    def test_retry_recaptures_without_replaying_and_expires_on_lock_or_window_change(self):
        c = self.c
        c.fields.hold = mock.Mock()
        c.begin = mock.Mock()
        self.fill(Filled('failed', detail='username'))
        retry = c.toasts.show.call_args.kwargs['action'][1]
        with mock.patch.object(keytap.win32, 'foreground_window', return_value=None):
            retry()
        c.fields.hold.assert_not_called()
        retry()
        c.fields.hold.assert_called_once()
        c.fields.hold.call_args.args[1]()
        c.begin.assert_called_once_with('pick', self.window)
        c._generation += 1
        retry()
        c.fields.hold.assert_called_once()
        c.copy.assert_not_called()


class SyncTests(unittest.TestCase):
    def setUp(self):
        c = self.c = make_controller()
        c._extras_outdated = c._keep_logins = c._sync_passkeys = mock.Mock()
        c.toasts.show, c.toasts.later = mock.Mock(), mock.Mock()
        c.vault.items.return_value = [c.items[0].raw]
        self.jobs = []
        queue = mock.patch.object(keytap.background, 'run', side_effect=lambda work, done: self.jobs.append((work, done)))
        queue.start()
        self.addCleanup(queue.stop)

    def test_manual_sync_joins_the_background_request_and_keeps_the_vault_usable(self):
        c = self.c
        window = c._windows['vault'] = VaultWindow(c)
        self.addCleanup(window.close)
        window.search.setText('Gamma')
        c.sync(quiet=True)
        c.sync()
        c.sync(quiet=True)
        self.assertEqual(len(self.jobs), 1)
        self.assertFalse(window.sync_button.isEnabled())
        self.assertTrue(window.search.isEnabled())
        work, done = self.jobs.pop()
        done(work(), None)
        self.assertTrue(window.sync_button.isEnabled())
        self.assertEqual(window.search.text(), 'Gamma')
        self.assertIn('Gamma', window.details.item.name)
        c.vault.sync.assert_called_once()
        c.toasts.show.assert_called_once()

    def test_local_edit_while_syncing_does_not_restore_stale_data(self):
        c = self.c
        c.sync()
        work, done = self.jobs.pop()
        old = work()
        changed = dict(c.items[0].raw, name='Changed')
        c._take_items(keytap.items.of([changed]))
        done(old, None)
        self.assertEqual(c.logins[0].name, 'Changed')
        c.vault.items.return_value = [changed]
        read, finish = self.jobs.pop()
        finish(read(), None)
        c.vault.sync.assert_called_once()
        self.assertEqual(c.vault.items.call_count, 2)
        self.assertEqual(c._login_index.ordered[0].name, 'Changed')

    def test_failure_keeps_local_results_and_an_old_completion_cannot_end_a_new_sync(self):
        c = self.c
        c.sync()
        _, done = self.jobs.pop()
        done(None, RuntimeError('Offline'))
        self.assertFalse(c._sync_running)
        self.assertEqual(c.logins[0].name, 'Gamma')
        c.toasts.later.assert_called_once()
        c.sync()
        _, old = self.jobs.pop()
        with mock.patch.object(c, '_close_windows'):
            c._forget_vault()
        self.assertFalse(c._sync_running)
        c.logins = []
        c.sync()
        old(None, RuntimeError('Old request'))
        self.assertTrue(c._sync_running)
        c.toasts.later.assert_called_once()


if __name__ == '__main__':
    unittest.main()
