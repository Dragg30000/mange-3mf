"""Reglages memorises modifies dans la fenetre (0.11.0) : types de buse proposes, filament et couleur d'une tete,
buse, profil d'impression, plaque ; listes lues dans Orca ; messages de la page ; conversion avec les reglages
modifies."""
import importlib, json, os, shutil, sys, tempfile, time
from common import ok, done, sample, variant_template, fake_template, VARIANT_PROFILES
import fake_orca
from fake_orca import FakePreset, preset_from, orca_serialize
import make_samples

U1_VARIANTS = {
    "extruder_variant_list": ["Direct Drive Standard,Direct Drive High Flow"] * 4,
    "printer_extruder_variant": ["Direct Drive Standard", "Direct Drive High Flow"] * 4,
    "printer_extruder_id": ["1", "1", "2", "2", "3", "3", "4", "4"],
    "nozzle_volume_type": ["Standard", "Standard", "Standard", "Standard"],
    "default_nozzle_volume_type": ["Standard"] * 4,
    "print_extruder_variant": ["Direct Drive Standard", "Direct Drive High Flow"],
    "print_extruder_id": ["1", "1"],
    "outer_wall_speed": ["200", "200"],
    "compatible_machine_expression_group": ["", "", "", "", "", "", "", ""],
}


def u1(t):
    t.config.update(json.loads(json.dumps(U1_VARIANTS)))
    return t


import mange_3mf_any as m

print("== types de buse")
ok(m.volume_of("Direct Drive High Flow") == "High Flow" and m.volume_of("Direct Drive Standard") == "Standard"
   and m.volume_of("Bowden TPU High Flow") == "TPU High Flow" and m.volume_of("Direct Drive") is None, "variante -> type de buse")
vt = u1(variant_template())
ok(m.nozzle_choices(vt.config) == [["Standard", "High Flow"]] * 4, "U1 : Standard / High Flow sur chaque tete")
c2 = dict(vt.config)
c2.pop("extruder_variant_list")
ok(m.nozzle_choices(c2) == [["Standard", "High Flow"]] * 4, "sans extruder_variant_list : lu dans printer_extruder_variant")
c3 = dict(vt.config, extruder_variant_list=["Direct Drive Standard"] * 4)
ok(m.nozzle_choices(c3) == [[]] * 4, "un seul type : rien a choisir")
ok(m.nozzle_choices(fake_template().config) == [[]] * 4, "reglages sans variantes (Snapmaker Orca) : rien a choisir")
ok(m.nozzle_choices({"nozzle_diameter": ["0.4"], "extruder_variant_list": ["Direct Drive Standard,Direct Drive High Flow"],
                     "nozzle_volume_type": ["High Flow"]}) == [["Standard", "High Flow"]], "une buse (P1S...)")

import printer_configs
for name, want in (("Bambu Lab P1S 0.4 nozzle", [["Standard", "High Flow"]]),
                   ("Bambu Lab H2D 0.4 nozzle", [["Standard", "High Flow", "E3D High Flow"], ["Standard", "High Flow", "TPU High Flow", "E3D High Flow"]]),
                   ("Snapmaker U1 (0.4 nozzle)", [["Standard", "High Flow"]] * 4), ("Prusa XL 5T 0.4 nozzle", [[]] * 5)):
    pcfg = printer_configs.config_for(m, fake_template().config, name)
    ok(m.nozzle_choices(pcfg) == want and m.nozzle_types(pcfg) == ["Standard"] * len(want),
       "vrai profil d'Orca %s : %s" % (name, m.nozzle_choices(pcfg)))
pcfg = printer_configs.config_for(m, fake_template().config, "Bambu Lab P1S 0.4 nozzle")
p1s = m.Template(pcfg, "x", "2.5.1")
cfg = m.edited_config(p1s, flows={0: "High Flow"})
ok(cfg["nozzle_volume_type"] == ["High Flow"] and p1s.kind == "box", "P1S : buse en High Flow (reglage ajoute)")

print("== buse, plaque : rien d'autre ne change")
cfg = m.edited_config(vt, flows={1: "High Flow", 3: "High Flow"}, bed="High Temp Plate")
ok(cfg["nozzle_volume_type"] == ["Standard", "High Flow", "Standard", "High Flow"], "T2 et T4 en High Flow : %s" % cfg["nozzle_volume_type"])
ok(cfg["filament_volume_map"] == ["0", "1", "0", "1", "0", "0"], "filament_volume_map suit la tete de chaque filament : %s" % cfg["filament_volume_map"])
ok(cfg["curr_bed_type"] == "High Temp Plate", "plaque haute temperature")
diff = sorted(k for k in set(cfg) | set(vt.config) if cfg.get(k) != vt.config.get(k))
ok(diff == ["curr_bed_type", "filament_volume_map", "nozzle_volume_type"], "seulement ces reglages changes : %s" % diff)
ok(vt.config["nozzle_volume_type"] == ["Standard"] * 4, "les reglages d'origine ne sont pas touches")
auto = u1(variant_template())
auto.config["filament_map"] = ["1"] * 6
cfg = m.edited_config(auto, flows={1: "High Flow", 3: "High Flow"})
ok(cfg["filament_volume_map"] == ["0", "1", "0", "1", "0", "0"],
   "U1 avec filament_map a 1 partout (mode Auto) : chaque filament sur sa tete, au-dela celui de T1 : %s" % cfg["filament_volume_map"])
cfg = m.edited_config(vt, flows={"0": "Extra High Flow", 9: "High Flow", 2: "Turbo"})
ok(cfg["nozzle_volume_type"] == ["Extra High Flow", "Standard", "Standard", "Standard"], "buse hors liste ou type inconnu ignores")
short = u1(variant_template())
short.config["nozzle_volume_type"] = ["High Flow"]
cfg = m.edited_config(short, flows={2: "High Flow"})
ok(cfg["nozzle_volume_type"] == ["High Flow", "Standard", "High Flow", "Standard"], "liste trop courte completee : %s" % cfg["nozzle_volume_type"])

print("== filament et couleur d'une tete")
pre = FakePreset("JAYO PETG", preset_from(vt.config, 2, "JAYO PETG",
                 changes={"filament_type": ["PETG"], "nozzle_temperature": ["245", "250"], "default_filament_colour": ["#FF6A13"]},
                 inherits="Generic PETG @System", condition="printer_model=~/.*U1.*/", filament_id="GFG99"))
fp = m.FilamentPreset.read(pre)
heads = [None, {"base": 1, "preset": fp, "color": "#FF6A13"}, {"base": 0, "preset": None, "color": None}, None]
cfg = m.edited_config(vt, heads=heads)
k = vt.slot_count
ok(cfg["filament_settings_id"] == ["PLA Blanc", "JAYO PETG", "PLA Blanc", "PLA Bleu", "PLA Vert"], "profils : %s" % cfg["filament_settings_id"])
ok(cfg["filament_type"] == ["PLA", "PETG", "PLA", "PLA", "PLA"], "matieres")
ok(cfg["filament_colour"][:4] == ["#FFFFFF", "#FF6A13", "#FFFFFF", "#1E5BD8"], "couleurs : %s" % cfg["filament_colour"])
nt = vt.config["nozzle_temperature"]
ok(cfg["nozzle_temperature"] == nt[0:2] + ["245", "250"] + nt[0:2] + nt[6:10], "temperatures par variante : %s" % cfg["nozzle_temperature"])
ok(cfg["filament_ids"][1] == "GFG99" and cfg["inherits_group"][2] == "Generic PETG @System"
   and cfg["different_settings_to_system"][2] == "", "identifiant, parent, aucun ecart note pour le prereglage")
ok(cfg["filament_map"] == ["1", "2", "3", "4", "1"], "chaque filament reste sur sa tete : %s" % cfg["filament_map"])
ok(len(cfg["filament_colour"]) == k and cfg["filament_is_mixed"] == ["0"] * k, "5 filaments, la couleur melangee memorisee retiree")
same = [key for key in vt.config if isinstance(vt.config[key], list) and len(vt.config[key]) == 2 * vt.filament_total
        and key in m.FILAMENT_VARIANT_KEYS and cfg[key][0:2] != vt.config[key][0:2]]
ok(not same, "T1 inchangee (%s)" % same[:3])
ok(cfg["print_settings_id"] == vt.config["print_settings_id"] and cfg["curr_bed_type"] == vt.config["curr_bed_type"],
   "profil d'impression et plaque inchanges")

print("== profil d'impression")
praw = {"layer_height": "0.28", "outer_wall_speed": "150,180", "wall_loops": "3", "inherits": "0.20mm Standard @Snapmaker U1",
        "compatible_printers": orca_serialize(["Snapmaker U1 (0.4 nozzle)"], True), "compatible_printers_condition": "",
        "print_extruder_variant": orca_serialize(["Direct Drive Standard", "Direct Drive High Flow"], True),
        "filename_format": "{input_filename_base}.gcode", "post_process": "", "print_settings_id": "XX",
        "not_in_project": "1", "filament_settings_id": '"oops"'}
proc = m.ProcessPreset("PLA - U1 - 0.28 Draft", praw)
cfg = m.edited_config(vt, process=proc)
ok(cfg["print_settings_id"] == "PLA - U1 - 0.28 Draft", "nom du profil")
ok(cfg["layer_height"] == "0.28" and cfg["wall_loops"] == "3" and cfg["outer_wall_speed"] == ["150", "180"],
   "valeurs : couche %s, parois %s, vitesse %s" % (cfg["layer_height"], cfg["wall_loops"], cfg["outer_wall_speed"]))
ok(cfg["print_extruder_variant"] == ["Direct Drive Standard", "Direct Drive High Flow"], "textes par variante")
ok(cfg["filename_format"] == "{input_filename_base}.gcode" and cfg["post_process"] == [], "texte et liste vide")
ok("not_in_project" not in cfg and cfg["filament_settings_id"] == vt.config["filament_settings_id"],
   "reglage absent du projet ignore, noms des filaments pas touches")
ok(cfg["inherits_group"][0] == "0.20mm Standard @Snapmaker U1" and cfg["inherits_group"][1:] == vt.config["inherits_group"][1:],
   "parent du profil en tete de inherits_group : %s" % cfg["inherits_group"][:2])
ok(cfg["different_settings_to_system"][0] == "" and cfg["different_settings_to_system"][1:] == vt.config["different_settings_to_system"][1:],
   "aucun ecart note pour le profil")
ok(cfg["print_compatible_printers"] == ["Snapmaker U1 (0.4 nozzle)"], "imprimantes du profil")
sysproc = m.ProcessPreset("0.20mm Standard @Snapmaker U1 (0.4 nozzle)", dict(praw, inherits="fdm_process_U1"), system=True)
cfg = m.edited_config(vt, process=sysproc)
ok(cfg["inherits_group"][0] == "", "prereglage systeme : pas de parent (comme Orca)")
gcode = m.ProcessPreset("G", {"filename_format": "a\\nb\\\\c"})
ok(m.edited_config(vt, process=gcode)["filename_format"] == "a\nb\\c", "texte echappe par Orca relu")

print("== modele : date de modification gardee")
t2 = m.edited_template(vt, bed="Cool Plate")
ok(t2.edited_at and t2.captured_at == vt.captured_at and t2.key == vt.key, "meme imprimante, date de memorisation gardee, modifies le")
back = m.Template.from_json(json.loads(json.dumps(t2.to_json())))
ok(abs(back.edited_at - t2.edited_at) < 1e-6 and back.config["curr_bed_type"] == "Cool Plate", "relu tel quel")
ok("edited_at" not in vt.to_json(), "reglages jamais modifies : pas de date de modification")

print("== dans un faux Orca : listes, enregistrer")
tmp = tempfile.mkdtemp()
home = os.path.join(tmp, "home"); dl = os.path.join(home, "Downloads"); os.makedirs(dl)
os.environ["HOME"] = home; os.environ["USERPROFILE"] = home
make_samples.bambu_multiplate(os.path.join(dl, "Pokeballs X1C.3mf"))
tcfg = u1(fake_template()).config
tcfg["filament_volume_map"] = ["0", "0", "0", "0"]
orca, st, cur = fake_orca.install(os.path.join(tmp, "storage"), tcfg)
sys.modules.pop("mange_3mf_any", None)
m = importlib.import_module("mange_3mf_any")
st["printer"] = tcfg["printer_settings_id"]
st["presets"] = [
    FakePreset("JAYO PETG", preset_from(tcfg, 2, "JAYO PETG", changes={"filament_type": ["PETG"], "nozzle_temperature": ["245", "250"],
                                                                       "default_filament_colour": ["#FF6A13"]})),
    FakePreset("Generic PLA @System", dict(preset_from(tcfg, 0, "Generic PLA @System", changes={"filament_vendor": ["Generic"]}),
                                           compatible_printers_condition=""), user=False, system=True),
    FakePreset("Hidden PLA @System", preset_from(tcfg, 0, "Hidden PLA @System"), user=False, system=True, visible=False),
]
proc_vals = {"layer_height": "0.28", "outer_wall_speed": "150,180", "wall_loops": "3", "inherits": "0.20 Standard @Snapmaker U1 (0.4 nozzle)",
             "compatible_printers": "", "compatible_printers_condition": ""}
st["processes"] = [
    FakePreset("- Default process -", {}, user=False, default=True),
    FakePreset("0.20 Standard @Snapmaker U1 (0.4 nozzle)", dict(proc_vals, layer_height="0.2"), user=False, system=True),
    FakePreset("0.12 Fine @Snapmaker U1 (0.4 nozzle)", dict(proc_vals, layer_height="0.12"), user=False, system=True),
    FakePreset("0.20 Standard @BBL P1S", dict(proc_vals, layer_height="0.2"), user=False, system=True, compatible=False),
    FakePreset("PLA - U1 - 0.28 Draft", proc_vals),
    FakePreset("P1S rapide", proc_vals, compatible=False),
    FakePreset("Projet(x.3mf)", proc_vals, embedded=True),
]
st["plugin"]().register_capabilities()
tab = st["caps"][0]()
w = st["page"]
tab.on_message({"command": "init"})
w.wait("state")
tab.on_message({"command": "capture"})
w.wait("state", 2)
tab.on_message({"command": "edit_apply", "key": "snapmaker u1", "bed": "Cool Plate"})
err = w.wait("edit_error")
ok("Modifier" in err["text"], "enregistrer sans avoir ouvert : refuse (%s)" % err["text"])
tab.on_message({"command": "edit_open"})
ed = w.wait("edit")
names = [p["name"] for p in ed["profiles"]]
ok(names[:4] == tcfg["filament_settings_id"] and "JAYO PETG" in names and "Generic PLA @System" in names
   and "Hidden PLA @System" not in names, "profils de filament : tes cases, tes prereglages, ceux d'Orca montres : %s" % names)
ok(ed["kind"] == "tools" and ed["heads"] == 4 and ed["flows"] == ["Standard"] * 4 and ed["flow_choices"] == [["Standard", "High Flow"]] * 4,
   "4 tetes, buses Standard, au choix Standard / High Flow")
procs = [(p["name"], p["group"]) for p in ed["processes"]]
ok(procs == [("PLA - U1 - 0.28 Draft", "user"), ("0.12 Fine @Snapmaker U1 (0.4 nozzle)", "system"),
             ("0.20 Standard @Snapmaker U1 (0.4 nozzle)", "system"), ("P1S rapide", "other")],
   "profils d'impression : les tiens, ceux d'Orca pour la U1 par hauteur de couche, puis pour une autre : %s" % procs)
ok(ed["process"] == tcfg["print_settings_id"] and ed["bed"] == "Textured PEI Plate" and "High Temp Plate" in ed["beds"],
   "profil et plaque actuels")
jayo = names.index("JAYO PETG")
gen = names.index("Generic PLA @System")
tab.on_message({"command": "edit_apply", "key": ed["key"], "token": "",
                "heads": [{"i": 1, "pick": jayo, "color": "#ff6a13"}, {"i": 2, "pick": gen, "color": None}, {"i": 3, "pick": 0, "color": "#123456"}],
                "flows": {"0": "High Flow", "2": "High Flow"}, "bed": "High Temp Plate", "process": "PLA - U1 - 0.28 Draft"})
w.wait("edit_done")
state = w.wait("state", 3)
saved = state["saved"]
ok(saved["slots"][1]["name"] == "JAYO PETG" and saved["slots"][1]["type"] == "PETG" and saved["slots"][1]["color"] == "#FF6A13",
   "T2 : JAYO PETG orange")
ok(saved["slots"][2]["name"] == "Generic PLA @System", "T3 : prereglage systeme lu en entier")
ok(saved["slots"][3]["name"] == tcfg["filament_settings_id"][0] and saved["slots"][3]["color"] == "#123456", "T4 : profil de T1, couleur choisie")
ok(saved["flows"] == ["High Flow", "Standard", "High Flow", "Standard"], "buses : %s" % saved["flows"])
ok(saved["process"] == "PLA - U1 - 0.28 Draft" and saved["bed_type"] == "High Temp Plate", "profil et plaque")
ok(saved["when"].startswith("modifiés le") and "U1" in state["cap"] and "modifiés" in state["cap"], "« modifiés le … », %s" % state["cap"])
store = json.load(open(os.path.join(tmp, "storage", "reglages_memorises.json"), encoding="utf-8"))
t = store["printers"]["snapmaker u1"]
ok(t.get("edited_at") and t["config"]["layer_height"] == "0.28" and t["config"]["outer_wall_speed"] == ["150", "180"],
   "memorise dans le fichier des reglages")
ok(cur["print_settings_id"] == tcfg["print_settings_id"] and cur["filament_settings_id"] == tcfg["filament_settings_id"]
   and st["exports"] == 1, "Orca n'est pas touche (selection, aucun export de plus)")
tab.on_message({"command": "edit_apply", "key": ed["key"], "bed": "Cool Plate"})
ok("Modifier" in w.wait("edit_error", 2)["text"], "deuxieme enregistrement sans rouvrir : refuse")
tab.on_message({"command": "edit_open"})
ed2 = w.wait("edit", 2)
ok(ed2["flows"] == ["High Flow", "Standard", "High Flow", "Standard"] and ed2["process"] == "PLA - U1 - 0.28 Draft",
   "rouvert : les reglages modifies")
st["processes"] = st["processes"][:4]
tab.on_message({"command": "edit_apply", "key": ed2["key"], "process": "P1S rapide"})
ok("P1S rapide" in w.wait("edit_error", 3)["text"], "profil disparu d'Orca : message clair")
tab.on_message({"command": "edit_open"})
ed3 = w.wait("edit", 3)
ok(ed3["processes"][0] == {"name": "PLA - U1 - 0.28 Draft", "group": "slot", "layer": ""},
   "profil memorise qui n'est plus dans Orca : propose quand meme (dans tes reglages)")

print("== conversion avec les reglages modifies")
tab.on_message({"command": "analyze", "path": os.path.join(dl, "Pokeballs X1C.3mf"), "template": "saved"})
an = w.wait("analysis")
tab.on_message({"command": "convert", "token": an["token"], "template": "saved",
                "files": [{"plates": f["plates"], "slots": [{"src": s["src"], "base": s["base"]} for s in f["slots"]]} for f in an["files"]]})
b = w.wait("built")
tab.on_message({"command": "write", "token": b["token"]})
res = w.wait("result")
out = m.Source3MF(open(res["files"][0]["path"], "rb").read(), "x.3mf")
oc = out.config
ok(oc["nozzle_volume_type"] == ["High Flow", "Standard", "High Flow", "Standard"], "projet converti : buses %s" % oc["nozzle_volume_type"])
ok(oc["print_settings_id"] == "PLA - U1 - 0.28 Draft" and oc["layer_height"] == "0.28" and oc["curr_bed_type"] == "High Temp Plate",
   "projet converti : profil, couche 0.28, plaque haute temperature")
ok("Generic PLA @System" in oc["filament_settings_id"] and "PETG" not in oc["filament_type"],
   "projet converti : les profils PLA des tetes modifiees (T3 Generic PLA), pas le PETG de T2 : %s" % oc["filament_settings_id"])
done()
