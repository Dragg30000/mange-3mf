"""Fusion de couleurs (0.8.1) : plusieurs couleurs du modele sur un seul filament. Plan fusionne verifie et converti
(deux bleus presque pareils sur un filament apres les tetes de la U1, deux couleurs sur une tete avec une case libre a
la place de l'autre), couleur et profil du filament, pieces et peinture, alertes de matiere, memoire des choix, choix
reportes sur une nouvelle analyse ; dans un faux Orca : plan fusionne de l'onglet donne au panneau, converti par le
panneau, nouvelle analyse (supports) sans erreur."""
import importlib, io, json, os, re, shutil, sys, tempfile, zipfile
from common import ok, done, fake_template, OUT
import fake_orca, make_samples
import mange_3mf_any as m

tpl = fake_template()
path = make_samples.twin_colors(os.path.join(OUT, "jumelles.3mf"))
src = m.Source3MF(open(path, "rb").read(), "jumelles.3mf")
ana = m.analyze(src, tpl, with_thumbs=False)
f0 = ana["files"][0]
rows = f0["slots"]


def at(color):
    return next(i for i, s in enumerate(rows) if s.get("color") == color)


BLUE, TWIN, PINK, WHITE, YELLOW = at("#1E5BD8"), at("#1F5CD9"), at("#FF2DD4"), at("#FFFFFF"), at("#FFE11A")


def plan():
    """Plan propose par l'analyse, comme la page l'envoie."""
    return [{"plates": f0["plates"], "slots": [{"src": list(s["src"]), "base": s["base"], "color": None} for s in rows]}]


def merge(p, frm, to, color="#1E5BD8", free=None):
    """Comme la page : la ligne frm rejoint la ligne to ; sur une tete, une case libre la remplace."""
    sl = p[0]["slots"]
    sl[to]["src"] = sl[to]["src"] + sl[frm]["src"]
    sl[to]["color"] = color
    if free is None:
        free = frm < tpl.head_count
    if free:
        sl[frm] = {"src": [], "base": frm, "color": None}
    else:
        del sl[frm]
    return p


def settings(res):
    return json.loads(zipfile.ZipFile(io.BytesIO(res[0]["data"])).read("Metadata/project_settings.config"))


def extruders(res):
    ms = zipfile.ZipFile(io.BytesIO(res[0]["data"])).read("Metadata/model_settings.config").decode()
    return sorted({int(x) for x in re.findall(r'<metadata key="extruder" value="(\d+)"', ms)})


print("== l'analyse : deux bleus presque pareils, meme profil, rien de fusionne d'office")
ok(len(rows) == 7 and all(r["src"] for r in rows), "7 couleurs, 7 lignes (%s)" % [r["name"] for r in rows])
ok(BLUE >= tpl.head_count and TWIN == BLUE + 1 and rows[BLUE]["base"] == rows[TWIN]["base"],
   "bleus en %d et %d (apres les %d tetes), meme profil %d" % (BLUE + 1, TWIN + 1, tpl.head_count, rows[BLUE]["base"]))

print("== deux couleurs sur un filament, apres les tetes de la U1")
plain = m.convert(src, tpl, plan())
p1 = merge(plan(), TWIN, BLUE)
clean = m.check_plan(src, tpl, p1)[0]["slots"]
ok(len(clean) == 6 and clean[BLUE]["src"] == rows[BLUE]["src"] + rows[TWIN]["src"] and clean[BLUE]["pick"] == "#1E5BD8",
   "plan verifie : 6 filaments, le bleu a les deux couleurs (%s)" % clean[BLUE]["src"])
res = m.convert(src, tpl, p1)
pc = settings(res)
mp = res[0]["map"]
ok(res[0]["filaments"] == 6 and res[0]["colors"] == 6 and len(pc["filament_colour"]) == 6,
   "6 filaments dans le projet (7 sans la fusion : %d)" % plain[0]["filaments"])
ok(mp[rows[BLUE]["src"][0]] == mp[rows[TWIN]["src"][0]] == BLUE + 1, "les deux bleus sur le filament %d : %s" % (BLUE + 1, mp))
ok(mp[rows[PINK]["src"][0]] == PINK, "la couleur d'apres remonte d'un cran (rose : filament %d)" % mp[rows[PINK]["src"][0]])
ok(pc["filament_colour"][BLUE][:7].upper() == "#1E5BD8", "couleur du filament : celle envoyee (%s)" % pc["filament_colour"][BLUE])
ok(pc["filament_settings_id"][BLUE] == tpl.profile(rows[BLUE]["base"])[0], "profil du filament : %s" % pc["filament_settings_id"][BLUE])
ok(TWIN + 1 in extruders(plain) and extruders(res) == [e for e in extruders(plain) if e != TWIN + 1],
   "pieces du 2e bleu sur le filament %d : %s (avant : %s)" % (BLUE + 1, extruders(res), extruders(plain)))
mult = pc.get("flush_multiplier") or ["1"]
ok(len(pc["flush_volumes_matrix"]) == 36 * (len(mult) if isinstance(mult, list) else 1), "purge calculee pour 6 filaments")
nocol = m.convert(src, tpl, merge(plan(), TWIN, BLUE, color=None))
ok(settings(nocol)["filament_colour"][BLUE][:7].upper() == tpl.slot_colors[rows[BLUE]["base"]].upper(),
   "sans couleur envoyee : celle de ta bobine (%s)" % settings(nocol)["filament_colour"][BLUE])

print("== deux couleurs sur une tete : une case libre garde la place de l'autre")
p2 = merge(plan(), YELLOW, WHITE, color="#FFFFFF")
res2 = m.convert(src, tpl, p2)
pc2, mp2 = settings(res2), res2[0]["map"]
ok(res2[0]["filaments"] == 7 and res2[0]["colors"] == 6, "7 filaments dont une case libre, 6 couleurs")
ok(mp2[rows[YELLOW]["src"][0]] == mp2[rows[WHITE]["src"][0]] == WHITE + 1 and mp2[rows[BLUE]["src"][0]] == BLUE + 1,
   "blanc et jaune sur le filament %d, les autres a leur place : %s" % (WHITE + 1, mp2))
ok(pc2["filament_settings_id"][YELLOW] == tpl.profile(YELLOW)[0] and pc2["filament_colour"][YELLOW] == tpl.config["filament_colour"][YELLOW],
   "case libre : ta bobine %d (%s)" % (YELLOW + 1, pc2["filament_colour"][YELLOW]))
ok(YELLOW + 1 not in extruders(res2), "aucune piece sur la case libre : %s" % extruders(res2))

print("== alerte de matiere pour chaque couleur d'un filament")
p3 = merge(plan(), PINK, BLUE)
warn = [w for w in m.convert(src, tpl, p3)[0]["report"]["warnings"]]
ok(any(("Filament %d" % (BLUE + 1)) in w and "rose" in w and "PETG" in w for w in warn), "rose (PETG) sur le bleu (PLA) : %s" % warn)
ok(not any("Filament %d" % (PINK + 1) in w and "rose" in w for w in warn), "plus d'alerte pour l'ancienne place du rose")
r3 = m.convert(src, tpl, p3)
o3 = m.Source3MF(r3[0]["data"], "o3.3mf")
mesh21 = o3.mesh(("3D/Objects/bottom_white_1.model", "21"))
ok(mesh21 is not None and mesh21.states == {BLUE + 1}, "peinture rose sur le filament du bleu (%s)" % (mesh21 and mesh21.states))
o1 = m.Source3MF(res[0]["data"], "o1.3mf")
ok([pt.extruder for pt in o1.objects["8"].parts] == [mp[2], mp[6]] * 2 == [WHITE + 1, BLUE + 1] * 2,
   "pieces blanc / 2e bleu de l'objet 8 : %s" % [pt.extruder for pt in o1.objects["8"].parts])
p4 = merge(plan(), TWIN, BLUE)
ok(not any("Filament %d" % (BLUE + 1) in w for w in m.convert(src, tpl, p4)[0]["report"]["warnings"]),
   "deux PLA sur un profil PLA : pas d'alerte")
mono = m.convert(src, tpl, [{"plates": f0["plates"], "slots": [{"src": [i for r in rows for i in r["src"]], "base": 0, "color": None}]}])
ok(len([w for w in mono[0]["report"]["warnings"] if w.startswith("Filament 1 ")]) == 1, "toutes les couleurs sur un filament : une alerte par matiere")

print("== memoire des choix : rien de retenu pour une ligne fusionnee")
choices = {}
p5 = merge(plan(), TWIN, BLUE)
p5[0]["slots"][BLUE]["base"] = 0
ok(not m.learn_choices(choices, src, tpl, p5, ana["files"]) and not choices, "profil change sur la ligne fusionnee : pas retenu")
p5[0]["slots"][0]["base"] = 2
ok(m.learn_choices(choices, src, tpl, p5, ana["files"]) and len(choices) == 1, "profil change sur une autre ligne : retenu (%d)" % len(choices))

print("== nouvelle analyse du meme 3MF : tes autres choix reportes, la page refait la fusion")
old = merge(plan(), TWIN, BLUE)
old[0]["slots"][0]["base"] = 2
old[0]["slots"][BLUE]["base"] = 1
again = m.analyze(src, tpl, with_thumbs=False)
m.carry_choices(old, [(p["name"], p["group"]) for p in ana["profiles"]], again["profiles"], again["files"])
ns = again["files"][0]["slots"]
ok(len(ns) == 7 and ns[0]["base"] == 2, "choix d'une autre ligne reporte, 7 lignes (fusion refaite par la page)")
ok(ns[BLUE]["base"] == rows[BLUE]["base"] and not ns[BLUE].get("pick"), "ligne fusionnee : pas reportee ici")

print("== dans un faux Orca : l'onglet fusionne, le panneau convertit le meme plan")
tmp = tempfile.mkdtemp()
home = os.path.join(tmp, "home"); dl = os.path.join(home, "Downloads"); os.makedirs(dl)
os.environ["HOME"] = home; os.environ["USERPROFILE"] = home
TW = os.path.join(dl, "Jumelles.3mf")
shutil.copy(path, TW)
orca, st, cur = fake_orca.install(os.path.join(tmp, "storage"), tpl.config, dock=True)
sys.modules.pop("mange_3mf_any", None)
mm = importlib.import_module("mange_3mf_any")
st["plugin"]().register_capabilities()
tab = st["caps"][0]()
tab.get_ui()
w = st["page"]
tab.on_message({"command": "init"}); w.wait("state")
tab.on_message({"command": "capture"}); w.wait("state", 2)
tab.on_lifecycle_event("ProjectOpened", type("C", (), {"name": TW})())
pn = st["panels"][0]
pn.send({"command": "init", "nav": "fr-FR"}); pn.wait("hello"); pn.wait("offer")
pn.send({"command": "eat"})
an = pn.wait("analysis")
tan = w.wait("analysis")
ok(tan["token"] == an["token"] and len(an["files"][0]["slots"]) == 7, "meme analyse dans l'onglet et le panneau (7 couleurs)")
merged = merge([{"plates": f["plates"], "slots": [{"src": s["src"], "base": s["base"], "color": None, "extra": False} for s in f["slots"]]}
                for f in an["files"]], TWIN, BLUE)
tab.on_message({"command": "plan", "token": an["token"], "files": merged})
got = pn.wait("plan")
ok(got["files"] == merged and mm.CONVERTER.jobs[an["token"]]["plan"] == merged, "plan fusionne recu par le panneau et garde")
pn.send({"command": "convert", "token": an["token"], "files": got["files"]})
b = pn.wait("built")
pn.send({"command": "write", "token": b["token"]})
r = pn.wait("result")
pcf = json.loads(zipfile.ZipFile(r["files"][0]["path"]).read("Metadata/project_settings.config"))
ok(r["files"][0]["filaments"] == 6 and len(pcf["filament_colour"]) == 6, "fichier ecrit : 6 filaments (%s)" % r["files"][0]["name"])
n_an = len([x for x in w.posts if x["command"] == "analysis"])
tab.on_message({"command": "replan", "token": an["token"], "supports": True})
ra = w.wait("analysis", n_an + 1)
ok(ra.get("kept") and len(ra["files"][0]["slots"]) == 7, "supports : nouvelle analyse, tes choix gardes (la page refait la fusion)")
ok(not any(x["command"] == "error" for x in w.posts + pn.posts), "aucune erreur")
done()
