"""Run the committed RQ2 v2 protocol on the FDA NDC cohort."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from time import perf_counter

import pandas as pd
import yaml
from dotenv import load_dotenv

os.environ.setdefault("MPLCONFIGDIR", str(Path(__file__).resolve().parents[2] / "results/rq2_v2_ndc/.mplconfig"))

from src.common.config import load_config
from src.common.data.ndc_adapter import build_ndc_records, inject_ndc_noise, read_ndc
from src.common.data.schema import validate_frame
from src.common.data.splitting import apply_reference_partition
from src.common.encoding.bloom_filter import BloomFilterEncoder
from src.common.paths import app_dir
from src.common.seeding import make_rng
from src.rq2.collision_cohorts import Cohort, build_seed_partition, encoder_for_cell
from src.rq2.collision_linkage import cohort_tokens
from src.rq2.collision_v2_analysis import select_v2_validation
from src.rq2.collision_v2_artifacts import export_v2_csv, verify_v1_freeze
from src.rq2.collision_v2_config import V2Pilot, load_v2_protocol, research_root
from src.rq2.collision_v2_runs import (
    V2Runs,
    control_v2_cohorts,
    entity_overlap,
    evaluate_v2_cell,
    v2_control_passed,
    v2_exact_row,
)
from src.rq2.collision_v2_report import write_v2_run_artifacts

CONFIG = app_dir() / "configs/rq2_v2_ndc.yaml"
APP = app_dir()
ROOT = APP.parents[1]


def _load_config():
    settings = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    if settings.get("extends") != "rq2_collision_v2":
        raise ValueError("NDC config must inherit the frozen rq2_collision_v2 profile")
    base = load_v2_protocol()
    if tuple(settings.get("seeds", ())) != (10, 11, 12, 13, 14):
        raise ValueError("NDC confirmatory seeds must remain 10-14")
    dataset = settings["dataset"]
    cfg = replace(base, seeds=tuple(settings["seeds"]),
                  pilot=V2Pilot(int(dataset["pilot_seed"]), int(dataset["pilot_max_entities"])))
    if cfg.pilot.seed != 101 or cfg.pilot.max_entities != 60:
        raise ValueError("NDC correctness pilot must use seed 101 and at most 60 entities")
    return settings, cfg


def _ndc_keys(root: bytes, seed: int) -> tuple[bytes, bytes]:
    return tuple(hmac.digest(root, f"rq2:v2:ndc:{role}:{seed}".encode("ascii"), "sha256")
                 for role in ("bloom", "exact"))


def _fingerprints(bloom: bytes, exact: bytes) -> dict[str, str]:
    return {role: hashlib.sha256(key).hexdigest()[:12] for role, key in (("bloom", bloom), ("exact", exact))}


def _adapter_config(rq1):
    columns = replace(rq1.columns, record_id="record_id", entity_id="entity_id", description="description",
                      molecule="description", dosage="dosage", dosage_form="dosage_form", pack_size="pack_size")
    return replace(rq1, columns=columns)


def _safe_output(relative: str) -> Path:
    path = (APP / relative).resolve()
    if not path.is_relative_to(APP) or path == APP:
        raise ValueError(f"NDC output path must remain under {APP}: {relative}")
    return path


def _data_paths(settings):
    outputs = settings["output_paths"]
    return {name: _safe_output(value) for name, value in outputs.items()}


def _noise_name(seed: int, level: float, variant: str = "description") -> str:
    percent = int(round(level * 100))
    return f"{variant}_noise_{percent:02d}_seed{seed}.csv"


def _generate_inputs(base: pd.DataFrame, seeds: tuple[int, ...], paths: dict[str, Path]):
    prepared, noise_root = paths["prepared"], paths["noisy"]
    prepared.mkdir(parents=True, exist_ok=True)
    noise_root.mkdir(parents=True, exist_ok=True)
    base_path = prepared / "base_dataset.csv"
    base.to_csv(base_path, index=False)
    for seed in (*seeds, 101):
        levels = (0.0, 0.05, 0.15, 0.30) if seed != 101 else (0.15,)
        for level in levels:
            noisy, log = (base.copy(), pd.DataFrame()) if level == 0 else inject_ndc_noise(base, level, seed)
            destination = noise_root / _noise_name(seed, level)
            noisy.to_csv(destination, index=False)
            log.to_csv(destination.with_name(f"{destination.stem}_log.csv"), index=False)
        if seed != 101:
            noisy, log = inject_ndc_noise(base, 0.15, seed, all_fields=True)
            destination = noise_root / _noise_name(seed, 0.15, "all_fields")
            noisy.to_csv(destination, index=False)
            log.to_csv(destination.with_name(f"{destination.stem}_log.csv"), index=False)


def _read_variant(paths, seed, level, variant):
    if variant == "all_fields":
        path = paths["noisy"] / _noise_name(seed, level, variant)
    else:
        path = paths["noisy"] / _noise_name(seed, level)
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def _cohorts(base, noisy, rq1, cfg, seed, split, key):
    encoder = encoder_for_cell(rq1, cfg.controls.positive, key)
    rid, eid = rq1.columns.record_id, rq1.columns.entity_id
    # Reuse the shared identity and entity partition checks before tokenization.
    from src.common.data.loader import align_noisy_records

    record_ids = set(base[rid])
    noisy_sample = noisy.loc[noisy[rid].isin(record_ids)].copy()
    aligned = align_noisy_records(base, noisy_sample, rq1)
    partitioned = apply_reference_partition(aligned, split, rq1)
    cohorts = {}
    for name, frame in partitioned.items():
        parties = [0] * len(frame)
        order = make_rng(seed, f"rq2:pseudo-party:{name}").permutation(len(frame))
        for index in order[len(frame) // 2:]:
            parties[int(index)] = 1
        cohorts[name] = Cohort(frame, cohort_tokens(frame, rq1, cfg.field_set, encoder),
                               pd.Series(parties, dtype="int8").to_numpy())
    return cohorts, encoder


def _protocol_commit():
    paths = ["backend/app/configs/rq2_v2_ndc.yaml", "docs/RQ2_V2_NDC_PROTOCOL.md"]
    dirty = subprocess.check_output(["git", "status", "--porcelain", "--", *paths], cwd=ROOT, text=True)
    if dirty:
        raise ValueError("Commit the frozen NDC protocol and config before any NDC run")
    return subprocess.check_output(["git", "log", "-1", "--format=%H", "--", *paths], cwd=ROOT,
                                   text=True).strip()


def _env_metadata():
    freeze = subprocess.check_output([sys.executable, "-m", "pip", "freeze"])
    return {"interpreter": str(Path(sys.executable).resolve()), "python_version": sys.version.split()[0],
            "pip_freeze_sha256": hashlib.sha256(freeze).hexdigest()}


def _partition(base, rq1, cfg, seed, paths):
    split = build_seed_partition(base, rq1, cfg, seed)
    (paths["splits"] / f"split_seed{seed}.json").write_text(json.dumps(split, indent=2) + "\n",
                                                               encoding="utf-8")
    return split


def _pilot_subset(base, rq1, cfg, paths):
    eid = rq1.columns.entity_id
    entity_ids = sorted(base[eid].unique())
    selected = make_rng(cfg.pilot.seed, "rq2:v2:pilot-subset").choice(
        entity_ids, size=min(len(entity_ids), cfg.pilot.max_entities), replace=False)
    pilot_base = base.loc[base[eid].isin(selected)].copy()
    split = build_seed_partition(pilot_base, rq1, cfg, cfg.pilot.seed)
    (paths["splits"] / "split_seed101_pilot.json").write_text(json.dumps(split, indent=2) + "\n",
                                                                 encoding="utf-8")
    return pilot_base, split


def run_ndc(stage: str) -> Path:
    settings, cfg = _load_config()
    protocol_commit = _protocol_commit()
    frozen = verify_v1_freeze()
    frozen_v2 = {name: digest for name, digest in frozen.items()
                 if name.startswith("backend/app/results/rq2_v2/")}
    load_dotenv(ROOT / ".env", override=False)
    rq1 = _adapter_config(load_config("rq1"))
    paths = _data_paths(settings)
    result_root = paths["results"]
    destination = result_root / "pilot" if stage == "pilot" else result_root
    if (destination / "metadata.json").exists():
        raise FileExistsError(f"Refusing to overwrite existing NDC {stage} artifacts: {destination}")
    if stage == "main":
        pilot_metadata_path = result_root / "pilot/metadata.json"
        if not pilot_metadata_path.exists():
            raise ValueError("Run the NDC correctness pilot before the confirmatory run")
        pilot_meta = json.loads(pilot_metadata_path.read_text(encoding="utf-8"))
        if pilot_meta.get("protocol_commit") != protocol_commit:
            raise ValueError("NDC pilot protocol commit does not match the frozen protocol")

    raw_path = _safe_output(settings["dataset"]["raw_path"])
    raw_frame = read_ndc(str(raw_path))
    base, data_quality = build_ndc_records(raw_frame, seed=settings["dataset"]["build_seed"],
                                           n_entities=settings["dataset"]["n_entities"],
                                           cap=settings["dataset"]["max_records_per_entity"])
    validate_frame(base, rq1)
    if base.empty or base.entity_id.nunique() == 0:
        raise ValueError("NDC adapter produced an empty eligible cohort")
    paths["splits"].mkdir(parents=True, exist_ok=True)
    if stage == "pilot":
        _generate_inputs(base, cfg.seeds, paths)
    else:
        required = [paths["noisy"] / _noise_name(seed, level)
                    for seed in cfg.seeds for level in (0.0, 0.05, 0.15, 0.30)]
        required.extend(paths["noisy"] / _noise_name(seed, cfg.all_fields_noise, "all_fields")
                        for seed in cfg.seeds)
        missing = [str(path) for path in required if not path.is_file()]
        if missing:
            raise ValueError(f"Pilot did not pre-generate all frozen NDC noise variants: {missing[:3]}")

    secret = research_root(cfg, load_config("rq1").bloom.hmac_key)
    if stage == "main":
        pilot_meta = json.loads((result_root / "pilot/metadata.json").read_text(encoding="utf-8"))
        expected_pilot_fingerprint = _fingerprints(*_ndc_keys(secret, cfg.pilot.seed))
        if pilot_meta.get("key_fingerprints", {}).get(str(cfg.pilot.seed)) != expected_pilot_fingerprint:
            raise ValueError("NDC pilot and final run must use the same fixed research key")
    partitions = {seed: _partition(base, rq1, cfg, seed, paths) for seed in cfg.seeds}
    pilot_base, pilot_split = _pilot_subset(base, rq1, cfg, paths)
    overlaps = entity_overlap(partitions, cfg.pilot.seed, pilot_split)
    active = ({cfg.pilot.seed: (pilot_base, pilot_split)} if stage == "pilot"
              else {seed: (base, split) for seed, split in partitions.items()})
    keys, fingerprints, cohorts_by_seed, controls = {}, {}, {}, []
    for seed, (sample, split) in active.items():
        bloom, exact = _ndc_keys(secret, seed)
        keys[seed] = bloom, exact
        fingerprints[str(seed)] = _fingerprints(bloom, exact)
        noisy = _read_variant(paths, seed, cfg.primary_noise, "description")
        cohorts, encoder = _cohorts(sample, noisy, rq1, cfg, seed, split, bloom)
        cohorts_by_seed[seed] = cohorts
        controls.extend(control_v2_cohorts(cohorts, encoder, seed, cfg))
    controls = pd.DataFrame(controls)
    if not v2_control_passed(controls, cfg.controls):
        failure = destination / "failed_control_diagnostics"
        export_v2_csv("controls", controls, failure)
        raise ValueError(f"NDC controls failed before grid scoring; diagnostics: {failure}")

    results = V2Runs()
    started = perf_counter()
    for seed, cohorts in cohorts_by_seed.items():
        bloom, exact = keys[seed]
        for pair in cfg.grid:
            evaluate_v2_cell(results, cohorts, rq1, cfg, seed=seed, noise=cfg.primary_noise,
                             variant="description", pair=pair, key=bloom, histograms=(stage == "main"))
        results.exact_baseline.append(v2_exact_row(cohorts["test"], rq1, cfg, seed, exact))
    grid_seconds = perf_counter() - started

    selection = None
    if stage == "main":
        selection = select_v2_validation(pd.DataFrame(results.validation), cfg)
        recommended, extreme, _, _ = selection
        roles = tuple(dict.fromkeys((cfg.baseline, recommended, extreme)))
        for variant, level in (("description", 0.0), ("description", 0.05), ("description", 0.30),
                               ("all_fields", cfg.all_fields_noise)):
            for seed, split in partitions.items():
                bloom, _ = keys.get(seed, _ndc_keys(secret, seed))
                noisy = _read_variant(paths, seed, level, variant)
                cohorts, _encoder = _cohorts(base, noisy, rq1, cfg, seed, split, bloom)
                for pair in roles:
                    evaluate_v2_cell(results, cohorts, rq1, cfg, seed=seed, noise=level, variant=variant,
                                     pair=pair, key=bloom)

    metadata = {
        "protocol_commit": protocol_commit, "stage": stage, "dataset": "fda_ndc_directory",
        "config": {"seeds": list(cfg.seeds), "pilot_seed": cfg.pilot.seed, "pilot_max_entities": cfg.pilot.max_entities,
                   "split_fractions": list(cfg.split_fractions), "primary_noise": cfg.primary_noise,
                   "grid": [list(pair) for pair in cfg.grid], "baseline": list(cfg.baseline),
                   "kdf_label": "rq2:v2:ndc:{role}:{seed}"},
        "environment": _env_metadata(), "source": json.loads((APP / "data/raw/ndc_provenance.json").read_text()),
        "dataset_build": data_quality, "grid_seconds": grid_seconds,
        "key_fingerprints": fingerprints,
        "entity_counts": {str(seed): {name: len(ids) for name, ids in split.items()}
                          for seed, (_sample, split) in active.items()},
        "overlap_rows": len(overlaps), "frozen_v2_artifact_count": len(frozen_v2),
    }
    write_v2_run_artifacts(results, controls, overlaps, destination, cfg, metadata, selection)
    if stage == "pilot":
        pilot_file = destination / "summary_pilot.md"
        overlaps_table = pd.DataFrame(overlaps)
        overlap_rows = overlaps_table.loc[overlaps_table.scope.eq("pilot_to_test")]
        pilot_file.write_text("\n".join([
            "# RQ2 v2 NDC correctness pilot", "",
            f"Frozen protocol commit `{protocol_commit}`; separate pilot seed {cfg.pilot.seed}; "
            f"{len(pilot_base.entity_id.unique())} sampled entities.",
            f"Scored {len(results.per_run)} cells in {grid_seconds:.3f}s after controls passed.",
            "No confirmatory estimate or recommendation is produced by this pilot.", "",
            "## Pilot-to-final-test entity overlap", "",
            overlap_rows[["seed_b", "split_a", "entities_shared", "jaccard"]].to_markdown(index=False), "",
        ]), encoding="utf-8")
        pilot_file.replace(destination / "summary_pilot_ndc.md")
    else:
        recommendation = destination / "recommendation_v2.json"
        recommendation.replace(destination / "recommendation_ndc.json")
    current = verify_v1_freeze()
    if {name: digest for name, digest in current.items()
        if name.startswith("backend/app/results/rq2_v2/")} != frozen_v2:
        raise ValueError("Frozen v2 result hashes changed during the NDC run")
    return destination


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=("pilot", "main"), required=True)
    args = parser.parse_args(argv)
    print(run_ndc(args.stage), flush=True)


if __name__ == "__main__":
    main()
