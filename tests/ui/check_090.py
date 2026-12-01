"""Verifie dans Chrome l'apercu des couleurs de la 0.9.0 (onglet et panneau de Preparer) avec les vrais messages du
plugin (faux OrcaSlicer 2.5.1) : la vignette de chaque plaque repeinte avec tes couleurs, « Couleurs du modele » /
« Tes couleurs », en grand au clic. Projets essayes :
- le dragon (vrai 3MF MakerWorld : vignette eclairee et vignette sans lumiere) ;
- le meme sans vignette sans lumiere (comme PrusaSlicer), sans aucune vignette (comme un 3MF de CAO) et sans les
  couleurs de ses filaments (comme un 3MF fait par un script) : depuis la 0.9.1 le plugin dessine la plaque a partir
  du modele (message « preview » apres l'analyse) ; le moteur de la page qui devine les filaments a la couleur
  (vignette eclairee seule) est essaye a part ;
- 6 plaques a 7 couleurs (bambu_multiplate) avec des vignettes dessinees ici (un disque ombre par filament) : seules
  les plaques d'une couleur changee changent, chaque disque prend la nouvelle couleur.
Captures dans le dossier donne (par defaut un dossier temporaire).
Usage : python tests/ui/check_090.py [dossier_captures] [langues...]   (Node, playwright-core installe ici, Chrome, Pillow)."""
import importlib, io, json, os, shutil, subprocess, sys, tempfile, zipfile
UI = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(UI)
sys.path.insert(0, TESTS)
from common import fake_template, sample
import fake_orca, make_samples
from PIL import Image, ImageDraw

SIZE = 512


def rezip(path, drop=(), add=None):
    """Le meme 3MF, sans les fichiers `drop` et avec ceux de `add` ({nom: octets})."""
    zin = zipfile.ZipFile(path)
    files = {n: zin.read(n) for n in zin.namelist() if n not in drop}
    files.update(add or {})
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in files.items():
            z.writestr(n, d)


def png(img):
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()


def disks(colors):
    """Vignettes d'une plaque comme Bambu Studio : un disque par filament, eclaire (ombre du centre vers le bord, bord
    adouci) et sans lumiere (aplat ; une couleur tres foncee en gris #333), couleurs premultipliees par l'opacite comme
    Bambu Studio. Renvoie (eclairee, sans lumiere, centres)."""
    lit = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    flat = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    pl, pf = lit.load(), flat.load()
    centers, r = [], 50
    for i, c in enumerate(colors):
        cx, cy = 88 + 112 * (i % 4), 150 + 120 * (i // 4)
        centers.append([cx, cy])
        rgb = tuple(int(c[k:k + 2], 16) for k in (1, 3, 5))
        shown = (51, 51, 51) if max(rgb) < 51 else rgb
        for y in range(cy - r - 1, cy + r + 2):
            for x in range(cx - r - 1, cx + r + 2):
                d = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
                cov = min(1.0, max(0.0, r + 0.5 - d))
                if cov <= 0:
                    continue
                dx, dy = (x - cx) / r, (y - cy) / r
                s = 0.55 + 0.4 * max(0.0, 1 - ((dx + 0.35) ** 2 + (dy + 0.35) ** 2) / 1.6)
                spec = 70 * max(0.0, 1 - ((dx + 0.35) ** 2 + (dy + 0.4) ** 2) / 0.05)
                a = round(255 * cov)
                pf[x, y] = tuple(round(v * cov) for v in shown) + (a,)
                pl[x, y] = tuple(round(min(255, v * s + spec) * cov) for v in shown) + (a,)
    return png(lit), png(flat), centers


def prepare(lang):
    tmp = tempfile.mkdtemp()
    home = os.path.join(tmp, "home"); dl = os.path.join(home, "Downloads"); os.makedirs(dl)
    os.environ["HOME"] = home; os.environ["USERPROFILE"] = home
    dragon = os.path.join(dl, "Dragon.3mf"); shutil.copy(sample("sample_dragon.3mf"), dragon)
    lit_only = os.path.join(dl, "Dragon sans aplat.3mf"); shutil.copy(dragon, lit_only)
    rezip(lit_only, drop=("Metadata/plate_no_light_1.png",))
    none = os.path.join(dl, "Dragon sans vignette.3mf"); shutil.copy(dragon, none)
    rezip(none, drop=[n for n in zipfile.ZipFile(none).namelist() if n.endswith(".png")])
    # 3MF qui ne dit pas les couleurs de ses filaments (comme un 3MF fait par un script)
    nocolor = os.path.join(dl, "Dragon sans couleurs.3mf"); shutil.copy(dragon, nocolor)
    ps = json.loads(zipfile.ZipFile(nocolor).read("Metadata/project_settings.config"))
    ps.pop("filament_colour", None)
    rezip(nocolor, drop=("Metadata/project_settings.config",), add={"Metadata/project_settings.config": json.dumps(ps).encode()})
    multi = make_samples.bambu_multiplate(os.path.join(dl, "Six plaques.3mf"), plate_label={"fr": "Plaque"}.get(lang, "Plate"))
    cfg = fake_template().config
    orca, st, cur = fake_orca.install(os.path.join(tmp, "storage"), cfg, dock=True)
    st["language"] = {"fr": "fr_FR", "en": "en_US", "de": "de_DE", "es": "es_ES", "it": "it_IT"}.get(lang) or lang
    sys.modules.pop("mange_3mf_any", None)
    m = importlib.import_module("mange_3mf_any")
    # vignettes dessinees pour chaque plaque du projet a 6 plaques : un disque par filament de la plaque
    src = m.Source3MF(open(multi, "rb").read(), "Six plaques.3mf", multi)
    synth, add = {}, {}
    for p in src.plates:
        fl = sorted(p.filaments)
        lit, flat, centers = disks([src.filament(i)["color"][:7] for i in fl])
        add["Metadata/plate_%d.png" % p.id] = lit
        add["Metadata/plate_no_light_%d.png" % p.id] = flat
        synth[p.index] = {"filaments": fl, "centers": centers}
    rezip(multi, add=add)
    st["plugin"]().register_capabilities()
    tab = st["caps"][0]()
    html = tab.get_ui()
    w = st["page"]
    tab.on_message({"command": "init"}); w.wait("recent")
    tab.on_message({"command": "capture"}); state = w.wait("state", 2)
    ans, drawn = {}, {}
    for k, path in (("dragon", dragon), ("lit_only", lit_only), ("none", none), ("nocolor", nocolor), ("multi", multi)):
        n = len([x for x in w.posts if x["command"] == "analysis"])
        np_ = len([x for x in w.posts if x["command"] == "preview"])
        tab.on_message({"command": "analyze", "path": path, "template": "saved"})
        ans[k] = w.wait("analysis", n + 1)
        if k in ("lit_only", "none", "nocolor"):      # 0.9.1 : apercu dessine a partir du modele, envoye ensuite
            drawn[k] = w.wait("preview", np_ + 1, timeout=120)
        else:
            import time
            time.sleep(0.3)
            if len([x for x in w.posts if x["command"] == "preview"]) != np_:
                sys.exit("ECHEC : %s a une vignette utilisable, il ne faut pas le dessiner" % k)
    # le dragon ouvert dans Orca, mange dans le panneau
    tab.on_lifecycle_event("ProjectOpened", type("C", (), {"name": dragon})())
    p = st["panels"][0]
    p.send({"command": "init"})
    hello = p.wait("hello"); p.wait("offer")
    p.send({"command": "eat"})
    pan = p.wait("analysis")
    data = os.path.join(tmp, "data"); os.makedirs(data)
    state["opened"] = None
    for name, obj in [("state.json", state), ("hello.json", hello), ("panel_an.json", pan), ("synth.json", synth)] + \
            [("an_%s.json" % k, v) for k, v in ans.items()] + [("pv_%s.json" % k, v) for k, v in drawn.items()]:
        json.dump(obj, open(os.path.join(data, name), "w"))
    open(os.path.join(tmp, "page.html"), "w", encoding="utf-8").write(html)
    open(os.path.join(tmp, "panel.html"), "w", encoding="utf-8").write(p.k["html"])
    errors = [x for x in w.posts + p.posts if x["command"] == "error"]
    if errors:
        sys.exit("ECHEC : erreur du plugin : %s" % errors)
    return {"tmp": tmp, "data": data}


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="mange3mf_090_")
    langs = sys.argv[2:] or ["fr", "en"]
    os.makedirs(out, exist_ok=True)
    for lang in langs:
        cx = prepare(lang)
        tmp, data = cx["tmp"], cx["data"]
        subprocess.run(["node", os.path.join(UI, "render_090.js"), os.path.join(tmp, "page.html"), os.path.join(tmp, "panel.html"),
                        data, os.path.join(out, lang)], check=True, cwd=UI)
        # 12_apercu.png (pour docs/captures) : l'onglet, et le panneau de Preparer a cote, a la meme hauteur
        d = os.path.join(out, lang)
        tab_img = Image.open(os.path.join(d, "1_onglet_apercu.png")).convert("RGB")
        pan = Image.open(os.path.join(d, "4_panneau_apercu.png")).convert("RGB")
        pan = pan.crop((0, 0, pan.width, min(pan.height, round(tab_img.height * pan.width / 460))))
        pan = pan.resize((round(pan.width * tab_img.height / pan.height), tab_img.height), Image.LANCZOS)
        sheet = Image.new("RGB", (tab_img.width + pan.width + 24, tab_img.height), (20, 21, 24))
        sheet.paste(tab_img, (0, 0)); sheet.paste(pan, (tab_img.width + 24, 0))
        sheet.save(os.path.join(d, "12_apercu.png"))
        print("0.9.0 / 0.9.1 (%s) : apercu des couleurs OK, captures dans %s" % (lang, d))
