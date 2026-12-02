"""Palette de couleurs (0.9.2) : la meme dans l'onglet et le panneau de Preparer, ses couleurs, son texte dans les 23
langues (le comportement est verifie dans Chrome par tests/ui/check_092.py)."""
import json, re
from common import ok, done
import mange_3mf_any as m

print("== la meme palette dans l'onglet et le panneau")
page, panel = m.page_html("fr"), m.panel_html("fr")
a = page.index("/* ---- palette (0.9.2) : debut")
b = page.index("/* ---- palette : fin ---- */")
js = page[a:b]
ok(js in panel, "code de la palette repris tel quel par le panneau")
c = page.index("/* palette (0.9.2) : debut */")
d = page.index("/* palette : fin */")
ok(page[c:d] in panel, "style de la palette repris tel quel par le panneau")
ok(not any(x in panel for x in ("__PALJS__", "__PALCSS__", "__PVJS__")), "rien d'oublie dans la page du panneau")
ok(page.count("/* ---- palette (0.9.2) : debut") == 1 and panel.count("/* ---- palette (0.9.2) : debut") == 1, "palette une seule fois par page")

print("== couleurs")
cols = json.loads(re.search(r"var PAL=(\[[^\]]*\]);", js).group(1))
ok(len(cols) == 24 and len(set(cols)) == 24, "24 couleurs, toutes differentes")
ok(all(re.fullmatch(r"#[0-9A-F]{6}", x) for x in cols), "en #RRGGBB majuscules (comparees a la valeur de la pastille)")
ok("#FFFFFF" in cols and "#000000" in cols, "blanc et noir")

print("== texte « Personnalise… » dans les 23 langues")
langs = list(m.TEXTS)
ok(len(langs) == 23 and all(m.TEXTS[k].get("pal_custom", "").endswith("…") and len(m.TEXTS[k]["pal_custom"]) > 1 for k in langs),
   "pal_custom dans les 23 langues (%s)" % ", ".join(m.TEXTS[k].get("pal_custom", "?") for k in ("fr", "en", "de", "ja")))
for lang in ("fr", "en", "zh_CN"):
    h = m.panel_html(lang)
    L = json.loads(h[h.index("var L=") + 6:h.index(";\nvar nav")])
    ok(all(L[k].get("pal_custom") == m.TEXTS[k]["pal_custom"] for k in langs), "panneau (%s) : texte de la palette dans chaque langue" % lang)
done()
