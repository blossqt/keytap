"""Optional real Microsoft Edge test. Only intercepted .example documents and a temporary profile."""
import tempfile
from pathlib import Path
from unittest.mock import patch
import unittest
from playwright.async_api import async_playwright, Error

from keytap.away_browser import Page, Refused, environment


class FullPath(unittest.TestCase):
    def test_connector_to_owned_browser_and_back(self):
        from keytap import away_browser
        import test_away
        fixture = test_away.Sessions()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        broker = fixture.service
        broker.factory = away_browser.Browser
        broker.links = True
        path = self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True))
        self.enterContext(patch.object(away_browser, 'profile', return_value=Path(path)))
        original = Page.start

        async def start(page):
            async def intercept(route):
                await route.fulfill(content_type='text/html',
                                    body="""<a href="/next">Next</a>
                                    <button onclick="this.textContent='Saved'">Save</button>""")
            await page.context.route('**/*', intercept)
            await original(page)

        self.enterContext(patch.object(Page, 'start', start))
        call, _ = fixture.connect()
        try:
            self.assertEqual(call('away_status')['pairing_code'], broker.code)
            broker.approve()
            refs = call('away_read')['controls']
            self.assertIn('result', call('away_action', ref=refs[0]['ref']))
            item = call('away_read')['controls'][1]
            self.assertEqual(item['label'], 'Save')
            call('away_action', ref=item['ref'])
            self.assertTrue(call('away_status')['review_pending'])
            broker.decide('allow', broker.request[0])
            test_away.wait(lambda: broker.job is None, 10)
            self.assertIn('Saved', call('away_read')['untrusted_page_text'])
        finally:
            worker = broker.worker
            broker.stop()
            if worker:
                worker.thread.join(10)
                self.assertFalse(worker.thread.is_alive())


class EdgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_offline_profile(self):
        site = 'https://studio.example'
        fixture = """<h1>Build successful</h1>
            <input value="private text"><textarea>other secret</textarea>
            <a href="/results">Builds</a><a href="https://other.example/">Outside</a>
            <button onclick="this.textContent='Complete'">Refresh</button>
            <button>Reveal password</button><input type="search" placeholder="Find projects">"""
        visited = []

        async def fake(route):
            visited.append(route.request.url)
            await route.fulfill(content_type='text/html', body=fixture)

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as path:
            async with async_playwright() as pw:
                ctx = await pw.chromium.launch_persistent_context(
                    path, channel='msedge', headless=True, chromium_sandbox=True,
                    args=['--disable-sync', '--disable-background-networking', '--disable-extensions'],
                    service_workers='block', accept_downloads=False, env=environment())
                try:
                    await ctx.route('**/*', fake)
                    page = Page(ctx, site, lambda: True)
                    await page.start()
                    data = await page.read()
                    self.assertIn('Build successful', str(data))
                    self.assertNotIn('private text', str(data))
                    self.assertNotIn('other secret', str(data))
                    items = {e['label']:e['ref'] for e in data['controls']}
                    self.assertEqual(set(items), {'Builds', 'Refresh', 'Find projects'})
                    await page.use(items['Refresh'], '')
                    self.assertIn('Complete', str(await page.read()))
                    with self.assertRaises(Refused):
                        await page.use(items['Refresh'], '')
                    ref = (await page.read())['controls'][0]['ref']
                    await page.tab.evaluate("document.querySelector('a').href='/changed'")
                    with self.assertRaises(Refused):
                        await page.use(ref, '')
                    await page.use((await page.read())['controls'][0]['ref'], '')
                    self.assertTrue(page.tab.url.endswith('/changed'))
                    await page.tab.evaluate("document.querySelector('input').type='password'")
                    with self.assertRaises(Refused):
                        await page.read()
                    with self.assertRaises(Error):
                        await page.tab.goto('https://other.example/')
                    self.assertTrue(all(s.startswith(site+'/') for s in visited))
                finally:
                    await ctx.close()
