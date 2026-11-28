// Browser smoke test for the Othello interface (optional; needs Node and Playwright).
// Start Othello with an empty data folder on port 8765, then run:
//   node tests/e2e/ui_smoke.js /path/to/screenshot-folder
// It creates an account, imports sample data, runs the pipeline through its
// checkpoints, writes and checks a story, visits every page and reports errors.
// End-to-end check of the Othello interface in a real browser.
const { chromium } = require('playwright');
const path = require('path');

const BASE = 'http://127.0.0.1:8765/';
const OUT = process.argv[2];
const ARTICLES = [
  'url,headline,published_at,outlet,language',
  'https://harbour-gazette.example/flood,Storm floods Portsmouth harbour as river bursts banks,2026-11-27T08:00:00Z,Harbour Gazette,en',
  'https://coastnews.example/flood-2,Portsmouth harbour flooded after heavy storm,2026-11-27T09:00:00Z,Coast News,en',
  'https://southdaily.example/evac,Evacuation ordered in Portsmouth as storm floods streets,2026-11-27T10:00:00Z,South Daily,en',
  'https://wire.example/flood,Storm floods Portsmouth harbour as river bursts its banks,2026-11-27T08:05:00Z,Wire Service,en',
  'https://capital.example/budget,Parliament passes budget after marathon debate,2026-11-27T08:30:00Z,Capital Times,en',
  'https://politics.example/budget,Budget approved by parliament in late-night vote,2026-11-27T11:00:00Z,Politics Now,en',
  'https://diario.example/tormenta,Tormenta inunda el puerto de Portsmouth,2026-11-27T09:30:00Z,Diario,es',
  'https://bakery.example/award,Local bakery wins national bread award,2026-11-27T12:00:00Z,Town Crier,en',
].join('\n');
const POSTS = [
  'platform,post_url,account_handle,posted_at,caption,transcript,public_figure',
  'tiktok,https://www.tiktok.com/@resident/video/1,@resident,2026-11-27T08:40:00Z,Water rising fast in Portsmouth harbour,,no',
  'x,https://x.com/mp_jones/status/2,@mp_jones,2026-11-27T11:30:00Z,Parliament finally passed the budget tonight,,yes',
  'tiktok,https://www.tiktok.com/@d/video/4,@d,2026-11-27T09:30:00Z,Look at this,the river burst its banks near the harbour in Portsmouth,',
].join('\n');

// A one-page PDF with a text layer, built by hand so the test needs no PDF library.
function tinyPdf(text) {
  const stream = `BT /F1 18 Tf 72 720 Td (${text}) Tj ET`;
  const objs = ['<< /Type /Catalog /Pages 2 0 R >>', '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>',
    `<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`, '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>'];
  let out = '%PDF-1.4\n';
  const offsets = [];
  objs.forEach((body, i) => { offsets.push(out.length); out += `${i + 1} 0 obj\n${body}\nendobj\n`; });
  const xref = out.length;
  out += `xref\n0 ${objs.length + 1}\n0000000000 65535 f \n`;
  offsets.forEach((off) => { out += `${String(off).padStart(10, '0')} 00000 n \n`; });
  out += `trailer\n<< /Size ${objs.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(out, 'latin1');
}

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1360, height: 900 } });
  const errors = [];
  page.on('console', (msg) => { if (msg.type() === 'error') errors.push(`console: ${msg.text()}`); });
  page.on('pageerror', (err) => errors.push(`pageerror: ${err.message}`));
  page.on('dialog', (d) => d.accept());
  page.on('response', (r) => { if (r.status() >= 400) errors.push(`HTTP ${r.status()} ${r.request().method()} ${r.url()}`); });
  const shot = async (name) => {
    const text = await page.locator('main').innerText().catch(() => '');
    if (/\b(null|undefined|NaN)\b/.test(text)) errors.push(`"null", "undefined" or "NaN" shown on ${name}`);
    await page.screenshot({ path: path.join(OUT, `${name}.png`), fullPage: true });
  };
  const step = (text) => console.log(`- ${text}`);

  await page.goto(BASE);
  await page.waitForSelector('text=Welcome to Othello');
  await shot('01-setup');
  await page.fill('input[autocomplete=username]', 'editor1');
  await page.fill('input[placeholder="Your name"]', 'Noel Tester');
  const pw = page.locator('input[type=password]');
  await pw.nth(0).fill('longpassword');
  await pw.nth(1).fill('longpassword');
  await page.click('button:has-text("Create account")');
  await page.waitForSelector('h1:has-text("Pipeline")');
  step('account created, pipeline page shown');
  await shot('02-pipeline-empty');

  await page.goto(`${BASE}#/sources`);
  await page.waitForSelector('h1:has-text("Sources")');
  const pasteBoxes = page.locator('textarea[placeholder="Or paste CSV text here"]');
  await pasteBoxes.nth(0).fill(ARTICLES);
  await page.locator('button:has-text("Import")').nth(0).click();
  await page.waitForSelector('text=8 new, 0 already known');
  await pasteBoxes.nth(1).fill(POSTS);
  await page.locator('button:has-text("Import")').nth(1).click();
  await page.waitForSelector('text=3 new, 0 already known');
  step('8 articles and 3 posts imported');
  // A picture drawn in the browser, saved as JPEG.
  const jpegUrl = await page.evaluate(() => {
    const c = document.createElement('canvas');
    c.width = 800; c.height = 500;
    const g = c.getContext('2d');
    g.fillStyle = '#35618f'; g.fillRect(0, 0, 800, 500);
    g.fillStyle = '#ffffff'; g.font = 'bold 56px sans-serif'; g.fillText('QUAY STREET', 200, 260);
    return c.toDataURL('image/jpeg', 0.9);
  });
  await page.locator('input[aria-label="Files to add"]').setInputFiles([
    { name: 'council-statement.pdf', mimeType: 'application/pdf', buffer: tinyPdf('Council opens two shelters near Portsmouth harbour') },
    { name: 'quay-street.jpg', mimeType: 'image/jpeg', buffer: Buffer.from(jpegUrl.split(',')[1], 'base64') },
  ]);
  await page.click('button:has-text("Add these files")');
  await page.waitForSelector('text=2 added, 0 already added, 0 not added');
  step('a PDF and a picture added for the readers');
  await shot('03-sources');

  await page.goto(`${BASE}#/pipeline`);
  await page.click('button:has-text("Run the whole pipeline")');
  for (let i = 0; i < 6; i += 1) {
    const which = await Promise.race([
      page.waitForSelector('button:has-text("Continue the run")', { timeout: 60000 }).then(() => 'paused'),
      page.waitForSelector('summary:has-text("Last run")', { timeout: 60000 }).then(() => 'done'),
    ]).catch(() => 'timeout');
    if (which !== 'paused') { step(`pipeline: ${which}`); break; }
    const msg = await page.locator('.job p').first().innerText();
    step(`paused: ${msg}`);
    if (i === 0) await shot('04-pipeline-paused');
    await page.click('button:has-text("Continue the run")');
    await page.waitForTimeout(1500);
  }
  await page.waitForTimeout(3000);
  await shot('05-pipeline-after');

  await page.goto(`${BASE}#/items?view=needs_entities`);
  await page.waitForSelector('h1:has-text("Processing")');
  await shot('06-processing-entities');

  await page.goto(`${BASE}#/items?view=files`);
  await page.waitForSelector('text=Council opens two shelters near Portsmouth harbour');
  const pictureCard = page.locator('article.card:has-text("quay-street.jpg")');
  const pictureStatus = await pictureCard.locator('.badge').nth(1).innerText();
  step(`PDF read automatically; the picture is "${pictureStatus}" (the picture model is not downloaded here)`);
  await shot('06b-files-and-readers');
  await pictureCard.locator('textarea').fill('A blue sign with the words QUAY STREET in white capital letters.');
  await pictureCard.locator('button:has-text("Save")').click();
  await page.waitForSelector('text=Saved. It is now used for matching and drafting.');
  await page.waitForSelector('article.card:has-text("quay-street.jpg") .badge:has-text("read")');
  step('picture described by hand, now marked as read');

  await page.goto(`${BASE}#/events`);
  await page.waitForSelector('h1:has-text("Events")');
  await shot('07-events');
  const firstEvent = page.locator('table a.headline').first();
  const eventTitle = await firstEvent.innerText();
  step(`opening event: ${eventTitle}`);
  await firstEvent.click();
  await page.waitForSelector('text=Independent');
  const acceptAll = page.locator('button:has-text("Accept all waiting matches")');
  await acceptAll.click();
  await page.waitForTimeout(800);
  const socialAccept = page.locator('section:has(h2:has-text("Social media posts")) button:has-text("Accept")');
  if (await socialAccept.count()) { await socialAccept.first().click(); await page.waitForTimeout(800); }
  await shot('08-event');

  await page.click('button:has-text("Start a story from this event")');
  await page.waitForSelector('text=Sources you can cite');
  for (let i = 0; i < 6; i += 1) {
    const cite = page.locator('button:has-text("Cite this")');
    if (!(await cite.count())) break;
    await cite.first().click();
    await page.waitForTimeout(700);
  }
  await page.fill('textarea[placeholder^="What should this story focus on"]', 'Focus on residents who had to leave their homes.');
  await page.check('input[name=angle-input][value=dictated]');
  await page.click('button:has-text("Save title and angle")');
  await page.waitForTimeout(800);
  const draft = 'Harbour flood forces evacuations\nThe storm flooded Portsmouth harbour on Friday morning [1]. ' +
    'Officials ordered an evacuation of nearby streets [2]. A resident posted that the water was rising fast [3].';
  await page.fill('textarea.editor', draft);
  await page.click('button:has-text("Save as a new version")');
  await page.waitForSelector('text=Version saved');
  await page.click('button:has-text("Check citations")');
  await page.waitForTimeout(800);
  await shot('09-story');
  await page.click('button:has-text("Mark draft as checked")');
  await page.click('.modal button:has-text("I have checked it")');
  await page.waitForSelector('text=checked by editor1');
  step('story drafted by hand, checked, still labelled a draft');
  const aiBtn = page.locator('button:has-text("Write a draft with AI")');
  if (await aiBtn.count()) {
    await aiBtn.click();
    const confirm = page.locator('.modal button:has-text("Write a draft")');
    if (await confirm.count()) await confirm.click();
    await page.waitForTimeout(6000);
    step('AI draft attempted (no local model is installed here, so an error message is expected)');
  }
  await shot('10-story-checked');
  const exportHref = await page.locator('a:has-text("Markdown")').getAttribute('href');
  const exported = await page.evaluate(async (href) => (await fetch(href)).text(), exportHref);
  step(`export starts with: ${exported.split('\n').slice(0, 3).join(' | ')}`);

  for (const [hash, name] of [['#/stories', '11-stories'], ['#/tuning', '12-tuning'], ['#/audit', '13-record'], ['#/settings', '14-settings']]) {
    await page.goto(BASE + hash);
    await page.waitForSelector('h1');
    await page.waitForTimeout(700);
    await shot(name);
  }
  await page.click('button:has-text("Verify the record")').catch(() => {});
  await page.goto(`${BASE}#/audit`);
  await page.click('button:has-text("Verify the record")');
  await page.waitForSelector('text=The record is intact');
  step('audit record verified as intact');

  await page.goto(`${BASE}#/tuning`);
  await page.fill('input[placeholder="November sample"]', 'First sample');
  await page.fill('input[type=number]', '20');
  await page.click('button:has-text("Build a test set")');
  await page.waitForSelector('text=Group name').catch(() => {});
  await page.waitForTimeout(800);
  await shot('15-tuning-set');

  await page.goto(`${BASE}#/settings`);
  await page.locator('a.button:has-text("View")').first().click();
  await page.waitForSelector('text=Presets cannot be changed');
  await shot('16-profile');

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`${BASE}#/pipeline`);
  await page.waitForTimeout(800);
  await shot('17-mobile-pipeline');

  const unique = [...new Set(errors)];
  console.log(unique.length ? `ERRORS (${errors.length}):\n${unique.join('\n')}` : 'No browser errors.');
  await browser.close();
})().catch((err) => { console.error('E2E FAILED:', err); process.exit(1); });
