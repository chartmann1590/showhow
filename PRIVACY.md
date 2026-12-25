# Privacy policy

*Last updated: December 24, 2026*

Showhow is self-hosted software. Each installation is run by the person or organization that set it up (the **operator**). The operator decides who can use it and is responsible for the information in it. The people who develop Showhow don't receive any of your information: there is no telemetry, and the software doesn't report back to us. Error reports stay on the operator's server unless an admin chooses to post one on GitHub.

## What is stored

| Information | Why |
| --- | --- |
| Your name, email address and a scrambled (hashed) password, or your ID from a single sign-on provider | To sign you in |
| Your recordings, including narration if you turn it on | To make your guides |
| Where and when you click, that you typed, and shortcuts such as Ctrl+S. **Never which keys you type.** Desktop app only. | To find each step |
| Transcripts, screenshots, captions and finished guides | These are the guides you asked for |
| Signed-in browsers and devices, with when each was last used | So you can review them and sign them out |
| Errors in the app: what failed, the version, and your browser or operating system. Names, email addresses and web addresses are removed. | So the operator can fix problems |
| Notifications, a push address if you turn push on, and whether you want emails | To tell you when a guide is ready |

The server's own log records requests, including IP addresses, for security and troubleshooting. The operator decides how long to keep it.

Recordings show whatever was on your screen. Close anything private before you record.

## How recordings are analyzed

Recordings are analyzed by AI models on hardware the operator chose, using Ollama and whisper.cpp. Showhow doesn't send them to a cloud AI service, and doesn't use them to train AI.

## Who can see your guides

Only you can open them in the app, unless you create a share link. Anyone with that link can view and download the guide until you turn it off. Admins can't open your guides in the app, but whoever runs the server can reach its files.

## Other services

- **Push notifications** pass through your browser maker's push service, such as Google, Mozilla, Apple or Microsoft. The contents are encrypted.
- **Email notifications** are off until you turn them on. They pass through the operator's Google account and contain your name, email address, the guide's title, its length and a link. If a guide fails, they say why. They never include screenshots or steps.
- **Google Drive**: the operator can keep copies of all guides, including videos, transcripts and account names and emails, in their own Google Drive. When the server runs short of space, older videos may be kept only there. The script Showhow uses can't see other files in that account. Google handles the copies under its own policies.
- **Single sign-on** shares your name, email and ID from your provider with this server.
- **YouTube links**: if you paste one, this server downloads that video from YouTube, which sees the server's address and which video was requested, but not who you are. The operator can turn this off.
- **Hosting services** the operator uses, such as Cloudflare, handle traffic on its way to the server under their own policies.

## Cookies

Showhow uses one cookie to keep you signed in and, for up to ten minutes, a second one while you use single sign-on. Both are essential. There are no advertising or tracking cookies in Showhow.

## How long it is kept

- Recordings and guides stay until you delete them. Deleting removes the files from the server right away. A copy in Google Drive goes to its trash, usually within minutes, and Google empties that after 30 days.
- Unfinished uploads are removed after about two days.
- Error reports are removed after about 90 days, or when an admin clears them.
- Notifications are removed after about 60 days, and expired sign-ins are cleaned up.
- **Settings → You → Delete account** removes your account, recordings and guides.

Copies may remain in the operator's backups until those expire. Daily database copies in Google Drive are kept for about two weeks, then spend up to 30 days in its trash.

## Your choices

You can view, correct, download and delete your information in the app. Depending on where you live, you may have more legal rights. For those, or for any question about this installation, contact its operator.

Showhow isn't meant for children under 13.

## Changes

The date above shows when this policy last changed.
