"""Browser live reload for local development.

Enabled only when LIVE_RELOAD=1 (docker-compose.yaml sets it). The production
build (freeze.py) never sets it, so none of this reaches the deployed site.

The page loads /__livereload.js, which opens a Server-Sent Events stream at
/__livereload. The stream sends a token built from this process's boot ID and
the newest modification time under app/. The browser reloads when the token
changes:
  - A template, content, CSS or JS edit changes the modification time.
  - A .py edit makes Flask's debug reloader restart the process. The stream
    drops, EventSource reconnects on its own, and the new boot ID differs.

Both pieces come from the page's own origin, so the CSP needs no change: the
script is 'self', and EventSource falls under connect-src 'self'.
"""
import time
import uuid
from pathlib import Path

from flask import Response, url_for

WATCH_ROOT = Path(__file__).parent
SKIP_DIRS = {'__pycache__', 'build'}
POLL_SECONDS = 0.5
KEEPALIVE_SECONDS = 15

CLIENT_JS = """\
(() => {
  let first = null;
  const events = new EventSource('/__livereload');
  events.onmessage = (event) => {
    if (first === null) {
      first = event.data;
    } else if (event.data !== first) {
      location.reload();
    }
  };
})();
"""


def _latest_mtime():
    latest = WATCH_ROOT.stat().st_mtime_ns
    for path in WATCH_ROOT.rglob('*'):
        if SKIP_DIRS.intersection(path.relative_to(WATCH_ROOT).parts):
            continue
        # Directories count too: deleting or renaming a file changes its
        # directory's modification time.
        try:
            latest = max(latest, path.stat().st_mtime_ns)
        except FileNotFoundError:
            pass  # Deleted between listing and stat; the directory mtime covers it.
    return latest


def init(app):
    boot_id = uuid.uuid4().hex

    @app.context_processor
    def live_reload_script():
        return {'live_reload_src': url_for('livereload_js')}

    @app.route('/__livereload.js')
    def livereload_js():
        return Response(CLIENT_JS, mimetype='text/javascript')

    @app.route('/__livereload')
    def livereload_events():
        def stream():
            last_token = None
            last_sent = 0.0
            while True:
                token = f'{boot_id}-{_latest_mtime()}'
                now = time.monotonic()
                if token != last_token:
                    yield f'data: {token}\n\n'
                    last_token, last_sent = token, now
                elif now - last_sent > KEEPALIVE_SECONDS:
                    # A comment line. Writing it is how a closed tab gets noticed.
                    yield ': keepalive\n\n'
                    last_sent = now
                time.sleep(POLL_SECONDS)

        return Response(
            stream(),
            mimetype='text/event-stream',
            headers={'Cache-Control': 'no-cache'},
        )
