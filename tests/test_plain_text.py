r"""Text from outside Keytap - a window's title, a login's name, an error - is shown as it is,
never read as markup.

    %LOCALAPPDATA%\KeytapBuild\venv\Scripts\python.exe tests\test_plain_text.py

The cards are made but never shown.
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'app'))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

app = QApplication.instance() or QApplication([])

from keytap import matching  # noqa: E402
from keytap.ui.suitetoast import Question  # noqa: E402
from keytap.ui import dialogs, theme  # noqa: E402
from keytap.ui.picker import Picker  # noqa: E402
from keytap.ui.unlock import UnlockCard  # noqa: E402
from keytap.ui.vault_window import VaultWindow, sample_controller  # noqa: E402
from keytap.vault import Login, Status  # noqa: E402
from keytap.win32 import WindowInfo  # noqa: E402

TITLE = '<b>Sign in</b> <i>here</i>'


class PlainTextTests(unittest.TestCase):
    def literal(self, widget) -> None:
        """The title is on one of widget's labels, and every label holding it is plain."""
        holding = [label for label in widget.findChildren(QLabel) if TITLE in label.text()]
        self.assertTrue(holding, 'the title is shown')
        self.assertEqual({label.textFormat() for label in holding}, {Qt.PlainText})

    def test_the_unlock_card(self):
        self.literal(UnlockCard('Unlock Keytap', f'to fill “{TITLE}”'))
        self.literal(UnlockCard('Verify your identity', f'“{TITLE}” asks for your master password'))

    def test_the_picker(self):
        where = matching.describe(WindowInfo(1, TITLE, 'X', 1, ''))
        self.assertIn(TITLE, where)
        picker = Picker([Login('1', TITLE, 'me', 'x')], [], where)
        self.literal(picker)
        picker.search.setText(f'{TITLE} nothing')       # "Nothing in your vault matches ..."
        self.assertIn(TITLE, picker.empty.text())
        self.assertEqual(picker.empty.textFormat(), Qt.PlainText)

    def test_an_item_in_the_vault_window(self):
        login = Login('1', TITLE, TITLE, 'x', uris=('https://example.com',), fields=((TITLE, TITLE),))
        window = VaultWindow(sample_controller([login]))
        self.literal(window)

    def test_the_account_in_settings(self):
        controller = mock.MagicMock()
        controller.status = Status('locked', TITLE, '')
        controller.hotkey_problems, controller.cli_version, controller.hello_supported = {}, '', False
        controller.hello_on.return_value = False
        controller.settings.hotkeys = {'type': 'Ctrl+Alt+A', 'pick': 'Ctrl+Alt+Shift+A'}
        controller.settings.links, controller.settings.inline_muted = {}, []
        controller.settings.sequence, controller.settings.key_delay = '{PASSWORD}', 10
        controller.settings.idle_minutes = 30
        for flag in ('compat_typing', 'inline', 'lock_with_windows', 'tray_shown'):
            setattr(controller.settings, flag, False)
        with mock.patch.object(dialogs.background, 'run'), \
                mock.patch.object(dialogs.win32, 'starts_with_windows', return_value=False):
            window = VaultWindow(sample_controller([]))         # Settings is a page of it
            self.addCleanup(window.deleteLater)
            self.literal(dialogs.SettingsDialog(controller, window))

    def test_labels_are_plain_unless_asked(self):
        self.assertEqual(theme.Label(TITLE).textFormat(), Qt.PlainText)
        late = theme.Label()
        late.setText(TITLE)
        self.assertEqual(late.textFormat(), Qt.PlainText)
        self.assertEqual(theme.Label(TITLE, rich=True).textFormat(), Qt.RichText)

    def test_tooltips_and_message_boxes(self):
        self.assertEqual(theme.plain_tip('https://example.com/a?b=1'), 'https://example.com/a?b=1')
        tip = theme.plain_tip(TITLE)
        self.assertNotIn('<b>', tip)
        self.assertIn('&lt;b&gt;', tip)
        box = Question(None, f'Delete “{TITLE}”?', f'“{TITLE}” cannot be restored.', ['Cancel', 'Delete'])
        self.addCleanup(box.deleteLater)
        shown = [line for line in box.findChildren(QLabel) if TITLE in line.text()]
        self.assertEqual(len(shown), 2, 'the title and the words under it')
        for line in shown:
            self.assertEqual(line.textFormat(), Qt.PlainText)


if __name__ == '__main__':
    unittest.main(verbosity=2)
