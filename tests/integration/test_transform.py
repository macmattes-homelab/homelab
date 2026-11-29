import pandas as pd
import pytest

from homelab.transform import Input, Output, transform

# Umgebungsvariablen mit Defaults
INPUT1_PATH = "tests/test_tranmsform/input/sensorA"
INPUT2_PATH = "tests/test_tranmsform/input/sensorB"
OUTPUT_COMBINED_PATH = "tests/test_transform/output/combined"
OUTPUT_FILTERED_PATH = "tests/test_transform/output/filtered"


@transform(
    sensorA=Input(dataset=INPUT1_PATH),
    sensorB=Input(dataset=INPUT2_PATH),
)
def bootstrap_data(sensorA, sensorB):
    print("[BOOTSTRAP] Lösche bestehende Testdaten …")
    all_datasets = [sensorA, sensorB]

    for ds in all_datasets:
        ds.ds.delete()

    print("[BOOTSTRAP] Schreibe neue Testdaten …")
    df_a = pd.DataFrame({"sensor": ["A", "A"], "wert": [1.0, 1.1]})
    df_b = pd.DataFrame({"sensor": ["B", "B"], "wert": [2.0, 2.2]})

    sensorA.ds.write(df_a)
    sensorB.ds.write(df_b)

    print("[BOOTSTRAP] ✅ Testdaten geschrieben.")
    return {"sensorA": sensorA.ds, "sensorB": sensorB.ds}


@transform(
    sensorA=Input(dataset=INPUT1_PATH),
    sensorB=Input(dataset=INPUT2_PATH),
    combined=Output(dataset=OUTPUT_COMBINED_PATH),
    filtered=Output(dataset=OUTPUT_FILTERED_PATH),
)
def multi_transform(sensorA, sensorB, combined, filtered):
    print("[TRANSFORM] Lade Eingangsdaten …")
    df_a = sensorA.dataframe()
    df_b = sensorB.dataframe()
    df_all = pd.concat([df_a.to_pandas(), df_b.to_pandas()])

    print("[TRANSFORM] Schreibe kombinierte Daten …")
    combined.write_dataframe(df_all)

    df_filtered = df_all[df_all["sensor"] == "A"]
    print("[TRANSFORM] Schreibe gefilterte Daten (nur Sensor A) …")
    filtered.write_dataframe(df_filtered)

    return {"combined": combined, "filtered": filtered}


@pytest.mark.integration
def test_multi_transform_integration():
    print("[TEST] Starte Integrationstest …")
    bootstrap_data()

    print("[TEST] Führe Transformation aus …")
    outputs = multi_transform()

    df_combined = outputs["combined"].dataframe()
    df_filtered = outputs["filtered"].dataframe()

    print("[TEST] Überprüfe Ergebnisse …")
    print("Kombiniert:")
    print(df_combined)
    print("Gefiltert:")
    print(df_filtered)

    assert len(df_combined) == 4
    assert len(df_filtered) == 2
    assert set(df_combined["sensor"].unique()) == {"A", "B"}
    assert set(df_filtered["sensor"].unique()) == {"A"}

    print("[TEST] ✅ Alle Checks bestanden.")


if __name__ == "__main__":
    test_multi_transform_integration()
