# /// script
# requires-python = ">=3.12"
#
# [tool.orcaslicer.plugin]
# name = "Munch-3MF (Snapmaker U1)"
# description = "Tab that converts any 3MF (MakerWorld / Bambu Studio, PrusaSlicer / Printables, Snapmaker Orca, other Orca forks) into an OrcaSlicer project for your printer (Snapmaker U1, Bambu Lab, Prusa, Flashforge, Creality, Anycubic, Elegoo, Qidi...): exactly the model's colors, painting and plates kept, with your own settings. In all 23 languages of OrcaSlicer."
# author = "Dragg avec son ami Claude"
# version = "0.11.0"
# ///
"""Munch-3MF - convertit un 3MF d'un autre logiciel en projet OrcaSlicer pour ton imprimante.

Sources acceptees : projets Bambu Studio (MakerWorld), PrusaSlicer (Printables), Snapmaker Orca,
OrcaSlicer et ses variantes (Creality, Elegoo, Anycubic...), 3MF sans reglages (avec leurs couleurs,
s'ils en ont). Pas les fichiers deja tranches (.gcode.3mf, .bgcode).

Ce que fait la conversion :

* la couleur de chaque piece est gardee : filament des objets et des pieces, peinture, plages de
  couches, changements d'outil, filaments par fonction (parois, remplissage...) ;
* exactement les couleurs du modele : un seul fichier avec toutes les plaques et un filament par
  couleur (7 couleurs -> 7 filaments), sans decoupage ni fusion. Sur un changeur d'outils (U1...),
  Orca garde au moins un filament par tete : les cases en trop restent les bobines actuelles ;
* toutes les imprimantes d'Orca : changeurs d'outils (Snapmaker U1, Prusa XL, CORE One INDX...), une buse et une
  boite a couleurs (Bambu Lab AMS, Anycubic ACE Pro, Elegoo, Prusa MMU3...), plusieurs buses (Bambu Lab H2D...), une
  seule bobine (« Tout en une couleur ») ; tes reglages sont memorises par imprimante ;
* les plaques sont gardees (noms, pieces dessus), replacees sur ton plateau ;
* les reglages viennent de TON OrcaSlicer (imprimante, buses, profil, plaque, filaments), memorises
  d'un clic : rien n'est repris des reglages de l'auteur. Chaque couleur prend le profil d'un de tes
  filaments (meme matiere, couleur la plus proche), avec ses reglages Haut debit / Standard ;
* les couleurs vont si possible dans les cases dont la bobine actuelle est la plus proche.

L'interface est un onglet « Munch-3MF » d'Orca, dans les 23 langues d'Orca (francais, anglais, allemand,
espagnol, italien, chinois, japonais, coreen, russe, polonais, portugais...) : langue d'Orca, ou au choix dans
l'onglet ; tous les textes sont dans TEXTS. Quand Orca ouvre un 3MF pas regle pour
ton imprimante, la U1 (la mascotte) apparait aussi dans un panneau a cote du plateau (Preparer et Apercu) : elle le mange, propose
tes profils et le convertit (au choix dans les Reglages : panneau, notification seule ou rien). Le
fichier converti s'ouvre ensuite avec Fichier > Ouvrir (Ctrl+O) : un plugin ne peut pas ouvrir un
projet lui-meme.

Plugin communautaire, non officiel. Licence GPL-3.0.
"""

import base64
import colorsys
import io
import itertools
import json
import math
import os
import struct
import re
import threading
import time
import zipfile
import xml.etree.ElementTree as ET

try:
    import orca
except ImportError:  # tests hors d'OrcaSlicer
    orca = None

VERSION = "0.11.0"
PLUGIN_NAME = "Munch-3MF"

# --------------------------------------------------------------------------- fichiers du 3MF

MAIN_MODEL = "3D/3dmodel.model"
MAIN_RELS = "3D/_rels/3dmodel.model.rels"
PKG_RELS = "_rels/.rels"
PROJECT_CFG = "Metadata/project_settings.config"
MODEL_CFG = "Metadata/model_settings.config"
LAYER_RANGES = "Metadata/layer_config_ranges.xml"
CUSTOM_GCODE = "Metadata/custom_gcode_per_layer.xml"
LAYER_HEIGHTS = "Metadata/layer_heights_profile.txt"
BRIM_EARS = "Metadata/brim_ear_points.txt"
CUT_INFO = "Metadata/cut_information.xml"
PRUSA_CFG = "Metadata/Slic3r_PE.config"
PRUSA_MODEL_CFG = "Metadata/Slic3r_PE_model.config"
PRUSA_GCODE = "Metadata/Prusa_Slicer_custom_gcode_per_print_z.xml"
PRUSA_RANGES = "Metadata/Prusa_Slicer_layer_config_ranges.xml"
PRUSA_HEIGHTS = "Metadata/Slic3r_PE_layer_heights_profile.txt"

# Fichiers de la source qu'on ne recopie pas : vignettes et resultats de tranchage de l'auteur,
# reglages embarques de l'auteur, fichiers recrees par la conversion.
_DROP = re.compile(r"""^Metadata/(
      plate_\d+(_small)?\.png | plate_no_light_\d+\.png | top_\d+\.png | pick_\d+\.png
    | plate_\d+\.json | .*\.gcode | .*\.gcode\.md5 | slice_info\.config
    | _rels/model_settings\.config\.rels | filament_sequence\.json | print_profile\.config
    | (print_setting|process_settings|filament_settings|machine_settings)_\d+\.config
    | project_settings\.config | model_settings\.config
)$""", re.X | re.I)

# Reglages qui designent un filament (numero a partir de 1, 0 = par defaut).
FILAMENT_KEYS_NEW = (
    "sparse_infill_filament_id", "outer_wall_filament_id", "inner_wall_filament_id",
    "internal_solid_filament_id", "top_surface_filament_id", "bottom_surface_filament_id",
    "support_filament", "support_interface_filament", "wipe_tower_filament",
)
# Anciens noms (Bambu Studio, vieux projets) : "1" voulait dire "par defaut".
FILAMENT_KEYS_LEGACY = {
    "sparse_infill_filament": "sparse_infill_filament_id", "infill_extruder": "sparse_infill_filament_id",
    "solid_infill_filament": "internal_solid_filament_id", "solid_infill_extruder": "internal_solid_filament_id",
    "top_solid_infill_filament": "top_surface_filament_id",
    "bottom_solid_infill_filament": "bottom_surface_filament_id",
    "wall_filament": "outer_wall_filament_id", "perimeter_extruder": "outer_wall_filament_id",
    "wall_filament_id": "outer_wall_filament_id", "outer_wall_filament": "outer_wall_filament_id",
    "inner_wall_filament": "inner_wall_filament_id",
    "support_material_extruder": "support_filament",
    "support_material_interface_extruder": "support_interface_filament",
}
_LEGACY_ONE_IS_DEFAULT = {k for k, v in FILAMENT_KEYS_LEGACY.items() if v.endswith("_filament_id")}

# Reglages d'un profil de filament (liste de Preset::filament_options() d'OrcaSlicer 2.5.1). Dans les
# reglages d'un projet, chacun a une valeur par filament...
FILAMENT_PRESET_KEYS = frozenset("""
    default_filament_colour required_nozzle_HRC filament_diameter pellet_flow_coefficient
    volumetric_speed_coefficients filament_type filament_soluble filament_is_support
    filament_printable filament_extruder_compatibility filament_max_volumetric_speed
    filament_adaptive_volumetric_speed filament_flow_ratio filament_density
    filament_adhesiveness_category filament_cost filament_minimal_purge_on_wipe_tower
    filament_tower_interface_pre_extrusion_dist filament_tower_interface_pre_extrusion_length
    filament_tower_ironing_area filament_tower_interface_purge_volume
    filament_tower_interface_print_temp nozzle_temperature nozzle_temperature_initial_layer
    cool_plate_temp textured_cool_plate_temp eng_plate_temp hot_plate_temp textured_plate_temp
    cool_plate_temp_initial_layer textured_cool_plate_temp_initial_layer
    eng_plate_temp_initial_layer hot_plate_temp_initial_layer textured_plate_temp_initial_layer
    supertack_plate_temp_initial_layer supertack_plate_temp temperature_vitrification
    reduce_fan_stop_start_freq dont_slow_down_outer_wall slow_down_for_layer_cooling fan_min_speed
    fan_max_speed enable_overhang_bridge_fan overhang_fan_speed overhang_fan_threshold
    close_fan_the_first_x_layers close_additional_fan_first_x_layers first_x_layer_fan_speed
    full_fan_speed_layer initial_layer_fan_speed additional_fan_full_speed_layer
    fan_cooling_layer_time slow_down_layer_time slow_down_min_speed filament_start_gcode
    filament_end_gcode filament_change_extrusion_role_gcode activate_air_filtration
    activate_air_filtration_during_print activate_air_filtration_on_completion
    during_print_exhaust_fan_speed complete_print_exhaust_fan_speed filament_deretraction_speed
    filament_retract_after_wipe filament_retract_before_wipe filament_retract_lift_above
    filament_retract_lift_below filament_retract_lift_enforce filament_retract_restart_extra
    filament_retract_when_changing_layer filament_retraction_length
    filament_retraction_minimum_travel filament_retraction_speed filament_retract_length_toolchange
    filament_retract_restart_extra_toolchange filament_wipe filament_z_hop filament_z_hop_types
    filament_vendor compatible_prints compatible_prints_condition compatible_printers
    compatible_printers_condition inherits filament_wipe_distance additional_cooling_fan_speed
    nozzle_temperature_range_low nozzle_temperature_range_high filament_extruder_variant
    enable_pressure_advance pressure_advance adaptive_pressure_advance
    adaptive_pressure_advance_model adaptive_pressure_advance_overhangs
    adaptive_pressure_advance_bridges chamber_temperature filament_shrink
    filament_shrinkage_compensation_z support_material_interface_fan_speed internal_bridge_fan_speed
    filament_notes ironing_fan_speed filament_ironing_flow filament_ironing_spacing
    filament_ironing_inset filament_ironing_speed filament_loading_speed
    filament_loading_speed_start filament_unloading_speed filament_unloading_speed_start
    filament_toolchange_delay filament_cooling_moves filament_stamping_loading_speed
    filament_stamping_distance filament_cooling_initial_speed filament_cooling_final_speed
    filament_ramming_parameters filament_multitool_ramming filament_multitool_ramming_volume
    filament_multitool_ramming_flow activate_chamber_temp_control chamber_minimal_temperature
    filament_long_retractions_when_cut filament_retraction_distances_when_cut idle_temperature
    filament_change_length filament_flush_volumetric_speed filament_flush_temp
    filament_flush_temp_fast filament_cooling_before_tower filament_ramming_volumetric_speed
    filament_ramming_volumetric_speed_nc filament_ramming_travel_time
    filament_ramming_travel_time_nc filament_pre_cooling_temperature
    filament_pre_cooling_temperature_nc filament_preheat_temperature_delta
    filament_retract_length_nc filament_change_length_nc filament_prime_volume
    filament_prime_volume_nc long_retractions_when_ec retraction_distances_when_ec
    filament_plugin_config_overrides filament_dev_ams_drying_ams_limitations
    filament_dev_ams_drying_temperature filament_dev_ams_drying_time
    filament_dev_ams_drying_heat_distortion_temperature filament_dev_chamber_drying_bed_temperature
    filament_dev_chamber_drying_time filament_dev_drying_softening_temperature
    filament_dev_drying_cooling_temperature
""".split())
# ... sauf ceux-ci, qui ont une valeur par variante de buse de chaque filament (Haut debit /
# Standard sur la U1) : les lignes de chaque filament sont reperees par filament_self_index.
FILAMENT_VARIANT_KEYS = frozenset("""
    filament_flow_ratio filament_max_volumetric_speed filament_ramming_volumetric_speed
    filament_pre_cooling_temperature filament_ramming_travel_time
    filament_ramming_volumetric_speed_nc filament_pre_cooling_temperature_nc
    filament_ramming_travel_time_nc filament_retract_length_nc filament_preheat_temperature_delta
    filament_extruder_variant filament_retraction_length filament_z_hop filament_z_hop_types
    filament_retract_lift_above filament_retract_lift_below filament_retract_lift_enforce
    filament_retract_restart_extra filament_retract_length_toolchange
    filament_retract_restart_extra_toolchange filament_retraction_speed filament_deretraction_speed
    filament_retraction_minimum_travel filament_retract_when_changing_layer filament_wipe
    filament_wipe_distance filament_retract_before_wipe filament_retract_after_wipe
    filament_long_retractions_when_cut filament_retraction_distances_when_cut
    long_retractions_when_ec retraction_distances_when_ec nozzle_temperature_initial_layer
    nozzle_temperature filament_flush_volumetric_speed filament_flush_temp
    filament_cooling_before_tower volumetric_speed_coefficients filament_adaptive_volumetric_speed
    filament_ironing_flow filament_ironing_spacing filament_ironing_inset filament_ironing_speed
    enable_pressure_advance pressure_advance adaptive_pressure_advance
    adaptive_pressure_advance_model adaptive_pressure_advance_overhangs
    adaptive_pressure_advance_bridges fan_min_speed fan_max_speed additional_cooling_fan_speed
    filament_minimal_purge_on_wipe_tower filament_multitool_ramming
    filament_multitool_ramming_volume filament_multitool_ramming_flow nozzle_temperature_range_low
    nozzle_temperature_range_high activate_air_filtration activate_air_filtration_during_print
    activate_air_filtration_on_completion during_print_exhaust_fan_speed
    complete_print_exhaust_fan_speed
""".split())

# Reglages du projet lies a la place du filament (tete et buse prevues pour lui).
FILAMENT_POSITION_KEYS = ("filament_map", "filament_volume_map", "filament_nozzle_map")
# Filament melange (0.10.0) : ce qu'Orca lui donne en le creant (PresetBundle::set_num_filaments).
MIX_POSITION = {"filament_map": "1", "filament_volume_map": "0", "filament_nozzle_map": "0"}
MIX_LO, MIX_HI = 0.1, 0.9         # parts du premier filament d'un degrade (kGradientMinRatio / MaxRatio d'Orca)
# Couleurs melangees d'Orca : remises a zero, sauf les melanges faits dans le plugin (0.10.0).
FILAMENT_MIXED_DEFAULTS = {
    "filament_is_mixed": "0", "filament_mixed_components": "", "filament_mixed_sublayer_ratios": "",
    "filament_mixed_gradient": "0", "filament_mixed_gradient_range": "", "filament_mixed_gradient_curve": "",
    "filament_mixed_gradient_per_part": "0",
}
# Listes [traitement, filaments..., imprimante] ou [filaments...] des profils utilises.
PRESET_GROUP_KEYS = ("inherits_group", "compatible_machine_expression_group",
                     "compatible_process_expression_group", "different_settings_to_system")
# Orca ne sait peindre que 16 filaments (EnforcerBlockerType::Extruder16).
MAX_PAINT_FILAMENTS = 16
UPLOAD_CHUNK = 16 * 1048576     # un fichier glisse arrive par morceaux de 16 Mo au plus (page : CHUNK)
UPLOAD_MAX = 500 * 1048576      # taille maxi d'un fichier glisse ou choisi avec « Parcourir » (page : MAXUP)
UPLOAD_PARTS_MAX = -(-UPLOAD_MAX // UPLOAD_CHUNK) + 1

LOGICAL_PART_PLATE_GAP = 1.0 / 5.0


# --------------------------------------------------------------------------- langues

# Tous les textes montres a l'utilisateur, une table par langue : messages du plugin et textes de
# l'onglet (la page recoit toute la table). Pour ajouter une langue : copier le bloc "en", traduire
# chaque texte en gardant les {0}, {1}... (valeurs inserees, avec leur format eventuel) et le HTML
# (<b>...</b>), puis ajouter son nom anglais dans _LANG_WORDS. Un texte absent est pris en anglais.
# color1 / color2 / colorN (et plate1 / plate2 / plateN) : le mot apres 1, apres 2 a 4 et apres les
# autres nombres (color2 = colorN sauf en russe, ukrainien, polonais, tcheque et lituanien : voir pform
# dans la page). Les langues apres l'italien (0.7.2) sont traduites par Claude : corrections bienvenues.
TEXTS = {
    "fr": {
        "lang_name": "Français",
        "lang_auto": "Auto (langue d'Orca)",
        "lang_title": "Langue de l'onglet",
        # --- onglet
        "sub": "n'importe quel 3MF → ton imprimante",
        "lead": "MakerWorld / Bambu Studio, Printables / PrusaSlicer, Snapmaker Orca, autres Orca : "
                "exactement les couleurs du modèle (un filament par couleur), la peinture et les plaques, "
                "avec <b>tes</b> réglages.",
        "h_analysis": "Analyse",
        "h_result": "Fichiers prêts",
        "h_tpl": "Tes réglages pour la conversion",
        "h_src": "Le 3MF à manger",
        "capture": "Mémoriser les réglages actuels d'Orca",
        "recent_title": "Derniers 3MF de tes Téléchargements",
        "refresh": "Actualiser",
        "searching": "Recherche…",
        "path_ph": "Ou colle le chemin d'un 3MF (clic droit sur le fichier › Copier en tant que chemin d'accès)",
        "analyse": "Analyser",
        "browse": "Parcourir…",
        "drop_hint": "Glisse un 3MF sur la U1 : elle a faim.",
        "drop": "Miam ! Lâche-le…",
        "u1_click": "ou clique dessus pour choisir un fichier",
        "u1_title": "Glisse un 3MF ici, ou clique pour en choisir un",
        "u1_chomp": "Crounch !",
        "u1_chew": "Ça mâche…",
        "u1_burp": "Burp ! {0}",
        "u1_spit": "Pouah ! Ce n'est pas un 3MF.",
        "u1_sick": "Pouah ! Celui-là ne passe pas.",
        "tpl_saved": "Réglages mémorisés",
        "tpl_current": "Réglages actuels d'Orca",
        "badge_foreign": "viennent du projet ouvert",
        "tpl_hint": "Choisis ton imprimante et tes réglages habituels dans Orca (buses, profil, plaque, "
                    "filaments), puis clique « Mémoriser » : ils serviront à chaque conversion.",
        "nozzles": "buses",
        "except": "sauf",
        "hf": "High flow",
        "std": "Standard",
        "bed_tpei": "plaque PEI texturée",
        "bed_cool": "plaque Cool",
        "bed_eng": "plaque Engineering",
        "bed_hot": "plaque haute température",
        "bed_tack": "plaque SuperTack",
        "bed_tcool": "plaque Cool texturée",
        "badge_unreadable": "illisible",
        "badge_sliced": "déjà tranché",
        "badge_todo": "à convertir",
        "badge_ok": "déjà pour ta {0}",
        "color1": "couleur",
        "colorN": "couleurs",
        "color2": "couleurs",
        "mb": "Mo",
        "kb": "Ko",
        "ago_now": "à l'instant",
        "ago_min": "il y a {0} min",
        "ago_h": "il y a {0} h",
        "ago_d": "il y a {0} j",
        "opened_in_orca": "ouvert dans Orca",
        "no_3mf": "Aucun 3MF dans {0}.",
        "analysing": "Analyse en cours…",
        "by": "par",
        "nozzle": "buse",
        "bed": "plateau",
        "plate1": "plaque",
        "plateN": "plaques",
        "plate2": "plaques",
        "one_per_plate": "Un fichier par plaque",
        "file_n": "Fichier {0} : ",
        "n_filaments": "{0} filaments",
        "th_color": "Couleur du modèle",
        "th_profile": "Profil de filament",
        "pad_name": "case libre",
        "pad_sub": "pas de couleur du modèle",
        "extra_name": "couleur en plus",
        "extra_sub": "pas utilisée par le modèle",
        "extras_note": "Les couleurs en plus ne servent à aucune pièce : elles seront dans le projet, prêtes pour peindre ou changer la couleur d'une pièce dans Orca.",
        "add_color": "+ Ajouter une couleur",
        "grp_merge": "Fusionner avec",
        "merge_split": "séparer",
        "merge_offer": "Les couleurs {0} et {1} sont pareilles (même couleur, même matière).",
        "merge_do": "Les fusionner",
        "merge_btn": "Fusionner",
        "merge_btn_t": "Mettre cette couleur sur le filament d'une autre couleur",
        "pv_model": "Couleurs du modèle",
        "pv_mine": "Tes couleurs",
        "pv_zoom": "Voir en grand",
        "pv_note": "Aperçu fait sur la vignette du modèle : proche de la vraie pièce, pas exact.",
        "pv_note2": "Aperçu dessiné par Munch-3MF à partir des pièces du modèle : couleurs justes, rendu simplifié.",
        "pal_custom": "Personnalisé…",
        "mix_btn": "Mélange",
        "mix_btn_t": "Faire cette couleur avec un mélange de tes filaments (couches qui alternent)",
        "mix_title": "Mélange pour « {0} »",
        "mix_target": "Couleur du modèle",
        "mix_want": "Couleur voulue",
        "mix_effect": "Effet obtenu",
        "mix_fils": "Filaments mélangés",
        "mix_add": "+ Ajouter un filament",
        "mix_rm": "Retirer ce filament",
        "mix_ratio": "Proportions",
        "mix_grad": "Dégradé du bas vers le haut",
        "mix_grad_s": "dégradé",
        "mix_dir": "Sens",
        "mix_curve": "Courbe : clique pour ajouter un point, fais-le glisser, clic droit pour le retirer.",
        "mix_line": "Ligne droite",
        "mix_per_part": "Un dégradé par pièce",
        "mix_recos": "Mélanges conseillés (du plus proche au plus loin de la couleur du modèle)",
        "mix_same": "Pas la même matière ({0}) : choisis des filaments de la même matière.",
        "mix_note": "La couleur vient de couches qui alternent : elle se voit surtout sur les côtés.",
        "mix_purge": "Ton imprimante n'a qu'une buse : chaque changement de filament purge, et un mélange en change à chaque couche.",
        "mix_ok": "Mélanger",
        "mix_of": "mélange de {0}",
        "mix_edit": "modifier",
        "mix_undo": "défaire",
        "mix_prof": "profil du filament {0}",
        "mix_used": "sert au mélange {0}",
        "mix_bad": "Mélange à refaire : un de ses filaments a changé.",
        "err_mix": "filament {0}, mélange : {1}",
        "remove_color": "Retirer cette couleur",
        "max_colors": "{0} filaments au plus",
        "color_reset_prof": "remettre celle du profil",
        "warn_material": "le modèle veut du {0}, ce profil est du {1}",
        "mixed": "couleur mélangée",
        "same_n": "{0} filaments identiques",
        "pads_one": "Orca garde au moins une case par tête : la case {0} ne sert pas au modèle, sa couleur "
                    "et son profil sont au choix.",
        "pads_many": "Orca garde au moins une case par tête : les cases {0} et {1} ne servent pas au modèle, "
                     "leur couleur et leur profil sont au choix.",
        "to_know": "À savoir",
        "convert": "Convertir",
        "convert_n": "Convertir en {0} fichiers",
        "created_1": "Le fichier est créé {0}. Un filament par couleur du modèle, avec le profil choisi.",
        "created_n": "Les fichiers sont créés {0}. Un filament par couleur du modèle, avec le profil choisi.",
        "converting": "Conversion en cours…",
        "copy_path": "Copier le chemin",
        "copied": "Copié ✓",
        "open_hint": "Dans Orca : <b>Fichier › Ouvrir un projet</b> (Ctrl+O), colle le chemin et valide. "
                     "Tes réglages et les couleurs sont déjà dedans.",
        "not_3mf": "Ce n'est pas un fichier 3MF : {0}",
        "too_big": "Fichier trop gros pour être lu ici ({0}) : mets-le dans Téléchargements ou colle son chemin.",
        "reading": "Lecture de {0} ({1}/{2})…",
        "err_upload": "Le fichier n'est pas arrivé en entier : glisse-le à nouveau.",
        "grp_slots": "Dans tes réglages",
        "grp_user": "Tes préréglages",
        "grp_other": "Pour une autre imprimante",
        "pick_color": "Changer la couleur de ce filament",
        "color_changed": "couleur changée",
        "color_reset": "remettre celle du modèle",
        "out_title": "Fichiers convertis :",
        "out_beside": "à côté du 3MF d'origine",
        "out_downloads": "dans Téléchargements",
        "out_folder": "dans ce dossier",
        "out_ph": "Chemin du dossier (clic droit sur le dossier › Copier en tant que chemin d'accès)",
        "out_ok": "OK",
        "support": "Le plugin te plaît ? Offre un café à Dragg ☕",
        "copy_link": "Copier le lien",
        "home_sub": "Glisse un fichier sur la U1, ou choisis-en un dans tes Téléchargements.",
        "say_idle": "J'ai faim.",
        "say_idle2": "Glisse un 3MF sur moi, ou clique pour en choisir un.",
        "busy2": "Quelques secondes, le temps de tout goûter.",
        "say_done": "C'était délicieux !",
        "say_done2": "Un autre 3MF ? Glisse-le sur moi.",
        "mini2": "Voici ce que j'ai trouvé dans le modèle.",
        "recent_sub": "Le plus récent en haut.",
        "edit": "Modifier",
        "settings": "Réglages",
        "rig_used": "Ils vont dans chaque projet converti.",
        "rig_sub": "Une colonne par tête : le filament qu'elle reçoit et sa buse.",
        "filament_n": "filament {0}",
        "filament_more": "filaments {0} à {1}",
        "via_ace": "via multiACE",
        "k_printer": "Imprimante",
        "k_process": "Profil",
        "h_plates": "Les plaques",
        "h_before": "Avant de convertir",
        "h_map": "Couleurs et filaments",
        "map_sub": "Chaque couleur du modèle devient un filament et garde sa couleur, quel que soit le profil. Un même profil peut servir pour plusieurs couleurs. Clique sur une pastille pour changer la couleur.",
        "map_busy": "La U1 lit les plaques, les couleurs et la peinture.",
        "th_plates": "Plaques",
        "need_ace": "{0} filaments pour 4 têtes : au-delà de 4, ta U1 a besoin de multiACE.",
        "need_ace2": "Pas de multiACE ? Coche « Un fichier par plaque » : chaque fichier n'a que les couleurs de sa plaque.",
        "all_good": "Rien de spécial : tout est prêt à convertir.",
        "one_per_hint": "{0} fichiers, un par plaque",
        "res_title": "Ton projet est prêt",
        "res_title_n": "Tes {0} projets sont prêts",
        "res_sub": "Tes réglages et les couleurs sont dedans.",
        "h_open": "L'ouvrir dans Orca : 3 gestes",
        "open_sub": "Orca ne laisse pas un plugin ouvrir un projet tout seul.",
        "step_copy": "Copie le chemin du projet",
        "step_open": "Dans Orca : Fichier › Ouvrir un projet",
        "step_paste": "Colle le chemin et valide",
        "key_enter": "Entrée",
        "orig_kept": "Ton fichier d'origine n'est pas modifié.",
        "back": "Revenir aux couleurs",
        "again": "Convertir un autre 3MF",
        "cancel": "Annuler",
        "dlg_sub": "Ces réglages vont dans chaque projet converti : imprimante, buses, profil, plaque et "
                   "filaments. Un jeu par imprimante.",
        "saved_desc": "Ils restent les mêmes tant que tu ne les remplaces pas.",
        "current_desc": "Ceux affichés maintenant dans Orca : ils changent avec Orca.",
        "out_h": "Fichiers convertis",
        "dlg_foot": "Tes choix sont gardés pour la prochaine fois.",
        "close": "Fermer",
        # --- panneau de Preparer
        "pn_rest2": "Glisse un 3MF sur moi, ou ouvre-le dans Orca : je te dis s'il faut le convertir.",
        "pn_rest2b": "Glisse un 3MF sur moi : je le prépare pour ta {0}.",
        "pn_zone": "Dépose un 3MF ici",
        "pn_drag": "Lâche-le !",
        "pn_drag2": "Je le prends ici, pas besoin d'aller dans l'onglet.",
        "pn_zone_drag": "Lâche ton 3MF",
        "pn_offer": "Miam !",
        "pn_offer2": "Ce 3MF n'est pas réglé pour ta {0}.",
        "pn_eat": "Le manger",
        "pn_later": "Pas maintenant",
        "pn_offer_hint": "Tu pourras changer les profils et ajouter des couleurs avant de convertir.",
        "pn_chew": "Je mâche…",
        "pn_an_hint": "Clique une pastille pour changer la couleur. Tout se règle aussi dans l'onglet Munch-3MF.",
        "pn_pads_edit": "Choisir le filament de ces cases",
        "pn_pads": "cases libres",
        "pn_keep_1": "ta bobine",
        "pn_keep_n": "tes bobines",
        "pn_conv": "Je prépare ton projet…",
        "pn_done": "C'est prêt !",
        "pn_done_hint": "Puis {0} (Ctrl+O), colle le chemin et valide.",
        "pn_menu": "Fichier › Ouvrir un projet",
        "pn_err": "Pouah !",
        "pn_ok": "OK",
        "pn_h": "Quand Orca ouvre un 3MF pas réglé pour ton imprimante",
        "pn_mode_panel": "la U1 apparaît à côté du plateau (Préparer et Aperçu)",
        "pn_mode_notif": "une notification seulement",
        "pn_mode_off": "rien",
        "pn_show": "Mettre la U1 dans Préparer",
        "pn_shown": "Elle t'attend dans Préparer et Aperçu.",
        "pn_mode_label": "Quand un 3MF n'est pas réglé :",
        "pn_opt_panel": "je viens ici",
        "pn_opt_notif": "une notification",
        "pn_opt_off": "rien",
        "pn_bye": "D'accord, je me cache.",
        "pn_bye2": "Pour me remettre : onglet Munch-3MF, Réglages.",
        # --- messages du plugin
        "when_saved": "mémorisés le {0:02d}/{1:02d} à {3:02d}:{4:02d}",
        "cap_saved": "Réglages de ta {0} mémorisés.",
        "cap_current": "Réglages actuels mémorisés pour la conversion.",
        "out_saved": "Dossier enregistré.",
        "err_out_dir": "Dossier introuvable : {0}",
        "dest_in": "dans {0}",
        "downloads": "Téléchargements",
        "out_plate1": "{0} - {2} - plaque {1}.3mf",
        "out_plateN": "{0} - {2} - plaques {1}.3mf",
        "unknown_app": "logiciel inconnu",
        "another_slicer": "un autre logiciel",
        "unknown": "inconnu",
        "unnamed": "sans nom",
        "mix": "mélange {0}+{1}",
        "p_analysing": "Analyse de {0}…",
        "p_converting": "Conversion en cours…",
        "p_file": "Fichier {0} sur {1}…",
        "w_cfg_unreadable": "Les réglages du projet d'origine sont illisibles : ils sont ignorés.",
        "w_obj_unreadable": "Les réglages des objets sont illisibles : couleurs des objets ignorées.",
        "w_mixed_orca": "Le projet utilise des couleurs mélangées (filaments mixtes d'Orca) : chacune devient une "
                        "couleur pleine, avec son propre filament.",
        "w_mixed_fs": "Le projet utilise des couleurs mélangées (Full Spectrum de Snapmaker Orca) : chacune devient "
                      "une couleur pleine, avec son propre filament.",
        "w_paint": "Une partie de la peinture est illisible : elle est gardée telle quelle.",
        "w_paint_max": "Plus de {0} couleurs : Orca ne sait peindre que les {0} premiers filaments.",
        "w_plate": "Plaque {0} « {1} » : {2}.",
        "w_too_big": "trop grande pour ton plateau ({0:.0f} x {1:.0f} mm)",
        "w_material": "Filament {0} ({1}) : le modèle veut du {2}, le profil choisi « {3} » est du {4}. "
                      "Change-le dans Orca si besoin.",
        "err_not_3mf": "ce fichier n'est pas un 3MF (archive illisible)",
        "err_no_model": "ce 3MF ne contient pas de modèle 3D",
        "err_ref_unreadable": "projet de référence illisible ({0})",
        "err_ref_not_orca": "le projet de référence doit venir d'OrcaSlicer (trouvé : {0})",
        "err_sliced": "c'est un fichier déjà tranché (.gcode.3mf) : il ne contient pas le modèle. Télécharge le "
                      "projet 3MF d'origine.",
        "err_no_part": "aucune pièce dans ce 3MF",
        "err_profile": "profil {0} inconnu : refais l'analyse",
        "err_no_slot": "filament {0} sans case : refais l'analyse",
        "err_too_many_extra": "trop de couleurs en plus : {0} filaments au plus par fichier",
        "err_gone": "plus de 3MF ouvert : rouvre-le dans Orca, ou glisse-le sur moi",
        "err_panel": "cet OrcaSlicer ne sait pas afficher le panneau (il faut la version 2.5.1 ou plus)",
        "err_plates_missing": "plaque(s) {0} oubliée(s) dans le plan",
        "err_not_found": "fichier introuvable : {0}",
        "err_lost": "analyse perdue : relance l'analyse du fichier",
        "err_nothing": "rien à écrire : relance la conversion",
        "err_denied": "Accès refusé par Orca : {0}",
        "err_generic": "Erreur : {0}",
        "err_in_file": "{0} : {1}",
        "err_analyse": "Analyse impossible de {0} : {1}",
        "err_convert": "Conversion impossible : {0}",
        "err_storage": "dossier de stockage du plugin indisponible",
        "n_foreign": "« {0} » vient de {1}{2} : couleurs et réglages pas adaptés à ta {3}.",
        "n_link": "Préparer la conversion dans l'onglet Munch-3MF",
        "n_ready": "Conversion de « {0} » prête : ouvre l'onglet Munch-3MF.",
        "n_error": "Munch-3MF : {0}",
        # --- noms de couleurs
        "col_black": "noir",
        "col_white": "blanc",
        "col_lightgrey": "gris clair",
        "col_grey": "gris",
        "col_darkgrey": "gris foncé",
        "col_brown": "marron",
        "col_beige": "beige",
        "col_red": "rouge",
        "col_orange": "orange",
        "col_yellow": "jaune",
        "col_green": "vert",
        "col_turquoise": "turquoise",
        "col_blue": "bleu",
        "col_purple": "violet",
        "col_pink": "rose",
        "col_lightpink": "rose clair",
        # 0.6.0
        "grp_system": "Préréglages système",
        "w_system": "Aucun de tes profils n'est du {0} : je propose « {1} », un profil d'Orca pour ton "
                    "imprimante. Vérifie-le avant d'imprimer.",
        "w_no_profile": "Aucun profil {0} pour ton imprimante, ni chez toi ni dans Orca : choisis-en un "
                        "proche et vérifie les températures.",
        "err_system_gone": "profil d'Orca « {0} » introuvable : refais l'analyse",
        "mem_used": "ton choix de la dernière fois",
        "mem_text": "Quand tu changes le profil d'une couleur, il est repris la fois suivante pour la même "
                    "couleur et la même matière.",
        "mem_count": "Couleurs retenues : {0}.",
        "mem_forget": "Oublier mes choix de profils",
        "mem_forgot": "C'est oublié.",
        "sup_keep": "Garder les supports de l'auteur",
        "sup_hint": "Sinon, les supports de tes réglages.",
        "sup_tree": "supports arborescents",
        "sup_normal": "supports normaux",
        "sup_objects": "supports sur certains objets",
        "sup_fil": "support en {1} {0}",
        "sup_iface": "interface en {1} {0}",
        "err_prusa_sla": "projet PrusaSlicer pour une imprimante résine (SLA) : rien à convertir pour une "
                         "imprimante à filament",
        "w_prusa_keys": "Réglages par objet de PrusaSlicer non repris : {0}.",
        # 0.7.0
        "need_tpl": "Il me faut tes réglages : choisis ton imprimante et tes profils dans Orca, puis clique "
                    "« Mémoriser les réglages actuels d'Orca ».",
        "err_not_fff": "le projet ouvert n'a pas d'imprimante à filament (FFF)",
        "badge_ok0": "déjà réglé pour Orca",
        "pn_rest2c": "Glisse un 3MF sur moi : je le prépare pour ton imprimante.",
        "pn_offer2g": "Ce 3MF n'est pas réglé pour ton imprimante.",
        "n_foreign0": "« {0} » vient de {1}{2} : couleurs et réglages pas adaptés à ton imprimante.",
        "pads_box_one": "La case {0} est un emplacement de ta boîte que le modèle n'utilise pas : sa bobine "
                        "reste en place, couleur et profil au choix.",
        "pads_box_many": "Les cases {0} et {1} sont des emplacements de ta boîte que le modèle n'utilise pas "
                         ": leurs bobines restent en place, couleur et profil au choix.",
        "need_heads": "{0} filaments pour {1} têtes : ta {2} ne peut en charger que {1} à la fois.",
        "need_box": "{0} couleurs pour {1} emplacements : ta {2} a besoin de plus de bobines chargées (une "
                    "boîte de plus).",
        "need_one": "{0} couleurs pour une seule bobine : coche « Tout en une couleur », ou change de bobine "
                    "pendant l'impression.",
        "need_split": "Coche « Un fichier par plaque » : chaque fichier n'a que les couleurs de sa plaque.",
        "one_color": "Tout en une couleur",
        "one_color_hint": "Ton imprimante n'a qu'une bobine : toutes les pièces et la peinture passent sur "
                          "ton filament.",
        "all_colors": "toutes les couleurs ({0})",
        "all_colors_sub": "sur ta bobine",
        "nozzle_card": "Buse",
        "nozzle_left": "Buse gauche",
        "nozzle_right": "Buse droite",
        "nozzle_n": "Buse {0}",
        "nozzles_more": "buses {0} à {1}",
        "heads_more": "têtes {0} à {1}",
        "via_more": "au-delà des têtes",
        "kind_tools": "{0} têtes",
        "kind_box": "1 buse, {0} filaments",
        "kind_multi": "{0} buses, {1} filaments",
        "kind_single": "1 buse, 1 filament",
        "n_filament1": "1 filament",
        "rig_sub_box": "Tes filaments, dans l'ordre de tes réglages (celui de ta boîte), et la buse qui les reçoit.",
        "rig_sub_multi": "Tes filaments, dans l'ordre de tes réglages, et tes {0} buses.",
        "pick_printer": "Pour",
        "forget_printer": "Retirer",
        "forget_printer_tt": "Oublier les réglages mémorisés de cette imprimante",
        "printers_hint": "Une autre imprimante ? Choisis-la dans Orca avec tes profils, puis mémorise ses "
                         "réglages : tu passeras de l'une à l'autre ici et dans l'onglet.",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "Modifier",
        "edit_tt": "Changer ces réglages ici, sans repasser par Orca",
        "edit_hint": "Ce que tu changes ici sert à la conversion. Orca n'est pas touché.",
        "edit_loading": "Je lis tes profils dans Orca…",
        "edit_save": "Enregistrer",
        "edit_color": "Couleur de la bobine",
        "edit_bed": "Plaque",
        "cap_edited": "Réglages de ta {0} modifiés.",
        "when_edited": "modifiés le {0:02d}/{1:02d} à {3:02d}:{4:02d}",
        "err_edit_stale": "tes réglages ont changé entre-temps : clique à nouveau sur « Modifier »",
        "err_edit_gone": "le profil « {0} » n'est plus dans Orca",
    },
    "en": {
        "lang_name": "English",
        "lang_auto": "Auto (Orca's language)",
        "lang_title": "Tab language",
        # --- tab
        "sub": "any 3MF → your printer",
        "lead": "MakerWorld / Bambu Studio, Printables / PrusaSlicer, Snapmaker Orca, other Orca forks: "
                "exactly the model's colors (one filament per color), the painting and the plates, with "
                "<b>your</b> settings.",
        "h_analysis": "Analysis",
        "h_result": "Files ready",
        "h_tpl": "Your settings for the conversion",
        "h_src": "The 3MF to eat",
        "capture": "Save Orca's current settings",
        "recent_title": "Latest 3MFs in your Downloads",
        "refresh": "Refresh",
        "searching": "Searching…",
        "path_ph": "Or paste the path of a 3MF (right-click the file › Copy as path)",
        "analyse": "Analyze",
        "browse": "Browse…",
        "drop_hint": "Drop a 3MF on the U1: it's hungry.",
        "drop": "Yum! Drop it…",
        "u1_click": "or click it to pick a file",
        "u1_title": "Drop a 3MF here, or click to pick one",
        "u1_chomp": "Crunch!",
        "u1_chew": "Chewing…",
        "u1_burp": "Burp! {0}",
        "u1_spit": "Yuck! That's not a 3MF.",
        "u1_sick": "Yuck! That one won't go down.",
        "tpl_saved": "Saved settings",
        "tpl_current": "Orca's current settings",
        "badge_foreign": "from the open project",
        "tpl_hint": "Select your printer and your usual settings in Orca (nozzles, process, plate, "
                    "filaments), then click “Save”: they will be used for every conversion.",
        "nozzles": "nozzles",
        "except": "except",
        "hf": "High flow",
        "std": "Standard",
        "bed_tpei": "Textured PEI Plate",
        "bed_cool": "Cool Plate",
        "bed_eng": "Engineering Plate",
        "bed_hot": "High Temp Plate",
        "bed_tack": "SuperTack Plate",
        "bed_tcool": "Textured Cool Plate",
        "badge_unreadable": "unreadable",
        "badge_sliced": "already sliced",
        "badge_todo": "to convert",
        "badge_ok": "already for your {0}",
        "color1": "color",
        "colorN": "colors",
        "color2": "colors",
        "mb": "MB",
        "kb": "KB",
        "ago_now": "just now",
        "ago_min": "{0} min ago",
        "ago_h": "{0} h ago",
        "ago_d": "{0} d ago",
        "opened_in_orca": "open in Orca",
        "no_3mf": "No 3MF in {0}.",
        "analysing": "Analyzing…",
        "by": "by",
        "nozzle": "nozzle",
        "bed": "bed",
        "plate1": "plate",
        "plateN": "plates",
        "plate2": "plates",
        "one_per_plate": "One file per plate",
        "file_n": "File {0}: ",
        "n_filaments": "{0} filaments",
        "th_color": "Model color",
        "th_profile": "Filament profile",
        "pad_name": "free slot",
        "pad_sub": "no model color",
        "extra_name": "extra color",
        "extra_sub": "not used by the model",
        "extras_note": "Extra colors are not used by any part: they will be in the project, ready to paint or to recolor a part in Orca.",
        "add_color": "+ Add a color",
        "grp_merge": "Merge with",
        "merge_split": "split",
        "merge_offer": "Colors {0} and {1} are the same (same color, same material).",
        "merge_do": "Merge them",
        "merge_btn": "Merge",
        "merge_btn_t": "Put this color on another color's filament",
        "pv_model": "Model colors",
        "pv_mine": "Your colors",
        "pv_zoom": "View larger",
        "pv_note": "Preview made from the model's thumbnail: close to the real print, not exact.",
        "pv_note2": "Preview drawn by Munch-3MF from the model's parts: right colors, simplified rendering.",
        "pal_custom": "Custom…",
        "mix_btn": "Mix",
        "mix_btn_t": "Make this color by mixing your filaments (alternating layers)",
        "mix_title": "Mix for “{0}”",
        "mix_target": "Model color",
        "mix_want": "Wanted color",
        "mix_effect": "Result",
        "mix_fils": "Mixed filaments",
        "mix_add": "+ Add a filament",
        "mix_rm": "Remove this filament",
        "mix_ratio": "Ratio",
        "mix_grad": "Gradient from bottom to top",
        "mix_grad_s": "gradient",
        "mix_dir": "Direction",
        "mix_curve": "Curve: click to add a point, drag it, right-click to remove it.",
        "mix_line": "Straight line",
        "mix_per_part": "One gradient per part",
        "mix_recos": "Suggested mixes (closest to the model color first)",
        "mix_same": "Not the same material ({0}): pick filaments of the same material.",
        "mix_note": "The color comes from alternating layers: it shows mostly on the sides.",
        "mix_purge": "Your printer has a single nozzle: every filament change purges, and a mix changes filament on every layer.",
        "mix_ok": "Mix",
        "mix_of": "mix of {0}",
        "mix_edit": "edit",
        "mix_undo": "undo",
        "mix_prof": "profile of filament {0}",
        "mix_used": "used in mix {0}",
        "mix_bad": "Mix to redo: one of its filaments changed.",
        "err_mix": "filament {0}, mix: {1}",
        "remove_color": "Remove this color",
        "max_colors": "{0} filaments at most",
        "color_reset_prof": "back to the profile's color",
        "warn_material": "the model wants {0}, this profile is {1}",
        "mixed": "mixed color",
        "same_n": "{0} identical filaments",
        "pads_one": "Orca keeps at least one slot per head: slot {0} is not used by the model, its color and "
                    "profile are up to you.",
        "pads_many": "Orca keeps at least one slot per head: slots {0} and {1} are not used by the model, "
                     "their colors and profiles are up to you.",
        "to_know": "Good to know",
        "convert": "Convert",
        "convert_n": "Convert into {0} files",
        "created_1": "The file is created {0}. One filament per model color, with the chosen profile.",
        "created_n": "The files are created {0}. One filament per model color, with the chosen profile.",
        "converting": "Converting…",
        "copy_path": "Copy path",
        "copied": "Copied ✓",
        "open_hint": "In Orca: <b>File › Open Project</b> (Ctrl+O), paste the path and confirm. "
                     "Your settings and the colors are already in it.",
        "not_3mf": "This is not a 3MF file: {0}",
        "too_big": "File too large to be read here ({0}): put it in Downloads or paste its path.",
        "reading": "Reading {0} ({1}/{2})…",
        "err_upload": "The file did not arrive in full: drop it again.",
        "grp_slots": "In your settings",
        "grp_user": "Your presets",
        "grp_other": "For another printer",
        "pick_color": "Change this filament's color",
        "color_changed": "color changed",
        "color_reset": "back to the model's color",
        "out_title": "Converted files:",
        "out_beside": "next to the original 3MF",
        "out_downloads": "in Downloads",
        "out_folder": "in this folder",
        "out_ph": "Folder path (right-click the folder › Copy as path)",
        "out_ok": "OK",
        "support": "Like the plugin? Buy Dragg a coffee ☕",
        "copy_link": "Copy link",
        "home_sub": "Drop a file on the U1, or pick one from your Downloads.",
        "say_idle": "I'm hungry.",
        "say_idle2": "Drop a 3MF on me, or click to pick one.",
        "busy2": "A few seconds to taste everything.",
        "say_done": "That was delicious!",
        "say_done2": "Another 3MF? Drop it on me.",
        "mini2": "Here is what I found in the model.",
        "recent_sub": "Newest first.",
        "edit": "Change",
        "settings": "Settings",
        "rig_used": "They go into every converted project.",
        "rig_sub": "One column per head: its filament and its nozzle.",
        "filament_n": "filament {0}",
        "filament_more": "filaments {0} to {1}",
        "via_ace": "via multiACE",
        "k_printer": "Printer",
        "k_process": "Process",
        "h_plates": "Plates",
        "h_before": "Before converting",
        "h_map": "Colors and filaments",
        "map_sub": "Each model color becomes a filament and keeps its color, whatever the profile. One profile can be used for several colors. Click a swatch to change the color.",
        "map_busy": "The U1 is reading the plates, colors and painting.",
        "th_plates": "Plates",
        "need_ace": "{0} filaments for 4 heads: above 4, your U1 needs multiACE.",
        "need_ace2": "No multiACE? Tick “One file per plate”: each file only has the colors of its plate.",
        "all_good": "Nothing special: everything is ready to convert.",
        "one_per_hint": "{0} files, one per plate",
        "res_title": "Your project is ready",
        "res_title_n": "Your {0} projects are ready",
        "res_sub": "Your settings and the colors are inside.",
        "h_open": "Open it in Orca: 3 steps",
        "open_sub": "Orca doesn't let a plugin open a project by itself.",
        "step_copy": "Copy the project's path",
        "step_open": "In Orca: File › Open Project",
        "step_paste": "Paste the path and confirm",
        "key_enter": "Enter",
        "orig_kept": "Your original file is not changed.",
        "back": "Back to the colors",
        "again": "Convert another 3MF",
        "cancel": "Cancel",
        "dlg_sub": "These settings go into every converted project: printer, nozzles, process, plate and "
                   "filaments. One set per printer.",
        "saved_desc": "They stay the same until you replace them.",
        "current_desc": "The ones shown in Orca right now: they change with Orca.",
        "out_h": "Converted files",
        "dlg_foot": "Your choices are kept for next time.",
        "close": "Close",
        # --- Prepare panel
        "pn_rest2": "Drop a 3MF on me, or open it in Orca: I'll tell you if it needs converting.",
        "pn_rest2b": "Drop a 3MF on me: I'll get it ready for your {0}.",
        "pn_zone": "Drop a 3MF here",
        "pn_drag": "Drop it!",
        "pn_drag2": "I'll take it right here, no need for the tab.",
        "pn_zone_drag": "Let go of your 3MF",
        "pn_offer": "Yum!",
        "pn_offer2": "This 3MF isn't set up for your {0}.",
        "pn_eat": "Eat it",
        "pn_later": "Not now",
        "pn_offer_hint": "You can change the profiles and add colors before converting.",
        "pn_chew": "Chewing…",
        "pn_an_hint": "Click a dot to change the color. Everything can also be set in the Munch-3MF tab.",
        "pn_pads_edit": "Choose the filament for these slots",
        "pn_pads": "free slots",
        "pn_keep_1": "your spool",
        "pn_keep_n": "your spools",
        "pn_conv": "Making your project…",
        "pn_done": "It's ready!",
        "pn_done_hint": "Then {0} (Ctrl+O), paste the path and confirm.",
        "pn_menu": "File › Open Project",
        "pn_err": "Yuck!",
        "pn_ok": "OK",
        "pn_h": "When Orca opens a 3MF not set up for your printer",
        "pn_mode_panel": "the U1 shows up beside the plate (Prepare and Preview)",
        "pn_mode_notif": "a notification only",
        "pn_mode_off": "nothing",
        "pn_show": "Put the U1 in Prepare",
        "pn_shown": "She's waiting in Prepare and Preview.",
        "pn_mode_label": "When a 3MF isn't set up:",
        "pn_opt_panel": "I show up here",
        "pn_opt_notif": "a notification",
        "pn_opt_off": "nothing",
        "pn_bye": "OK, I'll hide.",
        "pn_bye2": "To bring me back: Munch-3MF tab, Settings.",
        # --- plugin messages
        "when_saved": "saved {2:04d}-{1:02d}-{0:02d} {3:02d}:{4:02d}",
        "cap_saved": "Settings for your {0} saved.",
        "cap_current": "Current settings saved for the conversion.",
        "out_saved": "Folder saved.",
        "err_out_dir": "Folder not found: {0}",
        "dest_in": "in {0}",
        "downloads": "Downloads",
        "out_plate1": "{0} - {2} - plate {1}.3mf",
        "out_plateN": "{0} - {2} - plates {1}.3mf",
        "unknown_app": "unknown software",
        "another_slicer": "another slicer",
        "unknown": "unknown",
        "unnamed": "unnamed",
        "mix": "mix {0}+{1}",
        "p_analysing": "Analyzing {0}…",
        "p_converting": "Converting…",
        "p_file": "File {0} of {1}…",
        "w_cfg_unreadable": "The original project's settings are unreadable: they are ignored.",
        "w_obj_unreadable": "The object settings are unreadable: object colors are ignored.",
        "w_mixed_orca": "The project uses mixed colors (Orca mixed filaments): each one becomes a solid color "
                        "with its own filament.",
        "w_mixed_fs": "The project uses mixed colors (Snapmaker Orca Full Spectrum): each one becomes a solid "
                      "color with its own filament.",
        "w_paint": "Part of the painting is unreadable: it is kept as is.",
        "w_paint_max": "More than {0} colors: Orca can only paint with the first {0} filaments.",
        "w_plate": "Plate {0} “{1}”: {2}.",
        "w_too_big": "too large for your bed ({0:.0f} x {1:.0f} mm)",
        "w_material": "Filament {0} ({1}): the model wants {2}, the chosen profile “{3}” is {4}. "
                      "Change it in Orca if needed.",
        "err_not_3mf": "this file is not a 3MF (unreadable archive)",
        "err_no_model": "this 3MF contains no 3D model",
        "err_ref_unreadable": "unreadable reference project ({0})",
        "err_ref_not_orca": "the reference project must come from OrcaSlicer (found: {0})",
        "err_sliced": "this is an already sliced file (.gcode.3mf): it does not contain the model. Download the "
                      "original 3MF project.",
        "err_no_part": "no part in this 3MF",
        "err_profile": "unknown profile {0}: analyze the file again",
        "err_no_slot": "filament {0} has no slot: analyze the file again",
        "err_too_many_extra": "too many extra colors: {0} filaments at most per file",
        "err_gone": "no 3MF open any more: open it again in Orca, or drop it on me",
        "err_panel": "this OrcaSlicer can't show the panel (version 2.5.1 or later needed)",
        "err_plates_missing": "plate(s) {0} left out of the plan",
        "err_not_found": "file not found: {0}",
        "err_lost": "analysis lost: analyze the file again",
        "err_nothing": "nothing to write: run the conversion again",
        "err_denied": "Access denied by Orca: {0}",
        "err_generic": "Error: {0}",
        "err_in_file": "{0}: {1}",
        "err_analyse": "Could not analyze {0}: {1}",
        "err_convert": "Conversion failed: {0}",
        "err_storage": "plugin storage folder unavailable",
        "n_foreign": "“{0}” comes from {1}{2}: colors and settings are not set up for your {3}.",
        "n_link": "Prepare the conversion in the Munch-3MF tab",
        "n_ready": "Conversion of “{0}” is ready: open the Munch-3MF tab.",
        "n_error": "Munch-3MF: {0}",
        # --- color names
        "col_black": "black",
        "col_white": "white",
        "col_lightgrey": "light gray",
        "col_grey": "gray",
        "col_darkgrey": "dark gray",
        "col_brown": "brown",
        "col_beige": "beige",
        "col_red": "red",
        "col_orange": "orange",
        "col_yellow": "yellow",
        "col_green": "green",
        "col_turquoise": "turquoise",
        "col_blue": "blue",
        "col_purple": "purple",
        "col_pink": "pink",
        "col_lightpink": "light pink",
        # 0.6.0
        "grp_system": "System presets",
        "w_system": "None of your profiles is {0}: I suggest “{1}”, an Orca profile for your printer. Check "
                    "it before printing.",
        "w_no_profile": "No {0} profile for your printer, neither yours nor in Orca: pick a close one and "
                        "check the temperatures.",
        "err_system_gone": "Orca profile “{0}” not found: analyze the file again",
        "mem_used": "your choice from last time",
        "mem_text": "When you change a color's profile, it is picked again next time for the same color and material.",
        "mem_count": "Colors remembered: {0}.",
        "mem_forget": "Forget my profile choices",
        "mem_forgot": "Forgotten.",
        "sup_keep": "Keep the author's supports",
        "sup_hint": "Otherwise, your settings' supports.",
        "sup_tree": "tree supports",
        "sup_normal": "normal supports",
        "sup_objects": "supports on some objects",
        "sup_fil": "{0} {1} support",
        "sup_iface": "{0} {1} interface",
        "err_prusa_sla": "PrusaSlicer project for a resin (SLA) printer: nothing to convert for a filament printer",
        "w_prusa_keys": "PrusaSlicer per-object settings not carried over: {0}.",
        # 0.7.0
        "need_tpl": "I need your settings: select your printer and your profiles in Orca, then click “Save "
                    "Orca's current settings”.",
        "err_not_fff": "the open project has no filament (FFF) printer",
        "badge_ok0": "already set up for Orca",
        "pn_rest2c": "Drop a 3MF on me: I'll get it ready for your printer.",
        "pn_offer2g": "This 3MF isn't set up for your printer.",
        "n_foreign0": "“{0}” comes from {1}{2}: colors and settings are not set up for your printer.",
        "pads_box_one": "Slot {0} is a slot of your box that the model doesn't use: its spool stays loaded, "
                        "color and profile up to you.",
        "pads_box_many": "Slots {0} and {1} are slots of your box that the model doesn't use: their spools "
                         "stay loaded, colors and profiles up to you.",
        "need_heads": "{0} filaments for {1} heads: your {2} can only hold {1} at a time.",
        "need_box": "{0} colors for {1} slots: your {2} needs more spools loaded (one more box).",
        "need_one": "{0} colors for a single spool: tick “All in one color”, or swap spools during the print.",
        "need_split": "Tick “One file per plate”: each file only has the colors of its plate.",
        "one_color": "All in one color",
        "one_color_hint": "Your printer has a single spool: every part and the painting go on your filament.",
        "all_colors": "all colors ({0})",
        "all_colors_sub": "on your spool",
        "nozzle_card": "Nozzle",
        "nozzle_left": "Left nozzle",
        "nozzle_right": "Right nozzle",
        "nozzle_n": "Nozzle {0}",
        "nozzles_more": "nozzles {0} to {1}",
        "heads_more": "heads {0} to {1}",
        "via_more": "beyond the heads",
        "kind_tools": "{0} heads",
        "kind_box": "1 nozzle, {0} filaments",
        "kind_multi": "{0} nozzles, {1} filaments",
        "kind_single": "1 nozzle, 1 filament",
        "n_filament1": "1 filament",
        "rig_sub_box": "Your filaments, in the order of your settings (your box's order), and the nozzle they feed.",
        "rig_sub_multi": "Your filaments, in the order of your settings, and your {0} nozzles.",
        "pick_printer": "For",
        "forget_printer": "Remove",
        "forget_printer_tt": "Forget the saved settings of this printer",
        "printers_hint": "Another printer? Select it in Orca with your profiles, then save its settings: "
                         "you'll switch between them here and in the tab.",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "Edit",
        "edit_tt": "Change these settings here, without going back to Orca",
        "edit_hint": "What you change here is used for the conversion. Orca itself is not touched.",
        "edit_loading": "Reading your profiles in Orca…",
        "edit_save": "Save",
        "edit_color": "Spool color",
        "edit_bed": "Plate",
        "cap_edited": "Settings for your {0} updated.",
        "when_edited": "edited {2:04d}-{1:02d}-{0:02d} {3:02d}:{4:02d}",
        "err_edit_stale": "your settings changed in the meantime: click “Edit” again",
        "err_edit_gone": "the profile “{0}” is no longer in Orca",
    },
    "de": {
        "lang_name": "Deutsch",
        "lang_auto": "Auto (Sprache von Orca)",
        "lang_title": "Sprache des Tabs",
        "sub": "jedes 3MF → dein Drucker",
        "lead": "MakerWorld / Bambu Studio, Printables / PrusaSlicer, Snapmaker Orca, andere Orca-Varianten: "
                "genau die Farben des Modells (ein Filament pro Farbe), die Bemalung und die Platten, mit "
                "<b>deinen</b> Einstellungen.",
        "h_analysis": "Analyse",
        "h_result": "Dateien bereit",
        "h_tpl": "Deine Einstellungen für die Umwandlung",
        "h_src": "Das 3MF zum Fressen",
        "capture": "Aktuelle Einstellungen von Orca speichern",
        "recent_title": "Neueste 3MFs in deinen Downloads",
        "refresh": "Aktualisieren",
        "searching": "Suche…",
        "path_ph": "Oder füge den Pfad eines 3MF ein (Rechtsklick auf die Datei › Als Pfad kopieren)",
        "analyse": "Analysieren",
        "browse": "Durchsuchen…",
        "drop_hint": "Lass ein 3MF auf die U1 fallen: Sie hat Hunger.",
        "drop": "Mmmh! Lass es fallen…",
        "u1_click": "oder klick sie an, um eine Datei zu wählen",
        "u1_title": "Lass hier ein 3MF fallen oder klick, um eins zu wählen",
        "u1_chomp": "Knusper!",
        "u1_chew": "Kaue…",
        "u1_burp": "Rülps! {0}",
        "u1_spit": "Igitt! Das ist kein 3MF.",
        "u1_sick": "Igitt! Das bekomme ich nicht runter.",
        "tpl_saved": "Gespeicherte Einstellungen",
        "tpl_current": "Aktuelle Einstellungen von Orca",
        "badge_foreign": "aus dem offenen Projekt",
        "tpl_hint": "Wähle in Orca deinen Drucker und deine üblichen Einstellungen (Düsen, Prozess, Platte, "
                    "Filamente) und klick dann auf „Speichern“: Sie werden für jede Umwandlung verwendet.",
        "nozzles": "Düsen",
        "except": "außer",
        "hf": "High Flow",
        "std": "Standard",
        "bed_tpei": "Texturierte PEI-Platte",
        "bed_cool": "Cool-Platte",
        "bed_eng": "Engineering-Platte",
        "bed_hot": "Hochtemperatur-Platte",
        "bed_tack": "SuperTack-Platte",
        "bed_tcool": "Texturierte Cool-Platte",
        "badge_unreadable": "unlesbar",
        "badge_sliced": "bereits gesliced",
        "badge_todo": "umzuwandeln",
        "badge_ok": "schon für deine {0}",
        "color1": "Farbe",
        "colorN": "Farben",
        "color2": "Farben",
        "mb": "MB",
        "kb": "KB",
        "ago_now": "gerade eben",
        "ago_min": "vor {0} Min.",
        "ago_h": "vor {0} Std.",
        "ago_d": "vor {0} Tag(en)",
        "opened_in_orca": "in Orca geöffnet",
        "no_3mf": "Kein 3MF in {0}.",
        "analysing": "Analysiere…",
        "by": "von",
        "nozzle": "Düse",
        "bed": "Druckbett",
        "plate1": "Platte",
        "plateN": "Platten",
        "plate2": "Platten",
        "one_per_plate": "Eine Datei pro Platte",
        "file_n": "Datei {0}: ",
        "n_filaments": "{0} Filamente",
        "th_color": "Farbe im Modell",
        "th_profile": "Filamentprofil",
        "pad_name": "freier Slot",
        "pad_sub": "keine Farbe des Modells",
        "extra_name": "zusätzliche Farbe",
        "extra_sub": "vom Modell nicht verwendet",
        "extras_note": "Zusätzliche Farben werden von keinem Teil verwendet: Sie sind im Projekt, bereit zum "
                       "Bemalen oder um ein Teil in Orca umzufärben.",
        "add_color": "+ Farbe hinzufügen",
        "grp_merge": "Zusammenführen mit",
        "merge_split": "trennen",
        "merge_offer": "Die Farben {0} und {1} sind gleich (gleiche Farbe, gleiches Material).",
        "merge_do": "Zusammenführen",
        "merge_btn": "Zusammenführen",
        "merge_btn_t": "Diese Farbe auf das Filament einer anderen Farbe legen",
        "pv_model": "Farben des Modells",
        "pv_mine": "Deine Farben",
        "pv_zoom": "Größer anzeigen",
        "pv_note": "Vorschau aus dem Vorschaubild des Modells: nah am echten Druck, nicht exakt.",
        "pv_note2": "Vorschau von Munch-3MF aus den Teilen des Modells gezeichnet: richtige Farben, vereinfachte Darstellung.",
        "pal_custom": "Eigene Farbe…",
        "mix_btn": "Mischen",
        "mix_btn_t": "Diese Farbe aus deinen Filamenten mischen (abwechselnde Schichten)",
        "mix_title": "Mischung für „{0}“",
        "mix_target": "Farbe des Modells",
        "mix_want": "Gewünschte Farbe",
        "mix_effect": "Ergebnis",
        "mix_fils": "Gemischte Filamente",
        "mix_add": "+ Filament hinzufügen",
        "mix_rm": "Dieses Filament entfernen",
        "mix_ratio": "Anteile",
        "mix_grad": "Verlauf von unten nach oben",
        "mix_grad_s": "Verlauf",
        "mix_dir": "Richtung",
        "mix_curve": "Kurve: Klicken fügt einen Punkt hinzu, Ziehen verschiebt ihn, Rechtsklick entfernt ihn.",
        "mix_line": "Gerade Linie",
        "mix_per_part": "Ein Verlauf pro Teil",
        "mix_recos": "Empfohlene Mischungen (die der Modellfarbe nächste zuerst)",
        "mix_same": "Nicht dasselbe Material ({0}): Wähle Filamente aus demselben Material.",
        "mix_note": "Die Farbe entsteht durch abwechselnde Schichten: Sie ist vor allem an den Seiten zu sehen.",
        "mix_purge": "Dein Drucker hat nur eine Düse: Jeder Filamentwechsel spült, und eine Mischung wechselt in jeder Schicht.",
        "mix_ok": "Mischen",
        "mix_of": "Mischung aus {0}",
        "mix_edit": "ändern",
        "mix_undo": "rückgängig",
        "mix_prof": "Profil von Filament {0}",
        "mix_used": "für Mischung {0}",
        "mix_bad": "Mischung neu machen: Eines ihrer Filamente hat sich geändert.",
        "err_mix": "Filament {0}, Mischung: {1}",
        "remove_color": "Diese Farbe entfernen",
        "max_colors": "höchstens {0} Filamente",
        "color_reset_prof": "zurück zur Farbe des Profils",
        "warn_material": "das Modell will {0}, dieses Profil ist {1}",
        "mixed": "Mischfarbe",
        "same_n": "{0} gleiche Filamente",
        "pads_one": "Orca behält mindestens einen Slot pro Kopf: Slot {0} wird vom Modell nicht verwendet, "
                    "Farbe und Profil kannst du frei wählen.",
        "pads_many": "Orca behält mindestens einen Slot pro Kopf: Die Slots {0} und {1} werden vom Modell "
                     "nicht verwendet, Farben und Profile kannst du frei wählen.",
        "to_know": "Gut zu wissen",
        "convert": "Umwandeln",
        "convert_n": "In {0} Dateien umwandeln",
        "created_1": "Die Datei wird {0} erstellt. Ein Filament pro Farbe des Modells, mit dem gewählten Profil.",
        "created_n": "Die Dateien werden {0} erstellt. Ein Filament pro Farbe des Modells, mit dem gewählten Profil.",
        "converting": "Umwandlung…",
        "copy_path": "Pfad kopieren",
        "copied": "Kopiert ✓",
        "open_hint": "In Orca: <b>Datei › Projekt öffnen</b> (Strg+O), Pfad einfügen und bestätigen. Deine "
                     "Einstellungen und die Farben sind schon drin.",
        "not_3mf": "Das ist keine 3MF-Datei: {0}",
        "too_big": "Datei zu groß, um hier gelesen zu werden ({0}): Leg sie in Downloads oder füge ihren Pfad ein.",
        "reading": "Lese {0} ({1}/{2})…",
        "err_upload": "Die Datei ist nicht vollständig angekommen: Lass sie noch einmal fallen.",
        "grp_slots": "In deinen Einstellungen",
        "grp_user": "Deine Voreinstellungen",
        "grp_other": "Für einen anderen Drucker",
        "pick_color": "Farbe dieses Filaments ändern",
        "color_changed": "Farbe geändert",
        "color_reset": "zurück zur Farbe des Modells",
        "out_title": "Umgewandelte Dateien:",
        "out_beside": "neben dem Original-3MF",
        "out_downloads": "in Downloads",
        "out_folder": "in diesem Ordner",
        "out_ph": "Ordnerpfad (Rechtsklick auf den Ordner › Als Pfad kopieren)",
        "out_ok": "OK",
        "support": "Gefällt dir das Plugin? Spendier Dragg einen Kaffee ☕",
        "copy_link": "Link kopieren",
        "home_sub": "Lass eine Datei auf die U1 fallen oder wähle eine aus deinen Downloads.",
        "say_idle": "Ich hab Hunger.",
        "say_idle2": "Lass ein 3MF auf mich fallen oder klick, um eins zu wählen.",
        "busy2": "Ein paar Sekunden, um alles zu kosten.",
        "say_done": "Das war lecker!",
        "say_done2": "Noch ein 3MF? Lass es auf mich fallen.",
        "mini2": "Das habe ich im Modell gefunden.",
        "recent_sub": "Neueste zuerst.",
        "edit": "Ändern",
        "settings": "Einstellungen",
        "rig_used": "Sie kommen in jedes umgewandelte Projekt.",
        "rig_sub": "Eine Spalte pro Kopf: sein Filament und seine Düse.",
        "filament_n": "Filament {0}",
        "filament_more": "Filamente {0} bis {1}",
        "via_ace": "via multiACE",
        "k_printer": "Drucker",
        "k_process": "Prozess",
        "h_plates": "Platten",
        "h_before": "Vor dem Umwandeln",
        "h_map": "Farben und Filamente",
        "map_sub": "Jede Farbe des Modells wird ein Filament und behält ihre Farbe, egal welches Profil. Ein "
                   "Profil kann für mehrere Farben dienen. Klick auf einen Farbpunkt, um die Farbe zu ändern.",
        "map_busy": "Die U1 liest die Platten, die Farben und die Bemalung.",
        "th_plates": "Platten",
        "need_ace": "{0} Filamente für 4 Köpfe: Über 4 braucht deine U1 multiACE.",
        "need_ace2": "Kein multiACE? Hak „Eine Datei pro Platte“ an: Jede Datei hat nur die Farben ihrer Platte.",
        "all_good": "Nichts Besonderes: Alles ist bereit zum Umwandeln.",
        "one_per_hint": "{0} Dateien, eine pro Platte",
        "res_title": "Dein Projekt ist fertig",
        "res_title_n": "Deine {0} Projekte sind fertig",
        "res_sub": "Deine Einstellungen und die Farben sind drin.",
        "h_open": "In Orca öffnen: 3 Schritte",
        "open_sub": "Orca lässt ein Plugin kein Projekt selbst öffnen.",
        "step_copy": "Pfad des Projekts kopieren",
        "step_open": "In Orca: Datei › Projekt öffnen",
        "step_paste": "Pfad einfügen und bestätigen",
        "key_enter": "Eingabe",
        "orig_kept": "Deine Originaldatei bleibt unverändert.",
        "back": "Zurück zu den Farben",
        "again": "Ein weiteres 3MF umwandeln",
        "cancel": "Abbrechen",
        "dlg_sub": "Diese Einstellungen kommen in jedes umgewandelte Projekt: Drucker, Düsen, Prozess, "
                   "Platte und Filamente. Ein Satz pro Drucker.",
        "saved_desc": "Sie bleiben gleich, bis du sie ersetzt.",
        "current_desc": "Die gerade in Orca angezeigten: Sie ändern sich mit Orca.",
        "out_h": "Umgewandelte Dateien",
        "dlg_foot": "Deine Auswahl bleibt für das nächste Mal gespeichert.",
        "close": "Schließen",
        "pn_rest2": "Lass ein 3MF auf mich fallen oder öffne es in Orca: Ich sage dir, ob es umgewandelt werden muss.",
        "pn_rest2b": "Lass ein 3MF auf mich fallen: Ich mache es für deine {0} bereit.",
        "pn_zone": "3MF hier ablegen",
        "pn_drag": "Lass los!",
        "pn_drag2": "Ich nehme es direkt hier, ganz ohne den Tab.",
        "pn_zone_drag": "Lass dein 3MF los",
        "pn_offer": "Mmmh!",
        "pn_offer2": "Dieses 3MF ist nicht für deine {0} eingerichtet.",
        "pn_eat": "Fressen",
        "pn_later": "Nicht jetzt",
        "pn_offer_hint": "Du kannst die Profile ändern und Farben hinzufügen, bevor du umwandelst.",
        "pn_chew": "Kaue…",
        "pn_an_hint": "Klick auf einen Punkt, um die Farbe zu ändern. Alles lässt sich auch im Tab Munch-3MF "
                      "einstellen.",
        "pn_pads_edit": "Filament für diese Slots wählen",
        "pn_pads": "freie Slots",
        "pn_keep_1": "deine Spule",
        "pn_keep_n": "deine Spulen",
        "pn_conv": "Ich mache dein Projekt…",
        "pn_done": "Fertig!",
        "pn_done_hint": "Dann {0} (Strg+O), Pfad einfügen und bestätigen.",
        "pn_menu": "Datei › Projekt öffnen",
        "pn_err": "Igitt!",
        "pn_ok": "OK",
        "pn_h": "Wenn Orca ein 3MF öffnet, das nicht für deinen Drucker eingerichtet ist",
        "pn_mode_panel": "erscheint die U1 neben der Platte (Vorbereiten und Vorschau)",
        "pn_mode_notif": "nur eine Benachrichtigung",
        "pn_mode_off": "nichts",
        "pn_show": "Die U1 in Vorbereiten zeigen",
        "pn_shown": "Sie wartet in Vorbereiten und Vorschau.",
        "pn_mode_label": "Wenn ein 3MF nicht eingerichtet ist:",
        "pn_opt_panel": "ich erscheine hier",
        "pn_opt_notif": "eine Benachrichtigung",
        "pn_opt_off": "nichts",
        "pn_bye": "Okay, ich verstecke mich.",
        "pn_bye2": "Um mich zurückzuholen: Tab Munch-3MF, Einstellungen.",
        "when_saved": "gespeichert am {0:02d}.{1:02d}. um {3:02d}:{4:02d}",
        "cap_saved": "Einstellungen deiner {0} gespeichert.",
        "cap_current": "Aktuelle Einstellungen für die Umwandlung gespeichert.",
        "out_saved": "Ordner gespeichert.",
        "err_out_dir": "Ordner nicht gefunden: {0}",
        "dest_in": "in {0}",
        "downloads": "Downloads",
        "out_plate1": "{0} - {2} - Platte {1}.3mf",
        "out_plateN": "{0} - {2} - Platten {1}.3mf",
        "unknown_app": "unbekannte Software",
        "another_slicer": "anderes Programm",
        "unknown": "unbekannt",
        "unnamed": "ohne Namen",
        "mix": "Mischung {0}+{1}",
        "p_analysing": "Analysiere {0}…",
        "p_converting": "Umwandlung…",
        "p_file": "Datei {0} von {1}…",
        "w_cfg_unreadable": "Die Einstellungen des Originalprojekts sind unlesbar: Sie werden ignoriert.",
        "w_obj_unreadable": "Die Objekteinstellungen sind unlesbar: Die Farben der Objekte werden ignoriert.",
        "w_mixed_orca": "Das Projekt nutzt Mischfarben (gemischte Filamente von Orca): Jede wird eine "
                        "Vollfarbe mit eigenem Filament.",
        "w_mixed_fs": "Das Projekt nutzt Mischfarben (Snapmaker Orca Full Spectrum): Jede wird eine "
                      "Vollfarbe mit eigenem Filament.",
        "w_paint": "Ein Teil der Bemalung ist unlesbar: Er bleibt, wie er ist.",
        "w_paint_max": "Mehr als {0} Farben: Orca kann nur mit den ersten {0} Filamenten malen.",
        "w_plate": "Platte {0} „{1}“: {2}.",
        "w_too_big": "zu groß für dein Druckbett ({0:.0f} x {1:.0f} mm)",
        "w_material": "Filament {0} ({1}): Das Modell will {2}, das gewählte Profil „{3}“ ist {4}. Ändere es "
                      "bei Bedarf in Orca.",
        "err_not_3mf": "diese Datei ist kein 3MF (unlesbares Archiv)",
        "err_no_model": "dieses 3MF enthält kein 3D-Modell",
        "err_ref_unreadable": "Referenzprojekt unlesbar ({0})",
        "err_ref_not_orca": "das Referenzprojekt muss von OrcaSlicer stammen (gefunden: {0})",
        "err_sliced": "das ist eine bereits geslicte Datei (.gcode.3mf): Sie enthält das Modell nicht. Lade "
                      "das originale 3MF-Projekt herunter.",
        "err_no_part": "kein Teil in diesem 3MF",
        "err_profile": "unbekanntes Profil {0}: analysiere die Datei erneut",
        "err_no_slot": "Filament {0} hat keinen Slot: analysiere die Datei erneut",
        "err_too_many_extra": "zu viele zusätzliche Farben: höchstens {0} Filamente pro Datei",
        "err_gone": "kein 3MF mehr offen: Öffne es erneut in Orca oder lass es auf mich fallen",
        "err_panel": "dieses OrcaSlicer kann das Panel nicht anzeigen (Version 2.5.1 oder neuer nötig)",
        "err_plates_missing": "Platte(n) {0} fehlen im Plan",
        "err_not_found": "Datei nicht gefunden: {0}",
        "err_lost": "Analyse verloren: analysiere die Datei erneut",
        "err_nothing": "nichts zu schreiben: starte die Umwandlung erneut",
        "err_denied": "Zugriff von Orca verweigert: {0}",
        "err_generic": "Fehler: {0}",
        "err_in_file": "{0}: {1}",
        "err_analyse": "{0} konnte nicht analysiert werden: {1}",
        "err_convert": "Umwandlung fehlgeschlagen: {0}",
        "err_storage": "Speicherordner des Plugins nicht verfügbar",
        "n_foreign": "„{0}“ – {1}{2}: Farben und Einstellungen passen nicht zu deiner {3}.",
        "n_link": "Umwandlung im Tab Munch-3MF vorbereiten",
        "n_ready": "Die Umwandlung von „{0}“ ist bereit: Öffne den Tab Munch-3MF.",
        "n_error": "Munch-3MF: {0}",
        "col_black": "Schwarz",
        "col_white": "Weiß",
        "col_lightgrey": "Hellgrau",
        "col_grey": "Grau",
        "col_darkgrey": "Dunkelgrau",
        "col_brown": "Braun",
        "col_beige": "Beige",
        "col_red": "Rot",
        "col_orange": "Orange",
        "col_yellow": "Gelb",
        "col_green": "Grün",
        "col_turquoise": "Türkis",
        "col_blue": "Blau",
        "col_purple": "Lila",
        "col_pink": "Rosa",
        "col_lightpink": "Hellrosa",
        "grp_system": "Systemvoreinstellungen",
        "w_system": "Keines deiner Profile ist {0}: Ich schlage „{1}“ vor, ein Profil von Orca für deinen "
                    "Drucker. Prüfe es vor dem Drucken.",
        "w_no_profile": "Kein {0}-Profil für deinen Drucker, weder bei dir noch in Orca: Wähle ein ähnliches "
                        "und prüfe die Temperaturen.",
        "err_system_gone": "Profil von Orca „{0}“ nicht gefunden: analysiere die Datei erneut",
        "mem_used": "deine Wahl vom letzten Mal",
        "mem_text": "Wenn du das Profil einer Farbe änderst, wird es beim nächsten Mal für dieselbe Farbe "
                    "und dasselbe Material wieder genommen.",
        "mem_count": "Gemerkte Farben: {0}.",
        "mem_forget": "Meine Profilwahl vergessen",
        "mem_forgot": "Vergessen.",
        "sup_keep": "Stützen des Autors behalten",
        "sup_hint": "Sonst die Stützen deiner Einstellungen.",
        "sup_tree": "Baumstützen",
        "sup_normal": "normale Stützen",
        "sup_objects": "Stützen an einigen Objekten",
        "sup_fil": "Stützen in {0} ({1})",
        "sup_iface": "Schnittstelle in {0} ({1})",
        "err_prusa_sla": "PrusaSlicer-Projekt für einen Harzdrucker (SLA): nichts für einen Filamentdrucker umzuwandeln",
        "w_prusa_keys": "Objekteinstellungen von PrusaSlicer nicht übernommen: {0}.",
        # 0.7.0
        "need_tpl": "Ich brauche deine Einstellungen: Wähle in Orca deinen Drucker und deine Profile und "
                    "klick dann auf „Aktuelle Einstellungen von Orca speichern“.",
        "err_not_fff": "das offene Projekt hat keinen Filamentdrucker (FFF)",
        "badge_ok0": "schon für Orca eingerichtet",
        "pn_rest2c": "Lass ein 3MF auf mich fallen: Ich mache es für deinen Drucker bereit.",
        "pn_offer2g": "Dieses 3MF ist nicht für deinen Drucker eingerichtet.",
        "n_foreign0": "„{0}“ – {1}{2}: Farben und Einstellungen passen nicht zu deinem Drucker.",
        "pads_box_one": "Slot {0} ist ein Platz deiner Box, den das Modell nicht nutzt: Die Spule bleibt "
                        "drin, Farbe und Profil kannst du frei wählen.",
        "pads_box_many": "Die Slots {0} und {1} sind Plätze deiner Box, die das Modell nicht nutzt: Die "
                         "Spulen bleiben drin, Farben und Profile kannst du frei wählen.",
        "need_heads": "{0} Filamente für {1} Köpfe: Deine {2} kann nur {1} gleichzeitig laden.",
        "need_box": "{0} Farben für {1} Plätze: Deine {2} braucht mehr geladene Spulen (eine Box mehr).",
        "need_one": "{0} Farben für eine einzige Spule: Hak „Alles in einer Farbe“ an oder wechsle die Spule "
                    "während des Drucks.",
        "need_split": "Hak „Eine Datei pro Platte“ an: Jede Datei hat nur die Farben ihrer Platte.",
        "one_color": "Alles in einer Farbe",
        "one_color_hint": "Dein Drucker hat nur eine Spule: Alle Teile und die Bemalung kommen auf dein Filament.",
        "all_colors": "alle Farben ({0})",
        "all_colors_sub": "auf deiner Spule",
        "nozzle_card": "Düse",
        "nozzle_left": "Linke Düse",
        "nozzle_right": "Rechte Düse",
        "nozzle_n": "Düse {0}",
        "nozzles_more": "Düsen {0} bis {1}",
        "heads_more": "Köpfe {0} bis {1}",
        "via_more": "über die Köpfe hinaus",
        "kind_tools": "{0} Köpfe",
        "kind_box": "1 Düse, {0} Filamente",
        "kind_multi": "{0} Düsen, {1} Filamente",
        "kind_single": "1 Düse, 1 Filament",
        "n_filament1": "1 Filament",
        "rig_sub_box": "Deine Filamente in der Reihenfolge deiner Einstellungen (der deiner Box) und die "
                       "Düse, die sie bekommt.",
        "rig_sub_multi": "Deine Filamente in der Reihenfolge deiner Einstellungen und deine {0} Düsen.",
        "pick_printer": "Für",
        "forget_printer": "Entfernen",
        "forget_printer_tt": "Die gespeicherten Einstellungen dieses Druckers vergessen",
        "printers_hint": "Ein anderer Drucker? Wähle ihn in Orca mit deinen Profilen und speichere seine "
                         "Einstellungen: Hier und im Tab wechselst du zwischen ihnen.",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "Ändern",
        "edit_tt": "Diese Einstellungen hier ändern, ohne zurück zu Orca",
        "edit_hint": "Was du hier änderst, gilt für die Umwandlung. Orca selbst bleibt unverändert.",
        "edit_loading": "Ich lese deine Profile in Orca…",
        "edit_save": "Speichern",
        "edit_color": "Farbe der Spule",
        "edit_bed": "Platte",
        "cap_edited": "Einstellungen deiner {0} geändert.",
        "when_edited": "geändert am {0:02d}.{1:02d}. um {3:02d}:{4:02d}",
        "err_edit_stale": "deine Einstellungen haben sich inzwischen geändert: klick noch einmal auf „Ändern“",
        "err_edit_gone": "das Profil „{0}“ ist nicht mehr in Orca",
    },
    "es": {
        "lang_name": "Español",
        "lang_auto": "Auto (idioma de Orca)",
        "lang_title": "Idioma de la pestaña",
        "sub": "cualquier 3MF → tu impresora",
        "lead": "MakerWorld / Bambu Studio, Printables / PrusaSlicer, Snapmaker Orca, otras variantes de "
                "Orca: exactamente los colores del modelo (un filamento por color), la pintura y las placas, "
                "con <b>tus</b> ajustes.",
        "h_analysis": "Análisis",
        "h_result": "Archivos listos",
        "h_tpl": "Tus ajustes para la conversión",
        "h_src": "El 3MF que comer",
        "capture": "Guardar los ajustes actuales de Orca",
        "recent_title": "Últimos 3MF en tus Descargas",
        "refresh": "Actualizar",
        "searching": "Buscando…",
        "path_ph": "O pega la ruta de un 3MF (clic derecho en el archivo › Copiar como ruta de acceso)",
        "analyse": "Analizar",
        "browse": "Examinar…",
        "drop_hint": "Suelta un 3MF sobre la U1: tiene hambre.",
        "drop": "¡Ñam! Suéltalo…",
        "u1_click": "o haz clic en ella para elegir un archivo",
        "u1_title": "Suelta aquí un 3MF o haz clic para elegir uno",
        "u1_chomp": "¡Crunch!",
        "u1_chew": "Masticando…",
        "u1_burp": "¡Burp! {0}",
        "u1_spit": "¡Puaj! Eso no es un 3MF.",
        "u1_sick": "¡Puaj! Esto no hay quien se lo trague.",
        "tpl_saved": "Ajustes guardados",
        "tpl_current": "Ajustes actuales de Orca",
        "badge_foreign": "del proyecto abierto",
        "tpl_hint": "Elige tu impresora y tus ajustes habituales en Orca (boquillas, proceso, placa, "
                    "filamentos) y haz clic en “Guardar”: se usarán en cada conversión.",
        "nozzles": "boquillas",
        "except": "excepto",
        "hf": "High flow",
        "std": "Estándar",
        "bed_tpei": "placa PEI texturizada",
        "bed_cool": "placa Cool",
        "bed_eng": "placa Engineering",
        "bed_hot": "placa de alta temperatura",
        "bed_tack": "placa SuperTack",
        "bed_tcool": "placa Cool texturizada",
        "badge_unreadable": "ilegible",
        "badge_sliced": "ya laminado",
        "badge_todo": "por convertir",
        "badge_ok": "ya para tu {0}",
        "color1": "color",
        "colorN": "colores",
        "color2": "colores",
        "mb": "MB",
        "kb": "KB",
        "ago_now": "ahora mismo",
        "ago_min": "hace {0} min",
        "ago_h": "hace {0} h",
        "ago_d": "hace {0} d",
        "opened_in_orca": "abierto en Orca",
        "no_3mf": "Ningún 3MF en {0}.",
        "analysing": "Analizando…",
        "by": "de",
        "nozzle": "boquilla",
        "bed": "cama",
        "plate1": "placa",
        "plateN": "placas",
        "plate2": "placas",
        "one_per_plate": "Un archivo por placa",
        "file_n": "Archivo {0}: ",
        "n_filaments": "{0} filamentos",
        "th_color": "Color del modelo",
        "th_profile": "Perfil de filamento",
        "pad_name": "ranura libre",
        "pad_sub": "sin color del modelo",
        "extra_name": "color extra",
        "extra_sub": "no lo usa el modelo",
        "extras_note": "Ninguna pieza usa los colores extra: estarán en el proyecto, listos para pintar o "
                       "para cambiar el color de una pieza en Orca.",
        "add_color": "+ Añadir un color",
        "grp_merge": "Fusionar con",
        "merge_split": "separar",
        "merge_offer": "Los colores {0} y {1} son iguales (mismo color, mismo material).",
        "merge_do": "Fusionar",
        "merge_btn": "Fusionar",
        "merge_btn_t": "Poner este color en el filamento de otro color",
        "pv_model": "Colores del modelo",
        "pv_mine": "Tus colores",
        "pv_zoom": "Ver en grande",
        "pv_note": "Vista previa hecha con la miniatura del modelo: parecida a la pieza real, no exacta.",
        "pv_note2": "Vista previa dibujada por Munch-3MF a partir de las piezas del modelo: colores correctos, dibujo simplificado.",
        "pal_custom": "Personalizado…",
        "mix_btn": "Mezcla",
        "mix_btn_t": "Hacer este color mezclando tus filamentos (capas alternas)",
        "mix_title": "Mezcla para «{0}»",
        "mix_target": "Color del modelo",
        "mix_want": "Color deseado",
        "mix_effect": "Resultado",
        "mix_fils": "Filamentos mezclados",
        "mix_add": "+ Añadir un filamento",
        "mix_rm": "Quitar este filamento",
        "mix_ratio": "Proporciones",
        "mix_grad": "Degradado de abajo arriba",
        "mix_grad_s": "degradado",
        "mix_dir": "Sentido",
        "mix_curve": "Curva: haz clic para añadir un punto, arrástralo, clic derecho para quitarlo.",
        "mix_line": "Línea recta",
        "mix_per_part": "Un degradado por pieza",
        "mix_recos": "Mezclas sugeridas (la más cercana al color del modelo primero)",
        "mix_same": "No es el mismo material ({0}): elige filamentos del mismo material.",
        "mix_note": "El color sale de capas que se alternan: se ve sobre todo en los lados.",
        "mix_purge": "Tu impresora tiene una sola boquilla: cada cambio de filamento purga, y una mezcla cambia en cada capa.",
        "mix_ok": "Mezclar",
        "mix_of": "mezcla de {0}",
        "mix_edit": "modificar",
        "mix_undo": "deshacer",
        "mix_prof": "perfil del filamento {0}",
        "mix_used": "usado en la mezcla {0}",
        "mix_bad": "Mezcla por rehacer: uno de sus filamentos ha cambiado.",
        "err_mix": "filamento {0}, mezcla: {1}",
        "remove_color": "Quitar este color",
        "max_colors": "{0} filamentos como máximo",
        "color_reset_prof": "volver al color del perfil",
        "warn_material": "el modelo pide {0}, este perfil es {1}",
        "mixed": "color mezclado",
        "same_n": "{0} filamentos idénticos",
        "pads_one": "Orca mantiene al menos una ranura por cabezal: el modelo no usa la ranura {0}, su color "
                    "y su perfil los eliges tú.",
        "pads_many": "Orca mantiene al menos una ranura por cabezal: el modelo no usa las ranuras {0} y {1}, "
                     "sus colores y perfiles los eliges tú.",
        "to_know": "Conviene saber",
        "convert": "Convertir",
        "convert_n": "Convertir en {0} archivos",
        "created_1": "El archivo se crea {0}. Un filamento por color del modelo, con el perfil elegido.",
        "created_n": "Los archivos se crean {0}. Un filamento por color del modelo, con el perfil elegido.",
        "converting": "Convirtiendo…",
        "copy_path": "Copiar ruta",
        "copied": "Copiado ✓",
        "open_hint": "En Orca: <b>Archivo › Abrir proyecto</b> (Ctrl+O), pega la ruta y confirma. Tus "
                     "ajustes y los colores ya están dentro.",
        "not_3mf": "Esto no es un archivo 3MF: {0}",
        "too_big": "Archivo demasiado grande para leerlo aquí ({0}): ponlo en Descargas o pega su ruta.",
        "reading": "Leyendo {0} ({1}/{2})…",
        "err_upload": "El archivo no llegó completo: suéltalo otra vez.",
        "grp_slots": "En tus ajustes",
        "grp_user": "Tus preajustes",
        "grp_other": "Para otra impresora",
        "pick_color": "Cambiar el color de este filamento",
        "color_changed": "color cambiado",
        "color_reset": "volver al color del modelo",
        "out_title": "Archivos convertidos:",
        "out_beside": "junto al 3MF original",
        "out_downloads": "en Descargas",
        "out_folder": "en esta carpeta",
        "out_ph": "Ruta de la carpeta (clic derecho en la carpeta › Copiar como ruta de acceso)",
        "out_ok": "OK",
        "support": "¿Te gusta el plugin? Invita a Dragg a un café ☕",
        "copy_link": "Copiar enlace",
        "home_sub": "Suelta un archivo sobre la U1 o elige uno de tus Descargas.",
        "say_idle": "Tengo hambre.",
        "say_idle2": "Suéltame un 3MF encima o haz clic para elegir uno.",
        "busy2": "Unos segundos para probarlo todo.",
        "say_done": "¡Estaba delicioso!",
        "say_done2": "¿Otro 3MF? Suéltamelo encima.",
        "mini2": "Esto es lo que encontré en el modelo.",
        "recent_sub": "Los más recientes primero.",
        "edit": "Cambiar",
        "settings": "Ajustes",
        "rig_used": "Van en cada proyecto convertido.",
        "rig_sub": "Una columna por cabezal: su filamento y su boquilla.",
        "filament_n": "filamento {0}",
        "filament_more": "filamentos {0} a {1}",
        "via_ace": "vía multiACE",
        "k_printer": "Impresora",
        "k_process": "Proceso",
        "h_plates": "Placas",
        "h_before": "Antes de convertir",
        "h_map": "Colores y filamentos",
        "map_sub": "Cada color del modelo se convierte en un filamento y conserva su color, sea cual sea el "
                   "perfil. Un mismo perfil puede servir para varios colores. Haz clic en una muestra para "
                   "cambiar el color.",
        "map_busy": "La U1 está leyendo las placas, los colores y la pintura.",
        "th_plates": "Placas",
        "need_ace": "{0} filamentos para 4 cabezales: por encima de 4, tu U1 necesita multiACE.",
        "need_ace2": "¿Sin multiACE? Marca “Un archivo por placa”: cada archivo solo tiene los colores de su placa.",
        "all_good": "Nada especial: todo está listo para convertir.",
        "one_per_hint": "{0} archivos, uno por placa",
        "res_title": "Tu proyecto está listo",
        "res_title_n": "Tus {0} proyectos están listos",
        "res_sub": "Tus ajustes y los colores están dentro.",
        "h_open": "Ábrelo en Orca: 3 pasos",
        "open_sub": "Orca no deja que un plugin abra un proyecto por sí solo.",
        "step_copy": "Copia la ruta del proyecto",
        "step_open": "En Orca: Archivo › Abrir proyecto",
        "step_paste": "Pega la ruta y confirma",
        "key_enter": "Intro",
        "orig_kept": "Tu archivo original no se modifica.",
        "back": "Volver a los colores",
        "again": "Convertir otro 3MF",
        "cancel": "Cancelar",
        "dlg_sub": "Estos ajustes van en cada proyecto convertido: impresora, boquillas, proceso, placa y "
                   "filamentos. Un juego por impresora.",
        "saved_desc": "Se mantienen hasta que los sustituyas.",
        "current_desc": "Los que muestra Orca ahora mismo: cambian con Orca.",
        "out_h": "Archivos convertidos",
        "dlg_foot": "Tus elecciones se guardan para la próxima vez.",
        "close": "Cerrar",
        "pn_rest2": "Suéltame un 3MF encima o ábrelo en Orca: te diré si hay que convertirlo.",
        "pn_rest2b": "Suéltame un 3MF encima: lo prepararé para tu {0}.",
        "pn_zone": "Suelta aquí un 3MF",
        "pn_drag": "¡Suéltalo!",
        "pn_drag2": "Lo tomo aquí mismo, sin la pestaña.",
        "pn_zone_drag": "Suelta tu 3MF",
        "pn_offer": "¡Ñam!",
        "pn_offer2": "Este 3MF no está preparado para tu {0}.",
        "pn_eat": "Cómetelo",
        "pn_later": "Ahora no",
        "pn_offer_hint": "Puedes cambiar los perfiles y añadir colores antes de convertir.",
        "pn_chew": "Masticando…",
        "pn_an_hint": "Haz clic en un punto para cambiar el color. Todo se puede ajustar también en la "
                      "pestaña Munch-3MF.",
        "pn_pads_edit": "Elige el filamento de estas ranuras",
        "pn_pads": "ranuras libres",
        "pn_keep_1": "tu bobina",
        "pn_keep_n": "tus bobinas",
        "pn_conv": "Preparando tu proyecto…",
        "pn_done": "¡Listo!",
        "pn_done_hint": "Luego {0} (Ctrl+O), pega la ruta y confirma.",
        "pn_menu": "Archivo › Abrir proyecto",
        "pn_err": "¡Puaj!",
        "pn_ok": "OK",
        "pn_h": "Cuando Orca abre un 3MF no preparado para tu impresora",
        "pn_mode_panel": "la U1 aparece junto a la placa (Preparar y Previsualización)",
        "pn_mode_notif": "solo una notificación",
        "pn_mode_off": "nada",
        "pn_show": "Poner la U1 en Preparar",
        "pn_shown": "Te espera en Preparar y Previsualización.",
        "pn_mode_label": "Cuando un 3MF no está preparado:",
        "pn_opt_panel": "aparezco aquí",
        "pn_opt_notif": "una notificación",
        "pn_opt_off": "nada",
        "pn_bye": "Vale, me escondo.",
        "pn_bye2": "Para traerme de vuelta: pestaña Munch-3MF, Ajustes.",
        "when_saved": "guardados el {0:02d}/{1:02d} a las {3:02d}:{4:02d}",
        "cap_saved": "Ajustes de tu {0} guardados.",
        "cap_current": "Ajustes actuales guardados para la conversión.",
        "out_saved": "Carpeta guardada.",
        "err_out_dir": "Carpeta no encontrada: {0}",
        "dest_in": "en {0}",
        "downloads": "Descargas",
        "out_plate1": "{0} - {2} - placa {1}.3mf",
        "out_plateN": "{0} - {2} - placas {1}.3mf",
        "unknown_app": "programa desconocido",
        "another_slicer": "otro programa",
        "unknown": "desconocido",
        "unnamed": "sin nombre",
        "mix": "mezcla {0}+{1}",
        "p_analysing": "Analizando {0}…",
        "p_converting": "Convirtiendo…",
        "p_file": "Archivo {0} de {1}…",
        "w_cfg_unreadable": "Los ajustes del proyecto original son ilegibles: se ignoran.",
        "w_obj_unreadable": "Los ajustes de los objetos son ilegibles: se ignoran los colores de los objetos.",
        "w_mixed_orca": "El proyecto usa colores mezclados (filamentos mezclados de Orca): cada uno pasa a "
                        "ser un color sólido con su propio filamento.",
        "w_mixed_fs": "El proyecto usa colores mezclados (Snapmaker Orca Full Spectrum): cada uno pasa a ser "
                      "un color sólido con su propio filamento.",
        "w_paint": "Parte de la pintura es ilegible: se conserva tal cual.",
        "w_paint_max": "Más de {0} colores: Orca solo puede pintar con los {0} primeros filamentos.",
        "w_plate": "Placa {0} “{1}”: {2}.",
        "w_too_big": "demasiado grande para tu cama ({0:.0f} x {1:.0f} mm)",
        "w_material": "Filamento {0} ({1}): el modelo pide {2}, el perfil elegido “{3}” es {4}. Cámbialo en "
                      "Orca si hace falta.",
        "err_not_3mf": "este archivo no es un 3MF (archivo comprimido ilegible)",
        "err_no_model": "este 3MF no contiene ningún modelo 3D",
        "err_ref_unreadable": "proyecto de referencia ilegible ({0})",
        "err_ref_not_orca": "el proyecto de referencia debe venir de OrcaSlicer (encontrado: {0})",
        "err_sliced": "es un archivo ya laminado (.gcode.3mf): no contiene el modelo. Descarga el proyecto "
                      "3MF original.",
        "err_no_part": "ninguna pieza en este 3MF",
        "err_profile": "perfil {0} desconocido: vuelve a analizar el archivo",
        "err_no_slot": "el filamento {0} no tiene ranura: vuelve a analizar el archivo",
        "err_too_many_extra": "demasiados colores extra: {0} filamentos como máximo por archivo",
        "err_gone": "ya no hay ningún 3MF abierto: vuelve a abrirlo en Orca o suéltamelo encima",
        "err_panel": "este OrcaSlicer no puede mostrar el panel (hace falta la versión 2.5.1 o posterior)",
        "err_plates_missing": "placa(s) {0} fuera del plan",
        "err_not_found": "archivo no encontrado: {0}",
        "err_lost": "análisis perdido: vuelve a analizar el archivo",
        "err_nothing": "nada que escribir: vuelve a lanzar la conversión",
        "err_denied": "Acceso denegado por Orca: {0}",
        "err_generic": "Error: {0}",
        "err_in_file": "{0}: {1}",
        "err_analyse": "No se pudo analizar {0}: {1}",
        "err_convert": "La conversión falló: {0}",
        "err_storage": "carpeta de datos del plugin no disponible",
        "n_foreign": "“{0}” viene de {1}{2}: colores y ajustes no adaptados a tu {3}.",
        "n_link": "Preparar la conversión en la pestaña Munch-3MF",
        "n_ready": "La conversión de “{0}” está lista: abre la pestaña Munch-3MF.",
        "n_error": "Munch-3MF: {0}",
        "col_black": "negro",
        "col_white": "blanco",
        "col_lightgrey": "gris claro",
        "col_grey": "gris",
        "col_darkgrey": "gris oscuro",
        "col_brown": "marrón",
        "col_beige": "beige",
        "col_red": "rojo",
        "col_orange": "naranja",
        "col_yellow": "amarillo",
        "col_green": "verde",
        "col_turquoise": "turquesa",
        "col_blue": "azul",
        "col_purple": "morado",
        "col_pink": "rosa",
        "col_lightpink": "rosa claro",
        "grp_system": "Preajustes del sistema",
        "w_system": "Ninguno de tus perfiles es {0}: propongo “{1}”, un perfil de Orca para tu impresora. "
                    "Revísalo antes de imprimir.",
        "w_no_profile": "No hay ningún perfil {0} para tu impresora, ni tuyo ni en Orca: elige uno parecido "
                        "y revisa las temperaturas.",
        "err_system_gone": "perfil de Orca “{0}” no encontrado: vuelve a analizar el archivo",
        "mem_used": "tu elección de la última vez",
        "mem_text": "Cuando cambias el perfil de un color, se vuelve a usar la próxima vez para el mismo "
                    "color y el mismo material.",
        "mem_count": "Colores recordados: {0}.",
        "mem_forget": "Olvidar mis perfiles elegidos",
        "mem_forgot": "Olvidado.",
        "sup_keep": "Conservar los soportes del autor",
        "sup_hint": "Si no, los soportes de tus ajustes.",
        "sup_tree": "soportes en árbol",
        "sup_normal": "soportes normales",
        "sup_objects": "soportes en algunos objetos",
        "sup_fil": "soporte en {1} {0}",
        "sup_iface": "interfaz en {1} {0}",
        "err_prusa_sla": "proyecto de PrusaSlicer para una impresora de resina (SLA): nada que convertir "
                         "para una impresora de filamento",
        "w_prusa_keys": "Ajustes por objeto de PrusaSlicer no conservados: {0}.",
        # 0.7.0
        "need_tpl": "Necesito tus ajustes: elige tu impresora y tus perfiles en Orca y haz clic en “Guardar "
                    "los ajustes actuales de Orca”.",
        "err_not_fff": "el proyecto abierto no tiene una impresora de filamento (FFF)",
        "badge_ok0": "ya preparado para Orca",
        "pn_rest2c": "Suéltame un 3MF encima: lo prepararé para tu impresora.",
        "pn_offer2g": "Este 3MF no está preparado para tu impresora.",
        "n_foreign0": "“{0}” viene de {1}{2}: colores y ajustes no adaptados a tu impresora.",
        "pads_box_one": "La ranura {0} es un hueco de tu caja que el modelo no usa: su bobina se queda "
                        "puesta, color y perfil a tu elección.",
        "pads_box_many": "Las ranuras {0} y {1} son huecos de tu caja que el modelo no usa: sus bobinas se "
                         "quedan puestas, colores y perfiles a tu elección.",
        "need_heads": "{0} filamentos para {1} cabezales: tu {2} solo puede cargar {1} a la vez.",
        "need_box": "{0} colores para {1} huecos: tu {2} necesita más bobinas cargadas (una caja más).",
        "need_one": "{0} colores para una sola bobina: marca “Todo en un color” o cambia de bobina durante "
                    "la impresión.",
        "need_split": "Marca “Un archivo por placa”: cada archivo solo tiene los colores de su placa.",
        "one_color": "Todo en un color",
        "one_color_hint": "Tu impresora solo tiene una bobina: todas las piezas y la pintura pasan a tu filamento.",
        "all_colors": "todos los colores ({0})",
        "all_colors_sub": "en tu bobina",
        "nozzle_card": "Boquilla",
        "nozzle_left": "Boquilla izquierda",
        "nozzle_right": "Boquilla derecha",
        "nozzle_n": "Boquilla {0}",
        "nozzles_more": "boquillas {0} a {1}",
        "heads_more": "cabezales {0} a {1}",
        "via_more": "más allá de los cabezales",
        "kind_tools": "{0} cabezales",
        "kind_box": "1 boquilla, {0} filamentos",
        "kind_multi": "{0} boquillas, {1} filamentos",
        "kind_single": "1 boquilla, 1 filamento",
        "n_filament1": "1 filamento",
        "rig_sub_box": "Tus filamentos, en el orden de tus ajustes (el de tu caja), y la boquilla que los recibe.",
        "rig_sub_multi": "Tus filamentos, en el orden de tus ajustes, y tus {0} boquillas.",
        "pick_printer": "Para",
        "forget_printer": "Quitar",
        "forget_printer_tt": "Olvidar los ajustes guardados de esta impresora",
        "printers_hint": "¿Otra impresora? Elígela en Orca con tus perfiles y guarda sus ajustes: pasarás de "
                         "una a otra aquí y en la pestaña.",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "Modificar",
        "edit_tt": "Cambiar estos ajustes aquí, sin volver a Orca",
        "edit_hint": "Lo que cambies aquí se usa para la conversión. Orca no se toca.",
        "edit_loading": "Leyendo tus perfiles en Orca…",
        "edit_save": "Guardar",
        "edit_color": "Color de la bobina",
        "edit_bed": "Placa",
        "cap_edited": "Ajustes de tu {0} modificados.",
        "when_edited": "modificados el {0:02d}/{1:02d} a las {3:02d}:{4:02d}",
        "err_edit_stale": "tus ajustes han cambiado mientras tanto: haz clic de nuevo en “Modificar”",
        "err_edit_gone": "el perfil “{0}” ya no está en Orca",
    },
    "it": {
        "lang_name": "Italiano",
        "lang_auto": "Auto (lingua di Orca)",
        "lang_title": "Lingua della scheda",
        "sub": "qualsiasi 3MF → la tua stampante",
        "lead": "MakerWorld / Bambu Studio, Printables / PrusaSlicer, Snapmaker Orca, altre varianti di "
                "Orca: esattamente i colori del modello (un filamento per colore), la pittura e i piatti, "
                "con le <b>tue</b> impostazioni.",
        "h_analysis": "Analisi",
        "h_result": "File pronti",
        "h_tpl": "Le tue impostazioni per la conversione",
        "h_src": "Il 3MF da mangiare",
        "capture": "Salva le impostazioni attuali di Orca",
        "recent_title": "Ultimi 3MF nei tuoi Download",
        "refresh": "Aggiorna",
        "searching": "Ricerca…",
        "path_ph": "Oppure incolla il percorso di un 3MF (clic destro sul file › Copia come percorso)",
        "analyse": "Analizza",
        "browse": "Sfoglia…",
        "drop_hint": "Lascia cadere un 3MF sulla U1: ha fame.",
        "drop": "Gnam! Lascialo…",
        "u1_click": "o cliccala per scegliere un file",
        "u1_title": "Lascia qui un 3MF o clicca per sceglierne uno",
        "u1_chomp": "Crunch!",
        "u1_chew": "Mastico…",
        "u1_burp": "Burp! {0}",
        "u1_spit": "Bleah! Questo non è un 3MF.",
        "u1_sick": "Bleah! Questo non va giù.",
        "tpl_saved": "Impostazioni salvate",
        "tpl_current": "Impostazioni attuali di Orca",
        "badge_foreign": "dal progetto aperto",
        "tpl_hint": "Scegli in Orca la tua stampante e le tue impostazioni abituali (ugelli, processo, "
                    "piatto, filamenti), poi clicca “Salva”: verranno usate per ogni conversione.",
        "nozzles": "ugelli",
        "except": "tranne",
        "hf": "High flow",
        "std": "Standard",
        "bed_tpei": "piatto PEI testurizzato",
        "bed_cool": "piatto Cool",
        "bed_eng": "piatto Engineering",
        "bed_hot": "piatto alta temperatura",
        "bed_tack": "piatto SuperTack",
        "bed_tcool": "piatto Cool testurizzato",
        "badge_unreadable": "illeggibile",
        "badge_sliced": "già slicato",
        "badge_todo": "da convertire",
        "badge_ok": "già per la tua {0}",
        "color1": "colore",
        "colorN": "colori",
        "color2": "colori",
        "mb": "MB",
        "kb": "KB",
        "ago_now": "proprio ora",
        "ago_min": "{0} min fa",
        "ago_h": "{0} h fa",
        "ago_d": "{0} g fa",
        "opened_in_orca": "aperto in Orca",
        "no_3mf": "Nessun 3MF in {0}.",
        "analysing": "Analisi in corso…",
        "by": "di",
        "nozzle": "ugello",
        "bed": "piano",
        "plate1": "piatto",
        "plateN": "piatti",
        "plate2": "piatti",
        "one_per_plate": "Un file per piatto",
        "file_n": "File {0}: ",
        "n_filaments": "{0} filamenti",
        "th_color": "Colore del modello",
        "th_profile": "Profilo filamento",
        "pad_name": "slot libero",
        "pad_sub": "nessun colore del modello",
        "extra_name": "colore extra",
        "extra_sub": "non usato dal modello",
        "extras_note": "I colori extra non sono usati da nessuna parte: saranno nel progetto, pronti per "
                       "dipingere o ricolorare una parte in Orca.",
        "add_color": "+ Aggiungi un colore",
        "grp_merge": "Unisci con",
        "merge_split": "separa",
        "merge_offer": "I colori {0} e {1} sono uguali (stesso colore, stesso materiale).",
        "merge_do": "Unisci",
        "merge_btn": "Unisci",
        "merge_btn_t": "Mettere questo colore sul filamento di un altro colore",
        "pv_model": "Colori del modello",
        "pv_mine": "I tuoi colori",
        "pv_zoom": "Vedi più grande",
        "pv_note": "Anteprima fatta sulla miniatura del modello: vicina al pezzo reale, non esatta.",
        "pv_note2": "Anteprima disegnata da Munch-3MF a partire dalle parti del modello: colori giusti, resa semplificata.",
        "pal_custom": "Personalizzato…",
        "mix_btn": "Miscela",
        "mix_btn_t": "Ottieni questo colore mescolando i tuoi filamenti (strati alternati)",
        "mix_title": "Miscela per «{0}»",
        "mix_target": "Colore del modello",
        "mix_want": "Colore voluto",
        "mix_effect": "Risultato",
        "mix_fils": "Filamenti miscelati",
        "mix_add": "+ Aggiungi un filamento",
        "mix_rm": "Togli questo filamento",
        "mix_ratio": "Proporzioni",
        "mix_grad": "Sfumatura dal basso verso l'alto",
        "mix_grad_s": "sfumatura",
        "mix_dir": "Verso",
        "mix_curve": "Curva: clicca per aggiungere un punto, trascinalo, clic destro per toglierlo.",
        "mix_line": "Linea retta",
        "mix_per_part": "Una sfumatura per pezzo",
        "mix_recos": "Miscele consigliate (prima la più vicina al colore del modello)",
        "mix_same": "Non è lo stesso materiale ({0}): scegli filamenti dello stesso materiale.",
        "mix_note": "Il colore nasce da strati alternati: si vede soprattutto sui lati.",
        "mix_purge": "La tua stampante ha un solo ugello: ogni cambio di filamento spurga, e una miscela cambia a ogni strato.",
        "mix_ok": "Miscela",
        "mix_of": "miscela di {0}",
        "mix_edit": "modifica",
        "mix_undo": "annulla",
        "mix_prof": "profilo del filamento {0}",
        "mix_used": "usato nella miscela {0}",
        "mix_bad": "Miscela da rifare: uno dei suoi filamenti è cambiato.",
        "err_mix": "filamento {0}, miscela: {1}",
        "remove_color": "Rimuovi questo colore",
        "max_colors": "{0} filamenti al massimo",
        "color_reset_prof": "torna al colore del profilo",
        "warn_material": "il modello vuole {0}, questo profilo è {1}",
        "mixed": "colore misto",
        "same_n": "{0} filamenti identici",
        "pads_one": "Orca tiene almeno uno slot per testina: lo slot {0} non è usato dal modello, colore e "
                    "profilo sono a tua scelta.",
        "pads_many": "Orca tiene almeno uno slot per testina: gli slot {0} e {1} non sono usati dal modello, "
                     "colori e profili sono a tua scelta.",
        "to_know": "Buono a sapersi",
        "convert": "Converti",
        "convert_n": "Converti in {0} file",
        "created_1": "Il file viene creato {0}. Un filamento per colore del modello, con il profilo scelto.",
        "created_n": "I file vengono creati {0}. Un filamento per colore del modello, con il profilo scelto.",
        "converting": "Conversione…",
        "copy_path": "Copia percorso",
        "copied": "Copiato ✓",
        "open_hint": "In Orca: <b>File › Apri progetto</b> (Ctrl+O), incolla il percorso e conferma. Le tue "
                     "impostazioni e i colori sono già dentro.",
        "not_3mf": "Questo non è un file 3MF: {0}",
        "too_big": "File troppo grande per essere letto qui ({0}): mettilo in Download o incolla il suo percorso.",
        "reading": "Lettura di {0} ({1}/{2})…",
        "err_upload": "Il file non è arrivato per intero: lascialo cadere di nuovo.",
        "grp_slots": "Nelle tue impostazioni",
        "grp_user": "I tuoi preset",
        "grp_other": "Per un'altra stampante",
        "pick_color": "Cambia il colore di questo filamento",
        "color_changed": "colore cambiato",
        "color_reset": "torna al colore del modello",
        "out_title": "File convertiti:",
        "out_beside": "accanto al 3MF originale",
        "out_downloads": "in Download",
        "out_folder": "in questa cartella",
        "out_ph": "Percorso della cartella (clic destro sulla cartella › Copia come percorso)",
        "out_ok": "OK",
        "support": "Ti piace il plugin? Offri un caffè a Dragg ☕",
        "copy_link": "Copia link",
        "home_sub": "Lascia cadere un file sulla U1 o scegline uno dai tuoi Download.",
        "say_idle": "Ho fame.",
        "say_idle2": "Lasciami cadere addosso un 3MF o clicca per sceglierne uno.",
        "busy2": "Qualche secondo per assaggiare tutto.",
        "say_done": "Era delizioso!",
        "say_done2": "Un altro 3MF? Lasciamelo cadere addosso.",
        "mini2": "Ecco cosa ho trovato nel modello.",
        "recent_sub": "Prima i più recenti.",
        "edit": "Cambia",
        "settings": "Impostazioni",
        "rig_used": "Finiscono in ogni progetto convertito.",
        "rig_sub": "Una colonna per testina: il suo filamento e il suo ugello.",
        "filament_n": "filamento {0}",
        "filament_more": "filamenti da {0} a {1}",
        "via_ace": "via multiACE",
        "k_printer": "Stampante",
        "k_process": "Processo",
        "h_plates": "Piatti",
        "h_before": "Prima di convertire",
        "h_map": "Colori e filamenti",
        "map_sub": "Ogni colore del modello diventa un filamento e mantiene il suo colore, qualunque sia il "
                   "profilo. Uno stesso profilo può servire per più colori. Clicca su un campione per "
                   "cambiare il colore.",
        "map_busy": "La U1 sta leggendo i piatti, i colori e la pittura.",
        "th_plates": "Piatti",
        "need_ace": "{0} filamenti per 4 testine: oltre 4, la tua U1 ha bisogno di multiACE.",
        "need_ace2": "Niente multiACE? Spunta “Un file per piatto”: ogni file ha solo i colori del suo piatto.",
        "all_good": "Niente di particolare: tutto è pronto per la conversione.",
        "one_per_hint": "{0} file, uno per piatto",
        "res_title": "Il tuo progetto è pronto",
        "res_title_n": "I tuoi {0} progetti sono pronti",
        "res_sub": "Le tue impostazioni e i colori sono dentro.",
        "h_open": "Aprilo in Orca: 3 passi",
        "open_sub": "Orca non permette a un plugin di aprire un progetto da solo.",
        "step_copy": "Copia il percorso del progetto",
        "step_open": "In Orca: File › Apri progetto",
        "step_paste": "Incolla il percorso e conferma",
        "key_enter": "Invio",
        "orig_kept": "Il tuo file originale non viene modificato.",
        "back": "Torna ai colori",
        "again": "Converti un altro 3MF",
        "cancel": "Annulla",
        "dlg_sub": "Queste impostazioni finiscono in ogni progetto convertito: stampante, ugelli, processo, "
                   "piatto e filamenti. Un set per stampante.",
        "saved_desc": "Restano uguali finché non le sostituisci.",
        "current_desc": "Quelle mostrate ora in Orca: cambiano con Orca.",
        "out_h": "File convertiti",
        "dlg_foot": "Le tue scelte restano salvate per la prossima volta.",
        "close": "Chiudi",
        "pn_rest2": "Lasciami cadere addosso un 3MF o aprilo in Orca: ti dirò se va convertito.",
        "pn_rest2b": "Lasciami cadere addosso un 3MF: lo preparo per la tua {0}.",
        "pn_zone": "Lascia qui un 3MF",
        "pn_drag": "Lascialo!",
        "pn_drag2": "Lo prendo qui, senza la scheda.",
        "pn_zone_drag": "Molla il tuo 3MF",
        "pn_offer": "Gnam!",
        "pn_offer2": "Questo 3MF non è impostato per la tua {0}.",
        "pn_eat": "Mangialo",
        "pn_later": "Non ora",
        "pn_offer_hint": "Puoi cambiare i profili e aggiungere colori prima di convertire.",
        "pn_chew": "Mastico…",
        "pn_an_hint": "Clicca su un punto per cambiare il colore. Tutto si può impostare anche nella scheda Munch-3MF.",
        "pn_pads_edit": "Scegli il filamento per questi slot",
        "pn_pads": "slot liberi",
        "pn_keep_1": "la tua bobina",
        "pn_keep_n": "le tue bobine",
        "pn_conv": "Preparo il tuo progetto…",
        "pn_done": "È pronto!",
        "pn_done_hint": "Poi {0} (Ctrl+O), incolla il percorso e conferma.",
        "pn_menu": "File › Apri progetto",
        "pn_err": "Bleah!",
        "pn_ok": "OK",
        "pn_h": "Quando Orca apre un 3MF non impostato per la tua stampante",
        "pn_mode_panel": "la U1 appare accanto al piatto (Prepara e Anteprima)",
        "pn_mode_notif": "solo una notifica",
        "pn_mode_off": "niente",
        "pn_show": "Metti la U1 in Prepara",
        "pn_shown": "Ti aspetta in Prepara e Anteprima.",
        "pn_mode_label": "Quando un 3MF non è impostato:",
        "pn_opt_panel": "appaio qui",
        "pn_opt_notif": "una notifica",
        "pn_opt_off": "niente",
        "pn_bye": "Ok, mi nascondo.",
        "pn_bye2": "Per riportarmi: scheda Munch-3MF, Impostazioni.",
        "when_saved": "salvate il {0:02d}/{1:02d} alle {3:02d}:{4:02d}",
        "cap_saved": "Impostazioni della tua {0} salvate.",
        "cap_current": "Impostazioni attuali salvate per la conversione.",
        "out_saved": "Cartella salvata.",
        "err_out_dir": "Cartella non trovata: {0}",
        "dest_in": "in {0}",
        "downloads": "Download",
        "out_plate1": "{0} - {2} - piatto {1}.3mf",
        "out_plateN": "{0} - {2} - piatti {1}.3mf",
        "unknown_app": "programma sconosciuto",
        "another_slicer": "un altro programma",
        "unknown": "sconosciuto",
        "unnamed": "senza nome",
        "mix": "miscela {0}+{1}",
        "p_analysing": "Analisi di {0}…",
        "p_converting": "Conversione…",
        "p_file": "File {0} di {1}…",
        "w_cfg_unreadable": "Le impostazioni del progetto originale sono illeggibili: vengono ignorate.",
        "w_obj_unreadable": "Le impostazioni degli oggetti sono illeggibili: i colori degli oggetti vengono ignorati.",
        "w_mixed_orca": "Il progetto usa colori misti (filamenti misti di Orca): ognuno diventa un colore "
                        "pieno con il suo filamento.",
        "w_mixed_fs": "Il progetto usa colori misti (Snapmaker Orca Full Spectrum): ognuno diventa un colore "
                      "pieno con il suo filamento.",
        "w_paint": "Parte della pittura è illeggibile: resta così com'è.",
        "w_paint_max": "Più di {0} colori: Orca può dipingere solo con i primi {0} filamenti.",
        "w_plate": "Piatto {0} “{1}”: {2}.",
        "w_too_big": "troppo grande per il tuo piano ({0:.0f} x {1:.0f} mm)",
        "w_material": "Filamento {0} ({1}): il modello vuole {2}, il profilo scelto “{3}” è {4}. Cambialo in "
                      "Orca se serve.",
        "err_not_3mf": "questo file non è un 3MF (archivio illeggibile)",
        "err_no_model": "questo 3MF non contiene alcun modello 3D",
        "err_ref_unreadable": "progetto di riferimento illeggibile ({0})",
        "err_ref_not_orca": "il progetto di riferimento deve venire da OrcaSlicer (trovato: {0})",
        "err_sliced": "è un file già slicato (.gcode.3mf): non contiene il modello. Scarica il progetto 3MF originale.",
        "err_no_part": "nessuna parte in questo 3MF",
        "err_profile": "profilo {0} sconosciuto: analizza di nuovo il file",
        "err_no_slot": "il filamento {0} non ha uno slot: analizza di nuovo il file",
        "err_too_many_extra": "troppi colori extra: {0} filamenti al massimo per file",
        "err_gone": "nessun 3MF più aperto: riaprilo in Orca o lasciamelo cadere addosso",
        "err_panel": "questo OrcaSlicer non può mostrare il pannello (serve la versione 2.5.1 o successiva)",
        "err_plates_missing": "piatto/i {0} esclusi dal piano",
        "err_not_found": "file non trovato: {0}",
        "err_lost": "analisi persa: analizza di nuovo il file",
        "err_nothing": "niente da scrivere: rilancia la conversione",
        "err_denied": "Accesso negato da Orca: {0}",
        "err_generic": "Errore: {0}",
        "err_in_file": "{0}: {1}",
        "err_analyse": "Impossibile analizzare {0}: {1}",
        "err_convert": "Conversione non riuscita: {0}",
        "err_storage": "cartella dati del plugin non disponibile",
        "n_foreign": "“{0}” viene da {1}{2}: colori e impostazioni non adatti alla tua {3}.",
        "n_link": "Prepara la conversione nella scheda Munch-3MF",
        "n_ready": "La conversione di “{0}” è pronta: apri la scheda Munch-3MF.",
        "n_error": "Munch-3MF: {0}",
        "col_black": "nero",
        "col_white": "bianco",
        "col_lightgrey": "grigio chiaro",
        "col_grey": "grigio",
        "col_darkgrey": "grigio scuro",
        "col_brown": "marrone",
        "col_beige": "beige",
        "col_red": "rosso",
        "col_orange": "arancione",
        "col_yellow": "giallo",
        "col_green": "verde",
        "col_turquoise": "turchese",
        "col_blue": "blu",
        "col_purple": "viola",
        "col_pink": "rosa",
        "col_lightpink": "rosa chiaro",
        "grp_system": "Preset di sistema",
        "w_system": "Nessuno dei tuoi profili è {0}: propongo “{1}”, un profilo di Orca per la tua "
                    "stampante. Controllalo prima di stampare.",
        "w_no_profile": "Nessun profilo {0} per la tua stampante, né tuo né in Orca: scegline uno simile e "
                        "controlla le temperature.",
        "err_system_gone": "profilo di Orca “{0}” non trovato: analizza di nuovo il file",
        "mem_used": "la tua scelta dell'ultima volta",
        "mem_text": "Quando cambi il profilo di un colore, viene ripreso la volta successiva per lo stesso "
                    "colore e lo stesso materiale.",
        "mem_count": "Colori ricordati: {0}.",
        "mem_forget": "Dimentica i profili scelti",
        "mem_forgot": "Dimenticato.",
        "sup_keep": "Mantieni i supporti dell'autore",
        "sup_hint": "Altrimenti, i supporti delle tue impostazioni.",
        "sup_tree": "supporti ad albero",
        "sup_normal": "supporti normali",
        "sup_objects": "supporti su alcuni oggetti",
        "sup_fil": "supporto in {1} {0}",
        "sup_iface": "interfaccia in {1} {0}",
        "err_prusa_sla": "progetto PrusaSlicer per una stampante a resina (SLA): niente da convertire per "
                         "una stampante a filamento",
        "w_prusa_keys": "Impostazioni per oggetto di PrusaSlicer non riprese: {0}.",
        # 0.7.0
        "need_tpl": "Mi servono le tue impostazioni: scegli la tua stampante e i tuoi profili in Orca, poi "
                    "clicca “Salva le impostazioni attuali di Orca”.",
        "err_not_fff": "il progetto aperto non ha una stampante a filamento (FFF)",
        "badge_ok0": "già impostato per Orca",
        "pn_rest2c": "Lasciami cadere addosso un 3MF: lo preparo per la tua stampante.",
        "pn_offer2g": "Questo 3MF non è impostato per la tua stampante.",
        "n_foreign0": "“{0}” viene da {1}{2}: colori e impostazioni non adatti alla tua stampante.",
        "pads_box_one": "Lo slot {0} è un posto del tuo box che il modello non usa: la sua bobina resta al "
                        "suo posto, colore e profilo a tua scelta.",
        "pads_box_many": "Gli slot {0} e {1} sono posti del tuo box che il modello non usa: le loro bobine "
                         "restano al loro posto, colori e profili a tua scelta.",
        "need_heads": "{0} filamenti per {1} testine: la tua {2} ne può caricare solo {1} alla volta.",
        "need_box": "{0} colori per {1} posti: la tua {2} ha bisogno di più bobine caricate (un box in più).",
        "need_one": "{0} colori per una sola bobina: spunta “Tutto in un colore” o cambia bobina durante la stampa.",
        "need_split": "Spunta “Un file per piatto”: ogni file ha solo i colori del suo piatto.",
        "one_color": "Tutto in un colore",
        "one_color_hint": "La tua stampante ha una sola bobina: tutte le parti e la pittura passano sul tuo filamento.",
        "all_colors": "tutti i colori ({0})",
        "all_colors_sub": "sulla tua bobina",
        "nozzle_card": "Ugello",
        "nozzle_left": "Ugello sinistro",
        "nozzle_right": "Ugello destro",
        "nozzle_n": "Ugello {0}",
        "nozzles_more": "ugelli da {0} a {1}",
        "heads_more": "testine da {0} a {1}",
        "via_more": "oltre le testine",
        "kind_tools": "{0} testine",
        "kind_box": "1 ugello, {0} filamenti",
        "kind_multi": "{0} ugelli, {1} filamenti",
        "kind_single": "1 ugello, 1 filamento",
        "n_filament1": "1 filamento",
        "rig_sub_box": "I tuoi filamenti, nell'ordine delle tue impostazioni (quello del tuo box), e "
                       "l'ugello che li riceve.",
        "rig_sub_multi": "I tuoi filamenti, nell'ordine delle tue impostazioni, e i tuoi {0} ugelli.",
        "pick_printer": "Per",
        "forget_printer": "Rimuovi",
        "forget_printer_tt": "Dimentica le impostazioni salvate di questa stampante",
        "printers_hint": "Un'altra stampante? Sceglila in Orca con i tuoi profili, poi salva le sue "
                         "impostazioni: passerai dall'una all'altra qui e nella scheda.",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "Modifica",
        "edit_tt": "Cambia queste impostazioni qui, senza tornare su Orca",
        "edit_hint": "Quello che cambi qui serve alla conversione. Orca non viene toccato.",
        "edit_loading": "Leggo i tuoi profili in Orca…",
        "edit_save": "Salva",
        "edit_color": "Colore della bobina",
        "edit_bed": "Piatto",
        "cap_edited": "Impostazioni della tua {0} modificate.",
        "when_edited": "modificate il {0:02d}/{1:02d} alle {3:02d}:{4:02d}",
        "err_edit_stale": "le tue impostazioni sono cambiate nel frattempo: clicca di nuovo su “Modifica”",
        "err_edit_gone": "il profilo “{0}” non è più in Orca",
    },
    "ca": {
        "lang_name": "Català",
        "lang_auto": "Automàtic (idioma d'Orca)",
        "lang_title": "Idioma de la pestanya",
        "sub": "qualsevol 3MF → la teva impressora",
        "lead": "MakerWorld / Bambu Studio, Printables / PrusaSlicer, Snapmaker Orca, altres variants d'Orca: "
                "exactament els colors del model (un filament per color), el pintat i les safates, amb <b>la "
                "teva</b> configuració.",
        "h_analysis": "Anàlisi",
        "h_result": "Fitxers a punt",
        "h_tpl": "La teva configuració per a la conversió",
        "h_src": "El 3MF per menjar",
        "capture": "Desa la configuració actual d'Orca",
        "recent_title": "Els últims 3MF de Baixades",
        "refresh": "Actualitza",
        "searching": "Cercant…",
        "path_ph": "O enganxa el camí d'un 3MF (clic dret al fitxer › Copia com a camí d'accés)",
        "analyse": "Analitza",
        "browse": "Examina…",
        "drop_hint": "Deixa anar un 3MF sobre la U1: té gana.",
        "drop": "Nyam! Deixa'l anar…",
        "u1_click": "o fes-hi clic per triar un fitxer",
        "u1_title": "Deixa anar un 3MF aquí, o fes clic per triar-ne un",
        "u1_chomp": "Cruix!",
        "u1_chew": "Mastegant…",
        "u1_burp": "Burp! {0}",
        "u1_spit": "Ecs! Això no és un 3MF.",
        "u1_sick": "Ecs! Aquest no hi ha manera d'empassar-lo.",
        "tpl_saved": "Configuració desada",
        "tpl_current": "Configuració actual d'Orca",
        "badge_foreign": "del projecte obert",
        "tpl_hint": "Tria a Orca la teva impressora i la teva configuració habitual (broquets, procés, base, "
                    "filaments) i fes clic a «Desa»: s'utilitzarà en cada conversió.",
        "nozzles": "broquets",
        "except": "excepte",
        "hf": "Alt flux",
        "std": "Estàndard",
        "bed_tpei": "Base PEI amb textura",
        "bed_cool": "Base freda",
        "bed_eng": "Base d'enginyeria",
        "bed_hot": "Base d'alta temperatura",
        "bed_tack": "Base SuperTack",
        "bed_tcool": "Base freda texturitzada",
        "badge_unreadable": "il·legible",
        "badge_sliced": "ja laminat",
        "badge_todo": "per convertir",
        "badge_ok": "ja per a la teva {0}",
        "color1": "color",
        "colorN": "colors",
        "color2": "colors",
        "mb": "MB",
        "kb": "KB",
        "ago_now": "ara mateix",
        "ago_min": "fa {0} min",
        "ago_h": "fa {0} h",
        "ago_d": "fa {0} d",
        "opened_in_orca": "obert a Orca",
        "no_3mf": "Cap 3MF a {0}.",
        "analysing": "Analitzant…",
        "by": "per",
        "nozzle": "broquet",
        "bed": "llit",
        "plate1": "safata",
        "plateN": "safates",
        "plate2": "safates",
        "one_per_plate": "Un fitxer per safata",
        "file_n": "Fitxer {0}: ",
        "n_filaments": "{0} filaments",
        "th_color": "Color del model",
        "th_profile": "Perfil de filament",
        "pad_name": "ranura lliure",
        "pad_sub": "sense color del model",
        "extra_name": "color extra",
        "extra_sub": "no l'utilitza el model",
        "extras_note": "Cap peça no utilitza els colors extra: seran al projecte, a punt per pintar o per "
                       "canviar el color d'una peça a Orca.",
        "add_color": "+ Afegeix un color",
        "grp_merge": "Fusiona amb",
        "merge_split": "separa",
        "merge_offer": "Els colors {0} i {1} són iguals (mateix color, mateix material).",
        "merge_do": "Fusiona",
        "merge_btn": "Fusiona",
        "merge_btn_t": "Posa aquest color al filament d'un altre color",
        "pv_model": "Colors del model",
        "pv_mine": "Els teus colors",
        "pv_zoom": "Mostra-ho més gran",
        "pv_note": "Previsualització feta amb la miniatura del model: propera a la peça real, no exacta.",
        "pv_note2": "Previsualització dibuixada per Munch-3MF a partir de les peces del model: colors correctes, dibuix simplificat.",
        "pal_custom": "Personalitzat…",
        "mix_btn": "Barreja",
        "mix_btn_t": "Fes aquest color barrejant els teus filaments (capes alternes)",
        "mix_title": "Barreja per a «{0}»",
        "mix_target": "Color del model",
        "mix_want": "Color volgut",
        "mix_effect": "Resultat",
        "mix_fils": "Filaments barrejats",
        "mix_add": "+ Afegeix un filament",
        "mix_rm": "Treu aquest filament",
        "mix_ratio": "Proporcions",
        "mix_grad": "Degradat de baix a dalt",
        "mix_grad_s": "degradat",
        "mix_dir": "Sentit",
        "mix_curve": "Corba: fes clic per afegir un punt, arrossega'l, clic dret per treure'l.",
        "mix_line": "Línia recta",
        "mix_per_part": "Un degradat per peça",
        "mix_recos": "Barreges suggerides (primer la més propera al color del model)",
        "mix_same": "No és el mateix material ({0}): tria filaments del mateix material.",
        "mix_note": "El color surt de capes que s'alternen: es veu sobretot als costats.",
        "mix_purge": "La teva impressora només té un broquet: cada canvi de filament purga, i una barreja en canvia a cada capa.",
        "mix_ok": "Barreja",
        "mix_of": "barreja de {0}",
        "mix_edit": "modifica",
        "mix_undo": "desfés",
        "mix_prof": "perfil del filament {0}",
        "mix_used": "serveix per a la barreja {0}",
        "mix_bad": "Barreja per refer: un dels seus filaments ha canviat.",
        "err_mix": "filament {0}, barreja: {1}",
        "remove_color": "Treu aquest color",
        "max_colors": "{0} filaments com a màxim",
        "color_reset_prof": "torna al color del perfil",
        "warn_material": "el model vol {0}, aquest perfil és {1}",
        "mixed": "color barrejat",
        "same_n": "{0} filaments idèntics",
        "pads_one": "Orca manté almenys una ranura per capçal: el model no fa servir la ranura {0}, tu tries "
                    "el color i el perfil.",
        "pads_many": "Orca manté almenys una ranura per capçal: el model no fa servir les ranures {0} i {1}, "
                     "tu tries els colors i els perfils.",
        "to_know": "Bo de saber",
        "convert": "Converteix",
        "convert_n": "Converteix en {0} fitxers",
        "created_1": "El fitxer es crea {0}. Un filament per color del model, amb el perfil triat.",
        "created_n": "Els fitxers es creen {0}. Un filament per color del model, amb el perfil triat.",
        "converting": "Convertint…",
        "copy_path": "Copia el camí",
        "copied": "Copiat ✓",
        "open_hint": "A Orca: <b>Arxiu › Obrir Projecte</b> (Ctrl+O), enganxa el camí i confirma. La teva "
                     "configuració i els colors ja hi són.",
        "not_3mf": "Això no és un fitxer 3MF: {0}",
        "too_big": "Fitxer massa gran per llegir-lo aquí ({0}): posa'l a Baixades o enganxa'n el camí.",
        "reading": "Llegint {0} ({1}/{2})…",
        "err_upload": "El fitxer no ha arribat sencer: torna'l a deixar anar.",
        "grp_slots": "A la teva configuració",
        "grp_user": "Els teus perfils",
        "grp_other": "Per a una altra impressora",
        "pick_color": "Canvia el color d'aquest filament",
        "color_changed": "color canviat",
        "color_reset": "torna al color del model",
        "out_title": "Fitxers convertits:",
        "out_beside": "al costat del 3MF original",
        "out_downloads": "a Baixades",
        "out_folder": "en aquesta carpeta",
        "out_ph": "Camí de la carpeta (clic dret a la carpeta › Copia com a camí d'accés)",
        "out_ok": "D'acord",
        "support": "T'agrada el connector? Convida en Dragg a un cafè ☕",
        "copy_link": "Copia l'enllaç",
        "home_sub": "Deixa anar un fitxer sobre la U1, o tria'n un de Baixades.",
        "say_idle": "Tinc gana.",
        "say_idle2": "Deixa anar un 3MF a sobre meu, o fes clic per triar-ne un.",
        "busy2": "Uns segons per tastar-ho tot.",
        "say_done": "Boníssim!",
        "say_done2": "Un altre 3MF? Deixa'l anar a sobre meu.",
        "mini2": "Això és el que he trobat al model.",
        "recent_sub": "Els més recents primer.",
        "edit": "Canvia",
        "settings": "Configuració",
        "rig_used": "Va a cada projecte convertit.",
        "rig_sub": "Una columna per capçal: el seu filament i el seu broquet.",
        "filament_n": "filament {0}",
        "filament_more": "filaments {0} a {1}",
        "via_ace": "via multiACE",
        "k_printer": "Impressora",
        "k_process": "Procés",
        "h_plates": "Safates",
        "h_before": "Abans de convertir",
        "h_map": "Colors i filaments",
        "map_sub": "Cada color del model esdevé un filament i conserva el seu color, sigui quin sigui el "
                   "perfil. Un perfil es pot fer servir per a diversos colors. Fes clic en una mostra per "
                   "canviar el color.",
        "map_busy": "La U1 està llegint les safates, els colors i el pintat.",
        "th_plates": "Safates",
        "need_ace": "{0} filaments per a 4 capçals: per sobre de 4, la teva U1 necessita el multiACE.",
        "need_ace2": "No tens multiACE? Marca «Un fitxer per safata»: cada fitxer només té els colors de la "
                     "seva safata.",
        "all_good": "Res d'especial: tot està a punt per convertir.",
        "one_per_hint": "{0} fitxers, un per safata",
        "res_title": "El teu projecte està a punt",
        "res_title_n": "Els teus {0} projectes estan a punt",
        "res_sub": "La teva configuració i els colors hi són.",
        "h_open": "Obre'l a Orca: 3 passos",
        "open_sub": "Orca no deixa que un connector obri un projecte per si sol.",
        "step_copy": "Copia el camí del projecte",
        "step_open": "A Orca: Arxiu › Obrir Projecte",
        "step_paste": "Enganxa el camí i confirma",
        "key_enter": "Intro",
        "orig_kept": "El teu fitxer original no es modifica.",
        "back": "Torna als colors",
        "again": "Converteix un altre 3MF",
        "cancel": "Cancel·la",
        "dlg_sub": "Aquesta configuració va a cada projecte convertit: impressora, broquets, procés, base i "
                   "filaments. Un joc per impressora.",
        "saved_desc": "Es manté igual fins que la substitueixis.",
        "current_desc": "La que mostra Orca ara mateix: canvia amb Orca.",
        "out_h": "Fitxers convertits",
        "dlg_foot": "Les teves tries es guarden per a la propera vegada.",
        "close": "Tanca",
        "pn_rest2": "Deixa anar un 3MF a sobre meu, o obre'l a Orca: et diré si cal convertir-lo.",
        "pn_rest2b": "Deixa anar un 3MF a sobre meu: el prepararé per a la teva {0}.",
        "pn_zone": "Deixa anar un 3MF aquí",
        "pn_drag": "Deixa'l anar!",
        "pn_drag2": "L'agafo aquí mateix, no cal anar a la pestanya.",
        "pn_zone_drag": "Deixa anar el teu 3MF",
        "pn_offer": "Nyam!",
        "pn_offer2": "Aquest 3MF no està preparat per a la teva {0}.",
        "pn_eat": "Menja-te'l",
        "pn_later": "Ara no",
        "pn_offer_hint": "Pots canviar els perfils i afegir colors abans de convertir.",
        "pn_chew": "Mastegant…",
        "pn_an_hint": "Fes clic en un punt per canviar el color. També es pot configurar tot a la pestanya "
                      "Munch-3MF.",
        "pn_pads_edit": "Tria el filament d'aquestes ranures",
        "pn_pads": "ranures lliures",
        "pn_keep_1": "la teva bobina",
        "pn_keep_n": "les teves bobines",
        "pn_conv": "Preparant el teu projecte…",
        "pn_done": "Ja està!",
        "pn_done_hint": "Després {0} (Ctrl+O), enganxa el camí i confirma.",
        "pn_menu": "Arxiu › Obrir Projecte",
        "pn_err": "Ecs!",
        "pn_ok": "D'acord",
        "pn_h": "Quan Orca obre un 3MF no preparat per a la teva impressora",
        "pn_mode_panel": "la U1 apareix al costat de la safata (Preparació i Previsualització)",
        "pn_mode_notif": "només una notificació",
        "pn_mode_off": "res",
        "pn_show": "Posa la U1 a Preparació",
        "pn_shown": "T'espera a Preparació i a Previsualització.",
        "pn_mode_label": "Quan un 3MF no està preparat:",
        "pn_opt_panel": "aparec aquí",
        "pn_opt_notif": "una notificació",
        "pn_opt_off": "res",
        "pn_bye": "D'acord, m'amago.",
        "pn_bye2": "Per tornar a veure'm: pestanya Munch-3MF, Configuració.",
        "when_saved": "desada el {0:02d}/{1:02d} a les {3:02d}:{4:02d}",
        "cap_saved": "Configuració de la teva {0} desada.",
        "cap_current": "Configuració actual desada per a la conversió.",
        "out_saved": "Carpeta desada.",
        "err_out_dir": "No s'ha trobat la carpeta: {0}",
        "dest_in": "a {0}",
        "downloads": "Baixades",
        "out_plate1": "{0} - {2} - safata {1}.3mf",
        "out_plateN": "{0} - {2} - safates {1}.3mf",
        "unknown_app": "programari desconegut",
        "another_slicer": "un altre laminador",
        "unknown": "desconegut",
        "unnamed": "sense nom",
        "mix": "barreja {0}+{1}",
        "p_analysing": "Analitzant {0}…",
        "p_converting": "Convertint…",
        "p_file": "Fitxer {0} de {1}…",
        "w_cfg_unreadable": "La configuració del projecte original és il·legible: s'ignora.",
        "w_obj_unreadable": "La configuració dels objectes és il·legible: s'ignoren els colors dels objectes.",
        "w_mixed_orca": "El projecte utilitza colors barrejats (filaments barrejats d'Orca): cadascun esdevé "
                        "un color sòlid amb el seu propi filament.",
        "w_mixed_fs": "El projecte utilitza colors barrejats (Snapmaker Orca Full Spectrum): cadascun esdevé "
                      "un color sòlid amb el seu propi filament.",
        "w_paint": "Una part del pintat és il·legible: es conserva tal qual.",
        "w_paint_max": "Més de {0} colors: Orca només pot pintar amb els primers {0} filaments.",
        "w_plate": "Safata {0} «{1}»: {2}.",
        "w_too_big": "massa gran per al teu llit ({0:.0f} x {1:.0f} mm)",
        "w_material": "Filament {0} ({1}): el model vol {2}, el perfil triat «{3}» és {4}. Canvia'l a Orca si "
                      "cal.",
        "err_not_3mf": "aquest fitxer no és un 3MF (arxiu il·legible)",
        "err_no_model": "aquest 3MF no conté cap model 3D",
        "err_ref_unreadable": "projecte de referència il·legible ({0})",
        "err_ref_not_orca": "el projecte de referència ha de venir d'OrcaSlicer (trobat: {0})",
        "err_sliced": "és un fitxer ja laminat (.gcode.3mf): no conté el model. Baixa el projecte 3MF "
                      "original.",
        "err_no_part": "cap peça en aquest 3MF",
        "err_profile": "perfil desconegut {0}: torna a analitzar el fitxer",
        "err_no_slot": "el filament {0} no té ranura: torna a analitzar el fitxer",
        "err_too_many_extra": "massa colors extra: {0} filaments com a màxim per fitxer",
        "err_gone": "ja no hi ha cap 3MF obert: torna'l a obrir a Orca, o deixa'l anar a sobre meu",
        "err_panel": "aquest OrcaSlicer no pot mostrar el panell (cal la versió 2.5.1 o posterior)",
        "err_plates_missing": "falten safates al pla: {0}",
        "err_not_found": "fitxer no trobat: {0}",
        "err_lost": "anàlisi perduda: torna a analitzar el fitxer",
        "err_nothing": "res per escriure: torna a fer la conversió",
        "err_denied": "Accés denegat per Orca: {0}",
        "err_generic": "Error: {0}",
        "err_in_file": "{0}: {1}",
        "err_analyse": "No s'ha pogut analitzar {0}: {1}",
        "err_convert": "La conversió ha fallat: {0}",
        "err_storage": "la carpeta d'emmagatzematge del connector no està disponible",
        "n_foreign": "Origen de «{0}»: {1}{2}. Els colors i la configuració no estan preparats per a la teva "
                     "{3}.",
        "n_link": "Prepara la conversió a la pestanya Munch-3MF",
        "n_ready": "La conversió de «{0}» està a punt: obre la pestanya Munch-3MF.",
        "n_error": "Munch-3MF: {0}",
        "col_black": "negre",
        "col_white": "blanc",
        "col_lightgrey": "gris clar",
        "col_grey": "gris",
        "col_darkgrey": "gris fosc",
        "col_brown": "marró",
        "col_beige": "beix",
        "col_red": "vermell",
        "col_orange": "taronja",
        "col_yellow": "groc",
        "col_green": "verd",
        "col_turquoise": "turquesa",
        "col_blue": "blau",
        "col_purple": "lila",
        "col_pink": "rosa",
        "col_lightpink": "rosa clar",
        "grp_system": "Perfils del sistema",
        "w_system": "Cap dels teus perfils és {0}: et proposo «{1}», un perfil d'Orca per a la teva "
                    "impressora. Comprova'l abans d'imprimir.",
        "w_no_profile": "Cap perfil {0} per a la teva impressora, ni dels teus ni a Orca: tria'n un de "
                        "semblant i comprova les temperatures.",
        "err_system_gone": "No s'ha trobat el perfil d'Orca «{0}»: torna a analitzar el fitxer",
        "mem_used": "la teva tria de l'última vegada",
        "mem_text": "Quan canvies el perfil d'un color, la propera vegada es torna a triar per al mateix "
                    "color i material.",
        "mem_count": "Colors recordats: {0}.",
        "mem_forget": "Oblida les meves tries de perfil",
        "mem_forgot": "Oblidat.",
        "sup_keep": "Conserva els suports de l'autor",
        "sup_hint": "Si no, els suports de la teva configuració.",
        "sup_tree": "suports en arbre",
        "sup_normal": "suports normals",
        "sup_objects": "suports en alguns objectes",
        "sup_fil": "suport en {1} {0}",
        "sup_iface": "interfície en {1} {0}",
        "err_prusa_sla": "Projecte de PrusaSlicer per a una impressora de resina (SLA): res a convertir per a "
                         "una impressora de filament",
        "w_prusa_keys": "Configuració per objecte de PrusaSlicer no traslladada: {0}.",
        "need_tpl": "Necessito la teva configuració: tria a Orca la teva impressora i els teus perfils i fes "
                    "clic a «Desa la configuració actual d'Orca».",
        "err_not_fff": "el projecte obert no té cap impressora de filament (FFF)",
        "badge_ok0": "ja preparat per a Orca",
        "pn_rest2c": "Deixa anar un 3MF a sobre meu: el prepararé per a la teva impressora.",
        "pn_offer2g": "Aquest 3MF no està preparat per a la teva impressora.",
        "n_foreign0": "Origen de «{0}»: {1}{2}. Els colors i la configuració no estan preparats per a la teva "
                      "impressora.",
        "pads_box_one": "La ranura {0} és una ranura de la teva caixa que el model no fa servir: la bobina hi "
                        "continua carregada, tu tries el color i el perfil.",
        "pads_box_many": "Les ranures {0} i {1} són ranures de la teva caixa que el model no fa servir: les "
                         "bobines hi continuen carregades, tu tries els colors i els perfils.",
        "need_heads": "{0} filaments per a {1} capçals: la teva {2} només en pot tenir {1} alhora.",
        "need_box": "{0} colors per a {1} ranures: la teva {2} necessita més bobines carregades (una caixa "
                    "més).",
        "need_one": "{0} colors per a una sola bobina: marca «Tot d'un sol color», o canvia de bobina durant "
                    "la impressió.",
        "need_split": "Marca «Un fitxer per safata»: cada fitxer només té els colors de la seva safata.",
        "one_color": "Tot d'un sol color",
        "one_color_hint": "La teva impressora té una sola bobina: totes les peces i el pintat van amb el teu "
                          "filament.",
        "all_colors": "tots els colors ({0})",
        "all_colors_sub": "a la teva bobina",
        "nozzle_card": "Broquet",
        "nozzle_left": "Broquet esquerre",
        "nozzle_right": "Broquet dret",
        "nozzle_n": "Broquet {0}",
        "nozzles_more": "broquets {0} a {1}",
        "heads_more": "capçals {0} a {1}",
        "via_more": "més enllà dels capçals",
        "kind_tools": "{0} capçals",
        "kind_box": "1 broquet, {0} filaments",
        "kind_multi": "{0} broquets, {1} filaments",
        "kind_single": "1 broquet, 1 filament",
        "n_filament1": "1 filament",
        "rig_sub_box": "Els teus filaments, en l'ordre de la teva configuració (l'ordre de la teva caixa), i "
                       "el broquet que alimenten.",
        "rig_sub_multi": "Els teus filaments, en l'ordre de la teva configuració, i els teus {0} broquets.",
        "pick_printer": "Per a",
        "forget_printer": "Elimina",
        "forget_printer_tt": "Oblida la configuració desada d'aquesta impressora",
        "printers_hint": "Una altra impressora? Tria-la a Orca amb els teus perfils i desa'n la configuració: "
                         "podràs canviar d'una a l'altra aquí i a la pestanya.",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "Modifica",
        "edit_tt": "Canvia aquesta configuració aquí, sense tornar a Orca",
        "edit_hint": "El que canviïs aquí serveix per a la conversió. Orca no es toca.",
        "edit_loading": "Llegeixo els teus perfils a Orca…",
        "edit_save": "Desa",
        "edit_color": "Color de la bobina",
        "edit_bed": "Base",
        "cap_edited": "Configuració de la teva {0} modificada.",
        "when_edited": "modificada el {0:02d}/{1:02d} a les {3:02d}:{4:02d}",
        "err_edit_stale": "la teva configuració ha canviat mentrestant: torna a fer clic a «Modifica»",
        "err_edit_gone": "el perfil «{0}» ja no és a Orca",
    },
    "cs": {
        "lang_name": "Čeština",
        "lang_auto": "Auto (jazyk Orca)",
        "lang_title": "Jazyk karty",
        "sub": "jakýkoli 3MF → tvoje tiskárna",
        "lead": "MakerWorld / Bambu Studio, Printables / PrusaSlicer, Snapmaker Orca, další forky Orca: "
                "přesně barvy modelu (jeden filament na barvu), malování a desky, s <b>tvým</b> nastavením.",
        "h_analysis": "Analýza",
        "h_result": "Soubory připraveny",
        "h_tpl": "Tvoje nastavení pro převod",
        "h_src": "3MF k snědku",
        "capture": "Uložit aktuální nastavení Orca",
        "recent_title": "Nejnovější 3MF ve Stažených souborech",
        "refresh": "Obnovit",
        "searching": "Hledám…",
        "path_ph": "Nebo vlož cestu k 3MF (pravým tlačítkem na soubor › Kopírovat jako cestu)",
        "analyse": "Analyzovat",
        "browse": "Procházet…",
        "drop_hint": "Pusť 3MF na U1: má hlad.",
        "drop": "Mňam! Pusť ho…",
        "u1_click": "nebo na ni klikni a vyber soubor",
        "u1_title": "Pusť sem 3MF, nebo klikni a vyber ho",
        "u1_chomp": "Křup!",
        "u1_chew": "Žvýkám…",
        "u1_burp": "Říhnutí! {0}",
        "u1_spit": "Fuj! To není 3MF.",
        "u1_sick": "Fuj! Tohle nespolknu.",
        "tpl_saved": "Uložené nastavení",
        "tpl_current": "Aktuální nastavení Orca",
        "badge_foreign": "z otevřeného projektu",
        "tpl_hint": "Vyber v Orca svou tiskárnu a obvyklé nastavení (trysky, proces, deska, filamenty) a pak "
                    "klikni na „Uložit“: použije se pro každý převod.",
        "nozzles": "trysky",
        "except": "kromě",
        "hf": "High flow",
        "std": "Standardní",
        "bed_tpei": "Texturovaná PEI podložka",
        "bed_cool": "Cool Plate",
        "bed_eng": "Inženýrská deska",
        "bed_hot": "High Temp Plate",
        "bed_tack": "SuperTack Plate",
        "bed_tcool": "Texturovaná chladicí podložka",
        "badge_unreadable": "nečitelný",
        "badge_sliced": "už naslicovaný",
        "badge_todo": "k převodu",
        "badge_ok": "už pro tvou {0}",
        "color1": "barva",
        "colorN": "barev",
        "color2": "barvy",
        "mb": "MB",
        "kb": "kB",
        "ago_now": "právě teď",
        "ago_min": "před {0} min",
        "ago_h": "před {0} h",
        "ago_d": "před {0} d",
        "opened_in_orca": "otevřeno v Orca",
        "no_3mf": "Ve složce {0} není žádný 3MF.",
        "analysing": "Analyzuji…",
        "by": "autor:",
        "nozzle": "tryska",
        "bed": "podložka",
        "plate1": "deska",
        "plateN": "desek",
        "plate2": "desky",
        "one_per_plate": "Jeden soubor na desku",
        "file_n": "Soubor {0}: ",
        "n_filaments": "počet filamentů: {0}",
        "th_color": "Barva modelu",
        "th_profile": "Profil filamentu",
        "pad_name": "volné místo",
        "pad_sub": "bez barvy modelu",
        "extra_name": "barva navíc",
        "extra_sub": "model ji nepoužívá",
        "extras_note": "Barvy navíc nepoužívá žádný díl: budou v projektu, připravené k malování nebo k "
                       "přebarvení dílu v Orca.",
        "add_color": "+ Přidat barvu",
        "grp_merge": "Sloučit s",
        "merge_split": "oddělit",
        "merge_offer": "Barvy {0} a {1} jsou stejné (stejná barva, stejný materiál).",
        "merge_do": "Sloučit",
        "merge_btn": "Sloučit",
        "merge_btn_t": "Dát tuto barvu na filament jiné barvy",
        "pv_model": "Barvy modelu",
        "pv_mine": "Tvoje barvy",
        "pv_zoom": "Zobrazit větší",
        "pv_note": "Náhled podle miniatury modelu: blízko skutečnému výtisku, ne přesně.",
        "pv_note2": "Náhled nakreslený Munch-3MF z dílů modelu: správné barvy, zjednodušené vykreslení.",
        "pal_custom": "Vlastní…",
        "mix_btn": "Míchání",
        "mix_btn_t": "Udělat tuto barvu smícháním tvých filamentů (střídající se vrstvy)",
        "mix_title": "Míchání pro „{0}“",
        "mix_target": "Barva modelu",
        "mix_want": "Požadovaná barva",
        "mix_effect": "Výsledek",
        "mix_fils": "Míchané filamenty",
        "mix_add": "+ Přidat filament",
        "mix_rm": "Odebrat tento filament",
        "mix_ratio": "Poměry",
        "mix_grad": "Přechod zdola nahoru",
        "mix_grad_s": "přechod",
        "mix_dir": "Směr",
        "mix_curve": "Křivka: kliknutím přidáš bod, tažením ho posuneš, pravým tlačítkem ho odebereš.",
        "mix_line": "Přímka",
        "mix_per_part": "Přechod pro každý díl",
        "mix_recos": "Doporučená míchání (nejbližší barvě modelu první)",
        "mix_same": "Není to stejný materiál ({0}): vyber filamenty ze stejného materiálu.",
        "mix_note": "Barva vzniká střídáním vrstev: je vidět hlavně na bocích.",
        "mix_purge": "Tvoje tiskárna má jen jednu trysku: každá výměna filamentu proplachuje a míchání mění filament v každé vrstvě.",
        "mix_ok": "Smíchat",
        "mix_of": "směs {0}",
        "mix_edit": "upravit",
        "mix_undo": "zrušit",
        "mix_prof": "profil filamentu {0}",
        "mix_used": "použito ve směsi {0}",
        "mix_bad": "Směs je třeba udělat znovu: jeden z jejích filamentů se změnil.",
        "err_mix": "filament {0}, směs: {1}",
        "remove_color": "Odebrat tuto barvu",
        "max_colors": "nejvýš {0} filamentů",
        "color_reset_prof": "vrátit barvu profilu",
        "warn_material": "model chce {0}, tento profil je {1}",
        "mixed": "míchaná barva",
        "same_n": "stejné filamenty: {0}",
        "pads_one": "Orca nechává aspoň jedno místo na hlavu: místo {0} model nepoužívá, barvu a profil si "
                    "vybereš sám.",
        "pads_many": "Orca nechává aspoň jedno místo na hlavu: místa {0} a {1} model nepoužívá, barvy a "
                     "profily si vybereš sám.",
        "to_know": "Dobré vědět",
        "convert": "Převést",
        "convert_n": "Převést (počet souborů: {0})",
        "created_1": "Soubor se vytvoří {0}. Jeden filament na barvu modelu, s vybraným profilem.",
        "created_n": "Soubory se vytvoří {0}. Jeden filament na barvu modelu, s vybraným profilem.",
        "converting": "Převádím…",
        "copy_path": "Kopírovat cestu",
        "copied": "Zkopírováno ✓",
        "open_hint": "V Orca: <b>Soubor › Otevřít projekt</b> (Ctrl+O), vlož cestu a potvrď. Tvoje nastavení "
                     "a barvy už v něm jsou.",
        "not_3mf": "Tohle není soubor 3MF: {0}",
        "too_big": "Soubor je moc velký, aby se dal načíst tady ({0}): dej ho do Stažených souborů, nebo vlož "
                   "jeho cestu.",
        "reading": "Načítám {0} ({1}/{2})…",
        "err_upload": "Soubor nedorazil celý: pusť ho znovu.",
        "grp_slots": "V tvém nastavení",
        "grp_user": "Tvoje předvolby",
        "grp_other": "Pro jinou tiskárnu",
        "pick_color": "Změnit barvu tohoto filamentu",
        "color_changed": "barva změněna",
        "color_reset": "vrátit barvu modelu",
        "out_title": "Převedené soubory:",
        "out_beside": "vedle původního 3MF",
        "out_downloads": "ve Stažených souborech",
        "out_folder": "v této složce",
        "out_ph": "Cesta ke složce (pravým tlačítkem na složku › Kopírovat jako cestu)",
        "out_ok": "OK",
        "support": "Líbí se ti plugin? Kup Draggovi kafe ☕",
        "copy_link": "Kopírovat odkaz",
        "home_sub": "Pusť soubor na U1, nebo si ho vyber ze Stažených souborů.",
        "say_idle": "Mám hlad.",
        "say_idle2": "Pusť na mě 3MF, nebo klikni a vyber ho.",
        "busy2": "Pár vteřin, ať všechno ochutnám.",
        "say_done": "To bylo vynikající!",
        "say_done2": "Další 3MF? Pusť ho na mě.",
        "mini2": "Tohle jsem v modelu našla.",
        "recent_sub": "Nejnovější nahoře.",
        "edit": "Změnit",
        "settings": "Nastavení",
        "rig_used": "Jde do každého převedeného projektu.",
        "rig_sub": "Jeden sloupec na hlavu: její filament a tryska.",
        "filament_n": "filament {0}",
        "filament_more": "filamenty {0}–{1}",
        "via_ace": "přes multiACE",
        "k_printer": "Tiskárna",
        "k_process": "Proces",
        "h_plates": "Desky",
        "h_before": "Před převodem",
        "h_map": "Barvy a filamenty",
        "map_sub": "Každá barva modelu se stane filamentem a zachová si barvu, ať je profil jakýkoli. Jeden "
                   "profil může sloužit více barvám. Klikni na vzorek a změň barvu.",
        "map_busy": "U1 čte desky, barvy a malování.",
        "th_plates": "Desky",
        "need_ace": "Filamentů: {0}, hlav: 4. Nad 4 potřebuje tvoje U1 multiACE.",
        "need_ace2": "Nemáš multiACE? Zaškrtni „Jeden soubor na desku“: každý soubor bude mít jen barvy své "
                     "desky.",
        "all_good": "Nic zvláštního: vše je připraveno k převodu.",
        "one_per_hint": "počet souborů: {0}, jeden na desku",
        "res_title": "Tvůj projekt je hotový",
        "res_title_n": "Tvoje projekty jsou hotové ({0})",
        "res_sub": "Tvoje nastavení a barvy jsou uvnitř.",
        "h_open": "Otevři ho v Orca: 3 kroky",
        "open_sub": "Orca nedovolí pluginu, aby projekt otevřel sám.",
        "step_copy": "Zkopíruj cestu k projektu",
        "step_open": "V Orca: Soubor › Otevřít projekt",
        "step_paste": "Vlož cestu a potvrď",
        "key_enter": "Enter",
        "orig_kept": "Tvůj původní soubor se nemění.",
        "back": "Zpět k barvám",
        "again": "Převést jiný 3MF",
        "cancel": "Zrušit",
        "dlg_sub": "Tato nastavení jdou do každého převedeného projektu: tiskárna, trysky, proces, deska a "
                   "filamenty. Jedna sada na tiskárnu.",
        "saved_desc": "Zůstanou stejná, dokud je nenahradíš.",
        "current_desc": "Ta, která Orca právě ukazuje: mění se s Orca.",
        "out_h": "Převedené soubory",
        "dlg_foot": "Tvoje volby se zapamatují na příště.",
        "close": "Zavřít",
        "pn_rest2": "Pusť na mě 3MF, nebo ho otevři v Orca: řeknu ti, jestli ho je třeba převést.",
        "pn_rest2b": "Pusť na mě 3MF: připravím ho pro tvou {0}.",
        "pn_zone": "Pusť sem 3MF",
        "pn_drag": "Pusť ho!",
        "pn_drag2": "Vezmu si ho tady, karta není potřeba.",
        "pn_zone_drag": "Pusť svůj 3MF",
        "pn_offer": "Mňam!",
        "pn_offer2": "Tento 3MF není nastavený pro tvou {0}.",
        "pn_eat": "Sníst",
        "pn_later": "Teď ne",
        "pn_offer_hint": "Před převodem můžeš změnit profily a přidat barvy.",
        "pn_chew": "Žvýkám…",
        "pn_an_hint": "Klikni na tečku a změň barvu. Všechno se dá nastavit i v kartě Munch-3MF.",
        "pn_pads_edit": "Vyber filament pro tato místa",
        "pn_pads": "volná místa",
        "pn_keep_1": "tvoje cívka",
        "pn_keep_n": "tvoje cívky",
        "pn_conv": "Dělám tvůj projekt…",
        "pn_done": "Hotovo!",
        "pn_done_hint": "Pak {0} (Ctrl+O), vlož cestu a potvrď.",
        "pn_menu": "Soubor › Otevřít projekt",
        "pn_err": "Fuj!",
        "pn_ok": "OK",
        "pn_h": "Když Orca otevře 3MF, který není nastavený pro tvou tiskárnu",
        "pn_mode_panel": "U1 se objeví vedle desky (karty „Připravit“ a „Náhled“)",
        "pn_mode_notif": "jen oznámení",
        "pn_mode_off": "nic",
        "pn_show": "Dát U1 na kartu „Připravit“",
        "pn_shown": "Čeká na kartách „Připravit“ a „Náhled“.",
        "pn_mode_label": "Když 3MF není nastavený:",
        "pn_opt_panel": "objevím se tady",
        "pn_opt_notif": "oznámení",
        "pn_opt_off": "nic",
        "pn_bye": "Dobře, schovám se.",
        "pn_bye2": "Jak mě vrátit: karta Munch-3MF, Nastavení.",
        "when_saved": "uloženo {0:02d}.{1:02d}. v {3:02d}:{4:02d}",
        "cap_saved": "Nastavení tvé {0} uloženo.",
        "cap_current": "Aktuální nastavení uloženo pro převod.",
        "out_saved": "Složka uložena.",
        "err_out_dir": "Složka nenalezena: {0}",
        "dest_in": "ve složce {0}",
        "downloads": "Stažené soubory",
        "out_plate1": "{0} - {2} - deska {1}.3mf",
        "out_plateN": "{0} - {2} - desky {1}.3mf",
        "unknown_app": "neznámý program",
        "another_slicer": "jiný slicer",
        "unknown": "neznámé",
        "unnamed": "bez názvu",
        "mix": "směs {0}+{1}",
        "p_analysing": "Analyzuji {0}…",
        "p_converting": "Převádím…",
        "p_file": "Soubor {0} z {1}…",
        "w_cfg_unreadable": "Nastavení původního projektu jsou nečitelná: ignorují se.",
        "w_obj_unreadable": "Nastavení objektů jsou nečitelná: barvy objektů se ignorují.",
        "w_mixed_orca": "Projekt používá míchané barvy (míchané filamenty Orca): z každé bude plná barva s "
                        "vlastním filamentem.",
        "w_mixed_fs": "Projekt používá míchané barvy (Snapmaker Orca Full Spectrum): z každé bude plná barva "
                      "s vlastním filamentem.",
        "w_paint": "Část malování je nečitelná: zůstává beze změny.",
        "w_paint_max": "Víc než {0} barev: Orca umí malovat jen prvními {0} filamenty.",
        "w_plate": "Deska {0} „{1}“: {2}.",
        "w_too_big": "příliš velký pro tvou podložku ({0:.0f} x {1:.0f} mm)",
        "w_material": "Filament {0} ({1}): model chce {2}, vybraný profil „{3}“ je {4}. V případě potřeby ho "
                      "změň v Orca.",
        "err_not_3mf": "tento soubor není 3MF (nečitelný archiv)",
        "err_no_model": "tento 3MF neobsahuje žádný 3D model",
        "err_ref_unreadable": "nečitelný referenční projekt ({0})",
        "err_ref_not_orca": "referenční projekt musí být z OrcaSlicer (nalezeno: {0})",
        "err_sliced": "tohle je už naslicovaný soubor (.gcode.3mf): neobsahuje model. Stáhni původní projekt "
                      "3MF.",
        "err_no_part": "v tomto 3MF není žádný díl",
        "err_profile": "neznámý profil {0}: analyzuj soubor znovu",
        "err_no_slot": "filament {0} nemá místo: analyzuj soubor znovu",
        "err_too_many_extra": "příliš mnoho barev navíc: nejvýš {0} filamentů na soubor",
        "err_gone": "žádný 3MF už není otevřený: otevři ho znovu v Orca, nebo ho pusť na mě",
        "err_panel": "tento OrcaSlicer neumí zobrazit panel (je potřeba verze 2.5.1 nebo novější)",
        "err_plates_missing": "desky vynechané z plánu: {0}",
        "err_not_found": "soubor nenalezen: {0}",
        "err_lost": "analýza ztracena: analyzuj soubor znovu",
        "err_nothing": "není co zapsat: spusť převod znovu",
        "err_denied": "Orca odepřela přístup: {0}",
        "err_generic": "Chyba: {0}",
        "err_in_file": "{0}: {1}",
        "err_analyse": "Nepodařilo se analyzovat {0}: {1}",
        "err_convert": "Převod selhal: {0}",
        "err_storage": "složka úložiště pluginu není dostupná",
        "n_foreign": "„{0}“ pochází z {1}{2}: barvy a nastavení nejsou upravené pro tvou {3}.",
        "n_link": "Připravit převod v kartě Munch-3MF",
        "n_ready": "Převod „{0}“ je připravený: otevři kartu Munch-3MF.",
        "n_error": "Munch-3MF: {0}",
        "col_black": "černá",
        "col_white": "bílá",
        "col_lightgrey": "světle šedá",
        "col_grey": "šedá",
        "col_darkgrey": "tmavě šedá",
        "col_brown": "hnědá",
        "col_beige": "béžová",
        "col_red": "červená",
        "col_orange": "oranžová",
        "col_yellow": "žlutá",
        "col_green": "zelená",
        "col_turquoise": "tyrkysová",
        "col_blue": "modrá",
        "col_purple": "fialová",
        "col_pink": "růžová",
        "col_lightpink": "světle růžová",
        "grp_system": "Systémové předvolby",
        "w_system": "Žádný z tvých profilů není {0}: navrhuji „{1}“, profil Orca pro tvou tiskárnu. "
                    "Zkontroluj ho před tiskem.",
        "w_no_profile": "Pro tvou tiskárnu není profil {0}, ani tvůj, ani v Orca: vyber podobný a zkontroluj "
                        "teploty.",
        "err_system_gone": "Profil Orca „{0}“ nenalezen: analyzuj soubor znovu",
        "mem_used": "tvoje volba z minula",
        "mem_text": "Když změníš profil barvy, příště se znovu vybere pro stejnou barvu a materiál.",
        "mem_count": "Zapamatované barvy: {0}.",
        "mem_forget": "Zapomenout moje volby profilů",
        "mem_forgot": "Zapomenuto.",
        "sup_keep": "Ponechat podpěry autora",
        "sup_hint": "Jinak podpěry z tvého nastavení.",
        "sup_tree": "stromové podpěry",
        "sup_normal": "běžné podpěry",
        "sup_objects": "podpěry na některých objektech",
        "sup_fil": "podpěra {0} {1}",
        "sup_iface": "rozhraní {0} {1}",
        "err_prusa_sla": "Projekt PrusaSlicer pro pryskyřičnou (SLA) tiskárnu: pro tiskárnu s filamentem není "
                         "co převádět",
        "w_prusa_keys": "Nastavení objektů z PrusaSlicer, která se nepřenesla: {0}.",
        "need_tpl": "Potřebuji tvoje nastavení: vyber v Orca svou tiskárnu a profily a pak klikni na „Uložit "
                    "aktuální nastavení Orca“.",
        "err_not_fff": "otevřený projekt nemá tiskárnu s filamentem (FFF)",
        "badge_ok0": "už nastavený pro Orca",
        "pn_rest2c": "Pusť na mě 3MF: připravím ho pro tvou tiskárnu.",
        "pn_offer2g": "Tento 3MF není nastavený pro tvou tiskárnu.",
        "n_foreign0": "„{0}“ pochází z {1}{2}: barvy a nastavení nejsou upravené pro tvou tiskárnu.",
        "pads_box_one": "Místo {0} je pozice v tvém boxu, kterou model nepoužívá: cívka zůstává, barvu a "
                        "profil si vybereš sám.",
        "pads_box_many": "Místa {0} a {1} jsou pozice v tvém boxu, které model nepoužívá: cívky zůstávají, "
                         "barvy a profily si vybereš sám.",
        "need_heads": "Filamentů: {0}, hlav: {1}. Tvoje {2} pojme naráz jen {1}.",
        "need_box": "Barev: {0}, pozic: {1}. Tvoje {2} potřebuje víc cívek (další box).",
        "need_one": "Barev: {0} na jednu cívku: zaškrtni „Vše jednou barvou“, nebo během tisku měň cívky.",
        "need_split": "Zaškrtni „Jeden soubor na desku“: každý soubor bude mít jen barvy své desky.",
        "one_color": "Vše jednou barvou",
        "one_color_hint": "Tvoje tiskárna má jednu cívku: všechny díly i malování půjdou tvým filamentem.",
        "all_colors": "všechny barvy ({0})",
        "all_colors_sub": "na tvé cívce",
        "nozzle_card": "Tryska",
        "nozzle_left": "Levá tryska",
        "nozzle_right": "Pravá tryska",
        "nozzle_n": "Tryska {0}",
        "nozzles_more": "trysky {0}–{1}",
        "heads_more": "hlavy {0}–{1}",
        "via_more": "nad počet hlav",
        "kind_tools": "hlavy: {0}",
        "kind_box": "1 tryska, filamenty: {0}",
        "kind_multi": "trysky: {0}, filamenty: {1}",
        "kind_single": "1 tryska, 1 filament",
        "n_filament1": "1 filament",
        "rig_sub_box": "Tvoje filamenty v pořadí z nastavení (pořadí tvého boxu) a tryska, kterou zásobují.",
        "rig_sub_multi": "Tvoje filamenty v pořadí z nastavení a tvoje trysky ({0}).",
        "pick_printer": "Pro",
        "forget_printer": "Odebrat",
        "forget_printer_tt": "Zapomenout uložené nastavení této tiskárny",
        "printers_hint": "Další tiskárna? Vyber ji v Orca se svými profily a ulož její nastavení: přepínáš "
                         "mezi nimi tady i v kartě.",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "Upravit",
        "edit_tt": "Změnit tato nastavení tady, bez návratu do Orca",
        "edit_hint": "Co tady změníš, použije se pro převod. Orca zůstane beze změny.",
        "edit_loading": "Čtu tvoje profily v Orca…",
        "edit_save": "Uložit",
        "edit_color": "Barva cívky",
        "edit_bed": "Podložka",
        "cap_edited": "Nastavení tvé {0} upraveno.",
        "when_edited": "upraveno {0:02d}.{1:02d}. v {3:02d}:{4:02d}",
        "err_edit_stale": "tvoje nastavení se mezitím změnilo: klikni znovu na „Upravit“",
        "err_edit_gone": "profil „{0}“ už v Orca není",
    },
    "eu": {
        "lang_name": "Euskara",
        "lang_auto": "Automatikoa (Orcaren hizkuntza)",
        "lang_title": "Fitxaren hizkuntza",
        "sub": "edozein 3MF → zure inprimagailua",
        "lead": "MakerWorld / Bambu Studio, Printables / PrusaSlicer, Snapmaker Orca, Orcaren beste aldaerak: "
                "ereduaren kolore zehatzak (filamentu bat kolore bakoitzeko), margotzea eta plakak, "
                "<b>zure</b> ezarpenekin.",
        "h_analysis": "Analisia",
        "h_result": "Fitxategiak prest",
        "h_tpl": "Bihurketarako zure ezarpenak",
        "h_src": "Jateko 3MFa",
        "capture": "Gorde Orcaren uneko ezarpenak",
        "recent_title": "Deskargak karpetako azken 3MFak",
        "refresh": "Freskatu",
        "searching": "Bilatzen…",
        "path_ph": "Edo itsatsi 3MF baten bidea (eskuineko klika fitxategian › Kopiatu bide gisa)",
        "analyse": "Analizatu",
        "browse": "Arakatu…",
        "drop_hint": "Jaregin 3MF bat U1aren gainera: gose da.",
        "drop": "Ñam! Jaregin…",
        "u1_click": "edo egin klik fitxategi bat aukeratzeko",
        "u1_title": "Jaregin 3MF bat hemen, edo egin klik bat aukeratzeko",
        "u1_chomp": "Kraska!",
        "u1_chew": "Murtxikatzen…",
        "u1_burp": "Burp! {0}",
        "u1_spit": "Puaj! Hau ez da 3MF bat.",
        "u1_sick": "Puaj! Hau ezin dut irentsi.",
        "tpl_saved": "Gordetako ezarpenak",
        "tpl_current": "Orcaren uneko ezarpenak",
        "badge_foreign": "proiektu irekitik",
        "tpl_hint": "Aukeratu Orcan zure inprimagailua eta ohiko ezarpenak (pitak, prozesua, plaka, "
                    "filamentuak), eta egin klik «Gorde» botoian: bihurketa guztietan erabiliko dira.",
        "nozzles": "pitak",
        "except": "salbu",
        "hf": "Fluxu handia",
        "std": "Estandarra",
        "bed_tpei": "Testuradun PEI plaka",
        "bed_cool": "Plaka hotza",
        "bed_eng": "Ingeniaritza-plaka",
        "bed_hot": "Tenperatura altuko plaka",
        "bed_tack": "SuperTack plaka",
        "bed_tcool": "Testuradun plaka hotza",
        "badge_unreadable": "irakurtezina",
        "badge_sliced": "dagoeneko xerratua",
        "badge_todo": "bihurtzeko",
        "badge_ok": "dagoeneko zure {0} inprimagailurako",
        "color1": "kolore",
        "colorN": "kolore",
        "color2": "kolore",
        "mb": "MB",
        "kb": "KB",
        "ago_now": "oraintxe",
        "ago_min": "duela {0} min",
        "ago_h": "duela {0} h",
        "ago_d": "duela {0} egun",
        "opened_in_orca": "Orcan irekita",
        "no_3mf": "Ez dago 3MFrik hemen: {0}.",
        "analysing": "Analizatzen…",
        "by": "egilea:",
        "nozzle": "pita",
        "bed": "ohea",
        "plate1": "plaka",
        "plateN": "plaka",
        "plate2": "plaka",
        "one_per_plate": "Fitxategi bat plaka bakoitzeko",
        "file_n": "{0}. fitxategia: ",
        "n_filaments": "{0} filamentu",
        "th_color": "Ereduaren kolorea",
        "th_profile": "Filamentu-profila",
        "pad_name": "arteka librea",
        "pad_sub": "ereduaren kolorerik gabe",
        "extra_name": "kolore gehigarria",
        "extra_sub": "ereduak ez du erabiltzen",
        "extras_note": "Kolore gehigarriak ez ditu inongo piezak erabiltzen: proiektuan egongo dira, Orcan "
                       "margotzeko edo pieza baten kolorea aldatzeko prest.",
        "add_color": "+ Gehitu kolore bat",
        "grp_merge": "Batu honekin",
        "merge_split": "bereizi",
        "merge_offer": "{0}. eta {1}. koloreak berdinak dira (kolore bera, material bera).",
        "merge_do": "Batu",
        "merge_btn": "Batu",
        "merge_btn_t": "Kolore hau beste kolore baten filamentuan jarri",
        "pv_model": "Ereduaren koloreak",
        "pv_mine": "Zure koloreak",
        "pv_zoom": "Ikusi handiago",
        "pv_note": "Ereduaren miniaturarekin egindako aurrebista: benetako piezaren antzekoa, ez zehatza.",
        "pv_note2": "Munch-3MF-k ereduaren piezetatik marraztutako aurrebista: kolore zuzenak, marrazki sinplifikatua.",
        "pal_custom": "Pertsonalizatua…",
        "mix_btn": "Nahasketa",
        "mix_btn_t": "Kolore hau zure filamentuak nahastuz egin (geruza txandakatuak)",
        "mix_title": "«{0}» kolorearen nahasketa",
        "mix_target": "Ereduaren kolorea",
        "mix_want": "Nahi den kolorea",
        "mix_effect": "Emaitza",
        "mix_fils": "Nahastutako filamentuak",
        "mix_add": "+ Gehitu filamentu bat",
        "mix_rm": "Kendu filamentu hau",
        "mix_ratio": "Proportzioak",
        "mix_grad": "Gradientea behetik gora",
        "mix_grad_s": "gradientea",
        "mix_dir": "Norabidea",
        "mix_curve": "Kurba: egin klik puntu bat gehitzeko, arrastatu, eskuineko klik kentzeko.",
        "mix_line": "Lerro zuzena",
        "mix_per_part": "Gradiente bat pieza bakoitzeko",
        "mix_recos": "Gomendatutako nahasketak (ereduaren koloretik hurbilena lehenik)",
        "mix_same": "Ez da material bera ({0}): aukeratu material bereko filamentuak.",
        "mix_note": "Kolorea txandakatzen diren geruzetatik dator: batez ere alboetan ikusten da.",
        "mix_purge": "Zure inprimagailuak tobera bakarra du: filamentu-aldaketa bakoitzak purgatu egiten du, eta nahasketa batek geruza bakoitzean aldatzen du.",
        "mix_ok": "Nahastu",
        "mix_of": "{0} nahasketa",
        "mix_edit": "aldatu",
        "mix_undo": "desegin",
        "mix_prof": "{0}. filamentuaren profila",
        "mix_used": "{0}. nahasketarako",
        "mix_bad": "Nahasketa berriz egin behar da: bere filamentuetako bat aldatu da.",
        "err_mix": "{0}. filamentua, nahasketa: {1}",
        "remove_color": "Kendu kolore hau",
        "max_colors": "gehienez {0} filamentu",
        "color_reset_prof": "itzuli profilaren kolorera",
        "warn_material": "ereduak {0} nahi du, profil hau {1} da",
        "mixed": "kolore nahasia",
        "same_n": "{0} filamentu berdin",
        "pads_one": "Orcak gutxienez arteka bat gordetzen du buru bakoitzeko: ereduak ez du {0}. arteka "
                    "erabiltzen, kolorea eta profila zuk aukeratzen dituzu.",
        "pads_many": "Orcak gutxienez arteka bat gordetzen du buru bakoitzeko: ereduak ez ditu {0}. eta {1}. "
                     "artekak erabiltzen, koloreak eta profilak zuk aukeratzen dituzu.",
        "to_know": "Jakin beharrekoak",
        "convert": "Bihurtu",
        "convert_n": "Bihurtu {0} fitxategitan",
        "created_1": "Fitxategia {0} sortzen da. Filamentu bat ereduaren kolore bakoitzeko, aukeratutako "
                     "profilarekin.",
        "created_n": "Fitxategiak {0} sortzen dira. Filamentu bat ereduaren kolore bakoitzeko, aukeratutako "
                     "profilarekin.",
        "converting": "Bihurtzen…",
        "copy_path": "Kopiatu bidea",
        "copied": "Kopiatuta ✓",
        "open_hint": "Orcan: <b>Fitxategia › Proiektua ireki</b> (Ctrl+O), itsatsi bidea eta baieztatu. Zure "
                     "ezarpenak eta koloreak barruan daude jada.",
        "not_3mf": "Hau ez da 3MF fitxategi bat: {0}",
        "too_big": "Fitxategia handiegia da hemen irakurtzeko ({0}): jarri Deskargak karpetan edo itsatsi "
                   "bere bidea.",
        "reading": "{0} irakurtzen ({1}/{2})…",
        "err_upload": "Fitxategia ez da osorik iritsi: jaregin berriro.",
        "grp_slots": "Zure ezarpenetan",
        "grp_user": "Zure aurrezarpenak",
        "grp_other": "Beste inprimagailu baterako",
        "pick_color": "Aldatu filamentu honen kolorea",
        "color_changed": "kolorea aldatuta",
        "color_reset": "itzuli ereduaren kolorera",
        "out_title": "Bihurtutako fitxategiak:",
        "out_beside": "jatorrizko 3MFaren ondoan",
        "out_downloads": "Deskargak karpetan",
        "out_folder": "karpeta honetan",
        "out_ph": "Karpetaren bidea (eskuineko klika karpetan › Kopiatu bide gisa)",
        "out_ok": "Ados",
        "support": "Plugina gustuko duzu? Gonbidatu Dragg kafe batera ☕",
        "copy_link": "Kopiatu esteka",
        "home_sub": "Jaregin fitxategi bat U1aren gainera, edo aukeratu bat Deskargak karpetatik.",
        "say_idle": "Gose naiz.",
        "say_idle2": "Jaregin 3MF bat nire gainera, edo egin klik bat aukeratzeko.",
        "busy2": "Segundo batzuk dena dastatzeko.",
        "say_done": "Goxo-goxoa zegoen!",
        "say_done2": "Beste 3MF bat? Jaregin nire gainera.",
        "mini2": "Hau aurkitu dut ereduan.",
        "recent_sub": "Berrienak lehenik.",
        "edit": "Aldatu",
        "settings": "Ezarpenak",
        "rig_used": "Bihurtutako proiektu guztietan sartzen dira.",
        "rig_sub": "Zutabe bat buru bakoitzeko: bere filamentua eta bere pita.",
        "filament_n": "{0}. filamentua",
        "filament_more": "{0}–{1}. filamentuak",
        "via_ace": "multiACE bidez",
        "k_printer": "Inprimagailua",
        "k_process": "Prozesua",
        "h_plates": "Plakak",
        "h_before": "Bihurtu aurretik",
        "h_map": "Koloreak eta filamentuak",
        "map_sub": "Ereduaren kolore bakoitza filamentu bihurtzen da eta bere kolorea gordetzen du, profila "
                   "edozein dela ere. Profil bat hainbat koloretarako erabil daiteke. Egin klik lagin batean "
                   "kolorea aldatzeko.",
        "map_busy": "U1a plakak, koloreak eta margotzea irakurtzen ari da.",
        "th_plates": "Plakak",
        "need_ace": "{0} filamentu 4 bururentzat: 4tik gora, zure U1ak multiACE behar du.",
        "need_ace2": "Ez duzu multiACErik? Markatu «Fitxategi bat plaka bakoitzeko»: fitxategi bakoitzak bere "
                     "plakaren koloreak baino ez ditu.",
        "all_good": "Ezer berezirik ez: dena prest dago bihurtzeko.",
        "one_per_hint": "{0} fitxategi, bat plaka bakoitzeko",
        "res_title": "Zure proiektua prest dago",
        "res_title_n": "Zure {0} proiektuak prest daude",
        "res_sub": "Zure ezarpenak eta koloreak barruan daude.",
        "h_open": "Ireki Orcan: 3 urrats",
        "open_sub": "Orcak ez dio plugin bati proiektu bat bere kabuz irekitzen uzten.",
        "step_copy": "Kopiatu proiektuaren bidea",
        "step_open": "Orcan: Fitxategia › Proiektua ireki",
        "step_paste": "Itsatsi bidea eta baieztatu",
        "key_enter": "Sartu",
        "orig_kept": "Zure jatorrizko fitxategia ez da aldatzen.",
        "back": "Itzuli koloreetara",
        "again": "Bihurtu beste 3MF bat",
        "cancel": "Utzi",
        "dlg_sub": "Ezarpen hauek bihurtutako proiektu guztietan sartzen dira: inprimagailua, pitak, "
                   "prozesua, plaka eta filamentuak. Multzo bat inprimagailu bakoitzeko.",
        "saved_desc": "Berdin jarraitzen dute ordezkatu arte.",
        "current_desc": "Orcak une honetan erakusten dituenak: Orcarekin batera aldatzen dira.",
        "out_h": "Bihurtutako fitxategiak",
        "dlg_foot": "Zure aukerak hurrengorako gordetzen dira.",
        "close": "Itxi",
        "pn_rest2": "Jaregin 3MF bat nire gainera, edo ireki Orcan: bihurtu behar den esango dizut.",
        "pn_rest2b": "Jaregin 3MF bat nire gainera: zure {0} inprimagailurako prestatuko dut.",
        "pn_zone": "Jaregin 3MF bat hemen",
        "pn_drag": "Jaregin!",
        "pn_drag2": "Hementxe hartzen dut, ez da fitxara joan behar.",
        "pn_zone_drag": "Askatu zure 3MFa",
        "pn_offer": "Ñam!",
        "pn_offer2": "3MF hau ez dago zure {0} inprimagailurako prestatuta.",
        "pn_eat": "Jan",
        "pn_later": "Orain ez",
        "pn_offer_hint": "Bihurtu aurretik profilak aldatu eta koloreak gehi ditzakezu.",
        "pn_chew": "Murtxikatzen…",
        "pn_an_hint": "Egin klik puntu batean kolorea aldatzeko. Dena Munch-3MF fitxan ere ezar daiteke.",
        "pn_pads_edit": "Aukeratu arteka hauetarako filamentua",
        "pn_pads": "arteka libreak",
        "pn_keep_1": "zure bobina",
        "pn_keep_n": "zure bobinak",
        "pn_conv": "Zure proiektua prestatzen…",
        "pn_done": "Prest dago!",
        "pn_done_hint": "Gero {0} (Ctrl+O), itsatsi bidea eta baieztatu.",
        "pn_menu": "Fitxategia › Proiektua ireki",
        "pn_err": "Puaj!",
        "pn_ok": "Ados",
        "pn_h": "Orcak zure inprimagailurako prestatu gabeko 3MF bat irekitzen duenean",
        "pn_mode_panel": "U1a plakaren ondoan agertzen da (Prestatu eta Aurrebista)",
        "pn_mode_notif": "jakinarazpen bat bakarrik",
        "pn_mode_off": "ezer ez",
        "pn_show": "Jarri U1a Prestatu fitxan",
        "pn_shown": "Prestatu eta Aurrebista fitxetan zain dago.",
        "pn_mode_label": "3MF bat prestatuta ez dagoenean:",
        "pn_opt_panel": "hemen agertzen naiz",
        "pn_opt_notif": "jakinarazpen bat",
        "pn_opt_off": "ezer ez",
        "pn_bye": "Ados, ezkutatu egingo naiz.",
        "pn_bye2": "Berriro ekartzeko: Munch-3MF fitxa, Ezarpenak.",
        "when_saved": "gordeta: {1:02d}/{0:02d}, {3:02d}:{4:02d}",
        "cap_saved": "Zure {0} inprimagailuaren ezarpenak gordeta.",
        "cap_current": "Uneko ezarpenak gordeta bihurketarako.",
        "out_saved": "Karpeta gordeta.",
        "err_out_dir": "Ez da karpeta aurkitu: {0}",
        "dest_in": "{0} karpetan",
        "downloads": "Deskargak",
        "out_plate1": "{0} - {2} - plaka {1}.3mf",
        "out_plateN": "{0} - {2} - plakak {1}.3mf",
        "unknown_app": "software ezezaguna",
        "another_slicer": "beste xerratzaile bat",
        "unknown": "ezezaguna",
        "unnamed": "izenik gabea",
        "mix": "nahasketa {0}+{1}",
        "p_analysing": "{0} analizatzen…",
        "p_converting": "Bihurtzen…",
        "p_file": "{0}/{1} fitxategia…",
        "w_cfg_unreadable": "Jatorrizko proiektuaren ezarpenak irakurtezinak dira: ez dira kontuan hartzen.",
        "w_obj_unreadable": "Objektuen ezarpenak irakurtezinak dira: objektuen koloreak ez dira kontuan "
                            "hartzen.",
        "w_mixed_orca": "Proiektuak kolore nahasiak erabiltzen ditu (Orcaren filamentu nahasiak): bakoitza "
                        "kolore solido bihurtzen da, bere filamentuarekin.",
        "w_mixed_fs": "Proiektuak kolore nahasiak erabiltzen ditu (Snapmaker Orca Full Spectrum): bakoitza "
                      "kolore solido bihurtzen da, bere filamentuarekin.",
        "w_paint": "Margotzearen zati bat irakurtezina da: dagoen bezala gordetzen da.",
        "w_paint_max": "{0} kolore baino gehiago: Orcak lehen {0} filamentuekin bakarrik margo dezake.",
        "w_plate": "{0}. plaka «{1}»: {2}.",
        "w_too_big": "handiegia zure oherako ({0:.0f} x {1:.0f} mm)",
        "w_material": "{0}. filamentua ({1}): ereduak {2} nahi du, aukeratutako «{3}» profila {4} da. Aldatu "
                      "Orcan behar izanez gero.",
        "err_not_3mf": "fitxategi hau ez da 3MF bat (artxibo irakurtezina)",
        "err_no_model": "3MF honek ez du 3D eredurik",
        "err_ref_unreadable": "erreferentziazko proiektu irakurtezina ({0})",
        "err_ref_not_orca": "erreferentziazko proiektuak OrcaSlicerretik etorri behar du (aurkitua: {0})",
        "err_sliced": "dagoeneko xerratutako fitxategia da (.gcode.3mf): ez du eredua. Deskargatu jatorrizko "
                      "3MF proiektua.",
        "err_no_part": "ez dago piezarik 3MF honetan",
        "err_profile": "profil ezezaguna: {0}. Analizatu fitxategia berriro",
        "err_no_slot": "{0}. filamentuak ez du artekarik: analizatu fitxategia berriro",
        "err_too_many_extra": "kolore gehigarri gehiegi: gehienez {0} filamentu fitxategi bakoitzeko",
        "err_gone": "ez dago 3MF irekirik: ireki berriro Orcan, edo jaregin nire gainera",
        "err_panel": "OrcaSlicer honek ezin du panela erakutsi (2.5.1 bertsioa edo berriagoa behar da)",
        "err_plates_missing": "planetik kanpo geratutako plakak: {0}",
        "err_not_found": "ez da fitxategia aurkitu: {0}",
        "err_lost": "analisia galdu da: analizatu fitxategia berriro",
        "err_nothing": "ez dago idazteko ezer: egin bihurketa berriro",
        "err_denied": "Orcak sarbidea ukatu du: {0}",
        "err_generic": "Errorea: {0}",
        "err_in_file": "{0}: {1}",
        "err_analyse": "Ezin izan da analizatu: {0}: {1}",
        "err_convert": "Bihurketak huts egin du: {0}",
        "err_storage": "pluginaren biltegiratze-karpeta ez dago erabilgarri",
        "n_foreign": "«{0}»: jatorria {1}{2}. Koloreak eta ezarpenak ez daude zure {3} inprimagailurako "
                     "prestatuta.",
        "n_link": "Prestatu bihurketa Munch-3MF fitxan",
        "n_ready": "«{0}» fitxategiaren bihurketa prest dago: ireki Munch-3MF fitxa.",
        "n_error": "Munch-3MF: {0}",
        "col_black": "beltza",
        "col_white": "zuria",
        "col_lightgrey": "gris argia",
        "col_grey": "grisa",
        "col_darkgrey": "gris iluna",
        "col_brown": "marroia",
        "col_beige": "beixa",
        "col_red": "gorria",
        "col_orange": "laranja",
        "col_yellow": "horia",
        "col_green": "berdea",
        "col_turquoise": "turkesa",
        "col_blue": "urdina",
        "col_purple": "morea",
        "col_pink": "arrosa",
        "col_lightpink": "arrosa argia",
        "grp_system": "Sistemaren aurrezarpenak",
        "w_system": "Zure profiletako bat ere ez da {0}: «{1}» proposatzen dut, zure inprimagailurako Orca "
                    "profil bat. Egiaztatu inprimatu aurretik.",
        "w_no_profile": "Ez dago {0} profilik zure inprimagailurako, ez zureetan ez Orcan: aukeratu antzeko "
                        "bat eta egiaztatu tenperaturak.",
        "err_system_gone": "Ez da «{0}» Orca profila aurkitu: analizatu fitxategia berriro",
        "mem_used": "azken aldiko zure aukera",
        "mem_text": "Kolore baten profila aldatzen duzunean, hurrengoan berriro aukeratuko da kolore eta "
                    "material berarentzat.",
        "mem_count": "Gogoratutako koloreak: {0}.",
        "mem_forget": "Ahaztu nire profil-aukerak",
        "mem_forgot": "Ahaztuta.",
        "sup_keep": "Mantendu egilearen euskarriak",
        "sup_hint": "Bestela, zure ezarpenen euskarriak.",
        "sup_tree": "zuhaitz-euskarriak",
        "sup_normal": "euskarri arruntak",
        "sup_objects": "euskarriak objektu batzuetan",
        "sup_fil": "euskarria: {1} {0}",
        "sup_iface": "interfazea: {1} {0}",
        "err_prusa_sla": "Erretxina-inprimagailu baterako (SLA) PrusaSlicer proiektua: ez dago ezer "
                         "bihurtzeko filamentu-inprimagailu baterako",
        "w_prusa_keys": "Eraman ez diren PrusaSlicerren objektu bakoitzeko ezarpenak: {0}.",
        "need_tpl": "Zure ezarpenak behar ditut: aukeratu Orcan zure inprimagailua eta zure profilak, eta "
                    "egin klik «Gorde Orcaren uneko ezarpenak» botoian.",
        "err_not_fff": "proiektu irekiak ez du filamentu-inprimagailurik (FFF)",
        "badge_ok0": "dagoeneko Orcarako prestatuta",
        "pn_rest2c": "Jaregin 3MF bat nire gainera: zure inprimagailurako prestatuko dut.",
        "pn_offer2g": "3MF hau ez dago zure inprimagailurako prestatuta.",
        "n_foreign0": "«{0}»: jatorria {1}{2}. Koloreak eta ezarpenak ez daude zure inprimagailurako "
                      "prestatuta.",
        "pads_box_one": "{0}. arteka zure kutxako arteka bat da, eta ereduak ez du erabiltzen: bobina "
                        "kargatuta geratzen da, kolorea eta profila zuk aukeratzen dituzu.",
        "pads_box_many": "{0}. eta {1}. artekak zure kutxako artekak dira, eta ereduak ez ditu erabiltzen: "
                         "bobinak kargatuta geratzen dira, koloreak eta profilak zuk aukeratzen dituzu.",
        "need_heads": "{0} filamentu {1} bururentzat: zure {2} inprimagailuak {1} bakarrik har ditzake aldi "
                      "berean.",
        "need_box": "{0} kolore {1} artekarentzat: zure {2} inprimagailuak bobina gehiago behar ditu "
                    "kargatuta (beste kutxa bat).",
        "need_one": "{0} kolore bobina bakarrarentzat: markatu «Dena kolore bakarrean», edo aldatu bobina "
                    "inprimatzean.",
        "need_split": "Markatu «Fitxategi bat plaka bakoitzeko»: fitxategi bakoitzak bere plakaren koloreak "
                      "baino ez ditu.",
        "one_color": "Dena kolore bakarrean",
        "one_color_hint": "Zure inprimagailuak bobina bakarra du: pieza guztiak eta margotzea zure "
                          "filamentuarekin egiten dira.",
        "all_colors": "kolore guztiak ({0})",
        "all_colors_sub": "zure bobinan",
        "nozzle_card": "Pita",
        "nozzle_left": "Ezkerreko pita",
        "nozzle_right": "Eskuineko pita",
        "nozzle_n": "{0}. pita",
        "nozzles_more": "{0}–{1}. pitak",
        "heads_more": "{0}–{1}. buruak",
        "via_more": "buruez haratago",
        "kind_tools": "{0} buru",
        "kind_box": "1 pita, {0} filamentu",
        "kind_multi": "{0} pita, {1} filamentu",
        "kind_single": "1 pita, 1 filamentu",
        "n_filament1": "1 filamentu",
        "rig_sub_box": "Zure filamentuak, zure ezarpenen ordenan (zure kutxaren ordena), eta elikatzen duten "
                       "pita.",
        "rig_sub_multi": "Zure filamentuak, zure ezarpenen ordenan, eta zure {0} pitak.",
        "pick_printer": "Honetarako:",
        "forget_printer": "Kendu",
        "forget_printer_tt": "Ahaztu inprimagailu honen gordetako ezarpenak",
        "printers_hint": "Beste inprimagailu bat? Aukeratu Orcan zure profilekin, eta gorde bere ezarpenak: "
                         "hemen eta fitxan aldatu ahal izango duzu batetik bestera.",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "Aldatu",
        "edit_tt": "Aldatu ezarpen hauek hemen, Orcara itzuli gabe",
        "edit_hint": "Hemen aldatzen duzuna bihurketarako erabiltzen da. Orca ez da ukitzen.",
        "edit_loading": "Zure profilak irakurtzen ari naiz Orcan…",
        "edit_save": "Gorde",
        "edit_color": "Bobinaren kolorea",
        "edit_bed": "Plaka",
        "cap_edited": "Zure {0} inprimagailuaren ezarpenak aldatuta.",
        "when_edited": "aldatuta: {1:02d}/{0:02d}, {3:02d}:{4:02d}",
        "err_edit_stale": "zure ezarpenak aldatu egin dira bitartean: egin klik berriro «Aldatu» botoian",
        "err_edit_gone": "«{0}» profila ez dago jada Orcan",
    },
    "hu": {
        "lang_name": "Magyar",
        "lang_auto": "Automatikus (az Orca nyelve)",
        "lang_title": "A lap nyelve",
        "sub": "bármilyen 3MF → a nyomtatód",
        "lead": "MakerWorld / Bambu Studio, Printables / PrusaSlicer, Snapmaker Orca, más Orca-változatok: "
                "pontosan a modell színei (színenként egy filament), a festés és a tálcák, a <b>te</b> "
                "beállításaiddal.",
        "h_analysis": "Elemzés",
        "h_result": "A fájlok készen állnak",
        "h_tpl": "A beállításaid az átalakításhoz",
        "h_src": "A megevendő 3MF",
        "capture": "Az Orca jelenlegi beállításainak mentése",
        "recent_title": "A legújabb 3MF-ek a Letöltésekben",
        "refresh": "Frissítés",
        "searching": "Keresés…",
        "path_ph": "Vagy illeszd be egy 3MF elérési útját (jobb klikk a fájlon › Másolás elérési útként)",
        "analyse": "Elemzés",
        "browse": "Tallózás…",
        "drop_hint": "Dobj egy 3MF-et az U1-re: éhes.",
        "drop": "Nyamm! Engedd el…",
        "u1_click": "vagy kattints rá egy fájl kiválasztásához",
        "u1_title": "Dobj ide egy 3MF-et, vagy kattints a kiválasztáshoz",
        "u1_chomp": "Ropp!",
        "u1_chew": "Rágom…",
        "u1_burp": "Böff! {0}",
        "u1_spit": "Fúj! Ez nem 3MF.",
        "u1_sick": "Fúj! Ez nem megy le.",
        "tpl_saved": "Mentett beállítások",
        "tpl_current": "Az Orca jelenlegi beállításai",
        "badge_foreign": "a megnyitott projektből",
        "tpl_hint": "Válaszd ki az Orcában a nyomtatódat és a szokásos beállításaidat (fúvókák, folyamat, "
                    "tálca, filamentek), majd kattints a „Mentés” gombra: minden átalakításnál ezeket "
                    "használja.",
        "nozzles": "fúvókák",
        "except": "kivéve",
        "hf": "High flow",
        "std": "Normál",
        "bed_tpei": "Texturált PEI tálca",
        "bed_cool": "Hűvös tálca",
        "bed_eng": "Műszaki tálca",
        "bed_hot": "High Temp tálca",
        "bed_tack": "SuperTack tálca",
        "bed_tcool": "Texturált hűvös tálca",
        "badge_unreadable": "olvashatatlan",
        "badge_sliced": "már szeletelt",
        "badge_todo": "átalakítandó",
        "badge_ok": "már a(z) {0} nyomtatódhoz",
        "color1": "szín",
        "colorN": "szín",
        "color2": "szín",
        "mb": "MB",
        "kb": "KB",
        "ago_now": "épp most",
        "ago_min": "{0} perce",
        "ago_h": "{0} órája",
        "ago_d": "{0} napja",
        "opened_in_orca": "megnyitva az Orcában",
        "no_3mf": "Nincs 3MF itt: {0}.",
        "analysing": "Elemzés…",
        "by": "készítő:",
        "nozzle": "fúvóka",
        "bed": "asztal",
        "plate1": "tálca",
        "plateN": "tálca",
        "plate2": "tálca",
        "one_per_plate": "Tálcánként egy fájl",
        "file_n": "{0}. fájl: ",
        "n_filaments": "{0} filament",
        "th_color": "A modell színe",
        "th_profile": "Filamentprofil",
        "pad_name": "szabad hely",
        "pad_sub": "nincs modellszín",
        "extra_name": "extra szín",
        "extra_sub": "a modell nem használja",
        "extras_note": "Az extra színeket egyik alkatrész sem használja: benne lesznek a projektben, készen "
                       "arra, hogy fests velük vagy átszínezz egy alkatrészt az Orcában.",
        "add_color": "+ Szín hozzáadása",
        "grp_merge": "Összevonás ezzel",
        "merge_split": "szétválasztás",
        "merge_offer": "A(z) {0}. és a(z) {1}. szín egyforma (ugyanaz a szín, ugyanaz az anyag).",
        "merge_do": "Összevonás",
        "merge_btn": "Összevonás",
        "merge_btn_t": "Ez a szín menjen egy másik szín filamentjére",
        "pv_model": "A modell színei",
        "pv_mine": "A te színeid",
        "pv_zoom": "Nagyobb nézet",
        "pv_note": "Előnézet a modell bélyegképe alapján: közel áll a valódi nyomathoz, de nem pontos.",
        "pv_note2": "A Munch-3MF által a modell részeiből rajzolt előnézet: helyes színek, egyszerűsített megjelenítés.",
        "pal_custom": "Egyéni…",
        "mix_btn": "Keverés",
        "mix_btn_t": "Ez a szín a filamentjeid keverésével (váltakozó rétegek)",
        "mix_title": "Keverék ehhez: „{0}”",
        "mix_target": "A modell színe",
        "mix_want": "Kívánt szín",
        "mix_effect": "Eredmény",
        "mix_fils": "Kevert filamentek",
        "mix_add": "+ Filament hozzáadása",
        "mix_rm": "Filament eltávolítása",
        "mix_ratio": "Arányok",
        "mix_grad": "Színátmenet alulról felfelé",
        "mix_grad_s": "színátmenet",
        "mix_dir": "Irány",
        "mix_curve": "Görbe: kattintással pontot adsz hozzá, húzással mozgatod, jobb kattintással törlöd.",
        "mix_line": "Egyenes vonal",
        "mix_per_part": "Színátmenet alkatrészenként",
        "mix_recos": "Javasolt keverékek (a modell színéhez legközelebbi elöl)",
        "mix_same": "Nem ugyanaz az anyag ({0}): válassz azonos anyagú filamenteket.",
        "mix_note": "A szín váltakozó rétegekből jön: főleg az oldalakon látszik.",
        "mix_purge": "A nyomtatódnak csak egy fúvókája van: minden filamentcsere öblít, és a keverék minden rétegben cserél.",
        "mix_ok": "Keverés",
        "mix_of": "{0} keveréke",
        "mix_edit": "módosítás",
        "mix_undo": "visszavonás",
        "mix_prof": "a(z) {0}. filament profilja",
        "mix_used": "a(z) {0}. keverékhez",
        "mix_bad": "A keveréket újra kell csinálni: az egyik filamentje megváltozott.",
        "err_mix": "{0}. filament, keverék: {1}",
        "remove_color": "A szín eltávolítása",
        "max_colors": "legfeljebb {0} filament",
        "color_reset_prof": "vissza a profil színére",
        "warn_material": "a modell {0} anyagot kér, ez a profil {1}",
        "mixed": "kevert szín",
        "same_n": "{0} azonos filament",
        "pads_one": "Az Orca fejenként legalább egy helyet megtart: a(z) {0}. helyet nem használja a modell, "
                    "a színt és a profilt te választod.",
        "pads_many": "Az Orca fejenként legalább egy helyet megtart: a(z) {0}. és {1}. helyet nem használja a "
                     "modell, a színeket és a profilokat te választod.",
        "to_know": "Jó tudni",
        "convert": "Átalakítás",
        "convert_n": "Átalakítás {0} fájlba",
        "created_1": "A fájl ide kerül: {0}. A modell minden színéhez egy filament, a választott profillal.",
        "created_n": "A fájlok ide kerülnek: {0}. A modell minden színéhez egy filament, a választott "
                     "profillal.",
        "converting": "Átalakítás…",
        "copy_path": "Elérési út másolása",
        "copied": "Másolva ✓",
        "open_hint": "Az Orcában: <b>Fájl › Projekt megnyitása</b> (Ctrl+O), illeszd be az elérési utat, és "
                     "erősítsd meg. A beállításaid és a színek már benne vannak.",
        "not_3mf": "Ez nem 3MF-fájl: {0}",
        "too_big": "A fájl túl nagy ahhoz, hogy itt beolvassam ({0}): tedd a Letöltésekbe, vagy illeszd be az "
                   "elérési útját.",
        "reading": "{0} beolvasása ({1}/{2})…",
        "err_upload": "A fájl nem érkezett meg teljesen: dobd ide újra.",
        "grp_slots": "A beállításaidban",
        "grp_user": "A beállításkészleteid",
        "grp_other": "Másik nyomtatóhoz",
        "pick_color": "A filament színének módosítása",
        "color_changed": "szín módosítva",
        "color_reset": "vissza a modell színére",
        "out_title": "Átalakított fájlok:",
        "out_beside": "az eredeti 3MF mellé",
        "out_downloads": "a Letöltésekbe",
        "out_folder": "ebbe a mappába",
        "out_ph": "A mappa elérési útja (jobb klikk a mappán › Másolás elérési útként)",
        "out_ok": "OK",
        "support": "Tetszik a bővítmény? Hívd meg Draggot egy kávéra ☕",
        "copy_link": "Link másolása",
        "home_sub": "Dobj egy fájlt az U1-re, vagy válassz egyet a Letöltésekből.",
        "say_idle": "Éhes vagyok.",
        "say_idle2": "Dobj rám egy 3MF-et, vagy kattints a kiválasztáshoz.",
        "busy2": "Pár másodperc, hogy mindent megkóstoljak.",
        "say_done": "Finom volt!",
        "say_done2": "Még egy 3MF? Dobd rám.",
        "mini2": "Ezt találtam a modellben.",
        "recent_sub": "A legújabbak elöl.",
        "edit": "Módosítás",
        "settings": "Beállítások",
        "rig_used": "Minden átalakított projektbe bekerülnek.",
        "rig_sub": "Fejenként egy oszlop: a filamentje és a fúvókája.",
        "filament_n": "{0}. filament",
        "filament_more": "{0}–{1}. filament",
        "via_ace": "multiACE-en keresztül",
        "k_printer": "Nyomtató",
        "k_process": "Folyamat",
        "h_plates": "Tálcák",
        "h_before": "Átalakítás előtt",
        "h_map": "Színek és filamentek",
        "map_sub": "A modell minden színe egy filament lesz, és megtartja a színét, bármilyen is a profil. "
                   "Egy profil több színhez is használható. Kattints egy színmintára a szín módosításához.",
        "map_busy": "Az U1 olvassa a tálcákat, a színeket és a festést.",
        "th_plates": "Tálcák",
        "need_ace": "{0} filament 4 fejhez: 4 fölött az U1-ednek multiACE kell.",
        "need_ace2": "Nincs multiACE-ed? Jelöld be a „Tálcánként egy fájl” lehetőséget: minden fájlban csak a "
                     "saját tálcája színei lesznek.",
        "all_good": "Semmi különös: minden készen áll az átalakításra.",
        "one_per_hint": "{0} fájl, tálcánként egy",
        "res_title": "Kész a projekted",
        "res_title_n": "Kész a(z) {0} projekted",
        "res_sub": "A beállításaid és a színek benne vannak.",
        "h_open": "Nyisd meg az Orcában: 3 lépés",
        "open_sub": "Az Orca nem engedi, hogy egy bővítmény magától megnyisson egy projektet.",
        "step_copy": "Másold ki a projekt elérési útját",
        "step_open": "Az Orcában: Fájl › Projekt megnyitása",
        "step_paste": "Illeszd be az elérési utat, és erősítsd meg",
        "key_enter": "Enter",
        "orig_kept": "Az eredeti fájlod nem változik.",
        "back": "Vissza a színekhez",
        "again": "Másik 3MF átalakítása",
        "cancel": "Mégse",
        "dlg_sub": "Ezek a beállítások minden átalakított projektbe bekerülnek: nyomtató, fúvókák, folyamat, "
                   "tálca és filamentek. Nyomtatónként egy készlet.",
        "saved_desc": "Ugyanazok maradnak, amíg le nem cseréled őket.",
        "current_desc": "Amiket az Orca most mutat: az Orcával együtt változnak.",
        "out_h": "Átalakított fájlok",
        "dlg_foot": "A választásaidat megjegyzem a következő alkalomra.",
        "close": "Bezárás",
        "pn_rest2": "Dobj rám egy 3MF-et, vagy nyisd meg az Orcában: megmondom, kell-e átalakítani.",
        "pn_rest2b": "Dobj rám egy 3MF-et: előkészítem a(z) {0} nyomtatódhoz.",
        "pn_zone": "Dobj ide egy 3MF-et",
        "pn_drag": "Engedd el!",
        "pn_drag2": "Itt átveszem, nem kell a lapra menned.",
        "pn_zone_drag": "Engedd el a 3MF-et",
        "pn_offer": "Nyamm!",
        "pn_offer2": "Ez a 3MF nincs beállítva a(z) {0} nyomtatódhoz.",
        "pn_eat": "Edd meg",
        "pn_later": "Most nem",
        "pn_offer_hint": "Átalakítás előtt módosíthatod a profilokat, és színeket adhatsz hozzá.",
        "pn_chew": "Rágom…",
        "pn_an_hint": "Kattints egy pöttyre a szín módosításához. Minden a Munch-3MF lapon is beállítható.",
        "pn_pads_edit": "Válassz filamentet ezekhez a helyekhez",
        "pn_pads": "szabad helyek",
        "pn_keep_1": "a tekercsed",
        "pn_keep_n": "a tekercseid",
        "pn_conv": "Készítem a projektedet…",
        "pn_done": "Kész!",
        "pn_done_hint": "Aztán {0} (Ctrl+O), illeszd be az elérési utat, és erősítsd meg.",
        "pn_menu": "Fájl › Projekt megnyitása",
        "pn_err": "Fúj!",
        "pn_ok": "OK",
        "pn_h": "Amikor az Orca olyan 3MF-et nyit meg, amely nincs beállítva a nyomtatódhoz",
        "pn_mode_panel": "az U1 megjelenik a tálca mellett (Előkészítés és Előnézet)",
        "pn_mode_notif": "csak egy értesítés",
        "pn_mode_off": "semmi",
        "pn_show": "Az U1 kitétele az Előkészítésbe",
        "pn_shown": "Az Előkészítésben és az Előnézetben vár.",
        "pn_mode_label": "Ha egy 3MF nincs beállítva:",
        "pn_opt_panel": "itt megjelenek",
        "pn_opt_notif": "egy értesítés",
        "pn_opt_off": "semmi",
        "pn_bye": "Rendben, elbújok.",
        "pn_bye2": "Hogy visszahozz: Munch-3MF lap, Beállítások.",
        "when_saved": "mentve: {2:04d}. {1:02d}. {0:02d}. {3:02d}:{4:02d}",
        "cap_saved": "A(z) {0} nyomtatód beállításai elmentve.",
        "cap_current": "A jelenlegi beállítások elmentve az átalakításhoz.",
        "out_saved": "Mappa elmentve.",
        "err_out_dir": "A mappa nem található: {0}",
        "dest_in": "{0}",
        "downloads": "Letöltések",
        "out_plate1": "{0} - {2} - tálca {1}.3mf",
        "out_plateN": "{0} - {2} - tálcák {1}.3mf",
        "unknown_app": "ismeretlen program",
        "another_slicer": "egy másik szeletelő",
        "unknown": "ismeretlen",
        "unnamed": "névtelen",
        "mix": "keverék {0}+{1}",
        "p_analysing": "{0} elemzése…",
        "p_converting": "Átalakítás…",
        "p_file": "{0}/{1}. fájl…",
        "w_cfg_unreadable": "Az eredeti projekt beállításai olvashatatlanok: figyelmen kívül hagyom őket.",
        "w_obj_unreadable": "Az objektumbeállítások olvashatatlanok: az objektumok színeit figyelmen kívül "
                            "hagyom.",
        "w_mixed_orca": "A projekt kevert színeket használ (az Orca kevert filamentjei): mindegyikből saját "
                        "filamentes egyszínű szín lesz.",
        "w_mixed_fs": "A projekt kevert színeket használ (Snapmaker Orca Full Spectrum): mindegyikből saját "
                      "filamentes egyszínű szín lesz.",
        "w_paint": "A festés egy része olvashatatlan: változatlanul marad.",
        "w_paint_max": "Több mint {0} szín: az Orca csak az első {0} filamenttel tud festeni.",
        "w_plate": "{0}. tálca „{1}”: {2}.",
        "w_too_big": "túl nagy az asztalodhoz ({0:.0f} x {1:.0f} mm)",
        "w_material": "{0}. filament ({1}): a modell {2} anyagot kér, a választott „{3}” profil {4}. Szükség "
                      "esetén módosítsd az Orcában.",
        "err_not_3mf": "ez a fájl nem 3MF (olvashatatlan archívum)",
        "err_no_model": "ebben a 3MF-ben nincs 3D modell",
        "err_ref_unreadable": "olvashatatlan referenciaprojekt ({0})",
        "err_ref_not_orca": "a referenciaprojektnek az OrcaSlicerből kell származnia (talált: {0})",
        "err_sliced": "ez egy már szeletelt fájl (.gcode.3mf): nincs benne a modell. Töltsd le az eredeti "
                      "3MF-projektet.",
        "err_no_part": "ebben a 3MF-ben nincs alkatrész",
        "err_profile": "ismeretlen profil: {0}. Elemezd újra a fájlt",
        "err_no_slot": "a(z) {0}. filamentnek nincs helye: elemezd újra a fájlt",
        "err_too_many_extra": "túl sok extra szín: fájlonként legfeljebb {0} filament",
        "err_gone": "nincs már megnyitott 3MF: nyisd meg újra az Orcában, vagy dobd rám",
        "err_panel": "ez az OrcaSlicer nem tudja megjeleníteni a panelt (2.5.1-es vagy újabb verzió kell)",
        "err_plates_missing": "a tervből kimaradt tálca: {0}",
        "err_not_found": "a fájl nem található: {0}",
        "err_lost": "az elemzés elveszett: elemezd újra a fájlt",
        "err_nothing": "nincs mit kiírni: futtasd újra az átalakítást",
        "err_denied": "Az Orca megtagadta a hozzáférést: {0}",
        "err_generic": "Hiba: {0}",
        "err_in_file": "{0}: {1}",
        "err_analyse": "Nem sikerült elemezni: {0}: {1}",
        "err_convert": "Az átalakítás nem sikerült: {0}",
        "err_storage": "a bővítmény tárolómappája nem érhető el",
        "n_foreign": "„{0}” forrása: {1}{2}. A színek és a beállítások nincsenek a(z) {3} nyomtatódhoz "
                     "igazítva.",
        "n_link": "Az átalakítás előkészítése a Munch-3MF lapon",
        "n_ready": "„{0}” átalakítása kész: nyisd meg a Munch-3MF lapot.",
        "n_error": "Munch-3MF: {0}",
        "col_black": "fekete",
        "col_white": "fehér",
        "col_lightgrey": "világosszürke",
        "col_grey": "szürke",
        "col_darkgrey": "sötétszürke",
        "col_brown": "barna",
        "col_beige": "bézs",
        "col_red": "piros",
        "col_orange": "narancs",
        "col_yellow": "sárga",
        "col_green": "zöld",
        "col_turquoise": "türkiz",
        "col_blue": "kék",
        "col_purple": "lila",
        "col_pink": "rózsaszín",
        "col_lightpink": "világos rózsaszín",
        "grp_system": "Rendszer-beállításkészletek",
        "w_system": "Egyik profilod sem {0}: a(z) „{1}” profilt javaslom, egy Orca-profilt a nyomtatódhoz. "
                    "Nyomtatás előtt ellenőrizd.",
        "w_no_profile": "Nincs {0} profil a nyomtatódhoz, sem a tieid között, sem az Orcában: válassz egy "
                        "hasonlót, és ellenőrizd a hőmérsékleteket.",
        "err_system_gone": "A(z) „{0}” Orca-profil nem található: elemezd újra a fájlt",
        "mem_used": "a legutóbbi választásod",
        "mem_text": "Ha módosítod egy szín profilját, legközelebb ugyanahhoz a színhez és anyaghoz újra azt "
                    "választom.",
        "mem_count": "Megjegyzett színek: {0}.",
        "mem_forget": "Profilválasztásaim elfelejtése",
        "mem_forgot": "Elfelejtve.",
        "sup_keep": "A szerző támaszainak megtartása",
        "sup_hint": "Különben a beállításaid támaszai.",
        "sup_tree": "fa támaszok",
        "sup_normal": "normál támaszok",
        "sup_objects": "támaszok néhány objektumon",
        "sup_fil": "{0} {1} támasz",
        "sup_iface": "{0} {1} támaszfelület",
        "err_prusa_sla": "PrusaSlicer-projekt gyantás (SLA) nyomtatóhoz: filamentes nyomtatóhoz nincs mit "
                         "átalakítani",
        "w_prusa_keys": "Át nem vitt PrusaSlicer objektumbeállítások: {0}.",
        "need_tpl": "Szükségem van a beállításaidra: válaszd ki az Orcában a nyomtatódat és a profiljaidat, "
                    "majd kattints „Az Orca jelenlegi beállításainak mentése” gombra.",
        "err_not_fff": "a megnyitott projektben nincs filamentes (FFF) nyomtató",
        "badge_ok0": "már be van állítva az Orcához",
        "pn_rest2c": "Dobj rám egy 3MF-et: előkészítem a nyomtatódhoz.",
        "pn_offer2g": "Ez a 3MF nincs beállítva a nyomtatódhoz.",
        "n_foreign0": "„{0}” forrása: {1}{2}. A színek és a beállítások nincsenek a nyomtatódhoz igazítva.",
        "pads_box_one": "A(z) {0}. hely a dobozod egyik helye, amelyet a modell nem használ: a tekercs a "
                        "helyén marad, a színt és a profilt te választod.",
        "pads_box_many": "A(z) {0}. és {1}. hely a dobozod helyei, amelyeket a modell nem használ: a "
                         "tekercsek a helyükön maradnak, a színeket és a profilokat te választod.",
        "need_heads": "{0} filament {1} fejhez: a(z) {2} nyomtatódba egyszerre csak {1} fér.",
        "need_box": "{0} szín {1} helyhez: a(z) {2} nyomtatódba több tekercs kell (még egy doboz).",
        "need_one": "{0} szín egyetlen tekercshez: jelöld be a „Minden egy színben” lehetőséget, vagy cserélj "
                    "tekercset nyomtatás közben.",
        "need_split": "Jelöld be a „Tálcánként egy fájl” lehetőséget: minden fájlban csak a saját tálcája "
                      "színei lesznek.",
        "one_color": "Minden egy színben",
        "one_color_hint": "A nyomtatódban egyetlen tekercs van: minden alkatrész és a festés a te "
                          "filamentedre kerül.",
        "all_colors": "minden szín ({0})",
        "all_colors_sub": "a tekercseden",
        "nozzle_card": "Fúvóka",
        "nozzle_left": "Bal fúvóka",
        "nozzle_right": "Jobb fúvóka",
        "nozzle_n": "{0}. fúvóka",
        "nozzles_more": "{0}–{1}. fúvóka",
        "heads_more": "{0}–{1}. fej",
        "via_more": "a fejeken túl",
        "kind_tools": "{0} fej",
        "kind_box": "1 fúvóka, {0} filament",
        "kind_multi": "{0} fúvóka, {1} filament",
        "kind_single": "1 fúvóka, 1 filament",
        "n_filament1": "1 filament",
        "rig_sub_box": "A filamentjeid a beállításaid sorrendjében (a dobozod sorrendje), és a fúvóka, "
                       "amelyet táplálnak.",
        "rig_sub_multi": "A filamentjeid a beállításaid sorrendjében, és a(z) {0} fúvókád.",
        "pick_printer": "Ehhez:",
        "forget_printer": "Eltávolítás",
        "forget_printer_tt": "A nyomtató mentett beállításainak elfelejtése",
        "printers_hint": "Másik nyomtató? Válaszd ki az Orcában a profiljaiddal, és mentsd el a beállításait: "
                         "itt és a lapon válthatsz közöttük.",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "Módosítás",
        "edit_tt": "Ezeknek a beállításoknak a módosítása itt, az Orcába való visszatérés nélkül",
        "edit_hint": "Amit itt módosítasz, az átalakításhoz használjuk. Az Orca nem változik.",
        "edit_loading": "Olvasom a profiljaidat az Orcában…",
        "edit_save": "Mentés",
        "edit_color": "Az orsó színe",
        "edit_bed": "Tálca",
        "cap_edited": "A(z) {0} nyomtatód beállításai módosítva.",
        "when_edited": "módosítva: {2:04d}. {1:02d}. {0:02d}. {3:02d}:{4:02d}",
        "err_edit_stale": "a beállításaid közben megváltoztak: kattints újra a „Módosítás” gombra",
        "err_edit_gone": "a(z) „{0}” profil már nincs az Orcában",
    },
    "ja": {
        "lang_name": "日本語",
        "lang_auto": "自動（Orca の言語）",
        "lang_title": "タブの言語",
        "sub": "どんな 3MF も → あなたのプリンターへ",
        "lead": "MakerWorld / Bambu Studio、Printables / PrusaSlicer、Snapmaker Orca、その他の Orca 派生版：モ"
                "デルの色をそのまま（1 色につき 1 フィラメント）、ペイントとプレートも保ったまま、<b>あなたの"
                "</b>設定で。",
        "h_analysis": "解析",
        "h_result": "ファイルの準備完了",
        "h_tpl": "変換に使う設定",
        "h_src": "食べさせる 3MF",
        "capture": "Orca の現在の設定を保存",
        "recent_title": "ダウンロード内の最新の 3MF",
        "refresh": "更新",
        "searching": "検索中…",
        "path_ph": "または 3MF のパスを貼り付け（ファイルを右クリック › パスのコピー）",
        "analyse": "解析",
        "browse": "参照…",
        "drop_hint": "3MF を U1 にドロップ：お腹がすいています。",
        "drop": "いただきます！ドロップして…",
        "u1_click": "またはクリックしてファイルを選択",
        "u1_title": "ここに 3MF をドロップ、またはクリックして選択",
        "u1_chomp": "ガブッ！",
        "u1_chew": "もぐもぐ…",
        "u1_burp": "げっぷ！{0}",
        "u1_spit": "うえっ！それは 3MF じゃない。",
        "u1_sick": "うえっ！これは飲み込めない。",
        "tpl_saved": "保存した設定",
        "tpl_current": "Orca の現在の設定",
        "badge_foreign": "開いているプロジェクトから",
        "tpl_hint": "Orca でプリンターといつもの設定（ノズル、プロセス、プレート、フィラメント）を選んでから「"
                    "保存」をクリックしてください。すべての変換に使われます。",
        "nozzles": "ノズル",
        "except": "除く",
        "hf": "ハイフロー",
        "std": "標準",
        "bed_tpei": "テクスチャー PEI プレート",
        "bed_cool": "常温プレート",
        "bed_eng": "エンジニアリングプレート",
        "bed_hot": "高温プレート",
        "bed_tack": "SuperTack プレート",
        "bed_tcool": "テクスチャー常温プレート",
        "badge_unreadable": "読み取れません",
        "badge_sliced": "スライス済み",
        "badge_todo": "変換が必要",
        "badge_ok": "すでにあなたの {0} 用",
        "color1": "色",
        "colorN": "色",
        "color2": "色",
        "mb": "MB",
        "kb": "KB",
        "ago_now": "たった今",
        "ago_min": "{0} 分前",
        "ago_h": "{0} 時間前",
        "ago_d": "{0} 日前",
        "opened_in_orca": "Orca で開いています",
        "no_3mf": "{0} に 3MF がありません。",
        "analysing": "解析中…",
        "by": "作者",
        "nozzle": "ノズル",
        "bed": "ベッド",
        "plate1": "プレート",
        "plateN": "プレート",
        "plate2": "プレート",
        "one_per_plate": "プレートごとに 1 ファイル",
        "file_n": "ファイル {0}： ",
        "n_filaments": "フィラメント {0} 本",
        "th_color": "モデルの色",
        "th_profile": "フィラメントプロファイル",
        "pad_name": "空きスロット",
        "pad_sub": "モデルの色なし",
        "extra_name": "追加の色",
        "extra_sub": "モデルでは未使用",
        "extras_note": "追加の色はどのパーツにも使われません。プロジェクトに入るので、Orca でペイントやパーツ"
                       "の色替えに使えます。",
        "add_color": "+ 色を追加",
        "grp_merge": "統合先",
        "merge_split": "分ける",
        "merge_offer": "色 {0} と {1} は同じです（同じ色、同じ材料）。",
        "merge_do": "統合する",
        "merge_btn": "統合",
        "merge_btn_t": "この色を別の色のフィラメントにまとめる",
        "pv_model": "モデルの色",
        "pv_mine": "あなたの色",
        "pv_zoom": "拡大して見る",
        "pv_note": "モデルのサムネイルから作ったプレビュー：実物に近いですが、正確ではありません。",
        "pv_note2": "Munch-3MF がモデルのパーツから描いたプレビュー：色は正確、描画は簡略化されています。",
        "pal_custom": "カスタム…",
        "mix_btn": "ミックス",
        "mix_btn_t": "手持ちのフィラメントを混ぜてこの色を作る（層を交互に重ねる）",
        "mix_title": "「{0}」のミックス",
        "mix_target": "モデルの色",
        "mix_want": "目標の色",
        "mix_effect": "仕上がり",
        "mix_fils": "混ぜるフィラメント",
        "mix_add": "+ フィラメントを追加",
        "mix_rm": "このフィラメントを外す",
        "mix_ratio": "割合",
        "mix_grad": "下から上へのグラデーション",
        "mix_grad_s": "グラデーション",
        "mix_dir": "向き",
        "mix_curve": "カーブ：クリックで点を追加、ドラッグで移動、右クリックで削除。",
        "mix_line": "直線",
        "mix_per_part": "パーツごとにグラデーション",
        "mix_recos": "おすすめのミックス（モデルの色に近い順）",
        "mix_same": "材料が違います（{0}）：同じ材料のフィラメントを選んでください。",
        "mix_note": "色は交互に重なる層から生まれます：主に側面で見えます。",
        "mix_purge": "このプリンターはノズルが1つです：フィラメント交換のたびにパージされ、ミックスは層ごとに交換します。",
        "mix_ok": "ミックス",
        "mix_of": "{0} のミックス",
        "mix_edit": "変更",
        "mix_undo": "元に戻す",
        "mix_prof": "フィラメント {0} のプロファイル",
        "mix_used": "ミックス {0} に使用",
        "mix_bad": "ミックスをやり直してください：フィラメントの1つが変わりました。",
        "err_mix": "フィラメント {0}、ミックス：{1}",
        "remove_color": "この色を削除",
        "max_colors": "最大 {0} フィラメント",
        "color_reset_prof": "プロファイルの色に戻す",
        "warn_material": "モデルは {0} を想定、このプロファイルは {1}",
        "mixed": "混色",
        "same_n": "同じフィラメント {0} 本",
        "pads_one": "Orca はヘッドごとに少なくとも 1 つのスロットを残します。スロット {0} はモデルで使われてい"
                    "ないので、色とプロファイルは自由に選べます。",
        "pads_many": "Orca はヘッドごとに少なくとも 1 つのスロットを残します。スロット {0} と {1} はモデルで使"
                     "われていないので、色とプロファイルは自由に選べます。",
        "to_know": "知っておくこと",
        "convert": "変換",
        "convert_n": "{0} 個のファイルに変換",
        "created_1": "ファイルは{0}作成されます。モデルの色ごとに 1 フィラメント、選んだプロファイルで。",
        "created_n": "ファイルは{0}作成されます。モデルの色ごとに 1 フィラメント、選んだプロファイルで。",
        "converting": "変換中…",
        "copy_path": "パスをコピー",
        "copied": "コピーしました ✓",
        "open_hint": "Orca で：<b>ファイル › プロジェクトを開く</b>（Ctrl+O）、パスを貼り付けて確定。設定と色"
                     "はすでに入っています。",
        "not_3mf": "3MF ファイルではありません：{0}",
        "too_big": "ファイルが大きすぎてここでは読み込めません（{0}）。ダウンロードに置くか、パスを貼り付けて"
                   "ください。",
        "reading": "{0} を読み込み中（{1}/{2}）…",
        "err_upload": "ファイルが全部届きませんでした。もう一度ドロップしてください。",
        "grp_slots": "あなたの設定内",
        "grp_user": "あなたのプリセット",
        "grp_other": "別のプリンター用",
        "pick_color": "このフィラメントの色を変更",
        "color_changed": "色を変更済み",
        "color_reset": "モデルの色に戻す",
        "out_title": "変換したファイル：",
        "out_beside": "元の 3MF の隣",
        "out_downloads": "ダウンロード",
        "out_folder": "このフォルダー",
        "out_ph": "フォルダーのパス（フォルダーを右クリック › パスのコピー）",
        "out_ok": "OK",
        "support": "プラグインが気に入りましたか？Dragg にコーヒーを ☕",
        "copy_link": "リンクをコピー",
        "home_sub": "ファイルを U1 にドロップするか、ダウンロードから選んでください。",
        "say_idle": "お腹すいた。",
        "say_idle2": "3MF をドロップするか、クリックして選んでね。",
        "busy2": "全部味わうのに数秒ちょうだい。",
        "say_done": "おいしかった！",
        "say_done2": "次の 3MF は？ドロップしてね。",
        "mini2": "モデルの中に見つけたものです。",
        "recent_sub": "新しい順。",
        "edit": "変更",
        "settings": "設定",
        "rig_used": "変換したすべてのプロジェクトに入ります。",
        "rig_sub": "ヘッドごとに 1 列：そのフィラメントとノズル。",
        "filament_n": "フィラメント {0}",
        "filament_more": "フィラメント {0}〜{1}",
        "via_ace": "multiACE 経由",
        "k_printer": "プリンター",
        "k_process": "プロセス",
        "h_plates": "プレート",
        "h_before": "変換の前に",
        "h_map": "色とフィラメント",
        "map_sub": "モデルの各色は 1 本のフィラメントになり、プロファイルに関係なくその色を保ちます。1 つのプ"
                   "ロファイルを複数の色に使えます。色見本をクリックすると色を変更できます。",
        "map_busy": "U1 がプレート、色、ペイントを読み込んでいます。",
        "th_plates": "プレート",
        "need_ace": "4 ヘッドに対してフィラメント {0} 本：4 本を超えると U1 には multiACE が必要です。",
        "need_ace2": "multiACE がない？「プレートごとに 1 ファイル」にチェック：各ファイルにはそのプレートの色"
                     "だけが入ります。",
        "all_good": "特に問題なし：変換の準備ができています。",
        "one_per_hint": "{0} ファイル、プレートごとに 1 つ",
        "res_title": "プロジェクトの準備ができました",
        "res_title_n": "{0} 個のプロジェクトの準備ができました",
        "res_sub": "設定と色が入っています。",
        "h_open": "Orca で開く：3 ステップ",
        "open_sub": "Orca ではプラグインが自分でプロジェクトを開くことはできません。",
        "step_copy": "プロジェクトのパスをコピー",
        "step_open": "Orca で：ファイル › プロジェクトを開く",
        "step_paste": "パスを貼り付けて確定",
        "key_enter": "Enter",
        "orig_kept": "元のファイルは変更されません。",
        "back": "色に戻る",
        "again": "別の 3MF を変換",
        "cancel": "キャンセル",
        "dlg_sub": "この設定は変換したすべてのプロジェクトに入ります：プリンター、ノズル、プロセス、プレート、"
                   "フィラメント。プリンターごとに 1 セット。",
        "saved_desc": "置き換えるまで変わりません。",
        "current_desc": "今 Orca に表示されている設定：Orca に合わせて変わります。",
        "out_h": "変換したファイル",
        "dlg_foot": "選択は次回のために保存されます。",
        "close": "閉じる",
        "pn_rest2": "3MF をドロップするか、Orca で開いてね：変換が必要か教えるよ。",
        "pn_rest2b": "3MF をドロップしてね：あなたの {0} 用に準備するよ。",
        "pn_zone": "ここに 3MF をドロップ",
        "pn_drag": "ドロップして！",
        "pn_drag2": "ここで受け取るよ、タブに行かなくて大丈夫。",
        "pn_zone_drag": "3MF を離して",
        "pn_offer": "いただきます！",
        "pn_offer2": "この 3MF はあなたの {0} 用に設定されていません。",
        "pn_eat": "食べる",
        "pn_later": "今はしない",
        "pn_offer_hint": "変換の前にプロファイルを変えたり色を追加したりできます。",
        "pn_chew": "もぐもぐ…",
        "pn_an_hint": "点をクリックすると色を変更できます。すべて Munch-3MF タブでも設定できます。",
        "pn_pads_edit": "これらのスロットのフィラメントを選択",
        "pn_pads": "空きスロット",
        "pn_keep_1": "あなたのスプール",
        "pn_keep_n": "あなたのスプール",
        "pn_conv": "プロジェクトを作成中…",
        "pn_done": "できたよ！",
        "pn_done_hint": "次に {0}（Ctrl+O）、パスを貼り付けて確定。",
        "pn_menu": "ファイル › プロジェクトを開く",
        "pn_err": "うえっ！",
        "pn_ok": "OK",
        "pn_h": "Orca があなたのプリンター用に設定されていない 3MF を開いたとき",
        "pn_mode_panel": "U1 がプレートの横に現れる（準備とプレビュー）",
        "pn_mode_notif": "通知のみ",
        "pn_mode_off": "何もしない",
        "pn_show": "U1 を準備画面に置く",
        "pn_shown": "準備とプレビューで待っています。",
        "pn_mode_label": "3MF が設定されていないとき：",
        "pn_opt_panel": "ここに現れる",
        "pn_opt_notif": "通知",
        "pn_opt_off": "何もしない",
        "pn_bye": "わかった、隠れるね。",
        "pn_bye2": "呼び戻すには：Munch-3MF タブ、設定。",
        "when_saved": "{2:04d}/{1:02d}/{0:02d} {3:02d}:{4:02d} に保存",
        "cap_saved": "あなたの {0} の設定を保存しました。",
        "cap_current": "現在の設定を変換用に保存しました。",
        "out_saved": "フォルダーを保存しました。",
        "err_out_dir": "フォルダーが見つかりません：{0}",
        "dest_in": "{0}に",
        "downloads": "ダウンロード",
        "out_plate1": "{0} - {2} - プレート {1}.3mf",
        "out_plateN": "{0} - {2} - プレート {1}.3mf",
        "unknown_app": "不明なソフトウェア",
        "another_slicer": "別のスライサー",
        "unknown": "不明",
        "unnamed": "名前なし",
        "mix": "混色 {0}+{1}",
        "p_analysing": "{0} を解析中…",
        "p_converting": "変換中…",
        "p_file": "ファイル {0}/{1}…",
        "w_cfg_unreadable": "元のプロジェクトの設定が読み取れないため、無視します。",
        "w_obj_unreadable": "オブジェクトの設定が読み取れないため、オブジェクトの色は無視します。",
        "w_mixed_orca": "プロジェクトは混色（Orca の混合フィラメント）を使っています：それぞれ単色になり、専用"
                        "のフィラメントになります。",
        "w_mixed_fs": "プロジェクトは混色（Snapmaker Orca Full Spectrum）を使っています：それぞれ単色になり、"
                      "専用のフィラメントになります。",
        "w_paint": "ペイントの一部が読み取れないため、そのまま残します。",
        "w_paint_max": "{0} 色を超えています：Orca は最初の {0} フィラメントでしかペイントできません。",
        "w_plate": "プレート {0}「{1}」：{2}。",
        "w_too_big": "ベッドに対して大きすぎます（{0:.0f} x {1:.0f} mm）",
        "w_material": "フィラメント {0}（{1}）：モデルは {2} を想定、選んだプロファイル「{3}」は {4} です。必"
                      "要なら Orca で変更してください。",
        "err_not_3mf": "このファイルは 3MF ではありません（アーカイブが読み取れません）",
        "err_no_model": "この 3MF には 3D モデルがありません",
        "err_ref_unreadable": "参照プロジェクトが読み取れません（{0}）",
        "err_ref_not_orca": "参照プロジェクトは OrcaSlicer のものである必要があります（検出：{0}）",
        "err_sliced": "スライス済みのファイル（.gcode.3mf）です：モデルは入っていません。元の 3MF プロジェクト"
                      "をダウンロードしてください。",
        "err_no_part": "この 3MF にはパーツがありません",
        "err_profile": "不明なプロファイル {0}：もう一度ファイルを解析してください",
        "err_no_slot": "フィラメント {0} にスロットがありません：もう一度ファイルを解析してください",
        "err_too_many_extra": "追加の色が多すぎます：1 ファイルにつき最大 {0} フィラメント",
        "err_gone": "開いている 3MF がありません：Orca でもう一度開くか、ドロップしてください",
        "err_panel": "この OrcaSlicer ではパネルを表示できません（バージョン 2.5.1 以降が必要）",
        "err_plates_missing": "プレート {0} がプランから漏れています",
        "err_not_found": "ファイルが見つかりません：{0}",
        "err_lost": "解析が失われました：もう一度ファイルを解析してください",
        "err_nothing": "書き込むものがありません：もう一度変換してください",
        "err_denied": "Orca によりアクセスが拒否されました：{0}",
        "err_generic": "エラー：{0}",
        "err_in_file": "{0}：{1}",
        "err_analyse": "{0} を解析できませんでした：{1}",
        "err_convert": "変換に失敗しました：{0}",
        "err_storage": "プラグインの保存フォルダーが使えません",
        "n_foreign": "「{0}」は {1}{2} から来たファイルです：色と設定があなたの {3} 用になっていません。",
        "n_link": "Munch-3MF タブで変換を準備",
        "n_ready": "「{0}」の変換の準備ができました：Munch-3MF タブを開いてください。",
        "n_error": "Munch-3MF：{0}",
        "col_black": "黒",
        "col_white": "白",
        "col_lightgrey": "ライトグレー",
        "col_grey": "グレー",
        "col_darkgrey": "ダークグレー",
        "col_brown": "茶",
        "col_beige": "ベージュ",
        "col_red": "赤",
        "col_orange": "オレンジ",
        "col_yellow": "黄",
        "col_green": "緑",
        "col_turquoise": "ターコイズ",
        "col_blue": "青",
        "col_purple": "紫",
        "col_pink": "ピンク",
        "col_lightpink": "ライトピンク",
        "grp_system": "システムプリセット",
        "w_system": "{0} のプロファイルがありません：あなたのプリンター用の Orca のプロファイル「{1}」を提案し"
                    "ます。印刷前に確認してください。",
        "w_no_profile": "あなたのプリンター用の {0} プロファイルが、あなたのものにも Orca にもありません：近い"
                        "ものを選んで温度を確認してください。",
        "err_system_gone": "Orca のプロファイル「{0}」が見つかりません：もう一度ファイルを解析してください",
        "mem_used": "前回のあなたの選択",
        "mem_text": "色のプロファイルを変えると、次回も同じ色と材料には同じプロファイルが選ばれます。",
        "mem_count": "記憶した色：{0}。",
        "mem_forget": "プロファイルの選択を忘れる",
        "mem_forgot": "忘れました。",
        "sup_keep": "作者のサポートを残す",
        "sup_hint": "そうでなければ、あなたの設定のサポート。",
        "sup_tree": "ツリーサポート",
        "sup_normal": "通常サポート",
        "sup_objects": "一部のオブジェクトにサポート",
        "sup_fil": "{0} {1} のサポート",
        "sup_iface": "{0} {1} のサポート接触面",
        "err_prusa_sla": "レジン（SLA）プリンター用の PrusaSlicer プロジェクト：フィラメントプリンター用に変換"
                         "するものはありません",
        "w_prusa_keys": "引き継がれない PrusaSlicer のオブジェクト設定：{0}。",
        "need_tpl": "あなたの設定が必要です：Orca でプリンターとプロファイルを選んでから「Orca の現在の設定を"
                    "保存」をクリックしてください。",
        "err_not_fff": "開いているプロジェクトにフィラメント（FFF）プリンターがありません",
        "badge_ok0": "すでに Orca 用に設定済み",
        "pn_rest2c": "3MF をドロップしてね：あなたのプリンター用に準備するよ。",
        "pn_offer2g": "この 3MF はあなたのプリンター用に設定されていません。",
        "n_foreign0": "「{0}」は {1}{2} から来たファイルです：色と設定があなたのプリンター用になっていません。",
        "pads_box_one": "スロット {0} はボックスのうちモデルが使わないスロットです：スプールはそのまま、色とプ"
                        "ロファイルは自由に選べます。",
        "pads_box_many": "スロット {0} と {1} はボックスのうちモデルが使わないスロットです：スプールはそのまま"
                         "、色とプロファイルは自由に選べます。",
        "need_heads": "{1} ヘッドに対してフィラメント {0} 本：あなたの {2} は一度に {1} 本までです。",
        "need_box": "{1} スロットに対して {0} 色：あなたの {2} にはもっとスプールが必要です（ボックスをもう 1 "
                    "台）。",
        "need_one": "1 本のスプールに {0} 色：「すべて 1 色で」にチェックするか、印刷中にスプールを交換してく"
                    "ださい。",
        "need_split": "「プレートごとに 1 ファイル」にチェック：各ファイルにはそのプレートの色だけが入ります。",
        "one_color": "すべて 1 色で",
        "one_color_hint": "プリンターのスプールは 1 本：すべてのパーツとペイントをあなたのフィラメントで。",
        "all_colors": "すべての色（{0}）",
        "all_colors_sub": "あなたのスプールで",
        "nozzle_card": "ノズル",
        "nozzle_left": "左ノズル",
        "nozzle_right": "右ノズル",
        "nozzle_n": "ノズル {0}",
        "nozzles_more": "ノズル {0}〜{1}",
        "heads_more": "ヘッド {0}〜{1}",
        "via_more": "ヘッド数を超える分",
        "kind_tools": "{0} ヘッド",
        "kind_box": "ノズル 1 本、フィラメント {0} 本",
        "kind_multi": "ノズル {0} 本、フィラメント {1} 本",
        "kind_single": "ノズル 1 本、フィラメント 1 本",
        "n_filament1": "フィラメント 1 本",
        "rig_sub_box": "あなたのフィラメント（設定の順番 = ボックスの順番）と、それが入るノズル。",
        "rig_sub_multi": "あなたのフィラメント（設定の順番）と、{0} 本のノズル。",
        "pick_printer": "対象",
        "forget_printer": "削除",
        "forget_printer_tt": "このプリンターの保存済み設定を忘れる",
        "printers_hint": "別のプリンター？Orca でそのプリンターとプロファイルを選んで設定を保存すれば、ここで"
                         "もタブでも切り替えられます。",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "編集",
        "edit_tt": "Orca に戻らずに、ここでこの設定を変更します",
        "edit_hint": "ここで変更した内容は変換に使われます。Orca 自体は変更されません。",
        "edit_loading": "Orca のプロファイルを読み込んでいます…",
        "edit_save": "保存",
        "edit_color": "スプールの色",
        "edit_bed": "プレート",
        "cap_edited": "あなたの {0} の設定を変更しました。",
        "when_edited": "{2:04d}/{1:02d}/{0:02d} {3:02d}:{4:02d} に変更",
        "err_edit_stale": "その間に設定が変わりました：もう一度「編集」をクリックしてください",
        "err_edit_gone": "プロファイル「{0}」は Orca にもうありません",
    },
    "ko": {
        "lang_name": "한국어",
        "lang_auto": "자동 (Orca 언어)",
        "lang_title": "탭 언어",
        "sub": "어떤 3MF든 → 내 프린터로",
        "lead": "MakerWorld / Bambu Studio, Printables / PrusaSlicer, Snapmaker Orca, 그 밖의 Orca 계열: 모델"
                "의 색을 그대로(색 하나에 필라멘트 하나), 칠하기와 플레이트도 그대로, <b>내</b> 설정으로.",
        "h_analysis": "분석",
        "h_result": "파일 준비 완료",
        "h_tpl": "변환에 쓸 설정",
        "h_src": "먹일 3MF",
        "capture": "Orca의 현재 설정 저장",
        "recent_title": "다운로드 폴더의 최신 3MF",
        "refresh": "새로 고침",
        "searching": "찾는 중…",
        "path_ph": "또는 3MF 경로 붙여넣기 (파일을 마우스 오른쪽 클릭 › 경로로 복사)",
        "analyse": "분석",
        "browse": "찾아보기…",
        "drop_hint": "3MF를 U1에 끌어다 놓으세요: 배가 고파요.",
        "drop": "냠! 놓아 주세요…",
        "u1_click": "또는 클릭해서 파일 선택",
        "u1_title": "여기에 3MF를 놓거나 클릭해서 선택",
        "u1_chomp": "와작!",
        "u1_chew": "냠냠 씹는 중…",
        "u1_burp": "꺼억! {0}",
        "u1_spit": "퉤! 3MF가 아니에요.",
        "u1_sick": "퉤! 이건 못 삼키겠어요.",
        "tpl_saved": "저장한 설정",
        "tpl_current": "Orca의 현재 설정",
        "badge_foreign": "열려 있는 프로젝트에서",
        "tpl_hint": "Orca에서 프린터와 평소 설정(노즐, 프로세스, 플레이트, 필라멘트)을 고른 다음 “저장”을 클릭"
                    "하세요. 모든 변환에 쓰입니다.",
        "nozzles": "노즐",
        "except": "제외",
        "hf": "하이 플로우",
        "std": "표준",
        "bed_tpei": "텍스처 PEI 플레이트",
        "bed_cool": "쿨 플레이트",
        "bed_eng": "엔지니어링 플레이트",
        "bed_hot": "고온 플레이트",
        "bed_tack": "SuperTack 플레이트",
        "bed_tcool": "텍스처 쿨 플레이트",
        "badge_unreadable": "읽을 수 없음",
        "badge_sliced": "이미 슬라이스됨",
        "badge_todo": "변환 필요",
        "badge_ok": "이미 내 {0}용",
        "color1": "색",
        "colorN": "색",
        "color2": "색",
        "mb": "MB",
        "kb": "KB",
        "ago_now": "방금",
        "ago_min": "{0}분 전",
        "ago_h": "{0}시간 전",
        "ago_d": "{0}일 전",
        "opened_in_orca": "Orca에서 열림",
        "no_3mf": "{0}에 3MF가 없습니다.",
        "analysing": "분석 중…",
        "by": "제작자",
        "nozzle": "노즐",
        "bed": "베드",
        "plate1": "플레이트",
        "plateN": "플레이트",
        "plate2": "플레이트",
        "one_per_plate": "플레이트마다 파일 하나",
        "file_n": "파일 {0}: ",
        "n_filaments": "필라멘트 {0}개",
        "th_color": "모델 색",
        "th_profile": "필라멘트 프로필",
        "pad_name": "빈 슬롯",
        "pad_sub": "모델 색 없음",
        "extra_name": "추가 색",
        "extra_sub": "모델에서 쓰지 않음",
        "extras_note": "추가 색은 어떤 부품에도 쓰이지 않습니다. 프로젝트에 들어가 있어서 Orca에서 칠하거나 부"
                       "품 색을 바꿀 때 쓸 수 있습니다.",
        "add_color": "+ 색 추가",
        "grp_merge": "다음 색과 합치기",
        "merge_split": "나누기",
        "merge_offer": "{0}번 색과 {1}번 색이 같아요 (같은 색, 같은 재료).",
        "merge_do": "합치기",
        "merge_btn": "합치기",
        "merge_btn_t": "이 색을 다른 색의 필라멘트에 넣기",
        "pv_model": "모델 색",
        "pv_mine": "내 색",
        "pv_zoom": "크게 보기",
        "pv_note": "모델 썸네일로 만든 미리보기: 실제 출력물과 비슷하지만 정확하지는 않습니다.",
        "pv_note2": "Munch-3MF가 모델의 파트로 그린 미리보기: 색은 정확하고, 그림은 단순화되어 있습니다.",
        "pal_custom": "사용자 지정…",
        "mix_btn": "혼합",
        "mix_btn_t": "가진 필라멘트를 섞어 이 색을 만들기 (번갈아 쌓는 레이어)",
        "mix_title": "'{0}' 혼합",
        "mix_target": "모델 색",
        "mix_want": "원하는 색",
        "mix_effect": "결과",
        "mix_fils": "섞을 필라멘트",
        "mix_add": "+ 필라멘트 추가",
        "mix_rm": "이 필라멘트 빼기",
        "mix_ratio": "비율",
        "mix_grad": "아래에서 위로 그라데이션",
        "mix_grad_s": "그라데이션",
        "mix_dir": "방향",
        "mix_curve": "곡선: 클릭하면 점 추가, 끌어서 이동, 오른쪽 클릭으로 삭제.",
        "mix_line": "직선",
        "mix_per_part": "부품마다 그라데이션",
        "mix_recos": "추천 혼합 (모델 색에 가까운 순)",
        "mix_same": "재료가 다릅니다 ({0}): 같은 재료의 필라멘트를 고르세요.",
        "mix_note": "색은 번갈아 쌓인 레이어에서 나옵니다: 주로 옆면에서 보입니다.",
        "mix_purge": "프린터에 노즐이 하나뿐입니다: 필라멘트를 바꿀 때마다 퍼지하며, 혼합은 레이어마다 바꿉니다.",
        "mix_ok": "혼합",
        "mix_of": "{0} 혼합",
        "mix_edit": "수정",
        "mix_undo": "되돌리기",
        "mix_prof": "필라멘트 {0}의 프로필",
        "mix_used": "혼합 {0}에 사용",
        "mix_bad": "혼합을 다시 해야 합니다: 필라멘트 중 하나가 바뀌었습니다.",
        "err_mix": "필라멘트 {0}, 혼합: {1}",
        "remove_color": "이 색 제거",
        "max_colors": "최대 필라멘트 {0}개",
        "color_reset_prof": "프로필 색으로 되돌리기",
        "warn_material": "모델은 {0}, 이 프로필은 {1}",
        "mixed": "혼합 색",
        "same_n": "같은 필라멘트 {0}개",
        "pads_one": "Orca는 헤드마다 슬롯을 하나 이상 남겨 둡니다: 슬롯 {0}은(는) 모델에서 쓰지 않으니 색과 프"
                    "로필은 마음대로 고르세요.",
        "pads_many": "Orca는 헤드마다 슬롯을 하나 이상 남겨 둡니다: 슬롯 {0}과(와) {1}은(는) 모델에서 쓰지 않"
                     "으니 색과 프로필은 마음대로 고르세요.",
        "to_know": "알아 둘 점",
        "convert": "변환",
        "convert_n": "파일 {0}개로 변환",
        "created_1": "파일은 {0} 만들어집니다. 모델 색마다 필라멘트 하나, 고른 프로필로.",
        "created_n": "파일들은 {0} 만들어집니다. 모델 색마다 필라멘트 하나, 고른 프로필로.",
        "converting": "변환 중…",
        "copy_path": "경로 복사",
        "copied": "복사됨 ✓",
        "open_hint": "Orca에서: <b>파일 › 프로젝트 열기</b>(Ctrl+O), 경로를 붙여넣고 확인하세요. 설정과 색이 "
                     "이미 들어 있습니다.",
        "not_3mf": "3MF 파일이 아닙니다: {0}",
        "too_big": "파일이 너무 커서 여기서 읽을 수 없습니다({0}): 다운로드 폴더에 넣거나 경로를 붙여넣으세요.",
        "reading": "{0} 읽는 중({1}/{2})…",
        "err_upload": "파일이 다 도착하지 않았습니다: 다시 끌어다 놓으세요.",
        "grp_slots": "내 설정에서",
        "grp_user": "내 사전 설정",
        "grp_other": "다른 프린터용",
        "pick_color": "이 필라멘트의 색 바꾸기",
        "color_changed": "색 바뀜",
        "color_reset": "모델 색으로 되돌리기",
        "out_title": "변환된 파일:",
        "out_beside": "원래 3MF 옆에",
        "out_downloads": "다운로드 폴더에",
        "out_folder": "이 폴더에",
        "out_ph": "폴더 경로 (폴더를 마우스 오른쪽 클릭 › 경로로 복사)",
        "out_ok": "확인",
        "support": "플러그인이 마음에 드나요? Dragg에게 커피 한 잔 ☕",
        "copy_link": "링크 복사",
        "home_sub": "파일을 U1에 끌어다 놓거나 다운로드 폴더에서 고르세요.",
        "say_idle": "배고파요.",
        "say_idle2": "3MF를 저한테 놓거나, 클릭해서 골라 주세요.",
        "busy2": "전부 맛보는 데 몇 초만 주세요.",
        "say_done": "맛있었어요!",
        "say_done2": "다른 3MF도 있나요? 저한테 놓아 주세요.",
        "mini2": "모델에서 찾은 것들이에요.",
        "recent_sub": "최신순.",
        "edit": "변경",
        "settings": "설정",
        "rig_used": "변환된 모든 프로젝트에 들어갑니다.",
        "rig_sub": "헤드마다 한 열: 필라멘트와 노즐.",
        "filament_n": "필라멘트 {0}",
        "filament_more": "필라멘트 {0}~{1}",
        "via_ace": "multiACE 경유",
        "k_printer": "프린터",
        "k_process": "프로세스",
        "h_plates": "플레이트",
        "h_before": "변환하기 전에",
        "h_map": "색과 필라멘트",
        "map_sub": "모델의 색마다 필라멘트가 하나씩 되고, 프로필과 상관없이 그 색을 유지합니다. 프로필 하나를 "
                   "여러 색에 쓸 수 있습니다. 색 견본을 클릭하면 색을 바꿀 수 있습니다.",
        "map_busy": "U1이 플레이트, 색, 칠하기를 읽고 있어요.",
        "th_plates": "플레이트",
        "need_ace": "헤드 4개에 필라멘트 {0}개: 4개가 넘으면 U1에는 multiACE가 필요합니다.",
        "need_ace2": "multiACE가 없나요? “플레이트마다 파일 하나”를 체크하세요: 각 파일에는 그 플레이트의 색만"
                     " 들어갑니다.",
        "all_good": "특별한 점 없음: 변환할 준비가 다 됐어요.",
        "one_per_hint": "파일 {0}개, 플레이트마다 하나",
        "res_title": "프로젝트가 준비됐어요",
        "res_title_n": "프로젝트 {0}개가 준비됐어요",
        "res_sub": "설정과 색이 들어 있습니다.",
        "h_open": "Orca에서 열기: 3단계",
        "open_sub": "Orca에서는 플러그인이 직접 프로젝트를 열 수 없습니다.",
        "step_copy": "프로젝트 경로 복사",
        "step_open": "Orca에서: 파일 › 프로젝트 열기",
        "step_paste": "경로를 붙여넣고 확인",
        "key_enter": "Enter",
        "orig_kept": "원본 파일은 바뀌지 않습니다.",
        "back": "색으로 돌아가기",
        "again": "다른 3MF 변환",
        "cancel": "취소",
        "dlg_sub": "이 설정은 변환된 모든 프로젝트에 들어갑니다: 프린터, 노즐, 프로세스, 플레이트, 필라멘트. "
                   "프린터마다 한 세트.",
        "saved_desc": "바꿀 때까지 그대로 유지됩니다.",
        "current_desc": "지금 Orca에 보이는 설정: Orca와 함께 바뀝니다.",
        "out_h": "변환된 파일",
        "dlg_foot": "선택한 내용은 다음에도 유지됩니다.",
        "close": "닫기",
        "pn_rest2": "3MF를 저한테 놓거나 Orca에서 여세요: 변환이 필요한지 알려 드릴게요.",
        "pn_rest2b": "3MF를 저한테 놓으세요: 내 {0}에 맞게 준비할게요.",
        "pn_zone": "여기에 3MF를 놓으세요",
        "pn_drag": "놓으세요!",
        "pn_drag2": "여기서 바로 받을게요, 탭으로 갈 필요 없어요.",
        "pn_zone_drag": "3MF를 놓으세요",
        "pn_offer": "냠!",
        "pn_offer2": "이 3MF는 내 {0}에 맞게 설정되어 있지 않아요.",
        "pn_eat": "먹기",
        "pn_later": "나중에",
        "pn_offer_hint": "변환하기 전에 프로필을 바꾸고 색을 추가할 수 있어요.",
        "pn_chew": "냠냠 씹는 중…",
        "pn_an_hint": "점을 클릭하면 색을 바꿀 수 있어요. 모든 것은 Munch-3MF 탭에서도 설정할 수 있어요.",
        "pn_pads_edit": "이 슬롯들의 필라멘트 고르기",
        "pn_pads": "빈 슬롯",
        "pn_keep_1": "내 스풀",
        "pn_keep_n": "내 스풀",
        "pn_conv": "프로젝트 만드는 중…",
        "pn_done": "다 됐어요!",
        "pn_done_hint": "그다음 {0}(Ctrl+O), 경로를 붙여넣고 확인하세요.",
        "pn_menu": "파일 › 프로젝트 열기",
        "pn_err": "퉤!",
        "pn_ok": "확인",
        "pn_h": "Orca가 내 프린터에 맞지 않는 3MF를 열 때",
        "pn_mode_panel": "U1이 플레이트 옆에 나타남 (준비 하기와 미리 보기)",
        "pn_mode_notif": "알림만",
        "pn_mode_off": "아무것도 안 함",
        "pn_show": "U1을 준비 하기 화면에 두기",
        "pn_shown": "준비 하기와 미리 보기 화면에서 기다리고 있어요.",
        "pn_mode_label": "3MF가 설정되어 있지 않을 때:",
        "pn_opt_panel": "여기에 나타나기",
        "pn_opt_notif": "알림",
        "pn_opt_off": "아무것도 안 함",
        "pn_bye": "알겠어요, 숨을게요.",
        "pn_bye2": "다시 부르려면: Munch-3MF 탭, 설정.",
        "when_saved": "{2:04d}-{1:02d}-{0:02d} {3:02d}:{4:02d}에 저장됨",
        "cap_saved": "내 {0}의 설정을 저장했습니다.",
        "cap_current": "현재 설정을 변환용으로 저장했습니다.",
        "out_saved": "폴더를 저장했습니다.",
        "err_out_dir": "폴더를 찾을 수 없습니다: {0}",
        "dest_in": "{0}에",
        "downloads": "다운로드",
        "out_plate1": "{0} - {2} - 플레이트 {1}.3mf",
        "out_plateN": "{0} - {2} - 플레이트 {1}.3mf",
        "unknown_app": "알 수 없는 소프트웨어",
        "another_slicer": "다른 슬라이서",
        "unknown": "알 수 없음",
        "unnamed": "이름 없음",
        "mix": "혼합 {0}+{1}",
        "p_analysing": "{0} 분석 중…",
        "p_converting": "변환 중…",
        "p_file": "파일 {0}/{1}…",
        "w_cfg_unreadable": "원래 프로젝트의 설정을 읽을 수 없어 무시합니다.",
        "w_obj_unreadable": "객체 설정을 읽을 수 없어 객체 색을 무시합니다.",
        "w_mixed_orca": "프로젝트가 혼합 색(Orca 혼합 필라멘트)을 씁니다: 각각 단색이 되어 자기 필라멘트를 갖"
                        "습니다.",
        "w_mixed_fs": "프로젝트가 혼합 색(Snapmaker Orca Full Spectrum)을 씁니다: 각각 단색이 되어 자기 필라멘"
                      "트를 갖습니다.",
        "w_paint": "칠하기 일부를 읽을 수 없어 그대로 둡니다.",
        "w_paint_max": "{0}색 초과: Orca는 처음 {0}개 필라멘트로만 칠할 수 있습니다.",
        "w_plate": "플레이트 {0} “{1}”: {2}.",
        "w_too_big": "베드에 비해 너무 큼({0:.0f} x {1:.0f} mm)",
        "w_material": "필라멘트 {0}({1}): 모델은 {2}, 고른 프로필 “{3}”은(는) {4}입니다. 필요하면 Orca에서 바"
                      "꾸세요.",
        "err_not_3mf": "이 파일은 3MF가 아닙니다(압축 파일을 읽을 수 없음)",
        "err_no_model": "이 3MF에는 3D 모델이 없습니다",
        "err_ref_unreadable": "참조 프로젝트를 읽을 수 없습니다({0})",
        "err_ref_not_orca": "참조 프로젝트는 OrcaSlicer에서 만든 것이어야 합니다(발견: {0})",
        "err_sliced": "이미 슬라이스된 파일(.gcode.3mf)입니다: 모델이 들어 있지 않습니다. 원래 3MF 프로젝트를 "
                      "다운로드하세요.",
        "err_no_part": "이 3MF에는 부품이 없습니다",
        "err_profile": "알 수 없는 프로필 {0}: 파일을 다시 분석하세요",
        "err_no_slot": "필라멘트 {0}에 슬롯이 없습니다: 파일을 다시 분석하세요",
        "err_too_many_extra": "추가 색이 너무 많습니다: 파일 하나에 최대 필라멘트 {0}개",
        "err_gone": "열려 있는 3MF가 없습니다: Orca에서 다시 열거나 저한테 놓으세요",
        "err_panel": "이 OrcaSlicer는 패널을 표시할 수 없습니다(2.5.1 이상 필요)",
        "err_plates_missing": "플레이트 {0}이(가) 계획에서 빠졌습니다",
        "err_not_found": "파일을 찾을 수 없습니다: {0}",
        "err_lost": "분석이 사라졌습니다: 파일을 다시 분석하세요",
        "err_nothing": "쓸 내용이 없습니다: 변환을 다시 실행하세요",
        "err_denied": "Orca가 접근을 거부했습니다: {0}",
        "err_generic": "오류: {0}",
        "err_in_file": "{0}: {1}",
        "err_analyse": "{0}을(를) 분석할 수 없습니다: {1}",
        "err_convert": "변환 실패: {0}",
        "err_storage": "플러그인 저장 폴더를 쓸 수 없습니다",
        "n_foreign": "“{0}”은(는) {1}{2}에서 왔습니다: 색과 설정이 내 {3}에 맞지 않습니다.",
        "n_link": "Munch-3MF 탭에서 변환 준비",
        "n_ready": "“{0}” 변환이 준비됐습니다: Munch-3MF 탭을 여세요.",
        "n_error": "Munch-3MF: {0}",
        "col_black": "검정",
        "col_white": "흰색",
        "col_lightgrey": "연회색",
        "col_grey": "회색",
        "col_darkgrey": "진회색",
        "col_brown": "갈색",
        "col_beige": "베이지",
        "col_red": "빨강",
        "col_orange": "주황",
        "col_yellow": "노랑",
        "col_green": "초록",
        "col_turquoise": "청록",
        "col_blue": "파랑",
        "col_purple": "보라",
        "col_pink": "분홍",
        "col_lightpink": "연분홍",
        "grp_system": "시스템 사전 설정",
        "w_system": "내 프로필에 {0}이(가) 없습니다: 내 프린터용 Orca 프로필 “{1}”을(를) 제안합니다. 인쇄하기 "
                    "전에 확인하세요.",
        "w_no_profile": "내 프린터용 {0} 프로필이 내 것에도 Orca에도 없습니다: 비슷한 것을 고르고 온도를 확인"
                        "하세요.",
        "err_system_gone": "Orca 프로필 “{0}”을(를) 찾을 수 없습니다: 파일을 다시 분석하세요",
        "mem_used": "지난번 내 선택",
        "mem_text": "어떤 색의 프로필을 바꾸면, 다음에도 같은 색과 재료에 그 프로필이 선택됩니다.",
        "mem_count": "기억한 색: {0}.",
        "mem_forget": "내 프로필 선택 잊기",
        "mem_forgot": "잊었습니다.",
        "sup_keep": "제작자의 서포트 유지",
        "sup_hint": "아니면 내 설정의 서포트.",
        "sup_tree": "트리 서포트",
        "sup_normal": "일반 서포트",
        "sup_objects": "일부 객체에 서포트",
        "sup_fil": "{0} {1} 서포트",
        "sup_iface": "{0} {1} 서포트 접점",
        "err_prusa_sla": "레진(SLA) 프린터용 PrusaSlicer 프로젝트: 필라멘트 프린터용으로 변환할 것이 없습니다",
        "w_prusa_keys": "옮겨지지 않은 PrusaSlicer 객체 설정: {0}.",
        "need_tpl": "내 설정이 필요해요: Orca에서 프린터와 프로필을 고른 다음 “Orca의 현재 설정 저장”을 클릭하"
                    "세요.",
        "err_not_fff": "열려 있는 프로젝트에 필라멘트(FFF) 프린터가 없습니다",
        "badge_ok0": "이미 Orca용으로 설정됨",
        "pn_rest2c": "3MF를 저한테 놓으세요: 내 프린터에 맞게 준비할게요.",
        "pn_offer2g": "이 3MF는 내 프린터에 맞게 설정되어 있지 않아요.",
        "n_foreign0": "“{0}”은(는) {1}{2}에서 왔습니다: 색과 설정이 내 프린터에 맞지 않습니다.",
        "pads_box_one": "슬롯 {0}은(는) 박스에서 모델이 쓰지 않는 슬롯입니다: 스풀은 그대로 두고, 색과 프로필"
                        "은 마음대로.",
        "pads_box_many": "슬롯 {0}과(와) {1}은(는) 박스에서 모델이 쓰지 않는 슬롯입니다: 스풀은 그대로 두고, "
                         "색과 프로필은 마음대로.",
        "need_heads": "헤드 {1}개에 필라멘트 {0}개: 내 {2}은(는) 한 번에 {1}개까지만 넣을 수 있습니다.",
        "need_box": "슬롯 {1}개에 {0}색: 내 {2}에 스풀을 더 넣어야 합니다(박스 하나 더).",
        "need_one": "스풀 하나에 {0}색: “모두 한 색으로”를 체크하거나, 인쇄 중에 스풀을 바꾸세요.",
        "need_split": "“플레이트마다 파일 하나”를 체크하세요: 각 파일에는 그 플레이트의 색만 들어갑니다.",
        "one_color": "모두 한 색으로",
        "one_color_hint": "프린터에 스풀이 하나뿐: 모든 부품과 칠하기가 내 필라멘트로.",
        "all_colors": "모든 색({0})",
        "all_colors_sub": "내 스풀로",
        "nozzle_card": "노즐",
        "nozzle_left": "왼쪽 노즐",
        "nozzle_right": "오른쪽 노즐",
        "nozzle_n": "노즐 {0}",
        "nozzles_more": "노즐 {0}~{1}",
        "heads_more": "헤드 {0}~{1}",
        "via_more": "헤드 수 초과분",
        "kind_tools": "헤드 {0}개",
        "kind_box": "노즐 1개, 필라멘트 {0}개",
        "kind_multi": "노즐 {0}개, 필라멘트 {1}개",
        "kind_single": "노즐 1개, 필라멘트 1개",
        "n_filament1": "필라멘트 1개",
        "rig_sub_box": "내 필라멘트(설정 순서 = 박스 순서)와 그것이 들어가는 노즐.",
        "rig_sub_multi": "내 필라멘트(설정 순서)와 노즐 {0}개.",
        "pick_printer": "대상",
        "forget_printer": "제거",
        "forget_printer_tt": "이 프린터의 저장된 설정 잊기",
        "printers_hint": "다른 프린터가 있나요? Orca에서 그 프린터와 프로필을 고른 다음 설정을 저장하세요: 여"
                         "기와 탭에서 바꿔 가며 쓸 수 있어요.",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "편집",
        "edit_tt": "Orca로 돌아가지 않고 여기서 이 설정을 바꿉니다",
        "edit_hint": "여기서 바꾼 내용은 변환에 쓰입니다. Orca 자체는 바뀌지 않습니다.",
        "edit_loading": "Orca에서 내 프로필을 읽는 중…",
        "edit_save": "저장",
        "edit_color": "스풀 색",
        "edit_bed": "플레이트",
        "cap_edited": "내 {0}의 설정을 바꿨습니다.",
        "when_edited": "{2:04d}-{1:02d}-{0:02d} {3:02d}:{4:02d}에 수정됨",
        "err_edit_stale": "그사이 설정이 바뀌었습니다: “편집”을 다시 클릭하세요",
        "err_edit_gone": "프로필 “{0}”이(가) 더 이상 Orca에 없습니다",
    },
    "lt": {
        "lang_name": "Lietuvių",
        "lang_auto": "Automatiškai (Orca kalba)",
        "lang_title": "Skirtuko kalba",
        "sub": "bet kuris 3MF → tavo spausdintuvas",
        "lead": "MakerWorld / Bambu Studio, Printables / PrusaSlicer, Snapmaker Orca, kitos Orca atmainos: "
                "tikslios modelio spalvos (viena gija kiekvienai spalvai), dažymas ir plokštės su <b>tavo</b> "
                "nustatymais.",
        "h_analysis": "Analizė",
        "h_result": "Failai paruošti",
        "h_tpl": "Tavo nustatymai konvertavimui",
        "h_src": "3MF, kurį reikia suvalgyti",
        "capture": "Įrašyti dabartinius Orca nustatymus",
        "recent_title": "Naujausi 3MF aplanke „Atsisiuntimai“",
        "refresh": "Atnaujinti",
        "searching": "Ieškoma…",
        "path_ph": "Arba įklijuok 3MF kelią (dešiniuoju pelės mygtuku spustelėk failą › Kopijuoti kaip kelią)",
        "analyse": "Analizuoti",
        "browse": "Naršyti…",
        "drop_hint": "Mesk 3MF ant U1: ji alkana.",
        "drop": "Mniam! Paleisk…",
        "u1_click": "arba spustelėk ją ir pasirink failą",
        "u1_title": "Mesk 3MF čia arba spustelėk ir pasirink",
        "u1_chomp": "Kramt!",
        "u1_chew": "Kramtau…",
        "u1_burp": "Burp! {0}",
        "u1_spit": "Fui! Tai ne 3MF.",
        "u1_sick": "Fui! Šito nepraryju.",
        "tpl_saved": "Įrašyti nustatymai",
        "tpl_current": "Dabartiniai Orca nustatymai",
        "badge_foreign": "iš atidaryto projekto",
        "tpl_hint": "Orca programoje pasirink savo spausdintuvą ir įprastus nustatymus (purkštukai, procesas, "
                    "pagrindas, gijos), tada spustelėk „Įrašyti“: jie bus naudojami kiekvienam konvertavimui.",
        "nozzles": "purkštukai",
        "except": "išskyrus",
        "hf": "Didelis srautas",
        "std": "Standartinis",
        "bed_tpei": "Tekstūrinis PEI pagrindas",
        "bed_cool": "Šaltas pagrindas",
        "bed_eng": "Inžinerinis pagrindas",
        "bed_hot": "Aukštos temperatūros pagrindas",
        "bed_tack": "SuperTack pagrindas",
        "bed_tcool": "Tekstūruotas vėsus pagrindas",
        "badge_unreadable": "neįskaitomas",
        "badge_sliced": "jau supjaustytas",
        "badge_todo": "reikia konvertuoti",
        "badge_ok": "jau paruoštas spausdintuvui {0}",
        "color1": "spalva",
        "colorN": "spalvų",
        "color2": "spalvos",
        "mb": "MB",
        "kb": "KB",
        "ago_now": "ką tik",
        "ago_min": "prieš {0} min.",
        "ago_h": "prieš {0} val.",
        "ago_d": "prieš {0} d.",
        "opened_in_orca": "atidarytas Orca",
        "no_3mf": "Aplanke {0} nėra 3MF.",
        "analysing": "Analizuojama…",
        "by": "autorius:",
        "nozzle": "purkštukas",
        "bed": "pagrindas",
        "plate1": "plokštė",
        "plateN": "plokščių",
        "plate2": "plokštės",
        "one_per_plate": "Po vieną failą kiekvienai plokštei",
        "file_n": "Failas {0}: ",
        "n_filaments": "gijų: {0}",
        "th_color": "Modelio spalva",
        "th_profile": "Gijos profilis",
        "pad_name": "laisvas lizdas",
        "pad_sub": "be modelio spalvos",
        "extra_name": "papildoma spalva",
        "extra_sub": "modelis jos nenaudoja",
        "extras_note": "Papildomų spalvų nenaudoja jokia dalis: jos bus projekte, paruoštos dažymui arba "
                       "dalies spalvai pakeisti Orca programoje.",
        "add_color": "+ Pridėti spalvą",
        "grp_merge": "Sujungti su",
        "merge_split": "atskirti",
        "merge_offer": "{0} ir {1} spalvos vienodos (ta pati spalva, ta pati medžiaga).",
        "merge_do": "Sujungti",
        "merge_btn": "Sujungti",
        "merge_btn_t": "Dėti šią spalvą ant kitos spalvos gijos",
        "pv_model": "Modelio spalvos",
        "pv_mine": "Tavo spalvos",
        "pv_zoom": "Rodyti didesnį",
        "pv_note": "Peržiūra pagal modelio miniatiūrą: artima tikram spaudiniui, bet ne tiksli.",
        "pv_note2": "Munch-3MF nupiešta peržiūra pagal modelio dalis: spalvos teisingos, vaizdas supaprastintas.",
        "pal_custom": "Kita spalva…",
        "mix_btn": "Maišymas",
        "mix_btn_t": "Gauti šią spalvą maišant tavo gijas (pakaitiniai sluoksniai)",
        "mix_title": "Maišymas spalvai „{0}“",
        "mix_target": "Modelio spalva",
        "mix_want": "Norima spalva",
        "mix_effect": "Rezultatas",
        "mix_fils": "Maišomos gijos",
        "mix_add": "+ Pridėti giją",
        "mix_rm": "Pašalinti šią giją",
        "mix_ratio": "Proporcijos",
        "mix_grad": "Perėjimas iš apačios į viršų",
        "mix_grad_s": "perėjimas",
        "mix_dir": "Kryptis",
        "mix_curve": "Kreivė: spustelėk, kad pridėtum tašką, tempk jį, dešiniu pelės mygtuku pašalink.",
        "mix_line": "Tiesi linija",
        "mix_per_part": "Atskiras perėjimas kiekvienai daliai",
        "mix_recos": "Siūlomi mišiniai (artimiausias modelio spalvai pirmas)",
        "mix_same": "Ne ta pati medžiaga ({0}): pasirink tos pačios medžiagos gijas.",
        "mix_note": "Spalva gaunama iš pakaitinių sluoksnių: ji labiausiai matoma šonuose.",
        "mix_purge": "Tavo spausdintuvas turi tik vieną antgalį: kiekvienas gijos keitimas išvalo, o mišinys keičia giją kiekviename sluoksnyje.",
        "mix_ok": "Maišyti",
        "mix_of": "mišinys: {0}",
        "mix_edit": "keisti",
        "mix_undo": "atšaukti",
        "mix_prof": "{0} gijos profilis",
        "mix_used": "naudojama mišinyje {0}",
        "mix_bad": "Mišinį reikia daryti iš naujo: viena jo gijų pasikeitė.",
        "err_mix": "gija {0}, mišinys: {1}",
        "remove_color": "Pašalinti šią spalvą",
        "max_colors": "daugiausia gijų: {0}",
        "color_reset_prof": "grąžinti profilio spalvą",
        "warn_material": "modelis nori {0}, šis profilis yra {1}",
        "mixed": "maišyta spalva",
        "same_n": "vienodų gijų: {0}",
        "pads_one": "Orca palieka bent vieną lizdą kiekvienai galvutei: modelis nenaudoja lizdo Nr. {0}, "
                    "spalvą ir profilį renkiesi tu.",
        "pads_many": "Orca palieka bent vieną lizdą kiekvienai galvutei: modelis nenaudoja lizdų Nr. {0} ir "
                     "{1}, jų spalvas ir profilius renkiesi tu.",
        "to_know": "Verta žinoti",
        "convert": "Konvertuoti",
        "convert_n": "Konvertuoti (failų: {0})",
        "created_1": "Failas sukuriamas {0}. Viena gija kiekvienai modelio spalvai, su pasirinktu profiliu.",
        "created_n": "Failai sukuriami {0}. Viena gija kiekvienai modelio spalvai, su pasirinktu profiliu.",
        "converting": "Konvertuojama…",
        "copy_path": "Kopijuoti kelią",
        "copied": "Nukopijuota ✓",
        "open_hint": "Orca programoje: <b>Failas › Atidaryti projektą</b> (Ctrl+O), įklijuok kelią ir "
                     "patvirtink. Tavo nustatymai ir spalvos jau jame.",
        "not_3mf": "Tai ne 3MF failas: {0}",
        "too_big": "Failas per didelis, kad būtų nuskaitytas čia ({0}): įdėk jį į „Atsisiuntimai“ arba "
                   "įklijuok jo kelią.",
        "reading": "Skaitoma {0} ({1}/{2})…",
        "err_upload": "Failas atkeliavo ne visas: mesk jį dar kartą.",
        "grp_slots": "Tavo nustatymuose",
        "grp_user": "Tavo profiliai",
        "grp_other": "Kitam spausdintuvui",
        "pick_color": "Pakeisti šios gijos spalvą",
        "color_changed": "spalva pakeista",
        "color_reset": "grąžinti modelio spalvą",
        "out_title": "Konvertuoti failai:",
        "out_beside": "šalia originalaus 3MF",
        "out_downloads": "aplanke „Atsisiuntimai“",
        "out_folder": "šiame aplanke",
        "out_ph": "Aplanko kelias (dešiniuoju pelės mygtuku spustelėk aplanką › Kopijuoti kaip kelią)",
        "out_ok": "Gerai",
        "support": "Patinka papildinys? Nupirk Dragg kavos ☕",
        "copy_link": "Kopijuoti nuorodą",
        "home_sub": "Mesk failą ant U1 arba pasirink jį iš „Atsisiuntimai“.",
        "say_idle": "Esu alkana.",
        "say_idle2": "Mesk ant manęs 3MF arba spustelėk ir pasirink.",
        "busy2": "Kelios sekundės viskam paragauti.",
        "say_done": "Buvo skanu!",
        "say_done2": "Dar vieną 3MF? Mesk ant manęs.",
        "mini2": "Štai ką radau modelyje.",
        "recent_sub": "Naujausi viršuje.",
        "edit": "Keisti",
        "settings": "Nustatymai",
        "rig_used": "Jie įtraukiami į kiekvieną konvertuotą projektą.",
        "rig_sub": "Po stulpelį kiekvienai galvutei: jos gija ir purkštukas.",
        "filament_n": "gija {0}",
        "filament_more": "gijos {0}–{1}",
        "via_ace": "per multiACE",
        "k_printer": "Spausdintuvas",
        "k_process": "Procesas",
        "h_plates": "Plokštės",
        "h_before": "Prieš konvertuojant",
        "h_map": "Spalvos ir gijos",
        "map_sub": "Kiekviena modelio spalva tampa gija ir išlaiko savo spalvą, nesvarbu, koks profilis. "
                   "Vieną profilį galima naudoti kelioms spalvoms. Spustelėk spalvos pavyzdį, kad pakeistum "
                   "spalvą.",
        "map_busy": "U1 skaito plokštes, spalvas ir dažymą.",
        "th_plates": "Plokštės",
        "need_ace": "Gijų: {0}, galvučių: 4. Daugiau nei 4 – tavo U1 reikia multiACE.",
        "need_ace2": "Neturi multiACE? Pažymėk „Po vieną failą kiekvienai plokštei“: kiekviename faile bus "
                     "tik jo plokštės spalvos.",
        "all_good": "Nieko ypatingo: viskas paruošta konvertuoti.",
        "one_per_hint": "failų: {0}, po vieną kiekvienai plokštei",
        "res_title": "Tavo projektas paruoštas",
        "res_title_n": "Tavo projektai paruošti ({0})",
        "res_sub": "Tavo nustatymai ir spalvos jau viduje.",
        "h_open": "Atidaryk Orca programoje: 3 žingsniai",
        "open_sub": "Orca neleidžia papildiniui pačiam atidaryti projekto.",
        "step_copy": "Nukopijuok projekto kelią",
        "step_open": "Orca programoje: Failas › Atidaryti projektą",
        "step_paste": "Įklijuok kelią ir patvirtink",
        "key_enter": "Enter",
        "orig_kept": "Tavo originalus failas nekeičiamas.",
        "back": "Atgal prie spalvų",
        "again": "Konvertuoti kitą 3MF",
        "cancel": "Atšaukti",
        "dlg_sub": "Šie nustatymai įtraukiami į kiekvieną konvertuotą projektą: spausdintuvas, purkštukai, "
                   "procesas, pagrindas ir gijos. Vienas rinkinys kiekvienam spausdintuvui.",
        "saved_desc": "Jie nesikeičia, kol jų nepakeisi.",
        "current_desc": "Tie, kuriuos Orca rodo dabar: keičiasi kartu su Orca.",
        "out_h": "Konvertuoti failai",
        "dlg_foot": "Tavo pasirinkimai įsimenami kitam kartui.",
        "close": "Uždaryti",
        "pn_rest2": "Mesk ant manęs 3MF arba atidaryk jį Orca programoje: pasakysiu, ar jį reikia konvertuoti.",
        "pn_rest2b": "Mesk ant manęs 3MF: paruošiu jį tavo spausdintuvui {0}.",
        "pn_zone": "Mesk 3MF čia",
        "pn_drag": "Paleisk!",
        "pn_drag2": "Paimsiu čia pat, skirtuko nereikia.",
        "pn_zone_drag": "Paleisk savo 3MF",
        "pn_offer": "Mniam!",
        "pn_offer2": "Šis 3MF nėra paruoštas tavo spausdintuvui {0}.",
        "pn_eat": "Suvalgyk",
        "pn_later": "Ne dabar",
        "pn_offer_hint": "Prieš konvertuodamas gali pakeisti profilius ir pridėti spalvų.",
        "pn_chew": "Kramtau…",
        "pn_an_hint": "Spustelėk tašką, kad pakeistum spalvą. Viską galima nustatyti ir Munch-3MF skirtuke.",
        "pn_pads_edit": "Pasirink giją šiems lizdams",
        "pn_pads": "laisvi lizdai",
        "pn_keep_1": "tavo ritė",
        "pn_keep_n": "tavo ritės",
        "pn_conv": "Ruošiu tavo projektą…",
        "pn_done": "Paruošta!",
        "pn_done_hint": "Tada {0} (Ctrl+O), įklijuok kelią ir patvirtink.",
        "pn_menu": "Failas › Atidaryti projektą",
        "pn_err": "Fui!",
        "pn_ok": "Gerai",
        "pn_h": "Kai Orca atidaro 3MF, neparuoštą tavo spausdintuvui",
        "pn_mode_panel": "U1 pasirodo šalia plokštės (Paruošimas ir Peržiūra)",
        "pn_mode_notif": "tik pranešimas",
        "pn_mode_off": "nieko",
        "pn_show": "Parodyti U1 skirtuke „Paruošimas“",
        "pn_shown": "Ji laukia skirtukuose „Paruošimas“ ir „Peržiūra“.",
        "pn_mode_label": "Kai 3MF neparuoštas:",
        "pn_opt_panel": "pasirodau čia",
        "pn_opt_notif": "pranešimas",
        "pn_opt_off": "nieko",
        "pn_bye": "Gerai, pasislėpsiu.",
        "pn_bye2": "Kad mane grąžintum: Munch-3MF skirtukas, Nustatymai.",
        "when_saved": "įrašyta {2:04d}-{1:02d}-{0:02d} {3:02d}:{4:02d}",
        "cap_saved": "Spausdintuvo {0} nustatymai įrašyti.",
        "cap_current": "Dabartiniai nustatymai įrašyti konvertavimui.",
        "out_saved": "Aplankas įrašytas.",
        "err_out_dir": "Aplankas nerastas: {0}",
        "dest_in": "aplanke {0}",
        "downloads": "Atsisiuntimai",
        "out_plate1": "{0} - {2} - plokštė {1}.3mf",
        "out_plateN": "{0} - {2} - plokštės {1}.3mf",
        "unknown_app": "nežinoma programa",
        "another_slicer": "kita pjaustyklė",
        "unknown": "nežinoma",
        "unnamed": "be pavadinimo",
        "mix": "mišinys {0}+{1}",
        "p_analysing": "Analizuojama {0}…",
        "p_converting": "Konvertuojama…",
        "p_file": "Failas {0} iš {1}…",
        "w_cfg_unreadable": "Originalaus projekto nustatymai neįskaitomi: jie ignoruojami.",
        "w_obj_unreadable": "Objektų nustatymai neįskaitomi: objektų spalvos ignoruojamos.",
        "w_mixed_orca": "Projekte naudojamos maišytos spalvos (Orca maišytos gijos): kiekviena tampa vientisa "
                        "spalva su savo gija.",
        "w_mixed_fs": "Projekte naudojamos maišytos spalvos (Snapmaker Orca Full Spectrum): kiekviena tampa "
                      "vientisa spalva su savo gija.",
        "w_paint": "Dalis dažymo neįskaitoma: ji paliekama kaip yra.",
        "w_paint_max": "Daugiau nei {0} spalvų: Orca gali dažyti tik pirmosiomis {0} gijomis.",
        "w_plate": "Plokštė {0} „{1}“: {2}.",
        "w_too_big": "per didelis tavo pagrindui ({0:.0f} x {1:.0f} mm)",
        "w_material": "Gija {0} ({1}): modelis nori {2}, pasirinktas profilis „{3}“ yra {4}. Jei reikia, "
                      "pakeisk jį Orca programoje.",
        "err_not_3mf": "šis failas nėra 3MF (neįskaitomas archyvas)",
        "err_no_model": "šiame 3MF nėra 3D modelio",
        "err_ref_unreadable": "neįskaitomas pavyzdinis projektas ({0})",
        "err_ref_not_orca": "pavyzdinis projektas turi būti iš OrcaSlicer (rasta: {0})",
        "err_sliced": "tai jau supjaustytas failas (.gcode.3mf): jame nėra modelio. Atsisiųsk originalų 3MF "
                      "projektą.",
        "err_no_part": "šiame 3MF nėra jokios dalies",
        "err_profile": "nežinomas profilis {0}: analizuok failą dar kartą",
        "err_no_slot": "gija {0} neturi lizdo: analizuok failą dar kartą",
        "err_too_many_extra": "per daug papildomų spalvų: viename faile daugiausia gijų: {0}",
        "err_gone": "nebėra atidaryto 3MF: atidaryk jį dar kartą Orca programoje arba mesk ant manęs",
        "err_panel": "ši OrcaSlicer versija negali parodyti skydelio (reikia 2.5.1 ar naujesnės versijos)",
        "err_plates_missing": "į planą neįtrauktos plokštės: {0}",
        "err_not_found": "failas nerastas: {0}",
        "err_lost": "analizė prarasta: analizuok failą dar kartą",
        "err_nothing": "nėra ką įrašyti: paleisk konvertavimą dar kartą",
        "err_denied": "Orca uždraudė prieigą: {0}",
        "err_generic": "Klaida: {0}",
        "err_in_file": "{0}: {1}",
        "err_analyse": "Nepavyko analizuoti {0}: {1}",
        "err_convert": "Konvertuoti nepavyko: {0}",
        "err_storage": "papildinio saugyklos aplankas nepasiekiamas",
        "n_foreign": "„{0}“ kilmė: {1}{2}. Spalvos ir nustatymai nepritaikyti tavo spausdintuvui {3}.",
        "n_link": "Paruošk konvertavimą Munch-3MF skirtuke",
        "n_ready": "„{0}“ konvertavimas paruoštas: atidaryk Munch-3MF skirtuką.",
        "n_error": "Munch-3MF: {0}",
        "col_black": "juoda",
        "col_white": "balta",
        "col_lightgrey": "šviesiai pilka",
        "col_grey": "pilka",
        "col_darkgrey": "tamsiai pilka",
        "col_brown": "ruda",
        "col_beige": "smėlio",
        "col_red": "raudona",
        "col_orange": "oranžinė",
        "col_yellow": "geltona",
        "col_green": "žalia",
        "col_turquoise": "turkio",
        "col_blue": "mėlyna",
        "col_purple": "violetinė",
        "col_pink": "rožinė",
        "col_lightpink": "šviesiai rožinė",
        "grp_system": "Sistemos profiliai",
        "w_system": "Nė vienas tavo profilis nėra {0}: siūlau „{1}“, Orca profilį tavo spausdintuvui. "
                    "Patikrink jį prieš spausdindamas.",
        "w_no_profile": "Tavo spausdintuvui nėra {0} profilio nei tarp tavo, nei Orca: pasirink panašų ir "
                        "patikrink temperatūras.",
        "err_system_gone": "Orca profilis „{0}“ nerastas: analizuok failą dar kartą",
        "mem_used": "tavo praėjusio karto pasirinkimas",
        "mem_text": "Kai pakeiti spalvos profilį, kitą kartą jis vėl parenkamas tai pačiai spalvai ir "
                    "medžiagai.",
        "mem_count": "Įsimintos spalvos: {0}.",
        "mem_forget": "Pamiršti mano profilių pasirinkimus",
        "mem_forgot": "Pamiršta.",
        "sup_keep": "Palikti autoriaus atramas",
        "sup_hint": "Kitaip – tavo nustatymų atramos.",
        "sup_tree": "medžio atramos",
        "sup_normal": "įprastos atramos",
        "sup_objects": "atramos kai kuriems objektams",
        "sup_fil": "atramos: {1}, {0}",
        "sup_iface": "atramų sąsaja: {1}, {0}",
        "err_prusa_sla": "PrusaSlicer projektas dervos (SLA) spausdintuvui: gijiniam spausdintuvui nėra ko "
                         "konvertuoti",
        "w_prusa_keys": "Neperkelti PrusaSlicer objektų nustatymai: {0}.",
        "need_tpl": "Man reikia tavo nustatymų: Orca programoje pasirink spausdintuvą ir profilius, tada "
                    "spustelėk „Įrašyti dabartinius Orca nustatymus“.",
        "err_not_fff": "atidarytame projekte nėra gijinio (FFF) spausdintuvo",
        "badge_ok0": "jau paruoštas Orca",
        "pn_rest2c": "Mesk ant manęs 3MF: paruošiu jį tavo spausdintuvui.",
        "pn_offer2g": "Šis 3MF nėra paruoštas tavo spausdintuvui.",
        "n_foreign0": "„{0}“ kilmė: {1}{2}. Spalvos ir nustatymai nepritaikyti tavo spausdintuvui.",
        "pads_box_one": "Lizdas Nr. {0} yra tavo dėžės lizdas, kurio modelis nenaudoja: ritė lieka įdėta, "
                        "spalvą ir profilį renkiesi tu.",
        "pads_box_many": "Lizdai Nr. {0} ir {1} yra tavo dėžės lizdai, kurių modelis nenaudoja: ritės lieka "
                         "įdėtos, spalvas ir profilius renkiesi tu.",
        "need_heads": "Gijų: {0}, galvučių: {1}. Tavo spausdintuvas {2} vienu metu gali turėti tik {1}.",
        "need_box": "Spalvų: {0}, lizdų: {1}. Tavo spausdintuvui {2} reikia daugiau įdėtų ričių (dar vienos "
                    "dėžės).",
        "need_one": "Spalvų: {0}, o ritė tik viena: pažymėk „Viskas viena spalva“ arba keisk rites "
                    "spausdinimo metu.",
        "need_split": "Pažymėk „Po vieną failą kiekvienai plokštei“: kiekviename faile bus tik jo plokštės "
                      "spalvos.",
        "one_color": "Viskas viena spalva",
        "one_color_hint": "Tavo spausdintuve tik viena ritė: visos dalys ir dažymas bus tavo gija.",
        "all_colors": "visos spalvos ({0})",
        "all_colors_sub": "tavo ritėje",
        "nozzle_card": "Purkštukas",
        "nozzle_left": "Kairysis purkštukas",
        "nozzle_right": "Dešinysis purkštukas",
        "nozzle_n": "Purkštukas {0}",
        "nozzles_more": "purkštukai {0}–{1}",
        "heads_more": "galvutės {0}–{1}",
        "via_more": "už galvučių ribų",
        "kind_tools": "galvučių: {0}",
        "kind_box": "1 purkštukas, gijų: {0}",
        "kind_multi": "purkštukų: {0}, gijų: {1}",
        "kind_single": "1 purkštukas, 1 gija",
        "n_filament1": "1 gija",
        "rig_sub_box": "Tavo gijos tavo nustatymų tvarka (tavo dėžės tvarka) ir purkštukas, kurį jos maitina.",
        "rig_sub_multi": "Tavo gijos tavo nustatymų tvarka ir tavo purkštukai ({0}).",
        "pick_printer": "Spausdintuvui:",
        "forget_printer": "Pašalinti",
        "forget_printer_tt": "Pamiršti įrašytus šio spausdintuvo nustatymus",
        "printers_hint": "Kitas spausdintuvas? Pasirink jį Orca programoje su savo profiliais ir įrašyk jo "
                         "nustatymus: čia ir skirtuke galėsi juos perjungti.",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "Keisti",
        "edit_tt": "Keisti šiuos nustatymus čia, negrįžtant į Orca",
        "edit_hint": "Tai, ką čia pakeisi, naudojama konvertavimui. Pati Orca nekeičiama.",
        "edit_loading": "Skaitau tavo profilius Orca programoje…",
        "edit_save": "Įrašyti",
        "edit_color": "Ritės spalva",
        "edit_bed": "Pagrindas",
        "cap_edited": "Spausdintuvo {0} nustatymai pakeisti.",
        "when_edited": "pakeista {2:04d}-{1:02d}-{0:02d} {3:02d}:{4:02d}",
        "err_edit_stale": "tavo nustatymai tuo metu pasikeitė: dar kartą spustelėk „Keisti“",
        "err_edit_gone": "profilio „{0}“ Orca programoje nebėra",
    },
    "nl": {
        "lang_name": "Nederlands",
        "lang_auto": "Auto (taal van Orca)",
        "lang_title": "Taal van het tabblad",
        "sub": "elke 3MF → jouw printer",
        "lead": "MakerWorld / Bambu Studio, Printables / PrusaSlicer, Snapmaker Orca, andere Orca-forks: "
                "precies de kleuren van het model (één filament per kleur), het schilderwerk en de "
                "printbedden, met <b>jouw</b> instellingen.",
        "h_analysis": "Analyse",
        "h_result": "Bestanden klaar",
        "h_tpl": "Jouw instellingen voor de conversie",
        "h_src": "De 3MF om op te eten",
        "capture": "Huidige instellingen van Orca opslaan",
        "recent_title": "Nieuwste 3MF's in je Downloads",
        "refresh": "Vernieuwen",
        "searching": "Zoeken…",
        "path_ph": "Of plak het pad van een 3MF (rechtsklik op het bestand › Als pad kopiëren)",
        "analyse": "Analyseren",
        "browse": "Bladeren…",
        "drop_hint": "Sleep een 3MF op de U1: ze heeft honger.",
        "drop": "Mmm! Laat maar los…",
        "u1_click": "of klik erop om een bestand te kiezen",
        "u1_title": "Sleep hier een 3MF naartoe, of klik om er een te kiezen",
        "u1_chomp": "Krak!",
        "u1_chew": "Kauwen…",
        "u1_burp": "Boer! {0}",
        "u1_spit": "Bah! Dat is geen 3MF.",
        "u1_sick": "Bah! Die gaat er niet in.",
        "tpl_saved": "Opgeslagen instellingen",
        "tpl_current": "Huidige instellingen van Orca",
        "badge_foreign": "uit het geopende project",
        "tpl_hint": "Kies in Orca je printer en je gewone instellingen (nozzles, proces, printbed, "
                    "filamenten) en klik dan op “Opslaan”: ze worden voor elke conversie gebruikt.",
        "nozzles": "nozzles",
        "except": "behalve",
        "hf": "High flow",
        "std": "Standaard",
        "bed_tpei": "Textured PEI-plaat",
        "bed_cool": "Cool Plate",
        "bed_eng": "Engineering Plate",
        "bed_hot": "High Temp Plate",
        "bed_tack": "SuperTack-plaat",
        "bed_tcool": "Textured Cool Plate",
        "badge_unreadable": "onleesbaar",
        "badge_sliced": "al gesliced",
        "badge_todo": "te converteren",
        "badge_ok": "al voor je {0}",
        "color1": "kleur",
        "colorN": "kleuren",
        "color2": "kleuren",
        "mb": "MB",
        "kb": "KB",
        "ago_now": "zojuist",
        "ago_min": "{0} min geleden",
        "ago_h": "{0} u geleden",
        "ago_d": "{0} d geleden",
        "opened_in_orca": "open in Orca",
        "no_3mf": "Geen 3MF in {0}.",
        "analysing": "Analyseren…",
        "by": "door",
        "nozzle": "nozzle",
        "bed": "bed",
        "plate1": "printbed",
        "plateN": "printbedden",
        "plate2": "printbedden",
        "one_per_plate": "Eén bestand per printbed",
        "file_n": "Bestand {0}: ",
        "n_filaments": "{0} filamenten",
        "th_color": "Kleur van het model",
        "th_profile": "Filamentprofiel",
        "pad_name": "vrije plek",
        "pad_sub": "geen modelkleur",
        "extra_name": "extra kleur",
        "extra_sub": "niet gebruikt door het model",
        "extras_note": "Extra kleuren worden door geen enkel onderdeel gebruikt: ze zitten in het project, "
                       "klaar om in Orca te schilderen of een onderdeel een andere kleur te geven.",
        "add_color": "+ Kleur toevoegen",
        "grp_merge": "Samenvoegen met",
        "merge_split": "splitsen",
        "merge_offer": "De kleuren {0} en {1} zijn gelijk (zelfde kleur, zelfde materiaal).",
        "merge_do": "Samenvoegen",
        "merge_btn": "Samenvoegen",
        "merge_btn_t": "Deze kleur op het filament van een andere kleur zetten",
        "pv_model": "Kleuren van het model",
        "pv_mine": "Jouw kleuren",
        "pv_zoom": "Groter bekijken",
        "pv_note": "Voorbeeld gemaakt van de miniatuur van het model: dicht bij de echte print, niet exact.",
        "pv_note2": "Voorbeeld getekend door Munch-3MF op basis van de onderdelen van het model: juiste kleuren, vereenvoudigde weergave.",
        "pal_custom": "Aangepast…",
        "mix_btn": "Mengen",
        "mix_btn_t": "Deze kleur maken door je filamenten te mengen (afwisselende lagen)",
        "mix_title": "Menging voor ‘{0}’",
        "mix_target": "Kleur van het model",
        "mix_want": "Gewenste kleur",
        "mix_effect": "Resultaat",
        "mix_fils": "Gemengde filamenten",
        "mix_add": "+ Filament toevoegen",
        "mix_rm": "Dit filament weghalen",
        "mix_ratio": "Verhouding",
        "mix_grad": "Verloop van onder naar boven",
        "mix_grad_s": "verloop",
        "mix_dir": "Richting",
        "mix_curve": "Curve: klik om een punt toe te voegen, sleep het, rechtsklik om het te verwijderen.",
        "mix_line": "Rechte lijn",
        "mix_per_part": "Eén verloop per onderdeel",
        "mix_recos": "Voorgestelde mengingen (dichtst bij de modelkleur eerst)",
        "mix_same": "Niet hetzelfde materiaal ({0}): kies filamenten van hetzelfde materiaal.",
        "mix_note": "De kleur komt van afwisselende lagen: je ziet hem vooral aan de zijkanten.",
        "mix_purge": "Je printer heeft maar één nozzle: elke filamentwissel spoelt, en een menging wisselt elke laag.",
        "mix_ok": "Mengen",
        "mix_of": "menging van {0}",
        "mix_edit": "wijzigen",
        "mix_undo": "ongedaan maken",
        "mix_prof": "profiel van filament {0}",
        "mix_used": "gebruikt in menging {0}",
        "mix_bad": "Menging opnieuw maken: een van haar filamenten is veranderd.",
        "err_mix": "filament {0}, menging: {1}",
        "remove_color": "Deze kleur verwijderen",
        "max_colors": "hoogstens {0} filamenten",
        "color_reset_prof": "terug naar de kleur van het profiel",
        "warn_material": "het model wil {0}, dit profiel is {1}",
        "mixed": "gemengde kleur",
        "same_n": "{0} identieke filamenten",
        "pads_one": "Orca houdt minstens één plek per kop: plek {0} wordt niet door het model gebruikt, kleur "
                    "en profiel kies je zelf.",
        "pads_many": "Orca houdt minstens één plek per kop: plekken {0} en {1} worden niet door het model "
                     "gebruikt, kleuren en profielen kies je zelf.",
        "to_know": "Goed om te weten",
        "convert": "Converteren",
        "convert_n": "Converteren naar {0} bestanden",
        "created_1": "Het bestand wordt {0} gemaakt. Eén filament per kleur van het model, met het gekozen "
                     "profiel.",
        "created_n": "De bestanden worden {0} gemaakt. Eén filament per kleur van het model, met het gekozen "
                     "profiel.",
        "converting": "Converteren…",
        "copy_path": "Pad kopiëren",
        "copied": "Gekopieerd ✓",
        "open_hint": "In Orca: <b>Bestand › Project openen</b> (Ctrl+O), plak het pad en bevestig. Je "
                     "instellingen en de kleuren zitten er al in.",
        "not_3mf": "Dit is geen 3MF-bestand: {0}",
        "too_big": "Bestand te groot om hier te lezen ({0}): zet het in Downloads of plak het pad.",
        "reading": "{0} lezen ({1}/{2})…",
        "err_upload": "Het bestand is niet helemaal aangekomen: sleep het opnieuw.",
        "grp_slots": "In je instellingen",
        "grp_user": "Je voorinstellingen",
        "grp_other": "Voor een andere printer",
        "pick_color": "De kleur van dit filament wijzigen",
        "color_changed": "kleur gewijzigd",
        "color_reset": "terug naar de kleur van het model",
        "out_title": "Geconverteerde bestanden:",
        "out_beside": "naast de originele 3MF",
        "out_downloads": "in Downloads",
        "out_folder": "in deze map",
        "out_ph": "Pad van de map (rechtsklik op de map › Als pad kopiëren)",
        "out_ok": "OK",
        "support": "Vind je de plugin leuk? Trakteer Dragg op een koffie ☕",
        "copy_link": "Link kopiëren",
        "home_sub": "Sleep een bestand op de U1, of kies er een uit je Downloads.",
        "say_idle": "Ik heb honger.",
        "say_idle2": "Sleep een 3MF op me, of klik om er een te kiezen.",
        "busy2": "Een paar seconden om alles te proeven.",
        "say_done": "Dat was heerlijk!",
        "say_done2": "Nog een 3MF? Sleep hem op me.",
        "mini2": "Dit heb ik in het model gevonden.",
        "recent_sub": "Nieuwste eerst.",
        "edit": "Wijzigen",
        "settings": "Instellingen",
        "rig_used": "Ze gaan in elk geconverteerd project.",
        "rig_sub": "Eén kolom per kop: het filament en de nozzle.",
        "filament_n": "filament {0}",
        "filament_more": "filamenten {0} tot {1}",
        "via_ace": "via multiACE",
        "k_printer": "Printer",
        "k_process": "Proces",
        "h_plates": "Printbedden",
        "h_before": "Voor het converteren",
        "h_map": "Kleuren en filamenten",
        "map_sub": "Elke kleur van het model wordt een filament en houdt zijn kleur, welk profiel je ook "
                   "kiest. Eén profiel kan voor meerdere kleuren dienen. Klik op een staaltje om de kleur te "
                   "wijzigen.",
        "map_busy": "De U1 leest de printbedden, de kleuren en het schilderwerk.",
        "th_plates": "Printbedden",
        "need_ace": "{0} filamenten voor 4 koppen: boven de 4 heeft je U1 multiACE nodig.",
        "need_ace2": "Geen multiACE? Vink “Eén bestand per printbed” aan: elk bestand heeft dan alleen de "
                     "kleuren van zijn printbed.",
        "all_good": "Niets bijzonders: alles is klaar om te converteren.",
        "one_per_hint": "{0} bestanden, één per printbed",
        "res_title": "Je project is klaar",
        "res_title_n": "Je {0} projecten zijn klaar",
        "res_sub": "Je instellingen en de kleuren zitten erin.",
        "h_open": "Open het in Orca: 3 stappen",
        "open_sub": "Orca laat een plugin niet zelf een project openen.",
        "step_copy": "Kopieer het pad van het project",
        "step_open": "In Orca: Bestand › Project openen",
        "step_paste": "Plak het pad en bevestig",
        "key_enter": "Enter",
        "orig_kept": "Je originele bestand blijft ongewijzigd.",
        "back": "Terug naar de kleuren",
        "again": "Nog een 3MF converteren",
        "cancel": "Annuleren",
        "dlg_sub": "Deze instellingen gaan in elk geconverteerd project: printer, nozzles, proces, printbed "
                   "en filamenten. Eén set per printer.",
        "saved_desc": "Ze blijven hetzelfde tot je ze vervangt.",
        "current_desc": "Die van nu in Orca: ze veranderen mee met Orca.",
        "out_h": "Geconverteerde bestanden",
        "dlg_foot": "Je keuzes worden onthouden voor de volgende keer.",
        "close": "Sluiten",
        "pn_rest2": "Sleep een 3MF op me, of open hem in Orca: ik zeg je of hij geconverteerd moet worden.",
        "pn_rest2b": "Sleep een 3MF op me: ik maak hem klaar voor je {0}.",
        "pn_zone": "Sleep hier een 3MF naartoe",
        "pn_drag": "Laat los!",
        "pn_drag2": "Ik pak hem hier, je hoeft niet naar het tabblad.",
        "pn_zone_drag": "Laat je 3MF los",
        "pn_offer": "Mmm!",
        "pn_offer2": "Deze 3MF is niet ingesteld voor je {0}.",
        "pn_eat": "Opeten",
        "pn_later": "Niet nu",
        "pn_offer_hint": "Je kunt de profielen wijzigen en kleuren toevoegen voor het converteren.",
        "pn_chew": "Kauwen…",
        "pn_an_hint": "Klik op een bolletje om de kleur te wijzigen. Alles kan ook in het tabblad Munch-3MF.",
        "pn_pads_edit": "Kies het filament voor deze plekken",
        "pn_pads": "vrije plekken",
        "pn_keep_1": "je spoel",
        "pn_keep_n": "je spoelen",
        "pn_conv": "Je project wordt gemaakt…",
        "pn_done": "Klaar!",
        "pn_done_hint": "Daarna {0} (Ctrl+O), plak het pad en bevestig.",
        "pn_menu": "Bestand › Project openen",
        "pn_err": "Bah!",
        "pn_ok": "OK",
        "pn_h": "Als Orca een 3MF opent die niet voor je printer is ingesteld",
        "pn_mode_panel": "verschijnt de U1 naast het printbed (Voorbereiden en Voorvertoning)",
        "pn_mode_notif": "alleen een melding",
        "pn_mode_off": "niets",
        "pn_show": "De U1 in Voorbereiden zetten",
        "pn_shown": "Ze wacht in Voorbereiden en Voorvertoning.",
        "pn_mode_label": "Als een 3MF niet is ingesteld:",
        "pn_opt_panel": "ik verschijn hier",
        "pn_opt_notif": "een melding",
        "pn_opt_off": "niets",
        "pn_bye": "Oké, ik verstop me.",
        "pn_bye2": "Om me terug te halen: tabblad Munch-3MF, Instellingen.",
        "when_saved": "opgeslagen op {0:02d}-{1:02d} om {3:02d}:{4:02d}",
        "cap_saved": "Instellingen voor je {0} opgeslagen.",
        "cap_current": "Huidige instellingen opgeslagen voor de conversie.",
        "out_saved": "Map opgeslagen.",
        "err_out_dir": "Map niet gevonden: {0}",
        "dest_in": "in {0}",
        "downloads": "Downloads",
        "out_plate1": "{0} - {2} - printbed {1}.3mf",
        "out_plateN": "{0} - {2} - printbedden {1}.3mf",
        "unknown_app": "onbekende software",
        "another_slicer": "een andere slicer",
        "unknown": "onbekend",
        "unnamed": "naamloos",
        "mix": "mix {0}+{1}",
        "p_analysing": "{0} analyseren…",
        "p_converting": "Converteren…",
        "p_file": "Bestand {0} van {1}…",
        "w_cfg_unreadable": "De instellingen van het originele project zijn onleesbaar: ze worden genegeerd.",
        "w_obj_unreadable": "De objectinstellingen zijn onleesbaar: objectkleuren worden genegeerd.",
        "w_mixed_orca": "Het project gebruikt gemengde kleuren (gemengde filamenten van Orca): elk wordt een "
                        "effen kleur met een eigen filament.",
        "w_mixed_fs": "Het project gebruikt gemengde kleuren (Snapmaker Orca Full Spectrum): elk wordt een "
                      "effen kleur met een eigen filament.",
        "w_paint": "Een deel van het schilderwerk is onleesbaar: het blijft zoals het is.",
        "w_paint_max": "Meer dan {0} kleuren: Orca kan alleen schilderen met de eerste {0} filamenten.",
        "w_plate": "Printbed {0} “{1}”: {2}.",
        "w_too_big": "te groot voor je bed ({0:.0f} x {1:.0f} mm)",
        "w_material": "Filament {0} ({1}): het model wil {2}, het gekozen profiel “{3}” is {4}. Pas het zo "
                      "nodig aan in Orca.",
        "err_not_3mf": "dit bestand is geen 3MF (onleesbaar archief)",
        "err_no_model": "deze 3MF bevat geen 3D-model",
        "err_ref_unreadable": "onleesbaar referentieproject ({0})",
        "err_ref_not_orca": "het referentieproject moet uit OrcaSlicer komen (gevonden: {0})",
        "err_sliced": "dit is een al geslicet bestand (.gcode.3mf): het bevat het model niet. Download het "
                      "originele 3MF-project.",
        "err_no_part": "geen onderdeel in deze 3MF",
        "err_profile": "onbekend profiel {0}: analyseer het bestand opnieuw",
        "err_no_slot": "filament {0} heeft geen plek: analyseer het bestand opnieuw",
        "err_too_many_extra": "te veel extra kleuren: hoogstens {0} filamenten per bestand",
        "err_gone": "geen 3MF meer open: open hem opnieuw in Orca, of sleep hem op me",
        "err_panel": "deze OrcaSlicer kan het paneel niet tonen (versie 2.5.1 of nieuwer nodig)",
        "err_plates_missing": "printbed(den) {0} buiten het plan gelaten",
        "err_not_found": "bestand niet gevonden: {0}",
        "err_lost": "analyse verloren: analyseer het bestand opnieuw",
        "err_nothing": "niets om te schrijven: start de conversie opnieuw",
        "err_denied": "Toegang geweigerd door Orca: {0}",
        "err_generic": "Fout: {0}",
        "err_in_file": "{0}: {1}",
        "err_analyse": "Kon {0} niet analyseren: {1}",
        "err_convert": "Conversie mislukt: {0}",
        "err_storage": "opslagmap van de plugin niet beschikbaar",
        "n_foreign": "“{0}” komt uit {1}{2}: kleuren en instellingen zijn niet ingesteld voor je {3}.",
        "n_link": "De conversie voorbereiden in het tabblad Munch-3MF",
        "n_ready": "De conversie van “{0}” is klaar: open het tabblad Munch-3MF.",
        "n_error": "Munch-3MF: {0}",
        "col_black": "zwart",
        "col_white": "wit",
        "col_lightgrey": "lichtgrijs",
        "col_grey": "grijs",
        "col_darkgrey": "donkergrijs",
        "col_brown": "bruin",
        "col_beige": "beige",
        "col_red": "rood",
        "col_orange": "oranje",
        "col_yellow": "geel",
        "col_green": "groen",
        "col_turquoise": "turquoise",
        "col_blue": "blauw",
        "col_purple": "paars",
        "col_pink": "roze",
        "col_lightpink": "lichtroze",
        "grp_system": "Systeemvoorinstellingen",
        "w_system": "Geen van je profielen is {0}: ik stel “{1}” voor, een Orca-profiel voor je printer. "
                    "Controleer het voor het printen.",
        "w_no_profile": "Geen {0}-profiel voor je printer, niet van jou en niet in Orca: kies een "
                        "vergelijkbaar profiel en controleer de temperaturen.",
        "err_system_gone": "Orca-profiel “{0}” niet gevonden: analyseer het bestand opnieuw",
        "mem_used": "je keuze van de vorige keer",
        "mem_text": "Als je het profiel van een kleur wijzigt, wordt het de volgende keer weer gekozen voor "
                    "dezelfde kleur en hetzelfde materiaal.",
        "mem_count": "Onthouden kleuren: {0}.",
        "mem_forget": "Mijn profielkeuzes vergeten",
        "mem_forgot": "Vergeten.",
        "sup_keep": "De supports van de maker houden",
        "sup_hint": "Anders de supports uit je instellingen.",
        "sup_tree": "boomsupports",
        "sup_normal": "normale supports",
        "sup_objects": "supports op sommige objecten",
        "sup_fil": "support {0} {1}",
        "sup_iface": "interface {0} {1}",
        "err_prusa_sla": "PrusaSlicer-project voor een harsprinter (SLA): niets te converteren voor een "
                         "filamentprinter",
        "w_prusa_keys": "Objectinstellingen van PrusaSlicer niet overgenomen: {0}.",
        "need_tpl": "Ik heb je instellingen nodig: kies in Orca je printer en je profielen en klik dan op "
                    "“Huidige instellingen van Orca opslaan”.",
        "err_not_fff": "het geopende project heeft geen filamentprinter (FFF)",
        "badge_ok0": "al ingesteld voor Orca",
        "pn_rest2c": "Sleep een 3MF op me: ik maak hem klaar voor je printer.",
        "pn_offer2g": "Deze 3MF is niet ingesteld voor je printer.",
        "n_foreign0": "“{0}” komt uit {1}{2}: kleuren en instellingen zijn niet ingesteld voor je printer.",
        "pads_box_one": "Plek {0} is een plek in je box die het model niet gebruikt: de spoel blijft zitten, "
                        "kleur en profiel kies je zelf.",
        "pads_box_many": "Plekken {0} en {1} zijn plekken in je box die het model niet gebruikt: de spoelen "
                         "blijven zitten, kleuren en profielen kies je zelf.",
        "need_heads": "{0} filamenten voor {1} koppen: je {2} kan er maar {1} tegelijk hebben.",
        "need_box": "{0} kleuren voor {1} plekken: je {2} heeft meer spoelen nodig (nog een box).",
        "need_one": "{0} kleuren voor één spoel: vink “Alles in één kleur” aan, of wissel van spoel tijdens "
                    "het printen.",
        "need_split": "Vink “Eén bestand per printbed” aan: elk bestand heeft dan alleen de kleuren van zijn "
                      "printbed.",
        "one_color": "Alles in één kleur",
        "one_color_hint": "Je printer heeft één spoel: alle onderdelen en het schilderwerk gaan op jouw "
                          "filament.",
        "all_colors": "alle kleuren ({0})",
        "all_colors_sub": "op je spoel",
        "nozzle_card": "Nozzle",
        "nozzle_left": "Linker nozzle",
        "nozzle_right": "Rechter nozzle",
        "nozzle_n": "Nozzle {0}",
        "nozzles_more": "nozzles {0} tot {1}",
        "heads_more": "koppen {0} tot {1}",
        "via_more": "voorbij de koppen",
        "kind_tools": "{0} koppen",
        "kind_box": "1 nozzle, {0} filamenten",
        "kind_multi": "{0} nozzles, {1} filamenten",
        "kind_single": "1 nozzle, 1 filament",
        "n_filament1": "1 filament",
        "rig_sub_box": "Je filamenten, in de volgorde van je instellingen (de volgorde van je box), en de "
                       "nozzle die ze voeden.",
        "rig_sub_multi": "Je filamenten, in de volgorde van je instellingen, en je {0} nozzles.",
        "pick_printer": "Voor",
        "forget_printer": "Verwijderen",
        "forget_printer_tt": "De opgeslagen instellingen van deze printer vergeten",
        "printers_hint": "Nog een printer? Kies hem in Orca met je profielen en sla zijn instellingen op: je "
                         "wisselt ertussen hier en in het tabblad.",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "Wijzigen",
        "edit_tt": "Deze instellingen hier wijzigen, zonder terug te gaan naar Orca",
        "edit_hint": "Wat je hier wijzigt, wordt gebruikt voor de omzetting. Orca zelf blijft ongewijzigd.",
        "edit_loading": "Ik lees je profielen in Orca…",
        "edit_save": "Opslaan",
        "edit_color": "Kleur van de spoel",
        "edit_bed": "Plaat",
        "cap_edited": "Instellingen voor je {0} gewijzigd.",
        "when_edited": "gewijzigd op {0:02d}-{1:02d} om {3:02d}:{4:02d}",
        "err_edit_stale": "je instellingen zijn intussen veranderd: klik opnieuw op “Wijzigen”",
        "err_edit_gone": "het profiel “{0}” staat niet meer in Orca",
    },
    "pl": {
        "lang_name": "Polski",
        "lang_auto": "Auto (język Orca)",
        "lang_title": "Język karty",
        "sub": "dowolny 3MF → twoja drukarka",
        "lead": "MakerWorld / Bambu Studio, Printables / PrusaSlicer, Snapmaker Orca, inne forki Orca: "
                "dokładnie kolory modelu (jeden filament na kolor), malowanie i płyty, z <b>twoimi</b> "
                "ustawieniami.",
        "h_analysis": "Analiza",
        "h_result": "Pliki gotowe",
        "h_tpl": "Twoje ustawienia do konwersji",
        "h_src": "3MF do zjedzenia",
        "capture": "Zapisz bieżące ustawienia Orca",
        "recent_title": "Najnowsze pliki 3MF w Pobranych",
        "refresh": "Odśwież",
        "searching": "Szukam…",
        "path_ph": "Albo wklej ścieżkę pliku 3MF (prawy klik na pliku › Kopiuj jako ścieżkę)",
        "analyse": "Analizuj",
        "browse": "Przeglądaj…",
        "drop_hint": "Upuść 3MF na U1: jest głodna.",
        "drop": "Mniam! Upuść…",
        "u1_click": "albo kliknij ją, żeby wybrać plik",
        "u1_title": "Upuść tu 3MF albo kliknij, żeby wybrać",
        "u1_chomp": "Chrup!",
        "u1_chew": "Przeżuwam…",
        "u1_burp": "Bek! {0}",
        "u1_spit": "Fuj! To nie jest 3MF.",
        "u1_sick": "Fuj! Tego nie przełknę.",
        "tpl_saved": "Zapisane ustawienia",
        "tpl_current": "Bieżące ustawienia Orca",
        "badge_foreign": "z otwartego projektu",
        "tpl_hint": "Wybierz w Orca swoją drukarkę i zwykłe ustawienia (dysze, proces, płyta, filamenty), a "
                    "potem kliknij „Zapisz”: będą używane przy każdej konwersji.",
        "nozzles": "dysze",
        "except": "oprócz",
        "hf": "High flow",
        "std": "Standardowa",
        "bed_tpei": "Textured PEI Plate",
        "bed_cool": "Cool Plate",
        "bed_eng": "Engineering Plate",
        "bed_hot": "High Temp Plate",
        "bed_tack": "SuperTack Plate",
        "bed_tcool": "Textured Cool Plate",
        "badge_unreadable": "nieczytelny",
        "badge_sliced": "już pocięty",
        "badge_todo": "do konwersji",
        "badge_ok": "już dla twojej {0}",
        "color1": "kolor",
        "colorN": "kolorów",
        "color2": "kolory",
        "mb": "MB",
        "kb": "KB",
        "ago_now": "przed chwilą",
        "ago_min": "{0} min temu",
        "ago_h": "{0} godz. temu",
        "ago_d": "{0} dni temu",
        "opened_in_orca": "otwarty w Orca",
        "no_3mf": "Brak plików 3MF w folderze {0}.",
        "analysing": "Analizuję…",
        "by": "autor:",
        "nozzle": "dysza",
        "bed": "stół",
        "plate1": "płyta",
        "plateN": "płyt",
        "plate2": "płyty",
        "one_per_plate": "Jeden plik na płytę",
        "file_n": "Plik {0}: ",
        "n_filaments": "Filamenty: {0}",
        "th_color": "Kolor modelu",
        "th_profile": "Profil filamentu",
        "pad_name": "wolne miejsce",
        "pad_sub": "bez koloru modelu",
        "extra_name": "dodatkowy kolor",
        "extra_sub": "nieużywany przez model",
        "extras_note": "Dodatkowe kolory nie są używane przez żadną część: będą w projekcie, gotowe do "
                       "malowania albo zmiany koloru części w Orca.",
        "add_color": "+ Dodaj kolor",
        "grp_merge": "Połącz z",
        "merge_split": "rozdziel",
        "merge_offer": "Kolory {0} i {1} są takie same (ten sam kolor, ten sam materiał).",
        "merge_do": "Połącz",
        "merge_btn": "Połącz",
        "merge_btn_t": "Przenieś ten kolor na filament innego koloru",
        "pv_model": "Kolory modelu",
        "pv_mine": "Twoje kolory",
        "pv_zoom": "Powiększ",
        "pv_note": "Podgląd na podstawie miniatury modelu: zbliżony do prawdziwego wydruku, ale nie dokładny.",
        "pv_note2": "Podgląd narysowany przez Munch-3MF na podstawie części modelu: kolory prawidłowe, uproszczony rysunek.",
        "pal_custom": "Własny…",
        "mix_btn": "Mieszanie",
        "mix_btn_t": "Uzyskaj ten kolor, mieszając swoje filamenty (naprzemienne warstwy)",
        "mix_title": "Mieszanka dla „{0}”",
        "mix_target": "Kolor modelu",
        "mix_want": "Docelowy kolor",
        "mix_effect": "Efekt",
        "mix_fils": "Mieszane filamenty",
        "mix_add": "+ Dodaj filament",
        "mix_rm": "Usuń ten filament",
        "mix_ratio": "Proporcje",
        "mix_grad": "Gradient od dołu do góry",
        "mix_grad_s": "gradient",
        "mix_dir": "Kierunek",
        "mix_curve": "Krzywa: kliknij, aby dodać punkt, przeciągnij go, prawy klik, aby go usunąć.",
        "mix_line": "Linia prosta",
        "mix_per_part": "Gradient dla każdej części",
        "mix_recos": "Proponowane mieszanki (najbliższa kolorowi modelu na początku)",
        "mix_same": "To nie ten sam materiał ({0}): wybierz filamenty z tego samego materiału.",
        "mix_note": "Kolor powstaje z naprzemiennych warstw: widać go głównie po bokach.",
        "mix_purge": "Twoja drukarka ma tylko jedną dyszę: każda zmiana filamentu oznacza przepłukanie, a mieszanka zmienia go w każdej warstwie.",
        "mix_ok": "Wymieszaj",
        "mix_of": "mieszanka {0}",
        "mix_edit": "zmień",
        "mix_undo": "cofnij",
        "mix_prof": "profil filamentu {0}",
        "mix_used": "użyty w mieszance {0}",
        "mix_bad": "Mieszankę trzeba zrobić od nowa: jeden z jej filamentów się zmienił.",
        "err_mix": "filament {0}, mieszanka: {1}",
        "remove_color": "Usuń ten kolor",
        "max_colors": "najwyżej {0} filamentów",
        "color_reset_prof": "wróć do koloru profilu",
        "warn_material": "model chce {0}, ten profil to {1}",
        "mixed": "kolor mieszany",
        "same_n": "identyczne filamenty: {0}",
        "pads_one": "Orca zostawia co najmniej jedno miejsce na głowicę: miejsce {0} nie jest używane przez "
                    "model, kolor i profil wybierasz sam.",
        "pads_many": "Orca zostawia co najmniej jedno miejsce na głowicę: miejsca {0} i {1} nie są używane "
                     "przez model, kolory i profile wybierasz sam.",
        "to_know": "Warto wiedzieć",
        "convert": "Konwertuj",
        "convert_n": "Konwertuj na pliki: {0}",
        "created_1": "Plik powstanie {0}. Jeden filament na kolor modelu, z wybranym profilem.",
        "created_n": "Pliki powstaną {0}. Jeden filament na kolor modelu, z wybranym profilem.",
        "converting": "Konwertuję…",
        "copy_path": "Kopiuj ścieżkę",
        "copied": "Skopiowano ✓",
        "open_hint": "W Orca: <b>Plik › Otwórz projekt</b> (Ctrl+O), wklej ścieżkę i potwierdź. Twoje "
                     "ustawienia i kolory już w nim są.",
        "not_3mf": "To nie jest plik 3MF: {0}",
        "too_big": "Plik jest za duży, żeby go tu wczytać ({0}): wrzuć go do Pobranych albo wklej jego "
                   "ścieżkę.",
        "reading": "Wczytuję {0} ({1}/{2})…",
        "err_upload": "Plik nie dotarł w całości: upuść go jeszcze raz.",
        "grp_slots": "W twoich ustawieniach",
        "grp_user": "Twoje profile",
        "grp_other": "Dla innej drukarki",
        "pick_color": "Zmień kolor tego filamentu",
        "color_changed": "kolor zmieniony",
        "color_reset": "wróć do koloru modelu",
        "out_title": "Przekonwertowane pliki:",
        "out_beside": "obok oryginalnego 3MF",
        "out_downloads": "w Pobranych",
        "out_folder": "w tym folderze",
        "out_ph": "Ścieżka folderu (prawy klik na folderze › Kopiuj jako ścieżkę)",
        "out_ok": "OK",
        "support": "Podoba ci się wtyczka? Postaw Draggowi kawę ☕",
        "copy_link": "Kopiuj link",
        "home_sub": "Upuść plik na U1 albo wybierz jeden z Pobranych.",
        "say_idle": "Jestem głodna.",
        "say_idle2": "Upuść na mnie 3MF albo kliknij, żeby wybrać.",
        "busy2": "Kilka sekund, żeby wszystkiego spróbować.",
        "say_done": "Pyszne było!",
        "say_done2": "Kolejny 3MF? Upuść go na mnie.",
        "mini2": "Oto co znalazłam w modelu.",
        "recent_sub": "Najnowsze na początku.",
        "edit": "Zmień",
        "settings": "Ustawienia",
        "rig_used": "Trafiają do każdego przekonwertowanego projektu.",
        "rig_sub": "Jedna kolumna na głowicę: jej filament i dysza.",
        "filament_n": "filament {0}",
        "filament_more": "filamenty {0}–{1}",
        "via_ace": "przez multiACE",
        "k_printer": "Drukarka",
        "k_process": "Proces",
        "h_plates": "Płyty",
        "h_before": "Przed konwersją",
        "h_map": "Kolory i filamenty",
        "map_sub": "Każdy kolor modelu staje się filamentem i zachowuje swój kolor, niezależnie od profilu. "
                   "Jeden profil może służyć kilku kolorom. Kliknij próbkę, żeby zmienić kolor.",
        "map_busy": "U1 czyta płyty, kolory i malowanie.",
        "th_plates": "Płyty",
        "need_ace": "Filamenty: {0}, głowice: 4. Powyżej 4 twoja U1 potrzebuje multiACE.",
        "need_ace2": "Nie masz multiACE? Zaznacz „Jeden plik na płytę”: każdy plik ma tylko kolory swojej "
                     "płyty.",
        "all_good": "Nic szczególnego: wszystko gotowe do konwersji.",
        "one_per_hint": "pliki: {0}, jeden na płytę",
        "res_title": "Twój projekt jest gotowy",
        "res_title_n": "Twoje projekty są gotowe ({0})",
        "res_sub": "Twoje ustawienia i kolory są w środku.",
        "h_open": "Otwórz go w Orca: 3 kroki",
        "open_sub": "Orca nie pozwala wtyczce samej otworzyć projektu.",
        "step_copy": "Skopiuj ścieżkę projektu",
        "step_open": "W Orca: Plik › Otwórz projekt",
        "step_paste": "Wklej ścieżkę i potwierdź",
        "key_enter": "Enter",
        "orig_kept": "Twój oryginalny plik się nie zmienia.",
        "back": "Wróć do kolorów",
        "again": "Konwertuj inny 3MF",
        "cancel": "Anuluj",
        "dlg_sub": "Te ustawienia trafiają do każdego przekonwertowanego projektu: drukarka, dysze, proces, "
                   "płyta i filamenty. Jeden zestaw na drukarkę.",
        "saved_desc": "Zostają takie same, dopóki ich nie zastąpisz.",
        "current_desc": "Te, które Orca pokazuje teraz: zmieniają się razem z Orca.",
        "out_h": "Przekonwertowane pliki",
        "dlg_foot": "Twoje wybory zostaną zapamiętane na następny raz.",
        "close": "Zamknij",
        "pn_rest2": "Upuść na mnie 3MF albo otwórz go w Orca: powiem ci, czy trzeba go przekonwertować.",
        "pn_rest2b": "Upuść na mnie 3MF: przygotuję go dla twojej {0}.",
        "pn_zone": "Upuść tu 3MF",
        "pn_drag": "Upuść!",
        "pn_drag2": "Wezmę go tutaj, nie trzeba iść do karty.",
        "pn_zone_drag": "Puść swój 3MF",
        "pn_offer": "Mniam!",
        "pn_offer2": "Ten 3MF nie jest ustawiony dla twojej {0}.",
        "pn_eat": "Zjedz go",
        "pn_later": "Nie teraz",
        "pn_offer_hint": "Przed konwersją możesz zmienić profile i dodać kolory.",
        "pn_chew": "Przeżuwam…",
        "pn_an_hint": "Kliknij kropkę, żeby zmienić kolor. Wszystko można też ustawić w karcie Munch-3MF.",
        "pn_pads_edit": "Wybierz filament dla tych miejsc",
        "pn_pads": "wolne miejsca",
        "pn_keep_1": "twoja szpula",
        "pn_keep_n": "twoje szpule",
        "pn_conv": "Robię twój projekt…",
        "pn_done": "Gotowe!",
        "pn_done_hint": "Potem {0} (Ctrl+O), wklej ścieżkę i potwierdź.",
        "pn_menu": "Plik › Otwórz projekt",
        "pn_err": "Fuj!",
        "pn_ok": "OK",
        "pn_h": "Gdy Orca otwiera 3MF nieustawiony dla twojej drukarki",
        "pn_mode_panel": "U1 pojawia się obok płyty (Przygotowanie i Podgląd)",
        "pn_mode_notif": "tylko powiadomienie",
        "pn_mode_off": "nic",
        "pn_show": "Postaw U1 na karcie „Przygotowanie”",
        "pn_shown": "Czeka na kartach „Przygotowanie” i „Podgląd”.",
        "pn_mode_label": "Gdy 3MF nie jest ustawiony:",
        "pn_opt_panel": "pojawiam się tutaj",
        "pn_opt_notif": "powiadomienie",
        "pn_opt_off": "nic",
        "pn_bye": "Dobrze, chowam się.",
        "pn_bye2": "Żeby mnie przywrócić: karta Munch-3MF, Ustawienia.",
        "when_saved": "zapisane {0:02d}.{1:02d}. o {3:02d}:{4:02d}",
        "cap_saved": "Ustawienia twojej {0} zapisane.",
        "cap_current": "Bieżące ustawienia zapisane do konwersji.",
        "out_saved": "Folder zapisany.",
        "err_out_dir": "Nie znaleziono folderu: {0}",
        "dest_in": "w folderze {0}",
        "downloads": "Pobrane",
        "out_plate1": "{0} - {2} - płyta {1}.3mf",
        "out_plateN": "{0} - {2} - płyty {1}.3mf",
        "unknown_app": "nieznany program",
        "another_slicer": "inny slicer",
        "unknown": "nieznany",
        "unnamed": "bez nazwy",
        "mix": "mieszanka {0}+{1}",
        "p_analysing": "Analizuję {0}…",
        "p_converting": "Konwertuję…",
        "p_file": "Plik {0} z {1}…",
        "w_cfg_unreadable": "Ustawienia oryginalnego projektu są nieczytelne: zostają pominięte.",
        "w_obj_unreadable": "Ustawienia obiektów są nieczytelne: kolory obiektów zostają pominięte.",
        "w_mixed_orca": "Projekt używa kolorów mieszanych (mieszane filamenty Orca): każdy staje się "
                        "jednolitym kolorem z własnym filamentem.",
        "w_mixed_fs": "Projekt używa kolorów mieszanych (Snapmaker Orca Full Spectrum): każdy staje się "
                      "jednolitym kolorem z własnym filamentem.",
        "w_paint": "Część malowania jest nieczytelna: zostaje bez zmian.",
        "w_paint_max": "Ponad {0} kolorów: Orca maluje tylko pierwszymi {0} filamentami.",
        "w_plate": "Płyta {0} „{1}”: {2}.",
        "w_too_big": "za duży na twój stół ({0:.0f} x {1:.0f} mm)",
        "w_material": "Filament {0} ({1}): model chce {2}, wybrany profil „{3}” to {4}. W razie potrzeby "
                      "zmień go w Orca.",
        "err_not_3mf": "ten plik nie jest plikiem 3MF (nieczytelne archiwum)",
        "err_no_model": "ten 3MF nie zawiera modelu 3D",
        "err_ref_unreadable": "nieczytelny projekt wzorcowy ({0})",
        "err_ref_not_orca": "projekt wzorcowy musi pochodzić z OrcaSlicer (znaleziono: {0})",
        "err_sliced": "to już pocięty plik (.gcode.3mf): nie zawiera modelu. Pobierz oryginalny projekt 3MF.",
        "err_no_part": "brak części w tym 3MF",
        "err_profile": "nieznany profil {0}: przeanalizuj plik jeszcze raz",
        "err_no_slot": "filament {0} nie ma miejsca: przeanalizuj plik jeszcze raz",
        "err_too_many_extra": "za dużo dodatkowych kolorów: najwyżej {0} filamentów na plik",
        "err_gone": "żaden 3MF nie jest już otwarty: otwórz go znowu w Orca albo upuść na mnie",
        "err_panel": "ten OrcaSlicer nie umie pokazać panelu (potrzebna wersja 2.5.1 lub nowsza)",
        "err_plates_missing": "płyty pominięte w planie: {0}",
        "err_not_found": "nie znaleziono pliku: {0}",
        "err_lost": "analiza utracona: przeanalizuj plik jeszcze raz",
        "err_nothing": "nic do zapisania: uruchom konwersję jeszcze raz",
        "err_denied": "Orca odmówiła dostępu: {0}",
        "err_generic": "Błąd: {0}",
        "err_in_file": "{0}: {1}",
        "err_analyse": "Nie udało się przeanalizować {0}: {1}",
        "err_convert": "Konwersja się nie udała: {0}",
        "err_storage": "folder danych wtyczki niedostępny",
        "n_foreign": "„{0}” pochodzi z {1}{2}: kolory i ustawienia nie są dopasowane do twojej {3}.",
        "n_link": "Przygotuj konwersję w karcie Munch-3MF",
        "n_ready": "Konwersja „{0}” gotowa: otwórz kartę Munch-3MF.",
        "n_error": "Munch-3MF: {0}",
        "col_black": "czarny",
        "col_white": "biały",
        "col_lightgrey": "jasnoszary",
        "col_grey": "szary",
        "col_darkgrey": "ciemnoszary",
        "col_brown": "brązowy",
        "col_beige": "beżowy",
        "col_red": "czerwony",
        "col_orange": "pomarańczowy",
        "col_yellow": "żółty",
        "col_green": "zielony",
        "col_turquoise": "turkusowy",
        "col_blue": "niebieski",
        "col_purple": "fioletowy",
        "col_pink": "różowy",
        "col_lightpink": "jasnoróżowy",
        "grp_system": "Profile systemowe",
        "w_system": "Żaden z twoich profili nie jest {0}: proponuję „{1}”, profil Orca dla twojej drukarki. "
                    "Sprawdź go przed drukiem.",
        "w_no_profile": "Brak profilu {0} dla twojej drukarki, ani twojego, ani w Orca: wybierz podobny i "
                        "sprawdź temperatury.",
        "err_system_gone": "Nie znaleziono profilu Orca „{0}”: przeanalizuj plik jeszcze raz",
        "mem_used": "twój wybór z ostatniego razu",
        "mem_text": "Gdy zmienisz profil koloru, następnym razem zostanie wybrany znowu dla tego samego "
                    "koloru i materiału.",
        "mem_count": "Zapamiętane kolory: {0}.",
        "mem_forget": "Zapomnij moje wybory profili",
        "mem_forgot": "Zapomniane.",
        "sup_keep": "Zachowaj podpory autora",
        "sup_hint": "W przeciwnym razie podpory z twoich ustawień.",
        "sup_tree": "podpory drzewiaste",
        "sup_normal": "zwykłe podpory",
        "sup_objects": "podpory na niektórych obiektach",
        "sup_fil": "podpora {0} {1}",
        "sup_iface": "interfejs {0} {1}",
        "err_prusa_sla": "Projekt PrusaSlicer dla drukarki żywicznej (SLA): nie ma czego konwertować dla "
                         "drukarki z filamentem",
        "w_prusa_keys": "Nieprzeniesione ustawienia obiektów z PrusaSlicer: {0}.",
        "need_tpl": "Potrzebuję twoich ustawień: wybierz w Orca swoją drukarkę i profile, a potem kliknij "
                    "„Zapisz bieżące ustawienia Orca”.",
        "err_not_fff": "otwarty projekt nie ma drukarki z filamentem (FFF)",
        "badge_ok0": "już ustawiony dla Orca",
        "pn_rest2c": "Upuść na mnie 3MF: przygotuję go dla twojej drukarki.",
        "pn_offer2g": "Ten 3MF nie jest ustawiony dla twojej drukarki.",
        "n_foreign0": "„{0}” pochodzi z {1}{2}: kolory i ustawienia nie są dopasowane do twojej drukarki.",
        "pads_box_one": "Miejsce {0} to slot twojego boxa, którego model nie używa: szpula zostaje, kolor i "
                        "profil wybierasz sam.",
        "pads_box_many": "Miejsca {0} i {1} to sloty twojego boxa, których model nie używa: szpule zostają, "
                         "kolory i profile wybierasz sam.",
        "need_heads": "Filamenty: {0}, głowice: {1}. Twoja {2} mieści naraz tylko {1}.",
        "need_box": "Kolory: {0}, sloty: {1}. Twoja {2} potrzebuje więcej szpul (jeszcze jednego boxa).",
        "need_one": "Kolory: {0} przy jednej szpuli: zaznacz „Wszystko w jednym kolorze” albo zmieniaj szpule "
                    "w trakcie druku.",
        "need_split": "Zaznacz „Jeden plik na płytę”: każdy plik ma tylko kolory swojej płyty.",
        "one_color": "Wszystko w jednym kolorze",
        "one_color_hint": "Twoja drukarka ma jedną szpulę: wszystkie części i malowanie idą na twój filament.",
        "all_colors": "wszystkie kolory ({0})",
        "all_colors_sub": "na twojej szpuli",
        "nozzle_card": "Dysza",
        "nozzle_left": "Lewa dysza",
        "nozzle_right": "Prawa dysza",
        "nozzle_n": "Dysza {0}",
        "nozzles_more": "dysze {0}–{1}",
        "heads_more": "głowice {0}–{1}",
        "via_more": "poza głowicami",
        "kind_tools": "głowice: {0}",
        "kind_box": "1 dysza, filamenty: {0}",
        "kind_multi": "dysze: {0}, filamenty: {1}",
        "kind_single": "1 dysza, 1 filament",
        "n_filament1": "1 filament",
        "rig_sub_box": "Twoje filamenty, w kolejności z ustawień (kolejność twojego boxa), i dysza, którą "
                       "zasilają.",
        "rig_sub_multi": "Twoje filamenty, w kolejności z ustawień, i twoje dysze ({0}).",
        "pick_printer": "Dla",
        "forget_printer": "Usuń",
        "forget_printer_tt": "Zapomnij zapisane ustawienia tej drukarki",
        "printers_hint": "Inna drukarka? Wybierz ją w Orca ze swoimi profilami i zapisz jej ustawienia: "
                         "przełączasz się między nimi tutaj i w karcie.",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "Zmień",
        "edit_tt": "Zmień te ustawienia tutaj, bez wracania do Orca",
        "edit_hint": "To, co tu zmienisz, posłuży do konwersji. Sama Orca się nie zmienia.",
        "edit_loading": "Czytam twoje profile w Orca…",
        "edit_save": "Zapisz",
        "edit_color": "Kolor szpuli",
        "edit_bed": "Płyta",
        "cap_edited": "Ustawienia twojej {0} zmienione.",
        "when_edited": "zmienione {0:02d}.{1:02d}. o {3:02d}:{4:02d}",
        "err_edit_stale": "twoje ustawienia zmieniły się w międzyczasie: kliknij ponownie „Zmień”",
        "err_edit_gone": "profilu „{0}” nie ma już w Orca",
    },
    "pt": {
        "lang_name": "Português (Brasil)",
        "lang_auto": "Auto (idioma do Orca)",
        "lang_title": "Idioma da aba",
        "sub": "qualquer 3MF → sua impressora",
        "lead": "MakerWorld / Bambu Studio, Printables / PrusaSlicer, Snapmaker Orca, outros forks do Orca: "
                "exatamente as cores do modelo (um filamento por cor), a pintura e as placas, com as "
                "<b>suas</b> configurações.",
        "h_analysis": "Análise",
        "h_result": "Arquivos prontos",
        "h_tpl": "Suas configurações para a conversão",
        "h_src": "O 3MF para comer",
        "capture": "Salvar as configurações atuais do Orca",
        "recent_title": "Últimos 3MF nos seus Downloads",
        "refresh": "Atualizar",
        "searching": "Procurando…",
        "path_ph": "Ou cole o caminho de um 3MF (clique com o botão direito no arquivo › Copiar como caminho)",
        "analyse": "Analisar",
        "browse": "Procurar…",
        "drop_hint": "Solte um 3MF na U1: ela está com fome.",
        "drop": "Nham! Solte…",
        "u1_click": "ou clique nela para escolher um arquivo",
        "u1_title": "Solte um 3MF aqui, ou clique para escolher",
        "u1_chomp": "Crunch!",
        "u1_chew": "Mastigando…",
        "u1_burp": "Arroto! {0}",
        "u1_spit": "Eca! Isso não é um 3MF.",
        "u1_sick": "Eca! Esse não desce.",
        "tpl_saved": "Configurações salvas",
        "tpl_current": "Configurações atuais do Orca",
        "badge_foreign": "do projeto aberto",
        "tpl_hint": "Escolha sua impressora e suas configurações de sempre no Orca (bicos, processo, placa, "
                    "filamentos) e clique em “Salvar”: elas serão usadas em todas as conversões.",
        "nozzles": "bicos",
        "except": "exceto",
        "hf": "High flow",
        "std": "Padrão",
        "bed_tpei": "Placa PEI Texturizada",
        "bed_cool": "Placa Fria",
        "bed_eng": "Placa de Engenharia",
        "bed_hot": "Placa de Alta Temperatura",
        "bed_tack": "Placa SuperTack",
        "bed_tcool": "Placa Fria Texturizada",
        "badge_unreadable": "ilegível",
        "badge_sliced": "já fatiado",
        "badge_todo": "a converter",
        "badge_ok": "já para a sua {0}",
        "color1": "cor",
        "colorN": "cores",
        "color2": "cores",
        "mb": "MB",
        "kb": "KB",
        "ago_now": "agora mesmo",
        "ago_min": "há {0} min",
        "ago_h": "há {0} h",
        "ago_d": "há {0} d",
        "opened_in_orca": "aberto no Orca",
        "no_3mf": "Nenhum 3MF em {0}.",
        "analysing": "Analisando…",
        "by": "por",
        "nozzle": "bico",
        "bed": "mesa",
        "plate1": "placa",
        "plateN": "placas",
        "plate2": "placas",
        "one_per_plate": "Um arquivo por placa",
        "file_n": "Arquivo {0}: ",
        "n_filaments": "{0} filamentos",
        "th_color": "Cor do modelo",
        "th_profile": "Perfil de filamento",
        "pad_name": "posição livre",
        "pad_sub": "sem cor do modelo",
        "extra_name": "cor extra",
        "extra_sub": "não usada pelo modelo",
        "extras_note": "As cores extras não são usadas por nenhuma peça: elas estarão no projeto, prontas "
                       "para pintar ou mudar a cor de uma peça no Orca.",
        "add_color": "+ Adicionar uma cor",
        "grp_merge": "Juntar com",
        "merge_split": "separar",
        "merge_offer": "As cores {0} e {1} são iguais (mesma cor, mesmo material).",
        "merge_do": "Juntar",
        "merge_btn": "Juntar",
        "merge_btn_t": "Colocar esta cor no filamento de outra cor",
        "pv_model": "Cores do modelo",
        "pv_mine": "Suas cores",
        "pv_zoom": "Ver maior",
        "pv_note": "Prévia feita a partir da miniatura do modelo: próxima da peça real, não exata.",
        "pv_note2": "Prévia desenhada pelo Munch-3MF a partir das peças do modelo: cores certas, desenho simplificado.",
        "pal_custom": "Personalizado…",
        "mix_btn": "Mistura",
        "mix_btn_t": "Fazer esta cor misturando seus filamentos (camadas alternadas)",
        "mix_title": "Mistura para “{0}”",
        "mix_target": "Cor do modelo",
        "mix_want": "Cor desejada",
        "mix_effect": "Resultado",
        "mix_fils": "Filamentos misturados",
        "mix_add": "+ Adicionar um filamento",
        "mix_rm": "Remover este filamento",
        "mix_ratio": "Proporções",
        "mix_grad": "Degradê de baixo para cima",
        "mix_grad_s": "degradê",
        "mix_dir": "Sentido",
        "mix_curve": "Curva: clique para adicionar um ponto, arraste-o, clique com o botão direito para removê-lo.",
        "mix_line": "Linha reta",
        "mix_per_part": "Um degradê por peça",
        "mix_recos": "Misturas sugeridas (a mais próxima da cor do modelo primeiro)",
        "mix_same": "Não é o mesmo material ({0}): escolha filamentos do mesmo material.",
        "mix_note": "A cor vem de camadas alternadas: ela aparece principalmente nas laterais.",
        "mix_purge": "Sua impressora só tem um bico: cada troca de filamento faz purga, e uma mistura troca a cada camada.",
        "mix_ok": "Misturar",
        "mix_of": "mistura de {0}",
        "mix_edit": "alterar",
        "mix_undo": "desfazer",
        "mix_prof": "perfil do filamento {0}",
        "mix_used": "usado na mistura {0}",
        "mix_bad": "Refaça a mistura: um dos filamentos mudou.",
        "err_mix": "filamento {0}, mistura: {1}",
        "remove_color": "Remover esta cor",
        "max_colors": "no máximo {0} filamentos",
        "color_reset_prof": "voltar à cor do perfil",
        "warn_material": "o modelo pede {0}, este perfil é {1}",
        "mixed": "cor misturada",
        "same_n": "{0} filamentos idênticos",
        "pads_one": "O Orca mantém pelo menos uma posição por cabeça: a posição {0} não é usada pelo modelo, "
                    "a cor e o perfil ficam a seu critério.",
        "pads_many": "O Orca mantém pelo menos uma posição por cabeça: as posições {0} e {1} não são usadas "
                     "pelo modelo, as cores e os perfis ficam a seu critério.",
        "to_know": "Bom saber",
        "convert": "Converter",
        "convert_n": "Converter em {0} arquivos",
        "created_1": "O arquivo é criado {0}. Um filamento por cor do modelo, com o perfil escolhido.",
        "created_n": "Os arquivos são criados {0}. Um filamento por cor do modelo, com o perfil escolhido.",
        "converting": "Convertendo…",
        "copy_path": "Copiar caminho",
        "copied": "Copiado ✓",
        "open_hint": "No Orca: <b>Arquivo › Abrir Projeto</b> (Ctrl+O), cole o caminho e confirme. Suas "
                     "configurações e as cores já estão nele.",
        "not_3mf": "Este não é um arquivo 3MF: {0}",
        "too_big": "Arquivo grande demais para ser lido aqui ({0}): coloque-o em Downloads ou cole o caminho "
                   "dele.",
        "reading": "Lendo {0} ({1}/{2})…",
        "err_upload": "O arquivo não chegou inteiro: solte-o de novo.",
        "grp_slots": "Nas suas configurações",
        "grp_user": "Suas predefinições",
        "grp_other": "Para outra impressora",
        "pick_color": "Mudar a cor deste filamento",
        "color_changed": "cor alterada",
        "color_reset": "voltar à cor do modelo",
        "out_title": "Arquivos convertidos:",
        "out_beside": "ao lado do 3MF original",
        "out_downloads": "em Downloads",
        "out_folder": "nesta pasta",
        "out_ph": "Caminho da pasta (clique com o botão direito na pasta › Copiar como caminho)",
        "out_ok": "OK",
        "support": "Gostou do plugin? Pague um café para o Dragg ☕",
        "copy_link": "Copiar link",
        "home_sub": "Solte um arquivo na U1, ou escolha um dos seus Downloads.",
        "say_idle": "Estou com fome.",
        "say_idle2": "Solte um 3MF em mim, ou clique para escolher um.",
        "busy2": "Alguns segundos para provar tudo.",
        "say_done": "Estava delicioso!",
        "say_done2": "Outro 3MF? Solte em mim.",
        "mini2": "Veja o que encontrei no modelo.",
        "recent_sub": "Os mais recentes primeiro.",
        "edit": "Alterar",
        "settings": "Configurações",
        "rig_used": "Elas vão para todo projeto convertido.",
        "rig_sub": "Uma coluna por cabeça: seu filamento e seu bico.",
        "filament_n": "filamento {0}",
        "filament_more": "filamentos {0} a {1}",
        "via_ace": "via multiACE",
        "k_printer": "Impressora",
        "k_process": "Processo",
        "h_plates": "Placas",
        "h_before": "Antes de converter",
        "h_map": "Cores e filamentos",
        "map_sub": "Cada cor do modelo vira um filamento e mantém sua cor, qualquer que seja o perfil. Um "
                   "perfil pode servir para várias cores. Clique numa amostra para mudar a cor.",
        "map_busy": "A U1 está lendo as placas, as cores e a pintura.",
        "th_plates": "Placas",
        "need_ace": "{0} filamentos para 4 cabeças: acima de 4, sua U1 precisa do multiACE.",
        "need_ace2": "Sem multiACE? Marque “Um arquivo por placa”: cada arquivo só tem as cores da sua placa.",
        "all_good": "Nada de especial: está tudo pronto para converter.",
        "one_per_hint": "{0} arquivos, um por placa",
        "res_title": "Seu projeto está pronto",
        "res_title_n": "Seus {0} projetos estão prontos",
        "res_sub": "Suas configurações e as cores estão dentro.",
        "h_open": "Abra no Orca: 3 passos",
        "open_sub": "O Orca não deixa um plugin abrir um projeto sozinho.",
        "step_copy": "Copie o caminho do projeto",
        "step_open": "No Orca: Arquivo › Abrir Projeto",
        "step_paste": "Cole o caminho e confirme",
        "key_enter": "Enter",
        "orig_kept": "Seu arquivo original não é alterado.",
        "back": "Voltar às cores",
        "again": "Converter outro 3MF",
        "cancel": "Cancelar",
        "dlg_sub": "Estas configurações vão para todo projeto convertido: impressora, bicos, processo, placa "
                   "e filamentos. Um conjunto por impressora.",
        "saved_desc": "Elas continuam as mesmas até você substituí-las.",
        "current_desc": "As que o Orca mostra agora: mudam junto com o Orca.",
        "out_h": "Arquivos convertidos",
        "dlg_foot": "Suas escolhas ficam guardadas para a próxima vez.",
        "close": "Fechar",
        "pn_rest2": "Solte um 3MF em mim, ou abra-o no Orca: eu digo se ele precisa ser convertido.",
        "pn_rest2b": "Solte um 3MF em mim: eu deixo ele pronto para a sua {0}.",
        "pn_zone": "Solte um 3MF aqui",
        "pn_drag": "Solte!",
        "pn_drag2": "Eu pego aqui mesmo, não precisa ir à aba.",
        "pn_zone_drag": "Solte o seu 3MF",
        "pn_offer": "Nham!",
        "pn_offer2": "Este 3MF não está configurado para a sua {0}.",
        "pn_eat": "Comer",
        "pn_later": "Agora não",
        "pn_offer_hint": "Você pode mudar os perfis e adicionar cores antes de converter.",
        "pn_chew": "Mastigando…",
        "pn_an_hint": "Clique num ponto para mudar a cor. Tudo também pode ser ajustado na aba Munch-3MF.",
        "pn_pads_edit": "Escolha o filamento destas posições",
        "pn_pads": "posições livres",
        "pn_keep_1": "seu carretel",
        "pn_keep_n": "seus carretéis",
        "pn_conv": "Fazendo o seu projeto…",
        "pn_done": "Está pronto!",
        "pn_done_hint": "Depois {0} (Ctrl+O), cole o caminho e confirme.",
        "pn_menu": "Arquivo › Abrir Projeto",
        "pn_err": "Eca!",
        "pn_ok": "OK",
        "pn_h": "Quando o Orca abre um 3MF não configurado para a sua impressora",
        "pn_mode_panel": "a U1 aparece ao lado da placa (Preparar e Pré-visualizar)",
        "pn_mode_notif": "só uma notificação",
        "pn_mode_off": "nada",
        "pn_show": "Colocar a U1 em Preparar",
        "pn_shown": "Ela está esperando em Preparar e Pré-visualizar.",
        "pn_mode_label": "Quando um 3MF não está configurado:",
        "pn_opt_panel": "eu apareço aqui",
        "pn_opt_notif": "uma notificação",
        "pn_opt_off": "nada",
        "pn_bye": "Tá bom, vou me esconder.",
        "pn_bye2": "Para me trazer de volta: aba Munch-3MF, Configurações.",
        "when_saved": "salvas em {0:02d}/{1:02d} às {3:02d}:{4:02d}",
        "cap_saved": "Configurações da sua {0} salvas.",
        "cap_current": "Configurações atuais salvas para a conversão.",
        "out_saved": "Pasta salva.",
        "err_out_dir": "Pasta não encontrada: {0}",
        "dest_in": "em {0}",
        "downloads": "Downloads",
        "out_plate1": "{0} - {2} - placa {1}.3mf",
        "out_plateN": "{0} - {2} - placas {1}.3mf",
        "unknown_app": "software desconhecido",
        "another_slicer": "outro fatiador",
        "unknown": "desconhecido",
        "unnamed": "sem nome",
        "mix": "mistura {0}+{1}",
        "p_analysing": "Analisando {0}…",
        "p_converting": "Convertendo…",
        "p_file": "Arquivo {0} de {1}…",
        "w_cfg_unreadable": "As configurações do projeto original estão ilegíveis: elas são ignoradas.",
        "w_obj_unreadable": "As configurações dos objetos estão ilegíveis: as cores dos objetos são ignoradas.",
        "w_mixed_orca": "O projeto usa cores misturadas (filamentos misturados do Orca): cada uma vira uma "
                        "cor sólida com seu próprio filamento.",
        "w_mixed_fs": "O projeto usa cores misturadas (Snapmaker Orca Full Spectrum): cada uma vira uma cor "
                      "sólida com seu próprio filamento.",
        "w_paint": "Parte da pintura está ilegível: ela é mantida como está.",
        "w_paint_max": "Mais de {0} cores: o Orca só consegue pintar com os {0} primeiros filamentos.",
        "w_plate": "Placa {0} “{1}”: {2}.",
        "w_too_big": "grande demais para a sua mesa ({0:.0f} x {1:.0f} mm)",
        "w_material": "Filamento {0} ({1}): o modelo pede {2}, o perfil escolhido “{3}” é {4}. Troque no Orca "
                      "se precisar.",
        "err_not_3mf": "este arquivo não é um 3MF (arquivo compactado ilegível)",
        "err_no_model": "este 3MF não contém nenhum modelo 3D",
        "err_ref_unreadable": "projeto de referência ilegível ({0})",
        "err_ref_not_orca": "o projeto de referência precisa vir do OrcaSlicer (encontrado: {0})",
        "err_sliced": "este é um arquivo já fatiado (.gcode.3mf): ele não contém o modelo. Baixe o projeto "
                      "3MF original.",
        "err_no_part": "nenhuma peça neste 3MF",
        "err_profile": "perfil desconhecido {0}: analise o arquivo de novo",
        "err_no_slot": "o filamento {0} não tem posição: analise o arquivo de novo",
        "err_too_many_extra": "cores extras demais: no máximo {0} filamentos por arquivo",
        "err_gone": "nenhum 3MF aberto: abra-o de novo no Orca, ou solte-o em mim",
        "err_panel": "este OrcaSlicer não consegue mostrar o painel (é preciso a versão 2.5.1 ou mais recente)",
        "err_plates_missing": "placa(s) {0} deixada(s) fora do plano",
        "err_not_found": "arquivo não encontrado: {0}",
        "err_lost": "análise perdida: analise o arquivo de novo",
        "err_nothing": "nada para gravar: faça a conversão de novo",
        "err_denied": "Acesso negado pelo Orca: {0}",
        "err_generic": "Erro: {0}",
        "err_in_file": "{0}: {1}",
        "err_analyse": "Não foi possível analisar {0}: {1}",
        "err_convert": "A conversão falhou: {0}",
        "err_storage": "pasta de armazenamento do plugin indisponível",
        "n_foreign": "“{0}” vem de {1}{2}: cores e configurações não estão ajustadas para a sua {3}.",
        "n_link": "Preparar a conversão na aba Munch-3MF",
        "n_ready": "A conversão de “{0}” está pronta: abra a aba Munch-3MF.",
        "n_error": "Munch-3MF: {0}",
        "col_black": "preto",
        "col_white": "branco",
        "col_lightgrey": "cinza-claro",
        "col_grey": "cinza",
        "col_darkgrey": "cinza-escuro",
        "col_brown": "marrom",
        "col_beige": "bege",
        "col_red": "vermelho",
        "col_orange": "laranja",
        "col_yellow": "amarelo",
        "col_green": "verde",
        "col_turquoise": "turquesa",
        "col_blue": "azul",
        "col_purple": "roxo",
        "col_pink": "rosa",
        "col_lightpink": "rosa-claro",
        "grp_system": "Predefinições do sistema",
        "w_system": "Nenhum dos seus perfis é {0}: sugiro “{1}”, um perfil do Orca para a sua impressora. "
                    "Confira antes de imprimir.",
        "w_no_profile": "Nenhum perfil {0} para a sua impressora, nem seu nem no Orca: escolha um parecido e "
                        "confira as temperaturas.",
        "err_system_gone": "Perfil do Orca “{0}” não encontrado: analise o arquivo de novo",
        "mem_used": "sua escolha da última vez",
        "mem_text": "Quando você muda o perfil de uma cor, ele é escolhido de novo na próxima vez para a "
                    "mesma cor e o mesmo material.",
        "mem_count": "Cores lembradas: {0}.",
        "mem_forget": "Esquecer minhas escolhas de perfil",
        "mem_forgot": "Esquecido.",
        "sup_keep": "Manter os suportes do autor",
        "sup_hint": "Senão, os suportes das suas configurações.",
        "sup_tree": "suportes em árvore",
        "sup_normal": "suportes normais",
        "sup_objects": "suportes em alguns objetos",
        "sup_fil": "suporte {0} {1}",
        "sup_iface": "interface {0} {1}",
        "err_prusa_sla": "Projeto PrusaSlicer para impressora de resina (SLA): nada a converter para uma "
                         "impressora de filamento",
        "w_prusa_keys": "Configurações por objeto do PrusaSlicer não transferidas: {0}.",
        "need_tpl": "Preciso das suas configurações: escolha sua impressora e seus perfis no Orca e clique em "
                    "“Salvar as configurações atuais do Orca”.",
        "err_not_fff": "o projeto aberto não tem impressora de filamento (FFF)",
        "badge_ok0": "já configurado para o Orca",
        "pn_rest2c": "Solte um 3MF em mim: eu deixo ele pronto para a sua impressora.",
        "pn_offer2g": "Este 3MF não está configurado para a sua impressora.",
        "n_foreign0": "“{0}” vem de {1}{2}: cores e configurações não estão ajustadas para a sua impressora.",
        "pads_box_one": "A posição {0} é um espaço da sua caixa que o modelo não usa: o carretel continua "
                        "carregado, cor e perfil a seu critério.",
        "pads_box_many": "As posições {0} e {1} são espaços da sua caixa que o modelo não usa: os carretéis "
                         "continuam carregados, cores e perfis a seu critério.",
        "need_heads": "{0} filamentos para {1} cabeças: sua {2} só comporta {1} de cada vez.",
        "need_box": "{0} cores para {1} posições: sua {2} precisa de mais carretéis carregados (mais uma "
                    "caixa).",
        "need_one": "{0} cores para um só carretel: marque “Tudo em uma cor”, ou troque de carretel durante a "
                    "impressão.",
        "need_split": "Marque “Um arquivo por placa”: cada arquivo só tem as cores da sua placa.",
        "one_color": "Tudo em uma cor",
        "one_color_hint": "Sua impressora tem um só carretel: todas as peças e a pintura vão no seu filamento.",
        "all_colors": "todas as cores ({0})",
        "all_colors_sub": "no seu carretel",
        "nozzle_card": "Bico",
        "nozzle_left": "Bico esquerdo",
        "nozzle_right": "Bico direito",
        "nozzle_n": "Bico {0}",
        "nozzles_more": "bicos {0} a {1}",
        "heads_more": "cabeças {0} a {1}",
        "via_more": "além das cabeças",
        "kind_tools": "{0} cabeças",
        "kind_box": "1 bico, {0} filamentos",
        "kind_multi": "{0} bicos, {1} filamentos",
        "kind_single": "1 bico, 1 filamento",
        "n_filament1": "1 filamento",
        "rig_sub_box": "Seus filamentos, na ordem das suas configurações (a ordem da sua caixa), e o bico que "
                       "eles alimentam.",
        "rig_sub_multi": "Seus filamentos, na ordem das suas configurações, e seus {0} bicos.",
        "pick_printer": "Para",
        "forget_printer": "Remover",
        "forget_printer_tt": "Esquecer as configurações salvas desta impressora",
        "printers_hint": "Outra impressora? Escolha-a no Orca com seus perfis e salve as configurações dela: "
                         "você alterna entre elas aqui e na aba.",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "Alterar",
        "edit_tt": "Alterar essas configurações aqui, sem voltar ao Orca",
        "edit_hint": "O que você altera aqui é usado na conversão. O Orca não é alterado.",
        "edit_loading": "Lendo seus perfis no Orca…",
        "edit_save": "Salvar",
        "edit_color": "Cor do carretel",
        "edit_bed": "Placa",
        "cap_edited": "Configurações da sua {0} alteradas.",
        "when_edited": "alteradas em {0:02d}/{1:02d} às {3:02d}:{4:02d}",
        "err_edit_stale": "suas configurações mudaram nesse meio-tempo: clique de novo em “Alterar”",
        "err_edit_gone": "o perfil “{0}” não está mais no Orca",
    },
    "ru": {
        "lang_name": "Русский",
        "lang_auto": "Авто (язык Orca)",
        "lang_title": "Язык вкладки",
        "sub": "любой 3MF → твой принтер",
        "lead": "MakerWorld / Bambu Studio, Printables / PrusaSlicer, Snapmaker Orca, другие форки Orca: "
                "точно цвета модели (один филамент на цвет), покраска и столы, с <b>твоими</b> настройками.",
        "h_analysis": "Анализ",
        "h_result": "Файлы готовы",
        "h_tpl": "Твои настройки для конвертации",
        "h_src": "3MF на съедение",
        "capture": "Сохранить текущие настройки Orca",
        "recent_title": "Последние 3MF в «Загрузках»",
        "refresh": "Обновить",
        "searching": "Поиск…",
        "path_ph": "Или вставь путь к 3MF (правый клик по файлу › Копировать как путь)",
        "analyse": "Анализировать",
        "browse": "Обзор…",
        "drop_hint": "Брось 3MF на U1: она проголодалась.",
        "drop": "Ням! Бросай…",
        "u1_click": "или нажми на неё, чтобы выбрать файл",
        "u1_title": "Брось сюда 3MF или нажми, чтобы выбрать",
        "u1_chomp": "Хрум!",
        "u1_chew": "Жую…",
        "u1_burp": "Ик! {0}",
        "u1_spit": "Фу! Это не 3MF.",
        "u1_sick": "Фу! Это не проглотить.",
        "tpl_saved": "Сохранённые настройки",
        "tpl_current": "Текущие настройки Orca",
        "badge_foreign": "из открытого проекта",
        "tpl_hint": "Выбери в Orca свой принтер и привычные настройки (сопла, процесс, стол, филаменты), "
                    "затем нажми «Сохранить»: они будут использоваться при каждой конвертации.",
        "nozzles": "сопла",
        "except": "кроме",
        "hf": "High flow",
        "std": "Стандартное",
        "bed_tpei": "Текстурный лист с PEI",
        "bed_cool": "Cool Plate",
        "bed_eng": "Engineering Plate",
        "bed_hot": "High Temp Plate",
        "bed_tack": "SuperTack Plate",
        "bed_tcool": "Textured Cool Plate",
        "badge_unreadable": "не читается",
        "badge_sliced": "уже нарезан",
        "badge_todo": "нужна конвертация",
        "badge_ok": "уже для твоего {0}",
        "color1": "цвет",
        "colorN": "цветов",
        "color2": "цвета",
        "mb": "МБ",
        "kb": "КБ",
        "ago_now": "только что",
        "ago_min": "{0} мин назад",
        "ago_h": "{0} ч назад",
        "ago_d": "{0} д назад",
        "opened_in_orca": "открыт в Orca",
        "no_3mf": "В папке {0} нет 3MF.",
        "analysing": "Анализ…",
        "by": "автор:",
        "nozzle": "сопло",
        "bed": "стол",
        "plate1": "стол",
        "plateN": "столов",
        "plate2": "стола",
        "one_per_plate": "Один файл на стол",
        "file_n": "Файл {0}: ",
        "n_filaments": "филаментов: {0}",
        "th_color": "Цвет модели",
        "th_profile": "Профиль филамента",
        "pad_name": "свободная ячейка",
        "pad_sub": "нет цвета модели",
        "extra_name": "доп. цвет",
        "extra_sub": "не используется моделью",
        "extras_note": "Дополнительные цвета не используются ни одной деталью: они будут в проекте, готовые "
                       "для покраски или смены цвета детали в Orca.",
        "add_color": "+ Добавить цвет",
        "grp_merge": "Объединить с",
        "merge_split": "разделить",
        "merge_offer": "Цвета {0} и {1} одинаковые (тот же цвет, тот же материал).",
        "merge_do": "Объединить",
        "merge_btn": "Объединить",
        "merge_btn_t": "Поставить этот цвет на филамент другого цвета",
        "pv_model": "Цвета модели",
        "pv_mine": "Твои цвета",
        "pv_zoom": "Увеличить",
        "pv_note": "Предпросмотр по миниатюре модели: близко к настоящей печати, но не точно.",
        "pv_note2": "Предпросмотр нарисован Munch-3MF по деталям модели: цвета верные, изображение упрощённое.",
        "pal_custom": "Свой цвет…",
        "mix_btn": "Смешать",
        "mix_btn_t": "Получить этот цвет, смешав твои филаменты (чередующиеся слои)",
        "mix_title": "Смесь для «{0}»",
        "mix_target": "Цвет модели",
        "mix_want": "Нужный цвет",
        "mix_effect": "Результат",
        "mix_fils": "Смешиваемые филаменты",
        "mix_add": "+ Добавить филамент",
        "mix_rm": "Убрать этот филамент",
        "mix_ratio": "Пропорции",
        "mix_grad": "Градиент снизу вверх",
        "mix_grad_s": "градиент",
        "mix_dir": "Направление",
        "mix_curve": "Кривая: щёлкни, чтобы добавить точку, перетащи её, правый щелчок — удалить.",
        "mix_line": "Прямая линия",
        "mix_per_part": "Градиент для каждой детали",
        "mix_recos": "Рекомендуемые смеси (сначала ближайшая к цвету модели)",
        "mix_same": "Разные материалы ({0}): выбери филаменты из одного материала.",
        "mix_note": "Цвет получается из чередующихся слоёв: он виден в основном по бокам.",
        "mix_purge": "У твоего принтера одно сопло: каждая смена филамента — это продувка, а смесь меняет его на каждом слое.",
        "mix_ok": "Смешать",
        "mix_of": "смесь {0}",
        "mix_edit": "изменить",
        "mix_undo": "отменить",
        "mix_prof": "профиль филамента {0}",
        "mix_used": "в смеси {0}",
        "mix_bad": "Смесь нужно сделать заново: один из её филаментов изменился.",
        "err_mix": "филамент {0}, смесь: {1}",
        "remove_color": "Убрать этот цвет",
        "max_colors": "не больше {0} филаментов",
        "color_reset_prof": "вернуть цвет профиля",
        "warn_material": "модели нужен {0}, этот профиль — {1}",
        "mixed": "смешанный цвет",
        "same_n": "одинаковых филаментов: {0}",
        "pads_one": "Orca оставляет хотя бы одну ячейку на голову: ячейка {0} не используется моделью, цвет и "
                    "профиль — на твой выбор.",
        "pads_many": "Orca оставляет хотя бы одну ячейку на голову: ячейки {0} и {1} не используются моделью, "
                     "цвета и профили — на твой выбор.",
        "to_know": "Полезно знать",
        "convert": "Конвертировать",
        "convert_n": "Конвертировать (файлов: {0})",
        "created_1": "Файл будет создан {0}. Один филамент на цвет модели, с выбранным профилем.",
        "created_n": "Файлы будут созданы {0}. Один филамент на цвет модели, с выбранным профилем.",
        "converting": "Конвертация…",
        "copy_path": "Копировать путь",
        "copied": "Скопировано ✓",
        "open_hint": "В Orca: <b>Файл › Открыть проект</b> (Ctrl+O), вставь путь и подтверди. Твои настройки "
                     "и цвета уже внутри.",
        "not_3mf": "Это не файл 3MF: {0}",
        "too_big": "Файл слишком большой, чтобы прочитать его здесь ({0}): положи его в «Загрузки» или вставь "
                   "путь к нему.",
        "reading": "Чтение {0} ({1}/{2})…",
        "err_upload": "Файл пришёл не полностью: перетащи его ещё раз.",
        "grp_slots": "В твоих настройках",
        "grp_user": "Твои профили",
        "grp_other": "Для другого принтера",
        "pick_color": "Изменить цвет этого филамента",
        "color_changed": "цвет изменён",
        "color_reset": "вернуть цвет модели",
        "out_title": "Сконвертированные файлы:",
        "out_beside": "рядом с исходным 3MF",
        "out_downloads": "в «Загрузках»",
        "out_folder": "в этой папке",
        "out_ph": "Путь к папке (правый клик по папке › Копировать как путь)",
        "out_ok": "OK",
        "support": "Нравится плагин? Угости Dragg кофе ☕",
        "copy_link": "Копировать ссылку",
        "home_sub": "Брось файл на U1 или выбери его из «Загрузок».",
        "say_idle": "Я голодная.",
        "say_idle2": "Брось на меня 3MF или нажми, чтобы выбрать.",
        "busy2": "Пара секунд, чтобы всё распробовать.",
        "say_done": "Было очень вкусно!",
        "say_done2": "Ещё 3MF? Бросай на меня.",
        "mini2": "Вот что я нашла в модели.",
        "recent_sub": "Сначала новые.",
        "edit": "Изменить",
        "settings": "Настройки",
        "rig_used": "Они попадают в каждый сконвертированный проект.",
        "rig_sub": "Одна колонка на голову: её филамент и сопло.",
        "filament_n": "филамент {0}",
        "filament_more": "филаменты {0}–{1}",
        "via_ace": "через multiACE",
        "k_printer": "Принтер",
        "k_process": "Процесс",
        "h_plates": "Столы",
        "h_before": "Перед конвертацией",
        "h_map": "Цвета и филаменты",
        "map_sub": "Каждый цвет модели становится филаментом и сохраняет свой цвет, какой бы ни был профиль. "
                   "Один профиль может служить нескольким цветам. Нажми на образец, чтобы изменить цвет.",
        "map_busy": "U1 читает столы, цвета и покраску.",
        "th_plates": "Столы",
        "need_ace": "Филаментов: {0}, голов: 4. Больше 4 — твоей U1 нужен multiACE.",
        "need_ace2": "Нет multiACE? Отметь «Один файл на стол»: в каждом файле будут только цвета его стола.",
        "all_good": "Ничего особенного: всё готово к конвертации.",
        "one_per_hint": "файлов: {0}, по одному на стол",
        "res_title": "Твой проект готов",
        "res_title_n": "Твои проекты готовы ({0})",
        "res_sub": "Твои настройки и цвета внутри.",
        "h_open": "Открой его в Orca: 3 шага",
        "open_sub": "Orca не позволяет плагину самому открыть проект.",
        "step_copy": "Скопируй путь к проекту",
        "step_open": "В Orca: Файл › Открыть проект",
        "step_paste": "Вставь путь и подтверди",
        "key_enter": "Enter",
        "orig_kept": "Исходный файл не меняется.",
        "back": "Назад к цветам",
        "again": "Конвертировать другой 3MF",
        "cancel": "Отмена",
        "dlg_sub": "Эти настройки попадают в каждый сконвертированный проект: принтер, сопла, процесс, стол и "
                   "филаменты. Один набор на принтер.",
        "saved_desc": "Они не меняются, пока ты их не заменишь.",
        "current_desc": "Те, что сейчас в Orca: меняются вместе с Orca.",
        "out_h": "Сконвертированные файлы",
        "dlg_foot": "Твой выбор сохранится до следующего раза.",
        "close": "Закрыть",
        "pn_rest2": "Брось на меня 3MF или открой его в Orca: я скажу, нужно ли его конвертировать.",
        "pn_rest2b": "Брось на меня 3MF: я подготовлю его для твоего {0}.",
        "pn_zone": "Брось сюда 3MF",
        "pn_drag": "Бросай!",
        "pn_drag2": "Я возьму его прямо здесь, вкладка не нужна.",
        "pn_zone_drag": "Отпусти свой 3MF",
        "pn_offer": "Ням!",
        "pn_offer2": "Этот 3MF не настроен для твоего {0}.",
        "pn_eat": "Съесть",
        "pn_later": "Не сейчас",
        "pn_offer_hint": "Перед конвертацией можно сменить профили и добавить цвета.",
        "pn_chew": "Жую…",
        "pn_an_hint": "Нажми на точку, чтобы изменить цвет. Всё это можно настроить и во вкладке Munch-3MF.",
        "pn_pads_edit": "Выбери филамент для этих ячеек",
        "pn_pads": "свободные ячейки",
        "pn_keep_1": "твоя катушка",
        "pn_keep_n": "твои катушки",
        "pn_conv": "Делаю твой проект…",
        "pn_done": "Готово!",
        "pn_done_hint": "Потом {0} (Ctrl+O), вставь путь и подтверди.",
        "pn_menu": "Файл › Открыть проект",
        "pn_err": "Фу!",
        "pn_ok": "OK",
        "pn_h": "Когда Orca открывает 3MF, не настроенный для твоего принтера",
        "pn_mode_panel": "U1 появляется рядом со столом (Подготовка и Просмотр нарезки)",
        "pn_mode_notif": "только уведомление",
        "pn_mode_off": "ничего",
        "pn_show": "Поставить U1 во вкладку «Подготовка»",
        "pn_shown": "Она ждёт во вкладках «Подготовка» и «Просмотр нарезки».",
        "pn_mode_label": "Когда 3MF не настроен:",
        "pn_opt_panel": "я появляюсь здесь",
        "pn_opt_notif": "уведомление",
        "pn_opt_off": "ничего",
        "pn_bye": "Хорошо, я спрячусь.",
        "pn_bye2": "Чтобы вернуть меня: вкладка Munch-3MF, Настройки.",
        "when_saved": "сохранены {0:02d}.{1:02d} в {3:02d}:{4:02d}",
        "cap_saved": "Настройки твоего {0} сохранены.",
        "cap_current": "Текущие настройки сохранены для конвертации.",
        "out_saved": "Папка сохранена.",
        "err_out_dir": "Папка не найдена: {0}",
        "dest_in": "в папке {0}",
        "downloads": "Загрузки",
        "out_plate1": "{0} - {2} - стол {1}.3mf",
        "out_plateN": "{0} - {2} - столы {1}.3mf",
        "unknown_app": "неизвестная программа",
        "another_slicer": "другой слайсер",
        "unknown": "неизвестно",
        "unnamed": "без имени",
        "mix": "смесь {0}+{1}",
        "p_analysing": "Анализ {0}…",
        "p_converting": "Конвертация…",
        "p_file": "Файл {0} из {1}…",
        "w_cfg_unreadable": "Настройки исходного проекта не читаются: они пропущены.",
        "w_obj_unreadable": "Настройки объектов не читаются: цвета объектов пропущены.",
        "w_mixed_orca": "Проект использует смешанные цвета (смешанные филаменты Orca): каждый становится "
                        "сплошным цветом со своим филаментом.",
        "w_mixed_fs": "Проект использует смешанные цвета (Snapmaker Orca Full Spectrum): каждый становится "
                      "сплошным цветом со своим филаментом.",
        "w_paint": "Часть покраски не читается: она оставлена как есть.",
        "w_paint_max": "Цветов больше {0}: Orca красит только первыми {0} филаментами.",
        "w_plate": "Стол {0} «{1}»: {2}.",
        "w_too_big": "слишком большой для твоего стола ({0:.0f} x {1:.0f} мм)",
        "w_material": "Филамент {0} ({1}): модели нужен {2}, выбранный профиль «{3}» — {4}. При необходимости "
                      "поменяй его в Orca.",
        "err_not_3mf": "этот файл не 3MF (архив не читается)",
        "err_no_model": "в этом 3MF нет 3D-модели",
        "err_ref_unreadable": "эталонный проект не читается ({0})",
        "err_ref_not_orca": "эталонный проект должен быть из OrcaSlicer (найдено: {0})",
        "err_sliced": "это уже нарезанный файл (.gcode.3mf): в нём нет модели. Скачай исходный проект 3MF.",
        "err_no_part": "в этом 3MF нет деталей",
        "err_profile": "неизвестный профиль {0}: проанализируй файл заново",
        "err_no_slot": "у филамента {0} нет ячейки: проанализируй файл заново",
        "err_too_many_extra": "слишком много доп. цветов: не больше {0} филаментов на файл",
        "err_gone": "открытого 3MF больше нет: открой его снова в Orca или брось на меня",
        "err_panel": "этот OrcaSlicer не умеет показывать панель (нужна версия 2.5.1 или новее)",
        "err_plates_missing": "столы не попали в план: {0}",
        "err_not_found": "файл не найден: {0}",
        "err_lost": "анализ потерян: проанализируй файл заново",
        "err_nothing": "нечего записывать: запусти конвертацию заново",
        "err_denied": "Orca отказала в доступе: {0}",
        "err_generic": "Ошибка: {0}",
        "err_in_file": "{0}: {1}",
        "err_analyse": "Не удалось проанализировать {0}: {1}",
        "err_convert": "Не удалось сконвертировать: {0}",
        "err_storage": "папка хранилища плагина недоступна",
        "n_foreign": "«{0}» — из {1}{2}: цвета и настройки не подогнаны под твой {3}.",
        "n_link": "Подготовить конвертацию во вкладке Munch-3MF",
        "n_ready": "Конвертация «{0}» готова: открой вкладку Munch-3MF.",
        "n_error": "Munch-3MF: {0}",
        "col_black": "чёрный",
        "col_white": "белый",
        "col_lightgrey": "светло-серый",
        "col_grey": "серый",
        "col_darkgrey": "тёмно-серый",
        "col_brown": "коричневый",
        "col_beige": "бежевый",
        "col_red": "красный",
        "col_orange": "оранжевый",
        "col_yellow": "жёлтый",
        "col_green": "зелёный",
        "col_turquoise": "бирюзовый",
        "col_blue": "синий",
        "col_purple": "фиолетовый",
        "col_pink": "розовый",
        "col_lightpink": "светло-розовый",
        "grp_system": "Системные профили",
        "w_system": "Ни один из твоих профилей не {0}: предлагаю «{1}», профиль Orca для твоего принтера. "
                    "Проверь его перед печатью.",
        "w_no_profile": "Нет профиля {0} для твоего принтера — ни твоего, ни в Orca: выбери похожий и проверь "
                        "температуры.",
        "err_system_gone": "Профиль Orca «{0}» не найден: проанализируй файл заново",
        "mem_used": "твой выбор в прошлый раз",
        "mem_text": "Если ты меняешь профиль цвета, в следующий раз он снова будет выбран для того же цвета и "
                    "материала.",
        "mem_count": "Запомнено цветов: {0}.",
        "mem_forget": "Забыть мой выбор профилей",
        "mem_forgot": "Забыто.",
        "sup_keep": "Оставить поддержки автора",
        "sup_hint": "Иначе — поддержки из твоих настроек.",
        "sup_tree": "древовидные поддержки",
        "sup_normal": "обычные поддержки",
        "sup_objects": "поддержки на некоторых объектах",
        "sup_fil": "поддержка {0} {1}",
        "sup_iface": "интерфейс {0} {1}",
        "err_prusa_sla": "Проект PrusaSlicer для фотополимерного (SLA) принтера: для принтера с филаментом "
                         "конвертировать нечего",
        "w_prusa_keys": "Не перенесены настройки объектов PrusaSlicer: {0}.",
        "need_tpl": "Мне нужны твои настройки: выбери в Orca свой принтер и профили, затем нажми «Сохранить "
                    "текущие настройки Orca».",
        "err_not_fff": "в открытом проекте нет принтера с филаментом (FFF)",
        "badge_ok0": "уже настроен для Orca",
        "pn_rest2c": "Брось на меня 3MF: я подготовлю его для твоего принтера.",
        "pn_offer2g": "Этот 3MF не настроен для твоего принтера.",
        "n_foreign0": "«{0}» — из {1}{2}: цвета и настройки не подогнаны под твой принтер.",
        "pads_box_one": "Ячейка {0} — место в твоём боксе, которое модель не использует: катушка остаётся на "
                        "месте, цвет и профиль — на твой выбор.",
        "pads_box_many": "Ячейки {0} и {1} — места в твоём боксе, которые модель не использует: катушки "
                         "остаются на месте, цвета и профили — на твой выбор.",
        "need_heads": "Филаментов: {0}, голов: {1}. Твой {2} держит только {1} за раз.",
        "need_box": "Цветов: {0}, ячеек: {1}. Твоему {2} нужно больше катушек (ещё один бокс).",
        "need_one": "Цветов: {0} на одну катушку: отметь «Всё одним цветом» или меняй катушки во время печати.",
        "need_split": "Отметь «Один файл на стол»: в каждом файле будут только цвета его стола.",
        "one_color": "Всё одним цветом",
        "one_color_hint": "У твоего принтера одна катушка: все детали и покраска идут на твой филамент.",
        "all_colors": "все цвета ({0})",
        "all_colors_sub": "на твоей катушке",
        "nozzle_card": "Сопло",
        "nozzle_left": "Левое сопло",
        "nozzle_right": "Правое сопло",
        "nozzle_n": "Сопло {0}",
        "nozzles_more": "сопла {0}–{1}",
        "heads_more": "головы {0}–{1}",
        "via_more": "сверх голов",
        "kind_tools": "голов: {0}",
        "kind_box": "1 сопло, филаментов: {0}",
        "kind_multi": "сопел: {0}, филаментов: {1}",
        "kind_single": "1 сопло, 1 филамент",
        "n_filament1": "1 филамент",
        "rig_sub_box": "Твои филаменты в порядке настроек (порядок твоего бокса) и сопло, которое они питают.",
        "rig_sub_multi": "Твои филаменты в порядке настроек и твои сопла ({0}).",
        "pick_printer": "Для",
        "forget_printer": "Убрать",
        "forget_printer_tt": "Забыть сохранённые настройки этого принтера",
        "printers_hint": "Другой принтер? Выбери его в Orca со своими профилями и сохрани его настройки: "
                         "переключаться между ними можно здесь и во вкладке.",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "Изменить",
        "edit_tt": "Изменить эти настройки здесь, не возвращаясь в Orca",
        "edit_hint": "То, что ты меняешь здесь, используется для преобразования. Сама Orca не меняется.",
        "edit_loading": "Читаю твои профили в Orca…",
        "edit_save": "Сохранить",
        "edit_color": "Цвет катушки",
        "edit_bed": "Пластина",
        "cap_edited": "Настройки твоего {0} изменены.",
        "when_edited": "изменены {0:02d}.{1:02d} в {3:02d}:{4:02d}",
        "err_edit_stale": "твои настройки тем временем изменились: нажми «Изменить» ещё раз",
        "err_edit_gone": "профиля «{0}» больше нет в Orca",
    },
    "sv": {
        "lang_name": "Svenska",
        "lang_auto": "Auto (Orcas språk)",
        "lang_title": "Flikens språk",
        "sub": "vilken 3MF som helst → din skrivare",
        "lead": "MakerWorld / Bambu Studio, Printables / PrusaSlicer, Snapmaker Orca, andra Orca-forkar: "
                "exakt modellens färger (ett filament per färg), målningen och plattorna, med <b>dina</b> "
                "inställningar.",
        "h_analysis": "Analys",
        "h_result": "Filerna är klara",
        "h_tpl": "Dina inställningar för konverteringen",
        "h_src": "3MF:en att äta",
        "capture": "Spara Orcas nuvarande inställningar",
        "recent_title": "Senaste 3MF-filerna i Hämtade filer",
        "refresh": "Uppdatera",
        "searching": "Söker…",
        "path_ph": "Eller klistra in sökvägen till en 3MF (högerklicka på filen › Kopiera som sökväg)",
        "analyse": "Analysera",
        "browse": "Bläddra…",
        "drop_hint": "Släpp en 3MF på U1: hon är hungrig.",
        "drop": "Mums! Släpp den…",
        "u1_click": "eller klicka på henne för att välja en fil",
        "u1_title": "Släpp en 3MF här, eller klicka för att välja en",
        "u1_chomp": "Krasch!",
        "u1_chew": "Tuggar…",
        "u1_burp": "Rap! {0}",
        "u1_spit": "Usch! Det där är ingen 3MF.",
        "u1_sick": "Usch! Den går inte ner.",
        "tpl_saved": "Sparade inställningar",
        "tpl_current": "Orcas nuvarande inställningar",
        "badge_foreign": "från det öppna projektet",
        "tpl_hint": "Välj din skrivare och dina vanliga inställningar i Orca (munstycken, process, platta, "
                    "filament) och klicka sedan på ”Spara”: de används vid varje konvertering.",
        "nozzles": "munstycken",
        "except": "utom",
        "hf": "Högt flöde",
        "std": "Standard",
        "bed_tpei": "Texturerad PEI-platta",
        "bed_cool": "Cool Plate",
        "bed_eng": "Teknisk platta",
        "bed_hot": "High Temp Plate",
        "bed_tack": "SuperTack-platta",
        "bed_tcool": "Texturerad kall platta",
        "badge_unreadable": "oläsbar",
        "badge_sliced": "redan slicad",
        "badge_todo": "ska konverteras",
        "badge_ok": "redan för din {0}",
        "color1": "färg",
        "colorN": "färger",
        "color2": "färger",
        "mb": "MB",
        "kb": "kB",
        "ago_now": "nyss",
        "ago_min": "för {0} min sedan",
        "ago_h": "för {0} h sedan",
        "ago_d": "för {0} d sedan",
        "opened_in_orca": "öppen i Orca",
        "no_3mf": "Ingen 3MF i {0}.",
        "analysing": "Analyserar…",
        "by": "av",
        "nozzle": "munstycke",
        "bed": "bädd",
        "plate1": "platta",
        "plateN": "plattor",
        "plate2": "plattor",
        "one_per_plate": "En fil per platta",
        "file_n": "Fil {0}: ",
        "n_filaments": "{0} filament",
        "th_color": "Modellens färg",
        "th_profile": "Filamentprofil",
        "pad_name": "ledig plats",
        "pad_sub": "ingen modellfärg",
        "extra_name": "extra färg",
        "extra_sub": "används inte av modellen",
        "extras_note": "Extra färger används inte av någon del: de finns i projektet, redo att måla med eller "
                       "ge en del ny färg i Orca.",
        "add_color": "+ Lägg till en färg",
        "grp_merge": "Slå ihop med",
        "merge_split": "dela upp",
        "merge_offer": "Färgerna {0} och {1} är likadana (samma färg, samma material).",
        "merge_do": "Slå ihop",
        "merge_btn": "Slå ihop",
        "merge_btn_t": "Lägg den här färgen på en annan färgs filament",
        "pv_model": "Modellens färger",
        "pv_mine": "Dina färger",
        "pv_zoom": "Visa större",
        "pv_note": "Förhandsvisning gjord från modellens miniatyrbild: nära den riktiga utskriften, inte exakt.",
        "pv_note2": "Förhandsvisning ritad av Munch-3MF utifrån modellens delar: rätt färger, förenklad bild.",
        "pal_custom": "Anpassad…",
        "mix_btn": "Blanda",
        "mix_btn_t": "Gör den här färgen genom att blanda dina filament (växlande lager)",
        "mix_title": "Blandning för ”{0}”",
        "mix_target": "Modellens färg",
        "mix_want": "Önskad färg",
        "mix_effect": "Resultat",
        "mix_fils": "Blandade filament",
        "mix_add": "+ Lägg till ett filament",
        "mix_rm": "Ta bort det här filamentet",
        "mix_ratio": "Andelar",
        "mix_grad": "Övergång nerifrån och upp",
        "mix_grad_s": "övergång",
        "mix_dir": "Riktning",
        "mix_curve": "Kurva: klicka för att lägga till en punkt, dra den, högerklicka för att ta bort den.",
        "mix_line": "Rak linje",
        "mix_per_part": "En övergång per del",
        "mix_recos": "Föreslagna blandningar (närmast modellens färg först)",
        "mix_same": "Inte samma material ({0}): välj filament av samma material.",
        "mix_note": "Färgen kommer från växlande lager: den syns mest på sidorna.",
        "mix_purge": "Din skrivare har bara ett munstycke: varje filamentbyte rensar, och en blandning byter i varje lager.",
        "mix_ok": "Blanda",
        "mix_of": "blandning av {0}",
        "mix_edit": "ändra",
        "mix_undo": "ångra",
        "mix_prof": "profil för filament {0}",
        "mix_used": "används i blandning {0}",
        "mix_bad": "Blandningen måste göras om: ett av dess filament har ändrats.",
        "err_mix": "filament {0}, blandning: {1}",
        "remove_color": "Ta bort den här färgen",
        "max_colors": "högst {0} filament",
        "color_reset_prof": "tillbaka till profilens färg",
        "warn_material": "modellen vill ha {0}, den här profilen är {1}",
        "mixed": "blandad färg",
        "same_n": "{0} identiska filament",
        "pads_one": "Orca behåller minst en plats per huvud: plats {0} används inte av modellen, färg och "
                    "profil väljer du själv.",
        "pads_many": "Orca behåller minst en plats per huvud: platserna {0} och {1} används inte av modellen, "
                     "färger och profiler väljer du själv.",
        "to_know": "Bra att veta",
        "convert": "Konvertera",
        "convert_n": "Konvertera till {0} filer",
        "created_1": "Filen skapas {0}. Ett filament per färg i modellen, med den valda profilen.",
        "created_n": "Filerna skapas {0}. Ett filament per färg i modellen, med den valda profilen.",
        "converting": "Konverterar…",
        "copy_path": "Kopiera sökväg",
        "copied": "Kopierad ✓",
        "open_hint": "I Orca: <b>Fil › Öppna Projekt</b> (Ctrl+O), klistra in sökvägen och bekräfta. Dina "
                     "inställningar och färgerna finns redan i det.",
        "not_3mf": "Det här är ingen 3MF-fil: {0}",
        "too_big": "Filen är för stor för att läsas här ({0}): lägg den i Hämtade filer eller klistra in dess "
                   "sökväg.",
        "reading": "Läser {0} ({1}/{2})…",
        "err_upload": "Filen kom inte fram helt: släpp den igen.",
        "grp_slots": "I dina inställningar",
        "grp_user": "Dina förinställningar",
        "grp_other": "För en annan skrivare",
        "pick_color": "Ändra färg på det här filamentet",
        "color_changed": "färgen ändrad",
        "color_reset": "tillbaka till modellens färg",
        "out_title": "Konverterade filer:",
        "out_beside": "bredvid original-3MF:en",
        "out_downloads": "i Hämtade filer",
        "out_folder": "i den här mappen",
        "out_ph": "Mappens sökväg (högerklicka på mappen › Kopiera som sökväg)",
        "out_ok": "OK",
        "support": "Gillar du pluginet? Bjud Dragg på en kaffe ☕",
        "copy_link": "Kopiera länk",
        "home_sub": "Släpp en fil på U1, eller välj en i Hämtade filer.",
        "say_idle": "Jag är hungrig.",
        "say_idle2": "Släpp en 3MF på mig, eller klicka för att välja en.",
        "busy2": "Några sekunder för att smaka på allt.",
        "say_done": "Det var gott!",
        "say_done2": "En till 3MF? Släpp den på mig.",
        "mini2": "Det här hittade jag i modellen.",
        "recent_sub": "Nyaste först.",
        "edit": "Ändra",
        "settings": "Inställningar",
        "rig_used": "De följer med i varje konverterat projekt.",
        "rig_sub": "En kolumn per huvud: dess filament och munstycke.",
        "filament_n": "filament {0}",
        "filament_more": "filament {0} till {1}",
        "via_ace": "via multiACE",
        "k_printer": "Skrivare",
        "k_process": "Process",
        "h_plates": "Plattor",
        "h_before": "Innan du konverterar",
        "h_map": "Färger och filament",
        "map_sub": "Varje färg i modellen blir ett filament och behåller sin färg, oavsett profil. En profil "
                   "kan användas för flera färger. Klicka på en färgruta för att ändra färgen.",
        "map_busy": "U1 läser plattorna, färgerna och målningen.",
        "th_plates": "Plattor",
        "need_ace": "{0} filament för 4 huvuden: över 4 behöver din U1 multiACE.",
        "need_ace2": "Ingen multiACE? Kryssa i ”En fil per platta”: varje fil har bara färgerna från sin "
                     "platta.",
        "all_good": "Inget särskilt: allt är klart att konvertera.",
        "one_per_hint": "{0} filer, en per platta",
        "res_title": "Ditt projekt är klart",
        "res_title_n": "Dina {0} projekt är klara",
        "res_sub": "Dina inställningar och färgerna finns i det.",
        "h_open": "Öppna det i Orca: 3 steg",
        "open_sub": "Orca låter inte ett plugin öppna ett projekt på egen hand.",
        "step_copy": "Kopiera projektets sökväg",
        "step_open": "I Orca: Fil › Öppna Projekt",
        "step_paste": "Klistra in sökvägen och bekräfta",
        "key_enter": "Enter",
        "orig_kept": "Din originalfil ändras inte.",
        "back": "Tillbaka till färgerna",
        "again": "Konvertera en annan 3MF",
        "cancel": "Avbryt",
        "dlg_sub": "De här inställningarna följer med i varje konverterat projekt: skrivare, munstycken, "
                   "process, platta och filament. En uppsättning per skrivare.",
        "saved_desc": "De förblir desamma tills du ersätter dem.",
        "current_desc": "De som Orca visar just nu: de ändras med Orca.",
        "out_h": "Konverterade filer",
        "dlg_foot": "Dina val sparas till nästa gång.",
        "close": "Stäng",
        "pn_rest2": "Släpp en 3MF på mig, eller öppna den i Orca: jag säger om den behöver konverteras.",
        "pn_rest2b": "Släpp en 3MF på mig: jag gör den klar för din {0}.",
        "pn_zone": "Släpp en 3MF här",
        "pn_drag": "Släpp den!",
        "pn_drag2": "Jag tar den direkt här, du behöver inte gå till fliken.",
        "pn_zone_drag": "Släpp din 3MF",
        "pn_offer": "Mums!",
        "pn_offer2": "Den här 3MF:en är inte inställd för din {0}.",
        "pn_eat": "Ät den",
        "pn_later": "Inte nu",
        "pn_offer_hint": "Du kan ändra profilerna och lägga till färger innan du konverterar.",
        "pn_chew": "Tuggar…",
        "pn_an_hint": "Klicka på en prick för att ändra färgen. Allt kan också ställas in i fliken Munch-3MF.",
        "pn_pads_edit": "Välj filament för de här platserna",
        "pn_pads": "lediga platser",
        "pn_keep_1": "din spole",
        "pn_keep_n": "dina spolar",
        "pn_conv": "Gör ditt projekt…",
        "pn_done": "Klart!",
        "pn_done_hint": "Sedan {0} (Ctrl+O), klistra in sökvägen och bekräfta.",
        "pn_menu": "Fil › Öppna Projekt",
        "pn_err": "Usch!",
        "pn_ok": "OK",
        "pn_h": "När Orca öppnar en 3MF som inte är inställd för din skrivare",
        "pn_mode_panel": "U1 dyker upp bredvid plattan (Förbered och Förhandsvisning)",
        "pn_mode_notif": "bara en avisering",
        "pn_mode_off": "ingenting",
        "pn_show": "Sätt U1 i Förbered",
        "pn_shown": "Hon väntar i Förbered och Förhandsvisning.",
        "pn_mode_label": "När en 3MF inte är inställd:",
        "pn_opt_panel": "jag dyker upp här",
        "pn_opt_notif": "en avisering",
        "pn_opt_off": "ingenting",
        "pn_bye": "Okej, jag gömmer mig.",
        "pn_bye2": "För att få tillbaka mig: fliken Munch-3MF, Inställningar.",
        "when_saved": "sparade {2:04d}-{1:02d}-{0:02d} {3:02d}:{4:02d}",
        "cap_saved": "Inställningar för din {0} sparade.",
        "cap_current": "Nuvarande inställningar sparade för konverteringen.",
        "out_saved": "Mappen sparad.",
        "err_out_dir": "Mappen hittades inte: {0}",
        "dest_in": "i {0}",
        "downloads": "Hämtade filer",
        "out_plate1": "{0} - {2} - platta {1}.3mf",
        "out_plateN": "{0} - {2} - plattor {1}.3mf",
        "unknown_app": "okänt program",
        "another_slicer": "en annan slicer",
        "unknown": "okänd",
        "unnamed": "namnlös",
        "mix": "blandning {0}+{1}",
        "p_analysing": "Analyserar {0}…",
        "p_converting": "Konverterar…",
        "p_file": "Fil {0} av {1}…",
        "w_cfg_unreadable": "Originalprojektets inställningar är oläsbara: de ignoreras.",
        "w_obj_unreadable": "Objektinställningarna är oläsbara: objektens färger ignoreras.",
        "w_mixed_orca": "Projektet använder blandade färger (Orcas blandade filament): var och en blir en "
                        "enfärgad färg med eget filament.",
        "w_mixed_fs": "Projektet använder blandade färger (Snapmaker Orca Full Spectrum): var och en blir en "
                      "enfärgad färg med eget filament.",
        "w_paint": "En del av målningen är oläsbar: den behålls som den är.",
        "w_paint_max": "Fler än {0} färger: Orca kan bara måla med de {0} första filamenten.",
        "w_plate": "Platta {0} ”{1}”: {2}.",
        "w_too_big": "för stor för din bädd ({0:.0f} x {1:.0f} mm)",
        "w_material": "Filament {0} ({1}): modellen vill ha {2}, den valda profilen ”{3}” är {4}. Byt den i "
                      "Orca om det behövs.",
        "err_not_3mf": "den här filen är ingen 3MF (oläsbart arkiv)",
        "err_no_model": "den här 3MF:en innehåller ingen 3D-modell",
        "err_ref_unreadable": "oläsbart referensprojekt ({0})",
        "err_ref_not_orca": "referensprojektet måste komma från OrcaSlicer (hittade: {0})",
        "err_sliced": "det här är en redan slicad fil (.gcode.3mf): den innehåller inte modellen. Ladda ner "
                      "det ursprungliga 3MF-projektet.",
        "err_no_part": "ingen del i den här 3MF:en",
        "err_profile": "okänd profil {0}: analysera filen igen",
        "err_no_slot": "filament {0} har ingen plats: analysera filen igen",
        "err_too_many_extra": "för många extra färger: högst {0} filament per fil",
        "err_gone": "ingen 3MF är öppen längre: öppna den igen i Orca, eller släpp den på mig",
        "err_panel": "den här OrcaSlicer kan inte visa panelen (version 2.5.1 eller senare behövs)",
        "err_plates_missing": "platta/plattor {0} utelämnade ur planen",
        "err_not_found": "filen hittades inte: {0}",
        "err_lost": "analysen förlorades: analysera filen igen",
        "err_nothing": "inget att skriva: kör konverteringen igen",
        "err_denied": "Åtkomst nekad av Orca: {0}",
        "err_generic": "Fel: {0}",
        "err_in_file": "{0}: {1}",
        "err_analyse": "Kunde inte analysera {0}: {1}",
        "err_convert": "Konverteringen misslyckades: {0}",
        "err_storage": "pluginets lagringsmapp är inte tillgänglig",
        "n_foreign": "”{0}” kommer från {1}{2}: färger och inställningar är inte anpassade för din {3}.",
        "n_link": "Förbered konverteringen i fliken Munch-3MF",
        "n_ready": "Konverteringen av ”{0}” är klar: öppna fliken Munch-3MF.",
        "n_error": "Munch-3MF: {0}",
        "col_black": "svart",
        "col_white": "vit",
        "col_lightgrey": "ljusgrå",
        "col_grey": "grå",
        "col_darkgrey": "mörkgrå",
        "col_brown": "brun",
        "col_beige": "beige",
        "col_red": "röd",
        "col_orange": "orange",
        "col_yellow": "gul",
        "col_green": "grön",
        "col_turquoise": "turkos",
        "col_blue": "blå",
        "col_purple": "lila",
        "col_pink": "rosa",
        "col_lightpink": "ljusrosa",
        "grp_system": "Systemets förinställningar",
        "w_system": "Ingen av dina profiler är {0}: jag föreslår ”{1}”, en Orca-profil för din skrivare. "
                    "Kontrollera den innan du skriver ut.",
        "w_no_profile": "Ingen {0}-profil för din skrivare, varken din egen eller i Orca: välj en liknande "
                        "och kontrollera temperaturerna.",
        "err_system_gone": "Orca-profilen ”{0}” hittades inte: analysera filen igen",
        "mem_used": "ditt val förra gången",
        "mem_text": "När du ändrar profilen för en färg väljs den igen nästa gång för samma färg och material.",
        "mem_count": "Ihågkomna färger: {0}.",
        "mem_forget": "Glöm mina profilval",
        "mem_forgot": "Glömt.",
        "sup_keep": "Behåll upphovspersonens support",
        "sup_hint": "Annars supporten från dina inställningar.",
        "sup_tree": "trädsupport",
        "sup_normal": "vanlig support",
        "sup_objects": "support på vissa objekt",
        "sup_fil": "support {0} {1}",
        "sup_iface": "gränssnitt {0} {1}",
        "err_prusa_sla": "PrusaSlicer-projekt för en resinskrivare (SLA): inget att konvertera för en "
                         "filamentskrivare",
        "w_prusa_keys": "PrusaSlicer-inställningar per objekt som inte förs över: {0}.",
        "need_tpl": "Jag behöver dina inställningar: välj din skrivare och dina profiler i Orca och klicka "
                    "sedan på ”Spara Orcas nuvarande inställningar”.",
        "err_not_fff": "det öppna projektet har ingen filamentskrivare (FFF)",
        "badge_ok0": "redan inställd för Orca",
        "pn_rest2c": "Släpp en 3MF på mig: jag gör den klar för din skrivare.",
        "pn_offer2g": "Den här 3MF:en är inte inställd för din skrivare.",
        "n_foreign0": "”{0}” kommer från {1}{2}: färger och inställningar är inte anpassade för din skrivare.",
        "pads_box_one": "Plats {0} är en plats i din box som modellen inte använder: spolen sitter kvar, färg "
                        "och profil väljer du själv.",
        "pads_box_many": "Platserna {0} och {1} är platser i din box som modellen inte använder: spolarna "
                         "sitter kvar, färger och profiler väljer du själv.",
        "need_heads": "{0} filament för {1} huvuden: din {2} rymmer bara {1} åt gången.",
        "need_box": "{0} färger för {1} platser: din {2} behöver fler spolar (en box till).",
        "need_one": "{0} färger för en enda spole: kryssa i ”Allt i en färg”, eller byt spole under "
                    "utskriften.",
        "need_split": "Kryssa i ”En fil per platta”: varje fil har bara färgerna från sin platta.",
        "one_color": "Allt i en färg",
        "one_color_hint": "Din skrivare har en enda spole: alla delar och målningen hamnar på ditt filament.",
        "all_colors": "alla färger ({0})",
        "all_colors_sub": "på din spole",
        "nozzle_card": "Munstycke",
        "nozzle_left": "Vänster munstycke",
        "nozzle_right": "Höger munstycke",
        "nozzle_n": "Munstycke {0}",
        "nozzles_more": "munstycken {0} till {1}",
        "heads_more": "huvuden {0} till {1}",
        "via_more": "utöver huvudena",
        "kind_tools": "{0} huvuden",
        "kind_box": "1 munstycke, {0} filament",
        "kind_multi": "{0} munstycken, {1} filament",
        "kind_single": "1 munstycke, 1 filament",
        "n_filament1": "1 filament",
        "rig_sub_box": "Dina filament, i ordningen från dina inställningar (din box ordning), och munstycket "
                       "de matar.",
        "rig_sub_multi": "Dina filament, i ordningen från dina inställningar, och dina {0} munstycken.",
        "pick_printer": "För",
        "forget_printer": "Ta bort",
        "forget_printer_tt": "Glöm de sparade inställningarna för den här skrivaren",
        "printers_hint": "En annan skrivare? Välj den i Orca med dina profiler och spara dess inställningar: "
                         "du växlar mellan dem här och i fliken.",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "Ändra",
        "edit_tt": "Ändra de här inställningarna här, utan att gå tillbaka till Orca",
        "edit_hint": "Det du ändrar här används för konverteringen. Själva Orca påverkas inte.",
        "edit_loading": "Jag läser dina profiler i Orca…",
        "edit_save": "Spara",
        "edit_color": "Spolens färg",
        "edit_bed": "Platta",
        "cap_edited": "Inställningar för din {0} ändrade.",
        "when_edited": "ändrade {2:04d}-{1:02d}-{0:02d} {3:02d}:{4:02d}",
        "err_edit_stale": "dina inställningar har ändrats under tiden: klicka på ”Ändra” igen",
        "err_edit_gone": "profilen ”{0}” finns inte längre i Orca",
    },
    "th": {
        "lang_name": "ไทย",
        "lang_auto": "อัตโนมัติ (ภาษาของ Orca)",
        "lang_title": "ภาษาของแท็บ",
        "sub": "3MF ใดก็ได้ → เครื่องพิมพ์ของคุณ",
        "lead": "MakerWorld / Bambu Studio, Printables / PrusaSlicer, Snapmaker Orca และ Orca รุ่นอื่น ๆ: "
                "ได้สีของโมเดลตรงทุกสี (เส้นพลาสติกหนึ่งเส้นต่อหนึ่งสี) พร้อมการระบายสีและเพลต ด้วยการตั้งค่า<b>ของคุณ</b>",
        "h_analysis": "การวิเคราะห์",
        "h_result": "ไฟล์พร้อมแล้ว",
        "h_tpl": "การตั้งค่าของคุณสำหรับการแปลง",
        "h_src": "3MF ที่จะกิน",
        "capture": "บันทึกการตั้งค่าปัจจุบันของ Orca",
        "recent_title": "3MF ล่าสุดในโฟลเดอร์ดาวน์โหลด",
        "refresh": "รีเฟรช",
        "searching": "กำลังค้นหา…",
        "path_ph": "หรือวางพาธของไฟล์ 3MF (คลิกขวาที่ไฟล์ › คัดลอกเป็นพาธ)",
        "analyse": "วิเคราะห์",
        "browse": "เลือกไฟล์…",
        "drop_hint": "วาง 3MF ลงบน U1: เธอหิวแล้ว",
        "drop": "งั่ม! ปล่อยเลย…",
        "u1_click": "หรือคลิกเพื่อเลือกไฟล์",
        "u1_title": "วาง 3MF ที่นี่ หรือคลิกเพื่อเลือก",
        "u1_chomp": "กร้วม!",
        "u1_chew": "กำลังเคี้ยว…",
        "u1_burp": "เอิ้ก! {0}",
        "u1_spit": "แหวะ! นี่ไม่ใช่ 3MF",
        "u1_sick": "แหวะ! อันนี้กลืนไม่ลง",
        "tpl_saved": "การตั้งค่าที่บันทึกไว้",
        "tpl_current": "การตั้งค่าปัจจุบันของ Orca",
        "badge_foreign": "จากโปรเจกต์ที่เปิดอยู่",
        "tpl_hint": "เลือกเครื่องพิมพ์และการตั้งค่าที่ใช้ประจำใน Orca (หัวฉีด กระบวนการ ฐานพิมพ์ เส้นพลาสติก) แล้วคลิก “บันทึก”: "
                    "จะใช้กับการแปลงทุกครั้ง",
        "nozzles": "หัวฉีด",
        "except": "ยกเว้น",
        "hf": "อัตราไหลสูง",
        "std": "มาตรฐาน",
        "bed_tpei": "แผ่น PEI ที่มีพื้นผิว",
        "bed_cool": "จานเย็น",
        "bed_eng": "แผ่นวิศวกรรม",
        "bed_hot": "แผ่นอุณหภูมิสูง",
        "bed_tack": "แผ่น SuperTack",
        "bed_tcool": "จานเย็นที่มีพื้นผิว",
        "badge_unreadable": "อ่านไม่ได้",
        "badge_sliced": "สไลซ์แล้ว",
        "badge_todo": "ต้องแปลง",
        "badge_ok": "พร้อมสำหรับ {0} ของคุณแล้ว",
        "color1": "สี",
        "colorN": "สี",
        "color2": "สี",
        "mb": "MB",
        "kb": "KB",
        "ago_now": "เมื่อสักครู่",
        "ago_min": "{0} นาทีที่แล้ว",
        "ago_h": "{0} ชม. ที่แล้ว",
        "ago_d": "{0} วันที่แล้ว",
        "opened_in_orca": "เปิดอยู่ใน Orca",
        "no_3mf": "ไม่มี 3MF ใน {0}",
        "analysing": "กำลังวิเคราะห์…",
        "by": "โดย",
        "nozzle": "หัวฉีด",
        "bed": "ฐานพิมพ์",
        "plate1": "เพลต",
        "plateN": "เพลต",
        "plate2": "เพลต",
        "one_per_plate": "หนึ่งไฟล์ต่อหนึ่งเพลต",
        "file_n": "ไฟล์ {0}: ",
        "n_filaments": "เส้นพลาสติก {0} เส้น",
        "th_color": "สีของโมเดล",
        "th_profile": "โปรไฟล์เส้นพลาสติก",
        "pad_name": "ช่องว่าง",
        "pad_sub": "ไม่มีสีของโมเดล",
        "extra_name": "สีเพิ่มเติม",
        "extra_sub": "โมเดลไม่ได้ใช้",
        "extras_note": "ไม่มีชิ้นส่วนใดใช้สีเพิ่มเติม: สีเหล่านี้จะอยู่ในโปรเจกต์ พร้อมสำหรับระบายสีหรือเปลี่ยนสีชิ้นส่วนใน Orca",
        "add_color": "+ เพิ่มสี",
        "grp_merge": "รวมกับ",
        "merge_split": "แยก",
        "merge_offer": "สี {0} และ {1} เหมือนกัน (สีเดียวกัน วัสดุเดียวกัน)",
        "merge_do": "รวม",
        "merge_btn": "รวม",
        "merge_btn_t": "ใส่สีนี้ในเส้นพลาสติกของสีอื่น",
        "pv_model": "สีของโมเดล",
        "pv_mine": "สีของคุณ",
        "pv_zoom": "ดูภาพใหญ่",
        "pv_note": "ภาพตัวอย่างจากภาพย่อของโมเดล: ใกล้เคียงชิ้นงานจริง แต่ไม่ตรงทั้งหมด",
        "pv_note2": "ภาพตัวอย่างที่ Munch-3MF วาดจากชิ้นส่วนของโมเดล: สีถูกต้อง แต่ภาพเรียบง่ายกว่า",
        "pal_custom": "กำหนดเอง…",
        "mix_btn": "ผสม",
        "mix_btn_t": "ทำสีนี้โดยผสมเส้นพลาสติกของคุณ (ชั้นสลับกัน)",
        "mix_title": "การผสมสำหรับ “{0}”",
        "mix_target": "สีของโมเดล",
        "mix_want": "สีที่ต้องการ",
        "mix_effect": "ผลลัพธ์",
        "mix_fils": "เส้นพลาสติกที่ผสม",
        "mix_add": "+ เพิ่มเส้นพลาสติก",
        "mix_rm": "เอาเส้นพลาสติกนี้ออก",
        "mix_ratio": "สัดส่วน",
        "mix_grad": "ไล่สีจากล่างขึ้นบน",
        "mix_grad_s": "ไล่สี",
        "mix_dir": "ทิศทาง",
        "mix_curve": "เส้นโค้ง: คลิกเพื่อเพิ่มจุด ลากเพื่อย้าย คลิกขวาเพื่อลบ",
        "mix_line": "เส้นตรง",
        "mix_per_part": "ไล่สีแยกแต่ละชิ้น",
        "mix_recos": "การผสมที่แนะนำ (ใกล้สีของโมเดลที่สุดก่อน)",
        "mix_same": "วัสดุไม่เหมือนกัน ({0}): เลือกเส้นพลาสติกวัสดุเดียวกัน",
        "mix_note": "สีเกิดจากชั้นที่สลับกัน: เห็นได้ชัดที่ด้านข้างเป็นหลัก",
        "mix_purge": "เครื่องพิมพ์ของคุณมีหัวฉีดเดียว: การเปลี่ยนเส้นพลาสติกแต่ละครั้งต้องไล่เนื้อ และการผสมจะเปลี่ยนทุกชั้น",
        "mix_ok": "ผสม",
        "mix_of": "ผสมจาก {0}",
        "mix_edit": "แก้ไข",
        "mix_undo": "ยกเลิก",
        "mix_prof": "โปรไฟล์ของเส้นพลาสติก {0}",
        "mix_used": "ใช้ในการผสม {0}",
        "mix_bad": "ต้องผสมใหม่: เส้นพลาสติกเส้นหนึ่งเปลี่ยนไป",
        "err_mix": "เส้นพลาสติก {0}, การผสม: {1}",
        "remove_color": "ลบสีนี้",
        "max_colors": "สูงสุด {0} เส้น",
        "color_reset_prof": "กลับไปใช้สีของโปรไฟล์",
        "warn_material": "โมเดลต้องการ {0} แต่โปรไฟล์นี้เป็น {1}",
        "mixed": "สีผสม",
        "same_n": "เส้นพลาสติกเหมือนกัน {0} เส้น",
        "pads_one": "Orca เก็บอย่างน้อยหนึ่งช่องต่อหนึ่งหัวพิมพ์: โมเดลไม่ได้ใช้ช่อง {0} คุณเลือกสีและโปรไฟล์เองได้",
        "pads_many": "Orca เก็บอย่างน้อยหนึ่งช่องต่อหนึ่งหัวพิมพ์: โมเดลไม่ได้ใช้ช่อง {0} และ {1} คุณเลือกสีและโปรไฟล์เองได้",
        "to_know": "ควรรู้",
        "convert": "แปลง",
        "convert_n": "แปลงเป็น {0} ไฟล์",
        "created_1": "ไฟล์จะถูกสร้าง{0} โดยใช้เส้นพลาสติกหนึ่งเส้นต่อหนึ่งสีของโมเดล พร้อมโปรไฟล์ที่เลือก",
        "created_n": "ไฟล์ทั้งหมดจะถูกสร้าง{0} โดยใช้เส้นพลาสติกหนึ่งเส้นต่อหนึ่งสีของโมเดล พร้อมโปรไฟล์ที่เลือก",
        "converting": "กำลังแปลง…",
        "copy_path": "คัดลอกพาธ",
        "copied": "คัดลอกแล้ว ✓",
        "open_hint": "ใน Orca: <b>ไฟล์ › เปิดโปรเจกต์</b> (Ctrl+O) วางพาธแล้วยืนยัน การตั้งค่าและสีของคุณอยู่ในนั้นแล้ว",
        "not_3mf": "นี่ไม่ใช่ไฟล์ 3MF: {0}",
        "too_big": "ไฟล์ใหญ่เกินกว่าจะอ่านที่นี่ ({0}): ย้ายไปไว้ในโฟลเดอร์ดาวน์โหลด หรือวางพาธของไฟล์",
        "reading": "กำลังอ่าน {0} ({1}/{2})…",
        "err_upload": "ไฟล์มาไม่ครบ: วางใหม่อีกครั้ง",
        "grp_slots": "ในการตั้งค่าของคุณ",
        "grp_user": "พรีเซ็ตของคุณ",
        "grp_other": "สำหรับเครื่องพิมพ์อื่น",
        "pick_color": "เปลี่ยนสีของเส้นพลาสติกนี้",
        "color_changed": "เปลี่ยนสีแล้ว",
        "color_reset": "กลับไปใช้สีของโมเดล",
        "out_title": "ไฟล์ที่แปลงแล้ว:",
        "out_beside": "ข้าง ๆ 3MF ต้นฉบับ",
        "out_downloads": "ในโฟลเดอร์ดาวน์โหลด",
        "out_folder": "ในโฟลเดอร์นี้",
        "out_ph": "พาธของโฟลเดอร์ (คลิกขวาที่โฟลเดอร์ › คัดลอกเป็นพาธ)",
        "out_ok": "ตกลง",
        "support": "ชอบปลั๊กอินนี้ไหม? เลี้ยงกาแฟ Dragg สักแก้ว ☕",
        "copy_link": "คัดลอกลิงก์",
        "home_sub": "วางไฟล์ลงบน U1 หรือเลือกจากโฟลเดอร์ดาวน์โหลด",
        "say_idle": "หิวแล้ว",
        "say_idle2": "วาง 3MF ลงบนตัวฉัน หรือคลิกเพื่อเลือก",
        "busy2": "ขอเวลาสองสามวินาทีชิมให้ครบ",
        "say_done": "อร่อยมาก!",
        "say_done2": "อีกสัก 3MF ไหม? วางลงบนตัวฉันเลย",
        "mini2": "นี่คือสิ่งที่ฉันเจอในโมเดล",
        "recent_sub": "ล่าสุดอยู่บนสุด",
        "edit": "เปลี่ยน",
        "settings": "การตั้งค่า",
        "rig_used": "จะใส่ไว้ในทุกโปรเจกต์ที่แปลง",
        "rig_sub": "หนึ่งคอลัมน์ต่อหนึ่งหัวพิมพ์: เส้นพลาสติกและหัวฉีดของหัวนั้น",
        "filament_n": "เส้นพลาสติก {0}",
        "filament_more": "เส้นพลาสติก {0} ถึง {1}",
        "via_ace": "ผ่าน multiACE",
        "k_printer": "เครื่องพิมพ์",
        "k_process": "กระบวนการ",
        "h_plates": "เพลต",
        "h_before": "ก่อนแปลง",
        "h_map": "สีและเส้นพลาสติก",
        "map_sub": "สีแต่ละสีของโมเดลจะกลายเป็นเส้นพลาสติกหนึ่งเส้นและคงสีไว้ ไม่ว่าจะใช้โปรไฟล์ใด โปรไฟล์เดียวใช้กับหลายสีได้ "
                   "คลิกที่ตัวอย่างสีเพื่อเปลี่ยนสี",
        "map_busy": "U1 กำลังอ่านเพลต สี และการระบายสี",
        "th_plates": "เพลต",
        "need_ace": "เส้นพลาสติก {0} เส้นสำหรับ 4 หัวพิมพ์: ถ้าเกิน 4 U1 ของคุณต้องใช้ multiACE",
        "need_ace2": "ไม่มี multiACE? ติ๊ก “หนึ่งไฟล์ต่อหนึ่งเพลต”: แต่ละไฟล์จะมีเฉพาะสีของเพลตนั้น",
        "all_good": "ไม่มีอะไรพิเศษ: ทุกอย่างพร้อมแปลงแล้ว",
        "one_per_hint": "{0} ไฟล์ หนึ่งไฟล์ต่อหนึ่งเพลต",
        "res_title": "โปรเจกต์ของคุณพร้อมแล้ว",
        "res_title_n": "โปรเจกต์ {0} รายการของคุณพร้อมแล้ว",
        "res_sub": "การตั้งค่าและสีของคุณอยู่ข้างในแล้ว",
        "h_open": "เปิดใน Orca: 3 ขั้นตอน",
        "open_sub": "Orca ไม่อนุญาตให้ปลั๊กอินเปิดโปรเจกต์เอง",
        "step_copy": "คัดลอกพาธของโปรเจกต์",
        "step_open": "ใน Orca: ไฟล์ › เปิดโปรเจกต์",
        "step_paste": "วางพาธแล้วยืนยัน",
        "key_enter": "Enter",
        "orig_kept": "ไฟล์ต้นฉบับของคุณไม่ถูกเปลี่ยนแปลง",
        "back": "กลับไปที่สี",
        "again": "แปลง 3MF อื่น",
        "cancel": "ยกเลิก",
        "dlg_sub": "การตั้งค่าเหล่านี้จะใส่ไว้ในทุกโปรเจกต์ที่แปลง: เครื่องพิมพ์ หัวฉีด กระบวนการ ฐานพิมพ์ และเส้นพลาสติก "
                   "หนึ่งชุดต่อหนึ่งเครื่องพิมพ์",
        "saved_desc": "จะคงเดิมจนกว่าคุณจะแทนที่",
        "current_desc": "ค่าที่ Orca แสดงอยู่ตอนนี้: เปลี่ยนไปตาม Orca",
        "out_h": "ไฟล์ที่แปลงแล้ว",
        "dlg_foot": "ตัวเลือกของคุณจะถูกจำไว้สำหรับครั้งหน้า",
        "close": "ปิด",
        "pn_rest2": "วาง 3MF ลงบนตัวฉัน หรือเปิดใน Orca: ฉันจะบอกว่าต้องแปลงหรือไม่",
        "pn_rest2b": "วาง 3MF ลงบนตัวฉัน: ฉันจะเตรียมให้พร้อมสำหรับ {0} ของคุณ",
        "pn_zone": "วาง 3MF ที่นี่",
        "pn_drag": "ปล่อยเลย!",
        "pn_drag2": "รับตรงนี้ได้เลย ไม่ต้องไปที่แท็บ",
        "pn_zone_drag": "ปล่อย 3MF ของคุณ",
        "pn_offer": "งั่ม!",
        "pn_offer2": "3MF นี้ยังไม่ได้ตั้งค่าสำหรับ {0} ของคุณ",
        "pn_eat": "กินเลย",
        "pn_later": "ไว้ทีหลัง",
        "pn_offer_hint": "คุณเปลี่ยนโปรไฟล์และเพิ่มสีได้ก่อนแปลง",
        "pn_chew": "กำลังเคี้ยว…",
        "pn_an_hint": "คลิกที่จุดเพื่อเปลี่ยนสี ตั้งค่าทุกอย่างได้ในแท็บ Munch-3MF ด้วย",
        "pn_pads_edit": "เลือกเส้นพลาสติกสำหรับช่องเหล่านี้",
        "pn_pads": "ช่องว่าง",
        "pn_keep_1": "ม้วนของคุณ",
        "pn_keep_n": "ม้วนของคุณ",
        "pn_conv": "กำลังทำโปรเจกต์ของคุณ…",
        "pn_done": "เสร็จแล้ว!",
        "pn_done_hint": "จากนั้น {0} (Ctrl+O) วางพาธแล้วยืนยัน",
        "pn_menu": "ไฟล์ › เปิดโปรเจกต์",
        "pn_err": "แหวะ!",
        "pn_ok": "ตกลง",
        "pn_h": "เมื่อ Orca เปิด 3MF ที่ยังไม่ได้ตั้งค่าสำหรับเครื่องพิมพ์ของคุณ",
        "pn_mode_panel": "U1 จะปรากฏข้างเพลต (เตรียมพิมพ์ และ พรีวิว)",
        "pn_mode_notif": "แค่การแจ้งเตือน",
        "pn_mode_off": "ไม่ต้องทำอะไร",
        "pn_show": "ให้ U1 อยู่ในแท็บเตรียมพิมพ์",
        "pn_shown": "เธอรออยู่ในแท็บเตรียมพิมพ์และพรีวิว",
        "pn_mode_label": "เมื่อ 3MF ยังไม่ได้ตั้งค่า:",
        "pn_opt_panel": "ฉันปรากฏตรงนี้",
        "pn_opt_notif": "การแจ้งเตือน",
        "pn_opt_off": "ไม่ต้องทำอะไร",
        "pn_bye": "ได้เลย ฉันจะซ่อนตัว",
        "pn_bye2": "ถ้าจะเรียกฉันกลับมา: แท็บ Munch-3MF, การตั้งค่า",
        "when_saved": "บันทึกเมื่อ {0:02d}/{1:02d} {3:02d}:{4:02d}",
        "cap_saved": "บันทึกการตั้งค่าสำหรับ {0} ของคุณแล้ว",
        "cap_current": "บันทึกการตั้งค่าปัจจุบันสำหรับการแปลงแล้ว",
        "out_saved": "บันทึกโฟลเดอร์แล้ว",
        "err_out_dir": "ไม่พบโฟลเดอร์: {0}",
        "dest_in": "ในโฟลเดอร์ {0}",
        "downloads": "ดาวน์โหลด",
        "out_plate1": "{0} - {2} - เพลต {1}.3mf",
        "out_plateN": "{0} - {2} - เพลต {1}.3mf",
        "unknown_app": "ซอฟต์แวร์ที่ไม่รู้จัก",
        "another_slicer": "สไลเซอร์อื่น",
        "unknown": "ไม่ทราบ",
        "unnamed": "ไม่มีชื่อ",
        "mix": "ผสม {0}+{1}",
        "p_analysing": "กำลังวิเคราะห์ {0}…",
        "p_converting": "กำลังแปลง…",
        "p_file": "ไฟล์ {0} จาก {1}…",
        "w_cfg_unreadable": "การตั้งค่าของโปรเจกต์ต้นฉบับอ่านไม่ได้: จะถูกละเว้น",
        "w_obj_unreadable": "การตั้งค่าของออบเจ็กต์อ่านไม่ได้: จะละเว้นสีของออบเจ็กต์",
        "w_mixed_orca": "โปรเจกต์ใช้สีผสม (เส้นพลาสติกผสมของ Orca): แต่ละสีจะกลายเป็นสีทึบพร้อมเส้นพลาสติกของตัวเอง",
        "w_mixed_fs": "โปรเจกต์ใช้สีผสม (Snapmaker Orca Full Spectrum): แต่ละสีจะกลายเป็นสีทึบพร้อมเส้นพลาสติกของตัวเอง",
        "w_paint": "การระบายสีบางส่วนอ่านไม่ได้: จะคงไว้ตามเดิม",
        "w_paint_max": "มากกว่า {0} สี: Orca ระบายสีได้เฉพาะเส้นพลาสติก {0} เส้นแรกเท่านั้น",
        "w_plate": "เพลต {0} “{1}”: {2}",
        "w_too_big": "ใหญ่เกินฐานพิมพ์ของคุณ ({0:.0f} x {1:.0f} mm)",
        "w_material": "เส้นพลาสติก {0} ({1}): โมเดลต้องการ {2} แต่โปรไฟล์ที่เลือก “{3}” เป็น {4} เปลี่ยนใน Orca หากจำเป็น",
        "err_not_3mf": "ไฟล์นี้ไม่ใช่ 3MF (ไฟล์บีบอัดอ่านไม่ได้)",
        "err_no_model": "3MF นี้ไม่มีโมเดล 3D",
        "err_ref_unreadable": "โปรเจกต์อ้างอิงอ่านไม่ได้ ({0})",
        "err_ref_not_orca": "โปรเจกต์อ้างอิงต้องมาจาก OrcaSlicer (พบ: {0})",
        "err_sliced": "นี่คือไฟล์ที่สไลซ์แล้ว (.gcode.3mf): ไม่มีโมเดลอยู่ข้างใน ดาวน์โหลดโปรเจกต์ 3MF ต้นฉบับ",
        "err_no_part": "ไม่มีชิ้นส่วนใน 3MF นี้",
        "err_profile": "ไม่รู้จักโปรไฟล์ {0}: วิเคราะห์ไฟล์ใหม่อีกครั้ง",
        "err_no_slot": "เส้นพลาสติก {0} ไม่มีช่อง: วิเคราะห์ไฟล์ใหม่อีกครั้ง",
        "err_too_many_extra": "สีเพิ่มเติมมากเกินไป: สูงสุด {0} เส้นต่อไฟล์",
        "err_gone": "ไม่มี 3MF เปิดอยู่แล้ว: เปิดใหม่ใน Orca หรือวางลงบนตัวฉัน",
        "err_panel": "OrcaSlicer รุ่นนี้แสดงแผงไม่ได้ (ต้องใช้เวอร์ชัน 2.5.1 ขึ้นไป)",
        "err_plates_missing": "เพลตที่ตกหล่นจากแผน: {0}",
        "err_not_found": "ไม่พบไฟล์: {0}",
        "err_lost": "การวิเคราะห์หายไป: วิเคราะห์ไฟล์ใหม่อีกครั้ง",
        "err_nothing": "ไม่มีอะไรให้เขียน: แปลงใหม่อีกครั้ง",
        "err_denied": "Orca ปฏิเสธการเข้าถึง: {0}",
        "err_generic": "ข้อผิดพลาด: {0}",
        "err_in_file": "{0}: {1}",
        "err_analyse": "วิเคราะห์ {0} ไม่ได้: {1}",
        "err_convert": "การแปลงล้มเหลว: {0}",
        "err_storage": "ไม่สามารถใช้โฟลเดอร์จัดเก็บของปลั๊กอินได้",
        "n_foreign": "“{0}” มาจาก {1}{2}: สีและการตั้งค่ายังไม่ได้ปรับสำหรับ {3} ของคุณ",
        "n_link": "เตรียมการแปลงในแท็บ Munch-3MF",
        "n_ready": "การแปลง “{0}” พร้อมแล้ว: เปิดแท็บ Munch-3MF",
        "n_error": "Munch-3MF: {0}",
        "col_black": "ดำ",
        "col_white": "ขาว",
        "col_lightgrey": "เทาอ่อน",
        "col_grey": "เทา",
        "col_darkgrey": "เทาเข้ม",
        "col_brown": "น้ำตาล",
        "col_beige": "เบจ",
        "col_red": "แดง",
        "col_orange": "ส้ม",
        "col_yellow": "เหลือง",
        "col_green": "เขียว",
        "col_turquoise": "เทอร์ควอยซ์",
        "col_blue": "น้ำเงิน",
        "col_purple": "ม่วง",
        "col_pink": "ชมพู",
        "col_lightpink": "ชมพูอ่อน",
        "grp_system": "พรีเซ็ตระบบ",
        "w_system": "ไม่มีโปรไฟล์ของคุณที่เป็น {0}: ขอแนะนำ “{1}” ซึ่งเป็นโปรไฟล์ของ Orca สำหรับเครื่องพิมพ์ของคุณ "
                    "ตรวจสอบก่อนพิมพ์",
        "w_no_profile": "ไม่มีโปรไฟล์ {0} สำหรับเครื่องพิมพ์ของคุณ ทั้งของคุณเองและใน Orca: "
                        "เลือกโปรไฟล์ที่ใกล้เคียงแล้วตรวจสอบอุณหภูมิ",
        "err_system_gone": "ไม่พบโปรไฟล์ Orca “{0}”: วิเคราะห์ไฟล์ใหม่อีกครั้ง",
        "mem_used": "ตัวเลือกของคุณจากครั้งที่แล้ว",
        "mem_text": "เมื่อคุณเปลี่ยนโปรไฟล์ของสีใด ครั้งหน้าจะเลือกโปรไฟล์นั้นอีกสำหรับสีและวัสดุเดียวกัน",
        "mem_count": "สีที่จำไว้: {0}",
        "mem_forget": "ลืมตัวเลือกโปรไฟล์ของฉัน",
        "mem_forgot": "ลืมแล้ว",
        "sup_keep": "คงส่วนรองรับของผู้สร้างไว้",
        "sup_hint": "ถ้าไม่ จะใช้ส่วนรองรับจากการตั้งค่าของคุณ",
        "sup_tree": "ส่วนรองรับแบบต้นไม้",
        "sup_normal": "ส่วนรองรับแบบปกติ",
        "sup_objects": "ส่วนรองรับบนบางออบเจ็กต์",
        "sup_fil": "ส่วนรองรับ {1} สี{0}",
        "sup_iface": "ผิวสัมผัสส่วนรองรับ {1} สี{0}",
        "err_prusa_sla": "โปรเจกต์ PrusaSlicer สำหรับเครื่องพิมพ์เรซิน (SLA): ไม่มีอะไรให้แปลงสำหรับเครื่องพิมพ์เส้นพลาสติก",
        "w_prusa_keys": "การตั้งค่าต่อออบเจ็กต์ของ PrusaSlicer ที่ไม่ได้นำมาด้วย: {0}",
        "need_tpl": "ฉันต้องการการตั้งค่าของคุณ: เลือกเครื่องพิมพ์และโปรไฟล์ของคุณใน Orca แล้วคลิก “บันทึกการตั้งค่าปัจจุบันของ Orca”",
        "err_not_fff": "โปรเจกต์ที่เปิดอยู่ไม่มีเครื่องพิมพ์เส้นพลาสติก (FFF)",
        "badge_ok0": "ตั้งค่าสำหรับ Orca แล้ว",
        "pn_rest2c": "วาง 3MF ลงบนตัวฉัน: ฉันจะเตรียมให้พร้อมสำหรับเครื่องพิมพ์ของคุณ",
        "pn_offer2g": "3MF นี้ยังไม่ได้ตั้งค่าสำหรับเครื่องพิมพ์ของคุณ",
        "n_foreign0": "“{0}” มาจาก {1}{2}: สีและการตั้งค่ายังไม่ได้ปรับสำหรับเครื่องพิมพ์ของคุณ",
        "pads_box_one": "ช่อง {0} เป็นช่องในกล่องของคุณที่โมเดลไม่ได้ใช้: ม้วนยังคงใส่อยู่ คุณเลือกสีและโปรไฟล์เองได้",
        "pads_box_many": "ช่อง {0} และ {1} เป็นช่องในกล่องของคุณที่โมเดลไม่ได้ใช้: ม้วนยังคงใส่อยู่ คุณเลือกสีและโปรไฟล์เองได้",
        "need_heads": "เส้นพลาสติก {0} เส้นสำหรับ {1} หัวพิมพ์: {2} ของคุณใส่ได้ครั้งละ {1} เส้นเท่านั้น",
        "need_box": "{0} สีสำหรับ {1} ช่อง: {2} ของคุณต้องใส่ม้วนเพิ่ม (เพิ่มอีกหนึ่งกล่อง)",
        "need_one": "{0} สีสำหรับม้วนเดียว: ติ๊ก “ทั้งหมดสีเดียว” หรือเปลี่ยนม้วนระหว่างพิมพ์",
        "need_split": "ติ๊ก “หนึ่งไฟล์ต่อหนึ่งเพลต”: แต่ละไฟล์จะมีเฉพาะสีของเพลตนั้น",
        "one_color": "ทั้งหมดสีเดียว",
        "one_color_hint": "เครื่องพิมพ์ของคุณมีม้วนเดียว: ทุกชิ้นส่วนและการระบายสีจะใช้เส้นพลาสติกของคุณ",
        "all_colors": "ทุกสี ({0})",
        "all_colors_sub": "บนม้วนของคุณ",
        "nozzle_card": "หัวฉีด",
        "nozzle_left": "หัวฉีดซ้าย",
        "nozzle_right": "หัวฉีดขวา",
        "nozzle_n": "หัวฉีด {0}",
        "nozzles_more": "หัวฉีด {0} ถึง {1}",
        "heads_more": "หัวพิมพ์ {0} ถึง {1}",
        "via_more": "เกินจำนวนหัวพิมพ์",
        "kind_tools": "{0} หัวพิมพ์",
        "kind_box": "1 หัวฉีด, เส้นพลาสติก {0} เส้น",
        "kind_multi": "{0} หัวฉีด, เส้นพลาสติก {1} เส้น",
        "kind_single": "1 หัวฉีด, เส้นพลาสติก 1 เส้น",
        "n_filament1": "เส้นพลาสติก 1 เส้น",
        "rig_sub_box": "เส้นพลาสติกของคุณ ตามลำดับในการตั้งค่า (ลำดับในกล่องของคุณ) และหัวฉีดที่ป้อน",
        "rig_sub_multi": "เส้นพลาสติกของคุณ ตามลำดับในการตั้งค่า และหัวฉีด {0} หัวของคุณ",
        "pick_printer": "สำหรับ",
        "forget_printer": "ลบ",
        "forget_printer_tt": "ลืมการตั้งค่าที่บันทึกไว้ของเครื่องพิมพ์นี้",
        "printers_hint": "เครื่องพิมพ์อื่น? เลือกใน Orca พร้อมโปรไฟล์ของคุณ แล้วบันทึกการตั้งค่า: คุณจะสลับไปมาได้ที่นี่และในแท็บ",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "แก้ไข",
        "edit_tt": "เปลี่ยนการตั้งค่าเหล่านี้ที่นี่ โดยไม่ต้องกลับไปที่ Orca",
        "edit_hint": "สิ่งที่คุณเปลี่ยนที่นี่จะใช้ในการแปลง ตัว Orca เองไม่ถูกเปลี่ยน",
        "edit_loading": "กำลังอ่านโปรไฟล์ของคุณใน Orca…",
        "edit_save": "บันทึก",
        "edit_color": "สีของม้วนเส้น",
        "edit_bed": "แผ่นพิมพ์",
        "cap_edited": "แก้ไขการตั้งค่าสำหรับ {0} ของคุณแล้ว",
        "when_edited": "แก้ไขเมื่อ {0:02d}/{1:02d} {3:02d}:{4:02d}",
        "err_edit_stale": "การตั้งค่าของคุณเปลี่ยนไปในระหว่างนี้: คลิก “แก้ไข” อีกครั้ง",
        "err_edit_gone": "ไม่มีโปรไฟล์ “{0}” ใน Orca แล้ว",
    },
    "tr": {
        "lang_name": "Türkçe",
        "lang_auto": "Otomatik (Orca'nın dili)",
        "lang_title": "Sekme dili",
        "sub": "her 3MF → senin yazıcın",
        "lead": "MakerWorld / Bambu Studio, Printables / PrusaSlicer, Snapmaker Orca, diğer Orca çatalları: "
                "modelin renkleri birebir (her renk için bir filament), boyama ve plakalar korunur, "
                "<b>senin</b> ayarlarınla.",
        "h_analysis": "Analiz",
        "h_result": "Dosyalar hazır",
        "h_tpl": "Dönüştürme için ayarların",
        "h_src": "Yenecek 3MF",
        "capture": "Orca'nın mevcut ayarlarını kaydet",
        "recent_title": "İndirilenler'deki son 3MF'ler",
        "refresh": "Yenile",
        "searching": "Aranıyor…",
        "path_ph": "Ya da bir 3MF'nin yolunu yapıştır (dosyaya sağ tıkla › Yol olarak kopyala)",
        "analyse": "Analiz et",
        "browse": "Gözat…",
        "drop_hint": "Bir 3MF'yi U1'in üzerine bırak: acıktı.",
        "drop": "Hamm! Bırak…",
        "u1_click": "ya da dosya seçmek için ona tıkla",
        "u1_title": "Buraya bir 3MF bırak ya da seçmek için tıkla",
        "u1_chomp": "Kıtır!",
        "u1_chew": "Çiğniyor…",
        "u1_burp": "Geğirdi! {0}",
        "u1_spit": "Iyy! Bu bir 3MF değil.",
        "u1_sick": "Iyy! Bu yutulmuyor.",
        "tpl_saved": "Kayıtlı ayarlar",
        "tpl_current": "Orca'nın mevcut ayarları",
        "badge_foreign": "açık projeden",
        "tpl_hint": "Orca'da yazıcını ve her zamanki ayarlarını (nozullar, işlem, plaka, filamentler) seç, "
                    "sonra “Kaydet”e tıkla: her dönüştürmede kullanılırlar.",
        "nozzles": "nozullar",
        "except": "hariç",
        "hf": "High flow",
        "std": "Standart",
        "bed_tpei": "Textured PEI Plate",
        "bed_cool": "Cool Plate",
        "bed_eng": "Engineering Plate",
        "bed_hot": "High Temp Plate",
        "bed_tack": "SuperTack Plate",
        "bed_tcool": "Textured Cool Plate",
        "badge_unreadable": "okunamıyor",
        "badge_sliced": "zaten dilimlenmiş",
        "badge_todo": "dönüştürülecek",
        "badge_ok": "zaten {0} yazıcın için",
        "color1": "renk",
        "colorN": "renk",
        "color2": "renk",
        "mb": "MB",
        "kb": "KB",
        "ago_now": "az önce",
        "ago_min": "{0} dk önce",
        "ago_h": "{0} sa önce",
        "ago_d": "{0} gün önce",
        "opened_in_orca": "Orca'da açık",
        "no_3mf": "{0} içinde 3MF yok.",
        "analysing": "Analiz ediliyor…",
        "by": "yapan:",
        "nozzle": "nozul",
        "bed": "tabla",
        "plate1": "plaka",
        "plateN": "plaka",
        "plate2": "plaka",
        "one_per_plate": "Plaka başına bir dosya",
        "file_n": "Dosya {0}: ",
        "n_filaments": "{0} filament",
        "th_color": "Model rengi",
        "th_profile": "Filament profili",
        "pad_name": "boş yuva",
        "pad_sub": "model rengi yok",
        "extra_name": "ek renk",
        "extra_sub": "model kullanmıyor",
        "extras_note": "Ek renkler hiçbir parçada kullanılmaz: projede yer alırlar, Orca'da boyamak ya da bir "
                       "parçanın rengini değiştirmek için hazırdırlar.",
        "add_color": "+ Renk ekle",
        "grp_merge": "Şu renkle birleştir",
        "merge_split": "ayır",
        "merge_offer": "{0} ve {1} numaralı renkler aynı (aynı renk, aynı malzeme).",
        "merge_do": "Birleştir",
        "merge_btn": "Birleştir",
        "merge_btn_t": "Bu rengi başka bir rengin filamentine koy",
        "pv_model": "Modelin renkleri",
        "pv_mine": "Senin renklerin",
        "pv_zoom": "Büyük göster",
        "pv_note": "Modelin küçük resminden yapılan önizleme: gerçek baskıya yakın, ama tam değil.",
        "pv_note2": "Munch-3MF'in modelin parçalarından çizdiği önizleme: renkler doğru, görüntü basitleştirilmiş.",
        "pal_custom": "Özel…",
        "mix_btn": "Karışım",
        "mix_btn_t": "Bu rengi filamentlerini karıştırarak yap (dönüşümlü katmanlar)",
        "mix_title": "“{0}” için karışım",
        "mix_target": "Modelin rengi",
        "mix_want": "İstenen renk",
        "mix_effect": "Sonuç",
        "mix_fils": "Karıştırılan filamentler",
        "mix_add": "+ Filament ekle",
        "mix_rm": "Bu filamenti çıkar",
        "mix_ratio": "Oranlar",
        "mix_grad": "Aşağıdan yukarıya geçiş",
        "mix_grad_s": "geçiş",
        "mix_dir": "Yön",
        "mix_curve": "Eğri: nokta eklemek için tıkla, sürükle, kaldırmak için sağ tıkla.",
        "mix_line": "Düz çizgi",
        "mix_per_part": "Her parça için ayrı geçiş",
        "mix_recos": "Önerilen karışımlar (model rengine en yakın önce)",
        "mix_same": "Aynı malzeme değil ({0}): aynı malzemeden filamentler seç.",
        "mix_note": "Renk dönüşümlü katmanlardan gelir: en çok yanlarda görünür.",
        "mix_purge": "Yazıcının tek bir nozulu var: her filament değişimi temizleme yapar ve karışım her katmanda değiştirir.",
        "mix_ok": "Karıştır",
        "mix_of": "{0} karışımı",
        "mix_edit": "değiştir",
        "mix_undo": "geri al",
        "mix_prof": "{0}. filamentin profili",
        "mix_used": "{0}. karışımda kullanılıyor",
        "mix_bad": "Karışımı yeniden yap: filamentlerinden biri değişti.",
        "err_mix": "filament {0}, karışım: {1}",
        "remove_color": "Bu rengi kaldır",
        "max_colors": "en fazla {0} filament",
        "color_reset_prof": "profilin rengine dön",
        "warn_material": "model {0} istiyor, bu profil {1}",
        "mixed": "karışık renk",
        "same_n": "{0} aynı filament",
        "pads_one": "Orca her kafa için en az bir yuva tutar: {0} numaralı yuva modelde kullanılmıyor, "
                    "rengini ve profilini sen seç.",
        "pads_many": "Orca her kafa için en az bir yuva tutar: {0} ve {1} numaralı yuvalar modelde "
                     "kullanılmıyor, renklerini ve profillerini sen seç.",
        "to_know": "Bilmekte fayda var",
        "convert": "Dönüştür",
        "convert_n": "{0} dosyaya dönüştür",
        "created_1": "Dosya {0} oluşturulur. Modelin her rengi için seçilen profille bir filament.",
        "created_n": "Dosyalar {0} oluşturulur. Modelin her rengi için seçilen profille bir filament.",
        "converting": "Dönüştürülüyor…",
        "copy_path": "Yolu kopyala",
        "copied": "Kopyalandı ✓",
        "open_hint": "Orca'da: <b>Dosya › Projeyi aç</b> (Ctrl+O), yolu yapıştır ve onayla. Ayarların ve "
                     "renkler zaten içinde.",
        "not_3mf": "Bu bir 3MF dosyası değil: {0}",
        "too_big": "Dosya burada okunamayacak kadar büyük ({0}): İndirilenler'e koy ya da yolunu yapıştır.",
        "reading": "{0} okunuyor ({1}/{2})…",
        "err_upload": "Dosya tam olarak gelmedi: tekrar bırak.",
        "grp_slots": "Ayarlarında",
        "grp_user": "Ön ayarların",
        "grp_other": "Başka bir yazıcı için",
        "pick_color": "Bu filamentin rengini değiştir",
        "color_changed": "renk değişti",
        "color_reset": "modelin rengine dön",
        "out_title": "Dönüştürülen dosyalar:",
        "out_beside": "orijinal 3MF'nin yanına",
        "out_downloads": "İndirilenler'e",
        "out_folder": "bu klasöre",
        "out_ph": "Klasör yolu (klasöre sağ tıkla › Yol olarak kopyala)",
        "out_ok": "Tamam",
        "support": "Eklentiyi sevdin mi? Dragg'e bir kahve ısmarla ☕",
        "copy_link": "Bağlantıyı kopyala",
        "home_sub": "U1'in üzerine bir dosya bırak ya da İndirilenler'den birini seç.",
        "say_idle": "Acıktım.",
        "say_idle2": "Üzerime bir 3MF bırak ya da seçmek için tıkla.",
        "busy2": "Her şeyi tatmak için birkaç saniye.",
        "say_done": "Çok lezzetliydi!",
        "say_done2": "Başka 3MF var mı? Üzerime bırak.",
        "mini2": "Modelde bulduklarım bunlar.",
        "recent_sub": "En yeniler önce.",
        "edit": "Değiştir",
        "settings": "Ayarlar",
        "rig_used": "Dönüştürülen her projeye girerler.",
        "rig_sub": "Kafa başına bir sütun: filamenti ve nozulu.",
        "filament_n": "filament {0}",
        "filament_more": "filamentler {0}–{1}",
        "via_ace": "multiACE ile",
        "k_printer": "Yazıcı",
        "k_process": "İşlem",
        "h_plates": "Plakalar",
        "h_before": "Dönüştürmeden önce",
        "h_map": "Renkler ve filamentler",
        "map_sub": "Modelin her rengi bir filament olur ve profil ne olursa olsun rengini korur. Bir profil "
                   "birkaç renk için kullanılabilir. Rengi değiştirmek için bir renk örneğine tıkla.",
        "map_busy": "U1 plakaları, renkleri ve boyamayı okuyor.",
        "th_plates": "Plakalar",
        "need_ace": "4 kafa için {0} filament: 4'ten fazlası için U1'inin multiACE'e ihtiyacı var.",
        "need_ace2": "multiACE yok mu? “Plaka başına bir dosya”yı işaretle: her dosyada yalnızca kendi "
                     "plakasının renkleri olur.",
        "all_good": "Özel bir durum yok: her şey dönüştürmeye hazır.",
        "one_per_hint": "{0} dosya, plaka başına bir",
        "res_title": "Projen hazır",
        "res_title_n": "{0} projen hazır",
        "res_sub": "Ayarların ve renkler içinde.",
        "h_open": "Orca'da aç: 3 adım",
        "open_sub": "Orca, bir eklentinin projeyi kendi başına açmasına izin vermez.",
        "step_copy": "Projenin yolunu kopyala",
        "step_open": "Orca'da: Dosya › Projeyi aç",
        "step_paste": "Yolu yapıştır ve onayla",
        "key_enter": "Enter",
        "orig_kept": "Orijinal dosyan değişmez.",
        "back": "Renklere dön",
        "again": "Başka bir 3MF dönüştür",
        "cancel": "İptal",
        "dlg_sub": "Bu ayarlar dönüştürülen her projeye girer: yazıcı, nozullar, işlem, plaka ve filamentler. "
                   "Her yazıcı için bir set.",
        "saved_desc": "Sen değiştirene kadar aynı kalırlar.",
        "current_desc": "Orca'nın şu an gösterdikleri: Orca ile birlikte değişirler.",
        "out_h": "Dönüştürülen dosyalar",
        "dlg_foot": "Seçimlerin bir dahaki sefer için saklanır.",
        "close": "Kapat",
        "pn_rest2": "Üzerime bir 3MF bırak ya da Orca'da aç: dönüştürülmesi gerekiyor mu söylerim.",
        "pn_rest2b": "Üzerime bir 3MF bırak: {0} yazıcın için hazırlarım.",
        "pn_zone": "Buraya bir 3MF bırak",
        "pn_drag": "Bırak!",
        "pn_drag2": "Burada alırım, sekmeye gitmene gerek yok.",
        "pn_zone_drag": "3MF'ni bırak",
        "pn_offer": "Hamm!",
        "pn_offer2": "Bu 3MF {0} yazıcın için ayarlanmamış.",
        "pn_eat": "Ye",
        "pn_later": "Şimdi değil",
        "pn_offer_hint": "Dönüştürmeden önce profilleri değiştirebilir ve renk ekleyebilirsin.",
        "pn_chew": "Çiğniyor…",
        "pn_an_hint": "Rengi değiştirmek için bir noktaya tıkla. Her şey Munch-3MF sekmesinden de "
                      "ayarlanabilir.",
        "pn_pads_edit": "Bu yuvaların filamentini seç",
        "pn_pads": "boş yuvalar",
        "pn_keep_1": "makaran",
        "pn_keep_n": "makaraların",
        "pn_conv": "Projen hazırlanıyor…",
        "pn_done": "Hazır!",
        "pn_done_hint": "Sonra {0} (Ctrl+O), yolu yapıştır ve onayla.",
        "pn_menu": "Dosya › Projeyi aç",
        "pn_err": "Iyy!",
        "pn_ok": "Tamam",
        "pn_h": "Orca yazıcın için ayarlanmamış bir 3MF açtığında",
        "pn_mode_panel": "U1 plakanın yanında belirir (Hazırlık ve Ön İzleme)",
        "pn_mode_notif": "yalnızca bildirim",
        "pn_mode_off": "hiçbir şey",
        "pn_show": "U1'i Hazırlık sekmesine koy",
        "pn_shown": "Hazırlık ve Ön İzleme sekmelerinde bekliyor.",
        "pn_mode_label": "Bir 3MF ayarlanmamışsa:",
        "pn_opt_panel": "burada belirim",
        "pn_opt_notif": "bildirim",
        "pn_opt_off": "hiçbir şey",
        "pn_bye": "Tamam, saklanıyorum.",
        "pn_bye2": "Beni geri getirmek için: Munch-3MF sekmesi, Ayarlar.",
        "when_saved": "{0:02d}.{1:02d} {3:02d}:{4:02d} tarihinde kaydedildi",
        "cap_saved": "{0} yazıcının ayarları kaydedildi.",
        "cap_current": "Mevcut ayarlar dönüştürme için kaydedildi.",
        "out_saved": "Klasör kaydedildi.",
        "err_out_dir": "Klasör bulunamadı: {0}",
        "dest_in": "{0} klasöründe",
        "downloads": "İndirilenler",
        "out_plate1": "{0} - {2} - plaka {1}.3mf",
        "out_plateN": "{0} - {2} - plakalar {1}.3mf",
        "unknown_app": "bilinmeyen yazılım",
        "another_slicer": "başka bir dilimleyici",
        "unknown": "bilinmiyor",
        "unnamed": "adsız",
        "mix": "karışım {0}+{1}",
        "p_analysing": "{0} analiz ediliyor…",
        "p_converting": "Dönüştürülüyor…",
        "p_file": "Dosya {0} / {1}…",
        "w_cfg_unreadable": "Orijinal projenin ayarları okunamıyor: yok sayılıyor.",
        "w_obj_unreadable": "Nesne ayarları okunamıyor: nesne renkleri yok sayılıyor.",
        "w_mixed_orca": "Proje karışık renkler kullanıyor (Orca karışık filamentleri): her biri kendi "
                        "filamentiyle düz bir renge dönüşür.",
        "w_mixed_fs": "Proje karışık renkler kullanıyor (Snapmaker Orca Full Spectrum): her biri kendi "
                      "filamentiyle düz bir renge dönüşür.",
        "w_paint": "Boyamanın bir kısmı okunamıyor: olduğu gibi bırakılıyor.",
        "w_paint_max": "{0} renkten fazla: Orca yalnızca ilk {0} filamentle boyayabilir.",
        "w_plate": "Plaka {0} “{1}”: {2}.",
        "w_too_big": "tablan için çok büyük ({0:.0f} x {1:.0f} mm)",
        "w_material": "Filament {0} ({1}): model {2} istiyor, seçilen profil “{3}” ise {4}. Gerekirse Orca'da "
                      "değiştir.",
        "err_not_3mf": "bu dosya bir 3MF değil (arşiv okunamıyor)",
        "err_no_model": "bu 3MF hiç 3B model içermiyor",
        "err_ref_unreadable": "referans proje okunamıyor ({0})",
        "err_ref_not_orca": "referans proje OrcaSlicer'dan gelmeli (bulunan: {0})",
        "err_sliced": "bu zaten dilimlenmiş bir dosya (.gcode.3mf): modeli içermiyor. Orijinal 3MF projesini "
                      "indir.",
        "err_no_part": "bu 3MF'de hiç parça yok",
        "err_profile": "bilinmeyen profil {0}: dosyayı yeniden analiz et",
        "err_no_slot": "filament {0} için yuva yok: dosyayı yeniden analiz et",
        "err_too_many_extra": "çok fazla ek renk: dosya başına en fazla {0} filament",
        "err_gone": "açık 3MF kalmadı: Orca'da yeniden aç ya da üzerime bırak",
        "err_panel": "bu OrcaSlicer paneli gösteremiyor (2.5.1 veya daha yeni sürüm gerekli)",
        "err_plates_missing": "plandan çıkarılan plaka(lar): {0}",
        "err_not_found": "dosya bulunamadı: {0}",
        "err_lost": "analiz kayboldu: dosyayı yeniden analiz et",
        "err_nothing": "yazılacak bir şey yok: dönüştürmeyi yeniden çalıştır",
        "err_denied": "Orca erişimi reddetti: {0}",
        "err_generic": "Hata: {0}",
        "err_in_file": "{0}: {1}",
        "err_analyse": "{0} analiz edilemedi: {1}",
        "err_convert": "Dönüştürme başarısız: {0}",
        "err_storage": "eklentinin depolama klasörü kullanılamıyor",
        "n_foreign": "“{0}”, {1}{2} kaynaklı: renkler ve ayarlar {3} yazıcın için ayarlanmamış.",
        "n_link": "Dönüştürmeyi Munch-3MF sekmesinde hazırla",
        "n_ready": "“{0}” dönüştürmesi hazır: Munch-3MF sekmesini aç.",
        "n_error": "Munch-3MF: {0}",
        "col_black": "siyah",
        "col_white": "beyaz",
        "col_lightgrey": "açık gri",
        "col_grey": "gri",
        "col_darkgrey": "koyu gri",
        "col_brown": "kahverengi",
        "col_beige": "bej",
        "col_red": "kırmızı",
        "col_orange": "turuncu",
        "col_yellow": "sarı",
        "col_green": "yeşil",
        "col_turquoise": "turkuaz",
        "col_blue": "mavi",
        "col_purple": "mor",
        "col_pink": "pembe",
        "col_lightpink": "açık pembe",
        "grp_system": "Sistem ön ayarları",
        "w_system": "Profillerinden hiçbiri {0} değil: yazıcın için bir Orca profili olan “{1}” öneriyorum. "
                    "Yazdırmadan önce kontrol et.",
        "w_no_profile": "Yazıcın için {0} profili yok, ne seninkilerde ne Orca'da: yakın bir tane seç ve "
                        "sıcaklıkları kontrol et.",
        "err_system_gone": "Orca profili “{0}” bulunamadı: dosyayı yeniden analiz et",
        "mem_used": "geçen seferki seçimin",
        "mem_text": "Bir rengin profilini değiştirdiğinde, bir dahaki sefere aynı renk ve malzeme için yine o "
                    "seçilir.",
        "mem_count": "Hatırlanan renkler: {0}.",
        "mem_forget": "Profil seçimlerimi unut",
        "mem_forgot": "Unutuldu.",
        "sup_keep": "Yazarın desteklerini koru",
        "sup_hint": "Aksi halde ayarlarındaki destekler.",
        "sup_tree": "ağaç destekler",
        "sup_normal": "normal destekler",
        "sup_objects": "bazı nesnelerde destek",
        "sup_fil": "destek {0} {1}",
        "sup_iface": "arayüz {0} {1}",
        "err_prusa_sla": "Reçine (SLA) yazıcı için PrusaSlicer projesi: filament yazıcısı için dönüştürülecek "
                         "bir şey yok",
        "w_prusa_keys": "Aktarılmayan PrusaSlicer nesne ayarları: {0}.",
        "need_tpl": "Ayarlarına ihtiyacım var: Orca'da yazıcını ve profillerini seç, sonra “Orca'nın mevcut "
                    "ayarlarını kaydet”e tıkla.",
        "err_not_fff": "açık projede filament (FFF) yazıcısı yok",
        "badge_ok0": "zaten Orca için ayarlı",
        "pn_rest2c": "Üzerime bir 3MF bırak: yazıcın için hazırlarım.",
        "pn_offer2g": "Bu 3MF yazıcın için ayarlanmamış.",
        "n_foreign0": "“{0}”, {1}{2} kaynaklı: renkler ve ayarlar yazıcın için ayarlanmamış.",
        "pads_box_one": "{0} numaralı yuva, kutunda modelin kullanmadığı bir yuva: makarası yerinde kalır, "
                        "rengi ve profili sen seç.",
        "pads_box_many": "{0} ve {1} numaralı yuvalar, kutunda modelin kullanmadığı yuvalar: makaraları "
                         "yerinde kalır, renkleri ve profilleri sen seç.",
        "need_heads": "{1} kafa için {0} filament: {2} yazıcın aynı anda yalnızca {1} tane tutabilir.",
        "need_box": "{1} yuva için {0} renk: {2} yazıcına daha fazla makara takman gerekir (bir kutu daha).",
        "need_one": "Tek makara için {0} renk: “Hepsi tek renk”i işaretle ya da baskı sırasında makara "
                    "değiştir.",
        "need_split": "“Plaka başına bir dosya”yı işaretle: her dosyada yalnızca kendi plakasının renkleri "
                      "olur.",
        "one_color": "Hepsi tek renk",
        "one_color_hint": "Yazıcında tek makara var: tüm parçalar ve boyama senin filamentinle basılır.",
        "all_colors": "tüm renkler ({0})",
        "all_colors_sub": "makaranda",
        "nozzle_card": "Nozul",
        "nozzle_left": "Sol nozul",
        "nozzle_right": "Sağ nozul",
        "nozzle_n": "Nozul {0}",
        "nozzles_more": "nozullar {0}–{1}",
        "heads_more": "kafalar {0}–{1}",
        "via_more": "kafaların ötesinde",
        "kind_tools": "{0} kafa",
        "kind_box": "1 nozul, {0} filament",
        "kind_multi": "{0} nozul, {1} filament",
        "kind_single": "1 nozul, 1 filament",
        "n_filament1": "1 filament",
        "rig_sub_box": "Filamentlerin, ayarlarındaki sırayla (kutunun sırası), ve besledikleri nozul.",
        "rig_sub_multi": "Filamentlerin, ayarlarındaki sırayla, ve {0} nozulun.",
        "pick_printer": "İçin",
        "forget_printer": "Kaldır",
        "forget_printer_tt": "Bu yazıcının kayıtlı ayarlarını unut",
        "printers_hint": "Başka bir yazıcı mı? Orca'da onu profillerinle seç ve ayarlarını kaydet: burada ve "
                         "sekmede aralarında geçiş yaparsın.",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "Değiştir",
        "edit_tt": "Bu ayarları Orca'ya dönmeden burada değiştir",
        "edit_hint": "Burada değiştirdiklerin dönüştürmede kullanılır. Orca'nın kendisine dokunulmaz.",
        "edit_loading": "Orca'daki profillerini okuyorum…",
        "edit_save": "Kaydet",
        "edit_color": "Makara rengi",
        "edit_bed": "Plaka",
        "cap_edited": "{0} yazıcının ayarları değiştirildi.",
        "when_edited": "{0:02d}.{1:02d} {3:02d}:{4:02d} tarihinde değiştirildi",
        "err_edit_stale": "ayarların bu arada değişti: “Değiştir”e yeniden tıkla",
        "err_edit_gone": "“{0}” profili artık Orca'da yok",
    },
    "uk": {
        "lang_name": "Українська",
        "lang_auto": "Авто (мова Orca)",
        "lang_title": "Мова вкладки",
        "sub": "будь-який 3MF → твій принтер",
        "lead": "MakerWorld / Bambu Studio, Printables / PrusaSlicer, Snapmaker Orca, інші форки Orca: точно "
                "кольори моделі (один філамент на колір), розфарбування і столи, з <b>твоїми</b> "
                "налаштуваннями.",
        "h_analysis": "Аналіз",
        "h_result": "Файли готові",
        "h_tpl": "Твої налаштування для конвертації",
        "h_src": "3MF на поживу",
        "capture": "Зберегти поточні налаштування Orca",
        "recent_title": "Останні 3MF у «Завантаженнях»",
        "refresh": "Оновити",
        "searching": "Пошук…",
        "path_ph": "Або встав шлях до 3MF (правий клік по файлу › Копіювати як шлях)",
        "analyse": "Аналізувати",
        "browse": "Огляд…",
        "drop_hint": "Кинь 3MF на U1: вона зголодніла.",
        "drop": "Ням! Кидай…",
        "u1_click": "або натисни на неї, щоб вибрати файл",
        "u1_title": "Кинь сюди 3MF або натисни, щоб вибрати",
        "u1_chomp": "Хрум!",
        "u1_chew": "Жую…",
        "u1_burp": "Гик! {0}",
        "u1_spit": "Фу! Це не 3MF.",
        "u1_sick": "Фу! Це не проковтнути.",
        "tpl_saved": "Збережені налаштування",
        "tpl_current": "Поточні налаштування Orca",
        "badge_foreign": "з відкритого проєкту",
        "tpl_hint": "Вибери в Orca свій принтер і звичні налаштування (сопла, процес, стіл, філаменти), потім "
                    "натисни «Зберегти»: вони використовуватимуться в кожній конвертації.",
        "nozzles": "сопла",
        "except": "крім",
        "hf": "High flow",
        "std": "Стандартне",
        "bed_tpei": "Текстурована PEI пластина",
        "bed_cool": "Cool Plate",
        "bed_eng": "Інженерна пластина",
        "bed_hot": "High Temp Plate",
        "bed_tack": "SuperTack Plate",
        "bed_tcool": "Textured Cool Plate",
        "badge_unreadable": "не читається",
        "badge_sliced": "уже нарізаний",
        "badge_todo": "треба конвертувати",
        "badge_ok": "уже для твого {0}",
        "color1": "колір",
        "colorN": "кольорів",
        "color2": "кольори",
        "mb": "МБ",
        "kb": "КБ",
        "ago_now": "щойно",
        "ago_min": "{0} хв тому",
        "ago_h": "{0} год тому",
        "ago_d": "{0} дн тому",
        "opened_in_orca": "відкритий в Orca",
        "no_3mf": "У папці {0} немає 3MF.",
        "analysing": "Аналіз…",
        "by": "автор:",
        "nozzle": "сопло",
        "bed": "стіл",
        "plate1": "стіл",
        "plateN": "столів",
        "plate2": "столи",
        "one_per_plate": "Один файл на стіл",
        "file_n": "Файл {0}: ",
        "n_filaments": "філаментів: {0}",
        "th_color": "Колір моделі",
        "th_profile": "Профіль філаменту",
        "pad_name": "вільна комірка",
        "pad_sub": "немає кольору моделі",
        "extra_name": "дод. колір",
        "extra_sub": "не використовується моделлю",
        "extras_note": "Додаткові кольори не використовуються жодною деталлю: вони будуть у проєкті, готові "
                       "для розфарбування чи зміни кольору деталі в Orca.",
        "add_color": "+ Додати колір",
        "grp_merge": "Об'єднати з",
        "merge_split": "розділити",
        "merge_offer": "Кольори {0} і {1} однакові (той самий колір, той самий матеріал).",
        "merge_do": "Об'єднати",
        "merge_btn": "Об'єднати",
        "merge_btn_t": "Поставити цей колір на філамент іншого кольору",
        "pv_model": "Кольори моделі",
        "pv_mine": "Твої кольори",
        "pv_zoom": "Збільшити",
        "pv_note": "Попередній перегляд за мініатюрою моделі: близько до справжнього друку, але не точно.",
        "pv_note2": "Попередній перегляд, намальований Munch-3MF за деталями моделі: кольори правильні, зображення спрощене.",
        "pal_custom": "Свій колір…",
        "mix_btn": "Змішати",
        "mix_btn_t": "Отримати цей колір, змішавши твої філаменти (шари по черзі)",
        "mix_title": "Суміш для «{0}»",
        "mix_target": "Колір моделі",
        "mix_want": "Потрібний колір",
        "mix_effect": "Результат",
        "mix_fils": "Філаменти в суміші",
        "mix_add": "+ Додати філамент",
        "mix_rm": "Прибрати цей філамент",
        "mix_ratio": "Пропорції",
        "mix_grad": "Градієнт знизу вгору",
        "mix_grad_s": "градієнт",
        "mix_dir": "Напрямок",
        "mix_curve": "Крива: клацни, щоб додати точку, перетягни її, правий клік — прибрати.",
        "mix_line": "Пряма лінія",
        "mix_per_part": "Градієнт для кожної деталі",
        "mix_recos": "Рекомендовані суміші (спершу найближча до кольору моделі)",
        "mix_same": "Різні матеріали ({0}): вибери філаменти з одного матеріалу.",
        "mix_note": "Колір виходить із шарів, що чергуються: його видно здебільшого з боків.",
        "mix_purge": "У твого принтера одне сопло: кожна зміна філаменту — це продування, а суміш міняє його на кожному шарі.",
        "mix_ok": "Змішати",
        "mix_of": "суміш {0}",
        "mix_edit": "змінити",
        "mix_undo": "скасувати",
        "mix_prof": "профіль філаменту {0}",
        "mix_used": "у суміші {0}",
        "mix_bad": "Суміш треба зробити знову: один з її філаментів змінився.",
        "err_mix": "філамент {0}, суміш: {1}",
        "remove_color": "Прибрати цей колір",
        "max_colors": "не більше {0} філаментів",
        "color_reset_prof": "повернути колір профілю",
        "warn_material": "моделі потрібен {0}, цей профіль — {1}",
        "mixed": "змішаний колір",
        "same_n": "однакових філаментів: {0}",
        "pads_one": "Orca залишає щонайменше одну комірку на голову: комірка {0} не використовується моделлю, "
                    "колір і профіль — на твій вибір.",
        "pads_many": "Orca залишає щонайменше одну комірку на голову: комірки {0} і {1} не використовуються "
                     "моделлю, кольори й профілі — на твій вибір.",
        "to_know": "Корисно знати",
        "convert": "Конвертувати",
        "convert_n": "Конвертувати (файлів: {0})",
        "created_1": "Файл буде створено {0}. Один філамент на колір моделі, з вибраним профілем.",
        "created_n": "Файли буде створено {0}. Один філамент на колір моделі, з вибраним профілем.",
        "converting": "Конвертація…",
        "copy_path": "Копіювати шлях",
        "copied": "Скопійовано ✓",
        "open_hint": "В Orca: <b>Файл › Відкрити проєкт</b> (Ctrl+O), встав шлях і підтверди. Твої "
                     "налаштування і кольори вже всередині.",
        "not_3mf": "Це не файл 3MF: {0}",
        "too_big": "Файл завеликий, щоб прочитати його тут ({0}): поклади його в «Завантаження» або встав "
                   "шлях до нього.",
        "reading": "Читання {0} ({1}/{2})…",
        "err_upload": "Файл прийшов не повністю: перетягни його ще раз.",
        "grp_slots": "У твоїх налаштуваннях",
        "grp_user": "Твої профілі",
        "grp_other": "Для іншого принтера",
        "pick_color": "Змінити колір цього філаменту",
        "color_changed": "колір змінено",
        "color_reset": "повернути колір моделі",
        "out_title": "Сконвертовані файли:",
        "out_beside": "поруч з вихідним 3MF",
        "out_downloads": "у «Завантаженнях»",
        "out_folder": "у цій теці",
        "out_ph": "Шлях до теки (правий клік по теці › Копіювати як шлях)",
        "out_ok": "OK",
        "support": "Подобається плагін? Пригости Dragg кавою ☕",
        "copy_link": "Копіювати посилання",
        "home_sub": "Кинь файл на U1 або вибери його із «Завантажень».",
        "say_idle": "Я голодна.",
        "say_idle2": "Кинь на мене 3MF або натисни, щоб вибрати.",
        "busy2": "Кілька секунд, щоб усе скуштувати.",
        "say_done": "Було дуже смачно!",
        "say_done2": "Ще 3MF? Кидай на мене.",
        "mini2": "Ось що я знайшла в моделі.",
        "recent_sub": "Спочатку нові.",
        "edit": "Змінити",
        "settings": "Налаштування",
        "rig_used": "Вони потрапляють у кожен сконвертований проєкт.",
        "rig_sub": "Одна колонка на голову: її філамент і сопло.",
        "filament_n": "філамент {0}",
        "filament_more": "філаменти {0}–{1}",
        "via_ace": "через multiACE",
        "k_printer": "Принтер",
        "k_process": "Процес",
        "h_plates": "Столи",
        "h_before": "Перед конвертацією",
        "h_map": "Кольори й філаменти",
        "map_sub": "Кожен колір моделі стає філаментом і зберігає свій колір, хоч би який був профіль. Один "
                   "профіль може служити кільком кольорам. Натисни на зразок, щоб змінити колір.",
        "map_busy": "U1 читає столи, кольори й розфарбування.",
        "th_plates": "Столи",
        "need_ace": "Філаментів: {0}, голів: 4. Понад 4 — твоїй U1 потрібен multiACE.",
        "need_ace2": "Немає multiACE? Познач «Один файл на стіл»: у кожному файлі будуть лише кольори його "
                     "столу.",
        "all_good": "Нічого особливого: усе готово до конвертації.",
        "one_per_hint": "файлів: {0}, по одному на стіл",
        "res_title": "Твій проєкт готовий",
        "res_title_n": "Твої проєкти готові ({0})",
        "res_sub": "Твої налаштування і кольори всередині.",
        "h_open": "Відкрий його в Orca: 3 кроки",
        "open_sub": "Orca не дозволяє плагіну самому відкрити проєкт.",
        "step_copy": "Скопіюй шлях до проєкту",
        "step_open": "В Orca: Файл › Відкрити проєкт",
        "step_paste": "Встав шлях і підтверди",
        "key_enter": "Enter",
        "orig_kept": "Вихідний файл не змінюється.",
        "back": "Назад до кольорів",
        "again": "Конвертувати інший 3MF",
        "cancel": "Скасувати",
        "dlg_sub": "Ці налаштування потрапляють у кожен сконвертований проєкт: принтер, сопла, процес, стіл і "
                   "філаменти. Один набір на принтер.",
        "saved_desc": "Вони не змінюються, доки ти їх не заміниш.",
        "current_desc": "Ті, що зараз в Orca: змінюються разом з Orca.",
        "out_h": "Сконвертовані файли",
        "dlg_foot": "Твій вибір збережеться до наступного разу.",
        "close": "Закрити",
        "pn_rest2": "Кинь на мене 3MF або відкрий його в Orca: я скажу, чи треба його конвертувати.",
        "pn_rest2b": "Кинь на мене 3MF: я підготую його для твого {0}.",
        "pn_zone": "Кинь сюди 3MF",
        "pn_drag": "Кидай!",
        "pn_drag2": "Я візьму його просто тут, вкладка не потрібна.",
        "pn_zone_drag": "Відпусти свій 3MF",
        "pn_offer": "Ням!",
        "pn_offer2": "Цей 3MF не налаштований для твого {0}.",
        "pn_eat": "З'їсти",
        "pn_later": "Не зараз",
        "pn_offer_hint": "Перед конвертацією можна змінити профілі й додати кольори.",
        "pn_chew": "Жую…",
        "pn_an_hint": "Натисни на крапку, щоб змінити колір. Усе це можна налаштувати й у вкладці Munch-3MF.",
        "pn_pads_edit": "Вибери філамент для цих комірок",
        "pn_pads": "вільні комірки",
        "pn_keep_1": "твоя котушка",
        "pn_keep_n": "твої котушки",
        "pn_conv": "Роблю твій проєкт…",
        "pn_done": "Готово!",
        "pn_done_hint": "Потім {0} (Ctrl+O), встав шлях і підтверди.",
        "pn_menu": "Файл › Відкрити проєкт",
        "pn_err": "Фу!",
        "pn_ok": "OK",
        "pn_h": "Коли Orca відкриває 3MF, не налаштований для твого принтера",
        "pn_mode_panel": "U1 з'являється біля столу (Підготовка і Перегляд)",
        "pn_mode_notif": "лише сповіщення",
        "pn_mode_off": "нічого",
        "pn_show": "Поставити U1 у вкладку «Підготовка»",
        "pn_shown": "Вона чекає у вкладках «Підготовка» і «Перегляд».",
        "pn_mode_label": "Коли 3MF не налаштований:",
        "pn_opt_panel": "я з'являюся тут",
        "pn_opt_notif": "сповіщення",
        "pn_opt_off": "нічого",
        "pn_bye": "Добре, я сховаюся.",
        "pn_bye2": "Щоб повернути мене: вкладка Munch-3MF, Налаштування.",
        "when_saved": "збережено {0:02d}.{1:02d} о {3:02d}:{4:02d}",
        "cap_saved": "Налаштування твого {0} збережено.",
        "cap_current": "Поточні налаштування збережено для конвертації.",
        "out_saved": "Теку збережено.",
        "err_out_dir": "Теку не знайдено: {0}",
        "dest_in": "у папці {0}",
        "downloads": "Завантаження",
        "out_plate1": "{0} - {2} - стіл {1}.3mf",
        "out_plateN": "{0} - {2} - столи {1}.3mf",
        "unknown_app": "невідома програма",
        "another_slicer": "інший слайсер",
        "unknown": "невідомо",
        "unnamed": "без назви",
        "mix": "суміш {0}+{1}",
        "p_analysing": "Аналіз {0}…",
        "p_converting": "Конвертація…",
        "p_file": "Файл {0} з {1}…",
        "w_cfg_unreadable": "Налаштування вихідного проєкту не читаються: їх пропущено.",
        "w_obj_unreadable": "Налаштування об'єктів не читаються: кольори об'єктів пропущено.",
        "w_mixed_orca": "Проєкт використовує змішані кольори (змішані філаменти Orca): кожен стає суцільним "
                        "кольором із власним філаментом.",
        "w_mixed_fs": "Проєкт використовує змішані кольори (Snapmaker Orca Full Spectrum): кожен стає "
                      "суцільним кольором із власним філаментом.",
        "w_paint": "Частина розфарбування не читається: її залишено як є.",
        "w_paint_max": "Кольорів понад {0}: Orca фарбує лише першими {0} філаментами.",
        "w_plate": "Стіл {0} «{1}»: {2}.",
        "w_too_big": "завеликий для твого столу ({0:.0f} x {1:.0f} мм)",
        "w_material": "Філамент {0} ({1}): моделі потрібен {2}, вибраний профіль «{3}» — {4}. За потреби "
                      "зміни його в Orca.",
        "err_not_3mf": "цей файл не 3MF (архів не читається)",
        "err_no_model": "у цьому 3MF немає 3D-моделі",
        "err_ref_unreadable": "еталонний проєкт не читається ({0})",
        "err_ref_not_orca": "еталонний проєкт має бути з OrcaSlicer (знайдено: {0})",
        "err_sliced": "це вже нарізаний файл (.gcode.3mf): у ньому немає моделі. Завантаж вихідний проєкт 3MF.",
        "err_no_part": "у цьому 3MF немає деталей",
        "err_profile": "невідомий профіль {0}: проаналізуй файл ще раз",
        "err_no_slot": "філамент {0} не має комірки: проаналізуй файл ще раз",
        "err_too_many_extra": "забагато дод. кольорів: не більше {0} філаментів на файл",
        "err_gone": "відкритого 3MF більше немає: відкрий його знову в Orca або кинь на мене",
        "err_panel": "цей OrcaSlicer не вміє показувати панель (потрібна версія 2.5.1 або новіша)",
        "err_plates_missing": "столи не потрапили в план: {0}",
        "err_not_found": "файл не знайдено: {0}",
        "err_lost": "аналіз втрачено: проаналізуй файл ще раз",
        "err_nothing": "нічого записувати: запусти конвертацію ще раз",
        "err_denied": "Orca відмовила в доступі: {0}",
        "err_generic": "Помилка: {0}",
        "err_in_file": "{0}: {1}",
        "err_analyse": "Не вдалося проаналізувати {0}: {1}",
        "err_convert": "Не вдалося сконвертувати: {0}",
        "err_storage": "тека сховища плагіна недоступна",
        "n_foreign": "«{0}» — з {1}{2}: кольори й налаштування не підлаштовані під твій {3}.",
        "n_link": "Підготувати конвертацію у вкладці Munch-3MF",
        "n_ready": "Конвертація «{0}» готова: відкрий вкладку Munch-3MF.",
        "n_error": "Munch-3MF: {0}",
        "col_black": "чорний",
        "col_white": "білий",
        "col_lightgrey": "світло-сірий",
        "col_grey": "сірий",
        "col_darkgrey": "темно-сірий",
        "col_brown": "коричневий",
        "col_beige": "бежевий",
        "col_red": "червоний",
        "col_orange": "помаранчевий",
        "col_yellow": "жовтий",
        "col_green": "зелений",
        "col_turquoise": "бірюзовий",
        "col_blue": "синій",
        "col_purple": "фіолетовий",
        "col_pink": "рожевий",
        "col_lightpink": "світло-рожевий",
        "grp_system": "Системні профілі",
        "w_system": "Жоден із твоїх профілів не {0}: пропоную «{1}», профіль Orca для твого принтера. Перевір "
                    "його перед друком.",
        "w_no_profile": "Немає профілю {0} для твого принтера — ні твого, ні в Orca: вибери схожий і перевір "
                        "температури.",
        "err_system_gone": "Профіль Orca «{0}» не знайдено: проаналізуй файл ще раз",
        "mem_used": "твій вибір минулого разу",
        "mem_text": "Якщо ти змінюєш профіль кольору, наступного разу його знову буде вибрано для того самого "
                    "кольору й матеріалу.",
        "mem_count": "Запам'ятовано кольорів: {0}.",
        "mem_forget": "Забути мій вибір профілів",
        "mem_forgot": "Забуто.",
        "sup_keep": "Залишити підтримки автора",
        "sup_hint": "Інакше — підтримки з твоїх налаштувань.",
        "sup_tree": "деревоподібні підтримки",
        "sup_normal": "звичайні підтримки",
        "sup_objects": "підтримки на деяких об'єктах",
        "sup_fil": "підтримка {0} {1}",
        "sup_iface": "інтерфейс {0} {1}",
        "err_prusa_sla": "Проєкт PrusaSlicer для фотополімерного (SLA) принтера: для принтера з філаментом "
                         "конвертувати нічого",
        "w_prusa_keys": "Не перенесено налаштування об'єктів PrusaSlicer: {0}.",
        "need_tpl": "Мені потрібні твої налаштування: вибери в Orca свій принтер і профілі, потім натисни "
                    "«Зберегти поточні налаштування Orca».",
        "err_not_fff": "у відкритому проєкті немає принтера з філаментом (FFF)",
        "badge_ok0": "уже налаштований для Orca",
        "pn_rest2c": "Кинь на мене 3MF: я підготую його для твого принтера.",
        "pn_offer2g": "Цей 3MF не налаштований для твого принтера.",
        "n_foreign0": "«{0}» — з {1}{2}: кольори й налаштування не підлаштовані під твій принтер.",
        "pads_box_one": "Комірка {0} — місце у твоєму боксі, яке модель не використовує: котушка лишається на "
                        "місці, колір і профіль — на твій вибір.",
        "pads_box_many": "Комірки {0} і {1} — місця у твоєму боксі, які модель не використовує: котушки "
                         "лишаються на місці, кольори й профілі — на твій вибір.",
        "need_heads": "Філаментів: {0}, голів: {1}. Твій {2} тримає лише {1} за раз.",
        "need_box": "Кольорів: {0}, комірок: {1}. Твоєму {2} потрібно більше котушок (ще один бокс).",
        "need_one": "Кольорів: {0} на одну котушку: познач «Усе одним кольором» або міняй котушки під час "
                    "друку.",
        "need_split": "Познач «Один файл на стіл»: у кожному файлі будуть лише кольори його столу.",
        "one_color": "Усе одним кольором",
        "one_color_hint": "У твого принтера одна котушка: усі деталі й розфарбування йдуть на твій філамент.",
        "all_colors": "усі кольори ({0})",
        "all_colors_sub": "на твоїй котушці",
        "nozzle_card": "Сопло",
        "nozzle_left": "Ліве сопло",
        "nozzle_right": "Праве сопло",
        "nozzle_n": "Сопло {0}",
        "nozzles_more": "сопла {0}–{1}",
        "heads_more": "голови {0}–{1}",
        "via_more": "понад голови",
        "kind_tools": "голів: {0}",
        "kind_box": "1 сопло, філаментів: {0}",
        "kind_multi": "сопел: {0}, філаментів: {1}",
        "kind_single": "1 сопло, 1 філамент",
        "n_filament1": "1 філамент",
        "rig_sub_box": "Твої філаменти в порядку налаштувань (порядок твого боксу) і сопло, яке вони живлять.",
        "rig_sub_multi": "Твої філаменти в порядку налаштувань і твої сопла ({0}).",
        "pick_printer": "Для",
        "forget_printer": "Прибрати",
        "forget_printer_tt": "Забути збережені налаштування цього принтера",
        "printers_hint": "Інший принтер? Вибери його в Orca зі своїми профілями і збережи його налаштування: "
                         "перемикатися між ними можна тут і у вкладці.",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "Змінити",
        "edit_tt": "Змінити ці налаштування тут, не повертаючись до Orca",
        "edit_hint": "Те, що ти змінюєш тут, використовується для перетворення. Сама Orca не змінюється.",
        "edit_loading": "Читаю твої профілі в Orca…",
        "edit_save": "Зберегти",
        "edit_color": "Колір котушки",
        "edit_bed": "Пластина",
        "cap_edited": "Налаштування твого {0} змінено.",
        "when_edited": "змінено {0:02d}.{1:02d} о {3:02d}:{4:02d}",
        "err_edit_stale": "твої налаштування тим часом змінилися: натисни «Змінити» ще раз",
        "err_edit_gone": "профілю «{0}» більше немає в Orca",
    },
    "vi": {
        "lang_name": "Tiếng Việt",
        "lang_auto": "Tự động (ngôn ngữ của Orca)",
        "lang_title": "Ngôn ngữ của tab",
        "sub": "mọi 3MF → máy in của bạn",
        "lead": "MakerWorld / Bambu Studio, Printables / PrusaSlicer, Snapmaker Orca, các bản Orca khác: đúng "
                "từng màu của mô hình (mỗi màu một filament), phần tô màu và các plate, với thiết lập <b>của "
                "bạn</b>.",
        "h_analysis": "Phân tích",
        "h_result": "Tệp đã sẵn sàng",
        "h_tpl": "Thiết lập của bạn cho việc chuyển đổi",
        "h_src": "3MF cần ăn",
        "capture": "Lưu thiết lập hiện tại của Orca",
        "recent_title": "Các 3MF mới nhất trong Tải xuống",
        "refresh": "Làm mới",
        "searching": "Đang tìm…",
        "path_ph": "Hoặc dán đường dẫn của một tệp 3MF (chuột phải vào tệp › Sao chép dưới dạng đường dẫn)",
        "analyse": "Phân tích",
        "browse": "Duyệt…",
        "drop_hint": "Thả một 3MF lên U1: cô ấy đang đói.",
        "drop": "Măm! Thả ra đi…",
        "u1_click": "hoặc nhấp vào để chọn tệp",
        "u1_title": "Thả một 3MF vào đây, hoặc nhấp để chọn",
        "u1_chomp": "Rộp!",
        "u1_chew": "Đang nhai…",
        "u1_burp": "Ợ! {0}",
        "u1_spit": "Eo! Đây không phải 3MF.",
        "u1_sick": "Eo! Cái này nuốt không trôi.",
        "tpl_saved": "Thiết lập đã lưu",
        "tpl_current": "Thiết lập hiện tại của Orca",
        "badge_foreign": "từ dự án đang mở",
        "tpl_hint": "Chọn máy in và các thiết lập quen dùng của bạn trong Orca (đầu phun, process, bàn in, "
                    "filament), rồi nhấp “Lưu”: chúng sẽ được dùng cho mọi lần chuyển đổi.",
        "nozzles": "đầu phun",
        "except": "trừ",
        "hf": "Lưu lượng cao",
        "std": "Tiêu chuẩn",
        "bed_tpei": "Bản Textured PEI",
        "bed_cool": "Bản Cool",
        "bed_eng": "Bản Engineering",
        "bed_hot": "Bản High Temp",
        "bed_tack": "Bản SuperTack",
        "bed_tcool": "Bản Textured Cool",
        "badge_unreadable": "không đọc được",
        "badge_sliced": "đã slice",
        "badge_todo": "cần chuyển đổi",
        "badge_ok": "đã dành cho {0} của bạn",
        "color1": "màu",
        "colorN": "màu",
        "color2": "màu",
        "mb": "MB",
        "kb": "KB",
        "ago_now": "vừa xong",
        "ago_min": "{0} phút trước",
        "ago_h": "{0} giờ trước",
        "ago_d": "{0} ngày trước",
        "opened_in_orca": "đang mở trong Orca",
        "no_3mf": "Không có 3MF trong {0}.",
        "analysing": "Đang phân tích…",
        "by": "của",
        "nozzle": "đầu phun",
        "bed": "bàn in",
        "plate1": "plate",
        "plateN": "plate",
        "plate2": "plate",
        "one_per_plate": "Mỗi plate một tệp",
        "file_n": "Tệp {0}: ",
        "n_filaments": "{0} filament",
        "th_color": "Màu mô hình",
        "th_profile": "Profile filament",
        "pad_name": "khe trống",
        "pad_sub": "không có màu mô hình",
        "extra_name": "màu bổ sung",
        "extra_sub": "mô hình không dùng",
        "extras_note": "Không phần nào dùng các màu bổ sung: chúng sẽ có trong dự án, sẵn sàng để tô hoặc đổi "
                       "màu một phần trong Orca.",
        "add_color": "+ Thêm màu",
        "grp_merge": "Gộp với",
        "merge_split": "tách ra",
        "merge_offer": "Màu {0} và {1} giống nhau (cùng màu, cùng vật liệu).",
        "merge_do": "Gộp lại",
        "merge_btn": "Gộp",
        "merge_btn_t": "Đặt màu này vào filament của màu khác",
        "pv_model": "Màu của mô hình",
        "pv_mine": "Màu của bạn",
        "pv_zoom": "Xem lớn hơn",
        "pv_note": "Bản xem trước làm từ ảnh thu nhỏ của mô hình: gần giống bản in thật, nhưng không chính xác.",
        "pv_note2": "Bản xem trước do Munch-3MF vẽ từ các phần của mô hình: màu đúng, hình vẽ đơn giản hóa.",
        "pal_custom": "Tùy chỉnh…",
        "mix_btn": "Trộn",
        "mix_btn_t": "Tạo màu này bằng cách trộn các filament của bạn (các lớp xen kẽ)",
        "mix_title": "Trộn cho “{0}”",
        "mix_target": "Màu của mô hình",
        "mix_want": "Màu mong muốn",
        "mix_effect": "Kết quả",
        "mix_fils": "Các filament được trộn",
        "mix_add": "+ Thêm một filament",
        "mix_rm": "Bỏ filament này",
        "mix_ratio": "Tỉ lệ",
        "mix_grad": "Chuyển màu từ dưới lên trên",
        "mix_grad_s": "chuyển màu",
        "mix_dir": "Hướng",
        "mix_curve": "Đường cong: nhấp để thêm điểm, kéo để di chuyển, nhấp chuột phải để xóa.",
        "mix_line": "Đường thẳng",
        "mix_per_part": "Chuyển màu riêng cho từng phần",
        "mix_recos": "Các cách trộn gợi ý (gần màu mô hình nhất trước)",
        "mix_same": "Không cùng vật liệu ({0}): hãy chọn các filament cùng vật liệu.",
        "mix_note": "Màu đến từ các lớp xen kẽ: chủ yếu thấy ở các mặt bên.",
        "mix_purge": "Máy in của bạn chỉ có một đầu phun: mỗi lần đổi filament đều xả bỏ, và cách trộn đổi filament ở mỗi lớp.",
        "mix_ok": "Trộn",
        "mix_of": "trộn {0}",
        "mix_edit": "sửa",
        "mix_undo": "hoàn tác",
        "mix_prof": "hồ sơ của filament {0}",
        "mix_used": "dùng trong cách trộn {0}",
        "mix_bad": "Cần trộn lại: một filament của nó đã thay đổi.",
        "err_mix": "filament {0}, trộn: {1}",
        "remove_color": "Xóa màu này",
        "max_colors": "tối đa {0} filament",
        "color_reset_prof": "trở về màu của profile",
        "warn_material": "mô hình cần {0}, profile này là {1}",
        "mixed": "màu trộn",
        "same_n": "{0} filament giống nhau",
        "pads_one": "Orca giữ ít nhất một khe cho mỗi đầu in: mô hình không dùng khe {0}, màu và profile do "
                    "bạn chọn.",
        "pads_many": "Orca giữ ít nhất một khe cho mỗi đầu in: mô hình không dùng các khe {0} và {1}, màu và "
                     "profile do bạn chọn.",
        "to_know": "Nên biết",
        "convert": "Chuyển đổi",
        "convert_n": "Chuyển đổi thành {0} tệp",
        "created_1": "Tệp được tạo {0}. Mỗi màu của mô hình một filament, với profile đã chọn.",
        "created_n": "Các tệp được tạo {0}. Mỗi màu của mô hình một filament, với profile đã chọn.",
        "converting": "Đang chuyển đổi…",
        "copy_path": "Sao chép đường dẫn",
        "copied": "Đã sao chép ✓",
        "open_hint": "Trong Orca: <b>File › Mở dự án</b> (Ctrl+O), dán đường dẫn rồi xác nhận. Thiết lập và "
                     "màu của bạn đã có sẵn bên trong.",
        "not_3mf": "Đây không phải tệp 3MF: {0}",
        "too_big": "Tệp quá lớn để đọc ở đây ({0}): hãy đặt nó vào Tải xuống hoặc dán đường dẫn của nó.",
        "reading": "Đang đọc {0} ({1}/{2})…",
        "err_upload": "Tệp chưa đến đầy đủ: hãy thả lại.",
        "grp_slots": "Trong thiết lập của bạn",
        "grp_user": "Preset của bạn",
        "grp_other": "Cho máy in khác",
        "pick_color": "Đổi màu filament này",
        "color_changed": "đã đổi màu",
        "color_reset": "trở về màu của mô hình",
        "out_title": "Tệp đã chuyển đổi:",
        "out_beside": "cạnh tệp 3MF gốc",
        "out_downloads": "trong Tải xuống",
        "out_folder": "trong thư mục này",
        "out_ph": "Đường dẫn thư mục (chuột phải vào thư mục › Sao chép dưới dạng đường dẫn)",
        "out_ok": "OK",
        "support": "Thích plugin này? Mời Dragg một ly cà phê ☕",
        "copy_link": "Sao chép liên kết",
        "home_sub": "Thả một tệp lên U1, hoặc chọn một tệp trong Tải xuống.",
        "say_idle": "Mình đói rồi.",
        "say_idle2": "Thả một 3MF lên mình, hoặc nhấp để chọn.",
        "busy2": "Vài giây để nếm hết mọi thứ.",
        "say_done": "Ngon quá!",
        "say_done2": "Thêm một 3MF nữa? Thả lên mình nhé.",
        "mini2": "Đây là những gì mình tìm thấy trong mô hình.",
        "recent_sub": "Mới nhất trước.",
        "edit": "Thay đổi",
        "settings": "Cài đặt",
        "rig_used": "Chúng được đưa vào mọi dự án đã chuyển đổi.",
        "rig_sub": "Mỗi đầu in một cột: filament và đầu phun của nó.",
        "filament_n": "filament {0}",
        "filament_more": "filament {0} đến {1}",
        "via_ace": "qua multiACE",
        "k_printer": "Máy in",
        "k_process": "Process",
        "h_plates": "Plate",
        "h_before": "Trước khi chuyển đổi",
        "h_map": "Màu và filament",
        "map_sub": "Mỗi màu của mô hình trở thành một filament và giữ nguyên màu của nó, dù profile là gì. "
                   "Một profile có thể dùng cho nhiều màu. Nhấp vào ô màu để đổi màu.",
        "map_busy": "U1 đang đọc các plate, màu và phần tô màu.",
        "th_plates": "Plate",
        "need_ace": "{0} filament cho 4 đầu in: trên 4, U1 của bạn cần multiACE.",
        "need_ace2": "Không có multiACE? Đánh dấu “Mỗi plate một tệp”: mỗi tệp chỉ có màu của plate đó.",
        "all_good": "Không có gì đặc biệt: mọi thứ đã sẵn sàng để chuyển đổi.",
        "one_per_hint": "{0} tệp, mỗi plate một tệp",
        "res_title": "Dự án của bạn đã sẵn sàng",
        "res_title_n": "{0} dự án của bạn đã sẵn sàng",
        "res_sub": "Thiết lập và màu của bạn đã ở bên trong.",
        "h_open": "Mở trong Orca: 3 bước",
        "open_sub": "Orca không cho plugin tự mở dự án.",
        "step_copy": "Sao chép đường dẫn dự án",
        "step_open": "Trong Orca: File › Mở dự án",
        "step_paste": "Dán đường dẫn rồi xác nhận",
        "key_enter": "Enter",
        "orig_kept": "Tệp gốc của bạn không bị thay đổi.",
        "back": "Quay lại phần màu",
        "again": "Chuyển đổi 3MF khác",
        "cancel": "Hủy",
        "dlg_sub": "Các thiết lập này được đưa vào mọi dự án đã chuyển đổi: máy in, đầu phun, process, bàn in "
                   "và filament. Mỗi máy in một bộ.",
        "saved_desc": "Chúng giữ nguyên cho đến khi bạn thay thế.",
        "current_desc": "Những gì Orca đang hiển thị: chúng thay đổi theo Orca.",
        "out_h": "Tệp đã chuyển đổi",
        "dlg_foot": "Lựa chọn của bạn được ghi nhớ cho lần sau.",
        "close": "Đóng",
        "pn_rest2": "Thả một 3MF lên mình, hoặc mở nó trong Orca: mình sẽ cho bạn biết có cần chuyển đổi "
                    "không.",
        "pn_rest2b": "Thả một 3MF lên mình: mình sẽ chuẩn bị nó cho {0} của bạn.",
        "pn_zone": "Thả 3MF vào đây",
        "pn_drag": "Thả ra đi!",
        "pn_drag2": "Mình nhận ngay tại đây, không cần sang tab.",
        "pn_zone_drag": "Thả 3MF của bạn ra",
        "pn_offer": "Măm!",
        "pn_offer2": "3MF này chưa được thiết lập cho {0} của bạn.",
        "pn_eat": "Ăn đi",
        "pn_later": "Để sau",
        "pn_offer_hint": "Bạn có thể đổi profile và thêm màu trước khi chuyển đổi.",
        "pn_chew": "Đang nhai…",
        "pn_an_hint": "Nhấp vào một chấm để đổi màu. Mọi thứ cũng có thể chỉnh trong tab Munch-3MF.",
        "pn_pads_edit": "Chọn filament cho các khe này",
        "pn_pads": "khe trống",
        "pn_keep_1": "cuộn của bạn",
        "pn_keep_n": "các cuộn của bạn",
        "pn_conv": "Đang làm dự án của bạn…",
        "pn_done": "Xong rồi!",
        "pn_done_hint": "Sau đó {0} (Ctrl+O), dán đường dẫn rồi xác nhận.",
        "pn_menu": "File › Mở dự án",
        "pn_err": "Eo!",
        "pn_ok": "OK",
        "pn_h": "Khi Orca mở một 3MF chưa được thiết lập cho máy in của bạn",
        "pn_mode_panel": "U1 xuất hiện bên cạnh plate (Chuẩn bị và Xem trước)",
        "pn_mode_notif": "chỉ một thông báo",
        "pn_mode_off": "không làm gì",
        "pn_show": "Đưa U1 vào tab Chuẩn bị",
        "pn_shown": "Cô ấy đang chờ trong tab Chuẩn bị và Xem trước.",
        "pn_mode_label": "Khi một 3MF chưa được thiết lập:",
        "pn_opt_panel": "mình hiện ở đây",
        "pn_opt_notif": "một thông báo",
        "pn_opt_off": "không làm gì",
        "pn_bye": "Được rồi, mình trốn đây.",
        "pn_bye2": "Để gọi mình lại: tab Munch-3MF, Cài đặt.",
        "when_saved": "đã lưu lúc {3:02d}:{4:02d} ngày {0:02d}/{1:02d}",
        "cap_saved": "Đã lưu thiết lập cho {0} của bạn.",
        "cap_current": "Đã lưu thiết lập hiện tại cho việc chuyển đổi.",
        "out_saved": "Đã lưu thư mục.",
        "err_out_dir": "Không tìm thấy thư mục: {0}",
        "dest_in": "trong {0}",
        "downloads": "Tải xuống",
        "out_plate1": "{0} - {2} - plate {1}.3mf",
        "out_plateN": "{0} - {2} - plate {1}.3mf",
        "unknown_app": "phần mềm không rõ",
        "another_slicer": "một slicer khác",
        "unknown": "không rõ",
        "unnamed": "không tên",
        "mix": "trộn {0}+{1}",
        "p_analysing": "Đang phân tích {0}…",
        "p_converting": "Đang chuyển đổi…",
        "p_file": "Tệp {0}/{1}…",
        "w_cfg_unreadable": "Không đọc được thiết lập của dự án gốc: chúng bị bỏ qua.",
        "w_obj_unreadable": "Không đọc được thiết lập của đối tượng: màu của đối tượng bị bỏ qua.",
        "w_mixed_orca": "Dự án dùng màu trộn (filament trộn của Orca): mỗi màu trở thành một màu đặc với "
                        "filament riêng.",
        "w_mixed_fs": "Dự án dùng màu trộn (Snapmaker Orca Full Spectrum): mỗi màu trở thành một màu đặc với "
                      "filament riêng.",
        "w_paint": "Một phần tô màu không đọc được: được giữ nguyên.",
        "w_paint_max": "Hơn {0} màu: Orca chỉ có thể tô bằng {0} filament đầu tiên.",
        "w_plate": "Plate {0} “{1}”: {2}.",
        "w_too_big": "quá lớn cho bàn in của bạn ({0:.0f} x {1:.0f} mm)",
        "w_material": "Filament {0} ({1}): mô hình cần {2}, profile đã chọn “{3}” là {4}. Hãy đổi trong Orca "
                      "nếu cần.",
        "err_not_3mf": "tệp này không phải 3MF (tệp nén không đọc được)",
        "err_no_model": "3MF này không chứa mô hình 3D",
        "err_ref_unreadable": "dự án tham chiếu không đọc được ({0})",
        "err_ref_not_orca": "dự án tham chiếu phải đến từ OrcaSlicer (tìm thấy: {0})",
        "err_sliced": "đây là tệp đã slice (.gcode.3mf): nó không chứa mô hình. Hãy tải dự án 3MF gốc.",
        "err_no_part": "không có phần nào trong 3MF này",
        "err_profile": "profile không rõ {0}: hãy phân tích lại tệp",
        "err_no_slot": "filament {0} không có khe: hãy phân tích lại tệp",
        "err_too_many_extra": "quá nhiều màu bổ sung: tối đa {0} filament mỗi tệp",
        "err_gone": "không còn 3MF nào đang mở: hãy mở lại trong Orca, hoặc thả lên mình",
        "err_panel": "OrcaSlicer này không hiển thị được bảng (cần phiên bản 2.5.1 trở lên)",
        "err_plates_missing": "plate bị bỏ sót khỏi kế hoạch: {0}",
        "err_not_found": "không tìm thấy tệp: {0}",
        "err_lost": "mất kết quả phân tích: hãy phân tích lại tệp",
        "err_nothing": "không có gì để ghi: hãy chạy lại việc chuyển đổi",
        "err_denied": "Orca từ chối truy cập: {0}",
        "err_generic": "Lỗi: {0}",
        "err_in_file": "{0}: {1}",
        "err_analyse": "Không phân tích được {0}: {1}",
        "err_convert": "Chuyển đổi thất bại: {0}",
        "err_storage": "thư mục lưu trữ của plugin không khả dụng",
        "n_foreign": "“{0}” đến từ {1}{2}: màu và thiết lập chưa phù hợp với {3} của bạn.",
        "n_link": "Chuẩn bị chuyển đổi trong tab Munch-3MF",
        "n_ready": "Bản chuyển đổi của “{0}” đã sẵn sàng: hãy mở tab Munch-3MF.",
        "n_error": "Munch-3MF: {0}",
        "col_black": "đen",
        "col_white": "trắng",
        "col_lightgrey": "xám nhạt",
        "col_grey": "xám",
        "col_darkgrey": "xám đậm",
        "col_brown": "nâu",
        "col_beige": "be",
        "col_red": "đỏ",
        "col_orange": "cam",
        "col_yellow": "vàng",
        "col_green": "xanh lá",
        "col_turquoise": "xanh ngọc",
        "col_blue": "xanh dương",
        "col_purple": "tím",
        "col_pink": "hồng",
        "col_lightpink": "hồng nhạt",
        "grp_system": "Preset hệ thống",
        "w_system": "Không profile nào của bạn là {0}: mình đề xuất “{1}”, một profile Orca cho máy in của "
                    "bạn. Hãy kiểm tra trước khi in.",
        "w_no_profile": "Không có profile {0} cho máy in của bạn, cả của bạn lẫn trong Orca: hãy chọn một "
                        "profile gần giống và kiểm tra nhiệt độ.",
        "err_system_gone": "Không tìm thấy profile Orca “{0}”: hãy phân tích lại tệp",
        "mem_used": "lựa chọn lần trước của bạn",
        "mem_text": "Khi bạn đổi profile của một màu, lần sau profile đó sẽ được chọn lại cho cùng màu và vật "
                    "liệu.",
        "mem_count": "Số màu đã ghi nhớ: {0}.",
        "mem_forget": "Quên các lựa chọn profile của tôi",
        "mem_forgot": "Đã quên.",
        "sup_keep": "Giữ support của tác giả",
        "sup_hint": "Nếu không, dùng support trong thiết lập của bạn.",
        "sup_tree": "support dạng cây",
        "sup_normal": "support thường",
        "sup_objects": "support trên một số đối tượng",
        "sup_fil": "support bằng {1} {0}",
        "sup_iface": "lớp tiếp xúc bằng {1} {0}",
        "err_prusa_sla": "Dự án PrusaSlicer cho máy in resin (SLA): không có gì để chuyển đổi cho máy in "
                         "filament",
        "w_prusa_keys": "Thiết lập theo đối tượng của PrusaSlicer không được chuyển sang: {0}.",
        "need_tpl": "Mình cần thiết lập của bạn: hãy chọn máy in và các profile của bạn trong Orca, rồi nhấp "
                    "“Lưu thiết lập hiện tại của Orca”.",
        "err_not_fff": "dự án đang mở không có máy in filament (FFF)",
        "badge_ok0": "đã được thiết lập cho Orca",
        "pn_rest2c": "Thả một 3MF lên mình: mình sẽ chuẩn bị nó cho máy in của bạn.",
        "pn_offer2g": "3MF này chưa được thiết lập cho máy in của bạn.",
        "n_foreign0": "“{0}” đến từ {1}{2}: màu và thiết lập chưa phù hợp với máy in của bạn.",
        "pads_box_one": "Khe {0} là một khe trong hộp của bạn mà mô hình không dùng: cuộn vẫn được nạp, màu "
                        "và profile do bạn chọn.",
        "pads_box_many": "Các khe {0} và {1} là các khe trong hộp của bạn mà mô hình không dùng: các cuộn vẫn "
                         "được nạp, màu và profile do bạn chọn.",
        "need_heads": "{0} filament cho {1} đầu in: {2} của bạn chỉ chứa được {1} cùng lúc.",
        "need_box": "{0} màu cho {1} khe: {2} của bạn cần nạp thêm cuộn (thêm một hộp).",
        "need_one": "{0} màu cho một cuộn duy nhất: đánh dấu “Tất cả một màu”, hoặc thay cuộn trong khi in.",
        "need_split": "Đánh dấu “Mỗi plate một tệp”: mỗi tệp chỉ có màu của plate đó.",
        "one_color": "Tất cả một màu",
        "one_color_hint": "Máy in của bạn chỉ có một cuộn: mọi phần và phần tô màu đều dùng filament của bạn.",
        "all_colors": "tất cả các màu ({0})",
        "all_colors_sub": "trên cuộn của bạn",
        "nozzle_card": "Đầu phun",
        "nozzle_left": "Đầu phun trái",
        "nozzle_right": "Đầu phun phải",
        "nozzle_n": "Đầu phun {0}",
        "nozzles_more": "đầu phun {0} đến {1}",
        "heads_more": "đầu in {0} đến {1}",
        "via_more": "vượt quá số đầu in",
        "kind_tools": "{0} đầu in",
        "kind_box": "1 đầu phun, {0} filament",
        "kind_multi": "{0} đầu phun, {1} filament",
        "kind_single": "1 đầu phun, 1 filament",
        "n_filament1": "1 filament",
        "rig_sub_box": "Các filament của bạn, theo thứ tự trong thiết lập (thứ tự trong hộp của bạn), và đầu "
                       "phun mà chúng cấp vào.",
        "rig_sub_multi": "Các filament của bạn, theo thứ tự trong thiết lập, và {0} đầu phun của bạn.",
        "pick_printer": "Cho",
        "forget_printer": "Xóa",
        "forget_printer_tt": "Quên thiết lập đã lưu của máy in này",
        "printers_hint": "Máy in khác? Chọn nó trong Orca với các profile của bạn, rồi lưu thiết lập của nó: "
                         "bạn sẽ chuyển qua lại giữa chúng ở đây và trong tab.",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "Sửa",
        "edit_tt": "Sửa các thiết lập này ngay tại đây, không cần quay lại Orca",
        "edit_hint": "Những gì bạn sửa ở đây được dùng cho việc chuyển đổi. Bản thân Orca không bị thay đổi.",
        "edit_loading": "Mình đang đọc các profile của bạn trong Orca…",
        "edit_save": "Lưu",
        "edit_color": "Màu cuộn nhựa",
        "edit_bed": "Bàn in",
        "cap_edited": "Đã sửa thiết lập cho {0} của bạn.",
        "when_edited": "đã sửa lúc {3:02d}:{4:02d} ngày {0:02d}/{1:02d}",
        "err_edit_stale": "thiết lập của bạn đã thay đổi trong lúc đó: hãy nhấp lại “Sửa”",
        "err_edit_gone": "profile “{0}” không còn trong Orca",
    },
    "zh_CN": {
        "lang_name": "简体中文",
        "lang_auto": "自动（Orca 的语言）",
        "lang_title": "标签页语言",
        "sub": "任意 3MF → 你的打印机",
        "lead": "MakerWorld / Bambu Studio、Printables / PrusaSlicer、Snapmaker Orca 以及其他 Orca 分支：完全"
                "保留模型的颜色（每种颜色一个耗材）、涂色和打印板，并使用<b>你的</b>设置。",
        "h_analysis": "分析",
        "h_result": "文件已就绪",
        "h_tpl": "用于转换的设置",
        "h_src": "要吃的 3MF",
        "capture": "保存 Orca 当前设置",
        "recent_title": "下载文件夹里最新的 3MF",
        "refresh": "刷新",
        "searching": "正在查找…",
        "path_ph": "或粘贴 3MF 的路径（右键单击文件 › 复制为路径）",
        "analyse": "分析",
        "browse": "浏览…",
        "drop_hint": "把 3MF 拖到 U1 上：它饿了。",
        "drop": "好吃！放下吧…",
        "u1_click": "或点击它选择文件",
        "u1_title": "把 3MF 拖到这里，或点击选择",
        "u1_chomp": "嘎吱！",
        "u1_chew": "正在咀嚼…",
        "u1_burp": "嗝！{0}",
        "u1_spit": "呸！这不是 3MF。",
        "u1_sick": "呸！这个咽不下去。",
        "tpl_saved": "已保存的设置",
        "tpl_current": "Orca 当前设置",
        "badge_foreign": "来自已打开的项目",
        "tpl_hint": "在 Orca 中选择你的打印机和常用设置（喷嘴、工艺、打印板、耗材），然后点击“保存”：每次转换"
                    "都会使用这些设置。",
        "nozzles": "喷嘴",
        "except": "除了",
        "hf": "高流量",
        "std": "标准",
        "bed_tpei": "纹理 PEI 板",
        "bed_cool": "低温板",
        "bed_eng": "工程板",
        "bed_hot": "高温板",
        "bed_tack": "SuperTack 板",
        "bed_tcool": "纹理低温板",
        "badge_unreadable": "无法读取",
        "badge_sliced": "已切片",
        "badge_todo": "待转换",
        "badge_ok": "已适配你的 {0}",
        "color1": "种颜色",
        "colorN": "种颜色",
        "color2": "种颜色",
        "mb": "MB",
        "kb": "KB",
        "ago_now": "刚刚",
        "ago_min": "{0} 分钟前",
        "ago_h": "{0} 小时前",
        "ago_d": "{0} 天前",
        "opened_in_orca": "已在 Orca 中打开",
        "no_3mf": "{0} 中没有 3MF。",
        "analysing": "正在分析…",
        "by": "作者",
        "nozzle": "喷嘴",
        "bed": "热床",
        "plate1": "个打印板",
        "plateN": "个打印板",
        "plate2": "个打印板",
        "one_per_plate": "每个打印板一个文件",
        "file_n": "文件 {0}： ",
        "n_filaments": "{0} 个耗材",
        "th_color": "模型颜色",
        "th_profile": "耗材预设",
        "pad_name": "空槽位",
        "pad_sub": "无模型颜色",
        "extra_name": "额外颜色",
        "extra_sub": "模型未使用",
        "extras_note": "额外颜色不会用于任何零件：它们会出现在项目中，可在 Orca 中用来涂色或给零件换色。",
        "add_color": "+ 添加颜色",
        "grp_merge": "合并到",
        "merge_split": "拆开",
        "merge_offer": "颜色 {0} 和 {1} 相同（颜色相同，材料相同）。",
        "merge_do": "合并",
        "merge_btn": "合并",
        "merge_btn_t": "把这种颜色放到另一种颜色的耗材上",
        "pv_model": "模型的颜色",
        "pv_mine": "你的颜色",
        "pv_zoom": "放大查看",
        "pv_note": "根据模型缩略图生成的预览：接近实际打印效果，但不完全准确。",
        "pv_note2": "由 Munch-3MF 根据模型的零件绘制的预览：颜色准确，画面经过简化。",
        "pal_custom": "自定义…",
        "mix_btn": "混色",
        "mix_btn_t": "用你的耗材混出这个颜色（层层交替）",
        "mix_title": "“{0}”的混色",
        "mix_target": "模型颜色",
        "mix_want": "想要的颜色",
        "mix_effect": "效果",
        "mix_fils": "混合的耗材",
        "mix_add": "+ 添加耗材",
        "mix_rm": "移除此耗材",
        "mix_ratio": "比例",
        "mix_grad": "从下到上的渐变",
        "mix_grad_s": "渐变",
        "mix_dir": "方向",
        "mix_curve": "曲线：单击添加点，拖动移动，右键删除。",
        "mix_line": "直线",
        "mix_per_part": "每个零件单独渐变",
        "mix_recos": "推荐混色（最接近模型颜色的在前）",
        "mix_same": "材料不同（{0}）：请选择同一种材料的耗材。",
        "mix_note": "颜色来自交替的层：主要在侧面看得到。",
        "mix_purge": "你的打印机只有一个喷嘴：每次换耗材都要冲刷，而混色每层都会换。",
        "mix_ok": "混色",
        "mix_of": "{0} 混色",
        "mix_edit": "修改",
        "mix_undo": "撤销",
        "mix_prof": "耗材 {0} 的配置",
        "mix_used": "用于混色 {0}",
        "mix_bad": "需要重新混色：其中一个耗材变了。",
        "err_mix": "耗材 {0}，混色：{1}",
        "remove_color": "移除此颜色",
        "max_colors": "最多 {0} 个耗材",
        "color_reset_prof": "恢复为预设的颜色",
        "warn_material": "模型需要 {0}，此预设是 {1}",
        "mixed": "混合颜色",
        "same_n": "{0} 个相同的耗材",
        "pads_one": "Orca 每个打印头至少保留一个槽位：槽位 {0} 未被模型使用，颜色和预设由你决定。",
        "pads_many": "Orca 每个打印头至少保留一个槽位：槽位 {0} 和 {1} 未被模型使用，颜色和预设由你决定。",
        "to_know": "须知",
        "convert": "转换",
        "convert_n": "转换为 {0} 个文件",
        "created_1": "文件将创建{0}。模型的每种颜色对应一个耗材，使用所选的预设。",
        "created_n": "文件将创建{0}。模型的每种颜色对应一个耗材，使用所选的预设。",
        "converting": "正在转换…",
        "copy_path": "复制路径",
        "copied": "已复制 ✓",
        "open_hint": "在 Orca 中：<b>文件 › 打开项目</b>（Ctrl+O），粘贴路径并确认。你的设置和颜色都已包含在内"
                     "。",
        "not_3mf": "这不是 3MF 文件：{0}",
        "too_big": "文件太大，无法在这里读取（{0}）：请放到下载文件夹，或粘贴它的路径。",
        "reading": "正在读取 {0}（{1}/{2}）…",
        "err_upload": "文件没有完整到达：请重新拖放。",
        "grp_slots": "你的设置中",
        "grp_user": "你的预设",
        "grp_other": "用于其他打印机",
        "pick_color": "更改此耗材的颜色",
        "color_changed": "颜色已更改",
        "color_reset": "恢复为模型的颜色",
        "out_title": "转换后的文件：",
        "out_beside": "放在原 3MF 旁边",
        "out_downloads": "放在下载文件夹",
        "out_folder": "放在这个文件夹",
        "out_ph": "文件夹路径（右键单击文件夹 › 复制为路径）",
        "out_ok": "确定",
        "support": "喜欢这个插件？请 Dragg 喝杯咖啡 ☕",
        "copy_link": "复制链接",
        "home_sub": "把文件拖到 U1 上，或从下载文件夹中选择。",
        "say_idle": "我饿了。",
        "say_idle2": "把 3MF 拖给我，或点击选择一个。",
        "busy2": "给我几秒钟尝尝每一样。",
        "say_done": "太好吃了！",
        "say_done2": "还有 3MF 吗？拖给我吧。",
        "mini2": "这是我在模型里发现的。",
        "recent_sub": "最新的在前。",
        "edit": "更改",
        "settings": "设置",
        "rig_used": "它们会用于每个转换后的项目。",
        "rig_sub": "每个打印头一列：它的耗材和喷嘴。",
        "filament_n": "耗材 {0}",
        "filament_more": "耗材 {0} 到 {1}",
        "via_ace": "通过 multiACE",
        "k_printer": "打印机",
        "k_process": "工艺",
        "h_plates": "打印板",
        "h_before": "转换之前",
        "h_map": "颜色和耗材",
        "map_sub": "模型的每种颜色都会变成一个耗材并保留其颜色，不论用哪个预设。一个预设可以用于多种颜色。点击"
                   "色块可更改颜色。",
        "map_busy": "U1 正在读取打印板、颜色和涂色。",
        "th_plates": "打印板",
        "need_ace": "{0} 个耗材对应 4 个打印头：超过 4 个时，你的 U1 需要 multiACE。",
        "need_ace2": "没有 multiACE？勾选“每个打印板一个文件”：每个文件只包含其打印板的颜色。",
        "all_good": "没有特别之处：一切就绪，可以转换。",
        "one_per_hint": "{0} 个文件，每个打印板一个",
        "res_title": "你的项目已就绪",
        "res_title_n": "你的 {0} 个项目已就绪",
        "res_sub": "你的设置和颜色都在里面。",
        "h_open": "在 Orca 中打开：3 步",
        "open_sub": "Orca 不允许插件自行打开项目。",
        "step_copy": "复制项目路径",
        "step_open": "在 Orca 中：文件 › 打开项目",
        "step_paste": "粘贴路径并确认",
        "key_enter": "回车",
        "orig_kept": "你的原始文件不会被修改。",
        "back": "返回颜色",
        "again": "转换另一个 3MF",
        "cancel": "取消",
        "dlg_sub": "这些设置会用于每个转换后的项目：打印机、喷嘴、工艺、打印板和耗材。每台打印机一套。",
        "saved_desc": "在你替换之前保持不变。",
        "current_desc": "Orca 当前显示的设置：会随 Orca 变化。",
        "out_h": "转换后的文件",
        "dlg_foot": "你的选择会保留到下次。",
        "close": "关闭",
        "pn_rest2": "把 3MF 拖给我，或在 Orca 中打开它：我会告诉你它是否需要转换。",
        "pn_rest2b": "把 3MF 拖给我：我会为你的 {0} 准备好。",
        "pn_zone": "把 3MF 拖到这里",
        "pn_drag": "放下吧！",
        "pn_drag2": "我直接在这里接住，不用去标签页。",
        "pn_zone_drag": "松开你的 3MF",
        "pn_offer": "好吃！",
        "pn_offer2": "这个 3MF 没有为你的 {0} 设置。",
        "pn_eat": "吃掉它",
        "pn_later": "以后再说",
        "pn_offer_hint": "转换前可以更改预设和添加颜色。",
        "pn_chew": "正在咀嚼…",
        "pn_an_hint": "点击圆点可更改颜色。所有内容也可以在 Munch-3MF 标签页中设置。",
        "pn_pads_edit": "为这些槽位选择耗材",
        "pn_pads": "空槽位",
        "pn_keep_1": "你的料卷",
        "pn_keep_n": "你的料卷",
        "pn_conv": "正在制作你的项目…",
        "pn_done": "好了！",
        "pn_done_hint": "然后 {0}（Ctrl+O），粘贴路径并确认。",
        "pn_menu": "文件 › 打开项目",
        "pn_err": "呸！",
        "pn_ok": "确定",
        "pn_h": "当 Orca 打开一个没有为你的打印机设置的 3MF 时",
        "pn_mode_panel": "U1 出现在打印板旁边（准备和预览）",
        "pn_mode_notif": "仅显示通知",
        "pn_mode_off": "什么都不做",
        "pn_show": "把 U1 放到准备页",
        "pn_shown": "她在准备和预览页等着。",
        "pn_mode_label": "当 3MF 没有设置好时：",
        "pn_opt_panel": "我出现在这里",
        "pn_opt_notif": "一条通知",
        "pn_opt_off": "什么都不做",
        "pn_bye": "好的，我躲起来了。",
        "pn_bye2": "想让我回来：Munch-3MF 标签页，设置。",
        "when_saved": "保存于 {2:04d}-{1:02d}-{0:02d} {3:02d}:{4:02d}",
        "cap_saved": "你的 {0} 的设置已保存。",
        "cap_current": "当前设置已保存，用于转换。",
        "out_saved": "文件夹已保存。",
        "err_out_dir": "找不到文件夹：{0}",
        "dest_in": "在“{0}”文件夹中",
        "downloads": "下载",
        "out_plate1": "{0} - {2} - 打印板 {1}.3mf",
        "out_plateN": "{0} - {2} - 打印板 {1}.3mf",
        "unknown_app": "未知软件",
        "another_slicer": "其他切片软件",
        "unknown": "未知",
        "unnamed": "未命名",
        "mix": "混合 {0}+{1}",
        "p_analysing": "正在分析 {0}…",
        "p_converting": "正在转换…",
        "p_file": "第 {0} 个文件，共 {1} 个…",
        "w_cfg_unreadable": "原项目的设置无法读取：已忽略。",
        "w_obj_unreadable": "对象设置无法读取：已忽略对象颜色。",
        "w_mixed_orca": "项目使用了混合颜色（Orca 混合耗材）：每种都会变成一个纯色，使用自己的耗材。",
        "w_mixed_fs": "项目使用了混合颜色（Snapmaker Orca Full Spectrum）：每种都会变成一个纯色，使用自己的耗"
                      "材。",
        "w_paint": "部分涂色无法读取：保持原样。",
        "w_paint_max": "超过 {0} 种颜色：Orca 只能用前 {0} 个耗材涂色。",
        "w_plate": "打印板 {0}“{1}”：{2}。",
        "w_too_big": "对你的热床来说太大（{0:.0f} x {1:.0f} mm）",
        "w_material": "耗材 {0}（{1}）：模型需要 {2}，所选预设“{3}”是 {4}。如有需要，请在 Orca 中更改。",
        "err_not_3mf": "这个文件不是 3MF（压缩包无法读取）",
        "err_no_model": "这个 3MF 不包含 3D 模型",
        "err_ref_unreadable": "参考项目无法读取（{0}）",
        "err_ref_not_orca": "参考项目必须来自 OrcaSlicer（发现：{0}）",
        "err_sliced": "这是已经切片的文件（.gcode.3mf）：它不包含模型。请下载原始 3MF 项目。",
        "err_no_part": "这个 3MF 中没有零件",
        "err_profile": "未知预设 {0}：请重新分析文件",
        "err_no_slot": "耗材 {0} 没有槽位：请重新分析文件",
        "err_too_many_extra": "额外颜色太多：每个文件最多 {0} 个耗材",
        "err_gone": "已没有打开的 3MF：请在 Orca 中重新打开，或拖给我",
        "err_panel": "这个 OrcaSlicer 无法显示面板（需要 2.5.1 或更高版本）",
        "err_plates_missing": "打印板 {0} 未包含在计划中",
        "err_not_found": "找不到文件：{0}",
        "err_lost": "分析结果丢失：请重新分析文件",
        "err_nothing": "没有可写入的内容：请重新运行转换",
        "err_denied": "Orca 拒绝访问：{0}",
        "err_generic": "错误：{0}",
        "err_in_file": "{0}：{1}",
        "err_analyse": "无法分析 {0}：{1}",
        "err_convert": "转换失败：{0}",
        "err_storage": "插件存储文件夹不可用",
        "n_foreign": "“{0}”来自 {1}{2}：颜色和设置没有为你的 {3} 设置。",
        "n_link": "在 Munch-3MF 标签页中准备转换",
        "n_ready": "“{0}”的转换已就绪：请打开 Munch-3MF 标签页。",
        "n_error": "Munch-3MF：{0}",
        "col_black": "黑色",
        "col_white": "白色",
        "col_lightgrey": "浅灰色",
        "col_grey": "灰色",
        "col_darkgrey": "深灰色",
        "col_brown": "棕色",
        "col_beige": "米色",
        "col_red": "红色",
        "col_orange": "橙色",
        "col_yellow": "黄色",
        "col_green": "绿色",
        "col_turquoise": "青绿色",
        "col_blue": "蓝色",
        "col_purple": "紫色",
        "col_pink": "粉色",
        "col_lightpink": "浅粉色",
        "grp_system": "系统预设",
        "w_system": "你的预设中没有 {0}：我建议用“{1}”，这是 Orca 为你的打印机提供的预设。打印前请检查。",
        "w_no_profile": "你的打印机没有 {0} 预设，你的预设和 Orca 中都没有：请选一个相近的，并检查温度。",
        "err_system_gone": "找不到 Orca 预设“{0}”：请重新分析文件",
        "mem_used": "你上次的选择",
        "mem_text": "当你更改某种颜色的预设时，下次遇到相同颜色和材料会再次选用它。",
        "mem_count": "已记住的颜色：{0}。",
        "mem_forget": "忘记我的预设选择",
        "mem_forgot": "已忘记。",
        "sup_keep": "保留作者的支撑",
        "sup_hint": "否则使用你设置中的支撑。",
        "sup_tree": "树状支撑",
        "sup_normal": "普通支撑",
        "sup_objects": "部分对象有支撑",
        "sup_fil": "{0} {1} 支撑",
        "sup_iface": "{0} {1} 支撑面",
        "err_prusa_sla": "用于树脂（SLA）打印机的 PrusaSlicer 项目：没有可为耗材打印机转换的内容",
        "w_prusa_keys": "未迁移的 PrusaSlicer 对象设置：{0}。",
        "need_tpl": "我需要你的设置：在 Orca 中选择你的打印机和预设，然后点击“保存 Orca 当前设置”。",
        "err_not_fff": "打开的项目没有耗材（FFF）打印机",
        "badge_ok0": "已为 Orca 设置好",
        "pn_rest2c": "把 3MF 拖给我：我会为你的打印机准备好。",
        "pn_offer2g": "这个 3MF 没有为你的打印机设置。",
        "n_foreign0": "“{0}”来自 {1}{2}：颜色和设置没有为你的打印机设置。",
        "pads_box_one": "槽位 {0} 是你料盒中模型不用的位置：它的料卷保持装载，颜色和预设由你决定。",
        "pads_box_many": "槽位 {0} 和 {1} 是你料盒中模型不用的位置：它们的料卷保持装载，颜色和预设由你决定。",
        "need_heads": "{0} 个耗材对应 {1} 个打印头：你的 {2} 一次只能装 {1} 个。",
        "need_box": "{0} 种颜色对应 {1} 个槽位：你的 {2} 需要装更多料卷（再加一个料盒）。",
        "need_one": "单个料卷却有 {0} 种颜色：勾选“全部用一种颜色”，或在打印过程中换料。",
        "need_split": "勾选“每个打印板一个文件”：每个文件只包含其打印板的颜色。",
        "one_color": "全部用一种颜色",
        "one_color_hint": "你的打印机只有一个料卷：所有零件和涂色都使用你的耗材。",
        "all_colors": "所有颜色（{0}）",
        "all_colors_sub": "用你的料卷",
        "nozzle_card": "喷嘴",
        "nozzle_left": "左喷嘴",
        "nozzle_right": "右喷嘴",
        "nozzle_n": "喷嘴 {0}",
        "nozzles_more": "喷嘴 {0} 到 {1}",
        "heads_more": "打印头 {0} 到 {1}",
        "via_more": "超出打印头数量",
        "kind_tools": "{0} 个打印头",
        "kind_box": "1 个喷嘴，{0} 个耗材",
        "kind_multi": "{0} 个喷嘴，{1} 个耗材",
        "kind_single": "1 个喷嘴，1 个耗材",
        "n_filament1": "1 个耗材",
        "rig_sub_box": "你的耗材，按设置中的顺序（即料盒的顺序），以及它们进入的喷嘴。",
        "rig_sub_multi": "你的耗材，按设置中的顺序，以及你的 {0} 个喷嘴。",
        "pick_printer": "用于",
        "forget_printer": "移除",
        "forget_printer_tt": "忘记这台打印机已保存的设置",
        "printers_hint": "另一台打印机？在 Orca 中选择它和你的预设，然后保存它的设置：你可以在这里和标签页中切"
                         "换。",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "修改",
        "edit_tt": "在这里修改这些设置，无需回到 Orca",
        "edit_hint": "你在这里的修改用于转换，不会改动 Orca 本身。",
        "edit_loading": "正在读取你在 Orca 中的预设…",
        "edit_save": "保存",
        "edit_color": "料卷颜色",
        "edit_bed": "打印板",
        "cap_edited": "你的 {0} 的设置已修改。",
        "when_edited": "修改于 {2:04d}-{1:02d}-{0:02d} {3:02d}:{4:02d}",
        "err_edit_stale": "你的设置在此期间已更改：请再次点击“修改”",
        "err_edit_gone": "预设“{0}”已不在 Orca 中",
    },
    "zh_TW": {
        "lang_name": "繁體中文",
        "lang_auto": "自動（Orca 的語言）",
        "lang_title": "分頁語言",
        "sub": "任何 3MF → 你的印表機",
        "lead": "MakerWorld / Bambu Studio、Printables / PrusaSlicer、Snapmaker Orca 以及其他 Orca 分支：完整"
                "保留模型的顏色（每種顏色一個線材）、塗色和列印板，並使用<b>你的</b>設定。",
        "h_analysis": "分析",
        "h_result": "檔案已就緒",
        "h_tpl": "用於轉換的設定",
        "h_src": "要吃的 3MF",
        "capture": "儲存 Orca 目前的設定",
        "recent_title": "下載資料夾裡最新的 3MF",
        "refresh": "重新整理",
        "searching": "搜尋中…",
        "path_ph": "或貼上 3MF 的路徑（在檔案上按右鍵 › 複製為路徑）",
        "analyse": "分析",
        "browse": "瀏覽…",
        "drop_hint": "把 3MF 拖到 U1 上：它餓了。",
        "drop": "好吃！放下吧…",
        "u1_click": "或點一下它來選擇檔案",
        "u1_title": "把 3MF 拖到這裡，或點一下來選擇",
        "u1_chomp": "喀滋！",
        "u1_chew": "咀嚼中…",
        "u1_burp": "嗝！{0}",
        "u1_spit": "呸！這不是 3MF。",
        "u1_sick": "呸！這個吞不下去。",
        "tpl_saved": "已儲存的設定",
        "tpl_current": "Orca 目前的設定",
        "badge_foreign": "來自已開啟的專案",
        "tpl_hint": "在 Orca 中選擇你的印表機和常用設定（噴嘴、列印參數、列印板、線材），然後點「儲存」：每次"
                    "轉換都會使用這些設定。",
        "nozzles": "噴嘴",
        "except": "除了",
        "hf": "高流量",
        "std": "標準",
        "bed_tpei": "紋理 PEI 列印板",
        "bed_cool": "低溫列印板",
        "bed_eng": "工程列印板",
        "bed_hot": "高溫列印板",
        "bed_tack": "SuperTack 列印板",
        "bed_tcool": "紋理低溫列印板",
        "badge_unreadable": "無法讀取",
        "badge_sliced": "已切片",
        "badge_todo": "待轉換",
        "badge_ok": "已適用你的 {0}",
        "color1": "種顏色",
        "colorN": "種顏色",
        "color2": "種顏色",
        "mb": "MB",
        "kb": "KB",
        "ago_now": "剛剛",
        "ago_min": "{0} 分鐘前",
        "ago_h": "{0} 小時前",
        "ago_d": "{0} 天前",
        "opened_in_orca": "已在 Orca 中開啟",
        "no_3mf": "{0} 中沒有 3MF。",
        "analysing": "分析中…",
        "by": "作者",
        "nozzle": "噴嘴",
        "bed": "熱床",
        "plate1": "個列印板",
        "plateN": "個列印板",
        "plate2": "個列印板",
        "one_per_plate": "每個列印板一個檔案",
        "file_n": "檔案 {0}： ",
        "n_filaments": "{0} 個線材",
        "th_color": "模型顏色",
        "th_profile": "線材預設",
        "pad_name": "空槽位",
        "pad_sub": "沒有模型顏色",
        "extra_name": "額外顏色",
        "extra_sub": "模型未使用",
        "extras_note": "額外顏色不會用在任何零件上：它們會出現在專案中，可在 Orca 中用來塗色或替零件換色。",
        "add_color": "+ 新增顏色",
        "grp_merge": "合併到",
        "merge_split": "拆開",
        "merge_offer": "顏色 {0} 和 {1} 相同（顏色相同，材料相同）。",
        "merge_do": "合併",
        "merge_btn": "合併",
        "merge_btn_t": "把這個顏色放到另一個顏色的線材上",
        "pv_model": "模型的顏色",
        "pv_mine": "你的顏色",
        "pv_zoom": "放大檢視",
        "pv_note": "根據模型縮圖產生的預覽：接近實際列印效果，但不完全準確。",
        "pv_note2": "由 Munch-3MF 根據模型的零件繪製的預覽：顏色準確，畫面經過簡化。",
        "pal_custom": "自訂…",
        "mix_btn": "混色",
        "mix_btn_t": "用你的線材混出這個顏色（層層交替）",
        "mix_title": "「{0}」的混色",
        "mix_target": "模型顏色",
        "mix_want": "想要的顏色",
        "mix_effect": "效果",
        "mix_fils": "混合的線材",
        "mix_add": "+ 新增線材",
        "mix_rm": "移除此線材",
        "mix_ratio": "比例",
        "mix_grad": "由下而上的漸層",
        "mix_grad_s": "漸層",
        "mix_dir": "方向",
        "mix_curve": "曲線：點一下新增點，拖曳移動，按右鍵刪除。",
        "mix_line": "直線",
        "mix_per_part": "每個零件各自漸層",
        "mix_recos": "建議的混色（最接近模型顏色的在前）",
        "mix_same": "材料不同（{0}）：請選擇同一種材料的線材。",
        "mix_note": "顏色來自交替的層：主要在側面看得到。",
        "mix_purge": "你的印表機只有一個噴嘴：每次換線材都要清洗，而混色每層都會換。",
        "mix_ok": "混色",
        "mix_of": "{0} 混色",
        "mix_edit": "修改",
        "mix_undo": "復原",
        "mix_prof": "線材 {0} 的設定檔",
        "mix_used": "用於混色 {0}",
        "mix_bad": "需要重新混色：其中一個線材變了。",
        "err_mix": "線材 {0}，混色：{1}",
        "remove_color": "移除這個顏色",
        "max_colors": "最多 {0} 個線材",
        "color_reset_prof": "恢復為預設的顏色",
        "warn_material": "模型需要 {0}，這個預設是 {1}",
        "mixed": "混合顏色",
        "same_n": "{0} 個相同的線材",
        "pads_one": "Orca 每個列印頭至少保留一個槽位：槽位 {0} 沒有被模型使用，顏色和預設由你決定。",
        "pads_many": "Orca 每個列印頭至少保留一個槽位：槽位 {0} 和 {1} 沒有被模型使用，顏色和預設由你決定。",
        "to_know": "須知",
        "convert": "轉換",
        "convert_n": "轉換成 {0} 個檔案",
        "created_1": "檔案會建立{0}。模型的每種顏色對應一個線材，使用所選的預設。",
        "created_n": "檔案會建立{0}。模型的每種顏色對應一個線材，使用所選的預設。",
        "converting": "轉換中…",
        "copy_path": "複製路徑",
        "copied": "已複製 ✓",
        "open_hint": "在 Orca 中：<b>檔案 › 開啟專案</b>（Ctrl+O），貼上路徑並確認。你的設定和顏色都已經在裡面"
                     "了。",
        "not_3mf": "這不是 3MF 檔案：{0}",
        "too_big": "檔案太大，無法在這裡讀取（{0}）：請放到下載資料夾，或貼上它的路徑。",
        "reading": "正在讀取 {0}（{1}/{2}）…",
        "err_upload": "檔案沒有完整送達：請重新拖放。",
        "grp_slots": "你的設定中",
        "grp_user": "你的預設",
        "grp_other": "用於其他印表機",
        "pick_color": "變更這個線材的顏色",
        "color_changed": "顏色已變更",
        "color_reset": "恢復為模型的顏色",
        "out_title": "轉換後的檔案：",
        "out_beside": "放在原 3MF 旁邊",
        "out_downloads": "放在下載資料夾",
        "out_folder": "放在這個資料夾",
        "out_ph": "資料夾路徑（在資料夾上按右鍵 › 複製為路徑）",
        "out_ok": "確定",
        "support": "喜歡這個外掛？請 Dragg 喝杯咖啡 ☕",
        "copy_link": "複製連結",
        "home_sub": "把檔案拖到 U1 上，或從下載資料夾中選一個。",
        "say_idle": "我餓了。",
        "say_idle2": "把 3MF 拖給我，或點一下來選一個。",
        "busy2": "給我幾秒鐘嚐嚐每一樣。",
        "say_done": "太好吃了！",
        "say_done2": "還有 3MF 嗎？拖給我吧。",
        "mini2": "這是我在模型裡發現的。",
        "recent_sub": "最新的在前面。",
        "edit": "變更",
        "settings": "設定",
        "rig_used": "它們會用在每個轉換後的專案中。",
        "rig_sub": "每個列印頭一欄：它的線材和噴嘴。",
        "filament_n": "線材 {0}",
        "filament_more": "線材 {0} 到 {1}",
        "via_ace": "透過 multiACE",
        "k_printer": "印表機",
        "k_process": "列印參數",
        "h_plates": "列印板",
        "h_before": "轉換之前",
        "h_map": "顏色和線材",
        "map_sub": "模型的每種顏色都會變成一個線材並保留它的顏色，不論使用哪個預設。一個預設可以用於多種顏色。"
                   "點一下色塊可變更顏色。",
        "map_busy": "U1 正在讀取列印板、顏色和塗色。",
        "th_plates": "列印板",
        "need_ace": "{0} 個線材對應 4 個列印頭：超過 4 個時，你的 U1 需要 multiACE。",
        "need_ace2": "沒有 multiACE？勾選「每個列印板一個檔案」：每個檔案只包含它的列印板上的顏色。",
        "all_good": "沒有特別的地方：一切就緒，可以轉換。",
        "one_per_hint": "{0} 個檔案，每個列印板一個",
        "res_title": "你的專案已就緒",
        "res_title_n": "你的 {0} 個專案已就緒",
        "res_sub": "你的設定和顏色都在裡面。",
        "h_open": "在 Orca 中開啟：3 個步驟",
        "open_sub": "Orca 不允許外掛自行開啟專案。",
        "step_copy": "複製專案的路徑",
        "step_open": "在 Orca 中：檔案 › 開啟專案",
        "step_paste": "貼上路徑並確認",
        "key_enter": "Enter",
        "orig_kept": "你的原始檔案不會被修改。",
        "back": "回到顏色",
        "again": "轉換另一個 3MF",
        "cancel": "取消",
        "dlg_sub": "這些設定會用在每個轉換後的專案中：印表機、噴嘴、列印參數、列印板和線材。每台印表機一組。",
        "saved_desc": "在你替換之前都不會改變。",
        "current_desc": "Orca 目前顯示的設定：會隨 Orca 改變。",
        "out_h": "轉換後的檔案",
        "dlg_foot": "你的選擇會保留到下次。",
        "close": "關閉",
        "pn_rest2": "把 3MF 拖給我，或在 Orca 中開啟它：我會告訴你它是否需要轉換。",
        "pn_rest2b": "把 3MF 拖給我：我會替你的 {0} 準備好。",
        "pn_zone": "把 3MF 拖到這裡",
        "pn_drag": "放下吧！",
        "pn_drag2": "我直接在這裡接住，不用去分頁。",
        "pn_zone_drag": "放開你的 3MF",
        "pn_offer": "好吃！",
        "pn_offer2": "這個 3MF 沒有為你的 {0} 設定。",
        "pn_eat": "吃掉它",
        "pn_later": "先不要",
        "pn_offer_hint": "轉換前可以變更預設和新增顏色。",
        "pn_chew": "咀嚼中…",
        "pn_an_hint": "點一下圓點可變更顏色。所有內容也可以在 Munch-3MF 分頁中設定。",
        "pn_pads_edit": "為這些槽位選擇線材",
        "pn_pads": "空槽位",
        "pn_keep_1": "你的料捲",
        "pn_keep_n": "你的料捲",
        "pn_conv": "正在製作你的專案…",
        "pn_done": "好了！",
        "pn_done_hint": "接著 {0}（Ctrl+O），貼上路徑並確認。",
        "pn_menu": "檔案 › 開啟專案",
        "pn_err": "呸！",
        "pn_ok": "確定",
        "pn_h": "當 Orca 開啟一個沒有為你的印表機設定的 3MF 時",
        "pn_mode_panel": "U1 出現在列印板旁邊（準備與預覽）",
        "pn_mode_notif": "只顯示通知",
        "pn_mode_off": "什麼都不做",
        "pn_show": "把 U1 放到準備頁面",
        "pn_shown": "她在準備與預覽頁面等著。",
        "pn_mode_label": "當 3MF 沒有設定好時：",
        "pn_opt_panel": "我出現在這裡",
        "pn_opt_notif": "一則通知",
        "pn_opt_off": "什麼都不做",
        "pn_bye": "好的，我躲起來了。",
        "pn_bye2": "想讓我回來：Munch-3MF 分頁，設定。",
        "when_saved": "儲存於 {2:04d}-{1:02d}-{0:02d} {3:02d}:{4:02d}",
        "cap_saved": "你的 {0} 的設定已儲存。",
        "cap_current": "目前的設定已儲存，用於轉換。",
        "out_saved": "資料夾已儲存。",
        "err_out_dir": "找不到資料夾：{0}",
        "dest_in": "在「{0}」資料夾中",
        "downloads": "下載",
        "out_plate1": "{0} - {2} - 列印板 {1}.3mf",
        "out_plateN": "{0} - {2} - 列印板 {1}.3mf",
        "unknown_app": "未知軟體",
        "another_slicer": "其他切片軟體",
        "unknown": "未知",
        "unnamed": "未命名",
        "mix": "混合 {0}+{1}",
        "p_analysing": "正在分析 {0}…",
        "p_converting": "轉換中…",
        "p_file": "第 {0} 個檔案，共 {1} 個…",
        "w_cfg_unreadable": "原專案的設定無法讀取：已忽略。",
        "w_obj_unreadable": "物件設定無法讀取：已忽略物件顏色。",
        "w_mixed_orca": "專案使用了混合顏色（Orca 混合線材）：每一種都會變成純色，並使用自己的線材。",
        "w_mixed_fs": "專案使用了混合顏色（Snapmaker Orca Full Spectrum）：每一種都會變成純色，並使用自己的線"
                      "材。",
        "w_paint": "部分塗色無法讀取：保持原樣。",
        "w_paint_max": "超過 {0} 種顏色：Orca 只能用前 {0} 個線材塗色。",
        "w_plate": "列印板 {0}「{1}」：{2}。",
        "w_too_big": "對你的熱床來說太大（{0:.0f} x {1:.0f} mm）",
        "w_material": "線材 {0}（{1}）：模型需要 {2}，所選的預設「{3}」是 {4}。如有需要，請在 Orca 中變更。",
        "err_not_3mf": "這個檔案不是 3MF（壓縮檔無法讀取）",
        "err_no_model": "這個 3MF 不包含 3D 模型",
        "err_ref_unreadable": "參考專案無法讀取（{0}）",
        "err_ref_not_orca": "參考專案必須來自 OrcaSlicer（找到：{0}）",
        "err_sliced": "這是已經切片的檔案（.gcode.3mf）：它不包含模型。請下載原始的 3MF 專案。",
        "err_no_part": "這個 3MF 中沒有零件",
        "err_profile": "未知的預設 {0}：請重新分析檔案",
        "err_no_slot": "線材 {0} 沒有槽位：請重新分析檔案",
        "err_too_many_extra": "額外顏色太多：每個檔案最多 {0} 個線材",
        "err_gone": "已經沒有開啟的 3MF：請在 Orca 中重新開啟，或拖給我",
        "err_panel": "這個 OrcaSlicer 無法顯示面板（需要 2.5.1 或更新的版本）",
        "err_plates_missing": "列印板 {0} 沒有包含在計畫中",
        "err_not_found": "找不到檔案：{0}",
        "err_lost": "分析結果遺失：請重新分析檔案",
        "err_nothing": "沒有可寫入的內容：請重新執行轉換",
        "err_denied": "Orca 拒絕存取：{0}",
        "err_generic": "錯誤：{0}",
        "err_in_file": "{0}：{1}",
        "err_analyse": "無法分析 {0}：{1}",
        "err_convert": "轉換失敗：{0}",
        "err_storage": "外掛的儲存資料夾無法使用",
        "n_foreign": "「{0}」來自 {1}{2}：顏色和設定沒有為你的 {3} 設定。",
        "n_link": "在 Munch-3MF 分頁中準備轉換",
        "n_ready": "「{0}」的轉換已就緒：請開啟 Munch-3MF 分頁。",
        "n_error": "Munch-3MF：{0}",
        "col_black": "黑色",
        "col_white": "白色",
        "col_lightgrey": "淺灰色",
        "col_grey": "灰色",
        "col_darkgrey": "深灰色",
        "col_brown": "棕色",
        "col_beige": "米色",
        "col_red": "紅色",
        "col_orange": "橘色",
        "col_yellow": "黃色",
        "col_green": "綠色",
        "col_turquoise": "青綠色",
        "col_blue": "藍色",
        "col_purple": "紫色",
        "col_pink": "粉紅色",
        "col_lightpink": "淺粉紅色",
        "grp_system": "系統預設",
        "w_system": "你的預設中沒有 {0}：我建議使用「{1}」，這是 Orca 為你的印表機提供的預設。列印前請檢查。",
        "w_no_profile": "你的印表機沒有 {0} 預設，你的預設和 Orca 中都沒有：請選一個相近的，並檢查溫度。",
        "err_system_gone": "找不到 Orca 預設「{0}」：請重新分析檔案",
        "mem_used": "你上次的選擇",
        "mem_text": "當你變更某種顏色的預設時，下次遇到相同的顏色和材料時會再次選用它。",
        "mem_count": "已記住的顏色：{0}。",
        "mem_forget": "忘記我的預設選擇",
        "mem_forgot": "已忘記。",
        "sup_keep": "保留作者的支撐",
        "sup_hint": "否則使用你設定中的支撐。",
        "sup_tree": "樹狀支撐",
        "sup_normal": "一般支撐",
        "sup_objects": "部分物件有支撐",
        "sup_fil": "{0} {1} 支撐",
        "sup_iface": "{0} {1} 支撐面",
        "err_prusa_sla": "用於樹脂（SLA）印表機的 PrusaSlicer 專案：沒有可為線材印表機轉換的內容",
        "w_prusa_keys": "沒有轉移的 PrusaSlicer 物件設定：{0}。",
        "need_tpl": "我需要你的設定：在 Orca 中選擇你的印表機和預設，然後點「儲存 Orca 目前的設定」。",
        "err_not_fff": "開啟的專案沒有線材（FFF）印表機",
        "badge_ok0": "已為 Orca 設定好",
        "pn_rest2c": "把 3MF 拖給我：我會替你的印表機準備好。",
        "pn_offer2g": "這個 3MF 沒有為你的印表機設定。",
        "n_foreign0": "「{0}」來自 {1}{2}：顏色和設定沒有為你的印表機設定。",
        "pads_box_one": "槽位 {0} 是你料盒中模型不使用的位置：它的料捲保持裝載，顏色和預設由你決定。",
        "pads_box_many": "槽位 {0} 和 {1} 是你料盒中模型不使用的位置：它們的料捲保持裝載，顏色和預設由你決定。",
        "need_heads": "{0} 個線材對應 {1} 個列印頭：你的 {2} 一次只能裝 {1} 個。",
        "need_box": "{0} 種顏色對應 {1} 個槽位：你的 {2} 需要裝更多料捲（再加一個料盒）。",
        "need_one": "只有一個料捲卻有 {0} 種顏色：勾選「全部用一種顏色」，或在列印中途換料。",
        "need_split": "勾選「每個列印板一個檔案」：每個檔案只包含它的列印板上的顏色。",
        "one_color": "全部用一種顏色",
        "one_color_hint": "你的印表機只有一個料捲：所有零件和塗色都使用你的線材。",
        "all_colors": "所有顏色（{0}）",
        "all_colors_sub": "用你的料捲",
        "nozzle_card": "噴嘴",
        "nozzle_left": "左噴嘴",
        "nozzle_right": "右噴嘴",
        "nozzle_n": "噴嘴 {0}",
        "nozzles_more": "噴嘴 {0} 到 {1}",
        "heads_more": "列印頭 {0} 到 {1}",
        "via_more": "超出列印頭數量",
        "kind_tools": "{0} 個列印頭",
        "kind_box": "1 個噴嘴，{0} 個線材",
        "kind_multi": "{0} 個噴嘴，{1} 個線材",
        "kind_single": "1 個噴嘴，1 個線材",
        "n_filament1": "1 個線材",
        "rig_sub_box": "你的線材，依設定中的順序（也就是料盒的順序），以及它們送入的噴嘴。",
        "rig_sub_multi": "你的線材，依設定中的順序，以及你的 {0} 個噴嘴。",
        "pick_printer": "用於",
        "forget_printer": "移除",
        "forget_printer_tt": "忘記這台印表機已儲存的設定",
        "printers_hint": "另一台印表機？在 Orca 中選擇它和你的預設，然後儲存它的設定：你可以在這裡和分頁中切換"
                         "。",
        # 0.11.0 : reglages modifies dans la fenetre
        "edit_btn": "修改",
        "edit_tt": "在這裡修改這些設定，不必回到 Orca",
        "edit_hint": "你在這裡的修改用於轉換，不會改動 Orca 本身。",
        "edit_loading": "正在讀取你在 Orca 中的預設…",
        "edit_save": "儲存",
        "edit_color": "線軸顏色",
        "edit_bed": "列印板",
        "cap_edited": "你的 {0} 的設定已修改。",
        "when_edited": "修改於 {2:04d}-{1:02d}-{0:02d} {3:02d}:{4:02d}",
        "err_edit_stale": "你的設定在這段期間已變更：請再點一次「修改」",
        "err_edit_gone": "預設「{0}」已不在 Orca 中",
    },
}
DEFAULT_LANG = "en"
# noms de langue de Windows (« French_France », « Chinese (Simplified)_China »...)
_LANG_WORDS = {"french": "fr", "english": "en", "german": "de", "deutsch": "de", "spanish": "es",
               "italian": "it", "italiano": "it", "catalan": "ca", "czech": "cs", "basque": "eu",
               "hungarian": "hu", "japanese": "ja", "korean": "ko", "lithuanian": "lt", "dutch": "nl",
               "polish": "pl", "portuguese": "pt", "russian": "ru", "swedish": "sv", "thai": "th",
               "turkish": "tr", "ukrainian": "uk", "vietnamese": "vi", "chinese": "zh"}
_LANG = DEFAULT_LANG                              # langue courante (voir set_language)


class Msg(str):
    """Texte traduit qui garde sa cle et ses valeurs : relocalize() le refait si la langue change."""

    def __new__(cls, key, *args):
        self = str.__new__(cls, _render(key, args))
        self.key = key
        self.args = args
        return self

    def again(self):
        return Msg(self.key, *[a.again() if isinstance(a, Msg) else a for a in self.args])


def _render(key, args):
    text = (TEXTS.get(_LANG) or {}).get(key)
    if text is None:
        text = TEXTS[DEFAULT_LANG].get(key, key)
    if not args:
        return text
    try:
        return text.format(*args)
    except (IndexError, KeyError, ValueError):
        return text + " " + " ".join(str(a) for a in args)


def tr(key, *args):
    """Texte de TEXTS dans la langue courante, {0}, {1}... remplaces par args."""
    return Msg(key, *args)


def relocalize(obj):
    """Copie de obj (dict, liste...) ou chaque texte traduit est refait dans la langue courante."""
    if isinstance(obj, Msg):
        return str(obj.again())
    if isinstance(obj, dict):
        return {k: relocalize(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [relocalize(v) for v in obj]
    return obj


def set_language(code):
    global _LANG
    _LANG = code if code in TEXTS else DEFAULT_LANG


def current_language():
    return _LANG


def lang_of(code):
    """« fr_FR », « fr-CA », « French_France », « zh-Hant-TW », « Chinese (Traditional)_Taiwan »...
    -> langue connue ("fr", "pt", "zh_CN"...), sinon l'anglais."""
    c = (code or "").strip().lower().replace("-", "_")
    base = re.split(r"[_.@]", c)[0] if c else ""
    base = _LANG_WORDS.get(re.split(r"[^a-z]", base)[0], base)
    if base == "zh":                                   # chinois : traditionnel (Taiwan, Hong Kong, Macao) ou simplifie
        return "zh_TW" if re.search(r"(^|_)(tw|hk|mo)([^a-z]|$)|hant|tradition|taiwan|hong", c) else "zh_CN"
    return base if base in TEXTS else DEFAULT_LANG


def system_language():
    """Langue du systeme, si Orca ne donne pas la sienne (« fr_FR », « French_France »...)."""
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        v = (os.environ.get(var) or "").split(":")[0].strip()
        if v and v.upper() not in ("C", "POSIX") and not v.upper().startswith("C."):
            return v
    try:
        import locale
        return locale.getlocale()[0] or ""
    except Exception:
        return ""


def orca_language():
    """Langue de l'interface d'Orca (« fr_FR »...), lue sur le fil de l'interface ; "" sinon."""
    try:
        return str(orca.host.app_info().get("language") or "")
    except Exception:
        return ""


def human_size(n):
    """Taille lisible pour les messages (même forme que la page : « 112.3 Mo »)."""
    if n >= 1048576:
        return "%.1f %s" % (n / 1048576.0, tr("mb"))
    return "%d %s" % (max(1, round(n / 1024.0)), tr("kb"))


def message_of(error):
    """Texte d'une erreur, en gardant sa traduction si c'en est une."""
    return error.args[0] if error.args and isinstance(error.args[0], Msg) else str(error)


set_language(lang_of(system_language()))


class ConvertError(Exception):
    """Erreur a montrer telle quelle a l'utilisateur."""


# --------------------------------------------------------------------------- couleurs

def norm_color(value):
    """'#rrggbb', '#RRGGBBAA', 'rrggbb'... -> '#RRGGBB' (None si illisible)."""
    c = (value or "").strip().strip('"').strip()
    if c.startswith("#"):
        c = c[1:]
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if re.fullmatch(r"[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?", c):
        return "#" + c[:6].upper()
    return None


def _rgb(hexc):
    return tuple(int(hexc[i:i + 2], 16) / 255.0 for i in (1, 3, 5))


def _lab(hexc):
    def lin(u):
        return u / 12.92 if u <= 0.04045 else ((u + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(u) for u in _rgb(hexc))
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = (0.2126 * r + 0.7152 * g + 0.0722 * b)
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883

    def f(t):
        return t ** (1.0 / 3.0) if t > 0.008856 else 7.787 * t + 16.0 / 116.0
    fx, fy, fz = f(x), f(y), f(z)
    return (116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz))


def color_distance(a, b):
    """Ecart de couleur (Delta E CIE76) entre deux '#RRGGBB'."""
    if not a or not b:
        return 100.0
    la, lb = _lab(a), _lab(b)
    return math.sqrt(sum((p - q) ** 2 for p, q in zip(la, lb)))


def color_name(hexc):
    """Nom de couleur approximatif, pour les messages."""
    key = _color_key(hexc)
    return tr("col_" + key) if key else "?"


def _color_key(hexc):
    if not hexc:
        return None
    r, g, b = _rgb(hexc)
    mx, mn = max(r, g, b), min(r, g, b)
    v, s = mx, (mx - mn) / mx if mx else 0.0
    if v < 0.2:
        return "black"
    if s < 0.14:
        if v > 0.86:
            return "white"
        return "lightgrey" if v > 0.62 else ("grey" if v > 0.38 else "darkgrey")
    d = mx - mn
    if mx == r:
        h = (60.0 * ((g - b) / d)) % 360.0
    elif mx == g:
        h = 60.0 * ((b - r) / d) + 120.0
    else:
        h = 60.0 * ((r - g) / d) + 240.0
    if 15 <= h < 50 and v < 0.62:
        return "brown"
    if 20 <= h < 55 and s < 0.38 and v > 0.7:
        return "beige"
    for limit, name in ((12, "red"), (40, "orange"), (68, "yellow"), (165, "green"), (195, "turquoise"),
                        (255, "blue"), (290, "purple"), (335, "pink"), (361, "red")):
        if h < limit:
            if name in ("red", "pink") and v > 0.85 and s < 0.45:
                return "lightpink"
            return name
    return None


def base_type(value):
    """Famille de matiere : 'PLA', 'PETG', 'TPU'..."""
    t = (value or "").upper()
    for key in ("PETG", "PCTG", "PLA", "ABS", "ASA", "TPU", "PVA", "HIPS", "PET", "PPA", "PA", "PC", "PP"):
        if key in t:
            return {"PCTG": "PETG", "PPA": "PA"}.get(key, key)
    return t.strip() or "?"


# --------------------------------------------------------------------------- peinture (paint_color)
# Format d'OrcaSlicer (TriangleSelector::serialize / FacetsAnnotation::get_triangle_as_string) :
# une chaine hexadecimale par triangle, lue de droite a gauche, un quartet par noeud de l'arbre de
# decoupe. Quartet = 2 bits de nombre de cotes coupes + 2 bits (etat de la feuille ou cote special).
# Feuille d'etat >= 3 : '11' puis un quartet (etat - 3) ; etat >= 18 : quartet 0b1111 puis (etat - 18).
# L'etat d'une feuille est le numero du filament (0 = filament de la piece).

_HEXV = {c: i for i, c in enumerate("0123456789ABCDEF")}
_HEXV.update({c.lower(): i for c, i in list(_HEXV.items()) if c.isalpha()})
_HEXC = "0123456789ABCDEF"


def _walk_paint(text, on_leaf):
    """Parcourt un arbre de peinture ; on_leaf(etat) -> nouvel etat. Retourne la liste des
    quartets reecrits (ordre du flux), ou None si la chaine est illisible."""
    try:
        nib = [_HEXV[c] for c in reversed(text)]
    except KeyError:
        return None
    n = len(nib)
    if n == 0:
        return None
    out = []
    pos, pending = 0, 1
    while pending:
        if pos >= n:
            return None
        code = nib[pos]
        pos += 1
        pending -= 1
        split = code & 3
        if split:
            if (code >> 2) == 3 and split != 3:
                return None
            pending += split + 1
            out.append(code)
            continue
        hi = code >> 2
        if hi == 3:
            if pos >= n:
                return None
            v = nib[pos]
            pos += 1
            if v == 15:
                if pos >= n:
                    return None
                state = nib[pos] + 18
                pos += 1
            else:
                state = v + 3
        else:
            state = hi
        new = on_leaf(state)
        if new < 3:
            out.append(new << 2)
        elif new <= 17:
            out.extend((12, new - 3))
        else:
            out.extend((12, 15, new - 18))
    if pos != n:
        return None
    return out


def paint_leaf_states(text):
    """Etats (numeros de filament, 0 = non peint) presents dans une chaine paint_color."""
    states = set()

    def leaf(st):
        states.add(st)
        return st
    return states if _walk_paint(text, leaf) is not None else None


def remap_paint(text, mapping):
    """Renumerote les filaments d'une chaine paint_color (mapping {ancien: nouveau})."""
    out = _walk_paint(text, lambda st: mapping.get(st, st) if st else 0)
    if out is None:
        return text
    return "".join(_HEXC[v] for v in reversed(out))


def paint_leaf(state):
    """Chaine paint_color d'un triangle peint tout entier avec le filament state (0 = celui de la piece)."""
    if state < 3:
        return _HEXC[state << 2]
    if state <= 17:
        return _HEXC[state - 3] + "C"
    return _HEXC[state - 18] + "FC"


_RE_PAINT_ATTR = re.compile(r'(\s(?:paint_color|slic3rpe:mmu_segmentation)=")([0-9A-Fa-f]+)(")')


def remap_paint_in_xml(xml_text, mapping):
    """Applique remap_paint a toutes les peintures de couleur d'un fichier .model."""
    if not mapping or all(k == v for k, v in mapping.items()):
        return xml_text
    if "paint_color" not in xml_text and "mmu_segmentation" not in xml_text:
        return xml_text
    cache = {}

    def sub(m):
        s = m.group(2)
        r = cache.get(s)
        if r is None:
            r = cache[s] = remap_paint(s, mapping)
        return m.group(1) + r + m.group(3)
    return _RE_PAINT_ATTR.sub(sub, xml_text)


# --------------------------------------------------------------------------- outils XML / geometrie

_RE_ATTR = re.compile(r'([\w:.-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')')


def tag_attrs(inner):
    return {m.group(1): (m.group(2) if m.group(2) is not None else m.group(3)) for m in _RE_ATTR.finditer(inner)}


def xml_unescape(s):
    return (s or "").replace("&quot;", '"').replace("&apos;", "'").replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def xml_escape(s):
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


IDENT = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)


def parse_transform(s):
    try:
        v = tuple(float(x) for x in (s or "").split())
    except ValueError:
        return IDENT
    return v if len(v) == 12 else IDENT


def format_transform(t):
    return " ".join(_fmt_num(v) for v in t)


def _fmt_num(v):
    if abs(v) < 1e-12:
        return "0"
    s = "%.9g" % v
    return s


def apply_transform(t, p):
    x, y, z = p
    return (x * t[0] + y * t[3] + z * t[6] + t[9],
            x * t[1] + y * t[4] + z * t[7] + t[10],
            x * t[2] + y * t[5] + z * t[8] + t[11])


def transform_bbox(t, bbox):
    """Boite englobante (alignee) d'une boite transformee. bbox = (minx, miny, minz, maxx, maxy, maxz)."""
    if bbox is None:
        return None
    xs, ys, zs = [], [], []
    for x in (bbox[0], bbox[3]):
        for y in (bbox[1], bbox[4]):
            for z in (bbox[2], bbox[5]):
                p = apply_transform(t, (x, y, z))
                xs.append(p[0])
                ys.append(p[1])
                zs.append(p[2])
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


def merge_bbox(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return (min(a[0], b[0]), min(a[1], b[1]), min(a[2], b[2]), max(a[3], b[3]), max(a[4], b[4]), max(a[5], b[5]))


def area_rect(printable_area):
    """['0x0', '256x0', ...] -> (minx, miny, maxx, maxy)."""
    xs, ys = [], []
    for pt in printable_area or []:
        try:
            x, y = str(pt).lower().split("x")
            xs.append(float(x))
            ys.append(float(y))
        except ValueError:
            continue
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def compute_column_count(count):
    """Meme calcul qu'OrcaSlicer (PartPlateList) pour la grille des plaques."""
    value = math.sqrt(float(count))
    round_value = float(round(value))
    return int(round_value + 1) if value > round_value else int(round_value)


def plate_origin(index, cols, width, depth):
    row, col = index // cols, index % cols
    return (col * width * (1.0 + LOGICAL_PART_PLATE_GAP), -row * depth * (1.0 + LOGICAL_PART_PLATE_GAP))


def _cfg_list(cfg, key):
    v = cfg.get(key)
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x) for x in v]
    return [str(v)]


def _cfg_str(cfg, key, default=""):
    v = cfg.get(key)
    if isinstance(v, list):
        return str(v[0]) if v else default
    return default if v is None else str(v)


def _int(value, default=0):
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------------- lecture d'un 3MF

class Mesh:
    __slots__ = ("bbox", "triangles", "painted", "states", "state_weight", "unreadable_paint")

    def __init__(self):
        self.bbox = None
        self.triangles = 0
        self.painted = 0
        self.states = set()
        self.state_weight = {}   # etat -> nombre (approche) de triangles
        self.unreadable_paint = False

    @property
    def has_unpainted(self):
        return self.triangles > self.painted or 0 in self.states


class Part:
    __slots__ = ("id", "subtype", "extruder", "keys", "component", "name")

    def __init__(self, pid, subtype, extruder, keys, name=""):
        self.id = pid
        self.subtype = subtype or "normal_part"
        self.extruder = extruder
        self.keys = keys
        self.component = None
        self.name = name


class Obj:
    __slots__ = ("id", "name", "extruder", "keys", "parts", "components", "instances", "rank", "own_mesh")

    def __init__(self, oid):
        self.id = oid
        self.name = ""
        self.extruder = 1
        self.keys = {}
        self.parts = []
        self.components = []   # (fichier, objectid, transform)
        self.instances = []    # Instance, dans l'ordre des elements <item>
        self.rank = 0          # position (1..) parmi les objets du modele
        self.own_mesh = None   # (fichier, id) si l'objet porte lui-meme un maillage


class Instance:
    __slots__ = ("obj", "index", "transform", "plate", "bbox")

    def __init__(self, obj, index, transform):
        self.obj = obj
        self.index = index
        self.transform = transform
        self.plate = None
        self.bbox = None


class Plate:
    __slots__ = ("index", "id", "name", "elem", "instances", "filaments", "weights", "keys", "merges")

    def __init__(self, index, pid, name, elem):
        self.index = index
        self.id = pid
        self.name = name
        self.elem = elem
        self.instances = []
        self.filaments = set()
        self.weights = {}
        self.keys = {}
        self.merges = []


class Source3MF:
    """Un 3MF ouvert en memoire, analyse (objets, plaques, filaments utilises)."""

    def __init__(self, data, name="projet.3mf", path=""):
        if not data or data[:2] != b"PK":
            raise ConvertError(tr("err_not_3mf"))
        try:
            self.zip = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            raise ConvertError(tr("err_not_3mf"))
        self.data = data
        self.name = name
        self.path = path
        self.names = [i.filename for i in self.zip.infolist() if not i.filename.endswith("/")]
        self.nameset = set(self.names)
        self.origin = None          # "prusa" ou "plain" : projet relu comme un projet Orca (voir plus bas)
        self.keep_supports = False  # garder les supports de l'auteur (ses filaments comptent alors)
        pre = []
        if PRUSA_CFG in self.nameset:
            data, pre = prusa_to_orca(self.zip, self.names)
            self._reopen(data, "prusa")
        elif PROJECT_CFG not in self.nameset:
            data = plain_colors_to_orca(self.zip, self.names)
            if data is not None:
                self._reopen(data, "plain")
        self.main = self._main_model_name()
        if self.main not in self.nameset:
            raise ConvertError(tr("err_no_model"))
        self._texts = {}
        self.warnings = []
        self.config = {}
        if PROJECT_CFG in self.nameset:
            try:
                self.config = json.loads(self.zip.read(PROJECT_CFG).decode("utf-8", "replace"))
            except (ValueError, UnicodeDecodeError):
                self.config = {}
                self.warnings.append(tr("w_cfg_unreadable"))
        self.meta = self._model_metadata()
        self.application = self.meta.get("Application", "")
        self.objects = {}
        self.object_order = []
        self.meshes = {}
        self.plates = []
        self.identify = {}
        self.filaments = []
        self.n_filaments = 0
        self.warnings.extend(pre)
        self._parse()

    def _reopen(self, data, origin):
        """Projet d'un autre format reecrit en memoire comme un projet Orca : on lit celui-la."""
        self.zip = zipfile.ZipFile(io.BytesIO(data))
        self.data = data
        self.names = [i.filename for i in self.zip.infolist() if not i.filename.endswith("/")]
        self.nameset = set(self.names)
        self.origin = origin

    def set_supports(self, keep):
        """Garder les supports de l'auteur : ses filaments de support et d'interface comptent alors comme
        utilises sur chaque plaque (ils sont dans le projet converti)."""
        keep = bool(keep) and author_supports(self) is not None
        if keep != self.keep_supports:
            self.keep_supports = keep
            self._compute_usage()

    # ---- acces aux fichiers
    def text(self, name):
        t = self._texts.get(name)
        if t is None:
            t = self.zip.read(name).decode("utf-8", "replace")
            self._texts[name] = t
        return t

    def raw(self, name):
        return self.zip.read(name)

    def _main_model_name(self):
        if PKG_RELS in self.nameset:
            try:
                rels = self.zip.read(PKG_RELS).decode("utf-8", "replace")
                for m in re.finditer(r"<Relationship\b([^>]*)>", rels):
                    a = tag_attrs(m.group(1))
                    if a.get("Type", "").endswith("/3dmodel") and a.get("Target"):
                        target = a["Target"].lstrip("/")
                        if target in self.nameset:
                            return target
            except KeyError:
                pass
        for n in self.names:
            if n.lower() == MAIN_MODEL.lower():
                return n
        for n in self.names:
            if n.lower().endswith(".model") and n.lower().startswith("3d/"):
                return n
        return MAIN_MODEL

    def _model_metadata(self):
        head = self.text(self.main)
        res = head.find("<resources")
        head = head[: res if res > 0 else 200000]
        meta = {}
        for m in re.finditer(r'<metadata\s+name="([^"]+)"\s*>(.*?)</metadata>', head, re.S):
            meta[m.group(1)] = xml_unescape(m.group(2)).strip()
        return meta

    # ---- origine du fichier
    @property
    def kind(self):
        if self.origin:
            return self.origin
        app = self.application.lower()
        if PRUSA_CFG in self.nameset:
            return "prusa"
        if not self.config:
            return "plain"
        if app.startswith("snapmaker"):
            return "snapmaker"
        # OrcaSlicer (2.3.2 et plus) signe « BambuStudio-<version Bambu> » et ajoute l'etiquette
        # « OrcaSlicer » : c'est elle qui dit que le projet vient d'Orca.
        if "OrcaSlicer" in self.meta or app.startswith("orcaslicer"):
            return "orca"
        if app.startswith("bambustudio"):
            return "bambu"
        return "orca-fork"

    def app_label(self):
        if self.kind == "orca" and self.meta.get("OrcaSlicer"):
            return "OrcaSlicer " + self.meta["OrcaSlicer"]
        return app_label(self.application)

    @property
    def printer(self):
        return _cfg_str(self.config, "printer_model") or _cfg_str(self.config, "printer_settings_id")

    @property
    def is_sliced_only(self):
        return not any(o.instances for o in self.objects.values()) and any(n.lower().endswith(".gcode") for n in self.names)

    # ---- analyse
    def _parse(self):
        self._parse_filaments()
        main = self.text(self.main)
        self._parse_model_file(self.main, main, top=True)
        self._parse_build(main)
        self._parse_model_settings()
        self._load_component_meshes()
        self._parse_plates()
        self._compute_bboxes()
        self._compute_usage()

    def _parse_filaments(self):
        cfg = self.config
        colours = _cfg_list(cfg, "filament_colour")
        types = _cfg_list(cfg, "filament_type")
        names = _cfg_list(cfg, "filament_settings_id")
        vendors = _cfg_list(cfg, "filament_vendor")
        mixed = _cfg_list(cfg, "filament_mixed_components")
        n = len(colours) if colours else 1
        self.n_filaments = n
        self.filaments = []
        for i in range(n):
            col = norm_color(colours[i]) if i < len(colours) else None
            ftype = types[i] if i < len(types) else ""
            fname = names[i] if i < len(names) else ""
            self.filaments.append({
                "index": i + 1, "color": col, "type": ftype, "base": base_type(ftype),
                "name": fname, "vendor": vendors[i] if i < len(vendors) else "",
                "mixed": bool(i < len(mixed) and mixed[i].strip()),
            })
        # Couleurs melangees de Snapmaker Orca (Full Spectrum) : filaments "virtuels" apres les vrais.
        self.virtual = {}
        defs = _cfg_str(cfg, "mixed_filament_definitions")
        if defs:
            rows = [r for r in defs.split(";") if r.strip()]
            k = 0
            for row in rows:
                f = row.split(",")
                if len(f) < 5 or f[2].strip() != "1":
                    continue
                a, b, pct = _int(f[0]), _int(f[1]), _int(f[4], 50)
                k += 1
                self.virtual[n + k] = (a, b, pct)

    def filament(self, idx):
        if 1 <= idx <= len(self.filaments):
            return self.filaments[idx - 1]
        v = self.virtual.get(idx)
        if v:
            a, b, pct = v
            ca, cb = self.filament(a)["color"], self.filament(b)["color"]
            col = _blend(ca, cb, pct / 100.0)
            main = a if pct <= 50 else b
            f = dict(self.filament(main))
            f.update({"index": idx, "color": col, "mixed": True, "name": tr("mix", a, b)})
            return f
        return {"index": idx, "color": None, "type": "", "base": "?", "name": "filament %d" % idx,
                "vendor": "", "mixed": False}

    def _parse_model_file(self, fname, text, top=False):
        """Repere les objets d'un fichier .model : maillages et composants."""
        for m in re.finditer(r"<object\b([^>]*)>", text):
            a = tag_attrs(m.group(1))
            oid = a.get("id")
            end = text.find("</object>", m.end())
            if oid is None or end < 0:
                continue
            body_start, body_end = m.end(), end
            if text.find("<mesh", body_start, body_end) >= 0:
                self.meshes[(fname, oid)] = (body_start, body_end, None)
            comps = []
            if text.find("<component", body_start, body_end) >= 0:
                for c in re.finditer(r"<component\b([^>]*)/?>", text[body_start:body_end]):
                    ca = tag_attrs(c.group(1))
                    path = (ca.get("p:path") or ca.get("path") or "").lstrip("/") or fname
                    comps.append((path, ca.get("objectid", ""), parse_transform(ca.get("transform"))))
            if top:
                obj = Obj(oid)
                obj.name = a.get("name", "")
                obj.components = comps
                if (fname, oid) in self.meshes:
                    obj.own_mesh = (fname, oid)
                self.objects[oid] = obj
                self.object_order.append(oid)
                obj.rank = len(self.object_order)

    def _parse_build(self, main):
        b = main.find("<build")
        if b < 0:
            return
        e = main.find("</build>", b)
        section = main[b: e if e > 0 else len(main)]
        for m in re.finditer(r"<item\b([^>]*)/?>", section):
            a = tag_attrs(m.group(1))
            obj = self.objects.get(a.get("objectid"))
            if obj is None:
                continue
            inst = Instance(obj, len(obj.instances), parse_transform(a.get("transform")))
            obj.instances.append(inst)

    def _parse_model_settings(self):
        self.model_cfg = None
        if MODEL_CFG not in self.nameset:
            return
        try:
            root = _xml_root(self.raw(MODEL_CFG))
        except ET.ParseError:
            self.warnings.append(tr("w_obj_unreadable"))
            return
        self.model_cfg = root
        for oe in root.findall("object"):
            obj = self.objects.get(oe.get("id"))
            if obj is None:
                continue
            meta = {md.get("key"): md.get("value") for md in oe.findall("metadata")}
            obj.name = meta.get("name") or obj.name
            obj.extruder = max(1, _int(meta.get("extruder"), 1))
            obj.keys = meta
            obj.parts = []
            for pe in oe.findall("part"):
                pm = {md.get("key"): md.get("value") for md in pe.findall("metadata")}
                ext = _int(pm.get("extruder"), 0) or None
                obj.parts.append(Part(pe.get("id"), pe.get("subtype"), ext, pm, pm.get("name", "")))

    def _load_component_meshes(self):
        """Associe pieces et maillages, et lit les maillages utilises (boites, peinture)."""
        needed = set()
        for obj in self.objects.values():
            if not obj.instances:
                continue
            if obj.own_mesh:
                needed.add(obj.own_mesh)
            for path, sub, _ in obj.components:
                needed.add((path, sub))
            # pieces <-> composants : par identifiant si possible, sinon dans l'ordre
            by_id = {c[1]: c for c in obj.components}
            for i, part in enumerate(obj.parts):
                part.component = by_id.get(part.id) if part.id in by_id and len(by_id) == len(obj.components) else None
                if part.component is None and i < len(obj.components):
                    part.component = obj.components[i]
        files = {}
        for fname, sub in needed:
            files.setdefault(fname, set()).add(sub)
        for fname, ids in files.items():
            if fname not in self.nameset:
                continue
            text = self.text(fname)
            if fname != self.main:
                self._parse_model_file(fname, text)
            for oid in ids:
                spec = self.meshes.get((fname, oid))
                if spec is None or isinstance(spec, Mesh):
                    continue
                self.meshes[(fname, oid)] = _read_mesh(text, spec[0], spec[1])

    def mesh(self, key):
        m = self.meshes.get(key)
        return m if isinstance(m, Mesh) else None

    def _parse_plates(self):
        root = self.model_cfg
        plates = []
        if root is not None:
            for i, pe in enumerate(root.findall("plate")):
                meta = {md.get("key"): md.get("value") for md in pe.findall("metadata")}
                pid = _int(meta.get("plater_id"), i + 1)
                plates.append(Plate(i, pid, meta.get("plater_name", "") or "", pe))
        plates.sort(key=lambda p: p.id)
        for i, p in enumerate(plates):
            p.index = i
        if not plates:
            plates = [Plate(0, 1, "", None)]
        self.plates = plates
        self.identify = {}
        listed = set()
        for p in plates:
            if p.elem is None:
                continue
            for mi in p.elem.findall("model_instance"):
                meta = {md.get("key"): md.get("value") for md in mi.findall("metadata")}
                obj = self.objects.get(meta.get("object_id"))
                idx = _int(meta.get("instance_id"), 0)
                if obj is None or idx >= len(obj.instances):
                    continue
                inst = obj.instances[idx]
                if meta.get("identify_id"):
                    self.identify[(obj.id, idx)] = meta.get("identify_id")
                if inst.plate is None:
                    inst.plate = p
                    p.instances.append(inst)
                    listed.add(id(inst))
        self._orphans = [inst for o in self.objects.values() for inst in o.instances if id(inst) not in listed]

    def bed_rect(self):
        r = area_rect(_cfg_list(self.config, "printable_area"))
        return r or (0.0, 0.0, 256.0, 256.0)

    def plate_origin(self, index):
        minx, miny, maxx, maxy = self.bed_rect()
        cols = compute_column_count(max(1, len(self.plates)))
        return plate_origin(index, cols, maxx - minx, maxy - miny)

    def _compute_bboxes(self):
        for obj in self.objects.values():
            local = None
            if obj.own_mesh:
                m = self.mesh(obj.own_mesh)
                local = merge_bbox(local, m.bbox if m else None)
            for path, sub, tf in obj.components:
                m = self.mesh((path, sub))
                if m is not None and m.bbox is not None:
                    local = merge_bbox(local, transform_bbox(tf, m.bbox))
            for inst in obj.instances:
                inst.bbox = transform_bbox(inst.transform, local) if local else None
        # Instances qui ne sont sur aucune plaque : on les range d'apres leur position.
        minx, miny, maxx, maxy = self.bed_rect()
        for inst in self._orphans:
            cx, cy = inst.transform[9], inst.transform[10]
            if inst.bbox:
                cx, cy = (inst.bbox[0] + inst.bbox[3]) / 2, (inst.bbox[1] + inst.bbox[4]) / 2
            best = self.plates[0]
            for p in self.plates:
                ox, oy = self.plate_origin(p.index)
                if ox + minx - 1 <= cx <= ox + maxx + 1 and oy + miny - 1 <= cy <= oy + maxy + 1:
                    best = p
                    break
            inst.plate = best
            best.instances.append(inst)

    # ---- filaments utilises
    def object_filaments(self, obj):
        """Filaments utilises par un objet, avec un poids (importance approchee)."""
        used = {}

        def add(f, w):
            if f >= 1:
                used[f] = used.get(f, 0.0) + w
        for key in list(FILAMENT_KEYS_NEW) + list(FILAMENT_KEYS_LEGACY):
            v = _int(obj.keys.get(key), 0)
            if v > 1 or (v == 1 and key not in _LEGACY_ONE_IS_DEFAULT):
                add(v, 0.5)
        parts = obj.parts or [Part("1", "normal_part", None, {})]
        for part in parts:
            sub = part.subtype
            if sub in ("negative_part", "support_blocker", "support_enforcer"):
                continue
            ext = part.extruder or obj.extruder
            for key in list(FILAMENT_KEYS_NEW) + list(FILAMENT_KEYS_LEGACY):
                v = _int(part.keys.get(key), 0)
                if v > 1 or (v == 1 and key not in _LEGACY_ONE_IS_DEFAULT):
                    add(v, 0.5)
            if sub == "modifier_part":
                if part.extruder:
                    add(part.extruder, 0.3)
                continue
            mesh = None
            if part.component is not None:
                mesh = self.mesh((part.component[0], part.component[1]))
            elif not obj.parts and obj.own_mesh:
                mesh = self.mesh(obj.own_mesh)
            if mesh is None or not mesh.painted or not mesh.triangles:
                add(ext, 1.0)
                continue
            tri = float(mesh.triangles)
            unpainted = max(0.0, tri - mesh.painted) + mesh.state_weight.get(0, 0.0)
            if unpainted > 0:
                add(ext, unpainted / tri)
            for st, w in mesh.state_weight.items():
                if st > 0:
                    add(st, w / tri)
            if mesh.unreadable_paint:
                add(ext, 0.01)
        return used

    def _compute_usage(self):
        ranges = self._layer_range_filaments()
        tool_changes = self._tool_change_filaments()
        cache = {}
        for p in self.plates:
            weights = {}
            for inst in p.instances:
                obj = inst.obj
                if obj.id not in cache:
                    w = dict(self.object_filaments(obj))
                    for f in ranges.get(obj.rank, set()):
                        w[f] = w.get(f, 0.0) + 0.3
                    cache[obj.id] = w
                for f, w in cache[obj.id].items():
                    weights[f] = weights.get(f, 0.0) + w
            for f in tool_changes.get(p.id, set()):
                weights[f] = weights.get(f, 0.0) + 0.3
            if self.keep_supports and p.instances:
                sup = author_supports(self) or {}
                for f in (sup.get("filament", 0), sup.get("interface", 0)):
                    if f >= 1:
                        weights[f] = weights.get(f, 0.0) + 0.2
            p.weights = {f: w for f, w in weights.items() if f >= 1}
            p.filaments = set(p.weights)
        self.object_usage = cache

    def _layer_range_filaments(self):
        res = {}
        if LAYER_RANGES not in self.nameset:
            return res
        try:
            root = _xml_root(self.raw(LAYER_RANGES))
        except ET.ParseError:
            return res
        for oe in root.findall("object"):
            rank = _int(oe.get("id"), 0)
            for opt in oe.iter("option"):
                key = opt.get("opt_key")
                if key == "extruder" or key in FILAMENT_KEYS_NEW or key in FILAMENT_KEYS_LEGACY:
                    v = _int(opt.text, 0)
                    if v > 1 or (v == 1 and key not in _LEGACY_ONE_IS_DEFAULT):
                        res.setdefault(rank, set()).add(v)
        return res

    def _tool_change_filaments(self):
        res = {}
        if CUSTOM_GCODE not in self.nameset:
            return res
        try:
            root = _xml_root(self.raw(CUSTOM_GCODE))
        except ET.ParseError:
            return res
        for pe in root.findall("plate"):
            info = pe.find("plate_info")
            pid = _int(info.get("id"), 1) if info is not None else 1
            for layer in pe.findall("layer"):
                ext = _int(layer.get("extruder"), 0)
                if ext >= 1:
                    res.setdefault(pid, set()).add(ext)
        return res


def _blend(a, b, t):
    if not a or not b:
        return a or b
    ra, rb = _rgb(a), _rgb(b)
    return "#" + "".join("%02X" % int(round((x * (1 - t) + y * t) * 255)) for x, y in zip(ra, rb))


_RE_VERTEX_FAST = re.compile(r'<vertex x="([^"]+)" y="([^"]+)" z="([^"]+)"')
_RE_VERTEX_ANY = re.compile(r"<vertex\b([^>]*)/?>")
_RE_PAINT_VALUE = re.compile(r'\s(?:paint_color|slic3rpe:mmu_segmentation)="([0-9A-Fa-f]+)"')


def _read_mesh(text, start, end):
    mesh = Mesh()
    v0 = text.find("<vertices", start, end)
    v1 = text.find("</vertices>", start, end)
    if v0 >= 0 and v1 > v0:
        seg = text[v0:v1]
        vals = _RE_VERTEX_FAST.findall(seg)
        if not vals and "<vertex" in seg:
            vals = []
            for m in _RE_VERTEX_ANY.finditer(seg):
                a = tag_attrs(m.group(1))
                vals.append((a.get("x", "0"), a.get("y", "0"), a.get("z", "0")))
        if vals:
            try:
                xs = [float(v[0]) for v in vals]
                ys = [float(v[1]) for v in vals]
                zs = [float(v[2]) for v in vals]
                mesh.bbox = (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))
            except ValueError:
                mesh.bbox = None
    t0 = text.find("<triangles", start, end)
    t1 = text.find("</triangles>", start, end)
    if t0 >= 0 and t1 > t0:
        seg = text[t0:t1]
        mesh.triangles = seg.count("<triangle ")
        paints = _RE_PAINT_VALUE.findall(seg)
        mesh.painted = len(paints)
        counts = {}
        for s in paints:
            counts[s] = counts.get(s, 0) + 1
        for s, c in counts.items():
            st = paint_leaf_states(s)
            if st is None:
                mesh.unreadable_paint = True
                continue
            mesh.states |= st
            share = float(c) / len(st)
            for x in st:
                mesh.state_weight[x] = mesh.state_weight.get(x, 0.0) + share
    return mesh


# --------------------------------------------------------------------------- reglages de l'utilisateur (modele)

# --------------------------------------------------------------------------- prereglages de filament d'Orca

# Reglages de filament qui sont des listes de textes (Orca les ecrit separes par « ; »).
STRING_VECTOR_KEYS = frozenset("""
filament_type filament_vendor default_filament_colour filament_settings_id filament_ids filament_start_gcode
filament_end_gcode filament_change_extrusion_role_gcode filament_notes compatible_printers compatible_prints
filament_ramming_parameters filament_extruder_variant filament_colour filament_multi_colour filament_colour_type
filament_plugin_config_overrides adaptive_pressure_advance_model volumetric_speed_coefficients
""".split())


def _unescape_cstyle(text):
    """Texte echappe par Orca (\\n, \\r, \\x -> x)."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\" and i + 1 < n:
            nxt = text[i + 1]
            out.append("\n" if nxt == "n" else "\r" if nxt == "r" else nxt)
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def split_serialized(text, strings=False):
    """Valeur d'un reglage ecrite par Orca (opt_serialize) -> liste de textes, comme dans un projet.
    Textes : separes par « ; », entre guillemets si besoin (comme unescape_strings_cstyle d'Orca) ;
    nombres, booleens et listes de choix : separes par « , »."""
    t = text or ""
    if not t:
        return []
    if not (strings or '"' in t or ";" in t):
        return t.split(",")
    out, i, n = [], 0, len(t)
    while True:
        while i < n and t[i] in " \t":
            i += 1
        if i >= n:
            return out
        buf = []
        if t[i] == '"':
            i += 1
            while i < n and t[i] != '"':
                if t[i] == "\\" and i + 1 < n:
                    i += 1
                    buf.append("\n" if t[i] == "n" else "\r" if t[i] == "r" else t[i])
                else:
                    buf.append(t[i])
                i += 1
            i += 1
        else:
            while i < n and t[i] != ";":
                buf.append(t[i])
                i += 1
        out.append("".join(buf))
        while i < n and t[i] in " \t":
            i += 1
        if i >= n:
            return out
        if t[i] != ";":
            return out
        i += 1
        if i >= n:
            out.append("")
            return out


def strip_project_suffix(name):
    """« Anycubic PLA(un projet.3mf)(un autre (1V2).3mf) » -> « Anycubic PLA » : Orca ajoute le nom
    du projet aux profils d'un projet qui different des tiens."""
    name = (name or "").strip()
    while name.lower().endswith(".3mf)"):
        depth, i = 0, len(name) - 1
        while i >= 0:
            if name[i] == ")":
                depth += 1
            elif name[i] == "(":
                depth -= 1
                if depth == 0:
                    break
            i -= 1
        if i <= 0:
            break
        name = name[:i].rstrip()
    return name


class FilamentPreset:
    """Un prereglage de filament d'Orca : son nom et ses valeurs telles qu'Orca les ecrit."""
    SCALARS = ("inherits", "filament_id", "compatible_printers_condition", "compatible_prints_condition")

    def __init__(self, name, raw, other=False):
        self.name = name
        self.raw = dict(raw)
        self.other = other          # prevu pour une autre imprimante que celle des reglages
        self.user = False           # prereglage de l'utilisateur (pas un prereglage systeme)
        self.system = False         # prereglage systeme d'Orca (propose pour une matiere qui te manque)
        self.light = False          # lu en bref (nom, matiere, couleur) : relu en entier s'il sert
        self.visible = True         # montre dans les listes d'Orca
        self._cache = {}

    @classmethod
    def read(cls, preset, other=False):
        raw = {}
        for key in preset.config_keys():
            try:
                value = preset.config_value(key)
            except Exception:
                continue
            if value is not None:
                raw[key] = str(value)
        return cls(preset.name, raw, other)

    @classmethod
    def light_read(cls, preset):
        """Prereglage systeme lu en bref : nom, matiere, couleur, marque. Relu en entier a la conversion s'il
        sert."""
        raw = {}
        for key in ("filament_type", "default_filament_colour", "filament_vendor"):
            try:
                value = preset.config_value(key)
            except Exception:
                value = None
            if value is not None:
                raw[key] = str(value)
        fp = cls(preset.name, raw)
        fp.system = fp.light = True
        fp.visible = bool(getattr(preset, "is_visible", True))
        return fp

    @property
    def vendor(self):
        """Marque du filament (Generic, Polymaker...), pour ranger les prereglages systeme comme Orca."""
        v = self.values("filament_vendor", True)
        return (v[0] if v else "").strip()

    def values(self, key, strings=False):
        """Valeurs d'un reglage (une par variante de buse). strings : le reglage est un texte qui
        peut contenir des virgules (deduit des reglages du projet)."""
        if key in self.SCALARS or key not in self.raw:
            return None
        strings = strings or key in STRING_VECTOR_KEYS
        if (key, strings) not in self._cache:
            self._cache[(key, strings)] = split_serialized(self.raw[key], strings)
        return self._cache[(key, strings)]

    def first(self, key):
        v = self.values(key)
        return v[0] if v else None

    def scalar(self, key):
        v = self.raw.get(key)
        return _unescape_cstyle(v) if v is not None else None

    def variants(self):
        return self.values("filament_extruder_variant") or []

    @property
    def type(self):
        return self.first("filament_type") or ""

    @property
    def color(self):
        return norm_color(self.first("default_filament_colour") or "") or None


def read_filament_presets(template):
    """Prereglages utiles a la conversion, lus dans Orca (fil de l'interface) : ceux de
    l'utilisateur, et ceux des cases des reglages (par leur nom, sans le nom de projet ajoute par
    Orca). Retourne {"user": [FilamentPreset...], "slots": {case: FilamentPreset}}."""
    out = {"user": [], "slots": {}}
    try:
        bundle = orca.host.preset_bundle()
        coll = bundle.filaments
    except Exception:
        return out
    try:
        same_printer = bundle.current_printer_preset().name == _cfg_str(template.config, "printer_settings_id")
    except Exception:
        same_printer = False
    for s, name in enumerate(template.slot_names):
        clean = strip_project_suffix(name)
        try:
            p = coll.find_preset(clean) if clean else None
            if p is not None and not p.is_project_embedded and not p.is_default:
                out["slots"][s] = FilamentPreset.read(p)
                out["slots"][s].user = bool(p.is_user())
        except Exception as e:
            log_error("prereglage %s : %s" % (clean, e))
    taken = {p.name for p in out["slots"].values()}
    for i in range(coll.size()):
        try:
            p = coll.preset(i)
            if p.is_default or p.is_project_embedded or not p.is_user() or p.name in taken:
                continue
            out["user"].append(FilamentPreset.read(p, other=bool(same_printer and not p.is_compatible)))
        except Exception as e:
            log_error("prereglage %d : %s" % (i, e))
    out["user"].sort(key=lambda p: (p.other, p.name.lower()))
    out["system"] = _system_presets(coll, template, same_printer)
    return out


_NOZZLE_IN_NAME = re.compile(r"(\d+(?:\.\d+)?)\s*nozzle", re.I)


def _printer_names(template):
    """Imprimante des reglages et son profil systeme (pour reconnaitre les prereglages qui vont avec)."""
    cfg = template.config
    names = {_cfg_str(cfg, "printer_settings_id")}
    inh = _cfg_list(cfg, "inherits_group")
    if inh:
        names.add(inh[-1])
    return {strip_project_suffix(n) for n in names if n}


def _system_presets(coll, template, same_printer):
    """Prereglages systeme d'Orca pour l'imprimante des reglages, lus en bref. Ils ne sont proposes que
    pour une matiere du modele qu'aucun de tes profils n'a (PETG, TPU...)."""
    out = []
    printers = _printer_names(template)
    try:
        nozzle = float((_cfg_list(template.config, "nozzle_diameter") or ["0"])[0])
        count = coll.size()
    except Exception:
        return out
    for i in range(count):
        try:
            p = coll.preset(i)
            if not getattr(p, "is_system", False) or p.is_default or p.is_project_embedded:
                continue
            if same_printer:
                if not p.is_compatible:
                    continue
            else:
                listed = split_serialized(p.config_value("compatible_printers") or "", True)
                if listed:
                    if not printers & set(listed):
                        continue
                elif (p.config_value("compatible_printers_condition") or "").strip() in ("", '""'):
                    pass                    # pour toutes les imprimantes (bibliotheque de filaments d'Orca)
                else:
                    m = _NOZZLE_IN_NAME.search(p.name)
                    if not _for_printer(p.name, template) or (m and nozzle and abs(float(m.group(1)) - nozzle) > 1e-6):
                        continue
            out.append(FilamentPreset.light_read(p))
        except Exception as e:
            log_error("prereglage systeme %d : %s" % (i, e))
    return out


def hydrate_presets(template, files):
    """Prereglages systeme d'Orca choisis dans un plan : lus en entier (fil de l'interface)."""
    k = template.slot_count
    used = {_int(s.get("base"), -1) for f in files or [] for s in f.get("slots") or []}
    coll = None
    for j, p in enumerate(template.presets):
        if not p.light or (k + j) not in used:
            continue
        if coll is None:
            coll = orca.host.preset_bundle().filaments
        q = coll.find_preset(p.name)
        if q is None:
            raise ConvertError(tr("err_system_gone", p.name))
        full = FilamentPreset.read(q)
        full.system = True
        template.presets[j] = full


# --------------------------------------------------------------------------- imprimantes
# Le plugin convertit pour l'imprimante de tes reglages, quelle qu'elle soit. Quatre familles, lues dans
# ses reglages d'Orca (nombre de buses, « single_extruder_multi_material ») et tes filaments :
#   « tools »  changeur d'outils ou IDEX, une tete par filament : Snapmaker U1, Prusa XL, CORE One INDX,
#              Flashforge Creator 5, Snapmaker J1, UltiMaker S5... ;
#   « box »    une buse et une boite a couleurs : Bambu Lab (AMS), Anycubic (ACE Pro), Flashforge AD5X (IFS),
#              Creality (CFS), Qidi (Box), Elegoo... ;
#   « multi »  plusieurs buses et une boite : Bambu Lab H2D, H2C, X2D (et H3C, P3C quand Orca les aura) ;
#   « single » une buse, une seule bobine dans tes reglages.

_VENDORS = ("bambu lab", "prusa research", "two trees", "ginger additive", "orca arena", "rat rig", "snapmaker",
            "anycubic", "elegoo", "prusa", "creality", "qidi", "flashforge", "sovol", "artillery", "ratrig",
            "kingroon", "tronxy", "biqu", "ultimaker", "raise3d", "geeetech", "voxelab", "ankermake", "anker",
            "lulzbot", "infimech", "wanhao", "comgrow", "mingda", "positron", "vzbot", "chuanying", "dremel",
            "afinia", "folgertech", "peopoly", "rolohaun", "z-bolt", "lotmaxx", "kywoo", "longer", "eryone",
            "volumic", "magicmaker", "cubicon", "blocks", "voron", "phrozen", "wondermaker", "co print", "colido",
            "lh", "felix", "flsun", "flyingbear", "goofoo", "ginger", "ideaformer", "m3d", "meltingplot", "openeye",
            "seckit", "seemecnc", "tiertime", "twotrees", "wemake3d", "re3d", "deltamaker", "benfab")
_NOZZLE_SUFFIX = re.compile(r"\s*\(?\s*\d+(?:\.\d+)?\s*(?:mm\s*)?nozzle\s*\)?\s*$", re.I)


def printer_model_name(cfg):
    """Modele de l'imprimante de reglages (« Bambu Lab P1S »), sinon le nom de son profil sans la buse."""
    model = _cfg_str(cfg, "printer_model").strip().strip('"').strip()
    if model:
        return model
    return _NOZZLE_SUFFIX.sub("", strip_project_suffix(_cfg_str(cfg, "printer_settings_id"))).strip()


def printer_key(name):
    """Cle d'une imprimante, une par modele quelle que soit sa buse : « bambu lab p1s »."""
    return re.sub(r"\s+", " ", _NOZZLE_SUFFIX.sub("", (name or "").strip().strip('"'))).strip().lower()


def same_printer(a, b):
    return bool(a) and bool(b) and printer_key(a) == printer_key(b)


def printer_short(model):
    """Nom d'une imprimante sans sa marque : « Bambu Lab P1S » -> « P1S », « Snapmaker U1 » -> « U1 ».
    La marque reste quand le reste commence par un chiffre : « Voron 2.4 350 », « UltiMaker 2+ »."""
    model = (model or "").strip()
    low = model.lower()
    for v in sorted(_VENDORS, key=len, reverse=True):
        rest = model[len(v):].strip()
        if low.startswith(v + " ") and rest[:1].isalpha():
            return rest
    return model


def printer_kind(cfg, slots):
    """Famille de l'imprimante (voir plus haut) ; slots : filaments de tes reglages."""
    nozzles = len(_cfg_list(cfg, "nozzle_diameter"))
    if nozzles >= 2:
        return "multi" if _cfg_str(cfg, "single_extruder_multi_material").strip() == "1" else "tools"
    if nozzles == 0 and is_u1(printer_model_name(cfg)):
        return "tools"
    return "box" if slots > 1 else "single"


def out_tag(template=None):
    """Signature des fichiers convertis, avec le nom de l'imprimante : « modele - P1S-by-Dragg.3mf »."""
    short = printer_short(printer_model_name(template.config)) if template is not None else ""
    short = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", short).strip(" .")
    return "%s-by-Dragg" % (short or "U1")


def _for_printer(name, template):
    """Nom de prereglage d'Orca fait pour l'imprimante des reglages : « Generic PLA @BBL P1S »,
    « PLA @U1 »... (ce qui suit « @ » contient le nom de l'imprimante, sans sa marque)."""
    if "@" not in (name or ""):
        return False
    tail = re.sub(r"[^a-z0-9]", "", name.rsplit("@", 1)[1].lower())
    short = re.sub(r"[^a-z0-9]", "", template.short.lower())
    model = re.sub(r"[^a-z0-9]", "", template.model.lower())
    return bool(short) and (short in tail or (bool(model) and model in tail))


# --------------------------------------------------------------------------- purge entre couleurs
# Sur une imprimante a une buse (ou deux), chaque changement de couleur purge du filament : Orca calcule
# cette purge d'apres les couleurs quand tu en changes une. Le projet converti a les couleurs du modele :
# la purge est calculee de la meme facon (sa formule, sans ses donnees mesurees), sauf entre deux de tes
# bobines restees a leur place (ta purge, telle que dans tes reglages).

FLUSH_MAX = 20000           # comme Orca : g_max_flush_volume
FLUSH_TO_SUPPORT = 230      # vers un filament de support : g_flush_volume_to_support
FLUSH_FROM_SUPPORT = 700    # au moins, depuis un filament de support : g_min_flush_volume_from_support


def _rgba(value):
    c = (value or "").strip().strip('"').strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if not re.fullmatch(r"[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?", c):
        return 255, 255, 255, 255
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), (int(c[6:8], 16) if len(c) == 8 else 255)


def _hsv(r, g, b):
    """RGB2HSV d'Orca : teinte en degres, saturation et valeur de 0 a 1."""
    mx, mn = max(r, g, b), min(r, g, b)
    d = mx - mn
    if abs(d) < 0.001:
        h = 0.0
    elif mx == r:
        h = 60.0 * math.fmod((g - b) / d, 6.0)
    elif mx == g:
        h = 60.0 * ((b - r) / d + 2)
    else:
        h = 60.0 * ((r - g) / d + 4)
    return h, (0.0 if abs(mx) < 0.001 else d / mx), mx


def _flush_rgb(src, dst):
    """FlushVolCalculator::calc_flush_vol_rgb d'Orca (sa formule)."""
    s = [x / 255.0 for x in src]
    d = [x / 255.0 for x in dst]
    fh, fs, fv = _hsv(*s)
    th, ts, tv = _hsv(*d)
    dx = math.cos(math.radians(fh)) * fs * fv - math.cos(math.radians(th)) * ts * tv
    dy = math.sin(math.radians(fh)) * fs * fv - math.sin(math.radians(th)) * ts * tv
    hs = min(1.2, math.sqrt(dx * dx + dy * dy))
    fl = s[0] * 0.3 + s[1] * 0.59 + s[2] * 0.11
    tl = d[0] * 0.3 + d[1] * 0.59 + d[2] * 0.11
    if tl >= fl:
        lumi = (tl - fl) ** 0.7 * 560.0
    else:
        lumi = (fl - tl) * 80.0
        hs = min(0.67 * tv + 0.33 * fv, hs)
    a = 230.0 * hs
    vol = math.sqrt(max(0.0, a * a + lumi * lumi - 2.0 * a * lumi * math.cos(math.radians(120.0))))
    return int(max(vol, 60.0))


def flush_volume(src, dst, minimum=0):
    """Purge (mm3) pour passer de la couleur src a dst (#RRGGBB ou #RRGGBBAA) : transparent compte
    comme blanc, plus la purge minimale du filament de depart."""
    sr, sg, sb, sa = _rgba(src)
    dr, dg, db, da = _rgba(dst)
    if sa == 0:
        sr = sg = sb = 255
    if da == 0:
        dr = dg = db = 255
    return min(int(_flush_rgb((sr, sg, sb), (dr, dg, db)) + minimum), FLUSH_MAX)


def _cfg_num(cfg, key, i, default):
    v = _cfg_list(cfg, key)
    x = v[i] if i < len(v) else (v[0] if v else None)
    try:
        f = float(x)
    except (TypeError, ValueError):
        return default
    return default if math.isnan(f) else f


def _nozzle_num(cfg, key, nozzle, default):
    """Reglage d'imprimante pour une buse. Orca 2.5 en garde parfois une valeur par variante de buse
    (Standard, High Flow...) : printer_extruder_id dit a quelle buse va chaque valeur, et nozzle_volume_type
    la variante choisie pour cette buse."""
    vals = _cfg_list(cfg, key)
    ids = _cfg_list(cfg, "printer_extruder_id")
    nozzles = len(_cfg_list(cfg, "nozzle_diameter")) or 1
    if vals and len(vals) != nozzles and len(ids) == len(vals):
        cands = [i for i, e in enumerate(ids) if _int(e, 0) == nozzle + 1]
        types = _cfg_list(cfg, "nozzle_volume_type")
        want = (types[nozzle] if nozzle < len(types) else "").strip().lower()
        variants = _cfg_list(cfg, "printer_extruder_variant")
        pick = next((i for i in cands if want and i < len(variants) and want in variants[i].lower()), cands[0] if cands else None)
        if pick is not None:
            try:
                f = float(vals[pick])
                return default if math.isnan(f) else f
            except (TypeError, ValueError):
                return default
    return _cfg_num(cfg, key, nozzle, default)


def min_flush_volumes(cfg, nozzle, count):
    """Purge minimale de chaque filament sur une buse, comme Orca (get_min_flush_volumes) : le volume de
    la buse, moins la longue retraction a la coupe quand l'imprimante et le filament l'ont."""
    volume = int(_nozzle_num(cfg, "nozzle_volume", nozzle, 0.0))
    level = int(_cfg_num(cfg, "enable_long_retraction_when_cut", 0, 0.0))
    active = int(_nozzle_num(cfg, "long_retractions_when_cut", nozzle, 0.0)) == 1
    machine = _nozzle_num(cfg, "retraction_distances_when_cut", nozzle, 18.0)
    out = []
    for i in range(count):
        length = machine if level and active else 0.0
        on = int(_cfg_num(cfg, "filament_long_retractions_when_cut", i, 0.0))
        if on == 0:
            length = 0.0
        elif on == 1 and level == 2:
            length = _cfg_num(cfg, "filament_retraction_distances_when_cut", i, machine)
        out.append(int(volume - math.pi * 1.75 * 1.75 / 4.0 * int(length)))
    return out


def color_flush(cfg, template, bases):
    """Purge entre les filaments du projet converti (imprimante a une buse ou deux), d'apres leurs
    couleurs ; bases : case des reglages de chaque filament."""
    if not isinstance(cfg.get("flush_volumes_matrix"), list):
        return
    n = len(bases)
    mult = cfg.get("flush_multiplier")
    nozzles = len(mult) if isinstance(mult, list) and mult else 1
    cols = _cfg_list(cfg, "filament_colour")
    cols += ["#FFFFFF"] * (n - len(cols))
    old_cols = _cfg_list(template.config, "filament_colour")
    old = _cfg_list(template.config, "flush_volumes_matrix")
    total = template.filament_total
    physical = template.slot_count
    kept = [j < physical and bases[j] == j and j < len(old_cols) and norm_color(cols[j]) == norm_color(old_cols[j])
            for j in range(n)]
    support = [x.strip() in ("1", "true") for x in _cfg_list(cfg, "filament_is_support")]
    out = []
    for z in range(nozzles):
        mins = min_flush_volumes(cfg, z, n)
        for i in range(n):
            for j in range(n):
                if i == j:
                    out.append("0")
                elif kept[i] and kept[j] and len(old) == total * total * nozzles:
                    out.append(old[z * total * total + i * total + j])
                elif j < len(support) and support[j]:
                    out.append(str(FLUSH_TO_SUPPORT))
                else:
                    v = flush_volume(cols[i], cols[j], mins[i])
                    if i < len(support) and support[i]:
                        v = max(v, FLUSH_FROM_SUPPORT)
                    out.append(str(v))
    cfg["flush_volumes_matrix"] = out


class Template:
    """Reglages de l'utilisateur, pris dans un projet enregistre par son OrcaSlicer."""

    def __init__(self, config, application, orca_tag, captured_at=None, source="", bundle_3mf_names=None):
        self.config = config
        self.application = application
        self.orca_tag = orca_tag
        self.captured_at = captured_at or time.time()
        self.edited_at = None       # modifies dans la fenetre des reglages (0.11.0)
        self.source = source
        self.presets = []           # prereglages de l'utilisateur proposes en plus des cases
        self.slot_presets = {}      # case -> prereglage d'Orca du meme nom (valeurs a jour)
        self.system = []            # prereglages systeme d'Orca pour cette imprimante (lus en bref)
        self.missing = set()        # matieres du modele qu'aucun de tes profils n'a
        self.system_rank = {}       # prereglage systeme -> rang parmi ceux proposes pour une matiere manquante

    def attach(self, presets):
        """Prereglages lus dans Orca (read_filament_presets)."""
        presets = presets or {}
        self.presets = list(presets.get("user") or [])
        self.slot_presets = dict(presets.get("slots") or {})
        self.system = list(presets.get("system") or [])
        return self

    def add_system(self, missing, per_type=6):
        """Ajoute a la liste, apres tes profils, les prereglages systeme d'Orca : ceux qu'Orca montre pour ton
        imprimante (coches dans sa fenetre de choix des filaments), ranges par marque, et, pour une matiere du
        modele qu'aucun de tes profils n'a (missing), les meilleurs meme caches. Seuls ces derniers peuvent
        etre choisis d'office. Retourne ceux proposes pour les matieres manquantes, le meilleur d'abord."""
        have = {p.name for p in self.presets} | {self.profile(i)[0] for i in range(self.slot_count)}
        self.missing = {m for m in missing if m and m != "?"}
        picked = []
        for want in sorted(self.missing):
            cands = [p for p in self.system if base_type(p.type) == want and p.name not in have]
            cands.sort(key=lambda p: ((p.type or "").strip().upper() != want, not p.visible, not _for_printer(p.name, self),
                                      "generic" not in p.name.lower(), len(p.name), p.name.lower()))
            picked += cands[:per_type]
        self.system_rank = {p.name: i for i, p in enumerate(picked)}
        shown, seen = [], set()
        for p in [p for p in self.system if p.visible] + picked:
            if p.name not in have and p.name not in seen:
                seen.add(p.name)
                shown.append(p)
        shown.sort(key=lambda p: (p.vendor.lower() != "generic", p.vendor.lower() or "~", p.name.lower()))
        if shown:
            self.presets = list(self.presets) + shown
        return picked

    def profile_index(self, name, want=None):
        """Numero dans la liste proposee du profil nomme name (une case de tes reglages d'abord), de la
        matiere want si elle est donnee ; None s'il n'y est plus."""
        if not name:
            return None

        def fits(t):
            return want in (None, "?") or base_type(t) in (want, "?")
        for i in range(self.slot_count):
            if self.profile(i)[0] == name and fits(self.slot_types[i]):
                return i
        for j, p in enumerate(self.presets):
            if p.name == name and fits(p.type):
                return self.slot_count + j
        return None

    def profile(self, index):
        """Profil numero index de la liste proposee : (nom, matiere, prereglage d'Orca ou None,
        case de base des reglages)."""
        k = self.slot_count
        if index < k:
            p = self.slot_presets.get(index)
            name = p.name if p else strip_project_suffix(self.slot_names[index])
            return name, self.slot_types[index], p, index
        p = self.presets[index - k]
        return p.name, p.type, p, self.closest_slot(p)

    def closest_slot(self, preset):
        """Case des reglages la plus proche d'un prereglage (meme matiere, couleur proche)."""
        k = self.slot_count
        want = base_type(preset.type)
        return min(range(k), key=lambda t: (base_type(self.slot_types[t]) != want,
                                            color_distance(preset.color, self.slot_colors[t]) if preset.color else 0.0, t))

    @classmethod
    def from_3mf_bytes(cls, data, source=""):
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            cfg = json.loads(z.read(PROJECT_CFG).decode("utf-8"))
            main = z.read(MAIN_MODEL).decode("utf-8", "replace")
        except (KeyError, ValueError, zipfile.BadZipFile) as e:
            raise ConvertError(tr("err_ref_unreadable", e))
        meta = {m.group(1): xml_unescape(m.group(2)).strip()
                for m in re.finditer(r'<metadata\s+name="([^"]+)"\s*>(.*?)</metadata>', main[:200000], re.S)}
        app = meta.get("Application", "")
        tag = meta.get("OrcaSlicer") or ""
        if not is_orca_file(app, tag):
            raise ConvertError(tr("err_ref_not_orca", app or tr("unknown")))
        if not tag and app.startswith("OrcaSlicer-"):
            tag = app[len("OrcaSlicer-"):]      # anciennes versions : pas d'etiquette a part
        return cls(cfg, app, tag or None, source=source)

    def to_json(self):
        d = {"config": self.config, "application": self.application, "orca_tag": self.orca_tag,
             "captured_at": self.captured_at, "source": self.source}
        if self.edited_at:
            d["edited_at"] = self.edited_at
        return d

    @classmethod
    def from_json(cls, d):
        t = cls(d["config"], d.get("application", ""), d.get("orca_tag"), d.get("captured_at"), d.get("source", ""))
        try:
            t.edited_at = float(d["edited_at"]) if d.get("edited_at") else None
        except (TypeError, ValueError):
            t.edited_at = None
        return t

    @property
    def filament_total(self):
        """Nombre de filaments du projet de reference, couleurs melangees comprises."""
        return len(_cfg_list(self.config, "filament_colour")) or len(_cfg_list(self.config, "filament_settings_id"))

    @property
    def slot_count(self):
        """Cases de vrais filaments (les couleurs melangees d'Orca sont a la fin et ne comptent pas)."""
        n = self.filament_total
        mixed = _cfg_list(self.config, "filament_mixed_components")
        flags = _cfg_list(self.config, "filament_is_mixed")
        k = 0
        while k < n and not (k < len(mixed) and mixed[k].strip()) and not (k < len(flags) and flags[k].strip() in ("1", "true")):
            k += 1
        return max(1, k)

    # ---- l'imprimante
    @property
    def model(self):
        """Modele de l'imprimante : « Snapmaker U1 », « Bambu Lab P1S »..."""
        return printer_model_name(self.config)

    @property
    def key(self):
        """Cle de l'imprimante (une par modele) : les reglages sont memorises par imprimante."""
        return printer_key(self.model) or "?"

    @property
    def short(self):
        """Nom de l'imprimante sans sa marque : « U1 », « P1S », « Kobra S1 »..."""
        return printer_short(self.model)

    @property
    def nozzle_count(self):
        return len(_cfg_list(self.config, "nozzle_diameter")) or (4 if is_u1(self.model) else 1)

    @property
    def kind(self):
        """« tools », « box », « multi » ou « single » (voir printer_kind)."""
        return printer_kind(self.config, self.slot_count)

    @property
    def head_count(self):
        """Cases qu'Orca garde au moins : une par tete d'un changeur d'outils (4 sur la U1), sinon une."""
        return self.nozzle_count if self.kind == "tools" else 1

    @property
    def positions(self):
        """Places ou les couleurs du modele vont de preference (celle dont la bobine actuelle est la plus
        proche) : les tetes d'un changeur d'outils, sinon les emplacements de ta boite (tes filaments)."""
        return self.nozzle_count if self.kind == "tools" else self.slot_count

    @property
    def capacity(self):
        """Filaments que l'imprimante tient a la fois : ses tetes, sinon les filaments de tes reglages."""
        k = self.kind
        return self.nozzle_count if k == "tools" else (1 if k == "single" else self.slot_count)

    def usable(self):
        """Imprimante a filament connue (pas une imprimante resine)."""
        return _cfg_str(self.config, "printer_technology", "FFF").strip().upper() != "SLA" and bool(self.model)

    def printer_info(self):
        """L'imprimante, pour l'interface."""
        return {"short": self.short, "model": self.model, "key": self.key, "kind": self.kind, "u1": is_u1(self.model),
                "heads": self.nozzle_count, "positions": self.positions, "capacity": self.capacity}

    @property
    def profiles(self):
        """Profils de filament proposes pour les couleurs du modele : les cases des reglages, puis les
        prereglages de l'utilisateur (avec leur couleur par defaut s'ils en ont une)."""
        out = []
        for i, (c, t) in enumerate(zip(self.slot_colors, self.slot_types)):
            out.append({"n": i + 1, "color": c, "fill": c, "cname": color_name(c), "type": t or "?", "base": base_type(t),
                        "name": self.profile(i)[0], "group": "slot",
                        "user": bool(getattr(self.slot_presets.get(i), "user", False))})
        for p in self.presets:
            c = p.color
            out.append({"n": None, "color": c, "fill": c or self.slot_colors[self.closest_slot(p)],
                        "cname": color_name(c) if c else "", "type": p.type or "?",
                        "base": base_type(p.type), "name": p.name,
                        "group": "other" if p.other else ("system" if p.system else "user"),
                        "vendor": p.vendor if p.system else ""})
        return out

    @property
    def slot_colors(self):
        return [norm_color(c) or "#808080" for c in _cfg_list(self.config, "filament_colour")[:self.slot_count]]

    @property
    def slot_types(self):
        t = _cfg_list(self.config, "filament_type")
        return [t[i] if i < len(t) else "" for i in range(self.slot_count)]

    @property
    def slot_names(self):
        t = _cfg_list(self.config, "filament_settings_id")
        return [t[i] if i < len(t) else "" for i in range(self.slot_count)]

    def bed_rect(self):
        return area_rect(_cfg_list(self.config, "printable_area")) or (0.0, 0.0, 270.0, 270.0)

    def summary(self):
        cfg = self.config
        nozzles = _cfg_list(cfg, "nozzle_diameter")
        flows = _cfg_list(cfg, "nozzle_volume_type")
        return {
            "printer": _cfg_str(cfg, "printer_settings_id"),
            "printer_model": _cfg_str(cfg, "printer_model"),
            "process": _cfg_str(cfg, "print_settings_id"),
            "bed_type": _cfg_str(cfg, "curr_bed_type"),
            "nozzles": nozzles,
            "flows": flows,
            "slots": [{"color": c, "cname": color_name(c) if c else "", "type": t, "name": strip_project_suffix(n)}
                      for c, t, n in zip(self.slot_colors, self.slot_types[:self.slot_count], self.slot_names[:self.slot_count])],
            "captured_at": self.captured_at,
            "app": self.application,
            "key": self.key,
            "model": self.model,
            "short": self.short,
            "kind": self.kind,
            "u1": is_u1(self.model),
            "heads": self.nozzle_count,
            "maps": _cfg_list(cfg, "filament_map")[:self.slot_count],
        }



# --------------------------------------------------------------------------- projets PrusaSlicer (Printables)
# Un projet PrusaSlicer est relu en memoire comme un projet Orca : chaque objet devient des
# sous-objets (un par volume, dans 3D/Objects/), ses reglages par objet et par volume vont dans
# model_settings.config, les couleurs des extrudeurs dans project_settings.config, la peinture
# (slic3rpe:mmu_segmentation, meme codage) devient paint_color. Ensuite, meme chemin que les autres.

_PRUSA_VOLUME_TYPES = {"ModelPart": "normal_part", "ParameterModifier": "modifier_part",
                       "NegativeVolume": "negative_part", "SupportBlocker": "support_blocker",
                       "SupportEnforcer": "support_enforcer"}
# reglages par objet ou par volume de PrusaSlicer repris (nom dans Orca) ; les anciens noms de
# filament par fonction (perimeter_extruder...) sont gardes, la conversion les renomme
_PRUSA_KEYS = {"layer_height": "layer_height", "perimeters": "wall_loops", "top_solid_layers": "top_shell_layers",
               "bottom_solid_layers": "bottom_shell_layers", "fill_density": "sparse_infill_density",
               "support_material": "enable_support", "brim_width": "brim_width",
               "wipe_into_infill": "flush_into_infill", "wipe_into_objects": "flush_into_objects"}
# types de code par hauteur : PrusaSlicer (0 couleur, 1 pause, 2 perso, 3 modele, 4 outil) -> Orca
_PRUSA_GCODE_TYPES = {0: 0, 1: 1, 2: 4, 3: 3, 4: 2}
_MODEL_HEAD = ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" '
               'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
               'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" '
               'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" requiredextensions="p">\n')
_RELS_3DMODEL = "http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"
_IDENTITY_3MF = "1 0 0 0 1 0 0 0 1 0 0 0"
_IDENTITY_MATRIX = "1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"


def parse_prusa_config(text):
    """Metadata/Slic3r_PE.config (lignes « ; cle = valeur ») -> {cle: valeur ecrite}."""
    cfg = {}
    for line in text.splitlines():
        m = re.match(r";\s*([A-Za-z0-9_]+)\s*=\s?(.*)$", line)
        if m:
            cfg[m.group(1)] = m.group(2).rstrip("\r")
    return cfg


def prusa_list(value):
    """Valeur de liste de PrusaSlicer -> textes : « a;b », « "a b";c » ou « 0.4,0.4 »."""
    v = (value or "").strip()
    if not v:
        return []
    if ";" not in v and '"' not in v:
        return [x.strip() for x in v.split(",")]
    out, cur, quoted, i = [], [], False, 0
    while i < len(v):
        c = v[i]
        if quoted:
            if c == "\\" and i + 1 < len(v):
                cur.append(v[i + 1])
                i += 2
                continue
            if c == '"':
                quoted = False
            else:
                cur.append(c)
        elif c == '"':
            quoted = True
        elif c == ";":
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(c)
        i += 1
    out.append("".join(cur).strip())
    return out


def prusa_colours(pcfg):
    """Couleur de chaque extrudeur telle que PrusaSlicer la montre : celle de l'extrudeur si elle est
    donnee, sinon celle du filament."""
    ecol, fcol = prusa_list(pcfg.get("extruder_colour")), prusa_list(pcfg.get("filament_colour"))
    n = max(len(ecol), len(fcol), len(prusa_list(pcfg.get("nozzle_diameter"))), 1)
    out = []
    for i in range(n):
        c = norm_color(ecol[i]) if i < len(ecol) else None
        out.append(c or (norm_color(fcol[i]) if i < len(fcol) else None) or "#808080")
    return out


def _prusa_project_config(pcfg):
    """Reglages du projet PrusaSlicer, avec les noms d'Orca, pour l'analyse (couleurs, matieres,
    plateau, tour d'essuyage, supports de l'auteur)."""
    colours = prusa_colours(pcfg)
    n = len(colours)

    def per_ext(key, default=""):
        vals = prusa_list(pcfg.get(key))
        return [vals[i] if i < len(vals) else (vals[-1] if vals else default) for i in range(n)]
    printer = prusa_list(pcfg.get("printer_settings_id"))
    cfg = {"filament_colour": colours, "filament_type": per_ext("filament_type", "PLA"),
           "filament_settings_id": per_ext("filament_settings_id"), "filament_vendor": per_ext("filament_vendor"),
           "nozzle_diameter": per_ext("nozzle_diameter", "0.4"),
           "printable_area": prusa_list(pcfg.get("bed_shape")) or ["0x0", "250x0", "250x210", "0x210"],
           "printer_model": pcfg.get("printer_model", ""), "printer_settings_id": printer[0] if printer else "",
           "wipe_tower_x": [pcfg.get("wipe_tower_x") or "170"], "wipe_tower_y": [pcfg.get("wipe_tower_y") or "140"]}
    if "support_material" in pcfg:
        cfg["enable_support"] = "1" if pcfg["support_material"] in ("1", "true") else "0"
        style = pcfg.get("support_material_style", "")
        auto = pcfg.get("support_material_auto", "1") in ("1", "true")
        cfg["support_type"] = ("tree" if style == "organic" else "normal") + ("(auto)" if auto else "(manual)")
        for a, b in (("support_material_extruder", "support_filament"),
                     ("support_material_interface_extruder", "support_interface_filament"),
                     ("support_material_contact_distance", "support_top_z_distance"),
                     ("support_material_interface_layers", "support_interface_top_layers"),
                     ("support_material_buildplate_only", "support_on_build_plate_only"),
                     ("raft_layers", "raft_layers")):
            if pcfg.get(a) not in (None, ""):
                cfg[b] = pcfg[a]
    return cfg


def _compose_tf(c, t):
    """Transformation c (composant) puis t (instance), au format du 3MF (vecteurs lignes)."""
    r = [[sum(c[3 * i + k] * t[3 * k + j] for k in range(3)) for j in range(3)] for i in range(3)]
    tr_ = [sum(c[9 + k] * t[3 * k + j] for k in range(3)) + t[9 + j] for j in range(3)]
    return tuple(r[0] + r[1] + r[2] + tr_)


def _prusa_meta(elem):
    return {md.get("key"): md.get("value", "") for md in elem.findall("metadata") if md.get("key")}


def _settings_elems(parent, meta, dropped, is_object):
    """Metadonnees d'un objet ou d'un volume de PrusaSlicer -> celles d'Orca (model_settings.config)."""
    if meta.get("name"):
        ET.SubElement(parent, "metadata", key="name", value=meta["name"])
    ext = _int(meta.get("extruder"), 0)
    if is_object or ext >= 1:
        ET.SubElement(parent, "metadata", key="extruder", value=str(max(1, ext)))
    for key, value in meta.items():
        if key in ("name", "extruder", "volume_type", "modifier", "matrix") or key.startswith("source_"):
            continue
        if key in FILAMENT_KEYS_LEGACY or key in FILAMENT_KEYS_NEW:
            ET.SubElement(parent, "metadata", key=key, value=value)
        elif key in _PRUSA_KEYS:
            ET.SubElement(parent, "metadata", key=_PRUSA_KEYS[key], value=value)
        else:
            dropped.add(key)


def _split_mesh(block, ranges):
    """Maillage d'un objet PrusaSlicer (tous ses volumes) -> un maillage par volume (first, last : rang
    des triangles), les sommets renumerotes. Retourne les textes <mesh>...</mesh>."""
    v0, v1 = block.find("<vertices"), block.find("</vertices>")
    t0, t1 = block.find("<triangles"), block.find("</triangles>")
    verts = re.findall(r"<vertex\b[^>]*/>", block[v0:v1])
    tris = re.findall(r"<triangle\b[^>]*/>", block[t0:t1])
    out = []
    for first, last in ranges:
        part = tris[first:last + 1]
        idx = [tuple(int(x) for x in re.findall(r'\bv[123]="(\d+)"', t)) for t in part]
        lo = min(min(i) for i in idx) if idx else 0
        hi = max(max(i) for i in idx) if idx else -1
        lines = ['<mesh>\n<vertices>\n', "\n".join(verts[lo:hi + 1]), '\n</vertices>\n<triangles>\n']
        new = []
        for t, (a, b, c) in zip(part, idx):
            rest = re.sub(r'\s*\bv[123]="\d+"', "", t[len("<triangle"):])
            new.append('<triangle v1="%d" v2="%d" v3="%d"%s' % (a - lo, b - lo, c - lo, rest))
        lines += ["\n".join(new), "\n</triangles>\n</mesh>"]
        out.append("".join(lines))
    return out


def _rename_paint(text):
    return (text.replace(" slic3rpe:mmu_segmentation=", " paint_color=")
            .replace(" slic3rpe:custom_supports=", " paint_supports=")
            .replace(" slic3rpe:custom_seam=", " paint_seam="))


def _prusa_gcodes(data):
    """Prusa_Slicer_custom_gcode_per_print_z.xml -> custom_gcode_per_layer.xml d'Orca (plaque 1)."""
    try:
        root = _xml_root(data)
    except ET.ParseError:
        return None
    out = ET.Element("custom_gcodes_per_layer")
    plate = ET.SubElement(out, "plate")
    ET.SubElement(plate, "plate_info", id="1")
    for code in root.findall("code"):
        gcode = code.get("gcode", "")
        if code.get("type") is not None:
            kind = _PRUSA_GCODE_TYPES.get(_int(code.get("type"), 2), 4)
        else:
            kind = 0 if gcode == "M600" else 1 if gcode == "M601" else 2 if gcode == "tool_change" else 4
        ET.SubElement(plate, "layer", top_z=code.get("print_z", "0"), type=str(kind),
                      extruder=code.get("extruder", "1"), color=code.get("color", ""), extra=code.get("extra", ""),
                      gcode=gcode)
    mode = root.find("mode")
    ET.SubElement(plate, "mode", value=mode.get("value", "MultiAsSingle") if mode is not None else "MultiAsSingle")
    return _xml_bytes(out)


def _prusa_ranges(data):
    """Prusa_Slicer_layer_config_ranges.xml -> layer_config_ranges.xml d'Orca (extrudeur, hauteur)."""
    try:
        root = _xml_root(data)
    except ET.ParseError:
        return None
    for rng in root.iter("range"):
        for opt in list(rng.findall("option")):
            if opt.get("opt_key") not in ("extruder", "layer_height"):
                rng.remove(opt)
    return _xml_bytes(root)


def prusa_to_orca(zf, names):
    """Projet PrusaSlicer -> le meme projet ecrit comme un projet Orca (octets d'un zip), et les
    alertes. ConvertError s'il n'est pas lisible (ou pour une imprimante resine)."""
    nameset = set(names)
    pcfg = parse_prusa_config(zf.read(PRUSA_CFG).decode("utf-8", "replace"))
    if pcfg.get("printer_technology", "FFF").upper() == "SLA":
        raise ConvertError(tr("err_prusa_sla"))
    main_name = MAIN_MODEL if MAIN_MODEL in nameset else next(
        (n for n in names if n.lower().endswith(".model") and n.lower().startswith("3d/")), None)
    if not main_name:
        raise ConvertError(tr("err_no_model"))
    main = zf.read(main_name).decode("utf-8", "replace")
    pobjs = {}
    if PRUSA_MODEL_CFG in nameset:
        try:
            for oe in _xml_root(zf.read(PRUSA_MODEL_CFG)).findall("object"):
                pobjs[oe.get("id")] = oe
        except ET.ParseError:
            pobjs = {}
    warnings, dropped = [], set()
    files, tops, rels = {}, [], []
    mcfg = ET.Element("config")
    res0 = main.find("<resources")
    # objets : ceux qui ont un maillage, et les alias (instances suivantes d'un objet : un composant
    # vers le premier, que PrusaSlicer ecrit pour chaque instance en plus)
    found, alias = [], {}
    rx_obj, pos = re.compile(r"<object\b([^>]*)>"), max(res0, 0)
    while True:
        m = rx_obj.search(main, pos)
        if m is None:
            break
        end = main.find("</object>", m.end())
        if end < 0:
            break
        pos = end + len("</object>")
        a = tag_attrs(m.group(1))
        if a.get("id") is None:
            continue
        if main.find("<mesh", m.end(), end) >= 0:
            found.append((a, m.end(), end))
            continue
        c = re.search(r"<component\b([^>]*)/?>", main[m.end():end])
        if c:
            ca = tag_attrs(c.group(1))
            alias[a["id"]] = (ca.get("objectid"), parse_transform(ca.get("transform")))
    # numeros des sous-objets : uniques dans tout le projet (Orca partage le maillage de deux
    # sous-objets de meme numero)
    next_id = max([_int(a.get("id"), 0) for a, _b, _e in found] + [_int(k, 0) for k in alias] + [0]) + 1
    for a, b0, b1 in found:
        oid = a["id"]
        body = main[b0:b1]
        mb0, mb1 = body.find("<mesh"), body.rfind("</mesh>")
        if mb0 < 0 or mb1 < 0:
            continue
        block = body[mb0:mb1 + len("</mesh>")]
        po = pobjs.get(oid)
        vols = []
        if po is not None:
            for ve in po.findall("volume"):
                vols.append((_int(ve.get("firstid"), 0), _int(ve.get("lastid"), -1), _prusa_meta(ve)))
        vols.sort(key=lambda v: v[0])
        n_tri = block.count("<triangle ")
        if not vols or len(vols) == 1 and vols[0][0] == 0 and vols[0][1] in (-1, n_tri - 1):
            meshes = [block]
            vols = [(0, n_tri - 1, vols[0][2] if vols else {})]
        else:
            meshes = _split_mesh(block, [(v[0], v[1]) for v in vols])
        sub = "3D/Objects/object_%s.model" % oid
        ids = list(range(next_id, next_id + len(meshes)))
        next_id += len(meshes)
        objs_text = [' <object id="%d" type="model">\n%s\n </object>' % (i, mesh) for i, mesh in zip(ids, meshes)]
        files[sub] = (_MODEL_HEAD + ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n <resources>\n'
                      + _rename_paint("\n".join(objs_text)) + '\n </resources>\n <build/>\n</model>\n').encode("utf-8")
        rels.append(sub)
        comps = "".join('    <component p:path="/%s" objectid="%d" transform="%s"/>\n' % (sub, i, _IDENTITY_3MF)
                        for i in ids)
        tops.append('  <object id="%s" type="model">\n   <components>\n%s   </components>\n  </object>' % (oid, comps))
        oe = ET.SubElement(mcfg, "object", id=oid)
        ometa = _prusa_meta(po) if po is not None else {}
        if not ometa.get("name"):
            ometa["name"] = a.get("name") or "Object %s" % oid
        _settings_elems(oe, ometa, dropped, True)
        for i, (_f, _l, vm) in zip(ids, vols):
            subtype = _PRUSA_VOLUME_TYPES.get(vm.get("volume_type"), "modifier_part" if vm.get("modifier") == "1" else "normal_part")
            pe = ET.SubElement(oe, "part", id=str(i), subtype=subtype)
            _settings_elems(pe, vm, dropped, False)
            ET.SubElement(pe, "metadata", key="matrix", value=_IDENTITY_MATRIX)
    if not tops:
        raise ConvertError(tr("err_no_part"))
    # modele principal : metadonnees de PrusaSlicer (sauf les siennes), objets a composants, construction
    head = main[:res0 if res0 > 0 else 0]
    meta = "".join(" %s\n" % x for x in re.findall(r'<metadata\s+name="[^"]+"[^>]*>.*?</metadata>', head, re.S)
                   if 'name="slic3rpe:' not in x)
    b0, b1 = main.find("<build"), main.find("</build>")
    build = main[b0:b1 + len("</build>")] if b0 >= 0 and b1 > b0 else "<build/>"
    if alias:
        def item(mi):
            ia = tag_attrs(mi.group(1))
            target = alias.get(ia.get("objectid"))
            if target is None:
                return mi.group(0)
            tf = _compose_tf(target[1], parse_transform(ia.get("transform")))
            return '<item objectid="%s" transform="%s" printable="%s"/>' % (
                target[0], format_transform(tf), ia.get("printable", "1"))
        build = re.sub(r"<item\b([^>]*?)/?>(?:\s*</item>)?", item, build)
    files[MAIN_MODEL] = (_MODEL_HEAD + meta + ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n <resources>\n'
                         + "\n".join(tops) + '\n </resources>\n ' + build + '\n</model>\n').encode("utf-8")
    files[MAIN_RELS] = ('<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
                        + "".join(' <Relationship Target="/%s" Id="rel-%d" Type="%s"/>\n' % (r, i + 1, _RELS_3DMODEL)
                                  for i, r in enumerate(rels))
                        + '</Relationships>\n').encode("utf-8")
    files[PROJECT_CFG] = json.dumps(_prusa_project_config(pcfg), indent=1).encode("utf-8")
    files[MODEL_CFG] = _xml_bytes(mcfg)
    if PRUSA_GCODE in nameset:
        g = _prusa_gcodes(zf.read(PRUSA_GCODE))
        if g:
            files[CUSTOM_GCODE] = g
    if PRUSA_RANGES in nameset:
        r = _prusa_ranges(zf.read(PRUSA_RANGES))
        if r:
            files[LAYER_RANGES] = r
    if PRUSA_HEIGHTS in nameset:
        files[LAYER_HEIGHTS] = zf.read(PRUSA_HEIGHTS)
    if dropped:
        warnings.append(tr("w_prusa_keys", ", ".join(sorted(dropped)[:6]) + ("…" if len(dropped) > 6 else "")))
    keep = [n for n in names if n not in files and n != main_name and not n.startswith("Metadata/Slic3r_PE")
            and not n.startswith("Metadata/Prusa_Slicer")]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as out:
        for n in keep:
            out.writestr(n, zf.read(n))
        for n, d in files.items():
            out.writestr(n, d)
    return buf.getvalue(), warnings


# --------------------------------------------------------------------------- 3MF bruts en couleurs (CAO)
# Un 3MF sans reglages (Fusion, Onshape, 3D Builder...) peut avoir des couleurs (extension Materials
# du 3MF : <m:colorgroup>, <basematerials>), par objet (pid / pindex) ou par triangle (pid / p1).
# Chaque couleur devient un filament ; la couleur d'un objet, son filament ; un triangle d'une autre
# couleur, de la peinture.

_RE_GROUP = re.compile(r"<((?:\w+:)?colorgroup|basematerials)\b([^>]*)>(.*?)</\1>", re.S)
_RE_GROUP_ITEM = re.compile(r"<(?:\w+:)?(?:color|base)\b([^>]*)/?>")


def _tri_color(palette, ta, opid, opidx):
    """Couleur d'un triangle : la sienne (pid, p1), sinon celle de son objet (pid, pindex)."""
    pid = ta.get("pid") or opid
    if pid is None:
        return None
    idx = _int(ta["p1"], 0) if "p1" in ta else (0 if ta.get("pid") else opidx)
    return palette.get((pid, idx))


def plain_colors_to_orca(zf, names):
    """3MF sans reglages : octets d'un zip ou ses couleurs sont des filaments (project_settings,
    model_settings, peinture), ou None s'il n'a pas de couleurs."""
    main_name = MAIN_MODEL if MAIN_MODEL in names else next(
        (n for n in names if n.lower().endswith(".model") and n.lower().startswith("3d/")), None)
    if not main_name:
        return None
    try:
        main = zf.read(main_name).decode("utf-8", "replace")
    except KeyError:
        return None
    palette = {}
    for m in _RE_GROUP.finditer(main):
        gid = tag_attrs(m.group(2)).get("id")
        for k, it in enumerate(_RE_GROUP_ITEM.finditer(m.group(3))):
            a = tag_attrs(it.group(1))
            c = norm_color(a.get("color") or a.get("displaycolor") or "")
            if gid is not None and c:
                palette[(gid, k)] = c
    if not palette:
        return None
    order = []                                  # couleurs dans l'ordre ou elles servent

    def num(color):
        if color not in order:
            order.append(color)
        return order.index(color) + 1
    b0 = main.find("<build")
    built = [tag_attrs(x).get("objectid") for x in re.findall(r"<item\b([^>]*?)/?>", main[b0:] if b0 >= 0 else "")]
    rx_obj, rx_tri = re.compile(r"<object\b([^>]*)>"), re.compile(r"<triangle\b([^>]*)/>")
    objects, pieces, pos = {}, [], 0
    while True:
        m = rx_obj.search(main, pos)
        if m is None:
            break
        end = main.find("</object>", m.end())
        if end < 0:
            break
        pos = end + len("</object>")
        a = tag_attrs(m.group(1))
        oid, opid, opidx = a.get("id"), a.get("pid"), _int(a.get("pindex"), 0)
        if oid is None:
            continue

        default = palette.get((opid, opidx)) if opid else None
        body = main[m.end():end]
        t0, t1 = body.find("<triangles"), body.find("</triangles>")
        colors = []
        if t0 >= 0 and t1 > t0:
            colors = [_tri_color(palette, tag_attrs(t.group(1)), opid, opidx) for t in rx_tri.finditer(body, t0, t1)]
        if default is None:
            seen = [c for c in colors if c]
            default = max(set(seen), key=seen.count) if seen else None
        comps = [tag_attrs(c.group(1)) for c in re.finditer(r"<component\b([^>]*)/?>", body)]
        objects[oid] = {"name": a.get("name") or "", "color": default,
                        "comps": [c.get("objectid") for c in comps if not (c.get("p:path") or c.get("path"))]}
        if default is not None and any(c and c != default for c in colors):
            pieces.append((m.end() + t0, m.end() + t1, default, opid, opidx))
    used = [oid for oid in dict.fromkeys(built) if oid in objects]
    for oid in used:                            # numeros des filaments : dans l'ordre des objets
        o = objects[oid]
        for c in [o["color"]] + [objects[x]["color"] for x in o["comps"] if x in objects]:
            if c:
                num(c)
    if not order:
        return None
    # peinture des triangles d'une autre couleur que leur objet (attributs de couleur retires)
    out, last = [], 0
    for t0, t1, default, opid, opidx in pieces:
        ext = num(default)
        seg = main[t0:t1]
        parts, k = [], 0
        for mt in rx_tri.finditer(seg):
            parts.append(seg[k:mt.start()])
            ta = tag_attrs(mt.group(1))
            col = _tri_color(palette, ta, opid, opidx)
            rest = re.sub(r'\s*\b(?:pid|p1|p2|p3)="[^"]*"', "", mt.group(1))
            state = num(col) if col else ext
            parts.append("<triangle%s%s/>" % (rest, ' paint_color="%s"' % paint_leaf(state) if state != ext else ""))
            k = mt.end()
        parts.append(seg[k:])
        out.append(main[last:t0])
        out.append("".join(parts))
        last = t1
    out.append(main[last:])
    new_main = "".join(out)
    mcfg = ET.Element("config")
    for oid in used:
        o = objects[oid]
        oe = ET.SubElement(mcfg, "object", id=oid)
        ET.SubElement(oe, "metadata", key="name", value=o["name"] or "Object %s" % oid)
        first = o["color"] or next((objects[x]["color"] for x in o["comps"] if x in objects and objects[x]["color"]), None)
        ET.SubElement(oe, "metadata", key="extruder", value=str(num(first) if first else 1))
        for x in o["comps"]:
            c = objects.get(x, {}).get("color")
            pe = ET.SubElement(oe, "part", id=x, subtype="normal_part")
            ET.SubElement(pe, "metadata", key="name", value=objects.get(x, {}).get("name") or "Part %s" % x)
            if c:
                ET.SubElement(pe, "metadata", key="extruder", value=str(num(c)))
    cfg = {"filament_colour": list(order), "filament_type": [""] * len(order),
           "filament_settings_id": [""] * len(order)}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for n in names:
            if n != main_name:
                z.writestr(n, zf.read(n))
        z.writestr(main_name, new_main.encode("utf-8"))
        z.writestr(PROJECT_CFG, json.dumps(cfg).encode("utf-8"))
        z.writestr(MODEL_CFG, _xml_bytes(mcfg))
    return buf.getvalue()

# --------------------------------------------------------------------------- plan : couleurs -> filaments

def color_key(f):
    return "%s|%s" % (f["color"] or "?", f["base"])


def color_entries(src, plate_indices):
    """Couleurs utilisees par des plaques, dans l'ordre des filaments d'origine. Deux filaments
    identiques (meme couleur, meme matiere, meme profil) ne font qu'une couleur ; rien d'autre
    n'est regroupe."""
    used = set()
    for i in plate_indices:
        used |= src.plates[i].filaments
    entries, by_key = [], {}
    for idx in sorted(used):
        f = src.filament(idx)
        if f["color"]:
            key = (f["color"], (f["type"] or "").strip().upper(), (f["name"] or "").strip())
        else:
            key = ("?", idx)
        e = by_key.get(key)
        if e is None:
            e = {"src": [], "color": f["color"], "base": f["base"]}
            by_key[key] = e
            entries.append(e)
        e["src"].append(idx)
    return entries


def _slot_cost(entry, s, template):
    """Ecart entre une couleur du modele et la bobine actuelle de la case s."""
    cost = min(color_distance(entry["color"], template.slot_colors[s]), 60.0) if entry["color"] else 30.0
    if entry["base"] != "?" and base_type(template.slot_types[s]) not in (entry["base"], "?"):
        cost += 40.0
    return cost


def order_entries(entries, template):
    """Place les couleurs : celles qui ressemblent le plus aux bobines de tes places (les tetes d'un
    changeur d'outils, 1 a 4 sur la U1 ; les emplacements de la boite d'une imprimante a une buse)
    prennent leurs cases, les autres suivent dans l'ordre d'origine. Retourne une liste (une entree ou
    None pour une case qui ne sert pas) d'au moins une case par tete."""
    heads = max(1, template.head_count)
    reach = min(max(1, template.positions), template.slot_count)
    n = len(entries)
    layout = [None] * max(n, heads, reach)
    if n == 0:
        return layout
    cost = [[_slot_cost(e, s, template) for s in range(reach)] for e in entries]
    best = None
    if n <= reach:
        # chaque couleur choisit sa case
        for perm in itertools.permutations(range(reach), n):
            c = sum(cost[i][s] for i, s in enumerate(perm)) + 0.001 * sum(perm)
            if best is None or c < best[0]:
                best = (c, {s: i for i, s in enumerate(perm)})
    elif math.perm(n, reach) <= 200000:
        # chaque case choisit sa couleur
        for perm in itertools.permutations(range(n), reach):
            c = sum(cost[i][s] for s, i in enumerate(perm)) + 0.001 * sum(perm)
            if best is None or c < best[0]:
                best = (c, {s: i for s, i in enumerate(perm)})
    else:
        taken = {}
        for s in range(reach):
            i = min((i for i in range(n) if i not in taken.values()), key=lambda i: (cost[i][s], i))
            taken[s] = i
        best = (0.0, taken)
    placed = best[1]
    for s, i in placed.items():
        layout[s] = entries[i]
    rest = [e for i, e in enumerate(entries) if i not in placed.values()]
    pos = reach
    for e in rest:
        while layout[pos] is not None:
            pos += 1
        layout[pos] = e
    # pas de case libre au bout, sauf celles des tetes (Orca les garde)
    while len(layout) > max(heads, n) and layout[-1] is None:
        layout.pop()
    return layout


def default_profile(entry, s, template):
    """Profil propose pour la couleur placee en case s : celui de la case s s'il est de la bonne
    matiere, sinon le plus proche parmi tes cases et tes prereglages : meme matiere d'abord, puis
    couleur la plus proche (un prereglage sans couleur passe apres ceux qui en ont une)."""
    k = template.slot_count
    types = [base_type(t) for t in template.slot_types]
    want = entry["base"] if entry else "?"
    if s < k and (want == "?" or types[s] in (want, "?")):
        return s
    cands = [(t, types[t], template.slot_colors[t]) for t in range(k)]
    # un prereglage systeme d'Orca n'est choisi d'office que pour une matiere qu'aucun de tes profils n'a
    cands += [(k + i, base_type(p.type), p.color) for i, p in enumerate(template.presets)
              if not p.other and (not p.system or base_type(p.type) in template.missing)]
    color = entry["color"] if entry else None

    def cost(c):
        idx, typ, col = c
        mismatch = not (want == "?" or typ in (want, "?"))
        p = template.presets[idx - k] if idx >= k else None
        if p is not None and p.system:          # le meilleur pour la matiere, sa couleur ne compte pas
            return (mismatch, 1000.0, True, 10 ** 6 + template.system_rank.get(p.name, 10 ** 5))
        if color and col:
            d = color_distance(color, col)
        else:
            d = 0.0 if not color else 1000.0
        return (mismatch, d, idx >= k, idx)
    if s < k and not any(not cost(c)[0] for c in cands):
        return s
    return min(cands, key=cost)[0]


def plan_file(src, template, plate_indices, choices=None, one_color=False):
    """Plan d'un fichier converti : une case par couleur utilisee (au moins une par tete). Le profil
    propose d'office (auto) laisse la place a celui que tu avais choisi pour cette couleur (mem).
    one_color : toutes les couleurs sur une seule case (une imprimante a une bobine)."""
    entries = color_entries(src, plate_indices)
    if one_color and len(entries) > 1:
        entries = [{"src": [i for e in entries for i in e["src"]], "color": entries[0]["color"],
                    "base": entries[0]["base"], "merged": len(entries)}]
    layout = order_entries(entries, template)
    k = template.slot_count
    slots = []
    for s, e in enumerate(layout):
        if e is None:
            slots.append({"src": [], "base": s if s < k else 0})
            continue
        auto = default_profile(e, s, template)
        slot = {"src": list(e["src"]), "base": auto, "auto": auto}
        if e.get("merged"):
            slot.update(auto=None, merged=e["merged"])     # pas de memoire des choix pour ce melange
        mem = template.profile_index(remembered(choices, e), e["base"]) if choices and not e.get("merged") else None
        if mem is not None:
            slot["base"] = slot["mem"] = mem
        slots.append(slot)
    return {"plates": list(plate_indices), "slots": slots}


def make_plan(src, template, one_per_plate=False, choices=None, one_color=False):
    """Fichiers a produire : un seul avec toutes les plaques, ou un par plaque."""
    plates = [p.index for p in src.plates if p.instances]
    groups = [[i] for i in plates] if one_per_plate else [plates]
    return [plan_file(src, template, g, choices, one_color) for g in groups if g]


# --------------------------------------------------------------------------- memoire des choix

CHOICES_MAX = 300           # couleurs retenues au plus (les plus anciennes partent)
CHOICE_NEAR = 6.0           # ecart (Delta E) pour reconnaitre une couleur presque identique


def choice_key(f):
    """Cle de la memoire des choix : matiere et couleur d'un filament du modele (None sans couleur)."""
    if not f or not f.get("color"):
        return None
    return "%s|%s" % (f.get("base") or "?", str(f["color"]).upper())


def remembered(choices, entry):
    """Profil choisi la derniere fois pour cette couleur : meme matiere, couleur identique, sinon tres
    proche. None s'il n'y en a pas."""
    key = choice_key(entry)
    if not key or not choices:
        return None
    hit = choices.get(key)
    if isinstance(hit, dict) and hit.get("name"):
        return hit["name"]
    base, color = key.split("|", 1)
    best = None
    for k, v in choices.items():
        b, _, c = k.partition("|")
        if b != base or not isinstance(v, dict) or not v.get("name") or not norm_color(c):
            continue
        d = color_distance(color, c)
        if d <= CHOICE_NEAR and (best is None or d < best[0]):
            best = (d, v["name"])
    return best[1] if best else None


def learn_choices(choices, src, template, files, analysed):
    """Memoire des choix apres une conversion : un profil change a la main pour une couleur du modele est
    retenu ; revenir au profil propose d'office l'oublie. Retourne True si elle a change."""
    changed = False
    for fi, f in enumerate(files or []):
        if fi >= len(analysed or []):
            break
        auto = {tuple(s.get("src") or []): s.get("auto") for s in analysed[fi].get("slots") or [] if s.get("src")}
        for s in f.get("slots") or []:
            srcs = tuple(_int(x, 0) for x in s.get("src") or [])
            if not srcs or auto.get(srcs) is None or s.get("mix"):
                continue
            key = choice_key(src.filament(srcs[0]))
            if key is None:
                continue
            base = _int(s.get("base"), -1)
            if base == auto[srcs]:
                if key in choices:
                    del choices[key]
                    changed = True
            elif 0 <= base < template.slot_count + len(template.presets):
                name = template.profile(base)[0]
                if name and (choices.get(key) or {}).get("name") != name:
                    choices[key] = {"name": name, "t": time.time()}
                    changed = True
    return changed


def carry_choices(old_files, old_profiles, profiles, files):
    """Choix faits a la main (profils, couleurs choisies, couleurs en plus) reportes sur une nouvelle
    analyse du meme 3MF : garder ou non les supports de l'auteur change les filaments, pas tes choix.
    old_profiles : (nom, groupe) de chaque profil de l'analyse d'avant."""
    names = [(p["name"], p["group"]) for p in profiles]

    def base_of(b):
        b = _int(b, -1)
        if not 0 <= b < len(old_profiles or []):
            return None
        key = tuple(old_profiles[b])
        return names.index(key) if key in names else None

    def pick_of(o, base, model):
        c = norm_color(o.get("color") or "")
        if not c or model:
            return c
        p = profiles[base] if 0 <= base < len(profiles) else {}
        own = norm_color(p.get("color") or "") if p.get("group") != "slot" else None
        return None if own == c else c              # couleur du profil : pas un choix
    by_src = {}
    for f in old_files or []:
        for s in f.get("slots") or []:
            src = tuple(_int(x, 0) for x in s.get("src") or [])
            if src:
                by_src.setdefault(src, s)
    for fi, f in enumerate(files):
        old = (old_files[fi].get("slots") or []) if fi < len(old_files or []) else []
        for si, s in enumerate(f["slots"]):
            if s["src"]:
                o = by_src.get(tuple(s["src"]))
            else:
                o = old[si] if si < len(old) and not old[si].get("src") and not old[si].get("extra") else None
            if not o:
                continue
            b = base_of(o.get("base"))
            if b is not None:
                s["base"] = b
            c = pick_of(o, s["base"], bool(s["src"]))
            if c:
                s["pick"] = c
        for o in old:
            if o.get("extra") and len(f["slots"]) < MAX_PAINT_FILAMENTS:
                b = base_of(o.get("base"))
                b = 0 if b is None else b
                f["slots"].append({"n": len(f["slots"]) + 1, "src": [], "base": b, "pad": False, "extra": True,
                                   "pick": pick_of(o, b, False)})


def missing_materials(src, template):
    """Matieres du modele qu'aucun de tes profils n'a (ni tes cases, ni tes prereglages)."""
    plates = [p.index for p in src.plates if p.instances]
    need = {e["base"] for e in color_entries(src, plates)} - {"?"}
    have = {base_type(t) for t in template.slot_types}
    have |= {base_type(p.type) for p in template.presets if not p.other and not p.system}
    if "?" in have:
        return set()
    return need - have


# --------------------------------------------------------------------------- supports de l'auteur

# Reglages de supports de l'auteur qu'on ne reprend pas : ils dependent de l'imprimante (largeur de
# ligne, vitesses, ventilation, filtration).
_SUPPORT_SKIP = {"support_line_width", "support_speed", "support_interface_speed", "support_air_filtration",
                 "support_chamber_temp_control", "support_material_interface_fan_speed", "support_multi_bed_types"}


def author_supports(src):
    """Supports du projet de l'auteur, s'il en a : {"on", "objects", "type", "filament", "interface"}."""
    cfg = src.config or {}
    on = _cfg_str(cfg, "enable_support") in ("1", "true")
    objs = any(str((o.keys or {}).get("enable_support", "")) in ("1", "true")
               for o in src.objects.values() if o.instances)
    if not on and not objs:
        return None
    return {"on": on, "objects": objs, "type": _cfg_str(cfg, "support_type"),
            "filament": _int(_cfg_str(cfg, "support_filament"), 0),
            "interface": _int(_cfg_str(cfg, "support_interface_filament"), 0)}


def supports_info(src, keep):
    """Ce que l'onglet et le panneau montrent des supports de l'auteur (None s'il n'en a pas)."""
    sup = author_supports(src)
    if not sup:
        return None
    desc = [tr("sup_tree" if (sup["type"] or "").lower().startswith("tree") else "sup_normal")] if sup["on"] else [tr("sup_objects")]
    for key, label in (("filament", "sup_fil"), ("interface", "sup_iface")):
        i = sup.get(key) or 0
        if i >= 1:
            f = src.filament(i)
            desc.append(tr(label, color_name(f["color"]), f["type"] or "?"))
    return {"keep": bool(keep), "desc": desc}


def copy_author_supports(src_cfg, cfg, mapping):
    """Reglages de supports de l'auteur dans les reglages du projet converti (filaments renumerotes)."""
    for key, value in (src_cfg or {}).items():
        if not isinstance(value, str) or key in _SUPPORT_SKIP or key not in cfg:
            continue
        if not (key in ("enable_support", "independent_support_layer_height")
                or key.startswith(("support_", "tree_support_", "raft_"))):
            continue
        if key in ("support_filament", "support_interface_filament"):
            v = _int(value, 0)
            value = str(mapping.get(v, 0)) if v >= 1 else "0"
        cfg[key] = value


# --------------------------------------------------------------------------- construction du 3MF converti

def _plate_shift(src, template, plate, dest_index, dest_cols):
    """Decalage (x, y) a ajouter aux pieces d'une plaque d'origine pour la poser sur la plaque
    dest_index du projet converti. Retourne (dx, dy, alerte ou None)."""
    sminx, sminy, smaxx, smaxy = src.bed_rect()
    dminx, dminy, dmaxx, dmaxy = template.bed_rect()
    sw, sd = smaxx - sminx, smaxy - sminy
    dw, dd = dmaxx - dminx, dmaxy - dminy
    sox, soy = src.plate_origin(plate.index)
    dox, doy = plate_origin(dest_index, dest_cols, dw, dd)
    content = None
    for inst in plate.instances:
        content = merge_bbox(content, inst.bbox)
    # position dans le plateau d'origine (coin du plateau = 0, 0)
    if content is not None:
        lx0, ly0 = content[0] - sox - sminx, content[1] - soy - sminy
        lx1, ly1 = content[3] - sox - sminx, content[4] - soy - sminy
    else:
        lx0 = ly0 = lx1 = ly1 = 0.0
    if abs(sw - dw) <= 1.0 and abs(sd - dd) <= 1.0:
        sx, sy = 0.0, 0.0                       # meme plateau : on garde la position
    else:
        sx, sy = (dw - sw) / 2.0, (dd - sd) / 2.0   # on garde la position par rapport au centre
    warn = None
    margin = 0.5
    if content is not None:
        if (lx1 - lx0) > dw + 0.01 or (ly1 - ly0) > dd + 0.01:
            warn = tr("w_too_big", lx1 - lx0, ly1 - ly0)
            sx = (dw - (lx1 + lx0)) / 2.0
            sy = (dd - (ly1 + ly0)) / 2.0
        elif lx0 + sx < margin or ly0 + sy < margin or lx1 + sx > dw - margin or ly1 + sy > dd - margin:
            sx = (dw - (lx1 + lx0)) / 2.0         # deborde : on centre le contenu
            sy = (dd - (ly1 + ly0)) / 2.0
    dx = dox + dminx + sx - (sox + sminx)
    dy = doy + dminy + sy - (soy + sminy)
    return dx, dy, sx, sy, warn


def _remap_value(key, value, mapping):
    """Renumerote un reglage de filament. Retourne (cle, valeur) a ecrire."""
    v = _int(value, 0)
    if key in FILAMENT_KEYS_LEGACY:
        new_key = FILAMENT_KEYS_LEGACY[key]
        if v <= 0 or (v == 1 and key in _LEGACY_ONE_IS_DEFAULT):
            return new_key, "0"
        return new_key, str(mapping.get(v, 1))
    if v <= 0:
        return key, str(v)
    return key, str(mapping.get(v, 1))


def _remap_metadata_elems(parent, mapping, extruder_default_one=False):
    for md in parent.findall("metadata"):
        key = md.get("key")
        if key == "extruder":
            v = _int(md.get("value"), 0)
            if v >= 1:
                md.set("value", str(mapping.get(v, 1)))
        elif key in FILAMENT_KEYS_NEW or key in FILAMENT_KEYS_LEGACY:
            new_key, new_val = _remap_value(key, md.get("value"), mapping)
            md.set("key", new_key)
            md.set("value", new_val)


_PLATE_KEYS_DROP = {"filament_map_mode", "filament_maps", "filament_volume_maps", "thumbnail_file",
                    "thumbnail_no_light_file", "top_file", "pick_file", "pattern_file", "pattern_bbox_file",
                    "gcode_file", "bed_type", "nozzle_diameters", "printer_model_id", "limit_filament_maps",
                    "first_layer_print_sequence", "other_layers_print_sequence",
                    "other_layers_print_sequence_nums"}


# Prefixes que les logiciels ecrivent sans les declarer : OrcaSlicer, Snapmaker Orca et PrusaSlicer rangent le
# texte modifiable et les formes SVG d'une piece en <slic3rpe:text> / <slic3rpe:shape> dans les reglages des
# objets, sans xmlns:slic3rpe. Leur lecteur XML ne s'en soucie pas ; celui de Python refusait le fichier
# entier, et les couleurs des pieces etaient perdues (corrige en 0.8.0).
_XML_PREFIX_URI = {"slic3rpe": "http://schemas.slic3r.org/3mf/2017/06"}


def _xml_root(data):
    """ET.fromstring qui accepte aussi les prefixes non declares : ils sont declares sur la racine avant la
    lecture, et _xml_bytes les reecrit avec le meme prefixe (plus leur declaration, qu'Orca ignore)."""
    try:
        return ET.fromstring(data)
    except ET.ParseError as e:
        if "unbound prefix" not in str(e):
            raise
        error = e
    text = data.decode("utf-8", "replace") if isinstance(data, (bytes, bytearray)) else data
    prefixes = set(re.findall(r"<\s*/?\s*([A-Za-z_][\w.-]*):[A-Za-z_]", text))
    prefixes |= set(re.findall(r"\s([A-Za-z_][\w.-]*):[A-Za-z_][\w.-]*\s*=", text))
    decl = ""
    for prefix in sorted(prefixes - {"xml", "xmlns"}):
        if re.search(r"\sxmlns:%s\s*=" % re.escape(prefix), text):
            continue
        uri = _XML_PREFIX_URI.get(prefix, "urn:munch3mf:" + prefix)
        try:
            ET.register_namespace(prefix, uri)
        except ValueError:
            pass
        decl += ' xmlns:%s="%s"' % (prefix, uri)
    start = re.search(r"<[A-Za-z_][\w.:-]*", text)
    if not decl or start is None:
        raise error
    return ET.fromstring((text[:start.end()] + decl + text[start.end():]).encode("utf-8"))


def _xml_bytes(root):
    ET.indent(root, space="  ")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8")


def _rewrite_main_model(src, text, drop_objs, keep_inst, shifts, template):
    """Fichier 3D/3dmodel.model : metadonnees, objets gardes, positions."""
    # metadonnees de l'application : celles de l'OrcaSlicer de l'utilisateur
    app_line = '<metadata name="Application">%s</metadata>' % xml_escape(template.application)
    pat_app = re.compile(r'<metadata\s+name="Application"\s*>.*?</metadata>', re.S)
    if pat_app.search(text):
        text = pat_app.sub(lambda m: app_line, text, count=1)
    else:
        text = re.sub(r"(<model\b[^>]*>)", lambda m: m.group(1) + "\n " + app_line, text, count=1)
    text = re.sub(r'[ \t]*<metadata\s+name="OrcaSlicer"\s*>.*?</metadata>[ \t]*\r?\n?', "", text, flags=re.S)
    if template.orca_tag:
        orca_line = '<metadata name="OrcaSlicer">%s</metadata>' % xml_escape(template.orca_tag)
        text = text.replace(app_line, app_line + "\n " + orca_line, 1)
    text = re.sub(r'[ \t]*<metadata\s+name="Thumbnail_(?:Middle|Small)"\s*>.*?</metadata>[ \t]*\r?\n?', "", text, flags=re.S)
    # objets de premier niveau dont aucune instance n'est gardee
    if drop_objs:
        def obj_sub(m):
            return "" if tag_attrs(m.group(1)).get("id") in drop_objs else m.group(0)
        text = re.sub(r"[ \t]*<object\b([^>]*)>.*?</object>[ \t]*\r?\n?", obj_sub, text, flags=re.S)
    # construction : instances gardees, deplacees sur leur nouvelle plaque
    b = text.find("<build")
    if b >= 0:
        e = text.find("</build>", b)
        end = e if e > 0 else len(text)
        section = text[b:end]
        counters = {}

        def item_sub(m):
            tag = m.group(1)
            a = tag_attrs(m.group(2))
            oid = a.get("objectid")
            obj = src.objects.get(oid)
            if obj is None:
                return m.group(0)
            i = counters.get(oid, 0)
            counters[oid] = i + 1
            if (oid, i) not in keep_inst or i >= len(obj.instances):
                return ""
            inst = obj.instances[i]
            dx, dy = shifts.get(inst.plate.index, (0.0, 0.0))
            t = list(inst.transform)
            t[9] += dx
            t[10] += dy
            new_tf = 'transform="%s"' % format_transform(t)
            if re.search(r'\btransform="[^"]*"', tag):
                new_tag = re.sub(r'\btransform="[^"]*"', lambda _: new_tf, tag, count=1)
            else:
                new_tag = tag.replace("<item", "<item " + new_tf, 1)
            return m.group(0).replace(tag, new_tag, 1)
        section = re.sub(r"[ \t]*(<item\b([^>]*?)(?:/>|>\s*</item>))[ \t]*\r?\n?", item_sub, section)
        text = text[:b] + section + text[end:]
    return text


def build_project_config(template, slots):
    """Reglages du projet converti, faits a partir de ceux de l'utilisateur. slots : une entree par
    filament du projet converti, {"base": case des reglages, "preset": prereglage d'Orca ou None,
    "color": couleur voulue ou None pour garder celle de la case}. Chaque reglage de filament vient
    du prereglage d'Orca s'il y en a un (avec ses variantes de buse, comme Orca l'ecrit dans un
    projet), sinon de la case de base (lignes de filament_self_index)."""
    cfg = json.loads(json.dumps(template.config))
    total = template.filament_total
    if not total or not slots:
        return cfg
    bases = [min(max(0, int(s["base"])), total - 1) for s in slots]
    presets = [s.get("preset") for s in slots]
    physical = template.slot_count
    self_index = [_int(x, 0) for x in _cfg_list(cfg, "filament_self_index")]
    rows_of = {}
    for r, fi in enumerate(self_index):
        rows_of.setdefault(fi - 1, []).append(r)
    n_rows = len(self_index) if self_index else total

    def rows(b):
        return rows_of.get(b) or [min(b, n_rows - 1)]

    # lignes de chaque filament : une par variante de buse du prereglage, sinon celles de la case
    counts = []
    for b, p in zip(bases, presets):
        pv = p.variants() if (p is not None and self_index) else []
        counts.append(len(pv) if pv else len(rows(b)))

    def is_text(values):
        return any(isinstance(x, str) and ("," in x or " " in x or "\n" in x) for x in values)

    def per_filament(key, values):
        out = []
        text = is_text(values)
        for b, p in zip(bases, presets):
            pv = p.values(key, text) if p is not None else None
            out.append(pv[0] if pv else values[b])
        return out

    def per_row(key, values):
        out = []
        text = is_text(values)
        for b, p, n in zip(bases, presets, counts):
            pv = p.values(key, text) if p is not None else None
            if pv:
                out.extend(pv[i] if i < len(pv) else pv[0] for i in range(n))
            else:
                rb = rows(b)
                out.extend(values[rb[min(i, len(rb) - 1)]] for i in range(n))
        return out

    special = set(FILAMENT_POSITION_KEYS) | set(FILAMENT_MIXED_DEFAULTS) | {
        "filament_self_index", "filament_colour", "filament_multi_colour", "filament_colour_type",
        "filament_settings_id", "filament_ids"}
    for key in list(cfg):
        v = cfg[key]
        if not isinstance(v, list) or key in special:
            continue
        if key not in FILAMENT_PRESET_KEYS and not key.startswith("filament_"):
            continue
        if self_index and len(v) == n_rows and (n_rows != total or key in FILAMENT_VARIANT_KEYS):
            cfg[key] = per_row(key, v)
        elif len(v) == total:
            cfg[key] = per_filament(key, v)
    # nom des profils (ceux d'Orca, sans nom de projet ajoute) et identifiant de filament
    names = _cfg_list(cfg, "filament_settings_id")
    if names:
        cfg["filament_settings_id"] = [
            p.name if p is not None else strip_project_suffix(names[b] if b < len(names) else "")
            for b, p in zip(bases, presets)]
    ids = cfg.get("filament_ids")
    if isinstance(ids, list) and len(ids) == total:
        cfg["filament_ids"] = [(p.scalar("filament_id") if p is not None and p.scalar("filament_id") is not None
                                else ids[b]) for b, p in zip(bases, presets)]
    if self_index:
        cfg["filament_self_index"] = [str(j + 1) for j, n in enumerate(counts) for _r in range(n)]
    # tete et buse prevues : celles de la case pour les premieres places, sinon celles du profil
    mixes = [s.get("mix") for s in slots]
    for key in FILAMENT_POSITION_KEYS:
        v = cfg.get(key)
        if isinstance(v, list) and len(v) == total:
            cfg[key] = [MIX_POSITION[key] if mixes[j] else v[j] if j < physical else v[b] for j, b in enumerate(bases)]
    # filaments melanges : les reglages d'Orca (les autres filaments a zero)
    for key, default in FILAMENT_MIXED_DEFAULTS.items():
        if isinstance(cfg.get(key), list) or any(mixes):
            cfg[key] = [mix_value(key, m) if m else default for m in mixes]
    # couleurs : celles du modele (format de l'utilisateur, avec ou sans transparence)
    colours = _cfg_list(template.config, "filament_colour")
    alpha = bool(colours) and all(len((c or "").strip().lstrip("#")) == 8 for c in colours)
    multi = _cfg_list(template.config, "filament_multi_colour")
    ctype = _cfg_list(template.config, "filament_colour_type")
    new_cols, new_multi, new_types = [], [], []
    for s, b in zip(slots, bases):
        col = s.get("color")
        if col:
            new_cols.append(col + ("FF" if alpha else ""))
            new_multi.append(col + ("FF" if alpha else ""))
            new_types.append("1")
        else:
            new_cols.append(colours[b] if b < len(colours) else "#FFFFFF")
            new_multi.append(multi[b] if b < len(multi) else new_cols[-1])
            new_types.append(ctype[b] if b < len(ctype) else "1")
    # couleur d'un filament melange : celle qu'Orca calcule avec ses filaments et leurs parts
    for j, m in enumerate(mixes):
        if m:
            c = mix_hex([new_cols[x - 1][:7] for x in m["of"]], m["ratios"]) + ("FF" if alpha else "")
            new_cols[j], new_multi[j], new_types[j] = c, c, "1"
    cfg["filament_colour"] = new_cols
    if isinstance(cfg.get("filament_multi_colour"), list):
        cfg["filament_multi_colour"] = new_multi
    if isinstance(cfg.get("filament_colour_type"), list):
        cfg["filament_colour_type"] = new_types
    # profils utilises : [traitement, filaments..., imprimante]. Pour un prereglage d'Orca : son
    # parent, ses conditions, et aucun ecart note (Orca reprend alors les valeurs du projet telles
    # quelles et reconnait ton prereglage a l'ouverture)
    from_preset = {"inherits_group": "inherits", "compatible_machine_expression_group": "compatible_printers_condition",
                   "compatible_process_expression_group": "compatible_prints_condition"}

    def group(key, values):
        out = []
        for b, p in zip(bases, presets):
            if p is None:
                out.append(values[b])
            elif key == "different_settings_to_system" or (key == "inherits_group" and p.system):
                out.append("")
            else:
                out.append(p.scalar(from_preset[key]) or "")
        return out
    for key in PRESET_GROUP_KEYS:
        v = cfg.get(key)
        if not isinstance(v, list):
            continue
        if len(v) == total + 2:
            cfg[key] = [v[0]] + group(key, v[1:-1]) + [v[-1]]
        elif len(v) == total + 1:
            cfg[key] = [v[0]] + group(key, v[1:])
        elif len(v) == total:
            cfg[key] = group(key, v)
    # purge entre filaments : celle des profils de base, calculee comme Orca entre deux couleurs
    # qui partagent le meme profil
    vec = cfg.get("flush_volumes_vector")
    new_vec = None
    if isinstance(vec, list) and len(vec) == 2 * total:
        new_vec = [vec[2 * b + k] for b in bases for k in (0, 1)]
        cfg["flush_volumes_vector"] = new_vec
    mat = cfg.get("flush_volumes_matrix")
    mult = cfg.get("flush_multiplier")
    nozzles = len(mult) if isinstance(mult, list) and mult else 1
    if isinstance(mat, list) and len(mat) == total * total * nozzles:
        out = []
        for z in range(nozzles):
            off = z * total * total
            for i, bi in enumerate(bases):
                for j, bj in enumerate(bases):
                    if i == j:
                        out.append("0")
                    elif bi != bj:
                        out.append(mat[off + bi * total + bj])
                    else:
                        try:
                            out.append(_fmt_num(float(new_vec[2 * i]) + float(new_vec[2 * j + 1])) if new_vec else mat[off + 1 if total > 1 else off])
                        except (ValueError, IndexError):
                            out.append("140")
        cfg["flush_volumes_matrix"] = out
    # une buse (ou deux) et une boite : purge d'apres les couleurs du projet, comme Orca
    if template.kind != "tools":
        color_flush(cfg, template, bases)
    # reglages du traitement qui designent un filament : rien au-dela du dernier
    m = len(bases)
    for key in FILAMENT_KEYS_NEW:
        v = cfg.get(key)
        if isinstance(v, str) and _int(v, 0) > m:
            cfg[key] = "0"
    return cfg


# --------------------------------------------------------------------------- melange de filaments (0.10.0)

_MIX = {}


def _mix_tables():
    """Coefficients du melangeur d'Orca 2.5 (FilamentMixerModel.hpp, MIT, (c) 2026 Justin Hayes), pris dans la
    page (MIXC, MIXI) ; puissances de chaque terme dans l'ordre de scikit-learn."""
    if not _MIX:
        m = re.search(r"var MIXC=\[([^\]]*)\],MIXI=\[([^\]]*)\];", PAGE)
        _MIX["c"] = [float(x) for x in m.group(1).split(",")]
        _MIX["i"] = [float(x) for x in m.group(2).split(",")]
        _MIX["p"] = [tuple(sum(1 for j in comb if j == k) for k in range(7))
                     for d in range(5) for comb in itertools.combinations_with_replacement(range(7), d)]
    return _MIX


def _f32(x):
    return struct.unpack("f", struct.pack("f", x))[0]


def mix_lerp(a, b, t):
    """filament_mixer::lerp d'Orca : a, b en (r, g, b) 0-255, t = part de b."""
    t = _f32(t)
    if t <= 0:
        return list(a)
    if t >= 1:
        return list(b)
    tb = _mix_tables()
    x = [a[0], a[1], a[2], b[0], b[1], b[2], t]
    feats = []
    for pw in tb["p"]:
        val = 1.0
        for j in range(7):
            e = pw[j]
            if e:
                p = 1.0
                for _k in range(e):
                    p *= x[j]
                val *= p
        feats.append(val)
    out = []
    for c in range(3):
        acc = tb["i"][c]
        for i, fv in enumerate(feats):
            acc += fv * tb["c"][i * 3 + c]
        v = int(acc)
        out.append(0 if v < 0 else 255 if v > 255 else v)
    return out


def mix_hex(colors, weights):
    """blend_color_multi d'Orca : couleurs ajoutees une a une avec leur part. Retourne #RRGGBB."""
    if not colors:
        return "#000000"
    def rgb8(h):
        h = (h or "").lstrip("#")
        return [int(h[i:i + 2], 16) for i in (0, 2, 4)] if re.fullmatch(r"[0-9A-Fa-f]{6}.*", h) else [128, 128, 128]
    if len(colors) == 1:
        return "#%02X%02X%02X" % tuple(rgb8(colors[0]))
    c, acc = [128, 128, 128], 0
    for col, w in zip(colors, weights):
        if w <= 0:
            continue
        ci = rgb8(col)
        if not acc:
            c, acc = ci, w
        else:
            nt = acc + w
            c = mix_lerp(c, ci, _f32(_f32(w) / _f32(nt)))
            acc = nt
    return "#%02X%02X%02X" % tuple(c) if acc else "#000000"


def mix_curve(text):
    """Courbe d'un degrade lue et reecrite comme Orca (parse_ / serialize_gradient_curve) : "" si elle n'a pas
    deux points valables."""
    pts = []
    for seg in str(text or "").split("|"):
        f = seg.split(",")
        if not seg or len(f) not in (2, 4):
            continue
        try:
            x, y = float(f[0]), float(f[1])
        except ValueError:
            continue
        if not (math.isfinite(x) and math.isfinite(y)):
            continue
        tg = []
        for v in f[2:]:
            try:
                n = float(v)
            except ValueError:
                n = float("nan")
            tg.append(n if math.isfinite(n) else None)
        pts.append((min(1.0, max(0.0, x)), min(MIX_HI, max(MIX_LO, y)), tg))
    if len(pts) < 2:
        return ""
    pts.sort(key=lambda p: p[0])
    out = []
    for x, y, tg in pts:
        if tg and any(v is not None for v in tg):
            out.append("%.4f,%.4f,%s,%s" % (x, y, "" if tg[0] is None else "%.4f" % tg[0],
                                             "" if tg[1] is None else "%.4f" % tg[1]))
        else:
            out.append("%.4f,%.4f" % (x, y))
    return "|".join(out)


def mix_ratios(weights):
    """format_mixed_ratios d'Orca : parts ramenees a 1, 4 decimales."""
    total = sum(weights) or 100
    return ",".join("%.4f" % _f32(_f32(w) / _f32(total)) for w in weights)


def check_mix(m, slots, template, num):
    """Melange envoye par la page pour le filament num : of = numeros des vrais filaments (1 = le premier),
    ratios en %, degrade (2 filaments). Memes regles qu'Orca : 2 ou 3 filaments differents de la meme matiere."""
    of = [_int(x, 0) for x in (m.get("of") or [])]
    if not 2 <= len(of) <= 3 or len(set(of)) != len(of) or not all(1 <= x <= len(slots) for x in of):
        raise ConvertError(tr("err_mix", num, tr("mix_bad")))
    ratios = [_int(x, 0) for x in (m.get("ratios") or [])]
    if len(ratios) != len(of) or any(r <= 0 for r in ratios):
        ratios = [50, 50] if len(of) == 2 else [33, 33, 34]
    types = sorted({base_type(template.profile(slots[x - 1]["base"])[1]) for x in of} - {"?"})
    if len(types) > 1:
        raise ConvertError(tr("err_mix", num, tr("mix_same", " / ".join(types))))
    grad = bool(m.get("gradient")) and len(of) == 2
    d = 1 if _int(m.get("dir"), 0) else 0
    return {"of": of, "ratios": ratios, "gradient": grad,
            "range": ("0.1000,0.9000" if d else "0.9000,0.1000") if grad else "",
            "curve": mix_curve(m.get("curve")) if grad else "", "per_part": grad and bool(m.get("per_part"))}


def mix_value(key, m):
    """Valeur d'un reglage filament_is_mixed / filament_mixed_... pour un filament melange."""
    return {"filament_is_mixed": "1", "filament_mixed_components": ",".join(str(x) for x in m["of"]),
            "filament_mixed_sublayer_ratios": mix_ratios(m["ratios"]),
            "filament_mixed_gradient": "1" if m["gradient"] else "0", "filament_mixed_gradient_range": m["range"],
            "filament_mixed_gradient_curve": m["curve"],
            "filament_mixed_gradient_per_part": "1" if m["per_part"] else "0"}[key]


def slot_mapping(slots):
    """Filament d'origine -> numero de filament du projet converti."""
    return {int(idx): j + 1 for j, s in enumerate(slots) for idx in s["src"]}


def build_output(src, template, group, slots, report, keep_supports=False):
    """Construit le 3MF converti pour un groupe de plaques. slots : filaments du projet converti
    (voir plan_file) ; keep_supports : reglages de supports de l'auteur. Retourne les octets du fichier."""
    plates = [src.plates[i] for i in group]
    dest_cols = compute_column_count(len(plates))
    mapping = slot_mapping(slots)
    # instances et objets gardes
    keep_inst = set()
    for p in plates:
        for inst in p.instances:
            keep_inst.add((inst.obj.id, inst.index))
    keep_objs = {oid for oid, _ in keep_inst}
    drop_objs = {oid for oid in src.object_order if src.objects[oid].instances and oid not in keep_objs}
    remaining = [oid for oid in src.object_order if oid not in drop_objs]
    inst_new = {}
    for oid in remaining:
        k = 0
        for inst in src.objects[oid].instances:
            if (oid, inst.index) in keep_inst:
                inst_new[(oid, inst.index)] = k
                k += 1
    rank_new = {src.objects[oid].rank: r for r, oid in enumerate(remaining, 1)}
    # decalage de chaque plaque vers sa place dans le projet converti
    shifts, local_shift = {}, {}
    for j, p in enumerate(plates):
        dx, dy, sx, sy, warn = _plate_shift(src, template, p, j, dest_cols)
        shifts[p.index] = (dx, dy)
        local_shift[p.index] = (sx, sy)
        if warn:
            report["warnings"].append(tr("w_plate", p.id, p.name or tr("unnamed"), warn))

    out_files = {}
    # --- modele principal
    main_text = _rewrite_main_model(src, src.text(src.main), drop_objs, keep_inst, shifts, template)
    out_files[src.main] = remap_paint_in_xml(main_text, mapping).encode("utf-8")
    # --- sous-modeles encore references
    needed_files = set()
    for oid in remaining:
        for path, _sub, _tf in src.objects[oid].components:
            if path != src.main:
                needed_files.add(path)
    for name in src.names:
        if name == src.main or not name.lower().endswith(".model"):
            continue
        if name in needed_files:
            out_files[name] = remap_paint_in_xml(src.text(name), mapping).encode("utf-8")
        else:
            out_files[name] = None
    if MAIN_RELS in src.nameset:
        def rel_sub(m):
            target = (tag_attrs(m.group(1)).get("Target") or "").lstrip("/")
            return "" if target.lower().endswith(".model") and target not in needed_files else m.group(0)
        rels = re.sub(r"[ \t]*<Relationship\b([^>]*)/>[ \t]*\r?\n?", rel_sub, src.text(MAIN_RELS))
        out_files[MAIN_RELS] = rels.encode("utf-8")
    # --- reglages des objets et des plaques
    if src.model_cfg is not None:
        root = _xml_root(src.raw(MODEL_CFG))
        for oe in list(root.findall("object")):
            if oe.get("id") in drop_objs:
                root.remove(oe)
                continue
            _remap_metadata_elems(oe, mapping)
            for pe in oe.findall("part"):
                _remap_metadata_elems(pe, mapping)
        children = list(root)
        first_plate = next((i for i, c in enumerate(children) if c.tag == "plate"), None)
        for pe in root.findall("plate"):
            root.remove(pe)
        insert_at = first_plate if first_plate is not None else len([c for c in root if c.tag == "object"])
        for j, p in enumerate(plates):
            root.insert(insert_at + j, _new_plate_elem(src, p, j, inst_new))
        asm = root.find("assemble")
        if asm is not None:
            for it in list(asm.findall("assemble_item")):
                key = (it.get("object_id"), _int(it.get("instance_id"), 0))
                if key not in inst_new:
                    asm.remove(it)
                else:
                    it.set("instance_id", str(inst_new[key]))
        out_files[MODEL_CFG] = _xml_bytes(root)
    else:
        root = ET.Element("config")
        for oid in remaining:
            obj = src.objects[oid]
            if not obj.instances:
                continue
            oe = ET.SubElement(root, "object", id=oid)
            ET.SubElement(oe, "metadata", key="name", value=obj.name or ("objet %s" % oid))
            ET.SubElement(oe, "metadata", key="extruder", value=str(mapping.get(obj.extruder, 1)))
        for j, p in enumerate(plates):
            root.append(_new_plate_elem(src, p, j, inst_new))
        out_files[MODEL_CFG] = _xml_bytes(root)
    # --- reglages du projet : ceux de l'utilisateur, un filament par couleur du modele
    cfg_slots = []
    for s in slots:
        name, _t, preset, base = template.profile(s["base"])
        if len({src.filament(i)["color"] for i in s["src"]}) > 1:
            color = s.get("pick")       # toutes les couleurs sur une bobine : la tienne, sauf choix
        else:
            color = s.get("pick") or (src.filament(s["src"][0])["color"] if s["src"] else None)
        cfg_slots.append({"base": base, "preset": preset, "color": None if s.get("mix") else color, "mix": s.get("mix")})
    cfg = build_project_config(template, cfg_slots)
    if keep_supports:
        copy_author_supports(src.config, cfg, mapping)
    # tour d'essuyage : a la place choisie par l'auteur, deplacee comme les pieces
    sx_list, sy_list = _cfg_list(src.config, "wipe_tower_x"), _cfg_list(src.config, "wipe_tower_y")
    tx_list, ty_list = _cfg_list(cfg, "wipe_tower_x") or ["15"], _cfg_list(cfg, "wipe_tower_y") or ["220"]
    dminx, dminy, dmaxx, dmaxy = template.bed_rect()
    new_x, new_y = [], []
    for p in plates:
        try:
            if p.index < len(sx_list) and p.index < len(sy_list):
                x = float(sx_list[p.index]) + local_shift[p.index][0] + (dminx - src.bed_rect()[0])
                y = float(sy_list[p.index]) + local_shift[p.index][1] + (dminy - src.bed_rect()[1])
            else:
                x, y = float(tx_list[0]), float(ty_list[0])
        except ValueError:
            x, y = 15.0, 220.0
        x = min(max(x, 1.0), max(1.0, (dmaxx - dminx) - 40.0))
        y = min(max(y, 1.0), max(1.0, (dmaxy - dminy) - 40.0))
        new_x.append(_fmt_num(round(x, 3)))
        new_y.append(_fmt_num(round(y, 3)))
    cfg["wipe_tower_x"] = new_x
    cfg["wipe_tower_y"] = new_y
    out_files[PROJECT_CFG] = json.dumps(cfg, indent=4, ensure_ascii=False).encode("utf-8")
    # --- fichiers annexes lies aux objets et aux plaques
    if LAYER_RANGES in src.nameset:
        out_files[LAYER_RANGES] = _rewrite_ranked_xml(src.raw(LAYER_RANGES), rank_new, mapping)
    if CUT_INFO in src.nameset:
        out_files[CUT_INFO] = _rewrite_ranked_xml(src.raw(CUT_INFO), rank_new, None)
    for name in (LAYER_HEIGHTS, BRIM_EARS):
        if name in src.nameset:
            out_files[name] = _rewrite_object_lines(src.raw(name), rank_new)
    if CUSTOM_GCODE in src.nameset:
        plate_new = {p.id: j + 1 for j, p in enumerate(plates)}
        out_files[CUSTOM_GCODE] = _rewrite_custom_gcode(src.raw(CUSTOM_GCODE), plate_new, mapping)
    return _pack(src, out_files)


def _pack(src, out_files):
    order = list(src.names)
    for extra in (PROJECT_CFG, MODEL_CFG):
        if extra not in src.nameset:
            order.append(extra)
    final = []
    seen = set()
    for name in order:
        if name in seen:
            continue
        seen.add(name)
        if name in out_files:
            if out_files[name] is not None:
                final.append(name)
        elif not _DROP.match(name):
            final.append(name)
    keep = set(final)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for name in final:
            if name == PKG_RELS and name not in out_files:
                data = _filter_pkg_rels(src.raw(name), keep)
            elif name in out_files:
                data = out_files[name]
            else:
                data = src.raw(name)
            z.writestr(name, data)
    return buf.getvalue()


def _new_plate_elem(src, p, j, inst_new):
    pe = ET.Element("plate")
    ET.SubElement(pe, "metadata", key="plater_id", value=str(j + 1))
    have = set()
    if p.elem is not None:
        for md in p.elem.findall("metadata"):
            key = md.get("key")
            if key in _PLATE_KEYS_DROP or key == "plater_id" or key is None:
                continue
            have.add(key)
            ET.SubElement(pe, "metadata", key=key, value=md.get("value", ""))
    if "plater_name" not in have:
        ET.SubElement(pe, "metadata", key="plater_name", value=p.name or "")
    if "locked" not in have:
        ET.SubElement(pe, "metadata", key="locked", value="false")
    for inst in p.instances:
        key = (inst.obj.id, inst.index)
        if key not in inst_new:
            continue
        mi = ET.SubElement(pe, "model_instance")
        ET.SubElement(mi, "metadata", key="object_id", value=inst.obj.id)
        ET.SubElement(mi, "metadata", key="instance_id", value=str(inst_new[key]))
        ident = src.identify.get(key)
        if ident:
            ET.SubElement(mi, "metadata", key="identify_id", value=ident)
    return pe


def _rewrite_ranked_xml(data, rank_new, mapping):
    """layer_config_ranges.xml / cut_information.xml : objets reperes par leur rang (1..)."""
    try:
        root = _xml_root(data)
    except ET.ParseError:
        return None
    for oe in list(root.findall("object")):
        old = _int(oe.get("id"), 0)
        if old not in rank_new:
            root.remove(oe)
            continue
        oe.set("id", str(rank_new[old]))
        if mapping is None:
            continue
        for opt in oe.iter("option"):
            key = opt.get("opt_key")
            if key == "extruder":
                v = _int(opt.text, 0)
                if v >= 1:
                    opt.text = str(mapping.get(v, 1))
            elif key in FILAMENT_KEYS_NEW or key in FILAMENT_KEYS_LEGACY:
                new_key, new_val = _remap_value(key, opt.text, mapping)
                opt.set("opt_key", new_key)
                opt.text = new_val
    return _xml_bytes(root)


def _rewrite_object_lines(data, rank_new):
    """layer_heights_profile.txt / brim_ear_points.txt : lignes 'object_id=N|...'."""
    out = []
    for line in data.decode("utf-8", "replace").splitlines():
        m = re.match(r"\s*object_id=(\d+)\|(.*)$", line)
        if not m:
            out.append(line)
            continue
        old = int(m.group(1))
        if old in rank_new:
            out.append("object_id=%d|%s" % (rank_new[old], m.group(2)))
    return ("\n".join(out) + ("\n" if out else "")).encode("utf-8")


def _rewrite_custom_gcode(data, plate_new, mapping):
    try:
        root = _xml_root(data)
    except ET.ParseError:
        return None
    for pe in list(root.findall("plate")):
        info = pe.find("plate_info")
        pid = _int(info.get("id"), 1) if info is not None else 1
        if pid not in plate_new:
            root.remove(pe)
            continue
        if info is not None:
            info.set("id", str(plate_new[pid]))
        for layer in pe.findall("layer"):
            ext = _int(layer.get("extruder"), 0)
            if ext >= 1:
                layer.set("extruder", str(mapping.get(ext, 1)))
    return _xml_bytes(root)


def _filter_pkg_rels(data, keep):
    text = data.decode("utf-8", "replace")

    def sub(m):
        target = (tag_attrs(m.group(1)).get("Target") or "").lstrip("/")
        return m.group(0) if not target or target in keep else ""
    return re.sub(r"[ \t]*<Relationship\b([^>]*)/>[ \t]*\r?\n?", sub, text).encode("utf-8")


# --------------------------------------------------------------------------- analyse et conversion (API)

OUT_TAG = "U1-by-Dragg"   # signe les fichiers convertis : « modele - U1-by-Dragg.3mf »


def _plate_words():
    """Mot « plaque » des noms de fichier par plaque (out_plate1, out_plateN), dans toutes les langues."""
    words = {"plaques?", "plates?", "platten?", "placas?", "piatt[oi]"}
    for texts in TEXTS.values():
        for key in ("out_plate1", "out_plateN"):
            m = re.search(r"(\S+) \{1\}\.3mf$", texts.get(key, ""))
            if m:
                words.add(re.escape(m.group(1)))
    return "|".join(sorted(words, key=len, reverse=True))


_OLD_TAG = re.compile(r"\s+-\s+(?:U1|(?:(?!\s-\s).){1,40}?-by-Dragg)(\s*-\s*(?:%s) [\d\-]+)?$" % _plate_words(), re.I)


def output_name(src, plates, multiple, tag=OUT_TAG):
    """Nom du fichier converti : « modele - P1S-by-Dragg.3mf » (tag : out_tag), sans la signature d'une
    conversion d'avant (« - U1 », « - U1-by-Dragg », « - P1S-by-Dragg - plaque 2 », « - столы 1-2 »...)."""
    base = os.path.splitext(os.path.basename(src.name or "projet.3mf"))[0]
    base = _OLD_TAG.sub("", base).strip() or "projet"
    if not multiple:
        return "%s - %s.3mf" % (base, tag)
    ids = "-".join(str(p.id) for p in plates)
    return tr("out_plateN" if len(plates) > 1 else "out_plate1", base, ids, tag)


def describe_source(src):
    minx, miny, maxx, maxy = src.bed_rect()
    nozzles = _cfg_list(src.config, "nozzle_diameter")
    plates = [p.index for p in src.plates if p.instances]
    return {
        "app": src.app_label(),
        "kind": src.kind,
        "printer": src.printer or "",
        "nozzle": nozzles[0] if nozzles else "",
        "bed": [round(maxx - minx), round(maxy - miny)],
        "plates": len(plates),
        "colors": len(color_entries(src, plates)),
        "title": src.meta.get("Title", ""),
        "designer": src.meta.get("Designer", ""),
    }


def plate_thumbnail(src, plate):
    for name in ("Metadata/plate_%d_small.png" % plate.id, "Metadata/plate_%d.png" % plate.id):
        if name in src.nameset:
            try:
                data = src.raw(name)
            except KeyError:
                continue
            if len(data) < 400000:
                return "data:image/png;base64," + base64.b64encode(data).decode("ascii")
    return ""


# Apercu des couleurs (0.9.0) : vignettes de chaque plaque envoyees a la page, qui les repeint avec tes couleurs.
PREVIEW_MAX = 600000            # une vignette : 600 Ko au plus
PREVIEW_TOTAL = 4 * 1048576     # toutes les plaques d'une analyse : 4 Mo au plus (au-dela, vignettes simples)
_PNG_SIG = b"\x89PNG\r\n\x1a\n"


def _png_url(src, name):
    if name not in src.nameset:
        return ""
    try:
        data = src.raw(name)
    except KeyError:
        return ""
    if len(data) > PREVIEW_MAX or not data.startswith(_PNG_SIG):
        return ""
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii")


def plate_preview(src, plate, single=False):
    """Vignettes pour l'apercu des couleurs : la plaque eclairee (plate_N.png, 512 px) et, si le 3MF l'a, la meme
    sans lumiere (plate_no_light_N.png : chaque filament en aplat de sa couleur, la page sait ainsi quel filament
    est ou). Bambu Studio, OrcaSlicer et Snapmaker Orca ecrivent les deux. Un projet PrusaSlicer n'a qu'une
    vignette eclairee pour tout le plateau (Metadata/thumbnail.png) : la page devine alors les filaments a la
    couleur (apercu approche). {} s'il n'y a pas de vignette."""
    lit = _png_url(src, "Metadata/plate_%d.png" % plate.id)
    flat = _png_url(src, "Metadata/plate_no_light_%d.png" % plate.id) if lit else ""
    if not lit and single:
        lit = _png_url(src, "Metadata/thumbnail.png")
    return {"lit": lit, "flat": flat} if lit else {}



def plate_needs_drawing(src, plate):
    """Vrai si la vignette du 3MF ne suffit pas pour l'apercu des couleurs : pas de vignette sans lumiere
    (projet PrusaSlicer, 3MF de CAO ou fait par un script, pas de vignette du tout) ou un filament de la plaque
    dont le 3MF ne donne pas la couleur. Le plugin dessine alors la plaque lui-meme (render_plate)."""
    if "Metadata/plate_no_light_%d.png" % plate.id not in src.nameset or "Metadata/plate_%d.png" % plate.id not in src.nameset:
        return True
    return any(not src.filament(i)["color"] for i in plate.filaments)


def draw_previews(src, plates, deadline, alive=None, on_plate=None):
    """Dessine les plaques qui en ont besoin (resultat garde dans src.pv_drawn : apercu, ou None si impossible).
    on_plate(index, apercu) est appele pour chaque plaque dessinee."""
    drawn = src.__dict__.setdefault("pv_drawn", {})
    for p in plates:
        if p.index in drawn or not p.instances or not plate_needs_drawing(src, p):
            continue
        if time.time() > deadline or (alive and not alive()):
            return
        colors = {i: src.filament(i)["color"] for i in p.filaments}
        try:
            r = render_plate(src, p, colors, deadline=deadline)
        except Exception:
            import traceback
            log_error(traceback.format_exc())
            r = None
        if r is None:
            drawn[p.index] = None
            continue
        url = lambda b: "data:image/png;base64," + base64.b64encode(b).decode("ascii")
        pv = {"lit": url(r["lit"]), "flat": url(r["flat"]), "ids": r["ids"], "drawn": True}
        drawn[p.index] = pv
        if on_plate:
            on_plate(p.index, pv)


# ---- Apercu dessine a partir du modele (0.9.1) ----
# Quand le 3MF n'a pas de vignette utilisable (couleurs des filaments inconnues, pas de vignette sans lumiere,
# projet PrusaSlicer, 3MF de CAO), le plugin dessine lui-meme la plaque a partir des pieces du modele : chaque
# piece dans la couleur de son filament, la peinture (paint_color) redecoupee comme dans Orca, vue de dessus
# pour une piece plate, de trois quarts sinon. Il rend, comme Bambu Studio, une image eclairee et une image en
# aplat ; dans l'aplat chaque filament a une couleur-repere (`ids`), la page sait ainsi ou est chaque filament
# meme si deux filaments ont la meme couleur ou une couleur inconnue.
PV_RENDER_SIZE = 520          # cote le plus long de l'image, en pixels
PV_RENDER_BUDGET = 8.0        # secondes au plus pour dessiner toutes les plaques d'une analyse
PV_RENDER_MAX_TRI = 2500000   # au-dela (triangles de la plaque, peinture comprise), pas d'apercu dessine
_RE_TRI_FAST = re.compile(r'<triangle v1="(\d+)" v2="(\d+)" v3="(\d+)"(?: (?:paint_color|slic3rpe:mmu_segmentation)="([0-9A-Fa-f]+)")?')
_RE_TRI_ANY = re.compile(r"<triangle\b([^>]*)/?>")
_SKIP_SUBTYPES = ("negative_part", "support_blocker", "support_enforcer", "modifier_part")


def _compose(a, b):
    """Transformation « a puis b » (3MF : point ligne, p' = p.M + T)."""
    m = [0.0] * 12
    for r in range(3):
        for c in range(3):
            m[r * 3 + c] = a[r * 3] * b[c] + a[r * 3 + 1] * b[3 + c] + a[r * 3 + 2] * b[6 + c]
    for c in range(3):
        m[9 + c] = a[9] * b[c] + a[10] * b[3 + c] + a[11] * b[6 + c] + b[9 + c]
    return tuple(m)


def _det3(t):
    return (t[0] * (t[4] * t[8] - t[5] * t[7]) - t[1] * (t[3] * t[8] - t[5] * t[6])
            + t[2] * (t[3] * t[7] - t[4] * t[6]))


def _mesh_geometry(src, key, cache):
    """(sommets [(x, y, z)], triangles [(a, b, c, peinture ou None)]) d'un maillage du 3MF, ou None."""
    if key in cache:
        return cache[key]
    fname, oid = key
    geo = None
    if fname in src.nameset:
        text = src.text(fname)
        m = re.search(r'<object\b[^>]*\bid="%s"' % re.escape(str(oid)), text)
        if m:
            end = text.find("</object>", m.end())
            v0, v1 = text.find("<vertices", m.end(), end), text.find("</vertices>", m.end(), end)
            t0, t1 = text.find("<triangles", m.end(), end), text.find("</triangles>", m.end(), end)
            if 0 <= v0 < v1 and 0 <= t0 < t1:
                seg = text[v0:v1]
                vals = _RE_VERTEX_FAST.findall(seg)
                if not vals and "<vertex" in seg:
                    vals = []
                    for mv in _RE_VERTEX_ANY.finditer(seg):
                        a = tag_attrs(mv.group(1))
                        vals.append((a.get("x", "0"), a.get("y", "0"), a.get("z", "0")))
                try:
                    verts = [(float(x), float(y), float(z)) for x, y, z in vals]
                except ValueError:
                    verts = None
                seg = text[t0:t1]
                count = seg.count("<triangle")
                tris = [(int(a), int(b), int(c), p or None) for a, b, c, p in _RE_TRI_FAST.findall(seg)]
                if len(tris) != count:
                    tris = []
                    for mt in _RE_TRI_ANY.finditer(seg):
                        a = tag_attrs(mt.group(1))
                        try:
                            tris.append((int(a["v1"]), int(a["v2"]), int(a["v3"]),
                                         a.get("paint_color") or a.get("slic3rpe:mmu_segmentation") or None))
                        except (KeyError, ValueError):
                            continue
                if verts:
                    n = len(verts)
                    tris = [t for t in tris if t[0] < n and t[1] < n and t[2] < n]
                    geo = (verts, tris)
    cache[key] = geo
    return geo


def _plate_drawables(src, plate):
    """Ce qu'il faut dessiner pour une plaque : [(cle du maillage, transformation, filament par defaut, instance)]."""
    out = []
    for inst in plate.instances:
        obj = inst.obj
        if obj.parts:
            for part in obj.parts:
                if part.subtype in _SKIP_SUBTYPES:
                    continue
                if part.component is not None:
                    path, sub, tf = part.component
                    out.append(((path, sub), _compose(tf, inst.transform), part.extruder or obj.extruder, inst))
                elif obj.own_mesh and len(obj.parts) == 1:
                    out.append((obj.own_mesh, inst.transform, part.extruder or obj.extruder, inst))
        else:
            if obj.own_mesh:
                out.append((obj.own_mesh, inst.transform, obj.extruder, inst))
            for path, sub, tf in obj.components:
                out.append(((path, sub), _compose(tf, inst.transform), obj.extruder, inst))
    return out


def _paint_nibbles(text):
    try:
        return [_HEXV[c] for c in reversed(text)]
    except KeyError:
        return None


def _paint_children(split, r):
    """Sous-triangles d'un triangle decoupe (comme TriangleSelector::perform_split d'Orca et PrusaSlicer) ;
    r = sommets tournes pour que le sommet du cote particulier soit le premier."""
    r0, r1, r2 = r
    mid = lambda p, q: ((p[0] + q[0]) * .5, (p[1] + q[1]) * .5, (p[2] + q[2]) * .5)
    if split == 1:
        m = mid(r1, r2)
        return [(r0, r1, m), (m, r2, r0)]
    if split == 2:
        m01, m20 = mid(r0, r1), mid(r2, r0)
        return [(r0, m01, m20), (m01, r1, m20), (r1, r2, m20)]
    m01, m12, m20 = mid(r0, r1), mid(r1, r2), mid(r2, r0)
    return [(r0, m01, m20), (m01, r1, m12), (m12, r2, m20), (m01, m12, m20)]


_CHILD_AREA = {1: (.5, .5), 2: (.25, .25, .5), 3: (.25, .25, .25, .25)}


def _paint_walk(nib, tri, leaves, weights):
    """Lit un arbre de peinture. Avec tri (3 sommets), ajoute les feuilles (etat, sous-triangle) a leaves ;
    sinon ajoute a weights la part de surface de chaque etat. Rend False si la chaine est illisible."""
    n = len(nib)
    pos = 0
    # pile : (sommets ou None, part de surface)
    stack = [(tri, 1.0)]
    while stack:
        t, w = stack.pop()
        if pos >= n:
            return False
        code = nib[pos]
        pos += 1
        split = code & 3
        if split:
            if t is not None:
                sp = code >> 2
                rot = (t[sp % 3], t[(sp + 1) % 3], t[(sp + 2) % 3])
                kids = _paint_children(split, rot)
            else:
                kids = [None] * (split + 1)
            areas = _CHILD_AREA[split]
            # les enfants sont lus du dernier au premier : le premier lu doit sortir de la pile en premier
            for k in range(split + 1):
                stack.append((kids[k], w * areas[k]))
            continue
        hi = code >> 2
        if hi == 3:
            if pos >= n:
                return False
            v = nib[pos]
            pos += 1
            if v == 15:
                if pos >= n:
                    return False
                state = nib[pos] + 18
                pos += 1
            else:
                state = v + 3
        else:
            state = hi
        if t is not None:
            leaves.append((state, t))
        else:
            weights[state] = weights.get(state, 0.0) + w
    return True


def _id_color(f, used):
    """Couleur-repere d'un filament dans l'aplat (une par filament, jamais noire ni deja prise)."""
    k = 0
    while True:
        c = "#%02X%02X%02X" % ((f * 67 + 40 + k * 13) % 200 + 40, (f * 131 + 90 + k * 29) % 200 + 40, (f * 29 + 160 + k * 7) % 200 + 40)
        if c not in used:
            used.add(c)
            return c
        k += 1


def _png_rgba(w, h, rows):
    """PNG RGBA 8 bits a partir des lignes (bytearray de w*4 octets)."""
    import struct
    import zlib

    def chunk(kind, data):
        c = struct.pack(">I", len(data)) + kind + data
        return c + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = bytearray()
    for r in rows:
        raw.append(0)
        raw += r
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b""))


def render_plate(src, plate, colors, size=PV_RENDER_SIZE, deadline=None, top=None, ids=True):
    """Dessine une plaque. colors = {filament: "#RRGGBB" ou None (inconnue)}.
    Rend {"lit": PNG, "flat": PNG, "ids": {"#RRGGBB": filament}} ou None (rien a dessiner, trop gros, trop long).
    ids=False : l'aplat prend la couleur de chaque filament, comme la vignette sans lumiere de Bambu Studio."""
    cache = {}
    draw = _plate_drawables(src, plate)
    if not draw:
        return None
    # sommets transformes de chaque piece, boite de la plaque
    items, inst_of, boxes = [], [], {}
    total = 0
    bb = [1e30, 1e30, 1e30, -1e30, -1e30, -1e30]
    for key, tf, ext, inst in draw:
        geo = _mesh_geometry(src, key, cache)
        if geo is None:
            continue
        inst_of.append(inst)
        verts, tris = geo
        total += len(tris)
        if total > PV_RENDER_MAX_TRI:
            return None
        a0, a1, a2, a3, a4, a5, a6, a7, a8, t9, t10, t11 = tf
        wv = [(x * a0 + y * a3 + z * a6 + t9, x * a1 + y * a4 + z * a7 + t10, x * a2 + y * a5 + z * a8 + t11) for x, y, z in verts]
        for p in wv:
            if p[0] < bb[0]: bb[0] = p[0]
            if p[1] < bb[1]: bb[1] = p[1]
            if p[2] < bb[2]: bb[2] = p[2]
            if p[0] > bb[3]: bb[3] = p[0]
            if p[1] > bb[4]: bb[4] = p[1]
            if p[2] > bb[5]: bb[5] = p[2]
        items.append((wv, tris, ext, _det3(tf) < 0))
        ib = boxes.setdefault(id(inst_of[len(items) - 1]), [1e30, 1e30, 1e30, -1e30, -1e30, -1e30])
        for p in wv:
            for k in range(3):
                if p[k] < ib[k]: ib[k] = p[k]
                if p[k] > ib[k + 3]: ib[k + 3] = p[k]
        if deadline and time.time() > deadline:
            return None
    if not items or bb[3] <= bb[0] or bb[4] <= bb[1]:
        return None
    dx, dy, dz = bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2]
    # vue : de dessus si toutes les pieces sont plates, de trois quarts (devant gauche, au-dessus) sinon
    if top is None:
        top = all(b[5] - b[2] < 0.3 * max(b[3] - b[0], b[4] - b[1], 1e-6) for b in boxes.values())
    if top:
        az, el = 0.0, math.pi / 2
    else:
        az, el = math.radians(-30.0), math.radians(32.0)
    ca, sa, ce, se = math.cos(az), math.sin(az), math.cos(el), math.sin(el)

    def view(p):
        x1 = p[0] * ca - p[1] * sa
        y1 = p[0] * sa + p[1] * ca
        return (x1, y1 * se + p[2] * ce, -y1 * ce + p[2] * se)
    corners = [view((x, y, z)) for x in (bb[0], bb[3]) for y in (bb[1], bb[4]) for z in (bb[2], bb[5])]
    umin, umax = min(c[0] for c in corners), max(c[0] for c in corners)
    vmin, vmax = min(c[1] for c in corners), max(c[1] for c in corners)
    span = max(umax - umin, vmax - vmin, 1e-6)
    sc = (size - 8) / span
    W = max(8, int(math.ceil((umax - umin) * sc)) + 8)
    H = max(8, int(math.ceil((vmax - vmin) * sc)) + 8)
    ou, ov = 4 - umin * sc, 4 + vmax * sc
    zbuf = [-1e30] * (W * H)
    cbuf = [0] * (W * H)          # filament
    sbuf = [0.0] * (W * H)        # lumiere
    hbuf = [0.0] * (W * H)        # reflet
    # lumiere venant d'en haut a gauche, un peu de face ; reflet a mi-chemin de l'oeil
    lx, ly, lz = -0.38, 0.52, 0.76
    ln = math.sqrt(lx * lx + ly * ly + lz * lz)
    lx, ly, lz = lx / ln, ly / ln, lz / ln
    hx, hy, hz = lx, ly, lz + 1.0
    hn = math.sqrt(hx * hx + hy * hy + hz * hz)
    hx, hy, hz = hx / hn, hy / hn, hz / hn

    def fill(P0, P1, P2, f, shade, spec):
        x0, y0, z0 = P0
        x1, y1, z1 = P1
        x2, y2, z2 = P2
        area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        if area == 0:
            return
        ia = 1.0 / area
        xa = max(0, int(math.ceil(min(x0, x1, x2) - 0.5)))
        xb = min(W - 1, int(math.floor(max(x0, x1, x2) - 0.5)))
        ya = max(0, int(math.ceil(min(y0, y1, y2) - 0.5)))
        yb = min(H - 1, int(math.floor(max(y0, y1, y2) - 0.5)))
        if xa > xb or ya > yb:
            return
        for py in range(ya, yb + 1):
            yc = py + 0.5
            row = py * W
            for px in range(xa, xb + 1):
                xc = px + 0.5
                w0 = ((x1 - xc) * (y2 - yc) - (x2 - xc) * (y1 - yc)) * ia
                if w0 < -1e-9:
                    continue
                w1 = ((x2 - xc) * (y0 - yc) - (x0 - xc) * (y2 - yc)) * ia
                if w1 < -1e-9:
                    continue
                w2 = 1.0 - w0 - w1
                if w2 < -1e-9:
                    continue
                z = w0 * z0 + w1 * z1 + w2 * z2
                i = row + px
                if z > zbuf[i]:
                    zbuf[i] = z
                    cbuf[i] = f
                    sbuf[i] = shade
                    hbuf[i] = spec

    for wv, tris, ext, mirror in items:
        if deadline and time.time() > deadline:
            return None
        pv = [view(p) for p in wv]
        sv = [(p[0] * sc + ou, ov - p[1] * sc, p[2]) for p in pv]
        for a, b, c, paint in tris:
            A, B, C = pv[a], pv[b], pv[c]
            ux, uy, uz = B[0] - A[0], B[1] - A[1], B[2] - A[2]
            vx, vy, vz = C[0] - A[0], C[1] - A[1], C[2] - A[2]
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            if mirror:
                nx, ny, nz = -nx, -ny, -nz
            if nz <= 0:
                continue                      # face tournee vers l'arriere
            nn = math.sqrt(nx * nx + ny * ny + nz * nz)
            nx, ny, nz = nx / nn, ny / nn, nz / nn
            d = nx * lx + ny * ly + nz * lz
            shade = 0.34 + 0.66 * (d if d > 0 else 0.0)
            h = nx * hx + ny * hy + nz * hz
            spec = (h ** 24) * 0.22 if h > 0 else 0.0
            SA, SB, SC = sv[a], sv[b], sv[c]
            if not paint:
                fill(SA, SB, SC, ext, shade, spec)
                continue
            nib = _paint_nibbles(paint)
            if nib is None:
                fill(SA, SB, SC, ext, shade, spec)
                continue
            big = max(abs(SA[0] - SB[0]), abs(SA[0] - SC[0]), abs(SA[1] - SB[1]), abs(SA[1] - SC[1])) > 2.5
            if big:
                leaves = []
                if _paint_walk(nib, (SA, SB, SC), leaves, None):
                    for st, (P0, P1, P2) in leaves:
                        fill(P0, P1, P2, st or ext, shade, spec)
                    continue
            weights = {}
            if _paint_walk(nib, None, None, weights) and weights:
                st = max(weights, key=weights.get)
                fill(SA, SB, SC, st or ext, shade, spec)
            else:
                fill(SA, SB, SC, ext, shade, spec)
    used = sorted({f for f in cbuf if f})
    if not used:
        return None
    taken, idmap, idc, base = set(), {}, {}, {}
    for f in used:
        c = _id_color(f, taken)
        idmap[c] = f
        idc[f] = (int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16))
        col = colors.get(f) or "#808080"
        rgb = (int(col[1:3], 16), int(col[3:5], 16), int(col[5:7], 16))
        base[f] = (51, 51, 51) if max(rgb) < 51 else rgb      # tres foncee : en gris, comme Bambu Studio
    lit_rows, flat_rows = [], []
    for py in range(H):
        lr, fr = bytearray(W * 4), bytearray(W * 4)
        row = py * W
        for px in range(W):
            f = cbuf[row + px]
            if not f:
                continue
            s, hl = sbuf[row + px], hbuf[row + px] * 255
            r, g, b = base[f]
            o = px * 4
            lr[o] = min(255, int(r * s + hl))
            lr[o + 1] = min(255, int(g * s + hl))
            lr[o + 2] = min(255, int(b * s + hl))
            lr[o + 3] = 255
            ir, ig, ib = idc[f] if ids else base[f]
            fr[o], fr[o + 1], fr[o + 2], fr[o + 3] = ir, ig, ib, 255
        lit_rows.append(lr)
        flat_rows.append(fr)
    return {"lit": _png_rgba(W, H, lit_rows), "flat": _png_rgba(W, H, flat_rows), "ids": idmap}


def _check_source(src):
    if src.is_sliced_only:
        raise ConvertError(tr("err_sliced"))
    if not any(o.instances for o in src.objects.values()):
        raise ConvertError(tr("err_no_part"))


def analyze(src, template, one_per_plate=False, with_thumbs=True, choices=None, supports=False, one_color=False):
    """Resultat d'analyse pour l'interface : source, plaques, fichiers prevus, alertes. choices : memoire
    des choix ; supports : garder les supports de l'auteur ; one_color : tout sur une bobine. Les profils
    d'Orca d'une matiere qui te manque sont ajoutes a template.presets."""
    _check_source(src)
    src.set_supports(supports)
    missing = missing_materials(src, template)
    added = template.add_system(missing)
    plan = make_plan(src, template, one_per_plate, choices, one_color)
    filaments = []
    used = set()
    for p in src.plates:
        used |= p.filaments
    for idx in sorted(used):
        f = src.filament(idx)
        filaments.append({"index": idx, "color": f["color"] or "#808080", "known": bool(f["color"]),
                          "name": color_name(f["color"]), "type": f["type"] or "?", "base": f["base"],
                          "preset": f["name"], "mixed": f["mixed"],
                          "plates": [p.id for p in src.plates if idx in p.filaments]})
    plates = []
    shown = [p for p in src.plates if p.instances]
    budget = PREVIEW_TOTAL
    for p in shown:
        pv = plate_preview(src, p, len(src.plates) == 1) if with_thumbs else {}
        drawn = src.__dict__.get("pv_drawn", {}).get(p.index) if with_thumbs else None
        if drawn:
            pv = drawn          # apercu dessine a partir du modele (0.9.1)
        cost = sum(len(v) for k, v in pv.items() if isinstance(v, str))
        if cost > budget:
            pv = {}
        else:
            budget -= cost
        plates.append({"index": p.index, "id": p.id, "name": p.name, "objects": len(p.instances),
                       "filaments": sorted(p.filaments),
                       "thumb": plate_thumbnail(src, p) if with_thumbs else "", "pv": pv})
    files = []
    multiple = len(plan) > 1
    for f in plan:
        gplates = [src.plates[i] for i in f["plates"]]
        slots = []
        for j, s in enumerate(f["slots"]):
            if not s["src"]:
                slots.append({"n": j + 1, "src": [], "base": s["base"], "pad": True})
                continue
            fl = src.filament(s["src"][0])
            slots.append({"n": j + 1, "src": s["src"], "base": s["base"], "pad": False,
                          "auto": s.get("auto"), "mem": s.get("mem"), "merged": s.get("merged", 0),
                          "color": fl["color"] or "#808080", "known": bool(fl["color"]),
                          "name": color_name(fl["color"]), "type": fl["type"] or "?", "ftype": fl["base"],
                          "preset": fl["name"], "mixed": any(src.filament(i)["mixed"] for i in s["src"]),
                          "same": len(s["src"]),
                          "plates": [p.id for p in gplates if any(i in p.filaments for i in s["src"])]})
        files.append({"plates": f["plates"], "plate_ids": [p.id for p in gplates],
                      "name": output_name(src, gplates, multiple, out_tag(template)), "slots": slots,
                      "colors": sum(1 for s in slots if not s["pad"])})
    warnings = list(src.warnings)
    if any(src.filament(i)["mixed"] for i in used if i not in src.virtual):
        warnings.append(tr("w_mixed_orca"))
    if src.virtual and any(i in src.virtual for i in used):
        warnings.append(tr("w_mixed_fs"))
    if any(m.unreadable_paint for m in src.meshes.values() if isinstance(m, Mesh)):
        warnings.append(tr("w_paint"))
    if any(len(f["slots"]) > MAX_PAINT_FILAMENTS for f in plan):
        warnings.append(tr("w_paint_max", MAX_PAINT_FILAMENTS))
    for want in sorted(missing):
        best = next((p.name for p in added if base_type(p.type) == want), None)
        warnings.append(tr("w_system", want, best) if best else tr("w_no_profile", want))
    return {
        "source": describe_source(src),
        "filaments": filaments,
        "plates": plates,
        "files": files,
        "profiles": template.profiles,
        "heads": template.head_count,
        "printer": template.printer_info(),
        "one_color": bool(one_color),
        "max_filaments": MAX_PAINT_FILAMENTS,
        "warnings": warnings,
        "supports": supports_info(src, src.keep_supports),
    }


def check_plan(src, template, files):
    """Verifie un plan envoye par l'interface : plaques, couleurs et profils de chaque filament."""
    k = template.slot_count
    heads = template.head_count
    seen = set()
    clean = []
    for f in files:
        plates = []
        for i in f.get("plates") or []:
            i = _int(i, -1)
            if 0 <= i < len(src.plates) and src.plates[i].instances and i not in seen and i not in plates:
                plates.append(i)
        seen.update(plates)
        if not plates:
            continue
        needed = set()
        for i in plates:
            needed |= src.plates[i].filaments
        slots, got, mixed = [], set(), []
        for s in f.get("slots") or []:
            srcs = []
            for x in s.get("src") or []:
                x = _int(x, 0)
                if x in needed and x not in got:
                    srcs.append(x)
                    got.add(x)
            base = _int(s.get("base"), -1)
            if not 0 <= base < k + len(template.presets):
                raise ConvertError(tr("err_profile", base + 1))
            pick = s.get("color")
            pick = pick.upper() if isinstance(pick, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", pick) else None
            # sans couleur du modele : case libre de la U1, ou couleur en plus ajoutee dans l'onglet
            # (pas utilisee par le modele, prete pour peindre ou reattribuer une piece dans Orca)
            entry = {"src": srcs, "base": base, "pick": pick, "extra": bool(s.get("extra")) and not srcs}
            # couleur du modele faite en melange (0.10.0) : apres les vrais filaments, comme dans Orca
            if isinstance(s.get("mix"), dict) and (srcs or entry["extra"]):
                entry.update(pick=None, mix=s["mix"])
                mixed.append(entry)
            else:
                slots.append(entry)
        missing = needed - got
        if missing:
            raise ConvertError(tr("err_no_slot", ", ".join(str(x) for x in sorted(missing))))
        extras = sum(1 for s in slots if s["extra"])
        if extras and len(slots) > max(MAX_PAINT_FILAMENTS, len(slots) - extras):
            raise ConvertError(tr("err_too_many_extra", MAX_PAINT_FILAMENTS))
        keep = max([0] + [_int(x, 0) for e in mixed for x in (e["mix"].get("of") or [])])
        while len(slots) > max(heads, keep) and not slots[-1]["src"] and not slots[-1]["extra"]:
            slots.pop()
        while len(slots) < heads:
            slots.append({"src": [], "base": len(slots) if len(slots) < k else 0, "pick": None, "extra": False})
        for j, e in enumerate(mixed):
            e["mix"] = check_mix(e["mix"], slots, template, len(slots) + j + 1)
            e["base"] = slots[e["mix"]["of"][0] - 1]["base"]      # profil du premier filament, comme Orca
        if mixed and len(slots) + len(mixed) > MAX_PAINT_FILAMENTS:
            raise ConvertError(tr("err_mix", len(slots) + len(mixed), tr("max_colors", MAX_PAINT_FILAMENTS)))
        clean.append({"plates": plates, "slots": slots + mixed})
    missing_plates = [p.id for p in src.plates if p.instances and p.index not in seen]
    if missing_plates:
        raise ConvertError(tr("err_plates_missing", ", ".join(map(str, missing_plates))))
    return clean


def convert(src, template, files, progress=None):
    """Produit les fichiers convertis : liste de dicts {name, data, plates, map, filaments, report}."""
    _check_source(src)
    sup = [bool(f.get("supports")) for f in files or [] if isinstance(f, dict) and "supports" in f]
    if sup:                     # sinon : le choix de la derniere analyse
        src.set_supports(any(sup))
    files = check_plan(src, template, files)
    results = []
    multiple = len(files) > 1
    for fi, f in enumerate(files):
        if progress:
            progress(tr("p_file", fi + 1, len(files)) if multiple else tr("p_converting"))
        plates = [src.plates[i] for i in f["plates"]]
        report = {"warnings": []}
        for j, s in enumerate(f["slots"]):
            if not s["src"]:
                continue
            name, ftype = template.profile(s["base"])[:2]
            have, told = base_type(ftype), set()
            # chaque matiere des couleurs de ce filament (plusieurs couleurs si elles sont fusionnees)
            for i in s["src"]:
                fl = src.filament(i)
                want = fl["base"]
                if want != "?" and have != "?" and want != have and want not in told:
                    told.add(want)
                    report["warnings"].append(tr("w_material", j + 1, color_name(fl["color"]), want, name or "?", have))
        data = build_output(src, template, f["plates"], f["slots"], report, keep_supports=src.keep_supports)
        results.append({"name": output_name(src, plates, multiple, out_tag(template)), "data": data,
                        "plates": [p.id for p in plates], "map": slot_mapping(f["slots"]),
                        "filaments": len(f["slots"]),
                        "colors": sum(1 for s in f["slots"] if s["src"]), "report": report})
    return results


# --------------------------------------------------------------------------- reglages actuels d'Orca

def _split_cfg_value(value):
    """Valeur de reglage serialisee par Orca -> liste ('"a";"b"', 'a;b', '0.4,0.4')."""
    v = (value or "").strip()
    if not v:
        return []
    if '"' in v:
        return [x.replace('\\"', '"') for x in re.findall(r'"((?:[^"\\]|\\.)*)"', v)]
    if ";" in v:
        return [x.strip() for x in v.split(";") if x.strip()]
    return [x.strip() for x in v.split(",") if x.strip()]


def current_settings():
    """Resume des reglages selectionnes dans Orca (sans rien exporter)."""
    bundle = orca.host.preset_bundle()

    def full(key):
        try:
            return bundle.full_config_value(key) or ""
        except Exception:
            return ""
    try:
        printer = bundle.current_printer_preset()
        printer_name = printer.name
        printer_model = printer.config_value("printer_model") or full("printer_model")
    except Exception:
        printer_name, printer_model = full("printer_settings_id"), full("printer_model")
    try:
        process_name = bundle.current_process_preset().name
    except Exception:
        process_name = full("print_settings_id")
    try:
        fil_names = list(bundle.current_filament_preset_names())
    except Exception:
        fil_names = _split_cfg_value(full("filament_settings_id"))
    cfg = {
        "printer_settings_id": printer_name,
        "printer_model": (printer_model or "").strip('"'),
        "print_settings_id": process_name,
        "filament_settings_id": fil_names,
        "filament_colour": _split_cfg_value(full("filament_colour")),
        "filament_type": _split_cfg_value(full("filament_type")),
        "printable_area": _split_cfg_value(full("printable_area")),
        "curr_bed_type": full("curr_bed_type").strip('"'),
        "nozzle_diameter": _split_cfg_value(full("nozzle_diameter")),
        "nozzle_volume_type": _split_cfg_value(full("nozzle_volume_type")),
        "filament_mixed_components": _split_cfg_value(full("filament_mixed_components")),
        "single_extruder_multi_material": full("single_extruder_multi_material").strip('"'),
        "printer_technology": full("printer_technology").strip('"') or "FFF",
        "filament_map": _split_cfg_value(full("filament_map")),
    }
    return Template(cfg, "OrcaSlicer", None, source="current")


def default_u1_template():
    cfg = {"printer_settings_id": "Snapmaker U1 (0.4 nozzle)", "printer_model": "Snapmaker U1",
           "print_settings_id": "", "filament_colour": ["#FFFFFF", "#FFFFFF", "#FFFFFF", "#FFFFFF"],
           "filament_type": ["PLA"] * 4, "filament_settings_id": ["", "", "", ""],
           "printable_area": ["0.5x1", "270.5x1", "270.5x271", "0.5x271"]}
    return Template(cfg, "OrcaSlicer", None, source="default")


def is_u1(model_name):
    return "U1" in (model_name or "") and "snapmaker" in (model_name or "").lower()


# --------------------------------------------------------------------------- stockage du plugin

_STORAGE = [None]


def storage_dir():
    if _STORAGE[0] is None:
        path = orca.host.plugin.storage()
        if not path:
            raise RuntimeError(tr("err_storage"))
        os.makedirs(path, exist_ok=True)
        _STORAGE[0] = path
    return _STORAGE[0]


def downloads_dir():
    return os.path.join(os.path.expanduser("~"), "Downloads")


def _template_path():
    return os.path.join(storage_dir(), "reglages_memorises.json")


def _load_store():
    """Reglages memorises, un jeu par imprimante : {"printers": {cle: reglages}, "target": cle de
    l'imprimante choisie}. Le fichier des versions 0.6 et d'avant (une seule imprimante) est relu tel quel."""
    try:
        with open(_template_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
    except Exception:           # pas encore de fichier, illisible, ou hors d'OrcaSlicer (tests)
        return {"printers": {}, "target": None}
    if not isinstance(d, dict):
        return {"printers": {}, "target": None}
    printers = d.get("printers")
    if not isinstance(printers, dict):
        try:
            t = Template.from_json(d)
        except (KeyError, TypeError, ValueError, AttributeError):
            return {"printers": {}, "target": None}
        return {"printers": {t.key: t.to_json()}, "target": t.key}
    printers = {k: v for k, v in printers.items() if isinstance(v, dict) and isinstance(v.get("config"), dict)}
    target = d.get("target")
    if target not in printers:
        target = max(printers, key=lambda k: float(printers[k].get("captured_at") or 0), default=None)
    return {"printers": printers, "target": target}


def _save_store(store):
    """Ecrit les reglages memorises. Ceux de l'imprimante choisie sont aussi en tete du fichier, comme
    avant : une version 0.6 les relit si tu reviens en arriere."""
    target = store.get("target")
    data = dict(store["printers"].get(target) or {})
    data.update({"v": 2, "printers": store["printers"], "target": target})
    path = _template_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def saved_templates():
    """Imprimantes memorisees : ([(cle, Template)], la plus recente d'abord ; cle de l'imprimante choisie)."""
    store = _load_store()
    out = []
    for k, d in store["printers"].items():
        try:
            out.append((k, Template.from_json(d)))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    out.sort(key=lambda kt: -float(kt[1].captured_at or 0))
    return out, store["target"]


def load_saved_template(key=None):
    """Reglages memorises d'une imprimante (cle), sinon ceux de l'imprimante choisie ; None s'il n'y en a pas."""
    store = _load_store()
    d = store["printers"].get(key or store["target"] or "")
    if d is None:
        return None
    try:
        return Template.from_json(d)
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def save_template(template):
    """Memorise les reglages de leur imprimante (ils remplacent les precedents de cette imprimante),
    qui devient l'imprimante choisie."""
    store = _load_store()
    store["printers"][template.key] = template.to_json()
    store["target"] = template.key
    _save_store(store)


def set_target(key):
    """L'imprimante pour qui convertir, parmi celles memorisees. False si elle n'y est pas."""
    store = _load_store()
    if key not in store["printers"]:
        return False
    store["target"] = key
    _save_store(store)
    return True


def forget_printer(key):
    """Oublie les reglages memorises d'une imprimante ; la plus recente des autres devient la cible."""
    store = _load_store()
    if store["printers"].pop(key, None) is None:
        return False
    if store["target"] == key:
        store["target"] = max(store["printers"], key=lambda k: float(store["printers"][k].get("captured_at") or 0),
                              default=None)
    if store["printers"]:
        _save_store(store)
    else:
        try:
            os.remove(_template_path())
        except OSError:
            pass
    return True


def target_model():
    """Modele de l'imprimante choisie (reglages memorises), None s'il n'y en a pas."""
    t = load_saved_template()
    return t.model if t is not None else None


def _options_path():
    return os.path.join(storage_dir(), "options.json")


def load_options():
    try:
        with open(_options_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_options(options):
    path = _options_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(options, f)
    os.replace(tmp, path)


def _choices_path():
    return os.path.join(storage_dir(), "choix.json")


def load_choices():
    """Memoire des choix : {"PLA|#F5547C": {"name": profil, "t": date}}."""
    try:
        with open(_choices_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        items = d.get("items") if isinstance(d, dict) else None
        if not isinstance(items, dict):
            return {}
        return {k: v for k, v in items.items() if isinstance(v, dict) and v.get("name")}
    except Exception:
        return {}


def save_choices(items):
    if len(items) > CHOICES_MAX:
        items = dict(sorted(items.items(), key=lambda kv: -float(kv[1].get("t") or 0))[:CHOICES_MAX])
    path = _choices_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"v": 1, "items": items}, f, ensure_ascii=False)
    os.replace(tmp, path)


OUT_MODES = ("beside", "downloads", "folder")
PANEL_MODES = ("panel", "notif", "off")     # 3MF pas regle pour la U1 : panneau, notification, rien


def panel_mode(options=None):
    """Quand Orca ouvre un 3MF pas regle pour la U1 : la U1 dans le panneau de Preparer (par defaut),
    une notification seulement, ou rien."""
    o = options if options is not None else load_options()
    return o.get("panel") if o.get("panel") in PANEL_MODES else "panel"


def output_choice(options=None):
    """Ou ecrire les fichiers convertis : (mode, dossier choisi)."""
    o = options if options is not None else load_options()
    mode = o.get("out") if o.get("out") in OUT_MODES else "beside"
    return mode, str(o.get("out_dir") or "")


def output_folder(source_path, options=None):
    """Dossier des fichiers convertis selon le choix de l'utilisateur."""
    mode, folder = output_choice(options)
    if mode == "downloads":
        return downloads_dir()
    if mode == "folder" and folder and os.path.isdir(folder):
        return folder
    return _output_folder(source_path) if source_path else downloads_dir()


def capture_current_template():
    """Exporte une copie du projet ouvert (fil de l'interface) et en garde les reglages."""
    path = os.path.join(storage_dir(), "capture_reglages.3mf")
    orca.host.plater().export_3mf_copy(path)
    try:
        with open(path, "rb") as f:
            data = f.read()
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    return Template.from_3mf_bytes(data, source="orca")


# --------------------------------------------------------------------------- reglages modifies dans Munch-3MF (0.11.0)
# Les reglages memorises d'une imprimante se changent aussi dans la fenetre des reglages, sans repasser par
# Orca : filament (profil et couleur) de chaque tete ou emplacement, buse (Standard, High Flow...), profil
# d'impression et plaque. Seuls les reglages memorises changent : la selection d'Orca n'est pas touchee.
# Les listes sont lues dans Orca (orca.host.preset_bundle(), fil de l'interface) ; les valeurs sont ecrites
# comme Orca les met dans un projet, donc la conversion n'a rien de nouveau a savoir.

# Types de buse d'Orca 2.5 (NozzleVolumeType, nombre ecrit dans filament_volume_map).
NOZZLE_VOLUMES = {"Standard": 0, "High Flow": 1, "Hybrid": 2, "TPU High Flow": 3, "E3D High Flow": 5,
                  "Extra High Flow": 6}
# Plaques d'Orca (curr_bed_type), dans l'ordre de sa liste.
BED_TYPES = ("Cool Plate", "Engineering Plate", "High Temp Plate", "Textured PEI Plate", "Textured Cool Plate",
             "Supertack Plate")
# Reglages d'un prereglage de traitement qui ne vont pas tels quels dans le projet.
PROCESS_SKIP = frozenset("""
    compatible_printers compatible_printers_condition compatible_prints compatible_prints_condition inherits
    print_settings_id printer_settings_id filament_settings_id name from version setting_id instantiation
    is_custom_defined different_settings_to_system inherits_group print_compatible_printers
    compatible_machine_expression_group compatible_process_expression_group filament_ids
""".split())


def volume_of(variant):
    """« Direct Drive High Flow » -> « High Flow » (type de buse d'une variante d'Orca), None s'il n'y en a pas."""
    v = (variant or "").strip().strip('"').strip().lower()
    for name in sorted(NOZZLE_VOLUMES, key=len, reverse=True):
        if v == name.lower() or v.endswith(" " + name.lower()):
            return name
    return None


def nozzle_choices(cfg):
    """Types de buse proposes pour chaque buse de l'imprimante des reglages, d'apres ses variantes
    (extruder_variant_list, sinon printer_extruder_variant) : [["Standard", "High Flow"], ...]. Liste vide pour
    une buse qui n'a qu'un type. Le type actuel est toujours dans la liste."""
    n = len(_cfg_list(cfg, "nozzle_diameter")) or 1
    out = [[] for _ in range(n)]

    def add(i, name):
        if 0 <= i < n and name and name != "Hybrid" and name not in out[i]:
            out[i].append(name)
    lists = _cfg_list(cfg, "extruder_variant_list")
    if lists:
        for i in range(n):
            for v in (lists[i] if i < len(lists) else lists[-1]).split(","):
                add(i, volume_of(v))
    else:
        ids, variants = _cfg_list(cfg, "printer_extruder_id"), _cfg_list(cfg, "printer_extruder_variant")
        if len(ids) != len(variants):
            ids = ["1"] * len(variants) if n == 1 else []
        for e, v in zip(ids, variants):
            add(_int(e, 0) - 1, volume_of(v))
    types = nozzle_types(cfg)
    for i in range(n):
        if len(out[i]) < 2:
            out[i] = []
        elif i < len(types) and types[i] and types[i] not in out[i]:
            out[i].append(types[i])
    return out


def nozzle_types(cfg):
    """Type de chaque buse dans les reglages (nozzle_volume_type, sinon celui par defaut de l'imprimante)."""
    n = len(_cfg_list(cfg, "nozzle_diameter")) or 1
    types, default = _cfg_list(cfg, "nozzle_volume_type"), _cfg_list(cfg, "default_nozzle_volume_type")
    return [types[i] if i < len(types) and types[i] else (default[i] if i < len(default) else "Standard") for i in range(n)]


def _looks_text(values):
    return any(isinstance(x, str) and ("," in x or " " in x or "\n" in x or ";" in x) for x in values)


class ProcessPreset:
    """Un prereglage de traitement d'Orca lu en entier : nom, valeurs telles qu'Orca les ecrit, systeme ou non."""

    def __init__(self, name, raw, system=False):
        self.name = name
        self.raw = dict(raw)
        self.system = system

    @classmethod
    def read(cls, preset):
        raw = {}
        for key in preset.config_keys():
            try:
                value = preset.config_value(key)
            except Exception:
                continue
            if value is not None:
                raw[key] = str(value)
        return cls(preset.name, raw, bool(getattr(preset, "is_system", False)))


def _apply_process(cfg, process):
    """Met le prereglage de traitement dans les reglages, comme Orca l'ecrit dans un projet : ses valeurs (pour
    les reglages que le projet a deja), son nom, son parent et sa condition, sans ecart note."""
    for key, value in process.raw.items():
        if key in PROCESS_SKIP or key not in cfg:
            continue
        cur = cfg[key]
        if isinstance(cur, list):
            cfg[key] = split_serialized(value, key in STRING_VECTOR_KEYS or _looks_text(cur))
        elif isinstance(cur, str):
            cfg[key] = _unescape_cstyle(value)
    cfg["print_settings_id"] = process.name
    firsts = {"inherits_group": "" if process.system else _unescape_cstyle(process.raw.get("inherits") or ""),
              "different_settings_to_system": "",
              "compatible_machine_expression_group": _unescape_cstyle(process.raw.get("compatible_printers_condition") or "")}
    total = len(_cfg_list(cfg, "filament_colour"))
    for key, first in firsts.items():
        v = cfg.get(key)
        if isinstance(v, list) and len(v) in (total + 1, total + 2) and v:
            cfg[key] = [first] + list(v[1:])
    compat = split_serialized(process.raw.get("compatible_printers") or "", True)
    if compat or isinstance(cfg.get("print_compatible_printers"), list):
        cfg["print_compatible_printers"] = compat


def edited_config(template, heads=None, flows=None, bed=None, process=None):
    """Reglages memorises modifies (une copie). heads : une entree par case des reglages, None pour une case
    qui ne change pas, sinon {"base": case dont viennent les valeurs, "preset": FilamentPreset lu en entier ou
    None (valeurs de la case de base), "color": "#RRGGBB" ou None}. flows : {buse (0, 1...): type de buse}.
    bed : plaque (BED_TYPES). process : ProcessPreset."""
    k = template.slot_count
    heads = list(heads or [])[:k]
    if any(heads):
        slots = []
        for i in range(k):
            h = heads[i] if i < len(heads) else None
            slots.append({"base": _int(h.get("base"), i), "preset": h.get("preset"), "color": h.get("color")}
                         if h else {"base": i, "preset": None, "color": None})
        cfg = build_project_config(template, slots)
    else:
        cfg = json.loads(json.dumps(template.config))
    if flows:
        n = len(_cfg_list(cfg, "nozzle_diameter")) or 1
        types = nozzle_types(cfg)
        for i, v in flows.items():
            i = _int(i, -1)
            if 0 <= i < n and v in NOZZLE_VOLUMES:
                types[i] = v
        cfg["nozzle_volume_type"] = types
        # type de buse de chaque filament (Orca ne le lit que pour une buse Hybrid) : sur un changeur d'outils, le
        # filament s est sur la tete s (filament_map vaut souvent 1 partout en mode Auto) ; sinon filament_map
        vm, fm, tools = cfg.get("filament_volume_map"), _cfg_list(cfg, "filament_map"), template.kind == "tools"

        def head(s):
            return s if tools and s < n else min(max(0, _int(fm[s] if s < len(fm) else 1, 1) - 1), n - 1)
        if isinstance(vm, list):
            cfg["filament_volume_map"] = [str(NOZZLE_VOLUMES.get(types[head(s)], 0)) for s in range(len(vm))]
    if bed:
        cfg["curr_bed_type"] = bed
    if process is not None:
        _apply_process(cfg, process)
    return cfg


def edited_template(template, heads=None, flows=None, bed=None, process=None):
    """Nouveau Template avec les reglages modifies : meme imprimante, date de modification notee."""
    t = Template(edited_config(template, heads, flows, bed, process), template.application, template.orca_tag,
                 template.captured_at, template.source)
    t.edited_at = time.time()
    return t


def _process_fits(p, template, same_printer, printers):
    """Prereglage de traitement prevu pour l'imprimante des reglages ?"""
    if same_printer:
        return bool(getattr(p, "is_compatible", True))
    listed = split_serialized(p.config_value("compatible_printers") or "", True)
    if listed:
        return bool(printers & {strip_project_suffix(x) for x in listed})
    cond = (p.config_value("compatible_printers_condition") or "").strip()
    if cond in ("", '""'):
        return True
    return _for_printer(p.name, template) or _for_printer(p.config_value("inherits") or "", template)


def read_process_presets(template):
    """Profils d'impression proposes pour les reglages (fil de l'interface) : les tiens d'abord, puis ceux d'Orca
    pour cette imprimante, puis les tiens prevus pour une autre. [{"name", "group", "layer"}]."""
    out = []
    try:
        bundle = orca.host.preset_bundle()
        coll = bundle.prints
        count = coll.size()
    except Exception:
        return out
    try:
        same_printer = bundle.current_printer_preset().name == _cfg_str(template.config, "printer_settings_id")
    except Exception:
        same_printer = False
    printers = _printer_names(template)
    for i in range(count):
        try:
            p = coll.preset(i)
            if p.is_default or p.is_project_embedded:
                continue
            system = bool(getattr(p, "is_system", False))
            fits = _process_fits(p, template, same_printer, printers)
            if system and not (fits and getattr(p, "is_visible", True)):
                continue
            out.append({"name": p.name, "group": "system" if system else ("user" if fits else "other"),
                        "layer": (p.config_value("layer_height") or "").strip()})
        except Exception as e:
            log_error("profil d'impression %d : %s" % (i, e))
    order = {"user": 0, "system": 1, "other": 2}

    def layer(x):
        try:
            return float(x["layer"])
        except ValueError:
            return 99.0
    out.sort(key=lambda x: (order[x["group"]], layer(x) if x["group"] == "system" else 0, x["name"].lower()))
    return out


def edit_choices(template):
    """Ce que la fenetre des reglages propose pour modifier les reglages memorises (fil de l'interface) : les
    profils de filament (comme pour les couleurs du modele, avec les prereglages systeme qu'Orca montre), les
    types de buse, les profils d'impression et les plaques."""
    template.attach(read_filament_presets(template))
    template.add_system(set())
    cfg = template.config
    types = nozzle_types(cfg)
    choices = nozzle_choices(cfg)
    process = _cfg_str(cfg, "print_settings_id")
    processes = read_process_presets(template)
    if process and not any(p["name"] == process for p in processes):
        processes.insert(0, {"name": process, "group": "slot", "layer": ""})
    bed = _cfg_str(cfg, "curr_bed_type").strip('"')
    return {"key": template.key, "kind": template.kind, "u1": is_u1(template.model), "heads": template.nozzle_count,
            "profiles": template.profiles, "maps": _cfg_list(cfg, "filament_map")[:template.slot_count],
            "flows": types, "flow_choices": choices,
            "process": process, "processes": processes,
            "bed": bed, "beds": list(BED_TYPES) + ([bed] if bed and bed not in BED_TYPES else [])}


def edit_heads(template, picks):
    """Cases changees dans la fenetre -> entrees heads de edited_config (fil de l'interface : un prereglage
    systeme est relu en entier). picks : [{"i": case, "pick": numero dans template.profiles, "color": "#..."}]."""
    k = template.slot_count
    heads = [None] * k
    coll = None
    for p in picks or []:
        i = _int(p.get("i"), -1)
        if not 0 <= i < k:
            continue
        pick = _int(p.get("pick"), i)
        color = norm_color(p.get("color") or "") or None
        if pick < k:
            heads[i] = {"base": pick, "preset": None, "color": color}
            continue
        if pick - k >= len(template.presets):
            raise ConvertError(tr("err_edit_stale"))
        preset = template.presets[pick - k]
        if preset.light:
            if coll is None:
                coll = orca.host.preset_bundle().filaments
            q = coll.find_preset(preset.name)
            if q is None:
                raise ConvertError(tr("err_edit_gone", preset.name))
            full = FilamentPreset.read(q)
            full.system = True
            preset = full
        heads[i] = {"base": i, "preset": preset, "color": color or preset.color}
    return heads


def read_process(name):
    """Prereglage de traitement d'Orca lu en entier (fil de l'interface)."""
    p = orca.host.preset_bundle().prints.find_preset(name)
    if p is None:
        raise ConvertError(tr("err_edit_gone", name))
    return ProcessPreset.read(p)


def log_error(text):
    try:
        with open(os.path.join(storage_dir(), "erreurs.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text.rstrip() + "\n")
    except Exception:
        pass


def app_label(app):
    """« BambuStudio-02.03.01.51 » -> « Bambu Studio 02.03.01.51 »."""
    m = re.match(r"([A-Za-z_ ]+?)[- ]?(\d[\w.\-]*)$", app or "")
    name, ver = (m.group(1), m.group(2)) if m else (app or "", "")
    name = {"BambuStudio": "Bambu Studio", "Snapmaker_Orca": "Snapmaker Orca", "OrcaSlicer": "OrcaSlicer"}.get(name, name.replace("_", " "))
    return (name + " " + ver).strip() or tr("unknown_app")


def is_orca_file(app, orca_tag):
    """Projet enregistre par OrcaSlicer : etiquette « OrcaSlicer » (Orca 2.3.2 et plus, qui signe
    l'application « BambuStudio-… ») ou application « OrcaSlicer-… » (anciennes versions)."""
    app = app or ""
    return not app.lower().startswith("snapmaker") and (bool(orca_tag) or app.startswith("OrcaSlicer"))


def sniff_3mf(path):
    """Lecture rapide : d'ou vient le 3MF, pour quelle imprimante, combien de couleurs."""
    info = {"path": path, "name": os.path.basename(path)}
    try:
        st = os.stat(path)
        info["size"] = st.st_size
        info["mtime"] = st.st_mtime
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            head = b""
            main = MAIN_MODEL if MAIN_MODEL in names else next((n for n in names if n.lower().endswith("3dmodel.model")), None)
            if main:
                with z.open(main) as f:
                    head = f.read(16384)
            m = re.search(rb'<metadata\s+name="Application"\s*>([^<]*)<', head)
            app = m.group(1).decode("utf-8", "replace") if m else ""
            info["app"] = app
            m = re.search(rb'<metadata\s+name="OrcaSlicer"\s*>([^<]*)<', head)
            info["orca_tag"] = m.group(1).decode("utf-8", "replace").strip() if m else ""
            cfg = {}
            if PROJECT_CFG in names:
                try:
                    cfg = json.loads(z.read(PROJECT_CFG).decode("utf-8", "replace"))
                except ValueError:
                    cfg = {}
            if PRUSA_CFG in names and not cfg:
                pc = parse_prusa_config(z.read(PRUSA_CFG).decode("utf-8", "replace"))
                cfg = {"printer_model": pc.get("printer_model", ""),
                       "printer_settings_id": (prusa_list(pc.get("printer_settings_id")) or [""])[0],
                       "filament_colour": prusa_colours(pc)}
            info["printer"] = _cfg_str(cfg, "printer_model") or _cfg_str(cfg, "printer_settings_id")
            cols = {norm_color(c) for c in _cfg_list(cfg, "filament_colour")}
            info["colors"] = len(cols - {None})
            info["sliced"] = not main or (any(n.lower().endswith(".gcode") for n in names) and b"<item" not in head and len(head) < 16384)
            info["prusa"] = PRUSA_CFG in names
            info["plain"] = not cfg
    except (OSError, zipfile.BadZipFile, KeyError) as e:
        info["error"] = str(e)
    return info


def needs_conversion(info, target=None):
    """Un 3MF a convertir pour ton imprimante (target : son modele ; None : celle choisie) ? Non s'il est deja
    fait pour elle : un projet OrcaSlicer, ou Bambu Studio pour une imprimante Bambu Lab. Sans imprimante
    memorisee : un projet OrcaSlicer est pris tel quel."""
    if info.get("error"):
        return False
    model = target_model() if target is None else target
    orca_file = is_orca_file(info.get("app"), info.get("orca_tag"))
    if not model:
        return not orca_file
    if not same_printer(info.get("printer"), model):
        return True
    bambu = (info.get("app") or "").lower().startswith("bambustudio") and model.lower().startswith("bambu")
    return not (orca_file or bambu)


def source_label(info):
    if is_orca_file(info.get("app"), info.get("orca_tag")):
        return "OrcaSlicer"
    app = info.get("app") or ""
    m = re.match(r"([A-Za-z_ ]+?)[- ]?(\d[\w.\-]*)$", app)
    name = m.group(1) if m else app
    name = {"BambuStudio": "Bambu Studio", "Snapmaker_Orca": "Snapmaker Orca", "OrcaSlicer": "OrcaSlicer"}.get(name, name.replace("_", " "))
    return name or "3MF"


# --------------------------------------------------------------------------- onglet (page HTML)

PAGE = r"""<!doctype html><html lang="__LANG__"><head><meta charset="utf-8"><style>
/* Titres : Inter Display ExtraBold, Copyright 2016 The Inter Project Authors (github.com/rsms/inter), SIL Open Font License 1.1 (openfontlicense.org) ; seulement les caracteres de l'onglet. */
@font-face{font-family:"M3D";src:url(data:font/woff2;base64,d09GMk9UVE8AAFdgAAwAAAAA4FAAAFcPAAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAADYKJSxp8G+QwHLsQBmAAhAYBNgIkA4h8BAYFhhIHIBt63zVsm8YR682qagBnqjcchcDGBQCZyRxR0XqJ7P8/J6mMoWn0aQqAuOl/KqWIy61CxmwWVFV9zIHZu7xirl7XxJyjjZjTFiRvmyQySUJMuPcVemFVhVWj6SMYusUSHY4TjQlmgg7qhO+hR29/XMTrVZLWkkhUd6aiUCzlsHG3feTqYr+fHUwkK27vqtgq9woVfeilG4skEs8dnuDXxKYSlehDvjD+aM053muE8fP+JxQd9zolzz8Dx/mouRbRWdWzG5yVA8SnmacwAHlrL5sn7zDmnWeeEfP9Nf/M/GG+PG+cbb6+oX8rPWiTPInIMn/ylD5FnX5fIU+F5vnaPIno+yWt573/d5ck0YeLEuGCRIGQJzkHWZ0jJhWiwihkFBJhKaBkCzIHZGeTB3hRpWq8q6pu81FY4Of7KkgLmvzza0879+notMW8CKZqEUs1GHqxC1r+mOTmDyPul+DWTkzQqdA31U8plEJfKYUypdAXSqEUg372Vyn008+ZMn3p3C6F9FMm+P/P753/yUgWXV8s95+v9/8R8JoidikWqwXRIF6jAg1tX3nvVowZqpo6NQmEIAklmLdAUAsUfO575w3l4fu13/2YeqimCe/ifUtHQ2S2s6UQ2zuXOk3bafHtEKIJGKTYb5DYsJYKuu2DJRZkGGpoud+AuKvveJdMjuaGJkrykmAR+fslzBqeyXp/SNZmkmeNpBlSoMHgP6t9/75LqZBC9qxKOauRCWloj4m7dc8z4jYA08cVWbtOXw1q1e6N1CfgJy646AYx8VRPqgeTppp1NCxMjGTT7LYIFRslGxqh0P+OhYrcInzSy2+dW/r9TFJisIi6QQtmjAWYshVL6eA49F/Tjad6hDO5t/9yoZRqUfgkFFUUEiERFilwTvD3plql73WTRFOrodDEGHJ3745YC57l7FRdDAGkqOI4l55Jt/Lu/g19fHy2CCNSaEKUQEljQKyhkWpJStphE4JIgOIKAxqZ8VzjHClPcqxGa6izktZJ2vXZOWuC8DJpopmLnMk2yK4uutTZaC8NNo4vyY7nsf3e9OTl5sgCy8qqevt5yhhPEF+t61hI1M3KNbNprCxR6hBBTHNwwcn87/G7H9m032M8uo3K3X3prIIHSBANlCC27is8nsU3L6Gx/B4qRlRVRYye9jb8PnfGu/WureASgoRgg1iRwUrwZPCJhBCW9Pf5TvgChbT+ZlyfiZr2c5Y010rXfxH5l4EfV+hHmzx+XGM/Orgfnfxvmc1975XnJZ/56IvA4e/5jyL9//K/7vrq0z0ZTqC/Wm9rXoGh3/L0ReEvyC8QFcbM2fERLVuNLiOMN8tSG+x1zHm3PfXO74jUM80pj/wKK66MCqusse4GN6YpzWtFG9uVtIs96GUf6R+bTJ5pjMFYjvP4TOjET+7UTPP0zKCZMNNn4ayffXNqLs6teThv5ws3BDhFzpjDcrYcEXwUTAPnUcgtOHTybPbPgbmxlHgT3oF3d9cVAf7rjFt2ND+D0yRASmkCuVy7/Pc86M6KSg9OiGvw9C1eHx+r2LV6Y/eIpTustF5/vrjp/wGRxwgJ4pb7XgnJ5L7sNNH6EDOpTIfiiytIEeFN2Qs5Xs3STCUrDEF3HQKxEDWzDwC3Ah1l2QYuvcg9sDOWoSB/9CiJzqRm5TCmR/I9G32H5x4RGsaRHACAnYoMoBIF1iQkVA68UdZ5E/9FFpMAIUMNScJJAFNhwlPK0QEA2MEELw6AA0eAHQAIeBEAAGoATgKYSgbqtXK8EDQG5x4K1X75XTP5Gi2tVuGpWTOBPX4PRjdOmgUzS/QOFLNXqItj2GmnanxxKLRCLvQs8HGDkku9Qi3QZI5uMHJ1fu34msFL9yp1WL3UfKw6uXUotI6IOO8HJ+1NUbMs2bkq7t3Yjf4rmPapCpKxVc2b+hAylDZvVOdhtXWx1Vjs9t90Z1c836wY1zvk+Ray3vj/E2TbADGBdbAR1sOaYAOMBtNgE5gH22BzwbKxE92BXbA9sB3YDU6wDw7AONgPe4Lx4DxxBA4VPBtHwRdC4MTERAiFxRAG5yA8uBicDyIbV9FduAaXg9iiUZAQXIckuAV3YArchhvBVEhuTIP04AG6Dw/hXpDZeAyPIBfmwQoQQDGUQQmoHIAIGBSBEfSCTOAHAZAHBWCMHjyBh0pQhnxYCP6gCI0wCj0fBIMYqoCDauiEDmhHr0ABlKAb9NBr0IcWqA1qoAsMwBAkIA8rYQHMhUL05hkzIAgCQQ69h2WwGhbBGJiAPoRWqECfBqXo6x1zYD4sASH0gz4YAgNhGBD6fjcb/UU7A8JJI3+WTk2IsVbQ6ryVIvyiIS0YlbEwQ2gANRGzFMW+sKnSlMHDH3a0SGl//FGVo4j27JkdLfb0XDx7t+eyJUh+kcOl/kpfUn6pp2TmtXytXZdE5OkbcrnyWvIJ8guWh0KhtWAbI+ecVveO1+AfVykJe6NncYT6UhKD1kQ/yWy0IFrTC4z2KHA66xhvDJuhuit5rBTRy9Z7WkH1LfSPGUAN6rDOWE4bY2RrNNdHH5weTpuEmCxNp3GfZ5qZqlmO2dx6d0NZVOwals/2PatTVmOnqfXo5WFz4Vq1vfOcsAfbdzrgHR7+Fv9HnCScopxm2xfaDzsXuvp4IJ6EL+vbu0wNtF1TXB8MloYUtzUm5RHsUT6emqh61kzRhEOEsXnNvH/+a4EgmhH9iOnEawvu4u1iaSnig/Fx9cn0qV5+WoFJaiQHUhipcA32DfXlrJc3Sn6H/JL8GjdrCQ1/P/8z276dUAA14MXeNvBYYOX+w+FAUEBQ11E0uOBYd3xx/JslH3lxrrpcuqxcWTcxsg+57SYoLT+0I8qfUZEFz8WXalTJ2yf6zgd39OPnX8yPPWLP41a8UTGLK/8OO8QE0YTAhAW4BG1eUjI42Sk5LbnJ32h1hsRj1LR8WkWfMpl0k/QbrISxGY87/3fivyGhnpGd0SoBlJcyoRKpw9qFVq6325aZhdGv+FBWQfwlwWY/TA/l9CPDqkcve3Tgo5v+0mrXP+vKa8rZyoPNcFr2GXH7tJ2BKCjBvqM1skb2tVsjtWF1c7W3oo7Jnj8zjD7fZ4/Teh4tFtIzH5Xnx2UxX9Z+3Q1G7HtVyvD3pFU2HeOvm78lL600u59j/HgTTjr/6L6pBXwgI9ET7ZxtN/c8x8gMk5GVql/GrEkwgVZzaLEHHnOQfy30gl9OA2g8cSlD7Sh2NEkZNJ66gncaL8Ma/SmFj0wcDMds1lz9CJAqHD+yXA5Xt3tWxJRbRuXZrNuqj3+eU3UNsA71AlPlBeKRs77IvOMx/JRCnz26ZmvsPC0zkU/hcXlR+HqeGjx9vSawHJpaECIjStLSJKflVxLFMlaYb/B/uEzmy/4/OMMUddYajTee4TdnsLpm53lwPJKu/90LfhVRDwScRLGqxwU4Kbe7GwMB2zJ0V8nPPcTH0K12PcuLk5PmtOYeEvXD6F9Q76yv+mUx/BlVjUGps3T0mFJ4NGug/yWsfBF76KB/TgezvFRTCELtIOD/Gz81EKOYILRLnW9qbnO0+cdHd0bj7uiJdm1HNPlGzb13/B1OdeFMKeLJWghJw58xn/LxsljHCqVMUDc3ciN05K7WFTi2+VtRCgvTlEjEWWQkGW80UfJ+sXOmQcDv8gOBFAcdk6TYDSNNyVsATBtxOXdwJbUeKDb5Ebb1hQCu/M7FkoP7Rm0RTODpbgL+JdhYjLYstekFwt/YQjknHNo0ODQ9zv2cVNFJFABgGZSPcDG9j9hVJoJetWsKd64kRweQm2QT8nQkRy5TUOjKeuFc/7S25KJvQ9sB8MJCr8xV5ngyk8UrNxfWs0+t3ZhyhJ74BP9357lPy+O5TzM013KfI0tRRIjLi1n1N3NtRAwMw0ka4OByEOps7Lte4jOd800/X81zHPsQx9m7w1GbfD6JGEoi40eZ7/PvHr6X9O0z2dOa9TAmOMdPfrgfHIVZFoGFvMS+7QD7pp/ZC5uiTVIGhHdsoUMhNPXku4OOPURevTLG04amPdZ1pA+YHGCqFeWkD3Ul9cgyMlCNPM4C++mil1b63X01OY2K0ov5rrCrsNfWyro5VtsvcGT5icCdMxRZzvWw+Eqy0HKe7nscv+aRHNpKxy3eFpn9+NP6//zGmd8xdRf7R9mPHfFuY/zhb/t/xDnGT2pCodvZgxjd7Vt6nn2RJCs6awQtbQNJTenfjF9FeEcPH9K4mHuKpyUaXLVCjv4PKIiMdF/z9o1POEQxZYUsMt+CQl5KRZs8Fzu3/dZJFNDgPW4oHHAyPCD4+/8wqiywyV8oO0mGEm21S5L7tKRIW7AlyVaQtOMJucxw2uJzKXiCYLvwg5tJ9AaydKGBgvz5Y2n188Lv4dhrysMal9bIoRBkrApE+ZqFN/6MJadaBR/2nto8EnU1EkYeE9EeeU15hDg2c0LYwbsVUlz66hJBJzELyX2FPS3NUpl9nWOze202J+JvfZGVcDuGjX1jNzEUqm+lwb1b2o8d83KE7GHC3NpvLQOXR8aQYUY0YkhzYnNi7yWZszZbpzCn70R8Zy2tFK4alkPwatgbFscZJlPZt+Y+Oi37cc4yTejun59GnBD9sQf7k+mq/LLBxVtBwW8pCnvwltVhgEuE4GyxgJ3fQrQTn/NjPYG6fkrU15eEiURmpExmzcJBWL0Yc5HcIWdlA/P0bmAr3NjnJl3rTGHzpOtgBvvX3CuWVEeFVxGjenULy5PnVXQrPUiJd7g15xTSeOIpuj6FDv6InD8pl7dd7jp2RJoeypSUeiA3n1xI4ifpnicK/wSR1NrJxCERh6D+vbHvPhF7XjFClhOk7jtQvYyWk4+5/WvCQN2KUJ7fpOzZdqkA4I/bihmUeIZa/oHVNurA7D6eCk0AK3hR/LloUjQWzJT4CxLxtS94AZm02MsmZWUFI52iMf9ZTyP3EriVNPE34F5sX8LLcNPS/Pe08fEzyecKH57fn0CV4oGE21UlLxMLZhI7hipFnHDqjtpaunYC2vZBuJhTOdeDNO3aAQyngyaeK7TgAGB+nZFDXUmSMq3BtiTbUaYNk+RKFJVlA7Un1WZlWSvRu+Zf8TeX5ne00ZT1r/R+7Iy/NwWP2astiTjbVtscDkiNUgFlPQ8H0l0LCH8Yyl0O3D+td0FpEl8mL6C0UGhzEYfUpE9hNS6uueovGAbcjebtKekyp3eYgLlZX85hoa1W/VkGAWsv/0/IbLcy7TaTXQTbpc8qEurGVxlL7LfHX2us/2XRkyuxIbS/RLyllQ/XTnJ7H3m9J255f9D3nsU1HRf1f7UYvTPTX4//4W/KwmuGoWw8/y+xz5nHQsRKCKfqVsOnCUAOIcjClOFJ3diiHSAkx30Cp3r+DKBvruXfsIDdWHmKqyhuvWDa3rsAWIVI7e5QJjT11NHijiLL0UgH9nUZwFwrydAAfJRkF3LU5z25MLB4uLI8ZPKkjPi4njhvFBuKd9oQU6Yl8RhB4kDSb92cQpCX5PUHob2mIR3ByESTSROHukAyTklf00WaJemXyyM48M72L11gqZiGZE6BHdKl/GFGirdTZXIrhyed7i6Iw2c8No8VnkQPFjNRwsVdfShf1uLL15SHArhlxu7wXmYcm1CAJ4Ln901KyVncUm9DB3ccojboF/jCVHEHh4MZ5nyOFg52fNS1Hf3/cbJ986fdi+h0BAD8P0hBFswGL/YlmWs05TX5Tbf8Z2b773pVY4fzyLHVRMGlgWPdX5eEa1p2DF86DU9vI70O002U6pNKRVeafHgnF/Yek+s9tw7FTc5L2xTLAG5Htdj9DNHu3zJqApqJpQ6P519THs+9gv1T0tjLqTrNKHhivbgiQ3tCTFN65DDQXx3yOBF64IEj+5GNsICNnFTcSRQkQCZp4kQyHRLeaJKh3QMxEUhQWcNtBUEoBBonC+14CCNOhtNKipIlTc7TirR/GGCXjFM9bqexZ2GjkA69WYFsTzMA2aH2bFZ7vE5pIN0XFRH9l+ihvtlGN/C0+BoZdTVbf9CAIWF+HtIZMuZZ4iXpG299viVbICGS58VfRN5f8hFtmwtXJpthwufGxN+dNkOJq+yxA43Ky5vX9iVfFLUBPRf5jrNx8cp3fnt/n196wzs3v1vi8juejdSAEtKoMBmmSc/2lPwDkpsyVPG9KX8f5e5V4IJL6Zm3lQmaYrtJwYRSw74E/ApAjFTyLaE4zzucGbe7c85k1DtYIK3xwJqq1VVr/N7CqiJVYCe6Fcw+AnVnsCLTRnSUGsxaosXmvUb2HNnLt944atOIjW40aVH6sMw6pkTIn/iN+Yy1nEXpJK59cBnqI5s3UhQWZuqOjz0H3D/gwQG+16L7Fk1e5D5d+CgjWPaekQiQgjBgRHZ1S/rDgHO7p8X+DaQ9p8fjuY/mPI6o8d3U4NoDefLLdcsXLvPkjdQga6P3blgN+r+ADV22we2Dbht8u9efpvsjhueQZu9zqfACigFjruc4iyz4Jz89x9zydrB4JKIujtWupJCfDgMJwpjmZEyFBnnSdlTSKzmi1C85GfWYclKfZQh7ZdPSuY3w77R4FEqczxhL+jwm0iPctIeJcEMoL8GG4tBvxXg5Ss/xH+rtUfoTVjvXr/nx8Nv+xUtXv/XDe87LjS2v6yNhOL27/l/+puf87yVxVMFJzJuQxDGHZ2FuWRJfg9tZr43n3iUqvWAHodKrQXmLAXHIetQLz4W8k6hewmOi5qGLlybswYlZyfujWP9Ew0uJNCeJOFSj5AWr72dJQW3+NX+HcplTOGXGmwnoJb96+R7zL35Y0j0/HpqVCNl2l7bh/u6MsgTxZz5ZWPyC5XY+7vqq1n95LEp7rL/tLleAYNX9wb9eJPK/1p36rzVOLF7+r3FyksYCx2fTnexCXU+6iqv++PzkD7poGWbi5ovUpl/20nEvqHd7eqh+xTuLRNeeZP4XwePGr6fX3I9xWV5+Tr1IJK8zyi82qXLxa8+VBbuevoRneqx/bre/JDh3MZLX4VtQQipYEOyvT1x7ScFnWbnna5AvT8g0k30FlnOa6G8EoK5x3cxa6UT85v/lxmQIfVhEHdDih5NUdxQntwhEjR60hCMgyQoxEd2fmZgelMVOzIO9e45sC7cyOu95loreUGQ8YuRnp0H1e7m1kD+4ww2OG8mCfRJaIH1gT0l1S7ay+atC4lJNUBDrj103WwrmLfjsZaCihFkSikRHQBbKVV1RHSXGljf0Ddqn+jRG6Q9Y59zWsJCS8Awjur9D8OZvEgYXDJsL3xHY4+ipvOfj51KPqC2jaXmNnPQk856HV4Zcjf2cyj2NWC+6kibOJDlibzJdsenYbmCBIH4ybxg+h3kyUHqIW0HjvKeVFnYqd25dJAmCS9LlozOSf6/H5koO1xEI2jlpc4AAysElg4ZWkGOiFXK+QUvJwOOYqbxXvUwlv/s7ywzJx1MnoM6rW6e2A4rz/UQZ3rNl2xYPzBDuO3yK02BPGX7WCzVGanDOjffJN5LCGteUN5TydA01cy3XYm+FxZOIT8QEvJ7HkkSwpmVg/bVVSWFruGXR/TwDpySdfnSeH8H/ZHyz6I02jjp+t3Kkj/GmY3Fzl9xfpTRTpW9JTZBmCl+9/L7tmVOe0OOXDTa6fO6j8pSu18aK8dQ4kuHoEx0qfUoQiwMgZD9WsAEqYHHVW2+gO4efx3ycHlt1grnI5QSO6k0CZ3gJ0Ym0PsD3lKF9Po0KX8D4R024r4yRlGh/uUtjeNpwJZe8wIKnmFpqwjWA6rsDWvk5SvgpMORCFoYTXOhNxiV/BkerB7YSIe36pAx3peTtTGkk0QXN4OY06uV41FjdKGl0PVujc0fHn57h58Ex3QEBIBun7K4TUHKtMaHwvyvnOAY81+dazi3VYf4kij1cpoWfcCDQKWObaqDwwxT/SxnOlYZTv82kO5dRuaOHWaFzCGNLv/7qPcixOcdiJLaAAY/Ta6X3ZVfamnt1Gy2M7maG23lsTg01uK03Z0oCEfsf/qY4FOd7fKx2eiYAxiEPzLf5tJX7cZEZUdPSRRq7L0MjwAa3RpNY4/HR2ukC1JpHo9jsHoQxoGupzy0S9yZWT235v6Y8dZ9ybFk+KZ6l1rC3tq5UGeuN27/8aif8H0aQ5WF/mQsl0dYMJScFvwhSwYCOUtN9XMJUIJUX3G3mMBd8gfUD3KkGKk75QewaLsKN34W/mV4Ck4GYQTrgtaVzw4vEApjC/+rRUUhwq1cbNmTYIAkZvaUCAn/9PKX4iKYcN0qtb0/JwnGsHQp+fmSNe0KGxq8VwUHpcEyO9r+ljnAMOIm259o0nPS3YDSPWVzXQu69e2V5qoauMpqMO+U8Nni8pVd97KDmhrUEwgXEyr6QlDMzF+LJmDIwkmVFGilHbiM0791LMGdYuF0SJSzetCskBtNtvCcJrswNQUJ/eXzeAnFB8RKLHySs8rufQRCMbb/hFAynbDcJDDcIXXqijbPNtpsJgpMh4+mo7vw38izVv1svzE1BqwsT6YNI/rC2DJ381+K2G8mz5Uh6npSYbxMU56zN+6uztRNB2IDRR6NCHwnPx2sRkPXtpTBpmc56xyIXCga2VA/VmG7rPEBkFNtaJocxP62wcRu/m7Nizb0/J4jb4MS0x9NtHRc/BG+4Z1ICvvxQoYqQ0o+1ikQ5SoK5yfSmxVZ3e/w3gqA8giB3MIL5CHnnEHII4Rw4FO/8xlS1oy3VYWUYfkUqh6gop81fdlFrWkmpXj3L0vFprSCoR5aepyVPxcPTElNi7P/ZnvIQVAVN3c8yfr0bZ2E4a7G75R9YwWjfHi1LW+5uL+VkW6qNhlNBsOeUp+DxiQldubR8R/cRhF2LDYHw9d8+Cv9BKwvRytkkappgtjPIeGHgeyc0E2tuhSACwsIS+H2UeNq6VFeM3PqQYmKAVHwrqujAZqvDMSxlSKr3rdJ3dIAhgUZNyfgBYWjFvOcPkeUbHJ/Y6s0h4bNwyL+5t8QdbaCDgSMBOnKxzSL1IuU0PfGyg4NwK5Bd5xsuy8eVfo/Tr5WY8zwfI9X5eLOmSgzrU0d9F7FZL7XUSppeWuxOZR13R5XcGbWgqbJ9bD6FtdWngakGmON1XM0Jm1M6p0QqqeJsktOmkuYpOaqI5jRpOjvMQnMqgQdI1naJ48Y/QNckXX53kmJwuOxrC7nki7pevZ3EfNGFLMeaRvytqDJWY2c8JEPn22/T6t2hLKcao4+tqT3+vYm3OVdjSxNBWGcmQc201/j8wM7X2DKp/gsKPZoSNx9xQShiBpyGCioxm/hK0G+ECM4kmlWS+O1KboieuQrQ2gXlut/eiZC7KBfGH4PhGPPOXV+4PjAbZ9374l2YELZvi4+A7099+dy3+CEKXsWD+OWxb+5jkUyEn84ZdBfDdqx7ws4cnxuthHWqgQqrPv//aMaO4zqyaYcotqP/d+t58opo7EXqFbWuFauZ8aEMxnUGHUvLG2D8A4qc37jPf7oGZYdQHw7zPpvh3JTxQ3dtSHrIVTf6qPKuyPkyDmQuSjbjgtBNWT4u9NBvDMno/R5DnA7HhD9vbOfX84Yyik4H1b5DNHkwuPnloOWAknw/AYb7oIqhVvOyfHTs7LGNQx+2Wgs9/bbgW6vjuccOVRG3pwJtWviOo1TsRBhGSy6gF7XW+yo/Q5Eqzg5+jnA/DcbMp8BHRQ2TrnvvCn1Neeo23KdE0LNOexresrwR8J+H5iD19uylBPxRLH/+0xlONsWeFZMrJsDxXuro0m+8FP0kGJpA70CdpmVhkweY57wCBNEAFB36vIG/6WY99l7of0jEHjEMbTA1SePWh5T6fnfC+2yZt8fMwhxnbe1PB+HgHMKa/jN7uD7IUPY0aSaipm65uyRXK0KxSdkQnM+PuafL7z72+SPn3Icy58B+E66AI6wNbp3/eIP7l+2qH4hGlFXZeaTxoVjPEqXM0zI3cgXTICptCjSDjdi5sONKcboiCWv4AQ9kOr6+yXesrrqlx5VwCJxlVGkIDMM6Px/7C5DvbNmlQFJwqxtAPURPoTYxHA2w8oc9Moi1GA0V9GLnYuNj+t/fbiUM1HPyrotA6anc41KsTaCbGRUullcl5ZNCu49Fl5exrUeHyQpupeWhe8rkBRWF0NX8a3IFtS5BdPVcRnnlQOay4NqB7LT7VHb5ithq5LXBfm48z/zyS4g4jYjDhc/fpbiDCjkYsjkvfseY+bjeo6Nm7wIB4bpxyTpQyhnmjKQmA2jblIWijJgj94Z2blgj6k82G4zpPuapTmIkO4n5c7JwLI+yMLcziW9zZGalbDz3qiGbYdWarQMQrDCDgtEcTzlLNf84ao8D2TU3brp3PfxdbftxDoUcnd8LcvBOxMBlDiMrYiO8NpnyCRY4UxFhgbn1siFkcc/OZ7BwU2tD0jjTO1DWJPJQI+Z6PlGTHvcuEyfq/zm01JxnmvdiJe0NsgJtF1pp8FAl0jxn1qRjoXYpc9baR6LY5Fbmwpker/Pxrb9g9unD2pNzErl+K5wIf0HQ3XqZ3Ni3/dQO8z59v11Tdj24240NuYuiOyWLv/zRLuR1aPZw7H5ODMDvLnhQtasaKncZu1/RIfpRV/+EDNH2j+XOHAWBzd6dDDRNluQDUlhwAbt1v4fIuynhk/nBhF/KJic77iqJe4S8p4S94H68V5gB+y1hFOWt6dWcF0uAd/sMebtz9TdLZrvfcseNPxT5x75pmj0LFB6G1sPL+/2FLSUJ2+m2e/vfO8D3WHTvr3ct82UoARBeX7y9NGJ829sXK2Ehygocn0x4nRr7Pv0yQ0P190YQ4rrvd/NDPab18AN+n4NTf0PhwT2n3sWWOHiY7dNt2n09mw99yepf7BQNThvXX3mNTtwGVheUPVJmTq/gvyT1rDatjISNrScmK6dy+mXTzvlF0arty8ujzrvMtDxVj5wsiK7y+1SVkRdlfN7q4v4i4qfXlPMZt0qV5ZQdsn9iMxQx035a7a3eu0B6KsuehUKPTwqBEfiLVUlWOoLAXajCHSojy4IXjSMEVUv/hMgB6y5FK2e7vlfKYYbHGlPIqilipsc5UX58ah3TuB0Y/Y265kqrmGW2SqNO2l/4wTocbzxkw11rx7ljDbAXS9/0DXsTsMPPtrUC+qGwtVZfWSdZuO9Jbs6ROpL6TKqTGXu66/czGEeB+C8ZfOMPlutOxzntfPahC40uFAddknT8IWHEwGWA3yQB2Trlfk0JSw0e/zHPfVQet/+yXjctby1/e4g9/h/JqHHawwhipcnww2mdZBkZFvryVnrjAFYvZ/z9s/PLRg4HjmZ9Onlh8SvXuaZlx/KunXH2w3c5GR4myxCYhELDfQ/UEbtI1547PfMYoxbmdGwiyOcFW54ldCbjR+wpJHvy40EuMj0d7I5/Ej86EoXOHqX9r3zITR5aUWxg8oqvRv+CFc4Nixbt+shj5IDTkT3ONbaiECU53bJdEYVgZFCo4vX0nOwSzxyjo9uPvL33NGdoj7cuqL79tY6u77LDedYeOJn9OieDw85Ap969pwp2qvQmqUGCnMLjUycb+tWzBp0A0U5q1Z44PMvDsMpyduP/d/qPiEN2qnC5JXBgC/iu+nSMCF/pQPmH3lnzcjOTz0SCblxGCq2l/uFBjQCJYQ3fcEFwbHx0vxtxPtjGS8oLxLa5/s9v5LFZ5y9MMmuUHlX/LOwEekP8HI/vpD8yuhxI1iNKvZQpS5SgMBifXGoelXGAcfL06ZPhZd2Zv7sNP1SvePYPP/ECNDafZHsJPKr4keV9shOobcdTb/MGCsMFwro+kJlrUkZ+cDJkP5Hr7Co06bX6mWdLxrBKt4x4p7l8gqkJO1fWduYVA0a2gPfA4g8KjVs0jdPj/FVj/GyN3ZQoKIN0HimkJUO66XTtynCqIrq7lEnP0DEONWcuTjZ2uUkgeonPknwOiATc5FSFYBGk5xl8ZmJedL1Hec206yLB5dYkphQMz1Zg5Qb1MrRAYpw6hxbSYflQ40SQu7nTOL3GZJGYbR8oSv84lHOj/sLM908DeaFI7ImgMpiSZJtzcfdHuZekVCdJszF1xHaHTlAdLgR2d4QknVJq1VHAq2DVu0dEXNvl/hSS5tUCsHxeznm/4Uc5892DCGJntv9nSsRVcBYfsShJF4sTq5Q3OF8w8Gj7BSUIBw8led6ZOHZdgRdNcKSBu8KPI5E+uJsIuCSxrxsEcQp4jbswcKsoa66GVNoGHa/DGSdJKOWEXW4ntQ30cc1R0NiHBd8XegDRF0oDHoJXlvMl1Zv2tOymmZ/tBV72FFXxyX5apOBeWh2uSGtbEfbWil9EW0N9apTRruj/SdcKY3EKLA6dyuq6RCkBNE/Nb362/HcacVnM5j9xIMkW00lzhdxwXDqxT28/GXYVn0RjCSObo0uVbXkRYhqV3bB33yLC4ULhWAsI45TOFa2lCrcS2hx5jjLuOdml6oNmPyblcdMU1hUVNlepmms54Yk6EJKYX85tXz0l4qyYT6z4Osl2JxPvnsjpJLF+CUHZmJ0s+iOtGCTXAezo+2HzivMw9mahY/H3W3mhIaoHV166JpDlmlJQaO51PXZcSLQ5w0DZSZXTa/wfuJTwRxtIxbG59mrTSkrwGLAA/Kt1M7une9PPmrQQ8S8i1+O5dxvZGt1nlUxxEzzT8xZXT+GVMmBJAViyWqGH1vC70Fy02heX4D8k/gnk3QLwxj934damirLe5uAx7O2UpBjomeQFJ2Our3IPS+m2gs4m5YmUxBl2f8f67rQHSFsqUERSN6DbgX+Q5JUuJVy5CxR1Uqzxt0TChUTjjZCYU6JXWEoRDh5ShpHE0XUTCHYS1PA9isMljm29IJBT4M6HJJZA56/iOqyiUFd1vhJLQpNMRgSZFbNlpDEIx3uEBGdRsyMBM8c93zHS66TaSXYcPXLpg6KLfkSonwqjiq4iKwXJfQAd1j18/iYy47UqJM7+vJVDUDyqAyK1OxVQkeAkj4N0sjUoq32gNSyLn+dAxOK5b9E37YzJdHCDyhewcfklPBsBcbLUfiJ4ayJzz1UmPsI53Ixfkauik+iVbpTxygdvHNvDTaEwPvmigUPEkfWJgYqVycbSTGeh0G4rR8w4mOwSAbdeytEmvOHXoIHm3zRPE2Qv3sjlz5c+4N7b/1IKNxSd1uKEc2PV3FU1Ds5qbkQD1t+3CIudm2vnbYV/ourBuMM5csrAXmUe7X8XBHEJylf79pC3JYhJwP3LJEJCaOdz2c3piigwDOn0WtNKYzsTnIPFmjZrkY4Wm85t2iCVBNyZVeLPi/3YrPORklnLbM+Y37Uhtmv6RrdgdlTSoDE6x/jNHpyF4Zz5HvG1rP1NaFHacvdNxmpMHWLu99ybV3H8yUFMPJ59g9+XCcGMOng2IxcYCdzxOYpvS8nvWSVOocHu8pyArV7IkZGx7UmO+GA3psZlpOz2nZSCSwibC9DOmRjd97KBjhhZXlfcB/JNJPBgpj2ghXWOgYwOkBDZ1Z65HplQ7m2gID617uT317fTzfD0zRxbfklV1VLX0wKGTC5gR3+Jd4FZ7qYiFajPrzwSbUvXFn4RkwAWe6yLZDt3lHRKQnf4o2Lz7HXH63rcpeWBletBlNXJKJCYhxaO12hJqBXOiudOXdQTd62XLJctANdyCAhzHRr9uV6hpxupSZlR/HFjFoudSU79KQAoxoa05psU7QoZVegPCbzs//EMdHuu0uONn/MVjl7gz1VBVcqkuUpcDX/MAPxTpkKdN1HxMv1w4WtC+Wrj+eUzxbjkpSpf9lBMXT22PpSLKOZ34Xc1ww/1lBAvZcqttqOrw22WWKpfLePt5vgly5nT3sMqlwKHrxSn34d0uCv2+wSr2PRrT9ak38y1DhTvDcgK4zBqLqjtZGTwTBhCCvyCC8kaQnFWQ010mT2XOLjVbr3S2QcgIyOSsBtLY2CxDJ/xQ5bMxy+ByXlaXRGkbhTNyDBzYvbKGcByLQDvI/aIZ9+KIOMk1kid+lW0gZP90QOzNUpXgTo60SCjZ3b16L0QK4RDVRmk7VRksGWNoAy8q1uTwyWEVhpq4n/Co8uEg0fzYfehgsNcdB7sug3VVC4RQsVcy3ZI3C4yV32SkzBoXb6vTPftPp2FottXD/3sI/gXY/nJMh2sIHn5ShyqFfDJgIdDTfnL0xws81llsI6RSij6lkI2h2+Deyqx1pmyMzwcpZMyXmYnw8CtnLi2ea2QcF+U0uwsTSfVD8HJNMtlgVOf3rbTT4XhXeV7NxxO0BqudhFPkgLcGbp3Sf7bf8lrG7tGRhaZmQS3EpmZ0shIhn3kdqmwLl3cdAS0cdJ2zxHqwoXG9ishG6esO1+p0uJOuHRSJHdC7RC8ExYRwRthURG8ER5ZhAcvhEcG4eGSdNaflpz18FW9u7KcO3wNNsXsTJtOitsS4EYPEW/InmNnCCZ2P4uGFsz7yHa1o704TIwkFYfWFrJVPkJIcEvlSApr2UpsEIvYWilGkp5FYkXSNIo6YahgWz/8pAi1HxgyVjl4Eo7+Y47A1tw6RFQH5WrOfkuhhDLpUs+sRVV7+Z8/UrSCct5D1BhK9DkFI1ab6M5BT/o25IukZksRbiQkNbpNT7ceMV/6hW7SlY4t12aMPJgKKXuP5H+U2OpLudWkZIJDRBFpf9sSUUY1OBnSVfB0EVp+eN68CGHuVSDXKdG3o4sXz3fevvbxqWdMkm3q2iyBSN0uy26vzRbDXuXemoKZdiUqXdvb/u6sbMX2n8Rb1kvu6mA6zviFYyRM8+6O8lxE5lUTuSwiNBFDr2RMEYPp512nche9rH4Fk0rLOl8e3SyhOhzPlQ+Vk0RTh1rTNcJ606H+PMXVDMS8ONNF7aW28y8WKUbF/OZea9x7NVWHFfEAQPWqu+vGr3sD2/h1b2B3fp0b+Bdhe2NTD2PzuoCK1a1Lq0cck71WY+ECHSgIC4vC2CSum3KYmCnHQQnS/KJ0cCl6c5ggHJxnOky7Tl1r8kR5fJ8wG+jx5yVOr4+NHBbupI/72Fkg32Thx9UTLdkI+Y0ypCpYrM5Cp6bKAm0VbtyR4lEDNooidpHh/LZzbVDOuVGmOjRGhG9DwV54gaamDxmFeLazJ90fUDn327D12Y33m86/BbFYJNkXNKazVXYciiJDev6cZdchailo35DTG7qYk36a4D5l5+49GVEXfcoY8rZEaZQGltAJ6aMfirPYbiubsJ2g9tlQS4ztqgXm5c8RexMnmNqIEAtQIzpUSOzy/RKPbPK6AzI659hLi1XZVUrLRa/S2aMOUjMNyX5+5LV0QjNagW/fDyXa76wce0EzS6zg3cbdcnFCzyroPO3Xf+rS63DN/bh1jDBoqSW1dh/nePdmexOUgtk8Go7HX8Vr7qV51OK/pYFa4UhPc3ZikMPROsEKvm3NMc6x6AaXkkyXpZb4q+zsqU4JwyOpoaLUWGaxs2PTrT2GNDwdhD+eFuJpmmSVvt2WKGM7fUEZ2RJdI/5UbFLMJIJiaqZspLWZyCejPuNEQFpK2UezJmpZUBhQjmQUwhGkQuGUdHZsnmxfJymlx1vn8qcjJpAQnmEmNMN0OIGU8KxnL9XFTHSKF61AjQcT/VDQ0Ym/GCWirfKKpepPQSRPkF/wWHY8965URr9YI6OqomM3qDL2otOXftVeLztjuas1DHJ0QKt7OstMEY6SUawapyx3ty6jQpspOpy7lMg+zfzVrrL3P//1hDsscDO4XVuajFP6UTidOhtqaeTZcBfclHgGW5bpzKmzaSdKc+K8E12rRTZIScYraDfXk+5mmmciyaphWMsVRAZURJYMqGcpsmDeavgj+GRq/WAH8xSuYUIjHF6MEGVp+wS5aXOuzBcEGzK02GUj3PPFoOpKqObHEl9e82NhoDhJXDavqynjL/5V8dzL8lHRQvVGiOW+Ki5Ur0sYES/Ymqvzp6jZ7fh4Eo/n7qw4jEQIekj2lozT3fhtAvwwlX9eA9l7lsNnpcFeKt1OF7Weik3/99OMX+3CeZgp2CV0wOYBRsxnK81Ctdn+VBKAZjfXAqdgSMGsyx5NfAW2yJ1CUEnN1CzS2hbjXWqVZ0bXGiQ1SocQvuMiiiamKa1DUXSRoh0silODg3aOZ0NRGWTMc9LQWOWcSWt7KHvlSHqVrZ0HlbDrVzprYCiab9k6OCD97BC8DtkyTX1umTzUGOIO5UBWhzKNtX/4ReELiJh+bxvI9wpfs1/OajVHukJ2Z+I6YNcrdMkBS23/7haFpFMSv5K53Zn+H1161nl/6Rdq1Ulm5y3Z0RwJ3TU+JMP0cCNYExdD8+euNXaOc/mJwtB5smYtzn6Q8gAd4vppQPbzCazBJeIpljGhOZsveo7f+jz/MprkbeVBJqBNI+qTgHFsYTKlxeXOEfEmbPFL6kHNgu1hub9IN82WZQnGZOeLpqFJpJNPlx9+4qmEH3T25aRcpwV08MVT5mmTKj8dDwiTSSVgHlEbhsdJ0C0+3cumktt1uDKFDeVHx+OzvqnFRichnYcEmZFHju6TJLVV2EEt+0R2H76aiqHOofdMGQWPfHdK9n/z73Uq39DnhD0aqf/Nf3smhmyATB2HYS/rkmnM1CjYgjx4CrauTFPrbguHAr8DkFGJkZSwFjJgu3CkLLKQE+JACqsEHHuWs5AT4piYA8exNMKVPkMZeNgdqhzcJINFM6pXkpjOlOFdcnpRSVmiEBOBouzM1K/O7g0jyc1YW/Z2ocvCqSsn0VbUULDcVMnD7s8QNcPbqbfJgAN1+gYKD8hoGTzYneSn05wWIHlo3GlOc5GBbDeXOZIZ+f4ZOwuSn+FkRu+GkpVocG5duWIr/EOtvAXdnF1LSrrCw43DDbTkKc8Q4HQDk0djutuabtzCbfkpBU6V9lj5Sw++POWVcpenbN81z66YsdjJoSA9LXrE7nIHSoh2EMrl9mjj6rrvDsI/1Y9D0cU5yAYyDF3Kl4Q7MoRxSvnwNbSEo+Uk1v1QVe3H8maHlGyHO4sn94ejqwPGf4c655Jf6wif4eG24QIm0MFkS5ZubLOgSTZd12coGhVhSJUrQ1QkBoxObjEy1srUVYbcaZKadCsUm3JTBMKX/YUicImj/qoKwZ3djRK94waJwC2O2/aBoh7tTrzZGrwyz2GRmeQvlbWpE535MqY44XwZ+ijS0Ddi6a9Y71x/e30v+AoovR0Fzr7L+q2BR4WttixJJnFkriXNNPI4S/4ymO1r7j1RxdHa+b/D31ZVGdo7M6nh9rEOJUF6XPzs7pVwJEgI3QbcdYMfBUMdiDSwRJOxiRPKk8X0aTL7a7D2H+Zxo6w1/YpYdkdGvDfHKcnFZKkiqWpcHMqU/CsZU9YmN/lf1dXUR7vbSzd9rlTVQstMRfaZy3M6eLF8nmZtKz32xvPMMh5b3ZK7SHK1KZSSFLz2ui09nDNs9UdajvqbZHxfZeB6tZ13u+oNt0emNoyZWegn39JrauHzjhABn7qlGg3uPhlKoYv42JQNcpWIJDTAU0kKlx28abOfMdOeeBlBNe9Qyq9iut1/3+1rdz2ihpJ+H3Sdi9XO9esrV8JRewjzhlXc6j/u0/2J4SOmjH3fffpvNpUzfs7rP/nZc3/5fN4018nL2Vf3/Wb0k2M92sCxMkbmnwPJ5zm/VIactdllkSgy9CnD0kbFBCpJBmKnwJjZNp6XRXmNFYKYYtgBBMxLedyUcdh5nF5mrU2t9NRhGRkUXpKxwqTeaGij+I5fbAHlnLST5kmFyvFZqZKiDkBhqeMytGH3vOpN8Fc0eyIGOPv2GVd2p6NOc74cUVapaYgm8uojtFvLWrvjPq8g3enQn8MqV5Wvj3PcGVxZvskPdqnpzjRR9wIDtONBlk72PCDkHbpn4yROvr51Jc7AQGWpNtISbskvJi5yEoWMtLx2Iu4n8Ou8H1fDX1T1JAxzDiub3AUOTvJaGGVn38rAyd+BursxxDl0yJ19EntKye+C4dXY7KZjL8jkwu6lLGpvGcOLFNqVWTz317aGEWXgcKconzLvhx4V+Cg6FQvn6SHG00NcS93pEWkFGyyhPMpKdwkr0eQaFnKKFiv95VGnLEnVETv1q9H/BIhz0uzXE4fhP2jxpZCZU7h+l15FBZyZPe/noKVkkpfKQBgjXaGJLodbRiA6vYDZqVKTlJB8v6+LzvzlGjvhNC9mlI8MqOKI4eAqsAAF54LhZhRhUAY+9oPNeOALWEr+1G4BHLFLSBz8xaiyA9ULN7i8qF9G45bHJW4bOWys/Mo3PoVOPYq2smXfV2nQwDu2oEXeUsY5kJgXBYyiiHIQ/y3fJILi9IghIuo8A03niaIDknjLWWHgJA+9tXEVTiU1yAhu9oRC7CKCgaEQ45LEyuo5K12e0+xxKC3vN+Kum0sfZF231MA+cU1sxcLxuP3RdwwbV+ia6I6RC7BTiINEJeM/hOaJQyxvcdLWtM4L4cQto+ppGQUt4asTZGmKk4Pgzn84P3xa21iGMVwO18r8Y78UqfVcpJC4/LCE8Cyiyh5FG9mwEQ3iDvHQPJsx5w2SWefxk1kkE7fUBMj0iEdEBKWWi7jihKKktD8F0XErBj8yaaL3wM6lliUERh6Kei3bL3MuRJZdMPuXL5fBX1NNfySc3YcPLoAjpAgD5mK9O0aGrjd0GJnmJMoT5kY7XgI38RuhPOwaRjiCU5wgftkWNKZH9BOVKDL3/+4sJEZR2cDnMkruH1E8m6JZqWZbc/nBLS5D9d2vl7qiZRifTg2JEnprhYxjIi8H6G5SZSB0kBnyHtpFsc23obS6osFP2V4/ewnDe5o/CL0c4+g1dNC8IHh7XFJq9JzuD6s5JxWRKtPo0DHycNQqgvKMlMDM2X95K/9RNGAcJiRgkldDmsNIJJhEh5G5nBHEpkeMEBUbQU0noZ2GhXjfwaPwB+vX4DQMVNOBgybJ7S1JXQUpO1v8VkzII4713bxH298MwZzSJPJyRshJg6gIZXOw3LmiZvYq+CuaOxK3Om8tG1kEBw8BEhEx/nvUOxf/+P0y+HP6aSL6OUvHTbw97ntaU5ImvIh9PXU8xzntSCKXc4JmBVDs8nTAu65lRvCgKP8U2FdSkgh0KClzikmE1vBPtfyL2Sv8FBivelDiEoGvgVHfPL7YHS27UGiKCkI3OQSF5d8LMLQWG5wb59euhb+pBf2e6eEnFQ0fUgSPSv0q3Sc9w7PpmVERPWVkSIgiI93DRwhGT5RAUUIo5cuZk29C/N/pMn0xADm/uUmUAjyU46MFGI2fRZePerS3PbPFTd/zX/sewwgK/rxMiZSCK1Q2fqQ7qaJPkgE/JeUPv7tDZZYWokQGUGweOsqJ9JbK1VGoYNztiJUMZdwhsu9utFUZkn9SgdcT5Wq9XIEfYyEou4K4GSRnVOBA0LlYOPHrnBQCscJzBVa4VQjOcHwhU2i3kKlWb1h2qpu+2jjQeEWOOI6UQqMIr9ZRECsKcDvopaRpIBCw1a4aMYVAcSa+iae9odyx7rMX7u8Je/VKh419ivEK63D5kB1szzhEWqL4lBQKXvT47Nt8yNFa1nyAOSk5aRE5F5xduKo0MXwQ5p5Xg3Vuh0Y/EDjKFAL/qj8wouhh5WpLwugGGrSn0EDIVYrHWElRVdSCL+IH+D6e8aQKKKG5+OjZj7Tv6V2rYM6iHBEZCLwSHC80phAIjt6r0dnd4pqYNXu5EFC6EBsXXlgwNGdrxEt0zMc3LbpIAV65+FQPLkX4kqF4u6+5e+BiQ1Gzv2XV3EwVZ5cPOd66QS0S5ZAhxCMnrMpCVUhvZ3h8xzCKpmzwvsQkQcd+iHmHs3AUHUlsbc/ya3larcVtStWe8ygL87dnYWMaiZir4rknMf9sY4cTlnvSGuKmjVOU4pUzUXvT0+Fc0caJhUFtclaOPEGzowau15gLNOXlmzpgpL9O2zz7YBO33JXb+UZv0/1cVH2ait+H6yswZ1y5Zw5dxwD9een6HX/UKBdy/9/r5vSqRv/F77eq6/4/Lih9SmeUwg2dX34TO3CEzIeeU5N5wkjjysNLIu7BqJJkxMm0PEozD4biC2DOYXm3LuSOpM44UZ96YHbySyNz7bRXnNyxqqeWHpSbvNeobLAnxsrRUJcuPuY7shtQtyinGgaYI+q+RvF1cV18fT64WzTUUTS+M9N7YGg9CHdp76Lzl/wOf08L7oBE3WiFDylN1J1u1V0sHgUWPS92n188tF9zlODe150/TW9WcXtTtt6Thep1eaVKmnho/Y4X/+4U4BewCo6GUlPuAK6bClZGPdOzxE2/1HRrnFc7P8oso1ijuEh5adq93DZlysxiwh3+/W0rZ7FYbrgrN+G9NDWaQFGzDGxbpcRTfNcar5PD7fyvE9Coh1IqJ3ms9kHr2LWK6BaBANeo4yncyIifQxzPWfYWzlwh2/fF6tzHOeA9eJgLnTo1OKeMTJnQF9To0j0Jq0WSqANdA74PedwrhEHYLP+MQpV8RDDsQCYPsygZ5cXysknNNAYx1Q3pwV2VKTj6DkYNP5QMcMZOZ+QAQnOHMJPqtenw36tqSbO6lP7zziQK12iEiR2oxE1hFNZ+D7o8TwLqriE+vm+xDy1ufeUZ+TO3RLXdP895vTetH+lVa+Ga6xEmdKLCBQmbRNBOJkq5swsYCI8f64KrdPUntVkYjGLAE66g0xgTOjuI7dgURAcG5TUMRoyIZLq//gzEAkhjzBdIrArYgOwEyfdw1pyZMyTeqBpjOPRGvZBMuaujD+KfBi/rIhuEFIltopL4539qk9RlLs13S7KtdLQl14PAZSTWvywmRDiNsn9GRsxMA0cQHGBJSyD/HvDPAV5tC08f8lQTankzyuxKGVyxCTvJqwZATuZEk34zcdEj5Q6TZoO3ReqG1kgmsbKZkL9hudpvSw6hVDSmcEQ/vUmpGEAjOlOEBNrikRQp+bpRpqUpOiyHTy1CAe4g9ccF2j+QuctDZuPKrM+VlVAIHLTaiWvKcrMSpfxhCYCu8awavfhDtRlgJbsgL2lXW4SpiAZ3O041xBg9VBttUw9EI5Hq2sGEohaGgrJpQD/GhMLbULW0oOBn04pIexnNOF2wCvqBJhQehoVUzelQ+I2hXY1m1BeKqPrTAnT/PXLvD3c+gu8Pa6HpR1tqWErggWzDIhSwGtRPMtrf+mUzQYJpfE9BRG/791onv2K1bUriXOlSUnOg11pHyqQ4sHcOx7udckybZoxPEeoS+5jghF/fNyn6jx+tPiPRBDcTo0wnQsTW/zTSCk5EiiniOBG11RN/Oqkw8IfKJk9WziH7T37maEnm/PkH4z3XRqHp829DWdC5YHtw30/afzFeHww/adbXuPWSPzf84n+cj/84v3ovrJWL9Ib82lMMAeQBAMCoIsFIqFQkXQVSpQap04506Ub69CH9DUDGGY9MNQ254SZy223krnvISy+R194g3/EB/bQNGIMkCAE0KZJFdNHl75YGGGHnP+LSINmLamuAhAwxRp0+gADq5okMoL3yDfxFTMpP//C48zvf3QYvkdn1j44JBoL5t1IIkjRB3kuXYBXdYIwaxkM3t5vOdVjq2OuUGQFWS7IJh3USoHIXXsADY8iOoUHUVucYGkyqd4HOwEe3kpoYFZPqjbO1DpP7EYgZLBXRMEKlEJwr0+5hOtE6CfoHdYZQO2O+BhWnytUZBR3nMENh2Y8lT7DnieADLHztCxHV4QBg1JnCtupH4c+ijsIjL9FkIPmXMhHIbLdRP0DgHrwxFsw7s4FunxtHV9B1ifPMZQkZNws/U8nwxCzpfBmCtVIFr5pU51BXRCF30azQFBLm+Oj8yQ2DidIGvgEZN2WiSTNrrVUdSp9GjhHLdOBdwXSfRNaouw5b/cXy93QxlAardxWaKZY0Sa/3GYu+hKJaclPjSAyw5+eMPNyW8ACMYSk9L3W0nIK2MtOSyy7GG3qVsWlKq5NojUUbwgRHw3f/DTtBsXaiWLPLmiGMavJX3nb6j957j2tMVZQL21N4Ss9MW0PayA/A+/M4twbJOkq+sg4DAmMsw8s2O2g0754PeSkPQ8K/cYPwceSm61f47cPSNhProaVmXAGPNMdWDxE3is/hZaenln/3Sr8mG6RdYUppLgY3H22Wv7mU1YaKtmNFdICI1D3DR9DIJTDdXrpHQI/qYCmMbsfYIUFgEj3BEhV33utVLMkonExM+LY3VQ550lb3T8HqVBwv6Ahb7E66tApbNUmYagwM+QnTLkVKUsKIXUa71MwR9SB+HKIlt2LT3nayCWxPT22TZCcWXk2kmo2TlJjWaGg6204vfbUMVddm17aSRuez0/uLbXOTpBoLTQbqt8Dcrt/rC3kYfMnhokQM/YaxZ5YmnGy4lNpyKGk5oQVt3UsYOva8I53V2vqZsGwfxdIu3l9q6GHVOWxBtDIxW6vyPm7bPIM1fwNbVrsB/SPI6ULkmGq8OJoOt7oCpMUsnCOTxS+sW0JSUQidFHbZ52lNLqaPA1+OwR9Htd1933nO0xbKGtI3+/Z9CFjNl8twteYN9OX8h09GKFys1J+a43/0+9J5dFv5VY/SP9LcMHXvTOdMuQ1yys0NW8rbvW94yHV2s0qKvqnHYAa4yP8bixz6LNLScdMpX7b69mmYZ2bGL26kV7eGxKP6HQ2Is1IYY7iLIcvb8fCRZNsP1UR+a5d5e5bh8+6YLI7GtRFpsnEHWPRyRrcupkt/VzcvvcUKejs3TJ0msqK91n7jzhy6LqChdqkcqEkZxWxHm7T+HNN8Uhz3bRojz8FQMNuiEgoPGadwTsQtBhaD7sYZIeONjoLILV0wnFNhuyG0W6pOf/zD06nPSMOjD9uHShw9wQ9Za0sxfqKJTRVP+9k6JnLTmx8ub0Wxvr1/U8gsu9KphUQSdfrqtI5NI/t5mfvw+nr2sJ1j9sfhK0GrA6yJ2UB7ttKlbV5GNgHl0DSHB5tONq3ZTRA2noU2pd3KvmsjJmYDeIKj++rmEebmWb3E0bB+iT3UrYsEumlMk0/aOVKVB3zzWCgIPZJQgocQndfdSo3dkxhR9tao7qMvK91OgyF5DQ6Ti+3DfM5jSNwctiSMp3G6KS3sZsuOGq8bF9/On4BN4cD3TVLJMx+fBw/D7IweEIesvAIdV6yjx98sRtP5Lao7fk3LOdQDXbt2o5JvzX8sr6dJ8tSu4Tw/Lz4CWZwlOdCFvKvIdBmG5Kk59UnRVNFb4ctTCnR/GljtM1qXLJfuoSXlcK4DlPxgow/QtdiOW9IOCWwB28pw1mO3Ig0vObcatg98z0l87gb6rF8NhQhmic50nd8pyFYnMh/ak7N2Zjnjp9lUOxUAVx+Nvr/fKjIajYt8YTP8cZhNj2j5SLfc0iKuZu/yjikskdG1WnrKH1YhqdKZD6QuD6mQKPXI9dcxiIWz9tyk1hwDhHvEfqyWz6HbsZhrMlO/cpaLdyNy5e+5NI/nOBMiNqgJUG26f4w+K5PC5xceiCQNY2nStwE0xAmcZzV7oH5LqPmgqPzdVnO2Ko/za8kXZl4wCzfBcSXZxLdBK9GmukcXyQGswPG6j9sIxgK7zMTAr8ltAD3G3iSRWC3hQQiizPqUkHSGVINebV5q4H0GPRhry2RRdITmnVRJjsmYgqlzE5Rnu7OmG2GidVsI8K8uoRpUx3mcjQbbABtJuZUUk6c+hxYbwB+bDu4KyE1gRYZTZnYkzLGycFaupnAVkz1I2trQ68undVu9Vfb+7ChcHl7DnA3f5sLG7BGXBtdtB4BOFBYtnO7Mg1kIK1+sBqzvCssWN3I2JqtrB2trWvliA+ilYvCyd1UOMvPVxBVSar61LKZR+65wYDp4CWbqZ7T1vrXBcSM7vbMzJM7Z6n1MpxAWN5xDmbpY2g3LEKQglZVnPWvUV4tZvcJ9wmIukR9zcOYKCwPJHZNoVsvoknezQL6FlfCtBbdh5NThDWImE3klkCIYIQhFIRRGGMN+SuAkZsr5zTAz55JFwhK9gpOV46xh06pm9Yj3KghGCEJRCIURBkqklRI4rCyXcoksYKrqbADw68wZtQE3GhqBMj3ThLnELHCm6S4dM5CCVFZeJ2q4dG/xutopJIZ87GJnHx0/4eeOa/+qM0x2MlFQBtVRA9GoiVqojTqIMfTyZYbBjGAHQWNuUqmpwvPvZVmZlu2Yg6VYzhpzlgFSkNrzhOpOQjcgnHTM8lg+eAbP8mulwHDgqjjfoPWWvVv4nn/pRyxRVsJmhvtrWP+TT5Ycear06DNgzIQpM+YsWLJmw54DR06cuXDlxp0HT15iJUiUJFmKVGnSZcqRJ1+5SlWq1ahVp16DRk1atGrToUefQQYbYpjhRppkvmWWW2GlVVZbb4ONttptn4NOOuW0M84574KLLrnsilseee2ND3ZuQz84RhdpB3Tq1q7PQF3kiX5GmbyxqUMebfqJHmOOucaab4HxFltsomXWmmS9TWbZYqd59jhoCakTVjntqg2uu223u498wH35oEfyIU/kw17JUh8P9iKMBDgaJVJ1MgZPmbNIjUwBOEVUaJ3HExkO72OZNkSsR0yDHmbyaIqYyLOqUaVADJXNmNIhf3kJdo4FOg+g7ob0MTLMjYKsCSLzTN9WfbIUqRDiHl9QjhFjcvotc6YqTgDwTIaz5W2xkCl6tgEeArhExZN5diACw5KAgJLQVVdnjly4SGY/HIC1aQn2eCW+/KoCgDIlBgRT2rIrVzMQj2HzQhy6k0hWgnkBIgA+ACAUNhQu6w9XJwhEpeecsnMXAM8dijLhFybdZmroJtPEbUVf4M7K5OvO9dmk6BVpESF5YszUnESRgQ4ODSRynhjn4FXLIUJi+IKy9OiQ1X9tAlOWPQOAOVchrDishk9NNfySdjzYsP2yPMAIYQT/OgkLd7paMGPJ0jDj4QAkom5Aqc8RVRUAVChRJ6Jf21BinYLpiVfD8DWbC8BdKG+B7LnxBR1X2gt6psZrIgBEJVSpKbjv/p8uy4/2rw8Rs05GHhVZilRp0mWgkSZ6YKaFvqiz0c4o4iDh7lddG+7tHq1vwtK/uHQuVv/vx/fCsb200jps/DwrticC6Cw6975HbY0fuApJ+tAQGiPLbmCBQGcN+wK5sz6o0MgwCDVOgCdT41is3ms4ZlEgEudTO9mn/EGcG3RcvO3NfyFf8od8l1Yy/GKKoeT8lyFg/J+q02A6Tf/BmokLzi1j9zgzD81rK22YDs68Oe7NVwMcLoMYmsN3dMy2MTpH16lBzg8rP1myXWIS3ETkr+7VkKjSRKK3qAtag3lvkVmjc9kvDEDCLcUklZNMc0lIEVIP/CcDw5kLbJsYbwnSzQh85dmoj/X+PwOKMk5jmLAsQR5eM567OjYEU47yhdVNltUZZ6zGjeKicZkN8m2XupM+hNi3a/0oo8mqrSA9mgAZVMfllFD1VFeEKkeFjxNgcpFJsG5z60waGNCiLjaxIa/OAUX9OqawHZ/lFN12x1333PfAQ4889sRzLzzzFFsOUh79jpdeffN56533PlizbssfmzaA1t1MHDXZFFNNM90MMy22xFKbHXKY1BFHHXPcCWejRMqppJpa6mmkmVba6aSbHg5tnwA8oAjkr6yuAG1PwM2uwfqf3MNOsO3RPmaDHgXGt0uYR/Z20Z3bOnbCXo56IwTLfnsq81PjCx0OZjYp96HQn0z7zrywm0IXzv27YAsLhSa3VY1oHJK+aaMZOFfV8CFFOFxjbCm0oQzM2jO4m5uQH4xFWqRCoiJoPY/BPGT3HPcPxgBzMNl2JcEo5ERbFRYAk2fvMJnczpDJEYdowjY4tkiMDIBM4wijzadbMhzILSonwrdWbEkWDirG+5QI1M8g95W0TF/1REFbGrmwtU9Tk43dR7CkznyEoH5nVZC/Bzuk4cWVb9JM/PFXhopiVeEhm39MoDMvHtGQDRHZyQyVJhjBCRb+W0U5ufBqUA7SbUUa2c+5ojdHzIHIl0cEioTYYP4mR9dyL8/5QZhSIhRUSeN2KD8VTDBpWNm4Nq5J+UoN6ihPPKcRsyEmJb+xS8UqdMRiizCzXiY766pBbD7Gsyl410STnEKJC7mMKztvkw4gJ8pJc5pEAQUpqaFvuTDpQUHzK1//vwsGTVFV/FXcCIhwa3FoKw21C1KueHWcJ/hu38gt4rsiamrygoKK4LdXVbD4vJvfXoYzuhoC18XNM9GJ3bwbdt6ZTECCEQCcm+aJnfRF/ygrooItNFdZMz5EPYJDlzS8QkLkmmvS/E/AkiLqH0LXn3edq6vNjdYBa5CmIGdxyYLzFaEYSkP/2lfF5+8Que8J0xvXfg8jEnOQcMV7/MGGZ6ikQTBhTurRm0eF75rlQ1jypU+wtPQZNvZimpFoDAMadkv4lZYwmVD8zCMqdvIFUZHb+nNcWSr8QnCqBRYTKF+ndCmZ+kiIVKFH4ilHWI04ilsWWjQkYBfZKsH2WJs0YqLigoxgPacTNcZYsrHHXvKhqjeqU4d6Na5FfdIvtemELghVvjDd01P5KyRYCCJhyEC2vjfOKET5f3gVwwIQVfQwhw4DX8KIJwOEU1yBA8YDeFTRgoBhZiH5bogb2KgOdWtY01rWJ/0AIkvVqClsLQdQTTNkW7uZadgss73Xx3zBWS427qcm3GC++z3pZQv9p4QyYKmWXpkXvRjlW2EVXxmMMw/JV/6Yl+4OW95QRwe92TfsRT7xyzygAChbx6a2t4e9HeJYp3m/T/iSc1zqe37uCjf5nQc97VV/9b8Sy6znAij5YNzjKaeAMSLNmgFjTEIWWERsk03k7HKQvDPOUA8jRWggh5erShR2i8xrgQx7WIY9K/OalH7HJ63ERiUi/muXogDbHOgoJ3u3j/icUeP6jxDgoiBN9Ss0MXChhOFlpmrUZljdGjVL8/qgnzBpOWkqNCCzscXNg60d7GOw2JWlaJULZFEM7vhTCBNvgG+duZ9JlhHyx0IAtKoteRI2XYbsYc1vDB2k1MEJu2kWF4qL5LFYcoyJYLNmGPsL5NNjjDUltsnmEAdFUsHsc4aUNLYUlnMmm+HoZ5iT5y0xmayG1q9bN511jqQvRlATEaJIlOVy1Qioecm1CsdVCjJ5I9meWyg45QxFcYoRTVObV7COcX5PXUbzMleOdbVrnO92EC51WLJtnUK4fbKZJKpnisWWSrV5dM1wyAmZNGJh18gokZ4yss8kNwfFc4b1hg2FjYfNhC3na/hGvo3v5gf4Ud7j5/hlfoPf5Y/4c/lGfpTf5G+Z8yomIydDLVpBZVtuxSy4WMWuvXWsLlRWFRdeT4uohuJXf03WcgnrTwspYKu2Xps3vRnt22Ed3xmN9Km+0pzG+kHzuqpbWtDDPdtkf1dEy6kHNN7f8oxI8s8sqbzf9vh17/jiJ8b4tXk5BTnlrbNNt/322N47ZMfutL1/n9iXds4u3ff2812xm/a7Pbin9+r+uv8dsfz6o34MjuVxOluO/4k4iWfnOXTOnGsn/9w8j86rU3PaTvcZPfPnw/l5mYKcAvXSLnRtr9tlXviyLvvuvcfuhZt1iy9+n17iNlz+7b+Td/kK758nVASf6tN75o/+GM/3hb34l/GQd+pdeZyHvQeP96peyxO84Tf7yPf9l3KDf6RAImmUbulz6VkkMZlC/YJJU6TXo4oOENY4wcAbmCgSyWA/xzjHNTiUgsPlFVU0waeXUWZZRcgvM4AiNappLYqMvkzM1khmZOctiJK8mJasKak5EfxkcBl0gNFtMUNmkYvtjvxs05YPRwd2k5VrwtO1cPZIlHIZL5d1BHZTzItwXkThqMWtiXoCX8ueKIREFcEHkYaqU0eHNLq4W08hquq+h0UaaZGu65H0l7ol7YcMkZKSNtILDsxP/Odiyya+HxtWdcUYQuE8Pf9VF/Y9QySBsC4pSZIkAABAw/Ln0Kr6vDilp3IxhbIVjYJV5ShkU+c7Ctm6cSRJSZIAADAzs2bLwoZeXXOnPj0VCytVh6rY9wyRBBqWbL/u3FxjqduKfZWLKTRbvdBcLpfLxRhjjCmllFIIIYSQZVmWla29HlMXRyGbOt9RyNpUcBSy9eIkSQAAmJlZNnx+BUdhAM455xxJkpIkAQBgZmZZd7BVdBQG6JxzzpEkKUkSAABmZpYN51dwFAbgnHPOkSQpSRIAAGZmlnWPUxUdhQE655xzJElKkgQAgJmZZe3WhZ5wFAbgnHPOkSQpSRIAAGZm1lHvc+346fRgRACCM49nAbPNHPbH8+rZIXPKfMTvgwgG3qZ9NuVSfCoOMjquJjp4rYd3r3dvPmf4Y+vSiBHxIpPCLarLMskRPp+Wda9vf1eWI2/9rfU/vqkbSYwsjHyMJ0Pt/z+AESc+FlqflDc1I+2c924cvfngkd+9/z2boo7D9WldgIf9rqULqOKfE4yw0ixdfjlnhTHGOmOv9RbYYI5Ntthlj91GmYTIkCVPgSo16jTuJD2UMGTM+h3/st19pME9pL/yMs584512yh9WgoUKFyFWnHgJ0qTLkCVbrlJlylWoUg2Lzfa/tJtgrokOhjBSt16z9Zjnmr/euWiHk875570Dbrjpt2RXbfXfdZfs9APftkt3qRY5PRURv03+SJkKbTp0acaA0Y2q+aZM7GP2OU8dKvnz4SuQnwBBwkSJFiPybtVhos52VqhIcb/Ks1/BD7M12oQYilkpuUPlWGvd12wNAvDgePGZcOHN79enGADwcN/vsuk8sn3or6f6dKaRrH3fLJ1X7TQubGf9QBe66lvNt9XOCipqPSeYpC3mAtNe0bzE7Stbpmh8YftrfN52XFFZQYdz3JLOmjDYtlm0plewXBrDQ2v4V+PWdNmfMM1QEKEtJwwDPwvlOzpL6LRmM5comCouEGzGF5gHCOc6gqeWObcxmre0SiqNx4rGE8dYbvjYy5Q1bU/N3f68otKWQIdDMadTpuzajkVPyRy6p3mNURTsxUirpxZKpqt0gJu0ztBy0KhDbaEHSuQwfRW1KbXY+reGThWT8cuR4lHuPnl3aYpnnMKxkVupyH6qdpMdP2E1Uw7S7szGS6FTBP9ZIh3GXQ5Tvk4MYTMF35m8QLxLKYsr1fKxXpAzpQ6rQwvscgb3Jp3R4M2GzXYf0tQ4f3XR3TIA+48PdczJ9TuAe6tzABB7rKZ/woRL+Rg8qFIfFdYbnKNIcrLyOyYlAzt79KKvGQL1CtvWTuaH02oG8nNazTSTcA0uw/k4AhfhvOEO9R3D830fuB/sxiALZ6L500z8amVqj5Tdl83rswZmBLvm2tGZzWasV1q2rNqdb0cJyJrrwdlyzF9g6j2v5rKqrrzrKdvmqtQ2dvWfo6pTqUtsTel5Iu/ZJoIYl+UYq2XklGsI3/W8/jVKBDMHj/POtxKKWzWiWfBwEd22/eDkZUfjjLrjG3yz9M2quYJHbvgSs8XD37vlidWLGrUxVAUkoR2AjBYcGmg/NrA+kThIeiKjqP8TOQXGDub9TxTw8OqJQnYxeqJCjIrrqsitLnJLZ1hgyuFua1IxFLo3q0y2PRAnRggFE8aWr0l5nX8CzRYdzD13FmSQ2QW/jkzgJUXuSZjYzDaamMhaYg7t7SqU2HIv1lQG39Di5fuQrOhyWZ03hwabMaiZqL+nN4vvQ1AyejF2g9hi5FqhiD9m6NNrhWGbid9AvDtSRt3LgmCfnZFmYqgzvRChMFTJ2cbYNGILLMxCmjmNBrP/3UGeTKSGKVPSTMyXSDnsi7275mSxqf9BUyRlrGW1Kic0CEtMhQnLjpj0YY+yOxXJ1mi4zQfmVK/4hb5peOSP/srIYQAA) format("woff2");font-weight:800;font-display:block}
:root{--ground:#1C1D20;--bar:#18191C;--card:#222428;--raise:#26282C;--edge:#2E3035;--edge2:#3A3D43;
--fg:#E9EAEC;--muted:#9C9DA0;--teal:#22B3A5;--teal-ink:#0C2E2A;--teal-card:#1F2A29;--amber:#F0A73C;--grey:#6A6E76;--coral:#EC6A5E;--coral-card:#2C2122;
color-scheme:dark;font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;flex-direction:column;color:var(--fg);background:var(--ground)}
.h,h1,h2,h3{font-family:"M3D",system-ui,sans-serif;font-weight:800;letter-spacing:-.015em}
button{display:inline-flex;align-items:center;justify-content:center;gap:6px;font:inherit;color:var(--fg);background:transparent;border:1px solid var(--edge2);border-radius:8px;height:34px;padding:0 13px;font-weight:600;cursor:pointer;white-space:nowrap}
button:hover{border-color:#5a5e66}button:disabled{opacity:.4;cursor:default}
button.go{background:var(--teal);border-color:var(--teal);color:var(--teal-ink);height:42px;padding:0 22px;font-size:15px}
button.go:hover{background:#2bc4b5}
button:focus-visible,input:focus-visible,select:focus-visible,.zone:focus-visible{outline:2px solid var(--teal);outline-offset:2px}
input[type=text]{flex:1;min-width:0;height:36px;background:rgba(0,0,0,.18);color:var(--fg);border:1px solid var(--edge2);border-radius:8px;padding:0 11px;font:inherit}
select{background:#1f2023;color:var(--fg);border:1px solid var(--edge2);border-radius:8px;height:36px;padding:0 8px;font:inherit;min-width:0}
.muted{color:var(--muted)}.small{font-size:12.5px}.hidden{display:none!important}
.row{display:flex;align-items:center;gap:8px}
/* top bar */
.bar{display:flex;align-items:center;gap:10px;height:46px;padding:0 18px;background:var(--bar);border-bottom:1px solid var(--edge)}
.bar b{font-size:14.5px;white-space:nowrap}.bar .muted{font-size:13.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bar .r{margin-left:auto;display:flex;align-items:center;gap:10px;flex:none}
.bar .r .muted{font-size:12.5px}
@media (max-width:1100px){.bar .r>.muted:first-child{display:none}}.bar button,.bar select{height:30px;font-size:12.5px}
/* head */
.head{display:flex;align-items:center;gap:18px;padding:20px 26px 18px;border-bottom:1px solid var(--edge)}
.head h1{margin:0;font-size:28px;line-height:1.12;word-break:break-word}
.head p{margin:4px 0 0;color:var(--muted);font-size:14.5px}.head p b{color:var(--fg);font-weight:600}
.thumb{width:62px;height:62px;border-radius:10px;background:var(--card);border:1px solid var(--edge);flex:none;display:grid;place-items:center;overflow:hidden}
.thumb img{width:100%;height:100%;object-fit:contain}
.legend{margin-left:auto;display:grid;grid-template-columns:repeat(4,auto);gap:4px 16px;flex:none}
.legend span{display:inline-flex;align-items:center;gap:6px;font-size:13.5px;white-space:nowrap}
.legend em{font-style:normal;color:var(--muted);font-weight:600;font-size:12px}
#status:empty{display:none}#status{padding:12px 26px 0}
.msg{display:flex;gap:10px;align-items:flex-start;border-radius:10px;padding:10px 14px;font-size:13.5px;background:var(--card);border:1px solid var(--edge)}
.msg>i{margin-top:5px}.msg.err{background:var(--coral-card);border-color:rgba(236,106,94,.5)}.msg.info{background:var(--teal-card);border-color:rgba(34,179,165,.45)}
.msg .grow{flex:1;min-width:0}
.bar2{height:5px;border-radius:3px;background:#2E3035;overflow:hidden;margin-top:7px}.bar2 i{display:block;height:100%;width:35%;background:var(--teal);border-radius:3px;animation:mv 1.1s infinite ease-in-out}
@keyframes mv{0%{margin-left:-35%}100%{margin-left:100%}}
/* body */
main{flex:1;display:grid;grid-template-columns:minmax(300px,420px) minmax(0,1fr)}
.col{padding:20px 26px;display:flex;flex-direction:column;gap:16px;min-width:0}
.col+.col{border-left:1px solid var(--edge)}
.sec{display:flex;align-items:flex-end;gap:10px}.sec h2{margin:0;font-size:19px;line-height:1.2}
.sec p{margin:2px 0 0;color:var(--muted);font-size:13.5px}.sec>button{margin-left:auto}
@media (max-width:860px){main{grid-template-columns:1fr}.col+.col{border-left:0;border-top:1px solid var(--edge)}.legend{display:none}}
/* round = filament, square = number / state */
.dot{display:inline-block;width:12px;height:12px;border-radius:50%;flex:none;box-shadow:inset 0 0 0 1px rgba(255,255,255,.2)}
.dot.dk{box-shadow:inset 0 0 0 1.5px #8D9096}
.num{display:inline-grid;place-items:center;min-width:24px;height:24px;padding:0 5px;border-radius:5px;background:#E9EAEC;color:#16171A;font-weight:700;font-size:13px;flex:none}
.num.gr{background:#3A3D43;color:var(--fg)}.num.teal{background:var(--teal);color:var(--teal-ink)}
.mk{display:inline-block;width:10px;height:10px;border-radius:2px;background:var(--amber);flex:none}
.mk.grey{background:var(--grey)}.mk.teal{background:var(--teal)}.mk.coral{background:var(--coral)}
/* the U1 */
.zone{flex:1;min-height:300px;border:2px dashed var(--edge2);border-radius:14px;display:flex;flex-direction:column;align-items:center;justify-content:center;padding:12px 16px 16px;text-align:center;cursor:pointer}
.zone:hover{border-color:rgba(34,179,165,.7);background:rgba(34,179,165,.04)}
.zone .u1{width:230px;max-width:100%}
.say{font-family:"M3D",system-ui;font-weight:800;font-size:24px;letter-spacing:-.015em;line-height:1.15;margin-top:2px}
.say2{color:var(--muted);font-size:13.5px;margin-top:3px}
#zbar{width:220px}
.mini{display:flex;align-items:center;gap:14px}.mini .u1{width:104px;flex:none}.mini .say{font-size:21px}
/* lists */
.list{display:flex;flex-direction:column}
.li{display:grid;grid-template-columns:auto minmax(0,1fr) auto auto;gap:12px;align-items:center;padding:10px 0;border-top:1px solid var(--edge)}
.li:first-child{border-top:0}
.li .nm{font-weight:650;font-size:14.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.li .mt{color:var(--muted);font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.li .st{display:flex;align-items:center;gap:6px;font-size:12.5px;color:var(--muted);white-space:nowrap}
.li .st b{color:var(--fg);font-weight:600}.li.off .nm{color:#8E9196}
/* heads, same cards as multiACE Bridge */
.rig{background:var(--card);border:1px solid var(--edge);border-radius:12px;padding:14px 14px 12px}
.rg{display:grid;grid-template-columns:repeat(4,minmax(0,1fr)) minmax(0,.85fr);gap:10px}
.sp{display:flex;flex-direction:column;align-items:center;text-align:center;min-width:0}
.sp .n1{font-weight:650;font-size:12.5px;line-height:1.25;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%}
.sp .n2{color:var(--muted);font-size:11.5px}
.spool{display:block;width:38px;height:38px;margin-top:6px;flex:none}
.wire{width:4px;height:12px;margin:0 auto;border-radius:1px}
.tc{background:var(--raise);border:1px solid var(--edge2);border-radius:9px;padding:8px 10px}
.tc .t{font-family:"M3D",system-ui;font-weight:800;font-size:20px;line-height:1.1}
.tc .z{color:var(--muted);font-size:12.5px}.tc .f{display:flex;align-items:center;gap:6px;font-size:12.5px;margin-top:4px;white-space:nowrap;overflow:hidden}
.tc.ex{background:transparent;border-style:dashed;display:grid;place-items:center;text-align:center;color:var(--muted);font-size:12.5px;height:calc(100% - 12px)}
.kv{display:flex;flex-wrap:wrap;gap:4px 18px;margin-top:10px;font-size:13px;color:var(--muted)}.kv b{color:var(--fg);font-weight:600}
.bus{display:grid;gap:10px}.bus .tc .t{font-size:18px}
/* reglages modifies dans la fenetre (0.11.0) */
#dlgRig.edok [data-ek]{cursor:pointer;transition:border-color .15s,background .15s}
#dlgRig.edok .tc[data-ek]:hover,#dlgRig.edok .tc[data-ek]:focus-visible{border-color:var(--teal)}
#dlgRig.edok .sp[data-ek]:hover .n1,#dlgRig.edok .kv [data-ek]:hover{color:var(--teal)}#dlgRig.edok .kv [data-ek]:hover b{color:var(--teal)}
.edf{background:var(--card);border:1px solid var(--edge);border-radius:12px;padding:12px 14px}
.eg{display:grid;grid-template-columns:34px 22px minmax(0,1fr);gap:7px 10px;align-items:center}.eg.n{grid-template-columns:34px 22px minmax(0,1fr) minmax(0,140px)}
.eg .eh{color:var(--muted);font-size:12.5px}.eg .el{font-family:"M3D",system-ui;font-weight:800;font-size:17px;line-height:1}
.edf select{width:100%;height:34px}
.ex2{display:grid;grid-template-columns:auto minmax(0,1fr);gap:8px 12px;align-items:center;margin-top:12px;padding-top:12px;border-top:1px solid var(--edge)}
.ex2 label{color:var(--muted);font-size:13px;white-space:nowrap}
.eft{display:flex;align-items:center;gap:8px;margin-top:12px}.eft .grow{flex:1;min-width:0}.eft button.go{height:36px;padding:0 18px;font-size:14px}
.prn{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-top:10px}#prnAn{flex:none;max-width:45%}.sec .prn{margin:0;justify-content:flex-end}
.prn span{color:var(--muted);font-size:12.5px;margin-right:2px}
.prn button{height:28px;padding:0 12px;font-size:12.5px;border-radius:999px}
.prn button.on{background:var(--teal-card);border-color:var(--teal);cursor:default}
.choice .grow{flex:1;min-width:0}.choice .fp{height:26px;padding:0 10px;font-size:12px;flex:none;color:var(--muted)}
.badge{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--muted);margin-left:8px}
/* analysis */
.plates{display:grid;grid-template-columns:repeat(auto-fill,minmax(112px,1fr));gap:8px}
.plate{background:var(--card);border:1px solid var(--edge);border-radius:9px;padding:6px 6px 7px}
.plate .pv{height:66px;border-radius:6px;background:var(--bar);display:flex;align-items:center;justify-content:center;gap:4px;flex-wrap:wrap;overflow:hidden}
.plate .pv img{width:100%;height:100%;object-fit:contain}
.plate .pl{display:flex;align-items:center;gap:6px;margin-top:6px;font-size:12.5px;min-width:0}
.plate .pl span{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.plate .ds{display:flex;gap:3px;margin-left:auto;flex:none}
/* apercu des couleurs (0.9.0) : vignettes plus grandes, repeintes avec tes couleurs ; en grand au clic */
.plates.pv1{grid-template-columns:1fr}.plates.pv1 .pv{height:220px}
.plates.pv2{grid-template-columns:repeat(2,minmax(0,1fr))}.plates.pv2 .pv{height:130px}
.plates.pvn .pv{height:88px}
.plate .pvb{display:block;width:100%;height:100%;padding:0;border:0;border-radius:6px;background:none;cursor:zoom-in}
.plate .pvb img{display:block;width:100%;height:100%;object-fit:contain}
.pvt{display:inline-flex;gap:4px;flex:none}
.pvt button{height:26px;padding:0 10px;font-size:12px;border-radius:999px;color:var(--muted)}
.pvt button.on{background:var(--teal-card);border-color:var(--teal);color:var(--fg);cursor:default}
#pvTog{margin-left:auto;align-self:center}
#pvDlg{position:fixed;inset:0;z-index:45;background:rgba(12,13,15,.78);display:grid;place-items:center;padding:20px}
#pvDlg>div{width:min(760px,100%);max-height:100%;overflow:auto;display:flex;flex-direction:column;gap:10px;background:var(--ground);border:1px solid var(--edge2);border-radius:14px;padding:14px 16px 12px;box-shadow:0 30px 80px rgba(0,0,0,.6)}
#pvDlg .pvtop{display:flex;align-items:center;gap:10px;min-width:0}
#pvDlg .pvtop b{font-size:15px;font-weight:650;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-right:auto;min-width:0}
#pvX{width:34px;padding:0;flex:none}
#pvDlg .pvbig{position:relative;height:min(62vh,540px);border-radius:10px;background:var(--bar);overflow:hidden}
#pvDlg .pvbig img{position:absolute;inset:8px;width:calc(100% - 16px);height:calc(100% - 16px);object-fit:contain}
#pvDlg .pvbig img.dr{object-fit:scale-down}
.pvleg{display:flex;flex-wrap:wrap;gap:4px 16px;font-size:13px}.pvleg span{display:inline-flex;align-items:center;gap:6px}
.pvleg .ar{font-style:normal;color:var(--muted);font-size:12px}
#pvDlg p{margin:0}
.notes{display:flex;flex-direction:column;gap:8px}
.notes div{display:flex;gap:10px;align-items:flex-start;font-size:13.5px;line-height:1.45}.notes .mk{margin-top:5px}
.check{display:flex;gap:10px;align-items:flex-start;font-size:14px;cursor:pointer}
.check input{width:18px;height:18px;margin:1px 0 0;accent-color:var(--teal)}.check small{display:block;color:var(--muted);font-size:12.5px}
.grp h3{margin:0 0 6px;font-size:16px}.grp h3 span{font-family:system-ui;font-weight:400;font-size:13px;color:var(--muted);letter-spacing:0}
.th,.tr{display:grid;grid-template-columns:28px minmax(0,1fr) 70px minmax(0,1fr);gap:12px;align-items:center}
.th{color:var(--muted);font-size:12.5px;padding-bottom:6px;border-bottom:1px solid var(--edge)}
.tr{padding:7px 0;border-bottom:1px solid var(--edge)}
.tr .cn{display:flex;align-items:center;gap:9px;min-width:0}
.tr .cn .tx{min-width:0}.tr .cn b{font-weight:650}
.tr .cn .tx div{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tr .cn .sub{color:var(--muted);font-size:12.5px}
.tr .pl{color:var(--muted);font-size:13px}
.tr.pad .tx,.tr.ex .tx{color:var(--muted)}
.addrow{display:flex;align-items:center;gap:10px;margin-top:10px}
button.rmc{width:34px;padding:0;flex:none;font-size:18px;font-weight:500;color:var(--muted)}button.rmc:hover{color:var(--coral);border-color:var(--coral)}
input.pick{-webkit-appearance:none;appearance:none;width:22px;height:22px;padding:0;border:0;border-radius:50%;background:none;cursor:pointer;flex:none;box-shadow:inset 0 0 0 1px rgba(255,255,255,.22);transition:box-shadow .15s}
input.pick:hover{box-shadow:inset 0 0 0 1px rgba(255,255,255,.22),0 0 0 3px var(--edge2)}input.pick:focus-visible{outline:none;box-shadow:inset 0 0 0 1px rgba(255,255,255,.22),0 0 0 3px var(--teal)}
input.pick::-webkit-color-swatch-wrapper{padding:0}input.pick::-webkit-color-swatch{border:none;border-radius:50%}
/* palette (0.9.2) : debut */
.pal{position:fixed;z-index:1000;display:flex;flex-direction:column;gap:9px;padding:10px;background:var(--card);border:1px solid var(--edge2);border-radius:10px;box-shadow:0 12px 30px rgba(0,0,0,.5)}
.pal .palg{display:grid;grid-template-columns:repeat(8,22px);gap:6px}
.pal button.palc{width:22px;height:22px;min-width:0;padding:0;margin:0;border:0;border-radius:50%;cursor:pointer;box-shadow:inset 0 0 0 1px rgba(255,255,255,.22);transition:box-shadow .12s}
.pal button.palc:hover{box-shadow:inset 0 0 0 1px rgba(255,255,255,.22),0 0 0 3px var(--edge2)}
.pal button.palc.on{box-shadow:inset 0 0 0 1px rgba(255,255,255,.22),0 0 0 2px var(--card),0 0 0 4px var(--fg)}
.pal button.palc:focus-visible{outline:none;box-shadow:inset 0 0 0 1px rgba(255,255,255,.22),0 0 0 2px var(--card),0 0 0 4px var(--teal)}
.pal button.palx{width:100%;height:30px;padding:0 10px;gap:8px;justify-content:flex-start;font-size:13px;font-weight:600;border-radius:7px}
.pal button.palx:focus-visible{outline:2px solid var(--teal);outline-offset:1px}
.pal .palx i{width:16px;height:16px;flex:none;border-radius:50%;background:conic-gradient(#f33,#fd0,#3d5,#2cd,#36f,#c3f,#f33);box-shadow:inset 0 0 0 1px rgba(255,255,255,.25)}
/* palette : fin */
/* melange (0.10.0) : debut */
.mixw{position:fixed;inset:0;z-index:900;background:rgba(10,11,13,.62);display:flex;align-items:center;justify-content:center;padding:12px}
.mixd{width:min(470px,100%);max-height:100%;overflow:auto;background:var(--card);border:1px solid var(--edge2);border-radius:12px;box-shadow:0 18px 50px rgba(0,0,0,.55);padding:14px 16px 16px;display:flex;flex-direction:column;gap:13px;color:var(--fg);font-size:13px;line-height:1.4;box-sizing:border-box}
.mixd button{width:auto;height:32px;padding:0 12px;font-size:13px;flex:none}
.mixd select{height:32px;background:#1f2023;color:var(--fg);border:1px solid var(--edge2);border-radius:7px;padding:0 6px;font:inherit;font-size:13px;min-width:0}
.mixd input[type=number]{width:58px;height:30px;background:#1f2023;color:var(--fg);border:1px solid var(--edge2);border-radius:7px;padding:0 6px;font:inherit;box-sizing:border-box}
.mixd select:focus-visible,.mixd input:focus-visible,.mixd button:focus-visible{outline:2px solid var(--teal);outline-offset:1px}
.mxh{display:flex;align-items:center;gap:8px}.mxh b{flex:1;font-size:15px;min-width:0}
.mixd button.mxx{width:30px;height:30px;padding:0;border-color:transparent;font-size:19px;color:var(--muted)}.mixd button.mxx:hover{color:var(--fg)}
.mxtop{display:flex;align-items:center;justify-content:center;gap:14px}.mxtop>div{display:flex;flex-direction:column;align-items:center;gap:5px}.mxtop small{color:var(--muted);font-size:12px}.mxtop .ar{color:var(--muted);font-style:normal}
.mxsw{display:block;width:64px;height:64px;border-radius:10px;box-shadow:inset 0 0 0 1px rgba(255,255,255,.18)}
.mxs{display:flex;flex-direction:column;gap:8px}.mxt{font-size:12px;font-weight:700;color:var(--muted)}
.mxr{display:flex;align-items:flex-start;gap:8px}.mxr>.mxdot{margin-top:7px}.mxch{display:flex;flex-wrap:wrap;gap:6px;flex:1;min-width:0}
.mixd button.mxc{display:inline-flex;align-items:center;gap:6px;height:30px;padding:0 10px 0 5px;border-radius:15px;font-size:13px;font-weight:700;color:var(--fg)}
.mixd button.mxc i{width:20px;height:20px;border-radius:50%;flex:none;box-shadow:inset 0 0 0 1px rgba(255,255,255,.3)}
.mixd button.mxc.on{border-color:var(--teal);box-shadow:0 0 0 1px var(--teal);background:rgba(34,179,165,.14)}
.mixd button.mxc.used{opacity:.5}
.mxdot{display:inline-block;width:16px;height:16px;border-radius:50%;flex:none;box-shadow:inset 0 0 0 1px rgba(255,255,255,.25)}
.mixd button.mxrm{width:32px;padding:0;font-size:18px;color:var(--muted)}.mixd button.mxrm:hover{color:var(--coral);border-color:var(--coral)}
.mixd button.mxadd{align-self:flex-start;border-style:dashed;color:var(--muted)}.mixd button.mxadd:hover{color:var(--fg)}
.mxrange{width:100%;margin:0;accent-color:var(--teal)}
.mxpc{display:flex;flex-wrap:wrap;gap:8px 14px}.mxpc label{display:flex;align-items:center;gap:6px}.mxpc span{color:var(--muted)}
.mxtri{width:190px;max-width:100%;align-self:center;touch-action:none;cursor:crosshair;overflow:visible}
.mxck{display:flex;align-items:center;gap:8px;cursor:pointer}.mxck input{width:16px;height:16px;margin:0;accent-color:var(--teal)}
.mxdir{display:flex;align-items:center;gap:8px}.mxdir span{color:var(--muted)}
.mxcv{width:100%;max-width:380px;align-self:center;touch-action:none;cursor:crosshair;font-size:9px;overflow:visible}.mxcv text{fill:var(--muted)}.mxcv .mxa{cursor:grab}
.mxcvn{display:flex;align-items:center;gap:8px}.mxcvn small{flex:1;color:var(--muted);font-size:12px}
.mxrc{display:flex;flex-wrap:wrap;gap:6px;max-height:100px;overflow:auto;padding:3px}
.mixd button.mxrb{width:24px;height:24px;padding:0;border:0;border-radius:6px;box-shadow:inset 0 0 0 1px rgba(255,255,255,.2)}.mixd button.mxrb:hover{box-shadow:inset 0 0 0 1px rgba(255,255,255,.2),0 0 0 2px var(--edge2)}
.mxerr{color:#F3B2AA;background:var(--coral-card,#2C2122);border:1px solid rgba(236,106,94,.45);border-radius:8px;padding:7px 10px;font-size:12.5px}
.mxn{margin:0;color:var(--muted);font-size:12px}
.mxf{display:flex;justify-content:flex-end;gap:8px}.mixd .mxf button{height:36px;padding:0 16px}.mixd .mxf button.go{font-size:14px}.mixd .mxf button.go:disabled{opacity:.45;cursor:default}
button.mixsw{-webkit-appearance:none;appearance:none;padding:0;margin:0;border:0;border-radius:50%;flex:none;cursor:pointer;box-shadow:inset 0 0 0 1px rgba(255,255,255,.22)}
button.mixsw:hover{box-shadow:inset 0 0 0 1px rgba(255,255,255,.22),0 0 0 3px var(--edge2)}button.mixsw:focus-visible{outline:none;box-shadow:inset 0 0 0 1px rgba(255,255,255,.22),0 0 0 3px var(--teal)}
/* melange : fin */
.prof{display:flex;align-items:center;gap:8px;min-width:0}.prof select{flex:1}
.warn{display:flex;gap:7px;align-items:center;color:#F3C98A;font-size:12px;margin-top:3px}
a.reset,a.split{color:var(--teal);cursor:pointer;text-decoration:underline}
.tr .cn .mg .dot{width:10px;height:10px;vertical-align:-1px;margin:0 4px 0 1px}
.notes button.mrg{height:26px;padding:0 10px;margin-left:4px;font-size:12.5px;vertical-align:baseline}
.prof .mgb{flex:none;width:34px;padding:0;color:var(--muted)}.prof .mgb svg{width:15px;height:15px;flex:none}.prof .mgb span{display:none}
@media (min-width:1500px){.prof .mgb{width:auto;padding:0 11px}.prof .mgb span{display:inline}}   /* le mot « Fusionner » quand la place le permet */
.prof .mgb:hover,.prof .mgb.on{color:var(--teal);border-color:var(--teal)}
.prof .mxb{flex:none;width:34px;padding:0;color:var(--muted)}.prof .mxb svg{width:16px;height:16px;flex:none}.prof .mxb span{display:none}
@media (min-width:1500px){.prof .mxb{width:auto;padding:0 11px}.prof .mxb span{display:inline}}
.prof .mxb:hover{color:var(--teal);border-color:var(--teal)}
.tr.mxrow button.mixsw{width:22px;height:22px}.tr.mxrow .prof .sub{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.tr.mxrow .prof{align-items:center;gap:8px}
.tr.mxrow a{cursor:pointer;color:var(--teal);text-decoration:underline}
.mgc{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-top:8px}.mgc .lb{color:var(--muted);font-size:12.5px;margin-right:2px}
.mgc button{height:30px;padding:0 10px;gap:7px;font-weight:500}.mgc button .dot{width:11px;height:11px}
.mgc button.mgx{border-color:transparent;color:var(--muted);text-decoration:underline}.mgc button.mgx:hover{color:var(--fg)}
.changed{color:var(--teal)}
/* result: 3 steps */
.gest{display:flex;flex-direction:column;gap:8px}
.g{display:flex;align-items:center;gap:12px;background:var(--card);border:1px solid var(--edge);border-radius:11px;padding:12px 14px;font-size:14px}
.g.on{background:var(--teal-card);border:1.5px solid var(--teal);flex-direction:column;align-items:stretch;gap:10px;padding:14px 16px}
.g.done{opacity:.75}
.g .hd{display:flex;align-items:center;gap:10px;flex:1;min-width:0}.g .hd .h{font-size:17px}
.g .k{margin-left:auto;display:flex;gap:5px;align-items:center;color:var(--muted)}
.g .file{display:flex;gap:8px;align-items:center}
.g code{flex:1;min-width:0;font:12.5px ui-monospace,Consolas,monospace;background:rgba(0,0,0,.2);border:1px solid var(--edge2);border-radius:8px;padding:8px 10px;word-break:break-all}
kbd{font:600 12px system-ui;background:#2F3237;border:1px solid #474B52;border-bottom-width:3px;border-radius:5px;padding:1px 7px;color:var(--fg)}
.segs{display:flex;gap:5px}.segs i{width:34px;height:5px;border-radius:2px;background:#3A3D43}.segs i.on{background:var(--teal)}.segs i.done{background:#E9EAEC}
/* skeleton */
.sk{background:#2A2C31;border-radius:6px}
/* footer */
footer{position:sticky;bottom:0;display:flex;align-items:center;gap:12px;min-height:60px;padding:10px 18px 10px 26px;background:var(--ground);border-top:1px solid var(--edge);color:var(--muted);font-size:13.5px}
footer b{color:var(--fg);font-weight:600}footer .r{margin-left:auto;display:flex;gap:8px;align-items:center;flex:none}
#cstatus:empty{display:none}#cstatus{min-width:220px}#cstatus .msg{padding:6px 12px}
/* views */
.v{display:none!important}
body[data-v=home] .vh,body[data-v=busy] .vb,body[data-v=an] .va,body[data-v=res] .vr{display:flex!important}
body[data-v=home] .vh.blk,body[data-v=busy] .vb.blk,body[data-v=an] .va.blk,body[data-v=res] .vr.blk{display:block!important}
body[data-v=home] .vh.grd,body[data-v=busy] .vb.grd,body[data-v=an] .va.grd,body[data-v=res] .vr.grd{display:grid!important}
/* settings window */
#dlg{position:fixed;inset:0;z-index:40;background:rgba(12,13,15,.72);display:grid;place-items:center;padding:20px}
#dlg>div{width:min(1080px,100%);max-height:100%;overflow:auto;background:var(--ground);border:1px solid var(--edge2);border-radius:14px;box-shadow:0 30px 80px rgba(0,0,0,.6)}
#dlg .bar{border-radius:14px 14px 0 0}
#dlg .dbody{display:grid;grid-template-columns:minmax(0,380px) minmax(0,1fr)}
@media (max-width:860px){#dlg .dbody{grid-template-columns:1fr}}
.choice{display:flex;gap:11px;align-items:flex-start;border:1px solid var(--edge);border-radius:11px;padding:12px 14px;cursor:pointer}
.choice.on{background:var(--teal-card);border:1.5px solid var(--teal)}
.choice input{margin:3px 0 0;accent-color:var(--teal);width:16px;height:16px}
.choice b{font-family:"M3D",system-ui;font-weight:800;font-size:17px;letter-spacing:-.01em}
.choice p{margin:2px 0 0;color:var(--muted);font-size:13px}
.out{display:flex;flex-direction:column;gap:8px}.out label{display:flex;gap:9px;align-items:center;cursor:pointer}
.out label span{display:inline-block}.out label span::first-letter{text-transform:uppercase}
.out input[type=radio]{accent-color:var(--teal);width:16px;height:16px;margin:0}
.out .err{color:var(--amber)}
/* big U1 when a file is dragged on the tab */
#eat{position:fixed;inset:0;z-index:50;display:grid;place-items:center;background:rgba(14,15,17,.86);pointer-events:none}
#eat.click{pointer-events:auto;cursor:pointer}
#eat .ring{border:2.5px dashed var(--teal);border-radius:26px;padding:14px 46px 24px;background:rgba(34,179,165,.05);text-align:center}
#eat .u1{width:320px;max-width:70vw;margin:0 auto}
#eatCap{font-family:"M3D",system-ui;font-weight:800;font-size:34px;letter-spacing:-.015em;margin-top:-2px}
.u1{display:block;height:auto}.u1 *{transform-box:fill-box}
.u1 .u-bd{animation:u-bob 3s ease-in-out infinite}.u1 .u-ey{transform-origin:50% 50%;animation:u-blink 4.2s infinite}
.u1 .u-ck{transform-origin:50% 50%;transition:transform .2s}.u1 .u-gl{transform-origin:50% 100%;transition:transform .18s}
.u1 .u-fg,.u1 .u-tg{opacity:0;transition:opacity .15s}.u1 .u-fl,.u1 .u-bb,.u1 .u-dp,.u1 .u-cr,.u1 .u-sb{opacity:0}
.u1 .u-fl{transform-origin:50% 50%}.u1 .u-pr{transform-origin:50% 100%;transform:scaleY(0)}.u1 .u-sb{transform-origin:0 50%}
@keyframes u-bob{50%{transform:translateY(-3px)}}@keyframes u-blink{0%,93%,100%{transform:scaleY(1)}96%{transform:scaleY(.1)}}
.u1.hungry .u-gl,.u1.spit .u-gl{transform:scaleY(0)}
.u1.hungry .u-fg,.u1.hungry .u-tg,.u1.spit .u-fg,.u1.spit .u-tg,.u1.burp .u-tg{opacity:1}
.u1.hungry .u-ey{animation:none;transform:scale(1.22)}.u1.hungry .u-ph{animation:u-hop .32s ease-in-out infinite alternate}
.u1.hungry .u-dp{animation:u-drip 1s infinite}.u1.hungry .u-op{animation:u-glow .7s infinite alternate}.u1.hungry .u-bd{animation-duration:.5s}
@keyframes u-hop{to{transform:translateY(-3px)}}@keyframes u-glow{to{fill:#17564e}}
@keyframes u-drip{0%{opacity:0;transform:translateY(0)}30%{opacity:1}100%{opacity:0;transform:translateY(14px)}}
.u1.chomp .u-gl{animation:u-shut 1s forwards}.u1.chomp .u-fg,.u1.chomp .u-tg{animation:u-hide 1s forwards}
.u1.chomp .u-fl{animation:u-fall 1s forwards}.u1.chomp .u-cr{animation:u-crumb 1s forwards}.u1.chomp .u-ey{animation:u-squeeze 1s forwards}
@keyframes u-shut{0%,50%{transform:scaleY(0)}62%,100%{transform:scaleY(1)}}@keyframes u-hide{0%,52%{opacity:1}64%,100%{opacity:0}}
@keyframes u-fall{0%{opacity:1;transform:translate(0,0)}50%{opacity:1;transform:translate(0,166px)}60%{opacity:1;transform:translate(0,168px) scale(1.15,.55)}72%,100%{opacity:0;transform:translate(0,170px) scale(.4,.2)}}
@keyframes u-crumb{0%,60%{opacity:0;transform:translate(0,0)}70%{opacity:1}100%{opacity:0;transform:translate(var(--x),var(--y))}}
@keyframes u-squeeze{0%,50%{transform:scale(1.22)}62%,100%{transform:scaleY(.15)}}
.u1.chew .u-gl{animation:u-chew .34s ease-in-out infinite alternate}.u1.chew .u-hd{animation:u-print .42s ease-in-out infinite alternate}
.u1.chew .u-pr{animation:u-grow 1.8s forwards}.u1.chew .u-ey{animation:none;transform:scaleY(.4)}.u1.chew .u-ck{transform:scale(1.35)}
.u1.chew .u-ss{opacity:0}.u1.chew .u-sb{opacity:1;animation:u-bar 1.2s linear infinite}
@keyframes u-chew{from{transform:scaleY(1)}to{transform:scaleY(.62)}}@keyframes u-print{from{transform:translateX(-44px)}to{transform:translateX(44px)}}
@keyframes u-grow{to{transform:scaleY(1)}}@keyframes u-bar{from{transform:scaleX(.05)}to{transform:scaleX(1)}}
.u1.burp .u-pr{transform:scaleY(1)}.u1.burp .u-gl{transform:scaleY(.6)}.u1.burp .u-bb{animation:u-up 1.8s forwards}
@keyframes u-up{0%{opacity:0;transform:translateY(14px)}20%,80%{opacity:1}100%{opacity:0;transform:translateY(-30px)}}
.u1.full .u-pr{transform:scaleY(1)}
.u1.spit .u-tg{fill:#9bd36a}.u1.spit .u-ey{animation:none;transform:scaleY(.25)}.u1.spit .u-fl{animation:u-spit 1.1s forwards}
@keyframes u-spit{0%{opacity:1;transform:translate(0,150px)}100%{opacity:0;transform:translate(120px,-30px) rotate(80deg)}}
@media (prefers-reduced-motion:reduce){.u1 *,.bar2 i{animation:none!important;transition:none!important}}
</style></head><body data-v="home">
<header class="bar"><span id="logo"></span><b>Munch-3MF</b><span class="muted" data-t="sub"></span>
<div class="r"><span class="muted" data-t="support"></span><button id="kofi" data-t="copy_link"></button><button id="openSet" data-t="settings"></button><select id="lang" data-tt="lang_title"></select><span class="muted" id="ver"></span></div></header>

<div class="head"><div class="thumb hidden" id="thumb"></div><div style="min-width:0"><h1 id="hTitle"></h1><p id="hSub"></p></div><div class="legend" id="legend"></div></div>
<div id="status"></div>

<main>
<div class="col">
 <div class="zone v vh vb vr" id="u1zone" role="button" tabindex="0" data-tt="u1_title"><div id="u1small"></div><div class="say" id="say"></div><div class="say2" id="say2"></div><div class="bar2 v vb" id="zbar"><i></i></div></div>
 <div class="row v vh" id="pathRow" style="flex-wrap:wrap"><input type="text" id="path" data-tp="path_ph" style="flex:1 1 100%"><button id="go" data-t="analyse"></button><button id="browse" data-t="browse"></button><input type="file" id="file" accept=".3mf" class="hidden"></div>
 <div class="v va mini" id="miniWrap"><div id="mini"></div><div><div class="say" id="miniSay"></div><div class="say2" data-t="mini2"></div></div></div>
 <div class="v va blk" id="platesWrap"><div class="sec" style="margin-bottom:8px"><h2 data-t="h_plates"></h2><span id="pvTog"></span></div><div class="plates" id="plates"></div></div>
 <div class="v va blk" id="notesWrap"><div class="sec" style="margin-bottom:8px"><h2 data-t="h_before"></h2></div><div class="notes" id="notes"></div></div>
 <div class="v va" id="opWrap" style="flex-direction:column;gap:14px"></div>
</div>
<div class="col">
 <div class="v vh blk" id="homeRight">
  <div id="opened"></div>
  <div class="sec"><div><h2 data-t="recent_title"></h2><p data-t="recent_sub"></p></div><button id="refresh" data-t="refresh"></button></div>
  <div class="list" id="recent"><div class="muted small" data-t="searching"></div></div>
  <div class="sec" style="margin-top:18px"><div><h2 data-t="h_tpl"></h2><p id="rigSub"></p></div><button id="editSet" data-t="edit"></button></div>
  <div id="prnHome"></div>
  <div id="rig" style="margin-top:10px"></div>
 </div>
 <div class="v vb blk" id="busyRight"><div class="sec"><div><h2 data-t="h_map"></h2><p data-t="map_busy"></p></div></div><div id="skel" style="margin-top:12px"></div></div>
 <div class="v va blk" id="s3"><div class="sec"><div><h2 data-t="h_map"></h2><p data-t="map_sub"></p></div><div id="prnAn" style="margin-left:auto"></div></div><div id="analysis" style="margin-top:12px"></div></div>
 <div class="v vr blk" id="s4"><div class="sec"><div><h2 data-t="h_open"></h2><p data-t="open_sub"></p></div><div class="segs" id="segs" style="margin-left:auto"></div></div><div id="result" style="margin-top:12px"></div></div>
</div>
</main>

<footer>
 <span class="v vh blk" id="fHome"></span>
 <span class="v vb" data-t="orig_kept"></span>
 <span class="v va blk" id="dest" style="flex:1;min-width:0"></span>
 <span class="v vr" data-t="orig_kept"></span>
 <div class="r"><div id="cstatus" class="v va blk"></div><button class="v va vb" id="cancel" data-t="cancel"></button><button class="go v va" id="convert"></button><button class="v vr" id="back" data-t="back"></button><button class="v vr" id="again" data-t="again"></button></div>
</footer>

<div id="dlg" class="hidden" role="dialog" aria-modal="true"><div>
 <header class="bar"><span id="logo2"></span><b>Munch-3MF</b><span class="muted" data-t="h_tpl"></span><div class="r"><button id="dlgX" aria-label="×">✕</button></div></header>
 <div class="head"><div><h1 data-t="h_tpl" style="font-size:25px"></h1><p data-t="dlg_sub"></p></div></div>
 <div class="dbody">
  <div class="col">
   <div id="tplChoices" style="display:flex;flex-direction:column;gap:10px"></div>
   <div class="row" style="flex-wrap:wrap"><button id="capture" data-t="capture"></button><span class="muted small" id="capMsg"></span></div>
   <div class="sec" style="margin-top:6px"><h2 data-t="out_h" style="font-size:17px"></h2></div>
   <div class="out">
    <label><input type="radio" name="out" value="beside"><span data-t="out_beside"></span></label>
    <label><input type="radio" name="out" value="downloads"><span data-t="out_downloads"></span></label>
    <label><input type="radio" name="out" value="folder"><span data-t="out_folder"></span></label>
    <div class="row"><input type="text" id="outDir" data-tp="out_ph"><button id="outOk" data-t="out_ok"></button></div>
    <span id="outMsg" class="muted small"></span></div>
  </div>
  <div class="col"><div class="sec"><div><h2 id="dlgRigTitle" style="font-size:17px"></h2><p id="rigSubDlg"></p></div><button id="editTpl" class="hidden" data-t="edit_btn" data-tt="edit_tt"></button></div><div id="dlgRig"></div><div id="tplEdit" class="hidden"></div>
   <div class="sec" style="margin-top:8px"><h2 data-t="pn_h" style="font-size:17px"></h2></div>
   <div class="out">
    <label><input type="radio" name="pmode" value="panel"><span data-t="pn_mode_panel"></span></label>
    <label><input type="radio" name="pmode" value="notif"><span data-t="pn_mode_notif"></span></label>
    <label><input type="radio" name="pmode" value="off"><span data-t="pn_mode_off"></span></label>
    <div class="row" style="flex-wrap:wrap;margin-top:2px"><button id="pshow" data-t="pn_show"></button><span class="muted small" id="pshowMsg"></span></div></div>
  </div>
 </div>
 <footer style="position:static"><span data-t="dlg_foot"></span><div class="r"><span class="muted small" id="memMsg"></span><button id="forget" data-t="mem_forget" data-tt="mem_text"></button><button class="go" id="dlgClose" data-t="close"></button></div></footer>
</div></div>

<div id="eat" class="hidden"><div class="ring"><div id="eatU"></div><div id="eatCap"></div></div></div>
<div id="pvDlg" class="hidden" role="dialog" aria-modal="true" aria-labelledby="pvTitle"><div>
 <div class="pvtop"><b id="pvTitle"></b><span id="pvTog2"></span><button id="pvX">✕</button></div>
 <div class="pvbig"><img class="pvi" id="pvImg" alt=""></div>
 <div class="pvleg" id="pvLeg"></div>
 <p class="muted small" data-t="pv_note"></p>
</div></div>
<template id="u1t"><svg class="u1 idle" viewBox="0 -80 260 316" aria-hidden="true" focusable="false">
<ellipse cx="130" cy="227" rx="98" ry="6" fill="rgba(0,0,0,.35)"/>
<g class="u-bd">
<rect x="46" y="212" width="26" height="10" rx="3" fill="#3a3f46"/><rect x="188" y="212" width="26" height="10" rx="3" fill="#3a3f46"/>
<rect x="30" y="22" width="200" height="194" rx="18" fill="#dfe3e8" stroke="#2a2e34" stroke-width="2.5"/>
<polygon points="44,23 216,23 204,8 56,8" fill="#eef1f4" stroke="#2a2e34" stroke-width="2" stroke-linejoin="round"/>
<polygon class="u-op" points="60,21 200,21 192,11 68,11" fill="#1c1f23"/>
<g class="u-ph"><rect x="74" y="4" width="22" height="14" rx="3" fill="#59606a"/><rect x="74" y="4" width="22" height="5" rx="2" fill="#1b1d21"/></g>
<g class="u-ph" style="animation-delay:-.08s"><rect x="102" y="4" width="22" height="14" rx="3" fill="#59606a"/><rect x="102" y="4" width="22" height="5" rx="2" fill="#f2c230"/></g>
<g class="u-ph" style="animation-delay:-.16s"><rect x="136" y="4" width="22" height="14" rx="3" fill="#59606a"/><rect x="136" y="4" width="22" height="5" rx="2" fill="#e0453c"/></g>
<g class="u-ph" style="animation-delay:-.24s"><rect x="164" y="4" width="22" height="14" rx="3" fill="#59606a"/><rect x="164" y="4" width="22" height="5" rx="2" fill="#f4f4f4"/></g>
<rect x="44" y="66" width="172" height="106" rx="10" fill="#2b2225"/>
<path class="u-fg" d="M50 67l6 12 6-12zM198 67l6 12 6-12z" fill="#f4f4f4"/>
<rect x="48" y="82" width="164" height="5" rx="2" fill="#8a919a"/>
<g class="u-pr"><rect x="112" y="124" width="36" height="5" rx="2" fill="#f4f4f4"/><rect x="112" y="129" width="36" height="6" fill="#e0302b"/><rect x="112" y="135" width="36" height="6" fill="#5cc46a"/><rect x="112" y="141" width="36" height="7" fill="#8a6a50"/></g>
<rect x="58" y="148" width="144" height="8" rx="2" fill="#26292e"/><rect x="58" y="148" width="144" height="2" fill="#4a4f57"/>
<ellipse class="u-tg" cx="130" cy="164" rx="40" ry="8" fill="#e86f84"/>
<g class="u-hd"><rect x="118" y="84" width="24" height="22" rx="4" fill="#c9ced4" stroke="#2a2e34" stroke-width="1.5"/><rect x="122" y="88" width="16" height="3" rx="1.5" fill="#4fd1c0"/><path d="M126 106h8l-4 6z" fill="#c9a227"/><circle class="u-dp" cx="130" cy="116" r="2.6" fill="#4fd1c0"/></g>
<rect class="u-cr" x="100" y="140" width="5" height="5" fill="#f2c230" style="--x:-30px;--y:-16px"/><rect class="u-cr" x="150" y="140" width="5" height="5" fill="#e0453c" style="--x:30px;--y:-20px"/><rect class="u-cr" x="126" y="136" width="5" height="5" fill="#009688" style="--x:4px;--y:-34px"/><rect class="u-cr" x="112" y="142" width="4" height="4" fill="#fff" style="--x:-18px;--y:-28px"/>
<g class="u-fl"><g transform="translate(110 -66)"><path d="M0 4a4 4 0 0 1 4-4h22l14 14v30a4 4 0 0 1-4 4H4a4 4 0 0 1-4-4z" fill="#fff" stroke="#2a2e34" stroke-width="2"/><path d="M26 0v14h14" fill="none" stroke="#2a2e34" stroke-width="2"/><rect x="0" y="24" width="40" height="12" fill="#009688"/><text x="20" y="33.5" text-anchor="middle" font-size="10" font-family="system-ui,sans-serif" fill="#fff">3MF</text></g></g>
<g class="u-gl"><rect x="44" y="66" width="172" height="106" rx="10" fill="rgba(56,64,74,.6)" stroke="#aab1b9" stroke-width="1.5"/><path d="M64 76l-12 34M78 76l-7 20" stroke="rgba(255,255,255,.28)" stroke-width="2.5" stroke-linecap="round"/><rect x="204" y="104" width="4" height="26" rx="2" fill="#8a919a"/></g>
<path d="M48 23.3H212A16.7 16.7 0 0 1 228.7 40V64H31.3V40A16.7 16.7 0 0 1 48 23.3Z" fill="#dfe3e8"/>
<g class="u-ey"><circle cx="100" cy="44" r="13" fill="#fff" stroke="#2a2e34" stroke-width="2.2"/><circle cx="101.5" cy="46" r="5.5" fill="#1d2025"/><circle cx="103.5" cy="43.5" r="2" fill="#fff"/><circle cx="160" cy="44" r="13" fill="#fff" stroke="#2a2e34" stroke-width="2.2"/><circle cx="161.5" cy="46" r="5.5" fill="#1d2025"/><circle cx="163.5" cy="43.5" r="2" fill="#fff"/></g>
<ellipse class="u-ck" cx="72" cy="54" rx="9" ry="4.5" fill="#f29aa8" opacity=".55"/><ellipse class="u-ck" cx="188" cy="54" rx="9" ry="4.5" fill="#f29aa8" opacity=".55"/>
<line x1="31.5" y1="178" x2="228.5" y2="178" stroke="#aab1b9" stroke-width="1.5"/>
<circle cx="50" cy="197" r="2.5" fill="#4fd1c0"/>
<rect x="150" y="185" width="64" height="24" rx="4" fill="#111417" stroke="#2a2e34" stroke-width="2"/>
<path class="u-ss" d="M174 194q8 6 16 0" fill="none" stroke="#4fd1c0" stroke-width="2" stroke-linecap="round"/>
<rect class="u-sb" x="158" y="195" width="48" height="4" rx="2" fill="#4fd1c0"/>
</g>
<g class="u-bb"><circle cx="130" cy="-26" r="26" fill="rgba(79,209,192,.16)" stroke="#4fd1c0" stroke-width="2"/><g class="u-dots"></g></g>
</svg></template>
<template id="icon"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="24" height="24" aria-hidden="true">
  <rect width="512" height="512" rx="112" fill="#1FA89B"/>
  <ellipse cx="256" cy="452" rx="168" ry="20" fill="#178A7F"/>
  <g stroke="#141920" stroke-width="12" stroke-linejoin="round">
    <rect x="124" y="84" width="56" height="58" rx="14" fill="#1b1d21"/>
    <rect x="190" y="84" width="56" height="58" rx="14" fill="#FFC83A"/>
    <rect x="266" y="84" width="56" height="58" rx="14" fill="#E5483F"/>
    <rect x="332" y="84" width="56" height="58" rx="14" fill="#F4F4F4"/>
    <rect x="80" y="124" width="352" height="324" rx="64" fill="#E3E7EC" stroke-width="16"/>
  </g>
  <g stroke="#141920" stroke-width="12">
    <circle cx="198" cy="196" r="42" fill="#fff"/>
    <circle cx="314" cy="196" r="42" fill="#fff"/>
  </g>
  <circle cx="207" cy="208" r="19" fill="#141920"/><circle cx="305" cy="208" r="19" fill="#141920"/>
  <circle cx="214" cy="199" r="7" fill="#fff"/><circle cx="312" cy="199" r="7" fill="#fff"/>
  <ellipse cx="130" cy="248" rx="22" ry="12" fill="#F29AA8"/><ellipse cx="382" cy="248" rx="22" ry="12" fill="#F29AA8"/>
  <rect x="116" y="266" width="280" height="150" rx="34" fill="#2B1D22" stroke="#141920" stroke-width="12"/>
  <clipPath id="lgm"><rect x="122" y="272" width="268" height="138" rx="28"/></clipPath>
  <g clip-path="url(#lgm)">
    <ellipse cx="256" cy="414" rx="96" ry="32" fill="#F07A8E"/>
    <path d="M136 272l14 34 14-34zM348 272l14 34 14-34z" fill="#fff"/>
  </g>
  <g transform="rotate(-12 256 300)">
    <path d="M206 236h66l34 34v96a10 10 0 0 1-10 10h-90a10 10 0 0 1-10-10V246a10 10 0 0 1 10-10z" fill="#fff" stroke="#141920" stroke-width="10" stroke-linejoin="round"/>
    <path d="M272 236v34h34" fill="none" stroke="#141920" stroke-width="10" stroke-linejoin="round"/>
    <rect x="196" y="318" width="110" height="30" fill="#22B3A5"/>
    <path d="M232.38 341.34Q230.77 341.34 229.58 341.02Q228.39 340.71 227.6 340.12Q226.8 339.53 226.37 338.66Q225.93 337.78 225.83 336.68L229.34 335.65Q229.37 336.28 229.59 336.79Q229.81 337.29 230.21 337.65Q230.61 338.01 231.18 338.19Q231.76 338.37 232.48 338.37Q233.31 338.37 233.94 338.12Q234.57 337.87 234.93 337.37Q235.28 336.86 235.28 336.1Q235.28 335.14 234.6 334.51Q233.91 333.88 232.51 333.64Q231.1 333.41 228.91 333.65V331.49L234.1 328.39V328.19L226.67 328.25V325.14H238.09V328.6L233.12 331.76V331.99Q235.39 331.83 236.7 332.41Q238.01 332.99 238.58 334.03Q239.15 335.07 239.15 336.27Q239.15 337.84 238.41 338.97Q237.68 340.09 236.18 340.72Q234.68 341.34 232.38 341.34ZM241.5 341V325.16H247.29L251.31 336.54H251.42L255.35 325.16H260.87V341H257.21L257.42 329.09H257.16L252.7 341H249.52L245.15 329.09H244.9L245.1 341H241.5ZM264.04 341V325.16H267.9V341H264.04ZM265.94 335.36V332.21H275.07V335.36H265.94ZM265.94 328.44V325.16H275.93V328.44H265.94Z" fill="#fff"/>
    <polygon points="251,256 274,269 251,282 228,269" fill="#1E88E5"/>
    <polygon points="228,269 251,282 251,306 228,293" fill="#E53935"/>
    <polygon points="251,282 274,269 274,293 251,306" fill="#FFC107"/>
  </g>
  <path d="M184 266l10 24 10-24zM308 266l10 24 10-24z" fill="#fff" stroke="#141920" stroke-width="6" stroke-linejoin="round"/>
</svg></template>
<script>
(function(){
var L=__TEXTS__;
var nav=(navigator.languages&&navigator.languages[0])||navigator.language||"";
function navLang(c){c=String(c||"").toLowerCase().replace(/-/g,"_");var b=c.split(/[_.@]/)[0];
 if(b=="zh")return /(^|_)(tw|hk|mo)([^a-z]|$)|hant/.test(c)?"zh_TW":"zh_CN";return L[b]?b:"en"}
var lang="__LANG__";if(!L[lang])lang=navLang(nav);
function t(k){var a=arguments,s=L[lang]&&L[lang][k];if(s==null)s=L.en&&L.en[k];if(s==null)s=k;
 return String(s).replace(/\{(\d+)\}/g,function(_,i){var v=a[+i+1];return v==null?"":v})}
var S={tpl:null,cur:null,choice:"saved",an:null,res:null,rec:null,opened:null,token:null,busy:false,conv:false,onePer:false,langChoice:"auto",copied:false,busyName:"",busyText:"",skip:0,upId:null,pmode:"panel",runTok:null,dead:{},pvBefore:false,pvOpen:null};
function $(id){return document.getElementById(id)}
function esc(x){var d=document.createElement("span");d.textContent=x==null?"":String(x);return d.innerHTML}
function send(m){orca.postMessage(m)}
function each(sel,fn){Array.prototype.forEach.call(document.querySelectorAll(sel),fn)}
/* mot apres un nombre : 0 apres 1, 1 apres 2 a 4 (russe, ukrainien, polonais, tcheque, lituanien), 2 sinon */
function pform(n){var a=n%10,b=n%100;
 if(lang=="ru"||lang=="uk")return a==1&&b!=11?0:a>=2&&a<=4&&(b<12||b>14)?1:2;
 if(lang=="pl")return n==1?0:a>=2&&a<=4&&(b<12||b>14)?1:2;
 if(lang=="cs")return n==1?0:n>=2&&n<=4?1:2;
 if(lang=="lt")return a==1&&b!=11?0:a>=2&&(b<11||b>19)?1:2;
 return n>1?2:0}
function plural(n,one,many,few){var f=pform(n);return f==0?one:f==1&&few!=null?few:many}
function colors(n){return n+" "+plural(n,t("color1"),t("colorN"),t("color2"))}
/* « plaques 1, 2 » : le mot devant une liste (pas un compte) */
function plateLbl(n){if(n>1&&pform(2)==1){var s=t("h_plates");return s.charAt(0).toLowerCase()+s.slice(1)}
 return plural(n,t("plate1"),t("plateN"))}
function dark(c){c=String(c||"").replace("#","");if(c.length<6)return false;var r=parseInt(c.substr(0,2),16),g=parseInt(c.substr(2,2),16),b=parseInt(c.substr(4,2),16);return (r*299+g*587+b*114)/1000<45}
function dot(c,size){c=String(c||"#808080").slice(0,7);return '<i class="dot'+(dark(c)?' dk':'')+'" style="background:'+esc(c)+(size?';width:'+size+'px;height:'+size+'px':'')+'"></i>'}
/* bobine vue de face, en SVG (cercles lisses ; un degrade CSS en anneaux fins s'affichait en escalier dans Orca) :
   disque de la couleur du filament, spires a peine marquees, moyeu noir */
function spool(c){c=String(c||"#808080").slice(0,7);var d=dark(c),h='<svg class="spool" viewBox="0 0 40 40" aria-hidden="true"><circle cx="20" cy="20" r="19" fill="'+(d?'#2B2D32':esc(c))+'"/><g fill="none" stroke="'+(d?'rgba(255,255,255,.09)':'rgba(0,0,0,.12)')+'" stroke-width="1">';
 [15.8,12.9,10.2].forEach(function(r){h+='<circle cx="20" cy="20" r="'+r+'"/>'});
 return h+'</g><circle cx="20" cy="20" r="7.4" fill="#141518"/><circle cx="20" cy="20" r="2.5" fill="#3D4046"/>'
  +(d?'<circle cx="20" cy="20" r="18.5" fill="none" stroke="rgba(255,255,255,.2)" stroke-width="1"/>':'')+'</svg>'}
function cap1(s){s=String(s||"");return s.charAt(0).toUpperCase()+s.slice(1)}
/* fin de phrase entre deux textes : « . » (« 。 » en chinois et en japonais, une espace en thai) */
function stop(){return /^(ja|zh)/.test(lang)?"\u3002":lang=="th"?" ":". "}
/* ---- apercu des couleurs (0.9.0) : debut (repris tel quel par le panneau de Preparer) ----
   La vignette eclairee de la plaque (plate_N.png) est repeinte avec tes couleurs. La meme vignette sans lumiere
   (plate_no_light_N.png) dit quel filament est sous chaque point : une couleur du modele en aplat (les tres
   foncees en gris #333, comme les montre Bambu Studio), ou un melange de deux sur les bords. Chaque point garde
   son ombre et son reflet (eclaire = a × aplat + b) ; dans une couleur foncee, l'ombre se lit mal : elle prend
   l'eclairage moyen des autres couleurs. Sans vignette sans lumiere (PrusaSlicer), le filament de chaque point
   est devine a sa couleur (apercu approche). Les points d'une couleur qui ne change pas restent tels quels. */
var PV={m:{},tok:null,q:[],run:false};
function pvRgb(c){c=String(c||"").replace("#","");return /^[0-9a-fA-F]{6}/.test(c)?[parseInt(c.substr(0,2),16),parseInt(c.substr(2,2),16),parseInt(c.substr(4,2),16)]:null}
function pvHex(c){return String(c||"").slice(0,7).toUpperCase()}
function pvLum(r,g,b){return .2126*r+.7152*g+.0722*b}
function pvShow(c){return Math.max(c[0],c[1],c[2])<51?[51,51,51]:c}
function pvD2(a,b){var x=a[0]-b[0],y=a[1]-b[1],z=a[2]-b[2];return x*x+y*y+z*z}
function pvMed(v){if(!v.length)return null;v.sort(function(x,y){return x-y});return v[v.length>>1]}
function pvPix(im,w,h){var c=document.createElement("canvas");c.width=w;c.height=h;var x=c.getContext("2d");x.imageSmoothingEnabled=false;x.drawImage(im,0,0,w,h);return x.getImageData(0,0,w,h)}
/* olds : [{f: numero du filament, c: [r,g,b] couleur du modele}] */
function pvPrep(L,F,olds,ids){var w=L.width,h=L.height,ld=L.data,fd=F?F.data:null,N=w*h,ix=[],i,j,k,x0=w,y0=h,x1=-1,y1=-1;
 for(i=0;i<N;i++)if(ld[i*4+3]>0){ix.push(i);var x=i%w,y=(i/w)|0;if(x<x0)x0=x;if(x>x1)x1=x;if(y<y0)y0=y;if(y>y1)y1=y}
 var n=ix.length;if(!n||!olds.length)return null;
 var lc=new Float32Array(n*3),fc=new Float32Array(n*3),al=new Uint8Array(n),solid=new Uint8Array(n),D=[],Df=[];
 for(k=0;k<n;k++){var o=ix[k]*4,A=ld[o+3],s=255/A;al[k]=A;for(j=0;j<3;j++)lc[k*3+j]=Math.min(255,ld[o+j]*s);
  if(fd){var B=fd[o+3];if(B>0){var u=255/B;for(j=0;j<3;j++)fc[k*3+j]=Math.min(255,fd[o+j]*u);solid[k]=B>=250?1:0}else solid[k]=2}}
 if(fd){var cnt={},keys,mn=Math.max(12,n*.0015);
  for(k=0;k<n;k++)if(solid[k]==1){var key=((fc[k*3]+.5)|0)*65536+((fc[k*3+1]+.5)|0)*256+((fc[k*3+2]+.5)|0);cnt[key]=(cnt[key]||0)+1}
  keys=Object.keys(cnt).sort(function(a,b){return cnt[b]-cnt[a]});
  for(i=0;i<keys.length&&D.length<16&&cnt[keys[i]]>=mn;i++){var v=+keys[i];D.push([v>>16&255,v>>8&255,v&255])}
  if(ids)D.forEach(function(d){Df.push(ids["#"+d.map(function(v){return(v<16?"0":"")+v.toString(16)}).join("").toUpperCase()]||-1)});   /* apercu dessine : couleurs-reperes */
  else D.forEach(function(d){var best=-1,bd=3600;olds.forEach(function(q){var e=Math.min(pvD2(d,q.c),pvD2(d,pvShow(q.c)));if(e<bd){bd=e;best=q.f}});Df.push(best)});
  if(!Df.some(function(f){return f>=0}))return null}   /* vignette qui ne montre aucune couleur du modele (refaite ailleurs) : pas d'apercu */
 else olds.forEach(function(q){D.push(q.c);Df.push(q.f);var sh=pvShow(q.c);if(sh!==q.c){D.push(sh);Df.push(q.f)}});
 var K=D.length;if(!K)return null;
 /* couleur montree sous chaque aplat : la sienne, ou celle du filament pour une couleur-repere */
 var Bc=D.map(function(d,i){if(!ids)return d;var q=null;olds.forEach(function(o){if(o.f===Df[i])q=o.c});return q?pvShow(q):d});
 var di=new Uint8Array(n),dj=new Uint8Array(n),tt=new Float32Array(n),bad=new Uint8Array(n),P=[0,0,0],Q=[0,0,0],Lp=[0,0,0];
 for(k=0;k<n;k++){P[0]=fc[k*3];P[1]=fc[k*3+1];P[2]=fc[k*3+2];Lp[0]=lc[k*3];Lp[1]=lc[k*3+1];Lp[2]=lc[k*3+2];var be=1e18,bi=0,bj=0,bt=1;
  if(!fd){/* sans vignette sans lumiere : la couleur du modele qui, ombree (a × couleur + b), va le mieux */
   for(i=0;i<K;i++){var R=D[i],mr=(R[0]+R[1]+R[2])/3,ml=(Lp[0]+Lp[1]+Lp[2])/3,vr=0,cv=0;for(j=0;j<3;j++){vr+=(R[j]-mr)*(R[j]-mr);cv+=(R[j]-mr)*(Lp[j]-ml)}
    var a=vr>300?cv/vr:pvLum(Lp[0],Lp[1],Lp[2])/Math.max(pvLum(R[0],R[1],R[2]),1),b;a=Math.max(.15,Math.min(1.35,a));b=vr>300?Math.max(0,Math.min(160,ml-a*mr)):0;
    var e=0;for(j=0;j<3;j++){var z=Lp[j]-(a*R[j]+b);e+=z*z}if(e<be){be=e;bi=i}}
   di[k]=dj[k]=bi;tt[k]=1;solid[k]=al[k]>=250?1:0;for(j=0;j<3;j++)fc[k*3+j]=D[bi][j];continue}
  if(solid[k]==2){bad[k]=1;continue}
  for(i=0;i<K;i++){var e1=pvD2(P,D[i]);if(e1<be){be=e1;bi=bj=i;bt=1}}
  if(be>36)for(i=0;i<K;i++)for(j=i+1;j<K;j++){var Di=D[i],Dj=D[j],dx=Di[0]-Dj[0],dy=Di[1]-Dj[1],dz=Di[2]-Dj[2],dd=dx*dx+dy*dy+dz*dz;if(!dd)continue;
   var t=((P[0]-Dj[0])*dx+(P[1]-Dj[1])*dy+(P[2]-Dj[2])*dz)/dd;t=t<0?0:t>1?1:t;
   Q[0]=Dj[0]+t*dx;Q[1]=Dj[1]+t*dy;Q[2]=Dj[2]+t*dz;var e2=pvD2(P,Q)+20;if(e2<be){be=e2;bi=i;bj=j;bt=t}}
  di[k]=bi;dj[k]=bj;tt[k]=bt;if(be>(solid[k]?2500:6400))bad[k]=1}
 /* ombre a et reflet b de chaque point */
 var aa=new Float32Array(n),bb=new Float32Array(n),mn2=new Uint8Array(n),dkp=new Uint8Array(n),relG=[],relC=[],dk=Bc.map(function(d){return Math.max(d[0],d[1],d[2])<70});
 for(k=0;k<n;k++){if(bad[k])continue;var I=Bc[di[k]],J=Bc[dj[k]],t2=tt[k];for(j=0;j<3;j++){Q[j]=t2*I[j]+(1-t2)*J[j];Lp[j]=lc[k*3+j]}
  var mf=(Q[0]+Q[1]+Q[2])/3,ml2=(Lp[0]+Lp[1]+Lp[2])/3,vf=0,cov=0;for(j=0;j<3;j++){vf+=(Q[j]-mf)*(Q[j]-mf);cov+=(Q[j]-mf)*(Lp[j]-ml2)}
  var a2=vf>300?cov/vf:pvLum(Lp[0],Lp[1],Lp[2])/Math.max(pvLum(Q[0],Q[1],Q[2]),1);mn2[k]=t2>=.5?di[k]:dj[k];
  aa[k]=a2;bb[k]=ml2-a2*mf;if(!dk[mn2[k]]&&solid[k]==1&&di[k]==dj[k])(vf>300?relC:relG).push(Math.max(0,Math.min(1.3,a2)))}
 /* eclairage moyen d'une couleur grise ou claire (AgG) et d'une couleur vive (AgC) : une zone foncee le prend selon sa nouvelle couleur */
 var AgC=pvMed(relC),AgG=pvMed(relG);AgC=AgC||AgG||.85;AgG=AgG||AgC;var med=D.map(function(){return[]});
 for(k=0;k<n;k++)if(!bad[k]&&dk[mn2[k]])med[mn2[k]].push(pvLum(lc[k*3],lc[k*3+1],lc[k*3+2]));
 med=med.map(function(v){return pvMed(v)||1});
 for(k=0;k<n;k++){if(bad[k])continue;if(dk[mn2[k]]){aa[k]=Math.min(1.6,pvLum(lc[k*3],lc[k*3+1],lc[k*3+2])/Math.max(med[mn2[k]],8));bb[k]=0;dkp[k]=1}
  else{aa[k]=Math.max(0,Math.min(1.3,aa[k]));bb[k]=Math.max(0,Math.min(255,bb[k]))}}
 /* cadre : le modele et une marge */
 var mg=Math.round(Math.max(x1-x0,y1-y0)*.06)+3,cx=Math.max(0,x0-mg),cy=Math.max(0,y0-mg),cw=Math.min(w,x1+mg+1)-cx,ch=Math.min(h,y1+mg+1)-cy;
 return{w:w,h:h,L:L,ix:ix,n:n,D:Bc,Df:Df,di:di,dj:dj,tt:tt,aa:aa,bb:bb,al:al,bad:bad,dk:dkp,AgC:AgC,AgG:AgG,crop:[cx,cy,cw,ch]}}
/* vignette repeinte : nw = {filament: [r,g,b]} les couleurs qui changent */
function pvPaint(m,nw){var c=document.createElement("canvas"),cr=m.crop;c.width=cr[2];c.height=cr[3];var x=c.getContext("2d"),L=m.L,ld=L.data,
  im=x.createImageData(cr[2],cr[3]),od=im.data,w=m.w,k,j,ok=false;
 var N=m.D.map(function(d,i){var f=m.Df[i];return f>=0&&nw[f]?pvShow(nw[f]):null});
 for(var y=0;y<cr[3];y++){var s=((cr[1]+y)*w+cr[0])*4,d=y*cr[2]*4;for(j=0;j<cr[2]*4;j++)od[d+j]=ld[s+j]}
 for(k=0;k<m.n;k++){var Ni=N[m.di[k]],Nj=N[m.dj[k]];if(m.bad[k]||(!Ni&&!Nj))continue;ok=true;
  var I=Ni||m.D[m.di[k]],J=Nj||m.D[m.dj[k]],t=m.tt[k],a=m.aa[k],b=m.bb[k],A=m.al[k]/255,p=m.ix[k],px=p%w-cr[0],py=((p/w)|0)-cr[1],o=(py*cr[2]+px)*4,C=[0,0,0];
  for(j=0;j<3;j++)C[j]=t*I[j]+(1-t)*J[j];
  if(m.dk[k])a*=Math.max(C[0],C[1],C[2])-Math.min(C[0],C[1],C[2])>60?m.AgC:m.AgG;   /* zone foncee du modele : eclairage moyen */
  for(j=0;j<3;j++){var v=a*C[j]+b;od[o+j]=Math.round((v<0?0:v>255?255:v)*A)}}
 x.putImageData(im,0,0);return c.toDataURL("image/png")}
/* couleurs du modele sur la plaque : [{f, c}] */
function pvOlds(a,p){var out=[],dr=!!(p.pv&&p.pv.ids);(a.filaments||[]).forEach(function(f){var c=f.known===false&&!dr?null:pvRgb(f.color);if(c&&(!p.filaments||p.filaments.indexOf(f.index)>=0))out.push({f:f.index,c:c})});return out}
/* ce qui change sur la plaque : {filament: [r,g,b]} ; cols = {filament: "#RRGGBB"} */
function pvNew(a,p,cols){var nw={},any=false;(a.filaments||[]).forEach(function(f){var c=cols[f.index];if(c&&(!p.filaments||p.filaments.indexOf(f.index)>=0)&&pvHex(c)!=pvHex(f.color)&&pvRgb(c)){nw[f.index]=pvRgb(c);any=true}});return any?nw:null}
function pvSig(nw){return nw?Object.keys(nw).sort().map(function(f){return f+":"+nw[f].join(",")}).join("|"):""}
/* apercu dessine arrive apres l'analyse (message « preview ») : {index de plaque: apercu} */
function pvTake(a,plates){if(!a)return;(a.plates||[]).forEach(function(p){var v=plates&&plates[String(p.index)];if(v)p.pv=v})}
function pvHas(p){var m=p&&p.pv&&p.pv.lit&&PV.m[p.index+"|"+p.pv.lit.length];return!!(p&&p.pv&&p.pv.lit)&&!(m&&m.st==3)}
/* image a montrer pour la plaque p : tout de suite ce qui est pret (sinon la vignette telle quelle), le reste se
   prepare en arriere-plan puis pvDone() remet les images a jour */
function pvUrl(a,p,cols){if(!pvHas(p))return p.thumb||"";var tok=String(a.token||""),key=p.index+"|"+p.pv.lit.length;
 if(PV.tok!==tok){PV.tok=tok;PV.m={};PV.q=[]}
 var m=PV.m[key];if(!m){m=PV.m[key]={st:0,urls:{},last:""};pvStart(m,a,p)}
 if(m.st!=2)return p.pv.lit;
 var nw=cols?pvNew(a,p,cols):null,sig=pvSig(nw);if(!sig)return m.orig;
 if(m.urls[sig])return m.last=m.urls[sig];
 m.want=sig;m.nw=nw;if(PV.q.indexOf(m)<0)PV.q.push(m);pvRun();return m.last||m.orig}
function pvStart(m,a,p){var olds=pvOlds(a,p),n=p.pv.flat?2:1,got={},tok=PV.tok;m.st=1;
 function fail(){if(m.st==3)return;m.st=3;if(PV.tok===tok&&typeof pvDone=="function")pvDone(true)}
 function one(k,url){var im=new Image();im.onload=function(){got[k]=im;if(--n==0)done()};im.onerror=fail;im.src=url}
 function done(){if(PV.tok!==tok||m.st==3)return;try{var L=got.lit,w=L.naturalWidth,h=L.naturalHeight;m.d=pvPrep(pvPix(L,w,h),got.flat?pvPix(got.flat,w,h):null,olds,p.pv.ids||null)}catch(e){m.d=null}
  if(!m.d){fail();return}m.orig=pvPaint(m.d,{});m.st=2;if(typeof pvDone=="function")pvDone(true)}
 one("lit",p.pv.lit);if(p.pv.flat)one("flat",p.pv.flat)}
function pvRun(){if(PV.run)return;PV.run=true;setTimeout(function(){PV.run=false;var m=PV.q.shift();if(!m)return;
 if(m.want&&!m.urls[m.want]){var ks=Object.keys(m.urls);if(ks.length>24)delete m.urls[ks[0]];try{m.urls[m.want]=pvPaint(m.d,m.nw)}catch(e){m.urls[m.want]=m.orig}m.last=m.urls[m.want]}
 if(typeof pvDone=="function")pvDone();if(PV.q.length)pvRun()},0)}
/* ---- apercu des couleurs : fin ---- */
/* ---- palette (0.9.2) : debut (reprise telle quelle par le panneau de Preparer) ----
   Un clic sur une pastille de couleur ouvre d'abord une palette de couleurs courantes de filament ; le bouton
   « Personnalise… » ouvre le selecteur complet du systeme. Choisir une couleur fait comme le selecteur : la
   valeur de la pastille change et son evenement « change » part, la page fait le reste comme avant. */
var PAL=["#FFFFFF","#F7E6DE","#D1D3D5","#A6A9AA","#8E9089","#545454","#000000","#6F5034",
 "#EC008C","#F55A74","#9D2235","#C12E1F","#FF6A13","#FEC600","#F4EE2A","#E4BD68",
 "#BECF00","#00AE42","#3F8E43","#00B1B7","#0086D6","#0056B8","#0A2989","#5E43B7"];
var palEl=null,palFor=null,palPass=false;
/* la pastille peut etre redessinee pendant que la palette est ouverte : on la retrouve par ses data-… */
function palSel(inp){var a=inp.attributes,k="input.pick";for(var i=0;i<a.length;i++)if(/^data-/.test(a[i].name))k+="["+a[i].name+'="'+String(a[i].value).replace(/["\\]/g,"")+'"]';return k}
function palLive(){if(!palFor)return null;return document.contains(palFor.el)?palFor.el:document.querySelector(palFor.sel)}
/* retour a la pastille (redessinee ou non) ; une seconde fois plus tard seulement si rien d'autre n'a pris la main */
function palFocus(sel){function f(){var i=document.querySelector(sel);if(i&&document.activeElement!==i)try{i.focus({preventScroll:true})}catch(e){}}f();
 setTimeout(function(){var a=document.activeElement;if(!palEl&&(!a||a===document.body))f()},0)}
function palClose(back){if(!palEl)return;var sel=palFor&&palFor.sel;palEl.remove();palEl=null;palFor=null;if(back&&sel)palFocus(sel)}
function palSet(c){var i=palLive(),sel=palFor&&palFor.sel;palClose(false);if(!i||i.disabled)return;
 if(String(i.value).toUpperCase()!=c){i.value=c;i.dispatchEvent(new Event("input",{bubbles:true}));i.dispatchEvent(new Event("change",{bubbles:true}))}
 if(sel)palFocus(sel)}
function palCustom(){var i=palLive();palClose(false);if(!i||i.disabled)return;
 try{if(i.showPicker){i.showPicker();return}}catch(e){}
 palPass=true;try{i.click()}finally{palPass=false}}
function palOpen(inp){palClose(false);
 var cur=String(inp.value||"").toUpperCase(),d=document.createElement("div"),h='<div class="palg">';
 d.className="pal";d.setAttribute("role","dialog");d.setAttribute("aria-label",inp.getAttribute("aria-label")||inp.title||"");
 PAL.forEach(function(c){var on=c==cur;h+='<button type="button" class="palc'+(on?' on':'')+'" data-c="'+c+'" style="background:'+c+'" title="'+c+'" aria-label="'+c+'" aria-pressed="'+on+'"></button>'});
 d.innerHTML=h+'</div><button type="button" class="palx"><i></i><span></span></button>';
 d.querySelector(".palx span").textContent=t("pal_custom");
 d.addEventListener("mousedown",function(e){if(!(e.target.closest&&e.target.closest("button")))e.preventDefault()});
 d.addEventListener("click",function(e){var b=e.target.closest&&e.target.closest("button");if(!b)return;if(b.classList.contains("palx"))palCustom();else palSet(b.getAttribute("data-c"))});
 d.addEventListener("focusout",function(){setTimeout(function(){if(palEl===d&&!d.contains(document.activeElement)&&document.hasFocus())palClose(false)},0)});
 document.body.appendChild(d);palEl=d;palFor={el:inp,sel:palSel(inp)};
 var r=inp.getBoundingClientRect(),w=d.offsetWidth,hh=d.offsetHeight,de=document.documentElement,vw=de.clientWidth,vh=de.clientHeight,
  x=Math.max(6,Math.min(r.left-9,vw-w-6)),y=r.bottom+7;
 if(y+hh>vh-6&&r.top-hh-7>=6)y=r.top-hh-7;y=Math.max(6,Math.min(y,vh-hh-6));
 d.style.left=Math.round(x)+"px";d.style.top=Math.round(y)+"px";
 var f=d.querySelector(".palc.on")||d.querySelector(".palc");try{f.focus({preventScroll:true})}catch(e){}}
/* le clic sur une pastille ouvre la palette au lieu du selecteur (sauf pour « Personnalise… ») */
document.addEventListener("click",function(e){var el=e.target;
 if(palEl&&palEl.contains(el))return;
 if(el&&el.matches&&el.matches("input.pick")){if(palPass)return;e.preventDefault();e.stopPropagation();
  if(palEl&&palLive()===el){palClose(true);return}if(!el.disabled)palOpen(el);return}
 if(palEl)palClose(false)},true);
window.addEventListener("keydown",function(e){if(!palEl)return;
 if(e.key=="Escape"){e.preventDefault();e.stopPropagation();palClose(true);return}
 var bs=[].slice.call(palEl.querySelectorAll(".palc")),k=bs.indexOf(document.activeElement),
  m={ArrowLeft:-1,ArrowRight:1,ArrowUp:-8,ArrowDown:8}[e.key];
 if(m==null)return;var x=palEl.querySelector(".palx");e.preventDefault();e.stopPropagation();
 if(k<0){if(document.activeElement===x&&e.key=="ArrowUp")bs[bs.length-1].focus();return}
 var n=k+m;if(n>=0&&n<bs.length)bs[n].focus();else if(e.key=="ArrowDown")x.focus()},true);
window.addEventListener("resize",function(){palClose(false)});
document.addEventListener("scroll",function(e){if(palEl&&!palEl.contains(e.target))palClose(false)},true);
/* ---- palette : fin ---- */
/* ---- melange (0.10.0) : debut (reprise telle quelle par le panneau de Preparer) ----
   « Melange » sur une couleur du modele : la faire avec 2 ou 3 de tes filaments, en couches qui alternent (les
   filaments melanges d'OrcaSlicer 2.5, memes reglages que sa fenetre). */
var MIXC=[8.709548448573147e-12,1.2792695084835988e-09,-2.0686547431633292e-09,1.0578330835477154,-0.008021192096633597,-0.07887056514454707,0.013590595445277484,0.8712679751384225,0.10489876041070494,-0.041645202609976825,0.01754653815964341,1.0022459470293155,0.04503213166612118,-0.07114091554276289,0.003912323007789027,0.017667550785192245,-0.13270927611603664,0.06369352705895098,-0.0523434830565911,0.03776817390125217,-0.020869114508750418,-0.002337225565202248,-0.0015754261146269214,-0.003051586284524788,-0.000887678609044813,0.0003831943888377347,0.0013777921244252308,-0.00211519042076832,0.0005823373625157354,0.00022405510894120482,0.0004615451255636119,0.0007728694517079159,-0.0011080063014334688,0.0010593748415734588,-0.0003144486817328422,-0.001751291824461981,0.0014904568901636306,-0.0002092208601016741,0.0005931003389081877,-0.0003512466562938527,-0.0008207430174853943,0.0005718540644808029,-0.9182046436295813,-0.22778812270277315,0.06399807930227906,9.242434913775237e-05,0.0007328413323814954,-0.0015521971841510945,0.000713695056804218,-8.464676218796857e-05,0.0006502029474425057,0.0016664086474748598,-0.00012449236277121652,0.0002682365023461564,-0.0007202536448605275,0.0007814342203841573,0.0011266108900736137,-6.830333343652382e-05,0.0007277426271594908,-0.0017804884383520458,-0.03134315719933166,-0.8576040348456503,-0.25722592065627686,-6.478672005958983e-05,-0.0011668898257245766,0.0011417451175026003,-0.0005007139256133243,-0.0006875980821113235,0.0006205980698804402,-8.56716727659589e-05,0.0009744787865935594,-0.0016589283840513951,0.0006534684787501583,0.0007516620006725167,-0.0006731963262988566,-0.044253901100010394,-0.020196535969735023,-0.9946634937613144,-0.0007391073953924031,0.000528870828612477,0.0010094718386023454,-0.002065773009337632,0.000960215813758718,-0.0003279938881808194,0.00034778328063837755,0.0008418243168507057,-0.000887458944147931,1.209605517095879,-0.07076608180598139,-0.008563328060089465,0.00021111650931893527,0.0007684908469941718,-0.0016322899549154242,0.0006476980753565161,-0.0004205891292680729,0.001183540013006149,-0.02787959452538487,1.2219920100030455,-0.20738307585884774,-5.3245738668067735e-05,-0.0009580273203157907,0.0009896673096490387,-0.09039324263062898,-0.04009692321870647,1.2628561118212007,-0.0021945363074032287,-0.0012189319004942262,-0.0019229336809308542,1.729508454159645e-06,-8.939525115601518e-09,-6.1487490064134065e-06,8.02644554976327e-06,-6.425437417234873e-06,-6.071034192279071e-06,3.2030755275531952e-06,-4.835337430934665e-06,9.135637641134731e-07,-2.1810580406751018e-06,6.195955525984363e-07,5.2139285538176094e-06,-2.4331012360434556e-06,2.172018134344658e-06,1.9409887424236272e-07,-1.5629367206525246e-06,3.952560118181104e-06,1.6879296207920197e-06,-0.0013756729525212785,0.0003597460719872621,7.389271390001573e-05,4.278220041372197e-06,-8.801874799676585e-07,2.2945313189141198e-06,7.687589379643325e-06,2.4090941058555783e-07,4.693512340708545e-06,-2.8716670994431703e-06,7.602239029011427e-07,4.57864913314468e-06,-4.012951402676546e-06,2.659292758883765e-06,-2.3657506781956522e-06,2.326930305139108e-07,2.288143967698903e-06,1.8352610769989397e-07,-0.0021821392701128726,0.0016501308392036786,0.0002319929988473231,-7.708297646936979e-06,4.2388884124067334e-07,7.300183220029441e-06,-1.2311132945291153e-06,1.5007652971891008e-06,-1.911397449282093e-06,-1.6887275643348576e-06,1.0325423682469798e-06,-1.7208110816360755e-06,1.6427692819970946e-06,-4.963502195532311e-07,-1.463493851856703e-06,0.0011273176705784368,0.0005031042811484452,0.00136398977654309,-1.054496095180893e-06,-4.069521153090075e-07,3.530624413794828e-06,-1.9874592382257417e-06,4.980219436932082e-07,3.926450613702184e-06,-1.555693779770051e-07,-4.0026285648409304e-07,-2.496091223970487e-06,0.0021800502283092467,-4.1027505706483544e-05,-0.00025977631183675995,5.413374398275522e-07,-1.8860393252860715e-06,-2.0642860615247005e-06,-6.032437998071405e-06,-3.7506786446450202e-06,-3.0570277685104674e-06,0.00230038011634901,-0.0013258116186125964,-0.001076800968991884,4.467738779105569e-06,1.8500840852852477e-08,-2.728513575702817e-06,-0.001491776365130493,-0.00019142673965417666,-0.001712063843327532,0.023166132558923774,0.22654053856306355,0.054233033704626614,-1.4056305996310026e-06,-4.505518062949011e-06,8.875428948326713e-06,-1.6678091645239146e-06,4.120654348811715e-06,-3.558650357768367e-06,2.715366220519544e-07,-3.085648589265847e-06,-1.5216436366240205e-06,2.6665963202728016e-06,-1.1943668689507348e-06,-3.257383062792857e-06,-1.436662823463275e-06,-2.519234736236397e-06,5.212051203441759e-06,0.0002829545224696122,-0.0015914745471000897,0.001276857739781671,-3.994712402942413e-06,9.973237723257672e-08,-5.281968232614953e-06,-6.39858432699425e-06,-4.598978644405069e-06,-2.397361497857159e-06,2.894574201064981e-06,-3.1042751214948976e-06,9.755532214376916e-07,-8.965182597200916e-07,-5.539966944619144e-06,1.0373396403223767e-05,0.0008821304971688759,-0.0023361840210556237,0.0013510041064124438,-2.1408852102968584e-06,2.590054103603881e-06,-9.787131715049274e-08,-4.506683370715525e-06,3.58808570076458e-06,-1.5615934900754108e-06,-1.5234510124424727e-06,2.2106676879195958e-06,-2.1955589854724678e-06,0.0020733404207476836,-0.0015633349848932952,-0.0005537629403641418,2.221517481344401e-06,-4.7472993890042975e-07,-3.467441503046849e-06,2.953890092211725e-06,-2.9631202344568633e-06,-9.003850683086956e-07,-0.0006477808483486208,0.002387722633985743,-0.000893908589731968,9.695015676450258e-07,2.4143220587295733e-06,5.569082910938938e-07,-0.0006333920661852476,0.002386138442672411,-0.0010538372563726147,0.06762501356163768,-0.055779957915145485,0.18339365237466657,3.5398689426612007e-06,5.929967171025021e-06,-7.323785361564028e-06,5.696671933624539e-06,1.2021920190870522e-06,-4.566638059562769e-06,7.114942182952222e-07,2.9306985835913114e-06,1.2321083973226843e-07,-3.4191789374179993e-06,-1.4743529177696675e-06,1.0739735437081954e-06,0.0007309318827342547,0.0011543314909464488,-0.0024002698256901972,-1.2278085990743287e-06,2.292879080840278e-06,1.8427075464087783e-06,7.715791400806152e-07,2.923781226159432e-06,-1.918009354864164e-07,-3.761072799035592e-07,-1.8315974346148987e-06,8.170896559842045e-07,-0.0011083088243005806,-0.0005109080795493393,-0.001778351762351517,-1.268397817436994e-06,-2.869422520064484e-06,4.47464983859263e-06,-1.4451871628469448e-06,-7.0336063552800445e-06,1.0489810951325867e-05,-0.0004986878880074605,0.0018699018075256726,-0.001243410181567701,-2.904798013327048e-06,-9.242722691107062e-07,7.563542220451192e-07,-0.0011645153400829415,-0.0023421680182785227,0.004914792646724473,-0.0770970926241259,0.09358555739007744,0.1506238071588469,1.1403990530754748e-06,-1.8066423518238884e-07,-5.155274413170749e-06,7.505595876974164e-06,-6.239820346867807e-06,-5.012451980641267e-06,2.378409548893859e-06,-4.15663063190342e-06,1.931188294296976e-06,-0.0015490304811095078,0.0002658321944442631,0.0005344015204449139,4.000406345071837e-06,-2.4396547469427744e-06,2.8868325141328394e-06,7.723019161604006e-06,-9.543002756254955e-07,5.50777546561021e-06,-0.0022810312659357437,0.0010265834100970607,0.0012201056746417261,-6.328180260022076e-06,9.830882092003342e-07,5.243168083434585e-06,0.0013717566077939558,0.00040118871572131394,0.0007593701992452766,-0.3331846948479176,0.07828462258231952,-0.09942700542630781,-1.7010877090932464e-06,-5.107498317344383e-06,9.802674828800206e-06,-1.793013654190559e-06,4.448396733085615e-06,-3.838374220726387e-06,0.00017191169290448337,-0.0015607748034104443,0.0013072511557901758,-3.5576393867912948e-06,1.205589662075894e-06,-5.943401146242533e-06,0.0010232545353764818,-0.0015264096076280137,0.00031097311785669254,0.003818428732958201,-0.3021148844534677,0.27826458714245667,3.4612349872620296e-06,5.059291871032084e-06,-6.85764673719752e-06,0.0004472283534899323,0.0009606722177984158,-0.0021938275801053108,0.2227118331242988,-0.041414199516280246,-0.427998216564745,-0.0017827115181704878,-0.0009810391113714643,-0.0013751301184155317,3.3530539456094743e-10,-1.267107516134125e-09,3.5424868594091663e-09,-9.269174233716981e-09,6.211909125974913e-09,1.8694225223381267e-08,-1.5668769615118094e-09,-5.443157313766989e-09,1.9382297433701012e-09,7.528977163939743e-10,-3.489231681363947e-10,-5.942177860873699e-10,2.521168551705699e-10,-2.482169039752513e-09,1.0169900130363452e-09,3.7221557745714673e-09,4.519103147249126e-10,-6.153616394222183e-09,-2.6208881666670014e-07,3.2363108668301017e-07,8.853028527228829e-07,-1.3053731984236094e-08,1.468085886191517e-08,2.67574040702101e-09,-1.2399132762186404e-08,2.6129834906907234e-08,-4.589193073733372e-09,5.030792449289834e-09,-6.737831195757771e-10,-1.139358718482697e-08,9.090657851484885e-09,-1.0430405400496667e-08,-3.2312381381682798e-09,9.556279101374798e-10,-1.4112956359113582e-08,-1.7559440013137362e-09,-1.0554966943694677e-07,8.472840961948119e-08,6.707618800914916e-07,-5.920793300084881e-10,6.317021183921412e-09,-4.515344487199258e-09,-1.0403397032732187e-09,4.6777548501353294e-09,2.793485047447586e-09,5.3875810895887e-09,-9.553806995521441e-09,6.16488249338687e-11,1.1205740918507345e-09,-3.0064518374839366e-09,-2.149406375107077e-09,-6.270046819349673e-07,8.591597864029401e-07,2.7319253766838747e-07,7.367841892147453e-10,-8.127619688380605e-10,-2.4322656458353187e-09,1.2554612349724437e-09,-6.986096146022192e-10,-5.298948127507863e-09,-8.883514757140887e-10,1.3713256502567717e-09,1.92497813869541e-09,6.109926373263491e-07,-6.134963673682173e-07,-2.19901889726877e-06,-8.59090437677068e-11,2.727727321794049e-09,1.5455403901132314e-09,-4.587989155258043e-10,4.543848519666938e-09,3.6318935081602888e-09,9.931157869333407e-08,1.6370086224504893e-07,-1.7139793740024445e-07,-1.6298536131831298e-09,-3.107621264486493e-09,1.7619349555741959e-09,6.272077375645696e-07,-1.4934305236500493e-06,8.161688701095737e-08,0.0014251873838024417,-0.0003475318915831863,-0.0002986618388005599,8.981572541255645e-09,-8.24242643235329e-09,-5.347697302343635e-09,-2.177769994893275e-08,-4.471411074735698e-09,-1.102185170909209e-08,3.196145098582903e-09,-3.328611837549733e-09,9.920167465260477e-11,-2.916603930591677e-09,5.598290997443911e-09,1.700806856463899e-09,1.2247952417901442e-09,9.207376833186842e-09,-1.1061875720974612e-10,7.705945875488823e-09,-1.3326744689866766e-06,4.5281267530873637e-07,9.460806429939517e-09,-1.9548324903251313e-08,-1.235926946202559e-08,-2.023300943454487e-09,1.1819853429351213e-10,2.347467761842914e-09,4.008399404065166e-09,-4.8071673031113704e-09,5.258024571297426e-09,-2.531152024087824e-09,2.0556317759101717e-10,5.460032703741291e-09,3.248413199720282e-08,-1.2428470583972055e-06,4.973265498630156e-07,1.3772966100944473e-09,-1.679039837720886e-09,-5.6208374898947255e-09,-3.532569375908068e-10,4.49320892992322e-09,-4.023004866737789e-09,2.4897647554755764e-09,-6.972563665330611e-09,1.4318508462229929e-09,-4.386172993385562e-09,9.450812488268111e-08,-2.9119746058556273e-07,3.2442910302687977e-09,-1.7164794360174929e-09,2.71076100455403e-09,3.869332351053023e-09,-2.8262815698898436e-09,8.244557564429655e-09,-7.466140683233535e-07,1.2769634052966529e-06,6.884130348333226e-07,-5.781186834807883e-09,1.3431900591776014e-09,-1.158988738314548e-09,4.4268697267126067e-07,6.418105887673418e-07,-1.1605840534271994e-08,0.002243991927882317,-0.0013512933647788817,-0.0007399442444982368,7.47869199901885e-09,-2.6876261216557396e-09,-7.415847880221094e-09,1.8086730828315023e-09,-2.21500551234044e-09,1.869957688693802e-09,-5.0551482930205616e-09,4.740487065391097e-09,2.529989939770161e-09,1.3244196711559297e-09,5.703392466638313e-09,7.134483004378467e-10,1.1976747529294021e-06,6.724452275828116e-07,-1.9750031960584155e-06,-1.706123992084585e-09,1.0714512055365333e-09,1.7322588224955027e-09,1.1536912744580796e-09,-5.803629965495105e-09,9.335156536671718e-10,3.3869274052023e-09,3.725310136759585e-09,-3.1806275668788686e-09,1.1478765378023642e-06,-1.8491720131962237e-06,-2.448342869207365e-07,1.4555892879908328e-09,1.1272008326734806e-09,9.009405443904939e-10,2.096540011042869e-09,4.929134225784004e-09,3.0493807479103907e-10,3.5403362321374116e-07,1.0725951669121386e-06,-6.030272059875247e-07,-2.7203823915744607e-09,-1.6007014394525676e-09,6.038538558073014e-10,-2.0323566248523807e-06,-1.0315196283426035e-06,1.9963791862845706e-06,-0.001262611750774932,-0.0004985039885064849,-0.001038758596191436,6.431827292985304e-10,8.01776645076302e-10,-1.8358979475552317e-09,4.01805119037979e-09,-5.636735522784875e-10,-1.091026506638837e-08,-1.4864896119570759e-09,5.010678615080533e-09,2.9913278104531926e-09,-8.914047548245346e-07,7.491639685816348e-07,2.125422151831244e-06,2.3864257445160852e-09,-3.476058108020652e-09,3.869355669205987e-10,-2.8003198648818284e-09,-4.251604276972465e-11,2.241829218790903e-09,-1.2699135781835125e-07,-1.4534828456883465e-07,5.687925332268154e-07,1.3922722974513135e-09,-1.8484957869935315e-09,2.249672581902673e-09,-1.1546250032849759e-06,1.8434759076176109e-06,3.6491871665449496e-07,-0.00209357112083412,1.6082040030140487e-05,0.00022741811700865595,-1.044848033787682e-08,4.8604355817882805e-09,2.0099658812333665e-09,1.4404097192777243e-08,1.4222301530919523e-09,1.997789746133183e-09,-1.624145741663946e-07,-1.3197678533956184e-06,4.439180845070001e-07,3.730619438369054e-09,1.000368224368664e-08,-1.0545097711700535e-09,-2.0655193297153956e-07,-9.721679712354622e-07,4.288619043007688e-07,-0.002160518140144253,0.0014878048850711881,0.0007799403974199779,-4.8054420442866785e-09,-1.0987077359025932e-09,6.588769919848442e-09,1.3157504569205614e-06,4.324307644811313e-07,-1.552550905415187e-06,0.001288239756402156,0.00040452128344026814,0.0017618698414188225,-0.10976725109399144,-0.049411220583834764,-0.05431029781643068,7.936912238548643e-10,1.5463951119620845e-08,-1.715183034489698e-08,2.5652384383345606e-09,-2.3104739232948646e-09,-4.297581333986486e-09,-9.877259010693251e-09,4.281273752182457e-09,2.02888056355377e-09,3.2176217246160377e-10,-5.829375052113228e-09,3.88293127512318e-09,1.632506102522413e-09,-7.021617051683471e-09,3.4659249203289333e-09,-1.4427211768308634e-07,-4.4040851098891415e-07,5.927464088728573e-07,2.7196146723529324e-09,-1.4746666863324487e-08,2.8963745263288487e-08,1.476377124763964e-08,1.1640678178326258e-09,2.0490454055721585e-09,-5.537098078656211e-09,7.055122860921692e-09,1.5615911480582056e-09,5.292686497404553e-09,2.10616986628942e-08,-3.032190044882643e-08,1.7997889069365502e-07,7.950853991326931e-07,-4.783665676078019e-07,-4.0384739389415225e-10,2.9035708559721485e-09,1.1299216562399295e-09,2.990318714868323e-09,-1.3795187978060675e-09,2.410482639880751e-09,1.2688235739855003e-09,1.3063146710179385e-09,7.995742401512018e-10,-1.4116956256748914e-08,1.2714895571319836e-06,-2.8938643970716216e-07,-2.6879441519800373e-09,8.736734044556549e-10,2.895573822381259e-09,-4.902644373805387e-09,1.8920724431659153e-09,2.2539346500316526e-09,-3.5827465466597985e-08,2.9138664652938323e-07,-4.98477764412919e-08,1.6572216585131194e-09,-1.1167374386333861e-09,-4.141311626959521e-09,-1.4775128062693987e-07,-2.4147186500084877e-07,-8.535523500496911e-07,-0.0002243529575835778,0.001609002735242847,-0.0013226075354959362,2.054976439014311e-09,1.3870298271045911e-08,-3.098875166890336e-09,3.3977049194999775e-09,9.41613393506957e-09,-7.098447385445183e-10,7.862096876309899e-10,1.935568372246621e-10,-6.586309303502347e-09,-6.868411811522535e-10,-5.571941491533394e-09,1.412141091561292e-09,2.5951607415808375e-07,1.3070318125541977e-06,-4.0245478419298486e-07,-5.794252022628399e-10,4.0507176085613494e-09,3.0238498510692935e-09,4.006779248666437e-09,-2.2561461171521913e-09,7.528190432148918e-09,2.34003759425061e-09,5.274622585926814e-09,-2.0572385461825604e-10,2.2934017476772262e-07,1.055078685744358e-06,-4.4590484496453975e-07,-3.916342458665234e-09,1.078499317630488e-09,1.8554268677029029e-09,-6.621665132877652e-09,3.863550188110132e-09,-1.878617011952244e-09,1.3211224084846984e-07,4.393396458614307e-08,-1.5938459898348634e-06,2.0248846210879634e-09,-1.4842711226759064e-09,-4.320554858328052e-09,-4.277015400455664e-07,-1.4622944339128321e-06,-2.3818636943340188e-07,-0.0009867445093687402,0.0019110409507060683,-0.0008177748434059867,2.0689182311794951e-10,-2.640609425563767e-09,1.8641936605501286e-09,8.337856349793782e-09,-1.0069717143457169e-08,-2.8410666458311695e-09,5.070579386923235e-09,-9.56246298811081e-09,-6.333999991170458e-11,-6.788083571629411e-08,-2.2161294184518468e-07,9.420316249980631e-08,-3.043000650071459e-09,5.641202310835425e-09,1.6571860689262863e-09,3.762406428076126e-09,-4.589414074468445e-09,5.061625008018211e-09,7.251498853541594e-07,-1.181497590759667e-06,-6.824063472771202e-07,-4.843581286051446e-09,4.5689304683377285e-09,2.6704433109259185e-09,-2.549397379869589e-07,-1.0610622865874636e-06,5.040133867900698e-07,-0.0021709746887250973,0.001416244001873136,0.0008113056057798996,2.2463533116967582e-10,-6.021441845138753e-09,4.158278783805702e-09,-4.554082583263508e-09,6.2031915437632534e-09,2.087608218237502e-09,2.1087185386736707e-07,-4.29346688506603e-07,1.1568362384348219e-07,1.0073207268312956e-09,3.8826775128342206e-11,-6.737986266158735e-09,5.345066278472643e-09,-8.012628199827176e-08,1.608888462262259e-06,0.000583419066552946,-0.0023647409484855155,0.0008793738656882879,-4.851587465104501e-10,-6.7878962450862446e-09,4.953856491685116e-09,3.474851422713421e-07,5.609447921014685e-07,-4.3588791068249755e-07,0.0005758249109198924,-0.002186185544136324,0.0012273649822453817,-0.025183888319570722,-0.08234877742843552,0.03336588317238066,-8.701675296984845e-09,-1.3708021950192828e-08,1.8072822877135408e-08,-4.671115716448071e-09,-2.7204100812305843e-09,7.066488838525231e-09,7.261832219061727e-10,-6.778163391674141e-09,4.528832326516907e-09,5.2885230222843305e-09,6.471610053404575e-09,-8.67298467766009e-09,-2.2546551936564185e-07,-6.460575852212935e-07,3.4815114340058795e-07,-1.3005102550422976e-09,-3.2506228889173094e-09,2.0177567949808406e-09,-5.127248098313331e-09,9.339025776669563e-10,-6.963273534166259e-10,-3.108109408733739e-09,-7.497565346348267e-10,6.873571850585236e-10,-1.52109221995822e-06,-4.229087679254173e-07,1.3862966756830741e-06,1.429553170284592e-09,-7.029684612192e-10,-3.816171600945495e-09,2.5370740092123256e-09,-1.607276228776655e-09,-4.187653668275004e-09,-2.147507389485548e-07,-6.405542769538641e-07,3.761285319939245e-07,3.830732148157878e-09,4.502962898389473e-10,2.295231948945542e-09,4.763407285557353e-07,6.832356130373474e-07,-4.722053956462968e-07,-0.0006106519961763476,-0.001067904999340573,0.0022908349665586784,3.954978233799977e-09,1.3823692815440047e-09,-6.2621882054858524e-09,1.1190493670598656e-09,-1.378699463622235e-08,-9.340497836990425e-10,1.2549924641169774e-09,-2.7363545318515037e-09,-2.9150686474063714e-09,-3.5988292400659927e-07,1.3251137373289541e-06,-1.5511020706390766e-07,1.0706849851160882e-09,8.92087770321126e-09,2.6282652443310184e-10,-2.6931654684148043e-09,9.611382800756019e-10,5.199469771399734e-09,-5.925635797009166e-07,-1.0507133953929423e-06,1.5624996460225637e-07,1.3219818018050944e-09,5.160879612553515e-09,8.463395262392481e-10,2.073232200083819e-06,1.0230926744633252e-06,-2.076615227261658e-06,0.001314023668463894,0.00037822979281336606,0.0017749679393275874,8.593014286240042e-10,-6.830717075301251e-09,3.3624968087675455e-09,5.273104244918336e-09,2.0999908506569298e-08,-3.1045994580702896e-08,-8.88666080375855e-08,4.60897593930476e-07,7.415765753866765e-07,-4.855406632309212e-10,-5.582434389750368e-09,7.404508117758724e-10,4.0314111722505874e-07,1.5203553163922745e-06,9.062065148973675e-08,0.0005610756299156205,-0.0020584790562876505,0.0011284981749290943,5.112165413212466e-09,7.262929202500601e-09,-8.971457410300587e-09,-4.2621168891421313e-07,-7.033666082102707e-07,6.279955858667918e-07,0.0011530905294398265,0.0023447431884415196,-0.004918567485074754,0.10110442779958896,-0.0422361682938473,-0.1887500075385522,3.947383322988607e-10,-7.813723973404407e-10,4.068157172243403e-09,-8.614839286380516e-09,5.374271805358433e-09,1.8173810442667637e-08,-8.480112688447061e-10,-5.338031433543833e-09,2.9970395349493417e-10,3.8915409940809206e-07,-2.4416631126851496e-07,-8.032403711350639e-07,-1.2024953643940961e-08,1.4890893192121002e-08,1.882925731999663e-09,-1.1640128916301506e-08,2.578664229369032e-08,-5.270223993325551e-09,1.3706539991192868e-07,2.1649440610236118e-08,-7.639245576621795e-07,-6.947541613191999e-10,6.650386213946646e-09,-4.317796453712219e-09,4.725421555926146e-07,-7.585469868867829e-07,-2.359134179258371e-07,0.0014613381731211324,-0.000325193103208258,-0.00030662518125499174,9.357940826725932e-09,-7.929235740222751e-09,-5.414262427283489e-09,-2.1527923915742875e-08,-4.167543390248829e-09,-1.1289648299550592e-08,2.606453698705824e-10,1.4461607112726312e-06,-3.6333405379999906e-07,9.171057413492889e-09,-2.0229523365472568e-08,-1.2000295687708551e-08,-1.2775922622609848e-07,1.2819377179112447e-06,-5.830978275223053e-07,0.0022688079186991943,-0.001340428500800924,-0.0007650920512857048,7.033740367923258e-09,-2.535089582700323e-09,-7.661329987085352e-09,-9.719787221890153e-07,-5.578365124547791e-07,1.96329328074063e-06,-0.0012611514081130434,-0.00048179207461770463,-0.001068032725378974,0.1194195648638855,0.05077667389018409,0.048764209032092595,1.1409041489329752e-09,1.5607343376022875e-08,-1.7805468407842973e-08,3.0328513034305615e-09,-1.5861533753103174e-09,-4.949283941013682e-09,2.644832802498401e-07,2.971553962916604e-07,-5.416080850950342e-07,2.6875755232413923e-09,-1.4140090764946933e-08,2.9325579672945246e-08,-2.1109461758456183e-07,-6.563556955527933e-07,3.721803216866215e-07,-0.0002550734523710796,0.0015794385931748882,-0.0012915448494093824,1.4004926662813943e-09,1.407470806569222e-08,-2.5879202183998196e-09,-2.1233036268109018e-07,-1.3052273322381597e-06,5.844176232533416e-07,-0.0009331448499096764,0.0019030557596215255,-0.0008355644179837264,0.018162480520140696,0.06849111749698195,-0.02282918825225204,-8.252312999612599e-09,-1.4022751959608115e-08,1.788095299257164e-08,1.9068949153044912e-07,7.010577360022641e-07,-4.264306292522946e-07,-0.0005851468398374999,-0.0010731121564954605,0.0023198689022273034,-0.10596239707388652,0.05515321313604108,0.18754264890945122,-0.0013749937082359952,-0.0008496194092423634,-0.0011818035670915995],MIXI=[-1.2920877240014619,6.622519528666359,-0.13590898468396517];
/* melangeur de couleurs : le meme calcul qu'OrcaSlicer 2.5 (FilamentMixerModel.hpp, polynome de degre 4 a 7 entrees,
   MIT, (c) 2026 Justin Hayes ; coefficients repris tels quels). MIXP : puissances de chaque terme, dans l'ordre de
   scikit-learn (degre 0 a 4, combinaisons avec remise des 7 entrees). */
var MIXP=(function(){var out=[];function rec(d,start,v){if(!d){out.push(v.slice());return}for(var j=start;j<7;j++){v[j]++;rec(d-1,j,v);v[j]--}}
 for(var d=0;d<=4;d++)rec(d,0,[0,0,0,0,0,0,0]);return out})();
function mixF(x){return Math.fround(x)}
/* filament_mixer::lerp : a et b en [r,g,b] (0-255), t = part de b (0 a 1) */
function mixLerp(a,b,t){t=mixF(t);if(t<=0)return a.slice();if(t>=1)return b.slice();
 var x=[a[0],a[1],a[2],b[0],b[1],b[2],t],f=new Array(MIXP.length),out=[0,0,0];
 for(var i=0;i<MIXP.length;i++){var val=1,pw=MIXP[i];for(var j=0;j<7;j++){var e=pw[j];if(e){var p=1;for(var k=0;k<e;k++)p*=x[j];val*=p}}f[i]=val}
 for(var c=0;c<3;c++){var s=MIXI[c];for(var i=0;i<MIXP.length;i++)s+=f[i]*MIXC[i*3+c];var v=Math.trunc(s);out[c]=v<0?0:v>255?255:v}
 return out}
function mixRgb(h){h=String(h||"").replace("#","");if(!/^[0-9a-fA-F]{6}/.test(h))return[128,128,128];return[parseInt(h.substr(0,2),16),parseInt(h.substr(2,2),16),parseInt(h.substr(4,2),16)]}
function mixHexOf(c){return"#"+c.map(function(v){return("0"+v.toString(16)).slice(-2)}).join("").toUpperCase()}
/* blend_color_multi : couleurs ajoutees une a une, chacune avec sa part du total */
function mixHex(cols,w){if(!cols.length)return"#000000";if(cols.length==1)return mixHexOf(mixRgb(cols[0]));
 var c=[128,128,128],acc=0;for(var i=0;i<cols.length&&i<w.length;i++){if(!(w[i]>0))continue;var ci=mixRgb(cols[i]);
  if(!acc){c=ci;acc=w[i]}else{var nt=acc+w[i];c=mixLerp(c,ci,mixF(w[i])/mixF(nt));acc=nt}}
 return acc?mixHexOf(c):"#000000"}
/* distance de deux couleurs (Lab, comme le plugin) pour ranger les melanges conseilles */
function mixLab(h){var c=mixRgb(h).map(function(v){v/=255;return v>0.04045?Math.pow((v+0.055)/1.055,2.4):v/12.92});
 var x=(c[0]*0.4124+c[1]*0.3576+c[2]*0.1805)/0.95047,y=c[0]*0.2126+c[1]*0.7152+c[2]*0.0722,z=(c[0]*0.0193+c[1]*0.1192+c[2]*0.9505)/1.08883;
 function f(t){return t>0.008856?Math.cbrt(t):7.787*t+16/116}return[116*f(y)-16,500*(f(x)-f(y)),200*(f(y)-f(z))]}
function mixDist(a,b){var p=mixLab(a),q=mixLab(b);return Math.sqrt(Math.pow(p[0]-q[0],2)+Math.pow(p[1]-q[1],2)+Math.pow(p[2]-q[2],2))}
/* degrade : courbe « progression en Z -> part du premier filament », comme Orca (FilamentMixer.cpp) : points x,y
   (y entre 0,1 et 0,9), tangentes PCHIP sauf celles donnees ; texte « x,y|x,y » ou « x,y,m_in,m_out » (4 decimales) */
var MIX_LO=0.1,MIX_HI=0.9;
function mixCurve(s){var pts=[];String(s||"").split("|").forEach(function(seg){if(!seg)return;var f=seg.split(",");if(f.length!=2&&f.length!=4)return;
  var x=parseFloat(f[0]),y=parseFloat(f[1]);if(!isFinite(x)||!isFinite(y))return;
  var tg=function(v){if(v==null||v===""||/^nan$/i.test(v))return NaN;var n=parseFloat(v);return isFinite(n)?n:NaN};
  pts.push({x:Math.max(0,Math.min(1,x)),y:Math.max(MIX_LO,Math.min(MIX_HI,y)),mi:f.length==4?tg(f[2]):NaN,mo:f.length==4?tg(f[3]):NaN})});
 if(pts.length<2)return[];return pts.sort(function(a,b){return a.x-b.x})}
function mixCurveStr(pts){return pts.map(function(p){var hi=isFinite(p.mi),ho=isFinite(p.mo);
  return p.x.toFixed(4)+","+p.y.toFixed(4)+(hi||ho?","+(hi?p.mi.toFixed(4):"")+","+(ho?p.mo.toFixed(4):""):"")}).join("|")}
function mixLine(d){return[{x:0,y:d?MIX_LO:MIX_HI,mi:NaN,mo:NaN},{x:1,y:d?MIX_HI:MIX_LO,mi:NaN,mo:NaN}]}
function mixTangents(p){var n=p.length,m=new Array(n).fill(0);if(n<2)return m;var d=[];
 for(var i=0;i+1<n;i++)d.push((p[i+1].y-p[i].y)/Math.max(1e-12,p[i+1].x-p[i].x));
 m[0]=d[0];m[n-1]=d[n-2];for(var i=1;i+1<n;i++)m[i]=0.5*(d[i-1]+d[i]);
 for(var i=0;i+1<n;i++){if(d[i]==0){m[i]=0;m[i+1]=0;continue}var a=m[i]/d[i],b=m[i+1]/d[i],s=a*a+b*b;if(s>9){var tau=3/Math.sqrt(s);m[i]=tau*a*d[i];m[i+1]=tau*b*d[i]}}return m}
function mixAt(p,t){if(p.length<2)return 0.5;if(t<=p[0].x)return p[0].y;if(t>=p[p.length-1].x)return p[p.length-1].y;var md=mixTangents(p);
 for(var i=1;i<p.length;i++){var x0=p[i-1].x,x1=p[i].x;if(t>x1)continue;var y0=p[i-1].y,y1=p[i].y,h=Math.max(1e-12,x1-x0),
  ml=isFinite(p[i-1].mo)?p[i-1].mo:md[i-1],mr=isFinite(p[i].mi)?p[i].mi:md[i],u=(t-x0)/h,u2=u*u,u3=u2*u,
  y=(2*u3-3*u2+1)*y0+(u3-2*u2+u)*h*ml+(-2*u3+3*u2)*y1+(u3-u2)*h*mr;return Math.max(MIX_LO,Math.min(MIX_HI,y))}return p[p.length-1].y}
/* couleur d'un degrade a la hauteur t (0 = bas) : part y du premier filament (sample_gradient_ramp d'Orca) */
function mixRampAt(c0,c1,p,t){var y=mixAt(p,t);return mixHex([c0,c1],[Math.round(y*10000),Math.round((1-y)*10000)])}
/* fond CSS d'une pastille : la couleur melangee, ou le degrade de bas en haut */
function mixBg(m,cols){if(!m||!cols||cols.length<2)return"#808080";
 if(m.g&&cols.length==2){var p=mixCurve(m.cv);if(!p.length)p=mixLine(m.d);var st=[];for(var i=0;i<12;i++)st.push(mixRampAt(cols[0],cols[1],p,(i+0.5)/12)+" "+Math.round((i+0.5)/12*100)+"%");
  return"linear-gradient(to top,"+st.join(",")+")"}
 return mixHex(cols,m.r)}
/* ---- lignes faites en melange (onglet et panneau) ----
   Une couleur du modele faite en melange garde ses couleurs (src) et part a la fin de la liste (Orca range les
   filaments melanges apres les vrais). mix = {c: lignes melangees (leur numero u), r: parts en % (somme 100),
   g: degrade (2 filaments), d: sens (0 = du 1er vers le 2e), pp: un degrade par piece, cv: courbe ("" = droite)}. */
var MIXU=0;
function mixId(s){return s.u||(s.u=++MIXU)}
function mixStart(f){for(var i=0;i<f.slots.length;i++)if(f.slots[i].mix)return i;return f.slots.length}
function mixPhys(f){return f.slots.filter(function(s){return!s.mix})}
/* lignes du melange de s (null s'il n'est plus valable : ligne disparue ou elle-meme melangee) */
function mixRowsOf(f,s){if(!s||!s.mix)return null;var out=[],ok=true;s.mix.c.forEach(function(k){var r=null;
  f.slots.forEach(function(x){if(!x.mix&&x.u==k)r=x});if(!r||out.indexOf(r)>=0)ok=false;else out.push(r)});
 return ok&&out.length>=2&&out.length<=3?out:null}
function mixUsers(f,s){if(!s||s.mix||!s.u)return[];return f.slots.filter(function(x){return x.mix&&x.mix.c.indexOf(s.u)>=0})}
function isComp(f,s){return mixUsers(f,s).length>0}
/* la ligne si (couleur du modele ou couleur en plus) devient un melange : free(si) libere sa place (case libre sur une
   tete, sinon rien), puis elle va a la fin ; sa couleur choisie (pick) reste, c'est celle que le melange imite */
function mixPut(f,si,res,free){var x=f.slots[si];if(!x)return;free(si);x.mix=res;f.slots.push(x)}
/* melange defait : la ligne reprend sa place (home : celle de l'analyse) et son profil (base), comme une couleur separee */
function mixOut(f,si,home,base){var x=f.slots[si];if(!x||!x.mix)return;f.slots.splice(si,1);delete x.mix;delete x.mixCol;delete x.mixBg;if(base!=null)x.base=base;
 if(x.extra){f.slots.splice(mixStart(f),0,x);return}
 var h=home==null?0:home;if(f.slots[h]&&f.slots[h].pad&&!isComp(f,f.slots[h]))f.slots[h]=x;
 else f.slots.splice(Math.min(h,f.slots.filter(function(z){return!z.extra&&!z.mix}).length),0,x)}
/* plan : numeros des filaments melanges parmi les vrais filaments (1 = le premier), parts, degrade */
function mixPlanOf(f,s){var rows=mixRowsOf(f,s);if(!rows)return null;var ph=mixPhys(f),m=s.mix,g=!!m.g&&rows.length==2;
 return{of:rows.map(function(r){return ph.indexOf(r)+1}),ratios:m.r.slice(0,rows.length),gradient:g,dir:m.d?1:0,curve:g?String(m.cv||""):"",per_part:g&&!!m.pp}}
/* plan recu -> lignes : pm[i] = melange de la ligne i du plan (ou null). false si le plan ne va pas. */
function mixLink(rows,pm){var ph=[],ok=true,seen=false;
 rows.forEach(function(r,i){if(pm[i])seen=true;else{if(seen)ok=false;ph.push(r)}});
 rows.forEach(function(r,i){var m=pm[i];if(!m)return;var of=m.of||[],c=[];if(of.length<2||of.length>3||!(r.src&&r.src.length)&&!r.extra)ok=false;
  of.forEach(function(k){var x=ph[(k|0)-1];if(!x||c.indexOf(mixId(x))>=0)ok=false;else c.push(mixId(x))});
  var rr=(m.ratios||[]).map(function(v){return Math.round(+v)||0});if(rr.length!=c.length||rr.some(function(v){return v<=0}))rr=mixEven(c.length);
  var g=!!m.gradient&&c.length==2;r.mix={c:c,r:rr,g:g,d:m.dir?1:0,pp:g&&!!m.per_part,cv:g?String(m.curve||""):""}});
 return ok}
function mixEven(n){return n==3?[33,33,34]:[50,50]}
/* nouvelle analyse du meme 3MF : chaque melange refait s'il retrouve sa couleur et ses filaments
   (couleur du modele : par sa couleur ; case libre : par sa place ; couleur en plus : par son rang) */
function mixDesc(f,x){if(x.pad)return{p:f.slots.indexOf(x)};if(x.extra)return{e:f.slots.filter(function(z){return z.extra}).indexOf(x)};return{m:x.src[0]}}
function mixFind(f,d){if(d.p!=null){var s=f.slots[d.p];return s&&s.pad&&!s.mix?s:null}if(d.e!=null)return f.slots.filter(function(z){return z.extra})[d.e]||null;
 for(var i=0;i<f.slots.length;i++){var s=f.slots[i];if(!s.pad&&!s.extra&&!s.mix&&s.src&&s.src.indexOf(d.m)>=0)return s}return null}
function mixCarry(of,f,put){var todo=[],sameEx=of&&of.slots.filter(function(z){return z.extra}).length==f.slots.filter(function(z){return z.extra}).length;
 (of&&of.slots||[]).forEach(function(os){var rows=mixRowsOf(of,os);if(!rows)return;var ds=rows.map(function(x){return mixDesc(of,x)}).concat([mixDesc(of,os)]);
  if(!sameEx&&ds.some(function(d){return d.e!=null}))return;
  var tg=os.extra?mixFind(f,mixDesc(of,os)):mixFind(f,{m:os.src[0]}),nr=rows.map(function(x){return mixFind(f,mixDesc(of,x))});
  if(!tg||nr.some(function(x,i){return!x||x===tg||nr.indexOf(x)!=i}))return;
  todo.push([tg,{c:nr.map(mixId),r:os.mix.r.slice(),g:!!os.mix.g,d:os.mix.d?1:0,pp:!!os.mix.pp,cv:os.mix.cv||""}])});
 todo.forEach(function(x){if(x[0].mix||todo.some(function(y){return y[1].c.indexOf(mixId(x[0]))>=0}))return;var i=f.slots.indexOf(x[0]);if(i>=0)put(i,x[1])})}
/* ---- fenetre « Melange » : les memes reglages que celle d'Orca (2 ou 3 filaments de la meme matiere, parts d'au
   moins 10 %, degrade avec sens, courbe et option par piece, melanges conseilles), plus la couleur du modele
   a imiter. o = {title, target: couleur du modele, list: [{k, n, color, name, type}] (les vrais filaments),
   cur: melange actuel ou rien, purge: une seule buse, back: element a qui rendre la main, ok(res)} ---- */
var mixW=null;
function mixType(o,k){for(var i=0;i<o.list.length;i++)if(o.list[i].k==k)return o.list[i];return null}
function mixCols(o,st){return st.c.map(function(k){var e=mixType(o,k);return e?e.color:"#808080"})}
function mixMats(o,st){var ts=[];st.c.forEach(function(k){var e=mixType(o,k),t=e&&e.type&&e.type!="?"?e.type:null;if(t&&ts.indexOf(t)<0)ts.push(t)});return ts}
/* melanges conseilles : paires (ou trios) de la meme matiere, a la part qui imite le mieux la couleur du modele */
function mixRecos(o,n){o._rc=o._rc||{};if(o._rc[n])return o._rc[n];var by={},out=[];o.list.forEach(function(e){var t=e.type&&e.type!="?"?e.type:"?";(by[t]=by[t]||[]).push(e)});
 function best(es){var cols=es.map(function(e){return e.color}),b=null,steps=[];
  if(es.length==2)for(var a=10;a<=90;a+=5)steps.push([a,100-a]);
  else for(var a=10;a<=80;a+=10)for(var c=10;a+c<=90;c+=10)steps.push([a,c,100-a-c]);
  steps.forEach(function(r){var h=mixHex(cols,r),d=o.target?mixDist(h,o.target):0;if(!b||d<b.d)b={d:d,h:h,r:r}});return b}
 Object.keys(by).forEach(function(t){var g=by[t].concat(t=="?"?[]:by["?"]||[]);if(t=="?")g=by[t];
  for(var i=0;i<g.length;i++)for(var j=i+1;j<g.length;j++){if(n<3){var b=best([g[i],g[j]]);out.push({c:[g[i].k,g[j].k],r:b.r,h:b.h,d:b.d})}
   else for(var k=j+1;k<g.length;k++){var b3=best([g[i],g[j],g[k]]);out.push({c:[g[i].k,g[j].k,g[k].k],r:b3.r,h:b3.h,d:b3.d})}}});
 var seen={};out=out.filter(function(x){var key=x.c.slice().sort().join(",");if(seen[key])return false;seen[key]=1;return true});
 return(o._rc[n]=out.sort(function(x,y){return x.d-y.d}).slice(0,60))}
function mixDefault(o){var r=mixRecos(o,2)[0];if(r)return{c:r.c.slice(),r:r.r.slice(),g:false,d:0,pp:false,cv:""};
 return{c:[o.list[0].k,o.list[1].k],r:[50,50],g:false,d:0,pp:false,cv:""}}
function mixClose(back){if(!mixW)return;var o=mixW.o;mixW.el.remove();mixW=null;if(back&&o.back)try{o.back.focus({preventScroll:true})}catch(e){}}
function mixLbl(o,k){var e=mixType(o,k);return e?e.n+" · "+e.name:"?"}
function mixDot(c){return '<i class="mxdot" style="background:'+c+'"></i>'}
function mixOpen(o){mixClose(false);if(!o.list||o.list.length<2)return;
 var st=o.cur?JSON.parse(JSON.stringify(o.cur)):mixDefault(o);st.c=st.c.filter(function(k){return!!mixType(o,k)});
 while(st.c.length<2){var f=o.list.filter(function(e){return st.c.indexOf(e.k)<0})[0];if(!f)break;st.c.push(f.k)}
 if(st.r.length!=st.c.length)st.r=mixEven(st.c.length);if(st.c.length!=2)st.g=false;
 var w=document.createElement("div");w.className="mixw";w.innerHTML='<div class="mixd" role="dialog" aria-modal="true"></div>';
 document.body.appendChild(w);mixW={el:w,o:o,st:st};
 w.addEventListener("mousedown",function(e){if(e.target===w)e.preventDefault()});
 w.addEventListener("click",function(e){if(e.target===w)mixClose(true)});
 mixDraw(true)}
/* tout redessiner (changement de filaments, de mode) ; mixLive : seulement l'effet et les parts (pendant un glisse) */
function mixDraw(first){if(!mixW)return;var o=mixW.o,st=mixW.st,d=mixW.el.querySelector(".mixd"),cols=mixCols(o,st),n=st.c.length,ts=mixMats(o,st);
 var h='<div class="mxh"><b>'+esc(o.title)+'</b><button class="mxx" aria-label="'+esc(t("close"))+'">×</button></div>';
 h+='<div class="mxtop"><div><span class="mxsw" style="background:'+esc(o.target||"#808080")+'"></span><small>'+esc(o.tlabel||t("mix_target"))+'</small></div><i class="ar">→</i>'
  +'<div><span class="mxsw mxeff"></span><small>'+esc(t("mix_effect"))+'</small></div></div>';
 h+='<div class="mxs"><div class="mxt">'+esc(t("mix_fils"))+'</div>';
 st.c.forEach(function(k,i){h+='<div class="mxr">'+mixDot(cols[i])+'<div class="mxch" role="radiogroup" aria-label="'+esc(t("mix_fils")+" "+(i+1))+'">'
   +o.list.map(function(e){var on=e.k==k,other=!on&&st.c.indexOf(e.k)>=0,lb=mixLbl(o,e.k)+(e.type&&e.type!="?"?" · "+e.type:"");
    return '<button class="mxc'+(on?' on':'')+(other?' used':'')+'" data-mi="'+i+'" data-k="'+e.k+'" role="radio" aria-checked="'+on+'" title="'+esc(lb)+'" aria-label="'+esc(lb)+'"><i style="background:'+esc(e.color)+'"></i>'+e.n+'</button>'}).join("")
   +'</div>'+(i==2?'<button class="mxrm" title="'+esc(t("mix_rm"))+'" aria-label="'+esc(t("mix_rm"))+'">−</button>':'')+'</div>'});
 if(n<3&&o.list.length>=3)h+='<button class="mxadd">'+esc(t("mix_add"))+'</button>';
 h+='</div>';
 if(ts.length>1)h+='<div class="mxerr" role="alert">'+esc(t("mix_same",ts.join(" / ")))+'</div>';
 if(!(st.g&&n==2)){h+='<div class="mxs"><div class="mxt">'+esc(t("mix_ratio"))+'</div>';
  if(n==2)h+='<input type="range" class="mxrange" min="10" max="90" step="1" value="'+st.r[0]+'" aria-label="'+esc(t("mix_ratio"))+'">';
  else h+='<svg class="mxtri" viewBox="0 0 220 190" aria-hidden="true"></svg>';
  h+='<div class="mxpc">'+st.c.map(function(k,i){return '<label>'+mixDot(cols[i])+'<input type="number" min="10" max="'+(n==2?90:80)+'" step="1" data-pi="'+i+'" value="'+st.r[i]+'" aria-label="'+esc(mixLbl(o,k))+'"><span>%</span></label>'}).join("")+'</div></div>'}
 if(n==2){h+='<div class="mxs"><label class="mxck"><input type="checkbox" class="mxg"'+(st.g?' checked':'')+'><span>'+esc(t("mix_grad"))+'</span></label>';
  if(st.g){var a=o.list.filter(function(e){return e.k==st.c[0]})[0],b=o.list.filter(function(e){return e.k==st.c[1]})[0];
   h+='<label class="mxdir"><span>'+esc(t("mix_dir"))+'</span><select class="mxd2">'+[[a,b],[b,a]].map(function(p,i){return '<option value="'+i+'"'+(st.d==i?' selected':'')+'>'+esc(p[0].n+" → "+p[1].n)+'</option>'}).join("")+'</select></label>'
    +'<svg class="mxcv" viewBox="0 0 260 130"></svg><div class="mxcvn"><small>'+esc(t("mix_curve"))+'</small><button class="mxline">'+esc(t("mix_line"))+'</button></div>'
    +'<label class="mxck"><input type="checkbox" class="mxpp"'+(st.pp?' checked':'')+'><span>'+esc(t("mix_per_part"))+'</span></label>'}
  h+='</div>'}
 var rc=mixRecos(o,n);if(rc.length)h+='<div class="mxs"><div class="mxt">'+esc(t("mix_recos"))+'</div><div class="mxrc">'
  +rc.map(function(r,i){return '<button class="mxrb" data-ri="'+i+'" style="background:'+r.h+'" title="'+esc(r.c.map(function(k,j){return mixLbl(o,k)+" "+r.r[j]+" %"}).join(" + "))+'" aria-label="'+esc(r.c.map(function(k,j){return mixLbl(o,k)+" "+r.r[j]+" %"}).join(" + "))+'"></button>'}).join("")+'</div></div>';
 h+='<p class="mxn">'+esc(t("mix_note"))+(o.purge?" "+esc(t("mix_purge")):"")+'</p>';
 h+='<div class="mxf"><button class="mxcancel">'+esc(t("cancel"))+'</button><button class="mxok go"'+(ts.length>1?' disabled':'')+'>'+esc(t("mix_ok"))+'</button></div>';
 var foc=document.activeElement,fk=foc&&d.contains(foc)?(foc.getAttribute("data-mi")!=null?'.mxc.on[data-mi="'+foc.getAttribute("data-mi")+'"]':foc.className?"."+String(foc.className).split(" ")[0]:null):null;
 d.innerHTML=h;d.setAttribute("aria-label",o.title);mixW.rc=rc;mixBind(d);mixLive();
 var tf=first?d.querySelector(".mxc.on"):fk&&d.querySelector(fk);if(tf)try{tf.focus({preventScroll:true})}catch(e){}}
function mixLive(){if(!mixW)return;var o=mixW.o,st=mixW.st,d=mixW.el.querySelector(".mixd"),cols=mixCols(o,st),eff=d.querySelector(".mxeff");
 if(eff)eff.style.background=mixBg(st,cols);
 Array.prototype.forEach.call(d.querySelectorAll("input[data-pi]"),function(inp){var i=+inp.getAttribute("data-pi");if(document.activeElement!==inp)inp.value=st.r[i]});
 var rg=d.querySelector(".mxrange");if(rg&&document.activeElement!==rg)rg.value=st.r[0];
 var tri=d.querySelector(".mxtri");if(tri)mixTri(tri,cols,st);var cv=d.querySelector(".mxcv");if(cv)mixCurveDraw(cv,cols,st)}
/* parts de 3 filaments : chacune au moins 10 %, somme 100 ; i a change : les deux autres se partagent le reste */
function mixFix3(r,i){r[i]=Math.max(10,Math.min(80,Math.round(r[i])));var rest=100-r[i],o=[0,1,2].filter(function(j){return j!=i}),s=r[o[0]]+r[o[1]];
 var a=s>0?Math.round(rest*r[o[0]]/s):Math.round(rest/2);a=Math.max(10,Math.min(rest-10,a));r[o[0]]=a;r[o[1]]=rest-a;return r}
var MIX_V=[[110,14],[14,176],[206,176]];
function mixTri(svg,cols,st){var w=st.r.map(function(v){return v/100}),px=0,py=0;MIX_V.forEach(function(v,i){px+=v[0]*w[i];py+=v[1]*w[i]});
 svg.innerHTML='<polygon points="'+MIX_V.map(function(v){return v.join(",")}).join(" ")+'" fill="'+mixHex(cols,st.r)+'" stroke="var(--edge2)" stroke-width="2"/>'
  +'<polygon points="'+MIX_V.map(function(v){return(v[0]*0.7+110*0.3).toFixed(1)+","+(v[1]*0.7+122*0.3).toFixed(1)}).join(" ")+'" fill="none" stroke="rgba(255,255,255,.25)" stroke-dasharray="3 3"/>'
  +MIX_V.map(function(v,i){return '<circle cx="'+v[0]+'" cy="'+v[1]+'" r="9" fill="'+cols[i]+'" stroke="#15171a" stroke-width="2"/>'}).join("")
  +'<circle class="mxh3" cx="'+px.toFixed(1)+'" cy="'+py.toFixed(1)+'" r="8" fill="none" stroke="#fff" stroke-width="2.5"/><circle cx="'+px.toFixed(1)+'" cy="'+py.toFixed(1)+'" r="10.5" fill="none" stroke="#15171a" stroke-width="1.5"/>'}
/* point du triangle -> parts (barycentriques), chacune au moins 10 % */
function mixTriPick(svg,e){var r=svg.getBoundingClientRect(),x=(e.clientX-r.left)*220/r.width,y=(e.clientY-r.top)*190/r.height,A=MIX_V[0],B=MIX_V[1],C=MIX_V[2];
 var den=(B[1]-C[1])*(A[0]-C[0])+(C[0]-B[0])*(A[1]-C[1]),w0=((B[1]-C[1])*(x-C[0])+(C[0]-B[0])*(y-C[1]))/den,w1=((C[1]-A[1])*(x-C[0])+(A[0]-C[0])*(y-C[1]))/den,w=[w0,w1,1-w0-w1];
 for(var k=0;k<4;k++){var s=0;w=w.map(function(v){return Math.max(0.1,v)});w.forEach(function(v){s+=v});w=w.map(function(v){return v/s})}
 var p=w.map(function(v){return Math.round(v*100)}),d=100-p[0]-p[1]-p[2];p[p.indexOf(Math.max.apply(null,p))]+=d;return p}
/* editeur de courbe (comme celui d'Orca) : cliquer ajoute un point, glisser le deplace, clic droit le retire ; les deux
   bouts restent a gauche et a droite */
var MXC={x0:28,x1:250,y0:118,y1:10};
function mixCurvePts(st){var p=mixCurve(st.cv);return p.length?p:mixLine(st.d)}
function mixCX(x){return MXC.x0+x*(MXC.x1-MXC.x0)}function mixCY(y){return MXC.y0-y*(MXC.y0-MXC.y1)}
function mixCurveDraw(svg,cols,st){var p=mixCurvePts(st),a="",b="";for(var i=0;i<=60;i++){var x=i/60,y=mixAt(p,x);a+=(i?"L":"M")+mixCX(x).toFixed(1)+" "+mixCY(y).toFixed(1);b+=(i?"L":"M")+mixCX(x).toFixed(1)+" "+mixCY(1-y).toFixed(1)}
 var h='<rect x="'+MXC.x0+'" y="'+MXC.y1+'" width="'+(MXC.x1-MXC.x0)+'" height="'+(MXC.y0-MXC.y1)+'" fill="rgba(255,255,255,.03)" stroke="var(--edge2)"/>';
 [MIX_LO,0.5,MIX_HI].forEach(function(y){h+='<line x1="'+MXC.x0+'" x2="'+MXC.x1+'" y1="'+mixCY(y)+'" y2="'+mixCY(y)+'" stroke="rgba(255,255,255,.08)"/><text x="'+(MXC.x0-4)+'" y="'+(mixCY(y)+3)+'" text-anchor="end">'+Math.round(y*100)+'</text>'});
 h+='<path d="'+b+'" fill="none" stroke="'+cols[1]+'" stroke-width="1.5" stroke-dasharray="4 3" opacity=".8"/><path d="'+a+'" fill="none" stroke="'+cols[0]+'" stroke-width="3"/>';
 p.forEach(function(q,i){h+='<circle class="mxa" data-ai="'+i+'" cx="'+mixCX(q.x).toFixed(1)+'" cy="'+mixCY(q.y).toFixed(1)+'" r="6" fill="'+cols[0]+'" stroke="#fff" stroke-width="2"/>'});
 svg.innerHTML=h}
function mixCurveXY(svg,e){var r=svg.getBoundingClientRect(),x=((e.clientX-r.left)*260/r.width-MXC.x0)/(MXC.x1-MXC.x0),y=(MXC.y0-(e.clientY-r.top)*130/r.height)/(MXC.y0-MXC.y1);
 return{x:Math.max(0,Math.min(1,x)),y:Math.max(MIX_LO,Math.min(MIX_HI,y))}}
function mixCurveSet(st,p){var l=mixLine(st.d);st.cv=p.length==2&&p.every(function(q,i){return Math.abs(q.x-l[i].x)<1e-9&&Math.abs(q.y-l[i].y)<1e-9&&!isFinite(q.mi)&&!isFinite(q.mo)})?"":mixCurveStr(p)}
function mixBind(d){var o=mixW.o,st=mixW.st;
 d.querySelector(".mxx").onclick=function(){mixClose(true)};d.querySelector(".mxcancel").onclick=function(){mixClose(true)};
 d.querySelector(".mxok").onclick=function(){if(mixMats(o,st).length>1)return;var res={c:st.c.slice(),r:st.r.slice(),g:!!st.g&&st.c.length==2,d:st.d?1:0,pp:!!(st.g&&st.pp),cv:st.g?st.cv||"":""};
  var cb=o.ok;mixClose(false);cb(res)};
 Array.prototype.forEach.call(d.querySelectorAll("button.mxc"),function(b){b.onclick=function(){var i=+b.getAttribute("data-mi"),k=+b.getAttribute("data-k"),j=st.c.indexOf(k);if(j>=0&&j!=i)st.c[j]=st.c[i];st.c[i]=k;mixDraw();
  var nb=d.querySelector('.mxc.on[data-mi="'+i+'"]');if(nb)nb.focus()}});
 var add=d.querySelector(".mxadd");if(add)add.onclick=function(){var f=o.list.filter(function(e){return st.c.indexOf(e.k)<0})[0];if(!f)return;st.c.push(f.k);st.r=mixEven(3);st.g=false;mixDraw();var s=d.querySelector('.mxc.on[data-mi="2"]');if(s)s.focus()};
 var rm=d.querySelector(".mxrm");if(rm)rm.onclick=function(){st.c.pop();st.r=[Math.round(st.r[0]*100/(st.r[0]+st.r[1]))||50];st.r[0]=Math.max(10,Math.min(90,st.r[0]));st.r.push(100-st.r[0]);mixDraw();var a2=d.querySelector(".mxadd");if(a2)a2.focus()};
 var rg=d.querySelector(".mxrange");if(rg)rg.oninput=function(){st.r=[+rg.value,100-rg.value];mixLive()};
 Array.prototype.forEach.call(d.querySelectorAll("input[data-pi]"),function(inp){inp.onchange=function(){var i=+inp.getAttribute("data-pi"),v=Math.round(+inp.value);if(!isFinite(v))v=st.r[i];
  if(st.c.length==2){v=Math.max(10,Math.min(90,v));st.r[i]=v;st.r[1-i]=100-v}else{st.r[i]=v;mixFix3(st.r,i)}inp.value=st.r[i];mixLive()}});
 var tri=d.querySelector(".mxtri");if(tri){tri.onpointerdown=function(e){e.preventDefault();try{tri.setPointerCapture(e.pointerId)}catch(x){}st.r=mixTriPick(tri,e);mixLive();
  tri.onpointermove=function(ev){st.r=mixTriPick(tri,ev);mixLive()};tri.onpointerup=tri.onpointercancel=function(){tri.onpointermove=null}}}
 var g=d.querySelector(".mxg");if(g)g.onchange=function(){st.g=g.checked;if(!st.g)st.pp=false;mixDraw()};
 var pp=d.querySelector(".mxpp");if(pp)pp.onchange=function(){st.pp=pp.checked};
 var dir=d.querySelector(".mxd2");if(dir)dir.onchange=function(){var nd=+dir.value;if(nd!=st.d){var p=mixCurvePts(st).map(function(q){return{x:q.x,y:1-q.y,mi:-q.mi,mo:-q.mo}});st.d=nd;mixCurveSet(st,p)}mixLive()};
 var ln=d.querySelector(".mxline");if(ln)ln.onclick=function(){st.cv="";mixLive()};
 var cv=d.querySelector(".mxcv");if(cv){cv.oncontextmenu=function(e){e.preventDefault();var a=e.target.closest&&e.target.closest(".mxa");if(!a)return;var i=+a.getAttribute("data-ai"),p=mixCurvePts(st);
   if(i>0&&i<p.length-1){p.splice(i,1);mixCurveSet(st,p);mixLive()}};
  cv.ondblclick=cv.oncontextmenu;
  cv.onpointerdown=function(e){if(e.button)return;e.preventDefault();var p=mixCurvePts(st),a=e.target.closest&&e.target.closest(".mxa"),i,q=mixCurveXY(cv,e);
   if(a)i=+a.getAttribute("data-ai");else{if(p.some(function(z){return Math.abs(z.x-q.x)<0.03}))return;var np={x:q.x,y:q.y,mi:NaN,mo:NaN};p.push(np);p.sort(function(u,v){return u.x-v.x});i=p.indexOf(np);mixCurveSet(st,p);mixLive()}
   try{cv.setPointerCapture(e.pointerId)}catch(x){}
   cv.onpointermove=function(ev){var p2=mixCurvePts(st),z=mixCurveXY(cv,ev),pt=p2[i];if(!pt)return;
    if(i>0&&i<p2.length-1)pt.x=Math.max(p2[i-1].x+0.02,Math.min(p2[i+1].x-0.02,z.x));pt.y=z.y;pt.mi=NaN;pt.mo=NaN;mixCurveSet(st,p2);mixLive()};
   cv.onpointerup=cv.onpointercancel=function(){cv.onpointermove=null}}}
 Array.prototype.forEach.call(d.querySelectorAll(".mxrb"),function(b){b.onclick=function(){var r=mixW.rc[+b.getAttribute("data-ri")];if(!r)return;st.c=r.c.slice();st.r=r.r.slice();if(st.c.length!=2)st.g=false;mixDraw()}})}
window.addEventListener("keydown",function(e){if(!mixW)return;
 if(e.key=="Escape"){e.preventDefault();e.stopImmediatePropagation();mixClose(true);return}
 if(e.key=="Tab"){var f=mixW.el.querySelectorAll("button:not([disabled]),select,input"),a=f[0],z=f[f.length-1];
  if(e.shiftKey&&document.activeElement===a){e.preventDefault();z.focus()}else if(!e.shiftKey&&document.activeElement===z){e.preventDefault();a.focus()}
  else if(!mixW.el.contains(document.activeElement)){e.preventDefault();a.focus()}}},true);
/* ---- melange : fin ---- */
function view(v){document.body.setAttribute("data-v",v);if(v!="an")pvClose();renderHead()}
function V(){return document.body.getAttribute("data-v")}
function statics(){document.documentElement.lang=lang.replace("_","-");
 each("[data-t]",function(e){e.textContent=t(e.getAttribute("data-t"))});
 each("[data-th]",function(e){e.innerHTML=t(e.getAttribute("data-th"))});
 each("[data-tp]",function(e){e.setAttribute("placeholder",t(e.getAttribute("data-tp")))});
 each("[data-tt]",function(e){e.setAttribute("title",t(e.getAttribute("data-tt")))});
 var h='<option value="auto">'+esc(t("lang_auto"))+'</option>';
 Object.keys(L).forEach(function(k){h+='<option value="'+esc(k)+'">'+esc(L[k].lang_name||k)+'</option>'});
 $("lang").innerHTML=h;$("lang").value=S.langChoice;$("dlgX").setAttribute("aria-label",t("close"))}
function status(kind,html,progress){var box=(S.conv&&$("cstatus"))||$("status");if(box!==$("status"))$("status").innerHTML="";
 box.innerHTML=html?'<div class="msg '+kind+'"><i class="mk '+(kind=="err"?"coral":kind=="warn"?"":"teal")+'"></i><div class="grow">'+html+(progress?'<div class="bar2"><i></i></div>':'')+'</div></div>':''}
function ago(x){if(!x)return"";var s=(Date.now()/1000-x);if(s<90)return t("ago_now");if(s<3600)return t("ago_min",Math.round(s/60));if(s<86400)return t("ago_h",Math.round(s/3600));return t("ago_d",Math.round(s/86400))}
function size(b){return b>1048576?(b/1048576).toFixed(1)+" "+t("mb"):Math.max(1,Math.round(b/1024))+" "+t("kb")}
var BEDS={"Textured PEI Plate":"bed_tpei","Cool Plate":"bed_cool","Engineering Plate":"bed_eng","High Temp Plate":"bed_hot","Supertack Plate":"bed_tack","Textured Cool Plate":"bed_tcool"};
function flow(f){return f=="High Flow"?t("hf"):(f=="Standard"?t("std"):f)}
function bed(x){return x.bed_type?(BEDS[x.bed_type]?t(BEDS[x.bed_type]):x.bed_type):""}
function docIcon(band,label){return '<svg width="30" height="35" viewBox="0 0 40 46" aria-hidden="true"><path d="M3 4a3 3 0 0 1 3-3h20l11 11v29a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3z" fill="#E9EAEC"/><path d="M26 1v11h11" fill="#C9CBCF"/><rect x="3" y="26" width="34" height="11" fill="'+band+'"/><text x="20" y="34.6" text-anchor="middle" font-family="system-ui,sans-serif" font-weight="800" font-size="'+(label.length>3?7:9)+'" fill="#fff">'+label+'</text><path d="M20 8l6 3.4-6 3.4-6-3.4z" fill="#2B7BE4"/><path d="M14 11.4l6 3.4v6.6l-6-3.4z" fill="#E53935"/><path d="M26 11.4l-6 3.4v6.6l6-3.4z" fill="#F2C230"/></svg>'}
/* ---- head ---- */
function legendHtml(){var a=S.an;if(!a||!a.files.length)return"";var seen={},h="",f0=a.files[0];
 f0.slots.forEach(function(sl){if(sl.pad||sl.extra||seen[sl.n])return;   /* les couleurs du modele seulement */seen[sl.n]=1;h+='<span><em>'+sl.n+'</em>'+dot(slotCol(a,sl))+esc(cap1(sl.merged?t("all_colors",sl.merged):rowName(f0,sl)))+'</span>'});return h}
function thumbHtml(){var a=S.an;if(!a)return"";var p=a.plates.length==1?a.plates[0]:null;
 if(p&&pvHas(p))return '<img class="pvi" data-pv="'+p.index+'" src="'+esc(pvSrc(p))+'" alt="">';
 if(p&&p.thumb)return '<img src="'+p.thumb+'" alt="">';return '<div style="display:flex;flex-wrap:wrap;gap:3px;width:46px;justify-content:center">'+a.filaments.slice(0,9).map(function(f){return dot(f.color,12)}).join("")+'</div>'}
function renderHead(){var v=V(),title="",sub="",leg="",th="";
 if(v=="home"){title=t("h_src");sub=esc(t("home_sub"))}
 else if(v=="busy"){title=S.busyName||t("h_src");sub=esc(S.busyText||t("analysing"))}
 else if(v=="an"&&S.an){var a=S.an,s=a.source;title=a.file+(s.title?" — "+s.title:"");
  sub='<b>'+esc(colors(s.colors))+', '+s.plates+' '+esc(plural(s.plates,t("plate1"),t("plateN"),t("plate2")))+'.</b> '+esc([s.app,s.printer,s.nozzle?t("nozzle")+" "+s.nozzle:"",t("bed")+" "+s.bed[0]+"×"+s.bed[1]].filter(Boolean).join(", "))+(s.designer?' '+esc(t("by"))+' '+esc(s.designer):'');leg=legendHtml();th=thumbHtml()}
 else if(v=="res"&&S.res){var r=S.res;title=r.files.length>1?t("res_title_n",r.files.length):t("res_title");
  sub=(r.files.length==1?'<b>'+esc(r.files[0].name)+'</b>. ':'')+esc(t("res_sub"));leg=legendHtml();th=thumbHtml()}
 $("hTitle").textContent=title;$("hSub").innerHTML=sub;$("legend").innerHTML=leg;$("thumb").innerHTML=th;$("thumb").classList.toggle("hidden",!th);
 var z=v=="busy"?["u1_chew","busy2"]:v=="res"?["say_done","say_done2"]:["say_idle","say_idle2"];$("say").textContent=t(z[0]);$("say2").textContent=t(z[1]);
 var want=v=="busy"?"chew":v=="res"?"idle full":"idle";if(U.small&&!U.smallLock&&U.small.getAttribute("class")!="u1 "+want)u1Set(U.small,want)}
/* ---- settings ---- */
function tplOf(){return S.choice=="saved"&&S.tpl?S.tpl:(S.cur||S.tpl)}
/* ton imprimante : un changeur d'outils a une colonne par tete (au-dela de 5, la derniere les resume) ;
   sinon une colonne par filament de tes reglages (ta boite), relies a ta buse, ou a tes buses */
function prName(x){return x?(x.short||x.model||x.printer||"?"):"?"}
function fils(n){return n>1?t("n_filaments",n):t("n_filament1")}
function kindText(x){var n=(x.slots||[]).length,k=x.kind||"tools";return k=="tools"?t("kind_tools",x.heads||4):k=="multi"?t("kind_multi",x.heads||2,n):k=="single"?t("kind_single"):t("kind_box",n)}
function rigSubText(x){var k=x.kind||"tools";return k=="tools"?t("rig_sub"):k=="multi"?t("rig_sub_multi",x.heads||2):t("rig_sub_box")}
function wireOf(c){c=String(c||"#808080").slice(0,7);return '<div class="wire" style="background:'+(dark(c)?'#43464c':esc(c))+'"></div>'}
var DASH='<div class="wire" style="background:repeating-linear-gradient(#7d8088 0 3px,transparent 3px 6px)"></div>';
function nozTxt(x,i){var fl=x.flows||[],nz=x.nozzles||[];return fl[i]?flow(fl[i]):(nz[i]?t("nozzle")+" "+nz[i]:"")}
function rigHtml(x){if(!x)return '<div class="msg info"><i class="mk teal"></i><div class="grow">'+esc(t("tpl_hint"))+'</div></div>';
 var sl=x.slots||[],k=x.kind||"tools",tools=k=="tools",heads=Math.max(1,x.heads||(x.nozzles||[]).length||4);
 var cols=Math.max(1,Math.min(tools?heads:sl.length,5)),shown=sl.slice(0,cols),extra=sl.slice(cols),over=tools&&heads>cols;
 var gc=' style="grid-template-columns:repeat('+cols+',minmax(0,1fr)) minmax(0,.85fr)"',h='<div class="rig">';
 h+='<div class="rg"'+gc+'>'+shown.map(function(s,i){return '<div class="sp" data-ek="f'+i+'"><div class="n1">'+esc(s.name||s.type)+'</div><div class="n2">'+esc(t("filament_n",i+1))+'</div>'+spool(s.color)+'</div>'}).join("");
 h+=extra.length?'<div class="sp" data-ek="f'+cols+'"><div class="n1">'+esc(extra[0].name||extra[0].type)+'</div><div class="n2">'+esc(extra.length>1?t("filament_more",cols+1,cols+extra.length):t("filament_n",cols+1))+'</div>'+spool(extra[0].color)+'</div>':'<div></div>';
 h+='</div><div class="rg"'+gc+'>';
 if(tools){
  h+=shown.map(function(s,i){var c=String(s.color||"#808080").slice(0,7);return '<div>'+wireOf(c)+'<div class="tc" data-ek="h'+i+'" tabindex="-1"><div class="t">T'+(i+1)+'</div><div class="z">'+esc(nozTxt(x,i))+'</div><div class="f">'+dot(c)+esc(cap1(s.cname||s.type||""))+'</div></div></div>'}).join("");
  /* plus de filaments que de tetes : via multiACE sur la U1 */
  h+=over?'<div>'+DASH+'<div class="tc ex">'+esc(t("heads_more",cols+1,heads))+'</div></div>':extra.length?'<div>'+DASH+'<div class="tc ex">'+esc(t(x.u1?"via_ace":"via_more"))+'</div></div>':'<div></div>';
  h+='</div>'}
 else{
  h+=shown.map(function(s){return '<div>'+wireOf(s.color)+'</div>'}).join("")+(extra.length?'<div>'+DASH+'</div>':'<div></div>')+'</div>';
  /* la buse qui recoit tous tes filaments, ou tes buses (gauche et droite sur une H2D) */
  var nb=k=="multi"?heads:1,show=Math.min(nb,4),maps=x.maps||[];
  h+='<div class="bus" style="grid-template-columns:repeat('+(show+(nb>show?1:0))+',minmax(0,1fr))">';
  for(var i=0;i<show;i++){var nm=nb==1?t("nozzle_card"):nb==2?t(i?"nozzle_right":"nozzle_left"):t("nozzle_n",i+1),
    fed=nb==1?sl.length:maps.filter(function(m){return +m==i+1}).length;
   h+='<div class="tc" data-ek="n'+i+'"><div class="t">'+esc(nm)+'</div><div class="z">'+esc(nozTxt(x,i))+'</div>'+(fed?'<div class="f">'+esc(fils(fed))+'</div>':'')+'</div>'}
  if(nb>show)h+='<div class="tc ex">'+esc(t("nozzles_more",show+1,nb))+'</div>';
  h+='</div>'}
 h+='<div class="kv"><span>'+esc(t("k_printer"))+' <b>'+esc(x.printer||"")+'</b></span><span>'+esc(kindText(x))+'</span>'+(x.process?'<span data-ek="p">'+esc(t("k_process"))+' <b>'+esc(x.process)+'</b></span>':'')+(bed(x)?'<span data-ek="b"><b>'+esc(cap1(bed(x)))+'</b></span>':'')+'</div></div>';return h}
function badges(x){return x&&x.foreign?'<span class="badge"><i class="mk"></i>'+esc(t("badge_foreign"))+'</span>':''}
function renderTpl(){var x=tplOf(),h="",ps=S.printers||[];
 $("rig").innerHTML=rigHtml(x);$("rigSub").innerHTML=x?(x===S.tpl?esc(cap1(S.tpl.when))+stop():esc(t("tpl_current"))+stop())+esc(t("rig_used"))+badges(x===S.cur?x:null):'';
 /* une carte par imprimante memorisee (celle pour qui tu convertis est cochee), puis les reglages actuels d'Orca */
 ps.forEach(function(p){var on=S.choice=="saved"&&p.target;
  h+='<label class="choice'+(on?" on":"")+'"><input type="radio" name="tc" value="saved:'+esc(p.key)+'"'+(on?" checked":"")+'><div class="grow"><b>'+esc(prName(p))+'</b><p>'+esc(cap1(p.when))+stop()+esc(kindText(p))+stop().trim()+'</p></div>'
   +'<button class="fp" data-fk="'+esc(p.key)+'" title="'+esc(t("forget_printer_tt"))+'">'+esc(t("forget_printer"))+'</button></label>'});
 if(S.cur)h+='<label class="choice'+(S.choice=="current"?" on":"")+'"><input type="radio" name="tc" value="current"'+(S.choice=="current"?" checked":"")+'><div class="grow"><b>'+esc(t("tpl_current"))+'</b>'+badges(S.cur)+'<p>'+esc(prName(S.cur))+stop()+esc(t("current_desc"))+'</p></div></label>';
 h+=ps.length?'<p class="muted small" style="margin:0">'+esc(t("printers_hint"))+'</p>':'<div class="msg info"><i class="mk teal"></i><div class="grow">'+esc(t("tpl_hint"))+'</div></div>';
 $("tplChoices").innerHTML=h;$("dlgRig").innerHTML=rigHtml(x);$("dlgRigTitle").textContent=x===S.tpl?t("tpl_saved")+" · "+prName(x):t("tpl_current");
 $("rigSubDlg").textContent=x?rigSubText(x):"";$("prnHome").innerHTML=pickerHtml();$("prnAn").innerHTML=pickerHtml();
 each('input[name=tc]',function(r){r.onchange=function(){var v=r.value;
  if(v.indexOf("saved:")==0){S.choice="saved";send({command:"target",key:v.slice(6),token:S.token||""})}
  else{S.choice=v;renderTpl();if(S.token)send({command:"replan",token:S.token,template:S.choice,one_per_plate:S.onePer})}}});
 each("button[data-fk]",function(b){b.onclick=function(e){e.preventDefault();e.stopPropagation();send({command:"forget_printer",key:b.getAttribute("data-fk"),token:S.token||""})}});
 each("button[data-pk]",function(b){b.onclick=function(){if(b.classList.contains("on")||S.busy)return;S.choice="saved";send({command:"target",key:b.getAttribute("data-pk"),token:S.token||""})}});
 renderEdit()}
/* pour qui convertir, quand tu as memorise plusieurs imprimantes (accueil et analyse) */
function pickerHtml(){var ps=S.printers||[];if(ps.length<2)return"";
 return '<div class="prn" role="group" aria-label="'+esc(t("pick_printer"))+'"><span>'+esc(t("pick_printer"))+'</span>'+ps.map(function(p){var on=S.choice=="saved"&&p.target;
  return '<button class="'+(on?"on":"")+'" data-pk="'+esc(p.key)+'" aria-pressed="'+on+'">'+esc(prName(p))+'</button>'}).join("")+'</div>'}
/* ---- 3MF lists ---- */
function fileRow(f,opened){var st=f.error?['grey',t("badge_unreadable")]:f.sliced?['grey',t("badge_sliced")]:f.todo?['',t("badge_todo")]:['grey',S.tpl&&S.tpl.short?t("badge_ok",S.tpl.short):t("badge_ok0")];
 var off=f.error||f.sliced,info=[f.label,f.printer,f.colors?colors(f.colors):"",f.size?size(f.size):""].filter(Boolean).join(", ");
 var when=opened?t("opened_in_orca"):ago(f.mtime);
 return '<div class="li'+(off?' off':'')+'">'+docIcon(off?'#6A6E76':'#22B3A5',f.sliced?'G-CODE':'3MF')+'<div style="min-width:0"><div class="nm">'+esc(f.name)+'</div><div class="mt">'+esc(info)+'</div></div><div class="st"><i class="mk '+st[0]+'"></i><span><b>'+esc(st[1])+'</b>'+(when?', '+esc(when):'')+'</span></div><button data-p="'+esc(f.path)+'">'+esc(t("analyse"))+'</button></div>'}
function bindAnalyze(root){Array.prototype.forEach.call(root.querySelectorAll("button[data-p]"),function(b){b.onclick=function(){analyze({path:b.getAttribute("data-p")})}})}
function renderOpened(){$("opened").innerHTML=S.opened?'<div class="list" style="margin-bottom:6px">'+fileRow(S.opened,true)+'</div>':'';bindAnalyze($("opened"))}
function renderRecent(){var m=S.rec;if(!m)return;$("recent").innerHTML=m.files.length?m.files.map(function(f){return fileRow(f)}).join(""):'<div class="muted small">'+esc(t("no_3mf",m.folder))+'</div>';bindAnalyze($("recent"))}
function top(){try{window.scrollTo({top:0,behavior:"smooth"})}catch(e){window.scrollTo(0,0)}}
function skeleton(){var h='<div class="th"><span></span><span>'+esc(t("th_color"))+'</span><span>'+esc(t("th_plates"))+'</span><span>'+esc(t("th_profile"))+'</span></div>';
 for(var i=0;i<5;i++)h+='<div class="tr"><span class="sk" style="width:24px;height:24px"></span><div class="cn"><span class="sk" style="width:22px;height:22px;border-radius:50%"></span><span class="sk" style="width:55%;height:12px"></span></div><span class="sk" style="width:34px;height:11px"></span><span class="sk" style="height:36px"></span></div>';
 $("skel").innerHTML=h}
function busyStart(name,text){S.conv=false;S.busy=true;S.busyName=name;S.busyText=text;status();skeleton();view("busy");top()}
function analyze(src,cont){if(S.busy&&!cont)return;src.command="analyze";src.template=S.choice;src.one_per_plate=S.onePer;
 var name=src.name||String(src.path||"").split(/[\\\/]/).pop();if(cont){S.busyText=t("analysing");renderHead()}else busyStart(name,t("analysing"));send(src)}
/* ---- analysis ---- */
function profLabel(p){var ty=p.type&&p.type!="?"&&p.type!=p.name?' · '+p.type:'';return (p.n?p.n+' · ':'')+(p.name||p.type)+ty}
function profOpts(sel){var groups={slot:[],user:[],system:[],other:[]};
 /* tes preregl. : tous, comme dans Orca ; ceux deja dans tes reglages y sont aussi (meme profil, meme numero) */
 S.an.profiles.forEach(function(p,i){var g=groups[p.group||"slot"]||groups.slot;g.push({p:p,i:i,on:i==sel});if(p.group=="slot"&&p.user)groups.user.push({p:{name:p.name,type:p.type},i:i})});
 groups.user.sort(function(a,b){return String(a.p.name).toLowerCase()<String(b.p.name).toLowerCase()?-1:1});
 return groupList(groups).map(function(g){return '<optgroup label="'+esc(g[0])+'">'+g[1].map(function(o){return '<option value="'+o.i+'"'+(o.on?' selected':'')+'>'+esc(profLabel(o.p))+'</option>'}).join("")+'</optgroup>'}).join("")}
/* groupes de la liste des profils : les prereglages systeme d'Orca, un groupe par marque (comme dans Orca) */
function groupList(groups){var out=[];[["slot","grp_slots"],["user","grp_user"],["system","grp_system"],["other","grp_other"]].forEach(function(g){var l=groups[g[0]];if(!l.length)return;
  if(g[0]!="system"){out.push([t(g[1]),l]);return}
  var by={},order=[];l.forEach(function(o){var v=o.p.vendor||"";if(!by[v]){by[v]=[];order.push(v)}by[v].push(o)});
  order.forEach(function(v){out.push([t("grp_system")+(v?" · "+v:""),by[v]])})});return out}
function fil(i){var a=S.an;for(var j=0;j<a.filaments.length;j++)if(a.filaments[j].index==i)return a.filaments[j];return{color:"#808080",name:"?",type:"?",plates:[]}}
/* ---- fusion : plusieurs couleurs du modele sur un seul filament ----
   f.atoms : les couleurs du modele telles que l'analyse les donne (home : leur ligne). Une ligne fusionnee a pour src
   la suite des src de ses couleurs ; la premiere lui donne son nom, sa couleur et sa place. */
function isModel(s){return!!(s&&!s.pad&&!s.extra&&s.src&&s.src.length)}
function initAtoms(f){if(f.atoms)return;f.atoms=[];f.slots.forEach(function(s,i){if(!isModel(s))return;var c=JSON.parse(JSON.stringify(s));delete c.pick;c.home=i;f.atoms.push(c)})}
/* couleurs du modele d'une suite src (null si elle ne va pas avec cette analyse) */
function partsOf(f,src){var by={},out=[],p=0;(f.atoms||[]).forEach(function(x){x.src.forEach(function(i){by[i]=x})});
 while(p<src.length){var x=by[src[p]];if(!x||out.indexOf(x)>=0)return null;
  for(var j=0;j<x.src.length;j++)if(src[p+j]!=x.src[j])return null;out.push(x);p+=x.src.length}return out}
function parts(f,sl){return isModel(sl)?(partsOf(f,sl.src)||[]):[]}
function rowName(f,sl){var ps=parts(f,sl);return ps.length>1?ps.map(function(x){return x.name}).join(" + "):sl.name}
function platesOf(ps,sl){if(ps.length<2)return sl.plates||[];var all=[];ps.forEach(function(x){(x.plates||[]).forEach(function(p){if(all.indexOf(p)<0)all.push(p)})});
 return all.sort(function(x,y){return x-y})}
function copyAtom(x){var r=JSON.parse(JSON.stringify(x));delete r.home;return r}
function rowOfAtom(f,x){for(var i=0;i<f.slots.length;i++){var s=f.slots[i];if(isModel(s)&&s.src[0]==x.src[0])return s}return null}
/* nouvelle case libre a la place i : le profil de cette case de tes reglages, comme l'analyse */
function padBase(a,i){var k=a.profiles.filter(function(p){return p.group=="slot"}).length;return i<k?i:0}
/* ligne i retiree : sur une place de l'imprimante (tete de la U1, emplacement de la boite), une case libre la
   remplace et les autres couleurs gardent la leur ; au-dela, les lignes suivantes remontent */
function freeAt(a,f,i){var pr=a.printer||{},pos=pr.positions||pr.heads||4;
 if(i<pos)f.slots[i]={n:i+1,src:[],base:padBase(a,i),pad:true};else f.slots.splice(i,1);
 var min=(pr.kind||"tools")=="tools"?(pr.heads||a.heads||1):1;
 while(mixStart(f)>min){var j=mixStart(f)-1,s=f.slots[j];if(!s.pad||s.pick||s.base!=padBase(a,j)||isComp(f,s))break;f.slots.splice(j,1)}
 f.slots.forEach(function(s,k){s.n=k+1})}
/* la ligne from rejoint la ligne to (un seul filament) : le profil et la couleur de to restent */
function mergeRows(a,f,from,to){var x=f.slots[from],y=f.slots[to];S.mgOpen=null;if(!isModel(x)||!isModel(y)||x===y)return;
 y.src=y.src.concat(x.src);freeAt(a,f,from)}
function canSplit(a,f,x){var s=f.slots[x.home];return!!(s&&s.pad)||f.slots.length<(a.max_filaments||16)}
/* « separer » : la couleur k d'une ligne fusionnee retrouve sa ligne, avec le profil propose par l'analyse */
function splitRow(a,f,si,k){var sl=f.slots[si],x=parts(f,sl)[k];S.mgOpen=null;if(!x||k<1)return;noOffer(a)[pairKey(sl,x)]=1;
 if(S.mgMem&&S.mgMem.tok==a.token)S.mgMem.groups=S.mgMem.groups.map(function(g){return g.filter(function(k){return k!=x.src[0]})}).filter(function(g){return g.length>1});
 sl.src=sl.src.filter(function(i){return x.src.indexOf(i)<0});
 var r=copyAtom(x),h=x.home,nx=f.slots.filter(function(s){return!s.extra&&!s.mix}).length;
 if(f.slots[h]&&f.slots[h].pad&&!isComp(f,f.slots[h]))f.slots[h]=r;else f.slots.splice(Math.min(h,nx),0,r);
 f.slots.forEach(function(s,i){s.n=i+1})}
/* couleurs pareilles : meme profil et couleur presque identique ; [fichier, ligne gardee, ligne a fusionner] */
function near(c1,c2){c1=String(c1||"").replace("#","");c2=String(c2||"").replace("#","");if(c1.length<6||c2.length<6)return false;
 for(var i=0;i<6;i+=2)if(Math.abs(parseInt(c1.substr(i,2),16)-parseInt(c2.substr(i,2),16))>10)return false;return true}
/* matiere imprimee d'une ligne : celle de son profil, sinon celle du modele */
function matOf(a,sl){var b=(a.profiles[sl.base]||{}).base;return b&&b!="?"?b:(sl.ftype||"?")}
/* paires separees a la main : plus proposees pour ce 3MF */
function pairKey(x,y){return[x.src[0],y.src[0]].sort(function(u,v){return u-v}).join("|")}
function noOffer(a){if(S.noTok!=a.token){S.noTok=a.token;S.noPairs={}}return S.noPairs}
function twins(a){var out=[],skip=noOffer(a);if(a.one_color)return out;
 a.files.forEach(function(f,fi){var rows=[];f.slots.forEach(function(s,i){if(isModel(s)&&!s.mix)rows.push(i)});
  rows.forEach(function(j,jj){for(var ii=0;ii<jj;ii++){var i=rows[ii],x=f.slots[i],y=f.slots[j];
   if(!isComp(f,y)&&matOf(a,x)==matOf(a,y)&&near(slotCol(a,x),slotCol(a,y))&&!skip[pairKey(x,y)]){out.push([fi,i,j]);break}}})});return out}
/* « Fusionner avec », au bout de la liste des profils d'une couleur du modele : les autres couleurs du fichier */
var MERGE_ICON='<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 2v3.2c0 1.7 1.2 3 2.9 3.4L8 9.1l2.1-.5C11.8 8.2 13 6.9 13 5.2V2M8 9.1V14M5.6 11.7 8 14l2.4-2.3" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';
/* bouton « Fusionner » d'une couleur du modele (au moins deux couleurs, pas « Tout en une couleur ») et, ouvert,
   le choix de la couleur qui la prend sur son filament */
function canMerge(a,f,sl){return!a.one_color&&isModel(sl)&&!sl.mix&&!isComp(f,sl)&&f.slots.filter(function(y){return isModel(y)&&!y.mix}).length>1}
function mgChooser(a,f,fi,si){var sl=f.slots[si],h='<div class="mgc" role="group" aria-label="'+esc(t("grp_merge"))+'"><span class="lb">'+esc(t("grp_merge"))+'</span>';
 f.slots.forEach(function(y,j){if(y!==sl&&isModel(y)&&!y.mix)h+='<button class="mgt" data-mf="'+fi+'" data-ms="'+si+'" data-mt="'+j+'">'+dot(slotCol(a,y))+'<span>'+esc(y.n+" · "+cap1(rowName(f,y)))+'</span></button>'});
 return h+'<button class="mgx">'+esc(t("cancel"))+'</button></div>'}
function mergeOpts(a,f,sl){if(a.one_color||!isModel(sl)||sl.mix||isComp(f,sl))return"";var o="";
 f.slots.forEach(function(y,j){if(y!==sl&&isModel(y)&&!y.mix)o+='<option value="m'+j+'">'+esc(y.n+" · "+cap1(rowName(f,y)))+'</option>'});
 return o?'<optgroup label="'+esc(t("grp_merge"))+'">'+o+'</optgroup>':""}
/* plaques : la vignette repeinte avec tes couleurs (0.9.0 ; plus grande, en grand au clic), sinon celle du 3MF, sinon les couleurs */
function renderPlates(a){var npv=a.plates.filter(pvHas).length,np=a.plates.length;$("plates").className="plates"+(npv?(np==1?" pv1":np==2?" pv2":" pvn"):"");
 $("plates").innerHTML=a.plates.map(function(p){var img=pvHas(p)?'<button class="pvb" data-pv="'+p.index+'" title="'+esc(t("pv_zoom"))+'" aria-label="'+esc(t("pv_zoom")+" : "+pvName(p))+'"><img class="pvi" data-pv="'+p.index+'" src="'+esc(pvSrc(p))+'" alt=""></button>':p.thumb?'<img src="'+p.thumb+'" alt="">':'';
  return '<div class="plate"><div class="pv">'+(img||pvDots(a,p,20))+'</div><div class="pl"><span class="num gr">'+p.id+'</span><span>'+esc(/^(plaque|plate)\s*\d+$/i.test(p.name||"")?"":p.name||"")+'</span><span class="ds"'+(img?' data-pv="'+p.index+'">'+pvDots(a,p,10):'>')+'</span></div></div>'}).join("");}
function renderAnalysis(a,fresh){S.an=a;S.token=a.token;if(a.one_per_plate!=null)S.onePer=!!a.one_per_plate;var h="";a.files.forEach(initAtoms);mixRefresh(a);
 a.files.forEach(function(f,fi){
  h+='<div class="grp"'+(fi?' style="margin-top:18px"':'')+'>'+(a.files.length>1?'<h3>'+esc(t("file_n",fi+1))+esc(f.name)+' <span>'+esc(colors(f.colors))+' → '+esc(t("n_filaments",f.slots.length))+'</span></h3>':'');
  h+='<div class="th"><span></span><span>'+esc(t("th_color"))+'</span><span>'+esc(t("th_plates"))+'</span><span>'+esc(t("th_profile"))+'</span></div>';
  var pads=[],nex=0,maxF=a.max_filaments||16;
  /* une ligne par filament du projet : couleur du modele, case libre de la U1 (pad) ou couleur en plus (extra) */
  f.slots.forEach(function(sl,si){if(sl.mix){h+=mixRowHtml(a,f,fi,sl,si);return}var p=a.profiles[sl.base]||{},free=sl.pad||sl.extra,ps=parts(f,sl),wt=[];
   /* matiere de chaque couleur de la ligne (plusieurs si elle est fusionnee) */
   (ps.length?ps:free?[]:[sl]).forEach(function(x){var ft=x.ftype;if(ft&&ft!="?"&&p.base&&p.base!="?"&&p.base!=ft&&wt.indexOf(ft)<0)wt.push(ft)});
   var warn=wt.map(function(ft){return '<div class="warn"><i class="mk"></i>'+esc(t("warn_material",ft,p.base))+'</div>'}).join("");
   /* couleurs fusionnees dans cette ligne : « + bleu (separer) » */
   var mg=ps.slice(1).map(function(x,k){return '<div class="sub mg">+ '+dot(x.color)+esc(x.name)+(canSplit(a,f,x)?' (<a class="split" data-mf="'+fi+'" data-ms="'+si+'" data-mk="'+(k+1)+'">'+esc(t("merge_split"))+'</a>)':'')+'</div>'}).join("");
   var col=slotCol(a,sl),extra=[];if(sl.pad)pads.push(sl.n);if(sl.extra)nex++;
   if(!free){if(sl.mixed)extra.push(esc(t("mixed")));if(sl.same>1&&!sl.merged)extra.push(esc(t("same_n",sl.same)));if(sl.mem!=null&&sl.base==sl.mem)extra.push(esc(t("mem_used")))}
   if(sl.pick)extra.push('<span class="changed">'+esc(t("color_changed"))+'</span> (<a class="reset" data-rf="'+fi+'" data-rs="'+si+'">'+esc(t(free?"color_reset_prof":"color_reset"))+'</a>)');
   var us=mixUsers(f,sl);if(us.length)extra.push(esc(t("mix_used",us.map(function(x){return x.n}).join(", "))));
   var nm=free?t(sl.pad?"pad_name":"extra_name"):sl.merged?t("all_colors",sl.merged):sl.name,sub=free?t(sl.pad?"pad_sub":"extra_sub"):sl.merged?t("all_colors_sub"):[sl.type,sl.preset].filter(Boolean).join(", ");
   h+='<div class="tr'+(sl.pad?' pad':'')+(sl.extra?' ex':'')+'"><span class="num'+(free?' gr':'')+'">'+sl.n+'</span><div class="cn"><input type="color" class="pick" data-cf="'+fi+'" data-cs="'+si+'" value="'+esc(String(col).slice(0,7))+'" title="'+esc(t("pick_color"))+'"><div class="tx"><div><b>'+esc(nm)+'</b> <span class="sub">'+esc(sub)+'</span></div>'+mg+(extra.length?'<div class="sub">'+extra.join(", ")+'</div>':'')+'</div></div>'
    +'<span class="pl">'+(free?'—':esc(platesOf(ps,sl).join(", ")))+'</span><div><div class="prof"><select data-f="'+fi+'" data-s="'+si+'" aria-label="'+esc(t("th_profile"))+'">'+profOpts(sl.base)+mergeOpts(a,f,sl)+'</select>'
    +(canMerge(a,f,sl)?'<button class="mgb'+(S.mgOpen==fi+":"+si?' on':'')+'" data-mf="'+fi+'" data-ms="'+si+'" title="'+esc(t("merge_btn_t"))+'" aria-label="'+esc(t("merge_btn_t"))+'" aria-expanded="'+(S.mgOpen==fi+":"+si)+'">'+MERGE_ICON+'<span>'+esc(t("merge_btn"))+'</span></button>':'')
    +(canMix(a,f,sl)?'<button class="mxb" data-xf="'+fi+'" data-xs="'+si+'" title="'+esc(t("mix_btn_t"))+'" aria-label="'+esc(t("mix_btn_t"))+'">'+MIX_ICON+'<span>'+esc(t("mix_btn"))+'</span></button>':'')
    +(sl.extra&&!us.length?'<button class="rmc" data-rf="'+fi+'" data-rs="'+si+'" title="'+esc(t("remove_color"))+'" aria-label="'+esc(t("remove_color"))+'">×</button>':'')+'</div>'
    +(S.mgOpen==fi+":"+si&&canMerge(a,f,sl)?mgChooser(a,f,fi,si):'')+warn+'</div></div>'});
  var pk=a.printer&&a.printer.kind&&a.printer.kind!="tools"?"pads_box_":"pads_";   /* tetes de la U1, ou emplacements de ta boite */
  if(pads.length)h+='<div class="muted small" style="margin-top:6px">'+esc(pads.length>1?t(pk+"many",pads.slice(0,-1).join(", "),pads[pads.length-1]):t(pk+"one",pads[0]))+'</div>';
  if(nex)h+='<div class="muted small" style="margin-top:6px">'+esc(t("extras_note"))+'</div>';
  var full=f.slots.length>=maxF;
  h+='<div class="addrow"><button class="addc" data-af="'+fi+'"'+(full?' disabled':'')+'>'+esc(t("add_color"))+'</button>'+(full?'<span class="muted small">'+esc(t("max_colors",maxF))+'</span>':'')+'</div>';
  h+='</div>'});
 $("analysis").innerHTML=h;
 /* left column: the U1 burps, the plates, what to know, one file per plate */
 var ncol=a.filaments.length;$("miniSay").textContent=t("u1_burp",colors(ncol));
 renderPlates(a);
 var nn="",maxf=0;a.files.forEach(function(f){maxf=Math.max(maxf,f.slots.filter(function(s){return!s.pad&&!s.extra&&!s.mix}).length)});
 capNotes(a,maxf,a.plates.length>1&&!S.onePer).forEach(function(n){nn+='<div><i class="mk'+(n[0]?" "+n[0]:"")+'"></i><span>'+esc(n[1])+'</span></div>'});
 twins(a).slice(0,3).forEach(function(w){var f=a.files[w[0]];
  nn+='<div><i class="mk teal"></i><span>'+esc((a.files.length>1?t("file_n",w[0]+1):"")+t("merge_offer",f.slots[w[1]].n,f.slots[w[2]].n))+' <button class="mrg" data-mf="'+w[0]+'" data-mi="'+w[1]+'" data-mj="'+w[2]+'">'+esc(t("merge_do"))+'</button></span></div>'});
 a.warnings.forEach(function(w){nn+='<div><i class="mk"></i><span>'+esc(w)+'</span></div>'});
 if(a.not_ready)nn+='<div><i class="mk coral"></i><span>'+esc(a.not_ready)+'</span></div>';
 if(!nn)nn='<div><i class="mk grey"></i><span>'+esc(t("all_good"))+'</span></div>';
 $("notes").innerHTML=nn;
 var sup=a.supports;
 $("opWrap").innerHTML=(a.plates.length>1?'<label class="check"><input type="checkbox" id="onePer"'+(S.onePer?" checked":"")+'><span>'+esc(t("one_per_plate"))+'<small>'+esc(t("one_per_hint",a.plates.length))+'</small></span></label>':'')
  +(oneColOk(a)?'<label class="check"><input type="checkbox" id="oneCol"'+(a.one_color?" checked":"")+'><span>'+esc(t("one_color"))+'<small>'+esc(t("one_color_hint"))+'</small></span></label>':'')
  +(sup?'<label class="check"><input type="checkbox" id="keepSup"'+(sup.keep?" checked":"")+'><span>'+esc(t("sup_keep"))+'<small>'+esc(cap1(sup.desc.join(", "))+stop()+t("sup_hint"))+'</small></span></label>':'');
 $("dest").innerHTML=esc(a.files.length>1?t("created_n",a.dest_hint):t("created_1",a.dest_hint));
 var cv=$("convert");cv.textContent=a.files.length>1?t("convert_n",a.files.length):t("convert");cv.disabled=!!a.not_ready;
 memMerges(a);if(V()=="an")renderHead();if(fresh)top();
 var op=$("onePer");if(op)op.onchange=function(){S.onePer=op.checked;send({command:"replan",token:S.token,template:S.choice,one_per_plate:S.onePer})};
 /* supports de l'auteur : nouvelle analyse, tes choix restent (le plugin les reporte, « kept ») */
 var oc=$("oneCol");if(oc)oc.onchange=function(){oc.disabled=true;send({command:"replan",token:S.token,template:S.choice,one_per_plate:S.onePer,one_color:oc.checked})};
 var ks=$("keepSup");if(ks)ks.onchange=function(){ks.disabled=true;send({command:"replan",token:S.token,template:S.choice,one_per_plate:S.onePer,supports:ks.checked})};
 each("select[data-f]",function(sel){sel.onchange=function(){var f=a.files[+sel.getAttribute("data-f")],si=+sel.getAttribute("data-s"),v=String(sel.value);
  if(v.charAt(0)=="m")mergeRows(a,f,si,+v.slice(1));else f.slots[si].base=+v;renderAnalysis(a)}});
 each("button.mrg",function(b){b.onclick=function(){mergeRows(a,a.files[+b.getAttribute("data-mf")],+b.getAttribute("data-mj"),+b.getAttribute("data-mi"));renderAnalysis(a)}});
 each("a.split",function(x){x.onclick=function(){splitRow(a,a.files[+x.getAttribute("data-mf")],+x.getAttribute("data-ms"),+x.getAttribute("data-mk"));renderAnalysis(a)}});
 /* bouton « Fusionner » : ouvre le choix sous la ligne ; une couleur choisie prend celle-ci sur son filament */
 each("button.mgb",function(b){b.onclick=function(){var k=b.getAttribute("data-mf")+":"+b.getAttribute("data-ms");S.mgOpen=S.mgOpen==k?null:k;S.mgFocus=!!S.mgOpen;renderAnalysis(a)}});
 each("button.mgt",function(b){b.onclick=function(){mergeRows(a,a.files[+b.getAttribute("data-mf")],+b.getAttribute("data-ms"),+b.getAttribute("data-mt"));renderAnalysis(a)}});
 each("button.mgx",function(b){b.onclick=function(){var k=S.mgOpen;S.mgOpen=null;renderAnalysis(a);var o=k&&document.querySelector('button.mgb[data-mf="'+k.split(":")[0]+'"][data-ms="'+k.split(":")[1]+'"]');if(o)o.focus()}});
 if(S.mgFocus){S.mgFocus=false;var c=document.querySelector(".mgc button");if(c)c.focus()}
 each("input.pick",function(inp){inp.onchange=function(){var sl=a.files[+inp.getAttribute("data-cf")].slots[+inp.getAttribute("data-cs")],v=inp.value.toUpperCase(),was=sl.pick;delete sl.pick;if(v!=String(slotCol(a,sl)).slice(0,7).toUpperCase())sl.pick=v;else if(!was)return;renderAnalysis(a)}});
 each("button.addc",function(b){b.onclick=function(){var f=a.files[+b.getAttribute("data-af")];if(f.slots.length>=(a.max_filaments||16))return;
  f.slots.splice(mixStart(f),0,{n:0,src:[],extra:true,base:nextBase(a,f),pick:null});f.slots.forEach(function(s,i){s.n=i+1});renderAnalysis(a)}});
 /* « Melange » : la fenetre de melange ; une ligne en melange : la pastille ou « modifier » la rouvre, « defaire » */
 each("button.mxb,button.mixsw,a.mxe",function(b){b.onclick=function(){mixFor(a,+b.getAttribute("data-xf"),+b.getAttribute("data-xs"),b)}});
 each("a.mxu",function(x){x.onclick=function(){var fi=+x.getAttribute("data-xf"),f=a.files[fi],si=+x.getAttribute("data-xs"),sl=f.slots[si],at=sl&&atomOf(f,sl);
  mixOut(f,si,at?at.home:0,at?at.base:null);f.slots.forEach(function(s,i){s.n=i+1});renderAnalysis(a);var nb=document.querySelector('button.mxb[data-xf="'+fi+'"][data-xs="'+f.slots.indexOf(sl)+'"]');if(nb)nb.focus()}});
 each("button.rmc",function(b){b.onclick=function(){var f=a.files[+b.getAttribute("data-rf")];f.slots.splice(+b.getAttribute("data-rs"),1);f.slots.forEach(function(s,i){s.n=i+1});renderAnalysis(a)}});
 each("a.reset",function(x){x.onclick=function(){delete a.files[+x.getAttribute("data-rf")].slots[+x.getAttribute("data-rs")].pick;renderAnalysis(a)}});pvRefresh();planSync(a)}
/* couleur d'une ligne : choisie, sinon celle du modele, sinon (case libre, couleur en plus) celle que donne le profil */
function slotCol(a,sl){if(sl.mix)return sl.mixCol||"#808080";return sl.pick||(sl.pad||sl.extra||sl.merged?((a.profiles[sl.base]||{}).fill||"#808080"):sl.color)}
/* ---- melange (0.10.0) dans l'onglet : bouton « Melange » d'une couleur du modele, ligne faite en melange ---- */
var MIX_ICON='<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="6" cy="8" r="4.3" fill="none" stroke="currentColor" stroke-width="1.5"/><circle cx="10" cy="8" r="4.3" fill="none" stroke="currentColor" stroke-width="1.5"/></svg>';
/* couleur, fond et profil de chaque ligne en melange (ceux de son premier filament, comme Orca) */
function mixRefresh(a){a.files.forEach(function(f){f.slots.forEach(function(sl){if(!sl.mix)return;var rows=mixRowsOf(f,sl);sl.mixBad=!rows;
 if(!rows){sl.mixCol=sl.mixBg="#808080";return}sl.base=rows[0].base;var cols=rows.map(function(r){return String(slotCol(a,r)).slice(0,7)});
 sl.mixCol=mixHex(cols,sl.mix.r);sl.mixBg=mixBg(sl.mix,cols)})})}
/* une couleur du modele peut etre faite en melange s'il reste au moins deux vrais filaments, et de la place */
function canMix(a,f,sl){if(a.one_color||!(isModel(sl)||sl.extra)||sl.mix||isComp(f,sl))return false;var si=f.slots.indexOf(sl),pr=a.printer||{},pos=pr.positions||pr.heads||4;
 return mixPhys(f).length-1>=2&&f.slots.length+(si<pos?1:0)<=(a.max_filaments||16)}
function atomOf(f,sl){var k=sl.src&&sl.src[0],r=null;(f.atoms||[]).forEach(function(x){if(x.src.indexOf(k)>=0)r=x});return r}
function mixNameOf(a,f,s){return cap1(s.pad?t("pad_name"):s.extra?t("extra_name"):rowName(f,s))}
function mixSum(f,sl){var rows=mixRowsOf(f,sl);if(!rows)return"";var m=sl.mix,ns=rows.map(function(r){return r.n});
 return t("mix_of",m.g&&rows.length==2?(m.d?ns.slice().reverse():ns).join(" → ")+", "+t("mix_grad_s"):ns.join(" + ")+", "+m.r.join(" % / ")+" %")}
function mixRowHtml(a,f,fi,sl,si){var p=a.profiles[sl.base]||{},rows=mixRowsOf(f,sl),ps=parts(f,sl),wt=[],warn="";
 (ps.length?ps:[sl]).forEach(function(x){var ft=x.ftype;if(ft&&ft!="?"&&p.base&&p.base!="?"&&p.base!=ft&&wt.indexOf(ft)<0)wt.push(ft)});
 warn=wt.map(function(ft){return '<div class="warn"><i class="mk"></i>'+esc(t("warn_material",ft,p.base))+'</div>'}).join("");
 var ts=[];(rows||[]).forEach(function(r){var m=matOf(a,r);if(m&&m!="?"&&ts.indexOf(m)<0)ts.push(m)});
 if(!rows)warn+='<div class="warn"><i class="mk coral"></i>'+esc(t("mix_bad"))+'</div>';else if(ts.length>1)warn+='<div class="warn"><i class="mk coral"></i>'+esc(t("mix_same",ts.join(" / ")))+'</div>';
 var at='data-xf="'+fi+'" data-xs="'+si+'"';
 var nm=sl.extra?t("extra_name"):rowName(f,sl);
 return '<div class="tr mxrow'+(sl.extra?' ex':'')+'"><span class="num">'+sl.n+'</span><div class="cn"><button class="mixsw" '+at+' style="background:'+esc(sl.mixBg||"#808080")+'" title="'+esc(t("mix_edit"))+'" aria-label="'+esc(t("mix_title",mixNameOf(a,f,sl))+" : "+t("mix_edit"))+'"></button>'
  +'<div class="tx"><div><b>'+esc(nm)+'</b> <span class="sub">'+esc(mixSum(f,sl))+'</span></div>'
  +ps.slice(1).map(function(x){return '<div class="sub mg">+ '+dot(x.color)+esc(x.name)+'</div>'}).join("")
  +'<div class="sub"><a class="mxe" '+at+'>'+esc(t("mix_edit"))+'</a> · <a class="mxu" '+at+'>'+esc(t("mix_undo"))+'</a></div></div></div>'
  +'<span class="pl">'+esc(sl.extra?"—":platesOf(ps,sl).join(", "))+'</span><div><div class="prof mxp"><span class="sub">'+esc(rows?t("mix_prof",rows[0].n)+" · "+(p.name||p.type||"?"):"—")+'</span>'
  +(sl.extra?'<button class="rmc" data-rf="'+fi+'" data-rs="'+si+'" title="'+esc(t("remove_color"))+'" aria-label="'+esc(t("remove_color"))+'">×</button>':'')+'</div>'+warn+'</div></div>'}
/* fenetre de melange pour la ligne si (nouveau melange, ou celui de la ligne) */
/* place liberee par une ligne qui devient un melange : case libre sur une tete, rien pour une couleur en plus */
function mixFree(a,f){return function(i){if(f.slots[i]&&f.slots[i].extra)f.slots.splice(i,1);else freeAt(a,f,i)}}
function mixFor(a,fi,si,back){var f=a.files[fi],sl=f&&f.slots[si];if(!sl||!(isModel(sl)||sl.extra))return;mixRefresh(a);
 var list=[];f.slots.forEach(function(s,i){if(s.mix||s===sl)return;list.push({k:mixId(s),n:s.n,color:String(slotCol(a,s)).slice(0,7),name:mixNameOf(a,f,s),type:matOf(a,s)})});
 if(list.length<2)return;var pr=a.printer||{};
 var tg=sl.extra?sl.pick||(a.profiles[sl.base]||{}).fill:sl.pick||sl.color;
 mixOpen({title:t("mix_title",mixNameOf(a,f,sl)),target:String(tg||"#808080").slice(0,7),tlabel:sl.extra?t("mix_want"):null,list:list,cur:sl.mix&&mixRowsOf(f,sl)?sl.mix:null,purge:(pr.kind||"tools")!="tools",back:back,
  ok:function(res){if(sl.mix)sl.mix=res;else mixPut(f,f.slots.indexOf(sl),res,mixFree(a,f));f.slots.forEach(function(s,i){s.n=i+1});renderAnalysis(a);
   var e=document.querySelector('button.mixsw[data-xf="'+fi+'"][data-xs="'+f.slots.indexOf(sl)+'"]');if(e)e.focus()}})}
/* nouvelle analyse du meme 3MF : les melanges refaits (fichier par fichier) */
function carryMixes(old,a){if(!old||old.files.length!=a.files.length)return;
 a.files.forEach(function(f,fi){mixCarry(old.files[fi],f,function(i,res){mixPut(f,i,res,mixFree(a,f))});f.slots.forEach(function(s,k){s.n=k+1})})}
/* ---- apercu des couleurs dans l'onglet (0.9.0) : vignettes des plaques repeintes avec tes couleurs, en grand au clic ---- */
function plateOf(i){var a=S.an;if(!a)return null;for(var k=0;k<a.plates.length;k++)if(a.plates[k].index==i)return a.plates[k];return null}
/* couleur de chaque filament du modele sur la plaque p avec tes choix : couleur choisie, fusion (la couleur de sa ligne), « Tout en une couleur » */
function pvCols(a,p){var cols={};a.files.forEach(function(f){if((f.plates||[]).indexOf(p.index)<0)return;f.slots.forEach(function(sl){if(!isModel(sl))return;var c=String(slotCol(a,sl)).slice(0,7);sl.src.forEach(function(i){cols[i]=c})})});return cols}
function pvSrc(p){return pvUrl(S.an,p,S.pvBefore?null:pvCols(S.an,p))}
function pvChanged(a){return a.plates.some(function(p){return pvHas(p)&&!!pvNew(a,p,pvCols(a,p))})}
function pvToggle(){var b=!!S.pvBefore;return '<span class="pvt" role="group"><button class="pvo'+(b?' on':'')+'" data-pb="1" aria-pressed="'+b+'">'+esc(t("pv_model"))+'</button><button class="pvo'+(b?'':' on')+'" data-pb="0" aria-pressed="'+!b+'">'+esc(t("pv_mine"))+'</button></span>'}
/* pastilles d'une plaque : tes couleurs (celles du modele si « Couleurs du modele » est choisi) */
function pvDots(a,p,size){var cols=S.pvBefore?{}:pvCols(a,p);return p.filaments.map(function(i){return dot(cols[i]||fil(i).color,size)}).join("")}
/* legende du grand apercu : la couleur du modele, puis la tienne si elle change */
function pvLegend(a,p){var cols=pvCols(a,p);return p.filaments.map(function(i){var m=fil(i),c=cols[i],ch=c&&pvHex(c)!=pvHex(m.color);
 return '<span>'+dot(m.color)+(ch?'<i class="ar">→</i>'+dot(c):'')+esc(cap1(m.name))+'</span>'}).join("")}
function pvName(p){return cap1(t("plate1"))+" "+p.id+(p.name&&!/^(plaque|plate)\s*\d+$/i.test(p.name)?" · "+p.name:"")}
/* images pretes (moteur) : chaque vignette prend la sienne */
function pvDone(st){if(!S.an)return;if(st){renderPlates(S.an);pvRefresh();renderHead();return}each("img.pvi",function(im){var p=plateOf(+im.getAttribute("data-pv"));if(!p)return;var u=pvSrc(p);if(u&&im.getAttribute("src")!=u)im.setAttribute("src",u)})}
function pvRefresh(){var a=S.an;if(!a)return;var ch=pvChanged(a);if(!ch)S.pvBefore=false;$("pvTog").innerHTML=ch?pvToggle():"";
 each("#plates .ds[data-pv]",function(d){var p=plateOf(+d.getAttribute("data-pv"));if(p)d.innerHTML=pvDots(a,p,10)});
 if(S.pvOpen!=null)pvBig();pvDone()}
function pvBig(){var a=S.an,p=a&&plateOf(S.pvOpen);if(!p||!pvHas(p)||V()!="an"){pvClose();return}
 $("pvTitle").textContent=pvName(p);$("pvX").setAttribute("aria-label",t("close"));
 $("pvImg").setAttribute("data-pv",p.index);$("pvImg").src=pvSrc(p);$("pvTog2").innerHTML=pvChanged(a)?pvToggle():"";$("pvLeg").innerHTML=pvLegend(a,p);
 $("pvDlg").querySelector("p").textContent=t(p.pv.ids?"pv_note2":"pv_note");$("pvImg").classList.toggle("dr",!!p.pv.ids);$("pvDlg").classList.remove("hidden")}
function pvClose(){if(S.pvOpen==null)return;var i=S.pvOpen;S.pvOpen=null;$("pvDlg").classList.add("hidden");
 var b=document.querySelector('#plates button.pvb[data-pv="'+i+'"]');if(b)b.focus()}
document.addEventListener("click",function(e){var b=e.target.closest&&e.target.closest("button.pvb,button.pvo,#pvX");
 if(!b){if(e.target===$("pvDlg"))pvClose();return}
 if(b.id=="pvX")pvClose();
 else if(b.classList.contains("pvb")){S.pvOpen=+b.getAttribute("data-pv");pvBig();$("pvX").focus()}
 else{var v=b.getAttribute("data-pb")=="1",big=!!b.closest("#pvDlg");if(S.pvBefore!=v){S.pvBefore=v;pvRefresh();
  var nb=(big?$("pvTog2"):$("pvTog")).querySelector('button[data-pb="'+(v?1:0)+'"]');if(nb)nb.focus()}}});
document.addEventListener("keydown",function(e){if(e.key=="Escape"&&S.pvOpen!=null){e.stopImmediatePropagation();pvClose()}},true);
/* plus de couleurs que ton imprimante n'en tient a la fois : [[marque, texte]...] */
function capNotes(a,maxf,split){var P=a.printer||{kind:"tools",capacity:4,u1:true,short:"U1"},out=[];
 if(maxf<=(P.capacity||1))return out;
 if(P.u1){out.push(["",t("need_ace",maxf)]);if(split)out.push(["grey",t("need_ace2")]);return out}
 out.push(["",P.kind=="tools"?t("need_heads",maxf,P.capacity,P.short):P.kind=="single"?t("need_one",maxf):t("need_box",maxf,P.capacity,P.short)]);
 if(split&&P.kind!="single")out.push(["grey",t("need_split")]);return out}
/* « Tout en une couleur » : une imprimante a une bobine, un modele a plusieurs couleurs */
function oneColOk(a){return!!(a.one_color||(a.printer&&a.printer.kind=="single"&&a.filaments.length>1))}
/* couleur envoyee au plugin : rien pour garder celle du modele ou de la case des reglages ; une ligne fusionnee
   garde celle qu'elle montre (sa premiere couleur), pas celle de la bobine */
function sendCol(a,sl,f){if(sl.pick)return sl.pick;if(f&&parts(f,sl).length>1)return sl.known===false?null:String(sl.color||"#808080").slice(0,7);if(!(sl.pad||sl.extra||sl.merged))return null;var p=a.profiles[sl.base]||{};return p.group!="slot"&&p.color?String(p.color).slice(0,7):null}
/* plan envoye au plugin : a la conversion, et a chaque changement (le panneau de Preparer montre et convertit le meme) */
function planOf(a){mixRefresh(a);return a.files.map(function(f){return{plates:f.plates,slots:f.slots.map(function(sl){var mx=sl.mix&&mixPlanOf(f,sl);
 return mx?{src:sl.src,base:sl.base,color:null,extra:!!sl.extra,mix:mx}:{src:sl.src,base:sl.base,color:sl.mix?null:sendCol(a,sl,f),extra:!!sl.extra}})}})}
var lastPlan="";
/* plan venu du panneau de Preparer : profils, couleurs choisies, couleurs en plus, fusions. false s'il ne va pas avec cette analyse. */
function applyPlan(a,files){if(!files||files.length!=a.files.length)return false;
 var next=files.map(function(pf,fi){var f=a.files[fi],used=[],ok=true,pm=[];initAtoms(f);
  var rows=(pf.slots||[]).map(function(ps,i){var src=ps.src||[],c=ps.color?String(ps.color).slice(0,7).toUpperCase():null,p=a.profiles[ps.base]||{},o;pm.push(ps.mix&&(src.length||ps.extra)?ps.mix:null);
   if(src.length){var pt=partsOf(f,src);if(!pt||pt.some(function(x){return used.indexOf(x)>=0})){ok=false;return null}used=used.concat(pt);
    var hd=pt[0];o=rowOfAtom(f,hd)||copyAtom(hd);o.src=src.slice();o.base=+ps.base;delete o.mix;
    if(c&&!ps.mix&&!(pt.length>1&&c==String(hd.color||"").slice(0,7).toUpperCase()))o.pick=c;else if(!ps.mix)delete o.pick;return o}
   var pc=p.group!="slot"&&p.color?String(p.color).slice(0,7).toUpperCase():null;o={n:i+1,src:[],base:+ps.base,pick:c&&c!=pc?c:null};
   if(ps.extra)o.extra=true;else{o.pad=true;if(!o.pick)delete o.pick}return o});
  if(ok&&rows.every(function(r){return!!r})&&!mixLink(rows,pm))ok=false;
  return ok&&used.length==f.atoms.length?rows:null});
 if(next.some(function(x){return!x}))return false;
 a.files.forEach(function(f,fi){f.slots=next[fi];f.slots.forEach(function(s,i){s.n=i+1})});
 return true}
function planSync(a){if(!a||!a.token)return;var p=planOf(a),k=a.token+"|"+JSON.stringify(p);if(k==lastPlan)return;lastPlan=k;send({command:"plan",token:a.token,files:p})}
/* couleur en plus : prend la premiere case de tes reglages pas encore dans le fichier */
function nextBase(a,f){var used={};f.slots.forEach(function(s){used[s.base]=1});for(var i=0;i<a.profiles.length;i++)if(a.profiles[i].group=="slot"&&!used[i])return i;return f.slots.length?f.slots[f.slots.length-1].base:0}
/* nouveau plan ou nouvelle langue pour le meme fichier : les couleurs en plus restent (profil retrouve par son nom) */
function carryExtras(old,a){var ex=[];
 old.files.forEach(function(f,fi){f.slots.forEach(function(s){if(!s.extra)return;var p=old.profiles[s.base]||{},e={name:p.name,group:p.group,pick:s.pick||null};
  if(fi&&ex.some(function(x){return x.name==e.name&&x.group==e.group&&x.pick==e.pick}))return;ex.push(e)})});
 a.files.forEach(function(f){ex.forEach(function(e){if(f.slots.length>=(a.max_filaments||16))return;var b=-1;
  a.profiles.forEach(function(p,i){if(b<0&&p.name==e.name&&p.group==e.group)b=i});
  f.slots.push({n:f.slots.length+1,src:[],extra:true,base:b<0?nextBase(a,f):b,pick:e.pick})})})}
/* meme analyse, autre langue : fusions, profils et couleurs choisies restent */
function keepBases(old,a){carryMerges(old,a,false);
 if(old.files.length==a.files.length)a.files.forEach(function(f,fi){var of=old.files[fi],by={};of.slots.forEach(function(s){if(isModel(s))by[s.src[0]]=s});
  f.slots.forEach(function(sl,si){var o=isModel(sl)?by[sl.src[0]]:sl.pad&&of.slots[si]&&of.slots[si].pad?of.slots[si]:null;if(!o)return;
   sl.base=o.base;if(o.pick)sl.pick=o.pick;else delete sl.pick})});carryExtras(old,a);carryMixes(old,a)}
/* nouvelle analyse du meme 3MF : les couleurs fusionnees le restent (fichier par fichier, sinon dans chaque fichier
   ou elles sont ; keep : profil et couleur choisie de la ligne fusionnee repris, retrouves par le nom du profil) */
function carryMerges(old,a,keep){var same=old.files.length==a.files.length;
 a.files.forEach(function(f,fi){initAtoms(f);
  (same?[old.files[fi]]:old.files).forEach(function(of){if(!of||!of.atoms)return;of.slots.forEach(function(os){var pt=parts(of,os);if(pt.length<2)return;
   var rows=[];pt.forEach(function(x){var r=rowFor(f,x);if(r&&rows.indexOf(r)<0)rows.push(r)});if(rows.length<2)return;
   var hd=rows[0];rows.slice(1).forEach(function(r){mergeRows(a,f,f.slots.indexOf(r),f.slots.indexOf(hd))});
   if(keep){var b=sameProf(old,a,os.base);if(b>=0)hd.base=b;if(os.pick)hd.pick=os.pick;else delete hd.pick}})})});
 /* et les fusions retenues quand tout etait dans un seul fichier (deux couleurs de plaques differentes ne sont
    ensemble dans aucun fichier d'« Un fichier par plaque » : elles se retrouvent au retour a un seul fichier) */
 if(S.mgMem&&S.mgMem.tok==a.token)a.files.forEach(function(f){S.mgMem.groups.forEach(function(g){var rows=[];
  g.forEach(function(k){var r=rowFor(f,{src:[k]});if(r&&rows.indexOf(r)<0)rows.push(r)});if(rows.length<2)return;
  var hd=rows[0];rows.slice(1).forEach(function(r){mergeRows(a,f,f.slots.indexOf(r),f.slots.indexOf(hd))})})})}
/* fusions du 3MF quand il est dans un seul fichier (cle = 1re couleur de chaque partie) */
function memMerges(a){if(a.files.length!=1||a.one_color)return;var f=a.files[0],g=[];
 f.slots.forEach(function(s){var ps=parts(f,s);if(ps.length>1)g.push(ps.map(function(x){return x.src[0]}))});S.mgMem={tok:a.token,groups:g}}
/* ligne de f qui a une des couleurs de x (une couleur d'une autre analyse du meme 3MF) */
function rowFor(f,x){for(var i=0;i<f.slots.length;i++){var s=f.slots[i];if(isModel(s)&&s.src.some(function(k){return x.src.indexOf(k)>=0}))return s}return null}
function sameProf(old,a,b){var p=old.profiles[b];if(!p)return-1;for(var i=0;i<a.profiles.length;i++)if(a.profiles[i].name==p.name&&a.profiles[i].group==p.group)return i;return-1}
$("convert").onclick=function(){var a=S.an;if(S.busy||!a)return;S.busy=true;S.conv=true;$("cancel").disabled=true;status("info",esc(t("converting")),true);
 send({command:"convert",token:S.token,template:S.choice,files:planOf(a)})};
/* ---- result: open it in Orca in 3 steps ---- */
function renderResult(r){S.res=r;var c=S.copied,h='<div class="gest">';
 h+='<div class="g'+(c?' done':' on')+'"><div class="hd"><span class="num'+(c?' gr':' teal')+'">'+(c?'✓':'1')+'</span><span class="h">'+esc(t("step_copy"))+'</span></div>';
 r.files.forEach(function(f){h+='<div class="file"><code>'+esc(f.path)+'</code><button class="'+(c?'':'go')+'" data-c="'+esc(f.path)+'">'+esc(t("copy_path"))+'</button></div>'+(f.warnings.length?'<div class="notes">'+f.warnings.map(function(w){return '<div><i class="mk"></i><span>'+esc(w)+'</span></div>'}).join("")+'</div>':'')});
 h+='</div><div class="g'+(c?' on':'')+'"><div class="hd"><span class="num'+(c?' teal':' gr')+'">2</span><b>'+esc(t("step_open"))+'</b><span class="k"><kbd>Ctrl</kbd>+<kbd>O</kbd></span></div></div>';
 h+='<div class="g"><div class="hd"><span class="num gr">3</span><b>'+esc(t("step_paste"))+'</b><span class="k"><kbd>Ctrl</kbd>+<kbd>V</kbd> <kbd>'+esc(t("key_enter"))+'</kbd></span></div></div></div>';
 h+='<div class="notes" style="margin-top:16px">'+r.files.map(function(f){return '<div><i class="mk grey"></i><span><b>'+esc(f.name)+'</b> : '+esc(colors(f.colors))+', '+esc(t("n_filaments",f.filaments))+', '+esc(plateLbl(f.plates.length))+' '+esc(f.plates.join(", "))+'</span></div>'}).join("")+'</div>';
 $("result").innerHTML=h;$("segs").innerHTML='<i class="'+(c?'done':'on')+'"></i><i class="'+(c?'on':'')+'"></i><i></i>';
 each("button[data-c]",function(b){b.onclick=function(){copy(b.getAttribute("data-c"));S.copied=true;renderResult(r);var nb=document.querySelector('button[data-c="'+CSS.escape(b.getAttribute("data-c"))+'"]');if(nb){nb.textContent=t("copied");setTimeout(function(){nb.textContent=t("copy_path")},1500)}}})}
function copy(x){try{navigator.clipboard.writeText(x)}catch(e){}var ta=document.createElement("textarea");ta.value=x;document.body.appendChild(ta);ta.select();try{document.execCommand("copy")}catch(e){}ta.remove()}
$("back").onclick=function(){if(S.an)view("an")};
$("again").onclick=function(){S.res=null;view("home");top()};
/* Annuler : retour a l'accueil sans convertir ; une analyse en cours est ignoree a son arrivee (reconnue a son
   jeton, donne par sa progression ; sinon la prochaine qui arrive) */
$("cancel").onclick=function(){if(S.conv)return;if(S.upId){send({command:"upload_drop",id:S.upId});S.upId=null;S.busy=false;eatHide()}else if(V()=="busy"&&S.busy){if(S.runTok)S.dead[S.runTok]=1;else S.skip++;S.runTok=null;S.busy=false;eatHide()}S.an=null;S.token=null;S.res=null;status();view("home");top()};
/* ---- converted files folder ---- */
function renderOut(){var o=S.out||{mode:"beside",dir:"",msg:""};each('input[name=out]',function(r){r.checked=r.value==o.mode});
 if(document.activeElement!==$("outDir"))$("outDir").value=o.dir||"";$("outMsg").textContent=o.msg||"";$("outMsg").className=o.error?"err small":"muted small";
 var w=o.mode=="folder"&&o.dir?o.dir:o.mode=="downloads"?t("out_downloads"):t("out_beside");$("fHome").innerHTML=esc(t("out_title"))+' <b>'+esc(w)+'</b>'}
function sendOut(mode){send({command:"outdir",mode:mode,dir:$("outDir").value.trim().replace(/^"|"$/g,"")})}
/* ---- reglages modifies dans la fenetre (0.11.0) : debut ----
   « Modifier » (ou un clic sur une tete, une bobine, le profil ou la plaque) : les reglages memorises de l'imprimante
   choisie se changent ici, sans repasser par Orca : filament et couleur de chaque tete ou emplacement, buse, profil
   d'impression, plaque. Seuls les reglages memorises changent, pas la selection d'Orca. E : la modification en cours
   ({wait, d : listes envoyees par le plugin, sel : choix, init : choix de depart, focus, err, saving}). */
var E=null;
function editable(){var x=tplOf();return!!(x&&x===S.tpl&&S.choice=="saved")}
function editOpen(focus){if(!editable())return;if(E&&E.d){editFocus(focus);return}
 E={wait:true,focus:focus||""};renderEdit();send({command:"edit_open"})}
function editClose(){if(!E)return;E=null;palClose(false);renderEdit()}
function editSlots(d){return d.profiles.filter(function(p){return p.group=="slot"})}
function editLabel(d,i){return (d.kind=="tools"&&i<d.heads)?"T"+(i+1):String(i+1)}
function editNozName(d,i){var nb=d.flows.length;return d.kind=="tools"?"T"+(i+1):nb==1?t("nozzle_card"):nb==2?t(i?"nozzle_right":"nozzle_left"):t("nozzle_n",i+1)}
function editInit(d){var sel={heads:{},flows:{},process:d.process||"",bed:d.bed||""};
 editSlots(d).forEach(function(p,i){sel.heads[i]={pick:i,color:String(p.color||"#808080").slice(0,7).toUpperCase()}});
 d.flows.forEach(function(f,i){sel.flows[i]=f||""});return sel}
function flowOpts(d,i,cur){return d.flow_choices[i].map(function(c){return '<option value="'+esc(c)+'"'+(c==cur?' selected':'')+'>'+esc(flow(c))+'</option>'}).join("")}
function editProfOpts(d,i,cur){var groups={slot:[],user:[],system:[],other:[]};
 d.profiles.forEach(function(p,j){var g=groups[p.group||"slot"]||groups.slot;g.push({p:p,i:j,on:j==cur})});
 return groupList(groups).map(function(g){return '<optgroup label="'+esc(g[0])+'">'+g[1].map(function(o){
  var p=o.p,lab=(p.group=="slot"?editLabel(d,o.i)+' · ':'')+(p.name||p.type)+(p.type&&p.type!="?"&&p.type!=p.name?' · '+p.type:'');
  return '<option value="'+o.i+'"'+(o.on?' selected':'')+'>'+esc(lab)+'</option>'}).join("")+'</optgroup>'}).join("")}
function processOpts(d,cur){var groups={slot:[],user:[],system:[],other:[]};
 d.processes.forEach(function(p,j){(groups[p.group]||groups.user).push({p:p,i:j,on:p.name==cur})});
 return groupList(groups).map(function(g){return '<optgroup label="'+esc(g[0])+'">'+g[1].map(function(o){
  return '<option value="'+esc(o.p.name)+'"'+(o.on?' selected':'')+'>'+esc(o.p.name)+'</option>'}).join("")+'</optgroup>'}).join("")}
function bedOpts(d,cur){return d.beds.map(function(b){return '<option value="'+esc(b)+'"'+(b==cur?' selected':'')+'>'+esc(cap1(BEDS[b]?t(BEDS[b]):b))+'</option>'}).join("")}
function renderEdit(){var ed=$("tplEdit"),rig=$("dlgRig"),btn=$("editTpl");if(!ed)return;
 var can=editable();if(E&&(!can||(E.d&&S.tpl&&E.d.key!=S.tpl.key))){E=null;palClose(false)}
 btn.classList.toggle("hidden",!can||!!E);rig.classList.toggle("hidden",!!(E&&(E.d||E.wait)));rig.classList.toggle("edok",can&&!E);
 ed.classList.toggle("hidden",!E);if(!E){ed.innerHTML="";return}
 if(!E.d){ed.innerHTML='<div class="edf">'+(E.err?'<div class="msg err"><i class="mk coral"></i><div class="grow">'+esc(E.err)+'</div></div>'
   :'<div class="muted small">'+esc(t("edit_loading"))+'</div>')+'<div class="eft"><span class="grow"></span><button id="edCancel">'+esc(t("cancel"))+'</button></div></div>';
  $("edCancel").onclick=editClose;return}
 var d=E.d,sel=E.sel,slots=editSlots(d),tools=d.kind=="tools",noz=tools&&d.flow_choices.some(function(c){return c.length}),
  h='<div class="edf"><div class="eg'+(noz?' n':'')+'"><span></span><span></span><span class="eh">'+esc(t("th_profile"))+'</span>'+(noz?'<span class="eh">'+esc(t("nozzle_card"))+'</span>':'');
 slots.forEach(function(p,i){var s=sel.heads[i];
  h+='<span class="el">'+esc(editLabel(d,i))+'</span><input type="color" class="pick" data-eh="'+i+'" value="'+esc(s.color)+'" aria-label="'+esc(t("edit_color")+" "+editLabel(d,i))+'" title="'+esc(t("edit_color"))+'">'
   +'<select data-ep="'+i+'" aria-label="'+esc(t("th_profile")+" "+editLabel(d,i))+'">'+editProfOpts(d,i,s.pick)+'</select>';
  if(noz)h+=(i<d.flow_choices.length&&d.flow_choices[i].length)?'<select data-ef="'+i+'" aria-label="'+esc(t("nozzle_card")+" "+editLabel(d,i))+'">'+flowOpts(d,i,sel.flows[i])+'</select>':'<span></span>'});
 h+='</div><div class="ex2">';
 if(!tools)d.flow_choices.forEach(function(c,i){if(c.length)h+='<label for="edF'+i+'">'+esc(editNozName(d,i))+'</label><select id="edF'+i+'" data-ef="'+i+'">'+flowOpts(d,i,sel.flows[i])+'</select>'});
 h+='<label for="edProc">'+esc(t("k_process"))+'</label><select id="edProc">'+processOpts(d,sel.process)+'</select>';
 h+='<label for="edBed">'+esc(t("edit_bed"))+'</label><select id="edBed">'+bedOpts(d,sel.bed)+'</select></div>';
 h+='<div class="eft"><span class="muted small grow">'+esc(E.err||t("edit_hint"))+'</span><button id="edCancel">'+esc(t("cancel"))+'</button><button class="go" id="edSave">'+esc(E.saving?"…":t("edit_save"))+'</button></div></div>';
 ed.innerHTML=h;if(E.err)ed.querySelector(".eft .grow").className="err small grow";
 each("#tplEdit input.pick",function(inp){inp.onchange=function(){sel.heads[+inp.getAttribute("data-eh")].color=String(inp.value).toUpperCase()}});
 each("#tplEdit select[data-ep]",function(s){s.onchange=function(){var i=+s.getAttribute("data-ep"),p=d.profiles[+s.value];sel.heads[i].pick=+s.value;
  /* comme Orca : un profil choisi donne sa couleur a la bobine (sauf un profil sans couleur) */
  if(p&&p.color){sel.heads[i].color=String(p.color).slice(0,7).toUpperCase();var c=document.querySelector('#tplEdit input.pick[data-eh="'+i+'"]');if(c)c.value=sel.heads[i].color}}});
 each("#tplEdit select[data-ef]",function(s){s.onchange=function(){sel.flows[+s.getAttribute("data-ef")]=s.value}});
 $("edProc").onchange=function(){sel.process=$("edProc").value};$("edBed").onchange=function(){sel.bed=$("edBed").value};
 $("edCancel").onclick=editClose;$("edSave").onclick=editSave;
 each("#tplEdit button,#tplEdit select,#tplEdit input",function(x){x.disabled=!!E.saving})}
function editFocus(k){var q=k.charAt(0),i=k.slice(1),el=null;
 if(q=="h")el=document.querySelector('#tplEdit select[data-ef="'+i+'"]')||document.querySelector('#tplEdit select[data-ep="'+i+'"]');
 else if(q=="f")el=document.querySelector('#tplEdit select[data-ep="'+i+'"]');
 else if(q=="n")el=document.querySelector('#tplEdit select[data-ef="'+i+'"]');
 else if(q=="p")el=$("edProc");else if(q=="b")el=$("edBed");
 el=el||document.querySelector("#tplEdit select");if(el)try{el.focus()}catch(e){}}
/* ce qui a change, pour le plugin ; rien : la fenetre se referme simplement */
function editSave(){if(!E||!E.d||E.saving)return;var d=E.d,a=E.sel,b=E.init,heads=[],flows={},any=false;
 Object.keys(a.heads).forEach(function(i){var x=a.heads[i],y=b.heads[i];if(x.pick!=y.pick||x.color!=y.color){heads.push({i:+i,pick:x.pick,color:x.color});any=true}});
 Object.keys(a.flows).forEach(function(i){if(a.flows[i]!=b.flows[i]){flows[i]=a.flows[i];any=true}});
 var m={command:"edit_apply",key:d.key,heads:heads,flows:flows,token:S.token||""};
 if(a.process!=b.process){m.process=a.process;any=true}if(a.bed!=b.bed){m.bed=a.bed;any=true}
 if(!any){editClose();return}
 E.saving=true;E.err="";renderEdit();send(m)}
function editMsg(m){if(m.command=="edit"){if(!E||!E.wait)return;var f=E.focus;E.wait=false;E.d=m;E.sel=editInit(m);E.init=editInit(m);renderEdit();editFocus(f||"x")}
 else if(m.command=="edit_error"){if(!E)return;E.wait=false;E.saving=false;E.err=m.text;renderEdit()}
 else if(m.command=="edit_done"){E=null;renderEdit()}}
/* un clic sur une tete, une bobine, le profil ou la plaque ouvre la modification sur cette ligne */
$("dlgRig").addEventListener("click",function(e){var el=e.target.closest&&e.target.closest("[data-ek]");if(!el||!editable())return;editOpen(el.getAttribute("data-ek"))});
$("dlgRig").addEventListener("keydown",function(e){if(e.key!="Enter"&&e.key!=" ")return;var el=e.target.closest&&e.target.closest("[data-ek]");if(!el||!editable())return;e.preventDefault();editOpen(el.getAttribute("data-ek"))});
$("editTpl").onclick=function(){editOpen("")};
/* ---- reglages modifies dans la fenetre : fin ---- */
/* ---- settings window ---- */
function openSet(){S.memForgot=false;renderMem();$("dlg").classList.remove("hidden");var r=document.querySelector('#tplChoices input:checked')||$("capture");if(r)r.focus()}
function closeSet(){editClose();$("dlg").classList.add("hidden")}
$("openSet").onclick=openSet;$("editSet").onclick=openSet;$("dlgClose").onclick=closeSet;$("dlgX").onclick=closeSet;
$("dlg").onclick=function(e){if(e.target===$("dlg"))closeSet()};
document.addEventListener("keydown",function(e){if(e.key=="Escape"&&!$("dlg").classList.contains("hidden")){if(E){editClose();var b=$("editTpl");if(b)b.focus()}else closeSet()}
 else if(e.key=="Escape"&&S.mgOpen&&S.an){var k=S.mgOpen.split(":");S.mgOpen=null;renderAnalysis(S.an);
  var o=document.querySelector('button.mgb[data-mf="'+k[0]+'"][data-ms="'+k[1]+'"]');if(o)o.focus()}});
function renderPmode(){each('input[name=pmode]',function(r){r.checked=r.value==S.pmode})}
/* memoire des choix : profils changes a la main, repris la fois suivante pour la meme couleur */
function renderMem(){var n=S.choices||0;$("memMsg").textContent=S.memForgot&&!n?t("mem_forgot"):(n?t("mem_count",n):"");$("forget").disabled=!n}
function relabel(){statics();renderTpl();renderOpened();renderRecent();renderOut();renderPmode();renderMem();
 if(S.an)renderAnalysis(S.an);if(S.res)renderResult(S.res);if(V()=="busy")skeleton();renderHead()}
orca.onMessage(function(m){if(!m||!m.command)return;if(m.token&&S.dead[m.token])return;
 if(m.command=="state"){$("ver").textContent="v"+m.version;S.tpl=m.saved;S.cur=m.current;S.printers=m.printers||[];if(!S.tpl)S.choice="current";else if(m.choice)S.choice=m.choice;
  if(m.lang_choice)S.langChoice=m.lang_choice;var nl=(m.lang&&L[m.lang])?m.lang:lang;lang=nl;
  S.opened=m.opened;if(m.cap!=null)$("capMsg").textContent=m.cap;if(m.out)S.out=m.out;if(m.panel)S.pmode=m.panel;if(m.choices!=null)S.choices=m.choices;relabel()}
 else if(m.command=="recent"){S.rec=m;renderRecent()}
 else if(m.command=="edit"||m.command=="edit_error"||m.command=="edit_done")editMsg(m)
 else if(m.command=="choices"){S.choices=m.n;renderMem()}
 else if(m.command=="preview"){if(S.an&&S.an.token==m.token){pvTake(S.an,m.plates);renderPlates(S.an);pvRefresh();renderHead()}}
 else if(m.command=="analysis"){(m.files||[]).forEach(initAtoms);S.mgOpen=null;
  if(m.relabel){if(S.an&&S.an.token==m.token){keepBases(S.an,m);renderAnalysis(m,false)}return}
  if(S.skip>0){S.skip--;return}
  S.runTok=null;
  /* nouveau plan du meme fichier : fusions et couleurs en plus reportees (kept : tes autres choix y sont deja) */
  if(S.an&&S.an.token==m.token){carryMerges(S.an,m,!!m.kept);if(!m.kept)carryExtras(S.an,m);carryMixes(S.an,m)}
  S.busy=false;S.copied=false;S.res=null;status();renderAnalysis(m,!m.kept);view("an");burpDots(U.mini,modelCols(m));
  if(U.on){u1Set(U.mini,"idle full");eatBurp(m)}else u1Flash(U.mini,"burp",1800)}
 else if(m.command=="plan"){if(S.an&&m.token==S.an.token&&!S.conv&&applyPlan(S.an,m.files)){S.mgOpen=null;lastPlan=S.an.token+"|"+JSON.stringify(planOf(S.an));renderAnalysis(S.an)}}
 else if(m.command=="built"){send({command:"write",token:m.token})}
 else if(m.command=="result"){
  if(m.relabel){if(S.res)renderResult(m);return}
  S.busy=false;status();S.conv=false;$("cancel").disabled=false;S.copied=false;renderResult(m);view("res");top()}
 else if(m.command=="progress"){if(S.skip>0&&!S.conv)return;if(m.token&&V()=="busy"&&!S.conv)S.runTok=m.token;S.busy=true;if(V()=="busy"&&!S.conv){S.busyText=m.text;renderHead()}else status("info",esc(m.text),true)}
 else if(m.command=="error"){if(S.skip>0&&!S.conv&&!S.upId){S.skip--;return}S.upId=null;S.runTok=null;var wasConv=S.conv;S.busy=false;S.conv=false;$("cancel").disabled=false;if(V()=="busy")view(S.an&&S.token?"an":"home");status("err",esc(m.text));if(U.on)eatSpit(t("u1_sick"));else u1Flash(U.small,"spit",1700)}});
$("go").onclick=function(){var p=$("path").value.trim().replace(/^"|"$/g,"");if(p)analyze({path:p})};
$("path").onkeydown=function(e){if(e.key=="Enter")$("go").click()};
$("refresh").onclick=function(){$("recent").innerHTML='<div class="muted small">'+esc(t("searching"))+'</div>';send({command:"recent"})};
$("capture").onclick=function(){$("capMsg").textContent="…";send({command:"capture"})};
$("browse").onclick=function(){$("file").click()};
each('input[name=out]',function(r){r.onchange=function(){if(r.value!="folder"||$("outDir").value.trim())sendOut(r.value);else $("outDir").focus()}});
$("outOk").onclick=function(){if($("outDir").value.trim())sendOut("folder")};
each('input[name=pmode]',function(r){r.onchange=function(){S.pmode=r.value;send({command:"panel_mode",mode:r.value})}});
$("forget").onclick=function(){S.memForgot=true;send({command:"forget_choices"})};
$("pshow").onclick=function(){send({command:"panel_show"});$("pshowMsg").textContent=t("pn_shown")};
$("outDir").onkeydown=function(e){if(e.key=="Enter")$("outOk").click()};
$("kofi").onclick=function(){var b=$("kofi");copy("https://ko-fi.com/dragg");b.textContent=t("copied");setTimeout(function(){b.textContent=t("copy_link")},1500)};
$("lang").onchange=function(){var v=$("lang").value;S.langChoice=v;if(L[v]&&v!=lang){lang=v;relabel()}send({command:"lang",lang:v,nav:nav})};
/* ---- the hungry U1 ---- */
var U={small:null,big:null,mini:null,on:false,t0:0,tm:[],smallLock:false},RM=!!(window.matchMedia&&matchMedia("(prefers-reduced-motion: reduce)").matches);
function u1New(box){var n=document.importNode($("u1t").content.firstElementChild,true);box.appendChild(n);return n}
function u1Set(svg,st){if(!svg)return;svg.setAttribute("class","u1");void svg.getBoundingClientRect();svg.setAttribute("class","u1 "+st)}
function u1Flash(svg,st,ms){if(!svg||RM)return;if(svg===U.small)U.smallLock=true;u1Set(svg,st);setTimeout(function(){if(svg===U.small)U.smallLock=false;renderHead();if(svg===U.mini)u1Set(U.mini,"idle full")},ms)}
function burpDots(svg,cols){var n=Math.min(cols.length,8),h="";
 for(var i=0;i<n;i++){var a=i/n*Math.PI*2-Math.PI/2,r=n>1?12:0;h+='<circle cx="'+(130+Math.cos(a)*r).toFixed(1)+'" cy="'+(-26+Math.sin(a)*r).toFixed(1)+'" r="'+(n>6?4.5:6)+'" fill="'+cols[i]+'" stroke="#15171a"/>'}
 svg.querySelector(".u-dots").innerHTML=h;var ls=svg.querySelectorAll(".u-pr rect");for(var j=0;j<ls.length&&cols.length;j++)ls[j].setAttribute("fill",cols[j%cols.length])}
function modelCols(m){var cols=[];(m.filaments||[]).forEach(function(x){var c=String(x.color||"").slice(0,7);if(/^#[0-9a-fA-F]{6}$/.test(c)&&cols.indexOf(c)<0)cols.push(c)});return cols}
function eatClear(){U.tm.forEach(clearTimeout);U.tm=[]}
function eatLater(ms,f){U.tm.push(setTimeout(f,ms))}
function eatShow(st,cap){$("eat").classList.remove("hidden");u1Set(U.big,st);$("eatCap").textContent=cap}
function eatHide(){eatClear();U.on=false;$("eat").classList.add("hidden");$("eat").classList.remove("click")}
function eatStart(){eatClear();if(RM){eatHide();return}U.on=true;U.t0=Date.now();$("eat").classList.add("click");eatShow("chomp",t("u1_chomp"));
 eatLater(1000,function(){eatShow("chew",t("u1_chew"))});eatLater(90000,eatHide)}
function eatSpit(cap){eatClear();if(RM){eatHide();return}U.on=true;$("eat").classList.add("click");eatShow("spit",cap);eatLater(1700,eatHide)}
function eatBurp(m){if(!U.on)return;var cols=modelCols(m);
 eatClear();eatLater(Math.max(0,1000-(Date.now()-U.t0)),function(){burpDots(U.big,cols);eatShow("burp",t("u1_burp",colors(cols.length)));eatLater(1800,eatHide)})}
/* Fichier glisse ou choisi : la page ne connait pas son chemin, elle envoie son contenu.
   Par morceaux de CHUNK (16 Mo) pour ne pas figer Orca avec un seul enorme message ; le plugin les recolle. */
var UP=window.M3D_UP={CHUNK:16*1048576,MAXUP:500*1048576};   /* aussi reglable par les tests */
function readFile(f){if(!/\.3mf$/i.test(f.name||"")){status("err",esc(t("not_3mf",f.name)));eatSpit(t("u1_spit"));return}
 if(f.size>UP.MAXUP){status("err",esc(t("too_big",size(f.size))));eatSpit(t("u1_sick"));return}
 if(S.busy)return;
 var n=Math.max(1,Math.ceil(f.size/UP.CHUNK)),id="u"+Date.now().toString(36)+Math.random().toString(36).slice(2,6),i=0;
 eatStart();S.upId=id;busyStart(f.name,n>1?t("reading",f.name,0,n):t("analysing"));
 function fail(){if(S.upId!==id)return;S.upId=null;S.busy=false;send({command:"upload_drop",id:id});view("home");status("err",esc(t("err_upload")));eatSpit(t("u1_sick"))}
 (function next(){if(S.upId!==id)return;
  if(i>=n){S.upId=null;analyze({upload_id:id,name:f.name},true);return}
  var rd=new FileReader();rd.onerror=fail;
  rd.onload=function(){if(S.upId!==id)return;var b=String(rd.result);send({command:"upload_part",id:id,i:i,n:n,data:b.slice(b.indexOf(",")+1)});i++;
   if(n>1){S.busyText=t("reading",f.name,i,n);renderHead()}setTimeout(next,0)};
  rd.readAsDataURL(f.slice(i*UP.CHUNK,Math.min(f.size,(i+1)*UP.CHUNK)))})()}
$("file").onchange=function(){var f=$("file").files[0];if(f)readFile(f);$("file").value=""};
U.small=u1New($("u1small"));U.small.setAttribute("viewBox","0 -50 260 286");U.big=u1New($("eatU"));U.mini=u1New($("mini"));U.mini.setAttribute("viewBox","0 -60 260 296");
$("logo").innerHTML=$("icon").innerHTML;$("logo2").innerHTML=$("icon").innerHTML;
$("u1zone").onclick=function(){if(V()!="busy")$("file").click()};
$("u1zone").onkeydown=function(e){if((e.key=="Enter"||e.key==" ")&&V()!="busy"){e.preventDefault();$("file").click()}};
$("u1zone").onmouseenter=function(){if(V()!="busy"&&!U.smallLock)u1Set(U.small,"hungry")};$("u1zone").onmouseleave=function(){if(!U.smallLock)renderHead()};
$("eat").onclick=function(){if(U.on)eatHide()};
var depth=0;
document.addEventListener("dragenter",function(e){e.preventDefault();depth++;if(!U.on&&!S.busy)eatShow("hungry",t("drop"))});
document.addEventListener("dragover",function(e){e.preventDefault();if(e.dataTransfer)e.dataTransfer.dropEffect="copy"});
document.addEventListener("dragleave",function(){depth=Math.max(0,depth-1);if(!depth&&!U.on)eatHide()});
document.addEventListener("drop",function(e){e.preventDefault();depth=0;if(!U.on)eatHide();var f=e.dataTransfer&&e.dataTransfer.files&&e.dataTransfer.files[0];if(f)readFile(f)});
statics();renderHead();renderOut();
send({command:"init",nav:nav});
})();
</script></body></html>
"""


PANEL_PAGE = r"""<!doctype html><html lang="__LANG__"><head><meta charset="utf-8"><style>
/* Panneau de Munch-3MF dans Preparer et Apercu. La U1 (dessin, animations) et la police des titres viennent de l'onglet. */
__FONT__
:root{--ground:#1C1D20;--card:#222428;--edge:#2E3035;--edge2:#3A3D43;--fg:#E9EAEC;--muted:#9C9DA0;--teal:#22B3A5;--teal-ink:#0C2E2A;--teal-card:#1F2A29;--amber:#F0A73C;--coral:#EC6A5E;
color-scheme:dark;font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
*{box-sizing:border-box}
html,body{height:100%}
body{margin:0;color:var(--fg);background:var(--ground)}
.hidden{display:none!important}
#pn{min-height:100%;display:flex;flex-direction:column;align-items:center;text-align:center;padding:14px 16px 16px;gap:10px}
#u{width:min(200px,74%);margin-bottom:-6px}
#u .u1{width:100%}
body[data-v=an] #u,body[data-v=done] #u{width:min(150px,56%)}
.say{font-family:"M3D",system-ui,sans-serif;font-weight:800;font-size:25px;letter-spacing:-.015em;line-height:1.12;word-break:break-word}
.say2{margin:0;color:var(--muted);font-size:13.5px;line-height:1.4;word-break:break-word}
.hint{margin:0;color:var(--muted);font-size:12.5px;line-height:1.4}.hint b{color:var(--fg);font-weight:600}
button{display:inline-flex;align-items:center;justify-content:center;gap:6px;width:100%;font:inherit;font-weight:600;color:var(--fg);background:transparent;border:1px solid var(--edge2);border-radius:8px;height:36px;padding:0 14px;cursor:pointer;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
button:hover{border-color:#5a5e66}button:disabled{opacity:.4;cursor:default}
button.go{background:var(--teal);border-color:var(--teal);color:var(--teal-ink);height:42px;font-size:15px}
button.go:hover{background:#2bc4b5}button.go:disabled:hover{background:var(--teal)}
button:focus-visible,.zone:focus-visible{outline:2px solid var(--teal);outline-offset:2px}
.card{width:100%;display:flex;align-items:center;gap:11px;text-align:left;background:var(--card);border:1px solid var(--edge);border-radius:10px;padding:10px 12px}
.card svg{flex:none}.card b{display:block;font-size:13.5px;font-weight:650;word-break:break-all}
.card small{display:block;color:var(--muted);font-size:12px;line-height:1.35;margin-top:2px}
.zone{width:100%;margin-top:auto;border:2px dashed var(--edge2);border-radius:12px;padding:20px 10px;color:var(--muted);font-size:13.5px;cursor:pointer}
.zone:hover{border-color:rgba(34,179,165,.7);background:rgba(34,179,165,.04)}
body[data-v=drag] .zone{border-color:var(--teal);color:var(--fg);background:var(--teal-card)}
.bar2{width:100%;height:5px;border-radius:3px;background:var(--edge);overflow:hidden;margin-top:auto;flex:none}
.bar2 i{display:block;height:100%;width:35%;background:var(--teal);border-radius:3px;animation:mv 1.1s infinite ease-in-out}
@keyframes mv{0%{margin-left:-35%}100%{margin-left:100%}}
.map{width:100%;display:flex;flex-direction:column;gap:6px;text-align:left;font-size:13.5px}
.map .fh{margin-top:4px;color:var(--muted);font-size:12.5px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.map .r{display:flex;flex-wrap:wrap;align-items:center;gap:5px 7px;min-width:0;background:var(--card);border:1px solid var(--edge);border-radius:8px;padding:5px 6px 5px 8px}
.map .nm{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;flex:0 1 auto;min-width:2.6em;max-width:46%}
.map select{flex:1 1 0;min-width:78px;margin-left:auto;height:28px;background:#1f2023;color:var(--fg);border:1px solid var(--edge2);border-radius:7px;padding:0 4px;font:inherit;font-size:12.5px}
.map select:focus-visible{outline:2px solid var(--teal);outline-offset:1px}
.pick{-webkit-appearance:none;appearance:none;width:17px;height:17px;padding:0;margin:0;border:0;border-radius:50%;background:none;cursor:pointer;flex:none;box-shadow:inset 0 0 0 1px rgba(255,255,255,.22);transition:box-shadow .15s}
.pick:hover{box-shadow:inset 0 0 0 1px rgba(255,255,255,.22),0 0 0 3px var(--edge2)}
.pick:focus-visible{outline:none;box-shadow:inset 0 0 0 1px rgba(255,255,255,.22),0 0 0 3px var(--teal)}
.pick::-webkit-color-swatch-wrapper{padding:0}.pick::-webkit-color-swatch{border:none;border-radius:50%}
__PALCSS__
__MIXCSS__
.map button.rmc,.map button.rst{width:26px;height:26px;padding:0;flex:none;border-radius:6px;font-size:16px;font-weight:500;color:var(--muted)}
.map button.rmc:hover{color:var(--coral);border-color:var(--coral)}.map button.rst{border-color:transparent;font-size:15px}.map button.rst:hover{color:var(--fg);border-color:var(--edge2)}
.map button.padg{height:auto;font-weight:400;justify-content:flex-start;text-align:left;background:var(--card);border-color:var(--edge);padding:6px 9px 6px 8px}
.map button.padg:hover{border-color:#5a5e66}.map button.padg .chev{margin-left:6px;font-style:normal;color:var(--muted);font-size:16px;line-height:1}
.map button.addc{height:34px;border-style:dashed;color:var(--muted);font-size:13.5px}.map button.addc:hover:not(:disabled){color:var(--fg);border-color:var(--teal)}
.map .full{color:var(--muted);font-size:12px;text-align:center;margin-top:-2px}
.map em{margin-left:auto;padding-left:6px;font-style:normal;color:var(--muted);font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0;text-align:right}
.map .free .nm{color:var(--muted)}
.map .m{color:var(--muted);font-size:12px;line-height:1.35;margin:-2px 2px 2px}
.map .mg{display:flex;align-items:center;flex-wrap:wrap;gap:2px 5px}.map .mg .dot{width:10px;height:10px}
.map button.spl{display:inline;width:auto;height:auto;padding:0;border:0;border-radius:0;background:none;color:var(--teal);font-weight:400;font-size:12px;text-decoration:underline}
.map button.spl:hover{color:#2bc4b5}
.notes button.mrg{display:inline-flex;width:auto;height:24px;padding:0 9px;margin:4px 0 0;font-size:12px;vertical-align:baseline}
.map button.mgb{width:26px;height:26px;padding:0;flex:none;border-radius:6px;color:var(--muted)}.map button.mgb svg{width:14px;height:14px}
.map button.mgb:hover,.map button.mgb.on{color:var(--teal);border-color:var(--teal)}
.map button.mxb{width:26px;height:26px;padding:0;flex:none;border-radius:6px;color:var(--muted)}.map button.mxb svg{width:15px;height:15px}.map button.mxb:hover{color:var(--teal);border-color:var(--teal)}
.map .mxrow button.mixsw{width:17px;height:17px}.map .mxsum{color:var(--muted);font-size:12px;flex:1 1 auto;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.map button.lnk{width:auto;height:auto;padding:0;border:0;background:none;color:var(--teal);text-decoration:underline;font-weight:500;font-size:12px;display:inline}
.map .mgc{display:flex;flex-wrap:wrap;align-items:center;gap:5px;margin:0 2px 4px;color:var(--muted);font-size:12px}
.map .mgc button{display:inline-flex;width:auto;height:26px;padding:0 8px;gap:5px;font-size:12px;font-weight:500;border-radius:6px}.map .mgc .dot{width:10px;height:10px}
.map .mgc button.mgx{border-color:transparent;color:var(--muted);text-decoration:underline;padding:0 4px}.map .mgc button.mgx:hover{color:var(--fg)}
.map .sup{display:flex;gap:8px;align-items:flex-start;margin-top:6px;font-size:13px;line-height:1.35;cursor:pointer}
.map .sup input{width:16px;height:16px;margin:1px 0 0;flex:none;accent-color:var(--teal)}
.map .sup small{display:block;color:var(--muted);font-size:12px}
.map .w{display:flex;gap:7px;align-items:flex-start;color:#F3C98A;font-size:12px;line-height:1.35;margin:-2px 2px 2px}.map .w .mk{margin-top:3px}
.num{display:inline-grid;place-items:center;min-width:24px;height:24px;padding:0 5px;border-radius:5px;background:#E9EAEC;color:#16171A;font-weight:700;font-size:13px;flex:none}
.num.gr{background:#3A3D43;color:var(--fg)}
.dot{display:inline-block;width:13px;height:13px;border-radius:50%;flex:none;box-shadow:inset 0 0 0 1px rgba(255,255,255,.22)}
.dot.dk{box-shadow:inset 0 0 0 1.5px #8D9096}
.ar{font-style:normal;color:var(--muted);font-size:12px;margin:0 -3px}
.mk{display:inline-block;width:9px;height:9px;border-radius:2px;background:var(--amber);flex:none}.mk.coral{background:var(--coral)}.mk.grey{background:#5A5E66}.mk.teal{background:var(--teal)}
.notes{width:100%;display:flex;flex-direction:column;gap:6px;text-align:left}
.notes div{display:flex;gap:8px;align-items:flex-start;font-size:12.5px;line-height:1.4}.notes .mk{margin-top:4px}
body[data-v=done] #notes{order:1}
.paths{width:100%;display:flex;flex-direction:column;gap:8px}
code{display:block;width:100%;background:var(--card);border:1px solid var(--edge);border-radius:8px;padding:9px 10px;font:12px/1.4 ui-monospace,Consolas,monospace;word-break:break-all;text-align:left;color:var(--fg)}
.foot{width:100%;display:flex;flex-direction:column;gap:8px}
.pmode{width:100%;display:flex;align-items:center;justify-content:center;flex-wrap:wrap;gap:4px 8px;margin-top:auto;padding-top:8px;color:var(--muted);font-size:12px}
body[data-v=rest] .pmode{margin-top:0}
.pmode select{height:26px;max-width:100%;background:#1f2023;color:var(--fg);border:1px solid var(--edge2);border-radius:6px;padding:0 4px;font:inherit;font-size:12px}
.pmode select:focus-visible{outline:2px solid var(--teal);outline-offset:1px}
/* apercu des couleurs (0.9.0), comme l'onglet */
.pvw{width:100%;display:flex;flex-direction:column;align-items:center;gap:6px}
.pvs{width:100%;display:flex;flex-wrap:wrap;justify-content:center;gap:6px}
.pvs .pvb{position:relative;width:auto;height:64px;padding:2px;border:1px solid var(--edge);border-radius:8px;background:var(--card);cursor:zoom-in;flex:0 0 auto}
.pvs .pvb img{display:block;height:100%;width:auto;max-width:110px;object-fit:contain}
.pvs.one .pvb{width:100%;height:120px}.pvs.one .pvb img{width:100%;max-width:none}
.pvs .pvb .num{position:absolute;left:3px;top:3px;min-width:18px;height:18px;padding:0 4px;font-size:11px}
.pvt{display:inline-flex;gap:4px;flex-wrap:wrap;justify-content:center}
.pvt button{width:auto;height:26px;padding:0 10px;font-size:12px;border-radius:999px;color:var(--muted)}
.pvt button.on{background:var(--teal-card);border-color:var(--teal);color:var(--fg);cursor:default}
#pvBig{position:fixed;inset:0;z-index:20;display:flex;flex-direction:column;gap:8px;padding:12px;background:var(--ground);text-align:left}
#pvBig .pvtop{display:flex;align-items:center;gap:8px;min-width:0}
#pvBig .pvtop b{flex:1;min-width:0;font-size:14px;font-weight:650;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#pvX{width:32px;height:32px;padding:0;flex:none}
#pvBig .pvbig{position:relative;flex:1;min-height:120px;border-radius:10px;background:var(--card);overflow:hidden}
#pvBig .pvbig img{position:absolute;inset:6px;width:calc(100% - 12px);height:calc(100% - 12px);object-fit:contain}
#pvBig .pvbig img.dr{object-fit:scale-down}
#pvTog2{display:flex;justify-content:center}
.pvleg{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:12.5px}.pvleg span{display:inline-flex;align-items:center;gap:5px}
.pvleg .ar{font-style:normal;color:var(--muted);font-size:12px;margin:0}
.pvnote{margin:0;color:var(--muted);font-size:12px;line-height:1.4}
__U1CSS__
</style></head><body data-v="rest"><div id="pn">
<div id="u"></div>
<div class="say" id="say"></div>
<p class="say2" id="say2"></p>
<div class="card hidden" id="card"></div>
<div class="pvw hidden" id="pvw"></div>
<div class="map hidden" id="map"></div>
<div class="notes hidden" id="notes"></div>
<div class="paths hidden" id="paths"></div>
<div class="zone hidden" id="zone" role="button" tabindex="0"></div>
<div class="bar2 hidden" id="bar"><i></i></div>
<div class="foot" id="foot">
 <button class="go hidden" id="eat" data-t="pn_eat"></button>
 <button class="hidden" id="later" data-t="pn_later"></button>
 <button class="go hidden" id="convert"></button>
 <button class="go hidden" id="copy" data-t="copy_path"></button>
 <button class="hidden" id="cancel" data-t="cancel"></button>
 <button class="hidden" id="ok" data-t="pn_ok"></button>
</div>
<p class="hint hidden" id="hint"></p>
<label class="pmode hidden" id="pmode"><span data-t="pn_mode_label"></span><select id="pmodeSel"><option value="panel" data-t="pn_opt_panel"></option><option value="notif" data-t="pn_opt_notif"></option><option value="off" data-t="pn_opt_off"></option></select></label>
<input type="file" id="file" accept=".3mf" class="hidden">
</div>
<div id="pvBig" class="hidden" role="dialog" aria-modal="true" aria-labelledby="pvTitle"><div class="pvtop"><b id="pvTitle"></b><button id="pvX">✕</button></div><div class="pvbig"><img class="pvi" id="pvImg" alt=""></div><div id="pvTog2"></div><div class="pvleg" id="pvLeg"></div><p class="pvnote" data-t="pv_note"></p></div>
__U1SVG__
<script>
(function(){
var L=__TEXTS__;
var nav=(navigator.languages&&navigator.languages[0])||navigator.language||"";
var lang="__LANG__";if(!L[lang])lang="en";
function t(k){var a=arguments,s=L[lang]&&L[lang][k];if(s==null)s=L.en&&L.en[k];if(s==null)s=k;
 return String(s).replace(/\{(\d+)\}/g,function(_,i){var v=a[+i+1];return v==null?"":v})}
/* v : ecran du panneau. rest (j'ai faim), drag (un fichier passe dessus), offer (Miam : projet ouvert pas regle pour la U1),
   busy (analyse), an (Burp : couleurs et profils), conv (conversion), done (c'est pret), err (pouah). */
var P={v:"rest",back:"rest",mode:"panel",offer:null,an:null,files:[],padsOpen:{},res:null,text:"",err:"",upId:null,tok:null,dead:{},pvBefore:false,pvOpen:null};
var UP=window.M3D_UP={CHUNK:16*1048576,MAXUP:500*1048576};   /* comme l'onglet : morceaux de 16 Mo, 500 Mo au plus */
var PARTS={rest:["zone","pmode"],drag:["zone"],offer:["card","eat","later","hint","pmode"],busy:["bar","cancel"],an:["map","notes","convert","hint"],
 conv:["bar"],done:["paths","copy","notes","hint"],err:["ok"],bye:[]};
var ALL=["card","map","notes","paths","zone","bar","eat","later","convert","copy","cancel","ok","hint","pmode"];
function $(id){return document.getElementById(id)}
function esc(x){var d=document.createElement("span");d.textContent=x==null?"":String(x);return d.innerHTML}
function send(m){orca.postMessage(m)}
function show(id,on){$(id).classList.toggle("hidden",!on)}
function cap1(s){s=String(s||"");return s.charAt(0).toUpperCase()+s.slice(1)}
function stop(){return /^(ja|zh)/.test(lang)?"\u3002":lang=="th"?" ":". "}
__PVJS__
__PALJS__
__MIXJS__
/* mot apres un nombre : 0 apres 1, 1 apres 2 a 4 (russe, ukrainien, polonais, tcheque, lituanien), 2 sinon */
function pform(n){var a=n%10,b=n%100;
 if(lang=="ru"||lang=="uk")return a==1&&b!=11?0:a>=2&&a<=4&&(b<12||b>14)?1:2;
 if(lang=="pl")return n==1?0:a>=2&&a<=4&&(b<12||b>14)?1:2;
 if(lang=="cs")return n==1?0:n>=2&&n<=4?1:2;
 if(lang=="lt")return a==1&&b!=11?0:a>=2&&(b<11||b>19)?1:2;
 return n>1?2:0}
function plural(n,one,many,few){var f=pform(n);return f==0?one:f==1&&few!=null?few:many}
function colors(n){return n+" "+plural(n,t("color1"),t("colorN"),t("color2"))}
function size(b){return b>1048576?(b/1048576).toFixed(1)+" "+t("mb"):Math.max(1,Math.round(b/1024))+" "+t("kb")}
function dark(c){c=String(c||"").replace("#","");if(c.length<6)return false;var r=parseInt(c.substr(0,2),16),g=parseInt(c.substr(2,2),16),b=parseInt(c.substr(4,2),16);return (r*299+g*587+b*114)/1000<45}
function dot(c){c=String(c||"#808080").slice(0,7);return '<i class="dot'+(dark(c)?' dk':'')+'" style="background:'+esc(c)+'"></i>'}
function note(kind,x){return '<div><i class="mk'+(kind?' '+kind:'')+'"></i><span>'+esc(x)+'</span></div>'}
function docIcon(){return '<svg width="30" height="35" viewBox="0 0 40 46" aria-hidden="true"><path d="M3 4a3 3 0 0 1 3-3h20l11 11v29a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3z" fill="#E9EAEC"/><path d="M26 1v11h11" fill="#C9CBCF"/><rect x="3" y="26" width="34" height="11" fill="#22B3A5"/><text x="20" y="34.6" text-anchor="middle" font-family="system-ui,sans-serif" font-weight="800" font-size="9" fill="#fff">3MF</text><path d="M20 8l6 3.4-6 3.4-6-3.4z" fill="#2B7BE4"/><path d="M14 11.4l6 3.4v6.6l-6-3.4z" fill="#E53935"/><path d="M26 11.4l-6 3.4v6.6l6-3.4z" fill="#F2C230"/></svg>'}
function copy(x){try{navigator.clipboard.writeText(x)}catch(e){}var ta=document.createElement("textarea");ta.value=x;document.body.appendChild(ta);ta.select();try{document.execCommand("copy")}catch(e){}ta.remove()}
function flash(b){b.textContent=t("copied");setTimeout(function(){b.textContent=t("copy_path")},1500)}
function statics(){document.documentElement.lang=lang.replace("_","-");
 Array.prototype.forEach.call(document.querySelectorAll("[data-t]"),function(e){e.textContent=t(e.getAttribute("data-t"))});$("zone").setAttribute("title",t("u1_title"))}
/* ---- la U1 ---- */
var U=document.importNode($("u1t").content.firstElementChild,true);$("u").appendChild(U);U.setAttribute("viewBox","0 -60 260 296");
var RM=!!(window.matchMedia&&matchMedia("(prefers-reduced-motion: reduce)").matches);
function u1Set(st){U.setAttribute("class","u1");void U.getBoundingClientRect();U.setAttribute("class","u1 "+st)}
function modelCols(a){var cols=[];((a&&a.filaments)||[]).forEach(function(x){var c=String(x.color||"").slice(0,7);if(/^#[0-9a-fA-F]{6}$/.test(c)&&cols.indexOf(c)<0)cols.push(c)});return cols}
function burpDots(cols){var n=Math.min(cols.length,8),h="";
 for(var i=0;i<n;i++){var a=i/n*Math.PI*2-Math.PI/2,r=n>1?12:0;h+='<circle cx="'+(130+Math.cos(a)*r).toFixed(1)+'" cy="'+(-26+Math.sin(a)*r).toFixed(1)+'" r="'+(n>6?4.5:6)+'" fill="'+cols[i]+'" stroke="#15171a"/>'}
 U.querySelector(".u-dots").innerHTML=h;var ls=U.querySelectorAll(".u-pr rect");for(var j=0;j<ls.length&&cols.length;j++)ls[j].setAttribute("fill",cols[j%cols.length])}
function u1For(v,quiet){
 if(v=="an"||v=="done")burpDots(modelCols(P.an));
 if(v=="an"&&!quiet&&!RM){u1Set("burp");setTimeout(function(){if(P.v=="an")u1Set("idle full")},1800);return}
 if(v=="err"&&!quiet&&!RM){u1Set("spit");setTimeout(function(){if(P.v=="err")u1Set("idle")},1700);return}
 var want=v=="drag"||v=="offer"?"hungry":v=="busy"||v=="conv"?"chew":v=="an"||v=="done"?"idle full":"idle";
 if(U.getAttribute("class")!="u1 "+want)u1Set(want)}
/* ---- ce que montre chaque ecran ---- */
function fil(a,i){for(var j=0;j<a.filaments.length;j++)if(a.filaments[j].index==i)return a.filaments[j];return{color:"#808080",name:"?",base:"?"}}
/* Fusion (comme l'onglet) : plusieurs couleurs du modele sur un filament. Les couleurs de l'analyse (atomes,
   home : leur ligne) restent dans P.an ; une ligne fusionnee a pour src la suite de leurs src. */
function isModelP(s){return!!(s&&!s.pad&&!s.extra&&s.src&&s.src.length)}
function atomsP(a,fi){var out=[];((a.files[fi]||{}).slots||[]).forEach(function(s,i){if(isModelP(s))out.push({src:s.src,home:i,base:s.base})});return out}
function partsP(a,fi,src){var by={},out=[],p=0;atomsP(a,fi).forEach(function(x){x.src.forEach(function(i){by[i]=x})});
 while(p<src.length){var x=by[src[p]];if(!x||out.indexOf(x)>=0)return null;
  for(var j=0;j<x.src.length;j++)if(src[p+j]!=x.src[j])return null;out.push(x);p+=x.src.length}return out}
function ptsOf(fi,s){return isModelP(s)?(partsP(P.an,fi,s.src)||[]):[]}
function nameP(fi,s){var pt=ptsOf(fi,s);return pt.length>1?pt.map(function(x){return fil(P.an,x.src[0]).name}).join(" + "):fil(P.an,s.src[0]).name}
function padBase(a,i){var k=a.profiles.filter(function(p){return p.group=="slot"}).length;return i<k?i:0}
/* ligne i retiree : case libre sur une place de l'imprimante, sinon les lignes suivantes remontent */
function freeAtP(a,f,i){var pr=a.printer||{},pos=pr.positions||pr.heads||4;
 if(i<pos)f.slots[i]={src:[],base:padBase(a,i),pick:null,pad:true,extra:false};else f.slots.splice(i,1);
 var min=(pr.kind||"tools")=="tools"?(pr.heads||a.heads||1):1;
 while(mixStart(f)>min){var j=mixStart(f)-1,s=f.slots[j];if(!s.pad||s.pick||s.base!=padBase(a,j)||isComp(f,s))break;f.slots.splice(j,1)}}
function mergeP(a,f,from,to){var x=f.slots[from],y=f.slots[to];P.mgOpen=null;if(!isModelP(x)||!isModelP(y)||x===y)return;y.src=y.src.concat(x.src);freeAtP(a,f,from)}
function canSplitP(f,x){var s=f.slots[x.home];return!!(s&&s.pad)||f.slots.length<(P.an.max_filaments||16)}
function splitP(fi,si,k){var f=P.files[fi],s=f.slots[si],x=ptsOf(fi,s)[k];P.mgOpen=null;if(!x||k<1)return;noOffer()[pairKey(s,x)]=1;
 if(P.mgMem&&P.an&&P.mgMem.tok==P.an.token)P.mgMem.groups=P.mgMem.groups.map(function(g){return g.filter(function(k){return k!=x.src[0]})}).filter(function(g){return g.length>1});
 s.src=s.src.filter(function(i){return x.src.indexOf(i)<0});
 var r={src:x.src.slice(),base:x.base,pick:null,pad:false,extra:false,merged:0},h=x.home,nx=f.slots.filter(function(z){return!z.extra&&!z.mix}).length;
 if(f.slots[h]&&f.slots[h].pad&&!isComp(f,f.slots[h]))f.slots[h]=r;else f.slots.splice(Math.min(h,nx),0,r)}
/* couleur d'une ligne fusionnee sans couleur choisie : celle qu'elle montre (sa premiere couleur) */
function mergedCol(fi,s){if(ptsOf(fi,s).length<2)return null;var m=fil(P.an,s.src[0]);return m.known===false?null:String(m.color||"#808080").slice(0,7)}
function near(c1,c2){c1=String(c1||"").replace("#","");c2=String(c2||"").replace("#","");if(c1.length<6||c2.length<6)return false;
 for(var i=0;i<6;i+=2)if(Math.abs(parseInt(c1.substr(i,2),16)-parseInt(c2.substr(i,2),16))>10)return false;return true}
/* couleurs pareilles (meme profil, couleur presque identique) : [fichier, ligne gardee, ligne a fusionner] */
/* matiere imprimee : celle du profil, sinon celle du modele ; paires separees a la main plus proposees */
function matOfP(a,s){var b=(a.profiles[s.base]||{}).base;return b&&b!="?"?b:(fil(a,s.src[0]).base||"?")}
function pairKey(x,y){return[x.src[0],y.src[0]].sort(function(u,v){return u-v}).join("|")}
function noOffer(){var a=P.an;if(P.noTok!=a.token){P.noTok=a.token;P.noPairs={}}return P.noPairs}
function twinsP(){var a=P.an,out=[],skip=noOffer();if(a.one_color)return out;
 P.files.forEach(function(f,fi){var rows=[];f.slots.forEach(function(s,i){if(isModelP(s)&&!s.mix)rows.push(i)});
  rows.forEach(function(j,jj){for(var ii=0;ii<jj;ii++){var i=rows[ii],x=f.slots[i],y=f.slots[j];
   if(!isComp(f,y)&&matOfP(a,x)==matOfP(a,y)&&near(slotCol(a,x),slotCol(a,y))&&!skip[pairKey(x,y)]){out.push([fi,i,j]);break}}})});return out}
var MERGE_ICON='<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 2v3.2c0 1.7 1.2 3 2.9 3.4L8 9.1l2.1-.5C11.8 8.2 13 6.9 13 5.2V2M8 9.1V14M5.6 11.7 8 14l2.4-2.3" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';
/* bouton « Fusionner » (comme l'onglet) et, ouvert, le choix de la couleur qui prend celle-ci */
function canMergeP(fi,s){var f=P.files[fi];return!P.an.one_color&&isModelP(s)&&!s.mix&&!isComp(f,s)&&f.slots.filter(function(y){return isModelP(y)&&!y.mix}).length>1}
function mgChooserP(fi,si){var a=P.an,f=P.files[fi],s=f.slots[si],h='<div class="mgc" role="group" aria-label="'+esc(t("grp_merge"))+'"><span>'+esc(t("grp_merge"))+'</span>';
 f.slots.forEach(function(y,j){if(y!==s&&isModelP(y)&&!y.mix)h+='<button class="mgt" data-f="'+fi+'" data-s="'+si+'" data-t="'+j+'">'+dot(slotCol(a,y))+'<span>'+esc((j+1)+" · "+cap1(nameP(fi,y)))+'</span></button>'});
 return h+'<button class="mgx" data-f="'+fi+'">'+esc(t("cancel"))+'</button></div>'}
function mergeOptsP(fi,s){var f=P.files[fi],o="";if(P.an.one_color||!isModelP(s)||s.mix||isComp(f,s))return"";
 f.slots.forEach(function(y,j){if(y!==s&&isModelP(y)&&!y.mix)o+='<option value="m'+j+'">'+esc((j+1)+" · "+cap1(nameP(fi,y)))+'</option>'});
 return o?'<optgroup label="'+esc(t("grp_merge"))+'">'+o+'</optgroup>':""}
/* nouvelle analyse du meme 3MF : les couleurs fusionnees le restent (comme l'onglet) */
function carryMergesP(oa,of,a,nf,keep){var same=oa.files.length==a.files.length;
 nf.forEach(function(f,fi){(same?[fi]:of.map(function(_,i){return i})).forEach(function(ofi){var ofl=of[ofi];if(!ofl)return;
  ofl.slots.forEach(function(os){var pt=isModelP(os)?partsP(oa,ofi,os.src):null;if(!pt||pt.length<2)return;var rows=[];
   pt.forEach(function(x){for(var i=0;i<f.slots.length;i++){var s=f.slots[i];if(isModelP(s)&&s.src.some(function(k){return x.src.indexOf(k)>=0})){if(rows.indexOf(s)<0)rows.push(s);break}}});
   if(rows.length<2)return;var hd=rows[0];rows.slice(1).forEach(function(r){mergeP(a,f,f.slots.indexOf(r),f.slots.indexOf(hd))});
   if(keep){var b=sameProf(oa,a,os.base);if(b>=0)hd.base=b;hd.pick=os.pick||null}})})});
 /* et les fusions retenues quand tout etait dans un seul fichier (comme l'onglet) */
 if(P.mgMem&&P.mgMem.tok==a.token)nf.forEach(function(f){P.mgMem.groups.forEach(function(g){var rows=[];
  g.forEach(function(k){for(var i=0;i<f.slots.length;i++){var s=f.slots[i];if(isModelP(s)&&s.src.indexOf(k)>=0){if(rows.indexOf(s)<0)rows.push(s);break}}});
  if(rows.length<2)return;var hd=rows[0];rows.slice(1).forEach(function(r){mergeP(a,f,f.slots.indexOf(r),f.slots.indexOf(hd))})})})}
function memMergesP(){var a=P.an;if(!a||P.files.length!=1||a.one_color)return;var f=P.files[0],g=[];
 f.slots.forEach(function(s){var ps=ptsOf(0,s);if(ps.length>1)g.push(ps.map(function(x){return x.src[0]}))});P.mgMem={tok:a.token,groups:g}}
function sameProf(oa,a,b){var p=oa.profiles[b];if(!p)return-1;for(var i=0;i<a.profiles.length;i++)if(a.profiles[i].name==p.name&&a.profiles[i].group==p.group)return i;return-1}
/* Couleurs et profils, memes regles que l'onglet : pick = couleur choisie ; pad = case libre de la U1 ; extra = couleur en plus.
   Chaque changement part au plugin (« plan »), qui le donne a l'onglet ; ce que l'onglet change revient ici. */
function fromAnalysis(a){return a.files.map(function(f){return{plates:f.plates,slots:f.slots.map(function(s){return{src:s.src||[],base:s.base,pick:s.pick||null,pad:!!s.pad,extra:!!s.extra,merged:s.merged||0}})}})}
function presetCol(p){return p&&p.group!="slot"&&p.color?String(p.color).slice(0,7):null}
/* plan de l'onglet -> lignes du panneau (null s'il ne va pas avec cette analyse) */
function fromPlan(a,files){if(!a||!files||files.length!=a.files.length)return null;var ok=true;
 var out=files.map(function(pf,fi){var mk={},seen={},used=0,pm=[];a.files[fi].slots.forEach(function(s){if(s.src&&s.src.length)mk[s.src[0]]=s.merged||0});
  var rows=(pf.slots||[]).map(function(ps){var src=ps.src||[],c=ps.color?String(ps.color).slice(0,7).toUpperCase():null;pm.push(ps.mix&&(src.length||ps.extra)?ps.mix:null);
   if(src.length){var pt=partsP(a,fi,src);if(!pt){ok=false;return null}pt.forEach(function(x){if(seen[x.home])ok=false;seen[x.home]=1;used++});
    var hc=String(fil(a,src[0]).color||"").slice(0,7).toUpperCase();   /* ligne fusionnee : sa couleur montree n'est pas un choix */
    return{src:src.slice(),base:+ps.base,pick:c&&!(pt.length>1&&c==hc)?c:null,pad:false,extra:false,merged:mk[src[0]]||0}}
   var pc=presetCol(a.profiles[ps.base]);return{src:[],base:+ps.base,pick:c&&c!=String(pc).toUpperCase()?c:null,pad:!ps.extra,extra:!!ps.extra}});
  if(used!=atomsP(a,fi).length)ok=false;
  if(ok&&!mixLink(rows,pm))ok=false;
  return{plates:pf.plates||a.files[fi].plates,slots:rows}});
 return ok?out:null}
/* couleur d'une ligne : choisie, sinon celle du modele, sinon (case libre, couleur en plus) celle que donne le profil */
function slotCol(a,s){if(s.mix)return s.mixCol||"#808080";if(s.pick)return s.pick;if(s.pad||s.extra||s.merged)return (a.profiles[s.base]||{}).fill||"#808080";return fil(a,s.src[0]).color}
/* ---- melange (0.10.0) dans le panneau, comme l'onglet ---- */
var MIX_ICON='<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="6" cy="8" r="4.3" fill="none" stroke="currentColor" stroke-width="1.5"/><circle cx="10" cy="8" r="4.3" fill="none" stroke="currentColor" stroke-width="1.5"/></svg>';
function mixRefreshP(){var a=P.an;if(!a)return;P.files.forEach(function(f){f.slots.forEach(function(s){if(!s.mix)return;var rows=mixRowsOf(f,s);s.mixBad=!rows;
 if(!rows){s.mixCol=s.mixBg="#808080";return}s.base=rows[0].base;var cols=rows.map(function(r){return String(slotCol(a,r)).slice(0,7)});
 s.mixCol=mixHex(cols,s.mix.r);s.mixBg=mixBg(s.mix,cols)})})}
function canMixP(fi,s){var a=P.an,f=P.files[fi];if(a.one_color||!(isModelP(s)||s.extra)||s.mix||isComp(f,s))return false;var si=f.slots.indexOf(s),pr=a.printer||{},pos=pr.positions||pr.heads||4;
 return mixPhys(f).length-1>=2&&f.slots.length+(si<pos?1:0)<=(a.max_filaments||16)}
function mixNameP(fi,s){return cap1(s.pad?t("pad_name"):s.extra?t("extra_name"):nameP(fi,s))}
function mixSumP(f,s){var rows=mixRowsOf(f,s);if(!rows)return"";var m=s.mix,ns=rows.map(function(r){return f.slots.indexOf(r)+1});
 return t("mix_of",m.g&&rows.length==2?(m.d?ns.slice().reverse():ns).join(" → ")+", "+t("mix_grad_s"):ns.join(" + ")+", "+m.r.join(" % / ")+" %")}
function mixFreeP(a,f){return function(i){if(f.slots[i]&&f.slots[i].extra)f.slots.splice(i,1);else freeAtP(a,f,i)}}
function mixForP(fi,si,back){var a=P.an,f=P.files[fi],s=f&&f.slots[si];if(!s||!(isModelP(s)||s.extra))return;mixRefreshP();
 var list=[];f.slots.forEach(function(x,i){if(x.mix||x===s)return;list.push({k:mixId(x),n:i+1,color:String(slotCol(a,x)).slice(0,7),name:mixNameP(fi,x),type:matOfP(a,x)})});
 if(list.length<2)return;var pr=a.printer||{};
 var tg=s.extra?s.pick||(a.profiles[s.base]||{}).fill:s.pick||fil(a,s.src[0]).color;
 mixOpen({title:t("mix_title",mixNameP(fi,s)),target:String(tg||"#808080").slice(0,7),tlabel:s.extra?t("mix_want"):null,list:list,cur:s.mix&&mixRowsOf(f,s)?s.mix:null,purge:(pr.kind||"tools")!="tools",back:back,
  ok:function(res){if(s.mix)s.mix=res;else mixPut(f,f.slots.indexOf(s),res,mixFreeP(a,f));edited();
   var e=document.querySelector('#map button.mixsw[data-f="'+fi+'"][data-s="'+f.slots.indexOf(s)+'"]');if(e)e.focus()}})}
function carryMixesP(of,a,nf){if(!of||of.length!=nf.length)return;nf.forEach(function(f,fi){mixCarry(of[fi],f,function(i,res){mixPut(f,i,res,mixFreeP(a,f))})})}
/* ---- apercu des couleurs dans le panneau (0.9.0), comme l'onglet : vignettes repeintes, en grand au clic ---- */
function plateOfP(i){var a=P.an;if(!a)return null;for(var k=0;k<a.plates.length;k++)if(a.plates[k].index==i)return a.plates[k];return null}
function pvColsP(p){var a=P.an,cols={};mixRefreshP();P.files.forEach(function(f){if((f.plates||[]).indexOf(p.index)<0)return;f.slots.forEach(function(s){if(!isModelP(s))return;var c=String(slotCol(a,s)).slice(0,7);s.src.forEach(function(i){cols[i]=c})})});return cols}
function pvSrcP(p){return pvUrl(P.an,p,P.pvBefore?null:pvColsP(p))}
function pvChangedP(){var a=P.an;return!!a&&a.plates.some(function(p){return pvHas(p)&&!!pvNew(a,p,pvColsP(p))})}
function pvToggleP(){var b=!!P.pvBefore;return '<span class="pvt" role="group"><button class="pvo'+(b?' on':'')+'" data-pb="1" aria-pressed="'+b+'">'+esc(t("pv_model"))+'</button><button class="pvo'+(b?'':' on')+'" data-pb="0" aria-pressed="'+!b+'">'+esc(t("pv_mine"))+'</button></span>'}
function pvNameP(p){return cap1(t("plate1"))+" "+p.id+(p.name&&!/^(plaque|plate)\s*\d+$/i.test(p.name)?" · "+p.name:"")}
function pvHtmlP(){var a=P.an,ps=a.plates.filter(pvHas),one=a.plates.length==1;if(!ps.length)return"";
 var ch=pvChangedP();if(!ch)P.pvBefore=false;
 return '<div class="pvs'+(one?' one':'')+'">'+ps.map(function(p){var lb=t("pv_zoom")+(one?"":" : "+pvNameP(p));
  return '<button class="pvb" data-pv="'+p.index+'" title="'+esc(lb)+'" aria-label="'+esc(lb)+'"><img class="pvi" data-pv="'+p.index+'" src="'+esc(pvSrcP(p))+'" alt="">'+(one?'':'<span class="num gr">'+p.id+'</span>')+'</button>'}).join("")+'</div>'+(ch?pvToggleP():"")}
function pvLegendP(p){var a=P.an,cols=pvColsP(p);return p.filaments.map(function(i){var m=fil(a,i),c=cols[i],ch=c&&pvHex(c)!=pvHex(m.color);
 return '<span>'+dot(m.color)+(ch?'<i class="ar">→</i>'+dot(c):'')+esc(cap1(m.name))+'</span>'}).join("")}
function pvDone(st){if(!P.an)return;if(st&&P.v=="an"){pvRefreshP();return}Array.prototype.forEach.call(document.querySelectorAll("img.pvi"),function(im){var p=plateOfP(+im.getAttribute("data-pv"));if(!p)return;var u=pvSrcP(p);if(u&&im.getAttribute("src")!=u)im.setAttribute("src",u)})}
function pvBigP(){var p=plateOfP(P.pvOpen);if(P.v!="an"||!p||!pvHas(p)){pvCloseP();return}
 $("pvTitle").textContent=pvNameP(p);$("pvX").setAttribute("aria-label",t("close"));
 $("pvImg").setAttribute("data-pv",p.index);$("pvImg").src=pvSrcP(p);$("pvTog2").innerHTML=pvChangedP()?pvToggleP():"";$("pvLeg").innerHTML=pvLegendP(p);
 document.querySelector("#pvBig .pvnote").textContent=t(p.pv.ids?"pv_note2":"pv_note");$("pvImg").classList.toggle("dr",!!p.pv.ids);show("pvBig",true)}
function pvCloseP(){if(P.pvOpen==null)return;var i=P.pvOpen;P.pvOpen=null;show("pvBig",false);
 var b=document.querySelector('#pvw button.pvb[data-pv="'+i+'"]');if(b)b.focus()}
function pvRefreshP(){if(P.v!="an"||!P.an){show("pvw",false);pvCloseP();return}var h=pvHtmlP();$("pvw").innerHTML=h;show("pvw",!!h);if(P.pvOpen!=null)pvBigP()}
document.addEventListener("click",function(e){var b=e.target.closest&&e.target.closest("button.pvb,button.pvo,#pvX");
 if(!b){if(e.target===$("pvBig"))pvCloseP();return}
 if(b.id=="pvX")pvCloseP();
 else if(b.classList.contains("pvb")){P.pvOpen=+b.getAttribute("data-pv");pvBigP();$("pvX").focus()}
 else{var v=b.getAttribute("data-pb")=="1",big=!!b.closest("#pvBig");if(P.pvBefore!=v){P.pvBefore=v;pvRefreshP();
  var nb=(big?$("pvTog2"):$("pvw")).querySelector('button[data-pb="'+(v?1:0)+'"]');if(nb)nb.focus()}}});
document.addEventListener("keydown",function(e){if(e.key=="Escape"&&P.pvOpen!=null){e.stopImmediatePropagation();pvCloseP()}},true);
/* plan envoye au plugin : exactement celui que l'onglet enverrait */
function planOf(){var a=P.an;mixRefreshP();return P.files.map(function(f,fi){return{plates:f.plates,slots:f.slots.map(function(s){var mx=s.mix&&mixPlanOf(f,s);
 if(mx)return{src:s.src,base:s.base,color:null,extra:!!s.extra,mix:mx};
 return{src:s.src,base:s.base,color:s.mix?null:s.pick?s.pick:(s.pad||s.extra||s.merged)?presetCol(a.profiles[s.base]):mergedCol(fi,s),extra:!!s.extra}})}})}
/* couleur en plus : la premiere case de tes reglages pas encore dans le fichier */
function nextBase(a,f){var used={};f.slots.forEach(function(s){used[s.base]=1});for(var i=0;i<a.profiles.length;i++)if(a.profiles[i].group=="slot"&&!used[i])return i;return f.slots.length?f.slots[f.slots.length-1].base:0}
/* liste des profils : tes reglages, tes prereglages (tous, comme dans Orca), ceux d'une autre imprimante */
function profOpts(sel){var a=P.an,groups={slot:[],user:[],system:[],other:[]};
 a.profiles.forEach(function(p,i){var g=groups[p.group||"slot"]||groups.slot;g.push({p:p,i:i,on:i==sel});if(p.group=="slot"&&p.user)groups.user.push({p:p,i:i})});
 groups.user.sort(function(x,y){return String(x.p.name).toLowerCase()<String(y.p.name).toLowerCase()?-1:1});
 return groupList(groups).map(function(g){return '<optgroup label="'+esc(g[0])+'">'
  +g[1].map(function(o){return '<option value="'+o.i+'"'+(o.on?' selected':'')+'>'+esc(o.p.name||o.p.type||"?")+'</option>'}).join("")+'</optgroup>'}).join("")}
/* groupes de la liste des profils : les prereglages systeme d'Orca, un groupe par marque (comme dans Orca) */
function groupList(groups){var out=[];[["slot","grp_slots"],["user","grp_user"],["system","grp_system"],["other","grp_other"]].forEach(function(g){var l=groups[g[0]];if(!l.length)return;
  if(g[0]!="system"){out.push([t(g[1]),l]);return}
  var by={},order=[];l.forEach(function(o){var v=o.p.vendor||"";if(!by[v]){by[v]=[];order.push(v)}by[v].push(o)});
  order.forEach(function(v){out.push([t("grp_system")+(v?" · "+v:""),by[v]])})});return out}
function range(ns){var seq=ns.every(function(n,i){return!i||n==ns[i-1]+1});return seq&&ns.length>1?ns[0]+"–"+ns[ns.length-1]:ns.join(", ")}
function rowsHtml(){var a=P.an,maxF=a.max_filaments||16,many=P.files.length>1,h="";memMergesP();mixRefreshP();
 P.files.forEach(function(f,fi){var af=a.files[fi]||{},pads=[],at='data-f="'+fi+'" data-s="';
  if(many)h+='<div class="fh">'+esc(t("file_n",fi+1)+(af.name||""))+'</div>';
  f.slots.forEach(function(s,si){var n=si+1,p=a.profiles[s.base]||{},free=s.pad||s.extra,us=mixUsers(f,s);
   if(s.mix){h+=mixRowP(fi,s,si);return}
   /* cases libres gardees telles quelles : une seule ligne « tes bobines », a ouvrir pour les changer */
   if(s.pad&&!s.pick&&s.base==si&&p.group=="slot"&&!P.padsOpen[fi]&&!us.length){pads.push(n);return}
   var m=free?null:fil(a,s.src[0]),mc=m?String(m.color||"#808080").slice(0,7):"",col=String(slotCol(a,s)).slice(0,7);
   var pt=free?[]:ptsOf(fi,s),wb=[],mem=!free&&memOf(af,s);
   (pt.length?pt:m?[{src:s.src}]:[]).forEach(function(x){var b=fil(a,x.src[0]).base;if(b&&b!="?"&&p.base&&p.base!="?"&&p.base!=b&&wb.indexOf(b)<0)wb.push(b)});
   h+='<div class="r'+(free?' free':'')+'"><span class="num'+(free?' gr':'')+'">'+n+'</span>'
    +(s.pick&&!free?dot(mc)+'<i class="ar">→</i>':'')
    +'<input type="color" class="pick" '+at+si+'" value="'+esc(col)+'" title="'+esc(t("pick_color"))+'" aria-label="'+esc(t("pick_color"))+' '+n+'">'
    +'<span class="nm">'+esc(free?t(s.pad?"pad_name":"extra_name"):s.merged?cap1(t("all_colors",s.merged)):cap1(m.name))+'</span>'
    +(s.pick?'<button class="rst" '+at+si+'" title="'+esc(t(free?"color_reset_prof":"color_reset"))+'" aria-label="'+esc(t(free?"color_reset_prof":"color_reset"))+'">↺</button>':'')
    +'<select '+at+si+'" aria-label="'+esc(t("th_profile"))+' '+n+'">'+profOpts(s.base)+mergeOptsP(fi,s)+'</select>'
    +(canMergeP(fi,s)?'<button class="mgb'+(P.mgOpen==fi+":"+si?' on':'')+'" '+at+si+'" title="'+esc(t("merge_btn_t"))+'" aria-label="'+esc(t("merge_btn_t"))+' '+n+'" aria-expanded="'+(P.mgOpen==fi+":"+si)+'">'+MERGE_ICON+'</button>':'')
    +(canMixP(fi,s)?'<button class="mxb" '+at+si+'" title="'+esc(t("mix_btn_t"))+'" aria-label="'+esc(t("mix_btn_t"))+' '+n+'">'+MIX_ICON+'</button>':'')
    +(s.extra&&!us.length?'<button class="rmc" '+at+si+'" title="'+esc(t("remove_color"))+'" aria-label="'+esc(t("remove_color"))+'">×</button>':'')+'</div>'
    +(P.mgOpen==fi+":"+si&&canMergeP(fi,s)?mgChooserP(fi,si):'')
    +pt.slice(1).map(function(x,k){var xm=fil(a,x.src[0]);return '<div class="m mg"><span>+</span>'+dot(xm.color)+'<span>'+esc(cap1(xm.name))+'</span>'
     +(canSplitP(f,x)?'<button class="spl" '+at+si+'" data-k="'+(k+1)+'">'+esc(t("merge_split"))+'</button>':'')+'</div>'}).join("")
    +wb.map(function(b){return '<div class="w"><i class="mk"></i><span>'+esc(t("warn_material",b,p.base))+'</span></div>'}).join("")
    +(mem?'<div class="m">'+esc(t("mem_used"))+'</div>':'')
    +(us.length?'<div class="m">'+esc(t("mix_used",us.map(function(x){return f.slots.indexOf(x)+1}).join(", ")))+'</div>':'')});
  if(pads.length)h+='<button class="r free padg" data-f="'+fi+'" title="'+esc(t("pn_pads_edit"))+'"><span class="num gr">'+esc(range(pads))+'</span><span class="nm">'
   +esc(pads.length>1?t("pn_pads"):t("pad_name"))+'</span><em>'+esc(pads.length>1?t("pn_keep_n"):t("pn_keep_1"))+'</em><i class="chev">›</i></button>';
  var full=f.slots.length>=maxF;
  h+='<button class="addc" data-f="'+fi+'"'+(full?' disabled':'')+'>'+esc(t("add_color"))+'</button>'+(full?'<div class="full">'+esc(t("max_colors",maxF))+'</div>':'')});
 if(a.one_color||(a.printer&&a.printer.kind=="single"&&a.filaments.length>1))h+='<label class="sup"><input type="checkbox" id="oneCol"'+(a.one_color?' checked':'')+'><span>'+esc(t("one_color"))+'<small>'+esc(t("one_color_hint"))+'</small></span></label>';
 var sup=a.supports;if(sup)h+='<label class="sup"><input type="checkbox" id="keepSup"'+(sup.keep?' checked':'')+'><span>'+esc(t("sup_keep"))+'<small>'+esc(cap1(sup.desc.join(", "))+stop()+t("sup_hint"))+'</small></span></label>';
 return h}
/* ligne faite en melange : sa pastille (ou « modifier ») rouvre la fenetre, « defaire » la rend a son filament */
function mixRowP(fi,s,si){var a=P.an,f=P.files[fi],n=si+1,rows=mixRowsOf(f,s),p=a.profiles[s.base]||{},at='data-f="'+fi+'" data-s="'+si+'"',pt=ptsOf(fi,s),h="";
 var ts=[];(rows||[]).forEach(function(r){var m=matOfP(a,r);if(m&&m!="?"&&ts.indexOf(m)<0)ts.push(m)});
 h+='<div class="r mxrow"><span class="num">'+n+'</span><button class="mixsw" '+at+' style="background:'+esc(s.mixBg||"#808080")+'" title="'+esc(t("mix_edit"))+'" aria-label="'+esc(t("mix_title",mixNameP(fi,s))+" : "+t("mix_edit"))+'"></button>'
  +'<span class="nm">'+esc(mixNameP(fi,s))+'</span><span class="mxsum">'+esc(mixSumP(f,s))+'</span>'
  +(s.extra?'<button class="rmc" '+at+' title="'+esc(t("remove_color"))+'" aria-label="'+esc(t("remove_color"))+' '+n+'">×</button>':'')+'</div>';
 h+='<div class="m">'+esc(rows?t("mix_prof",f.slots.indexOf(rows[0])+1)+" · "+(p.name||p.type||"?"):"—")+' · <button class="lnk mxe" '+at+'>'+esc(t("mix_edit"))+'</button> · <button class="lnk mxu" '+at+'>'+esc(t("mix_undo"))+'</button></div>';
 if(!rows)h+='<div class="w"><i class="mk coral"></i><span>'+esc(t("mix_bad"))+'</span></div>';else if(ts.length>1)h+='<div class="w"><i class="mk coral"></i><span>'+esc(t("mix_same",ts.join(" / ")))+'</span></div>';
 var wb=[];(pt.length?pt:s.src.length?[{src:s.src}]:[]).forEach(function(x){var b=fil(a,x.src[0]).base;if(b&&b!="?"&&p.base&&p.base!="?"&&p.base!=b&&wb.indexOf(b)<0)wb.push(b)});
 return h+wb.map(function(b){return '<div class="w"><i class="mk"></i><span>'+esc(t("warn_material",b,p.base))+'</span></div>'}).join("")}
/* profil repris de la memoire des choix (meme couleur, meme matiere que la derniere fois) */
function memOf(af,s){var r=null;(af.slots||[]).forEach(function(x){if(x.src&&x.src.length&&s.src.length&&x.src[0]==s.src[0])r=x});return!!(r&&r.mem!=null&&r.mem==s.base)}
function notesHtml(){var a=P.an,h="",maxf=0,ex=0;
 P.files.forEach(function(f){maxf=Math.max(maxf,f.slots.filter(function(s){return!s.pad&&!s.extra&&!s.mix}).length);ex+=f.slots.filter(function(s){return s.extra}).length});
 h+=capNote(a,maxf);
 twinsP().slice(0,3).forEach(function(w){h+='<div><i class="mk teal"></i><span>'+esc((P.files.length>1?t("file_n",w[0]+1):"")+t("merge_offer",w[1]+1,w[2]+1))
  +' <button class="mrg" data-f="'+w[0]+'" data-i="'+w[1]+'" data-j="'+w[2]+'">'+esc(t("merge_do"))+'</button></span></div>'});
 if(ex)h+=note("grey",t("extras_note"));
 (a.warnings||[]).forEach(function(w){h+=note("",w)});
 if(a.not_ready)h+=note("coral",a.not_ready);
 return h}
/* plus de couleurs que ton imprimante n'en tient a la fois (comme l'onglet) */
function capNote(a,maxf){var p=a.printer||{kind:"tools",capacity:4,u1:true,short:"U1"};if(maxf<=(p.capacity||1))return"";
 return note("",p.u1?t("need_ace",maxf):p.kind=="tools"?t("need_heads",maxf,p.capacity,p.short):p.kind=="single"?t("need_one",maxf):t("need_box",maxf,p.capacity,p.short))}
function pathsHtml(){var r=P.res,many=r.files.length>1,h="";
 r.files.forEach(function(f,i){h+='<code>'+esc(f.path)+'</code>'+(many?'<button data-c="'+i+'">'+esc(t("copy_path"))+'</button>':'')});return h}
function offerInfo(o){return [o.label||cap1(t("another_slicer")),o.printer].filter(Boolean).join(", ")}
function render(quiet){var v=P.v,a=P.an,say="",say2="",hint="";
 ALL.forEach(function(id){show(id,PARTS[v].indexOf(id)>=0)});pvRefreshP();
 if(v=="rest"){say=t("say_idle");say2=P.mode=="panel"?t("pn_rest2"):P.printer?t("pn_rest2b",P.printer):t("pn_rest2c");$("zone").textContent=t("pn_zone")}
 else if(v=="drag"){say=t("pn_drag");say2=t("pn_drag2");$("zone").textContent=t("pn_zone_drag")}
 else if(v=="offer"){var o=P.offer||{};say=t("pn_offer");say2=P.printer?t("pn_offer2",P.printer):t("pn_offer2g");hint=esc(t("pn_offer_hint"));
  $("card").innerHTML=docIcon()+'<div style="min-width:0"><b>'+esc(o.name)+'</b><small>'+esc(offerInfo(o))+'</small></div>'}
 else if(v=="busy"){say=t("pn_chew");say2=P.text||t("analysing")}
 else if(v=="an"&&a){say=t("u1_burp",colors(a.filaments.length));$("map").innerHTML=rowsHtml();
  var nh=notesHtml();$("notes").innerHTML=nh;show("notes",!!nh);
  var c=$("convert");c.textContent=a.files.length>1?t("convert_n",a.files.length):t("convert");c.disabled=!!a.not_ready;hint=esc(t("pn_an_hint"))}
 else if(v=="conv"){say=t("pn_conv");say2=P.text||t("p_converting")}
 else if(v=="done"&&P.res){var r=P.res,w=[];say=t("pn_done");$("paths").innerHTML=pathsHtml();show("copy",r.files.length==1);
  r.files.forEach(function(f){(f.warnings||[]).forEach(function(x){w.push(note("",x))})});$("notes").innerHTML=w.join("");show("notes",w.length>0);
  var hp=t("pn_done_hint","\u0001").split("\u0001");hint=esc(hp[0])+'<b>'+esc(t("pn_menu"))+'</b>'+esc(hp[1]||"")}
 else if(v=="err"){say=t("pn_err");say2=P.err}
 else if(v=="bye"){say=t("pn_bye");say2=t("pn_bye2")}
 $("pmodeSel").value=P.mode;
 $("say").textContent=say;$("say2").textContent=say2;show("say2",!!say2);$("hint").innerHTML=hint;if(!hint)show("hint",false);
 show("foot",["eat","later","convert","copy","cancel","ok"].some(function(id){return!$(id).classList.contains("hidden")}));
 u1For(v,quiet)}
function view(v,quiet){var was=P.v;P.v=v;document.body.setAttribute("data-v",v);render(quiet);if(was!=v&&v!="drag")send({command:"view",v:v})}
/* ---- messages du plugin ---- */
orca.onMessage(function(m){if(!m||!m.command)return;var c=m.command,v=P.v,mine=!!(m.token&&P.an&&m.token==P.an.token);
 if(m.token&&P.dead[m.token])return;                 /* travail annule */
 if(c=="hello"){if(m.lang&&L[m.lang])lang=m.lang;if(m.mode)P.mode=m.mode;if(m.printer!=null)P.printer=m.printer;statics();render(true)}
 else if(c=="offer"){P.offer=m.file;if(v!="busy"&&v!="conv"&&!P.upId)view("offer",!!m.replay)}
 else if(c=="rest"){P.offer=null;if(v!="busy"&&v!="conv"&&!P.upId){P.an=null;P.plan=null;P.res=null;view("rest",true)}}
 else if(c=="progress"){if(m.token&&(v=="busy"||m.replay))P.tok=m.token;
  if(m.replay){P.text=m.text;view(P.an?"conv":"busy",true)}
  else if(v=="busy"||v=="conv"){P.text=m.text;render(true)}
  else if(mine&&(v=="an"||v=="done")){P.text=m.text;view("conv")}}   /* l'onglet convertit ce que montre le panneau */
 else if(c=="analysis"){
  if(m.relabel){if(mine){P.an=m;if(v=="an")render(true)}return}
  if(m.replay||v=="busy"||mine){var oa=mine&&!m.replay?P.an:null,of=P.files;P.an=m;P.files=fromAnalysis(m);if(oa){carryMergesP(oa,of,m,P.files,!!m.kept);carryMixesP(of,m,P.files)}P.mgOpen=null;
   P.padsOpen={};P.res=null;P.text="";P.tok=m.token;view("an",!!m.replay||(mine&&v=="an"))}}
 else if(c=="preview"){if(mine){pvTake(P.an,m.plates);pvRefreshP()}}
 else if(c=="plan"){if(mine){var pf=fromPlan(P.an,m.files);if(pf){P.files=pf;P.mgOpen=null;if(v=="an")render(true)}}}
 else if(c=="built"){send({command:"write",token:m.token})}
 else if(c=="result"){
  if(m.relabel){if(P.res){P.res=m;if(v=="done")render(true)}return}
  if(m.replay||v=="conv"||mine){P.res=m;P.text="";view("done",!!m.replay)}}
 else if(c=="error"){if(v=="busy"||v=="conv"||P.upId){P.upId=null;P.back=v=="conv"&&P.an?"an":"rest";P.err=m.text;view("err")}}});
/* ---- gestes ---- */
$("eat").onclick=function(){P.text=t("analysing");P.tok=null;view("busy");send({command:"eat"})};
$("later").onclick=function(){P.offer=null;view("rest",true);send({command:"later"})};
$("cancel").onclick=function(){if(P.upId){send({command:"upload_drop",id:P.upId});P.upId=null}if(P.tok)P.dead[P.tok]=1;P.tok=null;view("rest",true);send({command:"cancel"})};
$("convert").onclick=function(){var a=P.an;if(!a||a.not_ready||P.v!="an")return;P.text=t("p_converting");view("conv");send({command:"convert",token:a.token,files:planOf()})};
function slotAt(el){var f=P.files[+el.getAttribute("data-f")];return f&&f.slots[+el.getAttribute("data-s")]}
function edited(){render(true);send({command:"plan",token:P.an.token,files:planOf()})}
$("map").addEventListener("change",function(e){var el=e.target;
 if(el.id=="keepSup"){if(P.v=="an"&&P.an){el.disabled=true;send({command:"replan",token:P.an.token,supports:el.checked})}return}
 if(el.id=="oneCol"){if(P.v=="an"&&P.an){el.disabled=true;send({command:"replan",token:P.an.token,one_color:el.checked})}return}
 var s=slotAt(el);if(!s||P.v!="an")return;
 if(el.tagName=="SELECT"){var sv=String(el.value);if(sv.charAt(0)=="m")mergeP(P.an,P.files[+el.getAttribute("data-f")],+el.getAttribute("data-s"),+sv.slice(1));else s.base=+sv;edited()}
 else if(el.classList.contains("pick")){var v=String(el.value).toUpperCase(),was=s.pick;s.pick=null;
  if(v!=String(slotCol(P.an,s)).slice(0,7).toUpperCase())s.pick=v;else if(!was)return;edited()}});
$("map").addEventListener("click",function(e){var b=e.target.closest&&e.target.closest("button");if(!b||P.v!="an")return;var fi=+b.getAttribute("data-f"),f=P.files[fi];if(!f)return;
 if(b.classList.contains("addc")){if(f.slots.length>=(P.an.max_filaments||16))return;f.slots.splice(mixStart(f),0,{src:[],base:nextBase(P.an,f),pick:null,pad:false,extra:true});edited()}
 else if(b.classList.contains("mxb")||b.classList.contains("mixsw")||b.classList.contains("mxe"))mixForP(fi,+b.getAttribute("data-s"),b);
 else if(b.classList.contains("mxu")){var si=+b.getAttribute("data-s"),x=f.slots[si],h=0,hb=null;atomsP(P.an,fi).forEach(function(z){if(x&&x.src&&z.src.indexOf(x.src[0])>=0){h=z.home;hb=z.base}});
  mixOut(f,si,h,hb);edited();var nb=document.querySelector('#map button.mxb[data-f="'+fi+'"][data-s="'+f.slots.indexOf(x)+'"]');if(nb)nb.focus()}
 else if(b.classList.contains("rmc")){f.slots.splice(+b.getAttribute("data-s"),1);edited()}
 else if(b.classList.contains("rst")){var s=slotAt(b);if(s){s.pick=null;edited()}}
 else if(b.classList.contains("spl")){splitP(fi,+b.getAttribute("data-s"),+b.getAttribute("data-k"));edited()}
 else if(b.classList.contains("mgb")){var k=fi+":"+b.getAttribute("data-s");P.mgOpen=P.mgOpen==k?null:k;render(true);var c=P.mgOpen&&document.querySelector("#map .mgc button");if(c)c.focus()}
 else if(b.classList.contains("mgt")){mergeP(P.an,f,+b.getAttribute("data-s"),+b.getAttribute("data-t"));edited()}
 else if(b.classList.contains("mgx")){var o=P.mgOpen;P.mgOpen=null;render(true);var ob=o&&document.querySelector('#map button.mgb[data-f="'+o.split(":")[0]+'"][data-s="'+o.split(":")[1]+'"]');if(ob)ob.focus()}
 else if(b.classList.contains("padg")){P.padsOpen[fi]=1;render(true)}});
document.addEventListener("keydown",function(e){if(e.key!="Escape"||!P.mgOpen||P.v!="an")return;var k=P.mgOpen.split(":");P.mgOpen=null;render(true);
 var o=document.querySelector('#map button.mgb[data-f="'+k[0]+'"][data-s="'+k[1]+'"]');if(o)o.focus()});
$("notes").addEventListener("click",function(e){var b=e.target.closest&&e.target.closest("button.mrg");if(!b||P.v!="an"||!P.an)return;var f=P.files[+b.getAttribute("data-f")];
 if(f){mergeP(P.an,f,+b.getAttribute("data-j"),+b.getAttribute("data-i"));edited()}});
$("copy").onclick=function(){var f=P.res&&P.res.files[0];if(f){copy(f.path);flash($("copy"))}};
$("paths").onclick=function(e){var b=e.target.closest&&e.target.closest("button[data-c]");if(b&&P.res){copy(P.res.files[+b.getAttribute("data-c")].path);flash(b)}};
$("ok").onclick=function(){P.err="";view(P.back=="an"&&P.an?"an":"rest",true)};
/* Reglage, aussi dans l'onglet (Reglages) : la U1 ici, une notification seulement, ou rien. Sans le panneau, il se range. */
$("pmodeSel").onchange=function(){var v=$("pmodeSel").value;P.mode=v;send({command:"panel_mode",mode:v});
 if(v!="panel"){view("bye");setTimeout(function(){if(P.v=="bye"&&P.mode!="panel")orca.close()},2600)}};
$("zone").onclick=function(){if(P.v=="rest")$("file").click()};
$("zone").onkeydown=function(e){if((e.key=="Enter"||e.key==" ")&&P.v=="rest"){e.preventDefault();$("file").click()}};
$("zone").onmouseenter=function(){if(P.v=="rest")u1Set("hungry")};$("zone").onmouseleave=function(){if(P.v=="rest")u1Set("idle")};
$("file").onchange=function(){var f=$("file").files[0];if(f)readFile(f);$("file").value=""};
/* Fichier glisse ou choisi : la page ne connait pas son chemin, elle l'envoie par morceaux (comme l'onglet, numeros « p… »). */
function canEat(){return P.v!="busy"&&P.v!="conv"&&!P.upId}
function readFile(f){if(!/\.3mf$/i.test(f.name||"")){P.err=t("not_3mf",f.name);P.back="rest";view("err");return}
 if(f.size>UP.MAXUP){P.err=t("too_big",size(f.size));P.back="rest";view("err");return}
 var n=Math.max(1,Math.ceil(f.size/UP.CHUNK)),id="p"+Date.now().toString(36)+Math.random().toString(36).slice(2,6),i=0;
 P.upId=id;P.tok=null;P.offer=null;P.text=n>1?t("reading",f.name,0,n):t("analysing");view("busy");
 function fail(){if(P.upId!==id)return;P.upId=null;send({command:"upload_drop",id:id});P.err=t("err_upload");P.back="rest";view("err")}
 (function next(){if(P.upId!==id)return;
  if(i>=n){P.upId=null;send({command:"analyze",upload_id:id,name:f.name});return}
  var rd=new FileReader();rd.onerror=fail;
  rd.onload=function(){if(P.upId!==id)return;var b=String(rd.result);send({command:"upload_part",id:id,i:i,n:n,data:b.slice(b.indexOf(",")+1)});i++;
   if(n>1){P.text=t("reading",f.name,i,n);if(P.v=="busy")render(true)}setTimeout(next,0)};
  rd.readAsDataURL(f.slice(i*UP.CHUNK,Math.min(f.size,(i+1)*UP.CHUNK)))})()}
var depth=0;
document.addEventListener("dragenter",function(e){e.preventDefault();depth++;if(canEat()&&P.v!="drag"){P.back=P.v;view("drag",true)}});
document.addEventListener("dragover",function(e){e.preventDefault();if(e.dataTransfer)e.dataTransfer.dropEffect=canEat()?"copy":"none"});
document.addEventListener("dragleave",function(){depth=Math.max(0,depth-1);if(!depth&&P.v=="drag")view(P.back,true)});
document.addEventListener("drop",function(e){e.preventDefault();depth=0;if(P.v=="drag")view(P.back,true);
 var f=e.dataTransfer&&e.dataTransfer.files&&e.dataTransfer.files[0];if(f&&canEat())readFile(f)});
statics();render(true);
send({command:"init",nav:nav});
})();
</script></body></html>
"""


def _html_lang(page, lang):
    """Langue de la page : « zh-CN » dans <html lang>, « zh_CN » (cle de TEXTS) pour le script."""
    return page.replace('<html lang="__LANG__">', '<html lang="%s">' % lang.replace("_", "-"), 1)


def page_html(lang=None):
    """Page de l'onglet, avec tous les textes et la langue de depart."""
    lang = lang or current_language()
    texts = json.dumps(TEXTS).replace("</", "<\\/")
    return _html_lang(PAGE, lang).replace("__TEXTS__", texts).replace("__LANG__", lang)


def _page_part(start, end, keep_end=False):
    """Morceau de la page de l'onglet repris tel quel par le panneau (la U1, ses animations, la police)."""
    a = PAGE.index(start)
    b = PAGE.index(end, a + len(start))
    return PAGE[a:b + (len(end) if keep_end else 0)]


def panel_html(lang=None):
    """Page du panneau de Preparer : ses textes dans chaque langue, la U1 et la police de l'onglet."""
    pal_js = _page_part("/* ---- palette (0.9.2) : debut", "/* ---- palette : fin ---- */", True)
    mix_js = _page_part("/* ---- melange (0.10.0) : debut", "/* ---- melange : fin ---- */", True)
    keys = set(re.findall(r'"(\w+)"', PANEL_PAGE + pal_js + mix_js)) & set(TEXTS[DEFAULT_LANG])
    texts = json.dumps({code: {k: v for k, v in t.items() if k in keys} for code, t in TEXTS.items()})
    return (_html_lang(PANEL_PAGE, lang or current_language()).replace("__TEXTS__", texts.replace("</", "<\\/"))
            .replace("__LANG__", lang or current_language())
            .replace("__FONT__", _page_part("@font-face{", "}", True))
            .replace("__U1CSS__", _page_part(".u1{display:block;height:auto}", "</style>"))
            .replace("__U1SVG__", _page_part('<template id="u1t">', "</template>", True))
            .replace("__PVJS__", _page_part("/* ---- apercu des couleurs (0.9.0) : debut", "/* ---- apercu des couleurs : fin ---- */", True))
            .replace("__PALCSS__", _page_part("/* palette (0.9.2) : debut */", "/* palette : fin */", True))
            .replace("__PALJS__", pal_js)
            .replace("__MIXCSS__", _page_part("/* melange (0.10.0) : debut */", "/* melange : fin */", True))
            .replace("__MIXJS__", mix_js))


# Icone de l'onglet : la U1 en couleur (ses 4 tetes, un 3MF dans la bouche), dessinee pour les 20 px d'Orca.
# Orca la dessine avec nanosvg : formes simples, sans clipPath, masque, filtre ni texte, et aucune des
# couleurs que son mode sombre remplace (#262E30, #909090, #009688...).
ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
<g stroke="#141920" stroke-width="1" stroke-linejoin="round">
<rect x="4.1" y="2.3" width="3.5" height="3.8" rx=".8" fill="#1B1D21"/><rect x="8.2" y="2.3" width="3.5" height="3.8" rx=".8" fill="#FFC83A"/>
<rect x="12.3" y="2.3" width="3.5" height="3.8" rx=".8" fill="#E5483F"/><rect x="16.4" y="2.3" width="3.5" height="3.8" rx=".8" fill="#F4F4F4"/>
<rect x="2.6" y="5" width="18.8" height="17" rx="4" fill="#E3E7EC" stroke-width="1.2"/>
<circle cx="8.7" cy="9.5" r="2.7" fill="#FFFFFF"/><circle cx="15.3" cy="9.5" r="2.7" fill="#FFFFFF"/>
<rect x="5.5" y="13.4" width="13" height="6.6" rx="1.8" fill="#2B1D22"/>
</g>
<circle cx="9.3" cy="10.1" r="1.3" fill="#141920"/><circle cx="14.7" cy="10.1" r="1.3" fill="#141920"/>
<path d="M8.2 19.5a3.8 1.6 0 0 1 7.6 0z" fill="#F07A8E"/>
<g transform="rotate(-12 12 16.4)"><rect x="10" y="14" width="4" height="4.8" rx=".5" fill="#FFFFFF" stroke="#141920" stroke-width=".6"/><rect x="10" y="16.3" width="4" height="1.2" fill="#22B3A5"/></g>
<path d="M6.8 13.9l.9 1.9.9-1.9zM15.4 13.9l.9 1.9.9-1.9z" fill="#FFFFFF"/>
</svg>"""


class Converter:
    """Logique de l'onglet. Les fichiers sont lus et ecrits dans le fil de l'interface (pour que les
    demandes d'autorisation d'Orca puissent s'afficher) ; l'analyse et la conversion tournent dans
    un fil a part. Les derniers resultats sont gardes et renvoyes quand la page (re)demarre : Orca
    ne construit la page qu'a la premiere ouverture de l'onglet."""

    def __init__(self):
        self.page = None        # capacite « onglet » d'Orca (post_message)
        self.lock = threading.Lock()
        self.jobs = {}          # jeton -> {"src", "path", "dest", ...}
        self.built = {}         # jeton -> resultats a ecrire
        self.counter = 0
        self.uploads = {}       # fichier glisse envoye par morceaux : id -> {"n", "parts", "size"}
        self.opened = None      # projet ouvert dans Orca s'il vient d'ailleurs
        self.cap_key = ""       # dernier message de « Memoriser » (cle de TEXTS)
        self.cap_args = ()
        self.replay = {}        # derniers messages "progress" / "analysis" / "result" (textes a traduire)
        self.lang_choice = None # "auto" ou une langue de TEXTS (options.json, lu a la demande)
        self.orca_lang = ""     # langue de l'interface d'Orca
        self.nav = ""           # langue du navigateur de la page (secours)
        self.out_key = ""       # dernier message du choix de dossier (cle de TEXTS)
        self.out_arg = ""
        self.panel = None       # la U1 dans le panneau de Preparer (Panel, plus bas)
        self.edit = None        # reglages memorises en cours de modification dans la fenetre (0.11.0)

    def attach(self, page):
        if page is not None:
            self.page = page

    def post(self, data):
        """Envoie a l'onglet et, pour le travail qu'il suit, au panneau de Preparer. data["_origin"] : qui
        a lance l'action (« panel » : le panneau). L'onglet recoit aussi les analyses et les resultats du
        panneau (pour y changer un profil ou revoir le resultat), mais pas sa progression, ses erreurs
        ni « built » : c'est le panneau qui ecrit ce qu'il a converti (l'onglet s'il est ferme)."""
        data = dict(data)
        origin = data.pop("_origin", None)
        cmd = data.get("command")
        to_panel = self.panel is not None and self.panel.relay(data, origin)
        if origin == "panel" and (cmd in ("progress", "error") or (cmd == "built" and to_panel)):
            return
        with self.lock:
            if cmd == "analysis":
                self.replay = {"analysis": data}
            elif cmd == "result":
                self.replay.pop("progress", None)
                self.replay["result"] = data
            elif cmd == "progress":
                self.replay["progress"] = data
            elif cmd == "error":
                self.replay.pop("progress", None)
        self._send(data)

    def _send(self, data):
        """Envoie a la page, textes dans la langue courante."""
        p = self.page
        if p is not None:
            try:
                p.post_message(relocalize(data))
            except Exception:
                pass

    # ---- langue
    def language_choice(self):
        if self.lang_choice is None:
            choice = load_options().get("lang", "auto")
            self.lang_choice = choice if choice in TEXTS else "auto"
        return self.lang_choice

    def refresh_language(self):
        """Langue choisie dans l'onglet, sinon celle d'Orca (a appeler sur le fil de l'interface)."""
        code = orca_language()
        if code:
            self.orca_lang = code
        choice = self.language_choice()
        set_language(choice if choice in TEXTS else lang_of(self.orca_lang or self.nav or system_language()))
        return current_language()

    def template_for(self, choice):
        """Reglages pour le plan, avec les prereglages d'Orca (fil de l'interface)."""
        template = self.pick_template(choice)
        return template.attach(read_filament_presets(template))

    def dest_hint(self, path):
        return tr("dest_in", _short_folder(output_folder(path)))

    def choose_output(self, mode, folder):
        """Dossier des fichiers convertis choisi dans l'onglet."""
        mode = mode if mode in OUT_MODES else "beside"
        folder = os.path.expanduser((folder or "").strip().strip('"'))
        options = load_options()
        self.out_key, self.out_arg = "", ""
        if mode == "folder" and not os.path.isdir(folder):
            self.out_key, self.out_arg = "err_out_dir", folder
            options["out_dir"] = folder
        else:
            options["out"] = mode
            if mode == "folder":
                options["out_dir"] = os.path.abspath(folder)
                self.out_key = "out_saved"
        try:
            save_options(options)
        except Exception as e:
            log_error("options : %s" % e)
        self.send_state()
        with self.lock:
            again = []
            if "analysis" in self.replay:
                job = self.jobs.get(self.replay["analysis"].get("token")) or {}
                self.replay["analysis"]["dest_hint"] = self.dest_hint(job.get("path", ""))
                again.append(dict(self.replay["analysis"], relabel=True))
        for m in again:
            self._send(m)

    def choose_language(self, choice, nav=""):
        """Langue choisie dans l'onglet : memorisee, puis tout est renvoye dans cette langue."""
        choice = choice if choice in TEXTS else "auto"
        self.lang_choice = choice
        try:
            options = load_options()
            options["lang"] = choice
            save_options(options)
        except Exception as e:
            log_error("options : %s" % e)
        if nav:
            self.nav = nav
        self.refresh_language()
        self.send_state()
        with self.lock:
            again = [dict(self.replay[k], relabel=True) for k in ("analysis", "result") if k in self.replay]
            again += [self.replay[k] for k in ("progress",) if k in self.replay]
        for m in again:
            self._send(m)
        if self.panel is not None:
            self.panel.relabel()

    # ---- messages de la page (fil de l'interface)
    def on_message(self, msg):
        if isinstance(msg, str):
            try:
                msg = json.loads(msg)
            except ValueError:
                return
        if not isinstance(msg, dict):
            return
        cmd = msg.get("command")
        try:
            if cmd in ("init", "lang") and msg.get("nav"):
                self.nav = str(msg["nav"])
            self.refresh_language()
            if cmd == "init":
                self.send_state()
                self.list_recent()
                with self.lock:
                    replay = [self.replay[k] for k in ("analysis", "plan", "result", "progress") if k in self.replay]
                for m in replay:
                    self._send(m)
            elif cmd == "lang":
                self.choose_language(msg.get("lang"))
            elif cmd == "outdir":
                self.choose_output(msg.get("mode"), msg.get("dir"))
            elif cmd == "recent":
                self.list_recent()
            elif cmd == "capture":
                t = capture_current_template()
                if not t.usable():
                    raise ConvertError(tr("err_not_fff"))
                save_template(t)
                self.cap_key, self.cap_args = "cap_saved", (t.short,)
                self.send_state(choice="saved")
                self.after_switch(msg)
            elif cmd == "target":
                if set_target(str(msg.get("key") or "")):
                    self.cap_key, self.cap_args = "", ()
                self.send_state(choice="saved")
                self.after_switch(msg)
            elif cmd in ("edit_open", "edit_apply"):
                self.edit_message(cmd, msg)
            elif cmd == "forget_printer":
                forget_printer(str(msg.get("key") or ""))
                self.cap_key, self.cap_args = "", ()
                self.send_state(choice="saved" if load_saved_template() is not None else "current")
                self.after_switch(msg)
            elif cmd == "upload_part":
                self.upload_part(msg)
            elif cmd == "upload_drop":
                self.drop_upload(msg.get("id"))
            elif cmd == "analyze":
                self.start_analyze(msg)
            elif cmd == "plan":
                self.set_plan(msg)
            elif cmd == "panel_mode":
                self.choose_panel_mode(msg.get("mode"))
            elif cmd == "panel_show":
                if self.panel is None or not self.panel.open():
                    raise ConvertError(tr("err_panel"))
            elif cmd == "replan":
                self.start_replan(msg)
            elif cmd == "forget_choices":
                self.forget_choices()
            elif cmd == "convert":
                self.start_convert(msg)
            elif cmd == "write":
                self.write_outputs(msg.get("token"))
        except PermissionError as e:
            self.post({"command": "error", "text": tr("err_denied", e)})
        except ConvertError as e:
            self.post({"command": "error", "text": message_of(e)})
        except Exception as e:
            import traceback
            log_error(traceback.format_exc())
            self.post({"command": "error", "text": tr("err_generic", e)})

    # ---- etat
    def template_summary(self, t):
        if t is None:
            return None
        s = t.summary()
        when = ""
        if t.source != "current":
            lt = time.localtime(t.edited_at or t.captured_at)
            when = tr("when_edited" if t.edited_at else "when_saved", lt.tm_mday, lt.tm_mon, lt.tm_year, lt.tm_hour, lt.tm_min)
        s["when"] = when
        s["u1"] = is_u1(s.get("model") or s.get("printer_model") or s.get("printer"))
        return s

    def after_switch(self, msg):
        """Autre imprimante choisie, memorisee ou oubliee : les 3MF des Telechargements sont revus pour elle,
        le panneau dit son nom, et une analyse en cours est refaite avec ses reglages."""
        self.list_recent()
        if self.panel is not None and self.panel.is_open():
            self.panel.hello()
        token = msg.get("token")
        with self.lock:
            job = self.jobs.get(token) if token else None
        if job is not None and "src" in job:
            self.start_replan({"token": token, "template": "saved"})

    def send_state(self, choice=None):
        listed, target = saved_templates()
        printers = []
        for k, t in listed:
            p = self.template_summary(t)
            p["target"] = k == target
            printers.append(p)
        saved = next((p for p in printers if p["target"]), None)
        try:
            cur = self.template_summary(current_settings())
            cur["foreign"] = bool(self.opened)
        except Exception as e:
            log_error("current_settings: %s" % e)
            cur = None
        opened = None
        if self.opened:
            o = dict(self.opened)
            o["label"] = source_label(o)
            o["todo"] = needs_conversion(o, saved["model"] if saved else "")
            opened = o
        mode, folder = output_choice()
        out_msg = (tr(self.out_key, self.out_arg) if self.out_arg else tr(self.out_key)) if self.out_key else ""
        self.post({"command": "state", "version": VERSION, "saved": saved, "current": cur, "opened": opened,
                   "printers": printers, "target": target,
                   "choice": choice, "cap": tr(self.cap_key, *self.cap_args) if self.cap_key else "",
                   "lang": current_language(), "lang_choice": self.language_choice(), "panel": panel_mode(),
                   "choices": len(load_choices()),
                   "out": {"mode": mode, "dir": folder, "msg": out_msg, "error": self.out_key == "err_out_dir"}})

    # ---- reglages memorises modifies dans la fenetre (0.11.0)
    def edit_message(self, cmd, msg):
        """« Modifier » dans la fenetre des reglages : listes a choisir (edit_open), puis changements a garder
        (edit_apply). Une erreur s'affiche dans la fenetre (edit_error), pas sous l'analyse."""
        try:
            if cmd == "edit_open":
                self.open_edit()
            else:
                self.apply_edit(msg)
        except ConvertError as e:
            self._send({"command": "edit_error", "text": message_of(e)})
        except Exception as e:
            import traceback
            log_error(traceback.format_exc())
            self._send({"command": "edit_error", "text": tr("err_generic", e)})

    def open_edit(self):
        """Reglages memorises de l'imprimante choisie et ce qu'on peut y mettre (fil de l'interface)."""
        t = load_saved_template()
        if t is None:
            raise ConvertError(tr("need_tpl"))
        data = edit_choices(t)
        self.edit = t
        data["command"] = "edit"
        self._send(data)

    def apply_edit(self, msg):
        """Garde les changements faits dans la fenetre : les reglages memorises de cette imprimante sont
        remplaces, l'analyse en cours est refaite avec eux."""
        t = self.edit
        saved = load_saved_template(t.key) if t is not None else None
        if (t is None or saved is None or t.key != str(msg.get("key") or "") or saved.captured_at != t.captured_at
                or saved.edited_at != t.edited_at):
            raise ConvertError(tr("err_edit_stale"))
        heads = edit_heads(t, msg.get("heads"))
        flows = {_int(i, -1): v for i, v in (msg.get("flows") or {}).items() if v in NOZZLE_VOLUMES}
        bed = msg.get("bed") if msg.get("bed") in BED_TYPES else None
        name = str(msg.get("process") or "")
        process = read_process(name) if name and name != _cfg_str(t.config, "print_settings_id") else None
        new = edited_template(t, heads, flows, bed, process)
        save_template(new)
        self.edit = None
        self.cap_key, self.cap_args = "cap_edited", (new.short,)
        self._send({"command": "edit_done"})
        self.send_state(choice="saved")
        self.after_switch(msg)

    def list_recent(self):
        folder = downloads_dir()
        model = target_model() or ""

        def worker():
            files = []
            try:
                names = [n for n in os.listdir(folder) if n.lower().endswith(".3mf")]
                paths = sorted((os.path.join(folder, n) for n in names), key=lambda p: -os.path.getmtime(p))[:12]
                for p in paths:
                    info = sniff_3mf(p)
                    info["label"] = source_label(info)
                    info["todo"] = needs_conversion(info, model)
                    files.append(info)
            except OSError as e:
                log_error("liste Telechargements : %s" % e)
            self.post({"command": "recent", "files": files, "folder": folder})
        threading.Thread(target=worker, daemon=True).start()

    # ---- analyse
    def pick_template(self, choice):
        """Reglages pour le plan (les reglages actuels ne sont exportes qu'a la conversion)."""
        saved = load_saved_template()
        if choice == "saved" and saved is not None:
            return saved
        try:
            cur = current_settings()
        except Exception:
            cur = None
        if cur is not None and cur.usable():
            return cur
        return saved or default_u1_template()

    def ready_message(self, choice):
        """None si la conversion peut se faire, sinon ce qu'il manque."""
        if choice == "saved" and load_saved_template() is not None:
            return None
        try:
            if current_settings().usable():
                return None
        except Exception:
            pass
        return tr("need_tpl")

    def upload_part(self, msg):
        """Un morceau d'un fichier glisse ou choisi dans la page (la page ne connait pas son chemin).
        Un gros fichier arrive en plusieurs messages de 16 Mo au plus, pour ne pas figer Orca ; un
        envoi a la fois par page (ceux du panneau sont numerotes « p… ») : un nouveau remplace l'ancien."""
        uid = str(msg.get("id") or "")
        i, n = int(msg.get("i", -1)), int(msg.get("n", 0))
        if not uid or not 0 <= i < n <= UPLOAD_PARTS_MAX:
            return
        part = base64.b64decode(msg.get("data") or "")
        with self.lock:
            up = self.uploads.get(uid)
            if up is None or up["n"] != n:
                self.uploads = {k: v for k, v in self.uploads.items() if k[:1] != uid[:1]}
                up = self.uploads[uid] = {"n": n, "parts": {}, "size": 0}
            up["size"] += len(part) - len(up["parts"].get(i, b""))
            up["parts"][i] = part
            if up["size"] > UPLOAD_MAX:
                self.uploads.pop(uid, None)
                raise ConvertError(tr("too_big", human_size(up["size"])))

    def drop_upload(self, uid):
        with self.lock:
            self.uploads.pop(str(uid), None)

    def start_analyze(self, msg, on_done=None, origin="tab"):
        """Analyse un 3MF (chemin, ou fichier envoye par la page) dans un fil a part ; renvoie son jeton.
        Un travail par origine : une analyse de l'onglet n'efface pas celle du panneau, et l'inverse."""
        if msg.get("upload_id"):
            with self.lock:
                up = self.uploads.pop(str(msg["upload_id"]), None)
            if not up or len(up["parts"]) != up["n"]:
                raise ConvertError(tr("err_upload"))
            data = b"".join(up["parts"][i] for i in range(up["n"]))
            name = os.path.basename(msg.get("name") or "projet.3mf")
            path = ""
        elif msg.get("upload"):
            data = base64.b64decode(msg["upload"])
            name = os.path.basename(msg.get("name") or "projet.3mf")
            path = ""
        else:
            path = os.path.abspath(os.path.expanduser((msg.get("path") or "").strip().strip('"')))
            if not path.lower().endswith(".3mf") or not os.path.isfile(path):
                raise ConvertError(tr("err_not_found", path))
            with open(path, "rb") as f:
                data = f.read()
            name = os.path.basename(path)
        template = self.template_for(msg.get("template"))
        ready = self.ready_message(msg.get("template"))
        one = bool(msg.get("one_per_plate"))
        mono = bool(msg.get("one_color"))
        choices = load_choices()
        keep = load_options().get("supports") == "model"
        with self.lock:
            self.counter += 1
            token = "a%d" % self.counter
            for k in [k for k, j in self.jobs.items() if j.get("origin") == origin]:
                del self.jobs[k]
                self.built.pop(k, None)
            self.jobs[token] = {"path": path, "name": name, "origin": origin, "template": msg.get("template"),
                                "one": one, "mono": mono, "presets": {"user": template.presets, "slots": template.slot_presets}}
        if origin == "panel" and self.panel is not None:
            self.panel.follow(token)
        self.post({"command": "progress", "text": tr("p_analysing", name), "token": token, "_origin": origin})

        def failed(text):
            # une analyse annulee depuis le panneau se tait ; l'onglet ignore lui-meme ce qu'il a annule
            if origin != "panel" or self.alive(token):
                self.post({"command": "error", "text": text, "token": token, "_origin": origin})

        def worker():
            ok = False
            try:
                src = Source3MF(data, name, path)
                res = analyze(src, template, one, choices=choices, supports=keep, one_color=mono)
                with self.lock:
                    job = self.jobs.get(token)
                    if job is None:         # annulee, ou remplacee par un autre 3MF
                        return
                    job["src"] = src
                    job["files"] = res["files"]
                    job["presets"] = {"user": template.presets, "slots": template.slot_presets}
                    job["profiles"] = [(p["name"], p["group"]) for p in res["profiles"]]
                res.update({"command": "analysis", "token": token, "file": name, "one_per_plate": one,
                            "dest_hint": self.dest_hint(path), "not_ready": ready, "_origin": origin})
                self.post(res)
                ok = True
            except ConvertError as e:
                failed(tr("err_in_file", name, message_of(e)))
            except Exception as e:
                import traceback
                log_error(traceback.format_exc())
                failed(tr("err_analyse", name, e))
            if on_done:
                on_done(name, ok)
            if ok:
                # 0.9.1 : les plaques sans vignette utilisable sont ensuite dessinees a partir du modele
                try:
                    draw_previews(src, src.plates, time.time() + PV_RENDER_BUDGET, alive=lambda: self.alive(token),
                                  on_plate=lambda i, pv: self.post({"command": "preview", "token": token,
                                                                    "plates": {str(i): pv}, "_origin": origin}))
                except Exception:
                    import traceback
                    log_error(traceback.format_exc())
        threading.Thread(target=worker, daemon=True).start()
        return token

    def alive(self, token):
        with self.lock:
            return token in self.jobs

    def drop_job(self, token):
        """Analyse annulee depuis le panneau : son resultat ne sera pas envoye. Une analyse deja
        terminee reste (l'onglet l'a peut-etre deja)."""
        with self.lock:
            job = self.jobs.get(token)
            if job is not None and "src" not in job:
                del self.jobs[token]

    def set_plan(self, msg, origin="tab"):
        """Plan (profils, couleurs choisies, couleurs en plus) envoye a chaque changement par l'onglet ou le
        panneau : l'autre le montre et convertit la meme chose."""
        token, files = msg.get("token"), msg.get("files")
        if not isinstance(files, list):
            return
        plan = {"command": "plan", "token": token, "files": files}
        with self.lock:
            job = self.jobs.get(token)
            if job is None:
                return
            job["plan"] = files
            if self.replay.get("analysis", {}).get("token") == token:
                self.replay["plan"] = plan      # l'onglet le retrouve s'il redemarre
        if origin == "panel":
            self._send(plan)
            if self.panel is not None:
                self.panel.keep(plan)
        elif self.panel is not None:
            self.panel.relay(plan, "tab")

    def choose_panel_mode(self, mode):
        """Reglage : panneau, notification seule ou rien quand Orca ouvre un 3MF pas regle pour la U1."""
        options = load_options()
        options["panel"] = mode if mode in PANEL_MODES else "panel"
        try:
            save_options(options)
        except Exception as e:
            log_error("options : %s" % e)
        self.send_state()
        if self.panel is not None:
            self.panel.hello()

    def _job(self, token):
        with self.lock:
            job = self.jobs.get(token)
        if not job or "src" not in job:
            raise ConvertError(tr("err_lost"))
        return job

    def start_replan(self, msg):
        """Nouvelle analyse du meme 3MF : autres reglages, un fichier par plaque, supports de l'auteur
        (gardes ou non ; ce choix est retenu pour les fois suivantes)."""
        job = self._job(msg.get("token"))
        choice = msg.get("template") if "template" in msg else job.get("template")
        template = self.template_for(choice)
        one = bool(msg.get("one_per_plate")) if "one_per_plate" in msg else bool(job.get("one"))
        mono = bool(msg.get("one_color")) if "one_color" in msg else bool(job.get("mono"))
        options = load_options()
        if "supports" in msg:
            keep = bool(msg.get("supports"))
            options["supports"] = "model" if keep else "mine"
            try:
                save_options(options)
            except Exception as e:
                log_error("options : %s" % e)
        else:
            keep = options.get("supports") == "model"
        # supports gardes ou non : tes choix (profils, couleurs, couleurs en plus) restent
        old = None
        if ("supports" in msg and one == bool(job.get("one")) and mono == bool(job.get("mono"))
                and choice == job.get("template") and job.get("profiles")):
            old = job.get("plan") or [{"plates": f["plates"], "slots": [{"src": s["src"], "base": s["base"]} for s in f["slots"]]}
                                      for f in job.get("files") or []]
        res = analyze(job["src"], template, one, choices=load_choices(), supports=keep, one_color=mono)
        if old:
            carry_choices(old, job["profiles"], res["profiles"], res["files"])
            res["kept"] = True
        with self.lock:
            job["template"] = choice
            job["one"] = one
            job["mono"] = mono
            job["files"] = res["files"]
            job["presets"] = {"user": template.presets, "slots": template.slot_presets}
            job["profiles"] = [(p["name"], p["group"]) for p in res["profiles"]]
            job.pop("plan", None)
        res.update({"command": "analysis", "token": msg.get("token"), "file": job["name"], "one_per_plate": one,
                    "dest_hint": self.dest_hint(job["path"]),
                    "not_ready": self.ready_message(choice)})
        self.post(res)

    # ---- conversion
    def start_convert(self, msg, origin="tab"):
        token = msg.get("token")
        job = self._job(token)
        choice = msg.get("template") or job.get("template")
        if choice == "current" or load_saved_template() is None:
            missing = self.ready_message("current")
            if missing:
                raise ConvertError(missing)
            template = capture_current_template()
            if not template.usable():
                raise ConvertError(tr("err_not_fff"))
            save_template(template)
            self.cap_key = "cap_current"
        else:
            template = load_saved_template()
        template.attach(job.get("presets"))
        # plan envoye par la page, sinon le dernier de l'onglet, sinon les profils proposes d'office
        files = msg.get("files") or job.get("plan") or [
            {"plates": f["plates"], "slots": [{"src": s["src"], "base": s["base"]} for s in f["slots"]],
             "supports": job["src"].keep_supports}
            for f in job.get("files") or []]
        hydrate_presets(template, files)
        self.remember(job, template, files)
        tag = {"token": token, "_origin": origin}
        self.post(dict(tag, command="progress", text=tr("p_converting")))

        def worker():
            try:
                results = convert(job["src"], template, files,
                                  progress=lambda t: self.post(dict(tag, command="progress", text=t)))
                with self.lock:
                    self.built[token] = results
                self.post(dict(tag, command="built"))
            except ConvertError as e:
                self.post(dict(tag, command="error", text=message_of(e)))
            except Exception as e:
                import traceback
                log_error(traceback.format_exc())
                self.post(dict(tag, command="error", text=tr("err_convert", e)))
        threading.Thread(target=worker, daemon=True).start()

    def remember(self, job, template, files):
        """Memoire des choix : profils changes a la main pour les couleurs du modele (fil de l'interface)."""
        try:
            choices = load_choices()
            if learn_choices(choices, job["src"], template, files, job.get("files")):
                save_choices(choices)
                self.post({"command": "choices", "n": len(choices)})
        except Exception as e:
            log_error("choix : %s" % e)

    def forget_choices(self):
        save_choices({})
        self.send_state()

    def write_outputs(self, token):
        with self.lock:
            results = self.built.pop(token, None)
            job = self.jobs.get(token)
        if not results or not job:
            raise ConvertError(tr("err_nothing"))
        folder = output_folder(job["path"])
        files = []
        for r in results:
            path = _free_path(os.path.join(folder, r["name"]))
            with open(path, "wb") as f:
                f.write(r["data"])
            files.append({"name": os.path.basename(path), "path": path, "plates": r["plates"],
                          "filaments": r["filaments"], "colors": r["colors"],
                          "warnings": r["report"]["warnings"]})
        self.send_state()
        self.post({"command": "result", "files": files, "token": token})

    # ---- evenements d'Orca
    def notify(self, text, hypertext="", callback=None, level="ImportantNotificationLevel"):
        try:
            ui = orca.host.ui
            lvl = getattr(ui.NotificationLevel, level, None) or getattr(ui.NotificationLevel, "ImportantNotificationLevel")
            if callback is None:
                ui.push_notification(lvl, str(text))
            else:
                ui.push_notification(lvl, str(text), str(hypertext), callback)
        except Exception as e:
            log_error("notification : %s" % e)

    def prepare(self, path):
        """Clic sur la notification : analyse du projet ouvert, prete dans l'onglet."""
        try:
            self.refresh_language()
            choice = "saved" if load_saved_template() is not None else "current"

            def done(name, ok):
                if ok:
                    self.notify(tr("n_ready", name), level="RegularNotificationLevel")
            self.start_analyze({"path": path, "template": choice}, on_done=done)
        except ConvertError as e:
            self.notify(tr("n_error", message_of(e)), level="WarningNotificationLevel")
        except Exception as e:
            log_error("preparation : %s" % e)
        return True

    def on_project_opened(self, path):
        """Projet ouvert dans Orca. S'il n'est pas regle pour la U1 : la U1 le reclame dans le panneau
        de Preparer, ou une notification (selon le reglage, ou si le panneau ne peut pas)."""
        self.opened = None
        foreign = False
        if path and path.lower().endswith(".3mf"):
            if _inside(path, downloads_dir()):
                info = sniff_3mf(path)
                foreign = needs_conversion(info)
            else:
                # un projet ouvert d'ailleurs : a convertir s'il n'est pas pour ton imprimante (sans
                # imprimante memorisee, on ne sait pas : rien)
                target = target_model()
                try:
                    model = printer_model_name(current_settings().config)
                    foreign = bool(target) and not same_printer(model, target)
                except Exception:
                    model, foreign = "", False
                info = {"path": path, "name": os.path.basename(path), "app": "", "printer": model}
        if not foreign:
            if self.panel is not None:
                self.panel.project_changed()
            return
        self.opened = info
        mode = panel_mode()
        shown = mode == "panel" and self.panel is not None and self.panel.offer_file(info)
        if not shown and mode != "off":
            what = source_label(info) if info.get("app") else tr("another_slicer")
            where = (" (%s)" % info["printer"]) if info.get("printer") else ""
            mine = load_saved_template()
            text = (tr("n_foreign", info["name"], what, where, mine.short) if mine is not None
                    else tr("n_foreign0", info["name"], what, where))
            self.notify(text, tr("n_link"), lambda p=path: self.prepare(p))
        self.send_state()

    def on_new_project(self):
        self.opened = None
        if self.panel is not None:
            self.panel.project_changed()
        self.send_state()


def _inside(path, folder):
    try:
        p = os.path.normcase(os.path.abspath(path))
        f = os.path.normcase(os.path.abspath(folder))
        return os.path.commonpath([p, f]) == f
    except ValueError:
        return False


def _output_folder(source_path):
    """Dossier du fichier d'origine, sauf dossiers temporaires / d'application -> Telechargements."""
    folder = os.path.dirname(source_path)
    low = os.path.normcase(folder)
    for bad in (os.environ.get("TEMP"), os.environ.get("TMP"), os.environ.get("APPDATA"),
                os.environ.get("LOCALAPPDATA"), "/tmp"):
        if bad and _inside(low, bad):
            return downloads_dir()
    return folder or downloads_dir()


def _short_folder(folder):
    home = os.path.expanduser("~")
    if _inside(folder, home):
        rel = os.path.relpath(folder, home)
        return tr("downloads") if rel in ("Downloads",) else rel
    return folder


def _free_path(path):
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    for i in range(2, 100):
        cand = "%s (%d)%s" % (base, i, ext)
        if not os.path.exists(cand):
            return cand
    return "%s (%d)%s" % (base, int(time.time()), ext)


CONVERTER = Converter()


class Panel:
    """La U1 dans un panneau a cote du plateau (onglets Preparer et Apercu ; create_dock_panel
    d'OrcaSlicer 2.5.1). Elle se montre quand Orca ouvre un 3MF pas regle pour la U1, le mange,
    propose tes profils et le convertit ; un 3MF glisse sur elle suit le meme chemin. C'est le travail
    de l'onglet (meme Converter) : l'onglet recoit l'analyse du panneau (pour changer un profil ou
    ajouter une couleur) et ce qui y change revient ici (« plan »)."""

    WIDTH, HEIGHT = 340, 620    # en DIP ; ensuite, Orca garde la place et la taille choisies

    def __init__(self, conv):
        self.conv = conv
        conv.panel = self
        self.handle = None      # orca.host.ui.UiDockPanel
        self.lock = threading.Lock()
        self.token = None       # analyse que suit le panneau
        self.offer = None       # projet ouvert pas regle pour la U1 : ce que la U1 propose de manger
        self.eaten = None       # proposition mangee (elle revient si l'analyse est annulee)
        self.view = "rest"      # ecran de la page (elle le dit a chaque changement)
        self.last = {}          # derniers messages du travail suivi (renvoyes si la page redemarre)

    # ---- le panneau d'Orca
    def is_open(self):
        h = self.handle
        try:
            return h is not None and bool(h.is_open())
        except Exception:
            return False

    def open(self):
        """Montre le panneau, cree au besoin (il revient ou l'utilisateur l'avait range). False si cet
        Orca ne sait pas faire de panneau."""
        if self.is_open():
            try:
                self.handle.show()
                return True
            except Exception as e:
                log_error("panneau : %s" % e)
                return False
        try:
            self.handle = orca.host.ui.create_dock_panel(
                html=panel_html(), title=PLUGIN_NAME, width=self.WIDTH, height=self.HEIGHT,
                on_message=self.on_message, on_close=self.on_close, dock="right")
            return True
        except Exception as e:
            log_error("panneau : %s" % e)
            self.handle = None
            return False

    def hide(self):
        if self.is_open():
            try:
                self.handle.hide()
            except Exception as e:
                log_error("panneau : %s" % e)

    def on_close(self):
        """Croix du panneau : Orca le detruit. Il revient au prochain 3MF pas regle pour la U1, ou avec
        le bouton des Reglages de l'onglet."""
        with self.lock:
            self.handle = None
            self.token, self.offer, self.eaten, self.last, self.view = None, None, None, {}, "rest"

    def send(self, data):
        h = self.handle
        if h is None:
            return False
        try:
            h.post(relocalize(data))
            return True
        except Exception as e:
            log_error("panneau : %s" % e)
            return False

    # ---- la page
    def hello(self):
        mine = load_saved_template()
        self.send({"command": "hello", "lang": current_language(), "mode": panel_mode(), "version": VERSION,
                   "printer": mine.short if mine is not None else ""})

    def push(self):
        """Tout ce que montre le panneau, pour une page qui (re)demarre."""
        self.hello()
        with self.lock:
            offer, last = self.offer, dict(self.last)
        if offer is not None:
            self.send({"command": "offer", "file": offer, "replay": True})
        elif "analysis" in last:
            self.send(dict(last["analysis"], replay=True))
            if "plan" in last:
                self.send(last["plan"])
            if "result" in last:
                self.send(dict(last["result"], replay=True))
            elif "progress" in last:
                self.send(dict(last["progress"], replay=True))
        elif "progress" in last:
            self.send(dict(last["progress"], replay=True))
        else:
            self.send({"command": "rest"})

    def relabel(self):
        """Nouvelle langue : textes du panneau, et derniers messages retraduits."""
        if not self.is_open():
            return
        self.hello()
        with self.lock:
            last = dict(self.last)
        for k in ("analysis", "result"):
            if k in last:
                self.send(dict(last[k], relabel=True))
        if "progress" in last:
            self.send(last["progress"])

    def keep(self, plan):
        """Plan change dans le panneau : renvoye si la page du panneau redemarre."""
        with self.lock:
            if plan.get("token") == self.token:
                self.last["plan"] = plan

    def relay(self, data, origin):
        """Message d'un travail (lance par l'onglet ou le panneau) : au panneau s'il suit ce travail.
        « built » d'une conversion lancee dans l'onglet reste a l'onglet (c'est lui qui ecrit)."""
        token, cmd = data.get("token"), data.get("command")
        if token is None or token != self.token or (cmd == "built" and origin != "panel"):
            return False
        with self.lock:
            if cmd == "analysis":
                self.last = {"analysis": data}
            elif cmd == "plan":
                self.last["plan"] = data
            elif cmd == "preview" and self.last.get("analysis"):
                for pl in self.last["analysis"].get("plates") or []:
                    if str(pl.get("index")) in (data.get("plates") or {}):
                        pl["pv"] = data["plates"][str(pl["index"])]
            elif cmd == "progress":
                self.last["progress"] = data
            elif cmd == "result":
                self.last.pop("progress", None)
                self.last["result"] = data
            elif cmd == "error":
                self.last.pop("progress", None)
        return self.send(data)

    # Appele sur le fil de l'interface quand la page ecrit.
    def on_message(self, msg):
        if isinstance(msg, str):
            try:
                msg = json.loads(msg)
            except ValueError:
                return
        if not isinstance(msg, dict):
            return
        cmd = msg.get("command")
        conv = self.conv
        try:
            if cmd == "init" and msg.get("nav"):
                conv.nav = str(msg["nav"])
            conv.refresh_language()
            if cmd == "init":
                self.push()
            elif cmd == "view":
                self.view = str(msg.get("v") or "rest")
            elif cmd == "eat":
                with self.lock:
                    offer = self.offer
                path = (offer or {}).get("path") or (conv.opened or {}).get("path")
                if not path:
                    raise ConvertError(tr("err_gone"))
                self.start({"path": path}, eaten=offer)
            elif cmd == "later":
                with self.lock:
                    self.offer, self.eaten, self.view = None, None, "rest"
                self.hide()
            elif cmd == "upload_part":
                conv.upload_part(msg)
            elif cmd == "upload_drop":
                conv.drop_upload(msg.get("id"))
            elif cmd == "analyze":
                self.start({"upload_id": msg.get("upload_id"), "name": msg.get("name")})
            elif cmd == "cancel":
                self.cancel()
            elif cmd == "plan":
                conv.set_plan(msg, origin="panel")
            elif cmd == "replan":
                again = {"token": msg.get("token")}
                for k in ("supports", "one_color"):
                    if k in msg:
                        again[k] = bool(msg.get(k))
                conv.start_replan(again)
            elif cmd == "panel_mode":
                conv.choose_panel_mode(msg.get("mode"))
            elif cmd == "convert":
                conv.start_convert({"token": msg.get("token"), "files": msg.get("files")}, origin="panel")
            elif cmd == "write":
                conv.write_outputs(msg.get("token"))
        except PermissionError as e:
            self.send({"command": "error", "text": tr("err_denied", e)})
        except ConvertError as e:
            self.send({"command": "error", "text": message_of(e)})
        except Exception as e:
            import traceback
            log_error(traceback.format_exc())
            self.send({"command": "error", "text": tr("err_generic", e)})

    # ---- le travail du panneau
    def start(self, msg, eaten=None):
        """Analyse demandee dans le panneau, avec tes reglages memorises (sinon ceux d'Orca)."""
        choice = "saved" if load_saved_template() is not None else "current"
        with self.lock:
            self.offer, self.eaten = None, eaten
        self.conv.start_analyze(dict(msg, template=choice), origin="panel")

    def follow(self, token):
        with self.lock:
            self.token, self.last, self.offer, self.view = token, {}, None, "busy"

    def cancel(self):
        """Annuler pendant l'analyse : rien n'arrivera ; le 3MF propose (s'il y en avait un) revient."""
        with self.lock:
            token, self.token, self.last = self.token, None, {}
            eaten, self.eaten = self.eaten, None
            self.offer, self.view = eaten, "offer" if eaten else "rest"
        if token:
            self.conv.drop_job(token)
        if eaten is not None:
            self.send({"command": "offer", "file": eaten})

    # ---- projets ouverts dans Orca
    def offer_file(self, info):
        """Projet ouvert dans Orca, pas regle pour la U1 : la U1 le reclame. False si elle ne peut pas
        (elle mache deja un 3MF, ou cet Orca n'a pas de panneaux) : notification a la place."""
        if self.is_open() and self.view in ("busy", "conv"):
            return False
        card = {"path": info.get("path") or "", "name": info.get("name") or "",
                "label": source_label(info) if info.get("app") else "",
                "printer": info.get("printer") or "", "colors": info.get("colors") or 0}
        was_open = self.is_open()
        with self.lock:
            self.offer, self.eaten, self.token, self.last, self.view = card, None, None, {}, "offer"
        if not self.open():
            with self.lock:
                self.offer, self.view = None, "rest"
            return False
        if was_open:
            self.send({"command": "offer", "file": card})
        return True

    def project_changed(self):
        """Projet regle pour la U1, ou nouveau projet : une proposition ou un travail termine n'a plus
        lieu d'etre, le panneau se range (il revient au prochain 3MF pas regle pour la U1)."""
        with self.lock:
            if self.handle is None or self.view not in ("offer", "done"):
                return
            if self.view == "done":
                self.token, self.last = None, {}
            self.offer, self.eaten, self.view = None, None, "rest"
        self.send({"command": "rest"})
        self.hide()


PANEL = Panel(CONVERTER)


# --------------------------------------------------------------------------- enregistrement dans Orca

if orca is not None:

    class Mange3MFTab(orca.pages.PagesPluginCapabilityBase):
        """Onglet « Munch-3MF » de la fenetre principale d'Orca."""

        def get_name(self):
            return PLUGIN_NAME

        def get_icon(self):
            try:
                path = os.path.join(storage_dir(), "mange3mf_icon.svg")
                with open(path, "w", encoding="utf-8") as f:
                    f.write(ICON_SVG)
                return path
            except Exception:
                return ""

        def get_default_config(self):
            return {}

        def get_ui(self):
            CONVERTER.attach(self)
            CONVERTER.refresh_language()
            return page_html()

        # Appele sur le fil de l'interface.
        def on_message(self, data):
            CONVERTER.attach(self)
            CONVERTER.on_message(data)

        def on_lifecycle_event(self, event, ctx):
            CONVERTER.attach(self)
            try:
                CONVERTER.refresh_language()
                if event == getattr(orca.LifecycleEvent, "ProjectOpened", object()):
                    CONVERTER.on_project_opened(getattr(ctx, "name", "") or "")
                elif event == getattr(orca.LifecycleEvent, "NewProject", object()):
                    CONVERTER.on_new_project()
            except Exception as e:
                log_error("evenement : %s" % e)

    @orca.plugin
    class Mange3MF(orca.base):
        def register_capabilities(self):
            dl = downloads_dir()
            try:
                orca.request_permissions(fs_read=[os.path.join(dl, "*")], fs_readwrite=[os.path.join(dl, "*")],
                                         threading=True)
            except Exception:
                orca.request_permissions(threading=True)
            orca.register_capability(Mange3MFTab)
