"""Melange de filaments (0.10.0) : une couleur du modele faite avec 2 ou 3 vrais filaments, en couches qui alternent
(les filaments melanges d'OrcaSlicer 2.5). Melangeur identique a celui d'Orca (valeurs de reference calculees avec son
FilamentMixerModel.hpp), plan verifie (filaments melanges a la fin, cases libres gardees, memes regles qu'Orca, matieres
differentes refusees), reglages ecrits (filament_is_mixed, composants, parts, degrade, couleur, profil, tete), pieces et
peinture sur le filament melange, et le meme code dans l'onglet et le panneau ; dans un faux Orca : plan avec melange de
l'onglet donne au panneau, converti par le panneau."""
import importlib, io, json, os, re, shutil, sys, tempfile, zipfile
from common import ok, done, fake_template, variant_template, OUT
import fake_orca, make_samples
import mange_3mf_any as m

print("== melangeur : le calcul d'Orca 2.5 (valeurs de son FilamentMixerModel.hpp)")
tb = m._mix_tables()
ok(len(tb["p"]) == 330 and len(tb["c"]) == 990 and len(tb["i"]) == 3, "330 termes, 990 coefficients, 3 constantes")
LERP = [  # r1 g1 b1, r2 g2 b2, t -> r g b (lerp d'Orca, compile depuis ses sources)
    ((0, 33, 133), (252, 211, 0), 0.0199999996, (0, 36, 130)), ((255, 255, 255), (0, 0, 0), 0.163000003, (186, 211, 227)),
    ((193, 46, 31), (255, 255, 255), 0.620999992, (240, 155, 161)), ((0, 0, 0), (0, 0, 0), 0.337000012, (0, 6, 0)),
    ((255, 0, 0), (0, 0, 255), 0.648000002, (81, 0, 151)), ((224, 116, 55), (10, 41, 137), 0.105999999, (180, 113, 58)),
    ((213, 57, 178), (170, 11, 114), 0.579999983, (189, 23, 143)), ((195, 75, 214), (239, 137, 161), 0.5, (215, 105, 184)),
    ((108, 247, 124), (176, 133, 68), 0.261000007, (127, 213, 103)), ((52, 118, 121), (248, 194, 80), 0.550000012, (138, 167, 95))]
ok(all(m.mix_lerp(a, b, t) == list(r) for a, b, t, r in LERP), "lerp : 10 valeurs d'Orca retrouvees exactement")
MULTI = [(["#ABAC97", "#81B256", "#58CE72"], [19, 30, 67], "#71C36C"), (["#E11570", "#5CED2E", "#A234B2"], [48, 15, 20], "#C4396C"),
         (["#4C2741", "#85F7A4"], [78, 66], "#6B7574"), (["#2518AF", "#3BE77F"], [73, 29], "#2651A2")]
ok(all(m.mix_hex(c, w) == r for c, w, r in MULTI), "couleur d'un melange de 2 ou 3 filaments (blend_color_multi)")
ok(m.mix_hex(["#C12E1F", "#FFFFFF"], [70, 30]) == "#DB5C5D", "rouge 70 %% + blanc 30 %% : %s" % m.mix_hex(["#C12E1F", "#FFFFFF"], [70, 30]))
ok(m.mix_ratios([30, 70]) == "0.3000,0.7000" and m.mix_ratios([33, 33, 34]) == "0.3300,0.3300,0.3400", "parts ecrites comme Orca")
ok(m.mix_curve("1,0.1|0,0.95|0.5,0.5,nan,0.2") == "0.0000,0.9000|0.5000,0.5000,,0.2000|1.0000,0.1000"
   and m.mix_curve("0,0.5") == "" and m.mix_curve("x|0,0.2") == "", "courbe d'un degrade : triee, bornee, relue comme Orca")


def orca_check(cfg):
    """Regles de validate_mixed_filament_params d'Orca 2.5 (FilamentMixer.cpp) : [] si tout va."""
    errs = []
    mixed = [v == "1" for v in cfg["filament_is_mixed"]]
    n = len(cfg["filament_colour"])
    for key in m.FILAMENT_MIXED_DEFAULTS:
        if len(cfg[key]) != n:
            errs.append("%s : %d valeurs pour %d filaments" % (key, len(cfg[key]), n))
    phys = mixed.count(False)
    if any(mixed[:phys]) or not all(mixed[phys:]):
        errs.append("melanges pas tous a la fin")
    for i, mx in enumerate(mixed):
        if not mx:
            continue
        comps = [int(x) for x in cfg["filament_mixed_components"][i].split(",")]
        if len(comps) < 2 or len(set(comps)) != len(comps) or any(c < 1 or c > phys or c == i + 1 or mixed[c - 1] for c in comps):
            errs.append("filament %d : composants %s" % (i + 1, comps))
        rs = cfg["filament_mixed_sublayer_ratios"][i]
        if rs and (len(rs.split(",")) != len(comps) or any(float(x) <= 0 for x in rs.split(","))):
            errs.append("filament %d : parts %s" % (i + 1, rs))
        if cfg["filament_mixed_gradient"][i] == "1":
            if len(comps) != 2:
                errs.append("filament %d : degrade a %d filaments" % (i + 1, len(comps)))
            rg = cfg["filament_mixed_gradient_range"][i]
            if rg and not all(0 < float(x) < 1 for x in rg.split(",")):
                errs.append("filament %d : plage %s" % (i + 1, rg))
            cv = cfg["filament_mixed_gradient_curve"][i]
            if cv and len([s for s in cv.split("|") if s]) < 2:
                errs.append("filament %d : courbe %s" % (i + 1, cv))
    return errs


tpl = fake_template()
path = make_samples.twin_colors(os.path.join(OUT, "jumelles.3mf"))
src = m.Source3MF(open(path, "rb").read(), "jumelles.3mf")
ana = m.analyze(src, tpl, with_thumbs=False)
f0 = ana["files"][0]
rows = f0["slots"]
WHITE, YELLOW, RED, BLACK, BLUE, TWIN, PINK = range(7)


def plan():
    return [{"plates": f0["plates"], "slots": [{"src": list(s["src"]), "base": s["base"], "color": None} for s in rows]}]


def settings(res):
    return json.loads(zipfile.ZipFile(io.BytesIO(res[0]["data"])).read("Metadata/project_settings.config"))


print("== le rose fait avec le rouge et le blanc (apres les tetes de la U1)")
ok([r["color"] for r in rows] == ["#FFFFFF", "#FFE11A", "#E53935", "#000000", "#1E5BD8", "#1F5CD9", "#FF2DD4"],
   "7 couleurs du modele, le rose en dernier")
p = plan()
p[0]["slots"][PINK]["mix"] = {"of": [RED + 1, WHITE + 1], "ratios": [30, 70]}
clean = m.check_plan(src, tpl, p)[0]["slots"]
ok(len(clean) == 7 and clean[6]["mix"]["of"] == [3, 1] and clean[6]["base"] == rows[RED]["base"],
   "plan verifie : 6 vrais filaments puis le melange, profil du rouge (%s)" % clean[6]["mix"])
res = m.convert(src, tpl, p)
pc = settings(res)
want = m.mix_hex(["#E53935", "#FFFFFF"], [30, 70])
ok(res[0]["filaments"] == 7 and res[0]["map"][rows[PINK]["src"][0]] == 7, "7 filaments, le rose sur le 7 (le filament melange)")
ok(pc["filament_is_mixed"] == ["0"] * 6 + ["1"] and pc["filament_mixed_components"][6] == "3,1"
   and pc["filament_mixed_sublayer_ratios"][6] == "0.3000,0.7000", "reglages d'Orca : melange de 3 et 1, 30 % / 70 %")
ok(pc["filament_colour"][6][:7].upper() == want and pc["filament_colour"][2][:7].upper() == "#E53935",
   "couleur du filament melange : celle qu'Orca calcule (%s)" % want)
ok(pc["filament_settings_id"][6] == pc["filament_settings_id"][2], "profil du filament melange : celui du rouge (%s)" % pc["filament_settings_id"][6])
pos = [k for k in m.FILAMENT_POSITION_KEYS if isinstance(pc.get(k), list)]
ok(all(pc[k][6] == m.MIX_POSITION[k] for k in pos), "tete et buse : celles qu'Orca donne a un melange (%s)" % pos)
ok(orca_check(pc) == [], "le projet passe les regles d'Orca pour les melanges")
o1 = m.Source3MF(res[0]["data"], "o1.3mf")
mesh21 = o1.mesh(("3D/Objects/bottom_white_1.model", "21"))
ok(mesh21 is not None and mesh21.states == {7}, "peinture rose sur le filament melange (%s)" % (mesh21 and mesh21.states))
plain = settings(m.convert(src, tpl, plan()))
ok("filament_is_mixed" not in plain, "sans melange : pas de reglage de melange ajoute (comme avant)")
vt = variant_template()
va = m.analyze(src, vt, with_thumbs=False)
vp = [{"plates": f["plates"], "slots": [{"src": list(s["src"]), "base": s["base"], "color": None} for s in f["slots"]]} for f in va["files"]]
pinkv = next(i for i, s in enumerate(va["files"][0]["slots"]) if rows[PINK]["src"][0] in s["src"])
vp[0]["slots"].append(dict(vp[0]["slots"].pop(pinkv), mix={"of": [1, 2], "ratios": [50, 50]}))
vc = settings(m.convert(src, vt, vp))
k = len(vc["filament_colour"])
ok(vc["filament_map"][k - 1] == "1" and vc["filament_volume_map"][k - 1] == "0" and vc["filament_map"][:4] == ["1", "2", "3", "4"],
   "tete du filament melange : celle qu'Orca lui donne (%s / %s)" % (vc["filament_map"], vc["filament_volume_map"]))
ok(vc["filament_is_mixed"] == ["0"] * (k - 1) + ["1"] and orca_check(vc) == [],
   "reglages ou ta couleur melangee etait : remis a zero sauf le nouveau melange (%s)" % vc["filament_mixed_components"])

print("== une couleur d'une tete en melange : sa case libre garde sa place et peut servir au melange")
p = plan()
p[0]["slots"][YELLOW] = {"src": [], "base": YELLOW, "color": None}
p[0]["slots"].append({"src": list(rows[YELLOW]["src"]), "base": 0, "color": None, "mix": {"of": [YELLOW + 1, WHITE + 1], "ratios": [50, 50]}})
res = m.convert(src, tpl, p)
pc = settings(res)
ok(res[0]["filaments"] == 8 and res[0]["map"][rows[YELLOW]["src"][0]] == 8 and pc["filament_mixed_components"][7] == "2,1",
   "8 filaments : la case libre 2 (ta bobine) et le blanc font le jaune")
ok(pc["filament_colour"][7][:7].upper() == m.mix_hex([tpl.slot_colors[YELLOW], "#FFFFFF"], [50, 50]) and orca_check(pc) == [],
   "couleur avec celle de ta bobine (%s), regles d'Orca respectees" % pc["filament_colour"][7])

print("== case libre apres les tetes qui sert a un melange : gardee ; deux melanges, un degrade")
p = plan()
sl = p[0]["slots"][:5] + [{"src": [], "base": 1, "color": None}]
sl.append({"src": list(rows[TWIN]["src"]), "base": 3, "color": None,
           "mix": {"of": [6, 5], "ratios": [40, 60], "gradient": True, "dir": 1, "curve": "0,0.2|0.5,0.8|1,0.3", "per_part": True}})
sl.append({"src": list(rows[PINK]["src"]), "base": 2, "color": None, "mix": {"of": [1, 3, 2], "ratios": [20, 30, 50], "gradient": True}})
p[0]["slots"] = sl
res = m.convert(src, tpl, p)
pc = settings(res)
ok(res[0]["filaments"] == 8 and pc["filament_is_mixed"] == ["0"] * 6 + ["1", "1"], "6 vrais filaments (case libre gardee) et 2 melanges")
ok(pc["filament_mixed_gradient"][6] == "1" and pc["filament_mixed_gradient_range"][6] == "0.1000,0.9000"
   and pc["filament_mixed_gradient_curve"][6] == "0.0000,0.2000|0.5000,0.8000|1.0000,0.3000" and pc["filament_mixed_gradient_per_part"][6] == "1",
   "degrade de 6 vers 5 : sens, courbe et option par piece ecrits comme Orca")
ok(pc["filament_mixed_gradient"][7] == "0" and pc["filament_mixed_gradient_range"][7] == "" and pc["filament_mixed_components"][7] == "1,3,2"
   and pc["filament_mixed_sublayer_ratios"][7] == "0.2000,0.3000,0.5000", "trois filaments : pas de degrade (Orca le refuse)")
ok(orca_check(pc) == [], "regles d'Orca respectees : %s" % orca_check(pc))

print("== couleur en plus faite en melange (pas utilisee par le modele, pour peindre dans Orca)")
p = plan()
p[0]["slots"].append({"src": [], "base": 0, "color": None, "extra": True, "mix": {"of": [RED + 1, BLACK + 1], "ratios": [60, 40]}})
p[0]["slots"].append({"src": [], "base": 1, "color": "#00FF00", "extra": True})
res = m.convert(src, tpl, p)
pc = settings(res)
ok(res[0]["filaments"] == 9 and pc["filament_is_mixed"] == ["0"] * 8 + ["1"] and pc["filament_mixed_components"][8] == "3,4",
   "9 filaments : la couleur en plus normale avant, la couleur en plus melangee a la fin (3 et 4)")
ok(pc["filament_colour"][8][:7].upper() == m.mix_hex(["#E53935", "#000000"], [60, 40]) and pc["filament_colour"][7][:7].upper() == "#00FF00"
   and orca_check(pc) == [], "couleurs et regles d'Orca")
ok(sorted(res[0]["map"].values()) == list(range(1, 8)), "les couleurs du modele restent sur leurs filaments")

print("== refus : melange mal fait, matieres differentes, trop de filaments")


def refused(pl, tp=tpl, word=None):
    try:
        m.convert(src, tp, pl)
    except m.ConvertError as e:
        return word is None or word in str(e)
    return False


p = plan(); p[0]["slots"][PINK]["mix"] = {"of": [1], "ratios": [100]}
ok(refused(p), "un seul filament : refuse")
p = plan(); p[0]["slots"][PINK]["mix"] = {"of": [1, 1], "ratios": [50, 50]}
ok(refused(p), "deux fois le meme filament : refuse")
p = plan(); p[0]["slots"][PINK]["mix"] = {"of": [1, 9], "ratios": [50, 50]}
ok(refused(p), "filament qui n'existe pas : refuse")
tpg = fake_template(types=("PLA", "PETG", "PLA", "PLA"))
p = plan(); p[0]["slots"][PINK]["mix"] = {"of": [WHITE + 1, YELLOW + 1], "ratios": [50, 50]}
ok(refused(p, tpg, "PETG / PLA"), "PLA et PETG : refuse, comme Orca (%s)" % m.tr("mix_same", "PETG / PLA"))
p = plan(); p[0]["slots"][PINK]["mix"] = {"of": [WHITE + 1, RED + 1], "ratios": [50, 50]}
ok(not refused(p, tpg), "deux PLA avec un PETG ailleurs : accepte")
p = plan()
p[0]["slots"] += [{"src": [], "base": 0, "color": None, "extra": True} for _ in range(10)]
p[0]["slots"][PINK]["mix"] = {"of": [WHITE + 1, RED + 1], "ratios": [50, 50]}
ok(refused(p, word=m.tr("max_colors", m.MAX_PAINT_FILAMENTS)), "17 filaments avec le melange : refuse")

print("== memoire des choix : rien de retenu pour une couleur faite en melange")
choices = {}
p = plan(); p[0]["slots"][PINK].update(base=0, mix={"of": [1, 3], "ratios": [50, 50]})
ok(not m.learn_choices(choices, src, tpl, p, ana["files"]) and not choices, "profil du melange : pas retenu")

print("== le meme code dans l'onglet et le panneau, textes")
page, panel = m.page_html("fr"), m.panel_html("fr")
a, b = page.index("/* ---- melange (0.10.0) : debut"), page.index("/* ---- melange : fin ---- */")
ok(page[a:b] in panel and page.count("var MIXC=") == 1 and panel.count("var MIXC=") == 1, "melangeur et fenetre repris tels quels par le panneau")
c, d = page.index("/* melange (0.10.0) : debut */"), page.index("/* melange : fin */")
ok(page[c:d] in panel and "__MIXJS__" not in panel and "__MIXCSS__" not in panel, "style repris, rien d'oublie")
L = json.loads(panel[panel.index("var L=") + 6:panel.index(";\nvar nav")])
keys = [k for k in m.TEXTS["fr"] if k.startswith("mix_") and '"%s"' % k in panel]
ok(len(keys) >= 24 and all(all(L[g].get(k) for k in keys) for g in L), "panneau : les %d textes du melange dans chaque langue" % len(keys))

print("== dans un faux Orca : l'onglet fait un melange, le panneau convertit le meme plan")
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
w.wait("analysis")
mixed = [{"plates": f["plates"], "slots": [{"src": s["src"], "base": s["base"], "color": None, "extra": False} for s in f["slots"]]}
         for f in an["files"]]
mixed[0]["slots"][PINK]["mix"] = {"of": [RED + 1, WHITE + 1], "ratios": [30, 70], "gradient": False, "dir": 0, "curve": "", "per_part": False}
tab.on_message({"command": "plan", "token": an["token"], "files": mixed})
got = pn.wait("plan")
ok(got["files"] == mixed, "plan avec melange recu par le panneau")
pn.send({"command": "convert", "token": an["token"], "files": got["files"]})
bt = pn.wait("built")
pn.send({"command": "write", "token": bt["token"]})
r = pn.wait("result")
pcf = json.loads(zipfile.ZipFile(r["files"][0]["path"]).read("Metadata/project_settings.config"))
ok(pcf["filament_is_mixed"][-1] == "1" and pcf["filament_mixed_components"][-1] == "3,1" and len(pcf["filament_colour"]) == 7,
   "fichier ecrit avec le filament melange (%s)" % r["files"][0]["name"])
ok(not any(x["command"] == "error" for x in w.posts + pn.posts), "aucune erreur")
done()
