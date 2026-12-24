# Desktop app

**Contents:** [First launch](#first-launch) · [What it records](#what-it-records) · [Build it](#build-it)

For Windows 10 and 11 (64-bit) and macOS 13 or later (Apple silicon and Intel). Download it from your server's *Desktop app* page or from [releases](https://github.com/chartmann1590/showhow/releases).

## First launch

The installers aren't signed with paid developer certificates yet.

- **Windows** may say *Windows protected your PC*. Choose **More info**, then **Run anyway**.
- **macOS** blocks the first launch. Open **System Settings → Privacy & Security** and choose **Open Anyway**.

Enter your server's address and choose **Sign in with your browser**. Check that the browser shows the same code, then choose **Connect**. This works with passwords and single sign-on, and the app never sees your password.

### macOS permissions

- **Screen Recording** is required. Restart the app after allowing it.
- **Accessibility** lets the app see clicks. Without it, recording still works and steps are found from the picture instead.

After an update macOS may ask again, because the app has no paid signature.

## What it records

- The screen, window or area you chose. An area is cropped **on your computer**: nothing outside it is saved or sent.
- Where and when you click, inside that area.
- *That* you typed and for how long, never which keys. Shortcuts such as Ctrl+S and the Enter key are recorded by name.

Input is only watched while a recording is running and not paused. When recording a single window on a Mac, click positions aren't available and steps are found from the picture.

If the upload fails, the recording stays on your computer and is sent when the server is reachable again.

## Build it

```bash
cd desktop
npm ci
npm test
npm start
npm run dist:win    # on Windows
npm run dist:mac    # on a Mac
```

Pushing a tag such as `v1.0.1` builds both in GitHub Actions and publishes a release.
