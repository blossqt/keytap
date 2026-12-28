"""Keytap's ordinary windows: signing in to Bitwarden and how it works - and settings, a page of
the vault window."""

from __future__ import annotations

import html

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QKeySequenceEdit, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton, QSpinBox,
                               QVBoxLayout)

from .. import __version__, background, hotkeys, matching, sequence, win32
from ..settings import IDLE_CHOICES
from ..vault import SERVERS, Bitwarden, Status
from . import icons, suitesettings, theme
from .suitesettings import SMALL, form, framed, group, label, note, section, switch


def _note(text: str) -> QLabel:
    label = theme.Label(text)
    label.setWordWrap(True)
    label.setEnabled(False)
    return label


def _plain(text: str, *args, **kwargs) -> QLabel:
    """A settings line (suitesettings.label) holding words from outside: never read as markup."""
    line = label('', *args, **kwargs)
    line.setTextFormat(Qt.PlainText)
    line.setText(text)
    return line


def bring_up(dialog: QDialog) -> None:
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    win32.set_foreground(int(dialog.winId()))


# --------------------------------------------------------------------------- signing in


class SignInDialog(QDialog):
    """Signing in happens in a console running Bitwarden's own `bw login`.

    That way every kind of two-step login, new-device code and password
    prompt works exactly as Bitwarden made it, and Keytap never handles the
    sign-in itself. Afterwards the vault is locked, ready to unlock in Keytap.
    """
    signed_in = Signal(object)    # Status

    def __init__(self, vault: Bitwarden, status: Status, parent=None):
        super().__init__(parent)
        theme.frost(self)
        self.vault = vault
        self._console = None
        self.setWindowTitle('Sign in to Bitwarden')
        self.setWindowIcon(icons.app_icon())
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)

        top = QHBoxLayout()
        logo = theme.Label()
        logo.setPixmap(icons.render_app_icon(48))
        top.addWidget(logo, 0, Qt.AlignTop)
        top.addWidget(suitesettings.titled('Sign in to Bitwarden', ''), 1)
        layout.addLayout(top)
        layout.addSpacing(4)

        form = QFormLayout()
        self.server = QComboBox()
        for key, (_, label) in SERVERS.items():
            self.server.addItem(label, key)
        self.server.addItem('Self-hosted', 'self')
        self.url = QLineEdit()
        self.url.setPlaceholderText('https://bitwarden.example.com')
        current = (status.server or '').rstrip('/')
        if current and current not in ('https://bitwarden.com', 'https://vault.bitwarden.com'):
            if current == SERVERS['eu'][0]:
                self.server.setCurrentIndex(1)
            else:
                self.server.setCurrentIndex(2)
                self.url.setText(current)
        self.server.currentIndexChanged.connect(self._server_changed)
        form.addRow('Server', self.server)
        form.addRow('', self.url)
        layout.addLayout(form)
        self._server_changed()

        layout.addWidget(_note(
            'A Bitwarden window opens for your email, master password and any two-step login '
            'code. When it says you are logged in, close it and unlock Keytap.'))
        self.state = theme.Label()
        self.state.setWordWrap(True)
        layout.addWidget(self.state)

        other = theme.Label('<a href="#">Use an API key or single sign-on instead</a>', rich=True)
        other.linkActivated.connect(self._tool_console)
        layout.addWidget(other)

        buttons = QDialogButtonBox()
        self.go = buttons.addButton('Sign in…', QDialogButtonBox.ActionRole)
        self.go.setDefault(True)
        self.check = buttons.addButton('Continue', QDialogButtonBox.ActionRole)
        self.check.hide()
        close = buttons.addButton(QDialogButtonBox.Cancel)
        self.go.clicked.connect(self._start)
        self.check.clicked.connect(self._check)
        close.clicked.connect(self.reject)
        layout.addWidget(buttons)

        self._watch = QTimer(self, interval=700)
        self._watch.timeout.connect(self._watch_console)

    def _server_changed(self) -> None:
        self.url.setVisible(self.server.currentData() == 'self')

    def _server_url(self) -> str:
        key = self.server.currentData()
        if key == 'self':
            return self.url.text().strip()
        return SERVERS[key][0]

    def _start(self) -> None:
        url = self._server_url()
        if not url:
            self.url.setFocus()
            return
        self.go.setEnabled(False)
        self.state.setText('Setting up…')
        background.run(lambda: self.vault.set_server('' if url == SERVERS['us'][0] else url), self._ready)

    def _ready(self, _, error) -> None:
        if error:
            self.go.setEnabled(True)
            self.state.setText(f'Could not use that server: {error}')
            return
        line, env = self.vault.sign_in_command()
        self._console = win32.open_console(line, env)
        self.state.setText('Finish signing in in the Bitwarden window.')
        self.check.show()
        self._watch.start()

    def _tool_console(self) -> None:
        line, env = self.vault.tool_console_command()
        self._console = win32.open_console(line, env)
        self.state.setText('Sign in in the Bitwarden window, then close it.')
        self.check.show()
        self._watch.start()

    def _watch_console(self) -> None:
        if self._console is not None and self._console.poll() is not None:
            self._console = None
            self._watch.stop()
            self._check()

    def _check(self) -> None:
        self.check.setEnabled(False)
        background.run(self.vault.status, self._checked)

    def _checked(self, status, error) -> None:
        self.check.setEnabled(True)
        self.go.setEnabled(True)
        if error or status is None or status.state == 'unauthenticated':
            self.state.setText('Not signed in yet.' if not error else f'Could not ask Bitwarden: {error}')
            return
        self.signed_in.emit(status)
        self.accept()


# --------------------------------------------------------------------------- settings


class SettingsDialog(QDialog):
    PAGES = [('gear', 'General'), ('keyboard', 'Typing'), ('grid', 'Programs'), ('lock', 'Locking'),
             ('key', 'Passkeys')]
    STATES = {'missing': "Bitwarden's command-line tool is missing", 'checking': 'Starting…',
              'unauthenticated': 'Not signed in to Bitwarden', 'locked': 'Locked', 'unlocked': 'Unlocked'}

    def __init__(self, controller, parent):
        super().__init__(parent)
        # A page of the vault window, not a window of its own: its glass and flower show behind.
        self.setWindowFlags(Qt.Widget)
        self.controller = controller
        self.settings = controller.settings
        frame = suitesettings.SettingsFrame(self, icons.render_app_icon(28))
        self.setMinimumSize(0, 0)               # the vault window's smallest size is smaller
        self.layout().setContentsMargins(12, 12, 12, 12)     # as the vault's panes
        # The window under it paints the ground already: painted again, it showed twice on glass.
        theme.restyle(self, lambda: suitesettings.style() + 'QWidget#settings { background: transparent; }')
        self.setFocusProxy(frame.nav)
        self.pages = frame.pages
        pages = iter(self.PAGES)

        # ---------------------------------------------------------------- general
        layout = frame.add(*next(pages))
        status = controller.status
        box_frame, box = section(self.STATES.get(status.state, status.state))
        self._state = box_frame.findChild(QLabel, 'section_title')
        row = QHBoxLayout()
        row.setSpacing(8)
        self._lock = self._sync = None
        if status.state in ('locked', 'unlocked'):
            self._lock = QPushButton('Lock now' if controller.unlocked else 'Unlock…')
            self._lock.clicked.connect(self._lock_or_unlock)
            row.addWidget(self._lock)
            self._sync = QPushButton('Sync now')
            self._sync.setEnabled(controller.unlocked)
            self._sync.clicked.connect(lambda: controller.sync())
            row.addWidget(self._sync)
        welcome = QPushButton('How it works')
        welcome.clicked.connect(lambda: controller.show_welcome())
        row.addWidget(welcome)
        row.addStretch(1)
        quit_button = QPushButton('Quit Keytap')
        quit_button.clicked.connect(lambda: (self.reject(), controller.quit()))
        row.addWidget(quit_button)
        box.addLayout(row)
        layout.addWidget(box_frame)

        box_frame, box = section('Bitwarden')
        row = QHBoxLayout()
        self._account = _plain('')
        row.addWidget(self._account, 1)
        self._sign = QPushButton()
        self._sign.clicked.connect(self._sign_in_or_out)
        row.addWidget(self._sign)
        self._show_account()
        box.addLayout(row)
        layout.addWidget(box_frame)

        box_frame, box = section('Starting and the tray')
        holder, self._startup = switch('Start Keytap when I sign in to Windows', '', win32.starts_with_windows())
        box.addWidget(holder)
        holder, self._tray = switch('Show Keytap in the tray',
                                    'When off, Keytap opens from Start or from Hanami.',
                                    self.settings.tray_shown)
        box.addWidget(holder)
        layout.addWidget(box_frame)
        layout.addStretch(1)

        # ---------------------------------------------------------------- typing
        layout = frame.add(*next(pages))
        box_frame, box = section('Hotkeys')
        rows = form()
        current = self.settings.hotkeys
        self._keys = {}
        for action, title in (('type', 'Type the login for this window'),
                              ('pick', 'Choose a login to type')):
            edit = QKeySequenceEdit(QKeySequence(current[action]))
            edit.setMaximumSequenceLength(1)
            edit.setClearButtonEnabled(True)
            self._keys[action] = edit
            rows.addRow(label(title), edit)
        box.addLayout(rows)
        problems = controller.hotkey_problems
        if problems:
            box.addWidget(_plain('\n'.join(problems.values()), SMALL, role='error', wrap=True))
        layout.addWidget(box_frame)

        box_frame, box = section('Auto-type sequence')
        rows = form()
        self._sequence = QLineEdit(self.settings.sequence)
        rows.addRow(label('Sequence'), self._sequence)
        box.addLayout(rows)
        sequence_note = note(
            '{USERNAME} {PASSWORD} {TOTP} {TAB} {ENTER} {DELAY 500} and more. To give a login its own '
            'sequence, add a custom field named <i>autotype</i>. To tie a login to a program, give it the '
            'URI <i>app://program.exe</i>, or <i>title://text</i> for a window title.')
        sequence_note.setTextFormat(Qt.RichText)
        box.addWidget(sequence_note)
        holder, self._compat = switch('Type as key presses, for games, remote desktops and virtual machines', '',
                                      self.settings.compat_typing)
        box.addWidget(holder)
        row = QHBoxLayout()
        row.addWidget(label('Pause between keys'))
        self._delay = QSpinBox()
        self._delay.setRange(0, 500)
        self._delay.setSuffix(' ms')
        self._delay.setValue(self.settings.key_delay)
        row.addWidget(self._delay)
        row.addStretch(1)
        box.addLayout(row)
        layout.addWidget(box_frame)
        layout.addStretch(1)

        # ---------------------------------------------------------------- pop-up and programs
        layout = frame.add(*next(pages))
        box_frame, box = section('Pop-up in login boxes')
        holder, self._inline = switch('List my logins when I click into a login box',
                                      'Not shown in browsers or in games that draw their own screens. The '
                                      'hotkey works in both.',
                                      self.settings.inline)
        box.addWidget(holder)
        # Named by its own title, so it needs no line saying what it lists; with nothing in it, it
        # isn't there at all (the picker's "Don't pop up in" is where programs join it).
        muted_group, muted_box = group('Not in these programs')
        self._muted = framed(QListWidget())
        self._muted.setMaximumHeight(80)
        for program in self.settings.inline_muted:
            self._muted.addItem(program)
        unmute = QPushButton('Pop up again')
        unmute.clicked.connect(lambda: [self._muted.takeItem(self._muted.row(i))
                                        for i in self._muted.selectedItems()])
        row = QHBoxLayout()
        row.addWidget(self._muted, 1)
        row.addWidget(unmute, 0, Qt.AlignTop)
        muted_box.addLayout(row)
        box.addWidget(muted_group)
        if not self._muted.count():                 # (disabled: nothing of it is saved)
            self._muted.setEnabled(False)
            muted_group.hide()
        layout.addWidget(box_frame)

        box_frame, box = section('Remembered programs')
        self._links = framed(QListWidget())
        self._links.setMaximumHeight(120)
        self._links.setSelectionMode(QListWidget.ExtendedSelection)
        for key, value in sorted(self.settings.links.items()):
            item = QListWidgetItem()
            item.setData(Qt.UserRole, (key, value))
            self._show_link(item)
            self._links.addItem(item)
        forget = QPushButton('Forget')
        forget.clicked.connect(lambda: [self._links.takeItem(self._links.row(i))
                                        for i in self._links.selectedItems()])
        whole_site = QPushButton('Any login for its website')
        whole_site.clicked.connect(self._links_to_sites)
        box.addWidget(self._links)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(forget)
        row.addWidget(whole_site)
        row.addStretch(1)
        box.addLayout(row)
        if not self._links.count():                 # (disabled: nothing of it is saved)
            self._links.setEnabled(False)
            for widget in (self._links, forget, whole_site):
                widget.hide()
            box.addWidget(note('None yet. Tick “Always use” in the picker to tie a login to a program.'))
        layout.addWidget(box_frame)
        layout.addStretch(1)

        # ---------------------------------------------------------------- locking
        layout = frame.add(*next(pages))
        box_frame, box = section('')
        holder, self._with_windows = switch('Lock when Windows locks or goes to sleep', '',
                                            self.settings.lock_with_windows)
        box.addWidget(holder)
        row = QHBoxLayout()
        row.addWidget(label('Lock after the PC is idle for'))
        self._idle = QComboBox()
        for minutes in IDLE_CHOICES:
            self._idle.addItem('Never' if not minutes else
                               f'{minutes // 60} hours' if minutes >= 120 else
                               '1 hour' if minutes == 60 else f'{minutes} minutes', minutes)
        self._idle.setCurrentIndex(IDLE_CHOICES.index(self.settings.idle_minutes))
        row.addWidget(self._idle)
        row.addStretch(1)
        box.addLayout(row)
        box.addWidget(note('Quitting Keytap also locks it.'))
        layout.addWidget(box_frame)

        box_frame, box = section('Windows Hello')
        row = QHBoxLayout()
        self._hello_state = label('')
        row.addWidget(self._hello_state, 1)
        self._hello = QPushButton()
        self._hello.clicked.connect(self._toggle_hello)
        row.addWidget(self._hello)
        box.addLayout(row)
        if not controller.hello_supported and not controller.hello_on():
            why = ('Windows Hello is not set up on this PC. Set up a PIN, fingerprint or face in Windows '
                   'Settings > Accounts > Sign-in options.')
        else:
            why = 'Unlock with your fingerprint, face or PIN instead of your master password.'
        box.addWidget(note(why))
        self._show_hello()
        layout.addWidget(box_frame)
        layout.addStretch(1)

        # ---------------------------------------------------------------- passkeys
        layout = frame.add(*next(pages), about=(
            'Websites and apps can sign in with the passkeys in your Bitwarden vault and save new ones to it. '
            "Choose Keytap in Windows' passkey window."))
        box_frame, box = section('')
        self._passkey_steps = label('Checking…')
        self._passkey_steps.setTextFormat(Qt.RichText)
        box.addWidget(self._passkey_steps)
        row = QHBoxLayout()
        row.setSpacing(8)
        self._passkey_setup = QPushButton('Set up passkeys…')
        self._passkey_setup.clicked.connect(lambda: (self.reject(), controller.set_up_passkeys()))
        self._passkey_windows = QPushButton('Open Windows passkey settings')
        self._passkey_windows.clicked.connect(controller.open_passkey_settings)
        self._passkey_off = QPushButton('Turn off passkeys')
        self._passkey_off.clicked.connect(self._turn_off_passkeys)
        for button in (self._passkey_setup, self._passkey_windows, self._passkey_off):
            button.hide()
            row.addWidget(button)
        row.addStretch(1)
        box.addLayout(row)
        box.addWidget(note('Setup requires administrator permission once, for Windows to trust Keytap\'s '
                           'certificate.'))
        layout.addWidget(box_frame)
        layout.addStretch(1)
        background.run(controller.passkey_status, self._show_passkeys)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setProperty('role', 'primary')
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        bottom = QHBoxLayout()
        self._versions = label('', 9, role='dim')
        self._versions.setTextFormat(Qt.PlainText)
        self._show_version(controller.cli_version)
        bottom.addWidget(self._versions)
        if not controller.cli_version and controller.vault.available:
            # Asked here, not at start-up: a bw launch, which Keytap's "Starting..." waited behind.
            background.run(controller.vault.version, self._version_known)
        bottom.addStretch(1)
        bottom.addWidget(buttons)
        frame.footer(bottom)

    def keyPressEvent(self, event):
        # Enter is OK, as in a window: Qt forgets a dialog's default button once it is a page.
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & ~Qt.KeypadModifier:
            self.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
        else:
            super().keyPressEvent(event)

    def _lock_or_unlock(self) -> None:
        window, controller = self.window(), self.controller
        self.reject()                           # back to the vault, or its lock screen
        if controller.unlocked:
            controller.lock()
        elif controller.card is not None:       # asked already, for something waiting on it
            controller.card.bring_back()
        elif controller.hello_on() and window.lock_page.button.isEnabled():     # not one under way
            controller.unlock_in(window.lock_page, None)    # that screen is the card: no other one

    def refresh(self) -> None:
        """What is shown of the vault, as it is now (locked meanwhile, say). Choices not saved yet stay."""
        state, unlocked = self.controller.status.state, self.controller.unlocked
        self._state.setText(self.STATES.get(state, state))
        if self._lock is not None:
            self._lock.setText('Lock now' if unlocked else 'Unlock…')
            self._lock.setEnabled(state in ('locked', 'unlocked'))
            self._sync.setEnabled(unlocked)
        for i in range(self._links.count()):
            self._show_link(self._links.item(i))
        self._show_account()
        self._show_hello()

    def _show_version(self, cli: str) -> None:
        self._versions.setText(f'Keytap {__version__}' + (f'  ·  Bitwarden CLI {cli}' if cli else ''))

    def _version_known(self, cli, _error) -> None:
        self.controller.cli_version = cli or ''
        try:
            self._show_version(self.controller.cli_version)
        except RuntimeError:            # Settings closed meanwhile
            pass

    def _show_passkeys(self, status, error) -> None:
        try:
            if error is not None or status is None:
                self._passkey_steps.setText(f'Could not check: {html.escape(str(error))}')
                return
            if status['why']:
                self._passkey_steps.setText(html.escape(status['why']))
                return
            steps = [('Windows trusts Keytap\'s certificate', status['trusted']),
                     ('Keytap\'s package is registered for this folder', status['registered']),
                     ('Keytap runs as its package', status['identity']),
                     ('Switched on in Windows\' passkey settings', status['state'] == 'enabled')]
            self._passkey_steps.setText('<br>'.join(
                f'{"✓" if done else "○"}&nbsp;&nbsp;{text}' for text, done in steps))
            ready = status['trusted'] and status['registered'] and status['identity']
            self._passkey_setup.setVisible(not ready)
            self._passkey_windows.setVisible(status['identity'] and status['state'] != 'enabled')
            self._passkey_off.setVisible(status['identity'] or status['registered'])
        except RuntimeError:            # the dialog closed first
            pass

    def _turn_off_passkeys(self) -> None:
        answer = QMessageBox.question(self, 'Keytap', 'Turn off passkeys? Your passkeys stay in your vault. '
                                      'Keytap restarts.')
        if answer == QMessageBox.Yes:
            self.reject()
            self.controller.turn_off_passkeys()

    def _show_hello(self, on: bool | None = None) -> None:
        controller = self.controller
        on = controller.hello_on() if on is None else on
        self._hello_state.setText('On' if on else 'Off')
        self._hello.setText('Turn off' if on else 'Turn on…')
        self._hello.setEnabled(on or (controller.hello_supported and controller.unlocked))
        self._hello.setToolTip('' if on or controller.unlocked else 'Unlock Keytap first')

    def _toggle_hello(self) -> None:
        if self.controller.hello_on():
            self.controller.turn_off_hello()
            self._show_hello(False)
        else:
            self.reject()                   # the master password is asked for on a card of its own
            self.controller.turn_on_hello()

    def _show_account(self) -> None:
        status = self.controller.status
        if status.state == 'unauthenticated':
            account = 'Not signed in'
        else:
            account = f'Signed in as {status.email or "?"}'
            if status.server:
                account += f' on {status.server}'
        self._account.setText(account)
        self._sign.setText('Sign in…' if status.state in ('unauthenticated', 'missing') else 'Sign out')

    def _sign_in_or_out(self) -> None:
        if self.controller.status.state in ('unauthenticated', 'missing'):
            self.reject()
            self.controller.show_sign_in()
        else:
            self._sign_out()

    def _sign_out(self) -> None:
        answer = QMessageBox.question(self, 'Keytap', 'Sign out of Bitwarden on this PC? '
                                      'You will need to sign in again to use Keytap.')
        if answer == QMessageBox.Yes:
            self.controller.sign_out()
            self.reject()

    def _show_link(self, item: QListWidgetItem) -> None:
        key, value = item.data(Qt.UserRole)
        program, _, title = key.partition('|')
        if title.startswith('site:'):         # a web page in the program, by its website
            where = f'{title[5:]} in {program}'
        else:
            where = f'{program}, “{title}”' if title else program
        item.setText(f'{where}  →  {self.controller.link_target(value)}')

    def _links_to_sites(self) -> None:
        """The chosen remembered programs: any login for the website of the login each was tied to."""
        items = self._links.selectedItems()
        if not items:
            QMessageBox.information(self, 'Keytap', 'Choose a remembered program in the list first.')
            return
        stuck = False
        for item in items:
            key, value = item.data(Qt.UserRole)
            if value.startswith(matching.SITE_LINK):
                continue
            site = self.controller.login_site(value)
            if site:
                item.setData(Qt.UserRole, (key, matching.SITE_LINK + site))
                self._show_link(item)
            else:
                stuck = True
        if stuck:
            QMessageBox.information(self, 'Keytap', 'Unlock Keytap first.' if not self.controller.unlocked else
                                    'That login has no website saved in Bitwarden. Add the website to it there, '
                                    'or choose another login in the picker.')

    def _save(self) -> None:
        keys = {}
        for action, edit in self._keys.items():
            text = edit.keySequence().toString(QKeySequence.PortableText)
            if text:
                try:
                    text = hotkeys.normalize(text)
                except hotkeys.HotkeyError as error:
                    theme.message_box(QMessageBox.Warning, f'{text}: {error}.', parent=self).exec()
                    return
            keys[action] = text
        if keys['type'] and keys['type'] == keys['pick']:
            QMessageBox.warning(self, 'Keytap', 'The two hotkeys must be different.')
            return
        problem = sequence.check(self._sequence.text())
        if problem:
            theme.message_box(QMessageBox.Warning, f'The typing sequence will not work: {problem}.', parent=self).exec()
            return
        self.settings.hotkeys = keys
        self.settings.sequence = self._sequence.text()
        self.settings.compat_typing = self._compat.isChecked()
        self.settings.key_delay = self._delay.value()
        self.settings.lock_with_windows = self._with_windows.isChecked()
        self.settings.idle_minutes = self._idle.currentData()
        self.settings.inline = self._inline.isChecked()
        if self._muted.isEnabled():
            self.settings.inline_muted = [self._muted.item(i).text() for i in range(self._muted.count())]
        if self._links.isEnabled():
            self.settings.links = dict(self._links.item(i).data(Qt.UserRole) for i in range(self._links.count()))
        if self._startup.isChecked() != win32.starts_with_windows():
            win32.set_start_with_windows(self._startup.isChecked())
        if self._tray.isChecked() != self.settings.tray_shown:
            self.controller.set_tray_shown(self._tray.isChecked())
        self.accept()


# --------------------------------------------------------------------------- how it works


class WelcomeDialog(QDialog):
    sign_in = Signal()

    def __init__(self, hotkeys_now: dict[str, str], signed_in: bool, parent=None, *, first: bool = False):
        """first: shown by itself the first time Keytap runs, when starting with Windows is suggested."""
        super().__init__(parent)
        theme.frost(self)
        self.setWindowTitle('Keytap')
        self.setWindowIcon(icons.app_icon())
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        logo = theme.Label()
        logo.setPixmap(icons.render_app_icon(48))
        top.addWidget(logo, 0, Qt.AlignTop)
        top.addWidget(suitesettings.titled('Keytap is running', 'It runs in the tray.'), 1)
        layout.addLayout(top)
        layout.addSpacing(16)
        type_key = hotkeys_now.get('type') or 'its hotkey'
        pick_key = hotkeys_now.get('pick') or 'the other hotkey'
        steps = [
            '<b>1.</b> Click into the username box of any program.',
            f'<b>2.</b> Press <b>{html.escape(type_key)}</b>. Keytap types the login for that program and '
            'presses Enter, or asks which login to use.',
            f'<b>3.</b> In the list, tick <i>Always use</i> and it will not ask again for that '
            f'program. <b>{html.escape(pick_key)}</b> always lets you choose.',
            '<b>Or click into a login box.</b> Most programs show your logins under it.',
        ]
        text = theme.Label('<br><br>'.join(steps), rich=True)
        text.setWordWrap(True)
        layout.addWidget(text)
        self.startup = QCheckBox('Start Keytap when I sign in to Windows')
        self.startup.setChecked(first or win32.starts_with_windows())
        layout.addWidget(self.startup)
        buttons = QDialogButtonBox()
        if signed_in:
            ok = buttons.addButton('OK', QDialogButtonBox.AcceptRole)
        else:
            ok = buttons.addButton('Sign in to Bitwarden…', QDialogButtonBox.AcceptRole)
            later = buttons.addButton('Later', QDialogButtonBox.RejectRole)
            later.clicked.connect(self.reject)
            ok.clicked.connect(self.sign_in.emit)
        ok.setDefault(True)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)
        self.accepted.connect(self._apply)      # closed any other way, nothing changes

    def _apply(self) -> None:
        if self.startup.isChecked() != win32.starts_with_windows():
            win32.set_start_with_windows(self.startup.isChecked())
