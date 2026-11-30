"""Verifie dans Chrome la fusion de couleurs de la 0.8.1, 0.8.2 et 0.8.3 (onglet et panneau de Preparer) avec les vrais messages du
plugin (faux OrcaSlicer 2.5.1) : deux bleus presque pareils sur la U1, proposition « Les fusionner », « Fusionner
avec » dans la liste des profils, bouton « Fusionner » (0.8.2), « separer », plan envoye et recu, nouvelle analyse (langue, supports, un fichier
par plaque). Le plan que la page envoie a la conversion est ensuite converti pour de vrai. Captures dans le dossier
donne (par defaut un dossier temporaire).
Usage : python tests/ui/check_081.py [dossier_captures] [langues...]   (Node, playwright-core installe ici, Chrome)."""
import importlib, json, os, subprocess, sys, tempfile, zipfile
UI = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(UI)
sys.path.insert(0, TESTS)
from common import fake_template
import fake_orca, make_samples


def prepare(lang):
    tmp = tempfile.mkdtemp()
    home = os.path.join(tmp, "home"); dl = os.path.join(home, "Downloads"); os.makedirs(dl)
    os.environ["HOME"] = home; os.environ["USERPROFILE"] = home
    tw = make_samples.twin_colors(os.path.join(dl, "Pokeballs.3mf"), plate_label={"fr": "Plaque"}.get(lang, "Plate"))
    cfg = fake_template().config      # 4 tetes : blanc, jaune, rouge, noir (des noms de profils comme les vrais)
    cfg["filament_settings_id"] = ["Snapmaker PLA Basic", "Elegoo PLA", "CAILAB PLA", "Anycubic PLA"]
    orca, st, cur = fake_orca.install(os.path.join(tmp, "storage"), cfg, dock=True)
    st["language"] = {"fr": "fr_FR", "en": "en_US", "de": "de_DE", "es": "es_ES", "it": "it_IT"}.get(lang) or lang
    sys.modules.pop("mange_3mf_any", None)
    m = importlib.import_module("mange_3mf_any")
    st["plugin"]().register_capabilities()
    tab = st["caps"][0]()
    html = tab.get_ui()
    w = st["page"]
    tab.on_message({"command": "init"}); w.wait("recent")
    tab.on_message({"command": "capture"}); state = w.wait("state", 2)
    # le 3MF ouvert dans Orca, mange dans le panneau : la meme analyse dans l'onglet
    tab.on_lifecycle_event("ProjectOpened", type("C", (), {"name": tw})())
    p = st["panels"][0]
    p.send({"command": "init"})
    hello = p.wait("hello"); p.wait("offer")
    p.send({"command": "eat"})
    an = p.wait("analysis")
    tok = an["token"]
    slots = an["files"][0]["slots"]
    blue = next(i for i, s in enumerate(slots) if s.get("color") == "#1E5BD8")
    twin = next(i for i, s in enumerate(slots) if s.get("color") == "#1F5CD9")
    # supports gardes apres une fusion (le plugin reporte tes autres choix, la page refait la fusion)
    merged = [{"plates": f["plates"], "slots": [{"src": s["src"], "base": s["base"], "color": None, "extra": False} for s in f["slots"]]}
              for f in an["files"]]
    merged[0]["slots"][blue]["src"] = slots[blue]["src"] + slots[twin]["src"]
    merged[0]["slots"][blue]["color"] = "#1E5BD8"
    del merged[0]["slots"][twin]
    tab.on_message({"command": "plan", "token": tok, "files": merged})
    n = len([x for x in w.posts if x["command"] == "analysis"])
    tab.on_message({"command": "replan", "token": tok, "supports": True})
    kept = w.wait("analysis", n + 1)
    tab.on_message({"command": "replan", "token": tok, "one_per_plate": True})
    per = w.wait("analysis", n + 2)
    tab.on_message({"command": "replan", "token": tok, "one_per_plate": False})
    w.wait("analysis", n + 3)
    data = os.path.join(tmp, "data"); os.makedirs(data)
    state["opened"] = None
    for name, obj in (("state.json", state), ("hello.json", hello), ("analysis.json", an), ("kept.json", kept),
                      ("per_plate.json", per), ("rows.json", {"blue": blue, "twin": twin})):
        json.dump(obj, open(os.path.join(data, name), "w"))
    open(os.path.join(tmp, "page.html"), "w", encoding="utf-8").write(html)
    open(os.path.join(tmp, "panel.html"), "w", encoding="utf-8").write(p.k["html"])
    return {"tmp": tmp, "data": data, "tab": tab, "w": w, "p": p, "tok": tok}


def count(win, cmd):
    return len([x for x in win.posts if x["command"] == cmd])


def converted(cx, who, files):
    """Le plan envoye par la page a la conversion, converti pour de vrai par le plugin (onglet ou panneau)."""
    win = cx["w"] if who == "tab" else cx["p"]
    nb, nr = count(win, "built"), count(win, "result")
    msg = {"command": "convert", "token": cx["tok"], "files": files}
    if who == "tab":
        msg["template"] = "saved"
        cx["tab"].on_message(msg)
    else:
        cx["p"].send(msg)
    b = win.wait("built", nb + 1)
    (cx["tab"].on_message if who == "tab" else cx["p"].send)({"command": "write", "token": b["token"]})
    r = win.wait("result", nr + 1)
    f = r["files"][0]
    pc = json.loads(zipfile.ZipFile(f["path"]).read("Metadata/project_settings.config"))
    return f, pc


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="mange3mf_081_")
    langs = sys.argv[2:] or ["fr", "en"]
    os.makedirs(out, exist_ok=True)
    for lang in langs:
        cx = prepare(lang)
        tmp, data = cx["tmp"], cx["data"]
        subprocess.run(["node", os.path.join(UI, "render_081.js"), os.path.join(tmp, "page.html"), os.path.join(tmp, "panel.html"),
                        data, os.path.join(out, lang)], check=True, cwd=UI)
        sent = json.load(open(os.path.join(data, "sent.json")))
        for who in ("tab", "panel"):
            f, pc = converted(cx, who, sent[who])
            want = sent[who + "_want"]
            got = {"filaments": len(pc["filament_colour"]), "color": pc["filament_colour"][want["slot"]][:7].upper()}
            if got != {"filaments": want["filaments"], "color": want["color"]}:
                sys.exit("ECHEC : conversion du plan fusionne (%s) : %s, attendu %s" % (who, got, want))
        if any(x["command"] == "error" for x in cx["w"].posts + cx["p"].posts):
            sys.exit("ECHEC : erreur du plugin : %s" % [x for x in cx["w"].posts + cx["p"].posts if x["command"] == "error"])
        print("0.8.1 / 0.8.2 / 0.8.3 (%s) : fusion OK, captures dans %s" % (lang, os.path.join(out, lang)))
