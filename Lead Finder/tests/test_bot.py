"""Локальные проверки Lead Finder. Запуск: python -m unittest discover -s tests -v"""

import asyncio
import importlib.util
import sys
import unittest
from pathlib import Path

BOT_PATH = Path(__file__).resolve().parents[1] / "bot.py"
spec = importlib.util.spec_from_file_location("lead_finder_bot", BOT_PATH)
bot = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = bot
spec.loader.exec_module(bot)


class FakeResponse:
    def __init__(self, status=200, html="", url="https://example.com", headers=None):
        self.status = status
        self._html = html
        self.url = url
        self.headers = headers or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def text(self, errors="ignore"):
        return self._html


class FakeSession:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error

    def get(self, *args, **kwargs):
        if self.error:
            raise self.error
        return self.response

    async def post(self, *args, **kwargs):
        return FakeResponse(200)


class IntentFilterTests(unittest.TestCase):
    def test_real_buyers_pass(self):
        buyers = [
            "I need a website for my coffee shop. Budget $300, need a landing page in Framer.",
            "Нужен лендинг для стартапа, бюджет 30к. Кто сделает?",
            "Anyone know someone who can build a simple landing page? Happy to pay $200.",
            "Our site looks outdated — need to redesign the landing page, ready to pay.",
            "We are looking for someone to design a new website for our SaaS product.",
            "Мы ищем подрядчика на сайт: нужен лендинг, бюджет 40к.",
        ]
        for text in buyers:
            with self.subTest(text=text):
                ok, fit, badges = bot.evaluate_website_lead(text, is_english_source=True)
                self.assertTrue(ok, f"реальный заказ не прошёл фильтр: {text}")
                self.assertGreaterEqual(fit, 60)

    def test_sellers_hr_germany_and_giants_are_rejected(self):
        spam = [
            "I will design a website for you. Check out my portfolio, available for work!",
            "We are hiring a senior web designer, full-time. Send your CV to careers@example.com",
            "Нужен сайт для немецкого рынка, Impressum и DSGVO обязательны.",
            "Fortune 500 company needs a website redesign with a $2M budget.",
            "Our long-term retainer role: join our team as a product designer.",
        ]
        for text in spam:
            with self.subTest(text=text):
                ok, _, _ = bot.evaluate_website_lead(text, is_english_source=True)
                self.assertFalse(ok, f"мусор прошёл фильтр: {text}")

    def test_crypto_payment_is_boosted_without_specific_coins(self):
        ok, fit, badges = bot.evaluate_website_lead(
            "Need a landing page for our startup, we can pay in crypto. Ready to start.",
            is_english_source=True,
        )
        self.assertTrue(ok)
        self.assertIn("💰 КРИПТО-ОПЛАТА", badges)

    def test_non_crypto_is_only_a_warning_not_a_block(self):
        text = "Need a website for our shop. No crypto, we pay by bank transfer."
        ok, _, badges = bot.evaluate_website_lead(text, is_english_source=True)
        self.assertTrue(ok, "свободный режим не должен отсекать заявку")
        self.assertIn("⚠️ БЕЗ КРИПТЫ", badges)

    def test_offer_has_no_hard_numbers(self):
        self.assertFalse(any(ch.isdigit() for ch in bot.LEAD_OFFER))
        self.assertIn("без созвонов", bot.LEAD_OFFER)

    def test_redesign_badge(self):
        ok, _, badges = bot.evaluate_website_lead(
            "We need to redesign our old landing page. Budget $500, ready to pay.",
            is_english_source=True,
        )
        self.assertTrue(ok)
        self.assertIn("🛠 НУЖЕН РЕДИЗАЙН", badges)


class SiteAuditTests(unittest.TestCase):
    def setUp(self):
        self.original_resolver = bot._domain_resolves

        async def resolves(host):
            return True

        bot._domain_resolves = resolves

    def tearDown(self):
        bot._domain_resolves = self.original_resolver

    def run_audit(self, session, url="https://example.com"):
        return asyncio.run(bot.audit_site(session, url))

    def test_protected_site_is_has(self):
        res = self.run_audit(FakeSession(FakeResponse(403)))
        self.assertEqual(res.status, bot.SITE_HAS)

    def test_404_is_no_site(self):
        res = self.run_audit(FakeSession(FakeResponse(404)))
        self.assertEqual(res.status, bot.SITE_NONE)

    def test_network_error_is_unknown_not_no_site(self):
        import aiohttp

        session = FakeSession(error=aiohttp.ClientConnectionError("boom"))
        res = self.run_audit(session)
        self.assertEqual(res.status, bot.SITE_UNKNOWN)
        self.assertFalse(res.needs_site)

    def test_working_framer_site_is_has(self):
        html = (
            "<html><head><title>Acme</title><meta name='description' content='Acme'>"
            "</head><body><div data-framer-page-optimizations='1'>"
            "Acme — our product. Contact us today for more information about this company.</div>"
            "<script src='https://framerusercontent.com/x.js'></script></body></html>"
        )
        res = self.run_audit(FakeSession(FakeResponse(200, html=html)))
        self.assertEqual(res.status, bot.SITE_HAS)

    def test_coming_soon_is_no_site(self):
        html = "<html><head><title>Coming Soon</title></head><body>Launching soon</body></html>"
        res = self.run_audit(FakeSession(FakeResponse(200, html=html)))
        self.assertEqual(res.status, bot.SITE_NONE)

    def test_default_empty_site_is_bad(self):
        html = (
            "<html><head><title>Untitled</title></head>"
            "<body><p>Home</p></body></html>"
        )
        res = self.run_audit(FakeSession(FakeResponse(200, html=html)))
        self.assertEqual(res.status, bot.SITE_BAD)
        self.assertTrue(res.needs_site)

    def test_placeholder_domain_is_no_site(self):
        res = self.run_audit(FakeSession(), "https://linktr.ee/acme")
        self.assertEqual(res.status, bot.SITE_NONE)


class DispatchTests(unittest.TestCase):
    def test_failed_send_is_not_marked_as_seen(self):
        lead = bot.LeadItem("u1", "test", "", "body", "https://example.com", "contact")

        class Store:
            def __init__(self):
                self.seen = set()

            def is_seen(self, uid):
                return uid in self.seen

            def mark_seen(self, uid):
                self.seen.add(uid)

        outcomes = [False, True]

        async def fake_send(session, item, dry_run=False):
            return outcomes.pop(0)

        original_send = bot.send_telegram_alert
        bot.send_telegram_alert = fake_send
        try:
            store = Store()
            session = FakeSession()
            asyncio.run(bot.dispatch_leads(session, store, "test", 1, [lead], 0.1))
            self.assertNotIn("u1", store.seen, "недоставленный лид не должен теряться")
            asyncio.run(bot.dispatch_leads(session, store, "test", 1, [lead], 0.1))
            self.assertIn("u1", store.seen)
        finally:
            bot.send_telegram_alert = original_send


if __name__ == "__main__":
    unittest.main()
