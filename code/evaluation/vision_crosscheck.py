"""Compare the local OCR reader with a hosted vision model on every screenshot.

    python3 code/evaluation/vision_crosscheck.py      # writes code/evaluation/vision_crosscheck.md
"""
from __future__ import annotations

import sys
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from agent.llm import LEDGER, VISION_MODELS, NvidiaClient, api_reachable  # noqa: E402
from agent.vision import read_screen, vlm_facts  # noqa: E402
from audit.config import DATASET_DIR  # noqa: E402
from audit.engine import AuditEngine  # noqa: E402
from audit.loaders import load_manifest  # noqa: E402

OUT = CODE_DIR / "evaluation" / "vision_crosscheck.md"


def main() -> None:
    client = NvidiaClient(offline=not api_reachable())
    engine = AuditEngine(DATASET_DIR)
    lines = ["# Screenshot cross-check: local OCR vs hosted vision model", "",
             f"Vision model: `{VISION_MODELS[0]}` (NVIDIA build). OCR: RapidOCR + layout interpreter "
             "(`audit/evidence/media.py`). The pipeline uses the OCR reading; this table shows where an "
             "independent model agrees.", "",
             "| evidence | file | OCR resources | VLM resources | resource agreement | OCR emails | VLM emails | email agreement |",
             "|---|---|---|---|---|---|---|---|"]
    tot = {"rid_both": 0, "rid_ocr": 0, "rid_vlm": 0, "em_both": 0, "em_ocr": 0, "em_vlm": 0}
    diffs = []
    for m in load_manifest(DATASET_DIR):
        path = DATASET_DIR / m["file_path"]
        if path.suffix.lower() not in (".png", ".jpg", ".jpeg"):
            continue
        obs = [o for o in engine.observations if o.evidence_id == m["file_id"]]
        ocr_r = {o.resource_id for o in obs}
        ocr_e = set().union(*[o.contained.emails | o.lookup.emails for o in obs]) if obs else set()
        data = read_screen(path, client)
        vlm_r, vlm_e = vlm_facts(data) if data else (set(), set())
        for k, a, b in (("rid", ocr_r, vlm_r), ("em", ocr_e, vlm_e)):
            tot[f"{k}_both"] += len(a & b)
            tot[f"{k}_ocr"] += len(a)
            tot[f"{k}_vlm"] += len(b)
        if ocr_r ^ vlm_r or ocr_e ^ vlm_e:
            diffs.append(f"- `{m['file_id']}`: OCR only {sorted((ocr_r - vlm_r) | (ocr_e - vlm_e))}, "
                         f"VLM only {sorted((vlm_r - ocr_r) | (vlm_e - ocr_e))}")
        lines.append(f"| {m['file_id']} | {path.name} | {len(ocr_r)} | {len(vlm_r)} | {len(ocr_r & vlm_r)} | "
                     f"{len(ocr_e)} | {len(vlm_e)} | {len(ocr_e & vlm_e)} |" + ("" if data else " (VLM unavailable)"))
    def pct(a, b):
        return f"{a / b:.1%}" if b else "n/a"
    lines += ["", f"**Resource ids:** {tot['rid_both']} agreed; OCR recall vs VLM "
              f"{pct(tot['rid_both'], tot['rid_vlm'])}, VLM recall vs OCR {pct(tot['rid_both'], tot['rid_ocr'])}.",
              f"**Emails:** {tot['em_both']} agreed; OCR recall vs VLM {pct(tot['em_both'], tot['em_vlm'])}, "
              f"VLM recall vs OCR {pct(tot['em_both'], tot['em_ocr'])}.", "", "Disagreements:", *(diffs or ["- none"]),
              "", f"Model calls: {LEDGER.as_dict()['per_model']}"]
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
