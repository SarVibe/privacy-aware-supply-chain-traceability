import pandas as pd

from src.common.data.ndc_adapter import build_ndc_records, inject_ndc_noise
from src.common.seeding import make_rng
from src.common.noise.typo_noise import inject_noise


def _rows():
    base = {
        "PRODUCTID": "", "NDC_EXCLUDE_FLAG": "N", "SUBSTANCENAME": "A; B",
        "ACTIVE_NUMERATOR_STRENGTH": "1 mg; 2 mg", "ACTIVE_INGRED_UNIT": "mg; mg",
        "DOSAGEFORMNAME": "Tablet", "LABELERNAME": "", "PROPRIETARYNAME": "Brand",
        "NONPROPRIETARYNAME": "generic", "PRODUCTNDC": "",
    }
    rows = []
    for i, label in enumerate(("L1", "L2", "L1", "L2")):
        rows.append({**base, "PRODUCTID": f"P{i}", "LABELERNAME": label})
    rows.append({**base, "PRODUCTID": "bad", "LABELERNAME": "L3", "ACTIVE_INGRED_UNIT": "mg"})
    return pd.DataFrame(rows)


def test_multingredient_parsing_and_seeded_determinism():
    source = _rows()
    source.loc[source.PRODUCTID.eq("P3"), "SUBSTANCENAME"] = "B; A"
    source.loc[source.PRODUCTID.eq("P3"), "ACTIVE_NUMERATOR_STRENGTH"] = "2 mg; 1 mg"
    first, report = build_ndc_records(source, seed=17, n_entities=300, cap=3)
    second, _ = build_ndc_records(source, seed=17, n_entities=300, cap=3)
    assert first.equals(second)
    assert first.entity_id.nunique() == 1
    assert len(first) == 3
    assert first._truth_key.nunique() == 1
    assert first.composite.str.count(r"\|").eq(3).all()
    assert first.composite.eq("brandgeneric|1mgmg2mgmg|tablet|").all()
    assert not first.composite.str.contains("L1|L2|A|B", regex=True).any()
    assert report["ingredient_count_mismatch_rows"] == 1
    assert first.labeler.nunique() == 2


def test_unique_ids_and_truth_consistency():
    rows = _rows().iloc[:4].copy()
    other = rows.iloc[:2].copy()
    other["PRODUCTID"] = ["Q1", "Q2"]
    other["SUBSTANCENAME"] = "C"
    other["ACTIVE_NUMERATOR_STRENGTH"] = "5"
    other["ACTIVE_INGRED_UNIT"] = "mg"
    other["LABELERNAME"] = ["L3", "L4"]
    source = pd.concat([rows, other], ignore_index=True)
    built, _ = build_ndc_records(source, seed=17)
    assert built.record_id.is_unique
    assert built.groupby("entity_id")._truth_key.nunique().eq(1).all()
    assert built.groupby("_truth_key").entity_id.nunique().eq(1).all()
    assert built.groupby("entity_id").size().ge(2).all()
    assert built.entity_id.nunique() == 2


def test_no_singleton_entities():
    built, _ = build_ndc_records(_rows().iloc[:1].copy())
    assert built.empty


def test_entity_from_only_one_labeler_is_ineligible():
    rows = _rows().iloc[:2].copy()
    rows["LABELERNAME"] = "one-labeler"
    built, _ = build_ndc_records(rows)
    assert built.empty


def test_entity_cap_is_20_records():
    base = _rows().iloc[0].to_dict()
    rows = [{**base, "PRODUCTID": f"CAP{i:02d}", "LABELERNAME": f"L{i % 2}"} for i in range(25)]
    built, report = build_ndc_records(pd.DataFrame(rows), seed=23, n_entities=300)
    assert len(built) == 20
    assert built.entity_id.nunique() == 1
    assert built.labeler.nunique() == 2
    assert report["records_removed_by_cap"] == 5


def test_noise_parity_on_short_strings():
    frame = pd.DataFrame({
        "record_id": ["S1", "S2"], "entity_id": ["E1", "E1"],
        "description": ["ab", "xy"], "dosage": ["1 mg", "2 mg"],
        "dosage_form": ["tab", "tab"], "pack_size": ["", ""],
    })
    expected, expected_log = inject_noise(frame, .5, ("description",), (1, 2), make_rng(8, "noise_0.5"),
                                          record_id_column="record_id", entity_id_column="entity_id")
    actual, actual_log = inject_ndc_noise(frame, .5, 8)
    pd.testing.assert_frame_equal(actual, expected)
    pd.testing.assert_frame_equal(actual_log, expected_log)
    assert actual_log.skipped_reason.eq("short_text").all()
