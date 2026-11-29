#!/usr/bin/env python3
"""
Lead Finder — Поиск клиентов на создание веб-сайтов и лендингов (Web3 / Framer)
===============================================================================
Работает бесплатно, без ключей ИИ и без риска для аккаунта Telegram.

Главная логика (v2):
    • Ловим ВСЁ, где человеку нужен сайт/лендинг/редизайн — крипта, обычный
      бизнес, стартапы. Крипта и «сайта нет вообще» = плюс к приоритету, а не
      обязательное условие.
    • Честно проверяем, есть ли у проекта сайт: несколько URL, реальный текст,
      заглушки, парковки, битые домены, «только соцсети». Результат проверки
      виден прямо в карточке.
    • Никаких жёстких рамок по бюджету, срокам и «гигантам»: просто оффер,
      оплата в крипте, переписка в чате.

Команды:
    python bot.py                — обычный запуск Lead Finder
    python bot.py --reset        — очистить память прошлых находок
    python bot.py --test         — быстрая проверка в консоли без отправки в Telegram
    python bot.py --selftest     — офлайн-тесты фильтра и детектора сайтов (без сети)
    python bot.py --audit URL    — проверить конкретный сайт: есть он или нет
    python bot.py --once         — один полный проход по всем источникам и выход
"""

import argparse
import asyncio
import hashlib
import html
import logging
import os
import re
import socket
import sqlite3
import ssl
import sys
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import aiohttp
from bs4 import BeautifulSoup
from dotenv import load_dotenv

# ВАЖНО: .env ищем и рядом со скриптом, и в текущей папке. Раньше при запуске
# через .bat из другой папки .env не находился, BOT_TOKEN оставался пустым —
# бот печатал карточки в консоль и НИЧЕГО не отправлял в Telegram.
APP_DIR = Path(__file__).resolve().parent
for _cand in (APP_DIR / ".env", Path.cwd() / ".env"):
    if _cand.is_file():
        load_dotenv(str(_cand), override=True)
        break
else:
    load_dotenv(override=True)

# Необязательный отдельный файл для Discord: чтобы можно было вписать токен,
# нередактируя основной .env. Если файла нет — просто пропускаем.
for _extra in (APP_DIR / "discord.env", Path.cwd() / "discord.env"):
    if _extra.is_file():
        load_dotenv(str(_extra), override=True)
        break

# Windows-консоль по умолчанию cp1251/cp866 и падает на эмодзи.
# Переключаем вывод в UTF-8, иначе в логах появляются кракозябры.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass
if os.name == "nt":
    try:
        os.system("")  # включает обработку ANSI / UTF-8 в cmd
    except Exception:
        pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("lead_finder")

DB_PATH = Path(__file__).parent / "seen_leads.db"

DEFAULT_TG_CHANNELS = (
    # Базовые (проверенные) + расширенный пул фриланс-/крипто-каналов (часть может не существовать — бот молча пропустит)
    "zakaz_design,designwork_vacansii,rueventjob,freelancetaverna,FreelanceBay,"
    "program_job,freelancechoice,golubin_channel,spbeventjob,birzha_telegram,"
    "web30job,cryptovakansii,crypto_jobs,freelance_orders,web_design_zakaz,"
    "landing_orders,site_zakazy,zakaz_site,web3_freelance,crypto_freelance,"
    "nft_freelance,defi_jobs,solana_jobs,web3jobs,blockchain_jobs,ui_ux_zakaz,"
    "framer_ru,webflow_ru,design_zakazy,rabota_diz,freelance_web,site_making,"
    "landingpage_zakaz,zakazy_na_sayty,webdesign_orders,design_jobs_ru,"
    "hire_a_designer,webdev_jobs,crypto_design_jobs,smm_and_web,sitebuilders,"
    "framer_jobs,webflow_jobs,web3_dev_jobs,dizain_zakazy,web_studio_orders,"
    "site_orders_ru,zakaz_landing,freelance_design_ru,crypto_web3_jobs,"
    # доп. пул: фриланс-биржи и заказы (часть может не существовать — пропустим молча)
    "freelancehunt_orders,kwork_zakazy,flru_orders,webdesign_zakazy,"
    "designers_work,zakaz_na_sait,dizayn_zakazy,verstka_zakazy,"
    "it_freelance_ru,web_freelance_ru,razrabotka_saitov_zakaz,freelance_jobs_ru,"
    "kripta_zakazy,nft_zakazy,blockchain_zakazy,defi_zakazy,"
    "web3_hiring,jobs_web3,crypto_job_board,token_zakazy,"
    "frontend_zakazy,uiux_zakazy,mobile_zakazy,design_hiring,"
    "freelance_work_ru,remote_jobs_ru,digital_zakazy,site_dev_orders"
)

DEFAULT_SUBREDDITS = (
    # Веб/дизайн/фриланс + крипто + бизнес/стартапы — максимальное покрытие
    "forhire,DesignJobs,framer,web_design,webdesign,webdevelopment,Webflow,"
    "FigmaDesign,UXDesign,graphic_design,slavelabour,Jobs4Bitcoins,"
    "freelance_forhire,freelance,HireADesigner,solana,defi,CryptoMoonShots,"
    "CryptoCurrency,SolanaDev,Web3,startups,SaaS,Entrepreneur,smallbusiness,"
    "indiehackers,SideProject,webdev,marketing,growmybusiness,ecommerce,Shopify,"
    "Wordpress,WIX,squarespace,webhosting,smallbusinessowner,web_design_india,"
    "websitedesign,digital_marketing,web_design_help,web_development,ui_design,"
    "webdesigncompany,ShopifyeCommerce,entrepreneurideas,smallbiz,NoCode,"
    "selfhosted,business,techstartups,productivity,"
    # доп. пул: где реально ищут исполнителей на сайт
    "WebsiteDesign,hiring,jobbit,DesignJobsBoard,forhire_web,"
    "web_design_jobs,frontend,reactjs,nextjs,WordpressHelp,"
    "DigitalMarketing,SEO,linkbuilding,emailmarketing,"
    "DeFi_Jobs,cryptojobs,NFTs,altcoin,SolanaMemeCoins,"
    "memecoins,ethdev,BSCMoonShots,"
    "agency,consulting,freelancers,WorkOnline,beermoney,"
    "juststart,sidehustle,IMadeThis,alphaandbetausers"
)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_CHAT_ID = os.getenv("OWNER_CHAT_ID", "").strip()
# Можно указать несколько ID через запятую: себе и, например, второму аккаунту.
OWNER_CHAT_IDS: List[str] = [c.strip() for c in re.split(r"[,;\s]+", OWNER_CHAT_ID) if c.strip()]
MY_PORTFOLIO_URL = os.getenv("MY_PORTFOLIO_URL", "").strip()

MAX_POST_AGE_DAYS = int(os.getenv("MAX_POST_AGE_DAYS", "7"))
# Главный фильтр «только актуальное»: лид старше N дней не присылаем
# (365 = год). Старое, но активное («still looking», «актуально») проходит.
MAX_LEAD_AGE_DAYS = int(os.getenv("MAX_LEAD_AGE_DAYS", "365"))
# Крипто-тематика больше НЕ обязательна: она только повышает приоритет лида.
STRICT_CRYPTO_KEYWORDS_ONLY = os.getenv("STRICT_CRYPTO_KEYWORDS_ONLY", "false").lower() == "true"
# Мягкий порог ликвидности — только чтобы отсечь пустые/скам-пулы, не «гигантов».
MIN_DEX_LIQUIDITY_USD = float(os.getenv("MIN_DEX_LIQUIDITY_USD", "1500"))
# Отдельного ограничения «не брать крупные проекты» больше нет.
# MAX_PROJECT_RAISED_M оставлен только для обратной совместимости с .env.
MAX_PROJECT_RAISED_M = float(os.getenv("MAX_PROJECT_RAISED_M", "0") or 0)
# Сколько карточек максимум за цикл на источник. Поднято: раньше 25 резало
# поток, даже когда подходящих было больше.
MAX_LEADS_PER_SOURCE_PER_CYCLE = int(os.getenv("MAX_LEADS_PER_SOURCE_PER_CYCLE", "100"))

BANNED_HR_CHANNELS = {
    "zarubezhom_jobs", "digital_rabota", "theyseeku", "normrabota", "workoo",
    "djinni_official", "it_vakansii_jobs", "bossjobweb3jobs", "cryptojobslist",
    "web3hiring", "stablegram",
}

ENABLE_TG_WEB = os.getenv("ENABLE_TG_WEB", "true").lower() == "true"
_raw_tg = os.getenv("TG_PUBLIC_CHANNELS", DEFAULT_TG_CHANNELS)
TG_PUBLIC_CHANNELS = list(
    dict.fromkeys(
        [
            c.strip().lstrip("@")
            for c in (_raw_tg + "," + DEFAULT_TG_CHANNELS).split(",")
            if c.strip() and c.strip().lstrip("@").lower() not in BANNED_HR_CHANNELS
        ]
    )
)
TG_WEB_POLL_SECONDS = int(os.getenv("TG_WEB_POLL_SECONDS", "180"))

ENABLE_REDDIT = os.getenv("ENABLE_REDDIT", "true").lower() == "true"
_raw_subs = os.getenv("REDDIT_SUBREDDITS", DEFAULT_SUBREDDITS)
REDDIT_SUBREDDITS = list(
    dict.fromkeys(
        [
            s.strip()
            for s in (_raw_subs + "," + DEFAULT_SUBREDDITS).split(",")
            if s.strip() and s.strip().lower() != "ethdev"
        ]
    )
)
REDDIT_POLL_SECONDS = int(os.getenv("REDDIT_POLL_SECONDS", "150"))
# Порог «покупательского» скоринга для Reddit / LaborX (там много шума).
# В ТГ-каналах с заказами порог мягче: канал уже тематический.
MIN_BUY_INTENT_SCORE = int(os.getenv("MIN_BUY_INTENT_SCORE", "2"))

ENABLE_NO_WEBSITE_HUNTER = os.getenv("ENABLE_NO_WEBSITE_HUNTER", "true").lower() == "true"
NO_WEBSITE_POLL_SECONDS = int(os.getenv("NO_WEBSITE_POLL_SECONDS", "600"))

ENABLE_WEB3_BOARDS = os.getenv("ENABLE_WEB3_BOARDS", "true").lower() == "true"
WEB3_BOARDS_POLL_SECONDS = int(os.getenv("WEB3_BOARDS_POLL_SECONDS", "240"))

# Hacker News «SEEKING FREELANCER» — свежие англоязычные заказы, часто с бюджетом
ENABLE_HN = os.getenv("ENABLE_HN", "true").lower() == "true"
HN_POLL_SECONDS = int(os.getenv("HN_POLL_SECONDS", "900"))

# Фриланс-биржи по RSS: открытые заказы без ключей и аккаунтов
ENABLE_FEEDS = os.getenv("ENABLE_FEEDS", "true").lower() == "true"
FEEDS_POLL_SECONDS = int(os.getenv("FEEDS_POLL_SECONDS", "600"))
ENABLE_SE = os.getenv("ENABLE_SE", "true").lower() == "true"
SE_POLL_SECONDS = int(os.getenv("SE_POLL_SECONDS", "1200"))
ENABLE_GH = os.getenv("ENABLE_GH", "true").lower() == "true"
GH_POLL_SECONDS = int(os.getenv("GH_POLL_SECONDS", "900"))

# Биржи с открытым API: один запрос = сотни вакансий
ENABLE_OPEN_APIS = os.getenv("ENABLE_OPEN_APIS", "true").lower() == "true"
OPEN_APIS_POLL_SECONDS = int(os.getenv("OPEN_APIS_POLL_SECONDS", "900"))

# Оффер/условия работы: без жёстких чисел и без созвонов.
# Ретраи отправки в Telegram (VPN/прокси часто «икает»)
TG_SEND_RETRIES = int(os.getenv("TG_SEND_RETRIES", "4"))
TG_SEND_TIMEOUT = int(os.getenv("TG_SEND_TIMEOUT", "30"))
# Прокси для Telegram, если провайдер блокирует api.telegram.org,
# например socks5://127.0.0.1:1080 или http://127.0.0.1:8080
TG_PROXY = os.getenv("TG_PROXY", "").strip()

WORK_STYLE = os.getenv(
    "WORK_STYLE",
    "оплата в крипте (USDT/USDC), только переписка в чате, без созвонов, объём и сроки обсуждаемы",
).strip()



# =====================================================================
# ФИЛЬТРАЦИЯ ЗАЯВОК — СКОРИНГ ВМЕСТО ЖЁСТКИХ ОГРАНИЧЕНИЙ (v2)
# ---------------------------------------------------------------------
# Раньше пост отсекался, если не совпал хотя бы один жёсткий шаблон — из-за
# этого терялось 80-90% живых заявок («нужен редизайн сайта», «нужна помощь с
# сайтом», «кто делает сайты?»). Теперь логика мягкая:
#   1) выбрасываем только явный не-заказ (сами продают услуги, HR в штат,
#      Германия/Impressum, «в команду», не-сайтовый мусор);
#   2) всё остальное, где речь про сайт/лендинг/веб, складываем в скоринг:
#      нужный сайт +1, фраза-покупка +1, бюджет/оплата +1, крипта +1 и т.д.;
#   3) лид проходит, если score >= порога. Крипта и «нет сайта» — плюс к
#      приоритету, а не обязательное условие.
# =====================================================================

# --- ЖЁСТКИЙ СТОП: человек ПРОДАЁТ свои услуги, а не ищет исполнителя ---
# Проверяется на ВСЕХ лидах. Раньше половина «я копирайтер, ищу партнёрство»
# и «ищу кому продать» проходила, потому что слов «for hire» не было.
SELLER_SELF_PROMO_PATTERNS = [
    # «я копирайтер», «я веб-дизайнер», «I'm a copywriter»
    r"\bi'?m\s+a\s+(?:junior\s+|senior\s+|young\s+|freelance\s+)?(?:copywriter|designer|developer|writer|marketer|strategist|specialist|freelancer|student)",
    r"\bi\s+am\s+a\s+(?:junior\s+|senior\s+|freelance\s+)?(?:copywriter|designer|developer|writer|marketer|specialist|freelancer|student)",
    r"\bя\s*[-—]?\s*(?:веб[\s-]?дизайнер|дизайнер|разработчик|копирайтер|верстальщик|маркетолог|специалист|фрилансер)",
    # «ищу партнёрство / коллаборацию / клиентов»
    r"looking\s+(?:to\s+)?(?:partner|collaborate|collaboration|co-?found)",
    r"\bpartner\s+and\s+collaborate\b|\bwant\s+to\s+build\s+something\b",
    r"\bищу\s+(?:партнёр|партнер|клиентов|заказчиков|сотрудничеств|коллаборац)",
    r"\bпредлага\w*\s+(?:свои\s+)?услуг|\bоказыва\w*\s+услуг",
    r"\bmy\s+(?:services|skills|expertise)\b|\bмои\s+услуг",
    # «заберу на себя» / «возьму на себя» продажи, лиды, маркетинг
    r"\btake\s+care\s+of\s+(?:customer|sales|leads|marketing)",
    r"\bкому\s+продать\b|\bищет?\s+кому\s+продать\b|\bнайти\s+кому\s+продать\b",
    # «я студент/новичок, ищу опыт» — не заказчик
    r"\bi'?m\s+(?:a\s+)?(?:student|beginner|aspiring)\b",
    r"\bя\s+(?:студент|новичок|начинающий)\b",
    # «опыт/портфолио взамен»
    r"\bfor\s+(?:my\s+)?portfolio\b|\bдля\s+(?:своего\s+)?портфолио\b|\bза\s+отзыв\b",
]

# Признаки того, что человек НЕ платит (нужен бесплатный труд)
FREE_WORK_PATTERNS = [
    r"\bpro\s*bono\b|\bunpaid\b|\bnot\s+(?:in\s+a\s+position\s+to\s+pay|able\s+to\s+pay|paying)\b",
    r"\bno\s+(?:budget|payment|pay)\b|\bwithout\s+payment\b|\bfor\s+free\b|\bfree\s+of\s+charge\b",
    r"\bnot\s+expecting\s+anyone\s+to\s+work\s+for\s+free\b",
    r"\bбесплатно\b|\bбез\s+оплаты\b|\bза\s+(?:спасибо|отзыв)\b|\bне\s+могу\s+(?:за)?платить\b",
    r"\bвзамен\s+(?:на\s+)?(?:опыт|отзыв|портфолио)\b",
    r"\bищу\s+(?:бесплатно|безвозмездно)\b|\bволонт[её]р\w*",
    r"\bequity\s+only\b|\bтолько\s+за\s+долю\b|\bза\s+процент\s+от\s+прибыли\b",
]

SELLER_STOP_PATTERNS = [
    r"\[for\s*hire\]|\{for\s*hire\}|\(for\s*hire\)|#forhire\b",
    r"\[offer\]|\(offer\)|\bfor\s+hire\b",
    r"#помогу\b|#портфолио\b|#резюме\b|#ищуработу\b|#услуги\b",
    r"ищу\s+(?:проекты|заказы|работу|подработку|клиентов|заказчиков)",
    r"что\s+ищу\s*:",
    r"(?:^|\.\s+|!\s+)я\s+[\w\s\-]{0,25}(?:веб[\s\-]?дизайнер|дизайнер|разработчик|верстальщик|специалист|создатель)",
    r"(?:делаю|создаю|верстаю|разрабатываю|собираю)\s+(?:сайты|лендинги|дизайн|таплинки)",
    r"(?:сделаю|разработаю|соберу)\s+(?:вам\s+|для\s+вас\s+)?(?:лендинг|сайт|дизайн)",
    r"предлагаю\s+(?:свои\s+)?услуги",
    r"мо[её]\s+портфолио|портфолио\s*:\s*https?://",
    r"оцените\s+(?:мой|моё|дизайн|лендинг|сайт|работу|портфолио)",
    r"открыт[а]?\s+к\s+(?:заказам|проектам|предложениям|сотрудничеству)",
    r"свободен\s+для\s+(?:заказов|проектов)",
    r"возьму\s+(?:заказ|проект|на\s+разработку)",
    r"мой\s+(?:стек|прайс)",
    r"i\s*(?:am|'m|’m)\s+a\s+[\w\s\-/]{0,30}(?:designer|developer|freelancer|builder|agency|studio)",
    r"i\s+(?:will|can|'ll|’ll)\s+(?:design|build|create|redesign|revamp|fix)\s+(?:your|a|an)",
    r"offering\s+(?:my|our)\s+[\w\s]{0,20}services",
    r"available\s+for\s+(?:work|freelance|projects|hire|commissions)",
    r"open\s+for\s+(?:commissions|work|projects|new\s+clients)",
    r"looking\s+(?:to\s+take\s+on|for\s+(?:new\s+)?(?:clients|work|gigs|projects|freelance\s+work))",
    r"check\s+out\s+my\s+(?:portfolio|work)",
    r"(?:roast|rate|critique|feedback\s+on)\s+my\s+(?:landing|website|site|portfolio)",
    r"just\s+launched\s+.*template|free\s+framer\s+template",
    r"selling\s+websites|for\s+client\s+reviews",
    r"our\s+areas\s+of\s+focus|helping\s+businesses\s+turn|it\s+solutions\s+company",
]

# --- Стоп: найм в штат / агентство-вакансия / офис / релокация ---
CORPORATE_HR_STOP_PATTERNS = [
    r"в\s+штат\b|штате\b|сотрудников\s+в\s+штате",
    r"оформление\s+по\s+тк|\bтк\s+рф\b|\bдмс\b",
    r"работодател[ьяюем]",
    r"в\s+офис[е]?\b|гибридн?\w*\s+формат|#гибрид\b|#офис\b",
    r"релокац|relocation",
    r"график\s*(?:работы\s*)?5/2|полный\s+рабочий\s+день|полная\s+занятость",
    r"\bоклад\b|грейд|испытательн\w+\s+срок|оплачиваемый\s+отпуск",
    r"собеседован|этапы\s+отбора|присылайте\s+(?:своё\s+)?резюме|направьте\s+резюме",
    r"\bhh\.ru\b|headhunter|superjob\.ru|rabota\.ru|djinni\.co|greenhouse\.io|lever\.co|ashbyhq\.com|bamboohr",
    r"ux[\s\-]?редактор|таргетолог|медиабайер|smm[\s\-]?менеджер|сторисмейкер",
    r"product\s+designer\s+(?:в|at)\b|продуктов\w+\s+дизайнер",
    r"\bfull[\s\-]?time\b|#fulltime\b",
    r"\$\s*\d{2,3}\s*k\b|per\s+year|/yr\b|annual\s+salary|401\(k\)|health\s+insurance|equity\s+package",
    r"send\s+(?:us\s+)?your\s+(?:cv|resume)",
]

# --- Стоп: немецкий рынок (Impressum / DSGVO / GmbH) ---
GERMAN_MARKET_STOP_PATTERNS = [
    r"\bimpressum\b",
    r"\bdsgvo\b|\bdatenschutz\b",
    r"\bgmbh\b",
    r"в\s+германии|для\s+германии|по\s+германии|немецк\w+\s+(?:рынок|заказчик|клиент|язык)",
    r"\bdeutschland\b|\bauf\s+deutsch\b",
]

# --- Стоп: «в команду» / постоянка с обязанностями и требованиями ---
TEAM_ONGOING_HR_STOP_PATTERNS = [
    r"в\s+команду|частью\s+команды|к\s+нам\s+в\s+команду|нашей\s+команд|присоединяйся\s+к\s+команд",
    r"join\s+(?:our\s+)?(?:the\s+)?team|join\s+us\s+as|we\s+are\s+hiring|we're\s+hiring",
    r"приглашаем\s+(?:веб[ -]?дизайнер|дизайнеров|к\s+участию|принять\s+участие|в\s+проект|в\s+команду|специалист)",
    r"постоянное\s+сотрудничество|долгосрочное\s+сотрудничество|на\s+постоянку|на\s+постоянной\s+основе",
    r"обязанности\s*:|требования\s*:|наши\s+требования|💼\s*условия",
    r"ваканси|открыта\s+вакансия|требуется\s+сотрудник|нам\s+нужен\s+специалист|ищем\s+сотрудник",
    r"getcourse|геткурс|таплинк|taplink",
    r"работа\b.*\bнад\s+клиентск",
]

NOT_MY_WORK_PATTERNS = [
    # чат-боты / боты / автоматизация / CRM-интеграции
    r"\bчат[\s-]?бот|\bчатбот|\bтелеграм[\s-]?бот|\bтг[\s-]?бот|\bбот\w*\s+(?:для|под|с|на)\b",
    r"\bchat[\s-]?bot|\btelegram\s+bot|\bdiscord\s+bot|\bwa\s+bot|\bbot\s+(?:for|with|that|to)\b",
    r"\bamocrm\b|\bbitrix24\b|\bcrm\b|\bинтеграц\w+\s+с\s+(?:crm|сайтом|1с)",
    r"\bпарсер\w*|\bскрипт\w*\s+для|\bавтоматизац\w+",
    r"бот\w*\s+должен|\bпитон\w*\s+бот|python\s+bot|node\s*bot|\bselenium\b|\btelethon\b",
    # менеджеры по продажам / маркетинг / трафик
    r"\bменеджер\w*\s+по\s+продаж|\bменеджер\w*\s+(?:в|по)\s+(?:отдел|продаж|маркет)",
    r"\bмаркетолог\w*|\bтаргетолог\w*|\bмедиабайер\w*|\bтрафик\w*\b|\bарбитражник\w*",
    r"настройк\w+\s+(?:реклам|google\s*ads|facebook\s*ads|яндекс\s*директ)",
    r"\bgoogle\s+ads\b|\bяндекс\s*директ\b|\bfacebook\s+ads\b|\bтаргет\w*\b",
    # не мой профиль: видео/фото/3D/полиграфия/копирайт
    r"\bвидеомонтаж\w*|\bмонтаж\w*\s+видео|\bмонтажер\w*|\bвидеограф\w*|\bвидеооператор\w*",
    r"\bфотограф\w*|\bретуш\w*|\bфотошоп\w*",
    r"\b3d[\s-]?(?:модел|визуализац|анимац|художник)|\bаниматор\w*",
    r"\bкопирайтер\w*|\bредактор\w*\s+текст|\bсценарист\w*",
    r"\bпереводчик\w*|\bюрист\w*|\bбухгалтер\w*",
    r"\bsmm\w*|\bсторисмейкер\w*|\bконтент[\s-]?мейкер\w*",
    # мобильная/бекенд разработка
    r"\bмобильн\w+\s+приложен\w*|\bandroid\w*\s+разработ|\bios\w*\s+разработ",
    r"\bbackend\w*|\bбекенд\w*|\bdevops\w*|\bсистемн\w+\s+администратор",
]

# Явно «сайт» — должен быть хотя бы один такой маркер, чтобы лид считался нашим
EXPLICIT_SITE_PATTERNS = [
    r"\bсайт\w*", r"\bлендинг\w*", r"\bлэндинг\w*", r"\bлендос\w*",
    r"\bwebsite\b", r"\bweb\s*site\b", r"\blanding\s*page\b", r"\bwebpage\b", r"\bweb\s+page\b",
    r"\bредизайн\w*", r"\bredesign\b", r"\brevamp\b", r"\brebrand\b", r"ребе\w*ндинг",
    r"\bframer\b|фреймер", r"\bwebflow\b|вебфлоу",
    r"\bвеб[\s-]?дизайн\w*", r"\bweb\s*design\w*", r"\bwebdesign\w*",
    r"\bверстк\w*", r"\bсверста\w*",
    r"одностраничник\w*", r"\bui[/\s-]?ux\b|\bux[/\s-]?ui\b",
    r"\bdomain\b|\bдомен\w*",
]

# Сильные признаки того, что заказ именно про сайт/лендинг (а не «на сайте» вскользь)
STRONG_SITE_WORK_PATTERNS = [
    r"лендинг|лэндинг|лендос|одностраничник",
    r"landing\s*page|\blanding\b",
    r"\bframer\b|фреймер|\bwebflow\b|вебфлоу",
    r"редизайн|redesign|revamp|rebrand|ребе\w*ндинг",
    r"верстк|сверста|вёрстк",
    r"веб[\s-]?дизайн|web\s*design|webdesign",
    r"\bui[/\s-]?ux\b|\bux[/\s-]?ui\b|figma",
    r"сайт\s+под\s+ключ|новый\s+сайт|сайт\s+для|сайт\s+компании\s+(?:нужен|сделать|разработать)",
    r"(?:сделать|создать|разработать|собрать|нужен|нужна)\s+(?:\w+\s+){0,2}сайт",
]

# Свежесть: годы в тексте, которые означают «старое объявление»
STALE_YEAR_TOLERANCE_BUFFER = 0  # текущий год и прошлый считаются свежими

# Признаки того, что старое объявление всё ещё активно
STILL_ACTIVE_PATTERNS = [
    r"\bstill\s+(?:looking|hiring|need|open|available|searching)\b",
    r"\bstill\s+relevant\b|\brepost\w*\b|\bre-?post\b",
    r"\bактуальн\w*|\bв\s+силе\b|\bпродолжа\w*\s+(?:искать|поиск)",
    r"\bupd(?:ate)?\b|\bобновлен\w*",
    r"\bopen\s+position\b|\bstill\s+open\b|\bopen\s+to\b",
    r"\bищу\s+(?:до\s+сих\s+пор|всё\s+ещё)\b",
]

# Явно истёкшее объявление
EXPIRED_PATTERNS = [
    r"\bposition\s+(?:has\s+been\s+)?filled\b|\bвакансия\s+закрыта\b",
    r"\bno\s+longer\s+(?:looking|available|hiring)\b",
    r"\balready\s+(?:hired|found)\b|\bуже\s+нашли\b|\bисполнитель\s+найден\b",
    r"\bпозиция\s+закрыта\b|\bзаказ\s+закрыт\b|\bзаявка\s+закрыта\b|\bтема\s+закрыта\b",
    r"\b(?:expired|закрыто)\b",
]

# Сайт на Tilda/конструкторе, который пользователь НЕ делает
TILDA_PATTERNS = [
    r"\btilda\b|\bтильд[аеуыой]\b|\btilda\.(?:ws|cc)\b",
]

# Явный запрет конструктора в заказе («только не тильда»)
TILDA_EXCEPTION_PATTERNS = [
    r"(?:не|без)\s+(?:на\s+)?тильд\w*",
    r"только\s+(?:не\s+)?(?:framer|фреймер)",
]

MONTHS_RU = {
    "январ": 1, "феврал": 2, "март": 3, "апрел": 4, "ма": 5, "июн": 6,
    "июл": 7, "август": 8, "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12,
}
MONTHS_EN = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def normalize_less_than_year(no_older_than_days: Optional[int] = None) -> int:
    """Максимальный возраст объявления в днях."""
    if no_older_than_days is not None:
        return no_older_than_days
    return MAX_LEAD_AGE_DAYS


def parse_lead_date(text: str) -> Optional[datetime]:
    """Ищет в тексте дату публикации/обновления (рус. и англ. форматы)."""
    if not text:
        return None
    t = text

    # 1) ISO / числовой: 2026-11-24, 24.11.2026, 11/24/2026
    m = re.search(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", t)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=timezone.utc)
        except ValueError:
            pass
    m = re.search(r"\b(\d{1,2})[./](\d{1,2})[./](20\d{2})\b", t)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        # 11/24/2026 — американский порядок
        if mo > 12 and d <= 12:
            d, mo = mo, d
        try:
            return datetime(y, mo, d, tzinfo=timezone.utc)
        except ValueError:
            return None

    # 2) «24 ноября 2026» / «August 22, 2024» / «Aug 22 2024»
    for months, is_ru in ((MONTHS_RU, True), (MONTHS_EN, False)):
        for stem, num in months.items():
            if is_ru:
                pat = rf"(\d{{1,2}})\s+{stem}\w*\s*,?\s*(20\d{{2}})"
            else:
                pat = rf"\b{stem}\w*\s+(\d{{1,2}})\s*,?\s*(20\d{{2}})"
            m = re.search(pat, t, re.I)
            if m:
                d, y = int(m.group(1)), int(m.group(2))
                try:
                    return datetime(y, num, d, tzinfo=timezone.utc)
                except ValueError:
                    pass

    # 3) только год — берём максимальный упомянутый
    years = [int(y) for y in re.findall(r"\b(20\d{2})\b", t)]
    years = [y for y in years if 2000 <= y <= datetime.now(timezone.utc).year + 1]
    if years:
        y = max(years)
        # считаем «серединой года», чтобы не отсечь свежее объявление
        return datetime(y, 12, 31, tzinfo=timezone.utc)
    return None


def is_too_old(text: str, max_age_days: Optional[int] = None) -> Tuple[bool, str]:
    """
    Возвращает (слишком старое?, причина).
    Правило: если в тексте есть дата старше лимита — режем.
    Если старое, но есть признаки «всё ещё ищу» — оставляем.
    """
    if any(re.search(p, text, re.I) for p in EXPIRED_PATTERNS):
        return True, "объявление закрыто/истекло"

    dt = parse_lead_date(text)
    if dt is None:
        return False, ""

    days = normalize_less_than_year(max_age_days)
    now = datetime.now(timezone.utc)
    age = (now - dt).days
    if age <= days:
        return False, ""

    if any(re.search(p, text, re.I) for p in STILL_ACTIVE_PATTERNS):
        return False, ""  # старое, но подтверждено активное

    if age > 365 * 2:
        return True, f"объявление от {dt:%m.%Y} — ему больше 2 лет"
    return True, f"объявление от {dt:%m.%Y} — старше {days} дней"


def mentions_tilda(text: str) -> bool:
    """Заказ на Tilda/тильду — пользователь такие не берёт."""
    if any(re.search(p, text, re.I) for p in TILDA_EXCEPTION_PATTERNS):
        return False
    return any(re.search(p, text, re.I) for p in TILDA_PATTERNS)


def is_relevant_work(text: str) -> Tuple[bool, str]:
    """
    Отсекает всё, что не дизайн сайтов и не лёгкие задачи по сайту:
    чат-боты, CRM, менеджеры по продажам, таргет, видео, копирайт.

    Ключевое: слово «сайт» само по себе ничего не значит —
    «бот должен общаться ... и на сайте» или «ролики для сайта компании»
    это НЕ заказ на сайт. Поэтому смотрим на сильные признаки
    (лендинг, редизайн, вёрстка, Framer, веб-дизайн, «сделать сайт»).
    """
    not_my = sum(1 for p in NOT_MY_WORK_PATTERNS if re.search(p, text, re.I))
    strong_site = sum(1 for p in STRONG_SITE_WORK_PATTERNS if re.search(p, text, re.I))

    if not_my and not strong_site:
        return False, "не по профилю: это не сайт/лендинг"
    if not_my >= 2 and strong_site == 0:
        return False, "не по профилю: это не сайт/лендинг"
    if any(re.search(p, text, re.I) for p in EXPLICIT_SITE_PATTERNS):
        return True, ""
    if not_my:
        return False, "не по профилю: это не сайт/лендинг"
    return True, ""


# --- Мусор не по сайтам (фото/видео/полиграфия/3D/стикеры) ---
NON_WEBSITE_JUNK_PATTERNS = [
    r"wildberries|вайлдберриз|озон|карточ\w+\s+(?:товар|вб|wb|для\s+маркетплейс)",
    r"инфографик\w+\s+(?:для\s+)?(?:вб|wb|маркетплейс)",
    r"ретуш[ье]|кадрирован|цветокоррекц|обработк\w+\s+фото|photo\s+retouch",
    r"видеомонтаж|монтаж\w*\s+ролик|reels|рилс|shorts|after\s+effects|premiere\s+pro|video\s+edit",
    r"полиграф|в\s+печать|indesign|буклет|листовк|каталог\w*\s+в\s+печать|упаковк\w+\s+товар|этикетк",
    r"3d[\s\-]?(?:визуализац|модел|печат|printable|artist|интерьер)|дизайн\w*\s+интерьер",
    r"превью\s+(?:на|для)\s+youtube|обложк\w+\s+(?:на|для)\s+(?:youtube|рилс|пост)",
    r"стикер\w*\s+для\s+тг|анимированн\w+\s+стикер",
]

# --- Не-покупательский интент: вопросы, отзывы, розыгрыши, продажа ---
NON_BUYER_INTENT_PATTERNS = [
    r"протестир|тест\s+продукт|бета[- ]?тест|протестируй",
    r"я\s+(?:просто\s+)?интересу\w*|мне\s+(?:просто\s+)?интересн",
    r"подскажите\s+(?:как|где|какой|хорош|лучш)",
    r"посоветуйте\s+(?:хорош|какой|какую|где\s+можно|сервис|конструктор|платформ)",
    r"оставьте\s+отзыв|оставь\s+отзыв|розыгрыш|промокод",
    r"прода[юём]\b|куплю|сдам\s+в\s+аренду|сниму",
]

# --- Сигналы «нужен сайт» (мягкие, широкие — RU + EN) ---
WEBSITE_NEED_PATTERNS = [
    r"\bframer\b|фреймер",
    r"\bwebflow\b|вебфлоу",
    r"лендинг|лэндинг|лендос|одностраничн\w+|посадочн\w+\s+страниц",
    r"landing\s*page|\blanding\b",
    r"\bсайт\w*|\bвеб[-\s]?сайт\w*",
    r"\bwebsite\b|\bweb\s*site\b|\bwebpage\b|\bweb\s+page\b|\bsite\b",
    # ==== v3.2: формулировки, которые раньше терялись ====
    # «one page site», «5-page website», «single page»
    r"\b(?:one|1|single|multi)[\s-]?pages?\s*(?:site|website|web|landing|page|store|shop)\b|\b\d+[\s-]?pages?\s+(?:site|website)\b",
    # «coming soon page», «waitlist page», «splash page», «presale page»
    r"\b(?:coming\s*soon|waitlist|wait\s*list|splash|presale|pre-?sale|launch)\s*page\b",
    # «online store», «web store», «storefront»
    r"\bonline\s+(?:store|shop)\b|\bweb\s*store\b|\bstorefront\b|\bonline\s+shop\b",
    # «my business has no site», «need a site up»
    r"\bno\s+(?:website|site|web\s*presence)\b|\bget\s+(?:a\s+)?(?:website|site)\b",
    # шаблонные CMS-заказы без слова «сайт»
    r"\bwordpress\b|\belementor\b|\bsquarespace\b|\bwix\b|\bjoomla\b|\btilda\b",
    # «store setup», «shopify store», «storefront redesign»
    r"\bstore\s+(?:setup|design|build|redesign)\b|\bshopify\b.*\bstore\b|\bstore\b.*\bshopify\b",
    # «app launch page», «product page», «sales page», «funnel page»
    r"\b(?:sales|product|promo|offer|funnel|launch|teaser)\s+page\b",
    # «web presence», «online presence», «digital presence»
    r"\b(?:web|online|digital)\s+presence\b",
    # голое «страница» в контексте заказа ловится ниже через BUY_INTENT, тут — «page for»
    r"\bредизайн\w*|\bredesign\b|\brevamp\b|\brebrand\b|ребе\w*ндинг",
    r"\bверстк\w+|\bсверста\w+",
    r"\bui[/\s-]?ux\b|\bux[/\s-]?ui\b",
    r"\bweb\s*design\w*|\bwebdesign\w*|\bвеб[-\s]?дизайн\w*",
    r"\bfrontend\b|\bfront[-\s]end\b|фронтенд",
    r"\bweb\s*developer\b|\bвеб[-\s]?разработчик\w*",
    r"\bno[-\s]?code\b|ноль\s*кода",
    r"одностраничник|визитк\w+\s+(?:сайт|в\s+сети)|\bпортфолио[-\s]?сайт",
    r"\bdomain\b|\bдомен\w*|\bхостинг\b|\bhosting\b",
]

# --- Фразы реального заказа (усиливают score) ---
BUY_INTENT_PATTERNS = [
    r"\bнуж\w*\s+(?:\w+\s+){0,3}(?:сайт|лендинг|веб|landing|website|дизайнер|дизайн|редизайн|разработчик|верстальщик|специалист|framer|webflow|помощ)",
    r"\bнуж\w*\s+(?:сделать|создать|заказать|собрать|разработать|сверстать|обновить|переделать)",
    r"заказать\s+(?:сайт|лендинг|landing|website|веб)",
    r"заказ\w*\s+(?:сайт|лендинг|landing|website|веб)",
    r"хочу\s+(?:заказать|сделать|создать|заказывать|обновить)",
    r"требует\w+\s+(?:сайт|лендинг|веб|landing|website|дизайнер|разработчик|верстальщик)",
    r"ищ\w*\s+(?:исполнител\w*|подрядчик\w*|специалист\w*|дизайнер\w*|разработчик\w*|верстальщик\w*|фрилансер\w*|студи\w*)",
    r"ищем\s+(?:исполнител\w*|подрядчик\w*|дизайнер\w*|разработчик\w*|верстальщик\w*|фрилансер\w*|специалист\w*)",
    r"кто\s+(?:может|сделает|возьмется|возьмётся|умеет|делает)\s+(?:сделать|создать|сайт|лендинг)",
    # «нужен сайт», «нужен редизайн сайта», «нужна помощь с сайтом», «нужен дизайнер»...
    r"\bнуж\w*\b|\bнеобходим\w*\b|\bтребуется\b|\bпонадобится\b",
    # «Anyone available to redesign…», «Bounty: build a landing page»,
    # «Our site is outdated, looking to revamp» — реальные заказы, раньше терялись
    r"\banyone\s+(?:available|interested|here)\b|\bavailable\s+to\s+(?:build|design|make)\b|"
    r"\bbounty\b|\bpaid\s+(?:gig|work|project)\b|\bwill\s+pay\b|\bpaying\s+(?:well|in)\b|"
    r"\b(?:looking|want|need)\s+to\s+(?:revamp|redesign|rebuild|refresh)\b|"
    r"\b(?:site|website)\s+is\s+(?:outdated|old|dated|terrible|broken)\b",
    # просьбы порекомендовать исполнителя
    r"посоветуйте|порекомендуйте|порекомендуй|подскажите|рекомендуйте",
    # «кто может / кто делает / кто возьмётся»
    r"кто\s+(?:может|сделает|умеет|делает|возьм|сможет)",
    # «ищу / ищем исполнителя»
    r"\bищу\b|\bищем\b|\bищет\b|\bищут\b|\bв\s+поиске\b",
    r"(?:need|looking\s+for|help\s+(?:me|us)\s+with)\s+(?:\w+\s+){0,3}(?:website|site|landing|designer|developer|redesign|framer)",
    r"бюджет|готов\w*\s+оплат|предоплат|оплачу|сколько\s+стоит|прайс|цен[аы]\s+за",
    # ВАЖНО: «looking for» без объекта ловил «Looking for an Android app to manage
    # my Docker containers» — то есть ищущего ПРИЛОЖЕНИЕ, а не сайт. Требуем объект.
    # ==== v3.2: короткие формулировки заказа ====
    # «Need a one page site», «Need a 1-page site», «want a coming soon page»
    r"\bneed\s+(?:a|an|\d+)\s+(?:\w+[-\s]){0,3}(?:page|site|website|store|shop|landing)\b",
    r"\bwant\s+(?:a|an|to\s+get|to\s+build|to\s+launch)\b.*\b(?:page|site|website|store|shop)\b",
    r"\b(?:setup|set\s+up|build|design|make|create|launch)\s+(?:needed|required|wanted)\b",
    r"\bneeded\s*[,.!]|\bhelp\s+(?:needed|wanted|required)\b",
    r"\bquick\s+(?:job|gig|task|turnaround)\b|\bsmall\s+(?:job|gig|project)\b",
    # «no website yet, want to get one» — сайт уже упомянут выше, тут нужен сам заказ
    r"\b(?:want|need|would\s+like)\s+(?:to\s+get\s+)?one\b|\bget\s+one\s+(?:made|built|done)\b",
    r"\bno\s+(?:website|site|web\s+presence)\s+(?:yet|at\s+all)?\b",
    r"\bi\s+(?:need|want|would\s+like)\s+(?:a|an|\d+|someone|somebody)\b",
    r"\bcan\s+(?:anyone|someone|somebody|you)\s+(?:build|design|make|create|do)\b",
    # «Anyone can build…», «anyone who can design», «someone able to…»
    r"\b(?:anyone|anybody|someone|somebody)\s+(?:can|who\s+can|able\s+to|knows?\s+how)\b",
    # «Website designer needed», «developer wanted», «agency required»
    r"\b(?:designer|developer|dev|freelancer|agency|studio|expert)\s+(?:needed|wanted|required|sought)\b",
    r"\bhiring\b|\bneed\s+someone\b|\bwho\s+can\s+(?:build|design|make)\b|"
    r"\blooking\s+for\s+(?:someone|somebody|a\s+(?:web|website|landing|framer|webflow)\s*(?:designer|developer|guy|person)?)\b|"
    r"\blooking\s+for\s+(?:a|an|someone)\s+\w*\s*to\s+(?:build|design|redesign|create|make)\b",
    r"\bhire\b|\bwe\s+need\b|\bi\s+need\b|\bhelp\s+(?:me|us)\b",
    r"\bbudget\b|\bpay\b|\bpaid\b|\bpayment\b|\brate\b|\bquote\b|\bprice\b|\bcost\b",
    r"\bdm\s+me\b|\bpm\s+me\b|\btelegram\b|\bdiscord\b|\bdm\b|\bwrite\s+to\b",
    r"пиши\w*\s+(?:в\s+)?(?:личк|лс|тг|telegram|@)|в\s+лс\b|в\s+личку\b",
    r"срочно|asap|дедлайн|deadline|готов\w*\s+начать|можно\s+стартовать",
]

CRYPTO_PATTERNS = [
    r"\busdt\b|\busdc\b|\beth\b|\bsol\b|\bbtc\b|\bton\b",
    r"\bcrypto\b|\bweb3\b|\bsolana\b|\bdefi\b|\btoken\b|\bpresale\b|\bdapp\b|\bnft\b|\bblockchain\b|\bmemecoin\b|\bdex\b",
    r"крипт\w*|веб3|токен\w*|пресейл\w*|блокчейн",
]

# Крипто-«по умолчанию» НЕ обязательна. Флаг ниже только для карточки.
def _count_hits(patterns: List[str], text: str) -> int:
    return sum(1 for p in patterns if re.search(p, text))


HAVE_SITE_MARKERS = (
    r"есть\s+(?:уже\s+)?(?:сайт|лендинг|домен)",
    r"сайт\s+(?:уже\s+)?(?:есть|готов|сделан|работает)",
    r"у\s+меня\s+(?:уже\s+)?есть\s+(?:сайт|лендинг)",
    r"i\s+(?:already\s+)?have\s+(?:a|an|my)\s+(?:website|site|landing)",
    r"website\s+is\s+(?:already\s+)?(?:live|up|done|ready)",
)
NO_SITE_MARKERS = (
    r"(?:нет|без)\s+(?:сайта|лендинга|домена)",
    r"сайта\s+(?:пока\s+)?(?:нет|не\s+ту)",
    r"только\s+(?:соцсети|телеграм|тг|инстаграм|instagram)",
    r"no\s+(?:website|site|landing)(?:\s+yet)?\b",
    r"don'?t\s+have\s+(?:a\s+)?(?:website|site|landing)",
    r"without\s+(?:a\s+)?(?:website|site|landing)",
)


@dataclass
class LeadItem:
    uid: str
    source: str
    title: str  # Оставляем пустым, если у поста (например в ТГ) нет отдельного заголовка
    body: str
    url: str
    contact: str
    badges: List[str] = field(default_factory=list)
    fit_percent: int = 0
    # Результат проверки сайта — виден прямо в карточке лида
    site_status: str = ""       # «сайта нет» / «слабый сайт» / «сайт уже есть»
    site_url: str = ""
    # Какие ссылки проверять на «сайт» (заполняется источником)
    site_urls: List[str] = field(default_factory=list)
    # Когда объявление опубликовано (если источник отдал дату)
    published: Optional[datetime] = None
    # Отпечаток содержимого — защита от повторов
    fingerprint: str = ""


# =====================================================================
# ЭТО ВАКАНСИЯ В ШТАТ, А НЕ ЗАКАЗ НА САЙТ
# ---------------------------------------------------------------------
# С бирж (RemoteOK, Arbeitnow, Jobicy, Rework, Himalayas) летели
# «Senior Network Engineer», «B2B Marketing Manager», «End-of-Line
# Robotics Engineer». Это найм в штат, а не «сделайте мне лендинг».
# Проверяем ЗАГОЛОВОК первым делом: он почти всегда и есть название роли.
# =====================================================================
JOB_TITLE_RE = re.compile(
    r"\b(?:senior|junior|lead|principal|staff|head\s+of|chief|sr\.?|jr\.?)\b|"
    r"\b(?:engineer|engineering|developer\s+(?:ii|iii|iv)|architect|sysadmin|"
    r"devops|sre|administrator|analyst|manager|director|specialist|consultant|"
    r"coordinator|assistant|intern|internship|trainee|apprentice|"
    r"accountant|bookkeeper|recruiter|talent|sales|account\s+executive|"
    r"marketing|seo|copywriter|writer|editor|designer\s+ii|researcher|"
    r"technician|mechanic|operator|driver|nurse|teacher|lawyer|paralegal)\b|"
    # немецкие/европейские вакансии (m/w/d) — это всегда найм в штат
    r"\(\s*m\s*/\s*[wfdx]\s*/\s*[wfdx]\s*\)|\bm\s*/\s*w\s*/\s*d\b|"
    r"\b(?:ingenieur|entwickler|berater|leiter|mitarbeiter|referent)\b|"
    r"\b(?:full[- ]?time|part[- ]?time|permanent|unbefristet|vollzeit|teilzeit)\b|"
    r"\b(?:we\s+are\s+looking\s+for|wir\s+suchen|we\s+seek|we\s+need\s+an?\s+experienced)\b|"
    r"\b(?:you\s+will|what\s+you'?ll\s+do|your\s+(?:tasks|responsibilities|profile)|"
    r"requirements|qualifications|responsibilities|benefits|salary|equity|"
    r"apply\s+(?:now|here|today)|job\s+description|job\s+type|vacancy|"
    r"отклик\w*\s+на\s+вакансию)\b",
    re.I,
)

# Слова, которые означают «мне нужен сайт», даже если рядом стоит «engineer».
SITE_REQUEST_HINT_RE = re.compile(
    r"\b(?:website|web\s*site|webpage|web\s*page|landing\s*page|one\s*page|"
    r"webflow|framer|shopify|wordpress|tilda|wix|squarespace|elementor)\b|"
    # «site» только как отдельное слово: «site-to-site VPN» и «website» — не в счёт
    r"(?<![-\w])site(?![-\w])|"
    r"\b(?:сайт|лендинг|редизайн)\w*",
    re.I,
)


def looks_like_job_vacancy(title: str, body: str = "") -> bool:
    """Заголовок — название роли («Senior Network Engineer»), а не заказ на сайт."""
    t = (title or "").strip()
    if not t:
        return False
    # короткий заголовок без слова «сайт» + признак должности = вакансия
    if SITE_REQUEST_HINT_RE.search(t):
        return False
    if JOB_TITLE_RE.search(t):
        return True
    # «Senior Commercial & AI Solutions Partner» — должность без «engineer»
    if len(t.split()) <= 8 and re.search(r"\b(?:senior|partner|officer|associate)\b", t, re.I):
        return True
    return False


# =====================================================================
# ЧЕЛОВЕК ПРОДАЁТ СВОИ УСЛУГИ, А НЕ ИЩЕТ ИСПОЛНИТЕЛЯ
# ---------------------------------------------------------------------
# «Подключу нейросеть к боту, сайту или чату за 4500 руб» — это фрилансер
# предлагает себя. Слово «сайт» есть, поэтому раньше проходило.
# =====================================================================
SELLER_OFFER_RE = re.compile(
    r"^\s*(?:подключу|сделаю|разработаю|создам|настрою|напишу|сверстаю|"
    r"установлю|исправлю|ускорю|оживлю|соберу)\b|"
    r"\b(?:под\s+ключ\s+от|цена\s*[:\-]|стоимость\s*[:\-]|прайс\s*[:\-]|"
    r"beru\s+недорого|возьмусь|возьмусь\s+за|выполню|оказываю\s+услуги|"
    r"предлагаю\s+услуги|мои\s+услуги|мой\s+прайс)\b|"
    r"\b(?:i\s+(?:can|will)\s+(?:build|design|make|create|fix|set\s+up)\b)|"
    r"\b(?:i\s+(?:build|design|create|develop|make)\s+(?:websites?|landings?|"
    r"sites?|stores?)\b)|"
    r"\b(?:hire\s+me|my\s+(?:portfolio|services|rates)|dm\s+me\s+for|"
    r"contact\s+me\s+for\s+(?:a\s+)?(?:quote|price))\b|"
    # «за 4500 руб» / «за $300» в заголовке предложения
    r"\bза\s+\d[\d\s]*\s*(?:руб|₽|\$|usd|eur|евро)",
    re.I,
)


def evaluate_website_lead(
    text: str,
    title: str = "",
    extra_urls_str: str = "",
    is_english_source: bool = False,
    force_buyer: bool = False,
    min_score: Optional[int] = None,
) -> Tuple[bool, int, List[str]]:
    """Мягкий скоринг лида: True/False, «процент подходит», бейджи."""
    combined = f"{title}\n{text}".strip()
    lower = combined.lower()
    lower_with_urls = f"{lower}\n{extra_urls_str.lower()}"

    if len(combined) < 25 or len(combined) > 6000:
        return False, 0, []

    # ===== ЖЁСТКИЕ СТОПЫ (только явный не-заказ) =====
    if any(re.search(pat, lower_with_urls) for pat in SELLER_STOP_PATTERNS):
        return False, -100, []
    # «я копирайтер, ищу партнёрство» / «ищу кому продать» — это продавец услуг
    if any(re.search(pat, lower_with_urls) for pat in SELLER_SELF_PROMO_PATTERNS):
        return False, -100, []
    # бесплатный труд / pro bono / за отзыв — не наш заказчик
    if any(re.search(pat, lower_with_urls) for pat in FREE_WORK_PATTERNS):
        return False, -100, []
    if any(re.search(pat, lower_with_urls) for pat in TEAM_ONGOING_HR_STOP_PATTERNS):
        return False, -100, []
    # HR в штат / офис — режем, только если это правда вакансия, а не «нужен сайт»
    if any(re.search(pat, lower_with_urls) for pat in CORPORATE_HR_STOP_PATTERNS):
        return False, -100, []
    if any(re.search(pat, lower_with_urls) for pat in GERMAN_MARKET_STOP_PATTERNS):
        return False, -100, []
    if any(re.search(pat, lower_with_urls) for pat in NON_BUYER_INTENT_PATTERNS):
        return False, -100, []
    # «ищем партнёров в команду» / «расширяем сеть подрядчиков» — набор, не заказ сайта
    if TEAM_RECRUIT_RE.search(lower):
        return False, -100, []
    # «New Role: … Is Hiring a Product Designer» — вакансия в штат, не заказ сайта
    if HIRING_ROLE_RE.search(lower) and re.search(
        r"\b(?:is hiring|we're hiring|we are hiring|new role|job opening)\b", lower
    ):
        return False, -100, []

    # ===== ЗАГОЛОВОК = НАЗВАНИЕ ДОЛЖНОСТИ (Senior Network Engineer, m/w/d) =====
    # Биржи (RemoteOK/Arbeitnow/Jobicy/Rework/Himalayas) присылали вакансии
    # в штат: «Senior Network Engineer», «B2B Marketing Manager»,
    # «End-of-Line Robotics Engineer». Заказчик сайта так не пишет.
    if looks_like_job_vacancy(title, text):
        return False, -100, []

    # ===== ОПИСАНИЕ ВАКАНСИИ БЕЗ СЛОВА «САЙТ» В ЗАГОЛОВКЕ =====
    # «Our client is looking for someone who can build and run networks…
    #  Configure firewalls… Design and implement networks» — это найм в штат.
    if not SITE_REQUEST_HINT_RE.search(combined) and re.search(
        r"\b(?:our\s+client\s+is|we\s+are\s+seeking|we\s+seek|"
        r"you\s+will\s+(?:set\s+up|design|configure|maintain|build\s+and\s+run)|"
        r"what\s+you'?ll\s+do|your\s+(?:tasks|responsibilities|profile)|"
        r"requirements|qualifications|benefits|salary\s+range)\b|"
        r"\b(?:wir\s+suchen|ihre\s+aufgaben|ihr\s+profil)\b",
        lower,
    ):
        return False, -100, []

    # ===== ЧЕЛОВЕК ПРОДАЁТ УСЛУГИ: «Подключу нейросеть к сайту за 4500 руб» =====
    if SELLER_OFFER_RE.search(f"{title}\n{text}"[:600]):
        return False, -100, []

    # ===== ТОЛЬКО АКТУАЛЬНОЕ: старое объявление не присылаем =====
    too_old, why_old = is_too_old(combined)
    if too_old:
        return False, -100, []

    # ===== НЕ ПО ПРОФИЛЮ: чат-боты, CRM, менеджеры, таргет, видео =====
    relevant, why_not = is_relevant_work(combined)
    if not relevant:
        return False, -100, []

    # ===== TILDA: не делаю, поэтому заказы на Tilda не присылаем =====
    if mentions_tilda(combined):
        return False, -100, []

    # ===== МЯГКИЙ СКОРИНГ =====
    site_hits = _count_hits(WEBSITE_NEED_PATTERNS, lower)
    if site_hits == 0:
        return False, 0, []

    # Не-сайтовый мусор режем, только если в тексте вообще нет слова «сайт»
    explicit_site_word = bool(re.search(r"сайт|лендинг|landing|website|web\s*site|framer|webflow", lower))
    for junk in NON_WEBSITE_JUNK_PATTERNS:
        if re.search(junk, lower) and not explicit_site_word:
            return False, -15, []

    buy_hits = _count_hits(BUY_INTENT_PATTERNS, lower)
    score = site_hits + buy_hits * 2
    threshold = MIN_BUY_INTENT_SCORE if min_score is None else min_score
    if buy_hits == 0 and not force_buyer:
        # Слово «сайт» есть, но заказа нет — оставляем, только если сайт
        # упомянут явно и уверенно несколько раз.
        if site_hits < 3:
            return False, 0, []
    if score < threshold and not force_buyer:
        return False, 0, []

    has_crypto = any(re.search(p, lower) for p in CRYPTO_PATTERNS)
    if STRICT_CRYPTO_KEYWORDS_ONLY and not has_crypto:
        return False, 0, []

    no_site_said = any(re.search(p, lower) for p in NO_SITE_MARKERS)
    have_site_said = any(re.search(p, lower) for p in HAVE_SITE_MARKERS)

    # базовый процент
    fit = 55 + site_hits * 6 + buy_hits * 7
    badges: List[str] = ["🌐 НУЖЕН САЙТ"]

    if re.search(r"\bframer\b|фреймер", lower):
        fit += 18
        badges.insert(0, "⚡ FRAMER")
    if re.search(r"\bwebflow\b|вебфлоу", lower):
        fit += 10
        badges.append("🅆 WEBFLOW")
    if has_crypto:
        fit += 18
        badges.insert(0, "💎 CRYPTO/WEB3")
    elif is_english_source:
        fit += 6
        badges.append("🌍 EN / ЗАРУБЕЖ")

    if re.search(r"редизайн|redesign|revamp|переделать|обновить\s+сайт|старый\s+сайт|устарел\w*\s+сайт", lower):
        fit += 10
        badges.append("♻️ РЕДИЗАЙН")
    if no_site_said:
        fit += 12
        badges.append("🔥 САЙТА НЕТ")
    elif have_site_said:
        badges.append("ℹ️ САЙТ ЕСТЬ — НУЖНО УЛУЧШИТЬ")

    if re.search(r"\$\s*\d+|\d+\s*(?:usdt|usdc|usd|eur|₽|р\b|руб)|бюджет|готов\w*\s+оплат|предоплат|оплачу|budget|paid", lower):
        fit += 8
        badges.append("💵 ЕСТЬ БЮДЖЕТ")
    if re.search(r"без\s+созвон|без\s+звонк|только\s+(?:переписк|текст|чат)|no\s+calls|text\s+only|chat\s+only|async", lower):
        fit += 10
        badges.append("✍️ ТОЛЬКО ПЕРЕПИСКА")

    return True, max(1, min(fit, 99)), badges


# =====================================================================
# АУДИТОР САЙТОВ — ЧЕСТНО ОТВЕЧАЕТ НА ВОПРОС «САЙТ УЖЕ ЕСТЬ?»
# ---------------------------------------------------------------------
# Что чинилось в v2:
#   • Раньше проверялся ТОЛЬКО один URL, и любой сайт со <script type=module>
#     или id="app" сразу считался «рабочим» — поэтому бот не видел реальных
#     заглушек и пустых SPA-оболочек.
#   • Теперь: все ссылки из поста/профиля, нормализация схемы, разбор текста,
#     заглушки/парковки/битые домены/«coming soon»/дефолтные страницы nginx,
#     оценка «слабый сайт» (нет адаптива, нет мета, пустой каркас, старый год).
#   • Итог проверки пишется прямо в карточку лида (site_status/site_url).
# =====================================================================

# Ссылки-«временики»: это НЕ сайт проекта
PLACEHOLDER_HOSTS = (
    "linktr.ee", "linktree.com", "gitbook.io", "gitbook.com", "notion.site", "notion.so",
    "medium.com", "docs.google.com", "drive.google.com", "t.me", "telegram.me",
    "x.com", "twitter.com", "discord.gg", "discord.com", "carrd.co", "beacons.ai",
    "bio.link", "lnk.bio", "allmylinks.com", "github.com", "github.io", "pump.fun",
    "dexscreener.com", "geckoterminal.com", "coinmarketcap.com", "coingecko.com",
    "instagram.com", "facebook.com", "fb.com", "youtube.com", "tiktok.com",
    "reddit.com", "twitch.tv", "vimeo.com", "calendly.com", "wa.me", "whatsapp.com",
    "vk.com", "ok.ru", "dribbble.com", "behance.net", "figma.com", "canva.com",
    "sites.google.com", "wixsite.com", "tilda.ws", "tilda.cc", "taplink.cc",
    "google.com", "bit.ly", "goo.gl", "linkr.bio", "shopier.com", "boosty.to",
)

# Биржи вакансий и маркетплейсы: домен такой площадки НЕ является сайтом клиента.
# Раньше LaborX-вакансия получала «сайт не работает (laborx.com)» — площадку
# аудировали как сайт заказчика.
BOARD_HOSTS = (
    "laborx.com", "superteam.fun", "earn.superteam.fun", "upwork.com", "freelancer.com",
    "fiverr.com", "fl.ru", "kwork.ru", "kwork.com", "habr.com", "career.habr.com",
    "linkedin.com", "indeed.com", "glassdoor.com", "hh.ru", "remoteok.com",
    "remoteok.io", "weworkremotely.com", "toptal.com", "peopleperhour.com",
    "freelancehunt.com", "web3.career", "cryptojobslist.com", "wellfound.com",
    "angel.co", "dribbble.com/jobs", "behance.net/joblist", "gun.io",
    "workana.com", "twine.net", "contra.com", "buymeacoffee.com", "patreon.com",
)

# Для обратной совместимости (используется в других местах)
PLACEHOLDER_DOMAINS = PLACEHOLDER_HOSTS

COMING_SOON_REGEX = re.compile(
    r"coming\s+soon|under\s+construction|launching\s+soon|site\s+is\s+under|"
    r"website\s+coming\s+soon|parked\s+domain|domain\s+for\s+sale|buy\s+this\s+domain|"
    r"default\s+web\s+site\s+page|this\s+domain\s+is\s+parked|"
    r"скоро\s+откроемся|сайт\s+в\s+разработке|в\s+разработке|технич\w+\s+работы|"
    r"мы\s+уже\s+совсем\s+скоро|страница\s+находится\s+в\s+разработке",
    re.I,
)

PARKED_MARKERS = (
    "buy this domain", "domain is for sale", "domain for sale", "this domain may be for sale",
    "sedoparking", "sedo.com", "aftermarket", "dan.com", "undeveloped.com",
    "domain parking", "this domain has been registered", "buy this web address",
    "hugedomains", "domainnamesales", "parklogic", "bodis.com", "above.com",
    "welcome to nginx", "it works!", "apache2 ubuntu default page",
    "index of /", "this page is used to test the proper operation",
    "default web site page", "cgi-bin/", "future home of something quite cool",
)

SITE_URL_RE = re.compile(
    # обычные домены + localhost/127.0.0.1 с любым портом
    r"(?:https?://)?(?:www\.)?"
    r"((?:localhost|127\.0\.0\.1|\d{1,3}(?:\.\d{1,3}){3})(?::\d{2,5})?"
    r"|[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?)*\.[a-z]{2,24})"
    r"(/[^\s<>\"'()\[\]]*)?",
    re.I,
)

# Домены, которые никогда не считаем «сайтом проекта»
NOT_A_SITE_TLDS = ("reddit.com", "t.me", "telegram.org", "pic.twitter.com", "bit.ly")

# Почтовые/сервисные домены — это НЕ сайт клиента (иначе «john@gmail.com»
# превращался бы в «у клиента уже есть сайт»)
EMAIL_HOSTS = (
    "gmail.com", "googlemail.com", "yahoo.com", "outlook.com", "hotmail.com",
    "live.com", "icloud.com", "proton.me", "protonmail.com", "mail.ru", "bk.ru",
    "inbox.ru", "list.ru", "yandex.ru", "ya.ru", "gmx.de", "gmx.net", "web.de",
    "aol.com", "zoho.com", "tutanota.com", "me.com", "msn.com",
)


@dataclass
class SiteCheck:
    """Итог проверки «есть ли у лида сайт»."""
    needs_site: bool          # True = сайта нет / он плохой => лид нам подходит
    status: str               # none | broken | placeholder | weak | ok | unknown
    reason: str               # человекочитаемое объяснение для карточки
    url: str = ""             # какой именно URL проверяли

    @property
    def label(self) -> str:
        return {
            "none": "🔥 САЙТА НЕТ",
            "broken": "💥 САЙТ НЕ РАБОТАЕТ",
            "placeholder": "🔗 ТОЛЬКО СОЦСЕТИ",
            "weak": "🥴 СЛАБЫЙ САЙТ",
            "ok": "✅ САЙТ УЖЕ ЕСТЬ",
            "unknown": "❔ САЙТ ЗАКРЫТ ОТ ПРОВЕРКИ",
        }.get(self.status, "❔ САЙТ НЕ ПРОВЕРЕН")


def normalize_url(raw: str) -> str:
    u = (raw or "").strip().strip("<>\"'),.;")
    if not u:
        return ""
    if u.startswith("//"):
        u = "https:" + u
    if not re.match(r"^https?://", u, re.I):
        u = "https://" + u.lstrip("/")
    return u


def _host_of(url: str) -> str:
    try:
        return (urllib.parse.urlparse(normalize_url(url)).hostname or "").lower()
    except Exception:
        return ""


def is_placeholder_url(url: str) -> bool:
    host = _host_of(url)
    if not host:
        return True
    return any(host == h or host.endswith("." + h) for h in PLACEHOLDER_HOSTS)


SITE_LABEL_RE = re.compile(
    r"(?:сайт|сайти|website|site|web)\s*(?:компании|проекта)?\s*[:\-—]\s*(\S+)", re.I
)


def _canon_host(url: str) -> str:
    """Хост без www — чтобы www.site.com и site.com не считались разными."""
    host = _host_of(url)
    return host[4:] if host.startswith("www.") else host


def extract_labeled_site(text: str) -> str:
    """
    Ищет явную строку вида «Сайт: kcalb.app» / «Website: https://…».
    Такая ссылка считается сайтом клиента, даже если ведёт на linktr.ee —
    дальше её раскроем и проверим.
    """
    m = SITE_LABEL_RE.search(text or "")
    if not m:
        return ""
    raw = m.group(1).strip().strip("<>\"'(),.;")
    if not raw or ("." not in raw and not re.match(r"^[a-z0-9.\-]+:\d{2,5}", raw, re.I)):
        return ""
    labeled = normalize_url(raw)
    # «Сайт: www.example.com» -> https://example.com (www убираем для предсказуемости)
    return _strip_www(labeled)


def _strip_www(url: str) -> str:
    return re.sub(r"^(https?://)www\.", r"\1", url, flags=re.I)


def extract_site_urls(text: str, limit: int = 4) -> List[str]:
    """Достаёт из текста поста домены, которые могут быть сайтом клиента."""
    found: List[str] = []
    text = text or ""
    labeled = extract_labeled_site(text)
    for m in SITE_URL_RE.finditer(text):
        host = m.group(1).lower()
        if not host or "." not in host:
            continue
        # «пиши на john@gmail.com» — это почта, а не сайт
        start = m.start()
        if start > 0 and text[start - 1] == "@":
            continue
        if any(host == h or host.endswith("." + h) for h in EMAIL_HOSTS):
            continue
        if any(host == h or host.endswith("." + h) for h in PLACEHOLDER_HOSTS):
            continue
        if any(host == h or host.endswith("." + h) for h in BOARD_HOSTS):
            continue
        if any(host.endswith(t) for t in NOT_A_SITE_TLDS):
            continue
        if re.search(r"\.(?:png|jpe?g|gif|webp|svg|pdf|zip|rar|mp4|mp3)$", host):
            continue
        url = normalize_url(host + (m.group(2) or ""))
        if url not in found:
            found.append(url)
        if len(found) >= limit:
            break
    if labeled:
        canon = _canon_host(labeled)
        found = [u for u in found if _canon_host(u) != canon]
        found.insert(0, labeled)
    # дедуп по хосту (www/без www, разные пути одного сайта)
    uniq: List[str] = []
    seen_hosts: Set[str] = set()
    for u in found:
        h = _canon_host(u)
        if h and h in seen_hosts:
            continue
        seen_hosts.add(h)
        uniq.append(u)
    return uniq[:limit]


async def _fetch_html(session: aiohttp.ClientSession, url: str) -> dict:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.9,ru;q=0.8",
    }
    try:
        async with session.get(
            url, headers=headers, timeout=aiohttp.ClientTimeout(total=15),
            allow_redirects=True, ssl=False,
        ) as resp:
            body = ""
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "html" in ctype or not ctype:
                try:
                    body = await resp.text(errors="ignore")
                except Exception:
                    body = ""
            return {
                "status": resp.status,
                "html": body,
                "final_url": str(resp.url),
                "location": resp.headers.get("Location", ""),
            }
    except Exception as exc:
        return {"status": 0, "html": "", "final_url": url, "error": str(exc)}


def _visible_text(html_text: str) -> Tuple[str, str, BeautifulSoup]:
    soup = BeautifulSoup(html_text, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "iframe"]):
        tag.decompose()
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    return soup.get_text(" ", strip=True), title, soup


def _weak_reasons(soup: BeautifulSoup, html_text: str, visible: str, title: str, url: str) -> List[str]:
    """Причины считать сайт «плохим» (именно такие лиды нам и нужны)."""
    reasons: List[str] = []
    words = len(visible.split())
    low = html_text.lower()

    if not title.strip():
        reasons.append("нет <title>")
    if not soup.find("meta", attrs={"name": re.compile("^description$", re.I)}):
        reasons.append("нет meta-description")
    if not soup.find("meta", attrs={"name": re.compile("^viewport$", re.I)}):
        reasons.append("нет адаптива (viewport)")
    if not url.lower().startswith("https://"):
        reasons.append("нет HTTPS")
    old_years = [int(y) for y in re.findall(r"(?:©|&copy;|copyright)\D{0,12}(20\d{2})", visible, re.I)]
    if old_years and max(old_years) <= datetime.now().year - 3:
        reasons.append(f"устаревший копирайт ({max(old_years)})")
    if words < 40:
        reasons.append("почти нет текста на странице")
    if re.search(r"powered by (?:wix|tilda|ucoz|joomla|wordpress\.com)", low) and words < 150:
        reasons.append("бесплатный конструктор/шаблон")
    if re.search(r"<frameset|<marquee|table[^>]*width=[\"']?9\d\d", low):
        reasons.append("вёрстка из 2010-х")
    if 0 < len(soup.find_all("a")) <= 2 and words < 120:
        reasons.append("страница-визитка на один экран")
    return reasons


def _is_board_url(url: str) -> bool:
    host = _canon_host(url)
    return any(host == h or host.endswith("." + h) for h in BOARD_HOSTS)


async def audit_site(session: aiohttp.ClientSession, urls, max_check: int = 3) -> SiteCheck:
    """Главная проверка: есть ли реальный рабочий сайт у проекта."""
    if isinstance(urls, str):
        urls = [urls]
    candidates = [normalize_url(u) for u in (urls or []) if u and str(u).strip()]
    candidates = [u for u in dict.fromkeys(candidates) if u]
    # Домен биржи/площадки — это не сайт клиента, не аудируем его вовсе
    candidates = [u for u in candidates if not _is_board_url(u)]
    real = [u for u in candidates if not is_placeholder_url(u)]

    if not candidates:
        return SiteCheck(True, "none", "сайт не указан вообще — в профиле только соцсети/контракт")
    if not real:
        # «Сайт: linktr.ee/xxx» — раскроем прокладку, вдруг под ней настоящий сайт
        for ph in candidates[:2]:
            real_url = await _expand_placeholder(session, ph)
            if real_url:
                check = await audit_site(session, [real_url], max_check=1)
                if not check.needs_site:
                    return check
                break
        return SiteCheck(
            True, "placeholder",
            "вместо сайта только соцсети/заметки (" + ", ".join(_host_of(u) for u in candidates[:3]) + ")",
            candidates[0],
        )

    best_weak: Optional[SiteCheck] = None
    for url in real[:max_check]:
        res = await _fetch_html(session, url)
        status = int(res.get("status") or 0)
        html_text = res.get("html") or ""
        final_url = res.get("final_url") or url
        low = html_text.lower()

        if status == 0:
            # Домен не открывается: не куплен, упал или кривой DNS
            return SiteCheck(True, "broken", f"домен не открывается / упал ({_host_of(url)})", url)
        if status in (401, 403, 429, 503):
            if "cloudflare" in low or "just a moment" in low or "attention required" in low:
                # Не наказываем: скорее всего сайт есть, просто закрыт защитой
                return SiteCheck(False, "unknown", f"сайт за защитой Cloudflare — проверь глазами ({final_url})", final_url)
            return SiteCheck(False, "unknown", f"сайт отвечает {status} (возможно, есть, но закрыт) — {final_url}", final_url)
        if status == 404:
            return SiteCheck(True, "broken", f"на домене 404 — сайт сломан/удалён ({final_url})", final_url)
        if status >= 500:
            return SiteCheck(True, "broken", f"сайт падает с ошибкой HTTP {status} ({final_url})", final_url)
        if status < 200 or status >= 400:
            return SiteCheck(True, "broken", f"сайт отвечает странным кодом {status} ({final_url})", final_url)
        if not html_text.strip():
            # Пустой ответ: скорее всего заглушка/парковка
            return SiteCheck(True, "weak", f"пустая страница без контента ({final_url})", final_url)

        visible, title, soup = _visible_text(html_text)
        words = len(visible.split())

        if any(p in low for p in PARKED_MARKERS) or re.search(
            r"<title>\s*(?:index of|welcome to|apache2|iis windows server)", low
        ):
            return SiteCheck(True, "placeholder", f"домен припаркован / дефолтная страница хостинга ({final_url})", final_url)

        if COMING_SOON_REGEX.search(title) or (
            words < 220 and COMING_SOON_REGEX.search(visible[:1200])
        ):
            return SiteCheck(True, "weak", f"на домене заглушка «Coming soon / в разработке» ({final_url})", final_url)

        # Пустой SPA-каркас: скрипты есть, а контента и меты нет
        is_spa = any(m in low for m in ('id="root"', 'id="app"', "_next/static", "framerusercontent", "data-wf-site", 'type="module"'))
        has_meta = bool(
            soup.find("meta", attrs={"property": re.compile("^og:", re.I)})
            or soup.find("meta", attrs={"name": re.compile("^(description|twitter:)", re.I)})
        )
        if is_spa and words < 25 and not has_meta and len(html_text) < 6000:
            return SiteCheck(True, "weak", f"пустая SPA-оболочка без текста и меты — фактически сайта нет ({final_url})", final_url)

        weak = _weak_reasons(soup, html_text, visible, title, final_url)
        if len(weak) >= 3 or (words < 60 and len(weak) >= 2):
            if best_weak is None:
                best_weak = SiteCheck(
                    True, "weak",
                    "сайт слабый: " + ", ".join(weak[:4]) + f" ({final_url})",
                    final_url,
                )
            continue

        return SiteCheck(False, "ok", f"рабочий сайт уже есть ({final_url})", final_url)

    if best_weak is not None:
        return best_weak
    return SiteCheck(False, "ok", f"рабочий сайт уже есть ({real[0]})", real[0])


async def audit_website_need(session: aiohttp.ClientSession, url: Optional[str]) -> Tuple[bool, str]:
    """Совместимая обёртка: (нужен ли сайт, причина)."""
    check = await audit_site(session, [url] if url else [])
    return check.needs_site, check.reason


# =====================================================================
# ГЛУБОКАЯ ПРОВЕРКА СКРЫТЫХ САЙТОВ (X bio / Telegram bio / smart-домены)
# ----------------------------------------------------------------------
# Команды CTO / memecoin часто НЕ указывают сайт в DexScreener / GeckoTerminal
# (info.websites == []), а постят его только в био X, в био Telegram или на
# «левом» домене вроде <slug>.fun (реальный кейс: snailcat.fun для токена
# $scat, CA 5EpUkeRekk). Поэтому после базового аудита дополнительно шарим
# био соцсетей и зондируем <slug>.<tld>, сверяя найденный сайт с контрактом.
# =====================================================================

FXTWITTER_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; LeadFinder/1.0)"}

# TLD, наиболее вероятные для крипто-проектов (порядок = приоритет)
# Чем больше зон — тем чаще находим сайт, который у проекта реально ЕСТЬ.
# Без этого бот писал «САЙТА НЕТ» проектам с живым сайтом (guavetrade.com и т.п.).
CRYPTO_TLDS = [
    "com", "io", "xyz", "fi", "app", "org", "net", "co", "finance", "fun",
    "sol", "meme", "lol", "site", "network", "gg", "vip", "cc", "me", "online",
    "live", "world", "tech", "exchange", "markets", "capital", "money", "trade",
]

# Суффиксы, которые отрезаем от имён токенов и хэндлов соцсетей
_HANDLE_SUFFIX_RE = re.compile(
    r"(?:_?sol|_?eth|_?base|_?ton|_?bsc|_?cto|_?coin|_?token|_?official|_?hq|"
    r"_?xyz|_?io|_?fun|_?dao|_?finance|_?ai|_?lol|_?meme|_?inu|_?cash|_?tech|"
    r"_?world|_?global|_?pro|_?app|_?site|_?hq)$"
)


# Для активных проб домена оставляем только самые частые зоны: перебор
# 26 зон × 3 слага = 78 DNS-запросов на проект, источник не успевал.
PROBE_TLDS = ["com", "io", "xyz", "fi", "app", "org", "net", "co", "finance", "fun", "gg", "sol"]

# Признаки того, что на домене реально живёт крипто/DeFi-проект, а не парковка.
DEFI_PAGE_MARKERS = (
    "defi", "web3", "blockchain", "liquidity", "staking", "swap", "wallet",
    "token", "crypto", "dex", "amm", "yield", "onchain", "perpetual", "perps",
    "presale", "airdrop", "launchpad", "bridge", "restaking", "vault",
)


def _clean_slug(token: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (token or "").lower())


def _extract_handles(socials: List[str]) -> List[str]:
    handles: List[str] = []
    for s in socials or []:
        for m in re.finditer(r"(?:x\.com|twitter\.com|t\.me)/([A-Za-z0-9_]{3,30})", s):
            handles.append(m.group(1))
    skip = {"share", "i", "status", "photo", "search"}
    return [h for h in dict.fromkeys(handles) if h.lower() not in skip]


SOCIAL_HOSTS_FOR_SLUGS = ("x.com", "twitter.com", "t.me", "telegram.me", "discord.gg",
                          "discord.com", "instagram.com", "youtube.com", "bsky.app")


def social_identifiers(socials: List[str]) -> List[str]:
    """@handles из соцсетей — часто совпадают с доменом проекта (x.com/qHooks_ -> qhooks.xyz)."""
    out: List[str] = []
    for link in socials or []:
        if not any(h in link.lower() for h in SOCIAL_HOSTS_FOR_SLUGS):
            continue
        m = re.search(r"(?:x\.com|twitter\.com|t\.me|telegram\.me|discord\.gg|discord\.com/invite|"
                      r"instagram\.com|youtube\.com/@|bsky\.app/profile)/([A-Za-z0-9_.\-]{3,40})", link)
        if m:
            out.append(m.group(1))
    return list(dict.fromkeys(out))


# Частые концовки ников: YellowProHQ -> yellowpro, HyperHive_Fi -> hyperhive
_TRAILING_NOISE_RE = re.compile(
    r"(?:hq|official|real|global|finance|financial|protocol|exchange|dex|x|_|\d+)$", re.I
)


def build_candidate_slugs(name: str, symbol: str, handles: List[str], socials: Optional[List[str]] = None) -> List[str]:
    slugs = set()
    for ident in social_identifiers(socials or []):
        raw = ident.lower()
        cleaned = _clean_slug(_HANDLE_SUFFIX_RE.sub("", raw))
        if len(cleaned) >= 3:
            slugs.add(cleaned)
        # ник без _/- и без концевого шума: YellowProHQ -> yellowpro
        squashed = _clean_slug(raw)
        trimmed = _TRAILING_NOISE_RE.sub("", squashed)
        for cand in (squashed, trimmed):
            if len(cand) >= 4:
                slugs.add(cand)
    nm = re.sub(r"\(\s*\$[A-Za-z0-9]+\s*\)", "", name or "").strip()
    nm_clean = _clean_slug(nm)
    if len(nm_clean) >= 3:
        slugs.add(nm_clean)
    sym = _clean_slug(symbol or "")
    if 3 <= len(sym) <= 14:
        slugs.add(sym)
    for h in handles:
        hc = _HANDLE_SUFFIX_RE.sub("", h.lower())
        hc = _clean_slug(hc)
        if len(hc) >= 3:
            slugs.add(hc)
    return [s for s in slugs if 3 <= len(s) <= 30][:3]


async def _x_bio_site(session: aiohttp.ClientSession, handle: str) -> Optional[str]:
    """
    Достаёт ссылку из био профиля X (например linktr.ee/kcalbapp).
    Если ссылка ведёт на «прокладку» (linktr.ee, beacons) — раскрываем её,
    потому что там и лежит настоящий сайт проекта.
    """
    for url in (f"https://r.jina.ai/https://x.com/{handle}", f"https://nitter.poast.org/{handle}"):
        try:
            async with session.get(url, headers=FXTWITTER_HEADERS, timeout=aiohttp.ClientTimeout(total=12)) as r:
                if r.status != 200:
                    continue
                body = await r.text(errors="ignore")
        except Exception:
            continue
        found = extract_site_urls(body, limit=3)
        if not found:
            continue
        for cand in found:
            if is_placeholder_url(cand):
                real = await _expand_placeholder(session, cand)
                if real:
                    return real
                continue
            return cand
    return None


async def _expand_placeholder(session: aiohttp.ClientSession, url: str) -> Optional[str]:
    """Раскрывает linktr.ee/beacons и достаёт оттуда настоящий домен проекта."""
    try:
        async with session.get(url, headers=FXTWITTER_HEADERS, timeout=aiohttp.ClientTimeout(total=10)) as r:
            if r.status != 200:
                return None
            body = await r.text(errors="ignore")
    except Exception:
        return None
    for cand in extract_site_urls(body, limit=8):
        if not is_placeholder_url(cand):
            return cand
    return None


async def _fxtwitter_site(session: aiohttp.ClientSession, handle: str) -> Optional[str]:
    try:
        async with session.get(
            f"https://api.fxtwitter.com/{handle}", headers=FXTWITTER_HEADERS, timeout=10
        ) as r:
            if r.status != 200:
                return None
            d = await r.json()
        u = d.get("user") or {}
        site = u.get("website") or {}
        if isinstance(site, dict) and site.get("url"):
            return str(site["url"]).strip()
        desc = u.get("description") or ""
        m = re.search(r'https?://[^\s"\'<>)]+', desc)
        if m:
            return m.group(0)
    except Exception:
        return None
    return None


async def _tme_site(session: aiohttp.ClientSession, handle: str) -> Optional[str]:
    try:
        async with session.get(
            f"https://t.me/{handle}", headers=FXTWITTER_HEADERS, timeout=10
        ) as r:
            if r.status != 200:
                return None
            html_text = await r.text(errors="ignore")
        m = re.search(r'<meta property="og:description" content="([^"]*)"', html_text, re.I)
        if m:
            link = re.search(
                r'https?://(?!t\.me/|telegram\.me/|t\.me\b)[^\s"\'<>)]+', m.group(1)
            )
            if link:
                return link.group(0)
    except Exception:
        return None
    return None


async def _probe_domains(
    session: aiohttp.ClientSession,
    slugs: List[str],
    ca: str,
    symbol: str,
    handles: List[str],
) -> Optional[str]:
    if not slugs:
        return None
    loop = asyncio.get_running_loop()
    domains = [f"{sl}.{tld}" for sl in slugs for tld in PROBE_TLDS]

    ca_sub = (ca or "")[:12].lower()
    sym_l = (symbol or "").lower()
    handle_ls = [h.lower() for h in handles]
    specific_markers = [
        "dexscreener", "pump.fun", "raydium", "uniswap", "solana", "ethereum",
        "presale", "airdrop", "contract", "bscscan", "etherscan", "solscan",
        "coingecko", "coinmarketcap", "metamask", "wallet",
    ]
    if sym_l:
        specific_markers.append("$" + sym_l)

    async def probe(dom: str) -> Optional[str]:
        try:
            await asyncio.wait_for(loop.getaddrinfo(dom, 443), timeout=2.5)
        except Exception:
            return None
        try:
            async with session.get(
                f"https://{dom}",
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0"},
                timeout=aiohttp.ClientTimeout(total=6),
                allow_redirects=True,
                ssl=False,
            ) as resp:
                if resp.status >= 400:
                    return None
                body = (await resp.text(errors="ignore")).lower()
        except Exception:
            return None
        if COMING_SOON_REGEX.search(body):
            return None
        if any(p in body for p in PARKED_MARKERS):
            return None
        # Очень короткая страница (заглушка хостинга/пустой index) — не сайт
        if len(body) < 500:
            return None
        # Совсем никаких следов проекта — не считаем сайтом
        if len(body) < 2000 and not (sym_l and sym_l in body):
            return None
        if ca_sub and ca_sub in body:
            return f"https://{dom}"
        if any(h and len(h) >= 4 and h in body for h in handle_ls):
            return f"https://{dom}"
        if sym_l and len(sym_l) >= 3 and sym_l in body and any(mk in body for mk in specific_markers):
            return f"https://{dom}"
        # Домен построен из названия проекта (guave -> guave.com): если по нему
        # открывается осмысленная страница про крипту/DeFi, это сайт проекта.
        if len(body) > 800 and any(mk in body for mk in DEFI_PAGE_MARKERS):
            return f"https://{dom}"
        if len(body) > 3000 and any(mk in body for mk in specific_markers):
            return f"https://{dom}"
        return None

    probe_sem = asyncio.Semaphore(int(os.getenv("DOMAIN_PROBE_CONCURRENCY", "40")))

    async def _probe_limited(d: str) -> Optional[str]:
        async with probe_sem:
            return await probe(d)

    results = await asyncio.gather(*(_probe_limited(d) for d in domains))
    for res in results:
        if res:
            return res
    return None


async def discover_hidden_website(
    session: aiohttp.ClientSession, cand: dict
) -> SiteCheck:
    """Ищет сайт, спрятанный в био соцсетей или на «левом» домене."""
    socials = cand.get("socials", []) or []
    handles = _extract_handles(socials)[:3]
    ca = cand.get("ca", "")
    symbol = cand.get("symbol", "")
    name = cand.get("name", "")

    bios = await asyncio.gather(
        *([_fxtwitter_site(session, h) for h in handles]
          + [_tme_site(session, h) for h in handles]
          + [_x_bio_site(session, h) for h in handles[:2]])
    )
    bio_urls = [b for b in bios if b and not is_placeholder_url(b)]
    if bio_urls:
        check = await audit_site(session, bio_urls[:3])
        if not check.needs_site:
            return SiteCheck(False, "ok", f"у проекта уже есть сайт (из био соцсетей): {check.url}", check.url)
    # Даже если в био пусто, попробуем домен по нику из соцсетей
    # Один проход по доменам (раньше здесь было два одинаковых — и источник
    # растягивался до 8 минут на цикл).
    slugs = build_candidate_slugs(name, symbol, handles, socials)
    found = await _probe_domains(session, slugs, ca, symbol, handles)
    if found:
        return SiteCheck(False, "ok", f"у проекта уже есть сайт (найден по нику/контракту): {found}", found)

    return SiteCheck(True, "none", "сайт нигде не найден: ни в профиле, ни в био соцсетей")


# =====================================================================
# ПОТОК 5: HACKER NEWS — «SEEKING FREELANCER» (свежие заказы каждую неделю)
# ---------------------------------------------------------------------
# Ask HN: Who wants to be hired / SEEKING FREELANCER / SEEKING WORK.
# Нас интересуют только комментарии SEEKING FREELANCER: «Need a landing page».
# =====================================================================

HN_API = "https://hn.algolia.com/api/v1/search?query=%22SEEKING%20FREELANCER%22&tags=comment&hitsPerPage=100"


async def fetch_hackernews_freelancer(
    session: aiohttp.ClientSession, store: Optional["SeenStore"] = None
) -> Tuple[int, List[LeadItem]]:
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0"}
    leads: List[LeadItem] = []
    scanned = 0
    cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_POST_AGE_DAYS)
    try:
        async with session.get(HN_API, headers=headers, timeout=aiohttp.ClientTimeout(total=25)) as r:
            if r.status != 200:
                return 0, []
            hits = (await r.json()).get("hits") or []
    except Exception:
        return 0, []

    for hit in hits:
        scanned += 1
        text = BeautifulSoup(str(hit.get("comment_text") or ""), "html.parser").get_text(" ", strip=True)
        if not text or "seeking freelancer" not in text.lower():
            continue
        author = str(hit.get("author") or "")
        if not author or author in ("pg", "dang"):
            continue
        published = None
        if hit.get("created_at"):
            try:
                published = datetime.fromisoformat(str(hit["created_at"]).replace("Z", "+00:00"))
            except ValueError:
                published = None
        if published and published < cutoff:
            continue

        # Первая строка — заголовок объявления: "SEEKING FREELANCER | remote | web design"
        head = text.split("|")[0].strip()
        is_match, fit, badges = evaluate_website_lead(
            text, title=head, is_english_source=True, min_score=MIN_BUY_INTENT_SCORE
        )
        if not is_match:
            continue
        lead = LeadItem(
            uid=f"hn:{hit.get('objectID')}",
            source="Hacker News (SEEKING FREELANCER)",
            title=head[:120],
            body=text[:900],
            url=f"https://news.ycombinator.com/item?id={hit.get('objectID')}",
            contact=f"u/{author} — https://news.ycombinator.com/user?id={author}",
            badges=badges,
            fit_percent=fit,
            published=published,
            fingerprint=lead_fingerprint(text),
        )
        lead.site_urls = extract_site_urls(text)
        leads.append(lead)

    leads = await attach_site_status(session, store, leads)
    return scanned, leads


# =====================================================================
# ПОТОК 6: ФРИЛАНС-БИРЖИ С ОТКРЫТЫМИ ЗАКАЗАМИ (RSS, без ключей)
# ---------------------------------------------------------------------
# Freelancer.com / PeoplePerHour / Weworkremotely отдают открытые проекты
# через RSS. Это самый жирный бесплатный поток заказов «нужен сайт».
# =====================================================================

JOB_FEEDS = [
    ("Freelancer.com", "https://www.freelancer.com/rss.xml"),
    ("PeoplePerHour", "https://www.peopleperhour.com/rss/jobs"),
    ("WWR", "https://weworkremotely.com/categories/remote-design-jobs.rss"),
    ("WWR-dev", "https://weworkremotely.com/categories/remote-programming-jobs.rss"),
    ("Remotive", "https://remotive.com/remote-jobs/feed/design"),
    ("Jobspresso", "https://jobspresso.co/?feed=job_feed&job_categories=design"),
    # агрегаторы заказов на фриланс
    ("FreelanceRU", "https://freelance.ru/rss/"),
    ("FL.ru", "https://www.fl.ru/rss/all.xml"),
    ("Kwork", "https://kwork.ru/rss"),
    ("Weblance", "https://weblancer.net/rss/"),
    ("FreelanceHunt", "https://freelancehunt.com/rss/projects"),
    ("Upwork", "https://www.upwork.com/ab/feed/jobs/rss?q=website"),
    ("Guru", "https://www.guru.com/rss/jobs/"),
    ("DesignCrowd", "https://www.designcrowd.com/rss"),
]


def _rss_items(xml_text: str) -> List[dict]:
    """Разбор RSS/Atom регулярками: не зависит от lxml и не теряет поля."""
    out: List[dict] = []
    if not xml_text:
        return out
    import warnings as _w
    _w.filterwarnings("ignore")
    blocks = [m.group(0) for m in re.finditer(r"<(?:item|entry)\b.*?</(?:item|entry)>", xml_text, re.S | re.I)]
    if not blocks:
        return out
    for block in blocks:
        def _tag(name: str) -> str:
            m = re.search(rf"<{name}\b[^>]*>(.*?)</{name}>", block, re.S | re.I)
            if not m:
                return ""
            return BeautifulSoup(m.group(1), "html.parser").get_text(" ", strip=True).strip()

        link = ""
        lm = re.search(r"""<link\b[^>]*href=["']([^"']+)["']""", block, re.I)
        if lm:
            link = lm.group(1).strip()
        if not link:
            link = _tag("link").strip()
        if not link:
            lm2 = re.search(r"<guid\b[^>]*>(.*?)</guid>", block, re.S | re.I)
            if lm2 and lm2.group(1).strip().startswith("http"):
                link = lm2.group(1).strip()
        out.append({
            "title": _tag("title"),
            "desc": _tag("description") or _tag("summary") or _tag("content"),
            "link": link,
            "date": _tag("pubDate") or _tag("published") or _tag("updated"),
        })
    return out


def _parse_feed_date(raw) -> Optional[datetime]:
    raw = str(raw or "").strip()
    if not raw:
        return None
    # unix-время (Arbeitnow, RemoteOK отдают epoch)
    if raw.isdigit() and len(raw) >= 9:
        try:
            return datetime.fromtimestamp(int(raw), tz=timezone.utc)
        except (ValueError, OSError):
            return None
    for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S %Z",
                "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(raw, fmt)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


async def fetch_freelance_feeds(
    session: aiohttp.ClientSession, store: Optional["SeenStore"] = None
) -> Tuple[int, List[LeadItem]]:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept": "application/rss+xml, application/xml, text/xml, */*",
    }
    cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_POST_AGE_DAYS)
    leads: List[LeadItem] = []
    scanned = 0

    async def one(name: str, url: str) -> Tuple[str, List[dict]]:
        try:
            async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=25)) as r:
                if r.status != 200:
                    return name, []
                return name, _rss_items(await r.text(errors="ignore"))
        except Exception:
            return name, []

    for name, items in await asyncio.gather(*(one(n, u) for n, u in JOB_FEEDS)):
        for it in items:
            scanned += 1
            title = it["title"]
            desc = it["desc"]
            link = it["link"]
            if not title or not link:
                continue
            published = _parse_feed_date(it["date"])
            if published and published < cutoff:
                continue
            is_match, fit, badges = evaluate_website_lead(
                desc, title=title, is_english_source=True, min_score=MIN_BUY_INTENT_SCORE
            )
            if not is_match:
                continue
            lead = LeadItem(
                uid=f"feed:{name}:{hashlib.md5(link.encode()).hexdigest()[:16]}",
                source=f"{name}",
                title=title[:160],
                body=(desc or title)[:900],
                url=link,
                contact=link,
                badges=badges,
                fit_percent=fit,
                published=published,
                fingerprint=lead_fingerprint(f"{title} {desc}"),
            )
            lead.site_urls = extract_site_urls(desc)
            leads.append(lead)

    if store is not None:
        leads = [l for l in leads if not store.is_seen(l.uid)]
    leads = await attach_site_status(session, store, leads, concurrency=10)
    return scanned, leads


# =====================================================================
# ПОТОК 7: STACK EXCHANGE (Webmasters / Freelancing) — API, без ключа
# ---------------------------------------------------------------------

SE_SITES = [("webmasters", "Webmasters"), ("freelancing", "Freelancing")]
SE_API = ("https://api.stackexchange.com/2.3/questions?site={site}"
          "&fromdate={fd}&order=desc&sort=creation&pagesize=50")


async def fetch_stackexchange(
    session: aiohttp.ClientSession, store: Optional["SeenStore"] = None
) -> Tuple[int, List[LeadItem]]:
    headers = {"User-Agent": "Mozilla/5.0"}
    cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_POST_AGE_DAYS)
    fd = int(cutoff.timestamp())
    leads: List[LeadItem] = []
    scanned = 0

    async def one(site: str, label: str) -> List[dict]:
        try:
            async with session.get(SE_API.format(site=site, fd=fd), headers=headers,
                                   timeout=aiohttp.ClientTimeout(total=25)) as r:
                if r.status != 200:
                    return []
                return (await r.json()).get("items") or []
        except Exception:
            return []

    for (site, label), items in zip(SE_SITES, await asyncio.gather(*(one(s, l) for s, l in SE_SITES))):
        for q in items:
            scanned += 1
            title = str(q.get("title") or "")
            link = str(q.get("link") or "")
            if not title or not link:
                continue
            owner = (q.get("owner") or {}).get("display_name") or "user"
            published = None
            if q.get("creation_date"):
                published = datetime.fromtimestamp(int(q["creation_date"]), tz=timezone.utc)
            is_match, fit, badges = evaluate_website_lead(
                title, title=title, is_english_source=True, min_score=MIN_BUY_INTENT_SCORE
            )
            if not is_match:
                continue
            lead = LeadItem(
                uid=f"se:{site}:{q.get('question_id')}",
                source=f"StackExchange ({label})",
                title=title[:160],
                body=title,
                url=link,
                contact=f"{owner} — {link}",
                badges=badges,
                fit_percent=fit,
                published=published,
                fingerprint=lead_fingerprint(title),
            )
            lead.site_urls = []
            leads.append(lead)

    if store is not None:
        leads = [l for l in leads if not store.is_seen(l.uid)]
    leads = await attach_site_status(session, store, leads, concurrency=10)
    return scanned, leads


# =====================================================================
# ПОТОК 8: GITHUB ISSUES «hiring» / «looking for a developer» (API, без ключа)
# ---------------------------------------------------------------------

GH_SEARCH = ("https://api.github.com/search/issues?q={q}+in:title+type:issue"
             "&sort=created&order=desc&per_page=50")


async def fetch_github_hiring(
    session: aiohttp.ClientSession, store: Optional["SeenStore"] = None
) -> Tuple[int, List[LeadItem]]:
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/vnd.github+json"}
    cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_POST_AGE_DAYS)
    queries = [
        '"hiring" website', '"hiring" designer', '"looking for" developer website',
        '"need a" website', '"paid" landing page', '"hiring" "web developer"',
        '"bounty" website', '"hiring" "framer"', '"hiring" "landing page"',
        '"need" "web designer"', '"paid" "web designer"', '"looking for" "web designer"',
    ]
    leads: List[LeadItem] = []
    scanned = 0

    async def one(q: str) -> List[dict]:
        try:
            async with session.get(GH_SEARCH.format(q=urllib.parse.quote(q)), headers=headers,
                                   timeout=aiohttp.ClientTimeout(total=25)) as r:
                if r.status != 200:
                    return []
                return (await r.json()).get("items") or []
        except Exception:
            return []

    for items in await asyncio.gather(*(one(q) for q in queries)):
        for it in items:
            scanned += 1
            title = str(it.get("title") or "")
            body = str(it.get("body") or "")
            link = str(it.get("html_url") or "")
            if not title or not link:
                continue
            published = None
            if it.get("created_at"):
                try:
                    published = datetime.fromisoformat(str(it["created_at"]).replace("Z", "+00:00"))
                except ValueError:
                    published = None
            if published and published < cutoff:
                continue
            is_match, fit, badges = evaluate_website_lead(
                body[:2000], title=title, is_english_source=True, min_score=MIN_BUY_INTENT_SCORE
            )
            if not is_match:
                continue
            repo = (it.get("repository_url") or "").rsplit("/", 2)[-2:]
            lead = LeadItem(
                uid=f"gh:{it.get('id')}",
                source=f"GitHub ({'/'.join(repo)})" if repo else "GitHub",
                title=title[:160],
                body=(body or title)[:900],
                url=link,
                contact=str((it.get("user") or {}).get("login") or link),
                badges=badges,
                fit_percent=fit,
                published=published,
                fingerprint=lead_fingerprint(f"{title} {body[:300]}"),
            )
            lead.site_urls = extract_site_urls(body[:1500])
            leads.append(lead)

    if store is not None:
        leads = [l for l in leads if not store.is_seen(l.uid)]
    leads = await attach_site_status(session, store, leads, concurrency=10)
    return scanned, leads


# =====================================================================
# ПОТОК 9: БИРЖИ С ОТКРЫТЫМ API (RemoteOK / Arbeitnow / Jobicy) — без ключей
# =====================================================================
# Эти биржи отдают ВСЕ вакансии сразу одним JSON — сотни штук за запрос.

OPEN_APIS = [
    ("RemoteOK", "https://remoteok.com/api"),
    ("Arbeitnow", "https://www.arbeitnow.com/api/job-board-api"),
    ("Jobicy-design", "https://jobicy.com/api/v2/remote-jobs?count=50&industry=design"),
    ("Jobicy-dev", "https://jobicy.com/api/v2/remote-jobs?count=50&industry=programming"),
    ("Jobicy-marketing", "https://jobicy.com/api/v2/remote-jobs?count=50&industry=marketing"),
    ("Jobicy-web", "https://jobicy.com/api/v2/remote-jobs?count=50&industry=web"),
    ("Himalayas", "https://himalayas.app/jobs/api?limit=100"),
    ("Rework", "https://arbeitnow.com/api/job-board-api?page=2"),
]


_HTML_TAG_RE = re.compile(r"<\s*/?\s*[a-zA-Z][^<>]{0,200}>")
_HTML_ENTITY_MAP = {
    "&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"', "&#39;": "'",
    "&apos;": "'", "&nbsp;": " ", "&mdash;": "—", "&ndash;": "–",
    "&rsquo;": "’", "&lsquo;": "‘", "&ldquo;": "“", "&rdquo;": "”", "&hellip;": "…",
}


def clean_html(text: str) -> str:
    """Убирает разметку из описаний вакансий.

    Биржи отдают HTML прямо в поле description, и в Telegram приезжало
    «<p style=text-align:start><strong>Senior Network Engineer</strong>».
    """
    if not text:
        return ""
    t = str(text)
    # переносы строк до вырезания тегов, иначе «</p><p>» склеит слова
    t = re.sub(r"<\s*br\s*/?\s*>", "\n", t, flags=re.I)
    t = re.sub(r"</\s*(?:p|div|li|tr|h[1-6])\s*>", "\n", t, flags=re.I)
    t = re.sub(r"<\s*li\b[^<>]*>", "• ", t, flags=re.I)
    t = _HTML_TAG_RE.sub(" ", t)
    for ent, ch in _HTML_ENTITY_MAP.items():
        t = t.replace(ent, ch)
    t = re.sub(r"&#(\d{2,5});", lambda m: chr(int(m.group(1))) if int(m.group(1)) < 0x10000 else "", t)
    # бывает ДВОЙНОЕ экранирование (&lt;p&gt;): после раскодирования снова теги
    if "<" in t:
        t = _HTML_TAG_RE.sub(" ", t)
    t = t.replace("\xa0", " ")
    t = re.sub(r"[ \t]{2,}", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def _json_jobs(payload) -> List[dict]:
    """Приводит ответ разных бирж к единому виду."""
    out: List[dict] = []
    if isinstance(payload, dict):
        items = payload.get("jobs") or payload.get("data") or payload.get("results") or []
    elif isinstance(payload, list):
        items = payload
    else:
        items = []
    for it in items:
        if not isinstance(it, dict):
            continue
        out.append({
            "title": clean_html(str(it.get("position") or it.get("title")
                                    or it.get("job_title") or "")),
            "desc": clean_html(str(it.get("description") or it.get("jobDescription")
                                   or it.get("excerpt") or "")),
            "url": str(it.get("url") or it.get("job_url") or it.get("apply_url") or it.get("slug") or ""),
            "company": str(it.get("company") or it.get("company_name") or it.get("companyName")
                           or it.get("employer_name") or ""),
            "date": str(it.get("date") or it.get("epoch") or it.get("created_at") or it.get("pubDate") or ""),
        })
    return out


async def fetch_open_job_apis(
    session: aiohttp.ClientSession, store: Optional["SeenStore"] = None
) -> Tuple[int, List[LeadItem]]:
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0"}
    cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_POST_AGE_DAYS)
    leads: List[LeadItem] = []
    scanned = 0

    async def one(name: str, url: str) -> Tuple[str, List[dict]]:
        try:
            async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=30)) as r:
                if r.status != 200:
                    return name, []
                return name, _json_jobs(await r.json(content_type=None))
        except Exception:
            return name, []

    for name, jobs in await asyncio.gather(*(one(n, u) for n, u in OPEN_APIS)):
        for job in jobs:
            scanned += 1
            title, desc, link = job["title"], job["desc"], job["url"]
            if not title or not link:
                continue
            published = _parse_feed_date(job["date"])
            if published and published < cutoff:
                continue
            is_match, fit, badges = evaluate_website_lead(
                desc, title=title, is_english_source=True, min_score=MIN_BUY_INTENT_SCORE
            )
            if not is_match:
                continue
            lead = LeadItem(
                uid=f"api:{name}:{hashlib.md5(link.encode()).hexdigest()[:16]}",
                source=f"{name} ({job['company'][:28]})" if job["company"] else name,
                title=title[:160],
                body=(desc or title)[:900],
                url=link,
                contact=job["company"] or link,
                badges=badges,
                fit_percent=fit,
                published=published,
                fingerprint=lead_fingerprint(f"{title} {desc[:200]}"),
            )
            lead.site_urls = extract_site_urls(desc[:1500])
            leads.append(lead)

    if store is not None:
        leads = [l for l in leads if not store.is_seen(l.uid)]
    leads = await attach_site_status(session, store, leads, concurrency=10)
    return scanned, leads


# =====================================================================
# ПОТОК 10: DISCORD (каналы #hiring) — нужен DISCORD_TOKEN в .env
# ---------------------------------------------------------------------
# Боты Discord не могут читать все серверы подряд: канал должен быть указан
# в DISCORD_CHANNELS (ID каналов через запятую), а бот — добавлен на сервер.
# =====================================================================

DISCORD_API = "https://discord.com/api/v10/channels/{cid}/messages?limit={limit}"
DISCORD_GUILDS_API = "https://discord.com/api/v10/users/@me/guilds"
DISCORD_GUILD_CHANNELS_API = "https://discord.com/api/v10/guilds/{gid}/channels"
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
DISCORD_CHANNELS = [c.strip() for c in os.getenv("DISCORD_CHANNELS", "").split(",") if c.strip()]
ENABLE_DISCORD = os.getenv("ENABLE_DISCORD", "false").lower() == "true"
DISCORD_POLL_SECONDS = int(os.getenv("DISCORD_POLL_SECONDS", "300"))

# АВТОПОИСК КАНАЛОВ: вместо ручного копирования ID бот проходит по всем серверам,
# куда его добавили, и сам берёт каналы с «заказными» названиями.
AUTO_DISCORD_CHANNELS = os.getenv("DISCORD_AUTO_CHANNELS", "true").lower() == "true"
# Слова в названии канала — по ним канал считается «там ищут исполнителей».
DISCORD_CHANNEL_NAME_HINTS = [
    "hiring", "hire", "job", "jobs", "gig", "gigs", "work", "freelance",
    "for-hire", "forhire", "looking-for", "looking_for", "lf-work",
    "web-design", "webdesign", "web-design", "design-jobs", "designjob",
    "dev-jobs", "developer", "developers", "webdev", "frontend",
    "paid", "bounty", "commission", "marketplace", "services",
    "startup", "startups", "founder", "founders", "build", "projects",
    "web3", "crypto-jobs", "nft", "defi", "solana", "collab",
    "talent", "recruit", "vacancy", "vacancies", "заказ", "вакансии",
]
# Каналы, которые точно не заказы — исполнители, флуд, объявления сервера.
DISCORD_CHANNEL_NAME_STOP = [
    "look-for-work", "looking-for-work", "lfg", "portfolio", "showcase",
    "self-promo", "selfpromo", "promo", "advertise", "advertisement",
    "intro", "introductions", "rules", "announcements", "news", "general",
    "off-topic", "offtopic", "memes", "chat", "welcome", "verify", "roles",
    "support", "help", "feedback", "bug", "mod", "admin",
]


def discord_channel_is_wanted(name: str) -> bool:
    """Канал с таким названием стоит читать? «#looking-for-work» — нет, «#hiring» — да."""
    n = (name or "").lower().replace("_", "-").strip()
    if not n:
        return False
    # стоп-слова важнее: «#design-portfolio» не заказы, хотя внутри есть «design»
    for bad in DISCORD_CHANNEL_NAME_STOP:
        if bad in n:
            return False
    return any(h in n for h in DISCORD_CHANNEL_NAME_HINTS)


async def discover_discord_channels(
    session: aiohttp.ClientSession, headers: dict
) -> List[str]:
    """Сам находит каналы на всех серверах, где бот уже стоит.

    Ручное копирование ID — самая частая причина «Discord не работает».
    Тут бот сам спросит список серверов и их каналов, а мы отберём те,
    где по названию ищут исполнителей.
    """
    found: List[str] = []
    try:
        async with session.get(DISCORD_GUILDS_API, headers=headers,
                               timeout=aiohttp.ClientTimeout(total=20)) as r:
            if r.status == 401:
                log.warning("Discord: токен неверный (401) — проверь DISCORD_TOKEN в discord.env")
                return []
            if r.status != 200:
                log.warning("Discord: не смог получить список серверов (%s)", r.status)
                return []
            guilds = await r.json(content_type=None)
    except Exception as e:
        log.warning("Discord: сеть недоступна (%s)", e)
        return []

    if not isinstance(guilds, list):
        return []

    log.info("Discord: бот на %d серверах — ищу каналы с заказами", len(guilds))
    for g in guilds:
        gid = str(g.get("id") or "")
        gname = str(g.get("name") or "?")
        if not gid:
            continue
        try:
            await asyncio.sleep(0.25)
            async with session.get(DISCORD_GUILD_CHANNELS_API.format(gid=gid), headers=headers,
                                   timeout=aiohttp.ClientTimeout(total=20)) as r:
                if r.status == 403:
                    log.info("Discord: сервер «%s» — боту не дали доступ к каналам", gname)
                    continue
                if r.status != 200:
                    continue
                chans = await r.json(content_type=None)
        except Exception:
            continue
        if not isinstance(chans, list):
            continue
        picked = 0
        for ch in chans:
            # 0 = текстовый канал; форумы (15) и объявления (5) тоже читаемы
            if ch.get("type") not in (0, 5, 15):
                continue
            if not discord_channel_is_wanted(str(ch.get("name") or "")):
                continue
            cid = str(ch.get("id") or "")
            if cid and cid not in found:
                found.append(cid)
                picked += 1
        if picked:
            log.info("Discord: «%s» → %d подходящих каналов", gname, picked)
    return found


async def fetch_discord_hiring(
    session: aiohttp.ClientSession, store: Optional["SeenStore"] = None
) -> Tuple[int, List[LeadItem]]:
    if not DISCORD_TOKEN:
        return 0, []
    headers_auth = {"Authorization": f"Bot {DISCORD_TOKEN}",
                    "User-Agent": "DiscordBot (leadfinder, 1.0)"}

    # Список каналов: введённые руками + найденные автоматически.
    channels = list(DISCORD_CHANNELS)
    if AUTO_DISCORD_CHANNELS:
        auto = await discover_discord_channels(session, headers_auth)
        for cid in auto:
            if cid not in channels:
                channels.append(cid)
        if auto:
            log.info("Discord: всего опрашиваю %d каналов (%d введено руками, %d найдено само)",
                     len(channels), len(DISCORD_CHANNELS), len(auto))
    if not channels:
        log.info("Discord: ни одного канала не найдено. Добавь бота на сервер "
                 "или впиши ID каналов в DISCORD_CHANNELS")
        return 0, []
    headers = headers_auth
    cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_POST_AGE_DAYS)
    leads: List[LeadItem] = []
    scanned = 0

    # Discord банит за «долбёжку»: глобально 50 запросов/сек, но по каналу
    # ~5 запросов/5 сек. Поэтому идём последовательно с паузой и уважаем
    # Retry-After при 429 — иначе бота просто заблокируют.
    pause = float(os.getenv("DISCORD_PAUSE_SECONDS", "0.35"))

    async def one(cid: str) -> Tuple[str, List[dict]]:
        for attempt in range(3):
            try:
                _limit = min(100, int(os.getenv("DISCORD_MESSAGES_PER_CHANNEL", "50")))
                async with session.get(DISCORD_API.format(cid=cid, limit=_limit), headers=headers,
                                       timeout=aiohttp.ClientTimeout(total=20)) as r:
                    if r.status == 429:
                        try:
                            wait = float(((await r.json(content_type=None)).get("retry_after") or 2))
                        except Exception:
                            wait = 2.0
                        log.warning("Discord просит подождать %.1f сек (лимит запросов)", wait)
                        await asyncio.sleep(min(wait, 30))
                        continue
                    if r.status == 403:
                        log.warning("Discord: нет доступа к каналу %s — проверь, что бот на сервере "
                                    "и у него есть «Read Message History»", cid)
                        return cid, []
                    if r.status != 200:
                        return cid, []
                    data = await r.json(content_type=None)
                    return cid, data if isinstance(data, list) else []
            except Exception:
                await asyncio.sleep(1.0 + attempt)
        return cid, []

    # последовательно, а не залпом: так 40-50 каналов проходят без бана
    results = []
    for c in channels:
        results.append(await one(c))
        await asyncio.sleep(pause)

    for cid, msgs in results:
        for m in msgs:
            scanned += 1
            text = str(m.get("content") or "").strip()
            if len(text) < 40:
                continue
            published = None
            if m.get("timestamp"):
                try:
                    published = datetime.fromisoformat(str(m["timestamp"]).replace("Z", "+00:00"))
                except ValueError:
                    published = None
            if published and published < cutoff:
                continue
            is_match, fit, badges = evaluate_website_lead(
                text, is_english_source=True, min_score=MIN_BUY_INTENT_SCORE
            )
            if not is_match:
                continue
            lead = LeadItem(
                uid=f"discord:{cid}:{m.get('id')}",
                source="Discord (#hiring)",
                title=text.split("\n")[0][:120],
                body=text[:900],
                url=f"https://discord.com/channels/{m.get('guild_id', '@me')}/{cid}/{m.get('id')}",
                contact=f"<@{m.get('author', {}).get('id')}>" if isinstance(m.get("author"), dict) else "Discord",
                badges=badges,
                fit_percent=fit,
                published=published,
                fingerprint=lead_fingerprint(text),
            )
            lead.site_urls = extract_site_urls(text)
            leads.append(lead)

    if store is not None:
        leads = [l for l in leads if not store.is_seen(l.uid)]
    leads = await attach_site_status(session, store, leads, concurrency=10)
    return scanned, leads


# =====================================================================
# ПАМЯТЬ ПРОСМОТРЕННЫХ ЛИДОВ (SQLite)
# =====================================================================

def lead_fingerprint(text: str) -> str:
    """
    Отпечаток содержимого, чтобы один и тот же заказ из разных каналов
    (или перепост) не приходил дважды.
    """
    low = (text or "").lower()
    low = re.sub(r"https?://\S+", " ", low)
    low = re.sub(r"@[a-z0-9_]+", " ", low)
    low = re.sub(r"[^a-zа-яё0-9 ]", " ", low)
    words = [w for w in low.split() if len(w) > 3]
    # самые «смысловые» слова — начало текста важнее
    core = " ".join(sorted(set(words))[:60])
    return hashlib.md5(core.encode("utf-8", "ignore")).hexdigest()


class SeenStore:
    """
    Память устроена в 2 слоя:
      • seen      — uid постов, которые уже присылали (без вечных дублей);
      • site_cache — кэш проверок доменов (TTL), чтобы не дёргать один и тот же
                     сайт на каждом цикле и не «терять» сайт из-за таймаута.
    """

    SITE_TTL_HOURS = int(os.getenv("SITE_CHECK_TTL_HOURS", "36"))

    # Версия логики: при её смене память прошлых находок сбрасывается один раз,
    # чтобы после обновления фильтра пришли заявки, которые раньше отсекались.
    LOGIC_VERSION = "15"

    def __init__(self, db_path: Path):
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS seen (uid TEXT PRIMARY KEY, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS site_cache ("
            "host TEXT PRIMARY KEY, needs_site INTEGER, status TEXT, reason TEXT, url TEXT,"
            "checked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)"
        )
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS fingerprints ("
            "fp TEXT PRIMARY KEY, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        self.conn.commit()

        # ВАЖНО: обновление версии НЕ стирает память.
        # Раньше при каждом апдейте фильтра память чистилась, и бот заново
        # присылал всё, что уже присылал — именно из-за этого были дубли.
        cur = self.conn.execute("SELECT value FROM meta WHERE key = 'logic_version'")
        row = cur.fetchone()
        current = row[0] if row else ""
        if current != self.LOGIC_VERSION:
            self.conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('logic_version', ?)", (self.LOGIC_VERSION,)
            )
            self.conn.commit()
            log.info(
                "Lead Finder: версия фильтра v%s. Память прошлых лидов сохранена — "
                "повторов не будет (очистить: python bot.py --reset).", self.LOGIC_VERSION,
            )

    def is_seen(self, uid: str) -> bool:
        cur = self.conn.execute("SELECT 1 FROM seen WHERE uid = ?", (uid,))
        return cur.fetchone() is not None

    def mark_seen(self, uid: str) -> None:
        self.conn.execute("INSERT OR IGNORE INTO seen (uid) VALUES (?)", (uid,))
        self.conn.commit()

    def is_duplicate(self, fp: str) -> bool:
        if not fp:
            return False
        cur = self.conn.execute("SELECT 1 FROM fingerprints WHERE fp = ?", (fp,))
        return cur.fetchone() is not None

    def mark_fingerprint(self, fp: str) -> None:
        if fp:
            self.conn.execute("INSERT OR IGNORE INTO fingerprints (fp) VALUES (?)", (fp,))
            self.conn.commit()

    def reset(self) -> None:
        self.conn.execute("DELETE FROM seen")
        self.conn.execute("DELETE FROM fingerprints")
        self.conn.execute("DELETE FROM site_cache")
        self.conn.commit()

    def forget_last(self, count: int = 30) -> int:
        """Забывает N последних «отправленных», чтобы прислать их заново."""
        cur = self.conn.execute("SELECT uid FROM seen ORDER BY rowid DESC LIMIT ?", (max(1, count),))
        uids = [r[0] for r in cur.fetchall()]
        for uid in uids:
            self.conn.execute("DELETE FROM seen WHERE uid = ?", (uid,))
        self.conn.commit()
        return len(uids)

    # ---------- кэш проверки сайтов ----------
    def get_site(self, host: str) -> Optional["SiteCheck"]:
        if not host:
            return None
        try:
            cur = self.conn.execute(
                "SELECT needs_site, status, reason, url, checked_at FROM site_cache WHERE host = ?", (host,)
            )
            row = cur.fetchone()
        except sqlite3.Error:
            return None
        if not row:
            return None
        needs, status, reason, url, checked_at = row
        try:
            ts = datetime.fromisoformat(str(checked_at)).replace(tzinfo=timezone.utc)
        except ValueError:
            try:
                ts = datetime.strptime(str(checked_at), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            except ValueError:
                return None
        if datetime.now(timezone.utc) - ts > timedelta(hours=self.SITE_TTL_HOURS):
            return None
        # «unknown» не кэшируем — сайт мог временно лечь
        if status == "unknown":
            return None
        return SiteCheck(bool(needs), str(status), str(reason), str(url or ""))

    def set_site(self, check: "SiteCheck") -> None:
        host = _host_of(check.url or "")
        if not host or check.status == "unknown":
            return
        self.conn.execute(
            "INSERT OR REPLACE INTO site_cache (host, needs_site, status, reason, url, checked_at)"
            " VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
            (host, 1 if check.needs_site else 0, check.status, check.reason, check.url),
        )
        self.conn.commit()


# =====================================================================
# АККУРАТНОЕ ОФОРМЛЕНИЕ СООБЩЕНИЯ В TELEGRAM (ПОЛНЫЙ ТЕКСТ + БЕЗ МУСОРА)
# =====================================================================

def smart_trim(text: str, max_len: int) -> str:
    """
    Оставляет полный текст как есть. Если текст длиннее лимита Telegram —
    обрезает строго по границе целого слова и ставит аккуратное многоточие «...».
    """
    cleaned = re.sub(r"\n{3,}", "\n\n", text.strip())
    if len(cleaned) <= max_len:
        return cleaned
    cut = cleaned[: max_len - 3]
    last_space = max(cut.rfind(" "), cut.rfind("\n"))
    if last_space > max_len // 2:
        cut = cut[:last_space]
    return cut.rstrip(" ,;:-—.") + "..."


def fit_parts(percent: int) -> Tuple[int, str]:
    """
    Просто «насколько это мне подходит» + процент. Без заголовков,
    двоеточий и лишних слов — только оценка и цифра.
    """
    p = max(1, min(99, int(percent)))
    if p >= 92:
        verdict = "отлично подходит"
    elif p >= 85:
        verdict = "хорошо подходит"
    elif p >= 75:
        verdict = "подходит"
    elif p >= 65:
        verdict = "подходит частично"
    elif p >= 50:
        verdict = "слабо подходит"
    else:
        verdict = "почти не подходит"
    return p, verdict


def fit_verdict(percent: int) -> str:
    """Готовая строка вида «96% отлично подходит»."""
    p, verdict = fit_parts(percent)
    return f"{p}% {verdict}"


def describe_fit(percent: int) -> str:
    """Совместимость со старым кодом/тестами."""
    return fit_verdict(percent)


GENERIC_BADGES = {"🌐 НУЖЕН САЙТ", "🔥 БЕЗ САЙТА"}


SITE_LABELS = {"🔥 САЙТА НЕТ", "💥 САЙТ НЕ РАБОТАЕТ", "🔗 ТОЛЬКО СОЦСЕТИ",
               "🥴 СЛАБЫЙ САЙТ", "✅ САЙТ УЖЕ ЕСТЬ", "❔ САЙТ ЗАКРЫТ ОТ ПРОВЕРКИ"}


def _concrete_reasons(lead: LeadItem) -> str:
    """Конкретные причины, ПОЧЕМУ лид подошёл (а не просто «подходит X%»)."""
    reasons = [b for b in (lead.badges or []) if b not in GENERIC_BADGES and b not in SITE_LABELS]
    if reasons:
        return " · ".join(reasons)
    badges_str = " ".join(lead.badges or [])
    if "CRYPTO" in badges_str:
        return "крипто-проект, нужен сайт"
    return "сайт / лендинг"


def format_telegram_html(lead: LeadItem) -> str:
    badges_str = " · ".join(lead.badges) if lead.badges else "🌐 НУЖЕН САЙТ"
    fit_percent, fit_text = fit_parts(lead.fit_percent)
    reasons = _concrete_reasons(lead)

    header_lines = []
    if lead.published:
        age_days = (datetime.now(timezone.utc) - lead.published).days
        if age_days <= 1:
            age_str = "сегодня"
        elif age_days < 30:
            age_str = f"{age_days} дн. назад"
        else:
            age_str = f"{lead.published:%d.%m.%Y}"
        header_lines.append(f"📅 <b>Опубликовано:</b> {html.escape(age_str)}")
    header_lines = header_lines + [
        f"<b>{html.escape(badges_str)}</b>",
        f"🎯 <b>{fit_percent}%</b> {html.escape(fit_text)}"
        + (f" · {html.escape(reasons)}" if reasons else ""),
        f"📡 <b>Источник:</b> {html.escape(lead.source)}",
    ]
    if lead.site_status:
        header_lines.append(f"🔎 <b>Проверка сайта:</b> {html.escape(smart_trim(lead.site_status, 300))}")

    # Чистим HTML на выходе тоже: биржи отдают разметку в описании,
    # и в Telegram приезжало «</p><p><strong>Join our team».
    title_clean = clean_html(lead.title).strip()
    body_clean = clean_html(lead.body).strip()
    if title_clean and not body_clean.lower().startswith(title_clean.lower()[:40]):
        header_lines.append(f"\n📌 <b>{html.escape(smart_trim(title_clean, 240))}</b>")

    # Без громоздкого ИИ-промпта у нас свободно ~3300 символов — помещается ВЕСЬ пост целиком!
    full_body = smart_trim(body_clean, 3000) if body_clean else ""

    parts = ["\n".join(header_lines)]
    if full_body:
        parts.append(html.escape(full_body))

    contact_bits = []
    if lead.contact:
        contact_bits.append(f"👤 <b>Контакт:</b> {html.escape(smart_trim(lead.contact, 300))}")
    if lead.site_url:
        contact_bits.append(f"🌐 <b>Их сайт:</b> <a href=\"{html.escape(lead.site_url, quote=True)}\">{html.escape(lead.site_url)}</a>")
    contact_bits.append(f"🔗 <a href=\"{html.escape(lead.url, quote=True)}\">Открыть оригинал</a>")
    parts.append("\n".join(contact_bits))

    return "\n\n".join(parts)


TELEGRAM_WARNED: Set[str] = set()


def _console_lead(lead: LeadItem) -> None:
    print("\n" + "=" * 74)
    print(f"[Lead Finder] {' · '.join(lead.badges)}")
    _fp, _ft = fit_parts(lead.fit_percent)
    print(f"Оценка              : {_fp}% {_ft} — {_concrete_reasons(lead)}")
    print(f"Источник           : {lead.source}")
    if lead.site_status:
        print(f"Проверка сайта     : {lead.site_status}")
    if lead.title:
        print(f"Заголовок          : {smart_trim(lead.title, 200)}")
    print(f"Текст              : {smart_trim(clean_html(lead.body), 400)}")
    if lead.published:
        print(f"Опубликовано       : {lead.published:%d.%m.%Y}")
    print(f"Контакт            : {lead.contact}")
    print(f"Ссылка             : {lead.url}")
    print("=" * 74)


def _friendly_tg_error(exc_or_status) -> str:
    """Переводит сетевую ошибку в понятную инструкцию."""
    text = str(exc_or_status)
    low = text.lower()
    if isinstance(exc_or_status, int):
        if exc_or_status == 401:
            return "BOT_TOKEN неверный или отозван — проверь токен в .env"
        if exc_or_status == 400:
            return "Telegram ответил 400: чат не найден. Проверь OWNER_CHAT_ID и нажми Start у бота"
        if exc_or_status == 403:
            return "Telegram ответил 403: бот заблокирован — разблокируй его в чате"
        if exc_or_status == 429:
            return "Telegram просит подождать (слишком часто)"
        return f"Telegram ответил кодом {exc_or_status}"
    if "name or service not known" in low or "nodename" in low or "недоступно" in low:
        return ("DNS не находит api.telegram.org — смени DNS на 1.1.1.1/8.8.8.8 "
                "или включи VPN")
    if "timed out" in low or "timeout" in low:
        return "таймаут соединения с Telegram — включи VPN или укажи TG_PROXY"
    if "certificate" in low or "ssl" in low:
        return "проблема с SSL-сертификатом (обычно VPN/антивирус) — отключи перехват SSL или включи другой VPN"
    return text


def _warn_tg_blocked(reason: str) -> None:
    """Пишет подсказку один раз, а не на каждый лид."""
    if "telegram_blocked" in TELEGRAM_WARNED:
        return
    TELEGRAM_WARNED.add("telegram_blocked")
    log.error("=" * 70)
    log.error("Telegram НЕДОСТУПЕН: %s", reason)

    if "BOT_TOKEN" in reason or "401" in reason or "400" in reason or "403" in reason:
        log.error("Это ошибка настроек, а не сети. Проверь в .env:")
        log.error("  • BOT_TOKEN — скопируй заново у @BotFather (/mybots → API Token)")
        log.error("  • OWNER_CHAT_ID — узнай у @userinfobot, только цифры")
        log.error("  • обязательно нажми Start в чате со своим ботом")
        log.error("Проверка одной командой: python bot.py --check-tg")
    else:
        log.error("Что делать (обычно помогает первое):")
        if "DNS" in reason:
            log.error("  0) похоже на проблему DNS. Смени DNS-сервер на 1.1.1.1 и 8.8.8.8")
            log.error("     (Windows: Параметры → Сеть → DNS-сервер → вручную) и перезапусти бота;")
        log.error("  1) включи VPN и перезапусти бота;")
        log.error("  2) если VPN уже включён — пропиши его прокси в .env:")
        log.error("       TG_PROXY=socks5://127.0.0.1:1080")
        log.error("     (или http://127.0.0.1:8080 — порт смотри в настройках VPN)")
        log.error("  3) проверь связь: python bot.py --check-tg")
        log.error("Лиды НЕ теряются: они копятся в памяти и уйдут сами, когда связь появится.")
    log.error("=" * 70)


def quick_dns_ok(host: str = "api.telegram.org") -> bool:
    """Мгновенная проверка: резолвится ли домен Telegram вообще."""
    try:
        socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        return True
    except Exception:
        return False


def _ssl_problem_hint() -> str:
    """Подсказка про SSL: часто виноват антивирус или кривой VPN."""
    try:
        ssl.create_default_context().check_hostname = True
        return "если ошибка SSL — отключи «проверку HTTPS» в антивирусе или смени VPN"
    except Exception:
        return "проблема с SSL-сертификатами в системе"


def make_session() -> aiohttp.ClientSession:
    """Сессия для всех запросов (прокси для Telegram задаётся отдельно)."""
    return aiohttp.ClientSession()


def tg_connector():
    """
    Коннектор для Telegram: обычный TCP или прокси из TG_PROXY.
    socks5:// и socks4:// требуют пакет aiohttp-socks (он в requirements.txt).
    """
    if not TG_PROXY:
        return None
    if TG_PROXY.lower().startswith(("socks5://", "socks4://", "socks://")):
        try:
            from aiohttp_socks import ProxyConnector  # type: ignore
            return ProxyConnector.from_url(TG_PROXY)
        except Exception as exc:
            log.error("Не могу использовать прокси %s: %s", TG_PROXY, exc)
            log.error("Установи пакет: python -m pip install aiohttp-socks")
            return None
    return None


async def _handle_tg_response(resp, chat_id: str = "") -> Tuple[bool, str]:
    """
    Разбирает ответ Telegram. Возвращает (успех, причина).
    Причина с префиксом FATAL означает «ретраить бессмысленно».
    """
    if resp.status == 200:
        if "telegram_blocked" in TELEGRAM_WARNED:
            TELEGRAM_WARNED.discard("telegram_blocked")
            log.info("Telegram снова доступен — отправка восстановлена.")
        return True, ""
    if resp.status == 429:
        retry_after = 5
        try:
            data = await resp.json(content_type=None)
            retry_after = int((data.get("parameters") or {}).get("retry_after") or 5)
        except Exception:
            pass
        await asyncio.sleep(min(retry_after, 60))
        return False, "Telegram просит подождать (лимит сообщений)"
    body = await resp.text()
    reason = _friendly_tg_error(resp.status)
    log.warning("Отправка в чат %s не удалась (%s): %s", chat_id or "?", resp.status, body[:200])
    if resp.status == 400 and chat_id:
        return False, (
            f"FATAL Telegram не может написать в {chat_id}: нажми /start у своего бота "
            "с этого аккаунта (бот не пишет первым), затем повтори"
        )
    if resp.status in (400, 401, 403):
        return False, "FATAL " + reason
    return False, reason


# Настроен ли реальный Telegram. Если нет — карточки идут в консоль и НЕ
# помечаются присланными (иначе они сгорают: в консоли видел, в телеге нет,
# а бот считает, что уже отправил).
TG_CONFIGURED = bool(BOT_TOKEN and OWNER_CHAT_ID)


async def send_telegram_alert(session: aiohttp.ClientSession, lead: LeadItem, dry_run: bool = False) -> bool:
    if dry_run or not TG_CONFIGURED:
        _console_lead(lead)
        return False

    api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    text_html = format_telegram_html(lead)
    delivered_any = False
    for chat_id in (OWNER_CHAT_IDS or [OWNER_CHAT_ID]):
        ok = await _send_to_chat(session, api_url, chat_id, text_html)
        delivered_any = delivered_any or ok
    return delivered_any


async def _send_to_chat(session: aiohttp.ClientSession, api_url: str, chat_id: str, text_html: str) -> bool:
    payload = {
        "chat_id": chat_id,
        "text": text_html,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }

    last_reason = "неизвестная ошибка"
    socks_proxy = TG_PROXY.lower().startswith(("socks5://", "socks4://", "socks://")) if TG_PROXY else False
    http_proxy = (TG_PROXY or None) if not socks_proxy else None

    for attempt in range(1, max(1, TG_SEND_RETRIES) + 1):
        try:
            if socks_proxy:
                conn = tg_connector()
                if conn is None:
                    _warn_tg_blocked("прокси socks не подключён (нужен пакет aiohttp-socks)")
                    return False
                async with aiohttp.ClientSession(connector=conn) as proxied:
                    async with proxied.post(
                        api_url, json=payload,
                        timeout=aiohttp.ClientTimeout(total=TG_SEND_TIMEOUT),
                    ) as resp:
                        ok, reason = await _handle_tg_response(resp, chat_id)
                        if ok:
                            return True
                        last_reason = reason
                        if reason.startswith("FATAL"):
                            _warn_tg_blocked(reason[6:].strip())
                            return False
                        continue
            async with session.post(
                api_url, json=payload,
                timeout=aiohttp.ClientTimeout(total=TG_SEND_TIMEOUT),
                proxy=http_proxy,
            ) as resp:
                ok, reason = await _handle_tg_response(resp, chat_id)
                if ok:
                    return True
                last_reason = reason
                if reason.startswith("FATAL"):
                    # Ошибка конфигурации — ретраи не помогут
                    _warn_tg_blocked(reason[6:].strip())
                    return False
                continue
        except Exception as exc:
            last_reason = _friendly_tg_error(exc)
            if attempt < TG_SEND_RETRIES:
                await asyncio.sleep(min(2 * attempt, 10))
            else:
                log.warning("Telegram недоступен: %s", last_reason)

    _warn_tg_blocked(last_reason)
    return False


async def check_telegram(session: aiohttp.ClientSession) -> bool:
    """Диагностика: доходит ли бот до Telegram (getMe)."""
    if not BOT_TOKEN or not OWNER_CHAT_ID:
        log.error("=" * 70)
        log.error("BOT_TOKEN / OWNER_CHAT_ID НЕ ПРОЧИТАНЫ.")
        log.error("Искал файл: %s", APP_DIR / ".env")
        log.error("Файл существует: %s", "да" if (APP_DIR / ".env").is_file() else "НЕТ")
        log.error("Причина почти всегда одна: файл называется .env.txt или бот")
        log.error("запускается из другой папки. Проверь в проводнике «Расширения файлов».")
        log.error("Итог: лиды печатаются в консоль и в Telegram НЕ уходят.")
        log.error("=" * 70)
        return False
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/getMe"
    socks_proxy = TG_PROXY.lower().startswith(("socks5://", "socks4://", "socks://")) if TG_PROXY else False
    if TG_PROXY:
        log.info("Использую прокси для Telegram: %s", TG_PROXY)
    try:
        conn = tg_connector() if socks_proxy else None
        if socks_proxy and conn is None:
            return False
        if socks_proxy:
            async with aiohttp.ClientSession(connector=conn) as proxied:
                async with proxied.get(
                    url, timeout=aiohttp.ClientTimeout(total=TG_SEND_TIMEOUT)
                ) as resp:
                    return await _check_telegram_body(resp, session)
        async with session.get(
            url, timeout=aiohttp.ClientTimeout(total=TG_SEND_TIMEOUT), proxy=TG_PROXY or None
        ) as resp:
            return await _check_telegram_body(resp, session)
    except Exception as exc:
        _warn_tg_blocked(_friendly_tg_error(exc))
        return False


async def _check_telegram_body(resp, session: aiohttp.ClientSession) -> bool:
    try:
        data = await resp.json(content_type=None)
        if resp.status == 200 and data.get("ok"):
            user = data.get("result") or {}
            log.info("Telegram OK: бот @%s найден.", user.get("username"))
            if OWNER_CHAT_ID:
                # Отправляем в КАЖДЫЙ чат по отдельности и показываем, куда дошло.
                # Раньше при двух ID было просто «не доставлено», без виновника.
                test = LeadItem(
                    uid="selftest",
                    source="Проверка связи",
                    title="Lead Finder на связи",
                    body="Это тестовое сообщение. Если ты его видишь — уведомления работают.",
                    url="https://t.me",
                    contact="—",
                    badges=["✅ ТЕСТ СВЯЗИ"],
                    fit_percent=100,
                )
                api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
                text_html = format_telegram_html(test)
                ok_any = False
                for chat_id in (OWNER_CHAT_IDS or [OWNER_CHAT_ID]):
                    log.info("Отправляю тест в чат %s…", chat_id)
                    ok = await _send_to_chat(session, api_url, chat_id, text_html)
                    if ok:
                        ok_any = True
                        log.info("  чат %s: доставлено ✅", chat_id)
                    else:
                        log.error(
                            "  чат %s: НЕ доставлено ❌ — напиши боту /start с этого аккаунта "
                            "(бот не может писать первым, пока ты ему не написал).", chat_id,
                        )
                log.info("Тестовое сообщение: %s", "доставлено ✅" if ok_any else "не доставлено ❌")
                return ok_any
            return True
        log.error("Telegram ответил: %s", _friendly_tg_error(resp.status))
        log.error("Ответ: %s", str(data)[:300])
        return False
    except Exception as exc:
        _warn_tg_blocked(_friendly_tg_error(exc))
        return False


# =====================================================================
# ОБЩИЕ ХЕЛПЕРЫ ПОТОКОВ
# =====================================================================

async def check_lead_site(
    session: aiohttp.ClientSession, store: Optional["SeenStore"], urls: List[str], refresh: bool = False
) -> SiteCheck:
    """Проверка «есть ли у лида сайт» с кэшем по домену."""
    urls = [u for u in (urls or []) if u]
    host = _host_of(urls[0]) if urls else ""
    if store is not None and host and not refresh:
        cached = store.get_site(host)
        if cached is not None:
            return cached
    check = await audit_site(session, urls)
    if store is not None:
        store.set_site(check)
    return check


def apply_site_check(lead: LeadItem, check: SiteCheck) -> LeadItem:
    """Переносит результат аудита сайта в карточку и корректирует приоритет."""
    lead.site_status = f"{check.label}: {check.reason}"
    if check.status == "none" and lead.site_urls:
        lead.site_status += f" (проверил: {', '.join(_host_of(u) for u in lead.site_urls[:3])})"
    # Ссылку на «их сайт» показываем только если это правда их сайт
    lead.site_url = check.url if (not check.needs_site or check.status in ("weak", "broken")) else ""
    if check.needs_site:
        bonus = {"none": 12, "broken": 10, "placeholder": 8, "weak": 6}.get(check.status, 4)
        lead.fit_percent = min(99, lead.fit_percent + bonus)
        if check.label not in lead.badges:
            lead.badges.insert(0, check.label)
    else:
        lead.fit_percent = max(20, lead.fit_percent - 15)
        lead.badges = [b for b in lead.badges if b not in ("🔥 САЙТА НЕТ", "🌐 НУЖЕН САЙТ")]
        lead.badges.append(check.label)
    if "🔥 САЙТА НЕТ" in lead.badges:
        lead.badges = [b for b in lead.badges if b != "🌐 НУЖЕН САЙТ"]
    lead.badges = list(dict.fromkeys(lead.badges))
    return lead


# Финальная проверка «есть ли у клиента сайт» прямо перед отправкой.
# Раньше проверка была только внутри источников, и часть лидов проходила
# без неё — из-за этого приходили проекты, у которых сайт уже есть.
FINAL_SITE_CHECK = os.getenv("FINAL_SITE_CHECK", "true").lower() == "true"


async def attach_site_status(
    session: aiohttp.ClientSession,
    store: Optional["SeenStore"],
    leads: List[LeadItem],
    concurrency: int = 8,
    force: bool = False,
) -> List[LeadItem]:
    """Параллельно проверяет сайты у всех собранных лидов."""
    if not leads:
        return leads
    sem = asyncio.Semaphore(concurrency)

    async def worker(lead: LeadItem) -> LeadItem:
        urls = list(lead.site_urls or []) or extract_site_urls(lead.body + "\n" + lead.contact)
        async with sem:
            try:
                check = await check_lead_site(session, store, urls, refresh=force)
            except Exception:
                check = SiteCheck(True, "unknown", "проверить сайт не удалось")
        return apply_site_check(lead, check)

    return list(await asyncio.gather(*(worker(l) for l in leads)))


# =====================================================================
# ПОТОК 1: REDDIT (МНОГО САБРЕДДИТОВ + КЛЮЧЕВЫЕ ПОИСКИ, РАБОТАЕТ В РФ)
# =====================================================================

# (сабреддит, ключевое слово) — где реально появляются заказы на сайты
REDDIT_KEYWORD_QUERIES = [
    ("forhire", "website"), ("forhire", "landing"), ("forhire", "framer"),
    ("forhire", "web design"), ("forhire", "webflow"), ("forhire", "redesign"),
    ("DesignJobs", "website"), ("DesignJobs", "landing"), ("DesignJobs", "framer"),
    ("forhire", "website"), ("HireADesigner", "website"), ("HireADesigner", "landing"),
    ("slavelabour", "website"), ("freelance_forhire", "website"),
    ("freelance", "website"), ("freelance", "landing"),
    ("framer", "website"), ("web_design", "website"), ("webdev", "landing"),
    ("solana", "website"), ("CryptoCurrency", "website"), ("Web3", "website"),
    ("CryptoMoonShots", "website"), ("defi", "website"),
    ("startups", "landing"), ("Entrepreneur", "website"), ("smallbusiness", "website"),
    ("ecommerce", "website"), ("Shopify", "website"), ("marketing", "landing"),
    ("SaaS", "website"), ("indiehackers", "website"), ("SideProject", "landing"),
    ("NFT", "website"), ("memecoin", "website"), ("token", "website"),
    # расширение: чаще всего заказы формулируют так
    ("forhire", "[hiring]"), ("forhire", "designer"), ("forhire", "wordpress"),
    ("forhire", "shopify"), ("forhire", "ui"), ("forhire", "figma"),
    ("DesignJobs", "designer"), ("DesignJobs", "webflow"), ("DesignJobs", "ui"),
    ("web_design", "hire"), ("webdev", "hire"), ("webdev", "website"),
    ("Wordpress", "hire"), ("Shopify", "developer"), ("smallbusiness", "web"),
    ("Entrepreneur", "web designer"), ("SaaS", "designer"), ("startups", "designer"),
    ("solana", "landing"), ("SolanaDev", "website"), ("Web3", "landing"),
    ("CryptoCurrency", "landing"), ("defi", "landing"), ("NFT", "landing"),
    # шире по формулировкам
    ("forhire", "website redesign"), ("forhire", "[hiring] designer"),
    ("forhire", "landing page"), ("forhire", "developer needed"),
    ("DesignJobs", "brand"), ("DesignJobs", "web"),
    ("hiring", "designer"), ("hiring", "website"),
    ("web_design", "looking for"), ("webdev", "need a website"),
    ("startups", "website"), ("startups", "landing page"),
    ("Entrepreneur", "landing page"), ("smallbusiness", "web designer"),
    ("SaaS", "landing page"), ("indiehackers", "landing"),
    ("memecoins", "website"), ("altcoin", "website"), ("SolanaMemeCoins", "website"),
    ("cryptojobs", "designer"), ("DeFi_Jobs", "web"),
    ("ecommerce", "shopify site"), ("Shopify", "developer needed"),
    # ==== v3.0: массовое расширение поисков ====
    ("forhire", "wordpress developer"), ("forhire", "elementor"),
    ("forhire", "squarespace"), ("forhire", "wix"), ("forhire", "webflow developer"),
    ("forhire", "framer developer"), ("forhire", "landing page design"),
    ("forhire", "site redesign"), ("forhire", "ui designer"), ("forhire", "ux designer"),
    ("DesignJobs", "landing page"), ("DesignJobs", "website redesign"),
    ("DesignJobs", "wordpress"), ("DesignJobs", "web designer"),
    ("hiring", "web designer"), ("hiring", "frontend"), ("hiring", "landing page"),
    ("jobbit", "designer"), ("jobbit", "website"),
    ("web_design", "hire designer"), ("web_design", "website needed"),
    ("webdev", "hire"), ("webdev", "build a site"), ("webdev", "landing page"),
    ("webdev", "wordpress site"), ("frontend", "hiring"), ("reactjs", "landing page"),
    ("nextjs", "landing page"), ("Wordpress", "build my site"),
    ("WordpressHelp", "hire"), ("shopify", "store setup"),
    ("Entrepreneur", "need a website"), ("Entrepreneur", "web developer"),
    ("startups", "need a website"), ("startups", "website builder"),
    ("SaaS", "marketing site"), ("indiehackers", "website"),
    ("smallbusiness", "website help"), ("smallbusiness", "web design"),
    ("solana", "site"), ("SolanaDev", "landing"), ("Web3", "web design"),
    ("CryptoMoonShots", "landing"), ("memecoins", "landing page"),
    ("NFT", "web designer"), ("defi", "web design"),
    ("cryptojobs", "web"), ("DeFi_Jobs", "designer"),
    ("freelance", "web design"), ("freelance", "framer"),
    ("freelance_forhire", "website"), ("slavelabour", "design"),
    ("HireADesigner", "website"), ("web_design", "portfolio site"),
    # ==== v3.2: теги по фразам, как реально пишут заказчики ====
    # прямые просьбы (самые конверсионные)
    ("forhire", "need a website built"), ("forhire", "one page site"),
    ("forhire", "single page"), ("forhire", "coming soon page"),
    ("forhire", "waitlist page"), ("forhire", "sales page"),
    ("forhire", "online store"), ("forhire", "store setup"),
    ("forhire", "site build"), ("forhire", "build my site"),
    ("forhire", "my business needs a website"), ("forhire", "no website"),
    # CMS-платформы: заказчик называет платформу, а не «сайт»
    ("forhire", "ghost"), ("forhire", "webstudio"), ("forhire", "gutenberg"),
    ("forhire", "divi"), ("forhire", "breakdance"), ("forhire", "bricks builder"),
    ("DesignJobs", "framer developer"), ("DesignJobs", "webflow developer"),
    ("DesignJobs", "squarespace"), ("DesignJobs", "wix"), ("DesignJobs", "shopify"),
    ("DesignJobs", "landing page design"), ("DesignJobs", "conversion"),
    # малый бизнес: там чаще всего «нет сайта» и есть деньги
    ("smallbusiness", "need website"), ("smallbusiness", "website builder"),
    ("smallbusiness", "get a website"), ("smallbusiness", "no website"),
    ("smallbusiness", "website cost"), ("smallbusiness", "redesign website"),
    ("Entrepreneur", "website for my business"), ("Entrepreneur", "need website"),
    ("Entrepreneur", "build website"), ("Entrepreneur", "website cost"),
    ("startups", "marketing site"), ("startups", "website for"),
    ("startups", "landing page design"), ("SaaS", "marketing website"),
    ("SaaS", "product page"), ("indiehackers", "landing page"),
    ("indiehackers", "waitlist"), ("SideProject", "landing"),
    # магазины/локальный бизнес
    ("ecommerce", "store setup"), ("ecommerce", "shopify developer"),
    ("ecommerce", "website redesign"), ("Shopify", "store design"),
    ("Shopify", "theme customization"), ("restaurateur", "website"),
    ("BarOwners", "website"), ("smallbusinessowner", "website"),
    # не-сайтовые, но заказываемые как сайт
    ("forhire", "webflow to framer"), ("forhire", "tilda"),
    ("forhire", "carrd"), ("forhire", "notion site"),
    ("web_design", "one page"), ("web_design", "coming soon"),
    # крипто: пресейл-страницы, дэпп-лендинги
    ("solana", "presale page"), ("CryptoMoonShots", "presale page"),
    ("memecoins", "website dev"), ("Web3", "dapp landing"),
    ("SolanaDev", "landing page"), ("defi", "website dev"),
    # немецкий/европейский рынок заказов (бюджеты выше)
    ("web_design", "germany"), ("forhire", "europe"),
]

# В этих сабреддитах пост уже по определению «ищу исполнителя»
REDDIT_JOB_SUBS = {
    "forhire", "designjobs", "slavelabour", "jobs4bitcoins", "freelance_forhire",
    "hireadesigner", "hiring", "designjobs", "webdesignjobs",
}

# Посты-треп: техподдержка, вопросы «как сделать», новости, мемы, продажа услуг.
# Раньше такой треп проходил в общий поток (r/selfhosted «Moving Open WebUI»,
# «DexScreener reeeee», «Help finding a website») и засорял выдачу.
REDDIT_JUNK_TITLE = re.compile(
    r"^(?:help|how\s+(?:do|to|can)|why\s+|what\s+|which\s+|any(?:one)?\s+|question|discussion|"
    r"news|announc\w*|meme|shitpost|rant|weekly|daily|megathread|showcase|"
    r"\[?(?:discussion|question|news|help|support)\]?)"
    r"|reeeee|\bhelp\s+(?:me|finding|with|needed)\b|\bhow\s+do\s+i\b|\bwhy\s+(?:is|does|do)\b|"
    r"\bnot\s+working\b|\b(?:error|issue|bug|crash)\b|\bcan'?t\s+(?:connect|login|install)\b|"
    r"\bfeature\s+request\b|\bvs\.?\b|\breview\b|\btutorial\b|\bguide\b|"
    # продаёт свои услуги, а не ищет исполнителя; набор в «ростер» без проекта
    r"\[?for\s*hire\]?|\broster\b|\bmy\s+services\b|\bhire\s+me\b|"
    # продают готовые шаблоны / наборы, а не ищут разработчика
    r"\btemplates?\b|\btheme\b|\bboilerplate\b|\bkit\b|\bstarter\b|"
    # не веб-дизайн: логотипы, HR, продажи, маркетинг
    r"\blogo\b|\blogotype\b|\bbrand\s+identity\b|\billustrat|"
    r"\bhr\s+manager\b|\brecruiter\b|\btalent\s+acquisition\b|\bsales\s+(?:rep|manager|partner)|"
    r"\bmarketing\s+manager\b|\bseo\s+specialist\b|\bvideo\s+editor\b",
    re.I,
)

# Комиссия/процент от продаж — это не заказ на сайт, а вербовка продавцов.
# «Ищем партнёров в команду», «расширяем сеть подрядчиков» — это набор
# сотрудников, а не заказчику нужен сайт.
# Вакансия в штат («HS Hiring a Product Designer», «New Role:») — не заказ сайта.
HIRING_ROLE_RE = re.compile(
    r"\b(?:new\s+role|is\s+hiring|we(?:'re|\s+are)\s+hiring|now\s+hiring|job\s+opening|"
    r"apply\s+(?:now|here)|full[- ]time|part[- ]time|salary|equity|benefits|responsibilities)\b",
    re.I,
)

TEAM_RECRUIT_RE = re.compile(
    r"long[- ]term\s+development\s+partners?|expand\s+our\s+network|"
    r"join\s+(?:our|the)\s+team|looking\s+for\s+(?:partners|teammates|co-?founders)|"
    r"ищем\s+(?:в\s+команду|партн[её]ров)|расширяем\s+(?:команду|сеть)",
    re.I,
)

REDDIT_COMMISSION_ONLY = re.compile(
    r"\bcommission\s+only\b|\bcommission[- ]based\b|\b\d{2}\s?%\s*commission\b|"
    r"\bsales\s+partner|\brevenue\s+share\b|\baffiliate\s+program|\bmlm\b|"
    r"\bбез\s+оклада\b|\bтолько\s+процент\b",
    re.I,
)


def reddit_post_is_wanted(title: str, selftext: str, subreddit: str) -> bool:
    """Пускаем пост дальше, только если это похоже на ЗАКАЗ, а не на треп.

    • в job-сабах (r/forhire и т.п.) достаточно, чтобы не было мусорного заголовка;
    • в обычных сабах нанимают в ЗАГОЛОВКЕ — ищем призыв там, а не в теле
      (иначе проходили «Moving Open WebUI + Ollama, need help» и «DexScreener reeeee»).
    """
    title = title or ""
    if REDDIT_JUNK_TITLE.search(title):
        return False
    if REDDIT_COMMISSION_ONLY.search(f"{title} {selftext[:400]}"):
        return False
    if (subreddit or "").lower() in REDDIT_JOB_SUBS:
        return True
    return bool(re.search(
        r"\[hiring\]|\bhiring\b|looking\s+to\s+hire|looking\s+for\s+(?:a|an|someone)|"
        r"need\s+(?:a|an|someone)\b|need\s+\w+\s+(?:designer|developer|website|landing)|"
        r"hire\s+(?:a|someone|us)|who\s+can\s+(?:build|design)|"
        r"anyone\s+(?:who|that)\s+can|recommend\s+(?:a|an|someone)|"
        r"нужен\s+|ищу\s+|ищем\s+|кто\s+(?:может|сделает)",
        title,
        re.I,
    ))

async def fetch_reddit_arcticshift(
    session: aiohttp.ClientSession, store: Optional["SeenStore"] = None
) -> Tuple[int, List[LeadItem]]:
    sem = asyncio.Semaphore(int(os.getenv("REDDIT_CONCURRENCY", "20")))
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0"}
    cutoff_ts = (datetime.now(timezone.utc) - timedelta(days=MAX_POST_AGE_DAYS)).timestamp()
    after_ts = int(cutoff_ts)

    urls: List[str] = [
        f"https://arctic-shift.photon-reddit.com/api/posts/search?subreddit={sub}&after={after_ts}&limit=50&sort=desc"
        for sub in REDDIT_SUBREDDITS
    ]
    # Лимит на число ключевых запросов за цикл (0 = все). Держим высоким:
    # каждый запрос дешёвый, а покрытие растёт кратно.
    _kw_limit = int(os.getenv("REDDIT_MAX_KEYWORD_QUERIES", "0"))
    _kw_list = REDDIT_KEYWORD_QUERIES if _kw_limit <= 0 else REDDIT_KEYWORD_QUERIES[:_kw_limit]
    for sub, kw in _kw_list:
        urls.append(
            "https://arctic-shift.photon-reddit.com/api/posts/search?"
            f"subreddit={sub}&after={after_ts}&query={urllib.parse.quote(kw)}&limit=50&sort=desc"
        )

    async def get_json(u: str) -> List[dict]:
        async with sem:
            for attempt in range(3):
                try:
                    async with session.get(u, headers=headers, timeout=aiohttp.ClientTimeout(total=20)) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            return data.get("data") or []
                        if resp.status in (422, 429):
                            await asyncio.sleep(1.5 * (attempt + 1))
                            continue
                        return []
                except Exception:
                    await asyncio.sleep(1.0 * (attempt + 1))
            return []

    batches = await asyncio.gather(*(get_json(u) for u in urls))
    seen_post_ids: Set[str] = set()
    scanned = 0
    leads: List[LeadItem] = []

    for batch in batches:
        for post in batch:
            pid = str(post.get("id") or "")
            if not pid or pid in seen_post_ids:
                continue
            seen_post_ids.add(pid)
            scanned += 1

            created_utc = float(post.get("created_utc") or 0)
            if created_utc and created_utc < cutoff_ts:
                continue

            selftext = str(post.get("selftext") or "").strip()
            if selftext in ("[removed]", "[deleted]"):
                selftext = ""
            author = str(post.get("author") or "").strip()
            if not author or author in ("[deleted]", "AutoModerator"):
                continue

            title = str(post.get("title") or "").strip()
            subreddit = str(post.get("subreddit") or "reddit")
            flair = str(post.get("link_flair_text") or "")

            if re.search(r"for\s*hire|offer|selling|showcase|promo|portfolio", flair, re.I):
                continue

            full_title = f"[{flair}] {title}".strip() if flair else title

            # ВНЕ тематических job-сабов пускаем только посты с явным спросом
            # (иначе 50 сабреддитов дают гору мусора). Внутри job-сабов — решает фильтр.
            # Треп, техподдержка, вопросы и вербовка «за процент» — не лиды
            if not reddit_post_is_wanted(title, selftext, subreddit):
                continue

            is_match, fit, badges = evaluate_website_lead(
                selftext, title=full_title, is_english_source=True,
                min_score=MIN_BUY_INTENT_SCORE,
            )
            if not is_match:
                continue

            permalink = str(post.get("permalink") or f"/r/{subreddit}/comments/{pid}/")
            post_url = f"https://www.reddit.com{permalink}"
            dm_url = f"https://www.reddit.com/message/compose/?to={author}"

            lead = LeadItem(
                uid=f"reddit:{pid}",
                source=f"Reddit (r/{subreddit})",
                title=title,
                body=selftext or title,
                url=post_url,
                contact=f"u/{author} — Личка: {dm_url}",
                badges=badges,
                fit_percent=fit,
                published=datetime.fromtimestamp(created_utc, tz=timezone.utc) if created_utc else None,
                fingerprint=lead_fingerprint(f"{title} {selftext}"),
            )
            lead.site_urls = extract_site_urls(selftext)
            leads.append(lead)

    # Уже присыланные лиды не аудируем повторно — на это уходили десятки секунд
    # каждый цикл, и источник выглядел «мёртвым», хотя просто тратил время.
    if store is not None:
        leads = [l for l in leads if not store.is_seen(l.uid)]
    leads = await attach_site_status(session, store, leads)
    return scanned, leads


# =====================================================================
# ПОТОК 2: КРИПТО-ПРОЕКТЫ (DEXSCREENER + GECKOTERMINAL + DEFILLAMA)
# ---------------------------------------------------------------------
# Ищем проекты, которым нужен сайт: у кого его нет/он плохой. Крупные проекты
# больше НЕ отсекаются — просто показываем их метрики, а решаешь ты.
# =====================================================================

async def fetch_crypto_projects_without_website(
    session: aiohttp.ClientSession, store: Optional["SeenStore"] = None
) -> Tuple[int, List[LeadItem]]:
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0"}
    candidates: Dict[str, dict] = {}
    scanned_total = 0

    # Соцсети/сайты у токена есть только в token-profiles. «latest» — узкое горлышко,
    # поэтому берём ещё и обновлённые профили: свежих проектов становится больше.
    dex_urls = [
        "https://api.dexscreener.com/token-profiles/latest/v1",
        "https://api.dexscreener.com/token-profiles/recently-updated/v1",
        "https://api.dexscreener.com/token-boosts/latest/v1",
        "https://api.dexscreener.com/token-boosts/top/v1",
    ]
    dex_resps = await asyncio.gather(
        *(session.get(u, headers=headers, timeout=aiohttp.ClientTimeout(total=15)) for u in dex_urls),
        return_exceptions=True,
    )
    raw_dex_items: List[dict] = []
    for r in dex_resps:
        if isinstance(r, Exception):
            continue
        async with r:
            if r.status == 200:
                data = await r.json()
                if isinstance(data, list):
                    raw_dex_items.extend(data)

    by_chain: Dict[str, List[str]] = {}
    for it in raw_dex_items:
        chain = str(it.get("chainId") or "")
        addr = str(it.get("tokenAddress") or "")
        if chain and addr:
            by_chain.setdefault(chain, list(dict.fromkeys(by_chain.get(chain, []) + [addr])))
    scanned_total += len(raw_dex_items)

    for chain, addrs in by_chain.items():
        for i in range(0, len(addrs), 25):
            chunk = ",".join(addrs[i : i + 25])
            try:
                async with session.get(
                    f"https://api.dexscreener.com/tokens/v1/{chain}/{chunk}",
                    headers=headers, timeout=aiohttp.ClientTimeout(total=15),
                ) as tr:
                    if tr.status != 200:
                        continue
                    pairs = await tr.json()
            except Exception:
                continue

            for pair in (pairs if isinstance(pairs, list) else []):
                base = pair.get("baseToken") or {}
                taddr = str(base.get("address") or "")
                key = f"dex:{chain}:{taddr}"
                if not taddr or key in candidates:
                    continue

                liq_usd = float((pair.get("liquidity") or {}).get("usd") or 0)
                mcap = float(pair.get("marketCap") or pair.get("fdv") or 0)
                # Отсекаем только совсем пустые/мёртвые пулы (не «гигантов»!)
                if liq_usd < MIN_DEX_LIQUIDITY_USD:
                    continue

                info = pair.get("info") or {}
                websites = [w.get("url") for w in (info.get("websites") or []) if w.get("url")]
                socials = []
                for soc in (info.get("socials") or []):
                    surl = str(soc.get("url") or "").strip()
                    if surl and "/status/" not in surl and "/photo/" not in surl:
                        socials.append(surl)

                if not socials and not websites:
                    continue

                candidates[key] = {
                    "uid": key,
                    "source": f"DexScreener ({chain.upper()})",
                    "name": f"{base.get('name', 'Token')} (${base.get('symbol', '')})",
                    "website": websites[0] if websites else "",
                    "website_list": websites,
                    "socials": socials,
                    "url": pair.get("url") or f"https://dexscreener.com/{chain}/{taddr}",
                    "ca": taddr,
                    "symbol": str(base.get("symbol", "") or ""),
                    "metrics": (
                        f"Ликвидность пула: ${liq_usd:,.0f} | Капитализация: ${mcap:,.0f}.\n"
                        "Команда уже платит за маркетинг токена, а нормального сайта нет/он слабый."
                    ),
                }

    try:
        async with session.get(
            "https://api.geckoterminal.com/api/v2/tokens/info_recently_updated",
            headers={**headers, "Accept": "application/json"},
            timeout=aiohttp.ClientTimeout(total=15),
        ) as gr:
            if gr.status == 200:
                gdata = (await gr.json()).get("data") or []
                scanned_total += len(gdata)
                for git in gdata:
                    attr = git.get("attributes") or {}
                    g_webs = [w for w in (attr.get("websites") or []) if w]
                    tg_h = str(attr.get("telegram_handle") or "").strip().lstrip("@")
                    tw_h = str(attr.get("twitter_handle") or "").strip().lstrip("@")
                    g_socials = []
                    if tg_h:
                        g_socials.append(f"https://t.me/{tg_h}")
                    if tw_h:
                        g_socials.append(f"https://x.com/{tw_h}")
                    if not g_socials and not g_webs:
                        continue
                    if not g_webs or any(is_placeholder_url(w) for w in g_webs):
                        gid = str(git.get("id") or attr.get("address") or attr.get("symbol"))
                        candidates[f"gecko:{gid}"] = {
                            "uid": f"gecko:{gid}",
                            "source": "GeckoTerminal",
                            "name": f"{attr.get('name', '')} (${attr.get('symbol', '')})",
                            "website": g_webs[0] if g_webs else "",
                            "website_list": g_webs,
                            "socials": g_socials,
                            "url": "https://www.geckoterminal.com/",
                            "ca": str(git.get("id") or ""),
                            "symbol": str(attr.get("symbol", "") or ""),
                            "metrics": "Проект недавно обновил соцсети в трекере, но своего внятного сайта нет.",
                        }
    except Exception:
        pass

    try:
        async with session.get(
            "https://api.llama.fi/protocols", headers=headers, timeout=aiohttp.ClientTimeout(total=20)
        ) as lr:
            if lr.status == 200:
                protos = await lr.json()
                standalone = [p for p in protos if p.get("listedAt") and not p.get("parentProtocol")]
                newest_dl = sorted(standalone, key=lambda x: x["listedAt"], reverse=True)[:150]
                # Мало новых протоколов? Доберём давно известные, но недавно
                # обновлявшиеся — им сайт тоже бывает нужен, а поток не пустеет.
                if len(newest_dl) < 60:
                    recent = sorted(
                        [p for p in standalone if p.get("listedAt") not in [x.get("listedAt") for x in newest_dl]],
                        key=lambda x: str(x.get("mcap") or 0), reverse=True,
                    )
                    newest_dl += recent[:70]
                scanned_total += len(newest_dl)
                for p in newest_dl:
                    tw = str(p.get("twitter") or "").strip().lstrip("@")
                    if not tw:
                        continue
                    slug = str(p.get("slug") or p.get("name") or "").lower().replace(" ", "-")
                    tvl = float(p.get("tvl") or 0)
                    cat = str(p.get("category") or "Web3")
                    # DefiLlama может отдать сайт как url, website или в url-списке
                    _sites: List[str] = []
                    for _k in ("url", "website", "site"):
                        _v = str(p.get(_k) or "").strip()
                        if _v:
                            _sites.append(_v)
                    for _v in (p.get("urls") or p.get("websites") or []):
                        if isinstance(_v, dict):
                            _v = _v.get("url") or _v.get("website") or ""
                        if isinstance(_v, str) and _v.strip():
                            _sites.append(_v.strip())
                    _sites = list(dict.fromkeys([u for u in _sites if u and "." in u]))
                    candidates[f"defillama:{slug}"] = {
                        "uid": f"defillama:{slug}",
                        "source": f"DefiLlama ({cat})",
                        "name": str(p.get("name") or ""),
                        "website": _sites[0] if _sites else "",
                        "website_list": _sites,
                        "socials": [f"https://x.com/{tw}"],
                        "url": f"https://defillama.com/protocol/{slug}",
                        "ca": "",
                        "symbol": "",
                        "metrics": f"Свежий Web3/DeFi протокол (категория: {cat}), TVL: ${tvl:,.0f}.",
                    }
    except Exception:
        pass

    sem = asyncio.Semaphore(12)
    total = 0

    async def verify_candidate(cand: dict) -> Optional[LeadItem]:
        nonlocal total
        total += 1
        # ВАЖНО: берём ВСЕ известные сайты (DexScreener отдаёт список, а не один).
        # Раньше проверялся только website[0], а у DefiLlama поле url вообще пустое —
        # из-за этого проекты С сайтом приходили как «сайта нет».
        urls = [u for u in (cand.get("website_list") or []) if u]
        if not urls and cand.get("website"):
            urls = [cand["website"]]
        if not urls and cand.get("website_hint"):
            urls = [cand["website_hint"]]
        async with sem:
            try:
                check = await check_lead_site(session, store, urls)
            except Exception:
                check = SiteCheck(True, "unknown", "проверить сайт не удалось")

            # Сайт не указан или «прокладка» → ищем в био X/TG и по домену
            if check.status in ("none", "placeholder", "broken"):
                hidden = await discover_hidden_website(session, cand)
                if not hidden.needs_site:
                    return None
                check = hidden if hidden.status == "none" else check
            if not check.needs_site:
                return None

            # Совсем без признаков жизни (нет TVL, нет соцсетей, нет имени) — не лид
            if not cand.get("socials") and not cand.get("website_list"):
                return None

            lead = LeadItem(
                uid=cand["uid"],
                source=cand["source"],
                title=cand["name"],
                body=f"{cand['metrics']}",
                url=cand["url"],
                contact=" | ".join(cand["socials"][:3]),
                badges=["💎 CRYPTO/USDT"],
                fit_percent=80,
            )
            lead.site_urls = [u for u in (cand.get("website_list") or []) if u]
            return apply_site_check(lead, check)

    audited = await asyncio.gather(*(verify_candidate(c) for c in candidates.values()))
    valid = [i for i in audited if i is not None]
    valid.sort(key=lambda x: x.fit_percent, reverse=True)
    return max(scanned_total, total), valid


# =====================================================================
# ПОТОК 3: ФРИЛАНС-КАНАЛЫ TELEGRAM + СЕРВЕРНЫЙ ПОИСК (БЕЗ АККАУНТА)
# =====================================================================

TG_SEARCH_TERMS = ["лендинг", "framer", "landing", "сайт", "website", "редизайн", "webflow"]


def _split_digest_blocks(full_text: str) -> List[str]:
    parts = re.split(r"(?=(?:^|\s)\d{1,2}\.\s+#)", full_text)
    if len(parts) >= 3:
        return [p.strip() for p in parts if len(p.strip()) > 25]
    return [full_text]


async def fetch_public_tg_channels(
    session: aiohttp.ClientSession, store: Optional["SeenStore"] = None
) -> Tuple[int, List[LeadItem]]:
    sem = asyncio.Semaphore(16)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0"}
    cutoff_dt = datetime.now(timezone.utc) - timedelta(days=MAX_POST_AGE_DAYS)

    tasks_urls: List[Tuple[str, str]] = []
    for ch in TG_PUBLIC_CHANNELS:
        tasks_urls.append((ch, f"https://t.me/s/{ch}"))
        for term in TG_SEARCH_TERMS:
            tasks_urls.append((ch, f"https://t.me/s/{ch}?q={urllib.parse.quote(term)}"))

    async def fetch_page(ch: str, url: str) -> Tuple[str, str]:
        async with sem:
            try:
                async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    if resp.status != 200:
                        return ch, ""
                    return ch, await resp.text(errors="ignore")
            except Exception:
                return ch, ""

    pages = await asyncio.gather(*(fetch_page(ch, u) for ch, u in tasks_urls))
    seen_posts: Set[str] = set()
    scanned = 0
    leads: List[LeadItem] = []

    for ch, page_html in pages:
        if not page_html:
            continue
        soup = BeautifulSoup(page_html, "html.parser")
        for msg_div in soup.select(".tgme_widget_message"):
            post_slug = msg_div.get("data-post", "")
            if not post_slug or post_slug in seen_posts:
                continue
            seen_posts.add(post_slug)

            post_dt: Optional[datetime] = None
            time_el = msg_div.select_one("time")
            if time_el and time_el.get("datetime"):
                try:
                    post_dt = datetime.fromisoformat(time_el["datetime"])
                    if post_dt.tzinfo is None:
                        post_dt = post_dt.replace(tzinfo=timezone.utc)
                    if post_dt < cutoff_dt:
                        continue
                except ValueError:
                    post_dt = None

            txt_el = msg_div.select_one(".tgme_widget_message_text")
            if not txt_el:
                continue

            scanned += 1
            all_hrefs = [a["href"] for a in txt_el.find_all("a", href=True) if a["href"].startswith("http")]

            for br in txt_el.find_all("br"):
                br.replace_with("\n")
            raw_text = re.sub(r"\s*\n\s*", "\n", txt_el.get_text())
            raw_text = re.split(r"📢\s*(?:Бот\s+для\s+заказчика|Разместить\s+заказ|Разместить\s+вакансию)|➖{5,}", raw_text)[0]
            raw_text = re.sub(r"[ \t]+", " ", raw_text)
            raw_text = re.sub(r"\n{3,}", "\n\n", raw_text).strip()

            apply_links = [
                h
                for h in all_hrefs
                if f"t.me/{ch.lower()}" not in h.lower()
                and not any(
                    skip in h.lower()
                    for skip in (
                        "adsbot", "vacbot", "zakaz_design_bot", "all_designers_bot",
                        "black_list", "forbes.ru", "pro-talk.ru", "max.ru/",
                    )
                )
            ]

            blocks = _split_digest_blocks(raw_text)
            for idx, block in enumerate(blocks):
                urls_for_check = " ".join(all_hrefs) if len(blocks) == 1 else block
                # Порог в тематических ТГ-каналах мягче: там уже заказы.
                is_match, fit, badges = evaluate_website_lead(
                    block, extra_urls_str=urls_for_check, min_score=max(1, MIN_BUY_INTENT_SCORE - 1)
                )
                if not is_match:
                    continue

                post_url = f"https://t.me/{post_slug}"
                mentions = [
                    m
                    for m in re.findall(r"@[A-Za-z0-9_]{4,}", block)
                    if m.lower().lstrip("@") not in (ch.lower(), "zakaz_design_bot", "all_designers_bot")
                ]
                mention_urls = {f"https://t.me/{m.lstrip('@').lower()}" for m in mentions}
                block_urls = re.findall(r"https?://[^\s<>\"')]+", block)
                candidate_links = block_urls if len(blocks) > 1 else apply_links
                extra_links = [lnk for lnk in candidate_links if lnk.rstrip("/").lower() not in mention_urls]
                contacts_out = [f"{m} (https://t.me/{m.lstrip('@')})" for m in mentions[:2]] + extra_links[:2]

                contact_str = " | ".join(dict.fromkeys(contacts_out)) if contacts_out else f"Внутри поста: {post_url}"
                clean_block = re.sub(r"^\d{1,2}\.\s*", "", block.strip())
                sub_uid = f"tgweb:{post_slug}:{idx}" if len(blocks) > 1 else f"tgweb:{post_slug}"

                lead = LeadItem(
                    uid=sub_uid,
                    source=f"Telegram (@{ch})",
                    title="",
                    body=clean_block,
                    url=post_url,
                    contact=contact_str,
                    badges=badges,
                    fit_percent=fit,
                    published=post_dt,
                    fingerprint=lead_fingerprint(clean_block),
                )
                lead.site_urls = extract_site_urls(clean_block + "\n" + " ".join(extra_links))
                leads.append(lead)

    leads = await attach_site_status(session, store, leads, concurrency=10)
    return scanned, leads


# =====================================================================
# ПОТОК 4: КРИПТО-ФРИЛАНС БИРЖИ (LaborX USDT + Superteam Earn USDC)
# =====================================================================

async def fetch_web3_freelance_boards(
    session: aiohttp.ClientSession, store: Optional["SeenStore"] = None
) -> Tuple[int, List[LeadItem]]:
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0"}
    leads: List[LeadItem] = []
    scanned = 0

    lx_urls = [
        "https://laborx.com/jobs",
        "https://laborx.com/jobs/web-and-mobile-design",
        "https://laborx.com/jobs/landing-pages-design",
        "https://laborx.com/jobs/website-builders-and-cms",
    ]
    seen_lx: Set[str] = set()

    async def _fetch_lx(u: str) -> Optional[str]:
        try:
            async with session.get(u, headers=headers, timeout=aiohttp.ClientTimeout(total=25)) as r:
                if r.status != 200:
                    return None
                return await r.text(errors="ignore")
        except Exception:
            return None

    async def _fetch_lx_date(url: str) -> Optional[datetime]:
        """Дата публикации и статус вакансии с самой страницы LaborX."""
        try:
            async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=15)) as r:
                if r.status != 200:
                    return None
                html_text = await r.text(errors="ignore")
        except Exception:
            return None
        low = html_text.lower()
        # вакансия закрыта/снята — не присылаем вовсе
        if re.search(r'"status"\s*:\s*"(?:closed|archived|expired|cancelled)"', low) or re.search(
            r"\b(?:no\s+longer\s+available|job\s+is\s+closed|position\s+filled)\b", low
        ):
            return datetime(1970, 1, 1, tzinfo=timezone.utc)
        m = re.search(r'"publishedAt"\s*:\s*"([^"]+)"', html_text) or re.search(
            r'"createdAt"\s*:\s*"([^"]+)"', html_text
        ) or re.search(r'<time[^>]+datetime="([^"]+)"', html_text)
        if m:
            try:
                return datetime.fromisoformat(m.group(1).replace("Z", "+00:00"))
            except ValueError:
                return None
        return None

    lx_pages = await asyncio.gather(*(_fetch_lx(u) for u in lx_urls))
    for phtml in lx_pages:
        if not phtml:
            continue
        soup = BeautifulSoup(phtml, "html.parser")
        for a in soup.find_all("a", href=re.compile(r"^/jobs/[a-z0-9\-]+-\d+$")):
            href = a["href"]
            title = a.get_text(" ", strip=True)
            if not title or title.lower() == "see details" or href in seen_lx:
                continue
            seen_lx.add(href)
            scanned += 1

            card = a.find_parent(lambda tag: tag.name == "div" and len(tag.get_text(" ", strip=True)) > len(title) + 30)
            card_text = card.get_text(" ", strip=True) if card else title

            is_match, fit, badges = evaluate_website_lead(
                card_text, title=title, is_english_source=True, force_buyer=True
            )
            if not is_match:
                continue
            if "💎 CRYPTO/WEB3" not in badges:
                badges.insert(0, "💎 ОПЛАТА В КРИПТЕ")
            full_url = f"https://laborx.com{href}"
            # Заголовок LaborX часто = «Communication» / «Front End Web Programming»
            # (это раздел, а не название вакансии). Берём строку «Looking for …».
            real_title = title
            tm = re.search(r"\b(?:Looking for|Hiring|Need(?:ing)?|Seeking|We are looking for)([^.!?]{10,140})", card_text)
            if tm:
                # обрезаем по первой смысловой границе, чтобы не тянуть тело вакансии
                frag = re.split(r"\s+(?:We|I|Our|You|The company|About)\b", tm.group(1))[0]
                real_title = " ".join(frag.split()[:12]).strip()
            lead = LeadItem(
                uid=f"laborx:{href}",
                source="LaborX (Crypto Freelance)",
                title=real_title,
                body=card_text,
                url=full_url,
                contact=full_url,
                badges=badges,
                fit_percent=min(fit + 8, 99),
            )
            lead.site_urls = extract_site_urls(card_text)
            lead.published = parse_lead_date(card_text)
            leads.append(lead)

    # Проверяем дату и статус каждой вакансии на её странице
    if leads:
        dates = await asyncio.gather(*(_fetch_lx_date(l.url) for l in leads))
        fresh_leads: List[LeadItem] = []
        now = datetime.now(timezone.utc)
        for lead, dt in zip(leads, dates):
            if dt and dt.year == 1970:
                continue  # вакансия закрыта
            if dt:
                lead.published = dt
                if (now - dt).days > MAX_LEAD_AGE_DAYS:
                    continue  # старше года — неактуально
            fresh_leads.append(lead)
        leads = fresh_leads

    try:
        async with session.get(
            "https://earn.superteam.fun/api/listings/", headers=headers, timeout=aiohttp.ClientTimeout(total=15)
        ) as sr:
            if sr.status == 200:
                st_items = await sr.json()
                scanned += len(st_items)
                for it in st_items:
                    title = str(it.get("title") or "").strip()
                    slug = str(it.get("slug") or "").strip()
                    reward = it.get("rewardAmount")
                    token = it.get("token", "USDC")
                    ltype = it.get("type", "bounty")
                    if not re.search(
                        r"\b(?:website|landing|framer|web\s*design|site\s+redesign|redesign|webflow|web\s*page)\b",
                        title.lower(),
                    ):
                        continue
                    url = f"https://earn.superteam.fun/listings/{ltype}/{slug}/"
                    st_dt = None
                    for key in ("publishedAt", "createdAt", "deadline", "updatedAt"):
                        val = it.get(key)
                        if isinstance(val, str) and val:
                            try:
                                st_dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
                                break
                            except ValueError:
                                continue
                    if st_dt and (datetime.now(timezone.utc) - st_dt).days > MAX_LEAD_AGE_DAYS:
                        continue
                    leads.append(
                        LeadItem(
                            uid=f"superteam:{slug}",
                            source="Superteam Earn (Solana USDC)",
                            title=f"{title} ({reward} {token})",
                            body=(
                                f"Открытый Web3-заказ/баунти на дизайн сайта, оплата в {token}, "
                                "общение текстом. Вознаграждение: "
                                f"{reward} {token}."
                            ),
                            url=url,
                            contact=url,
                            badges=["💎 SOLANA/USDC", "🌐 НУЖЕН САЙТ", "✍️ ТОЛЬКО ПЕРЕПИСКА"],
                            fit_percent=88,
                            published=st_dt,
                            fingerprint=lead_fingerprint(title),
                        )
                    )
    except Exception:
        pass

    if store is not None:
        leads = [l for l in leads if not store.is_seen(l.uid)]
    leads = await attach_site_status(session, store, leads, concurrency=8)
    return scanned, leads


# =====================================================================
# РАБОЧИЕ ЦИКЛЫ LEAD FINDER
# =====================================================================

SOURCE_NAMES = {
    "reddit": "Reddit",
    "crypto": "Крипто-проекты (DEX/Gecko/Llama)",
    "tg": "Фриланс-ТГ",
    "boards": "Крипто-биржи (LaborX + Superteam)",
    "hn": "Hacker News (SEEKING FREELANCER)",
    "feeds": "Фриланс-биржи (RSS: Freelancer/PPH/WWR)",
    "se": "StackExchange (Webmasters/Freelancing)",
    "gh": "GitHub Issues (hiring)",
    "apis": "Открытые API бирж (RemoteOK/Arbeitnow/Jobicy)",
    "discord": "Discord (#hiring)",
}


async def dispatch_leads(
    session: aiohttp.ClientSession,
    store: SeenStore,
    label: str,
    scanned: int,
    matched_leads: List[LeadItem],
    elapsed: float,
) -> None:
    new_count = 0
    dups = 0
    skipped_site = 0
    # Сначала самые подходящие, свежие — вперёд
    matched_leads = sorted(
        matched_leads,
        key=lambda l: (l.fit_percent, l.published.timestamp() if l.published else 0),
        reverse=True,
    )
    in_batch: Set[str] = set()
    for lead in matched_leads:
        if new_count >= MAX_LEADS_PER_SOURCE_PER_CYCLE:
            break
        if store.is_seen(lead.uid):
            continue
        # ФИНАЛЬНАЯ проверка: у клиента уже есть нормальный сайт → не присылаем
        if FINAL_SITE_CHECK:
            urls = list(lead.site_urls or []) or extract_site_urls(lead.body + "\n" + lead.contact)
            check = await check_lead_site(session, store, urls, refresh=True)
            if not check.needs_site:
                skipped_site += 1
                store.mark_seen(lead.uid)
                continue
            lead = apply_site_check(lead, check)
            lead.site_urls = urls
        # Один и тот же заказ в разных каналах / перепост
        fp = lead.fingerprint or lead_fingerprint(f"{lead.title} {lead.body}")
        lead.fingerprint = fp
        if fp in in_batch or store.is_duplicate(fp):
            dups += 1
            store.mark_seen(lead.uid)  # больше не проверять этот uid
            continue
        in_batch.add(fp)
        sent = await send_telegram_alert(session, lead)
        if sent:
            store.mark_seen(lead.uid)
            store.mark_fingerprint(fp)
            new_count += 1
        else:
            # Связи нет: не долбим Telegram 25 раз подряд, лиды подождут в памяти
            waiting = len(matched_leads) - new_count
            log.warning("%s: связь с Telegram пропала — %d лидов остаются в памяти до следующего цикла.",
                        label, waiting)
            break
        await asyncio.sleep(0.8)

    if new_count == 0 and not dups and not skipped_site and matched_leads and not TG_CONFIGURED:
        log.warning(
            "%s: Telegram НЕ настроен (BOT_TOKEN/OWNER_CHAT_ID пустые) — лиды не помечены "
            "присланными и придут снова, когда настроишь. Запусти: python bot.py --check-tg",
            label,
        )
    processed = new_count + dups + skipped_site
    already = max(0, len(matched_leads) - processed)
    extra = f" (уже присылал ранее: {already})" if already > 0 else ""
    if dups:
        extra += f" (дублей отсечено: {dups})"
    if skipped_site:
        extra += f" (уже есть сайт: {skipped_site})"
    log.info(
        "%s: проверено %d → подошло %d → НОВЫХ отправлено %d%s (%.1f сек)",
        label, scanned, len(matched_leads), new_count, extra, elapsed,
    )


async def run_source(session, store, key: str) -> Tuple[int, List[LeadItem]]:
    if key == "reddit":
        return await fetch_reddit_arcticshift(session, store)
    if key == "crypto":
        return await fetch_crypto_projects_without_website(session, store)
    if key == "tg":
        return await fetch_public_tg_channels(session, store)
    if key == "boards":
        return await fetch_web3_freelance_boards(session, store)
    if key == "hn":
        return await fetch_hackernews_freelancer(session, store)
    if key == "feeds":
        return await fetch_freelance_feeds(session, store)
    if key == "se":
        return await fetch_stackexchange(session, store)
    if key == "gh":
        return await fetch_github_hiring(session, store)
    if key == "apis":
        return await fetch_open_job_apis(session, store)
    if key == "discord":
        return await fetch_discord_hiring(session, store)
    return 0, []


def enabled_sources() -> List[str]:
    out = []
    if ENABLE_REDDIT:
        out.append("reddit")
    if ENABLE_NO_WEBSITE_HUNTER:
        out.append("crypto")
    if ENABLE_TG_WEB:
        out.append("tg")
    if ENABLE_WEB3_BOARDS:
        out.append("boards")
    if ENABLE_HN:
        out.append("hn")
    if ENABLE_FEEDS:
        out.append("feeds")
    if ENABLE_SE:
        out.append("se")
    if ENABLE_GH:
        out.append("gh")
    if ENABLE_OPEN_APIS:
        out.append("apis")
    if ENABLE_DISCORD and DISCORD_TOKEN and (DISCORD_CHANNELS or AUTO_DISCORD_CHANNELS):
        out.append("discord")
    return out


async def poll_loop(session: aiohttp.ClientSession, store: SeenStore, key: str) -> None:
    intervals = {
        "reddit": REDDIT_POLL_SECONDS,
        "crypto": NO_WEBSITE_POLL_SECONDS,
        "tg": TG_WEB_POLL_SECONDS,
        "boards": WEB3_BOARDS_POLL_SECONDS,
        "hn": HN_POLL_SECONDS,
        "feeds": FEEDS_POLL_SECONDS,
        "se": SE_POLL_SECONDS,
        "gh": GH_POLL_SECONDS,
        "apis": OPEN_APIS_POLL_SECONDS,
        "discord": DISCORD_POLL_SECONDS,
    }
    while True:
        t0 = time.perf_counter()
        try:
            sc, ld = await run_source(session, store, key)
            label = SOURCE_NAMES.get(key, key)
            if key == "reddit":
                label = f"Reddit ({len(REDDIT_SUBREDDITS)} сабов)"
            elif key == "tg":
                label = f"Фриланс-ТГ ({len(TG_PUBLIC_CHANNELS)} каналов + поиск)"
            await dispatch_leads(session, store, label, sc, ld, time.perf_counter() - t0)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("Ошибка в источнике %s: %s", key, exc)
        await asyncio.sleep(intervals.get(key, 300))


async def run_once(session: aiohttp.ClientSession, store: SeenStore) -> None:
    for key in enabled_sources():
        t0 = time.perf_counter()
        try:
            sc, ld = await run_source(session, store, key)
            await dispatch_leads(session, store, SOURCE_NAMES.get(key, key), sc, ld, time.perf_counter() - t0)
        except Exception as exc:
            log.warning("Ошибка в источнике %s: %s", key, exc)
    log.info("Один проход по всем источникам завершён.")


async def run_self_test() -> None:
    print("Запускаю проверку Lead Finder (живая сеть)...\n")
    async with aiohttp.ClientSession() as session:
        for key in enabled_sources():
            t0 = time.perf_counter()
            try:
                sc, ld = await run_source(session, None, key)
            except Exception as exc:
                print(f"[{key}] ошибка: {exc}")
                continue
            print(f"\n=== {SOURCE_NAMES.get(key, key)}: проверено {sc} → подошло {len(ld)} ({time.perf_counter()-t0:.1f} сек)")
            for item in sorted(ld, key=lambda l: l.fit_percent, reverse=True)[:3]:
                print("\n--- ПРИМЕР КАРТОЧКИ В TELEGRAM ---")
                print(BeautifulSoup(format_telegram_html(item), "html.parser").get_text())


# ---------------------------------------------------------------------
# ОФЛАЙН-ТЕСТЫ (без сети): фильтр + разбор ссылок на сайт
# ---------------------------------------------------------------------
FILTER_CASES: List[Tuple[str, bool]] = [
    # --- v3.2: короткие формулировки заказа (раньше терялись) ---
    ("Need a one page site for my barbershop", True),
    ("My business has no website yet, want to get one", True),
    ("Website designer needed for my coffee shop", True),
    ("Anyone can build a simple 5 page website?", True),
    ("Shopify store setup needed, hiring", True),
    ("Want a coming soon page for my app launch", True),
    ("Need a waitlist page designed in Framer", True),
    ("Need a 1-page site, quick job, paying", True),
    ("Developer wanted for Shopify store", True),
    # --- v3.5: вакансии в штат и продавцы услуг не должны проходить ---
    ("Our client is looking for someone who can build and run networks. "
     "Set up, run and troubleshoot site-to-site VPNs. Configure firewalls.", False),
    ("Yopeso has been developing software products for 20 years with 300 employees. "
     "We value authenticity, curiosity and ambition.", False),
    ("Du bist verantwortlich für die Leadgenerierung im B2B Bereich für Shopify Kunden.", False),
    ("We are looking for an engineer to design robotic systems. PLC programming.", False),
    ("Подключу нейросеть к боту, сайту или чату поддержки за 4500 руб. "
     "Сделаю ИИ-ассистента, который отвечает клиентам.", False),
    ("Сделаю лендинг под ключ за 15000 руб. Верстка, адаптив.", False),
    # --- v3.2: это НЕ заказ сайта, не должно проходить ---
    ("Need a one page resume template", False),
    ("What's the best website builder?", False),
    ("Anyone here using Next.js 15?", False),
    ("How much should I charge for a website?", False),
    # --- ДОЛЖНО ПРОЙТИ (раньше это терялось) ---
    ("Нужен лендинг под ключ для Web3 проекта, оплата в USDT, только переписка", True),
    ("Здравствуйте! Ищу дизайнера для создания сайта студии. Пишите в личку @user", True),
    ("Нужен редизайн сайта, крипто проект, USDT", True),
    ("Нужна помощь с сайтом на Framer", True),
    ("Кто может сделать сайт-визитку? Бюджет небольшой", True),
    ("Ищу веб-дизайнера на лендинг для NFT коллекции, бюджет 300 USDT", True),
    ("Мне нужен сайт для онлайн-школы, бюджет 50000 руб", True),
    ("Требуется сайт под ключ, пишите в ТГ", True),
    ("Looking for someone to build a landing page for my DeFi project, paying in USDT", True),
    # ===== v2.8: вакансия в штат — не заказ сайта =====
    ("New Role: Hazel - Hazel (YC W24) Is Hiring a Product Designer", False),
    # ===== v2.7: реальные формулировки, которые раньше терялись =====
    ("Anyone available to redesign our DeFi dashboard?", True),
    ("Bounty: build a landing page for our token launch", True),
    ("Our site is outdated, looking to revamp the whole thing", True),
    ("Need a website for my memecoin, dm me", True),
    ("Hi! I need a landing page for my token presale. Telegram only", True),
    ("Need a web designer for a SaaS landing page, pay in crypto", True),
    ("Хочу заказать лендинг для своего стартапа, есть Figma", True),
    ("Ищем подрядчика на редизайн корпоративного сайта, оплата в USDC", True),
    ("Добрый день! Нужен сайт для кофейни, простой на 3 страницы, сколько будет стоить?", True),
    ("Нужен лендинг для SaaS, бюджет обсуждаем, без созвонов только текст", True),
    ("Ребята, посоветуйте толкового веб-дизайнера на лендинг", True),
    ("Есть сайт на Tilda, но он устарел — нужен редизайн, платим в USDT", False),
    # ===== НОВОЕ: релевантность, свежесть, Tilda =====
    # фото 2: заказ на Tilda — не берём
    ("#ищу #сайт #кейс кто сделает сайт на тильде. Надо чтобы работал как интернет магазин, "
     "корзина и оплаты. Уже есть готовый макет. Можно новичка. Бюджет небольшой", False),
    # фото 4: чат-бот для отеля, сайт упомянут вскользь → не наш профиль
    ("Ищу разработчика чат-бота для бронирования отеля с интеграцией в amoCRM. Бот должен общаться "
     "с гостями в Telegram, WhatsApp, VK и на сайте, уточнять даты, показывать свободные номера. "
     "Бюджет 50000 р. Жду ваши предложения", False),
    # фото 5: менеджер по продажам, сайт только упомянут
    ("#ищу #менеджер Ищут менеджера по продажам Google Ads. Умеешь начинать разговор в Telegram "
     "и довести его до сделки? Находить клиентов в Telegram, на форумах. Тестировать новые площадки. "
     "Фикс + процент от продаж", False),
    # таргетолог / видео / копирайтер
    ("Нужен таргетолог для продвижения, сайт уже готов, работаем по договору", False),
    ("Нужен видеомонтажер, рекламные ролики для сайта компании", False),
    # ===== НОВОЕ (по скринам): продавцы услуг и «бесплатно» =====
    # «ищу кого-то за pro bono, я не могу платить» — не заказчик
    ("Looking for someone who can help me build a personal portfolio website (on a very tight budget / pro bono). "
     "I'm a young creative strategist. I explored Framer and a few AI website-building tools. I also want to be "
     "upfront: I'm currently not in a position to pay for this. I'm not expecting anyone to work for free. "
     "But if there's a student, beginner, aspiring web designer or developer", False),
    # копирайтер продаёт свои услуги
    ("[NOT SELF-PROMOTION] Junior Copywriter looking to partner and collaborate with founders who struggle to "
     "Acquire Leads. I'm a junior copywriter looking to collaborate with early-stage founders. Compensation for my "
     "work could be through partnerships or perhaps even join as a co-founder", False),
    # «кому продать» — не заказ на сайт
    ("Ищу менеджера, который поможет найти кому продать наши услуги, сайт есть", False),
    ("Ищу партнёров и клиентов, делаю сайты под ключ", False),
    ("Сделаю лендинг бесплатно за отзыв, ищу проекты", False),
    # реальный дизайн сайта по-прежнему проходит
    ("Нужен лендинг для SaaS, бюджет обсуждаем, без созвонов только текст", True),
    ("Need a modern landing page redesign for my SaaS website, pay in USDT", True),
    # ===== v2.6 (по скрину): «ищу ПРИЛОЖЕНИЕ», а не исполнителя сайта =====
    ("Looking for an Android app to manage my Docker containers. Can you ppl suggest any "
     "Android apps that can connect to either one and give me a better UI?", False),
    ("Can someone suggest a good crypto wallet app? I hate the web UIs", False),
    ("Looking for someone to build a landing page for my DeFi project, paying in USDT", True),
    # ===== v2.8: вакансия в штат — не заказ сайта =====
    ("New Role: Hazel - Hazel (YC W24) Is Hiring a Product Designer", False),
    # ===== v2.7: реальные формулировки, которые раньше терялись =====
    ("Anyone available to redesign our DeFi dashboard?", True),
    ("Bounty: build a landing page for our token launch", True),
    ("Our site is outdated, looking to revamp the whole thing", True),
    # ===== v2.5 (по логу): набор в команду/партнёры — не заказ сайта =====
    ("Looking for Long-Term Development Partners (US / EU). We're currently building a promising SaaS "
     "product and looking to expand our network by connecting with reliable, motivated professionals", False),
    ("Ищем партнёров и расширяем сеть подрядчиков, пишите", False),
    # --- ДОЛЖНО ОТСЕЧЬСЯ ---
    ("делаю сайты на тильде, обращайтесь", False),
    ("[For Hire] I design landing pages in Framer, $500", False),
    ("Ищем в команду веб-дизайнера, постоянное сотрудничество", False),
    ("Вакансия: веб-дизайнер в штат, оформление по ТК, оклад 100к", False),
    ("Нужен таргетолог для сайта, работа в офисе", False),
    ("Монтаж Reels и видео для бренда, сайт уже есть", False),
    ("Открыта вакансия веб-дизайнера, присылайте резюме", False),
]


def run_offline_selftest() -> int:
    print("=" * 70)
    print("ОФЛАЙН-ТЕСТЫ (без сети)")
    print("=" * 70)
    fails = 0
    for text, expected in FILTER_CASES:
        ok, fit, badges = evaluate_website_lead(text, is_english_source=True)
        mark = "OK  " if ok == expected else "FAIL"
        if ok != expected:
            fails += 1
        print(f"[{mark}] {'PASS' if ok else 'skip'} {fit:>3}% | {text[:72]}")

    print("\n--- Вакансия в штат или заказ на сайт (по заголовку) ---")
    job_cases = [
        ("Senior Network Engineer", True),
        ("B2B Marketing Manager (m/w/d)", True),
        ("End-of-Line Robotics Engineer", True),
        ("Senior Commercial & AI Solutions Partner", True),
        ("Product Designer II", True),
        ("Need a landing page for my SaaS", False),
        ("Website designer needed for my coffee shop", False),
        ("Нужен лендинг под Web3 проект", False),
        ("Hiring a web designer", False),
    ]
    for title, is_job in job_cases:
        got = looks_like_job_vacancy(title)
        mark = "OK  " if got == is_job else "FAIL"
        if got != is_job:
            fails += 1
        print(f"[{mark}] {'вакансия ' if got else 'заказ    '} | {title[:50]}")

    print("\n--- Чистка HTML из описаний бирж ---")
    html_cases = [
        ("<p style=\"text-align:start\"><strong>Join our team</strong></p>", "Join our team"),
        ("<ul><li>Set up VPNs</li></ul>", "Set up VPNs"),
        ("&lt;p&gt;Hello&amp;world", "Hello&world"),
        ("Plain text stays", "Plain text stays"),
    ]
    for raw, must_contain in html_cases:
        got = clean_html(raw)
        ok_case = must_contain.split("&")[0] in got and "<" not in got and "&lt;" not in got
        mark = "OK  " if ok_case else "FAIL"
        if not ok_case:
            fails += 1
        print(f"[{mark}] {raw[:40]!r} -> {got[:40]!r}")

    print("\n--- Discord: какие каналы читать ---")
    ch_cases = [
        ("hiring", True), ("job-board", True), ("web-design-jobs", True),
        ("paid-gigs", True), ("for-hire", True), ("freelance", True),
        ("looking-for-work", False), ("portfolio-showcase", False),
        ("self-promo", False), ("general", False), ("announcements", False),
        ("design-portfolio", False), ("lfg", False), ("memes", False),
    ]
    for name, expected in ch_cases:
        got = discord_channel_is_wanted(name)
        mark = "OK  " if got == expected else "FAIL"
        if got != expected:
            fails += 1
        print(f"[{mark}] #{name:<22} -> {'читаем' if got else 'пропуск'}")

    print("\n--- Разбор ссылок на сайт ---")
    url_cases = [
        ("Контакты: t.me/nftproject", []),
        ("Сайт: https://linktr.ee/someone", ["https://linktr.ee/someone"]),  # раскроем при проверке
        ("Наш сайт https://snailcat.fun и твиттер x.com/snailcat", ["https://snailcat.fun"]),
        ("website: www.mycoffee.ru/menu", ["https://mycoffee.ru/menu"]),
        ("прикрепил файл logo.png", []),
        ("Пишите на john@gmail.com или в тг @john", []),
        # домен биржи/площадки — это не сайт заказчика (было «сайт не работает: laborx.com»)
        ("Бюджет 500 USDT, отклик на https://laborx.com/jobs/abc-123", []),
        ("Apply: https://www.upwork.com/jobs/~01abc, оплата в USDT", []),
    ]
    for text, expected in url_cases:
        got = extract_site_urls(text)
        mark = "OK  " if got == expected else "FAIL"
        if got != expected:
            fails += 1
        print(f"[{mark}] {text[:50]!r} -> {got}")

    print("\n--- Только актуальные объявления (не старше года) ---")
    date_cases = [
        ("Yuliya Bahachova (0) August 22, 2024 Embedded a Strapi CMS. Need website changes", True),
        ("Milutin Milicevic (0) January 26, 2023 I am looking for Graphic designer", True),
        ("Нужен лендинг. Опубликовано 24.11.2026, бюджет 300 USDT", False),
        ("Нужен сайт для кофейни, 2026-11-20, оплата в USDT", False),
        ("Нужен сайт. Объявление от 05.03.2025, но всё ещё актуально, ищу исполнителя", False),
        ("Need a landing page. Posted March 3, 2024. Still looking for someone", False),
        ("Вакансия закрыта, исполнитель найден. Нужен был сайт", True),
    ]
    for text, expect_old in date_cases:
        old, why = is_too_old(text)
        mark = "OK  " if old == expect_old else "FAIL"
        if old != expect_old:
            fails += 1
        print(f"[{mark}] {'отсечь' if old else 'оставить':8} | {why or '—':38} | {text[:52]}")

    print("\n--- Память не стирается при обновлении версии ---")
    import tempfile as _tf
    _db = os.path.join(_tf.mkdtemp(), "mem.db")
    st1 = SeenStore(_db)
    st1.mark_seen("reddit:abc123")
    st1.mark_fingerprint("fp123")
    # имитируем старую версию логики и новый запуск
    st1.conn.execute("UPDATE meta SET value = '2' WHERE key = 'logic_version'")
    st1.conn.commit()
    st2 = SeenStore(_db)
    kept = st2.is_seen("reddit:abc123") and st2.is_duplicate("fp123")
    print(f"[{'OK  ' if kept else 'FAIL'}] после обновления версии лид и отпечаток на месте")
    if not kept:
        fails += 1

    print("\n--- Дедупликация одинаковых заказов ---")
    a = lead_fingerprint("Нужен лендинг для крипто-проекта, бюджет 500 USDT, пишите @client")
    b = lead_fingerprint("Нужен лендинг для крипто-проекта, бюджет 500 USDT, пишите @other_manager")
    c = lead_fingerprint("Need a landing page for my NFT collection, dm me")
    print(f"[{'OK  ' if a == b else 'FAIL'}] один заказ из двух каналов -> одинаковый отпечаток")
    if a != b:
        fails += 1
    print(f"[{'OK  ' if a != c else 'FAIL'}] разные заказы -> разные отпечатки")
    if a == c:
        fails += 1

    print("\n--- Оценка без лишних слов ---")
    sample_card = format_telegram_html(LeadItem(
        uid="x", source="test", title="", body="Нужен лендинг для Web3 проекта",
        url="https://example.com", contact="@user", badges=["🌐 НУЖЕН САЙТ"], fit_percent=90,
    ))
    low_card = sample_card.lower()
    forbidden = ("насколько это", "подходит:", "огонь", "бери", "конкретно")
    for bad in forbidden:
        ok = bad not in low_card
        print(f"[{'OK  ' if ok else 'FAIL'}] в карточке нет «{bad}»")
        if not ok:
            fails += 1
    total_ok = "90%" in sample_card and "подходит" in low_card
    print(f"[{'OK  ' if total_ok else 'FAIL'}] есть процент и оценка «подходит»")
    if not total_ok:
        fails += 1
    for p, must in ((95, "отлично"), (88, "хорошо"), (78, "подходит"), (58, "слабо"), (30, "почти не")):
        got = fit_verdict(p)
        ok = must in got.lower() and got.startswith(str(p))
        print(f"[{'OK  ' if ok else 'FAIL'}] {got}")
        if not ok:
            fails += 1

    print("\n--- Портфолио в карточке убрано ---")
    sample = LeadItem(uid="x", source="test", title="", body="Нужен лендинг для Web3 проекта",
                      url="https://example.com", contact="@user",
                      badges=["🌐 НУЖЕН САЙТ"], fit_percent=90)
    card = format_telegram_html(sample)
    has_portfolio = "портфолио" in card.lower()
    print(f"[{'OK  ' if not has_portfolio else 'FAIL'}] в карточке нет «Моё портфолио»")
    if has_portfolio:
        fails += 1

    print("\n--- Проверка ключевых текстов-заглушек ---")
    placeholder_cases = [
        ("https://linktr.ee/abc", True),
        ("https://t.me/someone", True),
        ("x.com/foo", True),
        ("https://example.com", False),
    ]
    for u, expected in placeholder_cases:
        got = is_placeholder_url(u)
        mark = "OK  " if got == expected else "FAIL"
        if got != expected:
            fails += 1
        print(f"[{mark}] {u} -> placeholder={got}")

    print("\n--- Защита от «регекса, который совпадает со всем» ---")
    # Такой баг уже дважды проскакивал (висячий «|» в конце шаблона) и глушил ВСЕ лиды.
    for _rx_name, _rx in (("REDDIT_JUNK_TITLE", REDDIT_JUNK_TITLE),
                          ("REDDIT_COMMISSION_ONLY", REDDIT_COMMISSION_ONLY)):
        hole = bool(_rx.search(""))
        if hole:
            fails += 1
        print(f"[{'OK  ' if not hole else 'FAIL'}] {_rx_name}: не совпадает с пустой строкой")

    print("\n--- Разбор бирж и RSS (без сети) ---")
    _feeds_check = [
        ("RSS 2.0", """<rss><channel><item><title>Need a landing page</title>
<description>Looking for a designer, pay USDT</description><link>https://x.com/j/1</link>
<pubDate>Mon, 25 Nov 2026 10:00:00 +0000</pubDate></item></channel></rss>""",
         "https://x.com/j/1"),
        ("Atom", """<feed><entry><title>Framer designer</title><summary>Need website</summary>
<link href="https://x.com/j/2"/><updated>2026-11-25T09:00:00Z</updated></entry></feed>""",
         "https://x.com/j/2"),
    ]
    for _name, _xml, _want in _feeds_check:
        _items = _rss_items(_xml)
        _got = _items[0]["link"] if _items else ""
        if _got != _want:
            fails += 1
        print(f"[{'OK  ' if _got == _want else 'FAIL'}] {_name}: ссылка разобрана")
    _json_cases = [
        ("RemoteOK", [{"position": "Web Designer", "url": "https://r.com/1"}], "Web Designer"),
        ("Arbeitnow", {"data": [{"title": "Framer dev", "url": "https://a.com/1"}]}, "Framer dev"),
        ("Jobicy", {"jobs": [{"job_title": "Webflow designer", "job_url": "https://j.com/1"}]},
         "Webflow designer"),
    ]
    for _name, _payload, _want in _json_cases:
        _jobs = _json_jobs(_payload)
        _got = _jobs[0]["title"] if _jobs else ""
        if _got != _want:
            fails += 1
        print(f"[{'OK  ' if _got == _want else 'FAIL'}] {_name}: заголовок разобран")
    _epoch = _parse_feed_date("1790000000")
    if not _epoch:
        fails += 1
    print(f"[{'OK  ' if _epoch else 'FAIL'}] unix-дата разобрана")

    print("\n--- Reddit: только заказы, без трепа ---")
    reddit_cases = [
        ("[HIRING] Need a landing page for my DeFi project, budget 1500 USDT", "forhire", True),
        ("[Hiring] Framer designer for startup landing page", "framer", True),
        ("Looking for a web designer to build our SaaS site", "startups", True),
        ("Need a landing page for my crypto token presale, dm me", "CryptoMoonShots", True),
        ("Moving Open WebUI + Ollama to a new server, need help with docker", "selfhosted", False),
        ("DexScreener reeeee", "CryptoMoonShots", False),
        ("Help finding a website builder", "web_design", False),
        ("How do I make my Webflow site faster?", "Webflow", False),
        ("Anyone else's Shopify checkout broken?", "Shopify", False),
        ("Weekly showcase thread", "web_design", False),
        ("[HIRING] UK Sales Partners – 50% Commission, remote", "forhire", False),
        ("[HIRING / ROSTER] Looking for designer for our roster", "DesignJobs", False),
        ("[FOR HIRE] I build Framer sites for $500", "forhire", False),
        ("Modern, conversion-focused website templates, 100% customizable", "webflow", False),
        ("[HIRING] Detail-Oriented Logo Designer – Recreate Existing Logo ($20–$50)", "DesignJobs", False),
        ("[Hiring] Remote HR Manager (Talent Acquisition) – $30/hour", "forhire", False),
        ("[TASK] Need professional website developer", "slavelabour", True),
        ("I Need to Hire A Web Developer. Help!", "smallbusiness", True),
    ]
    for rtitle, rsub, expected in reddit_cases:
        got = reddit_post_is_wanted(rtitle, "", rsub)
        if got != expected:
            fails += 1
        print(f"[{'OK  ' if got == expected else 'FAIL'}] {'PASS' if got else 'skip'} r/{rsub}: {rtitle[:64]}")

    print("\n" + ("ВСЕ ТЕСТЫ ПРОЙДЕНЫ ✅" if fails == 0 else f"ПРОВАЛОВ: {fails} ❌"))
    return 1 if fails else 0


async def run_audit(url: str) -> None:
    async with aiohttp.ClientSession() as session:
        check = await audit_site(session, [url])
    print(f"\nURL:      {url}")
    print(f"Вердикт:  {check.label}")
    print(f"Причина:  {check.reason}")
    print(f"Нужен сайт нам: {'ДА' if check.needs_site else 'нет (сайт нормальный)'}")


async def main() -> None:
    if os.name == "nt":
        os.system("title Lead Finder")

    parser = argparse.ArgumentParser(description="Lead Finder — поиск клиентов на веб-сайты")
    parser.add_argument("--test", action="store_true", help="Живой прогон по источникам в консоль (без Telegram)")
    parser.add_argument("--selftest", action="store_true", help="Офлайн-тесты фильтра и детектора сайтов")
    parser.add_argument("--audit", metavar="URL", help="Проверить конкретный сайт: есть он или нет")
    parser.add_argument("--once", action="store_true", help="Один проход по всем источникам и выход")
    parser.add_argument("--reset", action="store_true", help="Очистить память seen_leads.db")
    parser.add_argument("--resend", type=int, metavar="N",
                        help="Забыть N последних лидов и прислать их заново (по умолчанию 30)")
    parser.add_argument("--check-tg", action="store_true", help="Проверить связь с Telegram и прислать тест")
    args = parser.parse_args()

    if args.selftest:
        sys.exit(run_offline_selftest())

    if args.check_tg:
        async with aiohttp.ClientSession() as session:
            ok = await check_telegram(session)
        sys.exit(0 if ok else 1)

    if args.audit:
        await run_audit(args.audit)
        return

    if args.test:
        await run_self_test()
        return

    store = SeenStore(DB_PATH)
    if args.reset:
        store.reset()
        log.info("Lead Finder: память очищена!")

    resend_mode = args.resend is not None
    if resend_mode:
        n = store.forget_last(args.resend if args.resend > 0 else 30)
        log.info("Lead Finder: забыл %d последних лидов — сейчас пришлю их заново.", n)

    if BOT_TOKEN and OWNER_CHAT_ID and not quick_dns_ok():
        log.error("=" * 70)
        log.error("DNS не находит api.telegram.org — похоже, Telegram заблокирован без VPN.")
        log.error("Лиды будут копиться и уйдут сами, как только появится связь.")
        log.error("Включи VPN или укажи TG_PROXY в .env (например socks5://127.0.0.1:1080).")
        log.error("=" * 70)

    if not BOT_TOKEN or not OWNER_CHAT_ID:
        log.warning("Lead Finder: в .env не заполнены BOT_TOKEN / OWNER_CHAT_ID — вывод идёт в консоль!")
    else:
        log.info("Lead Finder запущен! Уведомления активны (Telegram ID: %s).", OWNER_CHAT_ID)
    log.info("Оффер: %s", WORK_STYLE)
    if len(OWNER_CHAT_IDS) > 1:
        log.info("Получателей %d: %s", len(OWNER_CHAT_IDS), ", ".join(OWNER_CHAT_IDS))
    broken = [c for c in OWNER_CHAT_IDS if not re.fullmatch(r"-?\d{5,20}", c)]
    if broken:
        log.warning(
            "OWNER_CHAT_ID содержит не ID: %s. Нужен только цифровой ID (узнать: @userinfobot), без @ и букв.",
            ", ".join(broken),
        )
        OWNER_CHAT_IDS[:] = [c for c in OWNER_CHAT_IDS if c not in broken]

    async with aiohttp.ClientSession() as session:
        if args.once or resend_mode:
            await run_once(session, store)
            return
        tasks = [asyncio.create_task(poll_loop(session, store, key)) for key in enabled_sources()]
        if not tasks:
            log.error("Все источники отключены в .env — нечего делать.")
            return
        await asyncio.gather(*tasks)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
