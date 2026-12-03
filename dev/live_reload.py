"""Browser live reload for local development. Not part of the site.

docker-compose.yaml runs `flask --app /devtools/live_reload.py run --debug`, so
this wraps the real app in the dev container only. app/ and the production build
(app/freeze.py) never import it.

The wrapper adds <script src="/__livereload.js"> to HTML responses. That script
opens a Server-Sent Events stream at /__livereload, which sends a token built
from this process's boot ID and the newest modification time under app/. The
page reloads when the token changes:
  - Template, content, CSS or JS edits change the modification time.
  - A .py edit makes Flask's debug reloader restart the process. The stream
    drops, EventSource reconnects on its own, and the new boot ID differs.

Both pieces come from the page's own origin, so the page's CSP allows them
('self') and stays enforced in development.
"""
import time
import uuid
from pathlib import Path

from app import app

SCRIPT_PATH = '/__livereload.js'
EVENTS_PATH = '/__livereload'
SCRIPT_TAG = f'<script src="{SCRIPT_PATH}" defer></script>'.encode()
SKIP_DIRS = {'__pycache__', 'build'}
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


def latest_mtime(root):
    # Directories count too: deleting or renaming a file changes its
    # directory's modification time.
    latest = root.stat().st_mtime_ns
    for path in root.rglob('*'):
        if SKIP_DIRS.intersection(path.relative_to(root).parts):
            continue
        try:
            latest = max(latest, path.stat().st_mtime_ns)
        except FileNotFoundError:
            pass  # Deleted between listing and stat; the directory mtime covers it.
    return latest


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
            token = f'{self.boot_id}-{latest_mtime(self.watch_root)}'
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
