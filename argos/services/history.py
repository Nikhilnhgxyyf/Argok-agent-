"""History and trend comparison over *stored* measurements only. Nothing is interpolated or invented: no stored rows -> no series."""
from __future__ import annotations

from typing import Optional

from ..database.repository import Repository
from ..engines.statistics import change_between


def series(repo: Repository, pid: int, metric_key: str, *, scope: str = "target", provider: Optional[str] = None,
           model: Optional[str] = None) -> dict:
    rows = repo.list_scores(pid, metric_key=metric_key, scope=scope, provider=provider, model=model, limit=5000)
    points = [{"run_id": r["run_id"], "measured_at": r["measured_at"], "value": r["value"], "n": r["n"], "successes": r["successes"],
               "ci_low": r["ci_low"], "ci_high": r["ci_high"], "quality": r["quality"], "provider": r["provider"], "model": r["model"],
               "methodology_version": r["methodology_version"], "components_used": (r.get("components") or {}).get("used")}
              for r in rows if r["value"] is not None]
    return {"metric_key": metric_key, "points": points, "unavailable_runs": sum(1 for r in rows if r["value"] is None)}


def latest_by_source(repo: Repository, pid: int, metric_key: str, *, scope: str = "target") -> list[dict]:
    """Newest stored value for every provider/model combination (used by the model-comparison widget)."""
    latest: dict[tuple, dict] = {}
    for r in repo.list_scores(pid, metric_key=metric_key, scope=scope, limit=5000):
        latest[(r["provider"], r["model"])] = r              # rows are ordered by time, later overwrites earlier
    return sorted(latest.values(), key=lambda r: (str(r["provider"]), str(r["model"])))


def compare_latest(repo: Repository, pid: int, metric_key: str, *, scope: str = "target", provider: Optional[str] = None,
                   model: Optional[str] = None) -> dict:
    """Latest vs the previous *comparable* measurement.

    Comparable = same provider/model, same methodology version, same score components. Rates use Newcombe's interval for the
    difference of proportions; composites use non-overlap of their bootstrap intervals (conservative). A direction is only
    reported when the data support it.
    """
    rows = [r for r in repo.list_scores(pid, metric_key=metric_key, scope=scope, provider=provider, model=model, limit=5000) if r["value"] is not None]
    if not rows:
        return {"direction": "no_data", "latest": None, "previous": None, "delta": None, "reason": "No stored measurements."}
    cur = rows[-1]
    comparable = [r for r in rows[:-1] if (r["provider"], r["model"]) == (cur["provider"], cur["model"])
                  and r["methodology_version"] == cur["methodology_version"]
                  and (r.get("components") or {}).get("used") == (cur.get("components") or {}).get("used")]
    if not comparable:
        reason = "Only one measurement" if len(rows) == 1 else "Earlier measurements used a different provider, model, methodology or score components"
        return {"direction": "no_baseline", "latest": cur, "previous": None, "delta": None, "reason": reason}
    prev = comparable[-1]
    delta = cur["value"] - prev["value"]
    if cur["successes"] is not None and prev["successes"] is not None and cur["n"] and prev["n"]:
        ch = change_between((prev["successes"], prev["n"]), (cur["successes"], cur["n"]))
        return {"direction": ch["direction"], "latest": cur, "previous": prev, "delta": delta, "ci_low": ch["ci_low"], "ci_high": ch["ci_high"],
                "method": "newcombe-95", "reason": ""}
    if None in (cur["ci_low"], cur["ci_high"], prev["ci_low"], prev["ci_high"]):
        return {"direction": "insufficient_data", "latest": cur, "previous": prev, "delta": delta, "method": "none",
                "reason": "Intervals are unavailable (too few distinct prompts), so no trend is claimed."}
    direction = "up" if cur["ci_low"] > prev["ci_high"] else "down" if cur["ci_high"] < prev["ci_low"] else "no_clear_change"
    return {"direction": direction, "latest": cur, "previous": prev, "delta": delta, "method": "ci-non-overlap-95", "reason": ""}
