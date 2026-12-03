"""Check that the page's meta CSP and the CSP Worker's POLICY agree.

Usage: python .github/scripts/check_csp.py

The policy lives in two places (docs/runbooks/043.md, 044.md):
- the <meta http-equiv="Content-Security-Policy"> tag in app/templates/index.html,
  used on the DigitalOcean default domain, in local dev and when the Worker is
  skipped;
- POLICY in cloudflare/csp-worker/src/index.js, sent as a header on mattmccarthy.io.

Rules:
- every directive other than script-src has the same sources in both;
- the Worker's script-src is exactly 'nonce-NONCE' 'strict-dynamic';
- the meta tag's script-src has no nonce and no 'strict-dynamic' (a meta tag
  can't carry a per-request nonce, so 'strict-dynamic' there would block every
  script).
"""
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / 'app/templates/index.html'
WORKER = ROOT / 'cloudflare/csp-worker/src/index.js'
WORKER_SCRIPT_SRC = ["'nonce-NONCE'", "'strict-dynamic'"]


def parse_policy(text):
    """'a b c; d e' -> {'a': ['b', 'c'], 'd': ['e']}"""
    policy = {}
    for part in text.split(';'):
        tokens = part.split()
        if not tokens:
            continue
        name = tokens[0].lower()
        if name in policy:
            raise ValueError(f'directive {name} appears twice')
        policy[name] = tokens[1:]
    return policy


class MetaCsp(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'meta' and (a.get('http-equiv') or '').lower() == 'content-security-policy':
            self.found.append(a.get('content') or '')


def meta_policy():
    parser = MetaCsp()
    parser.feed(TEMPLATE.read_text(encoding='utf-8'))
    if len(parser.found) != 1:
        sys.exit(f'{TEMPLATE.relative_to(ROOT)}: expected one CSP meta tag, found {len(parser.found)}')
    return parse_policy(parser.found[0])


def worker_policy():
    source = WORKER.read_text(encoding='utf-8')
    match = re.search(r'const POLICY = \[(.*?)\]\.join\(\'; \'\) \+ \';\';', source, re.S)
    if not match:
        sys.exit(f"{WORKER.relative_to(ROOT)}: can't find `const POLICY = [...].join('; ') + ';';`")
    # The array may hold only double-quoted strings, commas, whitespace and
    # // comments. Anything else (a variable, a template literal) would make
    # this check read the wrong policy, so it fails instead.
    strings = []
    for m in re.finditer(r'"([^"\\\n]*)"|//[^\n]*|,|\s+|(.)', match.group(1)):
        if m.group(2) is not None:
            sys.exit(f'{WORKER.relative_to(ROOT)}: POLICY has something other than plain '
                     f'double-quoted strings, near {match.group(1)[m.start():m.start() + 30]!r}')
        if m.group(1) is not None:
            strings.append(m.group(1))
    return parse_policy('; '.join(strings))


def main():
    meta = meta_policy()
    worker = worker_policy()
    errors = []

    for name in sorted(set(meta) | set(worker)):
        if name == 'script-src':
            continue
        if name not in meta:
            errors.append(f'{name}: in the Worker POLICY but not the meta tag')
        elif name not in worker:
            errors.append(f'{name}: in the meta tag but not the Worker POLICY')
        elif set(meta[name]) != set(worker[name]):
            only_meta = sorted(set(meta[name]) - set(worker[name]))
            only_worker = sorted(set(worker[name]) - set(meta[name]))
            errors.append(f'{name}: meta tag only {only_meta}, Worker only {only_worker}')

    if worker.get('script-src') != WORKER_SCRIPT_SRC:
        errors.append(f'script-src: the Worker must send exactly {" ".join(WORKER_SCRIPT_SRC)}, '
                      f'found {" ".join(worker.get("script-src", [])) or "nothing"}. '
                      'A new script host goes in the meta tag only.')
    meta_script = meta.get('script-src', [])
    if not meta_script:
        errors.append('script-src: missing from the meta tag')
    bad = [s for s in meta_script if s.startswith("'nonce-") or s == "'strict-dynamic'"]
    if bad:
        errors.append(f'script-src: the meta tag must not use {bad}; it has no per-request nonce')

    for e in errors:
        print(f'ERROR: {e}')
    if errors:
        sys.exit(f'{len(errors)} CSP mismatch(es) between {TEMPLATE.relative_to(ROOT)} '
                 f'and {WORKER.relative_to(ROOT)}. See docs/runbooks/044.md.')
    print(f'CSP in sync: {", ".join(sorted(meta))}')


if __name__ == '__main__':
    main()
