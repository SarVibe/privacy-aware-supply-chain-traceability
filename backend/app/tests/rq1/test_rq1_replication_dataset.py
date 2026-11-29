"""Tests for product-dataset decoding and clinical-signature construction."""

import csv

import pandas as pd

from experiments.rq1_replication.dataset import (
    SOURCE_FIELDS,
    build_records,
    entity_key,
    read_product,
    stable_entity_id,
)
from src.common.config import load_config


def _product_row(
    product_id: str,
    *,
    proprietary: str,
    suffix: str = "",
    nonproprietary: str = "aspirin",
    dosage_form: str = "TABLET",
    route: str = "ORAL",
    strength: str = "10",
    unit: str = "mg",
    substance: str = "ASPIRIN",
) -> dict[str, str]:
    return {
        "PRODUCTID": product_id,
        "PROPRIETARYNAME": proprietary,
        "PROPRIETARYNAMESUFFIX": suffix,
        "NONPROPRIETARYNAME": nonproprietary,
        "DOSAGEFORMNAME": dosage_form,
        "ROUTENAME": route,
        "ACTIVE_NUMERATOR_STRENGTH": strength,
        "ACTIVE_INGRED_UNIT": unit,
        "SUBSTANCENAME": substance,
    }


def test_read_product_uses_cp1252_and_canonicalizes_text(tmp_path):
    path = tmp_path / "product.txt"
    row = _product_row("P1", proprietary="Marque À", suffix=" XR ")
    with path.open("w", encoding="cp1252", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=row, delimiter="\t")
        writer.writeheader()
        writer.writerow(row)

    frame = read_product(path)

    assert frame.loc[0, "PROPRIETARYNAME"] == "marque à"
    assert frame.loc[0, "PROPRIETARYNAMESUFFIX"] == "xr"
    assert frame.loc[0, "PRODUCTID"] == "P1"
    assert set(SOURCE_FIELDS).issubset(frame.columns)


def test_entity_key_and_stable_entity_id_include_all_signature_fields():
    row = pd.Series({
        "PROPRIETARYNAME": "brand", "PROPRIETARYNAMESUFFIX": "xr",
        "NONPROPRIETARYNAME": "ingredient", "DOSAGEFORMNAME": "tablet",
        "ROUTENAME": "oral", "ACTIVE_NUMERATOR_STRENGTH": "10",
        "ACTIVE_INGRED_UNIT": "mg",
    })
    key = entity_key(row)
    assert key == ("brand", "xr", "ingredient", "tablet", "oral", "10", "mg")
    assert stable_entity_id(key) == stable_entity_id(tuple(key))
    assert stable_entity_id(key) != stable_entity_id((*key[:-1], "ml"))


def test_build_records_groups_variants_and_embeds_suffix_in_matching_text():
    source = pd.DataFrame([
        _product_row("A1", proprietary="Brand A", suffix="XR"),
        _product_row("A2", proprietary="Brand A", suffix="XR"),
        _product_row("B1", proprietary="Brand B", suffix=""),
        _product_row("B2", proprietary="Brand B", suffix=""),
        _product_row("S1", proprietary="Single", nonproprietary="other", strength="1"),
    ])
    for column in (*SOURCE_FIELDS, "SUBSTANCENAME"):
        source[column] = source[column].str.strip().str.casefold()
    cfg = load_config("rq1_replication")

    sample, details = build_records(source, cfg)

    assert details["singleton_rows_removed"] == 1
    assert details["cluster_sample_entities"] == 2
    assert len(sample) == 4
    row = sample.loc[sample[cfg.columns.record_id].eq("A1")].iloc[0]
    assert row[cfg.columns.description] == "brand a|xr|aspirin"
    assert row[cfg.columns.dosage] == "10|mg"
    assert sample[cfg.columns.entity_id].nunique() == 2
