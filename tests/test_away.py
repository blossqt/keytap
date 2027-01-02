"""Local connectors only. No real vault, account, Tailscale listener or desktop input."""
import concurrent.futures
import http.client
import json
import os
import queue
import secrets
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication
from keytap import away_agent
from keytap.away import Service
from keytap.away_browser import Refused, origin, environment, profile
from keytap.away_phone import Phone
from keytap.ui.away import AwayPage

app = QApplication.instance() or QApplication([])
SITE = 'https://studio.example'
REF = 'cd' * 6


def wait(done, seconds=6):
    until = time.monotonic()+seconds
    while time.monotonic() < until:
        app.processEvents()
        if done():
            return
        time.sleep(.01)
    raise AssertionError('Timed out waiting for connector')


class Fake:
    def __init__(self, *args):
        self.thread = threading.Thread()
        self.closed = False
        self.ops = []
        self.kind = 'button'

    def submit(self, op, ref, query):
        self.ops.append(op)
        future = concurrent.futures.Future()
        future.set_result({'kind': self.kind, 'label': 'Check build'} if op == 'describe'
                          else {'result': 'Fixture only'})
        return future

    def close(self):
        self.closed = True


class Rules(unittest.TestCase):
    def test_origins(self):
        for bad in ['http://site.example', 'https://account@example.com', 'https://127.0.0.1',
                    'https://example.org:8080', 'https://site.local', 'https://x.example/secret',
                    'https://site.example?password=anything', 'https://site.example\\@evil.example',
                    'https://a.b.\rcom', 'https://intranet', 'javascript:alert(1)', None]:
            with self.subTest(url=bad), self.assertRaises(Refused):
                origin(bad, setup=True)
        self.assertEqual(origin('https://STUDIO.example:443/', setup=True), SITE)

    def test_profiles_and_environment(self):
        self.assertNotEqual(profile(SITE, 'Claude'), profile(SITE, 'Codex'))
        self.assertNotEqual(profile(SITE, 'Claude'), profile('https://other.example', 'Claude'))
        with patch.dict(os.environ, {'BW_SESSION': 'dummy', 'TEST_KEY': 'dummy'}):
            self.assertNotIn('BW_SESSION', environment())
            self.assertNotIn('TEST_KEY', environment())

    def test_mcp_methods_are_narrow(self):
        c = away_agent.Client('Claude')
        def call(method):
            return c.handle(dict(id=1, method=method))
        self.assertEqual({t['name'] for t in call('tools/list')['result']['tools']},
                         {'away_status', 'away_read', 'away_action'})
        self.assertIn('error', call('resources/read'))
        self.assertIn('error', call('shell'))
        self.assertIsNone(c.handle(dict(method='notifications/initialized')))


class Sessions(unittest.TestCase):
    def setUp(self):
        self.service = Service(app, pipe='Keytap.Test.'+secrets.token_hex(8), factory=Fake)
        self.addCleanup(self.service.deleteLater)
        self.addCleanup(self.service.stop)
        self.service.start(SITE, 'Codex', 15)
        self.code = '1234567890'

    def call(self, tool='away_status', **args):
        return self.service.handle(dict(tool=tool, args=args, agent='Codex', code=self.code))

    def grant(self):
        self.assertEqual(self.call()['pairing_code'], self.code)
        self.service.approve()
        self.assertTrue(self.service.active())

    def test_no_access_before_pairing_or_after_expiry(self):
        s = self.service
        self.assertIn('error', self.call('away_read'))
        self.assertIsNone(s.worker)
        self.grant()
        self.assertIn('error', self.call('away_read', url=SITE))
        self.assertIn('error', self.call('away_action', ref=REF, query='a\nb'))
        self.assertIn('error', self.call('away_action', ref=REF, script='test'))
        self.assertIn('error', self.call('other'))
        self.call('away_read')
        worker = s.worker
        s.deadline = time.monotonic()-1
        s.poll()
        self.assertTrue(worker.closed)
        self.assertFalse(s.active())
        self.assertIsNone(s.job)

    def test_different_client_cannot_take_over(self):
        self.grant()
        self.code = '0123456789'
        with self.assertRaises(ValueError):
            self.call()

    def test_unapproved_actions_expire_and_cannot_replay(self):
        self.grant()
        s = self.service
        self.call('away_action', ref=REF)
        s.poll()
        nonce = s.request[0]
        self.assertIn('error', self.call('away_read'))
        s.decide('allow', 'stale')
        self.assertIsNotNone(s.request)
        s.decide('deny', nonce)
        s.decide('allow', nonce)
        self.assertNotIn('use', s.worker.ops)
        self.call('away_action', ref=REF)
        s.poll()
        s.decide('allow', nonce)
        self.assertIsNotNone(s.request)
        s.request = (s.request[0], 0, *s.request[2:])
        s.poll()
        self.assertIsNone(s.request)
        self.assertNotIn('use', s.worker.ops)

    def test_explicit_link_only_delegation(self):
        s = self.service
        self.grant()
        self.call('away_read')
        s.poll()
        s.links = True
        s.worker.kind = 'link'
        self.call('away_action', ref=REF)
        s.poll()
        s.poll()
        self.assertEqual(s.worker.ops, ['read', 'describe', 'use'])
        s.worker.kind = 'button'
        self.call('away_action', ref=REF)
        s.poll()
        self.assertIsNotNone(s.request)
        self.assertEqual(s.worker.ops.count('use'), 1)

    def test_phone_only_decides_current_request(self):
        self.grant()
        s = self.service
        s.phone = SimpleNamespace(events=queue.Queue(), snapshot={}, close=lambda:None)
        self.call('away_action', ref=REF, query='sensitive search')
        s.poll()
        nonce = s.request[0]
        s.phone.events.put(('allow', nonce))
        s.phone.events.put(('allow', nonce))
        s.poll()
        self.assertEqual(s.worker.ops, ['describe','use'])
        self.assertNotIn('sensitive search', str(s.history))
        s.phone.events.put(('stop', ''))
        s.poll()
        self.assertFalse(s.active())

    def test_ui_against_fake_agent(self):
        s = self.service
        page = AwayPage(s)
        self.addCleanup(page.deleteLater)
        page.resize(500, 710)
        page.show()
        self.addCleanup(page.close)
        self.call()
        page.allow.click()
        self.assertTrue(s.active())
        self.call('away_action', ref=REF)
        s.poll()
        self.assertIn('Check build', page.prompt.text())
        page.deny.click()
        self.assertIsNone(s.request)
        s.phone = SimpleNamespace(url='http://127.0.0.1/#sample', events=queue.Queue(), close=lambda:None)
        page.refresh()
        self.assertFalse(page.qr.pixmap().isNull())
        page.stop.click()
        self.assertFalse(s.active())
        self.assertTrue(page.qr.pixmap().isNull())

    def connect(self, name='Codex'):
        # Override the pipe only in the disposable test subprocess.
        src = Path(away_agent.__file__).read_text().replace(away_agent.PIPE, self.service.name)
        proc = subprocess.Popen([sys.executable, '-I', '-u', '-c', src, name], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        def close():
            if proc.poll() is None:
                proc.kill()
            proc.wait(5)
            proc.stdin.close()
            proc.stdout.close()
        self.addCleanup(close)
        replies = queue.Queue()
        def reader():
            for raw in proc.stdout:
                replies.put(json.loads(raw))
        threading.Thread(target=reader, daemon=True).start()

        def exchange(name, **args):
            msg = {'jsonrpc':'2.0','id':42,'method':'tools/call','params':{'name':name,'arguments':args}}
            proc.stdin.write(json.dumps(msg).encode()+b'\n')
            proc.stdin.flush()
            wait(lambda: not replies.empty(), 36)
            return json.loads(replies.get()['result']['content'][0]['text'])
        return exchange, proc

    def test_real_stdio_connector_over_local_pipe(self):
        exchange, proc = self.connect()
        code = exchange('away_status')['pairing_code']
        self.assertEqual(code, self.service.code)
        self.service.approve()
        self.assertEqual(exchange('away_read')['result'], 'Fixture only')
        proc.stdin.close()
        wait(lambda: self.service.mode=='off')

    def test_antigravity_and_custom_stdio_clients_can_pair_but_only_when_selected(self):
        for name in ('Antigravity', 'Local Agent'):
            with self.subTest(agent=name):
                self.service.stop()
                self.service.start(SITE, name, 15)
                wrong, _ = self.connect('Claude')
                self.assertIn('error', wrong('away_status'))
                self.assertEqual(self.service.mode, 'pair')
                call, proc = self.connect(name)
                self.assertEqual(call('away_status')['pairing_code'], self.service.code)
                self.assertFalse(self.service.active())
                self.service.approve()
                self.assertEqual(call('away_read')['result'], 'Fixture only')
                proc.stdin.close()
                wait(lambda: self.service.mode=='off')


class PhoneTests(unittest.TestCase):
    def test_private_page_and_approval_binding(self):
        p = Phone('127.0.0.1','127.0.0.1')
        self.addCleanup(p.close)
        key = p.url.split('#')[1]
        p.snapshot = {'text':'test', 'id':'one'}
        def send(choice, ident, secret=key, source='http://'+p.host):
            c = http.client.HTTPConnection(p.host, timeout=3)
            c.request('POST','/',json.dumps({'choice':choice,'id':ident}),
                      {'Authorization':'Bearer '+secret,'Origin':source})
            r=c.getresponse()
            data=r.read()
            c.close()
            return r.status, data
        self.assertEqual(send('allow','one','bad')[0],403)
        self.assertEqual(send('allow','one',source='https://other.example')[0],403)
        self.assertEqual(send('allow','stale')[0],409)
        self.assertTrue(p.events.empty())
        self.assertEqual(send('status','')[0],200)
        self.assertEqual(send('allow','one')[0],202)
        self.assertEqual(p.events.get_nowait(),('allow','one'))
