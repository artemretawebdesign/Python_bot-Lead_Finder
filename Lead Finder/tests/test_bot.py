import sys
import unittest
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bot


class FilterTests(unittest.TestCase):
    def test_explicit_crypto_payment_required(self):
        good = "Looking for a freelancer to build a website. Payment in USDT, 200 USDT."
        self.assertTrue(bot.evaluate_website_lead(good)[0])
        for text in [
            "Looking for a freelancer to build a website for our crypto project. Budget 200 USD.",
            "Looking for a freelancer to build a website. Payment in rubles, no crypto.",
            "Looking for a freelancer to build a website. Payment 200 USDT, join our team.",
            "Looking for a freelancer to build a website. Payment 200 USDT, video editor required.",
            "Looking for a freelancer to build a website. Payment 200 USDT, no crypto.",
        ]:
            with self.subTest(text=text):
                self.assertFalse(bot.evaluate_website_lead(text)[0])

    def test_format(self):
        lead = bot.LeadItem('x', 'Reddit', '', 'body', 'https://example.com', 'contact', fit_percent=80)
        output = bot.format_telegram_html(lead)
        self.assertNotIn('Насколько это конкретно подходит', output)
        self.assertIn('80%', output)


class DispatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_successful_delivery_is_remembered(self):
        with tempfile.TemporaryDirectory() as directory:
            store = bot.SeenStore(Path(directory) / 'seen.db')
            lead = bot.LeadItem('x', 'Reddit', '', 'body', 'https://example.com', 'contact')
            with patch.object(bot, 'send_telegram_alert', new=AsyncMock(side_effect=[False, True])) as send, patch.object(bot.asyncio, 'sleep', new=AsyncMock()):
                await bot.dispatch_leads(None, store, 'test', 1, [lead], 0)
                self.assertFalse(store.is_seen('x'))
                await bot.dispatch_leads(None, store, 'test', 1, [lead], 0)
                self.assertTrue(store.is_seen('x'))
                await bot.dispatch_leads(None, store, 'test', 1, [lead], 0)
                self.assertEqual(send.await_count, 2)
            store.conn.close()

class LinkInspectionTests(unittest.IsolatedAsyncioTestCase):
    def test_unsafe_urls(self):
        import link_inspector as li
        for url in ['http://127.0.0.1/', 'http://[::1]/', 'http://localhost/',
                    'https://example.com:8443/', 'https://u:p@example.com/',
                    'https://example.com/?token=secret', 'https://example.com/unsubscribe']:
            with self.subTest(url=url):
                self.assertIsNone(li.safe_url(url))
        self.assertEqual(li.safe_url('https://example.com/path'), 'https://example.com/path')

    async def test_link_hub_chain_and_budget(self):
        import link_inspector as li
        pages = {
            'https://linktr.ee/project': ('https://linktr.ee/project', '<a href="https://example.com/">Website</a>'),
            'https://example.com/': ('https://example.com/', '<title>Project</title>'),
        }
        async def fetch(session, url):
            return pages.get(url)
        with patch.object(li, 'fetch_page', side_effect=fetch) as mock:
            sites, count, failures, remaining = await li.inspect_links(['https://linktr.ee/project'], max_pages=2)
        self.assertEqual(count, 2)
        self.assertEqual(sites, [('https://example.com/', 'Project', 'статус готовности сайта не установлен')])
        self.assertEqual(failures, 0)
        self.assertFalse(remaining)
        self.assertEqual(mock.await_count, 2)

    async def test_public_resolver_rejects_private_and_mixed_answers(self):
        import link_inspector as li
        resolver = li.PublicResolver()
        try:
            resolver.delegate.resolve = AsyncMock(return_value=[{'host': '8.8.8.8'}, {'host': '127.0.0.1'}])
            with self.assertRaises(OSError):
                await resolver.resolve('example.com', 443)
        finally:
            await resolver.close()


if __name__ == '__main__':
    unittest.main()
