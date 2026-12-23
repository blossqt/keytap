"""Keytap's logic, without the keyboard: codes, sequences, matching, the vault.

    %LOCALAPPDATA%\\KeytapBuild\\venv\\Scripts\\python.exe tests\\test_core.py

The vault tests run against tests/fake_bw.py, and - for the answers it gives
while signed out - the real bundled bw.exe, if bootstrap.ps1 has fetched it.
"""

import ctypes
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'app'))

from keytap import focus, hello, hotkeys, matching, sequence, totp, typer, vault  # noqa: E402
from keytap.vault import Bitwarden, Login, NotSignedIn, VaultError  # noqa: E402
from keytap.win32 import WindowInfo  # noqa: E402

RFC_SHA1 = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'          # "12345678901234567890"


def item(id, name, username='', password='', uris=(), totp_key='', fields=(), reprompt=0, type=1,
         favorite=False):
    return {'object': 'item', 'id': id, 'organizationId': None, 'folderId': None, 'type': type,
            'reprompt': reprompt, 'name': name, 'notes': None, 'favorite': favorite,
            'fields': [{'name': n, 'value': v, 'type': t, 'linkedId': None} for n, v, t in fields],
            'login': {'uris': [{'match': None, 'uri': u} for u in uris], 'username': username or None,
                      'password': password or None, 'totp': totp_key or None, 'fido2Credentials': []}
            if type == 1 else None,
            'collectionIds': [], 'revisionDate': '2026-10-01T00:00:00.000Z',
            'creationDate': '2026-10-01T00:00:00.000Z', 'deletedDate': None}


def window(exe='steam.exe', title='Steam', path=None):
    return WindowInfo(hwnd=1, title=title, class_name='X', pid=1,
                      exe_path=path or (f'C:\\Program Files\\App\\{exe}' if exe else ''))


class TotpTests(unittest.TestCase):
    def test_rfc6238_vectors(self):
        uri = f'otpauth://totp/x?secret={RFC_SHA1}&digits=8'
        self.assertEqual(totp.code(uri, at=59), '94287082')
        self.assertEqual(totp.code(uri, at=1111111109), '07081804')
        self.assertEqual(totp.code(uri, at=20000000000), '65353130')
        sha256 = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQGEZA'
        self.assertEqual(totp.code(f'otpauth://totp/x?secret={sha256}&digits=8&algorithm=SHA256', at=59),
                         '46119246')

    def test_bare_secret_with_spaces_is_six_digits(self):
        self.assertEqual(totp.code('gezd gnbv gy3t qojq gezd gnbv gy3t qojq', at=59), '287082')

    def test_steam(self):
        code = totp.code('steam://' + RFC_SHA1, at=59)
        self.assertEqual(len(code), 5)
        self.assertTrue(set(code) <= set('23456789BCDFGHJKMNPQRTVWXY'))

    def test_bad_keys(self):
        for key in ('', 'not base32!', 'otpauth://totp/x?digits=6'):
            with self.assertRaises(totp.TotpError):
                totp.code(key)


class SequenceTests(unittest.TestCase):
    login = Login('1', 'Steam', 'gaben', 'p{a}ss', totp=RFC_SHA1, fields=(('PIN', '1234'),))

    def steps(self, text):
        return sequence.compile(text, self.login, lambda: '123456')

    def test_default(self):
        self.assertEqual(self.steps(sequence.DEFAULT),
                         [('text', 'gaben'), ('key', 0x09), ('text', 'p{a}ss'), ('key', 0x0D)])

    def test_braces_repeat_delay_and_fields(self):
        self.assertEqual(self.steps('{{}x{}}{TAB 2}{DELAY 250}{DELAY=40}{FIELD:pin}{SPACE}{TOTP}'),
                         [('text', '{x}'), ('key', 9), ('key', 9), ('delay', 250), ('keydelay', 40),
                          ('text', '1234 123456')])

    def test_clearfield(self):
        self.assertEqual(self.steps('{CLEARFIELD}'), [('key', 0x24), ('chord', (0x10, 0x23)), ('key', 0x2E)])

    def test_errors(self):
        for text in ('{NOPE}', '{TAB x}', '{DELAY 99999}', '{FIELD:missing}', 'a{b'):
            with self.assertRaises(sequence.SequenceError, msg=text):
                self.steps(text)
        self.assertTrue(sequence.check('{NOPE}'))
        self.assertEqual(sequence.check(sequence.DEFAULT), '')

    def test_no_totp(self):
        with self.assertRaises(sequence.SequenceError):
            sequence.compile('{TOTP}', Login('2', 'X', 'u', 'p'), lambda: '1')

    def test_from_password_box(self):
        self.assertEqual(sequence.from_password_box(sequence.DEFAULT), '{PASSWORD}{ENTER}')
        self.assertEqual(sequence.from_password_box('{USERNAME}{ENTER}{DELAY 900}{PASSWORD}{ENTER}'),
                         '{PASSWORD}{ENTER}')
        self.assertEqual(sequence.from_password_box('{PASSWORD}{TAB}{TOTP}'), '{PASSWORD}{TAB}{TOTP}')

    def test_from_identifier_box(self):
        self.assertEqual(sequence.from_identifier_box('{USERNAME}{TAB}{PASSWORD}{ENTER}'), '{USERNAME}{ENTER}')
        self.assertEqual(sequence.from_identifier_box('{USERNAME}{TAB}{PASSWORD}'), '{USERNAME}')
        self.assertEqual(sequence.from_identifier_box('{PASSWORD}{ENTER}'), '{PASSWORD}{ENTER}')

    def test_for_login(self):
        self.assertEqual(sequence.for_login(Login('3', 'PIN only', '', 'p'), sequence.DEFAULT), '{PASSWORD}{ENTER}')
        own = Login('4', 'X', 'u', 'p', fields=(('AutoType', '{PASSWORD}{ENTER}'),))
        self.assertEqual(sequence.for_login(own, sequence.DEFAULT), '{PASSWORD}{ENTER}')


class MatchingTests(unittest.TestCase):
    def test_a_big_vault_is_matched_quickly(self):
        # 3,000 logins took 210 ms on Keytap's window thread each time a login box got the
        # keyboard, or the hotkey opened the picker: a regular expression compiled per login.
        import time
        logins = [Login(str(n), f'Steam {n}', f'user{n}', 'pw', uris=(f'https://site{n % 40}.example.com/login',))
                  for n in range(3000)]
        started = time.perf_counter()
        found = matching.find(window('steam.exe', 'Steam'), logins, {})
        self.assertLess(time.perf_counter() - started, 0.1)
        self.assertEqual(len(found), 3000, 'each named for the program')

    def test_whole_words_as_before(self):
        for word, text, whole in (('steam', 'steam (alt)', True), ('steam', 'steamy', False), ('team', 'steam', False),
                                  ('bank', 'my bank', True), ('', 'anything', False), ('a_b', 'x a_b y', True),
                                  ('a', 'é a', True), ('a', 'éa', False), ('a', 'a_', False), ('git', 'git-hub', True),
                                  ('hub', 'github hub', True)):
            self.assertEqual(matching._word_in(word, text), whole, (word, text))

    def test_uris(self):
        w = window('steam.exe', 'Sign in to Steam', 'C:\\Games\\Steam\\steam.exe')
        self.assertTrue(matching.uri_matches('app://steam.exe', w))
        self.assertTrue(matching.uri_matches('APP://Steam', w))
        self.assertTrue(matching.uri_matches('app://C:/Games/Steam/steam.exe', w))
        self.assertTrue(matching.uri_matches('app://Steam\\steam.exe', w))
        self.assertTrue(matching.uri_matches('steam.exe', w))
        self.assertTrue(matching.uri_matches('title://sign in to', w))
        self.assertTrue(matching.uri_matches('title://Sign in*Steam', w))
        self.assertFalse(matching.uri_matches('title://Sign in*Epic', w))
        self.assertFalse(matching.uri_matches('app://C:/Other/steam.exe', w))
        self.assertFalse(matching.uri_matches('https://store.steampowered.com', w))

    def test_find_and_sure_choice(self):
        w = window('steam.exe', 'Steam')
        a = Login('a', 'Steam', 'me', 'x', uris=('app://steam.exe',))
        b = Login('b', 'Steam (alt)', 'alt', 'y')
        c = Login('c', 'Valve store', 'me', 'z', uris=('https://store.steampowered.com',))
        d = Login('d', 'Unrelated', 'me', 'w')
        found = matching.find(w, [d, c, b, a], {})
        self.assertEqual([(m.login.id, m.strength) for m in found], [('a', 'uri'), ('b', 'hint')])
        self.assertIs(matching.sure_choice(found), a)
        # A remembered choice wins over the URI.
        found = matching.find(w, [d, c, b, a], {'steam.exe': 'b'})
        self.assertIs(matching.sure_choice(found), b)
        # Two URI matches and nothing remembered: ask.
        e = Login('e', 'Steam 2', 'two', 'v', uris=('app://steam.exe',))
        self.assertIsNone(matching.sure_choice(matching.find(w, [a, e], {})))
        # Hints alone never type by themselves.
        self.assertIsNone(matching.sure_choice(matching.find(w, [b], {})))

    def test_remembered_for_a_website(self):
        w = window('Riot Client.exe', 'Riot Client')
        main = Login('a', 'Riot (main)', 'main', 'x', uris=('https://auth.riotgames.com/login',))
        alt = Login('b', 'Valorant alt', 'alt', 'y', uris=('playvalorant.com',))       # the same account, by Riot
        never = Login('c', 'Riot old', 'old', 'z', uris=('https://riotgames.com',), uri_match=(matching.NEVER,))
        other = Login('d', 'GitHub', 'me', 'w', uris=('https://github.com',))
        self.assertEqual(matching.main_site(main), 'riotgames.com')
        self.assertEqual(matching.main_site(Login('e', 'Notes', 'me', 'v')), '')
        links = {matching.link_key(w): matching.SITE_LINK + 'riotgames.com'}
        found = matching.find(w, [main, alt, never, other], links)
        self.assertEqual([m.login.id for m in found if m.strength == matching.LINKED], ['a', 'b'])
        self.assertNotIn('c', [m.login.id for m in found], 'set to never match')
        self.assertIsNone(matching.sure_choice(found), 'two accounts there: the picker asks')
        self.assertIs(matching.sure_choice(matching.find(w, [main, other], links)), main, 'one: typed at once')
        # On a page of that website in the program, it still counts.
        page = matching.find(w, [main, alt, other], links, 'https://auth.riotgames.com/authorize')
        self.assertEqual([m.login.id for m in page if m.strength == matching.LINKED], ['a', 'b'])

    def test_same_site_as_the_remembered_login(self):
        # Steam's sign-in is steamwebhelper.exe; its logins are saved for its websites.
        w = window('steamwebhelper.exe', 'Sign in to Steam')
        mine = Login('v', 'store.steampowered.com', 'viridaria', 'x', uris=('https://store.steampowered.com',))
        alt = Login('o', 'store.steampowered.com', 'alt', 'y', uris=('https://store.steampowered.com/login',))
        community = Login('c', 'Steam Community', 'third', 'z', uris=('https://steamcommunity.com',))
        unrelated = Login('u', 'GitHub', 'me', 'q', uris=('https://github.com',))
        logins = [unrelated, community, alt, mine]
        found = matching.find(w, logins, {'steamwebhelper.exe': 'v'})
        self.assertEqual([(m.login.id, m.strength) for m in found], [('v', 'linked'), ('c', 'site'), ('o', 'site')])
        self.assertIs(matching.sure_choice(found), mine, 'the remembered one is still typed straight away')
        # Nothing remembered and no app:// URI: nothing to say which site, so no site matches.
        self.assertEqual(matching.find(w, logins, {}), [])

    def test_site_of(self):
        self.assertEqual(matching.site_of('https://store.steampowered.com/login'), 'steampowered.com')
        self.assertEqual(matching.site_of('steamcommunity.com'), 'steamcommunity.com')
        self.assertEqual(matching.site_of('https://login.example.co.uk/x'), 'example.co.uk')
        self.assertEqual(matching.site_of('http://192.168.1.1:8080'), '192.168.1.1')
        for not_a_site in ('app://steam.exe', 'steam.exe', 'title://Sign in.', 'androidapp://com.valvesoftware',
                           'localhost', ''):
            self.assertEqual(matching.site_of(not_a_site), '', not_a_site)

    def test_site_hint_in_browser(self):
        w = window('chrome.exe', 'Sign in to GitHub · GitHub - Google Chrome')
        g = Login('g', 'Work account', 'me', 'x', uris=('https://github.com/login',))
        self.assertEqual([m.strength for m in matching.find(w, [g], {})], ['hint'])

    def test_link_keys(self):
        self.assertEqual(matching.link_key(window('steam.exe', 'Steam')), 'steam.exe')
        self.assertEqual(matching.link_key(window('mstsc.exe', 'server1 - Remote Desktop Connection')),
                         'mstsc.exe|server1 - Remote Desktop Connection')
        self.assertEqual(matching.describe(window('steam.exe', 'Steam')), 'steam.exe')
        # On a web page, by its website: the program could be showing any.
        claude, page = window('claude.exe', 'Claude'), 'https://www.instagram.com/accounts/login/?next=%2F'
        self.assertEqual(matching.link_key(claude, page), 'claude.exe|site:instagram.com')
        self.assertEqual(matching.describe(claude, page), 'instagram.com')
        self.assertEqual(matching.link_key(claude, 'http://localhost:3000/'), 'claude.exe', 'no website: the program')

    def test_web_page_in_a_program(self):
        # Claude's desktop app has a browser of its own, where Bitwarden's extension can't help.
        claude, page = window('claude.exe', 'Claude'), 'https://www.instagram.com/accounts/login/'
        one = Login('1', 'www.instagram.com', 'sam_example', 'a', uris=('https://www.instagram.com/',))
        two = Login('2', 'Instagram', 'blossqt', 'b', uris=('instagram.com',))
        app = Login('3', 'com.instagram.android', 'sam_example', 'c',
                    uris=('android://hash@com.instagram.android',))
        claude_login = Login('4', 'Claude', 'me', 'd', uris=('https://claude.ai',))
        other = Login('5', 'GitHub', 'blossqt', 'e', uris=('https://github.com',))
        logins = [other, claude_login, app, two, one]
        found = matching.find(claude, logins, {}, page)
        self.assertEqual([(m.login.id, m.strength) for m in found], [('2', 'page'), ('1', 'page'), ('3', 'hint')],
                         "the page's website, not the program's name")
        self.assertIsNone(matching.sure_choice(found), 'two accounts there: ask')
        self.assertIs(matching.sure_choice(matching.find(claude, [one, app, other], {}, page)), one,
                      'one login for the website: typed, as Bitwarden fills it in a browser')
        # Remembered for the website, not for every page in the program.
        links = {'claude.exe|site:instagram.com': '2'}
        self.assertIs(matching.sure_choice(matching.find(claude, logins, links, page)), two)
        github = matching.find(claude, logins, links, 'https://github.com/login')
        self.assertEqual([(m.login.id, m.strength) for m in github], [('5', 'page')])
        # Off the page - Claude's own chat box, say - the program goes by its name, as before.
        self.assertEqual([(m.login.id, m.strength) for m in matching.find(claude, logins, links)], [('4', 'hint')])
        # Steam's websites are one account.
        steam = Login('6', 'Steam', 'v', 'f', uris=('https://store.steampowered.com',))
        self.assertEqual([m.strength for m in matching.find(claude, [steam], {}, 'https://steamcommunity.com/login')],
                         ['page'])

    def test_match_detection_set_in_bitwarden(self):
        claude = window('claude.exe', 'Claude')

        def on(page, *logins):
            return sorted(m.login.id for m in matching.find(claude, list(logins), {}, page) if m.strength == 'page')
        base = Login('b', 'GitHub', 'me', 'x', uris=('https://github.com',))
        never = Login('n', 'GitHub old', 'old', 'x', uris=('https://github.com',), uri_match=(matching.NEVER,))
        host = Login('h', 'Gist', 'g', 'x', uris=('https://gist.github.com',), uri_match=(matching.HOST,))
        starts = Login('s', 'Enterprise', 'e', 'x', uris=('https://github.com/enterprises/acme',),
                       uri_match=(matching.STARTS_WITH,))
        exact = Login('e', 'Exact', 'x', 'x', uris=('https://github.com/login',), uri_match=(matching.EXACT,))
        regex = Login('r', 'Regex', 'r', 'x', uris=(r'^https://(www\.)?github\.com/log',), uri_match=(matching.REGEX,))
        everyone = (base, never, host, starts, exact, regex)
        self.assertEqual(on('https://github.com/login', *everyone), ['b', 'e', 'r'])
        self.assertEqual(on('https://gist.github.com/auth', *everyone), ['b', 'h'])
        self.assertEqual(on('https://github.com/enterprises/acme/sso', *everyone), ['b', 's'])
        self.assertEqual(on('https://github.com/login?return_to=x', *everyone), ['b', 'r'], 'exact is exact')
        broken = Login('x', 'Broken', 'x', 'x', uris=('([',), uri_match=(matching.REGEX,))
        self.assertEqual(on('https://github.com/', broken), [], 'a broken expression matches nothing')
        # Never also keeps a login out of "the same website" and the hints.
        w = window('steamwebhelper.exe', 'Sign in to Steam')
        mine = Login('v', 'store.steampowered.com', 'v', 'x', uris=('https://store.steampowered.com',))
        hidden = Login('o', 'Steam alt', 'o', 'y', uris=('https://store.steampowered.com',),
                       uri_match=(matching.NEVER,))
        found = matching.find(w, [mine, hidden], {'steamwebhelper.exe': 'v'})
        self.assertEqual([(m.login.id, m.strength) for m in found], [('v', 'linked')], 'not another account there')
        # From the vault: each address's setting, in step with the addresses.
        item = {'type': 1, 'id': 'i', 'name': 'n', 'login': {'uris': [
            {'uri': 'https://a.example.com', 'match': 1}, {'uri': 'https://b.example.com', 'match': None},
            {'uri': ''}, {'uri': 'app://x.exe', 'match': 5}]}}
        login = Login.from_item(item)
        self.assertEqual(login.uris, ('https://a.example.com', 'https://b.example.com', 'app://x.exe'))
        self.assertEqual(login.uri_match, (1, None, 5))

    def test_websites_that_share_one_account(self):
        claude = window('claude.exe', 'Claude')
        google = Login('g', 'Google', 'me', 'x', uris=('https://accounts.google.com',))
        riot = Login('r', 'Riot', 'me', 'x', uris=('https://auth.riotgames.com',))
        xbox = Login('m', 'Microsoft', 'me', 'x', uris=('https://login.live.com',))
        logins = [google, riot, xbox]
        for page, wanted in (('https://www.youtube.com/signin', 'g'), ('https://playvalorant.com/en-us/', 'r'),
                             ('https://www.xbox.com/en-US/auth/msa', 'm'), ('https://www.minecraft.net/login', 'm')):
            self.assertEqual([m.login.id for m in matching.find(claude, logins, {}, page) if m.strength == 'page'],
                             [wanted], page)
        # Only for base-domain matching, as in Bitwarden.
        exact = Login('e', 'Google', 'me', 'x', uris=('https://accounts.google.com',), uri_match=(matching.HOST,))
        self.assertEqual(matching.find(claude, [exact], {}, 'https://www.youtube.com/signin'), [])

    def test_the_login_just_typed_goes_first(self):
        # Google's username page, then its password page: the account chosen first is offered first.
        claude, page = window('claude.exe', 'Claude'), 'https://accounts.google.com/v3/signin/challenge/pwd'
        main = Login('m', 'Google', 'main@gmail.com', 'x', uris=('https://accounts.google.com',))
        alt = Login('a', 'Google (alt)', 'alt@gmail.com', 'y', uris=('https://accounts.google.com',))
        found = matching.find(claude, [main, alt], {'claude.exe|site:google.com': 'm'}, page, just='a')
        self.assertEqual([(m.login.id, m.strength) for m in found], [('a', 'just'), ('m', 'linked')])
        self.assertIs(matching.sure_choice(found), alt)
        self.assertIsNone(matching.sure_choice(matching.find(claude, [main, alt], {}, page)), 'otherwise: ask')

    def test_pages_a_program_serves_itself(self):
        # Steam draws its own screens as web pages from steamloopback.host: the program decides, as before.
        w = window('steamwebhelper.exe', 'Sign in to Steam')
        mine = Login('v', 'store.steampowered.com', 'viridaria', 'x', uris=('https://store.steampowered.com',))
        for page in ('https://steamloopback.host/index.html', 'http://localhost:5173/login',
                     'https://127.0.0.1:52144/rso', 'https://ui.app.localhost/'):
            self.assertEqual(matching.page_site(page), '', page)
            self.assertEqual(matching.link_key(w, page), 'steamwebhelper.exe', page)
            found = matching.find(w, [mine], {'steamwebhelper.exe': 'v'}, page)
            self.assertEqual([(m.login.id, m.strength) for m in found], [('v', 'linked')], page)
        # A private address is no website, and not this PC's own page either: ask.
        found = matching.find(w, [mine], {'steamwebhelper.exe': 'v'}, 'http://192.168.1.20/')
        self.assertEqual([(m.login.id, m.strength) for m in found], [('v', 'hint')])
        self.assertEqual(matching.page_site('https://www.instagram.com/x'), 'instagram.com')
        self.assertEqual(matching.page_site('https://8.8.8.8/'), '8.8.8.8')

    def test_choice_remembered_for_the_program_before(self):
        # Remembered for discord.exe before Keytap knew Discord's page: still used on discord.com,
        discord = window('discord.exe', 'Discord')
        main = Login('d', 'Discord', 'main', 'x', uris=('https://discord.com',))
        alt = Login('a', 'Discord alt', 'alt', 'y', uris=('https://discord.com/login',))
        found = matching.find(discord, [alt, main], {'discord.exe': 'd'}, 'https://discord.com/login')
        self.assertIs(matching.sure_choice(found), main)
        # but never on another website the program shows.
        claude = window('claude.exe', 'Claude')
        insta = Login('i', 'Instagram', 'me', 'z', uris=('https://instagram.com',))
        github = Login('g', 'GitHub', 'me', 'q', uris=('https://github.com',))
        found = matching.find(claude, [insta, github], {'claude.exe': 'i'}, 'https://github.com/login')
        self.assertEqual([(m.login.id, m.strength) for m in found], [('g', 'page')])


    def test_a_program_or_title_alone_is_a_suggestion_on_a_web_page(self):
        claude, page = window('claude.exe', 'Claude'), 'https://www.example.org/login'
        by_program = Login('p', 'Desktop', 'me', 'x', uris=('app://claude.exe',))
        by_title = Login('t', 'Titled', 'me', 'x', uris=('title://Claude',))
        mine = Login('a', 'Account', 'me', 'x', uris=('https://example.org',))
        for one in (by_program, by_title):
            found = matching.find(claude, [one], {}, page)
            self.assertEqual([m.strength for m in found], ['hint'])
            self.assertIsNone(matching.sure_choice(found))
            self.assertIs(matching.sure_choice(matching.find(claude, [one], {})), one, 'off any page: as before')
        # A login saved for the page goes first, and is the one typed.
        found = matching.find(claude, [by_program, mine], {}, page)
        self.assertEqual([(m.login.id, m.strength) for m in found], [('a', 'page'), ('p', 'hint')])
        self.assertIs(matching.sure_choice(found), mine)
        # Saved for the page as well as tied to the program: the page's, and sure.
        both = Login('b', 'Both', 'me', 'x', uris=('app://claude.exe', 'https://example.org'))
        found = matching.find(claude, [both], {}, page)
        self.assertEqual([m.strength for m in found], ['page'])
        self.assertIs(matching.sure_choice(found), both)
        # Remembered for the page's website: sure.
        found = matching.find(claude, [by_program], {'claude.exe|site:example.org': 'p'}, page)
        self.assertIs(matching.sure_choice(found), by_program)

    def test_a_browser_on_an_unknown_website_never_types_by_itself(self):
        chrome = window('chrome.exe', 'Sign in')
        tied = Login('p', 'Tied', 'me', 'x', uris=('app://chrome.exe',))
        titled = Login('t', 'Titled', 'me', 'x', uris=('title://Sign in',))
        links = {matching.link_key(chrome): 'p'}
        for page in ('', matching.UNREADABLE_PAGE, 'http://localhost:8000/', 'http://192.168.1.1/login'):
            self.assertTrue(matching.unsure_place(chrome, page), page)
            for logins, remembered in (([tied], links), ([titled], {}), ([tied], {}),
                                       ([titled], {matching.link_key(chrome): matching.SITE_LINK + 'example.org'})):
                found = matching.find(chrome, logins, remembered, page)
                self.assertEqual([m.strength for m in found], ['hint'], page)
                self.assertIsNone(matching.sure_choice(found), page)
            self.assertIsNone(matching.sure_choice(matching.find(chrome, [tied], {}, page, just='p')), page)
        self.assertFalse(matching.unsure_place(chrome, 'https://example.org/'))

    def test_a_page_that_gives_no_address(self):
        claude, page = window('claude.exe', 'Claude'), matching.UNREADABLE_PAGE
        tied = Login('p', 'Tied', 'me', 'x', uris=('app://claude.exe',))
        other = Login('o', 'Another', 'me', 'x')
        self.assertEqual(matching.page_site(page), '')
        self.assertEqual(matching.link_key(claude, page), 'claude.exe')
        self.assertEqual(matching.describe(claude, page), 'claude.exe', 'the marker is never shown')
        for links in ({}, {'claude.exe': 'p'}, {'claude.exe': 'o'}):
            found = matching.find(claude, [tied, other], links, page)
            self.assertTrue(found)
            self.assertEqual({m.strength for m in found}, {'hint'})
            self.assertIsNone(matching.sure_choice(found))

    def test_other_accounts_still_suggested_beside_a_suggestion(self):
        chrome = window('chrome.exe', 'Sign in')
        mine = Login('v', 'Store', 'one', 'x', uris=('app://chrome.exe', 'https://store.steampowered.com'))
        alt = Login('o', 'Alternate', 'two', 'y', uris=('https://steamcommunity.com',))
        for window_, page in ((chrome, ''), (window('steamwebhelper.exe', 'Sign in'), matching.UNREADABLE_PAGE)):
            found = matching.find(window_, [alt, mine], {matching.link_key(window_): 'v'}, page)
            self.assertEqual([(m.login.id, m.strength) for m in found], [('v', 'hint'), ('o', 'site')])

    def test_the_public_suffix_list(self):
        for address, site in (
                ('https://one.github.io/login', 'one.github.io'), ('https://a.two.github.io', 'two.github.io'),
                ('https://one.vercel.app', 'one.vercel.app'), ('https://github.io', 'github.io'),
                ('https://x.y.example.com.', 'example.com'), ('HTTPS://WWW.Example.CO.UK/', 'example.co.uk'),
                ('https://co.uk', 'co.uk'), ('https://a.b.c.ck', 'b.c.ck'), ('https://c.ck', 'c.ck'),
                ('https://a.www.ck', 'www.ck'), ('https://a.city.kobe.jp', 'city.kobe.jp'),
                ('https://a.b.kobe.jp', 'a.b.kobe.jp'), ('https://a.example.invalidtld', 'example.invalidtld'),
                ('https://www.食狮.公司.cn', '食狮.公司.cn'), ('https://www.xn--85x722f.xn--55qx5d.cn',
                                                          'xn--85x722f.xn--55qx5d.cn'),
                ('https://10.1.2.3/', '10.1.2.3')):
            self.assertEqual(matching.site_of(address), site, address)
        for group in matching._SAME_SITES:
            for site in group:
                self.assertEqual(matching.site_of(site), site)
        login = Login('g', 'Pages', 'me', 'x', uris=('https://one.github.io',))
        claude = window('claude.exe', 'Claude')
        self.assertEqual(matching.find(claude, [login], {}, 'https://other.github.io/'), [])

    def test_the_name_hinted_at_is_the_registered_one(self):
        for address, name in (('https://github.com/login', 'github'), ('https://login.example.co.uk/x', 'example'),
                              ('gmail.com', 'gmail'), ('https://accounts.google.com', 'google'),
                              ('https://one.github.io', 'one'), ('https://a.two.vercel.app', 'two'),
                              ('https://github.io', ''), ('https://www.github.io', ''), ('steam', 'steam'),
                              ('http://localhost:80/', 'localhost'), ('http://10.0.0.1/', ''), ('www', '')):
            self.assertEqual(matching._site_name(address), name, address)
        login = Login('g', 'GitHub', 'me', 'x', uris=('https://github.com',))
        self.assertEqual(matching.find(window('claude.exe', 'Claude'), [login], {}, 'https://other.github.io/'), [])

    def test_without_the_list_a_website_is_the_whole_host(self):
        saved = matching.PSL_FILE
        folder = Path(tempfile.mkdtemp())
        try:
            (folder / 'short.dat').write_text('com\n', encoding='utf-8')       # cut short
            for path in (folder / 'missing.dat', folder / 'short.dat'):
                matching.PSL_FILE = path
                matching._suffix_rules.cache_clear()
                matching.site_of.cache_clear()
                matching._site_name.cache_clear()
                self.assertEqual(matching.site_of('https://login.example.com/x'), 'login.example.com')
        finally:
            matching.PSL_FILE = saved
            matching._suffix_rules.cache_clear()
            matching.site_of.cache_clear()
            matching._site_name.cache_clear()
            shutil.rmtree(folder, ignore_errors=True)


    def test_which_addresses_ask(self):
        app_ = window('claude.exe', 'Claude')
        self.assertEqual(matching.page_site('https://[2606:4700::1111]/x'), '2606:4700::1111')
        self.assertEqual(matching.page_site('http://[::1]:80/'), '')
        v6 = Login('6', 'Six', 'me', 'x', uris=('https://[2606:4700::1111]/',))
        self.assertIs(matching.sure_choice(matching.find(app_, [v6], {}, 'https://[2606:4700::1111]/in')), v6)
        for page, asks in (('http://intranet/', True), ('http://10.0.0.1/', True), ('http://[fd00::1]/', True),
                           ('http://localhost/', False), ('http://127.0.0.2/', False), ('http://[::1]/', False),
                           ('https://a.localhost/', False), ('https://steamloopback.host/', False), ('', False)):
            self.assertEqual(matching.unsure_place(app_, page), asks, page)

    def test_more_browsers(self):
        def of(exe, class_name):
            return WindowInfo(1, 'x', class_name, 1, f'C:\\x\\{exe}')
        for exe in ('floorp.exe', 'mullvadbrowser.exe', 'palemoon.exe', 'basilisk.exe', 'seamonkey.exe',
                    'chromium.exe', 'thorium.exe', 'duckduckgo.exe', 'sidekick.exe', 'whale.exe', 'browser.exe'):
            self.assertTrue(matching.unsure_place(of(exe, 'X'), ''), exe)
        self.assertTrue(matching.unsure_place(of('somefork.exe', 'MozillaWindowClass'), ''))
        self.assertFalse(matching.unsure_place(of('thunderbird.exe', 'MozillaWindowClass'), ''))

    def test_a_programs_or_websites_choice_on_a_page_needs_the_address_to_match(self):
        claude, page = window('claude.exe', 'Claude'), 'https://www.example.org/login'
        narrow = Login('n', 'Narrow', 'me', 'x', uris=('https://admin.example.org/',), uri_match=(matching.HOST,))
        for links in ({'claude.exe': 'n'}, {'claude.exe': 'site:example.org'},
                      {'claude.exe|site:example.org': 'site:example.org'}):
            found = matching.find(claude, [narrow], links, page)
            self.assertIsNone(matching.sure_choice(found), links)
        found = matching.find(claude, [narrow], {'claude.exe|site:example.org': 'n'}, page)
        self.assertIs(matching.sure_choice(found), narrow, 'chosen for this very website')


class FocusTests(unittest.TestCase):
    def test_login_names(self):
        for name in ('Username or email address', 'Email address', 'Phone number, username, or email', 'Password',
                     'login_field', ''):
            self.assertTrue(focus.is_login_name(name), name)
        for name in ('Address and search bar', 'Search', 'Message #general', 'Filter', 'URL'):
            self.assertFalse(focus.is_login_name(name), name)

    def test_what_page_a_box_is_on(self):
        class Element:
            CurrentControlType, CurrentFrameworkId = focus.UIA_DOCUMENT, 'Chrome'
            CurrentProcessId = 1

            def __init__(self, value):
                self.value = value

            def GetCurrentPattern(self, _):
                if isinstance(self.value, Exception):
                    raise self.value
                value = self.value

                class Pattern:
                    def QueryInterface(self, _):
                        return SimpleNamespace(CurrentValue=value)
                return Pattern()

        automation = SimpleNamespace(CreateAndCondition=lambda *a: None, CreatePropertyCondition=lambda *a: None)
        uia = SimpleNamespace(IUIAutomationValuePattern=None)
        gen = SimpleNamespace(UIAutomationClient=uia)
        with mock.patch.dict(sys.modules, {'comtypes': SimpleNamespace(gen=gen), 'comtypes.gen': gen}):
            def of(value):
                return focus.page_address(automation, Element(value))
            self.assertEqual(of('https://example.org/x'), 'https://example.org/x')
            for value in ('', 'about:blank', 'data:text/html,x', 'blob:https://example.org/1', 'javascript:void(0)',
                          OSError('no answer')):
                self.assertEqual(of(value), matching.UNREADABLE_PAGE, value)
            for value in ('file:///C:/app/index.html', 'app://-/index.html', 'tauri://localhost'):
                self.assertEqual(of(value), '', value)

        def fails(*_):
            raise OSError('no answer')
        self.assertEqual(focus.page_address(SimpleNamespace(CreateAndCondition=fails, CreatePropertyCondition=fails),
                                            Element('')), matching.UNREADABLE_PAGE, 'it would not say')

    def test_a_part_of_a_page_that_calls_itself_a_document(self):
        def document(value, name='', parent=None):
            pattern = SimpleNamespace(QueryInterface=lambda _: SimpleNamespace(CurrentValue=value))
            return SimpleNamespace(CurrentControlType=focus.UIA_DOCUMENT, CurrentFrameworkId='Chrome',
                                   CurrentProcessId=1, CurrentAutomationId=name, parent=parent,
                                   GetCurrentPattern=lambda _: pattern)
        walker = SimpleNamespace(GetParentElement=lambda element: element.parent)
        automation = SimpleNamespace(CreateAndCondition=lambda *a: None, CreatePropertyCondition=lambda *a: None,
                                     CreateTreeWalker=lambda _: walker)
        gen = SimpleNamespace(UIAutomationClient=SimpleNamespace(IUIAutomationValuePattern=None))
        with mock.patch.dict(sys.modules, {'comtypes': SimpleNamespace(gen=gen), 'comtypes.gen': gen}):
            def of(page):
                box = SimpleNamespace(CurrentControlType=focus.filling.UIA_EDIT, CurrentProcessId=1, parent=page)
                return focus.page_address(automation, box)
            page = document('https://example.org/', 'RootWebArea')
            self.assertEqual(of(document('', parent=document('', parent=page))), 'https://example.org/')
            self.assertEqual(of(document('Terms: read them', parent=page)), 'https://example.org/')
            self.assertEqual(of(document('', 'RootWebArea', parent=page)), matching.UNREADABLE_PAGE,
                             "a frame's own page is not passed over")
            self.assertEqual(of(document('')), matching.UNREADABLE_PAGE)
            self.assertEqual(of(None), '', 'on no page')

    def test_an_unreadable_page_is_noted_after_a_second_look(self):
        browser = WindowInfo(1, 'x', 'Chrome_WidgetWin_1', 10, r'C:\x\chrome.exe')
        for answers, kept in ((['', 'https://example.org/'], 'https://example.org/'),
                              ([matching.UNREADABLE_PAGE, 'https://example.org/'], 'https://example.org/'),
                              ([matching.UNREADABLE_PAGE, ''], matching.UNREADABLE_PAGE),
                              ([matching.UNREADABLE_PAGE] * 2, matching.UNREADABLE_PAGE)):
            with mock.patch.object(focus, 'page_address', side_effect=answers) as asked, \
                    mock.patch.object(focus.FieldWatcher, '_hold', return_value=None):
                self.assertEqual(focus.FieldWatcher._held_address(None, browser, (1, object()))[1], kept)
                self.assertEqual(asked.call_count, 2)

    def test_a_box_that_could_not_be_noted_in_a_chromium_window(self):
        chromium = WindowInfo(1, 'x', 'Chrome_WidgetWin_1', 10, r'C:\x\app.exe')
        native = WindowInfo(2, 'x', 'X', 20, r'C:\x\other.exe')

        def noted(window_, answer, failed=''):  # what page() says once hold() hears this
            watcher = SimpleNamespace(_held_page=None, current=lambda _: None, failed=failed,
                                      _request=lambda kind, w, then, **_: then(answer))
            focus.FieldWatcher.hold(watcher, window_, lambda: None)
            return focus.FieldWatcher.page(watcher, window_)

        self.assertEqual(noted(chromium, None), matching.UNREADABLE_PAGE, 'timed out')
        self.assertEqual(noted(native, None), matching.UNREADABLE_PAGE, 'timed out')
        self.assertEqual(noted(chromium, None, failed='no COM'), matching.UNREADABLE_PAGE)
        self.assertEqual(noted(native, None, failed='no COM'), '', 'or native programs would always ask')
        self.assertEqual(noted(chromium, (1, '')), '', 'noted: on no page')

        def fails(*_):
            raise OSError('no answer')
        broken = SimpleNamespace(CreateAndCondition=fails, CreatePropertyCondition=fails, GetFocusedElement=fails)
        nothing = SimpleNamespace(GetFocusedElement=lambda: None)
        with mock.patch.object(focus.time, 'sleep'):
            for window_ in (chromium, native):
                for held in ((1, object()), focus.FieldWatcher._hold(broken, window_)):
                    box, address = focus.FieldWatcher._held_address(broken, window_, held)
                    self.assertEqual(address, matching.UNREADABLE_PAGE)
                self.assertEqual(focus.FieldWatcher._held_address(nothing, window_, None), (None, ''))

    def test_typed_only_where_the_page_is_still_the_same(self):
        here = WindowInfo(1, 'x', 'X', 10, r'C:\x\app.exe')
        box = object()
        automation = SimpleNamespace(GetFocusedElement=lambda: box, CompareElements=lambda a, b: a is b)
        give = focus.FieldWatcher._give
        with mock.patch.object(focus, 'page_address', return_value='https://other.example.net/'):
            self.assertIsNone(give(automation, here, (1, box), 'https://example.org/'))
            self.assertIsNone(give(automation, here, (1, box), ''), 'chosen off any page')
            self.assertTrue(give(automation, here, (1, box)), 'nothing to compare with')
        with mock.patch.object(focus, 'page_address', return_value='https://www.example.org/2'):
            self.assertTrue(give(automation, here, (1, box), 'https://example.org/'))
        self.assertIsNone(give(automation, here, None, 'https://example.org/'), 'a website, and no box to see')
        for expected in ('', matching.UNREADABLE_PAGE, 'http://localhost/'):
            self.assertTrue(give(automation, here, None, expected), expected)

    def test_the_same_page(self):
        for now, then, same in (
                ('https://a.example.org/x', 'https://example.org/', True), ('', 'https://example.org/', False),
                ('https://example.org/', '', False), ('', '', True), ('http://localhost:3/', '', True),
                (matching.UNREADABLE_PAGE, '', False), ('', matching.UNREADABLE_PAGE, False),
                (matching.UNREADABLE_PAGE, matching.UNREADABLE_PAGE, True),
                ('http://192.168.1.2/b', 'http://192.168.1.2/a', True),
                ('http://192.168.1.3/', 'http://192.168.1.2/', False)):
            self.assertEqual(matching.same_page(now, then), same, (now, then))

    def test_keyboard_handed_back_only_to_the_same_box(self):
        class Automation:                       # UI Automation, as far as handing back goes
            def __init__(self, focused, moves=True):
                self.focused, self.moves = focused, moves

            def GetFocusedElement(self):
                return self.focused

            def CompareElements(self, a, b):
                return a is b

        class Element:
            def __init__(self, automation=None):
                self.automation = automation

            def SetFocus(self):
                if self.automation.moves:
                    self.automation.focused = self

        page, box = object(), Element()
        claude, other = WindowInfo(1, 'Claude', 'Chrome_WidgetWin_1', 10, r'C:\x\claude.exe'), \
            WindowInfo(2, 'Other', 'X', 20, r'C:\x\other.exe')
        same = Automation(box)
        self.assertTrue(focus.FieldWatcher._give(same, claude, (1, box)), 'still in the box')
        back = Automation(page)
        box.automation = back
        self.assertTrue(focus.FieldWatcher._give(back, claude, (1, box)), 'put back in the box')
        self.assertIs(back.focused, box)
        stuck = Automation(page, moves=False)    # Claude's app: the keyboard stays on its own page
        box.automation = stuck
        self.assertFalse(focus.FieldWatcher._give(stuck, claude, (1, box)), 'not typed somewhere else')
        self.assertTrue(focus.FieldWatcher._give(stuck, other, (1, box)), 'nothing noted for that window')
        self.assertTrue(focus.FieldWatcher._give(stuck, claude, None), 'nothing noted at all: as before')


class HelloTests(unittest.TestCase):
    def test_sealed_so_only_the_same_signature_opens_it(self):
        sealed = hello.seal('a made-up master password', b'signature' * 32)
        self.assertNotIn(b'made-up', sealed)
        self.assertEqual(hello.unseal(sealed, b'signature' * 32), 'a made-up master password')
        with self.assertRaises(hello.HelloError):
            hello.unseal(sealed, b'another one' * 32)

    def test_on_and_off_with_a_stand_in_for_windows_hello(self):
        folder = Path(tempfile.mkdtemp())
        saved = {k: os.environ.get(k) for k in ('KEYTAP_DEV', 'KEYTAP_FAKE_HELLO', 'KEYTAP_HELLO_FILE')}
        os.environ.update(KEYTAP_DEV='1', KEYTAP_FAKE_HELLO='yes', KEYTAP_HELLO_FILE=str(folder / 'hello.json'))
        try:
            self.assertFalse(hello.is_on())
            hello.turn_on('a made-up master password')
            self.assertTrue(hello.is_on())
            self.assertNotIn('made-up', (folder / 'hello.json').read_text())
            self.assertEqual(hello.password(), 'a made-up master password')
            os.environ['KEYTAP_FAKE_HELLO'] = 'cancel'
            with self.assertRaises(hello.HelloCancelled):
                hello.password()
            hello.turn_off()
            self.assertFalse(hello.is_on())
            with self.assertRaises(hello.HelloError):
                hello.password()
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            shutil.rmtree(folder, ignore_errors=True)

    def test_the_copy_of_the_logins_windows_hello_opens(self):
        from keytap.passkeys import Passkey
        folder = Path(tempfile.mkdtemp())
        saved = {k: os.environ.get(k) for k in ('KEYTAP_DEV', 'KEYTAP_FAKE_HELLO', 'KEYTAP_HELLO_FILE')}
        os.environ.update(KEYTAP_DEV='1', KEYTAP_FAKE_HELLO='yes', KEYTAP_HELLO_FILE=str(folder / 'hello.json'))
        key = Passkey(login_id='g', credential_id=b'\x01\x02', rp_id='github.com', user_handle=b'\xff', key=b'pkcs8')
        logins = [Login('g', 'GitHub', 'blossqt', 'made-up-password', totp='JBSWY3DP', uris=('https://github.com',),
                        uri_match=(None,), fields=(('pin', '1234'),), reprompt=True, hidden=frozenset({'pin'}),
                        passkeys=(key,)),
                  Login('n', 'Notes only')]
        try:
            logins_key = hello.turn_on('a made-up master password')
            hello.keep_logins(logins, 'me@example.com', logins_key)
            self.assertNotIn(b'made-up', hello.logins_store().read_bytes())
            opened = hello.open_seal()
            self.assertEqual(opened, ('a made-up master password', logins_key))
            self.assertEqual(hello.kept_logins('me@example.com', opened.logins_key), logins)
            self.assertIsNone(hello.kept_logins('someone@else.com', opened.logins_key), 'another account')
            self.assertIsNone(hello.kept_logins('me@example.com', os.urandom(32)), 'another key')
            # Turned on before there was a copy: Windows Hello's next opening makes its key.
            kept = json.loads((folder / 'hello.json').read_text())
            del kept['logins_key']
            (folder / 'hello.json').write_text(json.dumps(kept))
            fresh = hello.open_seal()
            self.assertEqual(fresh.password, 'a made-up master password')
            self.assertIsNone(hello.kept_logins('me@example.com', fresh.logins_key))
            self.assertEqual(hello.open_seal().logins_key, fresh.logins_key, 'kept from then on')
            hello.keep_logins(logins, 'me@example.com', fresh.logins_key)
            hello.turn_off()
            self.assertFalse(hello.logins_store().exists(), 'gone with Windows Hello')
        finally:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
            shutil.rmtree(folder, ignore_errors=True)


class HotkeyTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(hotkeys.parse('Ctrl+Alt+A'), (0x3, 0x41))
        self.assertEqual(hotkeys.normalize('alt+ctrl+shift+a'), 'Ctrl+Alt+Shift+A')
        self.assertEqual(hotkeys.normalize('F9'), 'F9')
        self.assertEqual(hotkeys.normalize('Meta+K'), 'Win+K')
        for bad in ('Shift+A', 'A', 'Ctrl+Nope', ''):
            with self.assertRaises(hotkeys.HotkeyError, msg=bad):
                hotkeys.parse(bad)


class TyperTests(unittest.TestCase):
    def test_input_struct_matches_windows(self):
        self.assertEqual(ctypes.sizeof(typer.INPUT), 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)


class FakeVaultTests(unittest.TestCase):
    password = 'correct horse battery staple'

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix='keytap-test-'))
        self.state = self.folder / 'vault.json'
        self.state.write_text(json.dumps({
            'email': 'test@example.com', 'password': self.password, 'signed_in': False, 'items': [
                item('1', 'Steam', 'gaben', 'hl3', uris=['app://steam.exe'], totp_key=RFC_SHA1,
                     fields=[('autotype', '{USERNAME}{TAB}{PASSWORD}{ENTER}', 0), ('flag', 'true', 2)],
                     reprompt=1, favorite=True),
                item('2', 'A card', type=3),
                item('3', 'No username', password='pin'),
            ]}), encoding='utf-8')
        os.environ['KEYTAP_FAKE_VAULT'] = str(self.state)
        os.environ['KEYTAP_FAKE_DELAY'] = '0'
        self.vault = Bitwarden([sys.executable, str(HERE / 'fake_bw.py')], self.folder / 'bw')

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def test_whole_journey(self):
        self.assertEqual(self.vault.status().state, 'unauthenticated')
        with self.assertRaises(NotSignedIn):
            self.vault.unlock(self.password)
        self.vault.set_server('https://vault.bitwarden.eu')
        self.assertEqual(self.vault.status().server, 'https://vault.bitwarden.eu')
        state = json.loads(self.state.read_text())
        state['signed_in'] = True
        self.state.write_text(json.dumps(state))
        with self.assertRaises(VaultError):
            self.vault.set_server('bitwarden.com')
        status = self.vault.status()
        self.assertEqual((status.state, status.email), ('locked', 'test@example.com'))

        with self.assertRaises(VaultError) as caught:
            self.vault.unlock('wrong')
        self.assertEqual(str(caught.exception), 'Invalid master password.')
        self.vault.unlock(self.password)
        self.assertEqual(self.vault.status().state, 'unlocked')
        logins = self.vault.logins()
        self.assertEqual([l.name for l in logins], ['Steam', 'No username'])
        steam = logins[0]
        self.assertEqual((steam.username, steam.password, steam.uris), ('gaben', 'hl3', ('app://steam.exe',)))
        self.assertTrue(steam.reprompt and steam.favorite)
        self.assertEqual(steam.sequence, '{USERNAME}{TAB}{PASSWORD}{ENTER}')
        self.assertEqual(steam.fields, (('autotype', '{USERNAME}{TAB}{PASSWORD}{ENTER}'),))
        self.assertNotIn('hl3', repr(steam))
        self.vault.sync()

        session = self.vault.take_session()
        self.vault.lock(session)
        self.assertEqual(self.vault.status().state, 'locked')
        with self.assertRaises(VaultError):
            self.vault.logins()
        log = (self.folder / 'vault.log').read_text()
        self.assertNotIn(self.password, log)      # never on a command line

    def test_saving_a_new_passkey(self):
        from keytap import passkeys
        state = json.loads(self.state.read_text())
        state['signed_in'] = True
        self.state.write_text(json.dumps(state))
        self.vault.unlock(self.password)
        request = passkeys.NewRequest(rp_id='github.com', client_data_hash=b'\0' * 32, user_id=b'user-1',
                                      rp_name='GitHub', user_name='gaben', algorithms=(passkeys.ES256,))
        key = passkeys.make(request)
        record = passkeys.record(key)
        made = self.vault.add_passkey(record, name='GitHub', site='github.com')
        added = next(l for l in self.vault.logins() if l.id == made)
        self.assertEqual((added.name, added.username, added.uris), ('GitHub', 'gaben', ('https://github.com',)))
        self.assertEqual(added.passkeys[0].credential_id, key.credential_id, 'read back as it was made')
        self.assertEqual(added.passkeys[0].key, key.key)
        self.vault.add_passkey(passkeys.record(passkeys.make(request)), '1')       # to Steam's login
        steam = next(l for l in self.vault.logins() if l.id == '1')
        self.assertEqual((steam.password, len(steam.passkeys)), ('hl3', 1), 'the rest of the login as it was')
        log = (self.folder / 'vault.log').read_text()
        self.assertNotIn(record['keyValue'], log, 'the key never on a command line')
        self.assertIn('create item\n', log)

    def test_console_command_lines(self):
        line, env = self.vault.sign_in_command()
        self.assertTrue(line.startswith('cmd.exe /d /c "title '))
        self.assertIn('fake_bw.py" login', line)
        self.assertEqual(env['BITWARDENCLI_APPDATA_DIR'], str(self.folder / 'bw'))
        self.assertNotIn('BW_SESSION', env)


@unittest.skipUnless(vault.find_cli() and 'KEYTAP_BW' not in os.environ, 'the real bw.exe is not here')
class RealCliTests(unittest.TestCase):
    """What the real bw says while signed out: enough to show Keytap reads it right."""

    def test_signed_out_answers(self):
        folder = Path(tempfile.mkdtemp(prefix='keytap-bw-'))
        try:
            real = Bitwarden(data=folder)
            self.assertRegex(real.version(), r'^\d{4}\.\d+\.\d+$')
            self.assertEqual(real.status().state, 'unauthenticated')
            with self.assertRaises(NotSignedIn):
                real.unlock('not a password')
            real.set_server('https://vault.bitwarden.eu')
            self.assertEqual(real.status().server, 'https://vault.bitwarden.eu')
        finally:
            shutil.rmtree(folder, ignore_errors=True)


if __name__ == '__main__':
    unittest.main(verbosity=2)
