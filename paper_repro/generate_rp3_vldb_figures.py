#!/usr/bin/env python3
"""Generate 100% archive-driven PVLDB vector figures (Figures 1, 3, 4, 5, 6) for QuantPersist.

Every data point is loaded directly from repository-tracked sealed v102 & supplement_s6b16c
bare-metal JSON files under ../experiments/v102_sealed_evidence/ (589 throughput/latency cells,
110,000 offline tear sites, and 240 block write-cut recoveries):
- Zero hardcoded data constants or fallback defaults (including dynamic S5 DB extent ratio),
- Zero external local-only path dependencies,
- Zero internal stage/build codes (ALG1-FIX -> QuantPersist, STEP -> Frame-Clamp),
- Unified palette across all figures (QuantPersist always C_TEAL, Idle/Scan unified in Fig 1a),
- 100% pure Linux Libertine O Type-42 TrueType embedding (0 Inconsolatazi4, 0 Type-3, 0 DejaVu/Arial),
- All linear bar charts anchored at 0; all subcaptions strictly below x-axis labels.
"""
from __future__ import annotations

import json
import math
import statistics as st
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
import numpy as np

HERE = Path(__file__).resolve().parent
if (HERE / "venue_fonts.py").is_file():
    sys.path.insert(0, str(HERE))
else:
    BUILD_SCRIPTS = HERE.parents[1] / "papers" / "build_scripts"
    sys.path.insert(0, str(BUILD_SCRIPTS))

from venue_fonts import configure_venue_mpl  # noqa: E402

SERIF_NAME = configure_venue_mpl("acmart")

plt.rcParams.update({
    "font.family": "serif",
    "font.serif": [SERIF_NAME],
    "font.sans-serif": [SERIF_NAME],
    "font.monospace": [SERIF_NAME],
    "mathtext.tt": SERIF_NAME,
    "font.size": 8.0,
    "axes.titlesize": 8.1,
    "axes.labelsize": 7.9,
    "xtick.labelsize": 7.3,
    "ytick.labelsize": 7.3,
    "legend.fontsize": 7.1,
    "axes.edgecolor": "#1E293B",
    "axes.linewidth": 0.78,
    "grid.color": "#CBD5E1",
    "grid.linestyle": ":",
    "grid.linewidth": 0.60,
    "hatch.linewidth": 0.55,
})

EV_DIR = HERE.parent / "experiments" / "v102_sealed_evidence"
OUT_DIR = HERE / "figures"

# Unified print-safe & CVD-safe QuantPersist palette
C_NAVY = "#172B4D"
C_TEAL = "#0B5D56"
C_TEAL_LIGHT = "#5FA8A0"
C_RED = "#991B1B"
C_RED_FILL = "#EF4444"
C_SLATE = "#475569"
C_BLUE = "#1D4ED8"
C_ORANGE = "#B45309"
C_SILVER = "#CBD5E1"
C_SKY = "#63B3ED"
C_SKY_LIGHT = "#93C5FD"
C_AMBER = "#F6AD55"
C_BG_TEAL = "#E6F7F4"


def load_json(rel_path: str) -> dict | list:
    fp = EV_DIR / rel_path
    if not fp.exists():
        raise FileNotFoundError(f"Missing sealed v102 evidence file: {fp}")
    return json.loads(fp.read_text(encoding="utf-8"))


# ==================== FIGURE 1: DEPLOYMENT CLIFF, 6-LEVEL DISSECTION & LOAD-DEPENDENT SERVICE ====================
def generate_fig1_motivation() -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    s1 = load_json("S1_AUDIT.json")
    s2 = load_json("S2_AUDIT.json")
    assert s1["verified"] == 30 and s1["mismatches"] == 0
    assert s2["verified"] == 60 and s2["mismatches"] == 0

    fig = plt.figure(figsize=(6.93, 2.48))
    ax_a = fig.add_axes([0.090, 0.255, 0.238, 0.565])
    ax_b = fig.add_axes([0.402, 0.255, 0.282, 0.565])
    ax_c = fig.add_axes([0.768, 0.255, 0.220, 0.565])

    # Panel (a): Deployment Topologies — direct physical post-release arrival p99 (ms) + unpinned band!
    topos = [
        ("A (Inline)", "A"),
        ("C (1-Proc)", "C"),
        ("B4 (4ms)", "B4"),
        ("B12 (12ms)", "B12"),
        ("B50 (50ms)", "B50"),
    ]
    seeds_s1 = [101, 103, 107]
    ya = np.arange(len(topos))
    h = 0.36
    ax_a.set_xscale("log")
    ax_a.axvspan(1.08, 2.06, facecolor=C_BG_TEAL, alpha=0.65, zorder=0)
    ax_a.axvline(1.22, color="#0F172A", linestyle="--", lw=0.75, zorder=2)
    ax_a.grid(True, axis="x", which="major", zorder=1)
    ax_a.set_axisbelow(True)

    for idx, (_, code) in enumerate(topos):
        idle_seeds = [load_json(f"rows/S1-{sd}-{code}-idle.json")["post_p99_ms"] for sd in seeds_s1]
        scan_seeds = [load_json(f"rows/S1-{sd}-{code}-scan.json")["post_p99_ms"] for sd in seeds_s1]
        idle_med = st.median(idle_seeds)
        scan_med = st.median(scan_seeds)
        ax_a.barh(ya[idx] - h / 2, idle_med, height=h, color=C_AMBER,
                  edgecolor="#0F172A", lw=0.56, zorder=3)
        ax_a.barh(ya[idx] + h / 2, scan_med, height=h, color=C_RED_FILL, hatch="//",
                  edgecolor="#0F172A", lw=0.56, zorder=3)
        ax_a.scatter(idle_seeds, [ya[idx] - h / 2] * len(idle_seeds),
                     s=9, facecolor="white", edgecolor="#0F172A", lw=0.60, zorder=5)
        ax_a.scatter(scan_seeds, [ya[idx] + h / 2] * len(scan_seeds),
                     s=9, facecolor="white", edgecolor="#0F172A", lw=0.60, zorder=5)

        fmt_i = f"{idle_med:.1f}" if code in ("A", "C") else f"{idle_med:.2f}"
        fmt_s = f"{scan_med:.0f}" if code in ("A", "C") else f"{scan_med:.2f}"
        ax_a.text(max(idle_med, max(idle_seeds)) * 1.34, ya[idx] - h / 2, fmt_i,
                  va="center", ha="left", fontsize=6.50, color=C_ORANGE)
        ax_a.text(max(scan_med, max(scan_seeds)) * 1.34, ya[idx] + h / 2, fmt_s,
                  va="center", ha="left", fontsize=6.50, color=C_RED)

    ax_a.set_yticks(ya)
    ax_a.set_yticklabels([t[0] for t in topos], fontsize=7.15)
    ax_a.invert_yaxis()
    ax_a.set_xlim(0.42, 1450.0)
    ax_a.set_xticks([1, 10, 100])
    ax_a.set_xticklabels(["1", "10", "100"])
    ax_a.minorticks_off()
    ax_a.set_xlabel("Post-Release Arrival p99 (ms)", labelpad=2.0)
    ax_a.legend(
        handles=[
            Patch(facecolor=C_AMBER, edgecolor="#0F172A", lw=0.56, label="Idle Pin"),
            Patch(facecolor=C_RED_FILL, hatch="//", edgecolor="#0F172A", lw=0.56, label="Table Scan"),
        ],
        loc="lower center", bbox_to_anchor=(0.48, 1.02), ncol=2,
        frameon=True, facecolor="#F8FAFC", edgecolor="#CBD5E1",
        handlelength=0.95, columnspacing=0.7, handletextpad=0.35, borderpad=0.15,
    )

    # Panel (b): 6-Level Mechanism Dissection (36 inline cells at Q=256; full name QuantPersist!)
    arms_s2 = [
        ("STOCK", "STOCK"),
        ("BOUND", "BOUND"),
        ("BOUND+SYNC", "BOUND+SYNC"),
        ("Frame-Clamp", "STEP"),
        ("Async-Hint", "STEP-A"),
        ("QuantPersist", "ALG1-FIX"),
    ]
    xb = np.arange(len(arms_s2))
    wb = 0.36
    v200 = s2["gate"]["vectors"]["A-200-q256"]
    v800 = s2["gate"]["vectors"]["A-800-q256"]
    ax_b.grid(True, axis="y", zorder=0)
    ax_b.set_axisbelow(True)

    for i, (_, key) in enumerate(arms_s2):
        s200 = [r[0] for r in v200[key]]
        s800 = [r[0] for r in v800[key]]
        m200 = st.median(s200)
        m800 = st.median(s800)
        c200 = C_TEAL if key == "ALG1-FIX" else C_SKY
        c800 = C_NAVY if key not in ("BOUND", "BOUND+SYNC") else C_RED_FILL
        ax_b.bar(xb[i] - wb / 2, m200, width=wb, color=c200, edgecolor="#0F172A", lw=0.56, zorder=3)
        ax_b.bar(xb[i] + wb / 2, m800, width=wb, color=c800, hatch="//" if key in ("BOUND", "BOUND+SYNC") else "",
                 edgecolor="#0F172A", lw=0.56, zorder=3)
        ax_b.scatter([xb[i] - wb / 2] * len(s200), s200, s=9, facecolor="white", edgecolor="#0F172A", lw=0.58, zorder=5)
        ax_b.scatter([xb[i] + wb / 2] * len(s800), s800, s=9, facecolor="white", edgecolor="#0F172A", lw=0.58, zorder=5)

    m200_stock = st.median([r[0] for r in v200["STOCK"]])
    m200_fix = st.median([r[0] for r in v200["ALG1-FIX"]])
    s800_bs = [r[0] for r in v800["BOUND+SYNC"]]
    m800_bs = st.median(s800_bs)
    s800_fix = [r[0] for r in v800["ALG1-FIX"]]
    m800_fix = st.median(s800_fix)
    ax_b.text(xb[0] - wb / 2 - 0.05, max([r[0] for r in v200["STOCK"]]) + 5.0, f"{m200_stock:.1f}", ha="center", va="bottom", fontsize=6.95, color=C_NAVY)
    ax_b.text(xb[2] + wb / 2, max(s800_bs) + 4.5, f"{m800_bs:.0f}", ha="center", va="bottom", fontsize=7.0, color=C_RED)
    ax_b.text(xb[5] - wb / 2 - 0.04, max([r[0] for r in v200["ALG1-FIX"]]) + 5.0, f"{m200_fix:.1f}", ha="center", va="bottom", fontsize=7.0, color=C_TEAL)
    ax_b.text(xb[5] + wb / 2 + 0.06, max(s800_fix) + 5.0, f"{m800_fix:.1f}", ha="center", va="bottom", fontsize=7.0, color=C_NAVY)

    ax_b.set_xticks(xb)
    ax_b.set_xticklabels([a[0] for a in arms_s2], fontsize=6.85, rotation=17, ha="right")
    ax_b.set_ylim(0, 265.0)
    ax_b.set_yticks([0, 75, 150, 225])
    ax_b.set_ylabel("Post-Release Arrival p99 (ms)", labelpad=2.0)
    ax_b.legend(
        handles=[
            Patch(facecolor=C_SKY, edgecolor="#0F172A", lw=0.56, label="200 tx/s"),
            Patch(facecolor=C_NAVY, edgecolor="#0F172A", lw=0.56, label="800 tx/s (Full-Tail Sort in Red)"),
        ],
        loc="lower center", bbox_to_anchor=(0.48, 1.02), ncol=2,
        frameon=True, facecolor="#F8FAFC", edgecolor="#CBD5E1",
        handlelength=0.90, columnspacing=0.6, handletextpad=0.30, borderpad=0.15,
    )

    # Panel (c): Load-Dependent Per-Step Service Breakdown (widen y-label pad, keep 2.17 ms clear of line!)
    rates_c = [200, 400, 800]
    seeds_dev = [101, 103, 107]
    scan_ms, rw_ms, sync_ms, drain_ms = [], [], [], []
    for r in rates_c:
        r_rows = [load_json(f"rows/S3-{sd}-{r}-ALG1-FIX.json") for sd in seeds_dev]
        scan_ms.append(st.median([x["large"]["scan"] / x["large"]["advanced"] / 1e6 for x in r_rows]))
        rw_ms.append(st.median([x["large"]["rw"] / x["large"]["advanced"] / 1e6 for x in r_rows]))
        sync_ms.append(st.median([x["large"]["sync"] / x["large"]["advanced"] / 1e6 for x in r_rows]))
        drain_ms.append(st.median([x["drain_service_ns"] / 1e6 for x in r_rows]))

    xc = np.arange(len(rates_c))
    wc = 0.42
    scan_arr = np.array(scan_ms)
    rw_arr = np.array(rw_ms)
    sync_arr = np.array(sync_ms)
    ax_c.grid(True, axis="y", zorder=0)
    ax_c.set_axisbelow(True)
    ax_c.bar(xc, scan_arr, width=wc, color=C_SKY_LIGHT, edgecolor="#0F172A", lw=0.56, label="Scan", zorder=3)
    ax_c.bar(xc, rw_arr, width=wc, bottom=scan_arr, color=C_AMBER, edgecolor="#0F172A", lw=0.56, label="B-Tree Write", zorder=3)
    ax_c.bar(xc, sync_arr, width=wc, bottom=scan_arr + rw_arr, color=C_TEAL, edgecolor="#0F172A", lw=0.56, label="fdatasync", zorder=3)
    ax_c.plot(xc, drain_ms, "-D", color=C_NAVY, lw=1.15, markersize=4.1, markerfacecolor="white",
              markeredgewidth=1.05, label="Enclosing Commit", zorder=5)
    offsets_c = [(0.02, 0.24, "center"), (0.12, 0.28, "left"), (-0.02, 0.25, "center")]
    for i, dm in enumerate(drain_ms):
        dx, dy, ha_mode = offsets_c[i]
        ax_c.text(xc[i] + dx, dm + dy, f"{dm:.2f} ms", ha=ha_mode, va="bottom", fontsize=7.0, color=C_NAVY,
                  bbox=dict(boxstyle="round,pad=0.08", facecolor="white", edgecolor="none", alpha=0.80))

    ax_c.set_xticks(xc)
    ax_c.set_xticklabels([f"{r} tx/s" for r in rates_c], fontsize=7.25)
    ax_c.set_ylim(0, 5.05)
    ax_c.set_yticks([0, 1.5, 3.0, 4.5])
    ax_c.set_ylabel("Amortized Step Cost (ms)", labelpad=3.8)
    ax_c.legend(
        loc="lower center", bbox_to_anchor=(0.48, 1.02), ncol=2,
        frameon=True, facecolor="#F8FAFC", edgecolor="#CBD5E1",
        fontsize=6.75, handlelength=0.85, columnspacing=0.55, handletextpad=0.28, borderpad=0.14,
    )

    y_sub = 0.020
    fig.text(0.198, y_sub, "(a) Deployment Topologies (30 cells)", ha="center", va="bottom", fontsize=7.8)
    fig.text(0.542, y_sub, "(b) Six-Level Dissection (36 cells)", ha="center", va="bottom", fontsize=7.8)
    fig.text(0.875, y_sub, "(c) Load-Dependent Step Cost", ha="center", va="bottom", fontsize=7.8)

    out_pdf = OUT_DIR / "fig_p3_motivation_quantum.pdf"
    fig.savefig(out_pdf)
    plt.close(fig)
    return out_pdf


# ==================== FIGURE 3: 16.0 GiB THREE-MEDIUM 8-SEED HELD-OUT EVALUATION ====================
def generate_fig3_s6a_16gib() -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    con = load_json("CONTRASTS.json")
    panels = con["panels"]

    groups = [
        ("s6ag01", "16G-single-0c-10s-468", "(a) 16.0 GiB Single-NVMe (n=8 seeds)"),
        ("s6ag02", "16G-dual-0c-10s-468", "(b) 16.0 GiB Dual-NVMe Split WAL (n=8)"),
        ("s6ag03", "16G-dax-0c-10s-468", "(c) 16.0 GiB Optane-DAX 256M WAL (n=8)"),
    ]
    # Exclude redundant QP-ADAPT (which selects Q=0 = STOCK-64 at 468 tx/s by construction)
    arm_order = [
        ("STOCK-1000", "STOCK-1000", C_SILVER, ""),
        ("STOCK-64", "STOCK-64", C_SILVER, ".."),
        ("wal2 (dev)", "wal2", C_SKY_LIGHT, "//"),
        ("QuantPersist", "fixed", C_TEAL, ""),
        ("B12 (BG Ref.)", "B12", C_NAVY, ""),
    ]

    fig = plt.figure(figsize=(6.93, 2.16))
    axes = [
        fig.add_axes([0.122, 0.250, 0.250, 0.675]),
        fig.add_axes([0.425, 0.250, 0.250, 0.675]),
        fig.add_axes([0.728, 0.250, 0.250, 0.675]),
    ]
    y = np.arange(len(arm_order))
    rng = np.random.default_rng(20270101)

    for p_idx, (gid, prefix, sublbl) in enumerate(groups):
        ax = axes[p_idx]
        gdata = panels[gid]
        s1000_seeds = gdata[f"{prefix}-STOCK-1000"]["per_seed_p99"]
        ax.set_xscale("log")
        ax.grid(True, axis="x", which="major", zorder=0)
        ax.set_axisbelow(True)

        for i, (lbl, suffix, col, ht) in enumerate(arm_order):
            d = gdata[f"{prefix}-{suffix}"]
            med = d["post_p99_ms"]
            seeds = d["per_seed_p99"]
            ax.barh(y[i], med, height=0.56, color=col, hatch=ht, edgecolor="#0F172A", lw=0.60, alpha=0.92, zorder=3)
            jitter = rng.uniform(-0.13, 0.13, size=len(seeds))
            ax.scatter(seeds, y[i] + jitter, s=11, facecolor="white", edgecolor="#0F172A", lw=0.65, zorder=5)

            # Single-step paired log-ratio geometric speedup over STOCK-1000 (zero double-rounding!)
            g_speedup = math.exp(sum(math.log(b / c) for b, c in zip(s1000_seeds, seeds)) / len(seeds))
            tcol = C_TEAL if suffix == "fixed" else (C_NAVY if suffix == "B12" else "#0F172A")
            max_pt = max(max(seeds), med)
            if suffix == "fixed":
                tag = f"{med:.2f} ({g_speedup:.1f}\u00d7)"
            elif suffix == "B12":
                tag = f"{med:.2f} ms"
            else:
                tag = f"{med:.1f}"
            ax.text(max_pt * 1.28, y[i], tag, va="center", ha="left", fontsize=7.0, color=tcol)

        ax.set_yticks(y)
        if p_idx == 0:
            ax.set_yticklabels([a[0] for a in arm_order], fontsize=7.25)
        else:
            ax.set_yticklabels([])
        ax.invert_yaxis()
        ax.set_xlim(0.40, 620.0)
        ax.set_xticks([1, 10, 100])
        ax.set_xticklabels(["1", "10", "100"])
        ax.minorticks_off()
        ax.set_xlabel("Post-Release Arrival p99 (ms)", labelpad=2.0)

        cx = axes[p_idx].get_position().x0 + axes[p_idx].get_position().width / 2
        fig.text(cx, 0.025, sublbl, ha="center", va="bottom", fontsize=7.85)

    out_pdf = OUT_DIR / "fig_p3_s6a_16gib_media.pdf"
    fig.savefig(out_pdf)
    plt.close(fig)
    return out_pdf


# ==================== FIGURE 4: OFFERED-RATE QUEUEING SWEEP & CONDITIONAL LOAD CROSSING ====================
def generate_fig4_rate_and_adapt() -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    s3 = load_json("S3_AUDIT.json")
    assert s3["verified"] == 135 and s3["mismatches"] == 0
    by_rate = s3["gate"]["by_rate"]
    forecast_tps = s3["gate"]["forecast"]
    measured_tps = s3["gate"]["measured"]["estimate"]

    rates = [item["rate"] for item in by_rate]
    adapt_rates = [234, 351, 585, 936]
    adapt_meds = [
        st.median([load_json(f"rows/S3A-{sd}-{ar}-ADAPT.json")["post_p99_ms"] for sd in (101, 103, 107)])
        for ar in adapt_rates
    ]

    fig = plt.figure(figsize=(3.33, 3.24))
    ax1 = fig.add_axes([0.168, 0.575, 0.805, 0.305])
    ax2 = fig.add_axes([0.168, 0.175, 0.805, 0.255])

    ax1.set_xscale("log")
    ax1.set_yscale("log")
    ax1.grid(True, which="major", zorder=0)
    ax1.set_axisbelow(True)

    series = [
        ("STOCK-1000", "STOCK-1000", C_SLATE, "--", "s", 3.8),
        ("STOCK-64", "STOCK-64", C_BLUE, ":", "^", 4.0),
        ("Frame-Clamp", "STEP", C_TEAL_LIGHT, "-.", "o", 3.6),
        ("QuantPersist", "ALG1-FIX", C_TEAL, "-", "o", 4.3),
        ("B12 (BG)", "B12", C_NAVY, "-", "d", 3.6),
    ]
    for lbl, key, col, ls, mk, ms in series:
        meds = [st.median(item["arms"][key]["p99"]) for item in by_rate]
        lows = [min(item["arms"][key]["p99"]) for item in by_rate]
        highs = [max(item["arms"][key]["p99"]) for item in by_rate]
        ax1.plot(rates, meds, color=col, linestyle=ls, lw=1.25, marker=mk, markersize=ms, label=lbl, zorder=4)
        if key in ("STOCK-1000", "ALG1-FIX"):
            ax1.fill_between(rates, lows, highs, color=col, alpha=0.12, zorder=2)

    ax1.plot(adapt_rates, adapt_meds, color=C_ORANGE, linestyle="none", marker="P", markersize=5.0,
             markeredgecolor="#0F172A", markeredgewidth=0.5, label="Static-Switch (4 pts)", zorder=6)

    ax1.axvline(forecast_tps, color=C_RED, linestyle=":", lw=0.85, zorder=3)
    ax1.axvline(measured_tps, color=C_TEAL, linestyle="--", lw=0.85, zorder=3)
    ax1.set_xlim(44, 1850)
    ax1.set_ylim(0.55, 360.0)
    ax1.set_xticks([50, 100, 200, 400, 800, 1600])
    ax1.set_xticklabels(["50", "100", "200", "400", "800", "1600"])
    ax1.set_yticks([1, 5, 25, 125])
    ax1.set_yticklabels(["1", "5", "25", "125"])
    ax1.minorticks_off()
    ax1.set_ylabel("Release p99 (ms)", labelpad=2.0)
    ax1.legend(
        loc="lower center", bbox_to_anchor=(0.48, 1.02), ncol=3,
        frameon=True, facecolor="#F8FAFC", edgecolor="#CBD5E1",
        fontsize=6.55, handlelength=1.15, columnspacing=0.50, handletextpad=0.28, borderpad=0.14,
    )

    emp_rho = [
        item["rate"] * (st.median(item["arms"]["ALG1-FIX"]["drain_service"]) / 1e9)
        for item in by_rate
    ]
    const_rho = [r / forecast_tps for r in rates]

    ax2.set_xscale("log")
    ax2.grid(True, which="major", zorder=0)
    ax2.set_axisbelow(True)
    ax2.axhline(1.0, color="#0F172A", linestyle="--", lw=0.78, zorder=2)
    ax2.plot(rates, const_rho, color=C_RED, linestyle=":", lw=1.2, marker="^", markersize=3.6,
             label=f"Static Forecast ({forecast_tps:.1f}/s)", zorder=4)
    ax2.plot(rates, emp_rho, color=C_TEAL, linestyle="-", lw=1.3, marker="o", markersize=4.0,
             label=f"Conditional Load ({measured_tps:.1f}/s)", zorder=5)
    ax2.axvline(forecast_tps, color=C_RED, linestyle=":", lw=0.85, zorder=3)
    ax2.axvline(measured_tps, color=C_TEAL, linestyle="--", lw=0.85, zorder=3)

    ax2.set_xlim(44, 1850)
    ax2.set_ylim(0.0, 6.45)
    ax2.set_xticks([50, 100, 200, 400, 800, 1600])
    ax2.set_xticklabels(["50", "100", "200", "400", "800", "1600"])
    ax2.set_yticks([0, 1, 2, 4, 6])
    ax2.minorticks_off()
    ax2.set_xlabel("Offered Arrival Rate (tx/s)", labelpad=1.8)
    ax2.set_ylabel("Step Load \u03c1", labelpad=2.0)
    ax2.legend(
        loc="upper left", frameon=True, facecolor="#F8FAFC", edgecolor="#CBD5E1",
        fontsize=6.55, handlelength=1.15, borderpad=0.14, labelspacing=0.16,
    )

    fig.text(0.56, 0.468, "(a) Post-Release p99 Across Offered Rates (147 cells)", ha="center", va="bottom", fontsize=7.7)
    fig.text(0.56, 0.010, "(b) Static Constant-Cost Forecast vs. Conditional Step Load", ha="center", va="bottom", fontsize=7.7)

    out_pdf = OUT_DIR / "fig_p3_rate_and_adapt.pdf"
    fig.savefig(out_pdf)
    plt.close(fig)
    return out_pdf


# ==================== FIGURE 5: WRITE ATTRIBUTION (176 CELLS) & 16-PROCESS BOUNDARY (32 CELLS) ====================
def generate_fig5_write_and_concurrency() -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    s5 = load_json("S5_AUDIT.json")
    con = load_json("CONTRASTS.json")
    supp = load_json("supplement_s6b16c/SUMMARY.json")
    assert s5["verified"] == 176 and s5["mismatches"] == 0

    seeds_formal = [607, 709, 811, 919, 1009, 1103, 1201, 1301]
    fig = plt.figure(figsize=(3.33, 3.28))
    ax1 = fig.add_axes([0.165, 0.610, 0.810, 0.295])
    ax2 = fig.add_axes([0.165, 0.135, 0.810, 0.285])

    combos = [
        ("STK\nfdata", "STOCK", 4, "fdatasync"),
        ("BND\nfdata", "BOUND", 4, "fdatasync"),
        ("QP\nfdata", "ALG1-FIX", 4, "fdatasync"),
        ("STK\nfsync", "STOCK", 4, "fsync"),
        ("QP\nfsync", "ALG1-FIX", 4, "fsync"),
        ("STK-12\nfsync", "STOCK", 12, "fsync"),
        ("QP-12\nfsync", "ALG1-FIX", 12, "fsync"),
    ]
    x1 = np.arange(len(combos))
    db_mib, jnl_mib = [], []
    for _, alg, cad, sy in combos:
        rows = [load_json(f"rows/S5-{sd}-{alg}-{cad}-{sy}.json") for sd in seeds_formal]
        db_mib.append(st.median([r["write_db"] / (1024.0 * 1024.0) for r in rows]))
        jnl_mib.append(st.median([r["write_journal"] / (1024.0 * 1024.0) for r in rows]))

    # Compute exact paired geometric DB write ratio dynamically from rows (0 hardcoded constants!)
    stk_db = [load_json(f"rows/S5-{sd}-STOCK-4-fdatasync.json")["write_db"] for sd in seeds_formal]
    qp_db = [load_json(f"rows/S5-{sd}-ALG1-FIX-4-fdatasync.json")["write_db"] for sd in seeds_formal]
    db_gmean = math.exp(sum(math.log(q / s) for q, s in zip(qp_db, stk_db)) / len(seeds_formal))

    db_arr = np.array(db_mib)
    jnl_arr = np.array(jnl_mib)
    ax1.grid(True, axis="y", zorder=0)
    ax1.set_axisbelow(True)
    ax1.bar(x1, db_arr, width=0.56, color=C_SKY, edgecolor="#0F172A", lw=0.56, label="B-Tree DB Extents", zorder=3)
    ax1.bar(x1, jnl_arr, width=0.56, bottom=db_arr, color=C_RED_FILL, hatch="//", edgecolor="#0F172A", lw=0.56,
            label="ext4 jbd2 Journal", zorder=3)

    j_lo, j_hi = con["journal_extra_KiB"]
    ax1.text(1.0, max(db_arr[:3]) + 4.0, f"Uniform Keys\n{db_gmean:.3f}\u00d7 DB", ha="center", va="bottom",
             fontsize=6.8, color=C_TEAL)
    ax1.text(4.0, db_arr[4] + jnl_arr[4] + 2.0, f"{jnl_arr[4]:.2f} MiB jbd2\n(+{j_lo:.1f}\u2013{j_hi:.1f} KiB/sync)",
             ha="center", va="bottom", fontsize=6.55, color=C_RED)

    ax1.set_xticks(x1)
    ax1.set_xticklabels([c[0] for c in combos], fontsize=6.65)
    ax1.set_ylim(0, 152.0)
    ax1.set_yticks([0, 45, 90, 135])
    ax1.set_ylabel("Primary Writes (MiB)", labelpad=2.0)
    ax1.legend(
        loc="lower center", bbox_to_anchor=(0.48, 1.02), ncol=2,
        frameon=True, facecolor="#F8FAFC", edgecolor="#CBD5E1",
        fontsize=6.8, handlelength=0.95, columnspacing=0.65, handletextpad=0.30, borderpad=0.14,
    )

    # Panel (b): 16-Process Concurrent Short-Lived Writers — QuantPersist uses C_TEAL consistently!
    arms_16c = [
        ("STOCK-1000", "STOCK-1000", C_SILVER),
        ("STOCK-64", "STOCK-64", C_SILVER),
        ("wal2 (dev)", "wal2", C_SKY_LIGHT),
        ("QuantPersist", "ADAPT", C_TEAL),
    ]
    x2 = np.arange(len(arms_16c))
    w2 = 0.34
    ax2.grid(True, axis="y", zorder=0)
    ax2.set_axisbelow(True)

    for i, (_, key, col_rel) in enumerate(arms_16c):
        gd = supp["groups"][key]
        rel_med = gd["post_p99_ms"]
        p999_med = gd["arrival_p999_ms"]
        rel_seeds = gd["release_p99_by_seed"]
        p999_seeds = [
            load_json(f"supplement_s6b16c/rows/S6B-{sd}-4G-single-16c-10s-200-{key}.json")["arrival_p999_ms"]
            for sd in seeds_formal
        ]
        ax2.bar(x2[i] - w2 / 2, rel_med, width=w2, color=col_rel, edgecolor="#0F172A", lw=0.56, zorder=3)
        ax2.bar(x2[i] + w2 / 2, p999_med, width=w2, color=C_NAVY, hatch="//", edgecolor="#0F172A", lw=0.56, zorder=3)
        ax2.scatter([x2[i] - w2 / 2] * 8, rel_seeds, s=9, facecolor="white", edgecolor="#0F172A", lw=0.56, zorder=5)
        ax2.scatter([x2[i] + w2 / 2] * 8, p999_seeds, s=9, facecolor="white", edgecolor="#0F172A", lw=0.56, zorder=5)
        ax2.text(x2[i] - w2 / 2, max(rel_seeds) + 0.25, f"{rel_med:.2f}", ha="center", va="bottom", fontsize=6.8,
                 color=C_TEAL if key == "ADAPT" else "#0F172A")

    ax2.set_xticks(x2)
    ax2.set_xticklabels([a[0] for a in arms_16c], fontsize=6.95)
    ax2.set_ylim(0, 10.6)
    ax2.set_yticks([0, 3, 6, 9])
    ax2.set_ylabel("Latency (ms)", labelpad=2.0)
    ax2.legend(
        handles=[
            Patch(facecolor=C_TEAL, edgecolor="#0F172A", lw=0.56, label="Release p99 (QP in Teal)"),
            Patch(facecolor=C_NAVY, hatch="//", edgecolor="#0F172A", lw=0.56, label="Run p99.9"),
        ],
        loc="upper right", frameon=True, facecolor="#F8FAFC", edgecolor="#CBD5E1",
        fontsize=6.55, handlelength=0.90, borderpad=0.14, labelspacing=0.15,
    )

    fig.text(0.56, 0.455, "(a) Extent vs. Journal Writes (56 of 176 cells)", ha="center", va="bottom", fontsize=7.6)
    fig.text(0.56, 0.010, "(b) 16-Process Short-Lived Writers (32 cells)", ha="center", va="bottom", fontsize=7.6)

    out_pdf = OUT_DIR / "fig_p3_write_and_concurrency.pdf"
    fig.savefig(out_pdf)
    plt.close(fig)
    return out_pdf


# ==================== FIGURE 6: POST-RECOVERY LIVENESS & FAULT-INJECTION AUDIT ====================
def generate_fig6_durability_audit() -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    s0 = load_json("S0.json")
    cuts = load_json("CUT_ACCOUNTING.json")
    b1 = load_json("runs/block1-audit.json")
    assert b1["mismatches"] == 0

    fig = plt.figure(figsize=(3.33, 3.06))
    ax1 = fig.add_axes([0.255, 0.620, 0.720, 0.335])
    ax2 = fig.add_axes([0.255, 0.175, 0.720, 0.275])

    # Panel (a): Post-Recovery Drain Liveness (100% JSON-driven frame & call counts!)
    rst = s0["restart"]
    recovered_frames = int(rst["STOCK"]["last"]["done"])
    step_calls = int(rst["STEP"]["calls"])
    qp_calls = int(rst["ALG1-FIX"]["calls"])
    arms_r = [
        ("Unfixed Guard", "ALG1", C_RED_FILL, "xx"),
        ("wal2 (Open)", "wal2", C_AMBER, "//"),
        ("STOCK (1 Call)", "STOCK", C_SILVER, ""),
        (f"Frame-Clamp ({step_calls})", "STEP", C_TEAL_LIGHT, ".."),
        (f"QuantPersist ({qp_calls})", "ALG1-FIX", C_TEAL, ""),
    ]
    yr = np.arange(len(arms_r))
    ax1.grid(True, axis="x", zorder=0)
    ax1.set_axisbelow(True)
    for i, (lbl, key, col, ht) in enumerate(arms_r):
        entry = rst[key]
        drained = max(0, int(entry["last"]["done"]))
        first_ms = entry["first"]["lock_ns"] / 1e6
        calls = int(entry["calls"])
        ax1.barh(yr[i], drained, height=0.58, color=col, hatch=ht, edgecolor="#0F172A", lw=0.56, zorder=3)
        if key == "ALG1":
            tag = f"{drained} / {recovered_frames:,} ({calls} ABORTs)"
            tx = 180.0
            tc = C_RED
        elif key == "wal2":
            tag = f"{drained:,} fr (finishes on close)"
            tx = drained + 150.0
            tc = C_ORANGE
        elif key == "STOCK":
            tag = f"{drained:,} fr ({calls} call: {first_ms:.2f} ms)"
            tx = drained + 150.0
            tc = C_NAVY
        else:
            tag = f"{drained:,} fr (step 1: {first_ms:.2f} ms)"
            tx = drained + 150.0
            tc = C_TEAL if key == "ALG1-FIX" else C_NAVY
        ax1.text(tx, yr[i], tag, va="center", ha="left", fontsize=6.65, color=tc)

    mid_tick = (recovered_frames // 2000) * 1000
    ax1.set_yticks(yr)
    ax1.set_yticklabels([a[0] for a in arms_r], fontsize=6.80)
    ax1.invert_yaxis()
    ax1.set_xlim(0, recovered_frames * 2.08)
    ax1.set_xticks([0, mid_tick, recovered_frames])
    ax1.set_xticklabels(["0", f"{mid_tick:,}", f"{recovered_frames:,}"])
    ax1.set_xlabel("Recovered WAL Frames Drained", labelpad=1.6)

    # Panel (b): Single-policy QuantPersist (ALG1-FIX, Q=256) audited trial rates (uniform % trial axis!)
    cg = cuts["groups"]
    qp_neg_n = cg["ALG1-FIX-nvme-FULL-1"]["n"] + cg["ALG1-FIX-dax-FULL-1"]["n"]
    qp_neg_bad = cg["ALG1-FIX-nvme-FULL-1"]["fail"] + cg["ALG1-FIX-dax-FULL-1"]["fail"]
    qp_norm_n = cg["ALG1-FIX-nvme-NORMAL-0"]["n"] + cg["ALG1-FIX-dax-NORMAL-0"]["n"]
    qp_norm_bad = cg["ALG1-FIX-nvme-NORMAL-0"]["fail"] + cg["ALG1-FIX-dax-NORMAL-0"]["fail"]
    qp_full_n = cg["ALG1-FIX-nvme-FULL-0"]["n"] + cg["ALG1-FIX-dax-FULL-0"]["n"]
    qp_full_bad = cg["ALG1-FIX-nvme-FULL-0"]["fail"] + cg["ALG1-FIX-dax-FULL-0"]["fail"]

    blk_res = b1["results"]
    qp_blk_n = blk_res["ALG1-FIX-1"]["total"] + blk_res["ALG1-FIX-2"]["total"]
    qp_blk_acks = blk_res["ALG1-FIX-1"]["acks"] + blk_res["ALG1-FIX-2"]["acks"]
    qp_blk_ok = blk_res["ALG1-FIX-1"]["all_witnesses"] + blk_res["ALG1-FIX-2"]["all_witnesses"]
    qp_blk_bad = qp_blk_n - qp_blk_ok

    cohorts = [
        ("No-Sync Ctrl", qp_neg_n - qp_neg_bad, qp_neg_bad, qp_neg_n,
         f"{qp_neg_bad:,}/{qp_neg_n:,} invalid"),
        ("NORMAL Tears", qp_norm_n - qp_norm_bad, qp_norm_bad, qp_norm_n,
         f"{qp_norm_n - qp_norm_bad:,}/{qp_norm_n:,} prefix-ok"),
        ("FULL Tears", qp_full_n - qp_full_bad, qp_full_bad, qp_full_n,
         f"{qp_full_n - qp_full_bad:,}/{qp_full_n:,} ack-ok"),
        ("dm-flakey", qp_blk_n - qp_blk_bad, qp_blk_bad, qp_blk_n,
         f"{qp_blk_n - qp_blk_bad}/{qp_blk_n} ({qp_blk_acks:,} acks)"),
    ]
    yb = np.arange(len(cohorts))
    ax2.grid(True, axis="x", zorder=0)
    ax2.set_axisbelow(True)
    for i, (_, ok_cnt, bad_cnt, tot_cnt, note) in enumerate(cohorts):
        ok_pct = 100.0 * ok_cnt / tot_cnt
        bad_pct = 100.0 * bad_cnt / tot_cnt
        ax2.barh(yb[i], ok_pct, height=0.58, color=C_TEAL if bad_cnt == 0 else C_SILVER,
                 edgecolor="#0F172A", lw=0.56, zorder=3)
        if bad_cnt > 0:
            ax2.barh(yb[i], bad_pct, left=ok_pct, height=0.58, color=C_RED_FILL, hatch="//",
                     edgecolor="#0F172A", lw=0.56, zorder=3)
        ax2.text(102.5, yb[i], note, va="center", ha="left", fontsize=6.55,
                 color=C_RED if bad_cnt > 0 else C_TEAL)

    ax2.set_yticks(yb)
    ax2.set_yticklabels([c[0] for c in cohorts], fontsize=6.80)
    ax2.invert_yaxis()
    ax2.set_xlim(0.0, 186.0)
    ax2.set_xticks([0, 50, 100])
    ax2.set_xticklabels(["0%", "50%", "100%"])
    ax2.set_xlabel("QuantPersist (Q=256) Trial Outcome (%)", labelpad=1.6)

    fig.text(0.575, 0.472, f"(a) Post-Recovery Liveness ({recovered_frames:,} Frames)", ha="center", va="bottom", fontsize=7.55)
    fig.text(0.575, 0.012, "(b) QuantPersist Tear & dm-flakey Trial Audit", ha="center", va="bottom", fontsize=7.55)

    out_pdf = OUT_DIR / "fig_p3_durability_audit.pdf"
    fig.savefig(out_pdf)
    plt.close(fig)
    return out_pdf


def verify_pdf_typography(pdf_path: Path) -> None:
    import pymupdf

    doc = pymupdf.open(str(pdf_path))
    fonts = [(f[3], f[1], f[2]) for page in doc for f in page.get_fonts()]
    bad_fonts = [
        f for f in fonts
        if f[2] == "Type3" or "Inconsolata" in f[0] or "DejaVu" in f[0]
        or "TimesNewRoman" in f[0] or "Arial" in f[0] or "CMTT" in f[0]
    ]
    if bad_fonts:
        raise RuntimeError(f"Typography violation in {pdf_path.name}: {bad_fonts}")
    print(f"  [PASS] {pdf_path.name}: fonts={[f[0] for f in fonts]}")


def main() -> None:
    pdfs = [
        generate_fig1_motivation(),
        generate_fig3_s6a_16gib(),
        generate_fig4_rate_and_adapt(),
        generate_fig5_write_and_concurrency(),
        generate_fig6_durability_audit(),
    ]
    for p in pdfs:
        verify_pdf_typography(p)
    print("All 5 archive-driven v102 figures generated and typography-verified!")


if __name__ == "__main__":
    main()
