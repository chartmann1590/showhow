# Contributing

Issues and pull requests are welcome. For anything large, open an issue first.

## Set up

You need Python 3.11+, Node 22+, ffmpeg, and [Pango](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html) for PDFs. On Windows, run the server in WSL or Docker.

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e './server[dev]'
showhow serve                      # http://localhost:8080

cd web && npm ci && npm run dev    # http://localhost:5173, talks to the server above
cd desktop && npm ci && npm start
```

## Check your work

```bash
ruff check server && (cd server && pytest)
(cd web && npm run build)
(cd desktop && npm test && npm run test:app)   # test:app records your screen for a few seconds
```

Server tests run the real pipeline on a generated clip. Only the AI models are replaced, so no GPU is needed.

GitHub runs all of this for every pull request and again before every release, with the desktop app on real Windows and Mac machines.

`desktop/test/driver.js` drives the packaged app on a virtual Linux desktop with real mouse and keyboard input. Set `SHOWHOW_TEST` to a folder for screenshots, plus `SHOWHOW_SERVER`, `SHOWHOW_EMAIL` and `SHOWHOW_PASS`. It needs `xdotool`, ImageMagick and a compositor such as `picom`.

## Style

Keep interface text short, plain and in sentence case. The orange-red signal colour is for step numbers, highlights and recording. Nothing else.
