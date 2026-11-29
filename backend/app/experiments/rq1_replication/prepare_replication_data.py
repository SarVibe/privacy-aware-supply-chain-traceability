"""Copy and profile the fixed dataset-B samples without noise or matchers."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from src.common.config import Config, load_config
from src.common.encoding.bloom_filter import BloomFilterEncoder
from src.common.paths import app_dir, prepared_dir
from src.common.preprocessing.field_builder import build_field_strings
from src.common.similarity.dice import compute_similar_pairs

from experiments.rq1_replication.dataset import _guard_output, build_records, copy_source_read_only, read_product

BASE_FILENAME = "base_dataset.csv"


def _clean_sample(frame: pd.DataFrame, cfg: Config) -> pd.DataFrame:
    """Keep the stable shared record schema and one row per record."""
    columns = cfg.columns
    result = frame.loc[:, list(columns.text) + [columns.record_id, columns.entity_id]].copy()
    result = result[[columns.record_id, columns.entity_id, *columns.text]]
    if result[columns.record_id].duplicated().any():
        raise ValueError("Sample contains duplicate record IDs")
    return result.reset_index(drop=True)


def _profile_pairs(frame: pd.DataFrame, cfg: Config, field_set: str) -> pd.DataFrame:
    """Count distinct entity pairs whose shared Bloom Dice reaches 0.92."""
    eid = cfg.columns.entity_id
    representatives = frame.drop_duplicates(eid, keep="first").reset_index(drop=True)
    values = build_field_strings(representatives.drop(columns=eid), field_set, cfg, normalize=True)
    bloom = cfg.bloom
    encoder = BloomFilterEncoder(bloom.l, bloom.k, bloom.q, bytes.fromhex(bloom.hmac_key), bloom.pad_char)
    bits = encoder.encode_many(values.to_list())
    i, j, similarity = compute_similar_pairs(bits, 0.92)
    return pd.DataFrame({
        "entity_a": representatives.iloc[i][eid].to_numpy(),
        "entity_b": representatives.iloc[j][eid].to_numpy(),
        "dice": similarity,
        "field_set": field_set,
    })


def _exact_composite_collisions(frame: pd.DataFrame, cfg: Config) -> pd.DataFrame:
    """List entity pairs sharing an identical normalized composite string."""
    eid = cfg.columns.entity_id
    representatives = frame.drop_duplicates(eid, keep="first").reset_index(drop=True)
    values = build_field_strings(representatives, "composite", cfg, normalize=True).to_numpy()
    pairs: list[tuple[str, str, str]] = []
    grouped: dict[str, set[str]] = {}
    for entity, value in zip(representatives[eid], values, strict=True):
        grouped.setdefault(value, set()).add(entity)
    for value, entities in grouped.items():
        ordered = sorted(entities)
        if len(ordered) > 1:
            pairs.extend((ordered[i], ordered[j], value) for i in range(len(ordered)) for j in range(i + 1, len(ordered)))
    return pd.DataFrame(pairs, columns=("entity_a", "entity_b", "normalized_composite"))


def _write_csv(frame: pd.DataFrame, path: Path, allowed: Path) -> None:
    """Write an artifact only beneath a guarded replication root."""
    destination = _guard_output(path, allowed)
    destination.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(destination, index=False)


def prepare(cfg: Config) -> dict[str, object]:
    """Build the fixed cluster sample and uniform profile sample."""
    raw_path = copy_source_read_only()
    raw = read_product(raw_path)
    cluster_internal, extra = build_records(raw, cfg)
    uniform_internal = extra.pop("uniform_dataset")
    cluster = _clean_sample(cluster_internal, cfg)
    uniform = _clean_sample(uniform_internal, cfg)

    cluster_desc = _profile_pairs(cluster, cfg, "description")
    cluster_composite = _profile_pairs(cluster, cfg, "composite")
    uniform_desc = _profile_pairs(uniform, cfg, "description")
    uniform_composite = _profile_pairs(uniform, cfg, "composite")
    exact_collisions = _exact_composite_collisions(cluster, cfg)
    quality = {
        **extra,
        "cluster_sample_lookalike_pairs_description_dice_ge_0_92": len(cluster_desc),
        "cluster_sample_lookalike_pairs_composite_dice_ge_0_92": len(cluster_composite),
        "uniform_sample_lookalike_pairs_description_dice_ge_0_92": len(uniform_desc),
        "uniform_sample_lookalike_pairs_composite_dice_ge_0_92": len(uniform_composite),
        "cluster_sample_exact_normalized_composite_collision_pairs": len(exact_collisions),
        "cluster_sample_difficulty_label": "low-difficulty sample" if len(cluster_composite) < 5 else "not low-difficulty sample",
        "lookalike_profile": "max entity-representative Bloom Dice per distinct entity pair, threshold >= 0.92",
        "raw_encoding": "cp1252",
        "noise_generated": False,
        "matchers_run": False,
    }

    generated_root = app_dir() / "data/generated_replication"
    _guard_output(generated_root / BASE_FILENAME, generated_root)
    prepared_root = prepared_dir(cfg, create=True)
    _write_csv(cluster, prepared_root / BASE_FILENAME, generated_root)
    _write_csv(cluster_internal.loc[:, [cfg.columns.record_id, cfg.columns.entity_id]].drop_duplicates(),
               prepared_root / "entity_map.csv", generated_root)
    _write_csv(uniform, generated_root / "profile/uniform_300_entity_sample.csv", generated_root)

    results_root = app_dir() / "results/rq1_replication"
    _guard_output(results_root / "data_quality.json", results_root)
    results_root.mkdir(parents=True, exist_ok=True)
    for name, table in (
        ("lookalikes_cluster_description.csv", cluster_desc),
        ("lookalikes_cluster_composite.csv", cluster_composite),
        ("lookalikes_uniform_description.csv", uniform_desc),
        ("lookalikes_uniform_composite.csv", uniform_composite),
        ("exact_composite_collision_pairs.csv", exact_collisions),
    ):
        _write_csv(table, results_root / name, results_root)
    quality_path = _guard_output(results_root / "data_quality.json", results_root)
    quality_path.write_text(json.dumps(quality, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return quality


def main(argv: list[str] | None = None) -> None:
    """Prepare the replication samples and print their pre-experiment profile."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args(argv)
    cfg = load_config("rq1_replication")
    quality = prepare(cfg)
    print(json.dumps(quality, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
