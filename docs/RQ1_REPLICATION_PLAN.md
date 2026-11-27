# RQ1 Independent Replication Plan: Dataset B

**Status:** Pre-registered protocol; commit before any replication experiment. Dataset B is `backend/app/data/raw/product.txt`; the source remains read-only. All replication results go under `backend/app/results/rq1_replication/`, and generated inputs under `backend/app/data/generated_replication/`.

## 1. Research question and hypotheses

This is an independent replication of RQ1 on the product listing dataset. At each positive noise level (5%, 15%, 30%, and 40%), does pure fuzzy matching yield higher pairwise F1 than normalized exact matching on the primary composite field set?

For each positive noise level separately, **H1** predicts that test-set F1 for `bloom_fuzzy` exceeds `normalized_exact` under the primary composite field set. At 5%, H1 additionally predicts fuzzy F1 >= 0.90. The directional claim that fuzzy matching has lower fragmentation is secondary/descriptive and will be reported with precision because over-merging can reduce fragmentation. The 0% condition is a control and is not part of H1. No claim of F1 >= 0.90 is made at 30% or 40%.

## 2. Dataset and entity construction

Read `product.txt` as tab-separated text using `cp1252`, preserving text values as strings. Trim surrounding whitespace, treat empty strings as missing, and case-fold text used in entity keys and matching fields. Never modify the raw source.

The entity key is the tuple of case-folded, trimmed values of `PROPRIETARYNAME`, `PROPRIETARYNAMESUFFIX`, `NONPROPRIETARYNAME`, `DOSAGEFORMNAME`, `ROUTENAME`, `ACTIVE_NUMERATOR_STRENGTH`, and `ACTIVE_INGRED_UNIT`. Empty values are represented consistently as empty components in the tuple. Keep only entities with at least two source records, then cap each entity at 20 records using a documented deterministic rule (stable ordering by record identifier before cap). Report rows removed at each filtering stage.

After that filter and cap, draw one fixed sample of **300 entities**, without replacement, using NumPy generator seed **20261127** and the shared seeding helper's named purpose `rq1_replication_entity_sample`. The sample is selected once, before any experiment, and is not resized or reseeded after inspecting experimental outcomes. Include all retained/capped records belonging to sampled entities. Record actual sampled entity and record counts and the records-per-entity distribution in the data-quality report. If fewer than 250 eligible entities exist, use all eligible entities and record this protocol constraint; do not substitute another key or tune a sample based on results.

`record_id` is the source `PRODUCTID`; `entity_id` is the constructed clinical-signature key (or its stable surrogate). These answer-key columns are used for split and scoring only. Drop `entity_id` before invoking any linker.

## 3. Matching fields and known data property

The description text, and the only field receiving synthetic typos, is `PROPRIETARYNAME + NONPROPRIETARYNAME`; if that combined value is empty, fall back to `SUBSTANCENAME`. Components are trimmed, case-folded, and joined with a fixed documented separator. Empty components do not create the literal string `nan` or another missing-value token.

The composite field set consists of this description plus `ACTIVE_NUMERATOR_STRENGTH`, `ACTIVE_INGRED_UNIT`, `DOSAGEFORMNAME`, and `ROUTENAME`. The description-only set consists only of the constructed description. Composite is the primary field set; description-only is an ablation. All three methods receive the same field set for a given run.

The entity key and matching text are built from overlapping source fields. Therefore same-entity records may have identical matching text at 0% noise. This is a known property and a limitation: exact matching may be near-perfect in the clean control, and fragmentation may be near 1.0 there. These are expected outcomes, not evidence that should be generalized to independently labeled entities.

## 4. Data-quality profile (pre-experiment)

Before any experiment, after the sample is fixed, report counts for: raw rows; rows excluded because their entity has fewer than two records; rows removed by the 20-record cap; rows excluded by entity sampling; final entities and records; and the final records-per-entity distribution (min, quartiles, median, mean, max). Report missing/empty counts for source fields used in the key, description, and composite fields, plus fallback-to-`SUBSTANCENAME` count and any rows still having empty matching text.

On the fixed, clean sample, before generating noisy data or running matchers, enumerate distinct entity pairs using the RQ1 clean look-alike profile: normalized description strings and pairwise Dice similarity, reporting the number of entity pairs with Dice >= 0.92. This is descriptive only and will not alter the sample, fields, or parameters.

## 5. Noise protocol

Noise levels are 0%, 5%, 15%, 30%, and 40%. For each nonzero level p and each configured seed, select exactly `round(p * n)` records without replacement, where n is the full sampled dataset record count. Apply 1 or 2 typos, chosen using the shared generator and existing rules, to the description field only. Supported operations are substitution, deletion, insertion, or transposition. Protect digits; do not alter structured fields, `record_id`, or `entity_id`. Seed values are 0 through 9. The 0% data is the unmodified clean sample.

## 6. Splits

Use entity-level splits so all records for an entity remain together. Primary split: 50% validation / 50% test. Sensitivity split: 30% validation / 70% test. Use seeds 0–9 and the common deterministic split helper. Reuse each seed's split across all noise levels and methods. Form candidate record pairs only within the corresponding split. Verify and report zero entity overlap between validation and test for every seed and split fraction.

## 7. Methods and parameters

Run all methods on both field sets and all noise levels:

- `raw_exact`: SHA-256 exact match on the unnormalized constructed fields.
- `normalized_exact`: RQ1 normalization followed by SHA-256 exact match.
- `bloom_fuzzy`: RQ1 normalization, padded character q-grams, keyed Bloom encoding, Dice similarity, and connected-components clustering at `Dice >= tau`.

Use shared RQ1 implementations and settings: q=2, Bloom length 1024 bits, k=4, underscore padding, HMAC-SHA256 bit placement, and the existing fixed research key handling. Do not put the HMAC key in reports or logs; document that the existing configured public research key is reused unchanged and that metadata records only its fingerprint, per the current common implementation.

Choose **one tau per seed and field set from validation data only**, maximizing mean validation F1 across all five noise levels; resolve ties by choosing the higher tau. Apply that tau unchanged to test results at all levels. Do not tune on test metrics. Composite is the primary field set; description-only is secondary.

## 8. Outcomes and statistical analysis

Report pairwise precision, recall, F1, fragmentation rate, number of records, number of entities, number of predicted clusters, and runtime. Fragmentation is the mean number of predicted clusters per true entity over entities with at least two records; 1.0 is best for splitting, but interpret alongside precision.

For each noise level, field set, method, and split configuration, report mean and standard deviation across ten seeds. The primary comparison is paired by seed: composite `bloom_fuzzy` versus composite `normalized_exact` on the primary 50/50 split. At each positive level (5%, 15%, 30%, 40%), report the one-sided exact Wilcoxon signed-rank p-value for fuzzy F1 > normalized exact F1, with Holm adjustment across the four positive-level tests. Report the corresponding two-sided p-value alongside it, the mean paired F1 difference, a two-sided 95% t-interval for that paired mean difference, and wins out of 10 (strictly positive differences; ties are not wins). Report the unadjusted and Holm-adjusted p-values. These tests do not include the 0% control. Other field sets and the 30/70 split are sensitivity/descriptive analyses, not additional primary hypothesis tests.

## 9. Reports and validation

The final report will include tables 1–5 and figures, using the RQ1 reporting conventions, plus dataset-B results side by side with frozen dataset-A results at the same methods, metrics, noise levels, and primary settings. State plainly which findings replicated and which did not. Include limitations and an explicit list of items not verified. Adapt the RQ1 result validator to the replication configuration and output schema. Independently recompute metrics on three seeds with a standalone scorer that does not import production metric functions; replay seed 0 and require reproducible outputs. Verify that `entity_id` is absent from every linker input.

## 10. Frozen artifacts and destination guard

Treat all existing RQ1 artifacts as immutable: `backend/app/results/rq1/`, `rq1_posthoc/`, `rq1_audit/`, and `backend/app/data/generated/{prepared,splits,noisy,noisy_p3}/`. Capture a SHA-256 manifest of these files before implementation and compare it after verification. All new outputs must resolve under `backend/app/results/rq1_replication/` or `backend/app/data/generated_replication/`. Reuse the existing destination guard pattern and fail closed on any path resolving into a frozen destination. No shared implementation or frozen configuration is to be changed except where a separate, documented change is unavoidable; dataset-specific loading and key construction belong under `backend/app/experiments/rq1_replication/`, with config at `backend/app/configs/rq1_replication.yaml`.

## 11. Deviations

None. Any change after this plan is committed must be added here with the date, reason, affected protocol item, and whether it occurred before or after outcomes were inspected. No experiment may begin until this plan is committed and reviewed.

