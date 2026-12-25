# How it works

**Contents:** [The pipeline](#the-pipeline) · [Data](#data) · [Security](#security)

```mermaid
flowchart LR
  B[Browser recorder] -->|chunks| S
  D[Desktop app] -->|video + clicks| S
  S[Showhow server<br>FastAPI, SQLite] --> P[Pipeline]
  P --> F[ffmpeg]
  P --> O[Tesseract OCR]
  P --> W[whisper.cpp]
  P --> V[Vision model<br>Ollama]
  P --> T[Text model<br>Ollama]
  P --> G[Guide]
  G --> E[PDF, MP4, SRT, Markdown, link]
```

| Folder | Contents |
| --- | --- |
| `server/showhow` | API, sign-in, pipeline, exports (Python) |
| `web` | Web app and PWA (React, TypeScript, Vite) |
| `desktop` | Windows and macOS app (Electron) |
| `deploy` | Installer, systemd unit, example settings |

## The pipeline

Recordings are processed one at a time by a worker thread in `pipeline.py`. Every answer from the AI is saved as it arrives, so a job interrupted by a restart or an AI outage continues where it stopped.

1. **Prepare.** A video from a YouTube link is fetched first, at up to 1080p. The upload is converted to a constant-rate H.264 MP4, cropped to the chosen area, then deleted. Screen capture sends no frames while nothing moves, so the last picture is held until the time the recorder says it stopped.
2. **Listen.** If there's audible sound, whisper.cpp transcribes it with timings. Long narration is cut at quiet spots into pieces of about eight minutes.
3. **Find moments.** Small greyscale frames are compared with the last *settled* frame, so slow changes such as typing add up. Clicks from the desktop app are exact. Without them, the pointer is tracked: when only the pointer moves, two small blobs change, where it was and where it is. Its position when the screen changes shows what was clicked. When the app recorded the clicks, what changes by itself, such as a slideshow, is left out. Closely related moments are joined, such as clicking a field and typing in it. Long recordings get up to nine moments per minute, and what doesn't fit is joined to its neighbour, never dropped.
4. **Look.** For each moment the vision model gets one composed picture: a close-up before with the click circled, a close-up after, and the whole screen after. Vision models rescale their input to about a megapixel, so one sheet is twice as fast as two screenshots and keeps small labels readable. Typing gets its own kind of sheet: the same strip of the screen before and after, enlarged. What was typed is also read with Tesseract, because small vision models notice that something was typed but miss parts of it. In recordings with more than 150 moments, plain typing that was read with certainty skips the vision model. Without input from the desktop app, text only counts as typed when it is seen growing letter by letter (`keys.py`). Previews and lists show their text all at once, and a guide never says to type those. Typing that follows a click belongs to the same step, and is read at the seconds it was typed.
5. **Write.** The text model writes the overview, then merges and polishes steps in batches. It must say which notes each step came from. Unknown or repeated numbers are ignored and skipped notes are put back, so it can't invent or silently lose a step. Timings, screenshots and highlights always come from the recording, typed text that the writer leaves out is put back, and a step that says to type something nobody typed gets its original note back. When someone clicks through slides, files or folders, only the last choice stays. Guides of 25 steps or more are divided into titled sections. With more than 60 moments the smaller vision model does the writing, which is over twice as fast on a small GPU.
6. **Caption.** Captions are written as VTT and SRT and rendered into a bar added below the video.

All model output is requested as JSON against a schema.

### Long recordings

A 91-minute 1080p recording with 516 moments was used to test the limits, on a container with 4 cores and 2.5 GB of memory. Without the AI, conversion took 13 minutes and everything else 34. Memory peaked near 600 MB, its 267-page PDF took a minute, and the guide used 650 MB of disk. The AI adds about 13 seconds per moment on a 6 GB GPU.

Large PDFs are made in the background and the browser asks until they are ready, because proxies such as Cloudflare end requests that stay silent for about 100 seconds.

## Data

`showhow.db` holds accounts, sessions, guides and settings. Each recording has a folder with the MP4s, captions and `shots/`. Highlights are stored as positions and drawn on top, so they can be removed. Saves carry a revision number, so two open tabs can't overwrite each other.

## Storage

`storage.py` runs beside the pipeline. It frees space, sends alerts and copies guides through `drive.py`. The table `backups` holds the ID, checksum and size of each file in Google Drive, and `away=1` marks videos that are only there. Those are played by passing the browser's range requests on to Google, and brought back when editing needs them. See [Storage and backups](storage.md).

## Errors

The desktop app and the website send unexpected errors to `POST /api/problems`, and the server adds its own. `problems.py` removes names, addresses and keys, groups repeats, and tells admins. They are listed under **Settings → System**, where an admin can turn one into a GitHub issue. Nothing is sent to GitHub or the developers automatically.

## Security

- Passwords are hashed with Argon2id. Session tokens are random and stored only as hashes, in `HttpOnly`, `SameSite=Lax`, `Secure` cookies.
- Sign-in and pairing attempts are rate limited. Cross-site writes are refused by checking `Origin`.
- Desktop pairing follows the device authorization pattern (RFC 8628): the app never handles a password, each code works once and expires in ten minutes. The desktop token is encrypted with the system keychain.
- SSO uses PKCE, state and nonce, and verifies the ID token's signature, issuer and audience.
- YouTube links are reduced to the video's id, and the address is rebuilt from it, so a link can't point the server at anything else. The fetcher (yt-dlp) runs as a separate process without the server's settings, and never signs in. A weekly timer keeps it up to date.
- Uploads must be real WebM, MP4 or MOV files. The container format is pinned, so a crafted playlist can't make ffmpeg read other files.
- Guides belong to one person. Requests for someone else's return *not found*, for admins too. A share link exposes one guide and only the screenshots it still uses.
- Push messages are only sent to known browser push services.
- A strict Content Security Policy blocks inline and third-party scripts. Guide text is never treated as HTML.

Report vulnerabilities as described in [SECURITY.md](../SECURITY.md).
