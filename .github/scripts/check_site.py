"""Check the frozen site that App Platform will publish.

Usage: python .github/scripts/check_site.py <build_dir>

Run after `python freeze.py <build_dir>` in app/. Checks:
- every page in freeze.PAGES was written;
- every local href/src in index.html, and every url() in the CSS, resolves to
  a built file;
- every #fragment in index.html, the sitemaps and llms.txt names an id on the page;
- the three sitemap formats parse and list the same URLs, and robots.txt names
  the XML sitemap;
- every asset with an integrity= attribute matches its hash (fetched over HTTPS).

External links (LinkedIn, GitHub, mailto) aren't fetched: LinkedIn answers bots
with HTTP 999, so a check would fail at random.
"""
import base64
import hashlib
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'app'))
from freeze import PAGES  # noqa: E402

# The site's own URL, from the PRIMARY domain in the App Platform spec.
SITE_URL = 'https://' + next(
    d['domain'] for d in yaml.safe_load((ROOT / 'app.yaml').read_text())['domains']
    if d.get('type') == 'PRIMARY'
)

errors = []


def error(msg):
    errors.append(msg)
    print(f'ERROR: {msg}')


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.refs = []       # (tag, attr, value)
        self.integrity = []  # (url, integrity)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get('id'):
            self.ids.add(a['id'])
        for attr in ('href', 'src'):
            if a.get(attr):
                self.refs.append((tag, attr, a[attr]))
        if a.get('integrity'):
            self.integrity.append((a.get('href') or a.get('src'), a['integrity']))


def local_path(build, url_path):
    """Map a site path like /static/x.css to the built file, or None."""
    rel = url_path.lstrip('/')
    target = build / rel if rel else build / 'index.html'
    if target.is_dir():
        target = target / 'index.html'
    return target if target.is_file() else None


def check_pages(build):
    for url, filename in PAGES.items():
        if not (build / filename).is_file():
            error(f'{url}: {filename} missing from the build')


def check_index(build):
    page = PageParser()
    page.feed((build / 'index.html').read_text(encoding='utf-8'))

    for tag, attr, value in page.refs:
        parts = urlsplit(value)
        if parts.scheme or parts.netloc:
            continue  # external (https:, mailto:, //host)
        target = urljoin('/', parts.path) if parts.path else '/'
        if parts.path and not local_path(build, target):
            error(f'index.html <{tag} {attr}="{value}">: no such file in the build')
        # index.html is the only HTML page, so a fragment on it (#x, /#x,
        # /index.html#x) must name an id there.
        if parts.fragment and target in ('/', '/index.html') and parts.fragment not in page.ids:
            error(f'index.html <{tag} {attr}="{value}">: no element with id="{parts.fragment}"')

    for url, integrity in page.integrity:
        check_sri(url, integrity)

    return page.ids


def check_css(build):
    for css in sorted(build.rglob('*.css')):
        site_path = '/' + css.relative_to(build).as_posix()
        for ref in re.findall(r'url\(\s*["\']?([^"\')]+)["\']?\s*\)', css.read_text(encoding='utf-8')):
            parts = urlsplit(ref)
            if parts.scheme or parts.netloc or ref.startswith('#'):
                continue
            if not local_path(build, urljoin(site_path, parts.path)):
                error(f'{site_path}: url({ref}) has no file in the build')


def check_sri(url, integrity):
    if not url or not url.startswith('https://'):
        error(f'integrity= on a non-HTTPS URL: {url}')
        return
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'mmio-ci-sri-check'})
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read()
    except Exception as exc:  # network errors fail the check, with the reason
        error(f'{url}: could not fetch to check integrity ({exc})')
        return
    for token in integrity.split():
        algo, _, expected = token.partition('-')
        if algo not in ('sha256', 'sha384', 'sha512'):
            error(f'{url}: unsupported integrity algorithm {algo!r}')
            continue
        actual = base64.b64encode(hashlib.new(algo, body).digest()).decode()
        if actual != expected:
            error(f'{url}: integrity mismatch, page says {token}, file is {algo}-{actual}')
        else:
            print(f'ok: {url} matches {algo}')


def check_site_url(where, url, ids):
    """A URL on our own site must point at a built page and an existing id."""
    if not url.startswith(SITE_URL + '/'):
        error(f'{where}: {url} is not under {SITE_URL}/')
        return
    parts = urlsplit(url)
    if parts.path not in ('', '/'):
        error(f'{where}: {url} is not the homepage, which is the only HTML page')
    if parts.fragment and parts.fragment not in ids:
        error(f'{where}: {url} has no element with id="{parts.fragment}"')


def check_sitemaps(build, ids):
    ns = {'sm': 'http://www.sitemaps.org/schemas/sitemap/0.9'}
    try:
        xml_urls = [loc.text.strip() for loc in ET.parse(build / 'sitemap.xml').findall('sm:url/sm:loc', ns)]
        json_urls = [u['loc'] for u in json.loads((build / 'sitemap.json').read_text())['urls']]
        yaml_urls = [u['loc'] for u in yaml.safe_load((build / 'sitemap.yaml').read_text())['urls']]
        yml_urls = [u['loc'] for u in yaml.safe_load((build / 'sitemap.yml').read_text())['urls']]
    except Exception as exc:
        error(f'sitemap failed to parse: {exc!r}')
        return
    if not xml_urls:
        error('sitemap.xml lists no URLs')
    for name, urls in (('sitemap.json', json_urls), ('sitemap.yaml', yaml_urls), ('sitemap.yml', yml_urls)):
        if urls != xml_urls:
            error(f'{name} lists {urls}, sitemap.xml lists {xml_urls}')
    for url in xml_urls:
        check_site_url('sitemap.xml', url, ids)

    robots = (build / 'robots.txt').read_text()
    if f'Sitemap: {SITE_URL}/sitemap.xml' not in robots.splitlines():
        error(f'robots.txt has no "Sitemap: {SITE_URL}/sitemap.xml" line')


def check_llms(build, ids):
    for name in ('llms.txt', 'llms.md'):
        for url in re.findall(r'\]\((' + re.escape(SITE_URL) + r'[^)]*)\)', (build / name).read_text()):
            check_site_url(name, url, ids)


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    build = Path(sys.argv[1])
    check_pages(build)
    if (build / 'index.html').is_file():
        ids = check_index(build)
        check_sitemaps(build, ids)
        check_llms(build, ids)
    check_css(build)
    if errors:
        sys.exit(f'{len(errors)} problem(s) in {build}')
    print(f'site checks passed for {build}')


if __name__ == '__main__':
    main()
