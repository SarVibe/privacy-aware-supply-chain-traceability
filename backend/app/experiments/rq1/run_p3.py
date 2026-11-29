"""Run the post-hoc RQ1 40% noise extension with the frozen entity splits."""

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from experiments.rq1.build_p3_report import FROZEN, FUZZY, LEVEL, PER_NOISE, RETUNED, TITLE, build_report
from experiments.rq1.posthoc import post_hoc_destination
from experiments.rq1.rq1_methods import build_bloom_linker, build_exact_linkers
from experiments.rq1.run_rq1 import RAW_COLUMNS, TAU_COLUMNS, _record_test
from src.common.config import Config, load_config
from src.common.data.loader import align_noisy_records, load_noisy, noisy_csv_path, read_noisy_csv
from src.common.data.splitting import apply_split, load_split
from src.common.experiment.io import read_csv, write_csv
from src.common.experiment.runner import RunRecorder
from src.common.experiment_metadata import write_metadata
from src.common.linking.threshold import select_per_noise_tau, select_single_tau, threshold_values, tune_tau
from src.common.noise.typo_noise import inject_noise
from src.common.paths import app_dir, results_dir, splits_dir
from src.common.seeding import make_rng


def output_paths(cfg: Config, out_dir: Path | None, noise_out_dir: Path | None) -> tuple[Path, Path]:
    """Allow writes only under the two P3 trees, rejecting redirected paths."""
    app = app_dir()
    results_root = app / "results" / "rq1_posthoc" / "p3_noise40"
    noise_root = app / "data" / "generated" / "noisy_p3"
    paths = []
    for root, requested in ((results_root, out_dir), (noise_root, noise_out_dir)):
        path = root if requested is None else requested.absolute()
        if (
            not root.is_relative_to(app)
            or root.resolve() != root
            or not path.resolve().is_relative_to(root)
            or path.resolve() != path
        ):
            raise ValueError(f"P3 outputs must stay inside {root}")
        paths.append(path)
    return post_hoc_destination(cfg, paths[0]), paths[1]


def generate_noise(base: pd.DataFrame, cfg: Config, seed: int, level: float) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Use the RQ1 preparation generator and its original seed/purpose convention."""
    return inject_noise(
        base, level, cfg.noise_fields, cfg.typos_per_selected_record, make_rng(seed, f"noise_{level}"),
        record_id_column=cfg.columns.record_id, entity_id_column=cfg.columns.entity_id,
    )


def _verify_prior_noise(base: pd.DataFrame, cfg: Config, seeds: Sequence[int], scratch: Path) -> pd.DataFrame:
    checks = []
    for seed in seeds:
        for level in cfg.noise_levels:
            if level == 0:
                continue
            saved = noisy_csv_path(seed, level, cfg)
            for frame, suffix in zip(generate_noise(base, cfg, seed, level), ("", "_log"), strict=True):
                filename = f"{saved.stem}{suffix}.csv"
                regenerated = scratch / filename
                # Frozen preparation used pandas' native CSV newline on Windows.
                frame.to_csv(regenerated, index=False, lineterminator="\r\n")
                matches = regenerated.read_bytes() == saved.with_name(filename).read_bytes()
                if not matches:
                    raise ValueError(f"Noise regeneration differs for seed {seed}, {filename}")
                checks.append((seed, level, filename, matches))
    return pd.DataFrame(checks, columns=("seed", "noise_level", "file", "byte_identical"))


def _seed_run(
    base: pd.DataFrame, frozen: pd.DataFrame, cfg: Config, seed: int, seed_dir: Path,
    stage: Path, results: RunRecorder, tuning: RunRecorder,
) -> tuple[int, int, int]:
    noisy, log = generate_noise(base, cfg, seed, LEVEL)
    selected = log["record_id"].nunique()
    changed = noisy[cfg.columns.description].ne(base[cfg.columns.description]).sum()
    if selected != round(LEVEL * len(base)) or changed != selected or not log["n_typos"].isin((1, 2)).all():
        raise ValueError(f"Seed {seed} did not produce the required number of 40% edits")
    data = stage / "noise_40.csv"
    write_csv(noisy, data)
    write_csv(log, stage / "noise_40_log.csv")
    split = load_split(splits_dir(cfg) / f"split_seed{seed}.json")
    matched = align_noisy_records(base, read_noisy_csv(data, cfg), cfg)
    validation_40, test = apply_split(matched, split, cfg)
    validation = {
        level: apply_split(align_noisy_records(base, load_noisy(seed, level, cfg), cfg), split, cfg)[0]
        for level in cfg.noise_levels
    }
    validation[LEVEL] = validation_40
    if test.empty or any(frame.empty for frame in validation.values()):
        raise ValueError(f"Seed {seed} requires non-empty validation and test splits")
    grid = threshold_values(cfg.tau_grid)
    for field in cfg.field_sets:
        stored = frozen.loc[
            frozen.seed.eq(seed) & frozen.field_set.eq(field), ["noise_level", "tau"]
        ]
        if (
            sorted(stored.noise_level) != sorted(cfg.noise_levels)
            or stored.tau.nunique(dropna=False) != 1
            or stored.tau.iloc[0] not in grid
        ):
            raise ValueError(f"Expected one frozen single tau for seed {seed}, field set {field}")
        sweep = tune_tau(validation, grid, {"cfg": cfg, "field_set": field})
        for row in sweep.to_dict("records"):
            tuning.add({"seed": seed, "field_set": field, **row})
        policies = (
            (FROZEN, stored.tau.iloc[0]),
            (RETUNED, select_single_tau(sweep)),
            (PER_NOISE, select_per_noise_tau(sweep)[LEVEL]),
        )
        methods = (
            *((linker, "none", float("nan")) for linker in build_exact_linkers(cfg, field)),
            *((build_bloom_linker(cfg, field, tau), mode, tau) for mode, tau in policies),
        )
        _record_test(test, cfg, field, seed, LEVEL, methods, results)
    seed_dir.mkdir(parents=True, exist_ok=True)
    for filename in ("noise_40.csv", "noise_40_log.csv"):
        (stage / filename).replace(seed_dir / filename)
    return len(base), selected, int(changed)


def run_p3(
    cfg: Config, *, seeds: Sequence[int] | None = None, out_dir: Path | None = None,
    noise_out_dir: Path | None = None,
) -> Path:
    """Generate P3 datasets, verify older noise bytes, and evaluate 40% test records."""
    destination, noise_root = output_paths(cfg, out_dir, noise_out_dir)
    chosen = tuple(cfg.seeds if seeds is None else seeds)
    if not chosen or len(set(chosen)) != len(chosen) or not set(chosen) <= set(cfg.seeds):
        raise ValueError("Choose one or more unique configured seeds")
    if out_dir is None and chosen != tuple(cfg.seeds):
        tag = "_".join(map(str, chosen))
        destination, noise_root = output_paths(cfg, destination / f"seeds_{tag}", noise_out_dir)
    seed_dirs = {seed: noise_root / f"seed{seed}" for seed in chosen}
    for path in seed_dirs.values():
        output_paths(cfg, destination, path)
    if cfg.noise_fields != (cfg.columns.description,) or cfg.typos_per_selected_record != (1, 2):
        raise ValueError("P3 requires the frozen description-only, 1–2 typo noise model")

    frozen_path = results_dir(cfg, "rq1") / "raw_runs.csv"
    original = read_csv(frozen_path, round_trip=True)
    frozen = original.loc[
        original.method.eq(FUZZY) & original.split.eq("test") & original.tau_mode.eq("single")
    ]
    base = load_noisy(chosen[0], 0.0, cfg)
    results, tuning = RunRecorder(RAW_COLUMNS), RunRecorder(TAU_COLUMNS)
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination) as temp:
        stage = Path(temp)
        with TemporaryDirectory(dir=stage) as proof:
            checks = _verify_prior_noise(base, cfg, chosen, Path(proof))
        write_csv(checks, stage / "noise_regeneration.csv")
        counts = []
        for seed in chosen:
            counts.append((seed, *_seed_run(base, frozen, cfg, seed, seed_dirs[seed], stage, results, tuning)))
        runs = results.to_frame()
        write_csv(runs, stage / "raw_runs.csv")
        write_csv(tuning.to_frame(), stage / "tau_selection.csv")
        write_csv(
            pd.DataFrame(counts, columns=("seed", "n_records", "selected_records", "changed_records")),
            stage / "noise_counts.csv",
        )
        metadata_path = stage / "metadata.json"
        write_metadata(metadata_path, cfg, chosen, extra={
            "analysis": TITLE,
            "test_noise_level": LEVEL,
            "sensitivity_validation_levels": [*cfg.noise_levels, LEVEL],
            "frozen_tau_source": "results/rq1/raw_runs.csv (test / bloom_fuzzy / single, by seed and field set)",
            "split_source": "data/generated/splits/split_seed{seed}.json",
            "noise_rng_purpose": f"noise_{LEVEL}",
        })
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        del metadata["timestamp"]
        metadata_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        build_report(runs, original, chosen, stage)
        for path in stage.iterdir():
            path.replace(destination / path.name)
    return destination


def main(argv: Sequence[str] | None = None) -> None:
    """Run P3, optionally for a subset of the frozen seeds."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, nargs="+")
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--noise-out-dir", type=Path)
    args = parser.parse_args(argv)
    try:
        destination = run_p3(
            load_config("rq1"), seeds=args.seeds, out_dir=args.out_dir, noise_out_dir=args.noise_out_dir,
        )
    except ValueError as exc:
        parser.error(str(exc))
    print(f"{TITLE} written to {destination}")


if __name__ == "__main__":
    main()
