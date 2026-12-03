"""Check that the CSP Worker is live in front of the site.

Usage: python .github/scripts/check_live_csp.py https://mattmccarthy.io

Runs after `wrangler deploy` (docs/runbooks/043.md, "Verify after deploy"):
- the homepage has a Content-Security-Policy header whose script-src is
  'nonce-…' 'strict-dynamic', with a nonce that changes between requests;
- the homepage HTML has no CSP meta tag, and every <script> has the header's nonce;
- /robots.txt, which isn't HTML, has no CSP header.

Retries for up to two minutes, since a new Worker version takes a few seconds to
reach every edge. Stdlib only.
"""
import re
import sys
import time
import urllib.request

ATTEMPTS = 8
DELAY = 15


def get(url):
    req = urllib.request.Request(url, headers={
        'User-Agent': 'mmio-ci-deploy-check',
        'Cache-Control': 'no-cache',
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.headers, resp.read().decode('utf-8', 'replace')


def check(base):
    problems = []
    nonces = []
    for _ in range(2):
        headers, body = get(base + '/')
        csp = headers.get('Content-Security-Policy')
        if not csp:
            return ['/ has no Content-Security-Policy header']
        m = re.search(r"script-src 'nonce-([A-Za-z0-9+/=]+)' 'strict-dynamic'(;|$)", csp)
        if not m:
            return [f"/ CSP header's script-src isn't 'nonce-…' 'strict-dynamic': {csp}"]
        nonce = m.group(1)
        nonces.append(nonce)
        if re.search(r'<meta[^>]+http-equiv=["\']?content-security-policy', body, re.I):
            problems.append('/ still has a CSP meta tag')
        for tag in re.findall(r'<script\b[^>]*>', body, re.I):
            if f'nonce="{nonce}"' not in tag:
                problems.append(f'/ has a <script> without the header nonce: {tag[:120]}')
    if nonces[0] == nonces[1]:
        problems.append('/ served the same nonce twice')

    headers, _ = get(base + '/robots.txt')
    if headers.get('Content-Security-Policy'):
        problems.append('/robots.txt has a CSP header; the Worker should pass non-HTML through')
    return problems


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    base = sys.argv[1].rstrip('/')
    for attempt in range(1, ATTEMPTS + 1):
        try:
            problems = check(base)
        except Exception as exc:
            problems = [f'request failed: {exc}']
        if not problems:
            print(f'{base}: CSP Worker is live (attempt {attempt})')
            return
        print(f'attempt {attempt}/{ATTEMPTS}:', *problems, sep='\n  ')
        if attempt < ATTEMPTS:
            time.sleep(DELAY)
    sys.exit(f'{base}: CSP Worker check failed')


if __name__ == '__main__':
    main()
