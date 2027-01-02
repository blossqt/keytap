"""Away Mode is separate from vault unlock, auto-type and Windows Hello."""
from __future__ import annotations

from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
import time

from PySide6.QtCore import Qt, QTimer, QSettings
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from .. import away_clients, background
from ..away import Service
from ..away_browser import Refused, environment, origin, profile
from . import icons, suitesettings as ui, theme
from .suitetoast import ask


def service(controller):
    if not isinstance(getattr(controller, 'away_mode', None), Service):
        broker = controller.away_mode = Service(QApplication.instance())
        QApplication.instance().aboutToQuit.connect(broker.stop)
    return controller.away_mode


def line(text=''):
    label = ui.note(text)
    label.setTextFormat(Qt.PlainText)
    return label


def buttons(layout, *items):
    row = QHBoxLayout()
    for item in items:
        row.addWidget(item)
    row.addStretch()
    layout.addLayout(row)


def button(title, action):
    widget = QPushButton(title)
    widget.setAutoDefault(False)
    widget.clicked.connect(lambda: action())
    return widget


class _Choice(QComboBox):
    def wheelEvent(self, event):
        event.ignore()


def open_setup(site, agent):
    edge = next((path for root in ('ProgramFiles(x86)', 'ProgramFiles') if os.environ.get(root)
                 and (path := Path(os.environ[root]) / 'Microsoft/Edge/Application/msedge.exe').is_file()), None)
    if not edge:
        raise Refused('Install Microsoft Edge to use Away Mode.')
    path = profile(site, agent)
    path.mkdir(parents=True, exist_ok=True)
    subprocess.Popen([str(edge), '--user-data-dir=' + str(path), '--no-first-run', '--disable-sync',
                      '--disable-background-mode', '--disable-extensions', '--new-window', site],
                     env=environment(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)


class AwayPage(QWidget):
    def __init__(self, broker):
        super().__init__()
        self.service = broker
        self.setObjectName('away')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        frame, box = ui.section('Away Mode')
        layout.addWidget(frame)
        self.status = line()
        box.addWidget(self.status)
        self.prompt = line()
        box.addWidget(self.prompt)
        self.allow = button('Allow once', self.approve)
        self.deny = button('Deny', self.deny_request)
        self.stop = button('Stop access', broker.stop)
        buttons(box, self.stop, self.allow, self.deny)
        self.phone = button('Pair phone', self.pair_phone)
        self.phone_note = line()
        self.qr = QLabel()
        box.addWidget(self.phone, 0, Qt.AlignLeft)
        box.addWidget(self.phone_note)
        box.addWidget(self.qr, 0, Qt.AlignHCenter)
        self.setup, box = ui.section('Dedicated Edge profile')
        layout.addWidget(self.setup)
        self.agent = _Choice()
        self.agent.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.agent.setMinimumContentsLength(14)
        self.agent.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.store = (QSettings(os.environ['KEYTAP_SETTINGS'], QSettings.IniFormat)
                      if os.environ.get('KEYTAP_SETTINGS') else QSettings('Keytap', 'Keytap'))
        self.saved = self.store.value('away/clients', [], type=list)
        self.found = []
        self.scanned = False
        self.agent.addItems(away_clients.choices([], self.saved))
        self.scan_button = button('Scan agents', self.scan)
        self.scan_note = line()
        self.scan_note.hide()
        self.custom = QLineEdit()
        self.custom.setMaxLength(40)
        self.custom.setPlaceholderText('Local MCP client name')
        self.custom.setAccessibleName('Agent name')
        self.add_button = button('Add agent', self.add_agent)
        self.remove_button = button('Remove from list', self.remove_agent)
        self.custom.hide()
        self.add_button.hide()
        self.site = QLineEdit()
        self.site.setPlaceholderText('https://studio.example')
        self.site.setMaxLength(270)
        self.duration = _Choice()
        for title, value in [('15 minutes', 15), ('1 hour', 60), ('4 hours', 240), ('8 hours', 480)]:
            self.duration.addItem(title, value)
        form = ui.form()
        form.addRow('Agent', self.agent)
        row = QHBoxLayout()
        row.addWidget(self.scan_button)
        row.addWidget(button('Custom…', self.toggle_custom))
        row.addStretch()
        form.addRow(row)
        form.addRow(self.remove_button)
        self.custom_box = QWidget()
        row = QHBoxLayout(self.custom_box)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.custom)
        row.addWidget(self.add_button)
        self.custom_box.hide()
        form.addRow(self.custom_box)
        form.addRow(self.scan_note)
        form.addRow('Website', self.site)
        form.addRow('Access for', self.duration)
        box.addLayout(form)
        box.addWidget(line('Sign in to one account in the separate window. Close that window before pairing. '
                           'Use a limited account. The agent can read visible text on the site.'))
        self.links = QCheckBox('Allow same-site links without asking')
        box.addWidget(self.links)
        box.addWidget(line('Links can change data. Buttons and searches require review. '
                           'Locking the vault does not end access.'))
        buttons(box, button('Open sign-in', self.sign_in), button('Start pairing', self.start))
        self.problem = line()
        self.problem.hide()
        box.addWidget(self.problem)
        frame, box = ui.section('Agent connection')
        box.addWidget(line('Add this local MCP server in the agent app. Use Python 3.10 or later. '
                           'Start pairing, then ask the agent to call away_status and show the code.'))
        self.command = QLineEdit()
        self.command.setReadOnly(True)
        self.command.setAccessibleName('MCP server command')
        box.addWidget(self.command)
        self.copy_config = button('Copy configuration', self.copy_setup)
        self.register = button('Add to Antigravity…', self.register_antigravity)
        box.addWidget(self.copy_config, 0, Qt.AlignLeft)
        box.addWidget(self.register, 0, Qt.AlignLeft)
        self.feedback = line()
        self.feedback.hide()
        box.addWidget(self.feedback)
        self.agent.currentTextChanged.connect(self.connector)
        self.connector()
        layout.addWidget(frame)
        frame, box = ui.section('Recent activity')
        self.log = QListWidget()
        self.log.setFixedHeight(120)
        self.log.setAccessibleName('Recent access on this PC')
        box.addWidget(self.log)
        box.addWidget(line('This history clears when Keytap quits. Stop access disconnects the agent. '
                           'Use the sign-in window to sign out of the website.'))
        layout.addWidget(frame)
        broker.changed.connect(self.refresh)
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self.clock)
        self.refresh()

    def reload_agents(self, selected):
        agents = away_clients.choices(self.found, self.saved)
        if self.service.mode != 'off' and self.service.agent not in agents:
            agents.append(self.service.agent)
        self.agent.blockSignals(True)
        self.agent.clear()
        self.agent.addItems(agents)
        self.agent.setCurrentText(selected)
        self.agent.blockSignals(False)
        self.connector()

    def scan(self):
        from shiboken6 import isValid
        if not self.scan_button.isEnabled():
            return
        self.scanned = True
        self.scan_button.setEnabled(False)
        self.scan_note.setText('Looking for installed agents…')
        self.scan_note.show()

        def done(found, error):
            if not isValid(self):
                return
            self.scan_button.setEnabled(True)
            if error:
                self.scan_note.setText('Could not scan this PC. Add a custom agent.')
                return
            self.found = found
            self.reload_agents(self.agent.currentText())
            self.scan_note.setText(('Found ' + ', '.join(found) + '.') if found else
                                   'No agents found. Add a custom agent.')

        background.run(away_clients.scan, done)

    def toggle_custom(self):
        show = self.custom_box.isHidden()
        self.custom_box.setVisible(show)
        self.custom.setVisible(show)
        self.add_button.setVisible(show)
        if show:
            self.custom.setFocus()

    def add_agent(self):
        try:
            name = away_clients.canonical(self.custom.text())
        except ValueError as error:
            self.scan_note.setText(str(error))
            self.scan_note.show()
            return
        name = next((n for n in self.saved if n.casefold() == name.casefold()), name)
        if name not in (*self.saved, *self.found, *away_clients.DEFAULTS):
            self.saved.append(name)
            self.store.setValue('away/clients', self.saved)
        self.reload_agents(name)
        self.custom.clear()
        self.custom_box.hide()
        self.custom.hide()
        self.add_button.hide()
        self.scan_note.setText('Selected ' + name + '. Set up the connector below before pairing.')
        self.scan_note.show()

    def remove_agent(self):
        self.saved.remove(self.agent.currentText())
        self.store.setValue('away/clients', self.saved)
        self.reload_agents('Codex')
        self.scan_note.setText('Removed the custom name. The browser profile is unchanged.')
        self.scan_note.show()

    def connector(self):
        name = self.agent.currentText()
        self.remove_button.setVisible(name in self.saved and name not in self.found)
        self.register.setVisible(name == 'Antigravity' and self.service.mode == 'off')
        self.feedback.hide()
        self.command.setText(subprocess.list2cmdline(away_clients.command(name)))
        self.command.setCursorPosition(0)

    def copy_setup(self):
        QApplication.clipboard().setText(away_clients.config(self.agent.currentText()))
        self.feedback.setText('Copied. Merge this entry with your existing MCP configuration.')
        self.feedback.show()

    def register_antigravity(self):
        if self.service.mode != 'off' or self.agent.currentText() != 'Antigravity':
            return
        if not ask(self, 'Add Keytap to Antigravity?',
                   'Antigravity can start the local connector in all projects. Keytap will add one entry '
                   'to your MCP configuration. Website access still requires pairing.', 'Add connector'):
            return
        try:
            changed = away_clients.add_antigravity(away_clients.antigravity_config())
            message = ('Added Keytap. Reload Antigravity’s MCP servers.' if changed else
                       'The Keytap connector is already configured.')
        except (OSError, ValueError, RecursionError):
            message = ('Could not safely update Antigravity. Use Copy configuration and check '
                       'the existing MCP entries.')
        self.feedback.setText(message)
        self.feedback.show()

    def selected(self):
        return origin(self.site.text().strip(), setup=True), self.agent.currentText()

    def sign_in(self):
        if self.service.mode != 'off':
            return
        self.problem.show()
        try:
            open_setup(*self.selected())
            self.problem.setText('Close the separate Edge window after sign-in.')
        except Refused as exc:
            self.problem.setText(str(exc))
        except OSError:
            self.problem.setText('Could not open the profile. Check Edge and try again.')

    def start(self):
        try:
            site, agent = self.selected()
            if not profile(site, agent).is_dir():
                raise Refused('Open the sign-in window first.')
            self.service.start(site, agent, self.duration.currentData(), self.links.isChecked())
            self.problem.clear()
            self.problem.hide()
        except Refused as exc:
            self.problem.setText(str(exc))
            self.problem.show()

    def approve(self):
        s = self.service
        if s.mode == 'pair':
            s.approve()
        elif s.request:
            s.decide('allow', self.shown)

    def deny_request(self):
        self.service.decide('deny', self.shown)

    def pair_phone(self):
        from ..away_phone import Phone, personal_phone
        s = self.service
        if s.phone:
            s.phone.close()
            s.phone = None
            self.refresh()
            return
        deadline = s.deadline
        self.phone.setEnabled(False)

        def discover():
            try:
                return personal_phone()
            except Exception:
                return None

        def found(addresses, _error):
            from shiboken6 import isValid
            if not isValid(self) or not self.isVisible() or not s.active() or s.deadline != deadline or s.phone:
                return
            self.phone.setEnabled(True)
            if addresses:
                try:
                    s.phone = Phone(*addresses)
                    self.refresh()
                    return
                except OSError:
                    pass
            self.phone_note.setText('Connect one personal phone to Tailscale and try again.')
            self.phone_note.show()
        background.run(discover, found)

    def refresh(self):
        s = self.service
        if s.mode != 'off' and self.agent.currentText() != s.agent:
            self.reload_agents(s.agent)
        self.register.setVisible(self.agent.currentText() == 'Antigravity' and s.mode == 'off')
        self.setup.setVisible(s.mode == 'off')
        self.stop.setVisible(s.mode != 'off')
        self.allow.setVisible(bool(s.code and s.mode == 'pair' or s.request))
        self.allow.setText('Pair agent' if s.mode == 'pair' else 'Allow once')
        self.deny.setVisible(bool(s.request))
        self.shown = s.request[0] if s.request else ''
        self.prompt.setText(s.request[2] + '\nOnly approve an expected action. Website labels can be misleading.'
                            if s.request else '')
        self.prompt.setVisible(bool(s.request))
        self.phone.setVisible(s.active())
        self.phone.setEnabled(True)
        self.phone.setText('Disconnect phone' if s.phone else 'Pair phone')
        if not s.phone:
            self.qr.clear()
            self.phone_note.clear()
        elif self.qr.pixmap().isNull() and self.isVisible():
            import segno
            stream = BytesIO()
            segno.make_qr(s.phone.url).save(stream, kind='png', scale=4)
            pix = QPixmap()
            pix.loadFromData(stream.getvalue())
            self.qr.setPixmap(pix)
            self.phone_note.setText('Scan privately on your Tailscale phone. Keep the review page open. '
                                    'Anyone with this link on that phone can approve pending actions.')
        self.phone_note.setVisible(bool(s.phone))
        self.qr.setVisible(bool(s.phone))
        self.log.clear()
        self.log.addItems(list(s.history))
        self.clock()
        if s.active() and self.isVisible():
            self.timer.start()
        else:
            self.timer.stop()

    def clock(self):
        s = self.service
        details = f'{s.agent} · {s.site}\n' if s.mode != 'off' else ''
        if s.active():
            details += f'{max(1, int((s.deadline-time.monotonic()+59)//60))} min remaining. '
        self.status.setText(details + s.message)

    def showEvent(self, event):
        super().showEvent(event)
        if not self.scanned:
            self.scan()
        self.refresh()

    def hideEvent(self, event):
        self.timer.stop()
        self.qr.clear()
        super().hideEvent(event)


def standalone():
    app = QApplication(sys.argv[:1])
    theme.install(app)
    app.setWindowIcon(icons.app_icon())
    broker = Service(app)
    app.aboutToQuit.connect(broker.stop)
    window = QWidget()
    window.setObjectName('settings')
    window.setWindowTitle('Keytap · Away Mode')
    window.resize(575, 770)
    theme.frost(window)
    theme.restyle(window, ui.style)
    layout = QVBoxLayout(window)
    layout.addWidget(ui.scrolled(AwayPage(broker)))
    window.show()
    return app.exec()


if __name__ == '__main__':
    sys.exit(standalone())
