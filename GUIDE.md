<p align="center"><img src="docs/visuals/github_banner.png" alt="Munch-3MF: eats any 3MF, spits out a project for your printer" width="100%"></p>

# Munch-3MF — user guide

> 🇫🇷 Version française : [LISEZMOI.md](LISEZMOI.md) · Overview: [README.md](README.md)

**Eats any 3MF and spits out an OrcaSlicer project ready for your printer**: Snapmaker U1, Bambu Lab, Prusa, Flashforge, Creality, Qidi, Anycubic, Elegoo… every filament printer in Orca.
MakerWorld / Bambu Studio projects, Printables / PrusaSlicer, Snapmaker Orca, OrcaSlicer and its forks, plain 3MFs from CAD tools: exactly the model's colors (one filament per color), the painting and the plates are kept, and **your** settings are used.

- Version: **0.9.1** (2026-12-02) — see [CHANGELOG.md](CHANGELOG.md) (in French). Formerly called Mange-3MF.
- For: OrcaSlicer 2.5 (Python plugins), all its filament printers: tool changers, one nozzle with a color box, several nozzles, a single spool ([§ 5](#5-every-printer))
- Languages: all 23 of Orca's, from English to Japanese (Orca's language by default, selectable in the tab: [§ 4.5](#45-language-of-the-tab))
- Author: Dragg with his friend Claude — GPL-3.0 license ([LICENSE](LICENSE))
- Community plugin, unofficial, not affiliated with Snapmaker, Bambu Lab, Prusa, Flashforge, Creality, Anycubic, Elegoo or OrcaSlicer. **Use at your own risk**: always check the converted project before printing.
- Code, releases and bugs: [github.com/Dragg30000/munch-3mf](https://github.com/Dragg30000/munch-3mf)
- Like it? [Buy Dragg a coffee on Ko-fi](https://ko-fi.com/dragg) ☕

---

## Contents

1. [The problem](#1-the-problem)
2. [What the plugin does](#2-what-the-plugin-does)
3. [Install and update](#3-install-and-update)
4. [Use](#4-use)
5. [Every printer](#5-every-printer)
6. [What is kept, replaced, removed](#6-what-is-kept-replaced-removed)
7. [Known limits](#7-known-limits)
8. [Troubleshooting](#8-troubleshooting)
9. [What's in the repository](#9-whats-in-the-repository)
10. [Support the project](#10-support-the-project)

---

## 1. The problem

When you open in OrcaSlicer a 3MF made with another slicer or for another printer (Bambu Studio for MakerWorld, PrusaSlicer for Printables, Snapmaker Orca…), the parts arrive but **not the colors or your settings**. On the U1, for example:

- the author's filaments are replaced by Orca's defaults: 4 slots (one per U1 head), for example 4 × "Generic ABS" in the same teal color. Everything shows in one color;
- a 7-color project loses the painting of colors 5 to 7, because Orca only keeps those 4 slots;
- the printer, nozzle and plate change too (for example the U1 with a 0.2 nozzle, a 0.10 process and the Cool Plate, hence the "ABS on Cool Plate" error);
- parts can move to another plate or off the bed.

On a Bambu Lab, a Prusa, a Flashforge, an Anycubic or an Elegoo, the author's printer, process and filaments come with the model: you set everything again by hand, color by color.

Why: Orca only treats as its own the 3MFs signed by Bambu Studio or OrcaSlicer (Snapmaker Orca signs "Snapmaker_Orca"), and the author's settings (Bambu printer, Snapmaker profiles) don't match your printer. So it falls back to its own defaults.

## 2. What the plugin does

Munch-3MF adds a **Munch-3MF tab** to OrcaSlicer, and a **panel beside the plate** (Prepare and Preview) where the U1, our mascot, asks for the 3MFs that aren't set up for your printer ([§ 4.6](#46-the-u1-beside-the-plate)). It reads the original 3MF itself, **without going through Orca's import**, and builds a real OrcaSlicer project:

- **every printer in Orca**: tool changer and IDEX (U1, Prusa XL, CORE One INDX, Flashforge Creator 5, Snapmaker J1…), one nozzle with a color box (Bambu Lab AMS, Prusa MMU3, Flashforge AD5X IFS, Creality CFS, Anycubic ACE Pro, Qidi Box, Elegoo…), several nozzles (Bambu Lab H2D…), a single spool; your settings are saved per printer ([§ 5](#5-every-printer));
- **exactly the model's colors**: one file with all the plates and **one filament per color** (7 colors give 7 filaments). Nothing is split into several files, no color is merged unless you ask;
- **colors**: the filament of each object and each part, the painting (renumbered filament by filament), modifiers, layer ranges, per-layer color or tool changes, per-feature filaments (walls, infill, supports…);
- **plates**: same plates, same names, same parts on them, placed on your bed (same position if the bed is the same, otherwise the same position relative to the center, or centered if it doesn't fit);
- **settings**: yours (printer, nozzles, process, plate type), saved in one click from Orca, one set per printer. Nothing is taken from the author's settings;
- **filament profiles**: each color gets one of your profiles in the same material, the one with the closest color, with its values for each nozzle variant (High flow, Standard…). You can pick another one in the tab: one from your saved settings or **any of your Orca filament presets**. The values written are the current ones of the Orca preset with the same name, so Orca recognizes your presets when it opens the project;
- **colors**: the model's, or the one you pick for a filament;
- **color preview**: each plate's thumbnail is repainted with your colors as soon as you change one (picked color, merge, All in one color), in the tab and beside the plate; a click shows it large, with **Model colors** / **Your colors** to compare ([§ 4.3](#43-analyze));
- **merging**: two colors you'll print from the same spool (two nearly identical blues…) can share one filament, with the **Merge** button on their row; the tab offers it by itself when two colors have the same color and the same material ([§ 4.3](#43-analyze));
- **PrusaSlicer projects** (Printables): parts, negative parts, modifiers, painting, per-layer color changes, layer ranges and the common per-object settings (walls, infill…) come along; **plain 3MFs** from CAD tools (Fusion, Onshape…) keep their colors (one color = one filament);
- **Orca's system presets**: besides your own profiles, each color's list offers the ones Orca shows for your printer, grouped by brand; if the model wants PETG and none of your profiles is PETG, the best one is picked for you, with a warning to check it;
- **remembered choices**: a profile you change by hand for a color comes back next time for the same color and material;
- **the author's supports**: your call, one tick keeps them (type, support filament), otherwise your settings apply;
- **filament order**: the colors closest to your current spools take their slots (the heads of a tool changer, the slots of your box), the others follow;
- **purge** (one-nozzle printer): computed from the colors of the converted project, like Orca does when you change a color;
- **a single spool**: All in one color puts every part and the painting on your filament.

![Opened as is in Orca: 4 × Generic ABS. Converted by Munch-3MF: 7 colors, 7 filaments](docs/visuals/before_after.jpg)

The converted file is written next to the original (or in the folder you choose), signed with your printer's name, for example `My model - U1-by-Dragg.3mf` or `My model - P1S-by-Dragg.3mf`. You then open it with **File › Open Project (Ctrl+O)**: an Orca plugin cannot open a project by itself.

## 3. Install and update

**From Orca Cloud** (easiest, with updates): in Orca's **Plugins** window, look for "Munch-3MF" among the Orca Cloud plugins and subscribe.

**By hand**:

1. Download `mange_3mf_any.py` (latest version on [GitHub › Releases](https://github.com/Dragg30000/munch-3mf/releases/latest)). In OrcaSlicer, open the **Plugins** menu. In the Plugins window: **Install a plugin › Install local plugin**, then choose `mange_3mf_any.py`.
2. Orca shows the permissions the plugin asks for; accept them:
   - read and write in your **Downloads** folder, to list the downloaded 3MFs and write the converted files there;
   - run **background threads**: the analysis and the conversion run in the background so Orca doesn't freeze.
3. The **Munch-3MF** tab appears at the end of the tab bar, after Prepare, Preview, Device…

**Update** (for example from 0.2.1): install the new file the same way. Orca warns that the plugin is already installed: choose to replace the old one. Version 0.1.0 was started from the Plugins window (▶ button); since 0.2.0 it is a tab.

For a 3MF stored outside Downloads, Orca asks for permission when the plugin reads it (and writes the converted file next to it).

## 4. Use

### 4.1 Save your settings (once)

Set Orca to your printer and your usual settings: printer (nozzle, High flow / Standard), process, plate type and your filament profiles (your spools', in your box's order: they are the profiles offered for the models' colors). The easiest way: open one of your projects. Then, in the Munch-3MF tab, click **Settings** at the top of the tab (or **Change** next to your settings), then **Save Orca's current settings**. The plugin keeps a copy of these settings and uses it for every conversion.

The tab's home shows them as on the printer: on a tool changer, one card per head (T1 to T4 on the U1) with its nozzle and its spool color, the extra filaments "via multiACE"; otherwise your spools feeding your nozzle, or your nozzles (left and right on an H2D). Then the printer, the process and the plate.

Several printers: save the settings of each, see [§ 4.7](#47-several-printers).

Do it again when your usual settings change, or edit them right in the window (below). In the same window, you can also pick **Orca's current settings** instead of the saved ones.

**Edit without going back to Orca** (0.11.0): in the Settings window, **Edit** (next to "Saved settings"), or a click on a head, a spool, the process or the plate, opens one row per head (or per slot of your box): spool color, filament profile, nozzle (Standard / High flow); then the process and the plate. The lists are Orca's: your presets, Orca's for your printer. **Save** keeps the changes in this printer's saved settings ("edited …"); Orca itself is not touched. Handy when you swap a head's spool or switch a head to High flow.

![Edit in the Settings window: one row per head (color, filament profile, nozzle), then the process and the plate](docs/captures/en/17_modifier.png)

Still in the Settings window, **Converted files** sets where they are written: **next to the original 3MF** (default), **in Downloads**, or **in this folder**: paste a folder path (in File Explorer: right-click the folder › "Copy as path"), then **OK**. The choice is kept and shown at the bottom of the home view. Orca may ask for permission to write in a folder outside Downloads. **Close** (or Esc) closes the window.

> Do it **before** opening a foreign 3MF in Orca: at that point, Orca's current settings are the author's project or Orca's defaults. The Settings window tells you so ("from the open project").

![The Settings window](docs/captures/en/5_reglages.png)

### 4.2 Pick the 3MF

![The tab's home](docs/captures/en/1_reglages_et_fichiers.png)

- the home view lists the **latest 3MFs of your Downloads**, with their origin (Bambu Studio, Snapmaker Orca, OrcaSlicer…), their printer and their number of colors ("to convert" or "already for the U1"): click **Analyze** on the line;
- or **drop a 3MF** on the tab: the U1 drawn in "The 3MF to eat" opens its mouth, swallows it, chews during the analysis, then burps the model's colors (a file that is not a 3MF gets spat out). Clicking it opens a file picker. A click during the show skips it; animations stop if Windows is set to reduce animations;
- or paste the path of a 3MF under the U1 (in File Explorer: right-click the file › "Copy as path"), then **Analyze**;
- or **Browse…** (drag and drop and Browse: files up to 500 MB; a large file is read in pieces, the page shows "Reading … (3/7)");
- or **open it directly in Orca**: the U1 shows up beside the plate and offers to eat it ([§ 4.6](#46-the-u1-beside-the-plate)). If you chose "a notification", a **notification** offers "Prepare the conversion in the Munch-3MF tab" instead: one click starts the analysis, and a second notification tells you when it is ready. Then just open the tab (a plugin cannot bring its tab to the front by itself).

![The U1 is hungry: "Yum! Drop it…"](docs/captures/en/4_glouton.png)

### 4.3 Analyze

During the analysis the U1 chews and the page tells you how far it is. Then the analysis replaces the home view:

- in the title, the file, its number of colors and plates, where it comes from (software, printer, nozzle, bed size) and its numbered colors;
- **Plates**: their thumbnail (or their colors) and their colors. Since 0.9.0 the thumbnail is **repainted with your colors**: change a color, merge two colors or tick All in one color, and the part changes color on the thumbnail, shading and highlights kept. The **Model colors** / **Your colors** buttons next to the title compare before and after. **Click the thumbnail to see it large**, with the list of colors (the model's → yours); Esc or ✕ closes it. It is a preview made from the 3MF's thumbnail: close to the real print, not exact. It is accurate for Bambu Studio (MakerWorld), OrcaSlicer and Snapmaker Orca projects, which carry an unlit thumbnail that says which filament is where. When the thumbnail is not enough (PrusaSlicer project, CAD or scripted 3MF, unknown filament colors, no thumbnail at all), Munch-3MF **draws the plate itself from the model's parts** (0.9.1), a few seconds after the analysis: each part in its filament's color, painting included, seen from above for a flat part, from three quarters otherwise. An unknown color is grey there. Until the drawing arrives, the plate's color dots take your colors;
- **Before converting**: things to know (more colors than your printer holds, mixed colors, unreadable painting…);
- **Colors and filaments**: for each filament, the model's color, the plates where it is used, and **the filament profile** used. The list has two parts: **In your settings** (the slots of your saved settings) and **Your presets** (all your Orca filament presets, in alphabetical order as in Orca, including those that are also in your settings; those made for another printer are listed apart). A warning shows when the profile's material is not the model's;
- **one profile can be used for several colors**: each filament keeps the model's color, whatever profile you pick;
- **mix filaments** (0.10.0): you don't have one of the model's colors? The **Mix** button (two circles, next to Merge) opens the same window as OrcaSlicer 2.5's: 2 or 3 of your filaments of the same material (numbered color swatches; the material in the tooltip; clicking a filament the other row already has swaps them), their ratio (at least 10% each; a slider for two, a triangle for three), a bottom-to-top **gradient** for two filaments (direction, curve: click to add a point, drag it, right-click to remove it; One gradient per part), and **suggested mixes**, closest to the model color first, next to the **result** (computed like Orca). The color moves to the end of the list (Orca keeps mixed filaments after the real ones), with "mix of 3 + 1, 30% / 70%", **edit** and **undo**; its place on a head becomes a free slot, where you can put one of your spools for the mix. A mix's filaments say "used in mix 7" and can no longer be merged or removed. The button is on **extra colors** too (**+ Add a color**, then **Mix**, with "Wanted color": the row's own): as many mixes as you like, ready to paint in Orca (16 filaments at most). In Orca it is a real mixed filament (alternating layers, printed with the chosen filaments): the color shows mostly on the sides; with a single nozzle (AMS), every change purges;
- **merge colors**: two of the model's colors to print from the same spool? The **Merge** button next to the profile (just the icon when the window is narrow) lists the file's other colors under the row; they are also at the end of the profile list (**Merge with**). The color joins the one you pick, which keeps its profile and its color (one filament for both) and shows "+ blue (split)". On a head (or a slot of your box), a free slot keeps its place, so the other colors stay on their spool; beyond that, the next rows move up. **split** puts it back as the analysis proposed. When two colors have the same material and an almost identical color (even with two different profiles, say after giving one row the color of another), "Before converting" says so, with a **Merge them** button; two colors you just split are not offered again;
- the **free slots** (the heads, or the slots of your box, that the model doesn't use): their color and profile are up to you, like the other rows;
- **+ Add a color**: an extra filament in the project that the model doesn't use, to paint or recolor a part in Orca later (handy, as Orca doesn't let you add a filament to the project). By default, the next spool of your settings that isn't in the table yet; pick its color and profile, the cross removes it, 16 filaments at most per file. An extra color doesn't change the G-code as long as no part uses it;
- the **color swatch** of each filament: click it to pick another color from a **palette of 24 common colors** (0.9.2; the current color is ringed), or **Custom…** for your system's full color picker ("color changed", with a link back to the model's color). With the keyboard: Enter or Space on the swatch, the arrow keys to choose, Escape to close;
- the unused slots, when the model has fewer than 4 colors (Orca keeps at least one slot per head);
- the **One file per plate** box (under "Before converting"), if you prefer one file per plate, each with only its plate's colors;
- the **Keep the author's supports** box (when the project has supports): the author's support type and support / interface filaments (renumbered). Unticked, your support settings apply. Your profile and color choices stay when you tick or untick it, and the choice is kept for the next files;
- **Orca's system presets**: after **In your settings** and **Your presets**, the list offers the ones Orca shows for your printer (those ticked in its filament selection window), one group per brand: **System presets · Generic**, **· Polymaker**… Your own profile is still picked by default; when none of your profiles has a color's material (PETG, TPU…), the best system preset of that material is picked (even if it isn't ticked in Orca) and "Before converting" says so. A system preset you pick is read in full from Orca at conversion; check its temperatures before printing;
- **"your choice from last time"** under a color: the profile you picked by hand for that color (same material, same or very close color) in an earlier conversion. Going back to the suggested profile forgets it; **Settings** › **Forget my profile choices** clears them all.

![Analysis of a 7-color project](docs/captures/en/2_analyse.png)

![Merge them under Before converting, two blues on a single row ("+ blue (split)") and the Merge button open on the last color](docs/captures/en/11_fusion.png)

![Color preview: the dragon's orange turned blue, on the thumbnail and large](docs/captures/en/12_apercu.png)

![Color palette open on the orange swatch, with Custom… for the full color picker](docs/captures/en/13_palette.png)

![The Mix window: the model color, the result, the filaments, their ratio and the suggested mixes](docs/captures/en/14_melange.png)

![Two colors made as mixes, at the end of the list; their filaments say "used in mix"](docs/captures/en/15_melange_ligne.png)

### 4.4 Convert and open

**Convert** (at the bottom of the tab, progress shows next to it) writes the file in the chosen folder ([§ 4.1](#41-save-your-settings-once)): by default next to the original 3MF (or in Downloads if it came from a temporary folder or from drag and drop). An existing file is never overwritten: `(2)`, `(3)`… are added to the name. **Cancel**, next to Convert, goes back to the home view without writing anything (it also works during the analysis).

The tab then shows **Open it in Orca: 3 steps**: **Copy path**, then in Orca **File › Open Project (Ctrl+O)**, paste the path (Ctrl+V) and confirm. Your settings and the colors are already in the project. At the bottom, **Back to the colors** reopens the analysis (to change a profile and convert again), **Convert another 3MF** goes back to the home view.

![File ready](docs/captures/en/3_resultat.png)

Before printing, check in Orca:

- the **filament profiles** if a warning "the model wants PETG…" is shown;
- the **prime tower**, placed where the author put it (moved like the parts);
- the position of the parts if a warning "too large for your bed" is shown.

### 4.5 Language of the tab

The tab follows Orca's language, in all 23 of them: English, French, German, Spanish, Italian, Chinese (simplified, or traditional for Taiwan, Hong Kong and Macao), Japanese, Korean, Russian, Ukrainian, Polish, Czech, Portuguese (Brazil), Dutch, Swedish, Turkish, Hungarian, Catalan, Basque, Lithuanian, Thai and Vietnamese (English for any other language). The list at the top right of the tab (**Auto**, then each language in its own name: Français, English, Deutsch, 日本語, Русский…) lets you pick another one; the choice is kept. Everything switches at once, even the analysis on screen (the profiles you picked by hand are kept). Orca notifications and the names of per-plate files (`… - U1-by-Dragg - plate 2.3mf`, `… - U1-by-Dragg - plaque 2.3mf`, `… - Platte 2.3mf`…) follow too. German, Spanish, Italian and the 18 languages added in 0.7.2 were translated by Claude, with the words of Orca's own interface in each language: corrections are welcome.

### 4.6 The U1 beside the plate

When Orca opens a 3MF that isn't set up for the U1 (a MakerWorld, Bambu Studio or Snapmaker Orca project…), the U1 shows up in a **panel to the right of the plate**, in Prepare and Preview (Orca only shows plugin panels there):

1. **"Yum!"**: she shows the file, where it comes from and its printer. **Eat it** starts the analysis with your saved settings (or Orca's current settings if none are saved). **Not now** puts her away.
2. **"Burp!"**: one row per filament, as in the tab. Click the swatch to change the color (palette of common colors, or Custom…), and pick the filament profile among your settings and your presets. The **free slots** row opens to choose their filament; **+ Add a color** adds an extra color (the cross removes it). The **Merge** button (the icon on the right of each color), **split** and **Merge them** work as in the tab, and so does the **Mix** button (two circles; 0.10.0, the window takes the panel's width). Above the colors, the **plate's thumbnail repainted with your colors** (0.9.0), with Model colors / Your colors as soon as a color changes; a click shows it large in the panel. Warnings (material, more than 4 filaments…) show below. **Convert** writes the file in the folder chosen in Settings.
3. **"It's ready!"**: the file's path and **Copy path**, then **File › Open Project (Ctrl+O)**, paste the path and confirm.

![The U1 in Prepare: she asks for the 3MF, you pick colors and profiles, the project is ready](docs/captures/en/6_panneau.png)

The panel and the tab do the same work: an analysis started in the panel also shows in the tab, with what the tab has on top (plate thumbnails, One file per plate…), and what you change on one side shows on the other.

You can also **drop a 3MF on the panel** (or click "Drop a 3MF here" to pick one): same path, no need for the tab. Orca keeps the panel's place and size. The cross closes it; it comes back with the next 3MF that isn't set up for your printer.

Rather keep her in the tab? At the bottom of the panel, **When a 3MF isn't set up**: **I show up here** (default), **a notification** (as before 0.5.3) or **nothing**. The same choice is in the tab's **Settings** window, with the **Put the U1 in Prepare** button to bring her in right away. The panel needs OrcaSlicer 2.5.1 or later.

### 4.7 Several printers

Got several printers (a U1 and a P1S, say)? Save the settings of each ([§ 4.1](#41-save-your-settings-once)): set Orca to one, **Save Orca's current settings**, then to the other, and again. The plugin keeps **one set of settings per printer** (saving again replaces that printer's set).

- On the home screen and at the top of the analysis, **For: P1S · U1** picks the printer to convert for. An analysis on screen is redone right away with its settings.
- In the **Settings** window, one card per printer (date, heads or nozzle and filaments): tick the one to convert for; **Remove** forgets its settings.
- The Downloads list and the Prepare panel follow the chosen printer: "already for your P1S", "This 3MF isn't set up for your P1S".

![Two saved printers: "For: P1S · U1", and the P1S card, four spools feeding its nozzle](docs/captures/en/8_imprimantes.png)

![The Settings window: one card per printer](docs/captures/en/9_reglages_imprimantes.png)

### 4.8 A single spool: All in one color

If your settings have a single filament (a printer without a color box), a model with several colors offers the **All in one color** box (under "Before converting", and in the panel): one row, **all colors**, and every part and the painting go on your filament, with its color (or the one you pick). Unticked, each color keeps its filament: you'll swap spools during the print.

![All in one color: one row for the model's three colors](docs/captures/en/10_une_couleur.png)

## 5. Every printer

The converted project is made for **the printer of your settings**, whatever it is: every filament printer in Orca. The plugin tells four families apart in its Orca settings:

| Family | Examples | What the plugin does |
|---|---|---|
| **Tool changer** (one head per filament) | Snapmaker U1, Prusa XL 5T, Prusa CORE One INDX 4T and 8T, Flashforge Creator 5 and 5 Pro, WonderMaker ZR Ultra; IDEX and dual heads: Snapmaker J1, Artisan, A350 Dual, UltiMaker S5, RatRig V-Core 4 IDEX, Z-Bolt Dual… | One card per head; colors go to the heads whose spool looks most like them; Orca keeps at least one slot per head. |
| **One nozzle and a color box** | Bambu Lab A1, P1S, P2S, X1, H2S (AMS); Prusa MK4, MK4S, CORE One with MMU3; Anycubic Kobra 3 V2, S1, X (ACE Pro); Elegoo Centauri Carbon; Flashforge AD5X (IFS); Creality K1C, K2, Hi (CFS); Qidi Q2, X-Plus 4 (Qidi Box); Voron and other Klipper printers with an ERCF or Box Turtle; Co Print ChromaSet… | Your spools (in the order of your settings, your box's order) feeding your nozzle; colors go to the slots whose spool looks most like them; the purge between colors is computed like Orca does. |
| **Several nozzles** | Bambu Lab H2D, H2C, X2D; Raise3D Pro3 | Each slot keeps the nozzle set in your settings; purge computed for each nozzle. |
| **A single spool** | Prusa MINI, MK4S or CORE One without a box, Flashforge Adventurer 5M, or settings with one filament | **All in one color** box ([§ 4.8](#48-a-single-spool-all-in-one-color)). |

The **Bambu Lab H3C** (9 heads) and the **P3C** are not in Orca 2.5.3 yet: the plugin is ready for the day Orca has their profiles (tested with imitated profiles). The converted file is signed with your printer's name: `My model - P1S-by-Dragg.3mf`. Since 0.7.1, Flashforge and about forty more printers (Creality with the CFS, Qidi with the Box, IDEX, Voron, UltiMaker, Raise3D, Sovol…) are checked with their real Orca profiles, 76 in all since 0.7.3 (Orca 2.5.3's profiles, with the Prusa MK4S MMU3 HF, the Anycubic Kobra 3 Max V2 and the Qidi X-Max 4).

### More colors than your printer holds

The converted project always has **one filament per color**. If your printer holds fewer at a time, "Before converting" says so:

- **Snapmaker U1**: Orca accepts more filaments than heads and **assigns the heads** when slicing. Above 4 filaments the G-code also uses `T4`, `T5`…: the printer must handle them, for example with the **multiACE** virtual toolheads, whose Preflight fetches the spools from the ACE units. Without it, tick **One file per plate**: each file only has its plate's colors (4 at most for most models);
- **other tool changers**: "6 filaments for 5 heads"; tick **One file per plate** if each plate fits on your heads;
- **one nozzle and a box**: "7 colors for 4 slots" (the number of filaments in your settings): load more spools (one more box), or one file per plate;
- **a single spool**: tick **All in one color**, or swap spools during the print.

Example: Pokéballs in 7 colors over 6 plates (black; white; red; white + purple + pink; yellow + black; blue + red) give **one file with 7 filaments** and 6 plates.

Two Orca limits:

- on a tool changer, it keeps **at least one filament per head** (4 on the U1). A 2-color model therefore has 4 slots, 2 of them unused: they stay your current spools;
- it can only **paint 16 filaments**: beyond that, the painting of colors 17 and up is lost (the analysis says so).

Mixed colors (Snapmaker Orca Full Spectrum, Orca mixed filaments) become plain colors, each with its own filament.

## 6. What is kept, replaced, removed

| | |
|---|---|
| **Kept** | Geometry, objects and parts, negative parts, modifiers, support blockers / enforcers, color painting (renumbered), support, seam and fuzzy skin painting, layer ranges and variable layer heights, per-layer color / tool changes, per-object or per-part settings (walls, infill…), plate names, locking, print order per plate, spiral vase per plate, cuts, brim ears, model pictures and description (MakerWorld), prime tower position, the author's supports if you tick the box. |
| **Replaced by your settings** | Printer, nozzles, process, plate type. Filaments: one per model color, with one of your profiles (same material, closest color, your choice from last time, or the one you pick) or, when none has that material, an Orca profile for the U1; nozzle variants included. |
| **Removed** | The author's thumbnails and G-code (Orca makes them again), the author's embedded profiles, the author's filament / nozzle assignment (yours is kept), plate type per plate, filament order per plate, mixed colors from your settings. |

## 7. Known limits

- **Version 0.11.0**: checked against the code and profiles of OrcaSlicer 2.5.3; tested outside OrcaSlicer, with the real printer profiles of 76 printers from Orca 2.5.3 (Bambu Lab, Prusa, Flashforge, Creality, Qidi, Anycubic, Elegoo, Snapmaker, UltiMaker, Raise3D, Voron, RatRig, Sovol…) (a real MakerWorld 3MF, a real PrusaSlicer project, Bambu Studio, PrusaSlicer, Snapmaker Orca and CAD projects built for the tests, Orca 2.5.1-style settings and presets with nozzle variants, a fake OrcaSlicer, the tab and the panel rendered in Chrome in English and French, the tab also in Russian, Japanese, Chinese, Thai, Lithuanian and Hungarian). The 0.7.2 translations have not been proofread by native speakers yet (since 0.7.3, Orca's tabs and menu carry the names of Orca's own translation). Version 0.4.0 has run in a real Orca 2.5.1 (tab, analysis, clean profile names); so has 0.5.0 (new interface, analysis, profile choice), then the Prepare panel. Conversion with more than 4 filaments, and for printers other than the U1, are still to be tried on a real printer: feedback is welcome. Bambu Lab H3C and P3C: ready when Orca has their profiles.
- **PrusaSlicer** projects: uncommon per-object settings (fuzzy skin…) are not carried over, a warning names them; resin (SLA) projects are refused. The PrusaSlicer conversion is still to be tried in a real Orca.
- **Already sliced** files (`.gcode.3mf`, `.bgcode`): refused, they don't contain the model.
- **Materials**: if neither your profiles nor Orca's profiles for your printer have the model's material, the plugin warns you but doesn't create a profile.
- The **author's supports** are kept only if you tick the box; their line width, speeds and cooling stay yours.
- An Orca plugin **cannot open** a project (open the converted file with Ctrl+O) nor **bring its tab to the front** by itself.
- The **panel** only exists in Prepare and Preview, and Orca shows it in both: it can't be limited to one of them.

## 8. Troubleshooting

| Message or problem | What to do |
|---|---|
| "I need your settings…" | Select your printer and your profiles in Orca (or open one of your projects), then **Settings** › **Save Orca's current settings**. |
| "the open project has no filament (FFF) printer" | Orca is on a resin printer: select your filament printer before saving. |
| The converted file is not for the right printer | Pick it next to **For:** (home or analysis) or in **Settings**, then convert again. Not there? Save its settings ([§ 4.7](#47-several-printers)). |
| "the reference project must come from OrcaSlicer" | Version 0.2.0 or older: update to 0.2.1 or later (OrcaSlicer 2.5.1 signs its projects "BambuStudio-02.08.01.55"). |
| "Access denied by Orca: …" | The file is outside Downloads and the permission was refused. Put the file in Downloads, drop it on the tab, accept Orca's request, or manage permissions in the **Plugins** window (plugin details). |
| "File too large to be read here" | A file over 500 MB was dropped or picked with Browse: put it in Downloads or paste its path (no limit in those two cases). |
| "The file did not arrive in full" | Reading a dropped file was interrupted: drop it again. |
| The tab is in the wrong language | Pick it in the list at the top right of the tab (**Auto** follows Orca's language). |
| The U1 doesn't show up in Prepare | She only comes for a 3MF that isn't set up for your printer (the one chosen in the tab), and if **Settings** › "When Orca opens a 3MF not set up for your printer" is on "the U1 shows up beside the plate". If she is already chewing another 3MF, you get a notification. **Put the U1 in Prepare** (in Settings) brings her in. |
| "this OrcaSlicer can't show the panel" | You need OrcaSlicer 2.5.1 or later. Meanwhile, choose "a notification only" in **Settings**. |
| The panel takes too much room | Change its size or place: Orca keeps them. Or choose **a notification** or **nothing** at the bottom of the panel. |
| "PrusaSlicer project for a resin printer", "already sliced file" | See [§ 7](#7-known-limits). |
| A profile comes back by itself for a color | That's the remembered choices ("your choice from last time"): pick the right profile, it is remembered instead, or **Settings** › **Forget my profile choices**. |
| The tab doesn't show | Check in the Plugins window that Munch-3MF is loaded and enabled. With many plugin tabs, the last ones go into the ▾ menu at the end of the bar (the number of visible tabs is set in Orca's preferences). |
| Long profile names "…(a project.3mf)" | These are copies Orca makes when a project's settings differ from your presets. Since 0.4.0 the plugin writes the values of your Orca presets, so Orca recognizes them. To clean your saved settings, open one of your clean projects (or pick your presets in Orca), then **Settings** › **Save Orca's current settings**. |
| "Folder not found" | The path pasted in **Settings** › **Converted files** doesn't exist: check it (no quotes, no file name at the end). |
| Odd colors or parts in the converted project | Open an [issue on GitHub](https://github.com/Dragg30000/munch-3mf/issues) with the link to the model (MakerWorld…) and a screenshot of the tab. The plugin logs errors in `erreurs.log`, in its storage folder (under `%APPDATA%\OrcaSlicer\orca_plugins\`). |

## 9. What's in the repository

| File | Role |
|---|---|
| `mange_3mf_any.py` | The plugin (the only file to install in Orca). |
| `README.md` | Overview (home page of the repository). |
| `GUIDE.md` | This user guide. |
| `LISEZMOI.md` | The same guide in French. |
| `CHANGELOG.md` | Version history (in French). |
| `docs/FONCTIONNEMENT.md` | Technical notes (3MF formats, painting, plates, color plan, project settings) to work on the code (in French). |
| `docs/captures/` | Screenshots of the tab (home, analysis, file ready, hungry U1, Settings window, two printers, All in one color, merging colors) and of the Prepare panel; English ones in `docs/captures/en/`. |
| `docs/visuals/` | Visuals for Orca Cloud and GitHub (banner, before / after, staged screenshots, the hungry U1 GIF). |
| `docs/visuals/logo/` | The logo: icon (SVG, 512 px PNG), mascot without background, wide logo for dark or light backgrounds, tab icon. |
| `tests/` | Automated tests (without Orca): `python tests/run_all.py`. See [tests/README.md](tests/README.md) (in French). |
| `LICENSE` | GPL-3.0 license. |

## 10. Support the project

Munch-3MF is free. If it saves you time, you can buy Dragg a coffee on **[Ko-fi](https://ko-fi.com/dragg)** ☕ (**Copy link** at the top of the tab). Feedback helps just as much: an [issue](https://github.com/Dragg30000/munch-3mf/issues) with the link to a model that converts badly, a screenshot, an idea.

---

⚠️ Beta software provided **as is, without any warranty** (GPL-3.0). **Use at your own risk**: always check the converted project before printing; the author cannot be held liable for any damage to the printer or the prints.
