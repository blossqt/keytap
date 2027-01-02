"""Owner-controlled, time-limited connection to a single local MCP process."""
from __future__ import annotations

from collections import deque
import json
import queue
import re
import secrets
import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer

from .away_agent import PIPE, valid_agent, valid_query
from .away_browser import Browser, Refused, origin


class Service(QObject):
    changed = Signal()

    def __init__(self, parent=None, *, pipe=PIPE, factory=Browser):
        super().__init__(parent)
        self.name, self.factory = pipe, factory
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        self.server.newConnection.connect(self.connect_client)
        self.tick = QTimer(self, interval=150)
        self.tick.timeout.connect(self.poll)
        self.history = deque(maxlen=80)
        self.closed = []
        self.deadline = self.pair_until = 0
        self.site = self.agent = self.code = ''
        self.client = self.worker = self.phone = self.job = self.request = None
        self.message = 'Off'
        self.mode = 'off'

    def record(self, what):
        self.history.appendleft(f'{time.strftime("%H:%M:%S")}  {self.agent}  {self.site}  {what}')
        self.changed.emit()

    def start(self, url, agent, minutes, links=False):
        if self.mode != 'off' or not valid_agent(agent) or minutes not in (15, 60, 240, 480):
            raise Refused('Check your access settings.')
        self.site, self.agent = origin(url, setup=True), agent
        self.closed = [w for w in self.closed if w.thread.is_alive()]
        if self.closed:
            raise Refused('The previous browser is closing. Try again shortly.')
        if not self.server.listen(self.name):
            raise Refused('Another window is pairing. Stop that session first.')
        self.minutes, self.links = minutes, links
        self.pair_until = time.monotonic() + 180
        self.mode = 'pair'
        self.message = f'Ask {agent} to call away_status within three minutes.'
        self.tick.start()
        self.record('Pairing started')

    def connect_client(self):
        while self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            if self.client is not None or self.mode != 'pair':
                sock.abort()
                sock.deleteLater()
                continue
            self.client = sock
            sock.setReadBufferSize(4097)
            sock.disconnected.connect(lambda s=sock: self.lost(s))
            sock.readyRead.connect(self.receive)
            self.receive()

    def lost(self, sock):
        if self.client is sock:
            self.stop('Connector disconnected')

    def receive(self):
        sock = self.client
        if not sock:
            return
        if sock.bytesAvailable() > 4096 or (self.job and not self.job[-1]):
            self.stop('Unexpected connector input')
            return
        if not sock.canReadLine():
            return
        try:
            msg = json.loads(bytes(sock.readLine(4096)))
            if not isinstance(msg, dict) or sock.bytesAvailable():
                raise ValueError
            if self.mode == 'pair' and not self.code and msg.get('agent') != self.agent:
                # A second installed client checking status must not cancel pairing.
                self.reply({'error': 'Keytap is waiting for another agent.'})
                self.client = None
                sock.disconnectFromServer()
                sock.deleteLater()
                return
            result = self.handle(msg)
        except (ValueError, TypeError, RecursionError):
            self.stop('Invalid connector request')
            return
        if result is not None:
            self.reply(result)

    def reply(self, result):
        if self.client:
            self.client.write(json.dumps(result, ensure_ascii=True).encode() + b'\n')
            self.client.flush()

    def handle(self, msg):
        name, code, tool, args = (msg.get(k) for k in ('agent', 'code', 'tool', 'args'))
        if (self.mode == 'off' or name != self.agent or not isinstance(code, str)
                or not re.fullmatch('[0-9a-f]{10}', code) or not isinstance(args, dict)
                or self.code and code != self.code):
            raise ValueError
        if self.mode == 'pair':
            if time.monotonic() >= self.pair_until:
                raise ValueError
            if tool != 'away_status':
                return {'error': 'Call away_status to pair first.'}
            self.code = code
            self.message = f'Compare {code} with the code shown by {name}. Approve only if they match.'
            self.changed.emit()
            return {'pairing_code': code, 'status': 'Awaiting owner approval in Keytap.'}
        if not self.active():
            return {'error': 'Access expired.'}
        if tool == 'away_status':
            return {'site': self.site, 'remaining_seconds': int(self.deadline-time.monotonic()),
                    'status': self.message, 'review_pending': bool(self.request),
                    'follow_links': self.links}
        if self.job:
            return {'error': 'An action is in progress. Check away_status.'}
        if self.request:
            return {'error': 'An action is awaiting review. Check away_status.'}
        if tool == 'away_read' and not args:
            self.run('read')
        elif (tool == 'away_action' and set(args) <= {'ref', 'query'}
              and isinstance(args.get('ref'), str) and re.fullmatch('[0-9a-f]{12}', args['ref'])
              and valid_query(args.get('query', ''))):
            self.run('describe', args['ref'], args.get('query', ''))
        else:
            return {'error': 'Unsupported tool or invalid arguments.'}
        return None

    def approve(self):
        if self.mode != 'pair' or not self.code or time.monotonic() >= self.pair_until:
            return
        self.deadline = time.monotonic() + self.minutes * 60
        self.mode = 'active'
        self.message = 'Connected. The agent can read this site.'
        self.record('Access granted')

    def active(self):
        return self.mode == 'active' and time.monotonic() < self.deadline

    def run(self, op, ref='', query='', *, detached=False):
        if not self.worker:
            self.worker = self.factory(self.site, self.agent, self.active)
        self.job = (self.worker.submit(op, ref, query), op, ref, query, detached)
        self.message = 'Working…'
        self.changed.emit()

    def finish(self):
        future, op, ref, query, detached = self.job
        self.job = None
        try:
            result = future.result()
        except Exception as exc:
            self.message = str(exc) if isinstance(exc, Refused) else (
                'Browser unavailable. Close the setup window and check the sign-in before retrying.')
            result = {'error': self.message}
            self.record('Browser request failed')
        else:
            if op == 'describe':
                if result['kind'] == 'link' and self.links:
                    self.run('use', ref)
                    return
                prompt = f"{self.agent} · {self.site}\n{result['kind'].capitalize()}: {result['label']}"
                if query:
                    prompt += '\nSearch for: ' + query
                self.request = (secrets.token_hex(16), time.monotonic()+120, prompt, ref, query)
                self.message = 'Waiting for approval. Check away_status.'
                self.record('Action requested')
            else:
                self.message = 'Page read.' if op == 'read' else 'Action attempted. Read the result.'
                self.record(self.message)
        if not detached:
            self.reply({'status': self.message} if self.request else result)

    def decide(self, decision, nonce):
        if not self.request or self.request[0] != nonce or not self.active():
            return
        _, limit, _, ref, query = self.request
        self.request = None
        if decision == 'allow' and time.monotonic() < limit:
            self.record('Action approved')
            self.run('use', ref, query, detached=True)
        else:
            self.message = 'Request denied or expired.'
            self.record(self.message)

    def poll(self):
        if self.mode == 'pair':
            if time.monotonic() >= self.pair_until:
                self.stop('Pairing expired')
            return
        if not self.active():
            self.stop('Access expired')
            return
        if self.phone:
            while True:
                try:
                    decision, nonce = self.phone.events.get_nowait()
                except queue.Empty:
                    break
                if decision == 'stop':
                    self.stop('Stopped from phone')
                    return
                self.decide(decision, nonce)
            self.phone.snapshot = ({'text': self.request[2], 'id': self.request[0]} if self.request else
                                   {'text': f'{self.agent} · {self.site}\n{self.message}'})
        if self.request and time.monotonic() >= self.request[1]:
            self.decide('deny', self.request[0])
        if self.job and self.job[0].done():
            self.finish()

    def stop(self, reason='Stopped by owner'):
        if self.mode == 'off':
            return
        self.mode = 'off'
        self.tick.stop()
        self.server.close()
        self.code = ''
        self.job = self.request = None
        sock, self.client = self.client, None
        if sock:
            sock.abort()
            sock.deleteLater()
        if self.worker:
            self.worker.close()
            self.closed.append(self.worker)
            self.worker = None
        if self.phone:
            self.phone.close()
            self.phone = None
        self.message = reason + '. Access is off.'
        self.record(reason)
