# QuantPersist: Dissecting and Bounding Post-Reader WAL Checkpoint Steps in Threadless SQLite Deployments

Public source code, experimental data, independent recomputation scripts, fault-injection auditors, and figure generation scripts for **QuantPersist** (PVLDB Vol. 20).

## Repository Contents

- `src/sqlite_wal_quantum/`: SQLite 3.51.3 bounded quantum checkpointing source transformer and C implementation (`quantum_backfill.c.inc` with monotonic `nBackfillAttempted` as the default path, `quantum_durable.c.inc`, `build_quantum_source.py`), preserving 100% stock on-disk B-tree and `-wal` binary compatibility.
- `src/pmem_vfs/`: Pre-allocated `ext4-dax` (`MAP_SHARED`) user-space `CLWB`+`SFENCE` WAL mapping (`pmem_wal_mapping.c`, `pmem_wal_mapping.h`; requires `PRAGMA synchronous=FULL`).
- `src/v102_harness/`: Bare-metal build generator (`build.py` producing all six progressive `wal.c` ablation variants plus upstream `wal2` at commit `4674bbc6`), open-loop `clock_nanosleep(TIMER_ABSTIME)` benchmark driver (`measure.c`, `persistence.c`), cgroup v2 & `bpftrace` write-attribution runner (`panel.py`, `formal.py`, `supplement.py`), 110,000-draw VFS sector-tear simulator (`durability.py`, `durability_replay.py`), 240-trial `dm-flakey` block write-cut harness (`block_recovery.py`), and independent raw-event recomputation auditor (`recompute_v102.py`).
- `src/v102_r2_harness/`: 16.0 GiB `200 tx/s` active-scan (`R2E1`, 60 cells) and Knuth-permuted Zipf `0.99` key-skew (`R2E2`, 24 cells) runner (`measure.c`, `panel.py`) and independent archive replay auditor (`recompute_r2.py`, `cut_replay.py`).
- `experiments/v102_sealed_evidence/` & `experiments/v102_r2_sealed_evidence/`: All 673 bare-metal per-cell JSON summaries (589 primary `v102` + 84 `v102_r2` 16.0 GiB scan/skew cells), per-stage independent audit JSONs (`S0.json`, `S1_AUDIT.json`, `S1_MANIFEST_RECONCILIATION.json`, `S2_AUDIT.json`, `S3_AUDIT.json`, `S5_AUDIT.json`, `CONTRASTS.json`, `CUT_ACCOUNTING.json`, `REPLAY.json`), 110,000-draw tear model audit (`runs/model1-audit.json`), and 240-trial `dm-flakey` audit (`runs/block1-audit.json`).
- `verification_checks/`: Standalone Python verification scripts for the Proposition 2 step bound (`prop2_exact_bound.py`), Zipfian hot-page write amplification model (`zipf_pages.py`), two-connection `fsdax` `NORMAL` vs. `FULL` durability check (`dax_two_connections.py`), and file-level dirty-sector tear accounting (`cut_accounting.py`).
- `paper_repro/`: 100% archive-driven vector figure generator (`generate_rp3_vldb_figures.py`, `venue_fonts.py`) and full-table cell-by-cell TeX-to-JSON claim verifier (`reverse_verify_tex_claims.py`, `reverse_claims_v102.csv` — 372/372 claims verified, 11/11 fault-injection mutations rejected).

## Quick Reproduction of Figures & Manuscript Claims (No Special Hardware Required)

```bash
# 1. Recompute all multi-seed metrics, check every table/prose claim, and run 5-variant fault-injection self-test
python3 paper_repro/reverse_verify_tex_claims.py

# 2. Regenerate all 5 vector figures directly from experiments/v102_sealed_evidence/
python3 paper_repro/generate_rp3_vldb_figures.py

# 3. Verify Proposition 2 exact step bound and key-skew page-write model
python3 verification_checks/prop2_exact_bound.py
python3 verification_checks/zipf_pages.py
```

## Building and Running on Bare-Metal Linux

1. Place the official SQLite 3.51.3 amalgamation (`sqlite3.c`, `sqlite3.h`; SHA-256 `9512509b1bccb7461f79bea8aad6280ae4699e925fa4804381b71f59e7efb0c5`) under `upstream/` and the official SQLite `wal2` branch amalgamation (`3.56.0-dev`, commit `4674bbc6f9b047e79f97d42594f25b7ba262c4d2`) under `wal2/`.
2. Build all checkpoint variants (`STOCK`, `BOUND`, `BOUND+SYNC`, `STEP`, `STEP-A`, `ALG1`, `ALG1-FIX`, `wal2`) with `gcc -O2 -DHAVE_FDATASYNC=1`:
   ```bash
   python3 src/v102_harness/build.py
   ```
3. Run post-recovery liveness, VFS sector-tear replay, `dm-flakey` write-cut recovery, and cgroup v2 performance panels:
   ```bash
   python3 src/v102_harness/s0.py
   python3 src/v102_harness/durability.py
   python3 src/v102_harness/recompute_v102.py
   ```
