/**
 * Lets the online app send its alerts from this Gmail account.
 * Free hosting blocks normal mail sending, but it can call this script over the web.
 *
 * 1. Choose "setup" at the top and press Run. Allow the permission. Copy the key from the log.
 * 2. Deploy > New deployment > Web app. Execute as: Me. Who has access: Anyone.
 *
 * "Anyone" only means the address can be reached. Without the key, nothing is sent.
 */
function setup() {
  const store = PropertiesService.getScriptProperties();
  if (!store.getProperty('KEY')) store.setProperty('KEY', (Utilities.getUuid() + Utilities.getUuid()).replace(/-/g, ''));
  console.log('Emails this account can still send today: ' + MailApp.getRemainingDailyQuota());
  console.log('Copy this into Render as MAIL_SCRIPT_KEY:');
  console.log(store.getProperty('KEY'));
}

function doGet() { return reply({ ok: true, about: 'InvoSync alerts are ready' }); }

function doPost(e) {
  try {
    const m = JSON.parse(e.postData.contents), key = PropertiesService.getScriptProperties().getProperty('KEY');
    if (!key || m.key !== key) return reply({ ok: false, error: 'The key does not match. Copy MAIL_SCRIPT_KEY again.' });
    const to = (m.to || []).filter(String);
    if (!to.length || to.length > 5 || !m.subject || !m.text) return reply({ ok: false, error: 'The message is not complete.' });
    const lock = LockService.getScriptLock(); lock.waitLock(20000);
    try {
      const sent = CacheService.getScriptCache();   // the same message is never sent twice, even if the app asks again
      if (m.id && sent.get(m.id)) return reply({ ok: true, repeat: true });
      if (MailApp.getRemainingDailyQuota() < to.length) return reply({ ok: false, error: 'The daily Gmail limit has been reached.' });
      MailApp.sendEmail({ to: to.join(','), subject: String(m.subject), body: String(m.text), name: 'InvoSync' });
      if (m.id) sent.put(m.id, '1', 21600);
    } finally { lock.releaseLock(); }
    return reply({ ok: true });
  } catch (err) { return reply({ ok: false, error: 'The Google script stopped: ' + err.message }); }
}

function reply(x) { return ContentService.createTextOutput(JSON.stringify(x)).setMimeType(ContentService.MimeType.JSON); }
