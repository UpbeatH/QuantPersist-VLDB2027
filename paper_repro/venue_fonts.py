#!/usr/bin/env python3
"""Unified Venue-Native Typography Helper for ACM (`acmart`) and USENIX (`usenix-2020-09`) Figures.

Eliminates body-vs-figure font disconnects by loading the exact OpenType font families used by
pdflatex (`Linux Libertine O` for ACM `acmart`; `TeX Gyre TermesX` for USENIX `newtxtext`; plus
`Inconsolatazi4` for monospace code tokens), converting CFF `.otf` outlines to quadratic TrueType
`.ttf` once on demand so Matplotlib embeds pure Type-42 (`Type0/CIDFontType2`) outlines with:
- 0 Type-3 fonts (`pdf.fonttype = 42`, `ps.fonttype = 42`),
- 0 `TimesNewRomanPSMT` / `DejaVuSans` / `STIXGeneral` / `Consolas` fallbacks,
- `mathtext.fontset = "custom"` bound directly to the active venue serif family.
"""
from __future__ import annotations

import pathlib
import tempfile
from typing import Literal

import matplotlib
import matplotlib.font_manager as fm
import matplotlib.pyplot as plt

THIS_DIR = pathlib.Path(__file__).resolve().parent
LOCAL_FONT_CACHE = THIS_DIR / "fonts"
TEMP_FONT_CACHE = pathlib.Path(tempfile.gettempdir()) / "venue_ttf_cache"

MIKTEX_OTF_ROOTS = [
    pathlib.Path.home() / "AppData/Local/Programs/MiKTeX/fonts/opentype",
    pathlib.Path("/usr/share/texlive/texmf-dist/fonts/opentype"),
    pathlib.Path("/usr/share/fonts/opentype"),
]

OTF_SPECS = [
    "LinLibertine_R.otf",
    "LinLibertine_RB.otf",
    "LinLibertine_RI.otf",
    "LinLibertine_RBI.otf",
    "TeXGyreTermesX-Regular.otf",
    "TeXGyreTermesX-Bold.otf",
    "TeXGyreTermesX-Italic.otf",
    "TeXGyreTermesX-BoldItalic.otf",
    "Inconsolatazi4-Regular.otf",
    "Inconsolatazi4-Bold.otf",
]


def _otf_to_ttf(otf_path: pathlib.Path, ttf_path: pathlib.Path, max_err: float = 0.6) -> None:
    from fontTools.pens.cu2quPen import Cu2QuPen
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib import TTFont, newTable

    tt = TTFont(str(otf_path))
    if "CFF " not in tt:
        tt.save(str(ttf_path))
        return
    gorder = tt.getGlyphOrder()
    gset = tt.getGlyphSet()
    glyf = newTable("glyf")
    glyf.glyphs = {}
    glyf.glyphOrder = gorder
    for gn in gorder:
        pen = TTGlyphPen(None)
        gset[gn].draw(Cu2QuPen(pen, max_err=max_err, reverse_direction=True))
        glyf.glyphs[gn] = pen.glyph()
    del tt["CFF "]
    for _tbl in ("VORG", "TeX ", "FFTM"):
        if _tbl in tt:
            del tt[_tbl]
    tt.sfntVersion = "\x00\x01\x00\x00"
    tt["loca"] = newTable("loca")
    tt["glyf"] = glyf
    maxp = newTable("maxp")
    maxp.tableVersion = 0x00010000
    maxp.numGlyphs = len(gorder)
    maxp.maxPoints = 0
    maxp.maxContours = 0
    maxp.maxCompositePoints = 0
    maxp.maxCompositeContours = 0
    maxp.maxZones = 1
    maxp.maxTwilightPoints = 0
    maxp.maxStorage = 0
    maxp.maxFunctionDefs = 0
    maxp.maxInstructionDefs = 0
    maxp.maxStackElements = 0
    maxp.maxSizeOfInstructions = 0
    maxp.maxComponentElements = 0
    maxp.maxComponentDepth = 0
    tt["maxp"] = maxp
    tt["post"].formatType = 2.0
    tt["post"].extraNames = []
    tt["post"].mapping = {}
    tt["post"].glyphOrder = gorder
    ttf_path.parent.mkdir(parents=True, exist_ok=True)
    tt.save(str(ttf_path))


def ensure_venue_ttfs() -> pathlib.Path:
    cache_dir = LOCAL_FONT_CACHE if LOCAL_FONT_CACHE.exists() else TEMP_FONT_CACHE
    cache_dir.mkdir(parents=True, exist_ok=True)
    registered_paths = {pathlib.Path(f.fname).resolve() for f in fm.fontManager.ttflist if f.fname}
    for otf_name in OTF_SPECS:
        ttf_name = pathlib.Path(otf_name).with_suffix(".ttf").name
        ttf_path = (LOCAL_FONT_CACHE / ttf_name) if (LOCAL_FONT_CACHE / ttf_name).is_file() else (cache_dir / ttf_name)
        if not ttf_path.is_file() or ttf_path.stat().st_size < 10_000:
            for root in MIKTEX_OTF_ROOTS:
                if root.exists():
                    found = list(root.rglob(otf_name))
                    if found:
                        _otf_to_ttf(found[0], ttf_path)
                        break
        if ttf_path.is_file() and ttf_path.resolve() not in registered_paths:
            fm.fontManager.addfont(str(ttf_path))
            registered_paths.add(ttf_path.resolve())
    return cache_dir


def configure_venue_mpl(venue: Literal["acmart", "usenix"]) -> str:
    """Configure Matplotlib rcParams to match the exact LaTeX body & math fonts of `venue`."""
    ensure_venue_ttfs()
    serif_name = "Linux Libertine O" if venue == "acmart" else "TeX Gyre TermesX"
    mono_name = "Inconsolatazi4"
    rc = {
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
        "svg.fonttype": "none",
        "text.usetex": False,
        "font.family": "serif",
        "font.serif": [serif_name],
        "font.sans-serif": [serif_name],
        "font.monospace": [mono_name],
        "mathtext.fontset": "custom",
        "mathtext.default": "it",
        "mathtext.rm": serif_name,
        "mathtext.it": f"{serif_name}:italic",
        "mathtext.bf": f"{serif_name}:bold",
        "mathtext.sf": serif_name,
        "mathtext.tt": mono_name,
        "mathtext.cal": f"{serif_name}:italic",
        "axes.unicode_minus": True,
    }
    matplotlib.rcParams.update(rc)
    plt.rcParams.update(rc)
    return serif_name
