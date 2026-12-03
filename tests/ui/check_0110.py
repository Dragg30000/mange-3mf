"""Verifie dans Chrome la modification des reglages memorises de la 0.11.0 (fenetre des reglages) avec les vrais messages
du plugin (faux OrcaSlicer 2.5.1, U1 a 4 tetes avec buses Standard / High Flow, tes prereglages et ceux d'Orca, profils
d'impression) : bouton « Modifier » et clic sur une tete, lecture des listes, une ligne par tete (couleur, profil de
filament, buse), profil d'impression et plaque, couleur suivant le profil choisi, palette, changements envoyes au
plugin, reglages modifies affiches ; Annuler, Echap, rien de change, erreur, « Reglages actuels d'Orca » (pas de
modification) ; P1S (une buse + AMS) : buse sous les filaments. Fait aussi 17_modifier.png et 18_modifies.png
(docs/captures).
Usage : python tests/ui/check_0110.py [dossier_captures] [langues...]   (Node, playwright-core installe ici, Chrome)."""
import importlib, json, os, subprocess, sys, tempfile
from PIL import Image
UI = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(UI)
sys.path.insert(0, TESTS)
from common import fake_template
import fake_orca, make_samples, printer_configs
from fake_orca import FakePreset, preset_from

U1_VARIANTS = {
    "extruder_variant_list": ["Direct Drive Standard,Direct Drive High Flow"] * 4,
    "printer_extruder_variant": ["Direct Drive Standard", "Direct Drive High Flow"] * 4,
    "printer_extruder_id": ["1", "1", "2", "2", "3", "3", "4", "4"],
    "nozzle_volume_type": ["High Flow", "High Flow", "Standard", "High Flow"],
    "default_nozzle_volume_type": ["Standard"] * 4,
}


def prepare(lang):
    tmp = tempfile.mkdtemp()
    home = os.path.join(tmp, "home"); dl = os.path.join(home, "Downloads"); os.makedirs(dl)
    os.environ["HOME"] = home; os.environ["USERPROFILE"] = home
    tcfg = fake_template(slot_colors=("#000000", "#F2C230", "#E53935", "#E53935"), types=("TPU", "PLA", "PLA", "TPU")).config
    tcfg["filament_settings_id"] = ["FDplast TPU @System", "Anycubic PLA", "CAILAB PLA", "FDplast TPU @System"]
    tcfg["print_settings_id"] = "PLA - U1 - 0.20 Standard TEST 0.28 V1"
    tcfg["curr_bed_type"] = "High Temp Plate"
    tcfg.update(json.loads(json.dumps(U1_VARIANTS)))
    orca, st, cur = fake_orca.install(os.path.join(tmp, "storage"), tcfg)
    st["language"] = {"fr": "fr_FR", "en": "en_US", "de": "de_DE"}.get(lang) or lang
    sys.modules.pop("mange_3mf_any", None)
    m = importlib.import_module("mange_3mf_any")
    st["printer"] = tcfg["printer_settings_id"]
    st["presets"] = [
        FakePreset("JAYO PETG", preset_from(tcfg, 1, "JAYO PETG", changes={"filament_type": ["PETG"], "default_filament_colour": ["#FF6A13"]})),
        FakePreset("Rosa3D PLA", preset_from(tcfg, 1, "Rosa3D PLA", changes={"default_filament_colour": ["#F55A74"]})),
        FakePreset("eSUN TPU 95A", preset_from(tcfg, 0, "eSUN TPU 95A", changes={"filament_type": ["TPU"]})),
        FakePreset("Generic PLA @System", dict(preset_from(tcfg, 1, "Generic PLA @System", changes={"filament_vendor": ["Generic"]})),
                   user=False, system=True),
        FakePreset("Bambu PLA Basic @System", dict(preset_from(tcfg, 1, "Bambu PLA Basic @System", changes={"filament_vendor": ["Bambu Lab"]})),
                   user=False, system=True),
    ]
    pv = {"layer_height": "0.2", "wall_loops": "2", "compatible_printers": "", "compatible_printers_condition": ""}
    st["processes"] = [
        FakePreset("PLA - U1 - 0.20 Standard TEST 0.28 V1", pv), FakePreset("PLA - U1 - 0.12 Fin", dict(pv, layer_height="0.12")),
        FakePreset("0.20 Standard @Snapmaker U1 (0.4 nozzle)", pv, user=False, system=True),
        FakePreset("0.28 Draft @Snapmaker U1 (0.4 nozzle)", dict(pv, layer_height="0.28"), user=False, system=True),
        FakePreset("P1S 0.20", pv, compatible=False),
    ]
    st["plugin"]().register_capabilities()
    tab = st["caps"][0]()
    html = tab.get_ui()
    w = st["page"]
    tab.on_message({"command": "init"}); w.wait("recent")
    tab.on_message({"command": "capture"}); state = w.wait("state", 2)
    tab.on_message({"command": "edit_open"}); edit = w.wait("edit")
    names = [p["name"] for p in edit["profiles"]]
    # ce que la page enverra (check dans render_0110.js) : T1 High Flow -> Standard, T2 -> JAYO PETG, profil 0.12, plaque PEI
    tab.on_message({"command": "edit_apply", "key": edit["key"], "heads": [{"i": 1, "pick": names.index("JAYO PETG"), "color": "#FF6A13"}],
                    "flows": {"0": "Standard"}, "process": "PLA - U1 - 0.12 Fin", "bed": "Textured PEI Plate"})
    done = w.wait("edit_done"); after = w.wait("state", 3)
    # P1S (une buse + AMS)
    pcfg = printer_configs.config_for(m, fake_template().config, "Bambu Lab P1S 0.4 nozzle")
    p1s = m.Template(pcfg, "BambuStudio-02.08.01.55", "2.5.1")
    p1s_edit = dict(m.edit_choices(p1s), command="edit")
    conv = m.Converter()
    p1s_state = dict(after, saved=dict(conv.template_summary(p1s), target=True), printers=[dict(conv.template_summary(p1s), target=True)])
    data = os.path.join(tmp, "data"); os.makedirs(data)
    for name, obj in (("state.json", state), ("edit.json", edit), ("done.json", done), ("after.json", after),
                      ("p1s_state.json", p1s_state), ("p1s_edit.json", p1s_edit)):
        json.dump(obj, open(os.path.join(data, name), "w"))
    open(os.path.join(tmp, "page.html"), "w", encoding="utf-8").write(html)
    errors = [x for x in w.posts if x["command"] in ("error", "edit_error")]
    if errors:
        sys.exit("ECHEC : erreur du plugin : %s" % errors)
    return tmp, data


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="mange3mf_0110_")
    langs = sys.argv[2:] or ["fr", "en"]
    for lang in langs:
        tmp, data = prepare(lang)
        d = os.path.join(out, lang)
        subprocess.run(["node", os.path.join(UI, "render_0110.js"), os.path.join(tmp, "page.html"), data, d], check=True, cwd=UI)
        box = json.load(open(os.path.join(d, "boxes.json")))
        for src, dst, k in (("fenetre_modifier.png", "17_modifier.png", "edit"), ("fenetre_modifies.png", "18_modifies.png", "rig")):
            x0, y0, x1, y1 = box[k]
            Image.open(os.path.join(d, src)).convert("RGB").crop((x0, y0, x1, y1)).save(os.path.join(d, dst))
        print("0.11.0 (%s) : reglages modifies dans la fenetre OK, captures dans %s" % (lang, d))
