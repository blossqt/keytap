"""Away Mode is separate from vault unlock, auto-type and Windows Hello."""
from __future__ import annotations

from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QPushButton, QVBoxLayout, QWidget)

from .. import background
from ..away import Service
from ..away_browser import Refused, environment, origin, profile
from . import icons, suitesettings as ui, theme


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
        self.agent.addItems(['Codex', 'Claude'])
        self.site = QLineEdit()
        self.site.setPlaceholderText('https://studio.example')
        self.site.setMaxLength(270)
        self.duration = _Choice()
        for title, value in [('15 minutes', 15), ('1 hour', 60), ('4 hours', 240), ('8 hours', 480)]:
            self.duration.addItem(title, value)
        form = ui.form()
        form.addRow('Agent', self.agent)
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

    def connector(self):
        path = Path(__file__).resolve().parents[1] / 'away_agent.py'
        self.command.setText(f'python -I "{path}" {self.agent.currentText()}')
        self.command.setCursorPosition(0)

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
