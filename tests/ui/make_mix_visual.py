"""Captures du visuel « melange » (docs/visuals/08_mix.jpg, make_visuals.js) : le modele de make_captures.py, mais
avec un orange et un vert a la place du violet et du rose ; l'orange est fait en rouge + jaune, le vert en bleu + jaune.
Fait docs/captures/en/16_melange_fenetre.png et 16_melange_lignes.png (vraies donnees du plugin, faux OrcaSlicer).
Usage : python tests/ui/make_mix_visual.py   (Node, playwright-core installe ici, Chrome, Pillow)."""
import importlib, io, json, os, subprocess, sys, tempfile, zipfile
from PIL import Image
UI = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(UI)
ROOT = os.path.dirname(TESTS)
sys.path.insert(0, TESTS)
from common import variant_template
import fake_orca, make_samples

ORANGE, GREEN = "#F57C00", "#43A047"


def sample(path_out):
    """bambu_multiplate (7 couleurs, 6 plaques) avec un orange et un vert a la place du violet et du rose."""
    make_samples.bambu_multiplate(path_out, plate_label="Plate")
    z = zipfile.ZipFile(path_out)
    files = {n: z.read(n) for n in z.namelist()}
    z.close()
    cfg = json.loads(files["Metadata/project_settings.config"])
    cfg["filament_colour"][5] = GREEN + "FF"
    cfg["filament_colour"][6] = ORANGE + "FF"
    files["Metadata/project_settings.config"] = json.dumps(cfg).encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zo:
        for n, d in files.items():
            zo.writestr(n, d)
    open(path_out, "wb").write(buf.getvalue())
    return path_out


def main(out):
    tmp = tempfile.mkdtemp()
    home = os.path.join(tmp, "home"); dl = os.path.join(home, "Downloads"); os.makedirs(dl)
    os.environ["HOME"] = home; os.environ["USERPROFILE"] = home
    model = sample(os.path.join(dl, "Spinning tops.3mf"))
    cfg = variant_template().config   # les reglages de make_captures.py
    cfg["filament_colour"] = ["#111111", "#FFE11A", "#D32F2F", "#F5F5F5", "#2E7D32", "#808080"]
    cfg["filament_multi_colour"] = list(cfg["filament_colour"])
    cfg["filament_settings_id"] = ["Elegoo PLA", "Snapmaker PLA Basic", "CAILAB PLA", "Anycubic PLA", "Snapmaker PLA", "Melange 1+2"]
    cfg["filament_type"] = ["PLA"] * 6
    orca, st, cur = fake_orca.install(os.path.join(tmp, "storage"), cfg)
    st["language"] = "en_US"
    sys.modules.pop("mange_3mf_any", None)
    importlib.import_module("mange_3mf_any")
    st["plugin"]().register_capabilities()
    tab = st["caps"][0]()
    html = tab.get_ui()
    w = st["page"]
    tab.on_message({"command": "init"}); w.wait("recent")
    tab.on_message({"command": "capture"}); state = w.wait("state", 2)
    tab.on_message({"command": "analyze", "path": model, "template": "saved"})
    an = w.wait("analysis")
    try:   # vignettes de plaques dessinees, comme make_captures.py
        import base64
        from check_090 import disks
        cols = {f["index"]: f["color"] for f in an["filaments"]}
        url = lambda b: "data:image/png;base64," + base64.b64encode(b).decode()
        for p in an["plates"]:
            lit, flat, _c = disks([cols.get(f, "#808080")[:7] for f in (p["filaments"] or [1])])
            p["thumb"] = url(lit); p["pv"] = {"lit": url(lit), "flat": url(flat)}
    except ImportError:
        pass
    errors = [x for x in w.posts if x["command"] == "error"]
    if errors:
        sys.exit("ECHEC : erreur du plugin : %s" % errors)
    state["opened"] = None
    data = os.path.join(tmp, "data"); os.makedirs(data)
    for name, obj in (("state.json", state), ("an.json", an)):
        json.dump(obj, open(os.path.join(data, name), "w"))
    open(os.path.join(tmp, "page.html"), "w", encoding="utf-8").write(html)
    shots = os.path.join(tmp, "shots")
    subprocess.run(["node", os.path.join(UI, "render_mix_visual.js"), os.path.join(tmp, "page.html"), data, shots, ORANGE, GREEN],
                   check=True, cwd=UI)
    os.makedirs(out, exist_ok=True)
    for n in ("16_melange_fenetre.png", "16_melange_lignes.png"):
        Image.open(os.path.join(shots, n)).convert("RGB").save(os.path.join(out, n))
    print("visuel melange : captures dans", out)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "docs", "captures", "en"))
