// Palette de couleurs de la 0.9.2 dans Chrome (messages reels du plugin, check_092.py) : onglet puis panneau de Preparer.
// Clic sur une pastille -> palette (24 couleurs + « Personnalise… »), pas le selecteur du systeme ; une couleur
// choisie change le filament comme avant ; « Personnalise… » ouvre le selecteur (showPicker, sinon le clic passe) ;
// Entree ou Espace, fleches, Echap (retour a la pastille), clic a cote ; la palette reste dans la fenetre.
// Usage : node render_092.js <page.html> <panel.html> <dossier_donnees> <dossier_captures> [chemin_chrome]
const { chromium } = require('playwright-core');
const fs = require('fs'), path = require('path');
const [pageFile, panelFile, dataDir, outDir, chrome] = process.argv.slice(2);
const fail = (msg, x) => { console.error('ECHEC :', msg, x === undefined ? '' : JSON.stringify(x).slice(0, 1500)); process.exit(1); };
const load = n => JSON.parse(fs.readFileSync(path.join(dataDir, n)));
const texts = f => { const h = fs.readFileSync(f, 'utf-8'); return JSON.parse(h.slice(h.indexOf('var L=') + 6, h.indexOf(';\nvar nav'))); };
fs.mkdirSync(outDir, { recursive: true });
const ORANGE = '#E07437', RED = '#C12E1F', NAVY = '#0A2989', GREEN = '#00AE42';
const rowOf = (an, color) => an.files[0].slots.findIndex(s => !s.pad && String(s.color).slice(0, 7).toUpperCase() === color);
const PAL = ["#FFFFFF","#F7E6DE","#D1D3D5","#A6A9AA","#8E9089","#545454","#000000","#6F5034",
 "#EC008C","#F55A74","#9D2235","#C12E1F","#FF6A13","#FEC600","#F4EE2A","#E4BD68",
 "#BECF00","#00AE42","#3F8E43","#00B1B7","#0086D6","#0056B8","#0A2989","#5E43B7"];

const palInfo = pg => pg.evaluate(() => {
  const d = document.querySelector('.pal');
  if (!d) return null;
  const r = d.getBoundingClientRect(), a = document.activeElement;
  return { n: document.querySelectorAll('.pal').length, cols: [...d.querySelectorAll('.palc')].map(b => b.getAttribute('data-c')),
    on: [...d.querySelectorAll('.palc.on')].map(b => b.getAttribute('data-c')), custom: d.querySelector('.palx').textContent,
    focus: a && a.classList.contains('palc') ? a.getAttribute('data-c') : a && a.classList.contains('palx') ? 'palx' : a && a.tagName,
    box: [r.left, r.top, r.right, r.bottom], vw: document.documentElement.clientWidth, vh: document.documentElement.clientHeight,
    label: d.getAttribute('aria-label'), role: d.getAttribute('role') };
});
const inside = p => p.box[0] >= 0 && p.box[1] >= 0 && p.box[2] <= p.vw && p.box[3] <= p.vh;
const focused = pg => pg.evaluate(() => { const a = document.activeElement; return a && a.matches('input.pick') ? [...a.attributes].filter(x => /^data-/.test(x.name)).map(x => x.value).join(':') : a && a.tagName; });
// le clic d'une pastille est-il annule (pas de selecteur du systeme) ?
const prevented = (pg, css) => pg.evaluate(css => !document.querySelector(css).dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true })), css);

async function check(pg, where, T, pick, row, sentPlan) {
  const P0 = pick(row);
  const lab = (where === 'onglet' ? T.pick_color : T.pick_color + ' ' + (row + 1));
  // clic : palette, pas le selecteur
  await pg.click(P0);
  let p = await palInfo(pg);
  if (!p || p.n !== 1 || JSON.stringify(p.cols) !== JSON.stringify(PAL) || p.custom !== T.pal_custom || p.on.length || p.focus !== PAL[0] || p.role !== 'dialog' || p.label !== lab)
    fail(where + ' : palette ouverte au clic', p);
  if (!inside(p)) fail(where + ' : palette dans la fenêtre', p);
  await pg.waitForTimeout(150);
  await pg.screenshot({ path: path.join(outDir, where + '_palette.png') });
  // clic sur la meme pastille : ferme ; Echap : ferme et revient a la pastille
  await pg.click(P0);
  if (await palInfo(pg)) fail(where + ' : second clic sur la pastille, la palette se ferme');
  await pg.click(P0);
  await pg.keyboard.press('Escape');
  if (await palInfo(pg) || await focused(pg) !== '0:' + row) fail(where + ' : Échap ferme et revient à la pastille', await focused(pg));
  // clavier : Entree ou Espace sur la pastille ouvre, fleches
  await pg.keyboard.press('Enter');
  if (!(await palInfo(pg)) || (await palInfo(pg)).focus !== PAL[0]) fail(where + ' : Entrée ouvre la palette', await palInfo(pg));
  await pg.keyboard.press('Escape');
  if (await palInfo(pg) || await focused(pg) !== '0:' + row) fail(where + ' : Échap après Entrée', await focused(pg));
  await pg.keyboard.press('Space');
  p = await palInfo(pg);
  if (!p || p.focus !== PAL[0]) fail(where + ' : Espace ouvre la palette', p);
  for (const k of ['ArrowDown', 'ArrowRight', 'ArrowRight', 'ArrowRight']) await pg.keyboard.press(k);
  p = await palInfo(pg);
  if (p.focus !== RED) fail(where + ' : flèches', p.focus);
  await pg.keyboard.press('ArrowDown'); await pg.keyboard.press('ArrowDown');
  if ((await palInfo(pg)).focus !== 'palx') fail(where + ' : flèche bas jusqu\'à « Personnalisé »');
  await pg.keyboard.press('ArrowUp');
  if ((await palInfo(pg)).focus !== PAL[23]) fail(where + ' : flèche haut depuis « Personnalisé »');
  // choisir le rouge a la souris
  const nSent = await pg.evaluate(() => window.__sent.length);
  await pg.click('.pal .palc[data-c="' + RED + '"]');
  if (await palInfo(pg)) fail(where + ' : la palette se ferme après le choix');
  await pg.waitForTimeout(50);
  const v = await pg.evaluate(css => document.querySelector(css).value.toUpperCase(), P0);
  if (v !== RED) fail(where + ' : couleur choisie', v);
  if (await focused(pg) !== '0:' + row) fail(where + ' : la pastille garde le focus après le choix', await focused(pg));
  const plans = await pg.evaluate(n => window.__sent.slice(n).filter(m => m.command === 'plan'), nSent);
  if (!sentPlan(plans, RED)) fail(where + ' : plan envoyé avec la couleur choisie', plans);
  // rouvrir : la couleur actuelle est entouree et a le focus
  await pg.click(P0);
  p = await palInfo(pg);
  if (JSON.stringify(p.on) !== JSON.stringify([RED]) || p.focus !== RED) fail(where + ' : couleur actuelle entourée', p);
  // clic a cote : ferme sans rien changer
  await pg.mouse.click(5, 5);
  if (await palInfo(pg)) fail(where + ' : clic à côté ferme la palette');
  // « Personnalise… » : showPicker sur la pastille
  await pg.evaluate(() => { window.__shown = []; HTMLInputElement.prototype.showPicker = function () { window.__shown.push(this.value); }; });
  await pg.click(P0);
  await pg.click('.pal .palx');
  if (await palInfo(pg) || JSON.stringify(await pg.evaluate(() => window.__shown)) !== JSON.stringify([RED.toLowerCase()])) fail(where + ' : « Personnalisé… » ouvre le sélecteur', await pg.evaluate(() => window.__shown));
  // sans showPicker : le clic passe jusqu'a la pastille, non annule
  await pg.evaluate(css => { delete HTMLInputElement.prototype.showPicker; Object.defineProperty(HTMLInputElement.prototype, 'showPicker', { value: undefined, configurable: true });
    window.__through = []; document.querySelector(css).addEventListener('click', e => window.__through.push(e.defaultPrevented)); }, P0);
  await pg.click(P0);
  await pg.click('.pal .palx');
  if (JSON.stringify(await pg.evaluate(() => window.__through)) !== '[false]') fail(where + ' : sans showPicker, le clic passe à la pastille', await pg.evaluate(() => window.__through));
  if (await palInfo(pg)) fail(where + ' : sans showPicker, palette fermée');
  // le selecteur du systeme renvoie une couleur : comme avant
  await pg.evaluate(([css, c]) => { const e = document.querySelector(css); e.value = c; e.dispatchEvent(new Event('change', { bubbles: true })); }, [P0, GREEN]);
  await pg.waitForTimeout(50);
  if (await pg.evaluate(css => document.querySelector(css).value.toUpperCase(), P0) !== GREEN) fail(where + ' : couleur du sélecteur du système');
  // clic synthetique annule (pas de selecteur) ; palette rouverte puis redessin de la page : le choix va a la nouvelle pastille
  if (!(await prevented(pg, P0))) fail(where + ' : le clic d\'une pastille est annulé (pas de sélecteur du système)');
  if (!(await palInfo(pg))) fail(where + ' : palette ouverte par un clic');
  return P0;
}

(async () => {
  const browser = await chromium.launch({ executablePath: chrome || '/usr/bin/google-chrome', args: ['--no-sandbox'] });
  const bridge = () => {
    window.__sent = []; window.__handlers = [];
    window.orca = { postMessage: m => window.__sent.push(JSON.parse(JSON.stringify(m))), onMessage: f => window.__handlers.push(f), close: () => {} };
    window.__recv = m => window.__handlers.forEach(f => f(JSON.parse(JSON.stringify(m))));
  };
  const state = load('state.json'), hello = load('hello.json'), dragon = load('an_dragon.json'), pan = load('panel_an.json');
  const L = texts(pageFile), lang = state.lang, T = L[lang];
  if (!T.pal_custom) fail('texte pal_custom', lang);
  const LP = texts(panelFile);
  if (Object.keys(LP).some(k => !LP[k].pal_custom)) fail('panneau : texte pal_custom dans chaque langue');

  // ---- onglet
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1.5 });
  const errors = []; page.on('pageerror', e => errors.push(String(e)));
  await page.addInitScript(bridge);
  await page.goto('file://' + path.resolve(pageFile));
  await page.evaluate(() => document.fonts.ready);
  await page.evaluate(m => window.__recv(m), state);
  await page.evaluate(m => window.__recv(m), dragon);
  const OR = rowOf(dragon, ORANGE);
  if (OR < 0) fail('onglet : ligne orange du dragon');
  const tabPick = r => 'input.pick[data-cf="0"][data-cs="' + r + '"]';
  const tabPlan = (plans, c) => plans.some(m => m.files[0].slots[OR].color === c);
  const P0 = await check(page, 'onglet', T, tabPick, OR, tabPlan);
  // l'onglet redessine pendant que la palette est ouverte : le choix va a la pastille redessinee
  await page.evaluate(m => window.__recv(m), Object.assign({}, dragon, { relabel: true }));
  await page.click('.pal .palc[data-c="' + NAVY + '"]');
  await page.waitForTimeout(50);
  if (await page.evaluate(css => document.querySelector(css).value.toUpperCase(), P0) !== NAVY) fail('onglet : choix après redessin');
  const ch = await page.evaluate(() => document.querySelectorAll('#map .changed, .changed').length);
  if (!ch) fail('onglet : « couleur changée » affiché');
  // pastille tout en bas d'une fenetre basse : la palette s'ouvre au-dessus
  await page.setViewportSize({ width: 1280, height: 520 });
  await page.evaluate(css => document.querySelector(css).scrollIntoView({ block: 'end' }), P0);
  await page.waitForTimeout(100);
  await page.click(P0);
  const pb = await palInfo(page), ib = await page.evaluate(css => document.querySelector(css).getBoundingClientRect(), P0);
  if (!pb || !inside(pb) || pb.box[3] > ib.top || ib.bottom + 7 + (pb.box[3] - pb.box[1]) <= 520 - 6) fail('onglet : en bas de la fenêtre, palette au-dessus de la pastille', [pb && pb.box, ib]);
  await page.keyboard.press('Escape');
  await page.setViewportSize({ width: 1280, height: 900 });
  if (errors.length) fail('onglet : erreurs JavaScript', errors);

  // ---- panneau de Preparer
  const pg = await browser.newPage({ viewport: { width: 340, height: 900 }, deviceScaleFactor: 2 });
  const perr = []; pg.on('pageerror', e => perr.push(String(e)));
  await pg.addInitScript(bridge);
  await pg.goto('file://' + path.resolve(panelFile));
  await pg.evaluate(() => document.fonts.ready);
  await pg.evaluate(m => window.__recv(m), hello);
  await pg.evaluate(m => window.__recv(m), Object.assign({}, pan, { replay: true }));
  const POR = rowOf(pan, ORANGE);
  if (POR < 0) fail('panneau : ligne orange du dragon');
  const panPick = r => '#map input.pick[data-f="0"][data-s="' + r + '"]';
  const panPlan = (plans, c) => plans.some(m => m.files[0].slots[POR].pick === c || m.files[0].slots[POR].color === c);
  await check(pg, 'panneau', T, panPick, POR, panPlan);
  // le panneau redessine (aperçu) pendant que la palette est ouverte
  await pg.evaluate(() => { const b = document.querySelector('#map'); b.innerHTML = b.innerHTML; });
  await pg.click('.pal .palc[data-c="' + NAVY + '"]');
  await pg.waitForTimeout(50);
  if (await pg.evaluate(css => document.querySelector(css).value.toUpperCase(), panPick(POR)) !== NAVY) fail('panneau : choix après redessin');
  // palette dans la largeur du panneau (pastille a droite ou a gauche)
  await pg.click(panPick(POR));
  const pp = await palInfo(pg);
  if (!inside(pp)) fail('panneau : palette dans la largeur du panneau', pp);
  await pg.waitForTimeout(150);
  await pg.screenshot({ path: path.join(outDir, 'panneau_palette.png') });
  await pg.keyboard.press('Escape');
  if (perr.length) fail('panneau : erreurs JavaScript', perr);
  await browser.close();
})().catch(e => fail(String(e && e.stack || e)));
