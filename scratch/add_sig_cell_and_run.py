import os
from pathlib import Path

import nbclient
import nbformat as nbf

ROOT = Path(__file__).resolve().parent.parent
NB = ROOT / "notebooks" / "hcmc_dengue_forecasting_benchmark.ipynb"
nb = nbf.read(str(NB), as_version=4)

if not any(c.get("id") == "p5-significance" for c in nb.cells):
    pos = next(i for i, c in enumerate(nb.cells) if c.get("id") == "p5-benchmark-ablation") + 1
    md = nbf.v4.new_markdown_cell(
        "### Kiểm định ghép cặp Ridge vs Persistence (chỉ số chính: CV tháng đủ 100%)\n\n"
        "Block bootstrap trên sai số OOF; chỉ thừa nhận mô hình khi không thua mốc Persistence ở cả tháng đủ 100% và tháng thật."
    )
    md.id = "p5-significance-md"
    code = nbf.v4.new_code_cell(
        "sig = res[\"summary_payload\"][\"model_significance\"]\n"
        "print(sig[\"verdict_text\"])\n"
        "for c in sig[\"comparisons\"]:\n"
        "    lo, hi = c[\"ci95_diff_ape_pp\"]\n"
        "    print(f\"[{c['subset']}] n={c['n_months']} | MAPE {sig['candidate']}={c['mape_a']:.2f}% vs {sig['reference']}={c['mape_b']:.2f}% | \"\n"
        "          f\"diff={c['mean_diff_ape_pp']:+.2f}pp CI95=[{lo:+.2f}, {hi:+.2f}] | thắng/thua={c['a_wins']}/{c['b_wins']}\")\n"
    )
    code.id = "p5-significance"
    nb.cells[pos:pos] = [md, code]
    nbf.write(nb, str(NB))

os.environ["PLOTLY_RENDERER"] = "plotly_mimetype"
nb_exec = nbf.read(str(NB), as_version=4)
nbclient.NotebookClient(nb_exec, timeout=5400, kernel_name="python3").execute()
nbf.write(nb_exec, str(NB))
code_cells = [c for c in nb_exec.cells if c.cell_type == "code"]
errs = [c.get("id") for c in code_cells if any(o.output_type == "error" for o in c.outputs)]
print(f"EXECUTED {len(code_cells)} code cells | Errors: {errs}")
