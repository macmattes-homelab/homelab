# Homelab API

Diese Datei beschreibt die oeffentliche API, die direkt importiert werden soll.
Ziel: Wiki/Doc kann direkt aus dem Repo generiert werden, ohne separate Pflege.

## Schnellstart

```python
from homelab import Dataset

ds = Dataset("analytics/example", fmt="delta")
df = ds.read()
```

## Oeffentliche Imports

Diese Imports gelten als stabile Einstiegspunkte:

```python
from homelab import (
    Dataset,
    Pipeline,
    get_storage,
    get_object_storage,
    Storage,
    ObjectStorage,
    BlobStorage,
    LocalStorage,
)
```

## Dataset

```python
from homelab import Dataset
import pandas as pd

ds = Dataset("analytics/example", fmt="delta")
ds.write(pd.DataFrame({"a": [1, 2]}))
out = ds.read()
```

Binary-Format:
```python
from homelab import Dataset

ds = Dataset("files/raw", fmt="binary")
ds.upload_file("./data.csv", "raw/data.csv")
files = ds.list_files()
```

Format-spezifische Methoden (Format-Backend):
```python
from homelab import Dataset

ds = Dataset("analytics/example", fmt="delta")
backend = ds.format_backend
```

Hinweis: Dataset leitet die Format-Methoden (read/write/list_files/upload_file/download_file/exists/vacuum)
an das Format-Backend weiter. Storage-Details bleiben damit unterhalb der Dataset-API gekapselt.

## Storage

Objekt-Storage (MinIO/S3):
```python
from homelab import BlobStorage

blob = BlobStorage()
keys = blob.list_objects("sales/main/")
```

Factory-Helper:
```python
from homelab import get_storage, get_object_storage

storage = get_storage()
object_storage = get_object_storage()
```

## Pipelines

```python
from homelab import Pipeline

pipeline = Pipeline()
pipeline.add("pipelines/unterordnerA")
pipeline.run(run_all=True)
```

## Hinweise zur Doku

- Diese Datei ist der "Source of Truth" fuer die API.
- Fuer Wiki/Docs kann diese Datei direkt referenziert oder exportiert werden.
