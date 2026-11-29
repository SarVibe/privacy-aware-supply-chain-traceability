"""Independently reconstruct P3 links and score unordered test-record pairs."""

import csv
import json
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Hashable
from functools import cache
from hashlib import sha256
from hmac import digest
from itertools import combinations
from pathlib import Path
from statistics import mean

import yaml

APP = Path(__file__).resolve().parents[2]
SEEDS = (0, 4, 9)


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def _normalize(value: str) -> str:
    while True:
        clean = "".join(
            c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalpha() or c.isdigit()
        )
        if value == clean:
            return clean
        value = clean


def _encoder(bloom: dict) -> Callable[[str], int]:
    key = bytes.fromhex(bloom["hmac_key"])
    q = bloom["q"]
    pad = bloom["pad_char"] * (q - 1)

    @cache
    def gram_mask(gram: str) -> int:
        positions = {
            int.from_bytes(digest(key, f"{index}:{gram}".encode(), "sha256")[:4], "big") % bloom["l"]
            for index in range(bloom["k"])
        }
        return sum(1 << position for position in positions)

    @cache
    def bloom_mask(text: str) -> int:
        if not text:
            return 0
        padded = pad + text + pad
        bits = 0
        for offset in range(len(padded) - q + 1):
            bits |= gram_mask(padded[offset:offset + q])
        return bits

    return bloom_mask


def _fuzzy_clusters(bits: list[int], tau: float) -> list[int]:
    labels = list(range(len(bits)))

    def root(index: int) -> int:
        while index != labels[index]:
            labels[index] = labels[labels[index]]
            index = labels[index]
        return index

    sizes = [mask.bit_count() for mask in bits]
    for left, right in combinations(range(len(bits)), 2):
        total = sizes[left] + sizes[right]
        if total and 2 * (bits[left] & bits[right]).bit_count() / total >= tau:
            labels[root(right)] = root(left)
    return [root(i) for i in range(len(bits))]


def _metrics(truth: list[str], labels: list[Hashable]) -> dict[str, float]:
    tp = true_pairs = predicted_pairs = 0
    for (entity_a, label_a), (entity_b, label_b) in combinations(zip(truth, labels, strict=True), 2):
        same_entity, same_label = entity_a == entity_b, label_a == label_b
        true_pairs += same_entity
        predicted_pairs += same_label
        tp += same_entity and same_label
    clusters = defaultdict(list)
    for entity, label in zip(truth, labels, strict=True):
        clusters[entity].append(label)
    precision = tp / predicted_pairs if predicted_pairs else float(not true_pairs)
    recall = tp / true_pairs if true_pairs else 1.0
    return {
        "precision": precision,
        "recall": recall,
        "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
        "fragmentation_rate": mean(len(set(group)) for group in clusters.values() if len(group) >= 2),
    }


def main() -> None:
    """Verify both field sets, both exact methods and all fuzzy cutoff policies."""
    base = yaml.safe_load((APP / "configs/base.yaml").read_text(encoding="utf-8"))
    encode = _encoder(base["bloom"])
    columns = base["columns"]
    paths = base["paths"]
    p3 = APP / paths["results"] / "rq1_posthoc" / "p3_noise40"
    noise = APP / Path(paths["noisy"]).with_name("noisy_p3")
    raw = _rows(p3 / "raw_runs.csv")
    checks = []
    for seed in SEEDS:
        split = json.loads((APP / paths["splits"] / f"split_seed{seed}.json").read_text(encoding="utf-8"))
        entities = set(split["test"])
        records = [
            row for row in _rows(noise / f"seed{seed}" / "noise_40.csv") if row[columns["entity_id"]] in entities
        ]
        truth = [row[columns["entity_id"]] for row in records]
        for field in ("description", "composite"):
            fields = ("description",) if field == "description" else ("description", "dosage", "dosage_form", "pack_size")
            parts = [[row[columns[name]] for name in fields] for row in records]
            encoded = [encode("|".join(map(_normalize, row))) for row in parts]
            expected = [r for r in raw if int(r["seed"]) == seed and r["field_set"] == field]
            if {(r["method"], r["tau_mode"]) for r in expected} != {
                ("raw_exact", "none"), ("normalized_exact", "none"),
                ("bloom_fuzzy", "frozen_single"), ("bloom_fuzzy", "sensitivity_single"),
                ("bloom_fuzzy", "sensitivity_per_noise"),
            } or len(expected) != 5:
                raise ValueError(f"Unexpected P3 rows for seed {seed}, {field}")
            for run in expected:
                method = run["method"]
                if method == "bloom_fuzzy":
                    labels = _fuzzy_clusters(encoded, float(run["tau"]))
                else:
                    texts = parts if method == "raw_exact" else [list(map(_normalize, row)) for row in parts]
                    labels = [sha256("|".join(row).encode()).digest() for row in texts]
                scores = _metrics(truth, labels)
                checks.append({
                    "seed": seed, "field_set": field, "method": method, "tau_mode": run["tau_mode"],
                    **{metric: abs(value - float(run[metric])) for metric, value in scores.items()},
                })
    metrics = ("precision", "recall", "f1", "fragmentation_rate")
    maxima = {metric: max(row[metric] for row in checks) for metric in metrics}
    if max(maxima.values()) > 1e-12:
        raise ValueError(f"P3 metric verification failed: {maxima}")
    print(json.dumps({"rows_checked": len(checks), "max_absolute_differences": maxima}, indent=2))


if __name__ == "__main__":
    main()
