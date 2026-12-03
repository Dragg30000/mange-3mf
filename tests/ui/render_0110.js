// Modification des reglages memorises de la 0.11.0 dans Chrome (messages reels du plugin, check_0110.py).
// Usage : node render_0110.js <page.html> <dossier_donnees> <dossier_captures> [chemin_chrome]
const { chromium } = require('playwright-core');
const fs = require('fs'), path = require('path');
const [pageFile, dataDir, outDir, chrome] = process.argv.slice(2);
const fail = (msg, x) => { console.error('ECHEC :', msg, x === undefined ? '' : JSON.stringify(x).slice(0, 1500)); process.exit(1); };
const load = n => JSON.parse(fs.readFileSync(path.join(dataDir, n)));
const texts = f => { const h = fs.readFileSync(f, 'utf-8'); return JSON.parse(h.slice(h.indexOf('var L=') + 6, h.indexOf(';\nvar nav'))); };
fs.mkdirSync(outDir, { recursive: true });
const S = 1.5;  // deviceScaleFactor

(async () => {
  const browser = await chromium.launch({ executablePath: chrome || '/usr/bin/google-chrome', args: ['--no-sandbox'] });
  const bridge = () => {
    window.__sent = []; window.__handlers = [];
    window.orca = { postMessage: m => window.__sent.push(JSON.parse(JSON.stringify(m))), onMessage: f => window.__handlers.push(f), close: () => {} };
    window.__recv = m => window.__handlers.forEach(f => f(JSON.parse(JSON.stringify(m))));
  };
  const state = load('state.json'), edit = load('edit.json'), done = load('done.json'), after = load('after.json');
  const L = texts(pageFile), T = L[state.lang];
  const sent = (pg, cmd) => pg.evaluate(c => window.__sent.filter(m => m.command === c), cmd);
  const form = pg => pg.evaluate(() => { const e = document.getElementById('tplEdit'); if (e.classList.contains('hidden')) return null;
    return { rows: e.querySelectorAll('select[data-ep]').length, noz: [...e.querySelectorAll('select[data-ef]')].map(s => s.value),
      prof: [...e.querySelectorAll('select[data-ep]')].map(s => s.options[s.selectedIndex] ? s.options[s.selectedIndex].text : null),
      cols: [...e.querySelectorAll('input.pick')].map(i => i.value.toUpperCase()), proc: (document.getElementById('edProc') || {}).value,
      bed: (document.getElementById('edBed') || {}).value, text: e.textContent, focus: document.activeElement && (document.activeElement.getAttribute('data-ef') || document.activeElement.getAttribute('data-ep') || document.activeElement.id),
      rig: !document.getElementById('dlgRig').classList.contains('hidden'), btn: !document.getElementById('editTpl').classList.contains('hidden'),
      over: e.scrollWidth > e.clientWidth + 1 }; });
  const pg = await browser.newPage({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: S });
  const errors = []; pg.on('pageerror', e => errors.push(String(e)));
  await pg.addInitScript(bridge);
  await pg.goto('file://' + path.resolve(pageFile));
  await pg.evaluate(() => document.fonts.ready);
  await pg.evaluate(m => window.__recv(m), state);
  await pg.click('#openSet');
  // bouton « Modifier » a cote du titre ; la tete cliquable
  const v0 = await pg.evaluate(() => ({ btn: !document.getElementById('editTpl').classList.contains('hidden'), txt: document.getElementById('editTpl').textContent,
    ok: document.getElementById('dlgRig').classList.contains('edok'), cur: getComputedStyle(document.querySelector('#dlgRig .tc[data-ek="h0"]')).cursor }));
  if (!v0.btn || v0.txt != T.edit_btn || !v0.ok || v0.cur != 'pointer') fail('bouton « Modifier » et têtes cliquables', v0);
  // clic sur la carte T1 : listes demandees, « je lis tes profils »
  await pg.click('#dlgRig .tc[data-ek="h0"]');
  if ((await sent(pg, 'edit_open')).length != 1) fail('clic sur T1 : listes demandées au plugin');
  let f = await form(pg);
  if (!f || f.rig || f.btn || !f.text.includes(T.edit_loading)) fail('en attendant les listes', f);
  await pg.evaluate(m => window.__recv(m), edit);
  f = await form(pg);
  if (!f || f.rows != 4 || JSON.stringify(f.noz) != '["High Flow","High Flow","Standard","High Flow"]' || f.focus != '0') fail('une ligne par tête, buses, T1 au clavier', f);
  if (f.prof[0].indexOf('T1 · FDplast TPU @System') != 0 || f.prof[1].indexOf('T2 · Anycubic PLA') != 0 || f.proc != 'PLA - U1 - 0.20 Standard TEST 0.28 V1' || f.bed != 'High Temp Plate') fail('profils, profil d\'impression, plaque', f);
  if (JSON.stringify(f.cols) != '["#000000","#F2C230","#E53935","#E53935"]' || f.over) fail('couleurs des bobines, rien ne déborde', f);
  const groups = await pg.evaluate(() => [...document.querySelectorAll('#tplEdit select[data-ep="1"] optgroup')].map(g => g.label));
  if (groups[0] != T.grp_slots || groups[1] != T.grp_user || !groups.some(g => g.indexOf(T.grp_system) == 0)) fail('groupes de la liste des profils', groups);
  const pgroups = await pg.evaluate(() => [...document.querySelectorAll('#edProc optgroup')].map(g => g.label + ':' + g.children.length));
  if (JSON.stringify(pgroups) != JSON.stringify([T.grp_user + ':2', T.grp_system + ':2', T.grp_other + ':1'])) fail('groupes des profils d\'impression', pgroups);
  // rien change : Enregistrer ferme sans rien envoyer
  await pg.click('#edSave');
  if ((await form(pg)) || (await sent(pg, 'edit_apply')).length) fail('rien de changé : la fenêtre se referme simplement');
  // Echap ferme la modification, pas la fenetre
  await pg.click('#editTpl'); await pg.evaluate(m => window.__recv(m), edit);
  await pg.keyboard.press('Escape');
  if ((await form(pg)) || await pg.evaluate(() => document.getElementById('dlg').classList.contains('hidden'))) fail('Échap : modification fermée, fenêtre gardée');
  // changements : T1 Standard, T2 JAYO PETG (sa couleur suit), T4 couleur de la palette, profil 0.12, plaque PEI texturee
  await pg.click('#editTpl'); await pg.evaluate(m => window.__recv(m), edit);
  if ((await sent(pg, 'edit_open')).length != 3) fail('« Modifier » redemande les listes');
  const jayo = edit.profiles.findIndex(p => p.name == 'JAYO PETG');
  await pg.selectOption('#tplEdit select[data-ef="0"]', 'Standard');
  await pg.selectOption('#tplEdit select[data-ep="1"]', String(jayo));
  f = await form(pg);
  if (f.cols[1] != '#FF6A13') fail('profil choisi : sa couleur va sur la bobine', f);
  await pg.click('#tplEdit input.pick[data-eh="3"]');
  if (!(await pg.$('.pal'))) fail('palette sur la couleur de T4');
  await pg.click('.pal .palc[data-c="#0056B8"]');
  await pg.selectOption('#edProc', 'PLA - U1 - 0.12 Fin');
  await pg.selectOption('#edBed', 'Textured PEI Plate');
  f = await form(pg);
  if (f.cols[3] != '#0056B8' || f.proc != 'PLA - U1 - 0.12 Fin') fail('couleur de la palette, profil', f);
  await pg.waitForTimeout(150);
  await pg.screenshot({ path: path.join(outDir, 'fenetre_modifier.png') });
  const boxes = {};
  boxes.edit = await pg.evaluate(s => { const a = document.querySelector('#dlg .dbody .col:last-child').getBoundingClientRect(), b = document.getElementById('tplEdit').getBoundingClientRect();
    return [a.left - 4, a.top + 4, a.right + 4, b.bottom + 18].map(x => Math.round(x * s)); }, S);
  await pg.click('#edSave');
  const ap = await sent(pg, 'edit_apply');
  const want = { command: 'edit_apply', key: edit.key, heads: [{ i: 1, pick: jayo, color: '#FF6A13' }, { i: 3, pick: 3, color: '#0056B8' }], flows: { 0: 'Standard' },
    token: '', process: 'PLA - U1 - 0.12 Fin', bed: 'Textured PEI Plate' };
  if (ap.length != 1 || JSON.stringify(ap[0]) != JSON.stringify(want)) fail('changements envoyés au plugin', ap);
  f = await form(pg);
  if (!f || !(await pg.evaluate(() => document.getElementById('edSave').disabled))) fail('pendant l\'enregistrement : boutons désactivés', f);
  // le plugin repond : modification fermee, reglages modifies affiches
  await pg.evaluate(m => window.__recv(m), done);
  await pg.evaluate(m => window.__recv(m), after);
  const v1 = await pg.evaluate(() => ({ form: !document.getElementById('tplEdit').classList.contains('hidden'), rig: document.getElementById('dlgRig').textContent,
    cap: document.getElementById('capMsg').textContent, choice: document.querySelector('#tplChoices label.on').textContent }));
  if (v1.form || !v1.rig.includes('JAYO PETG') || !v1.rig.includes('PLA - U1 - 0.12 Fin') || !v1.cap.includes('U1') || !v1.choice.toLowerCase().includes(after.saved.when.slice(0, 8).toLowerCase())) fail('réglages modifiés affichés', v1);
  await pg.waitForTimeout(100);
  await pg.screenshot({ path: path.join(outDir, 'fenetre_modifies.png') });
  boxes.rig = await pg.evaluate(s => { const a = document.querySelector('#dlg .dbody').getBoundingClientRect(), b = document.getElementById('dlgRig').getBoundingClientRect();
    return [a.left, a.top, a.right, b.bottom + 14].map(x => Math.round(x * s)); }, S);
  // erreur du plugin : dans la fenetre
  await pg.click('#editTpl'); await pg.evaluate(m => window.__recv(m), edit);
  await pg.selectOption('#edBed', 'Cool Plate'); await pg.click('#edSave');
  await pg.evaluate(m => window.__recv(m), { command: 'edit_error', text: 'le profil « X » n\'est plus dans Orca' });
  f = await form(pg);
  if (!f || !f.text.includes('« X »') || await pg.evaluate(() => document.getElementById('edSave').disabled)) fail('erreur affichée dans la modification', f);
  await pg.click('#edCancel');
  if (await form(pg)) fail('Annuler');
  // « Reglages actuels d'Orca » : rien a modifier
  await pg.evaluate(() => { const r = document.querySelector('#tplChoices input[value="current"]'); r.checked = true; r.dispatchEvent(new Event('change', { bubbles: true })); });
  const v2 = await pg.evaluate(() => ({ btn: !document.getElementById('editTpl').classList.contains('hidden'), ok: document.getElementById('dlgRig').classList.contains('edok') }));
  if (v2.btn || v2.ok) fail('réglages actuels d\'Orca : pas de modification', v2);
  await pg.click('#dlgRig .tc[data-ek="h0"]');
  if ((await sent(pg, 'edit_open')).length != 4) fail('réglages actuels : un clic ne demande rien', await sent(pg, 'edit_open'));
  // P1S : une buse, sous les filaments
  const p1 = await browser.newPage({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1 });
  p1.on('pageerror', e => errors.push(String(e)));
  await p1.addInitScript(bridge);
  await p1.goto('file://' + path.resolve(pageFile));
  await p1.evaluate(m => window.__recv(m), load('p1s_state.json'));
  await p1.click('#openSet'); await p1.click('#editTpl'); await p1.evaluate(m => window.__recv(m), load('p1s_edit.json'));
  const v3 = await p1.evaluate(() => ({ rows: document.querySelectorAll('#tplEdit select[data-ep]').length, labels: [...document.querySelectorAll('#tplEdit .el')].map(e => e.textContent),
    noz: [...document.querySelectorAll('#tplEdit .ex2 select[data-ef]')].map(s => s.value), lab: (document.querySelector('label[for="edF0"]') || {}).textContent }));
  if (v3.rows != 4 || v3.labels.join() != '1,2,3,4' || JSON.stringify(v3.noz) != '["Standard"]' || v3.lab != L[load('p1s_state.json').lang].nozzle_card) fail('P1S : 4 filaments, la buse dessous', v3);
  await p1.screenshot({ path: path.join(outDir, 'p1s_modifier.png') });
  if (errors.length) fail('erreurs de la page', errors);
  fs.writeFileSync(path.join(outDir, 'boxes.json'), JSON.stringify(boxes));
  await browser.close();
})().catch(e => fail(String(e && e.stack || e)));
