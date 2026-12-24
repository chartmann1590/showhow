# Storage and backups

Showhow looks after its own disk space and can keep a copy of every guide in Google Drive. Admins find both under **Settings → Storage**.

## How space is kept free

Every ten minutes, and whenever a guide is finished or deleted, Showhow checks the disk. It starts freeing space when less than 15% is free, with a minimum of 3 GB and a maximum of 50 GB (less on very small disks). It stops as soon as there is enough again.

1. **Leftovers and exports.** Temporary files, and PDFs and ZIP files that can be made again.
2. **Videos that are safe in Google Drive.** The least recently used go first. Before removing one, Showhow asks Google for the checksum of the copy and compares it. These guides look the same as before, and their videos play straight from Google Drive.

Anything that exists only on your server is never removed. Without Google Drive, step 2 is skipped.

Below 5% free (at least 1 GB, at most 10 GB), new recordings are refused until there is room. Uploads that are under way pause and continue later.

## Alerts

Admins get a notification in Showhow, and by push or [email](email.md) if they turned those on, when:

- space is low and Showhow can't free enough by itself
- new recordings are paused because the disk is nearly full
- copies to Google Drive have failed for six hours, or the Google account is full or nearly full
- a video that is only in Google Drive can't be found there

A reminder follows every one to three days while the problem lasts.

## Connect Google Drive

A small Google Apps Script in your account lets Showhow save files. It asks for the `drive.file` permission, which only covers files it created itself. Videos go straight from your server to Google in pieces, so length doesn't matter and a dropped connection continues where it stopped. The first copy can take a while on a slow line: at 2 Mbit/s, 1 GB takes a little over an hour.

1. Sign in to Showhow as an admin and open **Settings → Storage**.
2. Open [a new Apps Script project](https://script.google.com/create). Use a separate project from the email script, so each has only the permission it needs.
3. Choose **Copy script**, replace everything in `Code.gs` with it, and save.
4. In the script's **Project Settings**, tick **Show "appsscript.json" manifest file in editor**. Back in the editor, open `appsscript.json`, replace everything in it with **Copy appsscript.json**, and save.
5. Choose **Deploy → New deployment → Web app**. Set **Execute as** to **Me** and **Who has access** to **Anyone**. Approve access when Google asks. For a personal script, Google may warn that the app isn't verified.
6. Paste the web app URL into Showhow and choose **Connect**.

## What is copied

A folder called **Showhow backup** holds one folder per guide with `video.mp4`, `captioned.mp4` and `guide.zip` (steps, screenshots, transcript and captions). Changes follow within minutes. Failed and unfinished recordings aren't copied.

Once a day a compressed copy of the database is added, and the latest 14 are kept. Keys, secrets and sign-ins are left out. Names, emails and hashed passwords are in it, so treat the folder as private.

Deleting a guide in Showhow moves its copy to the trash in Google Drive, where Google keeps it for 30 days.

**Don't delete the Showhow backup folder.** Some videos may exist only there. If it happens, restore it from the trash in Google Drive.

## Bring guides back

**Bring back missing guides** adds every guide that is in Google Drive but not on the server. Guides you have don't change. Videos stay in Google Drive and play from there.

On a new server:

1. Install Showhow and create the accounts, with the same email addresses as before. Guides whose owner isn't found go to the admin who restores them.
2. Open **the same script project** as before. A new project can't see the old files.
3. Copy the script from the new server into it, because the key is different, and deploy a **new version**.
4. Connect it under **Settings → Storage**, then choose **Bring back missing guides**.

Settings such as single sign-on and email have to be entered again.

## Troubleshooting

| Message | Fix |
| --- | --- |
| The script has a different key | Copy the script again, then **Deploy → Manage deployments → Edit → New version** |
| The script didn't answer | Check that access is set to **Anyone** and that the URL ends with `/exec` |
| The script is missing its settings file | Repeat step 4, then deploy a new version |
| Google Drive is full | Free up space in the Google account. Showhow continues by itself |

The reason for any problem is also in the server log, on lines that start with `storage:`.
