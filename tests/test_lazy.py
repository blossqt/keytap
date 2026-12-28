r"""What unlocking and syncing ask bw for, against the stand-in bw (fake_bw.py): the logins only,
and the rest (folders, organizations, collections, trash, archive) once the vault window wants it -
counted in bw processes. Also the half-hourly sync waiting out a game.

    %LOCALAPPDATA%\KeytapBuild\venv\Scripts\python.exe tests\test_lazy.py

Nothing is shown on screen and no real vault is read.
"""

import json
import os
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QPA_FONTDIR', str(Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'))
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'app'))
sys.path.insert(0, str(HERE))

from PySide6.QtCore import QObject  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

app = QApplication.instance() or QApplication([])

from keytap import app as keytap_app  # noqa: E402
from keytap import items  # noqa: E402
from keytap.ui import vault_window as vw  # noqa: E402
from keytap.ui.editor import ItemEditor  # noqa: E402
from keytap.ui.vault_window import CollectionsDialog, VaultWindow, _Field  # noqa: E402
from keytap.vault import Status, VaultError  # noqa: E402
from test_editing import Toasts, filter_rows, spin  # noqa: E402
from test_items import PASSWORD, FakeVault, vault_state  # noqa: E402

BORROWED = ('delete_folder', 'unlocked', 'has_extras', 'load_extras', '_next_extra', '_take_extra', '_drop_extras',
            '_extras_outdated', '_take_items', '_changed', '_replace', '_vault_job', 'delete_item', 'sync',
            '_timed_sync', '_game_changed', '_sync_held_back', 'lock', '_open_settings', '_forget_vault', '_drop_pending',
            '_unlocked', '_vault_ready', '_keep_logins', '_sync_passkeys', '_refresh_vault', '_quitting',
            '_close_windows', '_session_lost')
ITEMS = 'list items'
REST = ['list folders', 'list organizations', 'list collections', 'list items --trash', 'list items --archived']


class LazyTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeVault()
        self.addCleanup(self.fake.remove)
        c = self.c = type('Lazy', (QObject,), {n: vars(keytap_app.Controller)[n] for n in BORROWED})()
        c.vault = self.fake.vault
        c.status = Status('locked', 'test@example.com', '')
        c.logins, c.items, c.trash, c.archive, c.can_archive = None, None, [], [], True
        c.folders, c.organizations, c.collections, c.generated = {}, {}, [], []
        c.extras_have, c.extras_failed, c._extras_todo = set(), set(), []
        c._extras_loading, c._extras_edits, c._sync_due = False, 0, False
        c._generation, c._windows, c._logins_key, c.passkeys_on = 0, {}, None, False
        c._check, c.card, c._pending, c.toasts = None, None, None, Toasts()
        c.settings = SimpleNamespace(hotkeys={'type': 'Ctrl+Alt+A'}, generator={})
        c.hello_on = lambda: False
        c._set_state = lambda state: (setattr(c, 'status', Status(state, 'test@example.com', '')), c._refresh_vault())
        c._hide_inline = c._clear_clipboard = lambda: None
        c.inline = None
        c._syncer = SimpleNamespace(start=lambda: None, stop=lambda: None)
        for name in ('show_settings', 'show_sign_in', 'unlock_in', 'confirm', 'copy'):
            setattr(c, name, lambda *a, **k: None)
        self.window = None
        self.addCleanup(self.close)
        self.addCleanup(self.settle)          # first: nothing may still be running

    def settle(self):
        os.environ['KEYTAP_FAKE_DELAY'] = '0'
        self.c.lock()
        self.wait(1)

    def close(self):
        if self.window is not None:
            self.window.close()
            self.window.deleteLater()
            app.processEvents()

    # ------------------------------------------------------------------ helpers

    def ran(self) -> list[str]:
        return [line for line in self.fake.log().splitlines() if line != 'lock']

    def forget_log(self):
        (self.fake.folder / 'vault.log').write_text('', encoding='utf-8')

    def wait(self, seconds: float = 0.6):
        spin(lambda: False, seconds)

    def unlock(self):
        self.forget_log()
        self.c.vault.take_session()
        self.c.vault.unlock(PASSWORD)
        self.c._unlocked(items.of(self.c.vault.items()), (b's', b'h'))
        spin(lambda: self.ran().count(ITEMS) == 2)
        self.wait()

    def open_window(self):
        self.window = self.c._windows['vault'] = VaultWindow(self.c)
        self.window.refresh()
        self.c.load_extras()

    def loaded(self):
        spin(lambda: not self.c._extras_loading and self.c.has_extras(*items.EXTRAS))
        self.wait(0.1)

    def names(self):
        return [self.window.list.item(i).data(0x0100).name for i in range(self.window.list.count())]

    def filter(self, label):
        rows = [self.window.filters.item(i).text() for i in range(self.window.filters.count())]
        self.window.filters.setCurrentRow(rows.index(label))

    # ------------------------------------------------------------------ counting

    def test_unlocking_and_syncing_read_only_the_logins(self):
        self.unlock()
        self.assertEqual(self.ran(), ['unlock --passwordenv KEYTAP_BW_PASSWORD --raw', ITEMS, 'sync', ITEMS])
        self.assertEqual(self.c.extras_have, set())
        self.forget_log()
        self.c.sync(quiet=True)
        spin(lambda: ITEMS in self.ran())
        self.wait()
        self.assertEqual(self.ran(), ['sync', ITEMS])

    def test_the_window_shows_the_logins_at_once_then_the_rest(self):
        self.unlock()
        self.forget_log()
        os.environ['KEYTAP_FAKE_DELAY'] = '0.3'
        self.open_window()
        self.assertIn('Steam', self.names())
        rows = filter_rows(self.window.filters)
        self.assertIn('Loading folders…', rows)
        self.assertIn('Trash', rows, 'no count: not known, which is not none')
        self.filter('Trash')
        self.assertEqual(self.window.count.text(), 'Loading…')
        os.environ['KEYTAP_FAKE_DELAY'] = '0'
        self.loaded()
        self.assertEqual(self.ran(), REST)
        self.assertNotIn('Loading folders…', filter_rows(self.window.filters))
        self.assertEqual(len(self.names()), len(self.c.trash))
        self.c.load_extras()
        self.wait()
        self.assertEqual(self.ran(), REST, 'opened again: nothing to read')

    def test_a_sync_reads_the_rest_again_only_with_the_window_open(self):
        self.unlock()
        self.open_window()
        self.loaded()
        self.forget_log()
        self.c.sync(quiet=True)
        spin(lambda: len(self.ran()) == 7)
        self.wait()
        self.assertEqual(self.ran(), ['sync', ITEMS, *REST])
        del self.c._windows['vault']
        self.forget_log()
        self.c.sync(quiet=True)
        spin(lambda: ITEMS in self.ran())
        self.wait()
        self.assertEqual(self.ran(), ['sync', ITEMS])
        self.assertEqual((self.c.extras_have, self.c.folders, self.c.trash), (set(), {}, []), 'stale: let go')

    # ------------------------------------------------------------------ locking and accounts

    def test_locking_while_it_loads_drops_it_and_asks_no_more(self):
        self.unlock()
        self.forget_log()
        os.environ['KEYTAP_FAKE_DELAY'] = '0.5'
        self.open_window()
        spin(lambda: self.ran())
        self.c.lock()
        self.wait(2)
        self.assertEqual(self.ran(), ['list folders'])
        c = self.c
        self.assertFalse(c.folders or c.organizations or c.collections or c.trash or c.archive or c.extras_have)

    def test_another_account_gets_none_of_the_last_ones(self):
        self.unlock()
        os.environ['KEYTAP_FAKE_DELAY'] = '0.5'
        self.open_window()
        spin(lambda: 'list folders' in self.ran())
        self.wait(0.2)
        self.c.lock()
        os.environ['KEYTAP_FAKE_DELAY'] = '0'
        other = vault_state()
        other['folders'] = [{'id': 'other', 'name': 'Other account'}]
        self.fake.state_file.write_text(json.dumps(other), encoding='utf-8')
        self.unlock()
        self.loaded()
        self.assertEqual(self.c.folders, {'other': 'Other account'})

    # ------------------------------------------------------------------ waiting for what isn't there yet

    def test_editing_waits_for_the_folders_and_keeps_the_items(self):
        state = vault_state()
        folder = state['folders'][0]['id']
        next(i for i in state['items'] if i['id'] == 'l1')['folderId'] = folder
        self.fake.state_file.write_text(json.dumps(state), encoding='utf-8')
        self.unlock()
        os.environ['KEYTAP_FAKE_DELAY'] = '0.3'
        self.open_window()
        self.window.list.setCurrentRow(self.names().index('Steam'))
        self.window.act('edit', self.window.details.item)
        self.assertFalse(self.window.findChildren(ItemEditor))
        os.environ['KEYTAP_FAKE_DELAY'] = '0'
        spin(lambda: self.window.findChildren(ItemEditor))
        editor = self.window.findChildren(ItemEditor)[0]
        self.assertEqual(editor._collect()['folderId'], folder)
        editor.discard()

    def put(self, change):
        """The vault changed elsewhere, as far as the stand-in bw goes."""
        state = self.fake.state
        change(state, next(i for i in state['items'] if i['id'] == 'l1'))
        self.fake.state_file.write_text(json.dumps(state), encoding='utf-8')

    def refusing(self, part):
        def refuse():
            raise VaultError('no')
        return mock.patch.object(self.c.vault, part, refuse)

    def editor(self) -> ItemEditor:
        spin(lambda: self.window.findChildren(ItemEditor), 10)
        return self.window.findChildren(ItemEditor)[0]

    def discard(self):
        for editor in self.window.findChildren(ItemEditor):
            editor.discard()
        self.wait(0.1)

    def act(self, action: str, name: str = 'Steam'):
        self.window.list.setCurrentRow(self.names().index(name))
        self.window.act(action, self.window.details.item)

    def test_an_unlisted_folder_is_kept(self):
        self.put(lambda state, steam: steam.update(folderId='elsewhere'))
        self.unlock()
        self.open_window()
        self.loaded()
        self.act('edit')
        editor = self.editor()
        self.assertEqual(editor.folder.currentText(), 'Current folder')
        self.assertEqual(editor._collect()['folderId'], 'elsewhere')
        self.discard()

    def test_a_deleted_folder_leaves_archived_and_trashed_items_too(self):
        self.unlock()
        self.open_window()
        self.loaded()
        folder = next(iter(self.c.folders))
        inside = items.Item(dict(self.c.items[0].raw, id='kept', folderId=folder))
        self.c.archive, self.c.trash = [inside], [inside]
        self.c.delete_folder(folder)
        spin(lambda: folder not in self.c.folders)
        self.assertEqual([i.folder_id or None for i in self.c.archive + self.c.trash], [None, None])

    def test_a_copy_with_an_unlisted_owner_keeps_it(self):
        self.put(lambda state, steam: steam.update(organizationId='o1', collectionIds=['c1', 'new']))
        self.unlock()
        self.open_window()
        self.loaded()
        self.act('clone')
        editor = self.editor()
        self.assertIsNone(editor.owner)
        made = editor._collect()
        self.assertEqual((made['organizationId'], made['collectionIds']), ('o1', ['c1', 'new']))
        self.discard()

    def test_unlisted_collections_stay_ticked(self):
        self.put(lambda state, steam: steam.update(organizationId='o1', collectionIds=['c1', 'new']))
        self.unlock()
        self.open_window()
        self.loaded()
        steam = next(i for i in self.c.items if i.id == 'l1')
        dialog = CollectionsDialog(self.c, steam, moving=False, parent=self.window)
        self.assertEqual(dialog.chosen(), ('o1', ['c1', 'new']))
        self.c.organizations = {'other': 'Another'}            # its own not listed either
        dialog = CollectionsDialog(self.c, steam, moving=False, parent=self.window)
        self.assertEqual(dialog.chosen(), ('o1', ['c1', 'new']))

    def test_editing_opens_without_the_lists_that_failed(self):
        self.put(lambda state, steam: steam.update(folderId='f1'))
        self.unlock()
        with self.refusing('folders'), self.refusing('collections'):
            self.open_window()
            spin(lambda: not self.c._extras_loading)
            self.wait(0.1)
            self.assertIn('Folders not loaded', filter_rows(self.window.filters))
            self.act('edit')
            self.assertEqual(self.editor()._collect()['folderId'], 'f1')
            self.discard()
            self.act('clone')
            editor = self.editor()
            self.assertIsNone(editor.owner, 'no organization choice')
            self.assertEqual(editor._collect()['folderId'], 'f1')
            self.discard()
            self.window.new_item(items.LOGIN, 'New')
            self.assertIsNone(self.editor().owner)
            self.discard()
            self.act('move')
            spin(lambda: 'Could not load your organizations' in self.c.toasts.titles())
            self.assertFalse(self.window.findChildren(CollectionsDialog))

    def test_names_arriving_leave_a_shown_password_shown(self):
        self.put(lambda state, steam: steam.update(folderId='f1'))
        self.unlock()
        os.environ['KEYTAP_FAKE_DELAY'] = '0.3'
        self.open_window()
        self.window.list.setCurrentRow(self.names().index('Steam'))
        page = self.window.details.widget()
        secret = next(f for f in page.findChildren(_Field) if f._secret)
        secret.toggle()
        os.environ['KEYTAP_FAKE_DELAY'] = '0'
        self.loaded()
        self.assertIs(self.window.details.widget(), page, 'not redrawn')
        self.assertTrue(secret._shown)
        self.assertIn(self.c.folders['f1'], self.window.details._where.text())

    def test_move_is_offered_as_the_menu_opens(self):
        self.unlock()
        self.open_window()
        self.loaded()
        self.window.list.setCurrentRow(self.names().index('Steam'))
        menu = next(m for m in self.window.details.widget().findChildren(QMenu)
                    if any(a.text().startswith('Move') for a in m.actions()))
        move = next(a for a in menu.actions() if a.text().startswith('Move'))
        for organizations, offered in (({}, False), ({'o1': 'Family'}, True)):
            self.c.organizations = organizations
            menu.aboutToShow.emit()
            self.assertEqual(move.isVisible(), offered)

    def test_a_waiting_edit_does_not_open_on_a_trashed_item(self):
        self.unlock()
        held, folders = threading.Event(), self.c.vault.folders
        self.addCleanup(held.set)

        def late():              # the folders still on their way when the item has gone
            held.wait(20)
            return folders()
        with mock.patch.object(self.c.vault, 'folders', late):
            self.open_window()
            self.act('edit')
            said = []
            self.c.delete_item(next(i for i in self.c.items if i.id == 'l1'), False, lambda *a: said.append(a))
            spin(lambda: said)
            held.set()
            self.loaded()
        self.assertFalse(self.window.findChildren(ItemEditor))

    def test_a_delete_while_the_trash_loads_is_not_lost(self):
        self.unlock()
        os.environ['KEYTAP_FAKE_DELAY'] = '0.3'
        self.open_window()
        gone = next(i for i in self.c.items if i.id == 'l1')
        said = []
        self.c.delete_item(gone, False, lambda *a: said.append(a))
        spin(lambda: said)
        os.environ['KEYTAP_FAKE_DELAY'] = '0'
        self.loaded()
        self.assertIn('l1', [i.id for i in self.c.trash])

    # ------------------------------------------------------------------ games

    def test_the_timed_sync_waits_out_a_game(self):
        self.unlock()
        self.forget_log()
        with mock.patch.object(keytap_app, 'GAME_SYNC_AFTER', 100):
            with mock.patch.object(keytap_app.theme, 'quiet_now', lambda: True):
                self.c._timed_sync()
                self.wait()
                self.assertEqual(self.ran(), [])
            with mock.patch.object(keytap_app.theme, 'quiet_now', lambda: False):
                self.c._game_changed(False)
                spin(lambda: ITEMS in self.ran())
                self.wait()
        self.assertEqual(self.ran(), ['sync', ITEMS])

    def test_a_sync_by_hand_runs_during_a_game_and_settles_the_one_held(self):
        self.unlock()
        self.forget_log()
        with mock.patch.object(keytap_app.theme, 'quiet_now', lambda: True):
            self.c._timed_sync()
            self.c.sync()
            spin(lambda: ITEMS in self.ran())
            self.wait()
        self.c._sync_held_back()
        self.wait()
        self.assertEqual(self.ran(), ['sync', ITEMS])


if __name__ == '__main__':
    unittest.main(verbosity=2)
