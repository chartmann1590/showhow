/**
 * Showhow backup. Lets your Showhow server keep copies of guides in your Google Drive.
 *
 * It asks for one permission: to see and change the files it created itself. It can't see anything else in your Drive.
 * "Anyone" lets your server reach the script. It only answers when the key below matches, so keep this file private.
 */
const KEY = '__KEY__';

function doPost(e) {
  try {
    if (JSON.parse(e.postData.contents).key !== KEY) return reply({ ok: false, error: 'wrong key' });
    // A pass that works for about an hour. The server uses it to send files straight to Google.
    return reply({ ok: true, token: ScriptApp.getOAuthToken() });
  } catch (err) {
    return reply({ ok: false, error: 'not allowed' });
  }
}

function reply(data) {
  return ContentService.createTextOutput(JSON.stringify(data)).setMimeType(ContentService.MimeType.JSON);
}
