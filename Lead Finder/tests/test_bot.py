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
            "Looking for a freelancer to build a website. Payment in rubles, no crypto.",
            "Looking for a freelancer to build a website. Payment 200 USDT, join our team.",
            "Looking for a freelancer to build a website. Payment 200 USDT, video editor required.",
            "Looking for a freelancer to build a website. Payment 200 USDT, no crypto.",
        ]:
            with self.subTest(text=text):
                self.assertFalse(bot.evaluate_website_lead(text)[0])

    def test_crypto_niche_does_not_falsely_prove_payment(self):
        text = "Looking for someone to build a website. Budget $200 for crypto project."
        match, _, badges = bot.evaluate_website_lead(text)
        self.assertTrue(match)
        self.assertIn("⚠️ ОПЛАТА КРИПТОЙ НЕ ПОДТВЕРЖДЕНА", badges)
        self.assertNotIn("💰 ОПЛАТА В КРИПТЕ УКАЗАНА", badges)

    def test_wrong_payments_and_tasks_rejected_outside_web3(self):
        for text in (
            "Looking for a freelancer to build a website for a cafe. Payment in USD.",
            "Looking for a freelancer to build a website. Payment in rubles.",
            "Looking for a freelancer to build a website. No crypto payment.",
            "Looking for a freelancer to build a website. Join our team.",
            "Looking for someone to build a website. Video editor required.",
        ):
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


class DiagnosticsTests(unittest.TestCase):
    def test_reasons_are_first_failure_and_strict(self):
        from collections import Counter
        stats = Counter()
        bot.evaluate_website_lead("Looking for someone to build a website for a cafe. Budget 200 USD.", stats=stats)
        self.assertEqual(stats["прошли: оплата не подтверждена"], 1)
        bot.evaluate_website_lead("Looking for someone to build a website. Payment 200 USDT, join our team.", stats=stats)
        self.assertEqual(stats["стоп-условия / нерелевантная задача"], 1)

    def test_rejected_cache_only_reuses_identical_content_and_expires(self):
        with tempfile.TemporaryDirectory() as directory:
            store = bot.SeenStore(Path(directory) / 'db')
            with patch.object(bot.time, 'monotonic', return_value=100):
                store.cache_rejection('id', 'text')
                self.assertTrue(store.rejected_recently('id', 'text'))
                self.assertFalse(store.rejected_recently('id', 'edited'))
            with patch.object(bot.time, 'monotonic', return_value=1001):
                self.assertFalse(store.rejected_recently('id', 'text'))
            store.conn.close()

    def test_structured_job_currency_is_not_guessed_from_usd(self):
        import json
        job = {"@type": "JobPosting", "title": "Build landing page", "description": "Need someone to build a landing page for our project.", "datePosted": "2026-11-21", "baseSalary": {"currency": "USD"}}
        source = '<script type="application/ld+json">' + json.dumps(job) + '</script>'
        self.assertIsNone(bot.jobposting_from_html(source, "Other job"))
        result = bot.jobposting_from_html(source, job['title'])
        self.assertEqual(bot.structured_crypto_currency(result), '')
        match, _, badges = bot.evaluate_website_lead(job['description'], title=job['title'], force_buyer=True)
        self.assertTrue(match)
        self.assertIn('⚠️ ОПЛАТА КРИПТОЙ НЕ ПОДТВЕРЖДЕНА', badges)
        job['baseSalary']['currency'] = 'USDT'
        self.assertEqual(bot.structured_crypto_currency(job), 'USDT')
        self.assertTrue(bot.evaluate_website_lead(job['description'], title=job['title'], force_buyer=True, payment_evidence='USDT')[0])
        self.assertFalse(bot.evaluate_website_lead(job['description'] + ' No crypto payment.', title=job['title'], force_buyer=True, payment_evidence='USDT')[0])


class SourceTests(unittest.IsolatedAsyncioTestCase):
    async def test_cryptotask_requires_active_one_time_and_crypto_payment(self):
        import json
        from datetime import datetime, timezone
        date = datetime.now(timezone.utc)
        title = "Build website"
        path = "/en/tasks/build-website/123"
        listing = f'<a href="{path}">{title}</a>'
        class Response:
            status = 200
            def __init__(self, content): self.content = content
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
            async def text(self, **kwargs): return self.content
        class Session:
            def __init__(self, body): self.body = body
            def get(self, url, **kwargs):
                return Response(listing if url.endswith('/en/tasks/') else self.body)
        def page(payment, status='Accepting applications', kind='One Time'):
            job = {'@type': 'JobPosting', 'title': title, 'description': 'Looking for someone to build a website. ' + payment}
            return f'<script type="application/ld+json">{json.dumps(job)}</script><p>Posted on {date.strftime("%b %d, %Y")} STATUS {status} TYPE {kind}</p>'
        with patch.object(bot, 'describe_link_inspection', new=AsyncMock(return_value='')):
            _, leads = await bot.fetch_cryptotask(Session(page('Payment 200 USDT.')))
            self.assertEqual(len(leads), 1)
            _, leads = await bot.fetch_cryptotask(Session(page('Budget 200 USD.')))
            self.assertEqual(len(leads), 1)
            self.assertIn('⚠️ ОПЛАТА КРИПТОЙ НЕ ПОДТВЕРЖДЕНА', leads[0].badges)
            self.assertNotIn('Web3-заказ', leads[0].context)
            _, leads = await bot.fetch_cryptotask(Session(page('Payment 200 USDT.', status='Filled')))
            self.assertEqual(leads, [])
            _, leads = await bot.fetch_cryptotask(Session(page('Payment 200 USDT.', kind='Full Time')))
            self.assertEqual(leads, [])


class ProspectTests(unittest.IsolatedAsyncioTestCase):
    def test_non_web3_order_marks_payment_unknown(self):
        match, score, badges = bot.evaluate_website_lead("Looking for someone to build a website for my cafe. Budget 200 USD.")
        self.assertTrue(match)
        self.assertIn("⚠️ ОПЛАТА КРИПТОЙ НЕ ПОДТВЕРЖДЕНА", badges)
        self.assertFalse(any("CRYPTO/WEB3" in badge for badge in badges))

    def test_web3_order_marks_payment_unknown(self):
        match, score, badges = bot.evaluate_website_lead("Looking for someone to build a website for our Web3 project. Budget 200 USD.")
        self.assertTrue(match)
        self.assertLessEqual(score, 75)
        self.assertIn("⚠️ ОПЛАТА КРИПТОЙ НЕ ПОДТВЕРЖДЕНА", badges)
        self.assertFalse(bot.evaluate_website_lead("Looking for someone to build a website for our Web3 project. Payment only in rubles.")[0])
        self.assertFalse(bot.evaluate_website_lead("Looking for someone to build a website for our Web3 project. No crypto payment.")[0])

    async def test_dex_prospect_never_claims_confirmed_payment_or_need(self):
        import time
        from unittest.mock import patch, AsyncMock
        from collections import Counter
        address = '0x12345678901234567890'
        profile = {'chainId': 'ethereum', 'tokenAddress': address, 'links': [{'url': 'https://x.com/exampleproject'}]}
        pair = {'baseToken': {'address': address, 'name': 'Example', 'symbol': 'EX'}, 'pairCreatedAt': int(time.time() * 1000), 'liquidity': {'usd': 20000}, 'info': {}}
        class Resp:
            status = 200
            def __init__(self, data): self.data = data
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
            async def json(self): return self.data
        class Session:
            def get(self, url, **kw): return Resp([profile] if 'profiles/latest' in url else [pair])
        with patch.object(bot, 'inspect_x_profile', new=AsyncMock(return_value=(True, 'Проверено публичное био X; посты X не проверены.', []))), patch.object(bot, 'inspect_links', new=AsyncMock(return_value=([('https://example.com/', 'Example', 'есть признаки заглушки или разработки')], 1, 0, False))), patch.object(bot, 'google_search_project', new=AsyncMock(return_value=['https://example.com/'])):
            count, leads = await bot.fetch_web3_prospects(Session(), stats=Counter())
        self.assertEqual(count, 1)
        self.assertEqual(len(leads), 1)
        self.assertEqual(leads[0].fit_percent, 0)
        self.assertIn('НЕ подтверждены', leads[0].body)
        self.assertIn('НЕ ПОДТВЕРЖДЕНА', ' '.join(leads[0].badges))
        self.assertNotIn('Оценка по правилам: 0%', bot.format_telegram_html(leads[0]))
        profile_mock = AsyncMock(return_value=(True, 'Проверено публичное био X; посты X не проверены.', []))
        for found_sites, search in [([], ['https://example.com/']), ([('https://example.com/', 'Example', 'есть признаки заглушки или разработки')], None), ([('https://example.com/', 'Example', 'есть признаки заглушки или разработки')], ['https://anthropic.com/'])]:
            with patch.object(bot, 'inspect_x_profile', new=profile_mock), patch.object(bot, 'inspect_links', new=AsyncMock(return_value=(found_sites, 1, 0, False))), patch.object(bot, 'google_search_project', new=AsyncMock(return_value=search)):
                _, rejected = await bot.fetch_web3_prospects(Session(), stats=Counter())
            self.assertEqual(rejected, [])


class GoogleSearchTests(unittest.TestCase):
    def test_parse_results_and_fail_closed(self):
        self.assertIsNone(bot.parse_google_results('<h1>unusual traffic CAPTCHA</h1>'))
        self.assertIsNone(bot.parse_google_results('<html>no recognised results</html>'))
        page = '<a href="https://anthropic.com/"><h3>Anthropic</h3></a>'
        self.assertEqual(bot.parse_google_results(page), ['https://anthropic.com/'])
        self.assertTrue(bot.google_conflicting_results(['https://anthropic.com/'], ['https://example.org/']))
        self.assertFalse(bot.google_conflicting_results(['https://example.org/', 'https://dexscreener.com/coin'], ['https://example.org/']))

    def test_exact_name_does_not_assert_same_identity(self):
        self.assertTrue(bot.google_conflicting_results(['https://anthropic.com/'], []))


if __name__ == '__main__':
    unittest.main()
