"""Make backend/ and backend/data_management/ importable when running pytest from anywhere."""
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
for folder in (BACKEND, BACKEND / "data_management"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def no_linked_ml_model(monkeypatch):
    """Tests never use the model linked in categorise.ML_MODEL: it was trained on real data."""
    import categorise
    monkeypatch.setattr(categorise, "ML_MODEL", None)
