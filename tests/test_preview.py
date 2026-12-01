"""Apercu des couleurs (0.9.0) : vignettes de chaque plaque envoyees a la page avec l'analyse (la page les repeint
avec tes couleurs ; verifie dans Chrome par tests/ui/check_090.py)."""
import base64, io, os, zipfile
from common import ok, done, sample, fake_template, OUT
import mange_3mf_any as m
import make_samples


def url_bytes(url):
    return base64.b64decode(url.split(",", 1)[1])


def rezip(data, drop=(), add=None):
    zin = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for n in zin.namelist():
            if n not in drop:
                z.writestr(n, zin.read(n))
        for n, d in (add or {}).items():
            z.writestr(n, d)
    return out.getvalue()


tpl = fake_template()
print("== dragon (MakerWorld) : vignette eclairee et vignette sans lumiere")
raw = open(sample("sample_dragon.3mf"), "rb").read()
zin = zipfile.ZipFile(io.BytesIO(raw))
ana = m.analyze(m.Source3MF(raw, "dragon.3mf"), tpl)
pv = ana["plates"][0]["pv"]
ok(pv.get("lit", "").startswith("data:image/png;base64,") and url_bytes(pv["lit"]) == zin.read("Metadata/plate_1.png"),
   "plate_1.png envoyee telle quelle (%d octets)" % len(zin.read("Metadata/plate_1.png")))
ok(url_bytes(pv.get("flat") or "x,") == zin.read("Metadata/plate_no_light_1.png"), "plate_no_light_1.png envoyee telle quelle")
ok(ana["plates"][0]["thumb"] and url_bytes(ana["plates"][0]["thumb"]) == zin.read("Metadata/plate_1_small.png"),
   "petite vignette toujours la (en-tete, anciens usages)")
ok(m.analyze(m.Source3MF(raw, "dragon.3mf"), tpl, with_thumbs=False)["plates"][0]["pv"] == {}, "sans vignettes : rien")

print("== sans vignette sans lumiere, sans vignette, pas un PNG, trop grosse")
nolight = rezip(raw, drop=("Metadata/plate_no_light_1.png",))
pv = m.analyze(m.Source3MF(nolight, "d.3mf"), tpl)["plates"][0]["pv"]
ok(pv.get("lit") and pv.get("flat") == "", "seulement la vignette eclairee : la page devine les filaments")
bare = rezip(raw, drop=[n for n in zin.namelist() if n.endswith(".png")])
ok(m.analyze(m.Source3MF(bare, "d.3mf"), tpl)["plates"][0]["pv"] == {}, "pas de vignette : pas d'apercu (les pastilles)")
notpng = rezip(raw, drop=("Metadata/plate_1.png",), add={"Metadata/plate_1.png": b"GIF89a" + b"0" * 100})
ok(m.analyze(m.Source3MF(notpng, "d.3mf"), tpl)["plates"][0]["pv"] == {}, "vignette qui n'est pas un PNG : ignoree")
big = rezip(raw, drop=("Metadata/plate_1.png",), add={"Metadata/plate_1.png": m._PNG_SIG + b"0" * (m.PREVIEW_MAX + 1)})
ok(m.analyze(m.Source3MF(big, "d.3mf"), tpl)["plates"][0]["pv"] == {}, "vignette de plus de %d Ko : ignoree" % (m.PREVIEW_MAX // 1000))

print("== projet PrusaSlicer : Metadata/thumbnail.png pour son seul plateau")
prusa = make_samples.prusa_3mf(os.path.join(OUT, "prusa.3mf"))
thumb = zin.read("Metadata/plate_1.png")
pdata = rezip(open(prusa, "rb").read(), add={"Metadata/thumbnail.png": thumb})
pa = m.analyze(m.Source3MF(pdata, "prusa.3mf"), tpl)
ok(len(pa["plates"]) == 1 and url_bytes(pa["plates"][0]["pv"].get("lit") or "x,") == thumb and pa["plates"][0]["pv"]["flat"] == "",
   "vignette du projet PrusaSlicer envoyee, sans vignette sans lumiere")

print("== 6 plaques : une vignette par plaque, 4 Mo au plus en tout")
mp = make_samples.bambu_multiplate(os.path.join(OUT, "six.3mf"))
lit = zin.read("Metadata/plate_1.png")
flat = zin.read("Metadata/plate_no_light_1.png")
add = {}
for k in range(1, 7):
    add["Metadata/plate_%d.png" % k] = lit
    add["Metadata/plate_no_light_%d.png" % k] = flat
six = rezip(open(mp, "rb").read(), drop=["Metadata/plate_1.png", "Metadata/plate_no_light_1.png"], add=add)
sa = m.analyze(m.Source3MF(six, "six.3mf"), tpl)
ok(len(sa["plates"]) == 6 and all(p["pv"].get("lit") and p["pv"].get("flat") for p in sa["plates"]), "6 plaques, 6 apercus")
old = m.PREVIEW_TOTAL
one = sum(len(v) for v in sa["plates"][0]["pv"].values())
m.PREVIEW_TOTAL = one * 2 + 10
try:
    sb = m.analyze(m.Source3MF(six, "six.3mf"), tpl)
finally:
    m.PREVIEW_TOTAL = old
ok([bool(p["pv"]) for p in sb["plates"]] == [True, True, False, False, False, False] and all(p["thumb"] for p in sb["plates"]),
   "au-dela de la limite : vignettes simples pour les plaques suivantes")

print("== les pages de l'onglet et du panneau ont le meme moteur")
page, panel = m.page_html("fr"), m.panel_html("fr")
a = page.index("/* ---- apercu des couleurs (0.9.0) : debut")
b = page.index("/* ---- apercu des couleurs : fin ---- */")
ok(page[a:b] in panel and "__PVJS__" not in panel, "moteur de l'apercu repris tel quel par le panneau")
ok(all(k in panel for k in ('"pv_model"', '"pv_mine"', '"pv_zoom"', '"pv_note"')), "textes de l'apercu dans le panneau")
done()
