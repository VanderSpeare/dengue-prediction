"""
experiment_v2_service.py
========================
Dịch vụ nạp kết quả thực nghiệm 4 trụ cột (`data/processed/hcmc_experiment_v2_summary.json`),
chuẩn bị KPI snapshot, xây dựng tiêu đề biểu đồ kèm ký hiệu `!` khoanh tròn giải thích,
và dựng đầy đủ 23 biểu đồ Plotly cho Dashboard Streamlit (tách biệt logic để dễ kiểm thử đơn vị).
"""
from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

try:
    from . import paths
    from .mongo_data_service import mongo_data_service
except ImportError:
    import paths
    try:
        from mongo_data_service import mongo_data_service
    except ImportError:
        mongo_data_service = None


CHART_EXPLANATIONS: Dict[str, Dict[str, Any]] = {
    "forecast_3m": {
        "title": "📈 Dự báo 3 tháng (12/2026 – 02/2027) & Khoảng PI Thang Log",
        "subtitle": "Chuỗi HCDC + PI bất đối xứng 80%/95% (Student-t thang log) + Đối chứng Baseline/ML + Ngưỡng tham khảo P75/P90",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Theo dõi liên tục chuỗi HCDC (24 đủ tổng tháng, 10 tuần đại diện, 1 ước lượng 02/2026) và đường dự báo đệ quy 3 tháng tới của mô hình dẫn đầu Expanding CV (Ridge Regression)."),
            ("Cách đọc trục & màu sắc:", "Vùng xanh đậm là PI 80% và vùng xanh nhạt là PI 95% (lũy thừa từ sai số Student-t đa bước trên thang log nên bất đối xứng và luôn dương); hai đường ngang cam/đỏ là P75/P90."),
            ("Kết luận thực tế:", "Ridge Regression dự báo giảm dần theo mùa khô: 12/2026 (7.732 ca; PI 80% [4.641–12.879]) → 01/2027 (5.026 ca) → 02/2027 (3.348 ca). Vì PI 80% vắt qua ranh giới ngưỡng, nhãn cảnh báo chỉ mang tính tham khảo."),
        ],
    },
    "xai_local": {
        "title": "🔍 Giải thích cục bộ (Local LinearSHAP / TreeSHAP) cho từng tháng dự báo",
        "subtitle": "Đóng góp tăng (+) hoặc kéo giảm (-) của 5 đặc trưng S2 lên log(inc_pw)",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Giải thích trực tiếp đóng góp tuyến tính chính xác (Ridge LinearSHAP) của từng biến S2 vào dự báo 12/2026, 01/2027 và 02/2027."),
            ("Cách đọc trục & màu sắc:", "Cột hướng lên trên 0 là yếu tố đẩy tỷ suất dịch tăng; cột hướng xuống dưới 0 là yếu tố kéo giảm so với mức nền trung bình."),
            ("Kết luận thực tế:", "Tháng 12/2026 giữ đà cao nhờ quán tính dịch tháng trước (log_inc_lag1) và lượng mưa tháng 11 (rain_lag1); sang 01–02/2027, yếu tố mùa khô (month_sin/cos) và mưa giảm kéo dự báo đi xuống."),
        ],
    },
    "pop_norm": {
        "title": "👥 Hiệu quả chuẩn hóa Dân số & Tuần ISO trước/sau sáp nhập 1/7/2025",
        "subtitle": "So sánh ca mắc thô (trên) vs tỷ suất chuẩn hóa inc_pw trên 100.000 dân/tuần (dưới)",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Chứng minh bước chuyển từ 'số ca thô' sang 'tỷ suất trên 100.000 dân/tuần' giúp loại bỏ cú nhảy cơ học khi TP.HCM mở rộng địa giới."),
            ("Cách đọc trục & màu sắc:", "Vạch đỏ đứt nét đánh dấu mốc 1/7/2025 (dân số tăng từ ~9,89 triệu lên ~14,09 triệu và diện tích từ 2.095 lên 6.780,43 km²)."),
            ("Kết luận thực tế:", "Tỷ suất inc_pw chuẩn hóa theo dân số và số tuần ISO nối mượt hai giai đoạn, đồng thời loại bỏ nhu cầu đưa pop_density thành biến đầu vào riêng."),
        ],
    },
    "benchmark_6m": {
        "title": "🏁 Đối chứng Baselines (gồm AR(1)) + 5 ML: Chọn theo CV · Báo cáo Holdout 1 lần",
        "subtitle": "Persistence, Persistence×Mùa, AR(1), Seasonal-Naive, ETS, ARIMA vs Ridge, MLP (10 seeds), SVR, XGBoost, RandomForest",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Chọn mô hình hoàn toàn bằng Expanding-Window CV (không dùng Holdout); chạy 10 seeds cho mô hình ngẫu nhiên để báo cáo mean ± std, bổ sung thước đo MAE_log & tập strict_real, và chỉ mở khóa Holdout T08–T10/2026 một lần duy nhất."),
            ("Cách đọc trục & màu sắc:", "Cột xanh lam là CV 1-step (kèm thanh ± std 10 seeds), cột xám là CV h-step đệ quy, cột xanh ngọc là Holdout khóa báo cáo 1 lần."),
            ("Kết luận thực tế:", "Ridge Regression dẫn đầu nhóm ML (CV = 22,32%, CV h-step = 28,00%, Holdout = 7,92%); dù 1-step ngang Persistence (15,85% vs 15,65%), Ridge vượt trội hẳn các baseline đơn biến trên dự báo đa bước h-step (28,00% vs 61,75%) và ổn định hơn nhiều so với RF/SVR/XGBoost (40–44%)."),
        ],
    },
    "ablation_4": {
        "title": "🧪 Ablation Study thuần Expanding CV: Lý giải rút gọn về S2 (5 biến)",
        "subtitle": "So sánh CV Real MAPE (%) qua F0_AR2 (2) → S1 (4) → S2_RainLag1 (5) → S2_Aedes/Flood/Merged (6) → Bộ cũ 10 biến",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Kiểm chứng thuần bằng Expanding CV (không rò rỉ Holdout) xem việc bổ sung các biến khí hậu/GIS/địa giới có thật sự giảm sai số dự báo so với baseline Persistence hay không."),
            ("Cách đọc trục & màu sắc:", "Mỗi cụm là một cấu hình biến; đường ngang đứt nét là baseline Persistence (28,21%); thanh sai số là ± std qua 10 seeds của MLPRegressor."),
            ("Kết luận thực tế:", "S2_RainLag1 (5 biến: log_inc_lag1/2, sin/cos, rain_lag1) đạt Ridge CV thấp nhất (22,32%) với Max Exog VIF < 7,5; thêm flood_risk hay đủ 10 biến cũ làm VIF vọt lên 16–38 và tăng sai số CV mạnh."),
        ],
    },
    "spearman_vif": {
        "title": "🔬 Chẩn đoán Tương quan Spearman & Đa cộng tuyến (VIF) trên tập huấn luyện",
        "subtitle": "Tính CHỈ trên tập huấn luyện (không rò rỉ Holdout) cho 5 biến S2 sau khi loại pop_density, flood_risk và aedes_score",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Đo tương quan đơn điệu Spearman giữa 5 biến S2 và mục tiêu y_log_inc trên tập huấn luyện, đồng thời kiểm tra đa cộng tuyến VIF sau khi loại bỏ các biến thừa/trùng lặp."),
            ("Cách đọc trục & màu sắc:", "Heatmap đỏ là tương quan thuận, xanh là nghịch. Trên biểu đồ VIF: xanh dương (<=5) an toàn, cam (5–10) chấp nhận được, đỏ (>10) cần lưu ý."),
            ("Kết luận thực tế:", "Việc bỏ pop_density (đã chuẩn hóa trong inc_pw) và bỏ flood_risk/aedes (suy dẫn trực tiếp từ mưa–nhiệt–triều, VIF > 16–38) giúp toàn bộ biến ngoại sinh S2 giữ VIF <= 7,47."),
        ],
    },
    "xai_global": {
        "title": "🧠 Giải thích mô hình toàn cục (XAI): Ridge LinearSHAP, TreeSHAP & Beeswarm",
        "subtitle": "Xếp hạng đóng góp của 5 biến S2 và chiều hướng tác động (thấp/cao) lên log(inc_pw) kèm đối chiếu OOF Perm.Imp",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Hiển thị phân rã LinearSHAP chính xác trên mô hình dẫn đầu CV (Ridge Regression) đối chiếu cùng TreeSHAP và kiểm tra đồng thuận thứ hạng Spearman với OOF Permutation Importance."),
            ("Cách đọc trục & màu sắc:", "Bên phải là Beeswarm LinearSHAP của Ridge: mỗi chấm là 1 tháng; chấm đỏ là giá trị biến cao, xanh là thấp; nằm bên phải 0 đẩy dịch tăng."),
            ("Kết luận thực tế:", "Đà dịch trễ 1 tháng (log_inc_lag1) và lượng mưa trễ 1 tháng đồng nhất 13 trạm (rain_lag1) kết hợp chu kỳ mùa vụ (month_sin/cos) chi phối phần lớn biên độ dịch."),
        ],
    },
    "raw_audit": {
        "title": "📋 Kiểm kê dữ liệu gốc HCDC (01/2024 – 11/2026)",
        "subtitle": "Ma trận 35 tháng (24 tháng đủ tổng tháng · 10 tháng tuần đại diện · 1 tháng trống 02/2026) & tổng ca theo năm",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Cho thấy bức tranh đầy đủ của file Excel gốc HCDC giai đoạn 01/2024–11/2026 sau khi loại bỏ hoàn toàn năm 2023 (0/52 tuần thực đo)."),
            ("Cách đọc trục & màu sắc:", "Bên trái: xanh lam là tháng đủ tổng tháng HCDC, xanh ngọc (†) là tháng quy đổi từ tuần đại diện, cam (*) là 02/2026 ước lượng tích lũy, xám là 12/2026 chưa tới kỳ. Bên phải: cơ cấu số tháng theo năm kèm tổng ca."),
            ("Kết luận thực tế:", "Giai đoạn 01/2024–11/2026 có 24 tháng đủ tổng tháng và 10 tháng có tuần đại diện thực đo (34/35 tháng có dữ liệu gốc); chỉ duy nhất 02/2026 (0/4 tuần) được ước lượng từ mốc tích lũy Q1/2026 (13.294 ca)."),
        ],
    },
    "mom_backtest": {
        "title": "🔄 Tốc độ biến động mùa vụ (% MoM) & Kiểm chứng che ẩn Backtest",
        "subtitle": "Chu kỳ tăng/giảm từng tháng theo tuần ISO (trái) và kiểm chứng Leave-One-Year-Out trên 28 tháng thực đo (phải)",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Đo tốc độ tăng/giảm bình quân hàng tháng (% MoM) dùng để kiểm tra ổn định mùa vụ và làm baseline cho tháng khuyết hoàn toàn."),
            ("Cách đọc trục & màu sắc:", "Bên trái: cột xanh là mùa khô giảm đều (T1–T5), cột cam là mùa mưa tăng mạnh (đỉnh tăng tốc T7 tới +75,9%). Bên phải: đường xanh là số ca thực đo HCDC/tuần đại diện, đường cam là kết quả ước lượng % MoM trên 28 tháng kiểm chứng."),
            ("Kết luận thực tế:", "Phương pháp % MoM theo tuần đạt MAPE = 20,08% (Median APE = 18,93%, MAE = 794 ca); trong khi kiểm chứng Leave-Weeks-Out cho tuần đại diện đạt Median APE chỉ 7,33% (1 tuần) → 5,66% (2 tuần) → 3,24% (3 tuần)."),
        ],
    },
    "imputed_months": {
        "title": "🧩 Chuẩn hóa 10 tháng tuần đại diện & 1 tháng ước lượng (2024–2026)",
        "subtitle": "So sánh ước lượng thuần % MoM với kết quả quy đổi từ tuần đại diện / ràng buộc tích lũy kèm biên độ sai số",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Minh bạch hóa 10 tháng quy đổi từ 1–3 tuần đại diện thực đo (03–07/2024, 07–08/2025, 01/2026, 03/2026, 11/2026) và 1 tháng khuyết hoàn toàn 02/2026 (0/4 tuần)."),
            ("Cách đọc trục & màu sắc:", "Cột xám là ước lượng thuần % MoM; cột xanh dương (cũ) / xanh ngọc (mới) là tháng tuần đại diện; cột cam đậm là 02/2026 ước lượng từ mốc tích lũy kèm thanh sai số (± ca)."),
            ("Kết luận thực tế:", "Tháng 11/2026 có 3/4 tuần thực đo (W45–W47 = 6.689 ca) quy đổi đạt 8.919 ca (±340 ca; 3,81%), còn 02/2026 ước lượng từ phần dư Q1/2026 (13.294 ca) đạt 3.966 ca (±770 ca)."),
        ],
    },
    "station_weights": {
        "title": "📡 Trọng số mạng lưới khí tượng: Giữ đồng nhất 13 trạm TP.HCM lõi",
        "subtitle": "Dùng CÙNG 13 trạm TP.HCM cũ (trái) cho cả giai đoạn 2024–2027 để tránh đứt gãy trạm đo tại 1/7/2025",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Trình bày trọng số dân số của 13 trạm TP.HCM lõi được dùng xuyên suốt mọi tháng 01/2024–02/2027, đặt cạnh 28 trạm mở rộng để đối chiếu kiểm toán."),
            ("Cách đọc trục & màu sắc:", "Bên trái: tỷ trọng 13 trạm lõi dùng làm chuỗi khí hậu đồng nhất. Bên phải: Top 15/28 trạm sau sáp nhập chỉ phục vụ kiểm toán sai biệt."),
            ("Kết luận thực tế:", "Lượng mưa trung bình 13 trạm lõi tương quan r = 0,9993 (chênh trung bình chỉ 3,68 mm/tháng) với mạng 28 trạm sau 7/2025 nhưng loại bỏ hoàn toàn nhiễu thay đổi trạm đo."),
        ],
    },
    "climate_gis_4p": {
        "title": "🌦️ Chuỗi Khí hậu Đồng nhất 13 Trạm · Biến đối chứng Aedes & Ngập GIS vs inc_pw",
        "subtitle": "Chuỗi mưa đồng nhất 13 trạm (dùng cho mô hình S2) đặt cạnh Aedes & Ngập GIS IDW (đối chứng 2024–11/2026)",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Theo dõi lượng mưa trọng số 13 trạm đồng nhất theo từng tháng cạnh tỷ suất dịch inc_pw, cùng hai biến đối chứng Aedes và Ngập IDW."),
            ("Cách đọc trục & màu sắc:", "Vạch đỏ đánh dấu 1/7/2025: dân số thay đổi nhưng tập trạm khí tượng giữ cố định 13 trạm trước và sau sáp nhập."),
            ("Kết luận thực tế:", "Chỉ giữ lại mưa trễ 1 tháng (rain_lag1) từ chuỗi đồng nhất 13 trạm vào tập S2 giúp mô hình gọn, không bị nhiễu cộng tuyến với Aedes hay Ngập GIS."),
        ],
    },
    "yoy": {
        "title": "📈 So sánh diễn biến 12 tháng: 2024 – 2026",
        "subtitle": "Chuỗi số liệu HCDC TP.HCM đã chuẩn hóa (phân biệt đủ tổng tháng · tuần đại diện · ước lượng)",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Cho thấy chu kỳ tăng giảm theo mùa qua các năm 2024, 2025, 2026 và mức độ dịch năm hiện tại so với cùng kỳ."),
            ("Cách đọc trục & màu sắc:", "Trục ngang là T1–T12; chấm tròn là đủ tổng tháng HCDC, ô vuông là quy đổi tuần đại diện, kim cương là 02/2026 ước lượng tích lũy."),
            ("Kết luận thực tế:", "Sau mốc sáp nhập 1/7/2025 (14,09 triệu dân), quy mô ca mắc TP.HCM mới tăng lên vùng 8.000–11.500 ca/tháng trong mùa cao điểm T7–T12."),
        ],
    },
    "top5_comp": {
        "title": "🏆 Top 5 Quận/Huyện nguy cơ nền & Đối chiếu 10 mô hình (Baselines + ML)",
        "subtitle": "Xếp hạng khu vực trọng điểm từ dữ liệu 2024–2025 và bảng dự báo 10 mô hình",
        "bullets": [
            ("Bảng này cho biết gì?", "So sánh con số dự báo 3 tháng của 5 Baseline + 5 ML và liệt kê 5 quận/huyện có nền dịch cao nhất."),
            ("Cách đọc thông tin:", "Các mô hình ML tuyến tính/phi tuyến (Ridge, MLP) dự báo giảm theo mùa khô; Persistence giữ tỷ suất kỳ gần nhất còn Seasonal-Naive lặp lại cùng kỳ năm trước."),
            ("Lưu ý dữ liệu:", "Dữ liệu năm 2026 đã ẩn danh địa chỉ nên phần chia theo quận dựa trên phân bổ nền giai đoạn 2024–2025."),
        ],
    },
    "weather_compare": {
        "title": "🌦️ Đối chiếu Khí hậu Đồng nhất 13 Trạm · Aedes · Ngập GIS & Tỷ suất dịch",
        "subtitle": "Quan sát độ trễ sinh học giữa lượng mưa (đồng nhất 13 trạm), muỗi Aedes, ngập IDW và tỷ suất inc_pw",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Đặt dữ liệu thời tiết đồng nhất 13 trạm cạnh đường dịch tễ TP.HCM để quan sát trực quan tác động độ trễ khí hậu."),
            ("Cách đọc thông tin:", "Tầng trên là lượng mưa 13 trạm (mm) và tỷ suất inc_pw; tầng dưới là điểm Aedes & ngập GIS đối chứng."),
            ("Kết luận thực tế:", "Lượng mưa đầu–giữa mùa mưa đi trước sóng tăng tỷ suất mắc khoảng 1–2 tháng."),
        ],
    },
    "epi_expert_analysis": {
        "title": "🩺 Chuyên gia Dịch tễ AI (Gemini) — Phân tích Hồ sơ & Tình hình Dịch tễ",
        "subtitle": "Gửi số liệu giám sát hoặc dán báo cáo dịch tễ để Gemini đóng vai Chuyên gia Dịch tễ học phân tích chuyên sâu & đề xuất ứng phó",
        "bullets": [
            ("Công cụ này làm gì?", "Đóng vai Chuyên gia Cao cấp về Dịch tễ học & Kiểm soát Bệnh truyền nhiễm, tiếp nhận số liệu giám sát ca mắc, ca nặng, ổ dịch, chỉ số véc-tơ hoặc báo cáo thực địa để phân tích chuyên sâu."),
            ("Cách sử dụng:", "Chọn nhanh mẫu báo cáo hoặc nhập thông tin dịch tễ của địa bàn (có thể bật đối chiếu nền TP.HCM và tra cứu thông tin trực tuyến), sau đó bấm gửi phân tích."),
            ("Kết quả đầu ra:", "Phân tầng mức nguy cơ & độ khẩn, phân tích tốc độ lây truyền – gánh nặng ca nặng, cảnh báo dấu hiệu đỏ, chỉ ra khoảng trống dữ liệu và lập kế hoạch ứng phó 24–48h / 1–2 tuần."),
        ],
    },
    "dengue_vs_temp": {
        "title": "🌡️ Quan hệ Dịch tễ SXH ↔ Nhiệt độ & Nắng nóng (13 Trạm Đồng Nhất)",
        "subtitle": "Kiểm tra vùng nhiệt ẩm tối ưu cho muỗi Aedes (26–30°C) vs nắng nóng khô mùa khô",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Đối chiếu nhiệt độ trung bình (temp_w 13 trạm), độ ẩm và tỷ suất inc_pw tại TP.HCM (01/2024–11/2026)."),
            ("Cách đọc trục & màu sắc:", "Dải xanh là vùng 26–30°C; màu chấm thể hiện độ ẩm (%). Bên phải so diễn biến theo tháng."),
            ("Kết luận thực tế:", "Nắng nóng khô đỉnh điểm mùa khô (30–31,5°C) tương quan nghịch với ca mắc (Spearman âm rõ rệt); dịch tăng mạnh khi nhiệt dịu 26–28,5°C và ẩm >80%."),
        ],
    },
    "dengue_vs_rain": {
        "title": "🌧️ Quan hệ Dịch tễ SXH ↔ Lượng mưa 13 Trạm theo Độ trễ (Lag 0 → Lag 2)",
        "subtitle": "Kiểm chứng độ trễ sinh học từ mưa đọng → muỗi Aedes → ca bệnh sau 1–2 tháng",
        "bullets": [
            ("Biểu đồ cho biết gì?", "So sánh trực tiếp tương quan giữa lượng mưa 13 trạm cùng tháng (Lag 0), trễ 1 tháng (Lag 1) và trễ 2 tháng (Lag 2) với tỷ suất inc_pw."),
            ("Cách đọc trục & màu sắc:", "3 khung từ trái sang phải tăng dần độ trễ; màu điểm biểu thị chỉ số Aedes và đường đỏ là xu hướng OLS."),
            ("Kết luận thực tế:", "Tương quan Spearman tăng vọt từ Lag 0 lên Lag 1 và Lag 2, khẳng định hiệu ứng trễ mưa 1–2 tháng."),
        ],
    },
    "dengue_vs_flood": {
        "title": "🌊 Quan hệ Dịch tễ SXH ↔ Ngập lụt & Triều cường (Biến Đối Chứng GIS)",
        "subtitle": "Kiểm tra tỷ suất ca bệnh tại t, t+1, t+2 theo 3 ngưỡng ngập Thấp / Trung bình / Cao",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Đo lường mối liên hệ dịch tễ hậu ngập của điểm ngập GIS IDW (giải thích lý do khám phá EDA nhưng tách khỏi tập S2 vì cộng tuyến với rain_lag1)."),
            ("Cách đọc trục & màu sắc:", "Bên trái: điểm ngập tháng trước vs inc_pw. Bên phải: tỷ suất TB tại t, t+1, t+2 theo 3 ngưỡng ngập."),
            ("Kết luận thực tế:", "Nhóm tháng ngập Cao (≥65) có tỷ suất sau 1 tháng cao gấp ~4 lần nhóm ngập Thấp."),
        ],
    },
    "dengue_vs_pop": {
        "title": "👥 Quan hệ Dịch tễ SXH ↔ Dân số & Mật độ Dân số (Không gian & Thời gian)",
        "subtitle": "So sánh 31 Quận/Huyện TP.HCM (trái) và tác động mở rộng địa giới 1/7/2025 từ 9,89M lên 14,09M dân (phải)",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Kiểm tra cả hai chiều: chênh lệch không gian giữa các quận đông dân và cú nhảy cơ học theo thời gian khi sáp nhập địa giới."),
            ("Cách đọc trục & màu sắc:", "Bên trái: mật độ dân số 2025 (log) vs ca tích lũy theo quận. Bên phải: ca trung bình tháng trước vs sau 1/7/2025."),
            ("Kết luận thực tế:", "Không gian quận/huyện tương quan thuận mạnh với mật độ; theo thời gian, sáp nhập làm quy mô dân số tăng +42,5% nên mục tiêu phải dùng inc_pw."),
        ],
    },
    "factor_relations": {
        "title": "🔗 Tương tác Nội tại (Chứng minh Cộng tuyến Mưa – Ngập – Aedes)",
        "subtitle": "Lý giải cơ chế vì sao loại flood_risk_lag1 và aedes_score_lag1 khỏi tập S2 rút gọn",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Đặt 4 cặp yếu tố môi trường cạnh nhau để minh họa mức độ trùng lặp thông tin nội tại giữa mưa, ngập GIS và chỉ số Aedes."),
            ("Cách đọc trục & màu sắc:", "Mỗi khung thể hiện 1 cặp biến cùng đường xu hướng OLS và hệ số Spearman."),
            ("Kết luận thực tế:", "Lượng mưa quyết định trực tiếp điểm ngập và Aedes (r ~ 0,90) — đưa đồng thời cả 3 vào tập mẫu nhỏ N=28 gây đa cộng tuyến nặng mà không mang lại thông tin mới."),
        ],
    },
    "cv_oof_traj": {
        "title": "📉 Quỹ đạo Dự báo Ngoài mẫu Expanding-Window CV (10 Mô hình · 16 tháng OOF)",
        "subtitle": "So sánh độ bám đường cong dịch của 5 Baselines & 5 ML trước giai đoạn Holdout khóa T08–T10/2026",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Cho thấy từng điểm dự báo thử (OOF) qua 6 vòng mở rộng từ 03/2025 đến 07/2026."),
            ("Cách đọc trục & màu sắc:", "Đường đen là chuỗi thực tế; đường xanh dương đậm là quán quân CV Ridge Regression; đường xám/hồng là các baseline Persistence & ETS."),
            ("Kết luận thực tế:", "Ridge Regression bám sát xu hướng nhất trên toàn tập CV (R² = 0,709; RMSE_log = 0,375), vượt nhóm cây/kernel và nhỉnh hơn các baseline đơn biến."),
        ],
    },
    "merger_sensitivity": {
        "title": "🧭 Nhạy cảm Mốc Sáp Nhập: Toàn chuỗi 13 trạm (N=28) vs Chỉ Tiền Sáp Nhập (N=15)",
        "subtitle": "Kiểm tra kết luận có thay đổi không khi loại hẳn toàn bộ giai đoạn từ T06/2025 trở đi",
        "bullets": [
            ("Biểu đồ cho biết gì?", "So sánh CV Real MAPE (%) trên toàn chuỗi 13 trạm đồng nhất vs khi cắt bỏ hoàn toàn các tháng từ 06/2025 trở đi."),
            ("Cách đọc trục & màu sắc:", "Cột xanh dương là toàn chuỗi sau chuẩn hóa inc_pw (N=28); cột cam là chỉ dữ liệu tiền sáp nhập <=05/2025 (N=15)."),
            ("Kết luận thực tế:", "Khi chỉ giữ giai đoạn tiền sáp nhập (N=15), các baseline đơn giản (Persistence 23,49%, ETS 23,69%, ARIMA 26,18%) đánh bại MỌI mô hình ML (Ridge 26,67%, MLP 30,92%) — cho thấy lợi thế ML chỉ xuất hiện khi có đủ độ dài chuỗi qua chuẩn hóa."),
        ],
    },
    "label_uncertainty": {
        "title": "⚖️ Lan Truyền Sai Số Nhãn Ước Lượng & Tuần Đại Diện (4 Chế Độ Huấn Luyện)",
        "subtitle": "So sánh công bằng trên cùng tập OOF tháng đủ tổng 100%: Unweighted vs Weighted vs MC Noise vs Complete-Only",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Đánh giá xem sai số của 10 tháng tuần đại diện và 1 tháng ước lượng (02/2026) ảnh hưởng ra sao tới sai số CV trên các tháng đủ 100%."),
            ("Cách đọc trục & màu sắc:", "4 cột tương ứng 4 chế độ từ trái sang phải: không trọng số, trọng số nghịch phương sai, Monte Carlo nhiễu nhãn qua 10 seeds, và lọc chỉ train trên nhãn đủ 100%."),
            ("Kết luận thực tế:", "Trọng số nghịch phương sai giúp giảm CV Complete MAPE của Ridge (15,85% → 15,00%) và SVR (36,96% → 33,64%); trong khi bỏ hẳn nhãn tuần đại diện làm đứt cỡ mẫu và tăng sai số (21,22%)."),
        ],
    },
    "xai_perm": {
        "title": "🎯 OOF Permutation Importance Ngoài Mẫu (Ridge · MLPRegressor · SVR)",
        "subtitle": "Đo mức tăng sai số MAE_log ngoài mẫu (out-of-fold) khi xáo trộn từng biến trong 5 đặc trưng S2 (n_repeats = 30)",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Đo tầm quan trọng ngoài mẫu trên từng fold CV (tránh thổi phồng in-sample) của quán quân CV (Ridge Regression) cùng MLPRegressor & SVR."),
            ("Cách đọc trục & màu sắc:", "Thanh càng dài sang phải nghĩa là xáo trộn biến đó làm sai số log(inc_pw) ngoài mẫu tăng càng mạnh."),
            ("Kết luận thực tế:", "Quán tính dịch (log_inc_lag1, log_inc_lag2) kết hợp chu kỳ mùa (month_sin/cos) và mưa trễ 1 tháng (rain_lag1) là cấu trúc cốt lõi ổn định nhất."),
        ],
    },
    "models_3m_bar": {
        "title": "📊 Đối chiếu Dự báo 3 Tháng (12/2026 – 02/2027) giữa Các Mô hình",
        "subtitle": "So sánh trực tiếp nhóm Baselines (gồm AR(1), ETS, ARIMA, Persistence) & 5 Mô hình ML",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Đặt cạnh nhau chiều cao cột dự báo của tất cả các phương pháp cho 12/2026 (5w), 01/2027 (4w) và 02/2027 (4w)."),
            ("Cách đọc trục & màu sắc:", "Các mô hình ML ngoại sinh và Seasonal-Naive/ARIMA nắm bắt xu hướng hạ nhiệt mùa khô, trong khi Persistence giữ tỷ suất ngang đỉnh 11/2026."),
            ("Kết luận thực tế:", "Quán quân CV Ridge Regression dự báo 7.732 → 5.026 → 3.348 ca, đồng thuận xu hướng giảm với MLPRegressor và ARIMA (AICc)."),
        ],
    },
}


def load_experiment_v2_summary(path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Nạp dữ liệu tổng hợp, ưu tiên bản có `generated_at` mới nhất giữa MongoDB và file JSON cục bộ."""
    if path is not None:
        p = Path(path)
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else None
            except Exception:
                return None

    mongo_doc: Optional[Dict[str, Any]] = None
    if mongo_data_service and mongo_data_service.is_connected:
        doc = mongo_data_service.load_json_document("hcmc_experiment_v2_summary")
        if isinstance(doc, dict):
            mongo_doc = doc

    local_doc: Optional[Dict[str, Any]] = None
    target = getattr(
        paths,
        "HCMC_EXPERIMENT_V2_SUMMARY_JSON",
        paths.PROCESSED_DIR / "hcmc_experiment_v2_summary.json",
    )
    if target.exists():
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                local_doc = data
        except Exception:
            local_doc = None

    if mongo_doc is not None and local_doc is not None:
        return local_doc if str(local_doc.get("generated_at") or "") > str(mongo_doc.get("generated_at") or "") else mongo_doc
    return mongo_doc if mongo_doc is not None else local_doc


def get_v2_kpi_snapshot(summary: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Trích xuất KPI chuẩn hóa phục vụ Hero & 3 thẻ dự báo chính thức."""
    if not isinstance(summary, dict) or not summary.get("official_forecast"):
        return None

    hist_rows = sorted(
        list(summary.get("historical_series_2024_2026") or []),
        key=lambda r: (int(r.get("year", 0)), int(r.get("month", 0))),
    )
    latest_cases = 0
    latest_period = "Tháng 11/2026"
    latest_is_imputed = True
    latest_err_abs = 0
    if hist_rows:
        last = hist_rows[-1]
        latest_cases = int(round(float(last.get("cases") or 0)))
        latest_period = f"Tháng {int(last.get('month', 11)):02d}/{int(last.get('year', 2026))}"
        latest_is_imputed = bool(last.get("is_imputed", False))
        latest_err_abs = int(round(float(last.get("err_abs") or 0)))

    best = summary.get("best_model") or {}
    cv_mape = best.get("cv_real_mape_pct")
    if cv_mape is None:
        cv_mape = best.get("combined_mape_pct") or 0.0
    return {
        "latest_cases": latest_cases,
        "latest_period": latest_period,
        "latest_is_imputed": latest_is_imputed,
        "latest_err_abs": latest_err_abs,
        "best_model_name": str(best.get("name") or "Ridge Regression"),
        "selection_criterion": str(best.get("selection_criterion") or "CV_Real_MAPE (%)"),
        "cv_real_mape_pct": float(cv_mape),
        "cv_real_mape_std": float(best.get("cv_real_mape_std") or 0.0),
        "combined_mape_pct": float(best.get("combined_mape_pct") or cv_mape),
        "holdout_mape_pct": float(best.get("holdout_mape_pct") or 0.0),
        "holdout_mape_std": float(best.get("holdout_mape_std") or 0.0),
        "official_forecast": list(summary.get("official_forecast") or []),
        "thresholds": dict(summary.get("outbreak_alert_thresholds_inc_pw") or {}),
    }


def build_chart_header_info_html(
    title: str,
    subtitle: str = "",
    bullets: Optional[List[Tuple[str, str]]] = None,
    badge_tooltip: str = "Bấm ký hiệu (!) để xem giải thích biểu đồ",
) -> str:
    """Dựng tiêu đề biểu đồ kèm ký hiệu `!` khoanh tròn bật/tắt hộp giải thích HTML5."""
    items_html = []
    for lead, body in bullets or []:
        lead_esc = html.escape(str(lead or ""), quote=True)
        body_esc = html.escape(str(body or ""), quote=True)
        items_html.append(f"<li><strong>{lead_esc}</strong> {body_esc}</li>")
    list_block = f'<ul class="dw-info-list">{"".join(items_html)}</ul>' if items_html else ""
    sub_block = f'<span class="dw-info-sub">{html.escape(subtitle, quote=True)}</span>' if subtitle else ""
    return (
        f'<details class="dw-info-details">'
        f'<summary class="dw-info-summary" title="{html.escape(badge_tooltip, quote=True)}">'
        f'<div class="dw-info-title-wrap">'
        f'<span class="dw-info-title">{html.escape(title, quote=True)}</span>'
        f"{sub_block}"
        f"</div>"
        f'<span class="dw-info-badge" aria-label="Giải thích biểu đồ">!</span>'
        f"</summary>"
        f'<div class="dw-info-panel">{list_block}</div>'
        f"</details>"
    )


def get_explanation_html(chart_key: str, *, override_title: Optional[str] = None) -> str:
    """Sinh HTML tiêu đề + ký hiệu `!` khoanh tròn từ từ điển `CHART_EXPLANATIONS`."""
    spec = CHART_EXPLANATIONS.get(chart_key, {})
    return build_chart_header_info_html(
        title=override_title or spec.get("title", "Biểu đồ phân tích"),
        subtitle=spec.get("subtitle", ""),
        bullets=spec.get("bullets", []),
    )


def _empty_fig(title: str, message: str = "Chưa đủ dữ liệu để hiển thị biểu đồ.") -> go.Figure:
    fig = go.Figure()
    fig.add_annotation(text=message, x=0.5, y=0.5, xref="paper", yref="paper", showarrow=False, font=dict(size=15))
    fig.update_layout(title=title, height=340, xaxis=dict(visible=False), yaxis=dict(visible=False))
    return fig


def _month_end_strs(rows: List[Dict[str, Any]]) -> List[str]:
    dates = pd.to_datetime(
        pd.DataFrame([{"year": int(r["year"]), "month": int(r["month"]), "day": 1} for r in rows])
    ) + pd.offsets.MonthEnd(0)
    return [d.strftime("%Y-%m-%d") for d in dates]


def _apply_clean_dashboard_layout(
    fig: go.Figure,
    *,
    height: int,
    legend_y: float = -0.18,
    margin_l: int = 45,
    margin_r: int = 25,
    margin_t: int = 45,
    margin_b: int = 110,
    show_legend: bool = True,
    extra_layout: Optional[Dict[str, Any]] = None,
) -> go.Figure:
    """Đặt legend ngang phía dưới biểu đồ và nới margin/khoảng cách để tránh chồng chữ trên Dashboard."""
    fig.update_annotations(font_size=13)
    kwargs: Dict[str, Any] = {
        "height": height,
        "margin": dict(l=margin_l, r=margin_r, t=margin_t, b=margin_b),
        "showlegend": show_legend,
    }
    if show_legend:
        kwargs["legend"] = dict(
            orientation="h",
            x=0.5,
            xanchor="center",
            y=legend_y,
            yanchor="top",
            font=dict(size=11),
            itemwidth=30,
        )
    if extra_layout:
        kwargs.update(extra_layout)
    fig.update_layout(**kwargs)
    return fig


def build_forecast_3m_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ 1: Chuỗi HCDC 2024–11/2026 + Dự báo 3 tháng 12/2026–02/2027 + Ngưỡng P75/P90."""
    if not summary or not summary.get("historical_series_2024_2026") or not summary.get("official_forecast"):
        return _empty_fig("Dự báo SXH TP.HCM 3 tháng (12/2026 – 02/2027)")

    hist_df = pd.DataFrame(summary["historical_series_2024_2026"]).sort_values(["year", "month"]).reset_index(drop=True)
    fc_df = pd.DataFrame(summary["official_forecast"]).sort_values(["year", "month"]).reset_index(drop=True)
    fc_df["date"] = _month_end_strs(fc_df.to_dict("records"))

    if "data_source" in hist_df.columns:
        obs_df = hist_df.loc[hist_df["data_source"] == "complete"]
        rep_df = hist_df.loc[hist_df["data_source"] == "rep_week"]
        imp_df = hist_df.loc[hist_df["data_source"] == "imputed"]
    else:
        obs_df = hist_df.loc[~hist_df["is_imputed"]]
        rep_df = hist_df.iloc[0:0]
        imp_df = hist_df.loc[hist_df["is_imputed"]]

    best_name = str((summary.get("best_model") or {}).get("name") or "Ridge Regression")
    anchor_date = str(hist_df["date"].iloc[-1])
    anchor_val = float(hist_df["cases"].iloc[-1])
    anchor_err = float(hist_df["err_abs"].iloc[-1] or 0.0)

    fc_dates = [anchor_date] + list(fc_df["date"])
    fc_vals = [anchor_val] + [float(v) for v in fc_df["Ca dự báo"]]
    fc_up = [anchor_val + anchor_err] + [float(v) for v in fc_df["upper"]]
    fc_lo = [max(0.0, anchor_val - anchor_err)] + [float(v) for v in fc_df["lower"]]
    has_pi95 = "lower_95" in fc_df.columns and "upper_95" in fc_df.columns
    fc_up95 = ([anchor_val + anchor_err] + [float(v) for v in fc_df["upper_95"]]) if has_pi95 else []
    fc_lo95 = ([max(0.0, anchor_val - anchor_err)] + [float(v) for v in fc_df["lower_95"]]) if has_pi95 else []

    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=hist_df["date"], y=hist_df["cases"], mode="lines",
        line=dict(color="#94A3B8", width=1.8), name="Chuỗi lịch sử (2024–11/2026)",
    ))
    fig.add_trace(go.Scatter(
        x=obs_df["date"], y=obs_df["cases"], mode="markers+lines",
        line=dict(color="#0284C7", width=2.4), marker=dict(size=7, color="#0284C7"),
        name="Đủ tổng tháng HCDC" if not rep_df.empty else "Số liệu thật HCDC",
    ))
    if not rep_df.empty:
        fig.add_trace(go.Scatter(
            x=rep_df["date"], y=rep_df["cases"], mode="markers",
            marker=dict(size=8, color="#0D9488", symbol="square"),
            error_y=dict(type="data", array=rep_df["err_abs"].fillna(0).tolist(), visible=True, color="#2DD4BF"),
            name="Tuần đại diện (± sai số)",
        ))
    fig.add_trace(go.Scatter(
        x=imp_df["date"], y=imp_df["cases"], mode="markers",
        marker=dict(size=8, color="#EA580C", symbol="diamond"),
        error_y=dict(type="data", array=imp_df["err_abs"].fillna(0).tolist(), visible=True, color="#FB923C"),
        name="Ước lượng tích lũy ± sai số" if not rep_df.empty else "Tháng ước lượng ± sai số",
    ))
    if has_pi95:
        fig.add_trace(go.Scatter(
            x=fc_dates + fc_dates[::-1], y=fc_up95 + fc_lo95[::-1],
            fill="toself", fillcolor="rgba(22, 163, 74, 0.08)",
            line=dict(color="rgba(255,255,255,0)"), hoverinfo="skip",
            name=f"PI 95% thang log ({best_name})",
        ))
    fig.add_trace(go.Scatter(
        x=fc_dates + fc_dates[::-1], y=fc_up + fc_lo[::-1],
        fill="toself", fillcolor="rgba(22, 163, 74, 0.22)" if has_pi95 else "rgba(22, 163, 74, 0.16)",
        line=dict(color="rgba(255,255,255,0)"), hoverinfo="skip",
        name=f"PI 80% thang log ({best_name})" if has_pi95 else f"Vùng bất định ({best_name})",
    ))
    fig.add_trace(go.Scatter(
        x=fc_dates, y=fc_vals, mode="lines+markers+text",
        text=[""] + [f"{v:,.0f}" for v in fc_df["Ca dự báo"]],
        textposition="top center",
        line=dict(color="#16A34A", width=3.2), marker=dict(size=9, color="#16A34A"),
        name=f"Dự báo chính ({best_name})",
    ))

    comp_map = summary.get("model_comparison_forecasts") or {}
    for alt_name, alt_color in [
        ("Persistence (Lag-1)", "#475569"),
        ("ETS (AICc)", "#EC4899"),
        ("ARIMA (AICc)", "#8B5CF6"),
        ("MLPRegressor", "#0D9488"),
        ("Ridge Regression", "#0284C7"),
        ("XGBoost Regressor", "#9333EA"),
        ("Seasonal Incidence Baseline", "#F59E0B"),
    ]:
        if alt_name != best_name and alt_name in comp_map:
            alt_df = pd.DataFrame(comp_map[alt_name]).sort_values(["year", "month"])
            fig.add_trace(go.Scatter(
                x=fc_dates, y=[anchor_val] + [float(v) for v in alt_df["Ca dự báo"]],
                mode="lines+markers", line=dict(color=alt_color, width=1.6, dash="dot"),
                name=f"Đối chứng: {alt_name}",
            ))

    thr = summary.get("outbreak_alert_thresholds_inc_pw") or {}
    thr_high = thr.get("equiv_4w_cases_2027_high")
    thr_vhigh = thr.get("equiv_4w_cases_2027_very_high")
    if thr_high:
        fig.add_hline(
            y=float(thr_high), line_color="#EA580C", line_dash="dot",
            annotation_text=f"Ngưỡng Cao P75 (4w ≈ {float(thr_high):,.0f} ca)",
            annotation_position="bottom left",
        )
    if thr_vhigh:
        fig.add_hline(
            y=float(thr_vhigh), line_color="#DC2626", line_dash="dash",
            annotation_text=f"Ngưỡng Rất cao P90 (4w ≈ {float(thr_vhigh):,.0f} ca)",
            annotation_position="top left",
        )
    fig.add_vline(x="2025-07-01", line_color="#DC2626", line_dash="dash", line_width=1.5)
    fig.add_annotation(x="2025-07-01", y=1.03, yref="paper", yanchor="bottom", showarrow=False, text="Sáp nhập 1/7/2025", font=dict(color="#DC2626", size=11.5))
    _apply_clean_dashboard_layout(
        fig,
        height=600,
        legend_y=-0.20,
        margin_l=50,
        margin_r=25,
        margin_t=40,
        margin_b=165,
        extra_layout={"xaxis_title": "Thời gian", "yaxis_title": "Số ca mắc / tháng"},
    )
    return fig


def build_pop_normalization_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ 2: So sánh Ca mắc thô/tháng vs Tỷ suất chuẩn hóa inc_pw (ca/100k dân/tuần)."""
    if not summary or not summary.get("historical_series_2024_2026"):
        return _empty_fig("Chuẩn hóa Dân số & Tuần ISO")

    hist_df = pd.DataFrame(summary["historical_series_2024_2026"]).sort_values(["year", "month"]).reset_index(drop=True)
    if "data_source" in hist_df.columns:
        obs_df = hist_df.loc[hist_df["data_source"] == "complete"]
        rep_df = hist_df.loc[hist_df["data_source"] == "rep_week"]
        imp_df = hist_df.loc[hist_df["data_source"] == "imputed"]
    else:
        obs_df = hist_df.loc[~hist_df["is_imputed"]]
        rep_df = hist_df.iloc[0:0]
        imp_df = hist_df.loc[hist_df["is_imputed"]]

    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.12,
        subplot_titles=(
            "Ca mắc thô / tháng (Có bước nhảy cơ học tại mốc sáp nhập 1/7/2025)",
            "Tỷ suất chuẩn hóa dân số: inc_pw (ca / 100.000 dân / tuần)",
        ),
    )
    fig.add_trace(go.Scatter(x=hist_df["date"], y=hist_df["cases"], mode="lines", line=dict(color="#94A3B8", width=1.6, dash="dot"), name="Chuỗi ca thô"), row=1, col=1)
    fig.add_trace(go.Scatter(x=obs_df["date"], y=obs_df["cases"], mode="markers+lines", line=dict(color="#0284C7", width=2.2), marker=dict(size=7), name="Đủ tổng tháng" if not rep_df.empty else "Số liệu thật"), row=1, col=1)
    if not rep_df.empty:
        fig.add_trace(go.Scatter(
            x=rep_df["date"], y=rep_df["cases"], mode="markers",
            marker=dict(size=8, color="#0D9488", symbol="square"),
            error_y=dict(type="data", array=rep_df["err_abs"].fillna(0).tolist(), visible=True, color="#2DD4BF"),
            name="Tuần đại diện (± sai số)",
        ), row=1, col=1)
    fig.add_trace(go.Scatter(
        x=imp_df["date"], y=imp_df["cases"], mode="markers",
        marker=dict(size=8, color="#EA580C", symbol="diamond"),
        error_y=dict(type="data", array=imp_df["err_abs"].fillna(0).tolist(), visible=True, color="#FB923C"),
        name="Ước lượng tích lũy ± sai số" if not rep_df.empty else "Tháng ước lượng ± sai số",
    ), row=1, col=1)
    fig.add_trace(go.Scatter(
        x=hist_df["date"], y=hist_df["inc_pw"], mode="lines+markers",
        line=dict(color="#0F766E", width=2.5), marker=dict(size=6, color="#0F766E"),
        name="Tỷ suất inc_pw (/100k dân/tuần)",
    ), row=2, col=1)
    for r_idx in (1, 2):
        fig.add_vline(x="2025-07-01", line_color="#DC2626", line_dash="dash", line_width=1.5, row=r_idx, col=1)
    _apply_clean_dashboard_layout(fig, height=580, legend_y=-0.12, margin_l=50, margin_r=25, margin_t=45, margin_b=105)
    return fig


def build_benchmark_6models_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ 3: Holdout khóa T08–T10/2026 & So sánh Expanding CV Real MAPE (± std) của các mô hình."""
    if not summary or not summary.get("benchmark_6_models") or not summary.get("holdout_detail"):
        return _empty_fig("Đối chứng các mô hình (Baselines + ML)")

    bench_df = pd.DataFrame(summary["benchmark_6_models"])
    ho_df = pd.DataFrame(summary["holdout_detail"])
    best_name = str((summary.get("best_model") or {}).get("name") or "Ridge Regression")

    fig = make_subplots(
        rows=1, cols=2, column_widths=[0.44, 0.56], horizontal_spacing=0.11,
        subplot_titles=("Holdout khóa T08–T10/2026", "CV Real MAPE (± std) vs Holdout (%)"),
    )
    fig.add_trace(go.Scatter(
        x=ho_df["Tháng/Năm"], y=ho_df["Thực tế"], mode="lines+markers",
        name="Thực tế", line=dict(color="#0F172A", width=3.2), marker=dict(size=9),
    ), row=1, col=1)
    palette = {
        "Ridge Regression": "#0284C7",
        "MLPRegressor": "#0D9488",
        "Persistence (Lag-1)": "#475569",
        "Persistence x Seasonal Factor": "#64748B",
        "AR(1)": "#0EA5E9",
        "ETS (AICc)": "#EC4899",
        "ARIMA (AICc)": "#8B5CF6",
        "Seasonal-Naive (Lag-12)": "#B45309",
        "Seasonal Mean Baseline": "#F59E0B",
        "XGBoost Regressor": "#16A34A",
        "RandomForestRegressor": "#9333EA",
        "SVR (RBF)": "#DC2626",
        "Seasonal Incidence Baseline": "#F59E0B",
    }
    for m_name, col in palette.items():
        if m_name in ho_df.columns:
            fig.add_trace(go.Scatter(
                x=ho_df["Tháng/Năm"], y=ho_df[m_name], mode="lines+markers",
                name=m_name,
                line=dict(color=col, width=2.8 if m_name == best_name else 1.6, dash="solid" if m_name == best_name else "dot"),
            ), row=1, col=1)

    cv_err = bench_df["CV_Real_MAPE_std (%)"].fillna(0).tolist() if "CV_Real_MAPE_std (%)" in bench_df.columns else None
    ho_err = bench_df["Holdout_MAPE_std (%)"].fillna(0).tolist() if "Holdout_MAPE_std (%)" in bench_df.columns else None
    fig.add_trace(go.Bar(
        x=bench_df["Mô hình"], y=bench_df["CV_Real_MAPE (%)"],
        error_y=dict(type="data", array=cv_err, visible=True) if cv_err is not None else None,
        name="CV 1-step MAPE (%)", marker_color="#0284C7",
    ), row=1, col=2)
    if "CV_hstep_MAPE (%)" in bench_df.columns:
        fig.add_trace(go.Bar(
            x=bench_df["Mô hình"], y=bench_df["CV_hstep_MAPE (%)"],
            name="CV h-step đệ quy (%)", marker_color="#94A3B8",
        ), row=1, col=2)
    fig.add_trace(go.Bar(
        x=bench_df["Mô hình"], y=bench_df["Holdout_MAPE (%)"],
        error_y=dict(type="data", array=ho_err, visible=True) if ho_err is not None else None,
        name="Holdout khóa (%)", marker_color="#0D9488",
    ), row=1, col=2)
    fig.update_xaxes(tickangle=-35, automargin=True, row=1, col=2)
    fig.update_yaxes(title_text="Số ca / tháng", row=1, col=1)
    fig.update_yaxes(title_text="MAPE (%)", row=1, col=2)
    _apply_clean_dashboard_layout(
        fig,
        height=640,
        legend_y=-0.38,
        margin_l=50,
        margin_r=25,
        margin_t=45,
        margin_b=210,
        extra_layout={"barmode": "group"},
    )
    return fig


def build_ablation_4stages_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ 4: Ablation Study thuần CV (S1 → S2 → S4) đo đóng góp từng nhóm đặc trưng."""
    if not summary or not summary.get("ablation_study"):
        return _empty_fig("Ablation Study Thuần CV")

    ab_df = pd.DataFrame(summary["ablation_study"])
    best_name = str((summary.get("best_model") or {}).get("name") or "Ridge Regression")
    is_cv_only = "TB 5 ML Models CV_MAPE (%)" in ab_df.columns

    fig = go.Figure()
    if is_cv_only:
        best_col = f"{best_name} CV_MAPE (%)"
        if best_col not in ab_df.columns:
            cands = [c for c in ab_df.columns if c.endswith("CV_MAPE (%)") and not c.startswith(("MLP", "XGBoost", "Persistence", "TB 5"))]
            best_col = cands[0] if cands else "TB 5 ML Models CV_MAPE (%)"
        fig.add_trace(go.Bar(
            x=ab_df["Giai đoạn"], y=ab_df[best_col],
            name=best_col, marker_color="#0284C7",
            text=[f"{v:.2f}%" for v in ab_df[best_col]], textposition="outside",
        ))
        if "MLPRegressor CV_MAPE (%)" in ab_df.columns:
            mlp_err = ab_df["MLPRegressor CV_std (%)"].fillna(0).tolist() if "MLPRegressor CV_std (%)" in ab_df.columns else None
            fig.add_trace(go.Bar(
                x=ab_df["Giai đoạn"], y=ab_df["MLPRegressor CV_MAPE (%)"],
                error_y=dict(type="data", array=mlp_err, visible=True) if mlp_err is not None else None,
                name="MLPRegressor CV_MAPE (%)", marker_color="#0D9488",
                text=[f"{v:.2f}%" for v in ab_df["MLPRegressor CV_MAPE (%)"]], textposition="outside",
            ))
        fig.add_trace(go.Bar(
            x=ab_df["Giai đoạn"], y=ab_df["TB 5 ML Models CV_MAPE (%)"],
            name="TB 5 ML Models CV_MAPE (%)", marker_color="#64748B",
            text=[f"{v:.2f}%" for v in ab_df["TB 5 ML Models CV_MAPE (%)"]], textposition="outside",
        ))
        if "Persistence CV_MAPE (%)" in ab_df.columns:
            pers_ref = float(ab_df["Persistence CV_MAPE (%)"].iloc[0])
            fig.add_hline(y=pers_ref, line_color="#475569", line_dash="dash", annotation_text=f"Persistence (Lag-1) = {pers_ref:.2f}%")
        y_title = "CV Real MAPE (%)"
    else:
        best_col = f"{best_name} Combined_MAPE (%)"
        if best_col not in ab_df.columns:
            candidates = [c for c in ab_df.columns if c.endswith("Combined_MAPE (%)") and not c.startswith(("XGBoost", "TB 5"))]
            best_col = candidates[0] if candidates else "XGBoost Combined_MAPE (%)"
        fig.add_trace(go.Bar(
            x=ab_df["Giai đoạn"], y=ab_df[best_col],
            name=best_col.replace(" Combined_MAPE (%)", " Combined MAPE (%)"),
            marker_color="#0D9488",
            text=[f"{v:.2f}%" for v in ab_df[best_col]], textposition="outside",
        ))
        if "XGBoost Combined_MAPE (%)" in ab_df.columns:
            fig.add_trace(go.Bar(
                x=ab_df["Giai đoạn"], y=ab_df["XGBoost Combined_MAPE (%)"],
                name="XGBoost Combined MAPE (%)", marker_color="#16A34A",
                text=[f"{v:.2f}%" for v in ab_df["XGBoost Combined_MAPE (%)"]], textposition="outside",
            ))
        if "TB 5 ML Models Combined_MAPE (%)" in ab_df.columns:
            fig.add_trace(go.Bar(
                x=ab_df["Giai đoạn"], y=ab_df["TB 5 ML Models Combined_MAPE (%)"],
                name="TB 5 ML Models Combined MAPE (%)", marker_color="#64748B",
                text=[f"{v:.2f}%" for v in ab_df["TB 5 ML Models Combined_MAPE (%)"]], textposition="outside",
            ))
        y_title = "Combined MAPE (%)"

    fig.update_xaxes(tickangle=-15)
    _apply_clean_dashboard_layout(
        fig,
        height=490,
        legend_y=-0.22,
        margin_l=50,
        margin_r=25,
        margin_t=35,
        margin_b=115,
        extra_layout={"yaxis_title": y_title, "barmode": "group"},
    )
    return fig


def build_spearman_vif_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ 5: Ma trận tương quan Spearman & Chỉ số đa cộng tuyến VIF."""
    if not summary or not summary.get("spearman_matrix") or not summary.get("feature_diagnostics"):
        return _empty_fig("Chẩn đoán Spearman & VIF")

    sp = summary["spearman_matrix"]
    diag_df = pd.DataFrame(summary["feature_diagnostics"]).sort_values("VIF", ascending=True)
    n_feat = len(diag_df)
    lbl_prefix = f"{n_feat} Đặc trưng S2" if n_feat <= 6 else f"{n_feat} Đặc trưng"

    fig = make_subplots(
        rows=1, cols=2, column_widths=[0.55, 0.45], horizontal_spacing=0.22,
        subplot_titles=(f"Ma trận Spearman ({lbl_prefix} + Target)", "Chỉ số Đa cộng tuyến VIF"),
    )
    vals = np.asarray(sp["values"], dtype=float)
    fig.add_trace(go.Heatmap(
        z=vals, x=sp["labels"], y=sp["labels"],
        colorscale="RdBu", zmid=0, zmin=-1, zmax=1,
        text=np.round(vals, 2), texttemplate="%{text}", textfont=dict(size=9),
        showscale=True, colorbar=dict(x=0.47, len=0.80, thickness=12),
    ), row=1, col=1)
    fig.add_trace(go.Bar(
        x=diag_df["VIF"], y=diag_df["Đặc trưng"], orientation="h",
        marker_color=["#DC2626" if v > 10 else ("#F59E0B" if v > 5 else "#0284C7") for v in diag_df["VIF"]],
        text=[f"{v:.2f}" for v in diag_df["VIF"]], textposition="outside",
        showlegend=False,
    ), row=1, col=2)
    fig.add_vline(x=5.0, line_color="#F59E0B", line_dash="dot", row=1, col=2)
    fig.add_vline(x=10.0, line_color="#DC2626", line_dash="dash", row=1, col=2)
    fig.update_xaxes(tickangle=-25, row=1, col=1)
    fig.update_xaxes(range=[0, max(12.0, float(diag_df["VIF"].max()) * 1.25)], row=1, col=2)
    _apply_clean_dashboard_layout(
        fig,
        height=490,
        margin_l=110,
        margin_r=30,
        margin_t=45,
        margin_b=75,
        show_legend=False,
    )
    return fig


def build_xai_global_beeswarm_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ 6: Tầm quan trọng toàn cục (% SHAP) & Biểu đồ đàn ong Beeswarm."""
    if not summary or not summary.get("xai_global") or not summary.get("shap_beeswarm"):
        return _empty_fig("Giải thích Mô hình Toàn cục (XAI / SHAP)")

    xai_df = pd.DataFrame(summary["xai_global"]).iloc[::-1].reset_index(drop=True)
    bs = summary["shap_beeswarm"]
    series = bs.get("series") or []

    fig = make_subplots(
        rows=1, cols=2, column_widths=[0.46, 0.54], horizontal_spacing=0.18,
        subplot_titles=("Tầm quan trọng Toàn cục (% Đóng góp SHAP)", bs.get("method", "SHAP Beeswarm")),
    )
    fig.add_trace(go.Bar(y=xai_df["Đặc trưng"], x=xai_df["XGBoost Share (%)"], name="XGBoost TreeSHAP (%)", orientation="h", marker_color="#16A34A"), row=1, col=1)
    fig.add_trace(go.Bar(y=xai_df["Đặc trưng"], x=xai_df["Ridge Share (%)"], name="Ridge LinearSHAP (%)", orientation="h", marker_color="#0284C7"), row=1, col=1)

    rng = np.random.default_rng(42)
    feat_names = []
    for rank_idx, item in enumerate(series):
        fname = str(item["feature"])
        feat_names.append(fname)
        shap_vals = item["shap_values"]
        raw_vals = item["raw_values"]
        norm_vals = item["norm_values"]
        y_jitter = rank_idx + rng.uniform(-0.22, 0.22, size=len(shap_vals))
        is_last = rank_idx == len(series) - 1
        fig.add_trace(go.Scatter(
            x=shap_vals, y=y_jitter, mode="markers",
            marker=dict(
                size=7, color=norm_vals, colorscale="RdBu_r", cmin=0, cmax=1, opacity=0.86,
                showscale=is_last,
                colorbar=dict(title="Giá trị<br>(Thấp→Cao)", x=1.02, thickness=12) if is_last else None,
            ),
            text=[f"{fname}={rv:.2f} | SHAP={sv:+.3f}" for rv, sv in zip(raw_vals, shap_vals)],
            hoverinfo="text", showlegend=False,
        ), row=1, col=2)

    fig.update_yaxes(tickvals=list(range(len(feat_names))), ticktext=feat_names, row=1, col=2)
    fig.add_vline(x=0.0, line_color="#64748B", line_dash="dash", row=1, col=2)
    _apply_clean_dashboard_layout(
        fig,
        height=510,
        legend_y=-0.16,
        margin_l=110,
        margin_r=70,
        margin_t=45,
        margin_b=100,
        extra_layout={"barmode": "group"},
    )
    return fig


def build_xai_local_forecast_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ 7: Đóng góp cục bộ (Local SHAP) cho từng tháng dự báo 12/2026–02/2027."""
    local_info = (summary or {}).get("xai_local_forecast") or {}
    rows = local_info.get("rows") or []
    if not rows:
        return _empty_fig("Giải thích Cục bộ (Local SHAP)")

    local_df = pd.DataFrame(rows)
    fc_labels = local_df["Tháng"].tolist()
    feat_cols = [c for c in local_df.columns if c not in ("Tháng", "Base log(inc_pw)")]
    driver_colors = ["#0284C7", "#0369A1", "#64748B", "#94A3B8", "#16A34A", "#15803D", "#22C55E", "#F59E0B", "#DC2626", "#7C3AED"]

    fig = go.Figure()
    for idx, feat in enumerate(feat_cols):
        fig.add_trace(go.Bar(
            name=feat, x=fc_labels, y=local_df[feat].tolist(),
            marker_color=driver_colors[idx % len(driver_colors)],
        ))
    _apply_clean_dashboard_layout(
        fig,
        height=460,
        legend_y=-0.20,
        margin_l=50,
        margin_r=25,
        margin_t=35,
        margin_b=105,
        extra_layout={
            "xaxis_title": "Tháng dự báo",
            "yaxis_title": "Đóng góp vào log(inc_pw) so với nền",
            "barmode": "relative",
        },
    )
    return fig


def _fmt_vi_int(val: Any) -> str:
    try:
        return f"{int(round(float(val))):,}".replace(",", ".")
    except Exception:
        return "0"


def build_raw_data_audit_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ xử lý 1 (Pha 2): Ma trận kiểm kê 35 tháng HCDC (2024–2026) & Tổng hợp tháng thật vs tháng trống."""
    audit = (summary or {}).get("raw_data_audit") or {}
    ann = audit.get("annual_summary") or []
    z_mat = audit.get("status_matrix") or []
    if not ann or not z_mat:
        return _empty_fig("Kiểm kê dữ liệu gốc HCDC (01/2024 – 11/2026)")

    years = [str(y) for y in (audit.get("years") or [2024, 2025, 2026])]
    months_num = [int(m) for m in (audit.get("months") or list(range(1, 13)))]
    months_lbl = [f"T{m:02d}" for m in months_num]
    obs_mat = audit.get("observed_matrix") or [[None] * len(years) for _ in months_num]
    fill_mat = audit.get("filled_matrix") or [[None] * len(years) for _ in months_num]

    is_4tier = any(int(v) >= 2 for row in z_mat for v in row)
    cell_text: List[List[str]] = []
    hover_text: List[List[str]] = []
    for r_idx, m_num in enumerate(months_num):
        t_row: List[str] = []
        h_row: List[str] = []
        for c_idx, yr_str in enumerate(years):
            st_v = int(z_mat[r_idx][c_idx])
            obs_v = obs_mat[r_idx][c_idx]
            fill_v = fill_mat[r_idx][c_idx]
            if (is_4tier and st_v == 2) or (not is_4tier and st_v == 1 and obs_v is not None):
                val_num = obs_v if obs_v is not None else fill_v
                val_s = _fmt_vi_int(val_num)
                t_row.append(val_s)
                h_row.append(f"<b>T{m_num:02d}/{yr_str}</b><br>Trạng thái: Đủ tổng tháng HCDC<br>Số ca gốc: {val_s} ca")
            elif is_4tier and st_v == 1:
                val_s = f"~{_fmt_vi_int(fill_v)}†" if fill_v is not None else "Đại diện"
                t_row.append(val_s)
                fill_full = f"{_fmt_vi_int(fill_v)} ca" if fill_v is not None else "Chưa quy đổi"
                h_row.append(f"<b>T{m_num:02d}/{yr_str}</b><br>Trạng thái: Tuần đại diện thực đo (quy đổi tuần ISO)<br>Số ca quy đổi: {fill_full}")
            elif st_v == 0:
                val_s = f"~{_fmt_vi_int(fill_v)}*" if fill_v is not None else "Trống"
                t_row.append(val_s)
                fill_full = f"{_fmt_vi_int(fill_v)} ca" if fill_v is not None else "Chưa ước lượng"
                h_row.append(f"<b>T{m_num:02d}/{yr_str}</b><br>Trạng thái: Tháng trống 0w (ước lượng mốc tích lũy)<br>Sau ràng buộc: {fill_full}")
            else:
                t_row.append("Dự báo")
                h_row.append(f"<b>T{m_num:02d}/{yr_str}</b><br>Trạng thái: Kỳ dự báo tương lai (12/2026)")
        cell_text.append(t_row)
        hover_text.append(h_row)

    if is_4tier:
        discrete_cs = [
            [0.0, "#E2E8F0"], [0.25, "#E2E8F0"],
            [0.25, "#FDBA74"], [0.50, "#FDBA74"],
            [0.50, "#5EEAD4"], [0.75, "#5EEAD4"],
            [0.75, "#38BDF8"], [1.0, "#38BDF8"],
        ]
        zmax_v = 2
        left_title = "Ma trận 35 tháng (Lam: Đủ tháng · Ngọc†: Tuần đại diện · Cam*: Ước lượng)"
        right_title = "Cơ cấu nguồn dữ liệu & Tổng ca cả năm"
    else:
        discrete_cs = [
            [0.0, "#E2E8F0"], [0.33, "#E2E8F0"],
            [0.33, "#FDBA74"], [0.66, "#FDBA74"],
            [0.66, "#38BDF8"], [1.0, "#38BDF8"],
        ]
        zmax_v = 1
        left_title = "Ma trận 35 tháng (Xanh: Thật HCDC · Cam: Ước lượng*)"
        right_title = "Cơ cấu tháng thật vs tháng trống & Tổng ca cả năm"

    fig = make_subplots(
        rows=1, cols=2, column_widths=[0.60, 0.40], horizontal_spacing=0.10,
        subplot_titles=(left_title, right_title),
    )
    fig.add_trace(
        go.Heatmap(
            z=z_mat, x=years, y=months_lbl,
            colorscale=discrete_cs, zmin=-1, zmax=zmax_v, showscale=False,
            text=cell_text, texttemplate="%{text}", textfont=dict(size=11, color="#0F172A"),
            hovertext=hover_text, hoverinfo="text",
            xgap=2, ygap=2,
        ),
        row=1, col=1,
    )
    fig.update_yaxes(autorange="reversed", row=1, col=1)

    ann_df = pd.DataFrame(ann)
    yr_x = [str(int(y)) for y in ann_df["year"]]
    has_rep_col = "rep_week_months" in ann_df.columns and int(ann_df["rep_week_months"].sum()) > 0
    fig.add_trace(
        go.Bar(
            x=yr_x, y=ann_df["observed_months"],
            name="Đủ tổng tháng HCDC" if has_rep_col else "Tháng đủ số liệu thật",
            marker_color="#0284C7", text=ann_df["observed_months"], textposition="inside",
        ),
        row=1, col=2,
    )
    if has_rep_col:
        fig.add_trace(
            go.Bar(
                x=yr_x, y=ann_df["rep_week_months"], name="Tuần đại diện",
                marker_color="#0D9488", text=ann_df["rep_week_months"], textposition="inside",
            ),
            row=1, col=2,
        )
    fig.add_trace(
        go.Bar(
            x=yr_x, y=ann_df["missing_months"],
            name="Trống 0w (ước lượng)" if has_rep_col else "Tháng trống ước lượng",
            marker_color="#EA580C", text=ann_df["missing_months"], textposition="inside",
        ),
        row=1, col=2,
    )
    fig.add_trace(
        go.Scatter(
            x=yr_x,
            y=[float(t) + 0.35 for t in ann_df["total_months"]],
            mode="text",
            text=[f"{_fmt_vi_int(t)} ca" for t in ann_df["annual_total"]],
            textposition="top center",
            textfont=dict(size=12),
            showlegend=False,
            hoverinfo="skip",
        ),
        row=1, col=2,
    )
    fig.update_yaxes(title_text="Số tháng", range=[0, 14.5], row=1, col=2)
    _apply_clean_dashboard_layout(
        fig,
        height=510,
        legend_y=-0.16,
        margin_l=45,
        margin_r=25,
        margin_t=45,
        margin_b=95,
        extra_layout={"barmode": "stack"},
    )
    return fig


def build_mom_backtest_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ xử lý 2 (Pha 3A): Tốc độ % MoM theo tháng & Kiểm chứng che ẩn Backtest."""
    mom = (summary or {}).get("mom_seasonality") or []
    bt = (summary or {}).get("imputation_backtest_detail") or []
    if not mom or not bt:
        return _empty_fig("Tốc độ biến động mùa vụ (% MoM) & Backtest")

    mom_df = pd.DataFrame(mom).sort_values("Tháng").reset_index(drop=True)
    bt_df = pd.DataFrame(bt).reset_index(drop=True)
    bt_meta = (summary or {}).get("imputation_backtest") or {}

    m_x = [f"T{int(m):02d}" for m in mom_df["Tháng"]]
    m_y = mom_df["Tốc độ % MoM TB"].astype(float).tolist()
    m_std = [0.0 if pd.isna(v) else float(v) for v in mom_df["Độ lệch chuẩn (%)"]]
    m_colors = ["#EA580C" if v >= 0 else "#0284C7" for v in m_y]

    fig = make_subplots(
        rows=1, cols=2, column_widths=[0.46, 0.54], horizontal_spacing=0.10,
        subplot_titles=(
            "Tốc độ tăng/giảm % MoM TB theo tháng (± độ lệch chuẩn)",
            f"Kiểm chứng che ẩn Leave-One-Year-Out (N={len(bt_df)} tháng)",
        ),
    )
    fig.add_trace(
        go.Bar(
            x=m_x, y=m_y, marker_color=m_colors,
            error_y=dict(type="data", array=m_std, visible=True, color="#64748B"),
            text=[f"{v:+.1f}%" for v in m_y], textposition="outside",
            name="% MoM trung bình", showlegend=False,
        ),
        row=1, col=1,
    )
    fig.add_hline(y=0.0, line_color="#64748B", line_dash="dot", row=1, col=1)
    y_min = min(v - s for v, s in zip(m_y, m_std))
    y_max = max(v + s for v, s in zip(m_y, m_std))
    fig.update_yaxes(title_text="% thay đổi theo tuần", range=[y_min - 18, y_max + 22], row=1, col=1)

    fig.add_trace(
        go.Scatter(
            x=bt_df["Tháng/Năm"], y=bt_df["Thực tế"], mode="lines+markers",
            name="Thực tế (HCDC / Tuần đại diện)", line=dict(color="#0284C7", width=2.8), marker=dict(size=7),
        ),
        row=1, col=2,
    )
    est_col = (
        "Ước lượng % MoM"
        if "Ước lượng % MoM" in bt_df.columns
        else next((c for c in bt_df.columns if "% MoM" in str(c)), bt_df.columns[2])
    )
    fig.add_trace(
        go.Scatter(
            x=bt_df["Tháng/Năm"], y=bt_df[est_col], mode="lines+markers",
            name="Ước lượng % MoM (che ẩn)", line=dict(color="#EA580C", width=2.3, dash="dash"),
            marker=dict(size=8, symbol="diamond"),
            customdata=bt_df["APE (%)"].tolist(),
            hovertemplate="<b>%{x}</b><br>Ước lượng: %{y:,.0f} ca<br>APE: %{customdata:.1f}%<extra></extra>",
        ),
        row=1, col=2,
    )
    if bt_meta:
        fig.add_annotation(
            x=0.03, y=0.96, xref="x2 domain", yref="y2 domain", showarrow=False,
            align="left",
            text=(
                f"<b>MAE:</b> {float(bt_meta.get('mae', 0)):.1f} ca<br>"
                f"<b>RMSE:</b> {float(bt_meta.get('rmse', 0)):.1f} ca<br>"
                f"<b>MAPE:</b> {float(bt_meta.get('mape_pct', 0)):.2f}% · "
                f"<b>Median:</b> {float(bt_meta.get('median_ape_pct', 0)):.2f}%"
            ),
            bgcolor="rgba(255,255,255,0.85)", bordercolor="#CBD5E1", borderwidth=1, borderpad=6,
            font=dict(size=12, color="#0F172A"),
        )
    fig.update_xaxes(tickangle=-45, row=1, col=2)
    fig.update_yaxes(title_text="Số ca / tháng", row=1, col=2)
    _apply_clean_dashboard_layout(fig, height=500, legend_y=-0.26, margin_l=50, margin_r=25, margin_t=45, margin_b=120)
    return fig


def build_imputed_months_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ xử lý 3 (Pha 3B): Chuẩn hóa 10 tháng tuần đại diện & 1 tháng ước lượng 02/2026."""
    imp = (summary or {}).get("imputed_months_detail") or []
    if not imp:
        return _empty_fig("Chuẩn hóa 10 tháng tuần đại diện & 1 tháng ước lượng (2024–2026)")

    imp_df = pd.DataFrame(imp).sort_values(["year", "month"]).reset_index(drop=True)
    x_lbls = imp_df["Tháng/Năm"].tolist()
    has_type = "Loại xử lý" in imp_df.columns
    if has_type:
        bar_colors = [
            "#EA580C" if "Tuần đại diện" not in str(t) else ("#0284C7" if str(d) == "Cũ" else "#0D9488")
            for t, d in zip(imp_df["Loại xử lý"], imp_df["Địa giới"])
        ]
    else:
        bar_colors = ["#0284C7" if str(s) == "Cũ" else "#EA580C" for s in imp_df["Địa giới"]]

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            x=x_lbls, y=imp_df["Ước lượng thuần % MoM"],
            name="Ước lượng thuần % MoM", marker_color="#94A3B8", opacity=0.82,
        )
    )
    fig.add_trace(
        go.Bar(
            x=x_lbls, y=imp_df["Số ca suy ra (Ràng buộc)"],
            name="Quy đổi tuần đại diện / Ước lượng (± ca)" if has_type else "Sau ràng buộc mốc tích lũy (± ca)",
            marker_color=bar_colors,
            error_y=dict(type="data", array=imp_df["Sai số (± ca)"].tolist(), visible=True, color="#0F172A"),
            text=[_fmt_vi_int(v) for v in imp_df["Số ca suy ra (Ràng buộc)"]],
            textposition="outside",
            customdata=list(zip(imp_df["Địa giới"], imp_df["Sai số (± %)"], imp_df["Ràng buộc / Ghi chú"])),
            hovertemplate=(
                "<b>%{x}</b> (Địa giới %{customdata[0]})<br>"
                "Số ca chuẩn hóa: %{y:,.0f} ca (±%{customdata[1]:.2f}%)<br>"
                "%{customdata[2]}<extra></extra>"
            ),
        )
    )

    split_idx = next((i for i, d in enumerate(imp_df["Địa giới"]) if str(d) != "Cũ"), None)
    if split_idx is not None and split_idx > 0:
        fig.add_vline(x=split_idx - 0.5, line_color="#DC2626", line_dash="dash", line_width=1.6)
        fig.add_annotation(
            x=split_idx - 0.5, y=1.03, yref="paper", yanchor="bottom", showarrow=False,
            text="← Địa giới cũ | Sáp nhập 1/7/2025 (Địa giới mới) →",
            font=dict(color="#DC2626", size=11.5),
        )

    y_top = float((imp_df["Số ca suy ra (Ràng buộc)"] + imp_df["Sai số (± ca)"]).max())
    fig.update_xaxes(tickangle=-25)
    _apply_clean_dashboard_layout(
        fig,
        height=490,
        legend_y=-0.22,
        margin_l=50,
        margin_r=25,
        margin_t=55,
        margin_b=110,
        extra_layout={
            "xaxis_title": "10 tháng tuần đại diện & 1 tháng ước lượng 02/2026 (2024–2026)" if has_type else "Tháng trống trong cửa sổ ML (2024–2026)",
            "yaxis_title": "Số ca mắc / tháng",
            "yaxis": dict(range=[0, y_top * 1.18]),
            "barmode": "group",
        },
    )
    return fig


def build_station_weights_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ xử lý 4 (Pha 4A): Trọng số dân số mạng lưới khí tượng (13 trạm cũ → 28 trạm mới)."""
    sw = (summary or {}).get("station_weights") or {}
    old_list = sw.get("old_13") or []
    new_list = sw.get("new_28") or []
    if not old_list or not new_list:
        return _empty_fig("Trọng số dân số mạng lưới khí tượng (13 → 28 trạm)")

    old_df = pd.DataFrame(old_list).sort_values("weight_pct", ascending=True).reset_index(drop=True)
    new_df = pd.DataFrame(new_list).sort_values("weight_pct", ascending=False).head(15).iloc[::-1].reset_index(drop=True)

    fig = make_subplots(
        rows=1, cols=2, column_widths=[0.46, 0.54], horizontal_spacing=0.16,
        subplot_titles=("13 trạm TP.HCM lõi (Dùng ĐỒNG NHẤT 2024–2027)", "Top 15 / 28 trạm TP.HCM mới (Đối chiếu kiểm toán)"),
    )
    fig.add_trace(
        go.Bar(
            x=old_df["weight_pct"], y=old_df["station"], orientation="h",
            name="13 trạm TP.HCM cũ", marker_color="#0284C7",
            text=[f"{w:.1f}%" for w in old_df["weight_pct"]], textposition="outside",
            customdata=old_df["subregion"].tolist(),
            hovertemplate="<b>%{y}</b> (%{customdata})<br>Trọng số: %{x:.2f}%<extra></extra>",
        ),
        row=1, col=1,
    )

    core_df = new_df.loc[~new_df["is_new_station"]]
    merged_df = new_df.loc[new_df["is_new_station"]]
    if not core_df.empty:
        fig.add_trace(
            go.Bar(
                x=core_df["weight_pct"], y=core_df["station"], orientation="h",
                name="Trạm TP.HCM lõi", marker_color="#0F766E",
                text=[f"{w:.1f}%" for w in core_df["weight_pct"]], textposition="outside",
                customdata=core_df["subregion"].tolist(),
                hovertemplate="<b>%{y}</b> (%{customdata})<br>Trọng số: %{x:.2f}%<extra></extra>",
            ),
            row=1, col=2,
        )
    if not merged_df.empty:
        fig.add_trace(
            go.Bar(
                x=merged_df["weight_pct"], y=merged_df["station"], orientation="h",
                name="Trạm Bình Dương / BR-VT sáp nhập", marker_color="#F59E0B",
                text=[f"{w:.1f}%" for w in merged_df["weight_pct"]], textposition="outside",
                customdata=merged_df["subregion"].tolist(),
                hovertemplate="<b>%{y}</b> (%{customdata})<br>Trọng số: %{x:.2f}%<extra></extra>",
            ),
            row=1, col=2,
        )

    fig.update_yaxes(categoryorder="array", categoryarray=new_df["station"].tolist(), row=1, col=2)
    fig.update_xaxes(title_text="Trọng số dân số (%)", range=[0, float(old_df["weight_pct"].max()) * 1.24], row=1, col=1)
    fig.update_xaxes(title_text="Trọng số dân số (%)", range=[0, float(new_df["weight_pct"].max()) * 1.24], row=1, col=2)
    _apply_clean_dashboard_layout(fig, height=530, legend_y=-0.15, margin_l=120, margin_r=30, margin_t=45, margin_b=105)
    return fig


def build_climate_gis_4pillars_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ xử lý 5 (Pha 4A): Chuỗi Mưa trọng số · Aedes · Ngập GIS IDW vs Tỷ suất inc_pw (2024–11/2026)."""
    hist = (summary or {}).get("historical_series_2024_2026") or []
    if not hist:
        return _empty_fig("Chuỗi Khí hậu · Aedes · GIS")

    df = pd.DataFrame(hist).sort_values(["year", "month"]).reset_index(drop=True)
    heavy_vals = df["heavy_rain_days_w"].tolist() if "heavy_rain_days_w" in df.columns else [0.0] * len(df)

    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.14,
        specs=[[{"secondary_y": True}], [{"secondary_y": True}]],
        subplot_titles=(
            "Lượng mưa trọng số dân số (mm) vs Tỷ suất mắc inc_pw (/100k dân/tuần)",
            "Chỉ số sinh thái muỗi Aedes (0–100) · Nguy cơ ngập GIS IDW (0–100) & Ngày mưa lớn",
        ),
    )
    fig.add_trace(
        go.Bar(x=df["date"], y=df["rain_w"], name="Lượng mưa trọng số (mm)", marker_color="#38BDF8", opacity=0.65),
        row=1, col=1, secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=df["date"], y=df["inc_pw"], mode="lines+markers",
            name="Tỷ suất inc_pw (/100k/tuần)", line=dict(color="#DC2626", width=2.8), marker=dict(size=6, color="#DC2626"),
        ),
        row=1, col=1, secondary_y=True,
    )
    fig.add_trace(
        go.Scatter(
            x=df["date"], y=df["aedes_score"], mode="lines+markers",
            name="Chỉ số muỗi Aedes (0–100)", line=dict(color="#16A34A", width=2.4), marker=dict(size=5),
        ),
        row=2, col=1, secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=df["date"], y=df["flood_risk"], mode="lines+markers",
            name="Nguy cơ ngập GIS IDW (0–100)", line=dict(color="#7C3AED", width=2.4), marker=dict(size=5),
        ),
        row=2, col=1, secondary_y=False,
    )
    fig.add_trace(
        go.Bar(x=df["date"], y=heavy_vals, name="Ngày mưa lớn (>50mm)", marker_color="#0284C7", opacity=0.32),
        row=2, col=1, secondary_y=True,
    )

    is_cons_13 = "n_stations_used" in df.columns and df["n_stations_used"].nunique() == 1 and int(df["n_stations_used"].iloc[0]) == 13
    for r_i in (1, 2):
        fig.add_vline(x="2025-07-01", line_color="#DC2626", line_dash="dash", line_width=1.5, row=r_i, col=1)
    fig.add_annotation(
        x="2025-07-01", y=1.03, yref="paper", yanchor="bottom", showarrow=False,
        text="Sáp nhập 1/7/2025 (Giữ ĐỒNG NHẤT 13 trạm)" if is_cons_13 else "Sáp nhập 1/7/2025 (13 → 28 trạm)",
        font=dict(color="#DC2626", size=11.5),
    )
    fig.update_yaxes(title_text="Lượng mưa (mm)", row=1, col=1, secondary_y=False)
    fig.update_yaxes(title_text="inc_pw (/100k/tuần)", row=1, col=1, secondary_y=True)
    fig.update_yaxes(title_text="Điểm chỉ số (0–100)", range=[0, 110], row=2, col=1, secondary_y=False)
    fig.update_yaxes(title_text="Số ngày mưa lớn", row=2, col=1, secondary_y=True)
    _apply_clean_dashboard_layout(fig, height=600, legend_y=-0.13, margin_l=50, margin_r=45, margin_t=55, margin_b=105)
    return fig


def build_hcmc_yoy_processed_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ đối chiếu 12 tháng TP.HCM (2024–2026) từ chuỗi HCDC đã xử lý của notebook."""
    hist = (summary or {}).get("historical_series_2024_2026") or []
    if not hist:
        return _empty_fig("So sánh 12 tháng TP.HCM (2024–2026)")

    df = pd.DataFrame(hist).sort_values(["year", "month"]).reset_index(drop=True)
    years = sorted(df["year"].astype(int).unique().tolist())
    months_lbl = [f"T{m:02d}" for m in range(1, 13)]
    year_styles = {
        2024: dict(color="#64748B", width=2.5, dash="dash"),
        2025: dict(color="#0F6E66", width=3.2, dash="solid"),
        2026: dict(color="#DC2626", width=3.8, dash="solid"),
    }
    fallback_colors = ["#2563EB", "#D97706", "#7C3AED"]

    fig = go.Figure()
    for idx, yr in enumerate(years):
        sub = df.loc[df["year"].astype(int) == yr].set_index("month")
        y_vals: List[Optional[float]] = []
        symbols: List[str] = []
        sizes: List[int] = []
        hover_texts: List[str] = []
        for m in range(1, 13):
            if m in sub.index:
                r = sub.loc[m]
                c_val = float(r["cases"])
                ds = str(r.get("data_source") or ("imputed" if bool(r.get("is_imputed", False)) else "complete"))
                err_abs = r.get("err_abs")
                inc_pw = float(r.get("inc_pw") or 0.0)
                n_w = int(r.get("n_weeks") or 4)
                y_vals.append(c_val)
                sym_map = {"complete": "circle", "rep_week": "square", "imputed": "diamond"}
                symbols.append(sym_map.get(ds, "circle"))
                sizes.append(9 if ds != "complete" else 7)
                has_err = err_abs is not None and not pd.isna(err_abs)
                if ds == "rep_week":
                    kind_txt = f"Tuần đại diện (±{_fmt_vi_int(err_abs)} ca)" if has_err else "Tuần đại diện thực đo"
                elif ds == "imputed":
                    kind_txt = f"Ước lượng tích lũy (±{_fmt_vi_int(err_abs)} ca)" if has_err else "Ước lượng tích lũy"
                else:
                    kind_txt = "Đủ tổng tháng HCDC"
                hover_texts.append(
                    f"<b>T{m:02d}/{yr}</b><br>Số ca: {_fmt_vi_int(c_val)} ca ({kind_txt})"
                    f"<br>Tỷ suất: {inc_pw:.2f}/100k dân/tuần · {n_w} tuần ISO"
                )
            else:
                y_vals.append(None)
                symbols.append("circle")
                sizes.append(7)
                hover_texts.append("")
        style = year_styles.get(yr, dict(color=fallback_colors[idx % len(fallback_colors)], width=3.0, dash="solid"))
        fig.add_trace(
            go.Scatter(
                x=months_lbl, y=y_vals, mode="lines+markers", name=f"Năm {yr}",
                line=style,
                marker=dict(symbol=symbols, size=sizes, line=dict(width=1.2, color="#FFFFFF")),
                text=hover_texts, hoverinfo="text", connectgaps=False,
            )
        )

    _apply_clean_dashboard_layout(
        fig,
        height=450,
        legend_y=-0.20,
        margin_l=50,
        margin_r=25,
        margin_t=35,
        margin_b=100,
        extra_layout={"xaxis_title": "Tháng trong năm", "yaxis_title": "Số ca mắc / tháng (HCDC)"},
    )
    return fig


def _spearman_and_ols(x_ser: pd.Series, y_ser: pd.Series) -> Tuple[float, List[float], List[float]]:
    """Tính tương quan hạng Spearman và đường xu hướng OLS (không phụ thuộc scipy)."""
    pair = pd.DataFrame({
        "x": pd.to_numeric(x_ser, errors="coerce"),
        "y": pd.to_numeric(y_ser, errors="coerce"),
    }).dropna()
    if len(pair) < 3:
        return 0.0, [], []
    r_sp = float(pair["x"].corr(pair["y"], method="spearman"))
    x_arr = pair["x"].to_numpy(dtype=float)
    y_arr = pair["y"].to_numpy(dtype=float)
    if float(np.ptp(x_arr)) < 1e-12:
        return r_sp, [], []
    slope, intercept = np.polyfit(x_arr, y_arr, 1)
    xs = np.linspace(float(x_arr.min()), float(x_arr.max()), 30)
    ys = slope * xs + intercept
    return r_sp, xs.tolist(), ys.tolist()


def build_dengue_vs_temp_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ EDA 1: Quan hệ ca/tỷ suất SXH với Nhiệt độ & Nắng nóng (01/2024–11/2026)."""
    eda = (summary or {}).get("eda_relationships") or {}
    rows = eda.get("monthly_eda_series") or []
    if not rows:
        return _empty_fig("Quan hệ Dịch tễ SXH ↔ Nhiệt độ & Nắng nóng")

    df = pd.DataFrame(rows)
    corrs = eda.get("correlations") or {}
    r0, tx0, ty0 = _spearman_and_ols(df["temp_w"], df["inc_pw"])
    r1 = float(corrs.get("temp_lag1_vs_inc", 0.0))

    fig = make_subplots(
        rows=1, cols=2, column_widths=[0.48, 0.52], horizontal_spacing=0.18,
        specs=[[{"secondary_y": False}, {"secondary_y": True}]],
        subplot_titles=(
            f"Nhiệt độ (°C) vs Tỷ suất inc_pw (Spearman Lag0={r0:+.3f} | Lag1={r1:+.3f})",
            "Chuỗi Nhiệt độ (°C) · Độ ẩm (%) vs Tỷ suất inc_pw (2024–11/2026)",
        ),
    )
    fig.add_vrect(x0=26.0, x1=30.0, fillcolor="rgba(22, 163, 74, 0.11)", line_width=0, row=1, col=1)
    fig.add_trace(
        go.Scatter(
            x=df["temp_w"], y=df["inc_pw"], mode="markers",
            name="Tháng quan sát (màu = Độ ẩm %)",
            marker=dict(
                size=np.clip(np.sqrt(df["cases"]) * 0.28 + 6, 7, 22),
                color=df["hum_w"], colorscale="YlGnBu", showscale=True,
                colorbar=dict(title="Ẩm (%)", x=0.43, len=0.78, thickness=12),
                line=dict(width=1, color="#FFFFFF"),
            ),
            text=[
                f"<b>{r['date'][:7]}</b><br>Nhiệt độ: {r['temp_w']:.1f}°C · Ẩm: {r['hum_w']:.0f}%<br>Số ca: {_fmt_vi_int(r['cases'])} ({r['inc_pw']:.2f}/100k)"
                for r in rows
            ],
            hoverinfo="text",
        ),
        row=1, col=1,
    )
    if tx0:
        fig.add_trace(go.Scatter(x=tx0, y=ty0, mode="lines", name="Xu hướng OLS", line=dict(color="#DC2626", width=2.2, dash="dash")), row=1, col=1)

    fig.add_trace(go.Scatter(x=df["date"], y=df["temp_w"], mode="lines+markers", name="Nhiệt độ TB (°C)", line=dict(color="#EA580C", width=2.2)), row=1, col=2, secondary_y=False)
    fig.add_trace(go.Scatter(x=df["date"], y=df["inc_pw"], mode="lines+markers", name="Tỷ suất inc_pw (/100k/tuần)", line=dict(color="#DC2626", width=2.8)), row=1, col=2, secondary_y=True)
    fig.update_xaxes(title_text="Nhiệt độ TB (°C) [Vùng xanh: 26–30°C]", row=1, col=1)
    fig.update_yaxes(title_text="inc_pw (/100k dân/tuần)", row=1, col=1)
    fig.update_yaxes(title_text="Nhiệt độ (°C)", row=1, col=2, secondary_y=False)
    fig.update_yaxes(title_text="inc_pw (/100k dân/tuần)", row=1, col=2, secondary_y=True)
    _apply_clean_dashboard_layout(fig, height=490, legend_y=-0.18, margin_l=50, margin_r=45, margin_t=45, margin_b=105)
    return fig


def build_dengue_vs_rain_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ EDA 2: Quan hệ ca/tỷ suất SXH với Lượng mưa theo độ trễ Lag 0, Lag 1, Lag 2."""
    eda = (summary or {}).get("eda_relationships") or {}
    rows = eda.get("monthly_eda_series") or []
    if not rows:
        return _empty_fig("Quan hệ Dịch tễ SXH ↔ Lượng mưa & Thời tiết")

    df = pd.DataFrame(rows)
    r0, rx0, ry0 = _spearman_and_ols(df["rain_w"], df["inc_pw"])
    r1, rx1, ry1 = _spearman_and_ols(df["rain_lag1"], df["inc_pw"])
    r2, rx2, ry2 = _spearman_and_ols(df["rain_lag2"], df["inc_pw"])

    fig = make_subplots(
        rows=1, cols=3, shared_yaxes=True, horizontal_spacing=0.06,
        subplot_titles=(
            f"Mưa cùng tháng Lag 0 (r={r0:+.3f})",
            f"Mưa trễ 1 tháng Lag 1 (r={r1:+.3f})",
            f"Mưa trễ 2 tháng Lag 2 (r={r2:+.3f})",
        ),
    )
    for col_i, (r_col, rx, ry, show_cb) in enumerate(
        [("rain_w", rx0, ry0, False), ("rain_lag1", rx1, ry1, False), ("rain_lag2", rx2, ry2, True)],
        start=1,
    ):
        sub = df[[r_col, "inc_pw", "aedes_score", "date", "cases"]].dropna()
        fig.add_trace(
            go.Scatter(
                x=sub[r_col], y=sub["inc_pw"], mode="markers", showlegend=False,
                marker=dict(
                    size=9, color=sub["aedes_score"], colorscale="Viridis", cmin=30, cmax=100,
                    showscale=show_cb, colorbar=dict(title="Aedes<br>(0–100)", x=1.02, thickness=12) if show_cb else None,
                ),
                text=[
                    f"<b>{r['date'][:7]}</b><br>Mưa: {r[r_col]:.0f} mm · Aedes: {r['aedes_score']:.0f}<br>inc_pw: {r['inc_pw']:.2f} ({_fmt_vi_int(r['cases'])} ca)"
                    for _, r in sub.iterrows()
                ],
                hoverinfo="text",
            ),
            row=1, col=col_i,
        )
        if rx:
            fig.add_trace(go.Scatter(x=rx, y=ry, mode="lines", name="Xu hướng OLS" if col_i == 1 else None, showlegend=(col_i == 1), line=dict(color="#DC2626", width=2.2)), row=1, col=col_i)
        fig.update_xaxes(title_text="Lượng mưa (mm)", row=1, col=col_i)

    fig.update_yaxes(title_text="Tỷ suất inc_pw (/100k dân/tuần)", row=1, col=1)
    _apply_clean_dashboard_layout(fig, height=470, legend_y=-0.18, margin_l=50, margin_r=60, margin_t=45, margin_b=100)
    return fig


def build_dengue_vs_flood_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ EDA 3: Quan hệ Dịch tễ SXH với Ngập lụt & Hiệu ứng hậu ngập t, t+1, t+2."""
    eda = (summary or {}).get("eda_relationships") or {}
    rows = eda.get("monthly_eda_series") or []
    tiers = eda.get("flood_tier_lag_summary") or []
    if not rows or not tiers:
        return _empty_fig("Quan hệ Dịch tễ SXH ↔ Ngập lụt & Triều cường")

    df = pd.DataFrame(rows)
    tier_df = pd.DataFrame(tiers)
    corrs = eda.get("correlations") or {}
    r1, fx1, fy1 = _spearman_and_ols(df["flood_risk_lag1"], df["inc_pw"])
    r2 = float(corrs.get("flood_lag2_vs_inc", 0.0))

    fig = make_subplots(
        rows=1, cols=2, column_widths=[0.50, 0.50], horizontal_spacing=0.18,
        subplot_titles=(
            f"Ngập tháng trước vs inc_pw (Lag1 r={r1:+.3f} | Lag2 r={r2:+.3f})",
            "Tỷ suất inc_pw TB tại t, t+1, t+2 theo Mức Ngập",
        ),
    )
    sub_fl = df[["flood_risk_lag1", "inc_pw", "tide_factor", "date", "cases"]].dropna()
    fig.add_trace(
        go.Scatter(
            x=sub_fl["flood_risk_lag1"], y=sub_fl["inc_pw"], mode="markers",
            name="Tháng (màu = Triều cường)",
            marker=dict(size=10, color=sub_fl["tide_factor"], colorscale="Plasma", showscale=True, colorbar=dict(title="Triều", x=0.45, len=0.78, thickness=12)),
            text=[
                f"<b>{r['date'][:7]}</b><br>Ngập trễ 1T: {r['flood_risk_lag1']:.1f} · Triều: {r['tide_factor']:.2f}<br>inc_pw: {r['inc_pw']:.2f} ({_fmt_vi_int(r['cases'])} ca)"
                for _, r in sub_fl.iterrows()
            ],
            hoverinfo="text",
        ),
        row=1, col=1,
    )
    if fx1:
        fig.add_trace(go.Scatter(x=fx1, y=fy1, mode="lines", name="Xu hướng hậu ngập", line=dict(color="#7C3AED", width=2.4)), row=1, col=1)

    fig.add_trace(go.Bar(x=tier_df["tier"], y=tier_df["mean_inc_t0"], name="Cùng tháng ngập (t)", marker_color="#94A3B8", text=[f"{v:.1f}" for v in tier_df["mean_inc_t0"]], textposition="outside"), row=1, col=2)
    fig.add_trace(go.Bar(x=tier_df["tier"], y=tier_df["mean_inc_t1"], name="Sau ngập 1 tháng (t+1)", marker_color="#7C3AED", text=[f"{v:.1f}" for v in tier_df["mean_inc_t1"]], textposition="outside"), row=1, col=2)
    fig.add_trace(go.Bar(x=tier_df["tier"], y=tier_df["mean_inc_t2"], name="Sau ngập 2 tháng (t+2)", marker_color="#DC2626", text=[f"{v:.1f}" for v in tier_df["mean_inc_t2"]], textposition="outside"), row=1, col=2)

    y_top = float(tier_df[["mean_inc_t0", "mean_inc_t1", "mean_inc_t2"]].max().max())
    fig.update_xaxes(title_text="Điểm ngập GIS IDW tháng trước (0–100)", row=1, col=1)
    fig.update_yaxes(title_text="inc_pw (/100k dân/tuần)", row=1, col=1)
    fig.update_yaxes(title_text="inc_pw trung bình", range=[0, y_top * 1.24], row=1, col=2)
    _apply_clean_dashboard_layout(
        fig,
        height=490,
        legend_y=-0.18,
        margin_l=50,
        margin_r=25,
        margin_t=45,
        margin_b=105,
        extra_layout={"barmode": "group"},
    )
    return fig


def build_dengue_vs_population_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ EDA 4: Quan hệ SXH với Dân số & Mật độ dân số (31 Quận/Huyện & trước/sau sáp nhập)."""
    eda = (summary or {}).get("eda_relationships") or {}
    dist_rows = eda.get("district_density_cases") or []
    month_rows = eda.get("monthly_eda_series") or []
    if not month_rows and not dist_rows:
        return _empty_fig("Quan hệ Dịch tễ SXH ↔ Dân số & Mật độ dân số")

    corrs = eda.get("correlations") or {}
    r_dens = float(corrs.get("district_density_vs_cases", 0.0))
    r_pop = float(corrs.get("district_pop_vs_cases", 0.0))

    fig = make_subplots(
        rows=1, cols=2, column_widths=[0.55, 0.45], horizontal_spacing=0.12,
        subplot_titles=(
            f"Không gian {len(dist_rows)} Q/H: Mật độ (người/km²) vs Ca bệnh (r_dens={r_dens:+.2f} | r_pop={r_pop:+.2f})",
            "Theo thời gian: Trước vs Sau Sáp nhập 1/7/2025",
        ),
    )
    if dist_rows:
        dist_df = pd.DataFrame(dist_rows).sort_values("cases", ascending=False).reset_index(drop=True)
        for is_new, lbl, col_hex in [(False, "22 Q/H lõi TP.HCM", "#0F766E"), (True, "9 địa bàn Bình Dương / BR-VT", "#F59E0B")]:
            sub_d = dist_df.loc[dist_df["is_new_district"] == is_new]
            if not sub_d.empty:
                fig.add_trace(
                    go.Scatter(
                        x=sub_d["density_2025"], y=sub_d["cases"], mode="markers+text", name=lbl,
                        text=[r["district"] if idx < 6 else "" for idx, (_, r) in enumerate(sub_d.iterrows())],
                        textposition="top center",
                        marker=dict(size=np.clip(np.sqrt(sub_d["pop_2025"]) * 0.022 + 7, 8, 28), color=col_hex, opacity=0.85, line=dict(width=1, color="#FFFFFF")),
                        customdata=list(zip(sub_d["district"], sub_d["pop_2025"], sub_d["area_km2"])),
                        hovertemplate=(
                            "<b>%{customdata[0]}</b><br>Mật độ 2025: %{x:,.0f} người/km²<br>"
                            "Ca 2024–2025: %{y:,.0f} ca<br>Dân số: %{customdata[1]:,.0f} · Diện tích: %{customdata[2]:.1f} km²<extra></extra>"
                        ),
                    ),
                    row=1, col=1,
                )
        fig.update_xaxes(title_text="Mật độ dân số 2025 (người/km², thang log)", type="log", row=1, col=1)
        fig.update_yaxes(title_text="Tổng ca mẫu theo quận (2024–2025)", row=1, col=1)

    if month_rows:
        mdf = pd.DataFrame(month_rows)
        pre_mean = float(mdf.loc[~mdf["is_merged"], "cases"].mean())
        post_mean = float(mdf.loc[mdf["is_merged"], "cases"].mean())
        x_lbls = ["Trước 1/7/2025<br>(9,89–10,03M · 4.720 ng/km²)", "Sau 1/7/2025<br>(14,34–14,59M · 2.115 ng/km²)"]
        y_vals = [pre_mean, post_mean]
        fig.add_trace(
            go.Bar(
                x=x_lbls, y=y_vals, name="Ca mắc TB / tháng (HCDC)",
                marker_color=["#0284C7", "#EA580C"],
                text=[f"{_fmt_vi_int(v)} ca" for v in y_vals], textposition="outside",
            ),
            row=1, col=2,
        )
        fig.update_yaxes(title_text="Số ca trung bình / tháng (HCDC)", range=[0, max(y_vals) * 1.25], row=1, col=2)

    _apply_clean_dashboard_layout(fig, height=500, legend_y=-0.20, margin_l=50, margin_r=25, margin_t=45, margin_b=110)
    return fig


def build_factor_relationships_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ EDA 5: Tương tác nội tại giữa Nhiệt độ · Độ ẩm · Mưa · Ngập · Chỉ số Aedes."""
    eda = (summary or {}).get("eda_relationships") or {}
    rows = eda.get("monthly_eda_series") or []
    if not rows:
        return _empty_fig("Tương tác Nội tại giữa Các Yếu tố")

    df = pd.DataFrame(rows)
    r_tr, trx, try_ = _spearman_and_ols(df["temp_w"], df["rain_w"])
    r_rf, rfx, rfy = _spearman_and_ols(df["rain_w"], df["flood_risk"])
    r_th, thx, thy = _spearman_and_ols(df["temp_w"], df["hum_w"])
    r_fa, fax, fay = _spearman_and_ols(df["flood_risk"], df["aedes_score"])

    fig = make_subplots(
        rows=2, cols=2, vertical_spacing=0.18, horizontal_spacing=0.12,
        subplot_titles=(
            f"Nhiệt độ vs Lượng mưa (r={r_tr:+.3f})",
            f"Lượng mưa vs Nguy cơ ngập GIS (r={r_rf:+.3f}, màu=Triều)",
            f"Nhiệt độ vs Độ ẩm (r={r_th:+.3f}, màu=Aedes)",
            f"Nguy cơ ngập vs Chỉ số Aedes (r={r_fa:+.3f}, màu=Mưa)",
        ),
    )
    hover_base = [f"<b>{r['date'][:7]}</b><br>T={r['temp_w']:.1f}°C · Ẩm={r['hum_w']:.0f}%<br>Mưa={r['rain_w']:.0f}mm · Ngập={r['flood_risk']:.1f} · Aedes={r['aedes_score']:.0f}" for r in rows]

    fig.add_trace(go.Scatter(x=df["temp_w"], y=df["rain_w"], mode="markers", marker=dict(size=8, color="#0284C7"), text=hover_base, hoverinfo="text", showlegend=False), row=1, col=1)
    if trx:
        fig.add_trace(go.Scatter(x=trx, y=try_, mode="lines", line=dict(color="#DC2626", width=2), showlegend=False), row=1, col=1)

    fig.add_trace(go.Scatter(x=df["rain_w"], y=df["flood_risk"], mode="markers", marker=dict(size=9, color=df["tide_factor"], colorscale="Plasma"), text=hover_base, hoverinfo="text", showlegend=False), row=1, col=2)
    if rfx:
        fig.add_trace(go.Scatter(x=rfx, y=rfy, mode="lines", line=dict(color="#7C3AED", width=2), showlegend=False), row=1, col=2)

    fig.add_vrect(x0=26.0, x1=30.0, fillcolor="rgba(22, 163, 74, 0.08)", line_width=0, row=2, col=1)
    fig.add_hline(y=80.0, line_color="#16A34A", line_dash="dot", row=2, col=1)
    fig.add_trace(go.Scatter(x=df["temp_w"], y=df["hum_w"], mode="markers", marker=dict(size=9, color=df["aedes_score"], colorscale="Viridis"), text=hover_base, hoverinfo="text", showlegend=False), row=2, col=1)
    if thx:
        fig.add_trace(go.Scatter(x=thx, y=thy, mode="lines", line=dict(color="#EA580C", width=2), showlegend=False), row=2, col=1)

    fig.add_trace(go.Scatter(x=df["flood_risk"], y=df["aedes_score"], mode="markers", marker=dict(size=9, color=df["rain_w"], colorscale="Blues"), text=hover_base, hoverinfo="text", showlegend=False), row=2, col=2)
    if fax:
        fig.add_trace(go.Scatter(x=fax, y=fay, mode="lines", line=dict(color="#16A34A", width=2), showlegend=False), row=2, col=2)

    fig.update_xaxes(title_text="Nhiệt độ (°C)", row=1, col=1)
    fig.update_yaxes(title_text="Lượng mưa (mm)", row=1, col=1)
    fig.update_xaxes(title_text="Lượng mưa (mm)", row=1, col=2)
    fig.update_yaxes(title_text="Điểm ngập GIS (0–100)", row=1, col=2)
    fig.update_xaxes(title_text="Nhiệt độ (°C)", row=2, col=1)
    fig.update_yaxes(title_text="Độ ẩm (%)", row=2, col=1)
    fig.update_xaxes(title_text="Điểm ngập GIS (0–100)", row=2, col=2)
    fig.update_yaxes(title_text="Chỉ số Aedes (0–100)", row=2, col=2)
    fig.update_layout(height=620, margin=dict(l=20, r=20, t=50, b=20))
    return fig


def build_cv_oof_trajectory_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ bổ sung Pha 5: Quỹ đạo dự báo ngoài mẫu Expanding-Window CV (6 folds, 16 tháng OOF)."""
    rows = (summary or {}).get("cv_oof_detail") or []
    if not rows:
        return _empty_fig("Quỹ đạo Expanding-Window CV Out-of-Fold")

    oof_df = pd.DataFrame(rows)
    best_name = str(((summary or {}).get("best_model") or {}).get("name") or "Ridge Regression")
    palette = {
        "Ridge Regression": "#0284C7",
        "MLPRegressor": "#0D9488",
        "Persistence (Lag-1)": "#475569",
        "Persistence x Seasonal Factor": "#64748B",
        "AR(1)": "#0EA5E9",
        "ETS (AICc)": "#EC4899",
        "ARIMA (AICc)": "#8B5CF6",
        "Seasonal-Naive (Lag-12)": "#B45309",
        "Seasonal Mean Baseline": "#F59E0B",
        "SVR (RBF)": "#DC2626",
        "XGBoost Regressor": "#16A34A",
        "RandomForestRegressor": "#9333EA",
        "Seasonal Incidence Baseline": "#F59E0B",
    }

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=oof_df["Tháng/Năm"], y=oof_df["Thực tế"], mode="lines+markers",
            name="Thực tế / Chuỗi HCDC", line=dict(color="#0F172A", width=3.0),
            marker=dict(size=8, symbol=["diamond" if b else "circle" for b in oof_df["is_imputed"]]),
        )
    )
    for m_name, col in palette.items():
        if m_name in oof_df.columns:
            fig.add_trace(
                go.Scatter(
                    x=oof_df["Tháng/Năm"], y=oof_df[m_name], mode="lines+markers", name=m_name,
                    line=dict(color=col, width=2.8 if m_name == best_name else 1.4, dash="solid" if m_name == best_name else "dot"),
                )
            )
    fig.update_xaxes(tickangle=-35)
    _apply_clean_dashboard_layout(
        fig,
        height=570,
        legend_y=-0.28,
        margin_l=50,
        margin_r=25,
        margin_t=35,
        margin_b=175,
        extra_layout={"xaxis_title": "Tháng kiểm chứng OOF (vòng mở rộng)", "yaxis_title": "Số ca mắc / tháng"},
    )
    return fig


def build_merger_sensitivity_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ nhạy cảm Pha 5: Toàn chuỗi đồng nhất 13 trạm (N=28) vs Chỉ tiền sáp nhập <=05/2025 (N=15)."""
    bench_rows = (summary or {}).get("benchmark_6_models") or []
    sens = (summary or {}).get("merger_sensitivity") or {}
    pre_rows = sens.get("table") or []
    if not bench_rows or not pre_rows:
        return _empty_fig("Phân tích nhạy cảm mốc sáp nhập 1/7/2025")

    full_df = pd.DataFrame(bench_rows)
    pre_df = pd.DataFrame(pre_rows)
    m_order = full_df["Mô hình"].tolist()
    pre_map = dict(zip(pre_df["Mô hình"], pre_df["CV_Real_MAPE (%)"]))
    n_pre = sens.get("n_pre_merger_months", 15)

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            x=m_order, y=full_df["CV_Real_MAPE (%)"],
            name="Toàn chuỗi đồng nhất 13 trạm (N=28)", marker_color="#0284C7",
            text=[f"{float(v):.1f}%" for v in full_df["CV_Real_MAPE (%)"]], textposition="outside",
        )
    )
    fig.add_trace(
        go.Bar(
            x=m_order, y=[pre_map.get(m, 0.0) for m in m_order],
            name=f"Chỉ tiền sáp nhập <=05/2025 (N={n_pre})", marker_color="#EA580C",
            text=[f"{float(pre_map.get(m, 0.0)):.1f}%" for m in m_order], textposition="outside",
        )
    )
    y_top = max(float(full_df["CV_Real_MAPE (%)"].max()), max((float(v) for v in pre_map.values()), default=0.0))
    fig.update_xaxes(tickangle=-30, automargin=True)
    _apply_clean_dashboard_layout(
        fig,
        height=520,
        legend_y=-0.32,
        margin_l=50,
        margin_r=25,
        margin_t=35,
        margin_b=150,
        extra_layout={
            "xaxis_title": "Mô hình",
            "yaxis_title": "CV Real MAPE (%)",
            "yaxis": dict(range=[0, max(1.0, y_top) * 1.18]),
            "barmode": "group",
        },
    )
    return fig


def build_label_uncertainty_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ nhạy cảm Pha 5: Lan truyền sai số nhãn ước lượng/tuần đại diện (4 chế độ trên cùng OOF đủ 100%)."""
    ls = (summary or {}).get("label_uncertainty_sensitivity") or {}
    rows = ls.get("table") or []
    if not rows:
        return _empty_fig("Lan truyền sai số nhãn ước lượng & tuần đại diện")

    df = pd.DataFrame(rows)
    fig = go.Figure()
    regimes = [
        ("Unweighted (CV Complete MAPE %)", "Không trọng số", "#64748B"),
        ("Inverse-Variance Weighted (CV Complete MAPE %)", "Trọng số nghịch phương sai", "#0284C7"),
        ("MC Label-Noise (CV Complete MAPE %)", "Monte Carlo nhiễu nhãn (10 seeds)", "#0D9488"),
        ("Complete-Months-Only Targets (CV Complete MAPE %)", "Chỉ train nhãn đủ 100%", "#EA580C"),
    ]
    max_v = 0.0
    for col_nm, lbl_nm, col_hex in regimes:
        if col_nm in df.columns:
            max_v = max(max_v, float(df[col_nm].max()))
            fig.add_trace(
                go.Bar(
                    x=df["Mô hình"], y=df[col_nm], name=lbl_nm, marker_color=col_hex,
                    text=[f"{float(v):.1f}%" for v in df[col_nm]], textposition="outside",
                )
            )
    fig.update_xaxes(tickangle=-15)
    _apply_clean_dashboard_layout(
        fig,
        height=510,
        legend_y=-0.24,
        margin_l=50,
        margin_r=25,
        margin_t=35,
        margin_b=130,
        extra_layout={
            "xaxis_title": "Mô hình (so sánh trên cùng OOF tháng đủ tổng 100%)",
            "yaxis_title": "CV Complete MAPE (%)",
            "yaxis": dict(range=[0, max(1.0, max_v) * 1.18]),
            "barmode": "group",
        },
    )
    return fig


def build_xai_permutation_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ bổ sung Pha 5B: Permutation Importance trên Ridge, MLPRegressor & SVR (RBF)."""
    rows = (summary or {}).get("xai_global") or []
    if not rows:
        return _empty_fig("Permutation Importance (Ridge · MLPRegressor · SVR)")

    perm_df = pd.DataFrame(rows)
    mlp_col = "MLPRegressor Perm.Imp" if "MLPRegressor Perm.Imp" in perm_df.columns else "MLP Perm.Imp"
    has_ridge = "Ridge Perm.Imp" in perm_df.columns
    if mlp_col not in perm_df.columns or "SVR Perm.Imp" not in perm_df.columns:
        return _empty_fig("Permutation Importance (Ridge · MLPRegressor · SVR)")

    sort_col = "Ridge Perm.Imp" if has_ridge else mlp_col
    perm_df = perm_df.sort_values(sort_col, ascending=True).reset_index(drop=True)
    fig = go.Figure()
    x_max = 0.01
    if has_ridge:
        x_max = max(x_max, float(perm_df["Ridge Perm.Imp"].max()))
        fig.add_trace(
            go.Bar(
                y=perm_df["Đặc trưng"], x=perm_df["Ridge Perm.Imp"], orientation="h",
                name="Ridge Perm.Imp (ΔMAE log)", marker_color="#0284C7",
                text=[f"{float(v):.3f}" for v in perm_df["Ridge Perm.Imp"]], textposition="outside",
            )
        )
    x_max = max(x_max, float(perm_df[mlp_col].max()), float(perm_df["SVR Perm.Imp"].max()))
    fig.add_trace(
        go.Bar(
            y=perm_df["Đặc trưng"], x=perm_df[mlp_col], orientation="h",
            name="MLPRegressor Perm.Imp (ΔMAE log)", marker_color="#0D9488",
            text=[f"{float(v):.3f}" for v in perm_df[mlp_col]], textposition="outside",
        )
    )
    fig.add_trace(
        go.Bar(
            y=perm_df["Đặc trưng"], x=perm_df["SVR Perm.Imp"], orientation="h",
            name="SVR (RBF) Perm.Imp (ΔMAE log)", marker_color="#EA580C",
            text=[f"{float(v):.3f}" for v in perm_df["SVR Perm.Imp"]], textposition="outside",
        )
    )
    x_min = min(0.0, float(perm_df[mlp_col].min()), float(perm_df["SVR Perm.Imp"].min()))
    if has_ridge:
        x_min = min(x_min, float(perm_df["Ridge Perm.Imp"].min()))
    _apply_clean_dashboard_layout(
        fig,
        height=490,
        legend_y=-0.18,
        margin_l=110,
        margin_r=30,
        margin_t=35,
        margin_b=105,
        extra_layout={
            "xaxis_title": "Mức tăng sai số MAE trên log(inc_pw) khi xáo trộn biến",
            "xaxis": dict(range=[x_min * 1.15 if x_min < 0 else 0.0, x_max * 1.22]),
            "barmode": "group",
        },
    )
    return fig


def build_models_3m_comparison_bar_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ bổ sung Pha 6: Cột đối chiếu dự báo 3 tháng (12/2026–02/2027) của tất cả mô hình."""
    comp_map = (summary or {}).get("model_comparison_forecasts") or {}
    if not comp_map:
        return _empty_fig("Đối chiếu dự báo 3 tháng giữa các mô hình")

    colors = {
        "Ridge Regression": "#0284C7",
        "MLPRegressor": "#0D9488",
        "Persistence (Lag-1)": "#475569",
        "Persistence x Seasonal Factor": "#64748B",
        "AR(1)": "#0EA5E9",
        "ETS (AICc)": "#EC4899",
        "ARIMA (AICc)": "#8B5CF6",
        "Seasonal-Naive (Lag-12)": "#B45309",
        "Seasonal Mean Baseline": "#F59E0B",
        "SVR (RBF)": "#DC2626",
        "XGBoost Regressor": "#16A34A",
        "RandomForestRegressor": "#9333EA",
        "Seasonal Incidence Baseline": "#F59E0B",
    }
    fig = go.Figure()
    max_val = 0.0
    for m_name, rows in comp_map.items():
        if not rows:
            continue
        df_f = pd.DataFrame(rows).sort_values(["year", "month"])
        max_val = max(max_val, float(df_f["Ca dự báo"].max()))
        fig.add_trace(
            go.Bar(
                x=df_f["Tháng dự báo"], y=df_f["Ca dự báo"], name=m_name,
                marker_color=colors.get(m_name, "#64748B"),
                text=[_fmt_vi_int(v) for v in df_f["Ca dự báo"]],
                textposition="outside", textangle=-90, textfont=dict(size=9),
            )
        )
    _apply_clean_dashboard_layout(
        fig,
        height=560,
        legend_y=-0.20,
        margin_l=50,
        margin_r=25,
        margin_t=35,
        margin_b=160,
        extra_layout={
            "xaxis_title": "Tháng dự báo",
            "yaxis_title": "Số ca dự báo / tháng",
            "yaxis": dict(range=[0, max(1.0, max_val) * 1.28]),
            "barmode": "group",
        },
    )
    return fig


def get_all_chart_groups() -> List[Dict[str, Any]]:
    """Trả về danh mục có thứ tự gồm 5 nhóm (tổng 23 sơ đồ duy nhất)."""
    return [
        {
            "id": "pha_2_3",
            "badge": "NHÓM 1/5",
            "title": "Kiểm kê, Ước lượng & Chuẩn hóa Dân số",
            "short_label": "Nhóm 1 · Kiểm kê, Ước lượng & Dân số (4)",
            "description": (
                "Kiểm kê 35 tháng HCDC (2024–2026: 24 đủ tổng tháng + 10 tuần đại diện + 1 ước lượng 02/2026), "
                "tốc độ mùa vụ % MoM & kiểm chứng Leave-Weeks-Out, chuẩn hóa dân số trước/sau sáp nhập 1/7/2025."
            ),
            "charts": [
                {"chart_key": "raw_audit", "builder": build_raw_data_audit_fig},
                {"chart_key": "mom_backtest", "builder": build_mom_backtest_fig},
                {"chart_key": "imputed_months", "builder": build_imputed_months_fig},
                {"chart_key": "pop_norm", "builder": build_pop_normalization_fig},
            ],
        },
        {
            "id": "pha_4a",
            "badge": "NHÓM 2/5",
            "title": "Khí hậu Đồng nhất 13 Trạm & Biến Đối Chứng GIS",
            "short_label": "Nhóm 2 · Khí hậu đồng nhất 13 trạm & GIS (2)",
            "description": (
                "Trọng số 13 trạm TP.HCM lõi giữ đồng nhất xuyên suốt trước/sau sáp nhập (đối chiếu kiểm toán 28 trạm) "
                "và chuỗi khí hậu – muỗi Aedes – ngập IDW theo tháng."
            ),
            "charts": [
                {"chart_key": "station_weights", "builder": build_station_weights_fig},
                {"chart_key": "climate_gis_4p", "builder": build_climate_gis_4pillars_fig},
            ],
        },
        {
            "id": "pha_4b_eda",
            "badge": "NHÓM 3/5",
            "title": "Khám phá Quan hệ Dịch tễ ↔ Môi trường & Dân số",
            "short_label": "Nhóm 3 · Quan hệ Dịch tễ ↔ Môi trường & Dân số (5)",
            "description": (
                "5 phân tích tương quan khám phá trên chuỗi đồng nhất 13 trạm: Nhiệt độ, Lượng mưa Lag 0–2, "
                "Ngập lụt hậu ngập, Dân số/Mật độ 31 quận và Cộng tuyến nội tại giữa các yếu tố."
            ),
            "charts": [
                {"chart_key": "dengue_vs_temp", "builder": build_dengue_vs_temp_fig},
                {"chart_key": "dengue_vs_rain", "builder": build_dengue_vs_rain_fig},
                {"chart_key": "dengue_vs_flood", "builder": build_dengue_vs_flood_fig},
                {"chart_key": "dengue_vs_pop", "builder": build_dengue_vs_population_fig},
                {"chart_key": "factor_relations", "builder": build_factor_relationships_fig},
            ],
        },
        {
            "id": "pha_4c_5",
            "badge": "NHÓM 4/5",
            "title": "Chẩn đoán S2, Đối chứng Baselines + ML, Nhạy cảm & XAI",
            "short_label": "Nhóm 4 · Chẩn đoán S2, Đối chứng, Nhạy cảm & XAI (8)",
            "description": (
                "Tương quan & VIF tập rút gọn S2 (5 biến) trên tập huấn luyện, Benchmark Baselines (gồm AR(1)) + 5 ML (10 seeds · Holdout khóa 1 lần), "
                "Ablation thuần CV, Expanding CV OOF, Nhạy cảm tiền sáp nhập & Lan truyền sai số nhãn, OOF Perm.Imp & SHAP."
            ),
            "charts": [
                {"chart_key": "spearman_vif", "builder": build_spearman_vif_fig},
                {"chart_key": "benchmark_6m", "builder": build_benchmark_6models_fig},
                {"chart_key": "ablation_4", "builder": build_ablation_4stages_fig},
                {"chart_key": "cv_oof_traj", "builder": build_cv_oof_trajectory_fig},
                {"chart_key": "merger_sensitivity", "builder": build_merger_sensitivity_fig},
                {"chart_key": "label_uncertainty", "builder": build_label_uncertainty_fig},
                {"chart_key": "xai_global", "builder": build_xai_global_beeswarm_fig},
                {"chart_key": "xai_perm", "builder": build_xai_permutation_fig},
            ],
        },
        {
            "id": "pha_6",
            "badge": "NHÓM 5/5",
            "title": "Diễn biến Thực tế YoY & Dự báo 3 Tháng (PI Thang Log)",
            "short_label": "Nhóm 5 · Diễn biến YoY & Dự báo PI thang log (4)",
            "description": (
                "So sánh 12 tháng 2024–2026, dự báo đệ quy 3 tháng kèm khoảng PI 80%/95% thang log & cảnh báo tham khảo P75/P90, "
                "đối chiếu 10 mô hình và giải thích cục bộ Local SHAP."
            ),
            "charts": [
                {"chart_key": "yoy", "builder": build_hcmc_yoy_processed_fig},
                {"chart_key": "forecast_3m", "builder": build_forecast_3m_fig},
                {"chart_key": "models_3m_bar", "builder": build_models_3m_comparison_bar_fig},
                {"chart_key": "xai_local", "builder": build_xai_local_forecast_fig},
            ],
        },
    ]


def get_all_chart_specs() -> List[Dict[str, Any]]:
    """Trải phẳng danh mục 5 nhóm thành danh sách thứ tự 23 sơ đồ từ 1 đến 23."""
    specs: List[Dict[str, Any]] = []
    idx = 1
    for group in get_all_chart_groups():
        for item in group["charts"]:
            specs.append(
                {
                    "index": idx,
                    "group_id": group["id"],
                    "group_title": group["title"],
                    "chart_key": item["chart_key"],
                    "builder": item["builder"],
                }
            )
            idx += 1
    return specs

