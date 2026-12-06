import json
import re
from datetime import date
from pathlib import Path

import yaml
from flask import Flask, render_template, jsonify, Response
from markupsafe import Markup, escape
from werkzeug.middleware.proxy_fix import ProxyFix


# All page copy lives here. See docs/runbooks/045.md.
CONTENT_PATH = Path(__file__).parent / 'content' / 'site.json'

app = Flask(__name__)
app.wsgi_app = ProxyFix(
    app.wsgi_app,
    x_for=1,
    x_proto=1,
    x_host=1,
    x_port=1,
    x_prefix=1
)


def years_of_experience(content, today=None):
    """Full years since the earliest experience start, never overstated.

    Dates are {"year": ..., "month": 1-12 or null}. An unknown month counts as
    December, the latest possible, so the count can run low but never high.
    The count goes up when the start month begins. The site is frozen at build
    time, so the new number appears on the first deploy after that.
    """
    today = today or date.today()
    start = min((job['start'] for job in content['experience']),
                key=lambda d: (d['year'], d['month'] or 12))
    month = start['month'] or 12
    return today.year - start['year'] - (0 if today.month >= month else 1)


def _fill(value, fields):
    if isinstance(value, str):
        return value.replace('{years}', fields['years'])
    if isinstance(value, list):
        return [_fill(v, fields) for v in value]
    if isinstance(value, dict):
        return {k: _fill(v, fields) for k, v in value.items()}
    return value


def load_content():
    # Read on every render so edits show up on reload in development. The
    # production site is frozen once at build time, so this costs nothing there.
    with CONTENT_PATH.open(encoding='utf-8') as f:
        content = json.load(f)
    # Strings may use {years}; see docs/runbooks/045.md.
    return _fill(content, {'years': str(years_of_experience(content))})


def sitemap_entries(content):
    site_url = content['meta']['site_url']
    anchors = content['nav'] + content['extra_anchors']
    return [{'loc': f'{site_url}/'}] + [
        {'loc': f'{site_url}/#{anchor["id"]}'} for anchor in anchors
    ]


_BOLD = re.compile(r'\*\*(.+?)\*\*')
_CODE = re.compile(r'`(.+?)`')


@app.template_filter('inline')
def inline(text):
    """Render the two inline marks content may use: **bold** and `code`.

    The text is escaped first, so content can never inject markup.
    """
    html = str(escape(text))
    html = _BOLD.sub(r'<strong class="text-body">\1</strong>', html)
    html = _CODE.sub(r'<code>\1</code>', html)
    return Markup(html)


@app.template_filter('plain')
def plain(text):
    """Strip the inline marks, for plain-text output such as llms.txt."""
    return _CODE.sub(r'\1', _BOLD.sub(r'\1', text))


@app.route('/')
def index():
    return render_template('index.html', c=load_content())


@app.route('/llms.<any(txt, md):ext>')
def llms(ext):
    content = load_content()
    mimetype = 'text/markdown' if ext == 'md' else 'text/plain'
    return Response(
        render_template('llms.txt', c=content, site_url=content['meta']['site_url']),
        mimetype=mimetype,
    )


@app.route('/robots.txt')
def robots_txt():
    site_url = load_content()['meta']['site_url']
    return Response(
        render_template('robots.txt', sitemap_url=f'{site_url}/sitemap.xml'),
        mimetype='text/plain',
    )


@app.route('/sitemap.<any(xml, json, yaml, yml):ext>')
def sitemap(ext):
    entries = sitemap_entries(load_content())
    if ext == 'xml':
        return Response(
            render_template('sitemap.xml', entries=entries),
            mimetype='application/xml',
        )
    if ext == 'json':
        return jsonify(urls=entries)
    return Response(
        yaml.dump({'urls': entries}, sort_keys=False),
        mimetype='application/yaml',
    )
