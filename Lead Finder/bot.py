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
import hashlib
import json
from collections import Counter
import logging
import os
import re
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
from link_inspector import inspect_links, URL_RE, belongs, HUBS
from urllib.parse import urljoin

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
            for c in _raw_tg.split(",")
            if c.strip() and c.strip().lstrip("@").lower() not in BANNED_HR_CHANNELS
        ]
    )
)
TG_WEB_POLL_SECONDS = max(60, int(os.getenv("TG_WEB_POLL_SECONDS", "60")))

ENABLE_REDDIT = os.getenv("ENABLE_REDDIT", "true").lower() == "true"
_raw_subs = os.getenv("REDDIT_SUBREDDITS", DEFAULT_SUBREDDITS)
REDDIT_SUBREDDITS = list(
    dict.fromkeys(
        [
            s.strip()
            for s in _raw_subs.split(",")
            if s.strip() and s.strip().lower() != "ethdev"
        ]
    )
)
REDDIT_POLL_SECONDS = max(60, int(os.getenv("REDDIT_POLL_SECONDS", "60")))

ENABLE_NO_WEBSITE_HUNTER = os.getenv("ENABLE_NO_WEBSITE_HUNTER", "true").lower() == "true"
NO_WEBSITE_POLL_SECONDS = int(os.getenv("NO_WEBSITE_POLL_SECONDS", "600"))

ENABLE_WEB3_BOARDS = os.getenv("ENABLE_WEB3_BOARDS", "true").lower() == "true"
WEB3_BOARDS_POLL_SECONDS = max(60, int(os.getenv("WEB3_BOARDS_POLL_SECONDS", "60")))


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
    r"ищут\s+[\s\w,.'«”—-]{0,60}специалиста|ищем\s+[\s\w,.'«”—-]{0,60}специалиста",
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
    r"оставьте\s+отзыв|оставь\s+отзыв|отзыв\w*\s+о\s+(?:сайт|лендинг|студии)|обзор\s+(?:на\s+)?(?:сайт|лендинг|сервис)|ревью\b|review\b",
    # розыгрыши / конкурсы / промо
    r"розыгрыш|конкурс\b|бесплатн\w+\s+(?:курс|доступ|подписк|участи)|промокод|зарегистрируйся\s+и\s+получи",
    # сами нанимают (не заказывают сайт)
    r"ищ\w+\s+(?:исполнител|подрядчик|фрилансер|специалист|дизайнер|разработчик)\s+(?:на\s+)?(?:проект|работ|сотрудничеств|в\s+команду)",
    r"мы\s+ищем\s+(?:в\s+команду|исполнител|подрядчик|специалист|дизайнер|разработчик)",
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
    context: str = ""


# Требуем именно подтверждения способа оплаты, а не просто тематики Web3.
PAYMENT_CONTEXT = r"(?:pay(?:ment|ing|s|able)?|paid|compensation|reward|budget|оплат\w*|плат[её]ж\w*|плачу|заплачу|вознагражден\w*|бюджет|расч[её]т\w*)"
COIN = r"(?:usdt|usdc|btc|bitcoin|eth|ethereum|sol|solana|crypto(?:currency)?|крипт\w*|биткоин\w*)"
CRYPTO_PAYMENT = re.compile(
    rf"(?:{PAYMENT_CONTEXT}\s*(?:[:—-]\s*)?(?:(?:is|will\s+be)\s+)?(?:in|with|via|by|в|в\s+виде)\s+(?:crypto(?:currency)?|крипт\w*|usdt|usdc|btc|eth|sol)\b"
    rf"|(?:payment|paid|pay|оплат\w*)\s*(?:[:—-]\s*)?(?:crypto(?:currency)?|крипт\w*)\b(?!\s+(?:project|token))"
    rf"|\d+(?:[.,]\d+)?\s*(?:usdt|usdc|btc|eth|sol)\b)", re.I
)
FIAT_ONLY = re.compile(r"(?:только|исключительно|only)\s*(?:в\s+|in\s+)?(?:руб\w*|рубл\w*|р₽|usd|eur|dollars?|euros?|fiat)|(?:оплат\w*|плат[её]ж\w*|плачу|budget|payment|paid|pay)\s*(?:только\s+|only\s+)?(?:в\s+|in\s+|by\s+|via\s+|:|[-—])*\s*(?:руб\w*|рубл\w*|₽|rub\b|rur\b|rubles?\b|roubles?\b|fiat\b|bank\s+transfer|банковск\w*\s+перевод)", re.I)
FIAT_PAYMENT = re.compile(r"(?:оплат\w*|плачу|заплачу|payment|paid|pay)\s*(?:только\s+|only\s+)?(?:в\s+|in\s+|by\s+|via\s+|:|[-—])*\s*(?:usd\b|eur\b|dollars?\b|euros?\b|доллар\w*|евро\b)", re.I)
NO_CRYPTO = re.compile(r"(?:no|not|without|не|без)\s+(?:accept\w*\s+|оплат\w*\s+|плат[её]ж\w*\s+)?(?:crypto|cryptocurrency|usdt|usdc|крипт\w*)", re.I)
NO_NEED = re.compile(r"(?:не\s+(?:нужен|нужна|ищем|требуется)\s+(?:нам\s+)?(?:сайт|лендинг|веб[ -]?сайт)|(?:do\s+not|don't|dont|no\s+longer)\s+(?:need|want|looking\s+for)\s+(?:a\s+)?(?:website|site|landing))", re.I)
EXTRA_STOP = re.compile(r"(?:в\s+(?:нашу\s+)?команду|join\s+(?:our\s+|the\s+)?team|video\s+editor|photo\s*shop(?:per)?|монтаж[её]р|фотошопер|созвон\s+обязателен|mandatory\s+calls?)", re.I)


def evaluate_website_lead(
    text: str,
    title: str = "",
    extra_urls_str: str = "",
    is_english_source: bool = False,
    force_buyer: bool = False,
    payment_evidence: str = "",
    stats: Optional[Counter] = None,
) -> Tuple[bool, int, List[str]]:
    def reject(reason: str, score: int = 0):
        if stats is not None:
            stats[reason] += 1
        return False, score, []

    combined = f"{title}\n{text}".strip()
    lower = combined.lower()
    lower_with_urls = f"{lower}\n{extra_urls_str.lower()}"

    if len(combined) < 25 or len(combined) > 4000:
        return reject("неполный или слишком длинный текст")

    if FIAT_ONLY.search(combined) or FIAT_PAYMENT.search(combined) or NO_CRYPTO.search(combined):
        return reject("криптооплата отклонена или указана другая оплата")
    if NO_NEED.search(combined) or EXTRA_STOP.search(combined):
        return reject("стоп-условия / нерелевантная задача")
    payment_confirmed = bool(CRYPTO_PAYMENT.search(combined) or payment_evidence)
    has_crypto = any(re.search(p, lower) for p in CRYPTO_PATTERNS)

    # ===== ЗАЩИТА №1: ЖЁСТКИЙ СТОП (продавцы, HR, Германия, команды, GetCourse) =====
    for pat_group in (
        SELLER_STOP_PATTERNS,
        CORPORATE_HR_STOP_PATTERNS,
        GERMAN_MARKET_STOP_PATTERNS,
        TEAM_ONGOING_HR_STOP_PATTERNS,
    ):
        if any(re.search(pat, lower_with_urls) for pat in pat_group):
            return reject("стоп-условия: продавец, вакансия или команда", -100)

    # ===== ЗАЩИТА №2: НЕ-ПОКУПАТЕЛЬСКИЙ ИНТЕНТ =====
    # «протестируй продукт», «просто интересуюсь для себя», советы/вопросы без
    # заказа, отзывы/обзоры, розыгрыши, когда сами нанимают, маркетплейс.
    if any(re.search(pat, lower_with_urls) for pat in NON_BUYER_INTENT_PATTERNS):
        return reject("нет намерения заказать", -100)

    # ===== ЗАЩИТА №3: должен быть РЕАЛЬНЫЙ ЗАКАЗ / ПОТРЕБНОСТЬ в сайте =====
    website_hits = [p for p in STRICT_WEBSITE_PATTERNS if re.search(p, lower)]
    if not website_hits:
        return reject("не найден запрос на сайт")

    buyer_hits = [p for p in STRICT_BUYER_PATTERNS if re.search(p, lower)]
    if not force_buyer and not buyer_hits:
        return reject("не найден заказчик")

    # Мусор не по сайтам (фото/видео/полиграфия/3D/стикеры)
    for junk in NON_WEBSITE_JUNK_PATTERNS:
        if re.search(junk, lower):
            return reject("нерелевантная специализация", -15)

    has_crypto = any(re.search(p, lower) for p in CRYPTO_PATTERNS)

    if re.search(r"битрикс|bitrix|1с\b|натяжка\s+на\s+wp|php\b|laravel", lower) and not has_crypto:
        return reject("неподходящий формат проекта")
    if re.search(r"одних\s+лендингов\s+недостаточно", lower):
        return reject("неподходящий формат проекта")
    if re.search(r"\btilda\b|тильд[аеуыой]", lower) and not re.search(
        r"framer|фреймер|webflow|крипт|web3|любой\s+конструктор", lower
    ):
        return reject("неподходящий формат проекта")

    fit = 60 + (len(website_hits) * 8) + (len(buyer_hits) * 6)
    badges: List[str] = ["🌐 НУЖЕН САЙТ", "💰 ОПЛАТА В КРИПТЕ УКАЗАНА" if payment_confirmed else "⚠️ ОПЛАТА КРИПТОЙ НЕ ПОДТВЕРЖДЕНА"]

    if re.search(r"\bframer\b|фреймер", lower):
        fit += 30
        badges.insert(0, "⚡ FRAMER")

    if has_crypto:
        fit += 25
        badges.insert(0, "💎 CRYPTO/WEB3")
    elif is_english_source:
        fit += 10
        badges.append("🌍 EN / ЗАРУБЕЖ")

    if re.search(r"\$\s*\d+|\d+\s*(?:usdt|usdc|usd|\$)|бюджет|готов\w*\s+оплат|предоплат|оплачу", lower):
        fit += 10
        badges.append("💵 ЕСТЬ БЮДЖЕТ")

    if stats is not None:
        stats["прошли: криптооплата указана" if payment_confirmed else "прошли: оплата не подтверждена"] += 1
    return True, min(fit, 99 if payment_confirmed else 75), badges


async def inspect_public_context(session: aiohttp.ClientSession, platform: str, handle: str) -> Tuple[bool, str, List[str]]:
    """Ограниченная проверка публичного профиля; отсутствие данных не означает отсутствие сайта."""
    if not re.fullmatch(r"[A-Za-z0-9_]{3,32}", handle):
        return True, "Профиль не удалось проверить.", []
    if platform == "reddit":
        url = "https://arctic-shift.photon-reddit.com/api/posts/search?" + urllib.parse.urlencode({"author": handle, "limit": 10, "sort": "desc"})
    else:
        url = f"https://t.me/s/{handle}"
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=10), headers={"User-Agent": "Mozilla/5.0"}) as resp:
            if resp.status != 200:
                return True, "Публичный профиль недоступен; наличие сайта не проверено.", []
            if platform == "reddit":
                data = await resp.json()
                posts = data.get("data", [])[:10]
                text = "\n".join(str(p.get("title", "")) + " " + str(p.get("selftext", "")) for p in posts)
                links = re.findall(r"https?://[^\s<>\"')]+", text)
            else:
                soup = BeautifulSoup(await resp.text(errors="ignore"), "html.parser")
                sections = soup.select(".tgme_channel_info_description, .tgme_widget_message_text")[:11]
                if not sections:
                    # У обычных пользователей /s/ не показывает био; пробуем публичную карточку.
                    async with session.get(f"https://t.me/{handle}", timeout=aiohttp.ClientTimeout(total=10), headers={"User-Agent": "Mozilla/5.0"}) as profile:
                        if profile.status == 200:
                            soup = BeautifulSoup(await profile.text(errors="ignore"), "html.parser")
                            sections = soup.select(".tgme_page_description")
                text = "\n".join(x.get_text(" ", strip=True) for x in sections)
                links = [a.get("href", "") for x in sections for a in x.find_all("a", href=True)]
                links += re.findall(r"https?://[^\s<>\"')]+", text)
            if not text.strip() and not links:
                return True, "Публичные данные профиля недоступны; наличие сайта не проверено.", []
            if NO_NEED.search(text):
                return False, "В публичных материалах указано, что сайт не нужен.", []
            external = []
            for link in links:
                parsed = urllib.parse.urlsplit(link)
                host = (parsed.hostname or "").lower()
                if parsed.scheme in ("http", "https") and host and not any(host == h or host.endswith("." + h) for h in ("reddit.com", "t.me", "telegram.me", "twitter.com", "x.com")):
                    external.append(link)
            if external:
                return True, "В профиле или публикациях обнаружены внешние ссылки.", external
            return True, "Просмотрены доступные публичные данные профиля; сайт не обнаружен, но его отсутствие не подтверждено.", []
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, TypeError):
        return True, "Публичный профиль недоступен; наличие сайта не проверено.", []


async def describe_link_inspection(links: List[str]) -> str:
    if not links:
        return "Ссылок для проверки не найдено."
    try:
        sites, attempted, failed, remaining = await inspect_links(list(dict.fromkeys(links)))
    except (OSError, ValueError, aiohttp.ClientError, asyncio.TimeoutError):
        return "Проверка ссылок недоступна; наличие сайта не установлено."
    if sites:
        url, title, state = sites[0]
        result = f"Открыта внешняя страница: {url[:180]}" + (f" ({title[:80]})" if title else "") + f"; {state}. Связь с заказчиком и назначение страницы не подтверждены."
    else:
        result = "Подтверждённый сайт не найден; это не доказывает его отсутствие."
    if failed:
        result += f" Недоступных страниц: {failed}."
    if remaining:
        result += " Проверка ограничена по глубине и числу страниц."
    if not attempted:
        result += " Безопасных публичных ссылок для перехода не было."
    return result


# =====================================================================
# АУДИТОР САЙТОВ (ИЩЕТ КРИПТО-ПРОЕКТЫ, У КОТОРЫХ РЕАЛЬНО НЕТ САЙТА)
# =====================================================================

PLACEHOLDER_DOMAINS = (
    "linktr.ee", "gitbook.io", "notion.site", "notion.so", "medium.com",
    "docs.google.com", "t.me/", "x.com/", "twitter.com/", "discord.gg",
    "discord.com", "carrd.co", "beacons.ai", "github.com", "pump.fun",
    "dexscreener.com", "geckoterminal.com",
)

COMING_SOON_REGEX = re.compile(
    r"coming\s+soon|under\s+construction|launching\s+soon|site\s+is\s+under|"
    r"website\s+coming\s+soon|parked\s+domain|domain\s+for\s+sale|buy\s+this\s+domain|"
    r"default\s+web\s+site\s+page|this\s+domain\s+is\s+parked",
    re.I,
)


async def audit_website_need(session: aiohttp.ClientSession, url: Optional[str]) -> Tuple[bool, str]:
    if not url or not url.strip():
        return True, "У проекта вообще нет сайта (указаны только соцсети и контракт)"

    clean_url = url.strip()
    low = clean_url.lower()

    for dom in PLACEHOLDER_DOMAINS:
        if dom in low:
            return True, f"Вместо сайта стоит временная ссылка ({dom})"

    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0 Safari/537.36"}
    try:
        async with session.get(clean_url, headers=headers, timeout=8, allow_redirects=True, ssl=False) as resp:
            if resp.status in (401, 403, 429):
                return False, "Защищён Cloudflare (сайт уже есть)"
            if resp.status == 404 or resp.status >= 500:
                return True, f"Сайт сломан — выдаёт ошибку HTTP {resp.status} ({clean_url})"
            html_text = await resp.text(errors="ignore")
    except Exception:
        return True, f"Домен не открывается / не куплен или упал ({clean_url})"

    if any(
        spa_marker in html_text
        for spa_marker in ('id="root"', 'id="app"', "_next/static", 'type="module"', "framerusercontent", "data-wf-site")
    ):
        return False, "Рабочий сайт уже есть"

    soup = BeautifulSoup(html_text, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    visible_text = soup.get_text(" ", strip=True)
    title_text = soup.title.get_text(" ", strip=True) if soup.title else ""

    if COMING_SOON_REGEX.search(title_text) or (len(visible_text) < 500 and COMING_SOON_REGEX.search(visible_text)):
        return True, f"На домене висит заглушка «Coming Soon / В разработке» ({clean_url})"

    if len(visible_text) < 80 and len(html_text) < 1500:
        return True, f"На домене пустая страница-заглушка ({clean_url})"

    return False, "Рабочий сайт уже есть"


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
) -> Tuple[bool, str, str]:
    """Возвращает (has_site, reason, url). Если сайт реально есть — отсекаем."""
    socials = cand.get("socials", []) or []
    handles = _extract_handles(socials)[:3]
    ca = cand.get("ca", "")
    symbol = cand.get("symbol", "")
    name = cand.get("name", "")

    # 1) Био X (fxtwitter) + 2) био Telegram — параллельно
    bios = await asyncio.gather(
        *([_fxtwitter_site(session, h) for h in handles]
          + [_tme_site(session, h) for h in handles])
    )
    for site in bios:
        if not site:
            continue
        if any(d in site.lower() for d in PLACEHOLDER_DOMAINS):
            continue
        needs, _ = await audit_website_need(session, site)
        if not needs:  # сайт реально существует
            return True, f"У проекта уже есть сайт (найден в био соцсетей): {site}", site

    # 3) Умное зондирование доменов <slug>.<tld>
    slugs = build_candidate_slugs(name, symbol, handles)
    found = await _probe_domains(session, slugs, ca, symbol, handles)
    if found:
        return True, f"У проекта уже есть сайт (найден по соцсетям/контракту): {found}", found

    return False, "", ""


# =====================================================================
# ПАМЯТЬ ПРОСМОТРЕННЫХ ЛИДОВ (SQLite)
# =====================================================================

class SeenStore:
    def __init__(self, db_path: Path):
        self.rejected_cache = {}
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

    def rejected_recently(self, uid: str, text: str) -> bool:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        value = self.rejected_cache.get(uid)
        return bool(value and value[0] == digest and time.monotonic() - value[1] < 900)

    def cache_rejection(self, uid: str, text: str) -> None:
        if len(self.rejected_cache) >= 20000:
            self.rejected_cache.clear()
        self.rejected_cache[uid] = (hashlib.sha256(text.encode("utf-8")).hexdigest(), time.monotonic())

    def reset(self) -> None:
        self.rejected_cache.clear()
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
        (f"🎯 <b>Оценка по правилам: {html.escape(fit_str)}</b> — {html.escape(reasons)}" if lead.fit_percent else "🎯 <b>Потенциальный клиент: потребность и условия требуют подтверждения</b>"),
        f"📡 <b>Источник:</b> {html.escape(lead.source)}",
    ]

    if lead.context:
        header_lines.append(f"🔎 <b>Дополнительная проверка:</b> {html.escape(lead.context)}")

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
        f"👤 <b>Контакт:</b> {html.escape(smart_trim(lead.contact, 300))}\n"
        f"🔗 <a href=\"{html.escape(lead.url, quote=True)}\">Открыть оригинал</a>"
    )
    parts.append(footer)

    return "\n\n".join(parts)


async def send_telegram_alert(session: aiohttp.ClientSession, lead: LeadItem, dry_run: bool = False) -> bool:
    if dry_run or not BOT_TOKEN or not OWNER_CHAT_ID:
        print("\n" + "=" * 74)
        print(f"[Lead Finder] {' · '.join(lead.badges)}")
        print(f"Оценка по правилам : {describe_fit(lead.fit_percent)} — {_concrete_reasons(lead)}")
        print(f"Источник           : {lead.source}")
        if lead.title:
            print(f"Заголовок          : {smart_trim(lead.title, 200)}")
        print(f"Текст              : {smart_trim(lead.body, 400)}")
        print(f"Контакт            : {lead.contact}")
        print(f"Ссылка             : {lead.url}")
        print("=" * 74)
        return False

    api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": OWNER_CHAT_ID,
        "text": format_telegram_html(lead),
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        for attempt in range(2):
            async with session.post(api_url, json=payload, timeout=15) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return bool(data.get("ok"))
                if resp.status == 429 and attempt == 0:
                    await asyncio.sleep(3.5)
                    continue
                log.warning("Ошибка отправки в Telegram (%s)", resp.status)
                return False
    except aiohttp.ClientConnectorCertificateError:
        log.warning("Ошибка TLS-сертификата при соединении с Telegram API. Проверьте сертификаты и настройки сети.")
    except aiohttp.ClientConnectorError:
        log.warning("Нет соединения с api.telegram.org (DNS или сеть). Проверьте доступ к Telegram API, VPN/прокси и файрвол.")
    except Exception as exc:
        log.warning("Сбой отправки в Telegram (%s).", type(exc).__name__)
    return False


# =====================================================================
# ПОТОК 1: REDDIT (20 САБРЕДДИТОВ + ПОИСК, РАБОТАЕТ В РФ)
# =====================================================================

async def fetch_reddit_arcticshift(session: aiohttp.ClientSession, store=None, stats=None) -> Tuple[int, List[LeadItem]]:
    sem = asyncio.Semaphore(4)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0"}
    cutoff_ts = (datetime.now(timezone.utc) - timedelta(days=MAX_POST_AGE_DAYS)).timestamp()

    after_ts = int(cutoff_ts)
    urls: List[str] = [
        f"https://arctic-shift.photon-reddit.com/api/posts/search?subreddit={sub}&after={after_ts}&limit=50&sort=desc"
        for sub in REDDIT_SUBREDDITS
    ]
    # Доп. поиск по высокодоходным парам (сабреддит, ключевое слово) — ловит
    # заявки, утонувшие в общей ленте. Больше пар = шире охват.
    keyword_queries = []
    for sub, kw in keyword_queries:
        urls.append(
            f"https://arctic-shift.photon-reddit.com/api/posts/search?subreddit={sub}&after={after_ts}&query={kw}&limit=40&sort=desc"
        )

    async def get_json(u: str) -> List[dict]:
        async with sem:
            for attempt in range(4):
                try:
                    async with session.get(u, headers=headers, timeout=15) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            return data.get("data") or []
                        if resp.status == 422:  # ArcticShift временно ограничивает частые запросы
                            await asyncio.sleep(1.2 * (attempt + 1))
                            continue
                        return []
                except Exception:
                    await asyncio.sleep(1.0 * (attempt + 1))
            return []

    batches = await asyncio.gather(*(get_json(u) for u in urls))
    if stats is not None and not any(batches): stats["пустые ответы или ошибки источников"] += 1
    seen_post_ids: Set[str] = set()
    scanned = 0
    leads: List[LeadItem] = []
    job_subs = {"forhire", "designjobs", "slavelabour", "jobs4bitcoins", "freelance_forhire", "hireadesigner"}

    for batch in batches:
        for post in batch:
            pid = str(post.get("id") or "")
            if not pid or pid in seen_post_ids:
                continue
            seen_post_ids.add(pid)
            if store and store.is_seen(f"reddit:{pid}"):
                if stats is not None: stats["пропущено по истории"] += 1
                continue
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
            combined_post = f"{full_title}\n{selftext}".lower()
            if subreddit.lower() not in job_subs:
                if not re.search(
                    r"\[hiring\]|looking\s+to\s+hire|looking\s+for\s+(?:a|an|someone)|need\s+someone\s+to\s+(?:build|design|redesign)|hire\s+a\s+(?:framer|web|designer)|who\s+can\s+(?:build|design)",
                    combined_post,
                ):
                    continue

            fingerprint = full_title + "\n" + selftext
            uid = f"reddit:{pid}"
            if store and store.rejected_recently(uid, fingerprint):
                if stats is not None: stats["неизменённые отклонённые"] += 1
                continue
            is_match, fit, badges = evaluate_website_lead(
                selftext, title=full_title, is_english_source=True, stats=stats
            )
            if not is_match:
                if store: store.cache_rejection(uid, fingerprint)
                continue

            context_ok, context, profile_links = await inspect_public_context(session, "reddit", author)
            if not context_ok:
                continue
            context += " " + await describe_link_inspection(URL_RE.findall(selftext) + profile_links)
            permalink = str(post.get("permalink") or f"/r/{subreddit}/comments/{pid}/")
            post_url = f"https://www.reddit.com{permalink}"
            dm_url = f"https://www.reddit.com/message/compose/?to={author}"

            leads.append(
                LeadItem(
                    context=context,
                    uid=f"reddit:{pid}",
                    source=f"Reddit (r/{subreddit})",
                    title=title,
                    body=selftext,
                    url=post_url,
                    contact=f"u/{author} — Личка: {dm_url}",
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
            needs_site, reason = await audit_website_need(session, cand["website"])
            if not needs_site:
                return None

            # ГЛУБОКАЯ проверка: сайт мог быть спрятан в био X / TG или на
            # «левом» домене вроде <slug>.fun (пример: snailcat.fun для $scat).
            has_site, hidden_reason, _ = await discover_hidden_website(session, cand)
            if has_site:
                return None

            return LeadItem(
                uid=cand["uid"],
                source=cand["source"],
                title=cand["name"],
                body=f"Проблема с сайтом: {reason}.\n{cand['metrics']}",
                url=cand["url"],
                contact=" | ".join(cand["socials"][:3]),
                badges=["🔥 БЕЗ САЙТА", "💎 CRYPTO/USDT"],
                fit_percent=95,
            )

    audited = await asyncio.gather(*(verify_candidate(c) for c in candidates.values()))
    valid_leads = [item for item in audited if item is not None]
    return scanned_total, valid_leads



async def inspect_x_profile(session: aiohttp.ClientSession, handle: str) -> Tuple[bool, str, List[str]]:
    if not re.fullmatch(r"[A-Za-z0-9_]{3,32}", handle):
        return True, "Профиль X не удалось проверить.", []
    try:
        async with session.get(f"https://api.fxtwitter.com/{handle}", timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status != 200:
                return True, "Профиль X недоступен.", []
            data = await resp.json()
        user = data.get("user") or {}
        text = str(user.get("description") or "")
        site = user.get("website") or {}
        urls = URL_RE.findall(text)
        if isinstance(site, dict) and site.get("url"):
            urls.insert(0, str(site["url"]))
        if NO_NEED.search(text):
            return False, "В био X указано, что сайт не нужен.", []
        if not text and not urls:
            return True, "Публичные данные X недоступны.", []
        return True, "Проверено публичное био X; посты X не проверены.", urls
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, TypeError):
        return True, "Профиль X недоступен.", []


def prospect_socials(urls: List[str]) -> List[Tuple[str, str, str]]:
    result = []
    for url in urls:
        try:
            parsed = urllib.parse.urlsplit(url)
            host = (parsed.hostname or "").lower()
            parts = parsed.path.strip("/").split("/")
            if parsed.scheme != "https" or len(parts) != 1 or not re.fullmatch(r"[A-Za-z0-9_]{3,32}", parts[0]):
                continue
            if host in ("x.com", "twitter.com", "www.x.com", "www.twitter.com"):
                result.append(("x", parts[0], f"https://x.com/{parts[0]}"))
            elif host in ("t.me", "telegram.me") and not parts[0].lower().endswith("bot"):
                result.append(("telegram", parts[0], f"https://t.me/{parts[0]}"))
        except ValueError:
            continue
    return list(dict.fromkeys(result))[:3]


def parse_google_results(source: str) -> Optional[List[str]]:
    """None means the response cannot be trusted (blocked or changed markup)."""
    soup = BeautifulSoup(source, "html.parser")
    text = soup.get_text(" ", strip=True).lower()
    if any(marker in text for marker in ("unusual traffic", "our systems have detected", "подозрительный трафик", "verify you are human", "captcha")):
        return None
    urls = []
    headings = soup.find_all("h3")
    if not headings:
        return None
    for heading in headings:
        a = heading.find_parent("a", href=True)
        if not a:
            continue
        href = a["href"]
        try:
            parsed = urllib.parse.urlsplit(href)
        except ValueError:
            continue
        if parsed.path == "/url":
            href = (urllib.parse.parse_qs(parsed.query).get("q") or urllib.parse.parse_qs(parsed.query).get("url") or [""])[0]
            try:
                parsed = urllib.parse.urlsplit(href)
            except ValueError:
                continue
        host = (parsed.hostname or "").lower().rstrip(".")
        if parsed.scheme in ("https", "http") and host and not belongs(host, {"google.com", "google.de", "googleusercontent.com"}):
            urls.append(href)
    return list(dict.fromkeys(urls)) or None


async def google_search_project(session: aiohttp.ClientSession, name: str, symbol: str) -> Optional[List[str]]:
    """Best-effort public Google request. No bypass when access is blocked."""
    name = re.sub(r'[^\w\s-]', ' ', name, flags=re.UNICODE).strip()[:100]
    symbol = re.sub(r'[^\w-]', '', symbol)[:20]
    if len(name) < 3:
        return None
    query = f'"{name}" {symbol}'
    try:
        async with session.get("https://www.google.com/search", params={"q": query, "num": "10"},
                               headers={"User-Agent": "Mozilla/5.0"}, timeout=aiohttp.ClientTimeout(total=10)) as response:
            if response.status != 200:
                return None
            return parse_google_results(await response.text(errors="ignore"))
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        return None


def google_conflicting_results(results: List[str], own_sites: List[str]) -> bool:
    """Unknown non-aggregator domains make the identity too ambiguous to notify."""
    ignored = {"dexscreener.com", "geckoterminal.com", "coinmarketcap.com", "coingecko.com", "pancakeswap.finance", "pancake.xyz", "bscscan.com", "etherscan.io", "solscan.io", "reddit.com", "x.com", "twitter.com", "t.me", "telegram.me", "youtube.com", "facebook.com", "instagram.com"}
    own_hosts = set()
    for url in own_sites:
        try:
            host = (urllib.parse.urlsplit(url).hostname or "").lower().removeprefix("www.")
            if host:
                own_hosts.add(host)
        except ValueError:
            pass
    for url in results:
        try:
            host = (urllib.parse.urlsplit(url).hostname or "").lower().removeprefix("www.")
        except ValueError:
            return True
        if host and not belongs(host, ignored) and not belongs(host, own_hosts):
            return True
    return False


async def fetch_web3_prospects(session: aiohttp.ClientSession, store=None, stats=None) -> Tuple[int, List[LeadItem]]:
    """Cold prospects from recent token listings, not verified orders or payments."""
    try:
        async with session.get("https://api.dexscreener.com/token-profiles/latest/v1", timeout=aiohttp.ClientTimeout(total=15)) as response:
            if response.status != 200:
                if stats is not None: stats["источник недоступен"] += 1
                return 0, []
            profiles = await response.json()
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        if stats is not None: stats["источник недоступен"] += 1
        return 0, []
    if not isinstance(profiles, list):
        if stats is not None: stats["неожиданный формат ответа"] += 1
        return 0, []
    output = []
    checked = 0
    seen = set()
    google_requests = 0
    # Hard request and alert limits; no domain guessing, no download of files.
    for profile in profiles[:40]:
        if not isinstance(profile, dict):
            continue
        chain = str(profile.get("chainId") or "")
        address = str(profile.get("tokenAddress") or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{2,32}", chain) or not re.fullmatch(r"[A-Za-z0-9]{10,100}", address):
            continue
        uid = f"dex:{chain}:{address}"
        if uid in seen or (store and store.is_seen(uid)):
            if stats is not None: stats["пропущено по истории"] += 1
            continue
        seen.add(uid)
        checked += 1
        try:
            async with session.get(f"https://api.dexscreener.com/tokens/v1/{chain}/{address}", timeout=aiohttp.ClientTimeout(total=10)) as response:
                if response.status != 200:
                    if stats is not None: stats["нет данных пула"] += 1
                    continue
                pairs = await response.json()
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            if stats is not None: stats["нет данных пула"] += 1
            continue
        if not isinstance(pairs, list):
            continue
        eligible = []
        for pair in pairs:
            if not isinstance(pair, dict) or str((pair.get("baseToken") or {}).get("address") or "").lower() != address.lower():
                continue
            try:
                created = float(pair.get("pairCreatedAt") or 0) / 1000
                liquidity = float((pair.get("liquidity") or {}).get("usd") or 0)
            except (ValueError, TypeError):
                continue
            if time.time() - 30 * 86400 <= created <= time.time() + 86400 and liquidity >= MIN_DEX_LIQUIDITY_USD:
                eligible.append((liquidity, pair))
        if not eligible:
            if stats is not None: stats["нет свежего пула или недостаточно ликвидности"] += 1
            continue
        liquidity, pair = max(eligible, key=lambda item: item[0])
        info = pair.get("info") or {}
        all_links = []
        for group in (profile.get("links"), info.get("socials"), info.get("websites")):
            if isinstance(group, list):
                all_links.extend(str(x.get("url") or "") for x in group if isinstance(x, dict))
        socials = prospect_socials(all_links)
        if not socials:
            if stats is not None: stats["нет публичного контакта"] += 1
            continue
        external = []
        for link in all_links:
            try:
                if urllib.parse.urlsplit(link).scheme in ("http", "https") and not prospect_socials([link]):
                    external.append(link)
            except ValueError:
                continue
        findings = []
        profile_verified = True
        skip = False
        for platform, handle, _ in socials:
            if platform == "telegram":
                allowed, info_text, links = await inspect_public_context(session, "telegram", handle)
            else:
                allowed, info_text, links = await inspect_x_profile(session, handle)
            if not allowed:
                skip = True
                break
            findings.append(info_text)
            if "недоступ" in info_text or "не удалось" in info_text:
                profile_verified = False
            external.extend(links)
        if skip:
            if stats is not None: stats["сайт не нужен по данным профиля"] += 1
            continue
        if not profile_verified:
            if stats is not None: stats["профиль недоступен"] += 1
            continue
        sites, attempted, failed, remaining = await inspect_links(list(dict.fromkeys(external)))
        if any("заглушки" not in state for _, _, state in sites):
            if stats is not None: stats["найдена внешняя страница"] += 1
            continue
        base = pair.get("baseToken") or {}
        name = str(base.get("name") or "Токен")[:120]
        symbol = str(base.get("symbol") or "")[:30]
        if google_requests >= 6:
            if stats is not None: stats["лимит поиска Google за цикл"] += 1
            break
        google_requests += 1
        results = await google_search_project(session, name, symbol)
        if results is None:
            if stats is not None: stats["Google недоступен или заблокирован"] += 1
            continue
        if google_conflicting_results(results, [u for u, _, _ in sites]):
            if stats is not None: stats["есть другие возможные сайты / неоднозначное название"] += 1
            continue
        # Unknown site is not evidence of need. Only a known, reachable placeholder
        # plus successful web search qualifies for a tentative cold prospect.
        if not sites or failed or remaining:
            if stats is not None: stats["недостаточно подтверждений о сайте"] += 1
            continue
        site_note = "На указанной странице обнаружены признаки заглушки: " + sites[0][0][:180] + ". Данные Google проверены, связь результата с проектом не гарантирована."
        url = f"https://dexscreener.com/{chain}/{address}"
        body = (f"Web3-проект {name} ({symbol}), свежий торговый пул; ликвидность ${liquidity:,.0f}. "
                "Это холодный потенциальный клиент: заказа на сайт не обнаружено, потребность и готовность платить криптой НЕ подтверждены.\n" + site_note)
        output.append(LeadItem(uid=uid, source="DexScreener — поиск проектов", title=name, body=body,
                               url=url, contact=" | ".join(item[2] for item in socials),
                               badges=["🔎 ПОТЕНЦИАЛЬНЫЙ КЛИЕНТ", "💎 WEB3", "⚠️ КРИПТООПЛАТА НЕ ПОДТВЕРЖДЕНА"],
                               fit_percent=0, context=" ".join(findings)))
        if len(output) >= 3:
            break
    return checked, output

# =====================================================================
# ПОТОК 3: ФРИЛАНС-КАНАЛЫ TELEGRAM + СЕРВЕРНЫЙ ПОИСК (БЕЗ АККАУНТА)
# =====================================================================

def _split_digest_blocks(full_text: str) -> List[str]:
    parts = re.split(r"(?=(?:^|\s)\d{1,2}\.\s+#)", full_text)
    if len(parts) >= 3:
        return [p.strip() for p in parts if len(p.strip()) > 25]
    return [full_text]


async def fetch_public_tg_channels(session: aiohttp.ClientSession, store=None, stats=None) -> Tuple[int, List[LeadItem]]:
    sem = asyncio.Semaphore(12)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0"}
    cutoff_dt = datetime.now(timezone.utc) - timedelta(days=MAX_POST_AGE_DAYS)

    # Расширенный пул поисковых фраз: ловим заявки на сайты/лендинги по-русски и по-английски
    TG_SEARCH_TERMS = []

    tasks_urls: List[Tuple[str, str]] = []
    for ch in TG_PUBLIC_CHANNELS:
        tasks_urls.append((ch, f"https://t.me/s/{ch}"))
        for term in TG_SEARCH_TERMS:
            tasks_urls.append((ch, f"https://t.me/s/{ch}?q={urllib.parse.quote(term)}"))

    async def fetch_page(ch: str, url: str) -> Tuple[str, str]:
        async with sem:
            try:
                async with session.get(url, headers=headers, timeout=12) as resp:
                    if resp.status != 200:
                        return ch, ""
                    return ch, await resp.text(errors="ignore")
            except Exception:
                return ch, ""

    pages = await asyncio.gather(*(fetch_page(ch, u) for ch, u in tasks_urls))
    if stats is not None: stats["каналы без ответа"] += sum(not page for _, page in pages)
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
                sub_uid = f"tgweb:{post_slug}:{idx}" if len(blocks) > 1 else f"tgweb:{post_slug}"
                if store and store.is_seen(sub_uid):
                    if stats is not None: stats["пропущено по истории"] += 1
                    continue
                # Для одиночного поста проверяем также все вшитые ссылки (чтобы поймать скрытые ссылки на hh.ru!)
                urls_for_check = " ".join(all_hrefs) if len(blocks) == 1 else block
                fingerprint = block + "\n" + urls_for_check
                if store and store.rejected_recently(sub_uid, fingerprint):
                    if stats is not None: stats["неизменённые отклонённые"] += 1
                    continue
                is_match, fit, badges = evaluate_website_lead(block, extra_urls_str=urls_for_check, stats=stats)
                if not is_match:
                    if store: store.cache_rejection(sub_uid, fingerprint)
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

                context = "Профиль заказчика не определён; наличие сайта не проверено."
                profile_links = []
                if mentions:
                    context_ok, context, profile_links = await inspect_public_context(session, "telegram", mentions[0].lstrip("@"))
                    if not context_ok:
                        continue

                context += " " + await describe_link_inspection(extra_links + profile_links)
                contact_str = " | ".join(dict.fromkeys(contacts_out)) if contacts_out else f"Внутри поста: {post_url}"
                clean_block = re.sub(r"^\d{1,2}\.\s*", "", block.strip())
                sub_uid = f"tgweb:{post_slug}:{idx}" if len(blocks) > 1 else f"tgweb:{post_slug}"

                # У ТГ-поста нет отдельного заголовка — передаём title="", чтобы не дублировать первую фразу дважды!
                leads.append(
                    LeadItem(
                        context=context,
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

    return scanned, leads


# =====================================================================
# ПОТОК 4: КРИПТО-ФРИЛАНС БИРЖИ (LaborX USDT + Superteam Earn USDC)
# =====================================================================

def jobposting_from_html(source: str, expected_title: str) -> Optional[dict]:
    """Use only the page's own JobPosting, never generic site text or recommendations."""
    soup = BeautifulSoup(source, "html.parser")
    def objects(value):
        if isinstance(value, list):
            for item in value:
                yield from objects(item)
        elif isinstance(value, dict):
            yield value
            if "@graph" in value:
                yield from objects(value["@graph"])
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or script.get_text())
        except (ValueError, TypeError):
            continue
        for job in objects(data):
            kind = job.get("@type", "")
            if (kind == "JobPosting" or isinstance(kind, list) and "JobPosting" in kind) and str(job.get("title", "")).strip().casefold() == expected_title.strip().casefold():
                return job
    return None


def structured_crypto_currency(job: dict) -> str:
    # A USD valuation does not establish a crypto payment method.
    # Only salary currency fields naming a specific asset are accepted.
    for field in ("baseSalary", "estimatedSalary"):
        value = job.get(field)
        if isinstance(value, dict):
            token = str(value.get("currency") or "").upper().strip()
            if token in {"USDT", "USDC", "BTC", "ETH", "SOL"}:
                return token
    return ""


def recent_job(job: dict) -> bool:
    try:
        posted = datetime.fromisoformat(str(job.get("datePosted", "")).replace("Z", "+00:00"))
        if posted.tzinfo is None:
            posted = posted.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        if posted < now - timedelta(days=MAX_POST_AGE_DAYS) or posted > now + timedelta(days=1):
            return False
        if job.get("validThrough"):
            expires = datetime.fromisoformat(str(job["validThrough"]).replace("Z", "+00:00"))
            if expires.tzinfo is None: expires = expires.replace(tzinfo=timezone.utc)
            if expires < now: return False
        return True
    except (TypeError, ValueError):
        return False


async def fetch_web3_freelance_boards(session: aiohttp.ClientSession, store=None, stats=None) -> Tuple[int, List[LeadItem]]:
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
    if stats is not None: stats["страницы списка недоступны"] += sum(not page for page in lx_pages)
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
            if store and store.is_seen(f"laborx:{href}"):
                if stats is not None: stats["пропущено по истории"] += 1
                continue
            scanned += 1

            card = a.find_parent(lambda tag: tag.name == "div" and len(tag.get_text(" ", strip=True)) > len(title) + 30)
            card_text = card.get_text(" ", strip=True) if card else title
            full_url = f"https://laborx.com{href}"
            if not re.search(r"website|landing|framer|сайт|лендинг", title + " " + card_text, re.I):
                if stats is not None: stats["нет признака сайта в карточке"] += 1
                continue
            uid = f"laborx:{href}"
            if store and store.rejected_recently(uid, card_text):
                if stats is not None: stats["неизменённые отклонённые"] += 1
                continue
            detail_html = await _fetch_lx(full_url)
            if not detail_html:
                if stats is not None: stats["страница заказа недоступна"] += 1
                continue
            job = jobposting_from_html(detail_html, title)
            if not job or not recent_job(job):
                if stats is not None: stats["нет надёжных данных или заказ устарел"] += 1
                if store: store.cache_rejection(uid, card_text)
                continue
            detail_soup = BeautifulSoup(detail_html, "html.parser")
            primary_text = detail_soup.get_text(" ", strip=True).split("More Jobs like this")[0]
            if re.search(r"\b(?:archived|closed|filled|expired)\b", primary_text, re.I):
                if stats is not None: stats["заказ закрыт"] += 1
                if store: store.cache_rejection(uid, card_text)
                continue
            detail = BeautifulSoup(str(job.get("description") or ""), "html.parser").get_text(" ", strip=True)
            currency = structured_crypto_currency(job)
            is_match, fit, badges = evaluate_website_lead(
                detail, title=title, is_english_source=True, force_buyer=True,
                payment_evidence=currency, stats=stats
            )
            if not is_match:
                if store: store.cache_rejection(uid, card_text)
                continue
            detail_links = URL_RE.findall(detail)
            evidence = (f"Валюта в данных объявления: {currency}. " if currency else "Криптооплата указана в тексте объявления. " if CRYPTO_PAYMENT.search(detail) else "Оплата криптой не подтверждена; способ оплаты надо уточнить. ")
            context = evidence + "Профиль заказчика не проверен. " + await describe_link_inspection(detail_links)
            leads.append(
                LeadItem(
                    context=context,
                    uid=f"laborx:{href}",
                    source="LaborX (Crypto Freelance)",
                    title=title,
                    body=detail,
                    url=full_url,
                    contact=full_url,
                    badges=badges,
                    fit_percent=min(fit + 10, 99),
                )
            )

    # Superteam отключён: прежний код выдумывал валюту и отсутствие созвонов.

    return scanned, leads


async def fetch_cryptotask(session: aiohttp.ClientSession, store=None, stats=None) -> Tuple[int, List[LeadItem]]:
    """Only public one-time listings with confirmed currency in the listing itself."""
    base = "https://www.cryptotask.org"
    try:
        async with session.get(base + "/en/tasks/", timeout=aiohttp.ClientTimeout(total=15), headers={"User-Agent": "Mozilla/5.0"}) as response:
            if response.status != 200:
                if stats is not None: stats["список недоступен"] += 1
                return 0, []
            soup = BeautifulSoup(await response.text(errors="ignore"), "html.parser")
    except (aiohttp.ClientError, asyncio.TimeoutError):
        if stats is not None: stats["список недоступен"] += 1
        return 0, []
    candidates = []
    known = set()
    for a in soup.select("a[href]"):
        path = urllib.parse.urlsplit(a.get("href", "")).path
        if not re.fullmatch(r"/en/tasks/[a-zA-Z0-9-]+/\d+/?", path):
            continue
        title = a.get_text(" ", strip=True)
        if path in known or not re.search(r"website|landing|framer|web\s+design", title, re.I):
            continue
        known.add(path)
        candidates.append((path, title))
    leads = []
    for path, title in candidates[:20]:
        uid = "cryptotask:" + path.rstrip("/")
        if store and store.is_seen(uid):
            continue
        if store and store.rejected_recently(uid, title):
            if stats is not None: stats["неизменённые отклонённые"] += 1
            continue
        try:
            async with session.get(base + path, timeout=aiohttp.ClientTimeout(total=15), headers={"User-Agent": "Mozilla/5.0"}) as response:
                if response.status != 200:
                    if stats is not None: stats["страница заказа недоступна"] += 1
                    continue
                source = await response.text(errors="ignore")
        except (aiohttp.ClientError, asyncio.TimeoutError):
            if stats is not None: stats["страница заказа недоступна"] += 1
            continue
        page = BeautifulSoup(source, "html.parser")
        for tag in page(["script", "style", "nav", "footer", "header"]): tag.decompose()
        text = page.get_text(" ", strip=True).split("Are you an employer?")[0]
        if not re.search(r"STATUS\s+Accepting applications", text, re.I) or not re.search(r"TYPE\s+One Time", text, re.I):
            if stats is not None: stats["статус или разовый формат не подтверждён"] += 1
            if store: store.cache_rejection(uid, title)
            continue
        match = re.search(r"Posted on\s+([A-Za-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", text, re.I)
        try:
            posted = datetime.strptime(" ".join(match.groups()), "%b %d %Y").replace(tzinfo=timezone.utc) if match else None
        except ValueError:
            posted = None
        if not posted or posted < datetime.now(timezone.utc) - timedelta(days=MAX_POST_AGE_DAYS + 1) or posted > datetime.now(timezone.utc) + timedelta(days=1):
            if stats is not None: stats["дата неизвестна или заказ устарел"] += 1
            if store: store.cache_rejection(uid, title)
            continue
        job = jobposting_from_html(source, title)
        description = BeautifulSoup(str(job.get("description", "")), "html.parser").get_text(" ", strip=True) if job else ""
        if not description:
            if stats is not None: stats["описание не извлечено"] += 1
            continue
        # USD display or merely being a crypto platform is not proof of crypto settlement.
        is_match, fit, badges = evaluate_website_lead(description, title=title, force_buyer=True, stats=stats)
        if not is_match:
            if store: store.cache_rejection(uid, title)
            continue
        context = ("Активный разовый заказ; криптооплата указана в описании. " if CRYPTO_PAYMENT.search(description) else "Активный разовый заказ; криптооплата не подтверждена. ") + await describe_link_inspection(URL_RE.findall(description))
        leads.append(LeadItem(uid, "CryptoTask", title, description, base + path, base + path, badges, fit, context))
    return len(candidates), leads


# =====================================================================
# РАБОЧИЕ ЦИКЛЫ LEAD FINDER
# =====================================================================

_dispatch_lock = asyncio.Lock()


async def dispatch_leads(
    session: aiohttp.ClientSession,
    store: SeenStore,
    label: str,
    scanned: int,
    matched_leads: List[LeadItem],
    elapsed: float,
) -> None:
    new_count = 0
    for lead in matched_leads:
        async with _dispatch_lock:
            if not store.is_seen(lead.uid):
                if await send_telegram_alert(session, lead):
                    store.mark_seen(lead.uid)
                    new_count += 1
                await asyncio.sleep(0.8)

    extra = ""
    log.info(
        "%s: проверено %d шт. за %.1f сек -> подошло: %d | НОВЫХ отправлено: %d%s",
        label,
        scanned,
        elapsed,
        len(matched_leads),
        new_count,
        extra,
    )


def log_filter_stats(label: str, stats: Counter) -> None:
    stats = +stats
    if stats:
        log.info("%s: причины предварительного отбора (первое сработавшее правило): %s", label, "; ".join(f"{k}: {v}" for k, v in stats.most_common()))


async def poll_reddit_loop(session: aiohttp.ClientSession, store: SeenStore) -> None:
    while True:
        t0 = time.perf_counter()
        stats = Counter()
        sc, ld = await fetch_reddit_arcticshift(session, store, stats)
        log_filter_stats("Reddit", stats)
        await dispatch_leads(session, store, f"Reddit ({len(REDDIT_SUBREDDITS)} сабреддитов)", sc, ld, time.perf_counter() - t0)
        await asyncio.sleep(REDDIT_POLL_SECONDS)


async def poll_no_website_loop(session: aiohttp.ClientSession, store: SeenStore) -> None:
    while True:
        t0 = time.perf_counter()
        stats = Counter()
        sc, ld = await fetch_web3_prospects(session, store, stats)
        log_filter_stats("Web3-проекты", stats)
        await dispatch_leads(session, store, "Потенциальные Web3-проекты (DexScreener)", sc, ld, time.perf_counter() - t0)
        await asyncio.sleep(NO_WEBSITE_POLL_SECONDS)


async def poll_tg_loop(session: aiohttp.ClientSession, store: SeenStore) -> None:
    while True:
        t0 = time.perf_counter()
        stats = Counter()
        sc, ld = await fetch_public_tg_channels(session, store, stats)
        log_filter_stats("Telegram", stats)
        await dispatch_leads(session, store, f"Фриланс-ТГ ({len(TG_PUBLIC_CHANNELS)} каналов)", sc, ld, time.perf_counter() - t0)
        await asyncio.sleep(TG_WEB_POLL_SECONDS)


async def poll_boards_loop(session: aiohttp.ClientSession, store: SeenStore) -> None:
    while True:
        t0 = time.perf_counter()
        stats = Counter()
        sc, ld = await fetch_web3_freelance_boards(session, store, stats)
        log_filter_stats("LaborX", stats)
        await dispatch_leads(session, store, "LaborX", sc, ld, time.perf_counter() - t0)
        await asyncio.sleep(WEB3_BOARDS_POLL_SECONDS)


async def poll_cryptotask_loop(session: aiohttp.ClientSession, store: SeenStore) -> None:
    while True:
        t0 = time.perf_counter()
        stats = Counter()
        sc, ld = await fetch_cryptotask(session, store, stats)
        log_filter_stats("CryptoTask", stats)
        await dispatch_leads(session, store, "CryptoTask", sc, ld, time.perf_counter() - t0)
        await asyncio.sleep(WEB3_BOARDS_POLL_SECONDS)


async def run_self_test() -> None:
    print("Запускаю проверку Lead Finder...\n")
    async with aiohttp.ClientSession() as session:
        async def probe(label: str, url: str) -> None:
            try:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=8)) as response:
                    print(f"{label}: HTTP {response.status}" + (" (источник недоступен)" if response.status != 200 else " (ответ получен; содержимое будет проверено ниже)"))
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
                print(f"{label}: соединение не удалось — 0 найденных объявлений не означает, что их нет.")
        checks = []
        if ENABLE_REDDIT and REDDIT_SUBREDDITS:
            checks.append(probe("Reddit / Arctic Shift", "https://arctic-shift.photon-reddit.com/api/posts/search?subreddit=" + urllib.parse.quote(REDDIT_SUBREDDITS[0]) + "&limit=1"))
        if ENABLE_TG_WEB and TG_PUBLIC_CHANNELS:
            checks.append(probe("Публичный Telegram", "https://t.me/s/" + urllib.parse.quote(TG_PUBLIC_CHANNELS[0])))
        if ENABLE_WEB3_BOARDS:
            checks.append(probe("LaborX", "https://laborx.com/jobs"))
        await asyncio.gather(*checks)
        stats = {name: Counter() for name in ("Reddit", "Telegram", "LaborX", "CryptoTask")}
        (rd_sc, rd_l), (tg_sc, tg_l), (wb_sc, wb_l), (ct_sc, ct_l), (pr_sc, pr_l) = await asyncio.gather(
            fetch_reddit_arcticshift(session, stats=stats["Reddit"]) if ENABLE_REDDIT else asyncio.sleep(0, result=(0, [])),
            fetch_public_tg_channels(session, stats=stats["Telegram"]) if ENABLE_TG_WEB else asyncio.sleep(0, result=(0, [])),
            fetch_web3_freelance_boards(session, stats=stats["LaborX"]) if ENABLE_WEB3_BOARDS else asyncio.sleep(0, result=(0, [])),
            fetch_cryptotask(session, stats=stats["CryptoTask"]) if ENABLE_WEB3_BOARDS else asyncio.sleep(0, result=(0, [])),
            fetch_web3_prospects(session) if ENABLE_NO_WEBSITE_HUNTER else asyncio.sleep(0, result=(0, [])),
        )
        for name, counts in stats.items():
            log_filter_stats(name, counts)
        print(f"Проверено всего: {rd_sc + tg_sc + wb_sc + ct_sc + pr_sc} | Найдено кандидатов: {len(rd_l) + len(tg_l) + len(wb_l) + len(ct_l) + len(pr_l)}")
        for item in (tg_l[:2] + rd_l[:1] + wb_l[:2] + ct_l[:2] + pr_l[:2]):
            print("\n--- ПРИМЕР КАРТОЧКИ В TELEGRAM ---")
            print(BeautifulSoup(format_telegram_html(item), "html.parser").get_text())


async def main() -> None:
    if os.name == "nt":
        os.system("title Lead Finder")

    parser = argparse.ArgumentParser(description="Lead Finder — поиск клиентов на веб-сайты")
    parser.add_argument("--test", action="store_true", help="Тестовый прогон в консоль")
    parser.add_argument("--history-info", action="store_true", help="Показать количество и даты записей истории без их удаления")
    parser.add_argument("--check-telegram", action="store_true", help="Отправить одно явно помеченное тестовое сообщение")
    parser.add_argument("--reset", action="store_true", help="Очистить seen_leads.db и прислать актуальные заявки в новом виде")
    args = parser.parse_args()

    if args.history_info:
        if not DB_PATH.exists():
            print("Файл истории отсутствует. Ничего не удалено.")
            return
        with sqlite3.connect(str(DB_PATH)) as conn:
            count, first, last = conn.execute("SELECT COUNT(*), MIN(created_at), MAX(created_at) FROM seen").fetchone()
        print(f"Записей в локальной истории: {count}. Первая: {first or 'нет'}, последняя: {last or 'нет'}. История не изменена.")
        return

    if args.check_telegram:
        if OWNER_CHAT_ID and not re.fullmatch(r"-?\d+|@[A-Za-z0-9_]{5,}", OWNER_CHAT_ID):
            log.error("OWNER_CHAT_ID должен содержать один ID (или @имя канала), без запятой. Секреты никому не отправляйте.")
            sys.exit(1)
        if not BOT_TOKEN or not OWNER_CHAT_ID:
            log.error("Заполните BOT_TOKEN и OWNER_CHAT_ID в .env.")
            sys.exit(1)
        async with aiohttp.ClientSession() as session:
            test_lead = LeadItem("test", "ТЕСТ, НЕ ЛИД", "Проверка Telegram", "Это тестовое сообщение, искать заказчика не нужно.", "https://telegram.org", "Тест", fit_percent=0)
            delivered = await send_telegram_alert(session, test_lead)
        if not delivered:
            log.error("Тестовое сообщение не отправлено. Проверьте настройки и доступ к Telegram.")
            sys.exit(1)
        print("Telegram подтвердил отправку тестового сообщения. Проверьте чат.")
        return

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
        if not re.fullmatch(r"-?\d+|@[A-Za-z0-9_]{5,}", OWNER_CHAT_ID):
            log.error("OWNER_CHAT_ID должен содержать один ID, без запятой. Уведомления могут не работать.")
        log.info("Lead Finder запущен. Настройки уведомлений заданы; доставка не проверена.")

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
            tasks.append(asyncio.create_task(poll_cryptotask_loop(session, store)))
        await asyncio.gather(*tasks)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
