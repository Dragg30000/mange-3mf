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

print("== 0.9.1 : apercu dessine a partir du modele quand la vignette ne suffit pas")
import json, struct, zlib, time


def png_pixels(data):
    """(largeur, hauteur, octets RGBA) d'un PNG RGBA 8 bits sans entrelacement (comme ceux du plugin)."""
    assert data.startswith(m._PNG_SIG)
    pos, idat, w, h = 8, b"", 0, 0
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            w, h = struct.unpack(">II", body[:8])
        elif kind == b"IDAT":
            idat += body
        pos += 12 + n
    raw = zlib.decompress(idat)
    rows, stride = [], w * 4
    for y in range(h):
        f = raw[y * (stride + 1)]
        assert f == 0, "filtre %d" % f
        rows.append(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
    return w, h, b"".join(rows)


src0 = m.Source3MF(raw, "dragon.3mf")
ok(not m.plate_needs_drawing(src0, src0.plates[0]), "3MF de Bambu Studio avec ses couleurs : sa vignette suffit")
srcb = m.Source3MF(bare, "d.3mf")
ok(m.plate_needs_drawing(srcb, srcb.plates[0]), "sans vignette : a dessiner")
srcn = m.Source3MF(nolight, "d.3mf")
ok(m.plate_needs_drawing(srcn, srcn.plates[0]), "sans vignette sans lumiere : a dessiner")
ps = json.loads(zin.read("Metadata/project_settings.config"))
ps.pop("filament_colour", None)
nocol = rezip(raw, drop=("Metadata/project_settings.config",), add={"Metadata/project_settings.config": json.dumps(ps).encode()})
srcc = m.Source3MF(nocol, "d.3mf")
ok(m.plate_needs_drawing(srcc, srcc.plates[0]), "couleurs des filaments inconnues : a dessiner")
got = []
t0 = time.time()
m.draw_previews(srcc, srcc.plates, time.time() + 60, on_plate=lambda i, pv: got.append((i, pv)))
took = time.time() - t0
ok(len(got) == 1 and got[0][0] == 0, "une plaque dessinee (%.1f s pour %d triangles peints)" % (took, 557360))
pv = got[0][1] if got else {}
ok(pv.get("drawn") and pv.get("lit", "").startswith("data:image/png;base64,") and pv.get("flat", "").startswith("data:image/png;base64,"),
   "apercu dessine : vignette eclairee et aplat en PNG")
ok(sorted(pv.get("ids", {}).values()) == [1, 2, 3, 4], "une couleur-repere par filament du dragon (peinture comprise) : %s" % sorted(pv.get("ids", {}).values()))
w, h, px = png_pixels(url_bytes(pv["flat"]))
ok(max(w, h) == m.PV_RENDER_SIZE, "taille %dx%d" % (w, h))
seen = {}
for i in range(0, len(px), 4):
    if px[i + 3]:
        c = "#%02X%02X%02X" % (px[i], px[i + 1], px[i + 2])
        seen[c] = seen.get(c, 0) + 1
ok(set(seen) == set(pv["ids"]), "l'aplat n'a que les couleurs-reperes")
counts = sorted(((n, pv["ids"][c]) for c, n in seen.items()), reverse=True)
ok(counts[0][1] == 1, "le filament 1 (orange, le corps) couvre le plus de points : %s" % counts)
w2, h2, lit = png_pixels(url_bytes(pv["lit"]))
ok((w2, h2) == (w, h) and all(lit[i + 3] == px[i + 3] for i in range(0, len(px), 4)), "vignette eclairee et aplat de meme forme")
an = m.analyze(srcc, tpl)
ok(an["plates"][0]["pv"] is srcc.pv_drawn[0], "l'analyse suivante (autre langue, autre plan) reprend l'apercu dessine")
m.draw_previews(srcc, srcc.plates, time.time() + 60, on_plate=lambda i, pv: got.append((i, pv)))
ok(len(got) == 1, "deja dessinee : pas redessinee")
srcd = m.Source3MF(nocol, "d.3mf")
m.draw_previews(srcd, srcd.plates, time.time() - 1, on_plate=lambda i, pv: got.append((i, pv)))
ok(len(got) == 1 and 0 not in srcd.__dict__.get("pv_drawn", {}), "temps depasse : rien de dessine")

print("== peinture redecoupee comme dans Orca")
tri = ((0.0, 0.0, 0.0), (4.0, 0.0, 0.0), (0.0, 4.0, 0.0))
for code in ("4", "8", "0C", "1C", "40843", "848412", "849", "842FC0C3"):
    leaves, weights = [], {}
    nib = m._paint_nibbles(code)
    ok(m._paint_walk(nib, tri, leaves, None) and m._paint_walk(nib, None, None, weights), "chaine %s lue" % code)
    area = lambda t: abs((t[1][0] - t[0][0]) * (t[2][1] - t[0][1]) - (t[2][0] - t[0][0]) * (t[1][1] - t[0][1])) / 2
    ok(abs(sum(area(t) for _, t in leaves) - area(tri)) < 1e-9, "chaine %s : les morceaux couvrent le triangle" % code)
    ok({st for st, _ in leaves} == m.paint_leaf_states(code), "chaine %s : memes etats que l'analyse" % code)
    ok(abs(sum(weights.values()) - 1) < 1e-9, "chaine %s : parts de surface" % code)

print("== pokeballs sans couleurs : pieces separees, vue de trois quarts")
pk = open(sample("sample_pokeballs.3mf"), "rb").read()
pz = zipfile.ZipFile(io.BytesIO(pk))
pps = json.loads(pz.read("Metadata/project_settings.config"))
pps.pop("filament_colour", None)
pk2 = rezip(pk, drop=("Metadata/project_settings.config",), add={"Metadata/project_settings.config": json.dumps(pps).encode()})
sp = m.Source3MF(pk2, "p.3mf")
r = m.render_plate(sp, sp.plates[0], {i: None for i in sp.plates[0].filaments})
ok(r and sorted(r["ids"].values()) == sorted(f for f in sp.plates[0].filaments if f in (1, 3, 4)) and len(r["ids"]) >= 2,
   "pokeballs : un repere par filament vu (%s)" % (r and sorted(r["ids"].values())))
w3, h3, l3 = png_pixels(r["lit"])
grey = sum(1 for i in range(0, len(l3), 4) if l3[i + 3] and abs(l3[i] - l3[i + 1]) < 3 and abs(l3[i + 1] - l3[i + 2]) < 3)
ok(grey > 0.9 * sum(1 for i in range(0, len(l3), 4) if l3[i + 3]), "couleurs inconnues dessinees en gris")

print("== les pages de l'onglet et du panneau ont le meme moteur")
page, panel = m.page_html("fr"), m.panel_html("fr")
a = page.index("/* ---- apercu des couleurs (0.9.0) : debut")
b = page.index("/* ---- apercu des couleurs : fin ---- */")
ok(page[a:b] in panel and "__PVJS__" not in panel, "moteur de l'apercu repris tel quel par le panneau")
ok(all(k in panel for k in ('"pv_model"', '"pv_mine"', '"pv_zoom"', '"pv_note"', '"pv_note2"')), "textes de l'apercu dans le panneau")
done()
