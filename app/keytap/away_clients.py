"""Local MCP client hints. Discovery never executes a program or reads client configuration."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import sys

from .away_agent import valid_agent

# A local model runtime alone does not establish the presence of an MCP host.
CLIENTS = {
    'Codex': (('codex',), ('.local/bin/codex.exe',)),
    'Claude': (('claude',), ('.local/bin/claude.exe',)),
    'Antigravity': (('agy', 'antigravity'), ('AppData/Local/agy/bin/agy.exe',
        'AppData/Local/Programs/Antigravity/Antigravity.exe',
        'AppData/Local/Programs/Antigravity IDE/Antigravity IDE.exe')),
    'VS Code': (('code',), ('AppData/Local/Programs/Microsoft VS Code/Code.exe',)),
    'Cursor': (('cursor',), ('AppData/Local/Programs/cursor/Cursor.exe',)),
    'LM Studio': (('lms',), ('AppData/Local/Programs/LM Studio/LM Studio.exe', '.lmstudio/bin/lms.exe')),
    'Windsurf': (('windsurf',), ('AppData/Local/Programs/Windsurf/Windsurf.exe',)),
    'Gemini CLI': (('gemini',), ('AppData/Roaming/npm/gemini.cmd',)),
    'OpenCode': (('opencode',), ('AppData/Local/Programs/OpenCode/OpenCode.exe',)),
}
DEFAULTS = ('Codex', 'Claude')
KEY = 'keytap-away'


def scan(home=None, folders=None):
    home = home or Path.home()
    if folders is None:
        folders = []
        for value in os.get_exec_path():
            folder = Path(value.strip('"'))
            if folder.is_absolute() and len(folder.drive) == 2:
                folders.append(folder)
    names = set()
    for folder in dict.fromkeys(folders):
        for name, (commands, _) in CLIENTS.items():
            if name not in names and any((folder / (cmd + ext)).is_file()
                                         for cmd in commands for ext in ('.exe', '.cmd', '.bat')):
                names.add(name)
    for name, (_, paths) in CLIENTS.items():
        if any((home / path).is_file() for path in paths):
            names.add(name)
    return [n for n in CLIENTS if n in names]


def canonical(name):
    name = name.strip()
    if not valid_agent(name):
        raise ValueError('Start with a letter. Use up to 40 letters, numbers, spaces, dots, hyphens or underscores.')
    return next((n for n in CLIENTS if name.casefold() == n.casefold()), name)


def choices(found, saved):
    items = []
    for name in (*DEFAULTS, *found, *saved):
        if valid_agent(name) and name.casefold() not in {n.casefold() for n in items}:
            items.append(canonical(name))
    return items


def interpreter():
    if not getattr(sys, 'frozen', False):
        return sys.executable
    # Prefer an absolute interpreter. An MCP host can start in an arbitrary repository.
    for root in (Path.home() / 'AppData/Local/Programs/Python', Path(os.environ.get('ProgramFiles', 'C:/Program Files'))):
        for minor in range(15, 9, -1):
            path = root / f'Python3{minor}' / 'python.exe'
            if path.is_file():
                return str(path)
    return 'python'


def command(name):
    if not valid_agent(name):
        raise ValueError('Choose an agent first.')
    return [interpreter(), '-I', str(Path(__file__).with_name('away_agent.py').resolve()), name]


def config(name):
    exe, *args = command(name)
    if name == 'Codex':
        return ('[mcp_servers.keytap_away]\ncommand = ' + json.dumps(exe, ensure_ascii=False)
                + '\nargs = ' + json.dumps(args, ensure_ascii=False) + '\ntool_timeout_sec = 45\n')
    entry = {'command': exe, 'args': args}
    if name == 'VS Code':
        data = {'servers': {KEY: {'type': 'stdio', **entry}}}
    elif name == 'OpenCode':
        data = {'mcp': {'servers': {KEY: {'type': 'local', 'command': [exe, *args]}}}}
    else:
        data = {'mcpServers': {KEY: entry}}
    return json.dumps(data, indent=2, ensure_ascii=False) + '\n'


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Duplicate JSON keys.')
    return result


def antigravity_config():
    return Path.home() / '.gemini' / 'config' / 'mcp_config.json'


def add_antigravity(path):
    """Called only after confirmation. Refuse links, conflicts and unsupported JSON."""
    from PySide6.QtCore import QSaveFile, QIODevice
    entry = json.loads(config('Antigravity'))['mcpServers'][KEY]
    if not Path(entry['command']).is_absolute() or not Path(entry['args'][1]).is_file():
        raise ValueError('Check Python and the connector path.')
    for part in (path.parent.parent, path.parent, path):
        if part.is_symlink() or (part.exists() and
                getattr(part.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError('Use a regular configuration file.')
    if not path.parent.is_dir() or path.exists() and (
            not path.is_file() or path.stat().st_size > 1024 * 1024 or path.stat().st_nlink != 1):
        raise ValueError('Unsupported location.')
    before = path.read_bytes() if path.exists() else None
    data = json.loads(before.decode('utf-8-sig'), object_pairs_hook=_unique) if before is not None else {}
    if not isinstance(data, dict) or not isinstance(data.setdefault('mcpServers', {}), dict):
        raise ValueError('Unsupported configuration.')
    servers = data['mcpServers']
    if KEY in servers:
        if servers[KEY] != entry:
            raise ValueError('A different connector is already registered.')
        return False
    servers[KEY] = entry
    encoded = (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode()
    output = QSaveFile(str(path))
    output.setDirectWriteFallback(False)
    if not output.open(QIODevice.WriteOnly):
        raise OSError('Cannot open Antigravity settings.')
    try:
        if output.write(encoded) != len(encoded) or (path.read_bytes() if path.exists() else None) != before:
            raise OSError('Configuration changed.')
        if not output.commit():
            raise OSError('Could not save configuration.')
    except Exception:
        output.cancelWriting()
        raise
    return True
