"""
experiment_v2_service.py
========================
Dịch vụ nạp kết quả thực nghiệm 4 trụ cột (`data/processed/hcmc_experiment_v2_summary.json`),
chuẩn bị KPI snapshot, xây dựng tiêu đề biểu đồ kèm ký hiệu `!` khoanh tròn giải thích,
và dựng đầy đủ 21 biểu đồ Plotly cho Dashboard Streamlit (tách biệt logic để dễ kiểm thử đơn vị).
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
except ImportError:
    import paths


CHART_EXPLANATIONS: Dict[str, Dict[str, Any]] = {
    "forecast_3m": {
        "title": "📈 Dự báo 3 tháng (12/2026 – 02/2027) & Ngưỡng cảnh báo 4 cấp",
        "subtitle": "Chuỗi HCDC chuẩn hóa tuần ISO + Vùng bất định + Đối chứng đa mô hình + Ngưỡng P75/P90",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Theo dõi liên tục số ca thật, tháng suy diễn từ 2024–11/2026 và đường dự báo đệ quy 3 tháng tới của mô hình tốt nhất."),
            ("Cách đọc trục & màu sắc:", "Chấm xanh là số liệu HCDC thật; kim cương cam là tháng suy diễn kèm thanh sai số; dải xanh lá nhạt là vùng bất định mở rộng dần theo từng bước; hai vạch ngang cam/đỏ là ngưỡng cảnh báo Cao (P75) và Rất cao (P90)."),
            ("Kết luận thực tế:", "Sau đỉnh tháng 10–11/2026 (~8.558–8.584 ca), mô hình dự báo xu hướng giảm dần qua mùa khô 12/2026 (7.377 ca) → 01/2027 (5.075 ca) → 02/2027 (3.708 ca), ở mức Trung bình (Theo dõi)."),
        ],
    },
    "xai_local": {
        "title": "🔍 Giải thích cục bộ (Local SHAP) cho từng tháng dự báo",
        "subtitle": "Đóng góp tăng (+) hoặc kéo giảm (-) của từng biến đầu vào lên log(tỷ suất mắc/100k dân/tuần)",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Giải thích vì sao mô hình lại dự báo tăng hay giảm ở riêng từng tháng 12/2026, 01/2027 và 02/2027."),
            ("Cách đọc trục & màu sắc:", "Cột hướng lên trên 0 là yếu tố đẩy dịch tăng; cột hướng xuống dưới 0 là yếu tố kéo dịch giảm so với mức nền lịch sử."),
            ("Kết luận thực tế:", "Tháng 12/2026 còn giữ quán tính cao do đà dịch tháng trước (log_inc_lag1) và mưa cách 2 tháng (rain_lag2); từ 01/2027 bước vào mùa khô, mưa giảm kéo mạnh dự báo đi xuống."),
        ],
    },
    "pop_norm": {
        "title": "👥 Hiệu quả chuẩn hóa Dân số & Tuần ISO trước/sau sáp nhập 1/7/2025",
        "subtitle": "So sánh ca mắc thô (trên) vs tỷ suất chuẩn hóa inc_pw trên 100.000 dân/tuần (dưới)",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Chứng minh bước chuyển từ 'đếm số ca thô' sang 'tỷ suất trên 100.000 dân/tuần' giúp loại bỏ cú nhảy cơ học khi TP.HCM mở rộng địa giới."),
            ("Cách đọc trục & màu sắc:", "Vạch đỏ đứt nét đánh dấu mốc 1/7/2025 (dân số tăng từ ~9,89 triệu lên ~14,09 triệu và diện tích từ 2.095 lên 6.780,43 km²)."),
            ("Kết luận thực tế:", "Thay vì bị gãy chuỗi, tỷ suất inc_pw nối mượt hai giai đoạn và chuẩn hóa tháng 4 tuần vs 5 tuần ISO, giữ nguyên được dữ liệu từ T07/2025 để huấn luyện."),
        ],
    },
    "benchmark_6m": {
        "title": "🏁 Đối chứng 6 mô hình: Holdout T08–T10/2026 & Expanding CV Real MAPE",
        "subtitle": "So sánh công bằng MLPRegressor, Ridge, SVR (RBF), XGBoost, RandomForest và Baseline mùa vụ",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Đánh giá năng lực dự báo ngoài mẫu trên 6 vòng Expanding CV (11 tháng thật) và 3 tháng Holdout cuối cùng T08–T10/2026."),
            ("Cách đọc trục & màu sắc:", "Bên trái: đường càng bám sát đường đen Thực tế càng tốt. Bên phải: cột xám là sai số CV tháng thật, cột xanh là sai số Holdout — cột càng thấp càng chính xác."),
            ("Kết luận thực tế:", "MLPRegressor dẫn đầu (Combined MAPE = 14,52%; Holdout MAPE = 2,90%), vượt xa Baseline mùa vụ (38,77%); mô hình cây (XGBoost, RF) dễ bị hụt khi ngoại suy đỉnh mới trên mẫu nhỏ."),
        ],
    },
    "ablation_4": {
        "title": "🧪 Ablation Study 4 tầng: Đóng góp của từng trụ cột dữ liệu",
        "subtitle": "Thử nghiệm tăng dần 4 → 6 → 8 → 10 đặc trưng trên Combined MAPE (%)",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Đo lường lợi ích thực sự khi lần lượt bổ sung Khí hậu Lag 1, Mưa cực đoan & Lag 2, rồi GIS Ngập & Mật độ dân số."),
            ("Cách đọc trục & màu sắc:", "Mỗi cụm cột là một giai đoạn đặc trưng; cột càng thấp mô hình càng chính xác khi kết hợp cả CV tháng thật và Holdout."),
            ("Kết luận thực tế:", "Bộ 6 biến S2 (+ Mưa & Aedes Lag 1) ổn định CV nhất (TB 5 mô hình giảm từ 21,84% xuống 19,49%), trong khi S4 (đủ 10 biến 4 trụ cột) giúp MLP đạt Holdout tốt nhất (2,90%)."),
        ],
    },
    "spearman_vif": {
        "title": "🔬 Chẩn đoán Tương quan Spearman & Đa cộng tuyến (VIF) 10 đặc trưng",
        "subtitle": "Phát hiện biến liên hệ mạnh với dịch và mức độ trùng lặp thông tin giữa các biến đầu vào",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Bên trái đo độ tương quan đơn điệu giữa từng cặp biến; bên phải kiểm tra đa cộng tuyến VIF."),
            ("Cách đọc trục & màu sắc:", "Heatmap đỏ là tương quan thuận, xanh là nghịch. Ở biểu đồ VIF: xanh dương (<=5) là an toàn, cam (5–10) cần lưu ý, đỏ (>10) trùng lặp cao."),
            ("Kết luận thực tế:", "log_inc_lag1 (0,904), rain_lag2 (0,752) và flood_risk_lag1 (0,703) liên kết mạnh với dịch; nhóm mưa–muỗi–ngập có VIF cao (>20) vì cùng tăng trong mùa mưa."),
        ],
    },
    "xai_global": {
        "title": "🧠 Giải thích mô hình toàn cục (XAI): TreeSHAP, LinearSHAP & Beeswarm",
        "subtitle": "Xếp hạng tầm quan trọng đặc trưng và chiều hướng tác động (thấp/cao) lên tỷ suất dịch",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Mở hộp đen AI xem mô hình dựa vào biến nào nhiều nhất và giá trị cao/thấp của biến đó đẩy dịch lên hay kéo xuống."),
            ("Cách đọc trục & màu sắc:", "Bên phải là biểu đồ đàn ong (Beeswarm): mỗi chấm là 1 tháng; chấm đỏ là giá trị biến cao, xanh là thấp; nằm bên phải 0 làm tăng dịch, bên trái 0 làm giảm."),
            ("Kết luận thực tế:", "Top 3 động lực đồng thuận nhất là log_inc_lag1 (quán tính dịch), rain_lag2 (mưa trễ 2 tháng) và pop_density (mật độ dân số)."),
        ],
    },
    "raw_audit": {
        "title": "📋 Kiểm kê dữ liệu gốc HCDC (01/2024 – 11/2026)",
        "subtitle": "Ma trận 35 tháng (24 tháng có số liệu thật · 11 tháng trống cần suy diễn) & tổng ca tích lũy theo năm",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Cho thấy bức tranh đầy đủ của file Excel gốc HCDC giai đoạn 2024–11/2026 sau khi loại bỏ hoàn toàn năm 2023 (do năm 2023 không có số liệu thật theo tháng)."),
            ("Cách đọc trục & màu sắc:", "Bên trái: ô xanh lam là tháng đủ số liệu thật, ô cam là tháng trống được suy diễn theo mốc tích lũy (có dấu *), ô xám là 12/2026 chưa tới kỳ. Bên phải: số tháng thật vs tháng trống kèm tổng ca cả năm."),
            ("Kết luận thực tế:", "Năm 2023 bị loại bỏ hoàn toàn vì không có số liệu thật theo tháng (chỉ là suy diễn); giai đoạn 01/2024–11/2026 còn 35 tháng gồm 24 tháng thật và 11 tháng trống suy diễn có ràng buộc tích lũy làm nền ổn định cho mô hình."),
        ],
    },
    "mom_backtest": {
        "title": "🔄 Tốc độ biến động mùa vụ (% MoM) & Kiểm chứng che ẩn Backtest",
        "subtitle": "Chu kỳ tăng/giảm từng tháng theo tuần ISO (trái) và kiểm chứng Leave-One-Year-Out trên 14 tháng thật (phải)",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Đo tốc độ tăng/giảm bình quân hàng tháng (% MoM) dùng để nội suy tháng khuyết và kiểm tra sai số khi che ẩn các tháng đã biết đáp án."),
            ("Cách đọc trục & màu sắc:", "Bên trái: cột xanh là mùa khô giảm đều (T1–T5), cột cam là mùa mưa tăng mạnh (đỉnh tăng tốc T6–T7 tới +86,1%). Bên phải: đường xanh là số ca thật HCDC, đường cam là kết quả suy diễn % MoM trên 14 tháng kiểm chứng."),
            ("Kết luận thực tế:", "Phương pháp % MoM theo tuần đạt MAPE = 21,35% (Median APE = 17,53%, MAE = 844 ca) trước khi ràng buộc thêm mốc tích lũy."),
        ],
    },
    "imputed_months": {
        "title": "🧩 Suy diễn 11 tháng trống có ràng buộc mốc tích lũy (2024–2026)",
        "subtitle": "So sánh ước lượng thuần % MoM với kết quả đã hiệu chỉnh khớp 100% mốc tích lũy HCDC kèm biên độ sai số",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Minh bạch hóa toàn bộ 11 tháng khuyết trong cửa sổ huấn luyện ML (03–07/2024, 07–08/2025, 01–03/2026 và 11/2026 mới có 3/4 tuần thật)."),
            ("Cách đọc trục & màu sắc:", "Cột xám là ước lượng thuần % MoM; cột xanh (địa giới cũ) / cam (địa giới mới) là số ca sau ràng buộc khớp mốc tích lũy kèm thanh sai số (± ca)."),
            ("Kết luận thực tế:", "Tháng 11/2026 có 3 tuần thật (6.689 ca) được cộng tuần 48 thành 8.584 ca (±1.003 ca), còn Q1/2026 khớp chính xác mốc tích lũy 13.294 ca."),
        ],
    },
    "station_weights": {
        "title": "📡 Trọng số dân số mạng lưới khí tượng (13 trạm cũ → 28 trạm mới)",
        "subtitle": "Phân bổ ảnh hưởng khí hậu theo dân số quận/huyện lân cận (không cào bằng vùng thưa dân và vùng đông dân)",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Trình bày cách tổng hợp dữ liệu từ 13 trạm TP.HCM cũ (trước 1/7/2025) và 28 trạm TP.HCM mở rộng (từ 1/7/2025) thành chuỗi thời tiết đại diện dân cư."),
            ("Cách đọc trục & màu sắc:", "Bên trái: tỷ trọng 13 trạm cũ. Bên phải: Top 15 trong 28 trạm mới, phân biệt trạm TP.HCM lõi (xanh ngọc) và trạm Bình Dương / BR-VT sáp nhập (vàng cam)."),
            ("Kết luận thực tế:", "Các khu vực đông dân như Chợ Lớn, Thủ Đức, Tân Bình, Bình Chánh chi phối tỷ trọng lớn nhất, phản ánh đúng mức độ phơi nhiễm dịch tễ."),
        ],
    },
    "climate_gis_4p": {
        "title": "🌦️ Chuỗi 4 Trụ Cột sau xử lý: Mưa 28 trạm · Aedes · Ngập GIS IDW vs Tỷ suất dịch",
        "subtitle": "Đối chiếu đồng thời lượng mưa trọng số, chỉ số muỗi Aedes, điểm ngập 20 vùng (IDW) và tỷ suất inc_pw (01/2024–11/2026)",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Tổng hợp toàn bộ đầu vào đã xử lý của 4 trụ cột theo từng tháng trước khi tạo biến trễ (lag 1–2 tháng) cho mô hình học máy."),
            ("Cách đọc trục & màu sắc:", "Tầng trên: cột xanh là lượng mưa trọng số (mm), đường đỏ là tỷ suất inc_pw (/100k dân/tuần). Tầng dưới: đường xanh lá là điểm muỗi Aedes (0–100), đường tím là nguy cơ ngập GIS IDW (0–100) và cột xanh nhạt là số ngày mưa lớn."),
            ("Kết luận thực tế:", "Đỉnh mưa, chỉ số Aedes (~100) và ngập GIS (>75–84 điểm) xuất hiện vào T6–T10, kéo đỉnh tỷ suất dịch tăng theo độ trễ 1–2 tháng."),
        ],
    },
    "yoy": {
        "title": "📈 So sánh diễn biến 12 tháng: 2024 – 2026",
        "subtitle": "Chuỗi số liệu HCDC TP.HCM đã chuẩn hóa (phân biệt tháng thật vs tháng suy diễn) & đối chiếu qua các năm",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Cho thấy chu kỳ tăng giảm theo mùa qua các năm 2024, 2025, 2026 và mức độ dịch năm hiện tại so với cùng kỳ."),
            ("Cách đọc trục & màu sắc:", "Trục ngang là 12 tháng (T1–T12), trục dọc là số ca. Đường đứt xám là 2024, xanh ngọc là 2025, đỏ đậm là 2026; điểm tròn là số liệu thật HCDC, điểm thoi là tháng suy diễn có ràng buộc tích lũy."),
            ("Kết luận thực tế:", "Sau mốc sáp nhập 1/7/2025 (14,09 triệu dân), quy mô ca mắc TP.HCM mới tăng lên vùng 8.000–11.500 ca/tháng trong mùa cao điểm T7–T12."),
        ],
    },
    "top5_comp": {
        "title": "🏆 Top 5 Quận/Huyện nguy cơ nền & Đối chiếu 6 mô hình",
        "subtitle": "Xếp hạng khu vực trọng điểm từ dữ liệu có địa chỉ 2024–2025 và bảng dự báo đa mô hình",
        "bullets": [
            ("Bảng này cho biết gì?", "So sánh con số dự báo 3 tháng của cả 6 mô hình và liệt kê 5 quận/huyện có nền dịch cao nhất trước khi sáp nhập."),
            ("Cách đọc thông tin:", "Các mô hình cùng đồng thuận xu hướng giảm từ 12/2026 sang 02/2027; 5 quận/huyện giúp ưu tiên lực lượng dự phòng."),
            ("Lưu ý dữ liệu:", "Hồ sơ `sxh2026.xlsx` ẩn danh địa chỉ nên phần chia theo quận dựa trên phân bổ nền giai đoạn 2024–2025."),
        ],
    },
    "weather_compare": {
        "title": "🌦️ Đối chiếu Khí tượng Đa trạm · Aedes · Ngập GIS & Tỷ suất dịch theo tháng",
        "subtitle": "Quan sát độ trễ sinh học giữa mưa (13→28 trạm), chỉ số muỗi Aedes, ngập IDW và tỷ suất mắc inc_pw",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Đặt dữ liệu khí hậu & GIS đã xử lý theo trọng số dân số cạnh đường dịch tễ TP.HCM để quan sát trực quan tác động của thời tiết."),
            ("Cách đọc thông tin:", "Tầng trên là cột lượng mưa trọng số (mm) và đường đỏ tỷ suất inc_pw (/100k dân/tuần); tầng dưới là điểm muỗi Aedes, nguy cơ ngập GIS IDW và số ngày mưa lớn."),
            ("Kết luận thực tế:", "Đỉnh dịch thường xuất hiện chậm hơn đỉnh mưa khoảng 1–2 tháng (khớp với phát hiện `rain_lag2` trong mô hình XAI)."),
        ],
    },
    "epi_expert_analysis": {
        "title": "🩺 Chuyên gia Dịch tễ AI (Gemini) — Phân tích Hồ sơ & Tình hình Dịch tễ",
        "subtitle": "Gửi số liệu giám sát hoặc dán báo cáo dịch tễ để Gemini đóng vai Chuyên gia Dịch tễ học phân tích chuyên sâu & đề xuất ứng phó",
        "bullets": [
            ("Công cụ này làm gì?", "Đóng vai Chuyên gia Cao cấp về Dịch tễ học & Kiểm soát Bệnh truyền nhiễm, tiếp nhận số liệu giám sát ca mắc, ca nặng, ổ dịch, chỉ số véc-tơ hoặc báo cáo thực địa để phân tích chuyên sâu."),
            ("Cách sử dụng:", "Chọn nhanh mẫu báo cáo hoặc nhập thông tin dịch tễ của địa bàn (có thể bật đối chiếu nền 4 trụ cột TP.HCM từ notebook và Google Search Grounding), sau đó bấm gửi phân tích."),
            ("Kết quả đầu ra:", "Phân tầng mức nguy cơ & độ khẩn, phân tích tốc độ lây truyền – gánh nặng ca nặng, cảnh báo dấu hiệu đỏ, chỉ ra khoảng trống dữ liệu và lập kế hoạch ứng phó 24–48h / 1–2 tuần kèm tệp báo cáo Markdown."),
        ],
    },
    "dengue_vs_temp": {
        "title": "🌡️ Quan hệ Dịch tễ SXH ↔ Nhiệt độ & Nắng nóng (Temperature / Heat)",
        "subtitle": "Kiểm tra xem nhiệt độ cao có gắn với ca mắc tăng hay vùng nhiệt ẩm tối ưu cho muỗi Aedes (26–30°C) mới bùng phát mạnh",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Đối chiếu nhiệt độ trung bình (temp_w), độ ẩm (hum_w) và tỷ suất mắc inc_pw tại TP.HCM (01/2024–11/2026)."),
            ("Cách đọc trục & màu sắc:", "Bên trái: trục ngang là nhiệt độ (°C), dải xanh là vùng sinh sản tối ưu của muỗi Aedes (26–30°C), màu chấm thể hiện độ ẩm (%). Bên phải: đường cam là nhiệt độ theo tháng, đường đỏ là tỷ suất inc_pw."),
            ("Kết luận thực tế:", "Ở TP.HCM (khí hậu nhiệt đới), nắng nóng khô đỉnh điểm mùa khô (30–31,5°C, ẩm <68%) lại có số ca thấp nhất (Spearman r = -0,638); dịch bùng phát mạnh khi nhiệt độ dịu xuống 26–28,5°C kèm độ ẩm >80%."),
        ],
    },
    "dengue_vs_rain": {
        "title": "🌧️ Quan hệ Dịch tễ SXH ↔ Lượng mưa & Thời tiết theo Độ trễ (Lag 0 → Lag 2)",
        "subtitle": "Kiểm chứng mưa nhiều làm tăng nước đọng lăng quăng và kéo đỉnh dịch sau 1–2 tháng",
        "bullets": [
            ("Biểu đồ cho biết gì?", "So sánh trực tiếp tương quan giữa lượng mưa cùng tháng (Lag 0), trễ 1 tháng (Lag 1) và trễ 2 tháng (Lag 2) với tỷ suất inc_pw."),
            ("Cách đọc trục & màu sắc:", "3 khung từ trái sang phải tăng dần độ trễ; màu điểm biểu thị chỉ số sinh thái muỗi Aedes (0–100) và đường đỏ là xu hướng tuyến tính OLS."),
            ("Kết luận thực tế:", "Tương quan tăng vọt từ Lag 0 (r = +0,260) → Lag 1 (r = +0,571) → đạt cực đại ở Lag 2 (r = +0,754), khẳng định chu kỳ từ mưa đọng → muỗi trưởng thành → ca bệnh mất ~1–2 tháng."),
        ],
    },
    "dengue_vs_flood": {
        "title": "🌊 Quan hệ Dịch tễ SXH ↔ Ngập lụt & Triều cường (Hiệu ứng Hậu ngập)",
        "subtitle": "Kiểm tra mức tăng tỷ suất ca bệnh tại thời điểm ngập (t) và sau ngập 1–2 tháng (t+1, t+2)",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Đo lường mối liên hệ giữa nguy cơ ngập GIS IDW (20 vùng ngập TP.HCM) với tỷ suất ca mắc theo độ trễ hậu ngập."),
            ("Cách đọc trục & màu sắc:", "Bên trái: nguy cơ ngập tháng trước vs tỷ suất inc_pw (màu chấm là hệ số triều cường). Bên phải: tỷ suất inc_pw trung bình tại t, t+1, t+2 theo 3 ngưỡng ngập Thấp (<40), Trung bình (40–65), Cao (≥65)."),
            ("Kết luận thực tế:", "Tháng ngập Cao (≥65) có tỷ suất trung bình sau ngập 1 tháng (t+1) đạt 11,79/100k/tuần (~6.994 ca), cao gấp 4,1 lần so với nhóm ngập Thấp (2,89/100k/tuần); Spearman Lag 2 đạt r = +0,772."),
        ],
    },
    "dengue_vs_pop": {
        "title": "👥 Quan hệ Dịch tễ SXH ↔ Dân số & Mật độ Dân số (Không gian & Thời gian)",
        "subtitle": "So sánh 31 Quận/Huyện TP.HCM (trái) và tác động mở rộng địa giới 1/7/2025 từ 9,89 triệu lên 14,09 triệu dân (phải)",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Kiểm tra cả hai chiều: các quận đông dân/mật độ cao có nhiều ca hơn không, và biến thiên dân số theo mốc sáp nhập ảnh hưởng thế nào đến tổng ca."),
            ("Cách đọc trục & màu sắc:", "Bên trái: mật độ dân số 2025 (người/km², thang log) vs số ca theo quận; kích thước bong bóng tỷ lệ với dân số, màu xanh ngọc là 22 quận/huyện lõi TP.HCM và màu vàng là 9 địa bàn sáp nhập. Bên phải: ca trung bình tháng trước vs sau 1/7/2025."),
            ("Kết luận thực tế:", "Các quận mật độ cao & đông dân (Bình Thạnh, Gò Vấp, Quận 12, Thủ Đức, Phú Nhuận) có tương quan dương rõ rệt (r mật độ = +0,597); tổng ca TP.HCM tăng vọt sau sáp nhập 1/7/2025 do dân số cộng gộp tăng +42,5%."),
        ],
    },
    "factor_relations": {
        "title": "🔗 Tương tác Nội tại giữa Các Yếu tố (Nhiệt độ · Mưa · Ngập · Aedes)",
        "subtitle": "Khám phá mối quan hệ giữa chính các biến môi trường với nhau (lý giải cơ chế đa cộng tuyến & sinh thái)",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Đặt 4 cặp yếu tố môi trường cạnh nhau: Nhiệt độ vs Mưa, Mưa vs Ngập (theo Triều cường), Nhiệt độ vs Độ ẩm (theo Aedes) và Ngập vs Aedes."),
            ("Cách đọc trục & màu sắc:", "Ô (2,1) tô xanh vùng tối ưu 26–30°C kèm vạch đứt độ ẩm 80%; các điểm màu thể hiện mức độ của biến thứ ba (Triều cường, Aedes, Lượng mưa)."),
            ("Kết luận thực tế:", "Mưa quyết định trực tiếp nguy cơ ngập (r = +0,892) và kéo ngập–Aedes đồng biến cực mạnh (r = +0,912), trong khi nắng nóng cao lại nghịch biến với độ ẩm (r = -0,563) và mưa (r = -0,338)."),
        ],
    },
    "cv_oof_traj": {
        "title": "📉 Quỹ đạo Dự báo Ngoài mẫu Expanding-Window CV (6 Folds · 16 tháng OOF)",
        "subtitle": "So sánh độ bám đường cong dịch theo thời gian của 6 mô hình trước giai đoạn Holdout T08–T10/2026",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Cho thấy từng điểm dự báo thử (Out-of-Fold) qua 6 vòng kiểm chứng thời gian mở rộng dần từ 03/2025 đến 07/2026."),
            ("Cách đọc trục & màu sắc:", "Đường đen đậm là chuỗi thực tế HCDC (chấm tròn là số thật, thoi là tháng suy diễn); đường xanh ngọc đậm là mô hình tốt nhất MLPRegressor."),
            ("Kết luận thực tế:", "MLPRegressor bám sát bước chuyển mùa và quy mô dịch sau sáp nhập 07/2025 tốt nhất (CV Real R² = 0,556; MAPE = 26,15%), vượt xa Baseline mùa vụ (54,33%)."),
        ],
    },
    "xai_perm": {
        "title": "🎯 Permutation Importance trên Mô hình Quán quân (MLPRegressor & SVR)",
        "subtitle": "Đo mức tăng sai số MAE trên log(inc_pw) khi xáo trộn ngẫu nhiên từng đặc trưng (n_repeats = 30)",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Vì mô hình tốt nhất là mạng nơ-ron phi tuyến MLPRegressor (không dùng cây), Permutation Importance đo trực tiếp mức độ phụ thuộc của MLP & SVR vào từng đầu vào."),
            ("Cách đọc trục & màu sắc:", "Thanh càng dài sang phải nghĩa là khi làm nhiễu biến đó, sai số dự báo tăng càng mạnh — biến đó càng thiết yếu với mô hình."),
            ("Kết luận thực tế:", "MLPRegressor dựa mạnh nhất vào quán tính dịch (log_inc_lag1: 0,209), mật độ dân số chuẩn hóa (pop_density: 0,124), mưa trễ 2 tháng (rain_lag2: 0,113) và log_inc_lag2 (0,102)."),
        ],
    },
    "models_3m_bar": {
        "title": "📊 Biểu đồ cột Đối chiếu Dự báo 3 Tháng (12/2026 – 02/2027) của 6 Mô hình",
        "subtitle": "So sánh trực quan tổng số ca dự báo hàng tháng giữa MLPRegressor, Ridge, SVR, XGBoost, RandomForest & Baseline",
        "bullets": [
            ("Biểu đồ cho biết gì?", "Đặt cạnh nhau chiều cao cột dự báo của cả 6 thuật toán trong 3 tháng tới để kiểm tra mức độ đồng thuận xu hướng."),
            ("Cách đọc trục & màu sắc:", "Mỗi cụm 6 cột là một tháng (12/2026 5 tuần ISO, 01/2027 và 02/2027 mỗi tháng 4 tuần ISO); số trên đầu cột là tổng ca dự báo."),
            ("Kết luận thực tế:", "Tất cả 6 mô hình đều đồng thuận xu hướng giảm dần từ 12/2026 sang 02/2027 theo chu kỳ mùa khô; MLPRegressor và Ridge Regression cho kết quả sát nhau nhất."),
        ],
    },
}


def load_experiment_v2_summary(path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Nạp dữ liệu tổng hợp từ notebook 4 trụ cột (`hcmc_experiment_v2_summary.json`)."""
    target = Path(path) if path is not None else getattr(
        paths,
        "HCMC_EXPERIMENT_V2_SUMMARY_JSON",
        paths.PROCESSED_DIR / "hcmc_experiment_v2_summary.json",
    )
    if not target.exists():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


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
    return {
        "latest_cases": latest_cases,
        "latest_period": latest_period,
        "latest_is_imputed": latest_is_imputed,
        "latest_err_abs": latest_err_abs,
        "best_model_name": str(best.get("name") or "MLPRegressor"),
        "combined_mape_pct": float(best.get("combined_mape_pct") or 0.0),
        "holdout_mape_pct": float(best.get("holdout_mape_pct") or 0.0),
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


def build_forecast_3m_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ 1: Chuỗi HCDC 2024–11/2026 + Dự báo 3 tháng 12/2026–02/2027 + Ngưỡng P75/P90."""
    if not summary or not summary.get("historical_series_2024_2026") or not summary.get("official_forecast"):
        return _empty_fig("Dự báo SXH TP.HCM 3 tháng (12/2026 – 02/2027)")

    hist_df = pd.DataFrame(summary["historical_series_2024_2026"]).sort_values(["year", "month"]).reset_index(drop=True)
    fc_df = pd.DataFrame(summary["official_forecast"]).sort_values(["year", "month"]).reset_index(drop=True)
    fc_df["date"] = _month_end_strs(fc_df.to_dict("records"))

    obs_df = hist_df.loc[~hist_df["is_imputed"]]
    imp_df = hist_df.loc[hist_df["is_imputed"]]

    best_name = str((summary.get("best_model") or {}).get("name") or "MLPRegressor")
    anchor_date = str(hist_df["date"].iloc[-1])
    anchor_val = float(hist_df["cases"].iloc[-1])
    anchor_err = float(hist_df["err_abs"].iloc[-1] or 0.0)

    fc_dates = [anchor_date] + list(fc_df["date"])
    fc_vals = [anchor_val] + [float(v) for v in fc_df["Ca dự báo"]]
    fc_up = [anchor_val + anchor_err] + [float(v) for v in fc_df["upper"]]
    fc_lo = [max(0.0, anchor_val - anchor_err)] + [float(v) for v in fc_df["lower"]]

    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=hist_df["date"], y=hist_df["cases"], mode="lines",
        line=dict(color="#94A3B8", width=1.8), name="Chuỗi lịch sử (2024–11/2026)",
    ))
    fig.add_trace(go.Scatter(
        x=obs_df["date"], y=obs_df["cases"], mode="markers+lines",
        line=dict(color="#0284C7", width=2.4), marker=dict(size=7, color="#0284C7"),
        name="Số liệu thật HCDC",
    ))
    fig.add_trace(go.Scatter(
        x=imp_df["date"], y=imp_df["cases"], mode="markers",
        marker=dict(size=8, color="#EA580C", symbol="diamond"),
        error_y=dict(type="data", array=imp_df["err_abs"].fillna(0).tolist(), visible=True, color="#FB923C"),
        name="Tháng suy diễn ± sai số",
    ))
    fig.add_trace(go.Scatter(
        x=fc_dates + fc_dates[::-1], y=fc_up + fc_lo[::-1],
        fill="toself", fillcolor="rgba(22, 163, 74, 0.16)",
        line=dict(color="rgba(255,255,255,0)"), hoverinfo="skip",
        name=f"Vùng bất định ({best_name})",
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
        ("Ridge Regression", "#0284C7"),
        ("XGBoost Regressor", "#9333EA"),
        ("RandomForestRegressor", "#D97706"),
        ("SVR (RBF)", "#DC2626"),
        ("Seasonal Incidence Baseline", "#F59E0B"),
    ]:
        if alt_name != best_name and alt_name in comp_map:
            alt_df = pd.DataFrame(comp_map[alt_name]).sort_values(["year", "month"])
            fig.add_trace(go.Scatter(
                x=fc_dates, y=[anchor_val] + [float(v) for v in alt_df["Ca dự báo"]],
                mode="lines+markers", line=dict(color=alt_color, width=1.8, dash="dot"),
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
    fig.add_annotation(x="2025-07-01", y=1.03, yref="paper", showarrow=False, text="Sáp nhập 1/7/2025", font=dict(color="#DC2626", size=12))
    fig.update_layout(
        xaxis_title="Thời gian", yaxis_title="Số ca mắc / tháng",
        height=470, margin=dict(l=20, r=20, t=30, b=20),
        legend=dict(orientation="h", y=1.18),
    )
    return fig


def build_pop_normalization_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ 2: So sánh Ca mắc thô/tháng vs Tỷ suất chuẩn hóa inc_pw (ca/100k dân/tuần)."""
    if not summary or not summary.get("historical_series_2024_2026"):
        return _empty_fig("Chuẩn hóa Dân số & Tuần ISO")

    hist_df = pd.DataFrame(summary["historical_series_2024_2026"]).sort_values(["year", "month"]).reset_index(drop=True)
    obs_df = hist_df.loc[~hist_df["is_imputed"]]
    imp_df = hist_df.loc[hist_df["is_imputed"]]

    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.12,
        subplot_titles=(
            "Ca mắc thô / tháng (Có bước nhảy cơ học tại mốc sáp nhập 1/7/2025)",
            "Tỷ suất chuẩn hóa dân số: inc_pw (ca / 100.000 dân / tuần)",
        ),
    )
    fig.add_trace(go.Scatter(x=hist_df["date"], y=hist_df["cases"], mode="lines", line=dict(color="#94A3B8", width=1.6, dash="dot"), name="Chuỗi ca thô"), row=1, col=1)
    fig.add_trace(go.Scatter(x=obs_df["date"], y=obs_df["cases"], mode="markers+lines", line=dict(color="#0284C7", width=2.2), marker=dict(size=7), name="Số liệu thật"), row=1, col=1)
    fig.add_trace(go.Scatter(
        x=imp_df["date"], y=imp_df["cases"], mode="markers",
        marker=dict(size=8, color="#EA580C", symbol="diamond"),
        error_y=dict(type="data", array=imp_df["err_abs"].fillna(0).tolist(), visible=True, color="#FB923C"),
        name="Tháng suy diễn ± sai số",
    ), row=1, col=1)
    fig.add_trace(go.Scatter(
        x=hist_df["date"], y=hist_df["inc_pw"], mode="lines+markers",
        line=dict(color="#0F766E", width=2.5), marker=dict(size=6, color="#0F766E"),
        name="Tỷ suất inc_pw (/100k dân/tuần)",
    ), row=2, col=1)
    for r_idx in (1, 2):
        fig.add_vline(x="2025-07-01", line_color="#DC2626", line_dash="dash", line_width=1.5, row=r_idx, col=1)
    fig.update_layout(height=520, margin=dict(l=20, r=20, t=40, b=20), legend=dict(orientation="h", y=1.12))
    return fig


def build_benchmark_6models_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ 3: Holdout T08–T10/2026 & So sánh CV Real MAPE vs Holdout MAPE (%) của 6 mô hình."""
    if not summary or not summary.get("benchmark_6_models") or not summary.get("holdout_detail"):
        return _empty_fig("Đối chứng 6 mô hình")

    bench_df = pd.DataFrame(summary["benchmark_6_models"])
    ho_df = pd.DataFrame(summary["holdout_detail"])
    best_name = str((summary.get("best_model") or {}).get("name") or "MLPRegressor")

    fig = make_subplots(
        rows=1, cols=2, column_widths=[0.52, 0.48],
        subplot_titles=("Holdout T08–T10/2026: Thực tế vs 6 Mô hình", "Sai số CV Real MAPE vs Holdout MAPE (%)"),
    )
    fig.add_trace(go.Scatter(
        x=ho_df["Tháng/Năm"], y=ho_df["Thực tế"], mode="lines+markers",
        name="Thực tế", line=dict(color="#0F172A", width=3.2), marker=dict(size=9),
    ), row=1, col=1)
    palette = {
        "MLPRegressor": "#0D9488",
        "Ridge Regression": "#0284C7",
        "SVR (RBF)": "#DC2626",
        "XGBoost Regressor": "#16A34A",
        "RandomForestRegressor": "#9333EA",
        "Seasonal Incidence Baseline": "#F59E0B",
    }
    for m_name, col in palette.items():
        if m_name in ho_df.columns:
            fig.add_trace(go.Scatter(
                x=ho_df["Tháng/Năm"], y=ho_df[m_name], mode="lines+markers",
                name=m_name,
                line=dict(color=col, width=2.6 if m_name == best_name else 1.7, dash="solid" if m_name == best_name else "dash"),
            ), row=1, col=1)

    fig.add_trace(go.Bar(x=bench_df["Mô hình"], y=bench_df["CV_Real_MAPE (%)"], name="CV Real MAPE (%)", marker_color="#94A3B8"), row=1, col=2)
    fig.add_trace(go.Bar(x=bench_df["Mô hình"], y=bench_df["Holdout_MAPE (%)"], name="Holdout MAPE (%)", marker_color="#0284C7"), row=1, col=2)
    fig.update_layout(height=420, barmode="group", margin=dict(l=20, r=20, t=40, b=30), legend=dict(orientation="h", y=1.20))
    return fig


def build_ablation_4stages_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ 4: Ablation Study 4 tầng (S1 → S4) đo đóng góp từng nhóm đặc trưng."""
    if not summary or not summary.get("ablation_study"):
        return _empty_fig("Ablation Study 4 Tầng")

    ab_df = pd.DataFrame(summary["ablation_study"])
    best_name = str((summary.get("best_model") or {}).get("name") or "MLPRegressor")
    best_col = f"{best_name} Combined_MAPE (%)"
    if best_col not in ab_df.columns:
        candidates = [c for c in ab_df.columns if c.endswith("Combined_MAPE (%)") and not c.startswith(("XGBoost", "TB 5"))]
        best_col = candidates[0] if candidates else "XGBoost Combined_MAPE (%)"

    fig = go.Figure()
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
    fig.update_layout(
        yaxis_title="Combined MAPE (%)", barmode="group",
        height=420, margin=dict(l=20, r=20, t=30, b=30),
        legend=dict(orientation="h", y=1.18),
    )
    return fig


def build_spearman_vif_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ 5: Ma trận tương quan Spearman & Chỉ số đa cộng tuyến VIF."""
    if not summary or not summary.get("spearman_matrix") or not summary.get("feature_diagnostics"):
        return _empty_fig("Chẩn đoán Spearman & VIF")

    sp = summary["spearman_matrix"]
    diag_df = pd.DataFrame(summary["feature_diagnostics"]).sort_values("VIF", ascending=True)

    fig = make_subplots(
        rows=1, cols=2, column_widths=[0.57, 0.43],
        subplot_titles=("Ma trận Tương quan Spearman (10 Đặc trưng + Target)", "Chỉ số Đa cộng tuyến VIF"),
    )
    vals = np.asarray(sp["values"], dtype=float)
    fig.add_trace(go.Heatmap(
        z=vals, x=sp["labels"], y=sp["labels"],
        colorscale="RdBu", zmid=0, zmin=-1, zmax=1,
        text=np.round(vals, 2), texttemplate="%{text}", textfont=dict(size=9),
        showscale=True,
    ), row=1, col=1)
    fig.add_trace(go.Bar(
        x=diag_df["VIF"], y=diag_df["Đặc trưng"], orientation="h",
        marker_color=["#DC2626" if v > 10 else ("#F59E0B" if v > 5 else "#0284C7") for v in diag_df["VIF"]],
        text=[f"{v:.2f}" for v in diag_df["VIF"]], textposition="outside",
        showlegend=False,
    ), row=1, col=2)
    fig.add_vline(x=5.0, line_color="#F59E0B", line_dash="dot", row=1, col=2)
    fig.add_vline(x=10.0, line_color="#DC2626", line_dash="dash", row=1, col=2)
    fig.update_layout(height=470, margin=dict(l=20, r=30, t=40, b=20))
    return fig


def build_xai_global_beeswarm_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ 6: Tầm quan trọng toàn cục (% SHAP) & Biểu đồ đàn ong Beeswarm."""
    if not summary or not summary.get("xai_global") or not summary.get("shap_beeswarm"):
        return _empty_fig("Giải thích Mô hình Toàn cục (XAI / SHAP)")

    xai_df = pd.DataFrame(summary["xai_global"]).iloc[::-1].reset_index(drop=True)
    bs = summary["shap_beeswarm"]
    series = bs.get("series") or []

    fig = make_subplots(
        rows=1, cols=2, column_widths=[0.46, 0.54],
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
                colorbar=dict(title="Giá trị<br>(Thấp→Cao)", x=1.02) if is_last else None,
            ),
            text=[f"{fname}={rv:.2f} | SHAP={sv:+.3f}" for rv, sv in zip(raw_vals, shap_vals)],
            hoverinfo="text", showlegend=False,
        ), row=1, col=2)

    fig.update_yaxes(tickvals=list(range(len(feat_names))), ticktext=feat_names, row=1, col=2)
    fig.add_vline(x=0.0, line_color="#64748B", line_dash="dash", row=1, col=2)
    fig.update_layout(height=490, barmode="group", margin=dict(l=20, r=30, t=45, b=20), legend=dict(orientation="h", y=1.14))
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
    fig.update_layout(
        xaxis_title="Tháng dự báo",
        yaxis_title="Đóng góp vào log(inc_pw) so với nền",
        barmode="relative", height=420, margin=dict(l=20, r=20, t=30, b=20),
        legend=dict(orientation="h", y=1.22),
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

    cell_text: List[List[str]] = []
    hover_text: List[List[str]] = []
    for r_idx, m_num in enumerate(months_num):
        t_row: List[str] = []
        h_row: List[str] = []
        for c_idx, yr_str in enumerate(years):
            st_v = int(z_mat[r_idx][c_idx])
            obs_v = obs_mat[r_idx][c_idx]
            fill_v = fill_mat[r_idx][c_idx]
            if st_v == 1 and obs_v is not None:
                val_s = _fmt_vi_int(obs_v)
                t_row.append(val_s)
                h_row.append(f"<b>T{m_num:02d}/{yr_str}</b><br>Trạng thái: Đủ số liệu thật HCDC<br>Số ca gốc: {val_s} ca")
            elif st_v == 0:
                val_s = f"~{_fmt_vi_int(fill_v)}*" if fill_v is not None else "Trống"
                t_row.append(val_s)
                fill_full = f"{_fmt_vi_int(fill_v)} ca" if fill_v is not None else "Chưa suy diễn"
                h_row.append(f"<b>T{m_num:02d}/{yr_str}</b><br>Trạng thái: Tháng trống (cần suy diễn)<br>Sau ràng buộc: {fill_full}")
            else:
                t_row.append("Dự báo")
                h_row.append(f"<b>T{m_num:02d}/{yr_str}</b><br>Trạng thái: Kỳ dự báo tương lai (12/2026)")
        cell_text.append(t_row)
        hover_text.append(h_row)

    discrete_cs = [
        [0.0, "#E2E8F0"], [0.33, "#E2E8F0"],
        [0.33, "#FDBA74"], [0.66, "#FDBA74"],
        [0.66, "#38BDF8"], [1.0, "#38BDF8"],
    ]

    fig = make_subplots(
        rows=1, cols=2, column_widths=[0.60, 0.40],
        subplot_titles=(
            "Ma trận 35 tháng (Xanh: Thật HCDC · Cam: Suy diễn*)",
            "Cơ cấu tháng thật vs tháng trống & Tổng ca cả năm",
        ),
    )
    fig.add_trace(
        go.Heatmap(
            z=z_mat, x=years, y=months_lbl,
            colorscale=discrete_cs, zmin=-1, zmax=1, showscale=False,
            text=cell_text, texttemplate="%{text}", textfont=dict(size=11, color="#0F172A"),
            hovertext=hover_text, hoverinfo="text",
            xgap=2, ygap=2,
        ),
        row=1, col=1,
    )
    fig.update_yaxes(autorange="reversed", row=1, col=1)

    ann_df = pd.DataFrame(ann)
    yr_x = [str(int(y)) for y in ann_df["year"]]
    fig.add_trace(
        go.Bar(
            x=yr_x, y=ann_df["observed_months"], name="Tháng đủ số liệu thật",
            marker_color="#0284C7", text=ann_df["observed_months"], textposition="inside",
        ),
        row=1, col=2,
    )
    fig.add_trace(
        go.Bar(
            x=yr_x, y=ann_df["missing_months"], name="Tháng trống suy diễn",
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
    fig.update_layout(
        barmode="stack", height=480, margin=dict(l=20, r=20, t=50, b=20),
        legend=dict(orientation="h", y=1.14),
    )
    return fig


def build_mom_backtest_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ xử lý 2 (Pha 3A): Tốc độ % MoM theo tháng & Kiểm chứng che ẩn Backtest (N=14)."""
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
        rows=1, cols=2, column_widths=[0.46, 0.54],
        subplot_titles=(
            "Tốc độ tăng/giảm % MoM TB theo tháng (± độ lệch chuẩn)",
            "Kiểm chứng che ẩn Leave-One-Year-Out (N=14 tháng thật)",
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
            name="Số liệu thật HCDC", line=dict(color="#0284C7", width=2.8), marker=dict(size=7),
        ),
        row=1, col=2,
    )
    fig.add_trace(
        go.Scatter(
            x=bt_df["Tháng/Năm"], y=bt_df["Suy diễn % MoM"], mode="lines+markers",
            name="Suy diễn % MoM (che ẩn)", line=dict(color="#EA580C", width=2.3, dash="dash"),
            marker=dict(size=8, symbol="diamond"),
            customdata=bt_df["APE (%)"].tolist(),
            hovertemplate="<b>%{x}</b><br>Suy diễn: %{y:,.0f} ca<br>APE: %{customdata:.1f}%<extra></extra>",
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
    fig.update_yaxes(title_text="Số ca / tháng", row=1, col=2)
    fig.update_layout(height=450, margin=dict(l=20, r=20, t=50, b=20), legend=dict(orientation="h", y=1.15))
    return fig


def build_imputed_months_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ xử lý 3 (Pha 3B): 11 tháng trống suy diễn có ràng buộc mốc tích lũy (2024–2026)."""
    imp = (summary or {}).get("imputed_months_detail") or []
    if not imp:
        return _empty_fig("Suy diễn 11 tháng trống có ràng buộc (2024–2026)")

    imp_df = pd.DataFrame(imp).sort_values(["year", "month"]).reset_index(drop=True)
    x_lbls = imp_df["Tháng/Năm"].tolist()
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
            name="Sau ràng buộc mốc tích lũy (± ca)",
            marker_color=bar_colors,
            error_y=dict(type="data", array=imp_df["Sai số (± ca)"].tolist(), visible=True, color="#0F172A"),
            text=[_fmt_vi_int(v) for v in imp_df["Số ca suy ra (Ràng buộc)"]],
            textposition="outside",
            customdata=list(zip(imp_df["Địa giới"], imp_df["Sai số (± %)"], imp_df["Ràng buộc / Ghi chú"])),
            hovertemplate=(
                "<b>%{x}</b> (Địa giới %{customdata[0]})<br>"
                "Suy diễn ràng buộc: %{y:,.0f} ca (±%{customdata[1]:.2f}%)<br>"
                "%{customdata[2]}<extra></extra>"
            ),
        )
    )

    split_idx = next((i for i, d in enumerate(imp_df["Địa giới"]) if str(d) != "Cũ"), None)
    if split_idx is not None and split_idx > 0:
        fig.add_vline(x=split_idx - 0.5, line_color="#DC2626", line_dash="dash", line_width=1.6)
        fig.add_annotation(
            x=split_idx - 0.5, y=1.06, yref="paper", showarrow=False,
            text="← Địa giới cũ | Sáp nhập 1/7/2025 (Địa giới mới) →",
            font=dict(color="#DC2626", size=12),
        )

    y_top = float((imp_df["Số ca suy ra (Ràng buộc)"] + imp_df["Sai số (± ca)"]).max())
    fig.update_layout(
        xaxis_title="Tháng trống trong cửa sổ ML (2024–2026)",
        yaxis_title="Số ca mắc / tháng",
        yaxis=dict(range=[0, y_top * 1.18]),
        barmode="group", height=440, margin=dict(l=20, r=20, t=45, b=20),
        legend=dict(orientation="h", y=1.18),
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
        rows=1, cols=2, column_widths=[0.46, 0.54],
        subplot_titles=("13 trạm TP.HCM cũ (Trước 1/7/2025)", "Top 15 / 28 trạm TP.HCM mới (Từ 1/7/2025)"),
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
    fig.update_layout(height=490, margin=dict(l=20, r=30, t=50, b=20), legend=dict(orientation="h", y=1.14))
    return fig


def build_climate_gis_4pillars_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ xử lý 5 (Pha 4A): Chuỗi Mưa trọng số · Aedes · Ngập GIS IDW vs Tỷ suất inc_pw (2024–11/2026)."""
    hist = (summary or {}).get("historical_series_2024_2026") or []
    if not hist:
        return _empty_fig("Chuỗi 4 Trụ Cột Khí hậu · Aedes · GIS")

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

    for r_i in (1, 2):
        fig.add_vline(x="2025-07-01", line_color="#DC2626", line_dash="dash", line_width=1.5, row=r_i, col=1)
    fig.add_annotation(
        x="2025-07-01", y=1.05, yref="paper", showarrow=False,
        text="Sáp nhập 1/7/2025 (13 → 28 trạm)", font=dict(color="#DC2626", size=12),
    )
    fig.update_yaxes(title_text="Lượng mưa (mm)", row=1, col=1, secondary_y=False)
    fig.update_yaxes(title_text="inc_pw (/100k/tuần)", row=1, col=1, secondary_y=True)
    fig.update_yaxes(title_text="Điểm chỉ số (0–100)", range=[0, 110], row=2, col=1, secondary_y=False)
    fig.update_yaxes(title_text="Số ngày mưa lớn", row=2, col=1, secondary_y=True)
    fig.update_layout(height=560, margin=dict(l=20, r=20, t=50, b=20), legend=dict(orientation="h", y=1.14))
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
                is_imp = bool(r.get("is_imputed", False))
                err_abs = r.get("err_abs")
                inc_pw = float(r.get("inc_pw") or 0.0)
                n_w = int(r.get("n_weeks") or 4)
                y_vals.append(c_val)
                symbols.append("diamond" if is_imp else "circle")
                sizes.append(9 if is_imp else 7)
                kind_txt = (
                    f"Suy diễn ràng buộc (±{_fmt_vi_int(err_abs)} ca)"
                    if is_imp and err_abs is not None and not pd.isna(err_abs)
                    else ("Suy diễn ràng buộc" if is_imp else "Số liệu thật HCDC")
                )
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

    fig.update_layout(
        xaxis_title="Tháng trong năm",
        yaxis_title="Số ca mắc / tháng (HCDC)",
        height=390, margin=dict(l=20, r=20, t=30, b=20),
        legend=dict(orientation="h", y=1.14),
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
        rows=1, cols=2, column_widths=[0.48, 0.52],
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
                colorbar=dict(title="Độ ẩm (%)", x=0.45, len=0.8),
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
    fig.update_layout(height=450, margin=dict(l=20, r=20, t=50, b=20), legend=dict(orientation="h", y=1.15))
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
        rows=1, cols=3, shared_yaxes=True,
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
                    showscale=show_cb, colorbar=dict(title="Aedes<br>(0–100)", x=1.02) if show_cb else None,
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
    fig.update_layout(height=430, margin=dict(l=20, r=30, t=50, b=20), legend=dict(orientation="h", y=1.15))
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
        rows=1, cols=2, column_widths=[0.50, 0.50],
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
            marker=dict(size=10, color=sub_fl["tide_factor"], colorscale="Plasma", showscale=True, colorbar=dict(title="Triều cường", x=0.45, len=0.8)),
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
    fig.update_layout(barmode="group", height=450, margin=dict(l=20, r=20, t=50, b=20), legend=dict(orientation="h", y=1.15))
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
        rows=1, cols=2, column_widths=[0.55, 0.45],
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

    fig.update_layout(height=460, margin=dict(l=20, r=20, t=50, b=20), legend=dict(orientation="h", y=1.15))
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
    best_name = str(((summary or {}).get("best_model") or {}).get("name") or "MLPRegressor")
    palette = {
        "MLPRegressor": "#0D9488",
        "Ridge Regression": "#0284C7",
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
                    line=dict(color=col, width=2.6 if m_name == best_name else 1.5, dash="solid" if m_name == best_name else "dot"),
                )
            )
    fig.update_layout(
        xaxis_title="Tháng kiểm chứng OOF (6 vòng mở rộng)",
        yaxis_title="Số ca mắc / tháng",
        height=440, margin=dict(l=20, r=20, t=35, b=20),
        legend=dict(orientation="h", y=1.18),
    )
    return fig


def build_xai_permutation_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ bổ sung Pha 5B: Permutation Importance trên MLPRegressor & SVR (RBF)."""
    rows = (summary or {}).get("xai_global") or []
    if not rows:
        return _empty_fig("Permutation Importance (MLPRegressor & SVR)")

    perm_df = pd.DataFrame(rows)
    mlp_col = "MLPRegressor Perm.Imp" if "MLPRegressor Perm.Imp" in perm_df.columns else "MLP Perm.Imp"
    if mlp_col not in perm_df.columns or "SVR Perm.Imp" not in perm_df.columns:
        return _empty_fig("Permutation Importance (MLPRegressor & SVR)")

    perm_df = perm_df.sort_values(mlp_col, ascending=True).reset_index(drop=True)
    fig = go.Figure()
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
    x_max = max(float(perm_df[mlp_col].max()), float(perm_df["SVR Perm.Imp"].max()))
    fig.update_layout(
        xaxis_title="Mức tăng sai số MAE trên log(inc_pw) khi xáo trộn biến",
        xaxis=dict(range=[0, x_max * 1.18]),
        barmode="group", height=460, margin=dict(l=20, r=30, t=35, b=20),
        legend=dict(orientation="h", y=1.14),
    )
    return fig


def build_models_3m_comparison_bar_fig(summary: Optional[Dict[str, Any]]) -> go.Figure:
    """Biểu đồ bổ sung Pha 6: Cột đối chiếu dự báo 3 tháng (12/2026–02/2027) của đủ 6 mô hình."""
    comp_map = (summary or {}).get("model_comparison_forecasts") or {}
    if not comp_map:
        return _empty_fig("Đối chiếu dự báo 3 tháng giữa 6 mô hình")

    colors = {
        "MLPRegressor": "#0D9488",
        "Ridge Regression": "#0284C7",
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
                text=[_fmt_vi_int(v) for v in df_f["Ca dự báo"]], textposition="outside",
            )
        )
    fig.update_layout(
        xaxis_title="Tháng dự báo",
        yaxis_title="Số ca dự báo / tháng",
        yaxis=dict(range=[0, max(1.0, max_val) * 1.16]),
        barmode="group", height=430, margin=dict(l=20, r=20, t=35, b=20),
        legend=dict(orientation="h", y=1.18),
    )
    return fig


def get_all_chart_groups() -> List[Dict[str, Any]]:
    """Trả về danh mục có thứ tự gồm 5 nhóm (tổng 21 sơ đồ duy nhất) theo luồng Pha 2 -> Pha 6."""
    return [
        {
            "id": "pha_2_3",
            "badge": "NHÓM 1/5 · PHA 2–3",
            "title": "Kiểm kê, Suy diễn & Chuẩn hóa Dân số",
            "short_label": "Pha 2–3 · Kiểm kê, Suy diễn & Dân số (4)",
            "description": (
                "Kiểm kê 35 tháng HCDC (2024–2026), tốc độ mùa vụ % MoM & Backtest, suy diễn 11 tháng ràng buộc tích lũy "
                "và chuẩn hóa dân số trước/sau sáp nhập 1/7/2025."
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
            "badge": "NHÓM 2/5 · PHA 4A",
            "title": "Khí hậu Đa trạm (13→28) & GIS Ngập lụt IDW",
            "short_label": "Pha 4A · Khí hậu 28 trạm & GIS Ngập (2)",
            "description": (
                "Phân bổ trọng số dân số mạng lưới khí tượng 13→28 trạm và chuỗi 4 trụ cột theo tháng "
                "(Mưa · Muỗi Aedes · Ngập GIS IDW · Tỷ suất dịch)."
            ),
            "charts": [
                {"chart_key": "station_weights", "builder": build_station_weights_fig},
                {"chart_key": "climate_gis_4p", "builder": build_climate_gis_4pillars_fig},
            ],
        },
        {
            "id": "pha_4b_eda",
            "badge": "NHÓM 3/5 · PHA 4B EDA",
            "title": "Khám phá Quan hệ Dịch tễ ↔ Môi trường & Dân số",
            "short_label": "Pha 4B · Quan hệ Dịch tễ ↔ Môi trường & Dân số (5)",
            "description": (
                "5 phân tích tương quan khám phá: SXH vs Nhiệt độ/Nắng nóng, Lượng mưa theo độ trễ Lag 0–2, "
                "Ngập lụt hậu ngập, Dân số/Mật độ 31 quận và Tương tác nội tại giữa các yếu tố."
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
            "badge": "NHÓM 4/5 · PHA 4C–5",
            "title": "Chẩn đoán Đặc trưng, Đối chứng 6 Mô hình & XAI",
            "short_label": "Pha 4C–5 · Chẩn đoán, 6 Mô hình & XAI (6)",
            "description": (
                "Tương quan Spearman & Đa cộng tuyến VIF, Benchmark 6 mô hình, Ablation 4 tầng, "
                "quỹ đạo Expanding CV OOF, TreeSHAP/Beeswarm và Permutation Importance."
            ),
            "charts": [
                {"chart_key": "spearman_vif", "builder": build_spearman_vif_fig},
                {"chart_key": "benchmark_6m", "builder": build_benchmark_6models_fig},
                {"chart_key": "ablation_4", "builder": build_ablation_4stages_fig},
                {"chart_key": "cv_oof_traj", "builder": build_cv_oof_trajectory_fig},
                {"chart_key": "xai_global", "builder": build_xai_global_beeswarm_fig},
                {"chart_key": "xai_perm", "builder": build_xai_permutation_fig},
            ],
        },
        {
            "id": "pha_6",
            "badge": "NHÓM 5/5 · PHA 6",
            "title": "Diễn biến Thực tế YoY & Dự báo 3 Tháng (12/2026–02/2027)",
            "short_label": "Pha 6 · Diễn biến YoY & Dự báo 3 tháng (4)",
            "description": (
                "So sánh 12 tháng 2024–2026, dự báo đệ quy 3 tháng kèm vùng bất định & ngưỡng P75/P90, "
                "đối chiếu cột 6 mô hình và giải thích cục bộ Local SHAP."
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
    """Trải phẳng danh mục 5 nhóm thành danh sách thứ tự 21 sơ đồ từ 1 đến 21."""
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

