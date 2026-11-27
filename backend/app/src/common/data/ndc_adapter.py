"""Build the frozen RQ2 NDC product-listing cohort."""

from __future__ import annotations

import hashlib
import json
import re

import pandas as pd
from pandas import DataFrame

from src.common.noise.typo_noise import inject_noise
from src.common.preprocessing.normalizer import normalize
from src.common.seeding import make_rng

REQUIRED = (
    "PRODUCTID", "PRODUCTNDC", "PROPRIETARYNAME", "NONPROPRIETARYNAME",
    "DOSAGEFORMNAME", "LABELERNAME", "SUBSTANCENAME",
    "ACTIVE_NUMERATOR_STRENGTH", "ACTIVE_INGRED_UNIT", "NDC_EXCLUDE_FLAG",
)
SEPARATOR = "|"
BUILD_SEED = 20261128
ENTITY_TARGET = 300
ENTITY_PURPOSE = "rq2_v2_ndc_entity_sample"
CAP_PURPOSE = "rq1_replication_entity_cap"
_SPLIT = re.compile(r"\s*;\s*")


def _parts(value: object) -> list[str]:
    return [normalize(part) for part in _SPLIT.split(str(value)) if normalize(part)]


def _ingredients(row: pd.Series) -> tuple[tuple[str, str, str], ...] | None:
    substances = _parts(row["SUBSTANCENAME"])
    strengths = _parts(row["ACTIVE_NUMERATOR_STRENGTH"])
    units = _parts(row["ACTIVE_INGRED_UNIT"])
    if not substances or len(substances) != len(strengths) or len(substances) != len(units):
        return None
    return tuple(sorted(zip(substances, strengths, units, strict=True)))


def read_ndc(path: str) -> DataFrame:
    frame = pd.read_csv(path, sep="\t", encoding="cp1252", dtype=str, keep_default_na=False)
    missing = sorted(set(REQUIRED) - set(frame.columns))
    if missing:
        raise ValueError(f"NDC file missing columns: {missing}")
    if not frame["PRODUCTID"].str.strip().is_unique or frame["PRODUCTID"].str.strip().eq("").any():
        raise ValueError("PRODUCTID must be unique and non-empty")
    return frame


def build_ndc_records(source: DataFrame, *, seed: int = BUILD_SEED, n_entities: int = ENTITY_TARGET,
                      cap: int = 20) -> tuple[DataFrame, dict[str, object]]:
    """Filter, canonicalize and stratify-sample eligible entity groups."""
    frame = source.copy().fillna("")
    initial = len(frame)
    excluded = frame["NDC_EXCLUDE_FLAG"].str.strip().str.upper().eq("Y")
    frame = frame.loc[~excluded].copy()
    missing_cols = ("SUBSTANCENAME", "ACTIVE_NUMERATOR_STRENGTH", "ACTIVE_INGRED_UNIT", "DOSAGEFORMNAME")
    present = frame.loc[:, list(missing_cols)].apply(lambda col: col.map(lambda x: bool(str(x).strip()))).all(axis=1)
    dropped_missing = int((~present).sum())
    frame = frame.loc[present].copy()
    keys: dict[object, tuple[tuple[str, str, str], ...]] = {}
    mismatch = 0
    for idx, row in frame.iterrows():
        value = _ingredients(row)
        if value is None:
            mismatch += 1
        else:
            keys[idx] = value
    frame = frame.loc[list(keys)].copy()
    grouped: dict[tuple[object, ...], list[object]] = {}
    labels: dict[tuple[object, ...], set[str]] = {}
    for idx, row in frame.iterrows():
        key = (keys[idx], normalize(row["DOSAGEFORMNAME"]))
        grouped.setdefault(key, []).append(idx)
        labels.setdefault(key, set()).add(normalize(row["LABELERNAME"]))
    eligible = {key: ix for key, ix in grouped.items() if len(ix) >= 2 and len(labels[key] - {""}) >= 2}
    cap_dropped = 0
    capped: dict[tuple[object, ...], list[object]] = {}
    for key, indices in eligible.items():
        ordered = sorted(indices, key=lambda i: frame.at[i, "PRODUCTID"])
        if len(ordered) > cap:
            rng = make_rng(seed, f"{CAP_PURPOSE}:{hashlib.sha256(repr(key).encode()).hexdigest()}")
            positions = sorted(rng.choice(len(ordered), cap, replace=False).tolist())
            cap_dropped += len(ordered) - cap
            ordered = [ordered[i] for i in positions]
        capped[key] = ordered
    buckets: dict[str, list[tuple[object, ...]]] = {"2-5": [], "6-20": [], ">20 capped": []}
    for key, ix in capped.items():
        original_n = len(eligible[key])
        bucket = "2-5" if original_n <= 5 else "6-20" if original_n <= 20 else ">20 capped"
        buckets[bucket].append(key)
    chosen: list[tuple[object, ...]] = []
    rng = make_rng(seed, ENTITY_PURPOSE)
    # Allocate proportionally to available bucket sizes using largest remainder.
    total = sum(map(len, buckets.values()))
    quotas = {name: (min(len(values), n_entities * len(values) / total) if total else 0) for name, values in buckets.items()}
    allocation = {name: int(q) for name, q in quotas.items()}
    remaining = min(n_entities, total) - sum(allocation.values())
    for name in sorted(buckets, key=lambda n: (-(quotas[n] - allocation[n]), n)):
        if remaining and allocation[name] < len(buckets[name]):
            allocation[name] += 1
            remaining -= 1
    for name, values in buckets.items():
        perm = rng.permutation(len(values))
        chosen.extend(values[int(i)] for i in perm[:allocation[name]])
    rows = []
    for key in chosen:
        eid = "E" + hashlib.sha256(json.dumps(key, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()[:20]
        for idx in capped[key]:
            row = frame.loc[idx]
            description = normalize(" ".join(x for x in (row["PROPRIETARYNAME"], row["NONPROPRIETARYNAME"]) if str(x).strip()))
            # The clinical substance signature is retained for truth only; encoded text
            # includes strength and unit, never the entity key or labeler.
            ingredient_text = normalize(";".join("".join(pair[1:]) for pair in key[0]))
            rows.append({"record_id": row["PRODUCTID"].strip(), "entity_id": eid,
                         "description": description, "dosage": ingredient_text,
                         "dosage_form": normalize(row["DOSAGEFORMNAME"]), "pack_size": "",
                         "labeler": row["LABELERNAME"].strip(), "_truth_key": repr(key)})
    result = DataFrame(rows, columns=("record_id", "entity_id", "description", "dosage", "dosage_form",
                                     "pack_size", "labeler", "_truth_key"))
    result["composite"] = (result.apply(lambda r: SEPARATOR.join((r.description, r.dosage, r.dosage_form, "")), axis=1)
                           if len(result) else pd.Series(dtype=object))
    # Q and |U| are computed downstream from the shared encoder tokens.
    counts = result.entity_id.value_counts() if not result.empty else pd.Series(dtype=int)
    identical = result.groupby("entity_id").description.nunique() if not result.empty else pd.Series(dtype=int)
    report = {"raw_records": initial, "excluded_flag_rows": int(excluded.sum()), "missing_required_rows": dropped_missing,
              "ingredient_count_mismatch_rows": mismatch, "eligible_entities": len(eligible),
              "singleton_or_single_labeler_entities_dropped": len(grouped)-len(eligible),
              "records_removed_by_cap": cap_dropped, "sampled_entities": len(chosen), "sampled_records": len(result),
              "entity_bucket_counts": {k: len(v) for k,v in buckets.items()}, "sample_bucket_counts": {k: allocation[k] for k in buckets},
              "record_distribution": {"min": int(counts.min()) if len(counts) else 0, "median": float(counts.median()) if len(counts) else 0,
                                     "mean": float(counts.mean()) if len(counts) else 0,
                                     "p25": float(counts.quantile(0.25)) if len(counts) else 0,
                                     "p75": float(counts.quantile(0.75)) if len(counts) else 0,
                                     "max": int(counts.max()) if len(counts) else 0},
              "distinct_labelers": int(result.labeler.nunique()) if len(result) else 0,
              "identical_description_entity_fraction": float(identical.eq(1).mean()) if len(identical) else 0.0,
              "build_seed": seed, "entity_target": n_entities, "cap": cap}
    return result, report


def inject_ndc_noise(frame: DataFrame, noise_level: float, seed: int, *, all_fields: bool = False):
    """Use the common RQ1 generator unchanged on the requested fields."""
    fields = ("description", "dosage", "dosage_form", "pack_size") if all_fields else ("description",)
    noisy, log = inject_noise(frame, noise_level, fields, (1, 2), make_rng(seed, f"noise_{noise_level}"),
                              record_id_column="record_id", entity_id_column="entity_id")
    return noisy, log
