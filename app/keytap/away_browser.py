"""One site per agent profile. No connection to Bitwarden or the regular browser."""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
import secrets
import threading
from pathlib import Path
from urllib.parse import urlsplit


class Refused(Exception):
    """Only these messages are safe to send back to a connector."""


def origin(url: str, *, setup=False) -> str:
    if (not isinstance(url, str) or len(url) > 4096 or '\\' in url
            or any(ord(c) < 33 for c in url)):
        raise Refused('Enter an HTTPS website.')
    try:
        u = urlsplit(url)
        host = u.hostname or ''
    except ValueError:
        raise Refused('Invalid website.') from None
    if (u.scheme != 'https' or u.netloc.lower() not in (host, host + ':443') or len(host) > 253
            or not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}', host)
            or host.endswith(('.local', '.localhost', '.internal'))
            or (setup and (u.path not in ('', '/') or u.query or u.fragment))):
        raise Refused('Use only the HTTPS site address, without a path, port or sign-in details.')
    return 'https://' + host


def profile(site, agent):
    folder = hashlib.sha256((agent + '\n' + site).encode()).hexdigest()[:24]
    return Path(os.environ['LOCALAPPDATA']) / 'Keytap' / 'Away' / 'Profiles' / folder


def environment():
    # Never forward vault, debugging or API environment variables to the browser.
    keep = {'systemroot', 'windir', 'path', 'temp', 'tmp', 'localappdata', 'appdata',
            'programfiles', 'programfiles(x86)', 'programdata', 'userprofile', 'systemdrive',
            'homedrive', 'homepath', 'comspec', 'programw6432'}
    return {k: v for k, v in os.environ.items() if k.lower() in keep}


# Return visible prose, never markup, storage, input values, link targets or arbitrary script results.
# A site can still show private text. Only enable sites an agent is trusted to read.
_SNAPSHOT = r"""() => {
 const shown = e => e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}) &&
                    e.getClientRects().length;
 if (Array.from(document.querySelectorAll('input[type=password],input[autocomplete*=one-time-code]')).some(shown))
    return {signin:true};
 const text = [], walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
 let size=0, node;
 while (size < 9000 && (node=walk.nextNode())) {
   const el=node.parentElement;
   if (!el || el.closest('input,textarea,select,script,style,noscript,[contenteditable],[hidden],[aria-hidden=true]') || !shown(el)) continue;
   const s=node.data.trim();
   if (s) {text.push(s.slice(0,9000-size));size+=s.length+1}
 }
 return {text:text.join('\n')};
}"""
_CONTROLS = 'a[href],button:not([disabled]),[role=button],input[type=search]:not([disabled])'
_DESCRIBE = r"""e => {
 if (!e.isConnected || !e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}) ||
     !e.getClientRects().length || e.closest('[contenteditable], [aria-hidden=true]')) return null;
 const kind=e.tagName==='A'?'link':e.type==='search'?'search':'button';
 const label=(e.ariaLabel || e.innerText || e.placeholder || '').trim().replace(/\s+/g,' ');
 if(!label || label.length>120) return null;
 if(kind==='link' && (e.origin!==location.origin || e.download || e.hasAttribute('download') ||
    (e.target && e.target!=='_self') || e.username || e.password || e.protocol!=='https:')) return null;
 return [kind,label,kind==='link'?e.href:''];
}"""
_SENSITIVE = re.compile(r'password|passkey|verification code|secret|access token|api key|recovery code|'
                        r'sign[ -]?in|log[ -]?in|authenticate|security key', re.I)


class Page:
    def __init__(self, context, site, active):
        self.site, self.context, self.active = site, context, active
        self.targets = {}
        self.tab = None
        self.version = 0

    async def start(self):
        async def route(request_route):
            req = request_route.request
            if not self.active():
                return await request_route.abort()
            if req.is_navigation_request():
                try:
                    if req.frame != self.tab.main_frame or origin(req.url) != self.site or req.method != 'GET':
                        return await request_route.abort()
                except Exception:
                    return await request_route.abort()
            await request_route.fallback()

        await self.context.route('**/*', route)
        self.tab = await self.context.new_page()
        self.context.on('page', lambda page: asyncio.create_task(page.close()))
        self.tab.on('framenavigated', self._navigated)
        self.tab.on('dialog', lambda dialog: asyncio.create_task(dialog.dismiss()))
        self.tab.set_default_timeout(6000)
        await self.tab.goto(self.site, wait_until='domcontentloaded', timeout=16000)

    def _navigated(self, frame):
        if frame == self.tab.main_frame:
            self.version += 1
            self.targets.clear()

    def check(self):
        if not self.active() or origin(self.tab.url) != self.site:
            raise Refused('The session ended or the website changed. Ask the owner to sign in again.')

    async def read(self):
        self.check()
        version = self.version
        self.targets.clear()
        info = await self.tab.evaluate(_SNAPSHOT)
        if info.get('signin'):
            raise Refused('Sign-in required. Stop Away Mode and sign in privately.')
        controls = []
        for element in (await self.tab.query_selector_all(_CONTROLS))[:100]:
            desc = await element.evaluate(_DESCRIBE)
            if not desc or _SENSITIVE.search(desc[1]):
                await element.dispose()
                continue
            ref = secrets.token_hex(6)
            self.targets[ref] = (element, desc, self.tab.url, version)
            controls.append(dict(ref=ref, kind=desc[0], label=desc[1]))
        self.check()
        if version != self.version:
            self.targets.clear()
            raise Refused('The page changed. Read it again.')
        return {'untrusted_page_text': info['text'], 'controls': controls}

    async def target(self, ref, query):
        self.check()
        item = self.targets.get(ref)
        if item:
            element, desc, url, version = item
            if (version == self.version and self.tab.url == url and desc == await element.evaluate(_DESCRIBE)
                    and (desc[0] == 'search') == bool(query)):
                if (await self.tab.evaluate(_SNAPSHOT)).get('signin'):
                    raise Refused('Sign-in required. Ask the owner to sign in privately.')
                self.check()
                return element, desc
        raise Refused('That control is no longer available. Read the page again.')

    async def use(self, ref, query):
        element, desc = await self.target(ref, query)
        self.targets.clear()
        if desc[0] == 'link':
            # Follow the actual same-origin URL without running an arbitrary click handler.
            if origin(desc[2]) != self.site:
                raise Refused('The link leaves the approved website.')
            await self.tab.goto(desc[2], wait_until='domcontentloaded', timeout=16000)
        elif desc[0] == 'search':
            await element.fill(query)
            self.check()
            await element.press('Enter')
        else:
            await element.click()
        self.check()
        return {'result': 'Action attempted. Read the page to check the result.'}


class Browser:
    """The worker owns its browser. Qt stays responsive during network operations."""
    def __init__(self, site, agent, active):
        self.active, self.site = active, site
        self.path = profile(site, agent)
        self.loop = asyncio.new_event_loop()
        self.ctx = self.driver = self.page = None
        self.thread = threading.Thread(target=self.run, daemon=True, name='keytap-away')
        self.thread.start()

    def run(self):
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_forever()
        finally:
            # Stop the driver before cancelling its transport tasks, so child
            # processes and Windows pipe handles are still serviced during close.
            self.loop.run_until_complete(self.cleanup())
            for task in asyncio.all_tasks(self.loop):
                task.cancel()
            self.loop.run_until_complete(asyncio.gather(*asyncio.all_tasks(self.loop), return_exceptions=True))
            self.loop.run_until_complete(self.loop.shutdown_asyncgens())
            self.loop.close()

    async def cleanup(self):
        if self.ctx:
            try:
                await asyncio.wait_for(self.ctx.close(), 4)
            except Exception:
                pass
        if self.driver:
            try:
                await asyncio.wait_for(self.driver.stop(), 5)
            except Exception:
                pass

    async def execute(self, op, ref, query):
        if not self.active():
            raise Refused('Access expired.')
        if self.page is None:
            if self.driver:
                raise Refused('Browser unavailable. Stop and reopen the profile.')
            from playwright.async_api import async_playwright
            self.driver = await async_playwright().start()
            options = dict(channel='msedge', headless=True, accept_downloads=False, chromium_sandbox=True,
                           service_workers='block', env=environment(), args=['--disable-extensions',
                           '--disable-sync', '--disable-background-networking', '--no-first-run'])
            self.ctx = await self.driver.chromium.launch_persistent_context(str(self.path), **options)
            page = Page(self.ctx, self.site, self.active)
            await page.start()
            self.page = page
        if not self.active():
            raise Refused('Access expired.')
        if op == 'read':
            return await self.page.read()
        if op == 'describe':
            _, desc = await self.page.target(ref, query)
            return {'kind': desc[0], 'label': desc[1]}
        if op == 'use':
            return await self.page.use(ref, query)
        raise Refused('Unsupported request.')

    def submit(self, op, ref='', query=''):
        return asyncio.run_coroutine_threadsafe(asyncio.wait_for(self.execute(op, ref, query), 30), self.loop)

    def close(self):
        if not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.loop.stop)
