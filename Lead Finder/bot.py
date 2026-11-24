#!/usr/bin/env python3
"""
Lead Finder — Поиск клиентов на создание веб-сайтов и лендингов (Web3 / Framer)
===============================================================================
Работает бесплатно, без ключей ИИ и без риска для аккаунта Telegram.

Команды:
    python bot.py           — обычный запуск Lead Finder
    python bot.py --reset   — очистить память прошлых находок и прислать актуальные заново
    python bot.py --test    — быстрая проверка в консоли без отправки в Telegram
"""

import argparse
import asyncio
import html
import logging
import os
import re
import socket
import sqlite3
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

load_dotenv(override=True)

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
    "site_orders_ru,zakaz_landing,freelance_design_ru,crypto_web3_jobs"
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
    "selfhosted,business,techstartups,productivity"
)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_CHAT_ID = os.getenv("OWNER_CHAT_ID", "").strip()

MAX_POST_AGE_DAYS = int(os.getenv("MAX_POST_AGE_DAYS", "7"))
STRICT_CRYPTO_KEYWORDS_ONLY = os.getenv("STRICT_CRYPTO_KEYWORDS_ONLY", "false").lower() == "true"
MIN_DEX_LIQUIDITY_USD = float(os.getenv("MIN_DEX_LIQUIDITY_USD", "10000"))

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
TG_WEB_POLL_SECONDS = int(os.getenv("TG_WEB_POLL_SECONDS", "120"))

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

ENABLE_NO_WEBSITE_HUNTER = os.getenv("ENABLE_NO_WEBSITE_HUNTER", "true").lower() == "true"
NO_WEBSITE_POLL_SECONDS = int(os.getenv("NO_WEBSITE_POLL_SECONDS", "600"))

ENABLE_WEB3_BOARDS = os.getenv("ENABLE_WEB3_BOARDS", "true").lower() == "true"
WEB3_BOARDS_POLL_SECONDS = int(os.getenv("WEB3_BOARDS_POLL_SECONDS", "240"))

# --- Настройки "охота за ранними лидами" -------------------------------
# Искать заказы ещё и в комментариях Reddit (там часто пишут "I need a site…")
ENABLE_REDDIT_COMMENTS = os.getenv("ENABLE_REDDIT_COMMENTS", "true").lower() == "true"

# Сколько ТГ-каналов обрабатывать за один проход. Остальные — в следующих
# циклах по кругу: 60 каналов × 6 запросов за раз гарантированно давали 429.
TG_CHANNELS_PER_POLL = max(1, int(os.getenv("TG_CHANNELS_PER_POLL", "20")))
_raw_tg_terms = os.getenv("TG_SEARCH_TERMS", "лендинг,framer,landing,сайт,website,redesign")
TG_SEARCH_TERMS = [t.strip() for t in _raw_tg_terms.split(",") if t.strip()] or ["сайт"]

# Не присылать «плохо проверенные» лиды, если домен не открывается,
# но мы не доказали отсутствие сайта. true = вернуть старое (рискованное) поведение.
ALLOW_UNVERIFIED_NO_SITE = os.getenv("ALLOW_UNVERIFIED_NO_SITE", "false").lower() == "true"

# Порог «плохого сайта»: 3 = явно кривой/пустой/устаревший, 4 = осторожнее.
BAD_SITE_MIN_SCORE = int(os.getenv("BAD_SITE_MIN_SCORE", "3"))

# --- Профиль оффера: только общее, без конкретных чисел и сетей --------
# Никаких цифр в тексте оффера: детали (бюджет, сроки, монеты и сети)
# обсуждаются в переписке. Бот лишь отдаёт приоритет крипто-плательщикам.
LEAD_OFFER = "Крипто-оплата · сайт/лендинг под ключ · только переписка, без созвонов"
CRYPTO_PAYMENT_RE = re.compile(
    r"\bcrypto(?:currency)?\b|крипт[оаеый]\w*|\busdt\b|\busdc\b|tether|"
    r"\bbtc\b|\beth\b|\bsol\b|\bton\b|token\s+payment|"
    r"оплат\w*\s+(?:в|через)\s+(?:крипт|токен\w*)|pay(?:ment|ing)?\s+(?:in|with)\s+(?:crypto|tokens?)",
    re.I,
)
NON_CRYPTO_PAYMENT_RE = re.compile(
    r"no\s+crypto|без\s+крипты|fiat\s+only|only\s+fiat|только\s+(?:евро|доллар\w*|рубл\w*)",
    re.I,
)

# Ограничение TVL по умолчанию НЕ включено — ставим только если явно
# прописать MAX_DEFILLAMA_TVL_USD в .env.
_raw_tvl_cap = os.getenv("MAX_DEFILLAMA_TVL_USD", "").strip()
MAX_DEFILLAMA_TVL_USD = float(_raw_tvl_cap) if _raw_tvl_cap else None


# =====================================================================
# ФИЛЬТРАЦИЯ ЗАЯВОК (ТОЛЬКО ВЕБ-САЙТЫ И ЛЕНДИНГИ, БЕЗ НАЙМА В ШТАТ)
# =====================================================================

SELLER_STOP_PATTERNS = [
    r"\[for\s*hire\]|\{for\s*hire\}|\(for\s*hire\)|#forhire\b",
    r"\[offer\]|\(offer\)",
    r"#помогу\b|#портфолио\b|#резюме\b|#ищуработу\b|#услуги\b",
    r"ищу\s+(?:проекты|заказы|работу|подработку|клиентов|команду|себе\s+позицию)",
    r"что\s+ищу\s*:",
    r"(?:^|\.\s+|!\s+)я\s+[\w\s\-]{0,25}(?:веб[\s\-]?дизайнер|дизайнер|разработчик|верстальщик|специалист|создатель)",
    r"(?:делаю|создаю|верстаю|разрабатываю)\s+(?:сайты|лендинги|дизайн|таплинки)",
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
    r"i\s+built\s+(?:a|my\s+own)\b|so\s+i\s+built\b|i\s+made\s+a\b",
    r"selling\s+websites|for\s+client\s+reviews|when\s+i\s+first\s+started",
    r"our\s+areas\s+of\s+focus|helping\s+businesses\s+turn|it\s+solutions\s+company|our\s+goal\s+is\s+simple",
]

CORPORATE_HR_STOP_PATTERNS = [
    r"в\s+штат\b|штате\b|сотрудников\s+в\s+штате",
    r"оформление\s+по\s+тк|\bтк\s+рф\b|\bдмс\b",
    r"работодател[ьяюем]",
    r"в\s+офис[е]?\b|гибридн?\w*\s+формат|#гибрид\b|#офис\b",
    r"релокац|relocation",
    r"график\s*(?:работы\s*)?5/2|полный\s+рабочий\s+день|полная\s+занятость",
    r"\bоклад\b|грейд|испытательн\w+\s+срок|оплачиваемый\s+отпуск",
    r"собеседован|этапы\s+отбора|присылайте\s+(?:своё\s+)?резюме|направьте\s+резюме",
    r"\bhh\.ru\b|headhunter|superjob\.ru|rabota\.ru|djinni\.co|greenhouse\.io|lever\.co|ashbyhq\.com|workday|bamboohr",
    r"ux[\s\-]?редактор|копирайтер|таргетолог|медиабайер|smm[\s\-]?менеджер|сторисмейкер",
    r"\b(?:senior|principal|staff|lead|head\s+of|vp\s+of|director\s+of|chief|intern|internship|стаж[её]р)\b",
    r"product\s+designer\s+(?:в|at)\b|продуктов\w+\s+дизайнер",
    r"в\s+команду\s+крупного\s+проекта|интерфейс\w*\s+мобильн\w+\s+приложен",
    r"\bfull[\s\-]?time\b|#fulltime\b",
    r"\$\s*\d{2,3}\s*k\b|per\s+year|/yr\b|annual\s+salary|401\(k\)|health\s+insurance|equity\s+package",
    r"send\s+(?:us\s+)?your\s+(?:cv|resume)",
    r"самозанят|договор\s+с\s+сз|сз\s+или\s+ип|гражданство\s+рф|оплата\s+с\s+чеком",
    r"за\s+отзыв|бесплатно\s+для\s+портфолио",
    r"бюджет\s*[:\-—]?\s*(?:[56789]\d{2}|[12345][\s\.,]?000|[12345]\s*к)\s*(?:р|руб|₽|\b)",
]

# ---------------------------------------------------------------------
# НЕМЕЦКИЙ РЫНОК / IMPRESSUM — пользователь работает СТРОГО на глобальный
# рынок и не берёт немецких заказчиков (никаких Impressum / DSGVO / GmbH).
# ---------------------------------------------------------------------
GERMAN_MARKET_STOP_PATTERNS = [
    r"герман",
    r"немецк",
    r"\bgermany\b",
    r"\bgerman\b",
    r"\bdeutsch",
    r"\bdeutschland\b",
    r"\bimpressum\b",
    r"\bdsgvo\b",
    r"\bdatenschutz\b",
    r"\bgmbh\b",
    r"в\s+германии|для\s+германии|по\s+германии|немецк\w+\s+(?:рынок|заказчик|клиент|язык)",
    r"#германия|#germany",
]

# ---------------------------------------------------------------------
# КОМАНДЫ / ПОСТОЯННОЕ СОТРУДНИЧЕСТВО / HR-ВАКАНСИИ / GETCOURSE
# Пользователь ищет ТОЛЬКО разовые проекты. Не присылаем: приглашения
# «в команду», «постоянное сотрудничество», «💼 Условия: …», вакансии,
# GetCourse / таплинк и локально-российские культурные/кадровые посты.
# ---------------------------------------------------------------------
TEAM_ONGOING_HR_STOP_PATTERNS = [
    # Приглашения в команду
    r"в\s+команду|частью\s+команды|к\s+нам\s+в\s+команду|нашей\s+команд|присоединяйся\s+к\s+команд",
    r"join\s+(?:our\s+)?(?:the\s+)?team|join\s+us\s+as|we\s+are\s+hiring|we're\s+hiring",
    r"приглашаем\s+(?:веб[ -]?дизайнер|дизайнеров|к\s+участию|принять\s+участие|в\s+проект|в\s+команду|специалист)",
    # Постоянное сотрудничество / ретейнер / условия
    r"постоянное\s+сотрудничество|долгосрочное\s+сотрудничество|на\s+постоянку|на\s+постоянной\s+основе|постоянн\w+\s+работ",
    r"условия\s*:\s*(?:—|–|-)?\s*постоянн|условия\s*:.*?(?:постоянн|сотрудничеств|долгосроч|на\s+постоян)",
    r"обязанности\s*:|требования\s*:|наши\s+требования|💼\s*условия|что\s+нужно\s+делать",
    r"\bongoing\b|\blong[- ]?term\b|\bretainer\b|\bpart[- ]?time\b|на\s+постоянной|удалённ\w+\s+занятость|полн\w+\s+занятость",
    # HR-вакансии / поиск специалиста / GetCourse / таплинк
    r"ищ\w+\s+[\s\w,.'«”—-]{0,60}специалиста\s+(?:в\s+команду|в\s+штат|на\s+постоянку|для\s+постоянн\w+)",
    r"ваканси|открыта\s+вакансия|требуется\s+сотрудник|нам\s+нужен\s+специалист|ищем\s+сотрудник",
    r"getcourse|геткурс|таплинк|taplink",
    r"работы?\s+над\s+клиентскими\s+проектами|работа\b.*\bнад\s+клиентск",
    # Локально-российские культурные / кадровые ограничения
    r"традиционн\w+\s+культуры\s+россии|возрождени\w+\s+традиционн|только\s+из\s+рф|люди\s+только|гражданство\s+рф",
]

NON_WEBSITE_JUNK_PATTERNS = [
    r"wildberries|вайлдберриз|озон|\bozon\b|карточ\w+\s+(?:товар|вб|wb|для\s+маркетплейс)",
    r"инфографик\w+\s+(?:для\s+)?(?:вб|wb|маркетплейс)",
    r"ретуш[ье]|кадрирован|цветокоррекц|обработк\w+\s+фото|photoshop\s+expert|photo\s+retouch",
    r"видеомонтаж|монтаж\w*\s+ролик|reels|рилс|shorts|after\s+effects|premiere\s+pro",
    r"полиграф|в\s+печать|indesign|буклет|листовк|каталог\w*\s+в\s+печать|упаковк\w+\s+товар|этикетк",
    r"3d[\s\-]?(?:визуализац|модел|печат|printable|artist|интерьер)|дизайн\w*\s+интерьер",
    r"превью\s+(?:на|для)\s+youtube|обложк\w+\s+(?:на|для)\s+(?:youtube|рилс|пост)",
    r"стикер\w*\s+для\s+тг|анимированн\w+\s+стикер",
]

STRICT_WEBSITE_PATTERNS = [
    r"\bframer\b|фреймер",
    r"лендинг|лэндинг|лендос|одностраничн\w+|посадочн\w+\s+страниц",
    r"landing\s*page|\blanding\s+design\b|\bnew\s+landing\b",
    r"(?:сделать|создать|собрать|разработать|сверстать|верстк\w+|дизайн|редизайн|обновить|нужен|требуется)\s+(?:[\w\-]+\s+){0,3}(?:сайт|веб[\s\-]?сайт)",
    r"(?:сайт|веб[\s\-]?сайт)\s+под\s+ключ",
    r"(?:build|design|redesign|revamp|create|make|develop|need|looking\s+for)\s+(?:a\s+|an\s+|our\s+|my\s+|new\s+|custom\s+|simple\s+|clean\s+|modern\s+)?(?:[\w\-]+\s+){0,2}(?:website|web\s*site|landing\s*page|web\s*page|presale\s+site|token\s+site|crypto\s+site)",
    r"website\s+(?:design|redesign|revamp|builder|needed|for\s+our|for\s+my|for\s+a)",
    r"web\s+designer\s+(?:needed|wanted|for\s+(?:a|our|my))",
    # --- расширение охвата (раньше эти формулировки терялись) ---
    r"нужн\w*\s+(?:помощ[ьы]?\s+)?(?:с|по|для)\s+(?:сайт|лендинг|веб|сайтом|лендингом)",
    r"(?:создание|разработка|редизайн|обновление|улучшение|переделк\w*|верстк\w*)\s+(?:сайта|лендинга|веб[ -]?сайта|посадочной)",
    r"(?:сделать|собрать|запустить|переделать|обновить|улучшить)\s+(?:свой|наш|свою|нашу|мне|нам)?\s*(?:сайт|лендинг|одностраничник)",
    r"реклам\w+\s+(?:сайт|лендинг)|одностранич\w+|посадочн\w+\s+страниц",
    r"сайт\s+(?:для|под)\s+(?:бизнес|компани|стартап|продукт|проект|клиент)",
    r"(?:build|launch|redesign|refresh|revamp|improve|fix|update|upgrade|order|get)\s+(?:a|an|our|my|the|us|new)?\s*(?:[\w-]+\s+){0,2}(?:website|site|landing\s*page|web\s*page)",
    r"looking\s+for\s+(?:someone\s+)?(?:to\s+)?(?:build|design|redesign|create|fix)\s+(?:a|an|our|my)?\s*(?:website|site|landing)",
    r"(?:website|site|landing\s*page)\s+(?:for|needed|redesign|revamp|design|development|нужен)",
    r"(?:веб[ -]?сайт|сайт|лендинг)\s*(?:нужен|требуется|не\d{0,2}\s+устраивает|устарел)",
]

# ---------------------------------------------------------------------
# НЕ-ПОКУПАТЕЛЬСКИЙ ИНТЕНТ — ЗАЩИТА №2 (отсев мусора, который проскакивал)
# «протестируй продукт», «просто интересуюсь для себя», советы/вопросы без
# заказа, отзывы/обзоры, розыгрыши, когда сами нанимают, маркетплейс.
# ---------------------------------------------------------------------
NON_BUYER_INTENT_PATTERNS = [
    # тестирование продукта / бета-тест
    r"протестир|тест\s+продукт|бета[- ]?тест|тестер|бесплатн\w+\s+тест|тест\s+нашего|протестируй",
    # чисто интерес / «для себя»
    r"интересу\w*\s+(?:для\s+себя|узнать|посмотреть|почитать|разобраться)",
    r"я\s+(?:просто\s+)?интересу\w*|мне\s+(?:просто\s+)?интересн",
    r"для\s+себя\s*(?:,|;|\s+ищу|\s+хочу|\s+интерес)",
    # вопросы/советы БЕЗ заказа (узко, чтобы не резать реальные «посоветуйте верстальщика»)
    r"подскажите\s+(?:как|где|какой|хорош|лучш)",
    r"посоветуйте\s+(?:хорош|какой|какую|где\s+можно|сайт|сервис|конструктор|платформ)",
    r"стоит\s+ли\s+(?:делать|заказывать|создавать)\s+(?:сайт|лендинг)",
    r"есть\s+ли\s+смысл\s+(?:делать|заказывать|создавать)\s+(?:сайт|лендинг)",
    r"нужно\s+ли\s+(?:делать|заказывать|создавать)\s+(?:сайт|лендинг)",
    r"а\s+что\s+если|как\s+вы\s+считаете|что\s+думаете|как\s+лучше\s+(?:сделать|сверстать|написать)",
    # отзывы / обзоры / ревью (ищут мнение, не исполнителя)
    r"оставьте\s+отзыв|оставь\s+отзыв|отзыв\w*\s+о\s+(?:сайт|лендинг|студии)|обзор\s+(?:на\s+)?(?:сайт|лендинг|сервис)|ревью\b|"
    r"(?:leave|write|share|post|drop)\s+(?:me\s+)?(?:a\s+)?review\b|\breview\s+(?:my|our|this)\s+(?:site|website|landing)",
    # розыгрыши / конкурсы / промо
    r"розыгрыш|конкурс\b|бесплатн\w+\s+(?:курс|доступ|подписк|участи)|промокод|зарегистрируйся\s+и\s+получи",
    # сами нанимают в команду/штат — НЕ путать с заказом сайта у фрилансера:
    # «ищем подрядчика на сайт» — это нормальный лид.
    r"ищ\w+\s+(?:исполнител|подрядчик|фрилансер|специалист|дизайнер|разработчик)\s+(?:на\s+)?(?:в\s+штат|в\s+команду|на\s+постоянку|на\s+долгосрочн\w+)",
    r"мы\s+ищем\s+(?:в\s+команду|в\s+штат|на\s+постоянку)",
    # маркетплейс / купля-продажа
    r"прода[юём]\b|куплю|сдам\s+в\s+аренду|сниму|обмен\b|бартер",
]

# ---------------------------------------------------------------------
# СИЛЬНЫЙ ПОКУПАТЕЛЬСКИЙ ИНТЕНТ — ЗАЩИТА №3 (должен быть РЕАЛЬНЫЙ ЗАКАЗ)
# Хотя бы одно совпадение обязательно, иначе пост отсекается.
# ---------------------------------------------------------------------
STRICT_BUYER_PATTERNS = [
    r"нужен\w*\s+(?:сайт|лендинг|веб|landing|website|веб[ -]?сайт)",
    r"нужн\w*\s+(?:сделать|создать|заказать|собрать|разработать|сверстать)\s+(?:сайт|лендинг|landing|website|веб|веб[ -]?сайт)",
    r"заказать\s+(?:сайт|лендинг|landing|website|веб|веб[ -]?сайт)",
    r"заказ\s+(?:сайта|лендинга|лендинг|веб|website)",
    r"хочу\s+(?:заказать|сделать|создать|заказывать)\s+(?:сайт|лендинг|landing|website|веб)",
    r"требуется\s+(?:сайт|лендинг|веб|landing|website|дизайнер|разработчик|верстальщик)\b",
    r"ищ\w*\s+(?:исполнител\w*|подрядчик\w*|специалист\w*|дизайнер\w*|разработчик\w*|верстальщик\w*|фрилансер\w*)\s+(?:на\s+)?(?:сайт|лендинг|landing|website|веб|под\s+проект|для\s+сайта|под\s+заказ)",
    r"нужен\s+(?:веб[ -]?дизайнер\w*|дизайнер\w*|разработчик\w*|верстальщик\w*|фрилансер\w*)\s+(?:для|на|под|под\s+проект)",
    r"ищем\s+(?:исполнител\w*|подрядчик\w*|дизайнер\w*|разработчик\w*|верстальщик\w*|фрилансер\w*|специалист\w*)\s+(?:для|на|под|под\s+проект|котор\w+\s+сдела)",
    r"бюджет|готов\w*\s+оплат|предоплат|оплачу|сколько\s+стоит|прайс|цен[аы]\s+за\s+(?:сайт|лендинг)|готов\w*\s+платить|оплата\s+(?:по\s+факту|после)",
    r"\[hiring\].*(?:website|landing|web\s*design|site|framer|webflow|веб|лендинг)",
    r"hiring\s+(?:a|an|freelance|remote|a\s+remote)?\s*(?:web|landing|website|site|framer|webflow|ui|ux|front[- ]?end|wordpress)\w*\s*(?:designer|developer|builder|specialist|expert)",
    r"looking\s+for\s+(?:a|an|someone|freelance|web|landing|website|site|framer|webflow|wordpress)\b",
    r"need\s+(?:a|an)\s+(?:website|landing|web\s*designer|web\s*developer|site|landing\s*page)\b",
    r"hire\s+(?:a|an|freelance|someone|us)\b|we\s+need\s+(?:a|an|someone)\b",
    r"i\s+want\s+to\s+(?:build|create|make|order|get|launch)\s+(?:a|an|my|our)\s+(?:website|landing|site|web\s*page)\b",
    r"\bmake\s+(?:me|us)\s+a\s+(?:website|landing|site|web\s*page)\b",
    r"help\s+(?:me|us)\s+(?:build|create|design|make)\s+(?:a|an|my|our)\s+(?:website|landing|site)",
    # --- расширение охвата ---
    r"нужн\w*\s+(?:помощ[ьы]|подрядчик|исполнител\w*|человек\w*)",
    r"ищ\w*\s+(?:человека|кого[- ]?нибудь|кто|исполнител\w*|подрядчик\w*)\s+(?:кто\s+)?(?:сделает|создаст|разработает|поможет|возьмётся)",
    r"кто\s+(?:может|сможет|сделает|возьмётся)\s+(?:сделать|собрать|сверстать|создать)?\s*(?:сайт|лендинг|одностраничник)",
    r"готов\w*\s+(?:заплатить|оплатить)|сколько\s+(?:стоит|будет\s+стоить)|есть\s+бюджет|бюджет\s*[:—-]?\s*\d+",
    r"(?:happy|willing|ready)\s+to\s+pay|paying\s+\$?\d+|i\s+can\s+pay\s+\$?\d+",
    r"(?:need|want|looking\s+for)\s+(?:someone|help|a\s+pro|an?\s+expert)\s+(?:to|with|who)",
    r"(?:i|we)\s+(?:need|want|would\s+like)\s+(?:help\s+)?(?:with\s+)?(?:to\s+)?(?:build|create|design|redesign|fix|launch|make)",
    r"can\s+(?:someone|anyone)\s+(?:build|design|help|recommend)",
    r"(?:hiring|need)\s+(?:a|an)\s+(?:freelancer|designer|developer|web\s*designer)\s+(?:for|to)\s+(?:a|the|my|our)?\s*(?:site|website|landing|web)",
    r"ищем\s+(?:дизайнера|разработчика|верстальщика|подрядчика|исполнителя|веб[ -]?дизайнера)",
]

# Крупные игроки не нужны: пользователь берёт только ранние проекты.
# Паттерны намеренно узкие, чтобы не вырезать мелкие стартапы.
ENTERPRISE_STOP_PATTERNS = [
    r"fortune\s*500|компани[яи]\s+из\s+fortune",
    r"\bpublic\s+company\b|гос[-\s]?компани\w*",
]

CRYPTO_PATTERNS = [
    r"\busdt\b|\busdc\b|\beth\b|\bsol\b|\bbtc\b",
    r"\bcrypto\b|\bweb3\b|\bsolana\b|\bton\b|\bdefi\b|\btoken\b|\bpresale\b|\bdapp\b|\bnft\b|\bblockchain\b|\bmemecoin\b|\bdex\b",
    r"крипт|веб3|токен|пресейл",
]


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


def evaluate_website_lead(
    text: str,
    title: str = "",
    extra_urls_str: str = "",
    is_english_source: bool = False,
    force_buyer: bool = False,
) -> Tuple[bool, int, List[str]]:
    combined = f"{title}\n{text}".strip()
    lower = combined.lower()
    lower_with_urls = f"{lower}\n{extra_urls_str.lower()}"

    if len(combined) < 25 or len(combined) > 4000:
        return False, 0, []

    # ===== ЗАЩИТА №1: ЖЁСТКИЙ СТОП (продавцы, HR, Германия, команды, GetCourse) =====
    for pat_group in (
        SELLER_STOP_PATTERNS,
        CORPORATE_HR_STOP_PATTERNS,
        GERMAN_MARKET_STOP_PATTERNS,
        TEAM_ONGOING_HR_STOP_PATTERNS,
        ENTERPRISE_STOP_PATTERNS,
    ):
        if any(re.search(pat, lower_with_urls) for pat in pat_group):
            return False, -100, []

    # ===== ЗАЩИТА №2: НЕ-ПОКУПАТЕЛЬСКИЙ ИНТЕНТ =====
    # «протестируй продукт», «просто интересуюсь для себя», советы/вопросы без
    # заказа, отзывы/обзоры, розыгрыши, когда сами нанимают, маркетплейс.
    if any(re.search(pat, lower_with_urls) for pat in NON_BUYER_INTENT_PATTERNS):
        return False, -100, []

    # ===== ЗАЩИТА №3: должен быть РЕАЛЬНЫЙ ЗАКАЗ / ПОТРЕБНОСТЬ в сайте =====
    website_hits = [p for p in STRICT_WEBSITE_PATTERNS if re.search(p, lower)]
    if not website_hits:
        return False, 0, []

    buyer_hits = [p for p in STRICT_BUYER_PATTERNS if re.search(p, lower)]
    if not force_buyer and not buyer_hits:
        return False, 0, []

    # Крипто-оплата — плюс к оценке. Не-крипта — только предупреждение,
    # НЕ отсекаем: больше свободы в выборе заявок.
    non_crypto_match = NON_CRYPTO_PAYMENT_RE.search(lower)
    payment_text = NON_CRYPTO_PAYMENT_RE.sub(" ", lower) if non_crypto_match else lower
    crypto_payment = bool(CRYPTO_PAYMENT_RE.search(payment_text))
    needs_fiat = bool(non_crypto_match) and not crypto_payment

    # Мусор не по сайтам (фото/видео/полиграфия/3D/стикеры)
    for junk in NON_WEBSITE_JUNK_PATTERNS:
        if re.search(junk, lower) and not re.search(r"\bframer\b|фреймер", lower):
            return False, -15, []

    has_crypto = any(re.search(p, lower) for p in CRYPTO_PATTERNS)
    if STRICT_CRYPTO_KEYWORDS_ONLY and not has_crypto:
        return False, 0, []

    if re.search(r"битрикс|bitrix|1с\b|натяжка\s+на\s+wp|php\b|laravel", lower) and not has_crypto:
        return False, 0, []
    if re.search(r"одних\s+лендингов\s+недостаточно", lower):
        return False, 0, []
    if re.search(r"\btilda\b|тильд[аеуыой]", lower) and not re.search(
        r"framer|фреймер|webflow|крипт|web3|любой\s+конструктор", lower
    ):
        return False, 0, []

    fit = 60 + (len(website_hits) * 8) + (len(buyer_hits) * 6)
    badges: List[str] = ["🌐 НУЖЕН САЙТ"]

    if re.search(r"\bframer\b|фреймер", lower):
        fit += 30
        badges.insert(0, "⚡ FRAMER")

    if re.search(
        r"редизайн|передела|обновить|улучшить|реконструкт|revamp|redesign|refresh|improve|outdated|устарел",
        lower,
    ):
        badges.append("🛠 НУЖЕН РЕДИЗАЙН")

    if has_crypto:
        fit += 25
        badges.insert(0, "💎 CRYPTO/WEB3")
    elif is_english_source:
        fit += 10
        badges.append("🌍 EN / ЗАРУБЕЖ")

    if re.search(r"\$\s*\d+|\d+\s*(?:usdt|usdc|usd|\$)|бюджет|готов\w*\s+оплат|предоплат|оплачу", lower):
        fit += 10
        badges.append("💵 ЕСТЬ БЮДЖЕТ")

    if crypto_payment:
        fit += 10
        badges.insert(0, "💰 КРИПТО-ОПЛАТА")
    elif needs_fiat:
        fit -= 10
        badges.append("⚠️ БЕЗ КРИПТЫ")

    return True, max(0, min(fit, 99)), badges


# =====================================================================
# АУДИТОР САЙТОВ: ЕСТЬ САЙТ / НЕТ САЙТА / ПЛОХОЙ САЙТ / НЕИЗВЕСТНО
# =====================================================================
# Раньше ЛЮБОЙ сетевой сбой (таймаут, TLS, connection reset) считался
# «сайта нет» — отсюда лиды с уже существующими сайтами. Теперь отсутствие
# сайта доказывается только отсутствием DNS / заглушкой / 404. Всё
# неоднозначное помечается как unknown и НЕ уходит в выдачу.
# =====================================================================

PLACEHOLDER_DOMAINS = (
    "linktr.ee", "linktree.com", "gitbook.io", "notion.site", "notion.so",
    "medium.com", "docs.google.com", "t.me/", "telegram.me/", "x.com/",
    "twitter.com/", "discord.gg", "discord.com", "carrd.co", "beacons.ai",
    "github.com", "pump.fun", "dexscreener.com", "geckoterminal.com",
    "instagram.com", "facebook.com", "youtube.com", "tiktok.com",
)

COMING_SOON_REGEX = re.compile(
    r"coming\s+soon|under\s+construction|launching\s+soon|site\s+is\s+under|"
    r"website\s+coming\s+soon|parked\s+domain|domain\s+for\s+sale|buy\s+this\s+domain|"
    r"default\s+web\s+site\s+page|this\s+domain\s+is\s+parked|"
    r"в\s+разработке|скоро\s+запуск",
    re.I,
)

PARKED_SITE_REGEX = re.compile(
    r"buy this domain|domain is for sale|domain for sale|parked domain|sedoparking|"
    r"godaddy\.com|aftermarket|dan\.com|namecheap|domain parking|registrar",
    re.I,
)

DEFAULT_SITE_TITLE_REGEX = re.compile(
    r"^(?:home|homepage|index|untitled|untitled\s+document|new\s+site|"
    r"just another wordpress(?:\s+blog|\s+site)?|welcome to nginx|"
    r"apache2 ubuntu default page|default web site page)$",
    re.I,
)

OBVIOUS_BAD_SITE_REGEX = re.compile(
    r"just another wordpress|welcome to nginx|apache2 ubuntu default page|"
    r"this site is under construction|website is under maintenance|"
    r"your new website is ready|hello world!?|lorem ipsum|"
    r"this is a test site|default web site page",
    re.I,
)

# Технологические маркеры: если они есть — сайт реально рабочий, даже если
# текст почти пустой (SPA/Framer/Webflow).
WORKING_SITE_MARKERS = (
    "framerusercontent", "data-wf-site", "webflow", "_next/static", "__next_data__",
    'id="root"', "id='root'", 'id="app"', "squarespace", "wixstatic", "shopify",
    "gatsby", "nuxt", "__sveltekit", "wp-content", "bios.elementor",
)

SITE_HAS = "has_site"
SITE_NONE = "no_site"
SITE_BAD = "bad_site"
SITE_UNKNOWN = "unknown"


@dataclass
class SiteAudit:
    status: str
    reason: str
    url: str = ""
    confidence: int = 100

    @property
    def needs_site(self) -> bool:
        return self.status in (SITE_NONE, SITE_BAD)


def _domain_from_url(url: str) -> str:
    try:
        parsed = urllib.parse.urlparse(url if "://" in url else "https://" + url)
        return (parsed.hostname or "").lower()
    except (ValueError, TypeError):
        return ""


async def _domain_resolves(host: str) -> Optional[bool]:
    """True — DNS есть, False — домена нет, None — проверить не удалось."""
    if not host:
        return None
    loop = asyncio.get_running_loop()
    try:
        await asyncio.wait_for(loop.getaddrinfo(host, 443), timeout=4)
        return True
    except socket.gaierror:
        return False
    except Exception:
        return None


async def _fetch_site_html(
    session: aiohttp.ClientSession, url: str
) -> Tuple[Optional[int], str, str, str]:
    """Возвращает (HTTP-код, финальный URL, HTML, ошибка)."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    last_error = ""
    targets = [url]
    if url.startswith("https://"):
        targets.append("http://" + url[len("https://"):])
    for target in targets:
        try:
            async with session.get(
                target,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=12),
                allow_redirects=True,
                ssl=False,
            ) as resp:
                body = await resp.text(errors="ignore")
                return resp.status, str(resp.url), body, ""
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, UnicodeError) as exc:
            last_error = type(exc).__name__
    return None, url, "", last_error


async def audit_site(session: aiohttp.ClientSession, url: Optional[str]) -> SiteAudit:
    """Надёжно определяет состояние сайта проекта."""
    if not url or not url.strip():
        return SiteAudit(SITE_NONE, "У проекта нет сайта (указаны только соцсети/контракт)")

    clean_url = url.strip()
    if clean_url.startswith("//"):
        clean_url = "https:" + clean_url
    if "://" not in clean_url:
        clean_url = "https://" + clean_url

    low = clean_url.lower()
    for dom in PLACEHOLDER_DOMAINS:
        if dom in low:
            return SiteAudit(SITE_NONE, f"Вместо сайта стоит временная ссылка ({dom})", clean_url)

    host = _domain_from_url(clean_url)
    status, final_url, html_text, error = await _fetch_site_html(session, clean_url)

    if error:
        resolves = await _domain_resolves(host)
        if resolves is False:
            return SiteAudit(SITE_NONE, f"Домен {host} не существует (нет DNS) — сайта нет", clean_url, 90)
        return SiteAudit(
            SITE_UNKNOWN,
            f"Не удалось проверить сайт {host} ({error}); домен отвечает — сайт может существовать",
            clean_url,
            0,
        )

    if status in (401, 403, 407, 429):
        return SiteAudit(SITE_HAS, f"Сайт уже есть, но закрыт защитой/авторизацией (HTTP {status})", final_url)
    if status in (404, 410):
        return SiteAudit(SITE_NONE, f"Сайта нет — домен отдаёт HTTP {status}", final_url, 90)
    if status >= 500:
        return SiteAudit(SITE_BAD, f"Сайт есть, но сломан — отдаёт HTTP {status}", final_url)
    if status is None or status >= 400:
        return SiteAudit(SITE_UNKNOWN, f"Неоднозначный ответ домена (HTTP {status})", final_url, 0)

    soup = BeautifulSoup(html_text, "html.parser")
    title_text = soup.title.get_text(" ", strip=True) if soup.title else ""
    if COMING_SOON_REGEX.search(title_text):
        return SiteAudit(SITE_NONE, "На домене висит заглушка «Coming Soon»", final_url)

    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    visible_text = soup.get_text(" ", strip=True)
    text_low = visible_text.lower()

    if re.search(
        r"just a moment|checking your browser|cf-browser-verification|enable javascript and cookies",
        visible_text[:500],
        re.I,
    ):
        return SiteAudit(SITE_UNKNOWN, "Страница антибота — сайт есть, но содержимое скрыто", final_url, 0)

    if len(visible_text) < 500 and COMING_SOON_REGEX.search(visible_text):
        return SiteAudit(SITE_NONE, "На домене заглушка «в разработке»", final_url)
    if len(visible_text) < 800 and PARKED_SITE_REGEX.search(visible_text):
        return SiteAudit(SITE_NONE, "Домен продаётся/запаркован — сайта нет", final_url)
    if not visible_text and len(html_text) < 1200:
        return SiteAudit(SITE_NONE, "На домене пустая страница-заглушка", final_url)

    if OBVIOUS_BAD_SITE_REGEX.search(title_text) or OBVIOUS_BAD_SITE_REGEX.search(text_low[:2000]):
        return SiteAudit(SITE_BAD, "На домене дефолтная/недоделанная страница", final_url)

    html_low = html_text.lower()
    if any(marker in html_low for marker in WORKING_SITE_MARKERS):
        return SiteAudit(SITE_HAS, "Рабочий сайт уже есть", final_url)

    # Оценка «плохого» сайта: старый/пустой/без метаданных/без HTTPS.
    score = 0
    problems: List[str] = []
    if final_url.startswith("http://"):
        score += 1
        problems.append("нет HTTPS")
    if DEFAULT_SITE_TITLE_REGEX.search(title_text.strip()) or not title_text:
        score += 3
        problems.append("дефолтный/отсутствующий заголовок")
    if len(visible_text) < 120:
        score += 3
        problems.append("почти нет контента")
    elif len(visible_text) < 250:
        score += 1
        problems.append("мало контента")
    if not soup.find("meta", attrs={"name": "description"}) and not soup.find(
        "meta", attrs={"property": "og:description"}
    ):
        score += 1
        problems.append("нет мета-описания")
    if not soup.find("meta", attrs={"name": "viewport"}):
        score += 1
        problems.append("нет мобильной вёрстки (viewport)")
    if len(html_text) > 20000 and len(visible_text) < 200:
        score += 2
        problems.append("много кода при пустой странице")

    if score >= BAD_SITE_MIN_SCORE:
        return SiteAudit(SITE_BAD, "Плохой сайт: " + ", ".join(problems), final_url)
    return SiteAudit(SITE_HAS, "Рабочий сайт уже есть", final_url)


async def audit_website_need(
    session: aiohttp.ClientSession, url: Optional[str]
) -> Tuple[bool, str]:
    """Обратная совместимость: (нужен ли сайт, причина)."""
    res = await audit_site(session, url)
    return res.needs_site, res.reason


# =====================================================================
# ГЛУБОКАЯ ПРОВЕРКА СКРЫТЫХ САЙТОВ (X bio / Telegram bio / smart-домены)
# ----------------------------------------------------------------------
# Команды CTO / memecoin часто НЕ указывают сайт в DexScreener / GeckoTerminal
# (info.websites == []), а постят его только в био X, в био Telegram или на
# «левом» домене вроде <slug>.fun (реальный кейс: snailcat.fun для токена
# $scat, CA 5EpUkeRekk...). Поэтому после базового аудита мы дополнительно
# шарим био соцсетей и умно зондируем <slug>.<tld>, сверяя найденный сайт
# с контрактом / хэндлом / тикером проекта.
# =====================================================================

FXTWITTER_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; LeadFinder/1.0)"}

# TLD, наиболее вероятные для крипто-проектов (порядок = приоритет)
CRYPTO_TLDS = [
    "fun", "xyz", "io", "com", "org", "sol", "meme", "lol", "site", "app",
    "network", "finance", "gg", "vip", "cc", "me", "online", "live", "world", "tech",
]

# Суффиксы, которые отрезаем от имён токенов и хэндлов соцсетей
_HANDLE_SUFFIX_RE = re.compile(
    r"(?:_?sol|_?eth|_?base|_?ton|_?bsc|_?cto|_?coin|_?token|_?official|_?hq|"
    r"_?xyz|_?io|_?fun|_?dao|_?finance|_?ai|_?lol|_?meme|_?inu|_?cash|_?tech|"
    r"_?world|_?global|_?pro|_?app|_?site|_?hq)$"
)


def _clean_slug(token: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (token or "").lower())


def _extract_handles(socials: List[str]) -> List[str]:
    handles: List[str] = []
    for s in socials or []:
        for m in re.finditer(r"(?:x\.com|twitter\.com|t\.me)/([A-Za-z0-9_]{3,30})", s):
            handles.append(m.group(1))
    skip = {"share", "i", "status", "photo", "search", "share"}
    return [h for h in dict.fromkeys(handles) if h.lower() not in skip]


def build_candidate_slugs(name: str, symbol: str, handles: List[str]) -> List[str]:
    slugs = set()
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
    domains = [f"{sl}.{tld}" for sl in slugs for tld in CRYPTO_TLDS]

    ca_sub = (ca or "")[:12].lower()
    sym_l = (symbol or "").lower()
    handle_ls = [h.lower() for h in handles]
    # Только СПЕЦИФИЧНЫЕ маркеры крипто-проекта (парковочные страницы их не содержат)
    specific_markers = [
        "dexscreener", "pump.fun", "raydium", "uniswap", "solana", "ethereum",
        "presale", "airdrop", "contract", "bscscan", "etherscan", "solscan",
        "coingecko", "coinmarketcap", "metamask", "wallet",
    ]
    if sym_l:
        specific_markers.append("$" + sym_l)
    # Признаки парковочной / регистраторской страницы — такие НЕ считаем сайтом проекта
    parked_markers = (
        "buy this domain", "domain is for sale", "domain for sale", "parked",
        "sedoparking", "sedo.com", "godaddy", "aftermarket", "dan.com",
        "undeveloped.com", "namecheap", "domain parking", "registrar",
        "this domain has been registered", "buy this web address",
    )

    async def probe(dom: str) -> Optional[str]:
        # Быстрый DNS-чек — не тратим время на несуществующие домены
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
        if any(p in body for p in parked_markers):
            return None
        # Подтверждаем, что это ИМЕННО сайт этого проекта, а не случайный:
        if ca_sub and ca_sub in body:
            return f"https://{dom}"
        if any(h and h in body for h in handle_ls):
            return f"https://{dom}"
        if sym_l and len(sym_l) >= 3 and sym_l in body and any(mk in body for mk in specific_markers):
            return f"https://{dom}"
        if len(body) > 3000 and any(mk in body for mk in specific_markers):
            return f"https://{dom}"
        return None

    results = await asyncio.gather(*(probe(d) for d in domains))
    for res in results:
        if res:
            return res
    return None


async def discover_hidden_website(
    session: aiohttp.ClientSession, cand: dict
) -> Tuple[bool, str, str, str]:
    """Ищет сайт в био соцсетей и по «левым» доменам.

    Возвращает (есть_хороший_сайт, статус, причина, url). Статус может быть
    has_site / bad_site / unknown — это позволяет не путать сломанный сайт
    с отсутствующим и не отправлять непроверенные лиды.
    """
    socials = cand.get("socials", []) or []
    handles = _extract_handles(socials)[:3]
    ca = cand.get("ca", "")
    symbol = cand.get("symbol", "")
    name = cand.get("name", "")

    # 1) Био X (fxtwitter) + 2) био Telegram — параллельно
    bios = await asyncio.gather(
        *([_fxtwitter_site(session, h) for h in handles]
          + [_tme_site(session, h) for h in handles]),
        return_exceptions=True,
    )
    bad_site: Optional[SiteAudit] = None
    unknown_url = ""
    for site in bios:
        if not site or isinstance(site, BaseException):
            continue
        if any(d in str(site).lower() for d in PLACEHOLDER_DOMAINS):
            continue
        res = await audit_site(session, str(site))
        if res.status == SITE_HAS:
            return True, SITE_HAS, f"У проекта уже есть сайт (найден в био соцсетей): {site}", str(site)
        if res.status == SITE_BAD and bad_site is None:
            bad_site = res
        if res.status == SITE_UNKNOWN:
            unknown_url = str(site)

    # 3) Умное зондирование доменов <slug>.<tld>
    slugs = build_candidate_slugs(name, symbol, handles)
    found = await _probe_domains(session, slugs, ca, symbol, handles)
    if found:
        return True, SITE_HAS, f"У проекта уже есть сайт (найден по соцсетям/контракту): {found}", found

    if bad_site:
        return False, SITE_BAD, f"У проекта есть плохой сайт: {bad_site.reason}", bad_site.url
    if unknown_url:
        return False, SITE_UNKNOWN, f"Сайт в био не удалось проверить: {unknown_url}", unknown_url
    return False, "", "", ""


# =====================================================================
# ПАМЯТЬ ПРОСМОТРЕННЫХ ЛИДОВ (SQLite)
# =====================================================================

class SeenStore:
    def __init__(self, db_path: Path):
        self.conn = sqlite3.connect(str(db_path))
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS seen (uid TEXT PRIMARY KEY, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        self.conn.commit()

    def is_seen(self, uid: str) -> bool:
        cur = self.conn.execute("SELECT 1 FROM seen WHERE uid = ?", (uid,))
        return cur.fetchone() is not None

    def mark_seen(self, uid: str) -> None:
        self.conn.execute("INSERT OR IGNORE INTO seen (uid) VALUES (?)", (uid,))
        self.conn.commit()

    def reset(self) -> None:
        self.conn.execute("DELETE FROM seen")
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


def describe_fit(percent: int) -> str:
    # Пользователь просил писать строго «Насколько это подходит 95%» —
    # без лишних слов в скобках.
    return f"{percent}%"


GENERIC_BADGES = {"🌐 НУЖЕН САЙТ", "🔥 БЕЗ САЙТА"}


def _concrete_reasons(lead: LeadItem) -> str:
    """Конкретные причины, ПОЧЕМУ лид подошёл (а не просто «подходит X%»)."""
    reasons = [b for b in (lead.badges or []) if b not in GENERIC_BADGES]
    if reasons:
        return " · ".join(reasons)
    badges_str = " ".join(lead.badges or [])
    if "CRYPTO" in badges_str:
        return "крипто-проект без сайта"
    return "сайт / лендинг"


def format_telegram_html(lead: LeadItem) -> str:
    badges_str = " · ".join(lead.badges) if lead.badges else "🌐 НУЖЕН САЙТ"
    fit_str = describe_fit(lead.fit_percent)
    reasons = _concrete_reasons(lead)

    header_lines = [
        f"<b>{html.escape(badges_str)}</b>",
        f"🎯 <b>Насколько это конкретно подходит:</b> {html.escape(fit_str)} — {html.escape(reasons)}",
        f"📡 <b>Источник:</b> {html.escape(lead.source)}",
    ]

    # Показываем заголовок только если он отдельный и не дублирует начало текста
    title_clean = lead.title.strip()
    body_clean = lead.body.strip()
    if title_clean and not body_clean.lower().startswith(title_clean.lower()[:40]):
        header_lines.append(f"\n📌 <b>{html.escape(smart_trim(title_clean, 240))}</b>")

    # Без громоздкого ИИ-промпта у нас свободно ~3300 символов — помещается ВЕСЬ пост целиком!
    full_body = smart_trim(body_clean, 3200) if body_clean else ""

    parts = ["\n".join(header_lines)]
    if full_body:
        parts.append(html.escape(full_body))

    footer = (
        f"💼 <b>Оффер:</b> {html.escape(LEAD_OFFER)}\n"
        f"👤 <b>Контакт:</b> {html.escape(smart_trim(lead.contact, 300))}\n"
        f"🔗 <a href=\"{html.escape(lead.url, quote=True)}\">Открыть оригинал</a>"
    )
    parts.append(footer)

    return "\n\n".join(parts)


async def send_telegram_alert(
    session: aiohttp.ClientSession, lead: LeadItem, dry_run: bool = False
) -> bool:
    """Возвращает True, только если заявка реально доставлена."""
    if dry_run or not BOT_TOKEN or not OWNER_CHAT_ID:
        print("\n" + "=" * 74)
        print(f"[Lead Finder] {' · '.join(lead.badges)}")
        print(f"Насколько это конкретно подходит : {describe_fit(lead.fit_percent)} — {_concrete_reasons(lead)}")
        print(f"Источник           : {lead.source}")
        if lead.title:
            print(f"Заголовок          : {smart_trim(lead.title, 200)}")
        print(f"Текст              : {smart_trim(lead.body, 400)}")
        print(f"Контакт            : {lead.contact}")
        print(f"Ссылка             : {lead.url}")
        print("=" * 74)
        return True

    api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": OWNER_CHAT_ID,
        "text": format_telegram_html(lead),
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    for attempt in range(3):
        try:
            async with session.post(api_url, json=payload, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status == 200:
                    return True
                if resp.status == 429:
                    retry_after = str(resp.headers.get("Retry-After", "3"))
                    delay = float(retry_after) if retry_after.isdigit() else 3.0
                    await asyncio.sleep(min(delay, 10) * (attempt + 1))
                    continue
                err = await resp.text()
                log.warning("Ошибка отправки в Telegram (%s): %s", resp.status, err[:200])
                return False
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
            log.warning("Сбой отправки в Telegram (попытка %d): %s", attempt + 1, exc)
            await asyncio.sleep(2 * (attempt + 1))
    return False


# =====================================================================
# ПОТОК 1: REDDIT (20 САБРЕДДИТОВ + ПОИСК, РАБОТАЕТ В РФ)
# =====================================================================

async def fetch_reddit_arcticshift(session: aiohttp.ClientSession) -> Tuple[int, List[LeadItem]]:
    """Посты + (опционально) комментарии Arctic Shift через бесплатный API."""
    sem = asyncio.Semaphore(4)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0"}
    cutoff_ts = (datetime.now(timezone.utc) - timedelta(days=MAX_POST_AGE_DAYS)).timestamp()
    after_ts = int(cutoff_ts)
    api = "https://arctic-shift.photon-reddit.com/api"

    post_urls: List[str] = [
        f"{api}/posts/search?subreddit={urllib.parse.quote(sub)}&after={after_ts}&limit=100&sort=desc"
        for sub in REDDIT_SUBREDDITS
    ]
    # Доп. поиск по высокодоходным парам (сабреддит, ключевое слово) — ловит
    # заявки, утонувшие в общей ленте. По документации Arctic Shift для постов
    # ключевое слово передаётся параметром `query`, а для комментариев — `body`.
    keyword_queries = [
        ("forhire", "website"), ("forhire", "landing"), ("forhire", "framer"),
        ("forhire", "web design"), ("DesignJobs", "website"), ("DesignJobs", "landing"),
        ("DesignJobs", "framer"), ("HireADesigner", "website"),
        ("HireADesigner", "landing"), ("slavelabour", "website"),
        ("freelance_forhire", "website"), ("freelance", "website"),
        ("freelance", "landing"), ("framer", "website"), ("web_design", "website"),
        ("webdev", "landing"), ("solana", "website"), ("CryptoCurrency", "website"),
        ("Web3", "website"), ("startups", "landing"), ("Entrepreneur", "website"),
        ("smallbusiness", "website"), ("ecommerce", "website"),
        ("Shopify", "website"), ("marketing", "landing"), ("SaaS", "landing page"),
        ("webdesign", "redesign"), ("smallbusinessowner", "website"),
        ("indiehackers", "landing"), ("SideProject", "website"),
    ]
    for sub, kw in keyword_queries:
        post_urls.append(
            f"{api}/posts/search?subreddit={urllib.parse.quote(sub)}&after={after_ts}"
            f"&query={urllib.parse.quote(kw)}&limit=100&sort=desc"
        )

    async def get_json(u: str) -> List[dict]:
        async with sem:
            for attempt in range(4):
                try:
                    async with session.get(
                        u, headers=headers, timeout=aiohttp.ClientTimeout(total=20)
                    ) as resp:
                        if resp.status == 200:
                            data = await resp.json(content_type=None)
                            return data.get("data") or []
                        if resp.status in (429, 422, 500, 502, 503, 504):
                            retry_after = resp.headers.get("Retry-After", "")
                            delay = float(retry_after) if retry_after.isdigit() else 2.0 * (attempt + 1)
                            await asyncio.sleep(min(delay, 8))
                            continue
                        return []
                except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                    await asyncio.sleep(1.5 * (attempt + 1))
            return []

    scanned = 0
    leads: List[LeadItem] = []
    seen_ids: Set[str] = set()

    batches = await asyncio.gather(*(get_json(u) for u in post_urls))
    for batch in batches:
        for post in batch:
            pid = str(post.get("id") or "")
            if not pid or pid in seen_ids:
                continue
            seen_ids.add(pid)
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
            if re.search(r"for\s*hire|offer|selling|showcase|promo", flair, re.I):
                continue

            full_title = f"[{flair}] {title}".strip() if flair else title
            is_match, fit, badges = evaluate_website_lead(
                selftext, title=full_title, is_english_source=True
            )
            if not is_match:
                continue

            permalink = str(post.get("permalink") or f"/r/{subreddit}/comments/{pid}/")
            leads.append(
                LeadItem(
                    uid=f"reddit:{pid}",
                    source=f"Reddit (r/{subreddit})",
                    title=title,
                    body=selftext,
                    url=f"https://www.reddit.com{permalink}",
                    contact=f"u/{author} — Личка: https://www.reddit.com/message/compose/?to={author}",
                    badges=badges,
                    fit_percent=fit,
                )
            )

    # ---- Заказы в комментариях: "I need a website…", "anyone build a landing?" ----
    if ENABLE_REDDIT_COMMENTS:
        comment_pairs = [
            (sub, kw)
            for sub in ("forhire", "DesignJobs", "web_design", "webdev", "freelance",
                        "smallbusiness", "startups", "Entrepreneur", "SaaS", "Web3", "solana")
            for kw in ("website", "landing page", "need a site")
        ]
        comment_urls = [
            f"{api}/comments/search?subreddit={urllib.parse.quote(sub)}&after={after_ts}"
            f"&body={urllib.parse.quote(kw)}&limit=100&sort=desc"
            for sub, kw in comment_pairs
        ]
        for batch in await asyncio.gather(*(get_json(u) for u in comment_urls)):
            for comment in batch:
                cid = str(comment.get("id") or "")
                if not cid or cid in seen_ids:
                    continue
                seen_ids.add(cid)
                scanned += 1
                created_utc = float(comment.get("created_utc") or 0)
                if created_utc and created_utc < cutoff_ts:
                    continue
                body = str(comment.get("body") or "").strip()
                author = str(comment.get("author") or "").strip()
                if not body or not author or author in ("[deleted]", "AutoModerator"):
                    continue
                if body in ("[removed]", "[deleted]") or body.startswith(">"):
                    continue
                subreddit = str(comment.get("subreddit") or "reddit")
                is_match, fit, badges = evaluate_website_lead(
                    body, is_english_source=True
                )
                if not is_match:
                    continue
                permalink = str(comment.get("permalink") or f"/r/{subreddit}/comments/{cid}/")
                leads.append(
                    LeadItem(
                        uid=f"reddit_comment:{cid}",
                        source=f"Reddit комментарий (r/{subreddit})",
                        title="",
                        body=body,
                        url=f"https://www.reddit.com{permalink}",
                        contact=f"u/{author} — Личка: https://www.reddit.com/message/compose/?to={author}",
                        badges=badges,
                        fit_percent=fit,
                    )
                )

    return scanned, leads


# =====================================================================
# ПОТОК 2: КРИПТО-ПРОЕКТЫ БЕЗ САЙТА (DEXSCREENER + GECKOTERMINAL + DEFILLAMA)
# =====================================================================

async def fetch_crypto_projects_without_website(session: aiohttp.ClientSession) -> Tuple[int, List[LeadItem]]:
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0"}
    candidates: Dict[str, dict] = {}
    scanned_total = 0

    dex_urls = [
        "https://api.dexscreener.com/token-profiles/latest/v1",
        "https://api.dexscreener.com/token-boosts/latest/v1",
        "https://api.dexscreener.com/token-boosts/top/v1",
    ]
    dex_resps = await asyncio.gather(*(session.get(u, headers=headers, timeout=12) for u in dex_urls), return_exceptions=True)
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
    seen_dex_tokens: Set[str] = set()
    for it in raw_dex_items:
        chain = str(it.get("chainId") or "")
        addr = str(it.get("tokenAddress") or "")
        if chain and addr and f"{chain}:{addr}" not in seen_dex_tokens:
            seen_dex_tokens.add(f"{chain}:{addr}")
            by_chain.setdefault(chain, []).append(addr)

    scanned_total += len(seen_dex_tokens)

    for chain, addrs in by_chain.items():
        for i in range(0, len(addrs), 25):
            chunk = ",".join(addrs[i : i + 25])
            try:
                async with session.get(f"https://api.dexscreener.com/tokens/v1/{chain}/{chunk}", headers=headers, timeout=12) as tr:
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
                if liq_usd < MIN_DEX_LIQUIDITY_USD:
                    continue

                info = pair.get("info") or {}
                websites = [w.get("url") for w in (info.get("websites") or []) if w.get("url")]
                socials = []
                for soc in (info.get("socials") or []):
                    surl = str(soc.get("url") or "").strip()
                    if surl and "/status/" not in surl and "/photo/" not in surl:
                        socials.append(surl)

                if not socials:
                    continue

                candidates[key] = {
                    "uid": key,
                    "source": f"DexScreener ({chain.upper()})",
                    "name": f"{base.get('name', 'Token')} (${base.get('symbol', '')})",
                    "website": websites[0] if websites else "",
                    "socials": socials,
                    "url": pair.get("url") or f"https://dexscreener.com/{chain}/{taddr}",
                    "ca": taddr,
                    "symbol": str(base.get("symbol", "") or ""),
                    "metrics": f"Ликвидность пула: ${liq_usd:,.0f} | Капитализация: ${mcap:,.0f}.\nКоманда уже оплатила маркетинг на DexScreener криптой, но полноценного сайта у них нет.",
                }

    try:
        async with session.get(
            "https://api.geckoterminal.com/api/v2/tokens/info_recently_updated",
            headers={**headers, "Accept": "application/json"},
            timeout=12,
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
                    if not g_socials:
                        continue
                    if not g_webs or any(d in g_webs[0].lower() for d in PLACEHOLDER_DOMAINS):
                        gid = str(git.get("id") or attr.get("address") or attr.get("symbol"))
                        candidates[f"gecko:{gid}"] = {
                            "uid": f"gecko:{gid}",
                            "source": "GeckoTerminal",
                            "name": f"{attr.get('name', '')} (${attr.get('symbol', '')})",
                            "website": g_webs[0] if g_webs else "",
                            "socials": g_socials,
                            "url": "https://www.geckoterminal.com/",
                            "ca": str(git.get("id") or ""),
                            "symbol": str(attr.get("symbol", "") or ""),
                            "metrics": "Проект недавно обновил соцсети в трекере, но своего сайта до сих пор нет.",
                        }
    except Exception:
        pass

    try:
        async with session.get("https://api.llama.fi/protocols", headers=headers, timeout=15) as lr:
            if lr.status == 200:
                protos = await lr.json()
                standalone = [p for p in protos if p.get("listedAt") and not p.get("parentProtocol")]
                newest_dl = sorted(standalone, key=lambda x: x["listedAt"], reverse=True)[:120]
                scanned_total += len(newest_dl)
                for p in newest_dl:
                    tw = str(p.get("twitter") or "").strip().lstrip("@")
                    if not tw:
                        continue
                    slug = str(p.get("slug") or p.get("name") or "").lower().replace(" ", "-")
                    tvl = float(p.get("tvl") or 0)
                    if MAX_DEFILLAMA_TVL_USD is not None and tvl > MAX_DEFILLAMA_TVL_USD:
                        continue  # Include the cap only if the user enabled it in .env
                    cat = str(p.get("category") or "Web3")
                    candidates[f"defillama:{slug}"] = {
                        "uid": f"defillama:{slug}",
                        "source": f"DefiLlama ({cat})",
                        "name": str(p.get("name") or ""),
                        "website": str(p.get("url") or "").strip(),
                        "socials": [f"https://x.com/{tw}"],
                        "url": f"https://defillama.com/protocol/{slug}",
                        "ca": "",
                        "symbol": "",
                        "metrics": f"Свежий Web3/DeFi протокол (категория: {cat}), TVL на смарт-контрактах: ${tvl:,.0f}.",
                    }
    except Exception:
        pass

    sem = asyncio.Semaphore(10)

    async def verify_candidate(cand: dict) -> Optional[LeadItem]:
        async with sem:
            primary = await audit_site(session, cand["website"])
            if primary.status == SITE_HAS:
                return None
            # Сайт, который не удалось проверить, больше НЕ считается отсутствующим.
            if primary.status == SITE_UNKNOWN and not ALLOW_UNVERIFIED_NO_SITE:
                return None

            # ГЛУБОКАЯ проверка: сайт мог быть спрятан в био X / TG или на
            # «левом» домене вроде <slug>.fun (пример: snailcat.fun для $scat).
            has_site, hidden_status, hidden_reason, hidden_url = await discover_hidden_website(session, cand)
            if has_site:
                return None
            if hidden_status == SITE_UNKNOWN and not ALLOW_UNVERIFIED_NO_SITE:
                return None

            is_bad = primary.status == SITE_BAD or hidden_status == SITE_BAD
            if is_bad:
                reason = hidden_reason if hidden_status == SITE_BAD else primary.reason
                site_url = hidden_url or primary.url
                badges = ["🛠 ПЛОХОЙ САЙТ", "💎 CRYPTO/USDT"]
                fit = 78
                site_line = f"Сайт: {site_url}.\n" if site_url else ""
            else:
                reason = primary.reason or "У проекта нет сайта"
                badges = ["🔥 БЕЗ САЙТА", "💎 CRYPTO/USDT"]
                fit = 95
                site_line = ""

            return LeadItem(
                uid=cand["uid"],
                source=cand["source"],
                title=cand["name"],
                body=f"Проблема с сайтом: {reason}.\n{site_line}{cand['metrics']}",
                url=cand["url"],
                contact=" | ".join(cand["socials"][:3]),
                badges=badges,
                fit_percent=fit,
            )

    audited = await asyncio.gather(*(verify_candidate(c) for c in candidates.values()))
    valid_leads = [item for item in audited if item is not None]
    return scanned_total, valid_leads


# =====================================================================
# ПОТОК 3: ФРИЛАНС-КАНАЛЫ TELEGRAM + СЕРВЕРНЫЙ ПОИСК (БЕЗ АККАУНТА)
# =====================================================================

# Состояние ротации каналов/поисковых запросов Telegram (между циклами).
TG_CHANNEL_CURSOR = 0
TG_TERM_CURSOR = 0
TG_CHANNEL_FAILS: Dict[str, int] = {}


def _split_digest_blocks(full_text: str) -> List[str]:
    parts = re.split(r"(?=(?:^|\s)\d{1,2}\.\s+#)", full_text)
    if len(parts) >= 3:
        return [p.strip() for p in parts if len(p.strip()) > 25]
    return [full_text]


async def fetch_public_tg_channels(session: aiohttp.ClientSession) -> Tuple[int, List[LeadItem]]:
    sem = asyncio.Semaphore(6)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0"}
    cutoff_dt = datetime.now(timezone.utc) - timedelta(days=MAX_POST_AGE_DAYS)

    # Раньше за один проход делалось 60 каналов × 6 запросов = 360 запросов
    # к t.me. Telegram отвечал 429/капчой, и большая часть постов просто не
    # подгружалась. Теперь за проход берём TG_CHANNELS_PER_POLL каналов,
    # остальные — по кругу в следующих циклах, поисковый термин ротируется.
    global TG_CHANNEL_CURSOR, TG_TERM_CURSOR
    active = [c for c in TG_PUBLIC_CHANNELS if TG_CHANNEL_FAILS.get(c, 0) < 6] or list(TG_PUBLIC_CHANNELS)
    start = TG_CHANNEL_CURSOR % len(active)
    batch_size = min(TG_CHANNELS_PER_POLL, len(active))
    selected = [active[(start + k) % len(active)] for k in range(batch_size)]
    TG_CHANNEL_CURSOR = (start + batch_size) % len(active)
    term = TG_SEARCH_TERMS[TG_TERM_CURSOR % len(TG_SEARCH_TERMS)]
    TG_TERM_CURSOR += 1

    tasks_urls: List[Tuple[str, str]] = []
    for ch in selected:
        tasks_urls.append((ch, f"https://t.me/s/{ch}"))
        tasks_urls.append(
            (ch, f"https://t.me/s/{ch}?q={urllib.parse.quote(term)}")
        )

    async def fetch_page(ch: str, url: str) -> Tuple[str, str]:
        async with sem:
            for attempt in range(2):
                try:
                    async with session.get(
                        url, headers=headers, timeout=aiohttp.ClientTimeout(total=15)
                    ) as resp:
                        if resp.status == 200:
                            return ch, await resp.text(errors="ignore")
                        if resp.status in (429, 503):
                            await asyncio.sleep(1.5 * (attempt + 1))
                            continue
                        return ch, ""
                except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
                    await asyncio.sleep(1.0 * (attempt + 1))
            return ch, ""

    pages = await asyncio.gather(*(fetch_page(ch, u) for ch, u in tasks_urls))
    channel_hits: Dict[str, bool] = {ch: False for ch in selected}
    seen_posts: Set[str] = set()
    scanned = 0
    leads: List[LeadItem] = []

    for ch, page_html in pages:
        if page_html:
            channel_hits[ch] = True
        else:
            continue
        soup = BeautifulSoup(page_html, "html.parser")
        for msg_div in soup.select(".tgme_widget_message"):
            post_slug = msg_div.get("data-post", "")
            if not post_slug or post_slug in seen_posts:
                continue
            seen_posts.add(post_slug)

            time_el = msg_div.select_one("time")
            if time_el and time_el.get("datetime"):
                try:
                    dt = datetime.fromisoformat(time_el["datetime"])
                    if dt < cutoff_dt:
                        continue
                except ValueError:
                    pass

            txt_el = msg_div.select_one(".tgme_widget_message_text")
            if not txt_el:
                continue

            scanned += 1
            all_hrefs = [a["href"] for a in txt_el.find_all("a", href=True) if a["href"].startswith("http")]

            for br in txt_el.find_all("br"):
                br.replace_with("\n")
            raw_text = txt_el.get_text(" ", strip=True)
            # Сохраняем абзацы, но не рвём строчки на каждом эмодзи/ссылке, и срезаем рекламный подвал каналов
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
                # Для одиночного поста проверяем также все вшитые ссылки (чтобы поймать скрытые ссылки на hh.ru!)
                urls_for_check = " ".join(all_hrefs) if len(blocks) == 1 else block
                is_match, fit, badges = evaluate_website_lead(block, extra_urls_str=urls_for_check)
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

                # У ТГ-поста нет отдельного заголовка — передаём title="", чтобы не дублировать первую фразу дважды!
                leads.append(
                    LeadItem(
                        uid=sub_uid,
                        source=f"Telegram (@{ch})",
                        title="",
                        body=clean_block,
                        url=post_url,
                        contact=contact_str,
                        badges=badges,
                        fit_percent=fit,
                    )
                )

    for ch in selected:
        if channel_hits.get(ch):
            TG_CHANNEL_FAILS[ch] = 0
        else:
            TG_CHANNEL_FAILS[ch] = TG_CHANNEL_FAILS.get(ch, 0) + 1

    return scanned, leads


# =====================================================================
# ПОТОК 4: КРИПТО-ФРИЛАНС БИРЖИ (LaborX USDT + Superteam Earn USDC)
# =====================================================================

async def fetch_web3_freelance_boards(session: aiohttp.ClientSession) -> Tuple[int, List[LeadItem]]:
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
        # Таймаут строго на КАЖДЫЙ запрос+чтение, а не на весь gather —
        # иначе медленный/тяжёлый ответ LaborX рвал бота по TimeoutError.
        try:
            async with session.get(
                u, headers=headers, timeout=aiohttp.ClientTimeout(total=25)
            ) as r:
                if r.status != 200:
                    return None
                return await r.text(errors="ignore")
        except Exception:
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
            if re.search(r"\b202[1-5]\b", card_text) and "2026" not in card_text:
                continue

            is_match, fit, badges = evaluate_website_lead(
                card_text, title=title, is_english_source=True, force_buyer=True
            )
            if not is_match:
                continue
            if "💎 CRYPTO/WEB3" not in badges:
                badges.insert(0, "💎 ОПЛАТА В КРИПТЕ")
            full_url = f"https://laborx.com{href}"
            leads.append(
                LeadItem(
                    uid=f"laborx:{href}",
                    source="LaborX (Crypto Freelance)",
                    title=title,
                    body=card_text,
                    url=full_url,
                    contact=full_url,
                    badges=badges,
                    fit_percent=min(fit + 10, 99),
                )
            )

    try:
        async with session.get("https://earn.superteam.fun/api/listings/", headers=headers, timeout=12) as sr:
            if sr.status == 200:
                st_items = await sr.json()
                scanned += len(st_items)
                for it in st_items:
                    title = str(it.get("title") or "").strip()
                    slug = str(it.get("slug") or "").strip()
                    reward = it.get("rewardAmount")
                    token = it.get("token", "USDC")
                    ltype = it.get("type", "bounty")
                    if not re.search(r"\b(?:website|landing|framer|web\s+design|site\s+redesign)\b", title.lower()):
                        continue
                    url = f"https://earn.superteam.fun/listings/{ltype}/{slug}/"
                    leads.append(
                        LeadItem(
                            uid=f"superteam:{slug}",
                            source="Superteam Earn (Solana USDC)",
                            title=f"{title} ({reward} {token})",
                            body=f"Открытый Web3-заказ/баунти на дизайн сайта без созвонов. Вознаграждение: {reward} {token}.",
                            url=url,
                            contact=url,
                            badges=["💎 SOLANA/USDC", "🌐 НУЖЕН САЙТ"],
                            fit_percent=94,
                        )
                    )
    except Exception:
        pass

    return scanned, leads


# =====================================================================
# РАБОЧИЕ ЦИКЛЫ LEAD FINDER
# =====================================================================

async def dispatch_leads(
    session: aiohttp.ClientSession,
    store: SeenStore,
    label: str,
    scanned: int,
    matched_leads: List[LeadItem],
    elapsed: float,
) -> None:
    new_count = 0
    already = 0
    failed = 0
    for lead in matched_leads:
        if store.is_seen(lead.uid):
            already += 1
            continue
        # Помечаем просмотренным ТОЛЬКО после успешной отправки — иначе
        # заявка терялась навсегда при любом сбое Telegram.
        ok = await send_telegram_alert(session, lead)
        if ok:
            store.mark_seen(lead.uid)
            new_count += 1
            await asyncio.sleep(0.4)
        else:
            failed += 1

    notes = []
    if already:
        notes.append(f"ранее уже присылал: {already}")
    if failed:
        notes.append(f"НЕ доставлено, повторим в следующем цикле: {failed}")
    extra = f" ({'; '.join(notes)})" if notes else ""
    log.info(
        "%s: проверено %d шт. за %.1f сек -> подошло: %d | НОВЫХ отправлено: %d%s",
        label,
        scanned,
        elapsed,
        len(matched_leads),
        new_count,
        extra,
    )


async def poll_reddit_loop(session: aiohttp.ClientSession, store: SeenStore) -> None:
    while True:
        t0 = time.perf_counter()
        sc, ld = await fetch_reddit_arcticshift(session)
        await dispatch_leads(session, store, f"Reddit ({len(REDDIT_SUBREDDITS)} сабреддитов)", sc, ld, time.perf_counter() - t0)
        await asyncio.sleep(REDDIT_POLL_SECONDS)


async def poll_no_website_loop(session: aiohttp.ClientSession, store: SeenStore) -> None:
    while True:
        t0 = time.perf_counter()
        sc, ld = await fetch_crypto_projects_without_website(session)
        await dispatch_leads(session, store, "Крипто-проекты БЕЗ сайта (DEX/Llama/Gecko)", sc, ld, time.perf_counter() - t0)
        await asyncio.sleep(NO_WEBSITE_POLL_SECONDS)


async def poll_tg_loop(session: aiohttp.ClientSession, store: SeenStore) -> None:
    while True:
        t0 = time.perf_counter()
        sc, ld = await fetch_public_tg_channels(session)
        await dispatch_leads(session, store, f"Фриланс-ТГ ({len(TG_PUBLIC_CHANNELS)} каналов + поиск)", sc, ld, time.perf_counter() - t0)
        await asyncio.sleep(TG_WEB_POLL_SECONDS)


async def poll_boards_loop(session: aiohttp.ClientSession, store: SeenStore) -> None:
    while True:
        t0 = time.perf_counter()
        sc, ld = await fetch_web3_freelance_boards(session)
        await dispatch_leads(session, store, "Крипто-биржи (LaborX + Superteam)", sc, ld, time.perf_counter() - t0)
        await asyncio.sleep(WEB3_BOARDS_POLL_SECONDS)


async def run_self_test() -> None:
    print("Запускаю проверку Lead Finder...\n")
    async with aiohttp.ClientSession() as session:
        (rd_sc, rd_l), (nw_sc, nw_l), (tg_sc, tg_l), (wb_sc, wb_l) = await asyncio.gather(
            fetch_reddit_arcticshift(session),
            fetch_crypto_projects_without_website(session),
            fetch_public_tg_channels(session),
            fetch_web3_freelance_boards(session),
        )
        print(f"Проверено всего: {rd_sc + nw_sc + tg_sc + wb_sc} | Найдено подходящих: {len(rd_l) + len(nw_l) + len(tg_l) + len(wb_l)}")
        for name, sc, ld in (
            ("Reddit (посты+комментарии)", rd_sc, rd_l),
            ("Крипто без/с плохим сайтом", nw_sc, nw_l),
            ("Telegram", tg_sc, tg_l),
            ("Web3-биржи", wb_sc, wb_l),
        ):
            print(f"  {name:<32} проверено {sc:>5} | подошло {len(ld):>3}")
        for item in (nw_l[:2] + tg_l[:2] + rd_l[:1]):
            print("\n--- ПРИМЕР КАРТОЧКИ В TELEGRAM ---")
            print(BeautifulSoup(format_telegram_html(item), "html.parser").get_text())


async def main() -> None:
    if os.name == "nt":
        os.system("title Lead Finder")

    parser = argparse.ArgumentParser(description="Lead Finder — поиск клиентов на веб-сайты")
    parser.add_argument("--test", action="store_true", help="Тестовый прогон в консоль")
    parser.add_argument("--reset", action="store_true", help="Очистить seen_leads.db и прислать актуальные заявки в новом виде")
    args = parser.parse_args()

    if args.test:
        await run_self_test()
        return

    store = SeenStore(DB_PATH)
    if args.reset:
        store.reset()
        log.info("Lead Finder: память очищена! Отправляю актуальные заявки в новом чистом оформлении.")

    if not BOT_TOKEN or not OWNER_CHAT_ID:
        log.warning("Lead Finder: в .env не заполнены BOT_TOKEN / OWNER_CHAT_ID — вывод идёт в консоль!")
    else:
        log.info("Lead Finder запущен! Уведомления активны (Telegram ID: %s).", OWNER_CHAT_ID)

    async with aiohttp.ClientSession() as session:
        tasks = []
        if ENABLE_REDDIT:
            tasks.append(asyncio.create_task(poll_reddit_loop(session, store)))
        if ENABLE_NO_WEBSITE_HUNTER:
            tasks.append(asyncio.create_task(poll_no_website_loop(session, store)))
        if ENABLE_TG_WEB:
            tasks.append(asyncio.create_task(poll_tg_loop(session, store)))
        if ENABLE_WEB3_BOARDS:
            tasks.append(asyncio.create_task(poll_boards_loop(session, store)))
        await asyncio.gather(*tasks)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
