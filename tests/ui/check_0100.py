"""Verifie dans Chrome le melange de filaments de la 0.10.0 (onglet et panneau de Preparer) avec les vrais messages du
plugin (faux OrcaSlicer 2.5.1, 3MF a 7 couleurs dont deux bleus et un rose) : bouton « Melange », fenetre (filaments,
parts, triangle a 3 filaments, degrade avec sens, courbe et option par piece, melanges conseilles, matieres
differentes refusees, Echap), ligne en melange a la fin (pastille, resume, « modifier », « defaire »), case libre a la
place d'une couleur d'une tete, filaments qui servent au melange (ni fusion ni retrait), plan envoye ; meme analyse
dans une autre langue et nouvelle analyse (supports) : melanges gardes ; panneau : plan de l'onglet montre, fenetre
dans la largeur du panneau, melange fait et defait. Fait aussi 14_melange.png et 15_melange_ligne.png (docs/captures).
Usage : python tests/ui/check_0100.py [dossier_captures] [langues...]   (Node, playwright-core installe ici, Chrome)."""
import importlib, json, os, subprocess, sys, tempfile
from PIL import Image
UI = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(UI)
sys.path.insert(0, TESTS)
from common import fake_template
import fake_orca, make_samples


def prepare(lang):
    tmp = tempfile.mkdtemp()
    home = os.path.join(tmp, "home"); dl = os.path.join(home, "Downloads"); os.makedirs(dl)
    os.environ["HOME"] = home; os.environ["USERPROFILE"] = home
    tw = make_samples.twin_colors(os.path.join(dl, "Jumelles.3mf"))
    orca, st, cur = fake_orca.install(os.path.join(tmp, "storage"), fake_template().config, dock=True)
    st["language"] = {"fr": "fr_FR", "en": "en_US", "de": "de_DE"}.get(lang) or lang
    sys.modules.pop("mange_3mf_any", None)
    importlib.import_module("mange_3mf_any")
    st["plugin"]().register_capabilities()
    tab = st["caps"][0]()
    html = tab.get_ui()
    w = st["page"]
    tab.on_message({"command": "init"}); w.wait("recent")
    tab.on_message({"command": "capture"}); state = w.wait("state", 2)
    tab.on_message({"command": "analyze", "path": tw, "template": "saved"})
    an = w.wait("analysis", 1)
    tab.on_lifecycle_event("ProjectOpened", type("C", (), {"name": tw})())
    p = st["panels"][0]
    p.send({"command": "init"})
    hello = p.wait("hello"); p.wait("offer")
    p.send({"command": "eat"})
    pan = p.wait("analysis")
    data = os.path.join(tmp, "data"); os.makedirs(data)
    state["opened"] = None
    for name, obj in (("state.json", state), ("hello.json", hello), ("an.json", an), ("panel_an.json", pan)):
        json.dump(obj, open(os.path.join(data, name), "w"))
    open(os.path.join(tmp, "page.html"), "w", encoding="utf-8").write(html)
    open(os.path.join(tmp, "panel.html"), "w", encoding="utf-8").write(p.k["html"])
    errors = [x for x in w.posts + p.posts if x["command"] == "error"]
    if errors:
        sys.exit("ECHEC : erreur du plugin : %s" % errors)
    return tmp, data


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="mange3mf_0100_")
    langs = sys.argv[2:] or ["fr", "en"]
    for lang in langs:
        tmp, data = prepare(lang)
        d = os.path.join(out, lang)
        subprocess.run(["node", os.path.join(UI, "render_0100.js"), os.path.join(tmp, "page.html"), os.path.join(tmp, "panel.html"),
                        data, d], check=True, cwd=UI)
        Image.open(os.path.join(d, "onglet_fenetre.png")).convert("RGB").crop((585, 100, 1335, 1250)).save(os.path.join(d, "14_melange.png"))
        Image.open(os.path.join(d, "onglet_lignes.png")).convert("RGB").crop((645, 360, 1905, 1100)).save(os.path.join(d, "15_melange_ligne.png"))
        print("0.10.0 (%s) : melange de filaments OK, captures dans %s" % (lang, d))
