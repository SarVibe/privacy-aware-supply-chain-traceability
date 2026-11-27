# RQ1 Independent Replication Plan: Dataset B

**Status:** Pre-specified protocol (committed to git before any experiment). Dataset B is `backend/app/data/raw/product.txt`; the source remains read-only. All replication results go under `backend/app/results/rq1_replication/`, and generated inputs under `backend/app/data/generated_replication/`.

## 1. Research question and hypotheses

This is an independent replication of RQ1 on the product listing dataset. At each positive noise level (5%, 15%, 30%, and 40%), does pure fuzzy matching yield higher pairwise F1 than normalized exact matching on the primary composite field set?

For each positive noise level separately, **H1** predicts that test-set F1 for `bloom_fuzzy` exceeds `normalized_exact` under the primary composite field set. At 5%, H1 additionally predicts fuzzy F1 >= 0.90. The directional claim that fuzzy matching has lower fragmentation is secondary/descriptive and will be reported with precision because over-merging can reduce fragmentation. The 0% condition is a control and is not part of H1. No claim of F1 >= 0.90 is made at 30% or 40%.

## 2. Dataset and entity construction

Read `product.txt` as tab-separated text using `cp1252`, preserving text values as strings. Trim surrounding whitespace, treat empty strings as missing, and case-fold text used in entity keys and matching fields. Never modify the raw source.

The entity key is the tuple of case-folded, trimmed values of `PROPRIETARYNAME`, `PROPRIETARYNAMESUFFIX`, `NONPROPRIETARYNAME`, `DOSAGEFORMNAME`, `ROUTENAME`, `ACTIVE_NUMERATOR_STRENGTH`, and `ACTIVE_INGRED_UNIT`. Empty values are represented consistently as empty components in the tuple. Keep only entities with at least two source records, then cap each entity at 20 records using a documented deterministic rule (stable ordering by record identifier before cap). Report rows removed at each filtering stage.

After the singleton filter and 20-record cap, form sampling groups by case-folded, trimmed `NONPROPRIETARYNAME`, with empty values treated as one explicit empty group. Exclude any group containing more than **50 eligible entities**. This maximum is fixed from the source-only profile: among 11,076 eligible entities there are 3,029 ingredient groups; 13 groups exceed 50 and account for 1,270 entities, while groups of at most 50 retain 9,806 eligible entities. The cutoff limits domination by very broad ingredient groups while retaining about 88.5% of eligible entities; it was chosen without examining matching results. Sort group keys deterministically, permute groups with the shared seeding helper using seed **20261127** and purpose `rq1_replication_entity_sample`, then add whole groups in that order until the cumulative count reaches or exceeds 300 entities. Stop at that point; group size is at most 50, so the selected total is bounded at 349. Do not split groups. This is the fixed cluster sample; do not change its seed, cutoff, or target after inspecting outcomes. Include all retained/capped records for every selected entity.

For a descriptive sampling comparison, also draw exactly 300 eligible entities uniformly without replacement from the complete eligible entity pool (before the 50-entity ingredient-group exclusion), using seed **20261127** and purpose `rq1_replication_uniform_entity_comparison`. Do not use this comparison sample in the experiment. If fewer than 300 eligible entities or eligible groups exist, use the available population and document the constraint; do not substitute another key or tune the sample based on results.

`record_id` is the source `PRODUCTID`; `entity_id` is the constructed clinical-signature key (or its stable surrogate). These answer-key columns are used for split and scoring only. Drop `entity_id` before invoking any linker.

## 3. Matching fields and known data property

The description text, and the only field receiving synthetic typos, is `PROPRIETARYNAME + PROPRIETARYNAMESUFFIX + NONPROPRIETARYNAME`; if that combined value is empty, fall back to `SUBSTANCENAME`. Components are trimmed, case-folded, and joined with a fixed documented separator. Empty components do not create the literal string `nan` or another missing-value token.

The composite field set consists of this description plus `ACTIVE_NUMERATOR_STRENGTH`, `ACTIVE_INGRED_UNIT`, `DOSAGEFORMNAME`, and `ROUTENAME`. The description-only set consists only of the constructed description. Composite is the primary field set; description-only is an ablation. All three methods receive the same field set for a given run.

The entity key and matching text are built from overlapping source fields. Therefore same-entity records may have identical matching text at 0% noise. This is a known property and a limitation: exact matching may be near-perfect in the clean control, and fragmentation may be near 1.0 there. These are expected outcomes, not evidence that should be generalized to independently labeled entities.

**Dataset-B-specific risks:** the entity key and matching text overlap by construction; `product.txt` requires cp1252 decoding; multi-ingredient products can have complex strength strings; empty-value handling affects both signatures and match fields; and the cluster sample is not representative of the full approximately 64.7k-record eligible population. Dataset B uses one fixed cluster sample; the 10 seeds vary splits and noise, not the sample, so sampling variability is not measured.

## 4. Data-quality profile (pre-experiment)

Before any experiment, after both samples are fixed, report counts for: raw rows; rows excluded because their entity has fewer than two records; rows removed by the 20-record cap; eligible entities excluded by the 50-entity ingredient-group maximum; eligible entities excluded by cluster sampling; final cluster-sample group, entity, and record counts; and final records-per-entity distribution (min, quartiles, median, mean, max). Report the corresponding group, entity, and record counts for the uniform comparison sample. Report missing/empty counts for source fields used in the key, description, and composite fields, plus fallback-to-`SUBSTANCENAME` count and any rows still having empty matching text.

On each fixed, clean sample, before generating noisy data or running matchers, calculate the RQ1 clean look-alike profile: for each pair of distinct entities, find the maximum Dice similarity between their normalized description Bloom filters using the shared q-gram and Bloom settings, and count entity pairs with Dice >= 0.92. Report this count for both the cluster sample and the uniform 300-entity comparison sample; it is descriptive only and cannot alter the sample or parameters. If the cluster sample contains fewer than five such pairs, label the experiment a **low-difficulty sample** in all reports.

Report the count of distinct entity pairs in the cluster sample whose normalized composite text is identical; these are exact-match collision pairs and represent a direct false-positive risk. The matching description includes `PROPRIETARYNAMESUFFIX`, so all entity-key fields are represented across the description plus structured composite fields.

## 5. Noise protocol

Noise levels are 0%, 5%, 15%, 30%, and 40%. For each nonzero level p and each configured seed, select exactly `round(p * n)` records without replacement, where n is the full sampled dataset record count. Apply 1 or 2 typos, chosen using the shared generator and existing rules, to the description field only. Supported operations are substitution, deletion, insertion, or transposition. Protect digits; do not alter structured fields, `record_id`, or `entity_id`. Seed values are 0 through 9. The 0% data is the unmodified clean sample. As a pre-run sanity expectation, where same-entity source descriptions are identical, normalized exact recall at corruption rate p should be approximately `(1-p)^2`, because a pair remains text-identical when both records escape corruption: about 0.90, 0.72, 0.49, and 0.36 at 5%, 15%, 30%, and 40%; clean 0% recall is expected to be near 1.0. This is an approximate expectation, not a fitted target. Normalization can raise observed recall slightly above `(1-p)^2` by making some perturbed strings equivalent. The validator will compare observed primary composite recall with these values and flag deviations greater than 0.05 for investigation before interpretation; the report must document the investigation and result.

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

The final report will include tables 1-5 and figures, using the RQ1 reporting conventions, plus dataset-B results side by side with frozen dataset-A results at the same methods, metrics, noise levels, and primary settings. Explicitly compare dataset B at 30/70 with frozen dataset A at 30/70, and dataset B at its pre-specified primary 50/50 split with dataset A post-hoc P2 at 50/50. State explicitly that dataset-A P2 was post-hoc while dataset-B 50/50 is pre-specified. State plainly which findings replicated and which did not. Include limitations and an explicit list of items not verified. Adapt the RQ1 result validator to the replication configuration and output schema. Independently recompute metrics on three seeds with a standalone scorer that does not import production metric functions; replay seed 0 and require reproducible outputs. Verify that `entity_id` is absent from every linker input.

## 10. Frozen artifacts and destination guard

Treat all existing RQ1 artifacts as immutable: `backend/app/results/rq1/`, `rq1_posthoc/`, `rq1_audit/`, and `backend/app/data/generated/{prepared,splits,noisy,noisy_p3}/`. Capture a SHA-256 manifest of these files before implementation and compare it after verification. All new outputs must resolve under `backend/app/results/rq1_replication/` or `backend/app/data/generated_replication/`. Reuse the existing destination guard pattern and fail closed on any path resolving into a frozen destination. No shared implementation or frozen configuration is to be changed except where a separate, documented change is unavoidable; dataset-specific loading and key construction belong under `backend/app/experiments/rq1_replication/`, with config at `backend/app/configs/rq1_replication.yaml`.

## 11. Deviations

### Addendum A1 — expectations after the Stage 1 profile

**Date:** 2026-11-27  
**Timing:** Added after Stage 1 profile, before any experimental outcome.

These are expectations, not changes to the protocol, hypotheses, or analysis:

- Exact matching is expected to have precision about 1.0 and recall about `(1-p)^2` across the positive noise rates, subject to the pre-specified normalization sanity check.
- Fuzzy precision may be lower than in dataset A because the cluster sample contains about 3.7 times as many clean composite look-alike pairs per entity (193/306 versus 26/149).
- The fuzzy-versus-exact F1 crossover noise level may be higher than in dataset A and may be beyond 40%.
- The composite-versus-description performance gap may be larger than in dataset A.

Any later change to the committed protocol must be recorded below with the date, reason, affected item, and whether outcomes had been inspected. No experiment may begin until the plan and this addendum are committed.

