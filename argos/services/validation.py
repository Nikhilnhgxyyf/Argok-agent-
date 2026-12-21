"""Measure how well the deterministic detector agrees with human labels (precision / recall / F1 / Cohen's kappa)."""
from __future__ import annotations

from ..database.repository import Repository
from ..engines.statistics import cohens_kappa, precision_recall_f1

MIN_LABELS = 30


def detector_validation(repo: Repository, pid: int) -> dict:
    pairs = repo.labelled_pairs(pid)
    versions = sorted({p["detector_version"] for p in pairs})
    out: dict = {"n": len(pairs), "detector_versions": versions, "fields": {}, "warnings": []}
    for fld in ("mentioned", "recommended"):
        yt = [bool(p[f"human_{fld}"]) for p in pairs]
        yp = [bool(p[f"auto_{fld}"]) for p in pairs]
        out["fields"][fld] = ({**precision_recall_f1(yt, yp), "kappa": cohens_kappa(yt, yp)} if pairs else
                              {"n": 0, "precision": None, "recall": None, "f1": None, "kappa": None})
    if not pairs:
        out["warnings"].append("No human labels yet; detector accuracy is unknown.")
    elif len(pairs) < MIN_LABELS:
        out["warnings"].append(f"Only {len(pairs)} labels (< {MIN_LABELS}); these agreement figures are unreliable.")
    if len(versions) > 1:
        out["warnings"].append("Labels were compared against several detector versions: " + ", ".join(versions))
    return out
