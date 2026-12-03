// Melange de filaments de la 0.10.0 dans Chrome (messages reels du plugin, check_0100.py) : onglet puis panneau.
// Usage : node render_0100.js <page.html> <panel.html> <dossier_donnees> <dossier_captures> [chemin_chrome]
const { chromium } = require('playwright-core');
const fs = require('fs'), path = require('path');
const [pageFile, panelFile, dataDir, outDir, chrome] = process.argv.slice(2);
const fail = (msg, x) => { console.error('ECHEC :', msg, x === undefined ? '' : JSON.stringify(x).slice(0, 1500)); process.exit(1); };
const load = n => JSON.parse(fs.readFileSync(path.join(dataDir, n)));
const texts = f => { const h = fs.readFileSync(f, 'utf-8'); return JSON.parse(h.slice(h.indexOf('var L=') + 6, h.indexOf(';\nvar nav'))); };
fs.mkdirSync(outDir, { recursive: true });
// melangeur de la page (meme code), pour les couleurs attendues
const pageText = fs.readFileSync(pageFile, 'utf-8');
eval(pageText.slice(pageText.indexOf('var MIXC='), pageText.indexOf('/* distance de deux couleurs')));
const rgb = h => 'rgb(' + [1, 3, 5].map(i => parseInt(h.substr(i, 2), 16)).join(', ') + ')';
const W = 0, Y = 1, R = 2, K = 3, B = 4, TW = 5, PK = 6;

// derniers plans envoyes ; vrais filaments d'un plan et numeros de leurs couleurs du modele
const lastPlan = pg => pg.evaluate(() => { const p = window.__sent.filter(m => m.command === 'plan'); return p.length ? p[p.length - 1].files : null; });
const physOf = f => f[0].slots.filter(s => !s.mix);
const mixesOf = f => f[0].slots.filter(s => s.mix);
const compSrc = (f, mx) => mx.mix.of.map(k => (physOf(f)[k - 1] || {}).src || null);
const dlg = pg => pg.evaluate(() => { const d = document.querySelector('.mixw .mixd'); if (!d) return null; const r = d.getBoundingClientRect();
  return { sel: [...d.querySelectorAll('.mxr')].map(r => (r.querySelector('.mxc.on') || {}).textContent), n: d.querySelector('.mxr').querySelectorAll('.mxc').length,
    range: (d.querySelector('.mxrange') || {}).value, pc: [...d.querySelectorAll('input[data-pi]')].map(i => +i.value), grad: !!(d.querySelector('.mxg') || {}).checked,
    tri: !!d.querySelector('.mxtri'), cv: !!d.querySelector('.mxcv'), anchors: d.querySelectorAll('.mxa').length, recos: d.querySelectorAll('.mxrb').length,
    err: !!d.querySelector('.mxerr'), okDis: d.querySelector('.mxok').disabled, eff: d.querySelector('.mxeff').style.background, title: d.querySelector('.mxh b').textContent,
    box: [r.left, r.top, r.right, r.bottom], vw: innerWidth, vh: innerHeight }; });
// choisir le filament i de la fenetre par son numero (« 3 · rouge »)
const pickComp = async (pg, i, n) => { const k = await pg.evaluate(([i, n]) => { const b = [...document.querySelectorAll('.mixd .mxc[data-mi="' + i + '"]')].find(b => b.textContent == String(n));
  return b && b.getAttribute('data-k'); }, [i, n]); if (!k) fail('pastille ' + n + ' du filament ' + (i + 1)); await pg.click('.mixd .mxc[data-mi="' + i + '"][data-k="' + k + '"]'); };

(async () => {
  const browser = await chromium.launch({ executablePath: chrome || '/usr/bin/google-chrome', args: ['--no-sandbox'] });
  const bridge = () => {
    window.__sent = []; window.__handlers = [];
    window.orca = { postMessage: m => window.__sent.push(JSON.parse(JSON.stringify(m))), onMessage: f => window.__handlers.push(f), close: () => {} };
    window.__recv = m => window.__handlers.forEach(f => f(JSON.parse(JSON.stringify(m))));
  };
  const state = load('state.json'), hello = load('hello.json'), an = load('an.json'), pan = load('panel_an.json');
  const L = texts(pageFile), T = L[state.lang];
  const src = an.files[0].slots.map(s => s.src);
  if (src.length != 7) fail('7 couleurs du modele', src);

  // ---- onglet
  const pg = await browser.newPage({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1.5 });
  const errors = []; pg.on('pageerror', e => errors.push(String(e)));
  await pg.addInitScript(bridge);
  await pg.goto('file://' + path.resolve(pageFile));
  await pg.evaluate(() => document.fonts.ready);
  await pg.evaluate(m => window.__recv(m), state);
  await pg.evaluate(m => window.__recv(m), an);
  const nMx = await pg.evaluate(() => document.querySelectorAll('button.mxb').length);
  if (nMx != 7) fail('onglet : un bouton « Mélange » par couleur du modèle', nMx);
  // nouveau melange du rose : fenetre, melange conseille le plus proche par defaut
  await pg.click('button.mxb[data-xf="0"][data-xs="' + PK + '"]');
  let d = await dlg(pg);
  if (!d || d.sel.length != 2 || d.n != 6 || d.recos < 10 || !d.title.includes(T.mix_title.split('{0}')[0].trim())) fail('onglet : fenêtre de mélange', d);
  if (d.box[0] < 0 || d.box[2] > d.vw || d.box[3] > d.vh) fail('onglet : fenêtre dans la page', d);
  await pg.waitForTimeout(150);
  await pg.screenshot({ path: path.join(outDir, 'onglet_fenetre.png') });
  // rouge 30 % + blanc 70 %
  await pickComp(pg, 0, R + 1); await pickComp(pg, 1, W + 1);
  await pg.evaluate(() => { const r = document.querySelector('.mxrange'); r.value = 30; r.dispatchEvent(new Event('input', { bubbles: true })); });
  d = await dlg(pg);
  const want = mixHex(['#E53935', '#FFFFFF'], [30, 70]);
  if (JSON.stringify(d.pc) != '[30,70]' || d.eff != rgb(want)) fail('onglet : parts et effet obtenu', [d, want]);
  await pg.click('.mixd .mxok');
  if (await dlg(pg)) fail('onglet : la fenêtre se ferme');
  let p = await lastPlan(pg), mx = mixesOf(p);
  if (mx.length != 1 || p[0].slots.length != 7 || JSON.stringify(mx[0].src) != JSON.stringify(src[PK]) || JSON.stringify(mx[0].mix.ratios) != '[30,70]'
      || JSON.stringify(compSrc(p, mx[0])) != JSON.stringify([src[R], src[W]]) || mx[0].mix.gradient) fail('onglet : plan avec le mélange du rose', p);
  let rows = await pg.evaluate(() => [...document.querySelectorAll('#analysis .tr')].map(r => ({ mx: r.classList.contains('mxrow'), mg: !!r.querySelector('.mgb'), mb: !!r.querySelector('.mxb'),
    sw: (r.querySelector('button.mixsw') || {}).style ? r.querySelector('button.mixsw').style.background : null, tx: r.textContent })));
  if (!rows[6].mx || rows[6].sw != rgb(want) || !rows[6].tx.includes(T.mix_of.replace('{0}', '3 + 1, 30 % / 70 %'))) fail('onglet : ligne en mélange à la fin', rows[6]);
  if (rows[R].mg || rows[R].mb || rows[W].mg || !rows[R].tx.includes(T.mix_used.replace('{0}', '7')) || !rows[Y].mg || !rows[Y].mb) fail('onglet : filaments du mélange (ni fusion ni mélange)', rows);
  // modifier : degrade, courbe, option par piece, sens
  await pg.click('.tr.mxrow button.mixsw');
  d = await dlg(pg);
  if (d.sel[0] != '3' || d.sel[1] != '1' || d.range != '30') fail('onglet : la fenêtre reprend le mélange', d);
  await pg.click('.mixd .mxg');
  d = await dlg(pg);
  if (!d.grad || d.range !== undefined || !d.cv || d.anchors != 2 || !/gradient/.test(d.eff)) fail('onglet : dégradé (courbe, sans parts)', d);
  const cvb = await pg.evaluate(() => { const r = document.querySelector('.mxcv').getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; });
  await pg.mouse.click(cvb[0] + cvb[2] * 0.55, cvb[1] + cvb[3] * 0.25);
  d = await dlg(pg);
  if (d.anchors != 3) fail('onglet : un clic sur la courbe ajoute un point', d);
  await pg.click('.mixd .mxpp');
  await pg.selectOption('.mixd .mxd2', '1');
  await pg.click('.mixd .mxok');
  p = await lastPlan(pg); mx = mixesOf(p)[0].mix;
  if (!mx.gradient || mx.dir != 1 || !mx.per_part || mx.curve.split('|').length != 3) fail('onglet : plan avec dégradé, sens, courbe, par pièce', mx);
  rows = await pg.evaluate(() => [...document.querySelectorAll('#analysis .tr')].map(r => r.textContent));
  if (!rows[6].includes('1 → 3') || !rows[6].includes(T.mix_grad_s)) fail('onglet : résumé du dégradé', rows[6]);
  // trois filaments : triangle et parts d'au moins 10 %
  await pg.click('.tr.mxrow a.mxe');
  await pg.click('.mixd .mxg');
  await pg.click('.mixd .mxadd');
  await pickComp(pg, 2, K + 1);
  d = await dlg(pg);
  if (d.sel.length != 3 || !d.tri || d.cv || JSON.stringify(d.pc) != '[33,33,34]') fail('onglet : trois filaments, triangle', d);
  await pg.evaluate(() => { const i = document.querySelector('.mixd input[data-pi="0"]'); i.value = 90; i.dispatchEvent(new Event('change', { bubbles: true })); });
  d = await dlg(pg);
  if (d.pc[0] != 80 || d.pc[1] < 10 || d.pc[2] < 10 || d.pc[0] + d.pc[1] + d.pc[2] != 100) fail('onglet : parts bornées (80 % au plus, 10 % au moins)', d.pc);
  const tb = await pg.evaluate(() => { const r = document.querySelector('.mxtri').getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; });
  await pg.mouse.click(tb[0] + tb[2] * 0.5, tb[1] + tb[3] * 122 / 190);
  d = await dlg(pg);
  if (d.pc.some(v => Math.abs(v - 33) > 2)) fail('onglet : milieu du triangle = parts égales', d.pc);
  await pg.click('.mixd .mxok');
  p = await lastPlan(pg); mx = mixesOf(p)[0].mix;
  if (mx.of.length != 3 || mx.ratios.reduce((x, y) => x + y) != 100 || mx.gradient) fail('onglet : plan à trois filaments', mx);
  // une couleur d'une tete en melange : case libre a sa place, melange a la fin
  await pg.click('button.mxb[data-xf="0"][data-xs="' + Y + '"]');
  await pickComp(pg, 0, W + 1); await pickComp(pg, 1, K + 1);
  await pg.click('.mixd .mxok');
  p = await lastPlan(pg);
  const ms = mixesOf(p);
  if (p[0].slots.length != 8 || p[0].slots[Y].src.length || ms.length != 2 || JSON.stringify(ms[1].src) != JSON.stringify(src[Y])
      || JSON.stringify(compSrc(p, ms[1])) != JSON.stringify([src[W], src[K]]) || compSrc(p, ms[0]).some(x => !x || !x.length)) fail('onglet : jaune en mélange, case libre sur sa tête', p);
  await pg.waitForTimeout(100);
  await pg.screenshot({ path: path.join(outDir, 'onglet_lignes.png') });
  // meme analyse dans une autre langue, puis nouvelle analyse (supports) : melanges gardes
  const before = JSON.stringify(p);
  await pg.evaluate(m => window.__recv(Object.assign({}, m, { relabel: true })), an);
  if (JSON.stringify(await lastPlan(pg)) != before || (await pg.evaluate(() => document.querySelectorAll('.tr.mxrow').length)) != 2) fail('onglet : autre langue, mélanges gardés', await lastPlan(pg));
  await pg.evaluate(m => window.__recv(Object.assign({}, m, { kept: true })), an);
  const kp = await lastPlan(pg);
  if (mixesOf(kp).length != 2 || JSON.stringify(compSrc(kp, mixesOf(kp)[1])) != JSON.stringify([src[W], src[K]])) fail('onglet : nouvelle analyse, mélanges refaits', kp);
  // defaire le jaune : il retrouve sa tete
  await pg.click('.tr.mxrow a.mxu[data-xs="7"]');
  p = await lastPlan(pg);
  if (p[0].slots.length != 7 || JSON.stringify(p[0].slots[Y].src) != JSON.stringify(src[Y]) || mixesOf(p).length != 1 || p[0].slots[Y].mix) fail('onglet : défaire rend sa place au jaune', p);
  // couleur en plus faite en melange : bouton, ligne a la fin avec sa croix, defaire, retirer
  await pg.click('#analysis button.addc');
  let ex = await pg.evaluate(() => document.querySelectorAll('#analysis .tr').length - 1);
  await pg.click('button.mxb[data-xf="0"][data-xs="' + (ex - 1) + '"]');
  d = await dlg(pg);
  if (!d || !(await pg.evaluate(t => document.querySelector('.mxtop small').textContent == t, T.mix_want))) fail('onglet : couleur en plus, fenêtre avec « Couleur voulue »', d);
  await pickComp(pg, 0, R + 1); await pickComp(pg, 1, K + 1);
  await pg.click('.mixd .mxok');
  p = await lastPlan(pg);
  let last = p[0].slots[p[0].slots.length - 1];
  if (!last.extra || last.src.length || !last.mix || JSON.stringify(compSrc(p, last)) != JSON.stringify([src[R], src[K]]) || mixesOf(p).length != 2) fail('onglet : couleur en plus en mélange, à la fin', p);
  rows = await pg.evaluate(() => [...document.querySelectorAll('#analysis .tr.mxrow')].map(r => ({ rm: !!r.querySelector('.rmc'), tx: r.textContent })));
  if (rows.length != 2 || !rows[1].rm || !rows[1].tx.includes(T.extra_name)) fail('onglet : ligne de la couleur en plus avec sa croix', rows);
  await pg.click('.tr.mxrow a.mxu[data-xs="7"]');
  p = await lastPlan(pg); last = p[0].slots[6];
  if (mixesOf(p).length != 1 || !last.extra || last.mix || p[0].slots[7].mix == null) fail('onglet : couleur en plus défaite, avant les mélanges', p);
  await pg.click('button.mxb[data-xf="0"][data-xs="6"]');
  await pg.click('.mixd .mxok');
  await pg.click('.tr.mxrow .rmc');
  p = await lastPlan(pg);
  if (p[0].slots.length != 7 || p[0].slots.some(s => s.extra) || mixesOf(p).length != 1) fail('onglet : couleur en plus en mélange retirée', p);
  // Echap ferme sans rien changer et rend la main a la pastille
  await pg.click('.tr.mxrow button.mixsw');
  await pg.keyboard.press('Escape');
  if (await dlg(pg) || !(await pg.evaluate(() => document.activeElement && document.activeElement.classList.contains('mixsw')))) fail('onglet : Échap');
  if (JSON.stringify(await lastPlan(pg)) != JSON.stringify(p)) fail('onglet : Échap ne change rien');
  // matieres differentes : refusees comme dans Orca (profil du jaune en PETG)
  await pg.evaluate(m => { m = JSON.parse(JSON.stringify(m)); m.profiles[m.files[0].slots[1].base].base = 'PETG'; m.profiles[m.files[0].slots[1].base].type = 'PETG'; window.__recv(Object.assign(m, { relabel: true })) }, an);
  await pg.click('.tr.mxrow button.mixsw');
  await pickComp(pg, 1, Y + 1);
  d = await dlg(pg);
  if (!d.err || !d.okDis) fail('onglet : PLA et PETG refusés', d);
  await pg.keyboard.press('Escape');
  await pg.evaluate(m => window.__recv(Object.assign({}, m, { relabel: true })), an);
  const finalTab = await lastPlan(pg);
  if (errors.length) fail('onglet : erreurs JavaScript', errors);

  // ---- panneau de Preparer
  const pp = await browser.newPage({ viewport: { width: 340, height: 900 }, deviceScaleFactor: 2 });
  const perr = []; pp.on('pageerror', e => perr.push(String(e)));
  await pp.addInitScript(bridge);
  await pp.goto('file://' + path.resolve(panelFile));
  await pp.evaluate(() => document.fonts.ready);
  await pp.evaluate(m => window.__recv(m), hello);
  await pp.evaluate(m => window.__recv(m), Object.assign({}, pan, { replay: true }));
  await pp.evaluate(([tok, f]) => window.__recv({ command: 'plan', token: tok, files: f }), [pan.token, finalTab]);
  let pr = await pp.evaluate(() => ({ mx: document.querySelectorAll('#map .mxrow').length, sum: (document.querySelector('#map .mxsum') || {}).textContent, used: [...document.querySelectorAll('#map .m')].map(x => x.textContent) }));
  if (pr.mx != 1 || !pr.used.some(x => x.includes(T.mix_used.replace('{0}', '7')))) fail('panneau : plan de l\'onglet avec son mélange', pr);
  await pp.click('#map .mxrow button.mixsw');
  d = await dlg(pp);
  if (!d || d.sel.length != 3 || d.box[0] < 0 || d.box[2] > d.vw) fail('panneau : fenêtre dans la largeur du panneau', d);
  await pp.waitForTimeout(150);
  await pp.screenshot({ path: path.join(outDir, 'panneau_fenetre.png') });
  await pp.click('.mixd .mxrm');
  await pp.click('.mixd .mxok');
  let pl = await lastPlan(pp);
  if (mixesOf(pl).length != 1 || mixesOf(pl)[0].mix.of.length != 2) fail('panneau : mélange modifié envoyé', pl);
  // nouveau melange dans le panneau (le bleu jumeau), puis defait
  await pp.click('#map button.mxb[data-s="' + TW + '"]');
  await pp.click('.mixd .mxok');
  pl = await lastPlan(pp);
  if (mixesOf(pl).length != 2 || JSON.stringify(mixesOf(pl)[1].src) != JSON.stringify(src[TW])) fail('panneau : nouveau mélange', pl);
  await pp.waitForTimeout(100);
  await pp.screenshot({ path: path.join(outDir, 'panneau_lignes.png'), fullPage: true });
  await pp.click('#map button.mxu[data-s="6"]');
  pl = await lastPlan(pp);
  if (mixesOf(pl).length != 1 || pl[0].slots.filter(s => JSON.stringify(s.src) == JSON.stringify(src[TW]) && !s.mix).length != 1) fail('panneau : mélange défait', pl);
  if (perr.length) fail('panneau : erreurs JavaScript', perr);
  await browser.close();
})().catch(e => fail(String(e && e.stack || e)));
