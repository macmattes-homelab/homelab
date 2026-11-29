# File: tests/integration/test_multi_and_binary.py

import os
import tempfile

import pandas as pd
import pytest

from homelab.dataset import Dataset
from homelab.transform import Input, Output, transform

# Umgebungsvariablen mit Defaults
INPUT1_PATH = "tests/test_multi_and_binary/input/sensorA"
INPUT2_PATH = "tests/test_multi_and_binary/input/sensorB"
OUTPUT_COMBINED_PATH = "tests/test_multi_and_binary/output/combined"
OUTPUT_FILTERED_PATH = "tests/test_multi_and_binary/output/filtered"

# Für den Binary‑Test
CSV_CONTENT = """\
id,name,value
1,Alice,10.5
2,Bob, 20.0
3,Charlie,30
"""


@transform(
    sensorA=Input(dataset=INPUT1_PATH),
    sensorB=Input(dataset=INPUT2_PATH),
)
def bootstrap_data(sensorA, sensorB):
    print("[BOOTSTRAP] Lösche bestehende Testdaten …")
    for ds in (sensorA, sensorB):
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
def test_multi_transform_and_binary():
    print("[TEST] Starte Integrationstest …")
    # 1) Sensor-Daten setup & transform
    bootstrap_data()
    outputs = multi_transform()

    df_combined = outputs["combined"].dataframe()
    df_filtered = outputs["filtered"].dataframe()

    # 2) Prüfe Sensor-Transform
    assert len(df_combined) == 4
    assert len(df_filtered) == 2
    assert set(df_combined["sensor"].unique()) == {"A", "B"}
    assert set(df_filtered["sensor"].unique()) == {"A"}
    print("[TEST] ✅ Sensor-Checks bestanden.")

    # 3) Binary-Dataset Test
    print("[TEST BINARY] Starte Binary-Dataset Test …")
    # Erzeuge temporäre CSV-Datei
    fd_csv, csv_path = tempfile.mkstemp(suffix=".csv")
    os.close(fd_csv)
    with open(csv_path, "w", encoding="utf-8") as f:
        f.write(CSV_CONTENT)

    # Dataset im binary‑Modus
    ds_bin = Dataset(dataset="tests/tmp/binary_test", fmt="binary")
    ds_bin.delete()  # sauberer Start

    # Upload & List
    ds_bin.upload_file(csv_path, dest="data.csv")
    files = ds_bin.list_files()
    assert "data.csv" in files, f"data.csv nicht in {files}"

    # Download
    out_path = csv_path + ".out"
    if os.path.exists(out_path):
        os.remove(out_path)
    ds_bin.download_file("data.csv", out_path)
    assert os.path.exists(out_path), "Download fehlgeschlagen"

    # Inhalt vergleichen
    df_orig = pd.read_csv(csv_path)
    df_down = pd.read_csv(out_path)

    # Whitespace in String-Spalten trimmen
    df_orig.columns = df_orig.columns.str.strip()
    for col in df_orig.select_dtypes(include=["object"]).columns:
        df_orig[col] = df_orig[col].str.strip()
    df_down.columns = df_down.columns.str.strip()
    for col in df_down.select_dtypes(include=["object"]).columns:
        df_down[col] = df_down[col].str.strip()

    pd.testing.assert_frame_equal(df_orig, df_down, check_dtype=False)
    print("[TEST BINARY] ✅ Binary-Checks bestanden.")

    # Cleanup
    # ds_bin.delete()
    os.remove(csv_path)
    os.remove(out_path)


if __name__ == "__main__":
    test_multi_transform_and_binary()
