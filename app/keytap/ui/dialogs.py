"""Keytap's ordinary windows: signing in to Bitwarden and how it works - and settings, a page of
the vault window."""

from __future__ import annotations

import html

from PySide6.QtCore import QSettings, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QAbstractButton, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout,
                               QHBoxLayout, QKeySequenceEdit, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QSpinBox,
                               QVBoxLayout)

from .. import __version__, background, hotkeys, matching, sequence, win32
from ..settings import DEFAULT_SEQUENCE, IDLE_CHOICES
from ..vault import SERVERS, Bitwarden, Status
from . import icons, suitesettings, theme
from .suitesettings import SMALL, form, framed, group, label, note, section, switch
from .suitetoast import ask, tell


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
        self.setProperty('stays_on_lock', True)     # holds nothing of the vault
        self.vault = vault
        self._console = None
        self.setWindowTitle('Sign in to Bitwarden')
        self.setWindowIcon(icons.app_icon())
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)

        top = QHBoxLayout()
        logo = theme.Label()
        logo.setPixmap(icons.logo(48))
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


class _HotkeyBox(QKeySequenceEdit):
    """Records a hotkey. Esc and Enter on their own are not recorded: Esc leaves Settings, Enter
    is done with the box."""
    leave = Signal()
    keyboard = Signal()         # it may have got or lost the keyboard

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.keyboard.emit()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.keyboard.emit()

    def showEvent(self, event):
        super().showEvent(event)
        self.keyboard.emit()

    def hideEvent(self, event):         # hidden, or minimised with its window
        super().hideEvent(event)
        self.keyboard.emit()

    def keyPressEvent(self, event):
        plain = not event.modifiers() & ~Qt.KeypadModifier
        if plain and event.key() == Qt.Key_Escape:
            self.leave.emit()
        elif plain and event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.editingFinished.emit()
        else:
            super().keyPressEvent(event)


def _problem_line() -> QLabel:
    """Why what is in a box was not saved, under it. Hidden while there is nothing to say."""
    line = _plain('', SMALL, role='error', wrap=True)
    line.hide()
    return line


def _say(line: QLabel, text: str) -> None:
    line.setText(text)
    line.setVisible(bool(text))


class SettingsDialog(QDialog):
    """Settings, saved as they are changed: switches and choices at once, boxes when they are left
    or on Enter, and whatever is still being typed on leaving."""
    changed = Signal(str)       # what was just saved: 'hotkeys', 'inline', 'tray', ...
    recording_changed = Signal()    # a hotkey box may have got or lost the keyboard

    PAGES = [('gear', 'General'), ('keyboard', 'Typing'), ('grid', 'Programs'), ('lock', 'Locking'),
             ('key', 'Passkeys'), ('globe', 'Away Mode')]
    STATES = {'missing': "Bitwarden's command-line tool is missing", 'checking': 'Starting…',
              'unauthenticated': 'Not signed in to Bitwarden', 'locked': 'Locked', 'unlocked': 'Unlocked'}

    def __init__(self, controller, parent):
        super().__init__(parent)
        # A page of the vault window, not a window of its own: its glass and flower show behind.
        self.setWindowFlags(Qt.Widget)
        self.controller = controller
        self.settings = controller.settings
        self.leaving = False            # done() has begun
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
        self._startup.toggled.connect(self._save_startup)
        box.addWidget(holder)
        self._startup_problem = _problem_line()
        box.addWidget(self._startup_problem)
        holder, self._tray = switch('Show Keytap in the tray',
                                    'When off, Keytap opens from Start or from Hanami.',
                                    self.settings.tray_shown)
        self._tray.toggled.connect(self._save_tray)
        box.addWidget(holder)
        layout.addWidget(box_frame)
        layout.addStretch(1)

        # ---------------------------------------------------------------- typing
        layout = frame.add(*next(pages))
        box_frame, box = section('Hotkeys')
        rows = form()
        current = self.settings.hotkeys
        self._keys, self._key_lines = {}, {}
        self._seen = {}             # what each hotkey box held when it was last dealt with
        self._waiting = set()       # boxes not saved for holding the other one's keys
        for action, title in (('type', 'Type the login for this window'),
                              ('pick', 'Choose a login to type')):
            edit = _HotkeyBox(self._sequence_of(current[action]))
            edit.setMaximumSequenceLength(1)
            edit.setClearButtonEnabled(True)
            self._seen[action] = edit.keySequence().toString(QKeySequence.PortableText)
            edit.keySequenceChanged.connect(lambda keys, a=action: self._hotkey_box_changed(a, keys))
            edit.editingFinished.connect(lambda a=action: self._save_hotkey(a))
            # The clear button says nothing through editingFinished.
            edit.findChild(QAbstractButton).clicked.connect(lambda _=False, a=action: self._clear_hotkey(a))
            edit.leave.connect(self.reject)
            edit.keyboard.connect(self._keyboard_moved)
            self._keys[action] = edit
            rows.addRow(label(title), edit)
            self._key_lines[action] = _problem_line()
            rows.addRow(self._key_lines[action])
        box.addLayout(rows)
        # Another program's hotkey never reaches the box, so Keytap cannot know it was pressed.
        self._silent_hint = note('Nothing happens when you press it? Another program may be using that hotkey.')
        keep = self._silent_hint.sizePolicy()
        keep.setRetainSizeWhenHidden(True)          # its room is always there: nothing below moves
        self._silent_hint.setSizePolicy(keep)
        self._silent_hint.hide()
        box.addWidget(self._silent_hint)
        self._hotkey_problems = _problem_line()       # what Windows would not register
        box.addWidget(self._hotkey_problems)
        self.show_hotkey_problems()
        layout.addWidget(box_frame)

        box_frame, box = section('Auto-type sequence')
        rows = form()
        self._sequence = QLineEdit(self.settings.sequence)
        self._sequence.editingFinished.connect(self._save_sequence)
        rows.addRow(label('Sequence'), self._sequence)
        self._sequence_problem = _problem_line()
        rows.addRow(self._sequence_problem)
        box.addLayout(rows)
        sequence_note = note(
            '{USERNAME} {PASSWORD} {TOTP} {TAB} {ENTER} {DELAY 500} and more. To give a login its own '
            'sequence, add a custom field named <i>autotype</i>. To tie a login to a program, give it the '
            'URI <i>app://program.exe</i>, or <i>title://text</i> for a window title.')
        sequence_note.setTextFormat(Qt.RichText)
        box.addWidget(sequence_note)
        holder, self._compat = switch('Type as key presses, for games, remote desktops and virtual machines', '',
                                      self.settings.compat_typing)
        self._compat.toggled.connect(lambda on: self._save('compat_typing', on, 'compat'))
        box.addWidget(holder)
        row = QHBoxLayout()
        row.addWidget(label('Pause between keys'))
        self._delay = QSpinBox()
        self._delay.setRange(0, 500)
        self._delay.setSuffix(' ms')
        self._delay.setValue(self.settings.key_delay)
        self._delay.setKeyboardTracking(False)        # typed: saved on Enter or leaving, not by the digit
        self._delay.valueChanged.connect(lambda value: self._save('key_delay', value, 'delay'))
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
        self._inline.toggled.connect(lambda on: self._save('inline', on, 'inline'))
        box.addWidget(holder)
        # Named by its own title, so it needs no line saying what it lists; with nothing in it, it
        # isn't there at all (the picker's "Don't pop up in" is where programs join it).
        muted_group, muted_box = group('Not in these programs')
        self._muted = framed(QListWidget())
        self._muted.setMaximumHeight(80)
        self._muted.addItems(self.settings.inline_muted)
        unmute = QPushButton('Pop up again')
        unmute.clicked.connect(self._unmute)
        row = QHBoxLayout()
        row.addWidget(self._muted, 1)
        row.addWidget(unmute, 0, Qt.AlignTop)
        muted_box.addLayout(row)
        box.addWidget(muted_group)
        self._muted_group = muted_group
        muted_group.setVisible(bool(self._muted.count()))
        layout.addWidget(box_frame)

        box_frame, box = section('Remembered programs')
        self._links = framed(QListWidget())
        self._links.setMaximumHeight(120)
        self._links.setSelectionMode(QListWidget.ExtendedSelection)
        self._fill_links()
        forget = QPushButton('Forget')
        forget.clicked.connect(self._forget_links)
        whole_site = QPushButton('Any login for its website')
        whole_site.clicked.connect(self._whole_site)
        box.addWidget(self._links)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(forget)
        row.addWidget(whole_site)
        row.addStretch(1)
        box.addLayout(row)
        self._link_parts = (self._links, forget, whole_site)
        self._no_links = note('None yet. Tick “Always use” in the picker to tie a login to a program.')
        box.addWidget(self._no_links)
        self._show_empty_links()
        layout.addWidget(box_frame)
        layout.addStretch(1)

        # ---------------------------------------------------------------- locking
        layout = frame.add(*next(pages))
        box_frame, box = section('')
        holder, self._with_windows = switch('Lock when Windows locks or goes to sleep', '',
                                            self.settings.lock_with_windows)
        self._with_windows.toggled.connect(lambda on: self._save('lock_with_windows', on, 'lock'))
        box.addWidget(holder)
        row = QHBoxLayout()
        row.addWidget(label('Lock after the PC is idle for'))
        self._idle = QComboBox()
        for minutes in IDLE_CHOICES:
            self._idle.addItem('Never' if not minutes else
                               f'{minutes // 60} hours' if minutes >= 120 else
                               '1 hour' if minutes == 60 else f'{minutes} minutes', minutes)
        self._idle.setCurrentIndex(IDLE_CHOICES.index(self.settings.idle_minutes))
        self._idle.currentIndexChanged.connect(
            lambda _: self._save('idle_minutes', self._idle.currentData(), 'idle'))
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

        from .away import AwayPage, service
        layout = frame.add(*next(pages))
        layout.addWidget(AwayPage(service(controller)))
        layout.addStretch(1)

        bottom = QHBoxLayout()
        bottom.setSpacing(12)
        bottom.addStrut(34)                     # a button's height: the version keeps its place
        self._versions = label('', 9, role='dim')
        self._versions.setTextFormat(Qt.PlainText)
        self._show_version(controller.cli_version)
        bottom.addWidget(self._versions)
        if not controller.cli_version and controller.vault.available:
            # Asked here, not at start-up: a bw launch, which Keytap's "Starting..." waited behind.
            background.run(controller.vault.version, self._version_known)
        self._save_problem = _problem_line()
        bottom.addWidget(self._save_problem, 1)
        bottom.addStretch(1)
        frame.footer(bottom)

    # ------------------------------------------------------------------ hotkey boxes

    def recording(self) -> bool:
        """Whether a hotkey box has the keyboard."""
        box = QApplication.focusWidget()
        return (box in self._keys.values() and box.isVisible() and box.window().isActiveWindow()
                and not box.window().isMinimized())

    def stop_recording(self) -> None:
        """Take the keyboard from a hotkey box, also from one that would get it back later."""
        if self.window().focusWidget() in self._keys.values():
            self.setFocus()

    def _keyboard_moved(self) -> None:
        self._silent_hint.setVisible(self.recording())
        self.recording_changed.emit()

    def keyPressEvent(self, event):
        # Enter saves the box it is pressed in (the box does that), and never closes Settings.
        if event.key() not in (Qt.Key_Return, Qt.Key_Enter):
            super().keyPressEvent(event)

    def done(self, result: int) -> None:
        """Leaving, by Back, Esc, closing the window or quitting: what is being typed is saved."""
        self.leaving = True
        self.commit()
        super().done(result)

    def commit(self) -> None:
        for action in self._keys:
            if action in self._waiting:
                self._seen.pop(action, None)        # the other one may have changed since
            self._save_hotkey(action)
        self._save_sequence()
        self._delay.interpretText()

    # ------------------------------------------------------------------ saving

    def _save(self, name: str, value, what: str) -> None:
        """One setting, if it is not that already."""
        if getattr(self.settings, name) != value and self._write(name, value):
            self.changed.emit(what)

    def _write(self, name: str, value) -> bool:
        """Save one setting. If it does not reach the disk, the old one is put back, on the page
        too, and the page says so."""
        old = getattr(self.settings, name)
        setattr(self.settings, name, value)
        if self._on_disk(name, old):
            _say(self._save_problem, '')
            return True
        setattr(self.settings, name, old)
        self._reload(name)
        _say(self._save_problem, 'Could not save, so that was not changed.')
        return False

    def _on_disk(self, name: str, old) -> bool:
        store = getattr(self.settings, '_store', None)
        if not isinstance(store, QSettings):
            return True
        store.sync()
        # A QSettings keeps its first error for good: a new one on the same store says how it is now.
        probe = QSettings(store.fileName(), store.format())
        probe.sync()
        # The registry is written at once, past any sync: what did not take reads as before.
        return probe.status() == QSettings.NoError and getattr(self.settings, name) != old

    def _reload(self, name: str) -> None:
        """The control of a setting, as the setting is."""
        value = getattr(self.settings, name)
        if name == 'hotkeys':
            for action, edit in self._keys.items():
                with QSignalBlocker(edit):
                    edit.setKeySequence(self._sequence_of(value[action]))
                self._seen[action] = edit.keySequence().toString(QKeySequence.PortableText)
                _say(self._key_lines[action], '')
            self._waiting.clear()
        elif name == 'sequence':
            self._sequence.setText(value)
        elif name == 'key_delay':
            with QSignalBlocker(self._delay):
                self._delay.setValue(value)
        elif name == 'idle_minutes':
            with QSignalBlocker(self._idle):
                self._idle.setCurrentIndex(IDLE_CHOICES.index(value))
        elif name == 'links':
            self._fill_links()
            self._show_empty_links()
        elif name == 'inline_muted':
            self._muted.clear()
            self._muted.addItems(value)
            self._muted_group.setVisible(bool(value))
        else:
            box = {'compat_typing': self._compat, 'inline': self._inline, 'tray_shown': self._tray,
                   'lock_with_windows': self._with_windows}[name]
            self._set_switch(box, value)

    @staticmethod
    def _set_switch(box: QCheckBox, on: bool) -> None:
        with QSignalBlocker(box):
            box.setChecked(on)
        box.update()

    def _fill_links(self) -> None:
        self._links.clear()
        for key, value in sorted(self.settings.links.items()):
            item = QListWidgetItem()
            item.setData(Qt.UserRole, (key, value))
            self._show_link(item)
            self._links.addItem(item)

    @staticmethod
    def _sequence_of(hotkey: str) -> QKeySequence:
        return QKeySequence(hotkey.replace('Win+', 'Meta+'))        # Qt's name for the Windows key

    def show_hotkey_problems(self) -> None:
        _say(self._hotkey_problems, '\n'.join(self.controller.hotkey_problems.values()))

    def _hotkey_box_changed(self, action: str, keys: QKeySequence) -> None:
        if keys.isEmpty():          # recording again: the same keys are to be tried again
            self._seen.pop(action, None)

    def _clear_hotkey(self, action: str) -> None:
        self._keys[action].clear()
        self._save_hotkey(action, cleared=True)

    def _pending(self, action: str) -> str:
        """The hotkey a box is about to be: what it holds if that still waits to be saved, else
        the saved one."""
        text = self._keys[action].keySequence().toString(QKeySequence.PortableText)
        if text and (action in self._waiting or text != self._seen.get(action)):
            try:
                return hotkeys.normalize(text)
            except hotkeys.HotkeyError:
                pass
        return self.settings.hotkeys.get(action, '')

    def _save_hotkey(self, action: str, cleared: bool = False) -> None:
        edit, line = self._keys[action], self._key_lines[action]
        text = edit.keySequence().toString(QKeySequence.PortableText)
        # Qt says a recording is finished again when the box is left: nothing new, nothing to do.
        if not cleared and text == self._seen.get(action):
            return
        self._waiting.discard(action)
        keys = self.settings.hotkeys
        saved = keys.get(action, '')
        if not text and not cleared:
            # Only Ctrl, Alt or Shift was pressed: the box empties, but the hotkey was not cleared.
            edit.setKeySequence(self._sequence_of(saved))
            self._seen[action] = edit.keySequence().toString(QKeySequence.PortableText)
            _say(line, '')
            return
        self._seen[action] = text
        kept = {name: f'Still using {key}.' if key else 'Still no hotkey.' for name, key in keys.items()}
        if text:
            try:
                text = hotkeys.normalize(text)
            except hotkeys.HotkeyError as error:
                _say(line, f'{text}: {error}. {kept[action]}')
                return
        other = next(name for name in self._keys if name != action)
        other_key = self._pending(other)
        if text and text == other_key:
            self._waiting.add(action)
            _say(line, f'The two hotkeys must be different. {kept[action]}')
            return
        _say(line, '')
        wanted = {action: text}
        # The other box waits on this one, or has this one's new keys to give up: both at once.
        if other in self._waiting or (text and text == keys.get(other)):
            wanted[other] = other_key
            self._waiting.discard(other)
            self._seen[other] = self._keys[other].keySequence().toString(QKeySequence.PortableText)
            _say(self._key_lines[other], '')
        changed = {name: key for name, key in wanted.items() if key != keys.get(name)}
        if not changed or not self._write('hotkeys', {**keys, **changed}):
            return
        self.changed.emit('hotkeys')                            # registered there and then
        problems = {name: self.controller.hotkey_problems[name] for name, key in changed.items()
                    if key and name in self.controller.hotkey_problems}
        if problems:                                            # Windows said no: the old ones back
            if self._write('hotkeys', keys):
                self.changed.emit('hotkeys')
            for name in changed:
                _say(self._key_lines[name], f'{problems.get(name) or next(iter(problems.values()))}. {kept[name]}')
        self.show_hotkey_problems()

    def _save_sequence(self) -> None:
        text = self._sequence.text()
        if text == self.settings.sequence:
            _say(self._sequence_problem, '')
            return
        problem = sequence.check(text)
        if problem:
            _say(self._sequence_problem, f'The typing sequence will not work: {problem}. '
                                         'Still using the one before.')
            return
        _say(self._sequence_problem, '')
        value = text.strip() or DEFAULT_SEQUENCE                # emptied: the usual one
        if value != text:
            self._sequence.setText(value)
        self._save('sequence', value, 'sequence')

    def _save_startup(self, on: bool) -> None:
        try:
            if on != win32.starts_with_windows():
                win32.set_start_with_windows(on)
        except Exception as error:  # noqa: BLE001 - whatever stopped it, say so
            _say(self._startup_problem, f'Could not change this: {error}')
            self.show_switches()
            return
        _say(self._startup_problem, '')
        self.changed.emit('startup')
        if not on:          # turning off fails without a word: ask again, off the window's thread
            background.run(win32.starts_with_windows, self._startup_checked)

    def _startup_checked(self, still_on, error) -> None:
        try:
            if error is None and still_on and not self._startup.isChecked():     # not turned on since
                self._set_switch(self._startup, True)
                _say(self._startup_problem, 'Could not turn this off. Keytap still starts with Windows.')
        except RuntimeError:            # Settings closed meanwhile
            pass

    def _save_tray(self, on: bool) -> None:
        old = self.settings.tray_shown
        if on == old:
            return
        self.controller.set_tray_shown(on)                  # saves it, and does it
        if self._on_disk('tray_shown', old):
            _say(self._save_problem, '')
            self.changed.emit('tray')
            return
        self.controller.set_tray_shown(old)
        self._reload('tray_shown')
        _say(self._save_problem, 'Could not save, so that was not changed.')

    def show_switches(self) -> None:
        """The switches that can be changed elsewhere too (the tray, How it works), as they are now."""
        for box, on in ((self._startup, win32.starts_with_windows()), (self._inline, self.settings.inline)):
            self._set_switch(box, on)

    def _unmute(self) -> None:
        chosen = self._muted.selectedItems()
        if not chosen:
            return
        gone = {item.text() for item in chosen}
        for item in chosen:
            self._muted.takeItem(self._muted.row(item))             # a failed save brings them back
        self._muted_group.setVisible(bool(self._muted.count()))
        # From the list as it is now: the pop-up may have added to it since Settings opened.
        self._save('inline_muted', [p for p in self.settings.inline_muted if p not in gone], 'muted')

    def _show_empty_links(self) -> None:
        for widget in self._link_parts:
            widget.setVisible(bool(self._links.count()))
        self._no_links.setVisible(not self._links.count())

    def _forget_links(self) -> None:
        chosen = self._links.selectedItems()
        if not chosen:
            return
        keys = {item.data(Qt.UserRole)[0] for item in chosen}
        if not ask(self, 'Forget the chosen programs?', 'Keytap will no longer always use a login in them.',
                   'Forget'):
            return
        for i in reversed(range(self._links.count())):
            if self._links.item(i).data(Qt.UserRole)[0] in keys:
                self._links.takeItem(i)
        self._show_empty_links()
        self._save('links', {k: v for k, v in self.settings.links.items() if k not in keys}, 'links')

    def _whole_site(self) -> None:
        def shown() -> dict:
            return dict(self._links.item(i).data(Qt.UserRole) for i in range(self._links.count()))
        before = shown()
        self._links_to_sites()
        turned = {k: v for k, v in shown().items() if v != before.get(k)}
        links = self.settings.links
        # Only where the choice is still the one shown: the picker may have made a newer one.
        stale = {k for k in turned if links.get(k) != before[k]}
        for i in reversed(range(self._links.count())):
            item = self._links.item(i)
            key = item.data(Qt.UserRole)[0]
            if key not in stale:
                continue
            if key in links:
                item.setData(Qt.UserRole, (key, links[key]))
                self._show_link(item)
            else:
                self._links.takeItem(i)
        self._show_empty_links()
        self._save('links', {**links, **{k: v for k, v in turned.items() if k not in stale}}, 'links')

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
        """What is shown of the vault, as it is now (locked meanwhile, say). What is being typed stays."""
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
        if ask(self, 'Turn off passkeys?', 'Your passkeys stay in your vault. Keytap restarts.', 'Turn off'):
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
        if ask(self, 'Sign out of Bitwarden on this PC?', 'You will need to sign in again to use Keytap.',
               'Sign out'):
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
            tell(self, 'Choose a program first', 'Pick a remembered program in the list, then try again.')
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
        if stuck and not self.controller.unlocked:
            tell(self, 'Unlock Keytap first', 'Then it can read the website of each login.')
        elif stuck:
            tell(self, 'That login has no website', 'Add the website to it in Bitwarden, or choose another login '
                 'in the picker.')


# --------------------------------------------------------------------------- how it works


class WelcomeDialog(QDialog):
    sign_in = Signal()

    def __init__(self, hotkeys_now: dict[str, str], signed_in: bool, parent=None, *, first: bool = False,
                 in_hanami: bool = False, in_tray: bool = True):
        """first: shown by itself the first time Keytap runs, when starting with Windows is suggested.
        in_hanami: its tray menu is in Hanami's icon, so it has none of its own."""
        super().__init__(parent)
        theme.frost(self)
        theme.restyle(self, theme.card_style)
        self.setProperty('stays_on_lock', True)     # holds nothing of the vault
        self.setWindowTitle('Keytap')
        self.setWindowIcon(icons.app_icon())
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        logo = theme.Label()
        logo.setPixmap(icons.logo(48))
        top.addWidget(logo, 0, Qt.AlignTop)
        head = suitesettings.titled('Keytap is running', '')
        self.where = head.layout().itemAt(1).widget()
        self.in_tray = in_tray          # False: its icon is hidden in Settings
        self.set_where(in_hanami)
        top.addWidget(head, 1)
        layout.addLayout(top)
        layout.addSpacing(16)
        type_key = hotkeys_now.get('type') or 'its hotkey'
        pick_key = hotkeys_now.get('pick') or 'the other hotkey'
        steps = [
            '<b>1.</b> Click into a username box.',
            f'<b>2.</b> Press <b>{html.escape(type_key)}</b>. Keytap fills in the login and signs in. '
            'If it is not sure which one, it asks.',
            '<b>3.</b> Tick <i>Always use this login</i> and it will not ask again there. '
            f'<b>{html.escape(pick_key)}</b> always asks.',
            '<b>Or click into a login box.</b> Most programs show your logins under it.',
        ]
        text = theme.Label('<br><br>'.join(steps), rich=True)
        text.setWordWrap(True)
        layout.addWidget(text)
        layout.addSpacing(8)
        self.startup = QCheckBox('Start Keytap when I sign in to Windows')
        self.startup.setChecked(first or win32.starts_with_windows())
        layout.addWidget(self.startup)
        # As the suite's question box: at the right, the one that goes ahead last.
        layout.addSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        if not signed_in:
            later = QPushButton('Later')
            later.setAutoDefault(False)
            later.clicked.connect(self.reject)
            row.addWidget(later)
        ok = QPushButton('Start using Keytap' if signed_in else 'Sign in to Bitwarden…')
        ok.setProperty('role', 'primary')
        ok.setDefault(True)
        if not signed_in:
            ok.clicked.connect(self.sign_in.emit)
        ok.clicked.connect(self.accept)
        row.addWidget(ok)
        layout.addLayout(row)
        self.accepted.connect(self._apply)      # closed any other way, nothing changes

    def _apply(self) -> None:
        if self.startup.isChecked() != win32.starts_with_windows():
            win32.set_start_with_windows(self.startup.isChecked())

    def set_where(self, in_hanami: bool) -> None:
        self.where.setText('It keeps running with its tray icon hidden.' if not self.in_tray else
                           "It is in Hanami's tray icon." if in_hanami else 'It runs in the tray.')
