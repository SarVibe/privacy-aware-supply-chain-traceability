"""Read product listings and construct dataset-B-specific entity records."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pandas as pd
from pandas import DataFrame

from src.common.config import Config
from src.common.paths import app_dir

SOURCE_FIELDS = (
    "PROPRIETARYNAME",
    "PROPRIETARYNAMESUFFIX",
    "NONPROPRIETARYNAME",
    "DOSAGEFORMNAME",
    "ROUTENAME",
    "ACTIVE_NUMERATOR_STRENGTH",
    "ACTIVE_INGRED_UNIT",
)
TEXT_FIELDS = (
    "PROPRIETARYNAME",
    "PROPRIETARYNAMESUFFIX",
    "NONPROPRIETARYNAME",
    "SUBSTANCENAME",
    "ACTIVE_NUMERATOR_STRENGTH",
    "ACTIVE_INGRED_UNIT",
    "DOSAGEFORMNAME",
    "ROUTENAME",
)
ENTITY_GROUP_LIMIT = 50
SAMPLE_ENTITY_TARGET = 300
SAMPLE_SEED = 20261127
SAMPLE_PURPOSE = "rq1_replication_entity_sample"
UNIFORM_SAMPLE_PURPOSE = "rq1_replication_uniform_entity_comparison"
FIELD_SEPARATOR = "|"


def _guard_output(path: Path, allowed_root: Path) -> Path:
    """Require an output path inside its replication-specific destination."""
    app = app_dir().resolve()
    allowed = allowed_root.resolve()
    resolved = path.resolve()
    if not allowed.is_relative_to(app) or resolved == allowed or not resolved.is_relative_to(allowed):
        raise ValueError(f"Output must be a child of {allowed}")
    frozen = (
        app / "results/rq1",
        app / "results/rq1_posthoc",
        app / "results/rq1_audit",
        app / "data/generated/prepared",
        app / "data/generated/splits",
        app / "data/generated/noisy",
        app / "data/generated/noisy_p3",
        app / "data/raw",
    )
    if any(resolved.is_relative_to(item) or item.is_relative_to(resolved) for item in frozen):
        raise ValueError(f"Refusing to write to or shadow a frozen destination: {resolved}")
    return resolved


def copy_source_read_only() -> Path:
    """Copy the original product file once; never write to the source path."""
    app = app_dir()
    source = (app / "data/raw/product.txt").resolve()
    raw_root = (app / "data/raw_replication").resolve()
    destination = _guard_output(raw_root / "product.txt", raw_root)
    if not source.is_file():
        raise FileNotFoundError(source)
    source_hash = hashlib.sha256(source.read_bytes()).digest()
    if destination.exists():
        if hashlib.sha256(destination.read_bytes()).digest() != source_hash:
            raise ValueError("Existing replication copy differs from the read-only source")
        return destination
    raw_root.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    if hashlib.sha256(destination.read_bytes()).digest() != source_hash:
        destination.unlink(missing_ok=True)
        raise IOError("Copied source failed SHA-256 verification")
    return destination


def read_product(path: Path) -> DataFrame:
    """Read the tab-separated product listing as cp1252 text with empty strings."""
    frame = pd.read_csv(path, sep="\t", encoding="cp1252", dtype=str, keep_default_na=False)
    missing = sorted(set((*SOURCE_FIELDS, *TEXT_FIELDS, "PRODUCTID")) - set(frame.columns))
    if missing:
        raise ValueError(f"Product listing is missing required columns: {', '.join(missing)}")
    if frame.empty:
        raise ValueError("Product listing contains no rows")
    frame = frame.fillna("")
    for column in set((*SOURCE_FIELDS, *TEXT_FIELDS)):
        frame[column] = frame[column].astype(str).str.strip().str.casefold()
    frame["PRODUCTID"] = frame["PRODUCTID"].astype(str).str.strip()
    if frame["PRODUCTID"].eq("").any() or not frame["PRODUCTID"].is_unique:
        raise ValueError("PRODUCTID must be non-empty and unique")
    return frame


def entity_key(row: pd.Series) -> tuple[str, ...]:
    """Return the canonical seven-column clinical signature."""
    return tuple(row[field] for field in SOURCE_FIELDS)


def stable_entity_id(key: tuple[str, ...]) -> str:
    """Encode a clinical signature as a stable, non-reversible label."""
    payload = json.dumps(key, ensure_ascii=False, separators=(",", ":"))
    return "E" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]


def _join_nonempty(parts: tuple[str, ...]) -> str:
    return FIELD_SEPARATOR.join(value for value in parts if value)


def build_records(frame: DataFrame, cfg: Config) -> tuple[DataFrame, dict[str, object]]:
    """Apply entity eligibility, deterministic cap, and both fixed sample rules."""
    grouped: dict[tuple[str, ...], list[int]] = {}
    group_rows: dict[str, list[tuple[str, ...]]] = {}
    for index, row in frame.iterrows():
        key = entity_key(row)
        grouped.setdefault(key, []).append(index)
    eligible = {key: indices for key, indices in grouped.items() if len(indices) >= 2}
    singleton_rows = sum(len(indices) for key, indices in grouped.items() if len(indices) == 1)

    capped: dict[tuple[str, ...], list[int]] = {}
    cap_removed = 0
    for key, indices in eligible.items():
        ordered = sorted(indices, key=lambda i: frame.at[i, "PRODUCTID"])
        keep = ordered[: cfg.max_records_per_entity]
        capped[key] = keep
        cap_removed += len(ordered) - len(keep)

    for key in capped:
        ingredient = key[2]
        group_rows.setdefault(ingredient, []).append(key)
    excluded_groups = {name: keys for name, keys in group_rows.items() if len(keys) > ENTITY_GROUP_LIMIT}
    candidate_groups = {name: keys for name, keys in group_rows.items() if len(keys) <= ENTITY_GROUP_LIMIT}
    excluded_large_entities = sum(map(len, excluded_groups.values()))
    excluded_large_rows = sum(len(capped[key]) for keys in excluded_groups.values() for key in keys)
    candidate_rows = sum(len(capped[key]) for keys in candidate_groups.values() for key in keys)

    from src.common.seeding import make_rng

    group_names = sorted(candidate_groups)
    order = make_rng(SAMPLE_SEED, SAMPLE_PURPOSE).permutation(len(group_names))
    chosen_keys: list[tuple[str, ...]] = []
    chosen_groups: list[str] = []
    for position in order:
        name = group_names[int(position)]
        chosen_groups.append(name)
        chosen_keys.extend(candidate_groups[name])
        if len(chosen_keys) >= SAMPLE_ENTITY_TARGET:
            break

    all_eligible_keys = sorted(eligible, key=lambda key: stable_entity_id(key))
    uniform_rng = make_rng(SAMPLE_SEED, UNIFORM_SAMPLE_PURPOSE)
    uniform_indices = uniform_rng.choice(
        len(all_eligible_keys), size=min(SAMPLE_ENTITY_TARGET, len(all_eligible_keys)), replace=False
    )
    uniform_keys = [all_eligible_keys[int(i)] for i in uniform_indices]

    def make_sample(keys: list[tuple[str, ...]]) -> DataFrame:
        selected: list[dict[str, str]] = []
        for key in keys:
            for index in capped[key]:
                row = frame.loc[index]
                prop, suffix, nonprop = (row[name] for name in SOURCE_FIELDS[:3])
                description = _join_nonempty((prop, suffix, nonprop))
                fallback = not description
                if fallback:
                    description = row["SUBSTANCENAME"]
                strength_and_unit = _join_nonempty((row["ACTIVE_NUMERATOR_STRENGTH"], row["ACTIVE_INGRED_UNIT"]))
                selected.append({
                    cfg.columns.record_id: row["PRODUCTID"],
                    cfg.columns.entity_id: stable_entity_id(key),
                    cfg.columns.description: description,
                    cfg.columns.molecule: row["NONPROPRIETARYNAME"],
                    cfg.columns.dosage: strength_and_unit,
                    cfg.columns.dosage_form: row["DOSAGEFORMNAME"],
                    cfg.columns.pack_size: row["ROUTENAME"],
                    "_source_substance": row["SUBSTANCENAME"],
                    "_fallback_used": "1" if fallback else "0",
                    **{f"_source_{name}": row[name] for name in SOURCE_FIELDS},
                })
        return DataFrame(selected)

    sampled = make_sample(chosen_keys)
    uniform = make_sample(uniform_keys)
    if sampled.empty or uniform.empty:
        raise ValueError("Sampling produced an empty dataset")
    entity_counts = sampled[cfg.columns.entity_id].value_counts()
    eligible_rows = sum(len(indices) for indices in eligible.values())
    stats: dict[str, object] = {
        "raw_rows": len(frame),
        "raw_entities": len(grouped),
        "singleton_entities_removed": len(grouped) - len(eligible),
        "singleton_rows_removed": singleton_rows,
        "eligible_entities_before_cap": len(eligible),
        "rows_removed_by_20_record_cap": cap_removed,
        "eligible_rows_after_cap": eligible_rows - cap_removed,
        "ingredient_group_count_before_group_cap": len(group_rows),
        "ingredient_groups_over_50": len(excluded_groups),
        "entities_excluded_by_ingredient_group_cap": excluded_large_entities,
        "rows_excluded_by_ingredient_group_cap": excluded_large_rows,
        "candidate_entities_after_group_cap": sum(map(len, candidate_groups.values())),
        "candidate_rows_after_group_cap": candidate_rows,
        "cluster_sample_groups": len(chosen_groups),
        "cluster_sample_entities": int(sampled[cfg.columns.entity_id].nunique()),
        "cluster_sample_records": len(sampled),
        "cluster_entities_excluded_by_sampling": sum(map(len, candidate_groups.values())) - len(chosen_keys),
        "cluster_rows_excluded_by_sampling": candidate_rows - len(sampled),
        "cluster_records_per_entity": _distribution(entity_counts),
        "uniform_sample_groups": int(uniform.groupby("_source_NONPROPRIETARYNAME")[cfg.columns.entity_id].nunique().gt(0).sum()),
        "uniform_sample_entities": int(uniform[cfg.columns.entity_id].nunique()),
        "uniform_sample_records": len(uniform),
        "uniform_records_per_entity": _distribution(uniform[cfg.columns.entity_id].value_counts()),
        "fallback_to_substancename_cluster_rows": int(sampled["_fallback_used"].eq("1").sum()),
        "cluster_empty_matching_text_rows": int(sampled[cfg.columns.description].eq("").sum()),
        "cluster_missing_key_and_composite_source_fields": {
            field: int(sampled[f"_source_{field}"].eq("").sum()) for field in SOURCE_FIELDS
        },
        "cluster_missing_source_substance": int(sampled["_source_substance"].eq("").sum()),
        "uniform_fallback_to_substancename_rows": int(uniform["_fallback_used"].eq("1").sum()),
        "uniform_empty_matching_text_rows": int(uniform[cfg.columns.description].eq("").sum()),
        "uniform_missing_key_and_composite_source_fields": {
            field: int(uniform[f"_source_{field}"].eq("").sum()) for field in SOURCE_FIELDS
        },
        "sample_seed": SAMPLE_SEED,
        "sample_purpose": SAMPLE_PURPOSE,
        "uniform_sample_purpose": UNIFORM_SAMPLE_PURPOSE,
        "entity_group_limit": ENTITY_GROUP_LIMIT,
    }
    return sampled, {**stats, "uniform_dataset": uniform}


def _distribution(counts: pd.Series) -> dict[str, float | int]:
    """Summarize records per entity with fixed linear quantiles."""
    values = counts.to_numpy(dtype="int64")
    return {
        "min": int(values.min()),
        "p25": float(pd.Series(values).quantile(0.25)),
        "median": float(pd.Series(values).median()),
        "mean": float(values.mean()),
        "p75": float(pd.Series(values).quantile(0.75)),
        "max": int(values.max()),
    }
