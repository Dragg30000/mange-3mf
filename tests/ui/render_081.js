// Fusion de couleurs de la 0.8.1 dans Chrome (messages reels du plugin, check_081.py) : onglet puis panneau de Preparer.
// Usage : node render_081.js <page.html> <panel.html> <dossier_donnees> <dossier_captures> [chemin_chrome]
// Ecrit dans le dossier des donnees sent.json : les plans envoyes a la conversion (convertis ensuite par check_081.py).
const { chromium } = require('playwright-core');
const fs = require('fs'), path = require('path');
const [pageFile, panelFile, dataDir, outDir, chrome] = process.argv.slice(2);
const fail = (msg, x) => { console.error('ECHEC :', msg, x === undefined ? '' : JSON.stringify(x).slice(0, 1500)); process.exit(1); };
const load = n => JSON.parse(fs.readFileSync(path.join(dataDir, n)));
const texts = f => { const h = fs.readFileSync(f, 'utf-8'); return JSON.parse(h.slice(h.indexOf('var L=') + 6, h.indexOf(';\nvar nav'))); };
const fmt = (s, ...a) => s.replace(/\{(\d+)\}/g, (_, i) => a[+i]);
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
fs.mkdirSync(outDir, { recursive: true });
(async () => {
  const browser = await chromium.launch({ executablePath: chrome || '/usr/bin/google-chrome', args: ['--no-sandbox'] });
  const bridge = () => {
    window.__sent = []; window.__handlers = [];
    window.orca = { postMessage: m => window.__sent.push(JSON.parse(JSON.stringify(m))), onMessage: f => window.__handlers.push(f), close: () => {} };
    window.__recv = m => window.__handlers.forEach(f => f(JSON.parse(JSON.stringify(m))));
  };
  const state = load('state.json'), hello = load('hello.json'), an = load('analysis.json'), kept = load('kept.json'), per = load('per_plate.json');
  const { blue, twin } = load('rows.json');
  const L = texts(pageFile), lang = state.lang, T = L[lang];
  const S0 = an.files[0].slots, src = i => S0[i].src;
  const [WHITE, YELLOW, NOIR] = ['#FFFFFF', '#FFE11A', '#000000'].map(c => S0.findIndex(s => s.color === c));
  const PINK = S0.findIndex(s => s.color === '#FF2DD4');
  const cap = s => s.charAt(0).toUpperCase() + s.slice(1);
  const out = {};

  // ---- onglet
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1.5 });
  const errors = []; page.on('pageerror', e => errors.push(String(e)));
  await page.addInitScript(bridge);
  await page.goto('file://' + path.resolve(pageFile));
  await page.evaluate(() => document.fonts.ready);
  const recv = m => page.evaluate(m => window.__recv(m), m);
  const sent = () => page.evaluate(() => window.__sent);
  const plans = async () => (await sent()).filter(m => m.command === 'plan');
  const lastPlan = async () => (await plans()).slice(-1)[0];
  const rows = () => page.evaluate(() => [...document.querySelectorAll('#analysis .grp')].map(g => [...g.querySelectorAll('.tr')].map(r => ({
    n: +r.querySelector('.num').textContent, name: r.querySelector('b').textContent, pad: r.classList.contains('pad'),
    mg: [...r.querySelectorAll('.mg')].map(x => x.textContent), split: r.querySelectorAll('a.split').length,
    base: r.querySelector('select').value, pl: r.querySelector('.pl').textContent, warn: [...r.querySelectorAll('.warn')].map(x => x.textContent),
    merge: [...r.querySelectorAll('optgroup')].filter(o => o.querySelector('option[value^="m"]')).map(o => [o.label, [...o.querySelectorAll('option')].map(x => x.value)]) }))));
  const notes = () => page.evaluate(() => [...document.querySelectorAll('#notes > div')].map(d => ({ txt: d.textContent, btn: d.querySelector('button.mrg') && d.querySelector('button.mrg').textContent })));
  const offer = fmt(T.merge_offer, blue + 1, twin + 1);
  await recv(state);
  await recv(an);
  if (await page.evaluate(() => document.body.getAttribute('data-v')) !== 'an') fail('onglet : pas sur l\'analyse');
  let r = (await rows())[0], nt = await notes();
  if (r.length !== 7 || r.some(x => x.mg.length || x.pad)) fail('onglet : 7 couleurs, rien de fusionne d\'office', r);
  const prop = nt.find(x => x.txt.indexOf(offer) >= 0);
  if (!prop || prop.btn !== T.merge_do || nt.filter(x => x.btn).length !== 1) fail('onglet : proposition « ' + offer + ' »', nt);
  if (r.some((x, i) => x.merge.length !== 1 || x.merge[0][0] !== T.grp_merge || !same(x.merge[0][1], [0, 1, 2, 3, 4, 5, 6].filter(j => j !== i).map(j => 'm' + j))))
    fail('onglet : « ' + T.grp_merge + ' » au bout de la liste des profils, avec les 6 autres couleurs', r.map(x => x.merge));
  await page.waitForTimeout(1900);
  await page.screenshot({ path: path.join(outDir, '1_onglet_proposition.png'), fullPage: true });
  await page.locator('#notesWrap').screenshot({ path: path.join(outDir, '1b_avant_de_convertir.png') });

  // « Les fusionner » : le 2e bleu rejoint le 1er (apres les tetes : les lignes suivantes remontent)
  await page.click('#notes button.mrg');
  r = (await rows())[0]; nt = await notes();
  const bl = r[blue];
  if (r.length !== 6 || bl.mg.length !== 1 || bl.mg[0].indexOf('+') !== 0 || bl.mg[0].indexOf(T.merge_split) < 0 || bl.split !== 1)
    fail('onglet : les deux bleus sur une ligne, « + bleu (' + T.merge_split + ') »', r);
  const plates = [...new Set(S0[blue].plates.concat(S0[twin].plates))].sort((a, b) => a - b).join(', ');
  if (bl.pl !== plates || r.map(x => x.n).join() !== '1,2,3,4,5,6' || nt.some(x => x.btn)) fail('onglet : plaques des deux bleus, numeros, plus de proposition', { bl, nt });
  let lp = await lastPlan();
  if (!lp || lp.files[0].slots.length !== 6 || !same(lp.files[0].slots[blue].src, src(blue).concat(src(twin))) || lp.files[0].slots[blue].color !== '#1E5BD8')
    fail('onglet : plan fusionne envoye au plugin', lp);
  const leg = await page.evaluate(() => [...document.querySelectorAll('#legend span')].map(x => x.textContent));
  if (leg.length !== 6 || !leg.some(x => x.indexOf(' + ') > 0)) fail('onglet : legende « bleu + bleu »', leg);
  await page.locator('#s3').screenshot({ path: path.join(outDir, '2_onglet_fusionnees.png') });

  // « Fusionner avec » sur une tete : une case libre garde la place
  await page.locator('select[data-f="0"][data-s="' + YELLOW + '"]').selectOption('m' + WHITE);
  r = (await rows())[0]; lp = await lastPlan();
  if (!r[YELLOW].pad || r[YELLOW].name !== T.pad_name || r[WHITE].mg.length !== 1 || r.length !== 6) fail('onglet : jaune avec le blanc, case libre a sa place', r);
  if (!same(lp.files[0].slots[WHITE].src, src(WHITE).concat(src(YELLOW))) || lp.files[0].slots[YELLOW].src.length || lp.files[0].slots[WHITE].color !== '#FFFFFF')
    fail('onglet : plan avec la case libre', lp.files[0].slots);
  // « separer » : le jaune retrouve sa ligne et le profil propose
  await page.click('#analysis a.split[data-ms="' + WHITE + '"]');
  r = (await rows())[0];
  if (r[YELLOW].pad || r[YELLOW].mg.length || r[WHITE].mg.length || +r[YELLOW].base !== S0[YELLOW].base || r.length !== 6) fail('onglet : jaune separe', r);
  // profil de la ligne fusionnee, puis nouvelle langue : tout reste
  await page.locator('select[data-f="0"][data-s="' + blue + '"]').selectOption('0');
  await recv(Object.assign({}, an, { relabel: true }));
  r = (await rows())[0];
  if (r.length !== 6 || r[blue].mg.length !== 1 || r[blue].base !== '0') fail('onglet : langue changee, fusion et profil gardes', r);
  // une autre matiere dans la ligne : alerte
  await page.locator('select[data-f="0"][data-s="' + (r.length - 1) + '"]').selectOption('m' + blue);
  r = (await rows())[0];
  if (r.length !== 5 || r[blue].mg.length !== 2 || !r[blue].warn.some(w => w === fmt(T.warn_material, 'PETG', 'PLA'))) fail('onglet : rose (PETG) sur le bleu : alerte', r[blue]);
  await page.click('#analysis a.split[data-ms="' + blue + '"][data-mk="2"]');
  r = (await rows())[0];
  if (r.length !== 6 || r[5].name.toLowerCase() !== S0[PINK].name.toLowerCase() || r[blue].warn.length) fail('onglet : rose separe, a la fin', r);
  // plan venu du panneau (rose avec le noir) : repris, pas renvoye
  const before = (await lastPlan()).files, np = (await plans()).length;
  const fromPanel = JSON.parse(JSON.stringify(before));
  fromPanel[0].slots[NOIR].src = fromPanel[0].slots[NOIR].src.concat(src(PINK));
  fromPanel[0].slots.splice(5, 1);
  await recv({ command: 'plan', token: an.token, files: fromPanel });
  r = (await rows())[0];
  if (r.length !== 5 || r[NOIR].mg.length !== 1 || r[blue].mg.length !== 1 || (await plans()).length !== np) fail('onglet : plan du panneau repris', r);
  await recv({ command: 'plan', token: an.token, files: before });
  r = (await rows())[0];
  if (r.length !== 6 || r[NOIR].mg.length || r[blue].mg.length !== 1 || r[blue].base !== '0') fail('onglet : retour au plan d\'avant', r);
  // supports gardes : le plugin reporte tes choix, la page refait la fusion (profil compris)
  await recv(kept);
  r = (await rows())[0];
  if (r.length !== 6 || r[blue].mg.length !== 1 || r[blue].base !== '0') fail('onglet : supports, fusion gardee', r);
  // un fichier par plaque : la fusion suit dans le fichier ou sont les deux couleurs
  await page.locator('select[data-f="0"][data-s="5"]').selectOption('m' + WHITE);
  await recv(per);
  const pr = await rows();
  const both = per.files.findIndex(f => f.slots.some(s => same(s.src, src(WHITE))) && f.slots.some(s => same(s.src, src(PINK))));
  if (both < 0 || pr.length !== per.files.length) fail('onglet : un fichier par plaque', per.files.map(f => f.plate_ids));
  const fw = pr[both].find(x => x.mg.length);
  if (!fw || pr.some((f, i) => i !== both && f.some(x => x.mg.length)) || pr[both].filter(x => !x.pad).length !== per.files[both].slots.filter(s => !s.pad).length - 1) fail('onglet : fusion dans le fichier de la plaque ' + per.files[both].plate_ids, pr);
  await recv(an);
  r = (await rows())[0];
  if (r.length !== 6 || r[WHITE].mg.length !== 1) fail('onglet : retour a un fichier, blanc et rose ensemble', r);
  // les deux bleus a nouveau, puis Convertir : le plan fusionne part a la conversion
  await page.click('#notes button.mrg');
  r = (await rows())[0];
  if (r.length !== 5) fail('onglet : 5 filaments avant la conversion', r);
  await page.click('#convert');
  const cv = (await sent()).filter(m => m.command === 'convert').slice(-1)[0];
  if (!cv || cv.files[0].slots.length !== 5 || !same(cv.files[0].slots[blue].src, src(blue).concat(src(twin)))) fail('onglet : plan fusionne a la conversion', cv);
  out.tab = cv.files; out.tab_want = { filaments: 5, slot: blue, color: '#1E5BD8' };
  out.tabPlan = (await lastPlan()).files;
  if (errors.length) fail('onglet : erreurs de script', errors);

  // ---- panneau de Preparer
  const pan = await browser.newPage({ viewport: { width: 340, height: 900 }, deviceScaleFactor: 2 });
  const perr = []; pan.on('pageerror', e => perr.push(String(e)));
  await pan.addInitScript(bridge);
  await pan.goto('file://' + path.resolve(panelFile));
  await pan.evaluate(() => document.fonts.ready);
  const precv = m => pan.evaluate(m => window.__recv(m), m);
  const psent = () => pan.evaluate(() => window.__sent);
  const plast = async () => (await psent()).filter(m => m.command === 'plan').slice(-1)[0];
  const prows = () => pan.evaluate(() => [...document.querySelectorAll('#map > *')].filter(e => e.matches('.r,.m,.w')).map(e => e.matches('.r') ? {
    n: e.querySelector('.num').textContent, nm: e.querySelector('.nm').textContent, padg: e.classList.contains('padg'), free: e.classList.contains('free'),
    base: e.querySelector('select') ? e.querySelector('select').value : null,
    merge: [...e.querySelectorAll('optgroup')].filter(o => o.querySelector('option[value^="m"]')).map(o => o.label) } : { line: e.textContent, mg: e.classList.contains('mg'), w: e.classList.contains('w'), spl: !!e.querySelector('button.spl') }));
  const pnotes = () => pan.evaluate(() => [...document.querySelectorAll('#notes > div')].map(d => ({ txt: d.textContent, btn: d.querySelector('button.mrg') && d.querySelector('button.mrg').textContent })));
  await precv(hello);
  await precv(Object.assign({}, an, { replay: true }));
  let pr2 = await prows(), pn = await pnotes();
  const model = x => x.n && !x.free;
  if (pan.isClosed() || pr2.filter(model).length !== 7 || pr2.some(x => x.mg)) fail('panneau : 7 couleurs', pr2);
  if (!pn.some(x => x.txt.indexOf(offer) >= 0 && x.btn === T.merge_do)) fail('panneau : proposition « ' + offer + ' »', pn);
  if (pr2.filter(model).some(x => x.merge.join() !== T.grp_merge)) fail('panneau : « ' + T.grp_merge + ' » dans chaque liste', pr2);
  await pan.waitForTimeout(1900);
  await pan.screenshot({ path: path.join(outDir, '3_panneau_proposition.png'), fullPage: true });
  await pan.click('#notes button.mrg');
  pr2 = await prows(); pn = await pnotes();
  const ib = pr2.findIndex(x => x.n === String(blue + 1));
  if (pr2.filter(model).length !== 6 || !pr2[ib + 1] || !pr2[ib + 1].mg || !pr2[ib + 1].spl || pr2[ib + 1].line.indexOf(T.merge_split) < 0 || pn.some(x => x.btn))
    fail('panneau : les deux bleus sur une ligne, « + bleu ' + T.merge_split + ' »', pr2);
  let pp = await plast();
  if (!pp || !same(pp.files[0].slots[blue].src, src(blue).concat(src(twin))) || pp.files[0].slots[blue].color !== '#1E5BD8' || pp.files[0].slots.length !== 6)
    fail('panneau : plan fusionne envoye', pp);
  await pan.screenshot({ path: path.join(outDir, '4_panneau_fusionnees.png'), fullPage: true });
  // sur une tete : la case libre rejoint « tes bobines » ; puis separer
  await pan.locator('#map select[data-f="0"][data-s="' + YELLOW + '"]').selectOption('m' + WHITE);
  pr2 = await prows();
  if (!pr2.some(x => x.padg && x.n === String(YELLOW + 1)) || !pr2[1].mg) fail('panneau : jaune avec le blanc, case libre rangee avec tes bobines', pr2);
  await pan.click('#map button.spl[data-s="' + WHITE + '"]');
  pr2 = await prows();
  if (pr2.some(x => x.padg) || pr2.filter(model).length !== 6 || pr2[pr2.findIndex(x => x.n === String(YELLOW + 1))].free) fail('panneau : jaune separe', pr2);
  // plan venu de l'onglet (fusions comprises)
  const np2 = (await psent()).filter(m => m.command === 'plan').length;
  await precv({ command: 'plan', token: an.token, files: out.tabPlan });
  pr2 = await prows();
  if (pr2.filter(model).length !== 5 || pr2.filter(x => x.mg).length !== 2 || (await psent()).filter(m => m.command === 'plan').length !== np2) fail('panneau : plan de l\'onglet repris', pr2);
  // supports gardes (meme travail) : la fusion reste
  await precv(kept);
  pr2 = await prows();
  if (pr2.filter(model).length !== 5 || pr2.filter(x => x.mg).length !== 2) fail('panneau : supports, fusions gardees', pr2);
  const wide = await pan.evaluate(() => { const m = document.getElementById('map'); return m.scrollWidth <= m.clientWidth + 1 && document.documentElement.scrollWidth <= innerWidth + 1; });
  if (!wide) fail('panneau : rien ne deborde sur le cote');
  await pan.click('#convert');
  const pcv = (await psent()).filter(m => m.command === 'convert').slice(-1)[0];
  if (!pcv || pcv.files[0].slots.length !== 5) fail('panneau : plan fusionne a la conversion', pcv);
  out.panel = pcv.files; out.panel_want = { filaments: 5, slot: blue, color: '#1E5BD8' };
  if (perr.length) fail('panneau : erreurs de script', perr);
  fs.writeFileSync(path.join(dataDir, 'sent.json'), JSON.stringify(out));
  await browser.close();
  console.log('fusion OK');
})().catch(e => fail(String(e && e.stack || e)));
