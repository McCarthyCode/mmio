"""Browser live reload for local development. Not part of the site.

docker-compose.yaml runs `flask --app /devtools/live_reload.py run --debug`, so
this wraps the real app in the dev container only. app/ and the production build
(app/freeze.py) never import it.

The wrapper adds <script src="/__livereload.js"> to HTML responses. That script
opens a Server-Sent Events stream at /__livereload, which sends a token built
from this process's boot ID and a hash of the path, modification time and size
of every file under app/ that the repo's .gitignore rules don't exclude. The page
reloads when the token changes:
  - Editing, adding, deleting or renaming a template, content, CSS or JS file
    changes the hash. Git-ignored files, such as editor swap files, don't.
  - A .py edit makes Flask's debug reloader restart the process. The stream
    drops, EventSource reconnects on its own, and the new boot ID differs.

Both pieces come from the page's own origin, so the page's CSP allows them
('self') and stays enforced in development.
"""
import hashlib
import logging
import os
import time
import uuid
from fnmatch import fnmatchcase
from pathlib import Path

from app import app

SCRIPT_PATH = '/__livereload.js'
EVENTS_PATH = '/__livereload'
SCRIPT_TAG = f'<script src="{SCRIPT_PATH}" defer></script>'.encode()
# docker-compose.yaml mounts the repo's root .gitignore here. Its rules see app/
# as REPO_SUBDIR/, so anchored patterns keep their meaning from the repo root.
REPO_GITIGNORE = Path('/devtools-repo/.gitignore')
REPO_SUBDIR = 'app'
POLL_SECONDS = 0.5
KEEPALIVE_SECONDS = 15

CLIENT_JS = f"""\
(() => {{
  let first = null;
  new EventSource('{EVENTS_PATH}').onmessage = (event) => {{
    if (first === null) first = event.data;
    else if (event.data !== first) location.reload();
  }};
}})();
""".encode()


log = logging.getLogger(__name__)
warned = set()


def load_rules(gitignore, base):
    """Rules from one .gitignore, as (base, segments, anchored, dir_only).

    Only what this repo uses: basename globs, a trailing / (directories only) and
    a leading / (anchored to the .gitignore's directory). Lines using !, \\, **
    or a middle / without a leading one are skipped with a warning.
    """
    rules = []
    for line in gitignore.read_text().splitlines() if gitignore.is_file() else []:
        line = line.rstrip()
        pattern = line.strip('/')
        if not line or line.startswith('#'):
            continue
        if line[0] == '!' or '\\' in line or '**' in line or ('/' in pattern and line[0] != '/'):
            if (gitignore, line) not in warned:
                warned.add((gitignore, line))
                log.warning('live reload ignores unsupported .gitignore line in %s: %s', gitignore, line)
            continue
        rules.append((base, pattern.split('/'), line[0] == '/', line.endswith('/')))
    return rules


def matches(rule, parts, is_dir):
    base, segments, anchored, dir_only = rule
    rest = parts[len(base):]
    if parts[:len(base)] != base or not rest or (dir_only and not is_dir):
        return False
    if anchored:
        return len(rest) == len(segments) and all(map(fnmatchcase, rest, segments))
    return fnmatchcase(rest[-1], segments[0])


def ignored(rules, parts, is_dir):
    return any(matches(rule, parts, is_dir) for rule in rules)


def fingerprint(root):
    # Directory mtimes aren't used: creating a swap file changes them too. A
    # deletion or rename still shows, as an entry that disappears or moves.
    # Ignored directories are pruned, so nothing below them can be re-included,
    # the same as in git.
    rules = load_rules(REPO_GITIGNORE, ())
    entries = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel = (REPO_SUBDIR, *Path(dirpath).relative_to(root).parts)
        if '.gitignore' in filenames:
            rules += load_rules(Path(dirpath, '.gitignore'), rel)
        dirnames[:] = [d for d in dirnames if not ignored(rules, (*rel, d), True)]
        for name in filenames:
            if ignored(rules, (*rel, name), False):
                continue
            try:
                st = os.stat(os.path.join(dirpath, name))
            except FileNotFoundError:
                continue  # Deleted between listing and stat, or a dangling link.
            entries.append(f'{"/".join((*rel, name))}\0{st.st_mtime_ns}\0{st.st_size}')
    return hashlib.sha256('\n'.join(sorted(entries)).encode()).hexdigest()[:16]


class LiveReload:
    def __init__(self, wsgi_app, watch_root):
        self.wsgi_app = wsgi_app
        self.watch_root = Path(watch_root)
        self.boot_id = uuid.uuid4().hex

    def __call__(self, environ, start_response):
        path = environ.get('PATH_INFO')
        if path == SCRIPT_PATH:
            start_response('200 OK', [('Content-Type', 'text/javascript')])
            return [CLIENT_JS]
        if path == EVENTS_PATH:
            start_response('200 OK', [
                ('Content-Type', 'text/event-stream'),
                ('Cache-Control', 'no-cache'),
            ])
            return self.events()
        return self.inject(environ, start_response)

    def events(self):
        last_token, last_sent = None, 0.0
        while True:
            token = f'{self.boot_id}-{fingerprint(self.watch_root)}'
            now = time.monotonic()
            if token != last_token:
                yield f'data: {token}\n\n'.encode()
                last_token, last_sent = token, now
            elif now - last_sent > KEEPALIVE_SECONDS:
                # A comment line. Writing it is how a closed tab gets noticed.
                yield b': keepalive\n\n'
                last_sent = now
            time.sleep(POLL_SECONDS)

    def inject(self, environ, start_response):
        captured = {}

        def capture(status, headers, exc_info=None):
            captured['status'], captured['headers'] = status, headers
            return lambda data: None  # Flask never uses the legacy write().

        result = self.wsgi_app(environ, capture)
        try:
            body = b''.join(result)
        finally:
            if hasattr(result, 'close'):
                result.close()

        headers = captured['headers']
        content_type = next((v for k, v in headers if k.lower() == 'content-type'), '')
        if content_type.startswith('text/html') and b'</head>' in body:
            body = body.replace(b'</head>', SCRIPT_TAG + b'</head>', 1)
            headers = [(k, v) for k, v in headers if k.lower() != 'content-length']
            headers.append(('Content-Length', str(len(body))))
        start_response(captured['status'], headers)
        return [body]


app.wsgi_app = LiveReload(app.wsgi_app, app.root_path)
