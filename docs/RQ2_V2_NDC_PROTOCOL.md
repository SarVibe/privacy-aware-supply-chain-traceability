# RQ2 v2 confirmatory replication protocol: FDA NDC Directory

**Status: frozen before the NDC correctness pilot and confirmatory run.** This is an out-of-sample replication of the frozen RQ2 v2 protocol on a second dataset. The recommended `(256, 2)` cell was identified on the Supply Chain Shipment dataset. No endpoint, hypothesis, threshold, grid, utility definition, or selection rule may change after this protocol commit. Report the results that occur; do not create a v3 protocol.

## Dataset and construction

- Unit: one FDA NDC product listing row, not a package row. `record_id` is `PRODUCTID`.
- Source path/URL supplied by the owner: `data/raw/product.txt`. Retrieval date was not supplied. The raw file is gitignored; its SHA-256, row count, verified header, interpreter path/version, and `pip freeze` fingerprint are in `backend/app/data/raw/ndc_provenance.json`.
- Drop `NDC_EXCLUDE_FLAG == 'Y'`; then drop rows missing substance, strength, unit, or dosage form. Split ingredient, strength, and unit fields on semicolons, pair by position, normalize and sort the triples, and drop/log rows whose counts differ.
- Use the RQ1 NFKC/casefold letters-and-digits normalizer. Description is normalized `PROPRIETARYNAME` plus a space plus normalized `NONPROPRIETARYNAME`. Strength/unit text is the position-paired strength and unit values. Dosage form is normalized `DOSAGEFORMNAME`.
- Ground-truth entity is the normalized sorted `(substance, strength, unit)` tuple collection plus dosage form. Entity eligibility requires at least two product rows and at least two distinct non-empty normalized labelers. `LABELERNAME` is retained only for eligibility and diagnostics and is never encoded.
- Cap each eligible entity at 20 records using deterministic seeded sampling. Sample up to 300 entities, stratified proportionally by pre-cap size bucket (2–5, 6–20, >20). Fixed entity-build seed: `20261128`. If fewer than 300 qualify, use all and report that fact. Do not change the target or sampling rule in response to the descriptives.
- Encode only normalized description, strength/unit, and dosage form as the RQ1 composite, joined with `|` and the RQ1 field padding. The empty fourth RQ1 composite slot is retained for encoder parity. No labeler, truth key, or other NDC field is encoded.
- Ground-truth structured fields remain clean under primary description-only synthetic noise, as they did in dataset 1. This construction choice was fixed after seeing dataset 1 and before the NDC run.

## Frozen design

- Composite RQ1 encoder; grid `l ∈ {1024, 512, 256}` crossed with `k ∈ {2, 4, 10, 30}`. Baseline 2 is `(1024, 4)`; Baseline 1 is normalized HMAC-SHA256 exact linkage.
- Confirmatory seeds: `10, 11, 12, 13, 14`. For each seed, split entities into validation/test/reference at `25%/45%/30%`. Pair cells on the same records, split, noise, and key. Report cross-seed test-entity overlap and pilot-to-test overlap.
- Primary noise: 15% description-only. Before the pilot, generate the NDC noise inputs for 0%, 5%, 15%, and 30% description noise for each confirmatory seed, plus 15% all-fields noise. Use the RQ1 noise generator semantics unchanged, with one or two edits per selected row and numeric text protected.
- Use `RQ2_RESEARCH_KEY`, at least 32 bytes encoded as hex. For seed `s`, derive Bloom and exact keys with HMAC-SHA256 over ASCII labels `rq2:v2:ndc:bloom:{s}` and `rq2:v2:ndc:exact:{s}`. Never write keys to files or logs. Record only per-seed key fingerprints.
- Tau grid: `0.80` through `0.98` by `0.01`, selected on validation only, with higher tau winning F1 ties. If selected tau is `0.98`, run the frozen ceiling sensitivity at `0.99`, `0.995`, and `0.999`; it does not affect the primary choice.
- Selection: among cells whose seed-mean validation F1 is at least Baseline 2 validation F1 minus `0.05`, choose the lowest seed-mean validation E2 precision. Identify eligible near-ties using paired bootstrap intervals against the winner. Test data does not select the recommendation.
- Report cluster utility (pairwise precision, recall, F1), average precision on all raw unordered Dice pairs, 40-bin match/non-match Dice overlap, and direct-edge precision/recall/F1 and pair counts before connected components.
- E1: keyed frequency alignment with matched-null excess/lift as primary endpoint and frequency alignment by key. E2: known-key membership precision, false candidates, and exact recovery, with inserted-token inclusion asserted. Report measured fill and finite-length occupancy expectation; the mean-Q exponential expression and analytical collision table are approximations/reference calculations, not formal privacy guarantees.
- Analytical collision reference for each grid cell: `f = (1 - exp(-k Qbar/l))^k`, `|U| f`, and `k_opt = (l/Qbar) ln 2`, using NDC-measured Qbar. Also report mean/median per-bit ambiguity.
- Report H1'-a/b/c, H2'-a/b/c, H3' with `X = 0.25` as defined below. Statistics are descriptive: means and sample SD across seeds, paired percentile bootstrap 95% CIs retaining zero differences, and corrected matched rank-biserial effect sizes. No p-value claims; splits overlap across seeds.
- Controls: positive control `(4096, 1)` must have mean hit at least twice mean matched null within each split. Negative control uses 500 randomized bit assignments per bit and absolute error tolerance `0.005` in every seed and split. Abort the grid if controls fail.
- Robustness: repeat 0%, 5%, and 30% description noise and 15% all-fields noise for Baseline 2, the NDC recommendation, and the unrestricted minimum-validation-E2-precision cell; reuse runs when roles coincide.
- Correctness/runtime pilot: seed `101`, separate from seeds 10–14, on a small entity subset. Record pilot-to-test entity overlap. It cannot change the protocol, select parameters, or contribute to confirmatory estimates.

## Hypotheses (unchanged from v2)

- **H1'-a:** Separately for each k, mean E2 precision increases with l, and mean E2 false candidates and mean per-bit ambiguity decrease with l. Use the three seed-averaged means and descriptive pooled Spearman statistics. All three directions must be strict for a k to count. Four qualifying k values give supported, two or three give partially supported, and fewer give not supported.
- **H1'-b:** E1 matched excess does not increase as l falls. Report Spearman rho(l, matched excess) per k and paired bootstrap CIs for each cell minus Baseline 2. Supported requires the CI at every smaller-l cell to include or lie below zero. Otherwise report not supported and list the cells.
- **H1'-c:** F1 and average precision decrease as l falls, with the clearest expected evidence at k=30. Report separate verdicts by k from the three seed-averaged levels. Both strict directions support a k, one supports it partially, and neither leaves it unsupported.
- **H2'-a:** Fill increases monotonically with k for every l. Assess the seed-averaged sequence separately at each l.
- **H2'-b:** E2 false candidates have a U-shaped relationship with k. Report each length's observed argmin and analytical k_opt. A finite grid can sample only one side of a minimum. Compare the observed argmin with the analytical argmin on the same grid and describe the observed shape.
- **H2'-c:** F1 decreases when fill exceeds 0.5. Report pooled Spearman rho for fill > 0.5 and fill <= 0.5. Entropy is outside the hypothesis tests.
- **H3':** At least one non-baseline cell has a relative reduction in mean test E2 precision of at least 25% versus Baseline 2 and mean test F1 loss of at most 0.05. Report the number of qualifying cells and paired bootstrap intervals of F1 differences. The validation recommendation is independent of this held-out classification.

## Pre-specified confirmatory claims

- **C-1:** on NDC, `(256,2)` vs Baseline 2: relative reduction in mean test E2 precision >= 0.25 AND mean test F1 loss <= 0.05 (report the paired CI of the F1 difference).
- **C-2:** the frozen validation-selection rule on NDC selects `(256,2)` (report what it selects).
- **C-3:** H1'-a and H2'-b (U-shape with observed minima near the NDC-measured k_opt) replicate in direction.
- **C-4:** E1 matched-excess differences vs Baseline 2 (descriptive; expected not to increase as l falls).

Each claim receives exactly one verdict: **replicated**, **partially replicated**, or **not replicated**. State the evidence and paired CIs where applicable. Any analysis beyond C-1..C-4 is labeled exploratory.

## Pre-run analytical expectation

At 0% noise the measured cohort has `Qbar = 41.842` and `|U| = 817`; thus `k_opt` is 16.96 at `l=1024`, 8.48 at `l=512`, and 4.24 at `l=256`. The following expected E2 precision is a **formula-derived expectation made before running** the NDC experiment. It is `Qbar / (Qbar + |U| × f)` and is not an observed result. Therefore, the privacy-reduction half of C-1 is largely a formula check; the held-out F1 loss and C-2 validation selection are the informative parts of the confirmation.

| l | k | f | `|U| × f` | `k_opt` | Analytical expectation: E2 precision |
|---:|---:|---:|---:|---:|---:|
| 1024 | 2 | 0.006158 | 5.031 | 16.96 | 0.892668 |
| 1024 | 4 | 0.000517 | 0.422 | 16.96 | 0.990007 |
| 1024 | 10 | 0.000018 | 0.015 | 16.96 | 0.999648 |
| 1024 | 30 | 0.000030 | 0.024 | 16.96 | 0.999420 |
| 512 | 2 | 0.022736 | 18.576 | 8.48 | 0.692544 |
| 512 | 4 | 0.006045 | 4.939 | 8.48 | 0.894428 |
| 512 | 10 | 0.002944 | 2.406 | 8.48 | 0.945633 |
| 512 | 30 | 0.067025 | 54.760 | 8.48 | 0.433137 |
| 256 | 2 | 0.077749 | 63.521 | 4.24 | 0.397120 |
| 256 | 4 | 0.053049 | 43.341 | 4.24 | 0.491197 |
| 256 | 10 | 0.114189 | 93.293 | 4.24 | 0.309630 |
| 256 | 30 | 0.799724 | 653.375 | 4.24 | 0.060185 |

## Execution, outputs, and limitations

Protocol is committed before pilot and confirmatory NDC execution. Write NDC artifacts only below `backend/app/results/rq2_v2_ndc/`, with recommendation in a separate NDC file; do not alter the v2 recommendation or rewire RQ3. Write `summary_ndc.md` with dataset descriptives, the cross-dataset table, per-l analytical results, controls, recommendation, all hypotheses and claim verdicts, CIs, deviations, assumptions, and unverified items.

The full test suite in this workspace needs a writable pytest temporary root. Verified command: `backend/venv313/Scripts/python.exe -m pytest -p no:cacheprovider --basetemp=backend/tmp_pytest_ndc -q` from the repository root. The default Windows pytest temp/cache locations returned `PermissionError`; this workspace-local `--basetemp` workaround passed the suite.

Limitations to state in the report: entities are constructed from structured NDC fields rather than real cross-organization duplicates; typos are synthetic and description-only in the primary analysis; results are descriptive with overlapping resamples; E2 is token-level and no dictionary re-identification attack was run; this is one additional dataset; formal privacy is handled by RQ3. Do not claim a formal privacy guarantee.
