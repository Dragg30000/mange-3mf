"""Verifie dans Chrome la palette de couleurs de la 0.9.2 (onglet et panneau de Preparer) avec les vrais messages du
plugin (faux OrcaSlicer 2.5.1, le dragon MakerWorld) : un clic sur une pastille ouvre une palette de couleurs
courantes au lieu du selecteur du systeme ; une couleur choisie change le filament comme avant (ligne « couleur
changee », plan envoye, apercu repeint) ; « Personnalise… » ouvre le selecteur complet ; clavier (fleches, Echap),
clic a cote, la palette reste dans la fenetre. Fait aussi 13_palette.png (pour docs/captures).
Usage : python tests/ui/check_092.py [dossier_captures] [langues...]   (Node, playwright-core installe ici, Chrome)."""
import importlib, json, os, shutil, subprocess, sys, tempfile
from PIL import Image
UI = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(UI)
sys.path.insert(0, TESTS)
from common import fake_template, sample
import fake_orca


def prepare(lang):
    tmp = tempfile.mkdtemp()
    home = os.path.join(tmp, "home"); dl = os.path.join(home, "Downloads"); os.makedirs(dl)
    os.environ["HOME"] = home; os.environ["USERPROFILE"] = home
    dragon = os.path.join(dl, "Dragon.3mf"); shutil.copy(sample("sample_dragon.3mf"), dragon)
    orca, st, cur = fake_orca.install(os.path.join(tmp, "storage"), fake_template().config, dock=True)
    st["language"] = {"fr": "fr_FR", "en": "en_US", "de": "de_DE", "es": "es_ES", "it": "it_IT"}.get(lang) or lang
    sys.modules.pop("mange_3mf_any", None)
    importlib.import_module("mange_3mf_any")
    st["plugin"]().register_capabilities()
    tab = st["caps"][0]()
    html = tab.get_ui()
    w = st["page"]
    tab.on_message({"command": "init"}); w.wait("recent")
    tab.on_message({"command": "capture"}); state = w.wait("state", 2)
    tab.on_message({"command": "analyze", "path": dragon, "template": "saved"})
    an = w.wait("analysis", 1)
    tab.on_lifecycle_event("ProjectOpened", type("C", (), {"name": dragon})())
    p = st["panels"][0]
    p.send({"command": "init"})
    hello = p.wait("hello"); p.wait("offer")
    p.send({"command": "eat"})
    pan = p.wait("analysis")
    data = os.path.join(tmp, "data"); os.makedirs(data)
    state["opened"] = None
    for name, obj in (("state.json", state), ("hello.json", hello), ("an_dragon.json", an), ("panel_an.json", pan)):
        json.dump(obj, open(os.path.join(data, name), "w"))
    open(os.path.join(tmp, "page.html"), "w", encoding="utf-8").write(html)
    open(os.path.join(tmp, "panel.html"), "w", encoding="utf-8").write(p.k["html"])
    errors = [x for x in w.posts + p.posts if x["command"] == "error"]
    if errors:
        sys.exit("ECHEC : erreur du plugin : %s" % errors)
    return tmp, data


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="mange3mf_092_")
    langs = sys.argv[2:] or ["fr", "en"]
    for lang in langs:
        tmp, data = prepare(lang)
        d = os.path.join(out, lang)
        subprocess.run(["node", os.path.join(UI, "render_092.js"), os.path.join(tmp, "page.html"), os.path.join(tmp, "panel.html"),
                        data, d], check=True, cwd=UI)
        # 13_palette.png (pour docs/captures) : « Couleurs et filaments » de l'onglet, palette ouverte sur l'orange
        Image.open(os.path.join(d, "onglet_palette.png")).convert("RGB").crop((645, 236, 1905, 905)).save(os.path.join(d, "13_palette.png"))
        print("0.9.2 (%s) : palette de couleurs OK, captures dans %s" % (lang, d))
