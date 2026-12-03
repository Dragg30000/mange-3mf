"""Langues : table des textes complete, page de l'onglet, retraduction, analyse et conversion en anglais."""
import json, os, re, string
from common import ok, done, sample, fake_template, plan_of, OUT
import make_samples
import mange_3mf_any as m

SRC = open(m.__file__, encoding="utf-8").read()
FMT = string.Formatter()


def fields(text):
    return {int(f[1]) for f in FMT.parse(text) if f[1] is not None and f[1].isdigit()}


print("== table des textes")
langs = list(m.TEXTS)
ALL = ["fr", "en", "de", "es", "it", "ca", "cs", "eu", "hu", "ja", "ko", "lt", "nl", "pl", "pt", "ru", "sv", "th", "tr",
       "uk", "vi", "zh_CN", "zh_TW"]                  # les 23 langues d'Orca 2.5
ok(langs == ALL and m.DEFAULT_LANG in m.TEXTS, "langues : %s" % langs)
ref = set(m.TEXTS["fr"])
for lang in langs:
    keys = set(m.TEXTS[lang])
    ok(keys == ref, "%s : memes textes que le francais (en trop %s, manquants %s)" % (lang, sorted(keys - ref), sorted(ref - keys)))
bad = []
for key in ref:
    want = fields(m.TEXTS["fr"][key])
    for lang in langs:
        text = m.TEXTS[lang].get(key, "")
        got = fields(text)
        if key in ("when_saved", "when_edited"):   # jour, mois, annee, heure, minute : chaque langue prend ce qu'elle veut
            if not got <= set(range(5)):
                bad.append((lang, key))
        elif got != want:
            bad.append((lang, key))
        try:
            text.format(1, 2, 3, 4, 5)
        except (ValueError, IndexError, KeyError) as e:
            bad.append((lang, key, str(e)))
ok(not bad, "memes valeurs {0} {1}... dans chaque langue, textes formatables (%s)" % bad[:5])
ok(all(m.TEXTS[lang]["lang_name"] for lang in langs), "nom de chaque langue")
ok(not any("%s" in t or "%d" in t for lang in langs for t in m.TEXTS[lang].values()), "pas de %s / %d oublies")
ok(len({m.TEXTS[lang]["lang_name"] for lang in langs}) == len(langs), "noms de langue tous differents")
few = sorted(lang for lang in langs if (m.TEXTS[lang]["color2"], m.TEXTS[lang]["plate2"]) != (m.TEXTS[lang]["colorN"], m.TEXTS[lang]["plateN"]))
ok(few == ["cs", "lt", "pl", "ru", "uk"], "mot apres 2 a 4 (color2, plate2) different seulement en %s" % few)
ok(all(m.TEXTS[lang]["color2"] != m.TEXTS[lang]["colorN"] and m.TEXTS[lang]["plate2"] != m.TEXTS[lang]["plateN"] for lang in few),
   "  pour les couleurs et les plaques")
bad = [(lang, k) for lang in langs for k in ("out_plate1", "out_plateN")
       if not re.fullmatch(r"\{0\} - \{2\} - \S+ \{1\}\.3mf", m.TEXTS[lang][k])]
ok(not bad, "noms par plaque « {0} - {2} - mot {1}.3mf » partout (%s)" % bad)
bad = [(lang, k) for lang in langs for k, v in m.TEXTS[lang].items() if v.count("<b>") != m.TEXTS["en"][k].count("<b>")
       or any(w in m.TEXTS["en"][k] and w not in v and not (w == "Ctrl+O" and "Strg+O" in v)   # clavier allemand
              for w in ("Munch-3MF", "multiACE", "Ctrl+O", "Dragg"))]
ok(not bad, "balises <b> et noms propres gardes (%s)" % bad[:5])
# mots de l'interface d'Orca 2.5.3 dans chaque langue (localization/i18n/<langue>/OrcaSlicer.po, sans « & » ni « (F) ») :
# onglets Preparer et Apercu, menu Fichier › Ouvrir un projet. Les textes qui les nomment disent les memes mots.
ORCA_UI = {
    "fr": ("Préparer", "Aperçu", "Fichier", "Ouvrir un projet"),
    "en": ("Prepare", "Preview", "File", "Open Project"),
    "de": ("Vorbereiten", "Vorschau", "Datei", "Projekt öffnen"),
    "es": ("Preparar", "Previsualización", "Archivo", "Abrir proyecto"),
    "it": ("Prepara", "Anteprima", "File", "Apri progetto"),
    "ca": ("Preparació", "Previsualització", "Arxiu", "Obrir Projecte"),
    "cs": ("Připravit", "Náhled", "Soubor", "Otevřít projekt"),
    "eu": ("Prestatu", "Aurrebista", "Fitxategia", "Proiektua ireki"),
    "hu": ("Előkészítés", "Előnézet", "Fájl", "Projekt megnyitása"),
    "ja": ("準備", "プレビュー", "ファイル", "プロジェクトを開く"),
    "ko": ("준비 하기", "미리 보기", "파일", "프로젝트 열기"),
    "lt": ("Paruošimas", "Peržiūra", "Failas", "Atidaryti projektą"),
    "nl": ("Voorbereiden", "Voorvertoning", "Bestand", "Project openen"),
    "pl": ("Przygotowanie", "Podgląd", "Plik", "Otwórz projekt"),
    "pt": ("Preparar", "Pré-visualizar", "Arquivo", "Abrir Projeto"),
    "ru": ("Подготовка", "Просмотр нарезки", "Файл", "Открыть проект"),
    "sv": ("Förbered", "Förhandsvisning", "Fil", "Öppna Projekt"),
    "th": ("เตรียมพิมพ์", "พรีวิว", "ไฟล์", "เปิดโปรเจกต์"),
    "tr": ("Hazırlık", "Ön İzleme", "Dosya", "Projeyi aç"),
    "uk": ("Підготовка", "Перегляд", "Файл", "Відкрити проєкт"),
    "vi": ("Chuẩn bị", "Xem trước", "File", "Mở dự án"),
    "zh_CN": ("准备", "预览", "文件", "打开项目"),
    "zh_TW": ("準備", "預覽", "檔案", "開啟專案"),
}
bad = []
for lang, (prepare, preview, file_menu, open_project) in ORCA_UI.items():
    t = m.TEXTS[lang]
    bad += [(lang, k) for k in ("pn_mode_panel", "pn_shown") if prepare not in t[k] or preview not in t[k]]
    bad += [(lang, "pn_show")] if prepare not in t["pn_show"] else []
    bad += [(lang, k) for k in ("pn_menu", "step_open", "open_hint") if file_menu not in t[k] or open_project not in t[k]]
ok(sorted(ORCA_UI) == sorted(langs) and not bad, "onglets et menu nommes comme dans Orca, dans les 23 langues (%s)" % bad)

print("== textes demandes par le code et par la page")
code = SRC[:SRC.index("TEXTS = {")] + SRC[SRC.index("DEFAULT_LANG = "):SRC.index('PAGE = r"""')] + SRC[SRC.index("def page_html"):]
used = set(re.findall(r'\btr\(\s*"(\w+)"', code))
used |= set(re.findall(r'"((?:err|w|n|p|out|cap)_\w+)"', code))
used -= {"out_dir"}   # cle des options, pas un texte
missing = sorted(k for k in used if k not in ref and not k.endswith("_"))   # "col_" + nom : plus bas
ok(len(used) > 40 and not missing, "%d textes utilises par le plugin, tous traduits (manquants %s)" % (len(used), missing))
page = m.PAGE
ui = set(re.findall(r'data-t[hpt]?="(\w+)"', page)) | set(re.findall(r'\bt\("(\w+)"', page)) | set(re.findall(r'"(bed_\w+)"', page))
missing = sorted(k for k in ui if k not in ref)
ok(len(ui) > 60 and not missing, "%d textes utilises par la page, tous traduits (manquants %s)" % (len(ui), missing))
keys = set()
for r in range(0, 256, 15):
    for g in range(0, 256, 15):
        for b in range(0, 256, 15):
            keys.add(m._color_key("#%02X%02X%02X" % (r, g, b)))
missing = sorted(k for k in keys if k and "col_" + k not in ref)
ok(None not in keys and not missing, "%d noms de couleur, tous traduits (%s)" % (len(keys), missing))

print("== page de l'onglet")
for lang in langs:
    html = m.page_html(lang)
    ok('<html lang="%s">' % lang.replace("_", "-") in html and 'var lang="%s"' % lang in html and '"__LANG__"' not in html
       and "__TEXTS__" not in html, "page en %s" % lang)
    j = html.index("var L=") + len("var L=")
    blob = html[j:html.index(";\nvar nav", j)]
    ok("</" not in blob and json.loads(blob) == m.TEXTS, "  textes dans la page (JSON sans « </ »)")
ok('var lang="en"' in m.page_html("en") and 'var lang="fr"' in m.page_html("fr"), "langue de depart dans la page")

print("== page du panneau de Preparer")
panel = m.PANEL_PAGE
used = set(re.findall(r'data-t="(\w+)"', panel)) | set(re.findall(r'\bt\("(\w+)"', panel))
used |= {k for pair in re.findall(r'\?"(\w+)":"(\w+)"', panel) for k in pair if k in ref or k.startswith("pn_")}
missing = sorted(k for k in used if k not in ref)
ok(len(used) > 30 and not missing, "%d textes utilises par le panneau, tous traduits (manquants %s)" % (len(used), missing))
for lang in langs:
    html = m.panel_html(lang)
    ok('<html lang="%s">' % lang.replace("_", "-") in html and not any(x in html for x in ("__LANG__", "__TEXTS__", "__FONT__", "__U1CSS__", "__U1SVG__")),
       "panneau en %s" % lang)
    j = html.index("var L=") + len("var L=")
    blob = html[j:html.index(";\nvar nav", j)]
    texts = json.loads(blob)
    ok("</" not in blob and set(texts) == set(langs) and all(used <= set(texts[x]) for x in texts),
       "  ses textes dans chaque langue (%d)" % len(texts[lang]))
ok(m.panel_html("en").count('<template id="u1t">') == 1 and m.panel_html("en").count("@font-face") == 1,
   "la U1 et la police de l'onglet, une fois")

print("== langue d'Orca ou du systeme")
for code_, want in (("fr_FR", "fr"), ("fr-CA", "fr"), ("FR", "fr"), ("French_France", "fr"), ("fr_FR.UTF-8", "fr"),
                    ("en_US", "en"), ("en-GB", "en"), ("de_DE", "de"), ("German_Germany", "de"), ("es_ES", "es"),
                    ("es-MX", "es"), ("Spanish_Spain", "es"), ("it_IT", "it"), ("Italian_Italy", "it"),
                    ("zh_CN", "zh_CN"), ("zh-Hans-CN", "zh_CN"), ("zh", "zh_CN"), ("Chinese (Simplified)_China", "zh_CN"),
                    ("zh_TW", "zh_TW"), ("zh-Hant-TW", "zh_TW"), ("zh_HK", "zh_TW"), ("zh_TW.UTF-8", "zh_TW"),
                    ("Chinese (Traditional)_Taiwan", "zh_TW"), ("pt_BR", "pt"), ("pt-PT", "pt"), ("Portuguese_Brazil", "pt"),
                    ("ja_JP", "ja"), ("Japanese_Japan", "ja"), ("ko_KR", "ko"), ("ru_RU", "ru"), ("Russian_Russia", "ru"),
                    ("uk_UA", "uk"), ("pl_PL", "pl"), ("cs_CZ", "cs"), ("Czech_Czechia", "cs"), ("nl_NL", "nl"),
                    ("Dutch_Netherlands", "nl"), ("sv_SE", "sv"), ("tr_TR", "tr"), ("hu_HU", "hu"), ("ca_ES", "ca"),
                    ("eu_ES", "eu"), ("Basque_Spain", "eu"), ("lt_LT", "lt"), ("th_TH", "th"), ("vi_VN", "vi"),
                    ("nb_NO", "en"), ("Norwegian_Norway", "en"), ("", "en"), (None, "en"), ("C", "en")):
    ok(m.lang_of(code_) == want, "%r -> %s" % (code_, m.lang_of(code_)))
ok(m.current_language() == "fr", "langue du systeme des tests : fr (LANGUAGE=fr_FR)")

print("== retraduction")
m.set_language("fr")
w = m.tr("w_plate", 2, m.tr("unnamed"), m.tr("w_too_big", 300.4, 199.6))
ok(w == "Plaque 2 « sans nom » : trop grande pour ton plateau (300 x 200 mm).", "francais : %s" % w)
m.set_language("en")
ok(m.relocalize(w) == "Plate 2 “unnamed”: too large for your bed (300 x 200 mm).", "anglais : %s" % m.relocalize(w))
data = {"a": [w, m.color_name("#E53935"), 3, None], "b": {"c": m.tr("dest_in", m.tr("downloads"))}}
loc = m.relocalize(data)
ok(loc == {"a": ["Plate 2 “unnamed”: too large for your bed (300 x 200 mm).", "red", 3, None], "b": {"c": "in Downloads"}},
   "dict et listes retraduits : %s" % loc)
ok(all(type(x) is str for x in (loc["a"][0], loc["a"][1], loc["b"]["c"])), "  chaines ordinaires (JSON)")
m.set_language("nb")
ok(m.current_language() == "en", "langue inconnue -> anglais")
for lang, want in (("de", "Platte 2 „ohne Namen“: zu groß für dein Druckbett (300 x 200 mm)."),
                   ("es", "Placa 2 “sin nombre”: demasiado grande para tu cama (300 x 200 mm)."),
                   ("it", "Piatto 2 “senza nome”: troppo grande per il tuo piano (300 x 200 mm).")):
    m.set_language(lang)
    ok(m.relocalize(w) == want, "%s : %s" % (lang, m.relocalize(w)))
ok(m.tr("no_such_key") == "no_such_key", "texte absent : sa cle")

print("== analyse et conversion en anglais")
m.set_language("en")
path = make_samples.bambu_multiplate(os.path.join(OUT, "Pokeballs.3mf"))      # 7 couleurs, 6 plaques
src = m.Source3MF(open(path, "rb").read(), "Pokeballs.3mf")
tpl = fake_template(types=("PLA", "PLA", "PETG", "PLA"))
ana = m.analyze(src, tpl, one_per_plate=True, with_thumbs=False)
names = {s["name"] for f in ana["files"] for s in f["slots"] if not s["pad"]}
english = {m.TEXTS["en"][k] for k in m.TEXTS["en"] if k.startswith("col_")}
ok(names and names <= english, "couleurs en anglais : %s" % sorted(names))
ok(all(p["cname"] in english for p in ana["profiles"]), "profils en anglais : %s" % [p["cname"] for p in ana["profiles"]])
multi = [f["name"] for f in ana["files"] if len(f["plate_ids"]) == 1]
ok(multi and all(re.search(r" - U1-by-Dragg - plate \d+\.3mf$", n) for n in multi), "noms des fichiers : %s" % multi[:2])
plan = plan_of(ana)
j = next(i for i, s in enumerate(ana["files"][0]["slots"]) if not s["pad"] and s["ftype"] == "PLA")
plan[0]["slots"][j]["base"] = 2                      # profil PETG pour une couleur en PLA
res = m.convert(src, tpl, plan)
warns = [w for r in res for w in r["report"]["warnings"]]
ok(any("the model wants PLA" in w and "PETG" in w for w in warns), "alerte de matiere en anglais : %s" % warns[:1])
ok(m.output_name(src, [src.plates[0], src.plates[1]], True).endswith(" - U1-by-Dragg - plates 1-2.3mf"), "nom pour 2 plaques")
src2 = m.Source3MF(open(path, "rb").read(), "Pokeballs - U1 - plaques 1-2.3mf")
ok(m.output_name(src2, [src2.plates[0]], False) == "Pokeballs - U1-by-Dragg.3mf", "ancien suffixe francais retire")
src3 = m.Source3MF(open(path, "rb").read(), "Pokeballs - U1-by-Dragg - plate 2.3mf")
ok(m.output_name(src3, [src3.plates[0]], False) == "Pokeballs - U1-by-Dragg.3mf", "suffixe U1-by-Dragg pas double")
ok(m.output_name(src3, [src3.plates[1]], True) == "Pokeballs - U1-by-Dragg - plate 2.3mf", "suffixe U1-by-Dragg pas double (plaque)")
for old in ("Pokeballs - U1-by-Dragg - столы 1-2.3mf", "Pokeballs - P1S-by-Dragg - 打印板 2.3mf", "Pokeballs - U1-by-Dragg - เพลต 3.3mf",
            "Pokeballs - U1-by-Dragg - płyty 1-3.3mf", "Pokeballs - U1-by-Dragg - Plaques 1-2.3mf"):
    src4 = m.Source3MF(open(path, "rb").read(), old)
    ok(m.output_name(src4, [src4.plates[0]], False) == "Pokeballs - U1-by-Dragg.3mf", "signature d'avant retiree : %s" % old)
src4 = m.Source3MF(open(path, "rb").read(), "Pokeballs - Part 2.3mf")
ok(m.output_name(src4, [src4.plates[0]], False) == "Pokeballs - Part 2 - U1-by-Dragg.3mf", "nom du modele garde : « - Part 2 »")
for lang, want in (("ru", " - U1-by-Dragg - столы 1-2.3mf"), ("ja", " - U1-by-Dragg - プレート 1-2.3mf"),
                   ("zh_TW", " - U1-by-Dragg - 列印板 1-2.3mf")):
    m.set_language(lang)
    got = m.output_name(src, [src.plates[0], src.plates[1]], True)
    ok(got.endswith(want), "nom pour 2 plaques en %s : %s" % (lang, got))
    again = m.Source3MF(open(path, "rb").read(), got)
    ok(m.output_name(again, [again.plates[0]], False) == "Pokeballs - U1-by-Dragg.3mf", "  et retire a la conversion suivante")
m.set_language("en")
try:
    m.Source3MF(b"hello", "x.3mf"); ok(False, "archive refusee")
except m.ConvertError as e:
    ok(str(e) == "this file is not a 3MF (unreadable archive)", "erreur en anglais : %s" % e)
    m.set_language("fr")
    ok(m.relocalize(m.message_of(e)) == "ce fichier n'est pas un 3MF (archive illisible)", "  et retraduite en francais")
done()
