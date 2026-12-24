/**
 * Showhow mailer. Sends "your guide is ready" emails from your Google account.
 *
 * 1. Paste this into a new project at https://script.google.com and save.
 * 2. Deploy > New deployment > Web app. Execute as: Me. Who has access: Anyone.
 * 3. Copy the web app URL into Showhow under Settings > Email.
 *
 * "Anyone" lets your server reach the script. It only sends when the key below matches, so keep this file private.
 */
const KEY = '__KEY__';

function doPost(e) {
  try {
    const m = JSON.parse(e.postData.contents);
    if (m.key !== KEY) return reply({ ok: false, error: 'wrong key' });
    if (MailApp.getRemainingDailyQuota() < 1) return reply({ ok: false, error: 'daily limit' });
    const images = {};
    Object.keys(m.images || {}).forEach(function (name) {
      images[name] = Utilities.newBlob(Utilities.base64Decode(m.images[name]), 'image/png', name + '.png');
    });
    MailApp.sendEmail({ to: m.to, subject: m.subject, body: m.text, htmlBody: m.html, name: 'Showhow', inlineImages: images });
    return reply({ ok: true });
  } catch (err) {
    return reply({ ok: false, error: 'could not send' });
  }
}

function reply(data) {
  return ContentService.createTextOutput(JSON.stringify(data)).setMimeType(ContentService.MimeType.JSON);
}
