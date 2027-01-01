# RP03 paired SQLite measurements

Three paired seeds only. Descriptive estimates. Arrival through end of COMMIT including inline checkpoint. Post p99 takes the median of per-release 2 s windows.

Step pages include explicit closeout. Device bytes are host-wide in the driver interval including verification, excluding database preparation. Ratios use 3960 payload bytes per update, three updates per transaction. No flash-internal amplification inference.

## A-idle

- QP measured median arrival 0.5614 ms, post-release p99 4.4671 ms, commit p99 1.1726 ms, 30695 pages and 336.305 MiB of device writes.
- STOCK-1000 measured median arrival 0.5450 ms, post-release p99 42.9043 ms, commit p99 0.3009 ms, 30676 pages and 336.219 MiB of device writes.
- STEP measured median arrival 0.5477 ms, post-release p99 4.5030 ms, commit p99 1.0623 ms, 30695 pages and 333.109 MiB of device writes.
- wal2 measured median arrival 0.5981 ms, post-release p99 52.7354 ms, commit p99 0.9167 ms, 30653 pages and 379.082 MiB of device writes.
- STOCK-64 measured median arrival 0.5577 ms, post-release p99 40.9106 ms, commit p99 0.9223 ms, 30677 pages and 333.875 MiB of device writes.

Paired STOCK-64 / QP post-release p99 was 9.823 (95% bootstrap 8.987 to 10.893). QP changed step page writes by +0.05% relative to STOCK-64.

## A-scan

- wal2 measured median arrival 0.8575 ms, post-release p99 159.1571 ms, commit p99 0.9779 ms, 30658 pages and 382.305 MiB of device writes.
- STEP measured median arrival 0.8382 ms, post-release p99 37.4403 ms, commit p99 1.1485 ms, 30695 pages and 337.961 MiB of device writes.
- STOCK-1000 measured median arrival 0.8168 ms, post-release p99 147.9542 ms, commit p99 0.5897 ms, 30677 pages and 342.973 MiB of device writes.
- QP measured median arrival 0.8166 ms, post-release p99 4.2832 ms, commit p99 1.3026 ms, 30695 pages and 338.344 MiB of device writes.
- STOCK-64 measured median arrival 0.8142 ms, post-release p99 155.8104 ms, commit p99 0.9558 ms, 30676 pages and 332.168 MiB of device writes.

Paired STOCK-64 / QP post-release p99 was 36.005 (95% bootstrap 34.549 to 37.236). QP changed step page writes by +0.05% relative to STOCK-64.

## C-scan

- STOCK-1000 measured median arrival 1.4584 ms, post-release p99 158.8833 ms, commit p99 0.5620 ms, 30676 pages and 443.320 MiB of device writes.
- STEP measured median arrival 1.5147 ms, post-release p99 55.1375 ms, commit p99 0.8535 ms, 30695 pages and 444.059 MiB of device writes.
- QP measured median arrival 1.4684 ms, post-release p99 4.3083 ms, commit p99 0.8124 ms, 30695 pages and 444.691 MiB of device writes.
- STOCK-64 measured median arrival 1.4823 ms, post-release p99 160.5950 ms, commit p99 0.6098 ms, 30676 pages and 441.406 MiB of device writes.
- wal2 measured median arrival 1.5323 ms, post-release p99 160.1271 ms, commit p99 0.6601 ms, 30654 pages and 472.598 MiB of device writes.

Paired STOCK-64 / QP post-release p99 was 36.597 (95% bootstrap 35.890 to 37.492). QP changed step page writes by +0.05% relative to STOCK-64.

## C-idle

- QP measured median arrival 1.2314 ms, post-release p99 3.0693 ms, commit p99 0.7203 ms, 30696 pages and 448.973 MiB of device writes.
- STOCK-1000 measured median arrival 1.2183 ms, post-release p99 19.7956 ms, commit p99 0.2274 ms, 30676 pages and 446.707 MiB of device writes.
- wal2 measured median arrival 1.2633 ms, post-release p99 18.6651 ms, commit p99 0.5520 ms, 30652 pages and 472.523 MiB of device writes.
- STEP measured median arrival 1.2588 ms, post-release p99 3.1160 ms, commit p99 0.5415 ms, 30695 pages and 443.613 MiB of device writes.
- STOCK-64 measured median arrival 1.2414 ms, post-release p99 18.8595 ms, commit p99 0.4959 ms, 30677 pages and 448.488 MiB of device writes.

Paired STOCK-64 / QP post-release p99 was 5.753 (95% bootstrap 5.191 to 6.235). QP changed step page writes by +0.05% relative to STOCK-64.

## z0

- STOCK-1000 measured median arrival 0.6828 ms, post-release p99 22.0655 ms, commit p99 0.5007 ms, 12692 pages and 169.977 MiB of device writes.
- STEP measured median arrival 0.6834 ms, post-release p99 4.6741 ms, commit p99 1.0581 ms, 12696 pages and 165.293 MiB of device writes.
- STOCK-64 measured median arrival 0.6807 ms, post-release p99 22.2646 ms, commit p99 0.9105 ms, 12692 pages and 173.375 MiB of device writes.
- QP measured median arrival 0.7730 ms, post-release p99 4.1590 ms, commit p99 1.1989 ms, 12696 pages and 164.762 MiB of device writes.

Paired STOCK-64 / QP post-release p99 was 4.872 (95% bootstrap 3.752 to 6.147). QP changed step page writes by +0.05% relative to STOCK-64.

## z990

- STOCK-64 measured median arrival 0.5427 ms, post-release p99 7.5015 ms, commit p99 0.9183 ms, 9810 pages and 152.535 MiB of device writes.
- QP measured median arrival 0.5481 ms, post-release p99 3.9034 ms, commit p99 1.2902 ms, 10964 pages and 162.473 MiB of device writes.
- STEP measured median arrival 0.5944 ms, post-release p99 3.9460 ms, commit p99 1.0055 ms, 10963 pages and 161.375 MiB of device writes.
- STOCK-1000 measured median arrival 0.5680 ms, post-release p99 26.8093 ms, commit p99 0.5059 ms, 8717 pages and 153.934 MiB of device writes.

Paired STOCK-64 / QP post-release p99 was 2.056 (95% bootstrap 1.765 to 2.368). QP changed step page writes by +11.68% relative to STOCK-64.

Three seeds give a minimum two-sided exact sign-flip p of 0.25. These data cannot establish statistical superiority or equivalence. The QP label denotes ALG1-FIX at Q=256. The C scenarios serialize fresh writer processes. No extra checkpoint thread was used.
