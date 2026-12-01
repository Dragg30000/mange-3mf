// Apercu des couleurs de la 0.9.0 dans Chrome (messages reels du plugin, check_090.py) : onglet puis panneau de Preparer.
// La vignette de chaque plaque repeinte avec tes couleurs (couleur choisie, fusion, plan venu de l'autre cote),
// « Couleurs du modele » / « Tes couleurs », en grand au clic (Echap ferme). Vignette sans lumiere absente
// (PrusaSlicer) : filaments devines. Pas de vignette (CAO) : les pastilles prennent tes couleurs.
// Usage : node render_090.js <page.html> <panel.html> <dossier_donnees> <dossier_captures> [chemin_chrome]
const { chromium } = require('playwright-core');
const fs = require('fs'), path = require('path');
const [pageFile, panelFile, dataDir, outDir, chrome] = process.argv.slice(2);
const fail = (msg, x) => { console.error('ECHEC :', msg, x === undefined ? '' : JSON.stringify(x).slice(0, 1500)); process.exit(1); };
const load = n => JSON.parse(fs.readFileSync(path.join(dataDir, n)));
const texts = f => { const h = fs.readFileSync(f, 'utf-8'); return JSON.parse(h.slice(h.indexOf('var L=') + 6, h.indexOf(';\nvar nav'))); };
const cap = s => s.charAt(0).toUpperCase() + s.slice(1);
fs.mkdirSync(outDir, { recursive: true });
const ORANGE = '#E07437', YELLOW = '#FEEB57', BLUE = '#2F7DE1', GREEN = '#22B04B';

// pixels d'une image a peu pres de chaque couleur (ombree : k × couleur, k de 0,35 a 1,1)
async function stats(pg, sel, cols) {
  return pg.evaluate(async ([sel, cols]) => {
    const im = document.querySelector(sel);
    if (!im) return null;
    if (!im.complete || !im.naturalWidth) await new Promise(r => { im.onload = r; setTimeout(r, 3000); });
    const c = document.createElement('canvas'); c.width = im.naturalWidth; c.height = im.naturalHeight;
    const x = c.getContext('2d'); x.drawImage(im, 0, 0); const d = x.getImageData(0, 0, c.width, c.height).data;
    const rgb = cols.map(h => [1, 3, 5].map(i => parseInt(h.substr(i, 2), 16))), n = rgb.map(() => 0);
    for (let i = 0; i < d.length; i += 4) {
      if (d[i + 3] < 250) continue;
      rgb.forEach((q, j) => {
        const qq = q[0] * q[0] + q[1] * q[1] + q[2] * q[2], k = (d[i] * q[0] + d[i + 1] * q[1] + d[i + 2] * q[2]) / qq;
        if (k < .35 || k > 1.1) return;
        if (Math.hypot(d[i] - k * q[0], d[i + 1] - k * q[1], d[i + 2] - k * q[2]) < 20) n[j]++;
      });
    }
    return n;
  }, [sel, cols]);
}
const src = (pg, sel) => pg.evaluate(sel => { const e = document.querySelector(sel); return e && e.getAttribute('src'); }, sel);
const srcs = (pg, sel) => pg.evaluate(sel => [...document.querySelectorAll(sel)].map(e => e.getAttribute('src')), sel);
// la vignette a change (le moteur repeint en arriere-plan)
const changed = (pg, sel, old) => pg.waitForFunction(([sel, old]) => { const e = document.querySelector(sel); return e && e.getAttribute('src') && e.getAttribute('src') !== old; }, [sel, old], { timeout: 8000 })
  .catch(() => fail('la vignette ' + sel + ' n\'a pas changé'));
const setPick = (pg, css, c) => pg.evaluate(([css, c]) => { const e = document.querySelector(css); e.value = c; e.dispatchEvent(new Event('change', { bubbles: true })); }, [css, c]);
const rowOf = (an, color) => an.files[0].slots.findIndex(s => !s.pad && String(s.color).slice(0, 7).toUpperCase() === color);

(async () => {
  const browser = await chromium.launch({ executablePath: chrome || '/usr/bin/google-chrome', args: ['--no-sandbox'] });
  const bridge = () => {
    window.__sent = []; window.__handlers = [];
    window.orca = { postMessage: m => window.__sent.push(JSON.parse(JSON.stringify(m))), onMessage: f => window.__handlers.push(f), close: () => {} };
    window.__recv = m => window.__handlers.forEach(f => f(JSON.parse(JSON.stringify(m))));
  };
  const state = load('state.json'), hello = load('hello.json'), pan = load('panel_an.json'), synth = load('synth.json');
  const dragon = load('an_dragon.json'), litOnly = load('an_lit_only.json'), none = load('an_none.json'), multi = load('an_multi.json');
  const L = texts(pageFile), lang = state.lang, T = L[lang];
  if (!dragon.plates[0].pv.lit || !dragon.plates[0].pv.flat || !litOnly.plates[0].pv.lit || litOnly.plates[0].pv.flat || Object.keys(none.plates[0].pv).length)
    fail('vignettes envoyées par le plugin', [dragon, litOnly, none].map(a => Object.keys(a.plates[0].pv)));

  // ---- onglet : le dragon
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1.5 });
  const errors = []; page.on('pageerror', e => errors.push(String(e)));
  await page.addInitScript(bridge);
  await page.goto('file://' + path.resolve(pageFile));
  await page.evaluate(() => document.fonts.ready);
  const recv = m => page.evaluate(m => window.__recv(m), m);
  await recv(state);
  await recv(dragon);
  const IMG = '#plates img.pvi[data-pv="0"]', OR = rowOf(dragon, ORANGE), YE = rowOf(dragon, YELLOW);
  if (OR < 0 || YE < 0) fail('onglet : lignes orange et jaune du dragon', dragon.files[0].slots.map(s => s.color));
  if (await page.evaluate(() => document.getElementById('plates').className) !== 'plates pv1') fail('onglet : une plaque, grande vignette (pv1)');
  await changed(page, IMG, dragon.plates[0].pv.lit);       // vignette du modele, cadree
  const orig = await src(page, IMG);
  if (await src(page, '#thumb img.pvi') !== orig) fail('onglet : vignette de l\'en-tête = celle de la plaque');
  if (await page.evaluate(() => document.getElementById('pvTog').innerHTML) !== '') fail('onglet : pas de bouton « ' + T.pv_model + ' » tant que rien ne change');
  const s0 = await stats(page, IMG, [ORANGE, BLUE, YELLOW]);
  if (s0[0] < 5000 || s0[1] > 50) fail('onglet : dragon orange au départ', s0);
  // orange -> bleu
  await setPick(page, 'input.pick[data-cf="0"][data-cs="' + OR + '"]', BLUE);
  await changed(page, IMG, orig);
  const blueSrc = await src(page, IMG), s1 = await stats(page, IMG, [ORANGE, BLUE, YELLOW]);
  if (s1[1] < s0[0] * 0.7 || s1[0] > s0[0] * 0.05 || Math.abs(s1[2] - s0[2]) > s0[2] * 0.05) fail('onglet : l\'orange devient bleu, le jaune ne bouge pas', { s0, s1 });
  if (await src(page, '#thumb img.pvi') !== blueSrc) fail('onglet : l\'en-tête suit');
  const tog = await page.evaluate(() => [...document.querySelectorAll('#pvTog button.pvo')].map(b => [b.textContent, b.classList.contains('on'), b.getAttribute('aria-pressed')]));
  if (JSON.stringify(tog) !== JSON.stringify([[T.pv_model, false, 'false'], [T.pv_mine, true, 'true']])) fail('onglet : boutons « ' + T.pv_model + ' » / « ' + T.pv_mine + ' »', tog);
  const dots = await page.evaluate(() => [...document.querySelectorAll('#plates .ds .dot')].map(d => d.style.background));
  if (!dots.includes('rgb(47, 125, 225)') || dots.includes('rgb(224, 116, 55)')) fail('onglet : pastilles de la plaque avec tes couleurs', dots);
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(outDir, '1_onglet_apercu.png') });
  await page.locator('#platesWrap').screenshot({ path: path.join(outDir, '1b_plaques.png') });
  // « Couleurs du modele » puis « Tes couleurs »
  await page.click('#pvTog button[data-pb="1"]');
  if (await src(page, IMG) !== orig) fail('onglet : « ' + T.pv_model + ' » remet la vignette du modèle');
  if (!(await page.evaluate(() => document.activeElement && document.activeElement.getAttribute('data-pb'))) === '1') fail('onglet : le bouton garde le focus');
  if (!(await page.evaluate(() => [...document.querySelectorAll('#plates .ds .dot')].map(d => d.style.background))).includes('rgb(224, 116, 55)')) fail('onglet : pastilles du modèle');
  await page.click('#pvTog button[data-pb="0"]');
  if (await src(page, IMG) !== blueSrc) fail('onglet : « ' + T.pv_mine + ' » revient à tes couleurs (déjà prête)');
  // en grand
  await page.click('#plates button.pvb[data-pv="0"]');
  const big = await page.evaluate(() => ({ open: !document.getElementById('pvDlg').classList.contains('hidden'), title: document.getElementById('pvTitle').textContent,
    src: document.getElementById('pvImg').getAttribute('src'), leg: [...document.querySelectorAll('#pvLeg span')].map(s => s.textContent), ar: document.querySelectorAll('#pvLeg .ar').length,
    tog: document.querySelectorAll('#pvTog2 button.pvo').length, note: document.querySelector('#pvDlg p').textContent, focus: document.activeElement && document.activeElement.id }));
  const nm = dragon.plates[0].name, title = cap(T.plate1) + ' 1' + (nm && !/^(plaque|plate)\s*\d+$/i.test(nm) ? ' · ' + nm : '');
  if (!big.open || big.title !== title || big.src !== blueSrc || big.leg.length !== 4 || big.ar !== 1 || big.tog !== 2 || big.note !== T.pv_note || big.focus !== 'pvX')
    fail('onglet : en grand (titre « ' + title + ' », image, légende avec une flèche, boutons, note, focus sur ✕)', Object.assign(big, { src: big.src === blueSrc }));
  await page.waitForTimeout(300);
  await page.screenshot({ path: path.join(outDir, '2_onglet_en_grand.png') });
  await page.click('#pvTog2 button[data-pb="1"]');
  if (await src(page, '#pvImg') !== orig || await src(page, IMG) !== orig) fail('onglet : « ' + T.pv_model + ' » en grand aussi');
  await page.click('#pvTog2 button[data-pb="0"]');
  await page.keyboard.press('Escape');
  const closed = await page.evaluate(() => ({ hidden: document.getElementById('pvDlg').classList.contains('hidden'), focus: document.activeElement && document.activeElement.classList.contains('pvb') }));
  if (!closed.hidden || !closed.focus) fail('onglet : Échap ferme et rend le focus à la vignette', closed);
  await page.click('#plates button.pvb[data-pv="0"]');
  await page.mouse.click(5, 5);
  if (!(await page.evaluate(() => document.getElementById('pvDlg').classList.contains('hidden')))) fail('onglet : un clic à côté ferme');
  // couleur du modele remise : plus de bouton
  await page.click('#analysis a.reset[data-rf="0"][data-rs="' + OR + '"]');
  if (await src(page, IMG) !== orig || await page.evaluate(() => document.getElementById('pvTog').innerHTML) !== '') fail('onglet : couleur remise, vignette du modèle, plus de bouton');
  // fusion : le jaune sur le filament de l'orange -> le jaune devient orange
  await page.selectOption('select[data-f="0"][data-s="' + YE + '"]', 'm' + OR);
  await changed(page, IMG, orig);
  const s2 = await stats(page, IMG, [ORANGE, BLUE, YELLOW]);
  if (s2[2] > s0[2] * 0.05 || s2[0] < s0[0] + s0[2] * 0.7) fail('onglet : jaune fusionné avec l\'orange : il devient orange', { s0, s2 });
  // nouvelle langue : boutons traduits, vignette gardee
  const other = lang === 'en' ? 'fr' : 'en', merged = await src(page, IMG);
  await page.selectOption('#lang', other);
  const tog2 = await page.evaluate(() => [...document.querySelectorAll('#pvTog button.pvo')].map(b => b.textContent));
  if (tog2[0] !== L[other].pv_model || await src(page, IMG) !== merged) fail('onglet : autre langue', tog2);
  await page.selectOption('#lang', lang);

  // ---- onglet : sans vignette sans lumiere (PrusaSlicer) : filaments devines
  await recv(litOnly);
  await changed(page, IMG, litOnly.plates[0].pv.lit);
  const lo = await src(page, IMG), l0 = await stats(page, IMG, [ORANGE, BLUE]);
  await setPick(page, 'input.pick[data-cf="0"][data-cs="' + rowOf(litOnly, ORANGE) + '"]', BLUE);
  await changed(page, IMG, lo);
  const l1 = await stats(page, IMG, [ORANGE, BLUE]);
  if (l1[1] < l0[0] * 0.6 || l1[0] > l0[0] * 0.1) fail('onglet : sans vignette sans lumière, l\'orange devient quand même bleu', { l0, l1 });

  // ---- onglet : sans vignette (CAO) : pastilles
  await recv(none);
  if (await page.locator('#plates button.pvb').count() || await page.evaluate(() => document.getElementById('plates').className) !== 'plates') fail('onglet : sans vignette, pas d\'aperçu');
  await setPick(page, 'input.pick[data-cf="0"][data-cs="' + rowOf(none, ORANGE) + '"]', BLUE);
  const nd = await page.evaluate(() => [...document.querySelectorAll('#plates .pv .dot')].map(d => d.style.background));
  if (!nd.includes('rgb(47, 125, 225)') || nd.includes('rgb(224, 116, 55)') || await page.evaluate(() => document.getElementById('pvTog').innerHTML) !== '')
    fail('onglet : sans vignette, les pastilles prennent tes couleurs, pas de bouton', nd);

  // ---- onglet : 6 plaques, vignettes dessinees (un disque par filament)
  await recv(multi);
  if (await page.evaluate(() => document.getElementById('plates').className) !== 'plates pvn' || await page.locator('#plates img.pvi').count() !== multi.plates.length)
    fail('onglet : 6 plaques avec vignette (pvn)');
  for (const p of multi.plates) await changed(page, '#plates img.pvi[data-pv="' + p.index + '"]', p.pv.lit);
  const before = await srcs(page, '#plates img.pvi');
  const fils = Object.fromEntries(multi.filaments.map(f => [f.index, f.color.slice(0, 7).toUpperCase()]));
  // une couleur vive presente sur certaines plaques seulement
  const pick = multi.files[0].slots.map((s, i) => [s, i]).find(([s]) => !s.pad && s.src.length === 1 && /^#(E53935|1E5BD8|6A1B9A|FF2DD4)/.test(s.color.toUpperCase())
    && multi.plates.some(p => !p.filaments.includes(s.src[0])));
  if (!pick) fail('onglet : couleur à changer dans le projet à 6 plaques');
  const [ps, pi] = pick, fx = ps.src[0], oldc = fils[fx];
  await setPick(page, 'input.pick[data-cf="0"][data-cs="' + pi + '"]', GREEN);
  for (const p of multi.plates) {
    const sel = '#plates img.pvi[data-pv="' + p.index + '"]', k = multi.plates.indexOf(p);
    if (p.filaments.includes(fx)) {
      await changed(page, sel, before[k]);
      const st = await stats(page, sel, [GREEN, oldc]);
      if (st[0] < 1200 || st[1] > 30) fail('onglet : plaque ' + p.id + ', le disque ' + oldc + ' devient vert', st);
      const others = p.filaments.filter(i => i !== fx && /^#(E53935|1E5BD8|6A1B9A|FF2DD4|FFE11A)/.test(fils[i]));
      for (const o of others) { const so = await stats(page, sel, [fils[o]]); if (so[0] < 1200) fail('onglet : plaque ' + p.id + ', le disque ' + fils[o] + ' ne change pas', so); }
    } else if (await src(page, sel) !== before[k]) fail('onglet : plaque ' + p.id + ' sans cette couleur : vignette inchangée');
  }
  await page.waitForTimeout(300);
  await page.locator('#platesWrap').screenshot({ path: path.join(outDir, '3_onglet_6_plaques.png') });
  // fenetre etroite : rien ne deborde
  await page.setViewportSize({ width: 760, height: 900 });
  if (await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)) fail('onglet : fenêtre étroite, défilement sur le côté');
  await page.setViewportSize({ width: 1280, height: 900 });
  if (errors.length) fail('onglet : erreurs JavaScript', errors);

  // ---- panneau de Preparer : le dragon
  const pg = await browser.newPage({ viewport: { width: 340, height: 900 }, deviceScaleFactor: 2 });
  const perr = []; pg.on('pageerror', e => perr.push(String(e)));
  await pg.addInitScript(bridge);
  await pg.goto('file://' + path.resolve(panelFile));
  await pg.evaluate(() => document.fonts.ready);
  const precv = m => pg.evaluate(m => window.__recv(m), m);
  await precv(hello);
  await precv(Object.assign({}, pan, { replay: true }));
  const PIMG = '#pvw img.pvi[data-pv="0"]', POR = rowOf(pan, ORANGE), PYE = rowOf(pan, YELLOW);
  if (await pg.evaluate(() => document.body.getAttribute('data-v')) !== 'an' || await pg.evaluate(() => document.getElementById('pvw').classList.contains('hidden'))
      || await pg.locator('#pvw .pvs.one button.pvb').count() !== 1)
    fail('panneau : grande vignette au-dessus des couleurs', await pg.evaluate(() => ({ v: document.body.getAttribute('data-v'), pvw: document.getElementById('pvw').outerHTML.slice(0, 300) })));
  await changed(pg, PIMG, pan.plates[0].pv.lit);
  const porig = await src(pg, PIMG);
  if (await pg.locator('#pvw button.pvo').count()) fail('panneau : pas de bouton tant que rien ne change');
  await setPick(pg, '#map input.pick[data-f="0"][data-s="' + POR + '"]', BLUE);
  await changed(pg, PIMG, porig);
  const p1 = await stats(pg, PIMG, [ORANGE, BLUE]);
  if (p1[1] < 5000 || p1[0] > 300) fail('panneau : l\'orange devient bleu', p1);
  const ptog = await pg.evaluate(() => [...document.querySelectorAll('#pvw button.pvo')].map(b => [b.textContent, b.classList.contains('on')]));
  if (JSON.stringify(ptog) !== JSON.stringify([[T.pv_model, false], [T.pv_mine, true]])) fail('panneau : boutons', ptog);
  await pg.waitForTimeout(300);
  await pg.screenshot({ path: path.join(outDir, '4_panneau_apercu.png'), fullPage: true });
  await pg.click('#pvw button.pvo[data-pb="1"]');
  if (await src(pg, PIMG) !== porig) fail('panneau : « ' + T.pv_model + ' »');
  await pg.click('#pvw button.pvo[data-pb="0"]');
  await pg.click('#pvw button.pvb');
  const pbig = await pg.evaluate(() => ({ open: !document.getElementById('pvBig').classList.contains('hidden'), title: document.getElementById('pvTitle').textContent,
    ar: document.querySelectorAll('#pvLeg .ar').length, focus: document.activeElement && document.activeElement.id, note: document.querySelector('#pvBig .pvnote').textContent }));
  if (!pbig.open || pbig.title !== title || pbig.ar !== 1 || pbig.focus !== 'pvX' || pbig.note !== T.pv_note) fail('panneau : en grand', pbig);
  await pg.waitForTimeout(300);
  await pg.screenshot({ path: path.join(outDir, '5_panneau_en_grand.png') });
  await pg.keyboard.press('Escape');
  if (!(await pg.evaluate(() => document.getElementById('pvBig').classList.contains('hidden')))) fail('panneau : Échap ferme');
  // plan venu de l'onglet : le jaune en vert -> la vignette suit
  const before2 = await src(pg, PIMG);
  const plan = pan.files.map(f => ({ plates: f.plates, slots: f.slots.map((s, i) => ({ src: s.src, base: s.base, color: i === POR ? BLUE : i === PYE ? GREEN : null, extra: false })) }));
  await precv({ command: 'plan', token: pan.token, files: plan });
  await changed(pg, PIMG, before2);
  const p2 = await stats(pg, PIMG, [YELLOW, GREEN, BLUE]);
  if (p2[0] > 200 || p2[1] < 3000 || p2[2] < 5000) fail('panneau : plan de l\'onglet (jaune en vert)', p2);
  // conversion : l'apercu se range
  await pg.click('#convert');
  if (!(await pg.evaluate(() => document.getElementById('pvw').classList.contains('hidden')))) fail('panneau : pendant la conversion, pas d\'aperçu');
  if (perr.length) fail('panneau : erreurs JavaScript', perr);
  await browser.close();
})().catch(e => fail(String(e && e.stack || e)));
