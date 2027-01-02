"""Discovery, config export and connector pairing with temporary clients only."""
import json
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import tomllib
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtWidgets import QApplication

from keytap import away_clients as clients
from keytap.away import Service
from keytap.away_agent import valid_agent
from keytap.away_browser import Refused
from keytap.ui import away

app = QApplication.instance() or QApplication([])


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.config = self.home / 'config' / 'mcp_config.json'
        self.config.parent.mkdir()

    def test_scan_only_by_file_presence(self):
        path = self.home / 'bin'
        path.mkdir()
        for rel in ('bin/lms.exe', 'bin/agy.cmd', 'AppData/Local/Programs/Antigravity/Antigravity.exe',
                    'bin/ollama.exe', 'bin/cursor.cmd', 'bin/unknown.cmd', 'bin/claude.exe.old'):
            file = self.home / rel
            file.parent.mkdir(exist_ok=True, parents=True)
            file.touch()
        with patch('subprocess.Popen', side_effect=AssertionError), patch.object(
                Path, 'read_text', side_effect=AssertionError):
            self.assertEqual(clients.scan(self.home, [path, path]), ['Antigravity','Cursor','LM Studio'])

    def test_custom_agent_name_and_defaults(self):
        self.assertEqual(clients.choices(['Claude', 'Antigravity'], ['CODEX','Local Agent','local agent']),
                         ['Codex','Claude','Antigravity','Local Agent'])
        self.assertEqual(clients.canonical(' antigravity '), 'Antigravity')
        for invalid in (None,'','a'*41,'Hello;world','--help','abc\nd','A\\B','<html>','a  b','A..'):
            with self.subTest(name=invalid):
                self.assertFalse(valid_agent(invalid))
                with self.assertRaises(ValueError):
                    clients.config(invalid)

    def test_export_schemas(self):
        self.assertEqual(tomllib.loads(clients.config('Codex'))['mcp_servers']['keytap_away']['args'][-1], 'Codex')
        self.assertEqual(json.loads(clients.config('VS Code'))['servers'][clients.KEY]['type'], 'stdio')
        entry = json.loads(clients.config('OpenCode'))['mcp']['servers'][clients.KEY]
        self.assertEqual(entry['command'][-1], 'OpenCode')
        for name in ('Antigravity','LM Studio','Local Agent'):
            data = json.loads(clients.config(name))['mcpServers'][clients.KEY]
            self.assertEqual(data['args'][-1], name)
            self.assertEqual(data['args'][0], '-I')
            self.assertTrue(Path(data['args'][1]).is_file())

    def test_add_is_explicit_and_preserves_other_servers(self):
        other = {'mcpServers':{'other':{'command':'other'}},'preferences':{'level':3}}
        self.config.write_text(json.dumps(other))
        self.assertTrue(clients.add_antigravity(self.config))
        saved = self.config.read_bytes()
        data = json.loads(saved)
        self.assertEqual(data['mcpServers'].pop(clients.KEY)['args'][-1], 'Antigravity')
        self.assertEqual(other,data)
        self.assertFalse(clients.add_antigravity(self.config))
        self.assertEqual(self.config.read_bytes(), saved)

    def test_do_not_replace_conflicts_or_invalid_json(self):
        for before in (b'{"mcpServers":{"keytap-away":{"command":"custom"}}}', b'[]',
                       b'{"a":1,"a":2}', b'{oops', b'{"mcpServers":null}', b'{"x":NaN}'):
            self.config.write_bytes(before)
            with self.assertRaises(ValueError):
                clients.add_antigravity(self.config)
            self.assertEqual(before,self.config.read_bytes())

    def test_new_clients_still_require_pairing(self):
        for name in ('Antigravity', 'Local Agent'):
            s = Service(app, pipe='Keytap.Test.'+secrets.token_hex(7))
            self.addCleanup(s.deleteLater)
            s.start('https://studio.example',name,15)
            try:
                self.assertIn('error',s.handle(dict(tool='away_read', args={}, agent=name, code='a'*10)))
                self.assertFalse(s.active())
                s.handle(dict(tool='away_status', args={}, agent=name, code='a'*10))
                self.assertFalse(s.active())
                s.approve()
                self.assertTrue(s.active())
                with self.assertRaises(ValueError):
                    s.handle(dict(tool='away_status', args={}, agent='Codex',code='a'*10))
            finally:
                s.stop()
            with self.assertRaises(Refused):
                s.start('https://studio.example','bad\nlabel',15)

    def test_discovery_does_not_register_or_change_the_selected_client(self):
        self.enterContext(patch.dict(os.environ, KEYTAP_SETTINGS=str(self.home / 'test.ini')))
        broker = Service(app, pipe='Keytap.Test.'+secrets.token_hex(7))
        self.addCleanup(broker.deleteLater)
        self.enterContext(patch.object(away.background,'run',side_effect=lambda _, done:done(['Antigravity'],None)))
        self.enterContext(patch.object(clients,'antigravity_config',return_value=self.config))
        page = away.AwayPage(broker)
        self.addCleanup(page.deleteLater)
        page.show()
        self.addCleanup(page.close)
        self.assertEqual(page.agent.currentText(), 'Codex')
        page.agent.setCurrentText('Antigravity')
        page.scan()
        self.assertTrue(page.command.text().endswith(' Antigravity'))
        with patch.object(away,'ask',return_value=False):
            page.register.click()
        self.assertFalse(self.config.exists())
        with patch.object(away,'ask',return_value=True):
            page.register.click()
        self.assertTrue(self.config.exists())
        self.assertFalse(broker.active())
        page.toggle_custom()
        page.custom.setText('Local Agent')
        page.add_button.click()
        self.assertEqual(page.agent.currentText(), 'Local Agent')
        self.assertTrue(page.command.text().endswith('"Local Agent"'))
        other = away.AwayPage(broker)
        self.addCleanup(other.deleteLater)
        other.agent.setCurrentText('Local Agent')
        self.assertEqual(other.agent.currentText(),'Local Agent')
        other.remove_agent()
        self.assertEqual(other.agent.findText('Local Agent'),-1)
        self.assertFalse(broker.active())
