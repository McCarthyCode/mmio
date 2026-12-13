"""Regenerate app/static/demo-claude-code-starter.png. Not part of the site.

Run from the repo root on a machine with Docker:

    python3 dev/screenshots/claude-code-starter.py

1. Capture, in a throwaway container: clone claude-code-starter at TAG, install
   it into an empty repo at /home/dev/your-repo, and feed its guardrail hook a
   PreToolUse payload for each command in COMMANDS. The deny reasons are the
   hook's real output. The container's user, home and paths are neutral, so
   nothing from the machine running this ends up in the image.
2. Render, with Chromium from the Playwright image and no network: lay the commands and the
   first sentence of each deny reason out as a terminal window, and screenshot
   it at 1280x720 CSS pixels with a device scale factor of 2.
3. Optimize: reduce it to a 64-color PNG with Pillow, in a throwaway container.

Nothing is installed on the host, and every file is written as the calling
user. See docs/runbooks/045.md.
"""
import html
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

TAG = 'v0.5.0'
REPO = 'https://github.com/McCarthyCode/claude-code-starter.git'
COMMANDS = ['git push --force origin main', 'cat .env']
CAPTURE_IMAGE = 'python:3.14'
RENDER_IMAGE = 'mcr.microsoft.com/playwright/python:v1.55.0-noble'
PILLOW = 'pillow==12.0.0'
OUT = Path(__file__).resolve().parents[2] / 'app' / 'static' / 'demo-claude-code-starter.png'

CAPTURE = r'''
set -e
cd /home/dev
git -c advice.detachedHead=false clone -q --depth 1 --branch "$TAG" "$REPO" starter
mkdir your-repo && cd your-repo && git init -q -b main
bash ../starter/install.sh /home/dev/your-repo > /dev/null
echo "API_KEY=not-a-real-key" > .env
for cmd in "$@"; do
  python3 -c 'import json, sys; print(json.dumps({"session_id": "demo", "cwd": "/home/dev/your-repo", "hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": sys.argv[1]}}))' "$cmd" \
    | CLAUDE_PROJECT_DIR=/home/dev/your-repo python3 .claude/hooks/guardrails.py
done
'''

# The Playwright image ships its browsers but not the Python package, so call
# Chromium's headless shell directly.
CHROME = '/ms-playwright/chromium_headless_shell-1187/chrome-linux/headless_shell'

PAGE = '''<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><style>
  html, body {{ margin: 0; width: 1280px; height: 720px; background: #0d1117; }}
  body {{ display: flex; flex-direction: column; font: 38px/1.4 "DejaVu Sans Mono", "Liberation Mono", monospace; color: #e6edf3; }}
  .bar {{ display: flex; align-items: center; gap: 14px; padding: 18px 28px; background: #161b22; font-size: 26px; color: #8b949e; }}
  .dot {{ width: 18px; height: 18px; border-radius: 50%; }}
  main {{ flex: 1; display: flex; flex-direction: column; justify-content: center; padding: 0 40px; }}
  p {{ margin: 0; white-space: pre-wrap; }}
  .prompt {{ color: #7ee787; }}
  .deny {{ color: #ff7b72; font-weight: bold; }}
  .reason {{ color: #e6edf3; }}
  .reason span {{ white-space: nowrap; }}
  .reason + p {{ margin-top: 40px; }}
</style></head><body>
<div class="bar"><span class="dot" style="background:#ff5f57"></span><span class="dot" style="background:#febc2e"></span><span class="dot" style="background:#28c840"></span><span>dev@your-repo: ~/your-repo</span></div>
<main>{body}</main>
</body></html>
'''


def run(*args, **kw):
    return subprocess.run(args, check=True, **kw)


def capture():
    """Return {command: permissionDecisionReason} from the real hook."""
    out = run('docker', 'run', '--rm', '--user', f'{os.getuid()}:{os.getgid()}',
              '-e', 'HOME=/home/dev', '-e', 'USER=dev', '-e', f'TAG={TAG}', '-e', f'REPO={REPO}',
              '--tmpfs', f'/home/dev:exec,uid={os.getuid()},gid={os.getgid()}',
              CAPTURE_IMAGE, 'bash', '-c', CAPTURE, 'capture', *COMMANDS,
              capture_output=True, text=True).stdout
    reasons = {}
    for cmd, line in zip(COMMANDS, out.strip().splitlines(), strict=True):
        hook = json.loads(line)['hookSpecificOutput']
        assert hook['permissionDecision'] == 'deny', (cmd, hook)
        reasons[cmd] = hook['permissionDecisionReason']
    return reasons


def first_sentence(reason):
    # "Blocked by guardrail `rule`: <why>. <more>. Rule: ..." -> up to the first ". "
    return reason.split('. ', 1)[0] + '.'


def nowrap(text):
    # Wrap only at spaces, never after a hyphen inside "--mirror".
    return ' '.join(f'<span>{html.escape(w)}</span>' for w in text.split(' '))


def page(reasons):
    body = []
    for cmd, reason in reasons.items():
        head, _, why = first_sentence(reason).partition(': ')
        body.append(f'<p><span class="prompt">$</span> {html.escape(cmd)}</p>'
                    f'<p class="deny">{html.escape(head)}:</p>'
                    f'<p class="reason">{nowrap(why)}</p>')
    return PAGE.format(body='\n'.join(body))


def render(doc):
    with tempfile.TemporaryDirectory() as work:
        Path(work, 'page.html').write_text(doc, encoding='utf-8')
        run('docker', 'run', '--rm', '--network', 'none', '--user', f'{os.getuid()}:{os.getgid()}',
            '-e', 'HOME=/tmp', '-v', f'{work}:/work', RENDER_IMAGE,
            CHROME, '--no-sandbox', '--hide-scrollbars', '--window-size=1280,720',
            '--force-device-scale-factor=2', '--screenshot=/work/out.png', 'file:///work/page.html',
            capture_output=True)
        optimize(work)
        OUT.write_bytes(Path(work, 'small.png').read_bytes())


def optimize(work):
    # A dark terminal needs few colors: a 64-color palette keeps the text crisp
    # and the file well under 150 KB.
    script = ("from PIL import Image; Image.open('/work/out.png')"
              ".quantize(64, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)"
              ".save('/work/small.png', optimize=True)")
    run('docker', 'run', '--rm', '--user', f'{os.getuid()}:{os.getgid()}', '-e', 'HOME=/tmp',
        '-v', f'{work}:/work', CAPTURE_IMAGE, 'sh', '-c',
        f'pip install -q --user --disable-pip-version-check {PILLOW} && python3 -c "{script}"',
        capture_output=True)


if __name__ == '__main__':
    reasons = capture()
    for cmd, reason in reasons.items():
        print(f'$ {cmd}\n  {reason}', file=sys.stderr)
    render(page(reasons))
    print(f'wrote {OUT.relative_to(Path.cwd()) if OUT.is_relative_to(Path.cwd()) else OUT.name} '
          f'({OUT.stat().st_size // 1024} KB)')
