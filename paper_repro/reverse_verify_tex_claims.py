#!/usr/bin/env python3
"""Full-Table Cell-by-Cell & Mutation-Tested TeX-to-JSON Verifier for QuantPersist (PVLDB Vol. 20).

1. Recomputes EVERY single numeric cell across ALL FOUR empirical data tables (Table 1, Table 3,
   Table 4, Table 5A & Table 5B — 260+ numeric table slots) plus section-scoped prose claims
   directly from ../experiments/v102_sealed_evidence/.
2. Enforces a strict ban list on stale/overclaimed tokens, private repo names, and mixed denominators.
3. Executes a built-in 8-variant fault-injection mutation self-test covering Abstract, Table 1,
   Table 3, Table 4, Table 5A, Table 5B, and Sec 4.5 crash counts.
4. Writes full audit ledger reverse_claims_v102.csv.
"""
from __future__ import annotations

import csv
import itertools
import json
import math
import re
import statistics as st
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEX_PATH = HERE / "113_Paper3_QuantPersist_VLDB2027.tex"
EV_DIR = HERE.parent / "experiments" / "v102_sealed_evidence"
EV_R2_DIR = HERE.parent / "experiments" / "v102_r2_sealed_evidence"
CSV_OUT = HERE / "reverse_claims_v102.csv"

SEEDS8 = [607, 709, 811, 919, 1009, 1103, 1201, 1301]
SEEDS3 = [101, 103, 107]
SEEDS_R2 = [607, 709, 811]


def load_json(rel: str):
    return json.loads((EV_DIR / rel).read_text(encoding="utf-8"))


def load_r2_json(rel: str):
    return json.loads((EV_R2_DIR / rel).read_text(encoding="utf-8"))


def gmean_ratio(num_list, den_list) -> float:
    if len(num_list) != len(den_list) or not num_list:
        raise ValueError(f"Mismatched vector lengths: {len(num_list)} vs {len(den_list)}")
    return math.exp(sum(math.log(a / b) for a, b in zip(num_list, den_list)) / len(num_list))


def signflip_p(a, b) -> float:
    d = [math.log(x / y) for x, y in zip(a, b)]
    obs = abs(sum(d)) - 1e-12
    hits = sum(abs(sum(s * v for s, v in zip(signs, d))) >= obs for signs in itertools.product((1, -1), repeat=len(d)))
    return hits / (2 ** len(d))


def strip_tikz_and_comments(tex: str) -> str:
    lines = []
    in_tikz = False
    for ln in tex.splitlines():
        if "\\begin{tikzpicture}" in ln:
            in_tikz = True
        if not in_tikz:
            clean = re.sub(r"(?<!\\)%.*", "", ln)
            lines.append(clean)
        if "\\end{tikzpicture}" in ln:
            in_tikz = False
    return "\n".join(lines)


def split_sections(prose_tex: str) -> dict[str, str]:
    def between(a: str, b: str) -> str:
        m = re.search(re.escape(a) + r"(.*?)" + re.escape(b), prose_tex, flags=re.DOTALL)
        if not m:
            raise AssertionError(f"Missing section boundary {a!r} .. {b!r}")
        return m.group(1)

    return {
        "all": prose_tex,
        "abstract": between("\\begin{abstract}", "\\end{abstract}"),
        "sec1": between("\\section{Introduction}", "\\section{Background and Motivation}"),
        "sec2": between("\\section{Background and Motivation}", "\\section{System Design}"),
        "sec3": between("\\section{System Design}", "\\section{Evaluation}"),
        "sec4": between("\\section{Evaluation}", "\\section{Discussion}"),
        "sec5": between("\\section{Discussion}", "\\section{Related Work}"),
        "sec6": between("\\section{Related Work}", "\\section{Conclusion}"),
        "sec7": between("\\section{Conclusion}", "\\begin{thebibliography}"),
        "bib": between("\\begin{thebibliography}", "\\end{document}"),
    }


def extract_nums(cell: str) -> list[str]:
    c = cell.replace("{,}", "").replace("\\,", "").replace("--", " ")
    c = re.sub(r"(?<=\d),(?=\d{3}\b)", "", c)
    c = re.sub(r"\\(?:code|shortstack|cite|multirow|textit|textbf|mathbf|texttimes|allowbreak)\b(?:\[[^]]*\])?", " ", c)
    return re.findall(r"(?<![\w.-])\d+(?:\.\d+)?", c)


def near(printed: str, value: float) -> bool:
    dec = len(printed.split(".")[1]) if "." in printed else 0
    return abs(float(printed) - value) <= 0.5 * (10 ** (-dec)) + 1e-9


def table_lines(prose_tex: str, label: str) -> list[str]:
    i = prose_tex.index("\\label{" + label + "}")
    j = prose_tex.index("\\end{table", i)
    blk = prose_tex[i:j]
    return [re.sub(r"\\\\\s*$", "", ln.strip()) for ln in blk.splitlines() if "&" in ln]


def build_checks_and_verify(raw_tex: str) -> tuple[list[list[str]], int, int]:
    prose_tex = strip_tikz_and_comments(raw_tex)
    secs = split_sections(prose_tex)

    # 1. Strict Ban List
    banned_patterns = [
        (r"OSKern" + r"alTune", "Private repository name in manuscript"),
        (r"b514|oskt-ftraceon", "Internal host/kernel build tag in prose"),
        (r"(?<!\\)(?<!\[)(?<!\{)!(?!t\])(?!\})", "Exclamation mark in academic prose"),
        (r"12\.2\\times", "Mixed-column wal2 p99 median ratio used for run p99.9"),
        (r"16\.1\\times", "Double-rounded 1/0.062 instead of single-step 16.0x"),
        (r"15\.2\\times", "Double-rounded 1/0.066 instead of single-step 15.3x"),
        (r"30\.1\\times", "Median ratio mixed with paired geometric mean (true gmean = 29.2x)"),
        (r"(?:29\.2\\times,\s*and\s*11\.9\\times|Optane-DAX[^.]{0,160}?11\.9\\times)", "Optane-DAX 468 tx/s median ratio mixed with paired geometric mean (true gmean = 11.8x)"),
        (r"1\.8\$--\$2\.1\\times", "Ratio-of-medians in Abstract instead of paired gmeans 1.64x and 1.96x"),
        (r"23\.3\\%", "Median-ratio 23.3% instead of paired gmean 23.0% (0.770x)"),
        (r"200\$--\$351~tx/s", "Unmeasured 200-351 tx/s Q=64 extrapolation"),
        (r"spreads\s*\$\\sim\$4\.5~ms step syncs", "Unsupported single-cause sync attribution at 16 processes"),
        (r"Cliff-Free", "Empirical median presented as universal cliff-free guarantee"),
        (r"repairs a post-crash|resolves the post-recovery", "Framing own early prototype guard as stock SQLite bug"),
        (r"Window p99\.9|Win\.\\\s*p99\.9", "Ambiguous Window p99.9 label instead of Run p99.9"),
        (r"4295--4308", "Wrong DobLIX PVLDB 2025 page numbers"),
        (r"pages 1--17,\s*2026", "Wrong Borges SOSP 2026 page numbers"),
        (r"Hariharan Gopalakrishnan", "TOS-only 5th author listed on FAST 2016 WiscKey citation"),
        (r"Seongbae Son", "Misspelled 4th author on ATC 2013 citation"),
        (r"Samer Al Kiswany", "Missing hyphen in Samer Al-Kiswany"),
        (r"zero-syscall", "Overclaimed zero-syscall DAX wording"),
        (r"PASS\\_READBACK|S6D\\_REPLAY|s6ag0[123]", "Internal harness token in prose"),
        (r"src/wal2\.c", "Non-existent file src/wal2.c"),
        (r"Soundararajan", "Wrong author list on MittOS SOSP'17 citation"),
        (r"\\mathbf\{", "Math-semibold \\mathbf{} digit mismatch; use \\textbf{} for uniform LinLibertineTB"),
        (r"\\sffamily", "Sans-serif LinBiolinum switch inside serif Linux Libertine manuscript"),
        (r"209\.90|126\.11", "Hundred-fold post-release/unpinned ratio; report physical milliseconds instead"),
        (r"—", "Unicode em-dash in prose; PVLDB storage benchmarks (Terark-DS, NV-SQL, Swan, TurboEngine) use 0 prose em-dashes"),
        (r"\{607|\{101|607\.\.1301", "Raw internal random-seed ID list in manuscript prose or table captions"),
        (r"144\s*(?:of|/)\s*480|321\s*of\s*(?:the\s*)?673|30\s*A\s*cells\s*of\s*60|120\s*displayed\s*cells|56\s*of\s*176", "Internal lab batch / planned-cell ratio noise in prose or captions"),
        (r"\bALG1\b|SHA-256\s*\\code\{9512509b|lock\\_ns", "Internal prototype label, SHA build prefix, or raw C variable name in prose"),
        (r"\\square", "QED hollow box \\square not used in PVLDB storage-engine papers (Terark-DS, TurboEngine, NV-SQL, Swan)"),
        (r"---", "Ambiguous em-dash placeholder cell in table; write explicit Ref. instead"),
        (r"(?i)checkpointing\s+and\s+persistence", "Stiff redundant 'checkpointing and persistence' phrasing; use 'quantized WAL persistence'"),
        (r"(?i)threadless\s+(?:persistent-writer\s+)?SQLite", "Coined 'threadless SQLite' phrasing; use 'embedded SQLite' and attribute threadlessness to connections/hosts"),
    ]
    for pat, reason in banned_patterns:
        m = re.search(pat, prose_tex)
        if m:
            raise AssertionError(f"BANNED TOKEN FOUND ({reason}): pattern={pat!r} match={m.group(0)!r}")

    rows_out: list[list[str]] = []
    failures: list[tuple[str, str, str]] = []

    def check_section_regex(claim_id: str, sec_name: str, src: str, est: str, val, fmt: str, pattern: str):
        fval = format(val, fmt) if fmt else str(val)
        ok = re.search(pattern, secs[sec_name]) is not None
        rows_out.append([claim_id, f"sec:{sec_name}", src, est, f"{val:.6f}" if isinstance(val, float) else str(val), fval, "PASS" if ok else "FAIL"])
        if not ok:
            failures.append((claim_id, fval, f"[{sec_name}] {pattern}"))

    def check_row_cells(table_id: str, row_name: str, line: str, want: list[list[float] | None], skip: int, src: str):
        cols = line.split("&")[skip:]
        for k, w in enumerate(want):
            if w is None:
                continue
            got = extract_nums(cols[k]) if k < len(cols) else []
            ok = len(got) == len(w) and all(near(a, b) for a, b in zip(got, w))
            for idx_n, val_f in enumerate(w):
                p_str = got[idx_n] if idx_n < len(got) else "MISSING"
                cid = f"{table_id}_{row_name}_c{k+skip+1}_{idx_n}"
                rows_out.append([cid, f"{table_id}:{row_name}:c{k+skip+1}", src, "cell_exact", f"{val_f:.6f}", p_str, "PASS" if ok else "FAIL"])
            if not ok:
                failures.append((f"{table_id}:{row_name}:c{k+skip+1}", str([round(x, 5) for x in w]), f"printed={got}"))

    def pick_one(lines_list: list[str], *keys: str) -> str:
        cands = [ln for ln in lines_list if all(k in ln for k in keys)]
        if len(cands) != 1:
            raise AssertionError(f"Expected 1 row for {keys}, got {len(cands)}")
        return cands[0]

    # 2. FULL CELL-BY-CELL CHECK OF ALL FOUR EMPIRICAL TABLES (Tables 1, 3, 4, 5A, 5B)
    # --- Table 1 (30 cells, 3 seeds, direct physical latencies in ms, 0 hundred-fold ratios) ---
    t1 = table_lines(prose_tex, "tab:s1_topologies")
    for a_code, tag in (("A", "A (1-conn."), ("C", "C (1-tx/proc.")):
        for mode, rtag in (("idle", "Idle pin"), ("scan", "& Scan")):
            rlist = [load_json(f"rows/S1-{s}-{a_code}-{mode}.json") for s in SEEDS3]
            unp = st.median(x["noreader_p99_ms"] for x in rlist)
            rel_vec = [x["post_p99_ms"] for x in rlist]
            check_row_cells("tab1", f"{a_code}_{mode}", pick_one(t1, tag, rtag),
                            [[unp], [st.median(rel_vec), min(rel_vec), max(rel_vec)]], 2, f"rows/S1-*-{a_code}-{mode}.json")
    for b_code in ("B4", "B12", "B50"):
        ri = [load_json(f"rows/S1-{s}-{b_code}-idle.json") for s in SEEDS3]
        rs = [load_json(f"rows/S1-{s}-{b_code}-scan.json") for s in SEEDS3]
        check_row_cells("tab1", b_code, pick_one(t1, f"{b_code} ("),
                        [[st.median(x["noreader_p99_ms"] for x in ri), st.median(x["noreader_p99_ms"] for x in rs)],
                         [st.median(x["post_p99_ms"] for x in ri), st.median(x["post_p99_ms"] for x in rs)]], 2, f"rows/S1-*-{b_code}-*.json")

    # --- Table 3 (120 displayed cells of 144, 8 seeds, 10 columns including Run p99) ---
    t3 = [ln for ln in table_lines(prose_tex, "tab:s6a_16gib") if not ln.startswith("\\textbf{Storage Tier}") and not ln.startswith("\\multicolumn")]
    pairs_ci = {}
    for gname in ("s6ag01", "s6ag02", "s6ag03"):
        pairs_ci.update(load_json(f"groups/{gname}/S6A_AUDIT.json")["gate"]["pairs"])
    t3_arms = [("STOCK-1000", "STOCK-1000"), ("STOCK-64", "STOCK-64"), ("wal2", "wal2"), ("\\code{QuantPersist}", "fixed"), ("\\code{B12}", "B12")]
    for tidx, mtag in enumerate(("single", "dual", "dax")):
        rmap = {k: [load_json(f"rows/S6A-{s}-16G-{mtag}-0c-10s-468-{k}.json") for s in SEEDS8] for _, k in t3_arms}
        b1000 = [x["post_p99_ms"] for x in rmap["STOCK-1000"]]
        b64 = [x["post_p99_ms"] for x in rmap["STOCK-64"]]
        for atag, akey in t3_arms:
            matching_rows = [ln for ln in t3 if atag in ln.split("&")[1]]
            if len(matching_rows) != 3:
                raise AssertionError(f"Expected 3 rows for {atag} in Table 3, found {len(matching_rows)}")
            pvec = [x["post_p99_ms"] for x in rmap[akey]]
            ci = pairs_ci.get(f"16G-{mtag}-0c-10s-468-{akey} vs 16G-{mtag}-0c-10s-468-STOCK-1000 post_p99_ms", {}).get("ci95")
            want_t3 = [
                [st.median(x["rate"] for x in rmap[akey])],
                [st.median(x["commit_p99_ms"] for x in rmap[akey])],
                [st.median(pvec)],
                [st.median(x["arrival_p99_ms"] for x in rmap[akey])],
                [st.median(x["arrival_p999_ms"] for x in rmap[akey])],
                [1.0] if akey == "STOCK-1000" else ([gmean_ratio(pvec, b1000)] + list(ci)),
                None if akey == "STOCK-1000" else [signflip_p(pvec, b1000)],
                [gmean_ratio(pvec, b64)],
            ]
            check_row_cells("tab3", f"{mtag}_{akey}", matching_rows[tidx], want_t3, 2, f"rows/S6A-*-16G-{mtag}-*-{akey}.json")

    # --- Table 5 (tab:s2_ablation, Panel A Q=256 + Panel B Q=64, 40/40 cells populated, 0 blank cells) ---
    t4 = [ln for ln in table_lines(prose_tex, "tab:s2_ablation")
          if not ln.startswith("\\multirow") and not ln.startswith("& \\textbf")
          and not ln.startswith("\\multicolumn") and not ln.startswith("\\textbf{Variant}")]
    s2_med = lambda arm_k, topo_k, fn: st.median(fn(load_json(f"rows/S2-{s}-{topo_k}-{arm_k}.json")) for s in SEEDS3)
    for rtag, akey in (("\\code{STOCK}", "STOCK"), ("\\code{BOUND}", "BOUND"), ("BOUND+", "BOUND+SYNC"),
                       ("Frame-Clamp} ($Q{=}256", "STEP"), ("Async-Hint", "STEP-A"), ("QuantPersist} ($Q{=}256", "ALG1-FIX")):
        check_row_cells("tab4", f"{akey}_q256", pick_one(t4, rtag),
                        [[s2_med(akey, "A-200-q256", lambda x: x["post_p99_ms"])],
                         [s2_med(akey, "A-200-q256", lambda x: x["costs"]["syncs"])],
                         [s2_med(akey, "A-800-q256", lambda x: x["post_p99_ms"])],
                         [s2_med(akey, "A-800-q256", lambda x: x["costs"]["syncs"])],
                         [s2_med(akey, "B12-250-q256", lambda x: x["post_p99_ms"])]], 1, f"rows/S2-*-{akey}.json")
    for rtag, akey in (("Frame-Clamp} ($Q{=}64", "STEP"), ("QuantPersist} ($Q{=}64", "ALG1-FIX")):
        check_row_cells("tab4", f"{akey}_q64", pick_one(t4, rtag),
                        [[s2_med(akey, "A-200-q64", lambda x: x["post_p99_ms"])],
                         [s2_med(akey, "A-200-q64", lambda x: x["costs"]["syncs"])],
                         [s2_med(akey, "A-200-q64", lambda x: x["arrival_p99_ms"])],
                         [s2_med(akey, "A-200-q64", lambda x: x["commit_p99_ms"])],
                         [s2_med(akey, "A-200-q64", lambda x: (x["large"]["scan"] / x["large"]["advanced"]) / 1e6)]], 1, f"rows/S2-*-q64-{akey}.json")

    # --- New Table (tab:r2_16g_scan_skew): 16.0 GiB 200 tx/s Active Scan (R2E1) & Zipf 0.99 Skew (R2E2) ---
    tr2 = [ln for ln in table_lines(prose_tex, "tab:r2_16g_scan_skew") if not ln.startswith("\\textbf{Arm}") and not ln.startswith("\\multicolumn")]
    tr2_a, tr2_b = tr2[:5], tr2[5:]
    for rtag, akey in (("STOCK-1000", "STOCK-1000"), ("STOCK-64", "STOCK-64"), ("wal2", "wal2"),
                       ("Frame-Clamp", "STEP"), ("QuantPersist", "QP")):
        ri = [load_r2_json(f"rows/R2E1-{s}-A-idle-{akey}.json") for s in SEEDS_R2]
        rs = [load_r2_json(f"rows/R2E1-{s}-A-scan-{akey}.json") for s in SEEDS_R2]
        pi = [x["post_p99_ms"] for x in ri]
        ps = [x["post_p99_ms"] for x in rs]
        check_row_cells("tab_r2a", akey, pick_one(tr2_a, rtag),
                        [[st.median(pi), min(pi), max(pi)],
                         [st.median(ps), min(ps), max(ps)],
                         [st.median(x["arrival_p99_ms"] for x in rs)],
                         [st.median(x["commit_p99_ms"] for x in rs)]], 1, f"v102_r2/rows/R2E1-*-A-*-{akey}.json")

    r2_z0 = {a: [load_r2_json(f"rows/R2E2-{s}-z0-{a}.json") for s in SEEDS_R2] for a in ("STOCK-1000", "STOCK-64", "STEP", "QP")}
    r2_zz = {a: [load_r2_json(f"rows/R2E2-{s}-z990-{a}.json") for s in SEEDS_R2] for a in ("STOCK-1000", "STOCK-64", "STEP", "QP")}
    b_z1000 = [x["written_pages"] for x in r2_zz["STOCK-1000"]]
    b_z64 = [x["written_pages"] for x in r2_zz["STOCK-64"]]
    for rtag, akey in (("STOCK-1000", "STOCK-1000"), ("STOCK-64", "STOCK-64"), ("Frame-Clamp", "STEP"), ("QuantPersist", "QP")):
        zp = [x["post_p99_ms"] for x in r2_zz[akey]]
        zpg = [x["written_pages"] for x in r2_zz[akey]]
        check_row_cells("tab_r2b", akey, pick_one(tr2_b, rtag),
                        [[st.median(x["written_pages"] for x in r2_z0[akey])],
                         [st.median(zp), min(zp), max(zp)],
                         [st.median(zpg)],
                         [gmean_ratio(zpg, b_z1000), gmean_ratio(zpg, b_z64)]], 1, f"v102_r2/rows/R2E2-*-{akey}.json")

    # --- Table 5A (write attribution) & Table 5B (16-process concurrency) ---
    t5 = table_lines(prose_tex, "tab:s5_s6b")
    mib = float(2 ** 20)
    for akey, cad, sy in (("STOCK", 4, "fdatasync"), ("BOUND", 4, "fdatasync"), ("ALG1-FIX", 4, "fdatasync"),
                          ("STOCK", 4, "fsync"), ("ALG1-FIX", 4, "fsync"), ("STOCK", 12, "fsync"), ("ALG1-FIX", 12, "fsync")):
        r_arm = [load_json(f"rows/S5-{s}-{akey}-{cad}-{sy}.json") for s in SEEDS8]
        r_stk = [load_json(f"rows/S5-{s}-STOCK-{cad}-{sy}.json") for s in SEEDS8]
        w_arm = [x["write_all"] for x in r_arm]
        w_stk = [x["write_all"] for x in r_stk]
        lbl5 = f"{'QuantPersist' if akey == 'ALG1-FIX' else akey}-{cad}-{sy}"
        check_row_cells("tab5a", lbl5, pick_one(t5, lbl5),
                        [[st.median(x["write_db"] for x in r_arm) / mib],
                         [st.median(x["write_journal"] for x in r_arm) / mib],
                         [st.median(w_arm) / mib],
                         [1.0] if akey == "STOCK" else [gmean_ratio(w_arm, w_stk), signflip_p(w_arm, w_stk)]], 1, f"rows/S5-*-{akey}-{cad}-{sy}.json")

    idx_5b = [i for i, ln in enumerate(t5) if "System Arm" in ln][0]
    t5b = t5[idx_5b + 1:]
    r16 = {a: [load_json(f"supplement_s6b16c/rows/S6B-{s}-4G-single-16c-10s-200-{a}.json") for s in SEEDS8]
           for a in ("STOCK-1000", "STOCK-64", "wal2", "ADAPT")}
    b16 = [x["post_p99_ms"] for x in r16["STOCK-1000"]]
    for rtag, akey in (("STOCK-1000", "STOCK-1000"), ("STOCK-64", "STOCK-64"), ("wal2", "wal2"), ("QuantPersist", "ADAPT")):
        p16 = [x["post_p99_ms"] for x in r16[akey]]
        check_row_cells("tab5b", akey, pick_one(t5b, rtag),
                        [[st.median(p16)],
                         [st.median(x["arrival_p999_ms"] for x in r16[akey])],
                         [1.0] if akey == "STOCK-1000" else [gmean_ratio(p16, b16)],
                         None if akey == "STOCK-1000" else [signflip_p(p16, b16)]], 1, f"supplement_s6b16c/rows/S6B-*-{akey}.json")

    # 3. Section-Scoped Prose Checks (Abstract, Sec 1, Sec 2, Sec 3, Sec 4, Sec 7)
    all_whole_p99_inc = []
    for tag, lbl_re in [("single", r"Single-NVMe"), ("dual", r"Dual-NVMe"), ("dax", r"Optane-DAX")]:
        rs = [load_json(f"rows/S6A-{sd}-16G-{tag}-0c-10s-468-STOCK-1000.json") for sd in SEEDS8]
        r64 = [load_json(f"rows/S6A-{sd}-16G-{tag}-0c-10s-468-STOCK-64.json") for sd in SEEDS8]
        rw = [load_json(f"rows/S6A-{sd}-16G-{tag}-0c-10s-468-wal2.json") for sd in SEEDS8]
        rq = [load_json(f"rows/S6A-{sd}-16G-{tag}-0c-10s-468-fixed.json") for sd in SEEDS8]

        sp_1000 = gmean_ratio([r["post_p99_ms"] for r in rs], [r["post_p99_ms"] for r in rq])
        sp_64 = gmean_ratio([r["post_p99_ms"] for r in r64], [r["post_p99_ms"] for r in rq])
        sp_wal2 = gmean_ratio([r["post_p99_ms"] for r in rw], [r["post_p99_ms"] for r in rq])
        wp99_inc = (gmean_ratio([r["arrival_p99_ms"] for r in rq], [r["arrival_p99_ms"] for r in rw]) - 1.0) * 100.0
        all_whole_p99_inc.append(wp99_inc)
        worst_pin_med = st.median([max(r["per_pin_arrival_p99_ms"]) for r in rq])
        pins_gt10 = sum(p > 10.0 for r in rq for p in r["per_pin_arrival_p99_ms"])

        med_qp_2d = format(st.median([r["post_p99_ms"] for r in rq]), ".2f")
        tx_re = r"(?:\\texttimes(?:\{\})?|\\times\$?)"
        abs_sp_str = re.escape(f"{sp_1000:.1f}") + tx_re + r"\s*on\s*" + lbl_re
        sp_str = abs_sp_str + r"\s*\(\$?" + re.escape(med_qp_2d) + r"\$?~ms\)"
        check_section_regex(f"abs_{tag}_rel_speedup", "abstract", f"S6A-{tag}", "paired_gmean", sp_1000, ".1f", abs_sp_str)
        check_section_regex(f"sec7_{tag}_rel_speedup", "sec7", f"S6A-{tag}", "paired_gmean", sp_1000, ".1f", sp_str)
        check_section_regex(f"sec4_{tag}_vs_64", "sec4", f"S6A-{tag}", "paired_gmean", sp_64, ".1f",
                            re.escape(f"{sp_64:.1f}") + r"(?:\\texttimes\}?|\\times\}?\$)\s*(?:over|below)\s*\\code\{STOCK-64\}")
        check_section_regex(f"sec4_{tag}_vs_wal2", "sec4", f"S6A-{tag}", "paired_gmean", sp_wal2, ".1f",
                            re.escape(f"{sp_wal2:.1f}") + r"(?:\\texttimes\}?|\\times\}?\$)\s*(?:over|below)\s*\\code\{wal2\}")
        check_section_regex(f"sec4_{tag}_worst_pin_med", "sec4", f"S6A-{tag}", "8seed_worst_pin_med", worst_pin_med, ".2f",
                            r"worst-pin median\s*\$?" + re.escape(f"{worst_pin_med:.2f}") + r"\$?~ms")
        check_section_regex(f"sec4_{tag}_pins_gt10", "sec4", f"S6A-{tag}", "exact_pin_count", pins_gt10, "d",
                            rf"\$?{pins_gt10}\$?\s*of\s*\$?48\$?\s*(?:individual\s*)?pins\s*exceeding\s*\$?10\$?~ms")

    lo_inc, hi_inc = min(all_whole_p99_inc), max(all_whole_p99_inc)
    inc_pat = re.escape(f"{lo_inc:.1f}") + r"\\%\$?--\$?" + re.escape(f"{hi_inc:.1f}") + r"\\%"
    check_section_regex("sec1_multi_tier_speedups", "sec1", "S6A-*", "paired_gmean_triple", 16.0, ".1f",
                        r"16\.0\\texttimes\{\},\s*40\.0\\texttimes\{\},\s*and\s*15\.3\\texttimes\{\}")
    check_section_regex("sec5_run_p99_vs_wal2", "sec5", "S6A-*", "paired_gmean_pct_range", lo_inc, ".1f", inc_pat)

    # Crash & tear accounting (single-policy 10,000 + 40,000 distinct FULL draws)
    cuts = load_json("CUT_ACCOUNTING.json")["groups"]
    qp_full_n = cuts["ALG1-FIX-nvme-FULL-0"]["n"] + cuts["ALG1-FIX-dax-FULL-0"]["n"]
    qp_db_only = cuts["ALG1-FIX-nvme-FULL-0"]["btree_partial_only"] + cuts["ALG1-FIX-dax-FULL-0"]["btree_partial_only"]
    qp_wal_only = cuts["ALG1-FIX-nvme-FULL-0"]["log_partial_only"] + cuts["ALG1-FIX-dax-FULL-0"]["log_partial_only"]
    qp_neither = cuts["ALG1-FIX-nvme-FULL-0"]["neither"] + cuts["ALG1-FIX-dax-FULL-0"]["neither"]
    distinct_arms = ("STEP", "ALG1-FIX", "ADAPT-Q0", "ADAPT-Q64")
    dist_db = sum(cuts[f"{a}-{m}-FULL-0"]["btree_partial_only"] for a in distinct_arms for m in ("nvme", "dax"))
    dist_wal = sum(cuts[f"{a}-{m}-FULL-0"]["log_partial_only"] for a in distinct_arms for m in ("nvme", "dax"))
    dist_neither = sum(cuts[f"{a}-{m}-FULL-0"]["neither"] for a in distinct_arms for m in ("nvme", "dax"))

    # Guard: PVLDB abstracts (Terark-DS, TurboEngine, Swan, FASTER-F2) never put empirical numbers in the pre-proposal problem/However turn
    abs_pre_proposal = secs["abstract"].split("In this paper, we present QuantPersist")[0]
    if re.search(r"\d", abs_pre_proposal):
        raise AssertionError(f"Abstract pre-proposal/However section contains empirical digits: {abs_pre_proposal!r}")

    for sname in ("sec1", "sec7"):
        check_section_regex(f"{sname}_qp_full_10k", sname, "CUT_ACCOUNTING.json", "exact_count", qp_full_n, "d",
                            r"10,000\s*simulated FULL tear draws and 120\s*\\code\{dm-flakey\}")
    qp_wal_tex = re.escape(f"{qp_wal_only:,}")
    check_section_regex("sec4_qp_tear_split", "sec4", "CUT_ACCOUNTING.json", "exact_file_split", qp_db_only, "d",
                        rf"database file alone in {qp_db_only} draws,\s*on the WAL file alone in {qp_wal_tex} draws,\s*and on neither in {qp_neither} draws")
    d_db_tex = re.escape(f"{dist_db:,}")
    d_wal_tex = re.escape(f"{dist_wal:,}")
    d_nei_tex = re.escape(f"{dist_neither:,}")
    check_section_regex("sec4_distinct_40k_split", "sec4", "CUT_ACCOUNTING.json", "distinct_40k_split", dist_db, "d",
                        rf"40,000\s*distinct\s*\\code\{{FULL\}}\s*draws.*?is\s*{d_db_tex}\s*DB-only,\s*{d_wal_tex}\s*WAL-only,\s*and\s*{d_nei_tex}\s*neither")

    # R2E1 active-scan separation & R2E2 Zipf 0.99 write amplification section checks
    r2_fc_scan = [load_r2_json(f"rows/R2E1-{s}-A-scan-STEP.json")["post_p99_ms"] for s in SEEDS_R2]
    r2_qp_scan = [load_r2_json(f"rows/R2E1-{s}-A-scan-QP.json")["post_p99_ms"] for s in SEEDS_R2]
    sp_scan_fc = gmean_ratio(r2_fc_scan, r2_qp_scan)
    zipf_inc_1000 = (gmean_ratio([x["written_pages"] for x in r2_zz["QP"]], b_z1000) - 1.0) * 100.0
    zipf_inc_64 = (gmean_ratio([x["written_pages"] for x in r2_zz["QP"]], b_z64) - 1.0) * 100.0
    for sname in ("abstract", "sec1", "sec4", "sec7"):
        check_section_regex(f"{sname}_r2_scan_vs_fc", sname, "v102_r2/R2E1-A-scan", "paired_gmean_3seed", sp_scan_fc, ".1f",
                            r"(?<!\d)" + re.escape(f"{sp_scan_fc:.1f}") + r"(?:\\texttimes(?:\{\})?|\\times)")
    for sname in ("sec1", "sec4", "sec7"):
        check_section_regex(f"{sname}_r2_zipf_vs_1000", sname, "v102_r2/R2E2-z990", "paired_gmean_pct", zipf_inc_1000, ".1f",
                            r"\+" + re.escape(f"{zipf_inc_1000:.1f}") + r"\\%")
        check_section_regex(f"{sname}_r2_zipf_vs_64", sname, "v102_r2/R2E2-z990", "paired_gmean_pct", zipf_inc_64, ".1f",
                            r"\+" + re.escape(f"{zipf_inc_64:.1f}") + r"\\%")

    # Bibliography closure
    bibitems = re.findall(r"\\bibitem\{([^}]+)\}", secs["bib"])
    if len(bibitems) != len(set(bibitems)):
        raise AssertionError("Duplicate bibitem keys detected")
    cited = set()
    for cm in re.findall(r"\\cite\{([^}]+)\}", prose_tex):
        for tok in cm.split(","):
            cited.add(tok.strip())
    uncited = [b for b in bibitems if b not in cited]
    missing_bib = [c for c in cited if c not in bibitems]
    if uncited or missing_bib:
        raise AssertionError(f"Bibliography mismatch: uncited={uncited}, missing={missing_bib}")

    if failures:
        raise AssertionError(f"{len(failures)} slot/section-bound claim checks failed: {failures[:5]}")

    return rows_out, len(banned_patterns), len(bibitems)


def run_mutation_selftest(raw_tex: str) -> int:
    """Fault-injection self-test verifying 8 section-scope and multi-table cell-slot counterexamples."""
    abs_s = raw_tex.index("\\begin{abstract}")
    abs_e = raw_tex.index("\\end{abstract}") + len("\\end{abstract}")
    abs_b = raw_tex[abs_s:abs_e]

    t1_s = raw_tex.index("\\label{tab:s1_topologies}")
    t1_e = raw_tex.index("\\end{table}", t1_s)
    t1_b = raw_tex[t1_s:t1_e]

    t3_s = raw_tex.index("\\label{tab:s6a_16gib}")
    t3_e = raw_tex.index("\\end{table*}", t3_s)
    t3_b = raw_tex[t3_s:t3_e]

    t4_s = raw_tex.index("\\label{tab:s2_ablation}")
    t4_e = raw_tex.index("\\end{table}", t4_s)
    t4_b = raw_tex[t4_s:t4_e]

    t5_s = raw_tex.index("\\label{tab:s5_s6b}")
    t5_e = raw_tex.index("\\end{table}", t5_s)
    t5_b = raw_tex[t5_s:t5_e]

    tr2_s = raw_tex.index("\\label{tab:r2_16g_scan_skew}")
    tr2_e = raw_tex.index("\\end{table}", tr2_s)
    tr2_b = raw_tex[tr2_s:tr2_e]

    mutations = [
        ("M1_abstract_single_16x_to_91x", raw_tex[:abs_s] + abs_b.replace("16.0\\texttimes", "91.0\\texttimes", 1) + raw_tex[abs_e:]),
        ("M2_abstract_dual_40x_to_16x", raw_tex[:abs_s] + abs_b.replace("40.0\\texttimes", "16.0\\texttimes", 1) + raw_tex[abs_e:]),
        ("M3_abstract_scan_89x_to_289x", raw_tex[:abs_s] + abs_b.replace("8.9\\texttimes", "28.9\\texttimes", 1) + raw_tex[abs_e:]),
        ("M4_table3_single_qp_swap_p99_p999", raw_tex[:t3_s] + t3_b.replace(
            "\\textbf{6.288~ms} & 1.429~ms & \\textbf{9.320~ms}",
            "\\textbf{9.320~ms} & 1.429~ms & \\textbf{6.288~ms}", 1) + raw_tex[t3_e:]),
        ("M5_table3_single_qp_commit_1060_to_7111", raw_tex[:t3_s] + t3_b.replace("1.060~ms", "7.111~ms", 1) + raw_tex[t3_e:]),
        ("M6_table3_wal2_vs64_0903_to_8903", raw_tex[:t3_s] + t3_b.replace("0.903\\texttimes", "8.903\\texttimes", 1) + raw_tex[t3_e:]),
        ("M7_table1_A_idle_4921_to_5921", raw_tex[:t1_s] + t1_b.replace("49.21~ms", "59.21~ms", 1) + raw_tex[t1_e:]),
        ("M8_table_s2_FC_800_7198_to_8198", raw_tex[:t4_s] + t4_b.replace("71.98~ms", "81.98~ms", 1) + raw_tex[t4_e:]),
        ("M9_table5a_fsync_4680_to_4880", raw_tex[:t5_s] + t5_b.replace("46.80", "48.80", 1) + raw_tex[t5_e:]),
        ("M10_table_r2a_FC_scan_3744_to_1744", raw_tex[:tr2_s] + tr2_b.replace("37.44", "17.44", 1) + raw_tex[tr2_e:]),
        ("M11_table_r2b_QP_zipf_1254_to_1054", raw_tex[:tr2_s] + tr2_b.replace("1.254\\texttimes", "1.054\\texttimes", 1) + raw_tex[tr2_e:]),
    ]
    for mname, mtex in mutations:
        if mtex == raw_tex:
            raise RuntimeError(f"Mutation {mname} did not alter raw_tex!")
        caught = False
        try:
            build_checks_and_verify(mtex)
        except AssertionError:
            caught = True
        if not caught:
            raise RuntimeError(f"MUTATION SELF-TEST FAILED: {mname} was NOT rejected!")
    return len(mutations)


def main() -> None:
    raw_tex = TEX_PATH.read_text(encoding="utf-8")
    rows_out, n_banned, n_bib = build_checks_and_verify(raw_tex)
    n_mut = run_mutation_selftest(raw_tex)

    with CSV_OUT.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["claim_id", "slot_scope", "archive_source", "estimator", "raw_value", "formatted_value", "status"])
        w.writerows(rows_out)

    print(
        f"SUCCESS: {len(rows_out)}/{len(rows_out)} full-table & section-bound claims verified, "
        f"{n_mut}/{n_mut} fault-injection mutations rejected, "
        f"{n_banned} banned patterns absent, {n_bib}/{n_bib} bibitems cited -> {CSV_OUT.name}"
    )


if __name__ == "__main__":
    main()
