# Configuration

Settings are environment variables, read from `/etc/showhow/showhow.env` or `.env` with Docker. Restart after changing them. Sign-in options are set in the app under **Settings → Sign-in**, and [email](email.md) under **Settings → Email**.

| Variable | Default | What it does |
| --- | --- | --- |
| `SHOWHOW_PUBLIC_URL` | `http://localhost:8080` | The address people open. Used for single sign-on. |
| `SHOWHOW_EXTRA_ORIGINS` | | Other addresses for the same server, comma separated |
| `SHOWHOW_HOST`, `SHOWHOW_PORT` | `127.0.0.1`, `8080` | Where the service listens |
| `SHOWHOW_TRUSTED_PROXIES` | `127.0.0.1` | Proxies whose forwarded headers are trusted |
| `SHOWHOW_DATA_DIR` | `./data` | Database, recordings and installers |
| `SHOWHOW_WEB_DIR` | `web/dist` | The built web app |
| `SHOWHOW_OLLAMA_URL` | `http://localhost:11434` | Ollama server |
| `SHOWHOW_VISION_MODEL` | `qwen3-vl:4b-instruct` | Looks at each moment |
| `SHOWHOW_TEXT_MODEL` | `qwen3:8b` | Writes the guide |
| `SHOWHOW_WHISPER_URL` | | whisper.cpp server for narration. Empty turns narration off. |
| `SHOWHOW_YOUTUBE` | `true` | Lets people make guides from YouTube links. The server then connects to YouTube. Set to `false` to turn it off |
| `SHOWHOW_MAX_UPLOAD_MB` | `20480` | Largest recording. An hour is roughly 2 to 4 GB |
| `SHOWHOW_AI_PATIENCE` | `7200` | Seconds to keep trying an AI server that is away before giving up |
| `SHOWHOW_MAX_STEPS` | `1000` | Most moments examined per recording. Long recordings get about 9 per minute. Closely related moments are joined, never dropped |
| `SHOWHOW_SESSION_DAYS` | `30` | How long a browser stays signed in |
| `SHOWHOW_DOWNLOADS_URL` | GitHub releases | Where to send people when no installers are hosted |
| `SHOWHOW_PUSH_CONTACT` | public URL | Contact given to push services, `https:` or `mailto:` |

## Choosing models

Any Ollama vision model that supports structured output works. The defaults fit in 6 GB of GPU memory because only one is loaded at a time.

| GPU memory | Vision | Writing |
| --- | --- | --- |
| 6 to 8 GB | `qwen3-vl:4b-instruct` | `qwen3:8b` |
| 12 to 16 GB | `qwen3-vl:8b-instruct` | `qwen3:14b` |
| 24 GB or more | `qwen3-vl:30b-a3b-instruct` | `qwen3:30b` |

Only the first row has been tested by this project. Showhow unloads its models when a guide is done, so it can share a GPU with other services.

## Narration

Run the [whisper.cpp server](https://github.com/ggml-org/whisper.cpp/tree/master/examples/server) and set `SHOWHOW_WHISPER_URL`. Showhow posts audio to `/inference` and accepts segments with `start`, `end` (seconds) and `text`. If it can't be reached, the guide is made without narration.
