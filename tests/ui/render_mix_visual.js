// Captures du visuel « melange » (make_mix_visual.py) : fenetre de melange de l'orange (rouge + jaune), puis les lignes
// avec l'orange et le vert (bleu + jaune) en melange. Verifie les couleurs obtenues avec le melangeur de la page.
// Usage : node render_mix_visual.js <page.html> <dossier_donnees> <dossier_captures> <orange> <vert> [chemin_chrome]
const { chromium } = require('playwright-core');
const fs = require('fs'), path = require('path');
const [pageFile, dataDir, outDir, ORANGE, GREEN, chrome] = process.argv.slice(2);
const fail = (msg, x) => { console.error('ECHEC :', msg, x === undefined ? '' : JSON.stringify(x).slice(0, 1500)); process.exit(1); };
const load = n => JSON.parse(fs.readFileSync(path.join(dataDir, n)));
fs.mkdirSync(outDir, { recursive: true });
const pageText = fs.readFileSync(pageFile, 'utf-8');
eval(pageText.slice(pageText.indexOf('var MIXC='), pageText.indexOf('/* distance de deux couleurs')));
const rgb = h => 'rgb(' + [1, 3, 5].map(i => parseInt(h.substr(i, 2), 16)).join(', ') + ')';

(async () => {
  const browser = await chromium.launch({ executablePath: chrome || '/usr/bin/google-chrome', args: ['--no-sandbox'] });
  const pg = await browser.newPage({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1.5 });
  const errors = []; pg.on('pageerror', e => errors.push(String(e)));
  await pg.addInitScript(() => {
    window.__sent = []; window.__handlers = [];
    window.orca = { postMessage: m => window.__sent.push(JSON.parse(JSON.stringify(m))), onMessage: f => window.__handlers.push(f), close: () => {} };
    window.__recv = m => window.__handlers.forEach(f => f(JSON.parse(JSON.stringify(m))));
  });
  await pg.goto('file://' + path.resolve(pageFile));
  await pg.evaluate(() => document.fonts.ready);
  const state = load('state.json'), an = load('an.json');
  await pg.evaluate(m => window.__recv(m), state);
  await pg.evaluate(m => window.__recv(m), an);

  // place de chaque couleur du modele dans la liste
  const colOf = s => ((an.filaments.find(f => f.index == s.src[0]) || {}).color || '').slice(0, 7).toUpperCase();
  const slots = an.files[0].slots.map(colOf);
  const at = c => { const i = slots.indexOf(c.toUpperCase()); if (i < 0) fail('couleur absente : ' + c, slots); return i; };
  const R = at('#E53935'), Y = at('#FFE11A'), B = at('#1E5BD8'), O = at(ORANGE), G = at(GREEN);
  const pickComp = async (i, n) => {
    const k = await pg.evaluate(([i, n]) => { const b = [...document.querySelectorAll('.mixd .mxc[data-mi="' + i + '"]')].find(b => b.textContent == String(n));
      return b && b.getAttribute('data-k'); }, [i, n]);
    if (!k) fail('pastille ' + n + ' du filament ' + (i + 1));
    await pg.click('.mixd .mxc[data-mi="' + i + '"][data-k="' + k + '"]');
  };
  const share = v => pg.evaluate(v => { const r = document.querySelector('.mxrange'); r.value = v; r.dispatchEvent(new Event('input', { bubbles: true })); }, v);
  const effect = () => pg.evaluate(() => document.querySelector('.mixd .mxeff').style.background);
  const box = sel => pg.evaluate(sel => { const r = document.querySelector(sel).getBoundingClientRect(); return [r.left, r.top + scrollY, r.width, r.height]; }, sel);

  // 1. l'orange : rouge + jaune, moitie-moitie
  await pg.click('button.mxb[data-xf="0"][data-xs="' + O + '"]');
  await pickComp(0, R + 1); await pickComp(1, Y + 1); await share(50);
  const wantO = mixHex(['#E53935', '#FFE11A'], [50, 50]);
  if (await effect() != rgb(wantO)) fail('orange : effet obtenu', [await effect(), wantO]);
  await pg.waitForTimeout(150);
  const d = await box('.mixd');
  await pg.screenshot({ path: path.join(outDir, '16_melange_fenetre.png'), clip: { x: d[0], y: d[1], width: d[2], height: d[3] } });
  await pg.click('.mixd .mxok');

  // 2. le vert : bleu + jaune
  await pg.click('button.mxb[data-xf="0"][data-xs="' + G + '"]');
  await pickComp(0, B + 1); await pickComp(1, Y + 1); await share(50);
  await pg.click('.mixd .mxok');
  const plan = await pg.evaluate(() => { const p = window.__sent.filter(m => m.command === 'plan'); return p[p.length - 1].files[0].slots; });
  if (plan.filter(s => s.mix).length != 2) fail('deux mélanges dans le plan', plan);

  // 3. les lignes : de l'en-tete de la liste a la derniere ligne
  const rows = await pg.evaluate(() => { const t = [...document.querySelectorAll('#analysis .tr')]; const a = t[0].parentElement.getBoundingClientRect();
    const f = t[0].getBoundingClientRect(), l = t[t.length - 1].getBoundingClientRect();
    return [a.left, f.top + scrollY, a.width, l.bottom - f.top, t.filter(r => r.classList.contains('mxrow')).length]; });
  if (rows[4] != 2) fail('deux lignes en mélange', rows);
  await pg.screenshot({ path: path.join(outDir, '16_melange_lignes.png'), fullPage: true,
    clip: { x: rows[0] - 12, y: rows[1] - 8, width: rows[2] + 24, height: rows[3] + 16 } });
  if (errors.length) fail('erreurs JavaScript', errors);
  await browser.close();
})().catch(e => fail(String(e && e.stack || e)));
