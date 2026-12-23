"""The two matchers with the gate behind them: what the app and the command lines call. The matchers themselves know nothing of the gate."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .gate import gate_pq, gate_tq


def run_pq(rubric_path: Path, out_dir: Path, **kw: Any) -> dict[str, Any]:
    """``qualify.pipeline.run``, then the gate; verdicts.json and report.md are written again with the gated answers."""
    from ..qualify import pipeline
    from ..qualify.report import write_outputs

    res = pipeline.run(rubric_path, out_dir, **kw)
    res = {**res, "verdicts": gate_pq(res["verdicts"])}
    write_outputs(Path(out_dir), res["verdicts"], res["metrics"])
    return res


def run_tq(rubric_path: Path, out_dir: Path, **kw: Any) -> dict[str, Any]:
    """``qualify_tq.match.run``, then the gate."""
    from ..qualify_tq import match

    out = gate_tq(match.run(rubric_path, out_dir, **kw))
    (Path(out_dir) / "tq_verdicts.json").write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    (Path(out_dir) / "tq_report.md").write_text(match.report(out), encoding="utf-8")
    return out
