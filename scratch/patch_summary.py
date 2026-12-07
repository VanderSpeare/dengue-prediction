import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src import paths
from src.dengue_experiment.significance import build_significance_report

p = paths.HCMC_EXPERIMENT_V2_SUMMARY_JSON
j = json.loads(p.read_text(encoding="utf-8"))
oof = pd.DataFrame(j["cv_oof_detail"])
cand = j["best_model"]["name"]
rep = build_significance_report(oof, cand)
j["model_significance"] = rep
j["selection_protocol"]["selection_metric"] = "CV_Complete_MAPE (%)"
j["selection_protocol"]["secondary_metric"] = "CV_Real_MAPE (%)"
j["best_model"]["selection_criterion"] = "CV_Complete_MAPE (%) (ML tốt nhất; mốc Persistence là tham chiếu bắt buộc)"
p.write_text(json.dumps(j, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(rep, ensure_ascii=False, indent=2))
