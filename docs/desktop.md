# Desktop app

**Contents:** [First launch](#first-launch) · [What it records](#what-it-records) · [While recording](#while-recording) · [Updates and problems](#updates-and-problems) · [Build it](#build-it)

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
- Where and when you click, inside that area, and where you let go after dragging something.
- *That* you typed and for how long, never which keys. Shortcuts such as Ctrl+S, and keys that write nothing (Enter, Escape, Delete, F1 to F12), are recorded by name.

Input is only watched while a recording is running and not paused. When recording a single window on a Mac, click positions aren't available and steps are found from the picture.

If the upload fails, the recording stays on your computer and is sent when the server is reachable again.

## While recording

A small control bar stays in front of everything else. It isn't part of the recording. There are other ways to finish too: open Showhow from the taskbar, tray or menu bar, or press the shortcut again.

The shortcut is `Alt+Shift+R` (`⌥⇧R` on a Mac). If another app already uses it, Showhow picks the next free one of `Ctrl+Alt+Shift+R` and `Ctrl+Shift+F9`. The **Start recording** button shows which one works.

The recording is written to disk as you go. If the app or the computer stops in the middle, Showhow keeps what it has and asks whether to make the guide or delete it when you open it again. With less than 0.5 GB of free space it finishes and saves by itself.

## Updates and problems

**Settings → About** shows your version and checks for a newer one. Updates come from your own server. Showhow also looks by itself about once an hour and tells you when there is one.

When something breaks, the app tells your Showhow server, so its admins can help. That includes the error, the app's version and your operating system, never your recordings, clicks or typing. Turn it off in **Settings**. The same details are in a log file on your computer, which **About → Show the log file** opens.

## Build it

```bash
cd desktop
npm ci
npm test
npm run test:app    # records your screen for a few seconds and breaks things on purpose
npm start
npm run dist:win    # on Windows
npm run dist:mac    # on a Mac
```

Pushing a tag such as `v1.1.0` runs every test in GitHub Actions, builds both, checks that the finished apps start, and only then publishes a release.
