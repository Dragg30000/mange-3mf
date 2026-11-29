"""Projets avec un texte modifiable (0.8.0) : OrcaSlicer, Snapmaker Orca et PrusaSlicer rangent le texte et les
formes SVG d'une piece en <slic3rpe:text> / <slic3rpe:shape>, sans declarer le prefixe. Avant la 0.8.0, Python
refusait tout le fichier des reglages des objets et les couleurs des pieces etaient perdues."""
import io, os, re, zipfile
from common import ok, done, sample, fake_template, plan_of, OUT
import mange_3mf_any as m

from make_samples import prusa_3mf

TEXT = ('<slic3rpe:text text="Bonjour&#10;Dragg" style_name="Arial" font_descriptor="Arial Bold" type="1" '
        'char_gap="0" line_gap="0" boldness="0.5" size_in_mm="10"/>')
SHAPE = '<slic3rpe:shape file_path="logo.svg" scale="0.5" depth="2"/>'


def rezip(data, name, change):
    """Le meme 3MF, avec le fichier `name` passe par `change(texte)`."""
    zin = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            raw = zin.read(info.filename)
            if info.filename == name:
                raw = change(raw.decode("utf-8")).encode("utf-8")
            zout.writestr(info, raw)
    return out.getvalue()


def parts_of(src):
    return {oid: [(p.subtype, p.extruder) for p in o.parts] for oid, o in src.objects.items()}


print("== projet Orca avec un texte modifiable et une forme SVG")
path = sample("sample_pokeballs.3mf")
raw = open(path, "rb").read()
before = m.Source3MF(raw, "Pokeballs.3mf", path)
data = rezip(raw, m.MODEL_CFG, lambda t: re.sub(r"(<part [^>]*>)", r"\1\n      " + TEXT + "\n      " + SHAPE, t, count=1))
ok("slic3rpe:text" in zipfile.ZipFile(io.BytesIO(data)).read(m.MODEL_CFG).decode(),
   "texte et forme ajoutes a la 1re piece, sans declarer le prefixe (comme Orca)")
src = m.Source3MF(data, "Pokeballs.3mf", path)
unreadable = str(m.tr("w_obj_unreadable"))
ok(src.model_cfg is not None and not any(str(w) == unreadable for w in src.warnings),
   "reglages des objets lus : %s" % [str(w)[:50] for w in src.warnings])
ok(parts_of(src) == parts_of(before) and any(e for ps in parts_of(src).values() for _s, e in ps),
   "pieces et leurs filaments gardes : %s" % list(parts_of(src).values())[:2])

tpl = fake_template()
ana = m.analyze(src, tpl, with_thumbs=False)
res = m.convert(src, tpl, plan_of(ana))
out_cfg = zipfile.ZipFile(io.BytesIO(res[0]["data"])).read(m.MODEL_CFG).decode("utf-8")
ok("<slic3rpe:text " in out_cfg and "<slic3rpe:shape " in out_cfg and "ns0:" not in out_cfg,
   "fichier converti : <slic3rpe:text> et <slic3rpe:shape> ecrits avec leur prefixe, comme Orca les lit")
ok('text="Bonjour&#10;Dragg"' in out_cfg and 'font_descriptor="Arial Bold"' in out_cfg and 'file_path="logo.svg"' in out_cfg,
   "texte, police et forme inchanges")
m1 = re.search(r"<part [^>]*>(.*?)</part>", out_cfg, re.S)
ok(m1 is not None and "<slic3rpe:text " in m1.group(1) and "<slic3rpe:shape " in m1.group(1),
   "toujours dans la meme piece")
out = m.Source3MF(res[0]["data"], "out.3mf")
ok(out.model_cfg is not None and len(out.objects) == len(src.objects),
   "le fichier converti se relit (%d objets)" % len(out.objects))

print("== projet PrusaSlicer avec un texte modifiable")
ppath = prusa_3mf(os.path.join(OUT, "Cubes Prusa texte.3mf"))
praw = open(ppath, "rb").read()
pbefore = m.Source3MF(praw, "Cubes Prusa.3mf", ppath)
pdata = rezip(praw, m.PRUSA_MODEL_CFG, lambda t: re.sub(r"(<volume [^>]*>)", r"\1\n   " + TEXT, t, count=1))
psrc = m.Source3MF(pdata, "Cubes Prusa.3mf", ppath)
o1 = psrc.objects["1"]
ok(o1.name == pbefore.objects["1"].name == "Deux cubes", "nom de l'objet garde : %s" % o1.name)
ok(parts_of(psrc) == parts_of(pbefore) == {"1": [("normal_part", 2), ("modifier_part", None)], "2": parts_of(pbefore)["2"]},
   "piece sur le filament 2 et modificateur gardes : %s" % parts_of(psrc)["1"])

print("== XML vraiment abime : toujours refuse")
try:
    m._xml_root(b"<config><object></config>")
    ok(False, "un XML casse doit etre refuse")
except m.ET.ParseError:
    ok(True, "un XML casse est toujours refuse")

done()
