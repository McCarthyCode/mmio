# mattmccarthy.io

Personal portfolio website for Matt McCarthy, a full-stack web developer based in Chicago, IL.

Built with Flask, HTML5, CSS3, and Bootstrap. Deployed to DigitalOcean App Platform as a static site.

## Stack

- **Frontend:** HTML5, CSS3, Bootstrap 5.3, Bootstrap Icons, Google Fonts
- **Backend:** Python Flask, rendered to static files at build time (`app/freeze.py`)
- **Container:** Docker, for local development
- **Infrastructure:** DigitalOcean App Platform static site (free tier) — rebuilds on
  every push to `main`, serves from its CDN, terminates TLS, and routes all custom
  domains natively

## Prerequisites

- [Docker](https://docs.docker.com/get-docker/) and [Docker Compose](https://docs.docker.com/compose/)
- [Python 3.11+](https://www.python.org/) (for testing and development)

## Development

### Running Locally

Clone the repository and run Docker Compose.

```bash
git clone https://github.com/mccarthycode/mmio.git
cd mmio
docker compose up
```

The site will be available at [http://localhost:8080](http://localhost:8080).

The page reloads itself in the browser whenever anything under `app/` changes:
templates, CSS, JavaScript, content or Python. Python edits also restart the
Flask debug server first. This comes from `dev/live_reload.py`, which Docker
Compose wraps around the app in development only. The site code and the
production build never use it.

To run in the background:

```bash
docker compose up -d
```

To stop:

```bash
docker compose down
```

## Deployment

See [docs/deployment.md](docs/deployment.md).

## License

This repository uses a dual license. See [LICENSE.md](LICENSE.md) for full terms.

### Content & Assets — All Rights Reserved

- `app/content/site.json`
- `app/static/demo-claude-code-starter.png`
- `app/static/favicon.ico`
- `app/static/headshot.jpg`
- `app/static/triangles_dark.svg`
- `app/static/triangles_light.svg`

Copyright © 2026 Matt McCarthy. All rights reserved.

### Code — MIT License

All other files

Copyright © 2026 Matt McCarthy. MIT license.
