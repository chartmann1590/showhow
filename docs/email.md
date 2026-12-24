# Email notifications

Showhow can email people when a guide is ready or needs attention. A small Google Apps Script sends the messages from your Google account, so there is no mail server to run and no email password to store.

## Connect Google

1. Sign in to Showhow as an admin and open **Settings → Email**.
2. Choose **Copy script**. It contains a private key made for your server.
3. Open [a new Apps Script project](https://script.google.com/create), replace everything in it with the script, and save.
4. Choose **Deploy → New deployment → Web app**. Set **Execute as** to **Me** and **Who has access** to **Anyone**. Approve access when Google asks. For a personal script, Google may warn that the app isn't verified.
5. Paste the web app URL into Showhow, turn on **Let people turn on email notifications**, and save.

## Turn it on for yourself

Open **Settings → Notifications** and turn on **Email me when a guide is ready**. **Send a test** shows what the emails look like. Everyone chooses for themselves, and it is off until they do.

## Good to know

- Emails come from the Google account that owns the script. Google limits how many it can send per day, and the limit depends on the account type.
- **Anyone** is needed so your server can reach the script. It only sends when the request carries your key.
- An email holds the person's name, the guide's title, its length and a link. Screenshots and steps are never included.
- If an email can't be sent, the guide isn't affected. The reason is in the server log on a line that starts with `mail:`.

## Troubleshooting

| Message | Fix |
| --- | --- |
| The script has a different key | Copy the script again, then **Deploy → Manage deployments → Edit → New version** |
| The script didn't answer | Check that access is set to **Anyone** and that the URL ends with `/exec` |
| Google's daily email limit was reached | Wait a day |
