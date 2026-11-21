"""Bounded, unauthenticated inspection of untrusted public links."""
import asyncio
import ipaddress
import re
import socket
from collections import deque
from urllib.parse import urljoin, urlsplit, urlunsplit

import aiohttp
from aiohttp.abc import AbstractResolver
from aiohttp.resolver import DefaultResolver
from bs4 import BeautifulSoup

# Only link-in-bio pages are traversed; arbitrary project sites are not crawled.
HUBS = {'linktr.ee', 'beacons.ai', 'bio.link', 'lnk.bio', 'campsite.bio'}
SOCIAL = {'t.me', 'telegram.me', 'x.com', 'twitter.com', 'reddit.com', 'instagram.com', 'facebook.com', 'discord.gg', 'discord.com'}
UNSAFE_PATH = re.compile(r'(^|/)(?:logout|signout|unsubscribe|delete|remove|checkout|payment|confirm|verify)(?:/|$)', re.I)
URL_RE = re.compile(r'https?://[^\s<>"\')]+', re.I)


def belongs(host, domains):
    return any(host == d or host.endswith('.' + d) for d in domains)


def safe_url(value):
    """No credentials, query strings, nonstandard ports or IP literal targets."""
    try:
        p = urlsplit(value.strip().rstrip('.,;!'))
        host = (p.hostname or '').lower().rstrip('.')
        if p.scheme.lower() not in ('http', 'https') or not host or p.username is not None or p.password is not None:
            return None
        if p.port not in (None, 80 if p.scheme.lower() == 'http' else 443):
            return None
        if p.query or UNSAFE_PATH.search(p.path) or host == 'localhost' or host.endswith(('.localhost', '.local', '.internal')):
            return None
        try:
            ipaddress.ip_address(host)
            return None
        except ValueError:
            pass
        return urlunsplit((p.scheme.lower(), p.netloc, p.path or '/', '', ''))
    except (ValueError, AttributeError):
        return None


class PublicResolver(AbstractResolver):
    """Validate every DNS answer at connection time, including redirects."""
    def __init__(self):
        self.delegate = DefaultResolver()

    async def resolve(self, host, port=0, family=socket.AF_INET):
        records = await self.delegate.resolve(host, port, family)
        if not records or any(not ipaddress.ip_address(r['host']).is_global for r in records):
            raise OSError('Non-public DNS address')
        return records

    async def close(self):
        await self.delegate.close()


async def fetch_page(session, url):
    """Redirects are followed manually and revalidated; no downloads or scripts."""
    for _ in range(4):
        url = safe_url(url)
        if not url:
            return None
        try:
            async with session.get(url, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=8), headers={'User-Agent': 'LeadFinder/1.0 (public link inspection)'}) as response:
                if response.status in (301, 302, 303, 307, 308):
                    location = response.headers.get('Location')
                    if not location:
                        return None
                    url = urljoin(url, location)
                    continue
                if response.status != 200 or response.content_type not in ('text/html', 'application/xhtml+xml'):
                    return None
                if response.content_length and response.content_length > 512_000:
                    return None
                chunks = bytearray()
                async for chunk in response.content.iter_chunked(16384):
                    chunks.extend(chunk)
                    if len(chunks) > 512_000:
                        return None
                return url, bytes(chunks).decode(response.charset or 'utf-8', errors='replace')
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError, LookupError):
            return None
    return None


async def inspect_links(links, max_pages=6, max_depth=2):
    """Return facts only: accessible pages, possible project sites and limitations."""
    queue = deque((url, 0) for url in links[:20])
    visited, sites = set(), []
    attempted = failed = 0
    resolver = PublicResolver()
    connector = aiohttp.TCPConnector(resolver=resolver, limit=2, use_dns_cache=False)
    async with aiohttp.ClientSession(connector=connector, cookie_jar=aiohttp.DummyCookieJar(), trust_env=False) as session:
        while queue and attempted < max_pages:
            raw, depth = queue.popleft()
            url = safe_url(raw)
            if not url or url in visited:
                continue
            host = urlsplit(url).hostname.lower()
            if belongs(host, SOCIAL):
                continue
            visited.add(url)
            attempted += 1
            page = await fetch_page(session, url)
            if not page:
                failed += 1
                continue
            final_url, source = page
            final_host = (urlsplit(final_url).hostname or '').lower()
            if belongs(final_host, SOCIAL):
                continue
            soup = BeautifulSoup(source, 'html.parser')
            for tag in soup(['script', 'style', 'noscript']):
                tag.decompose()
            if belongs(final_host, HUBS):
                if depth < max_depth:
                    for a in soup.find_all('a', href=True, limit=100):
                        target = urljoin(final_url, a['href'])
                        if safe_url(target):
                            queue.append((target, depth + 1))
            else:
                title = soup.title.get_text(' ', strip=True)[:100] if soup.title else ''
                visible = soup.get_text(' ', strip=True)[:30000]
                if re.search(r'coming\s+soon|under\s+construction|сайт\s+в\s+разработке', visible, re.I):
                    state = 'есть признаки заглушки или разработки'
                else:
                    state = 'статус готовности сайта не установлен'
                sites.append((final_url, title, state))
    return sites, attempted, failed, bool(queue)
