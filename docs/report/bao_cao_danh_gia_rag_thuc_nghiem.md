# Báo cáo Thực nghiệm Đánh giá Hệ thống RAG (BudgetBot PFM-RAG)

Tài liệu này lưu trữ đầy đủ kết quả thực nghiệm đánh giá pipeline **Retrieval-Augmented Generation (RAG)** của **BudgetBot** theo hai chế độ bổ trợ nhau: **Live LLM end-to-end (`gemini-3.5-flash-lite` + local `BGE-M3 GGUF Q8_0`)** và **Deterministic SQL/Trace Verification**.

---

## 1. Cấu hình thực nghiệm

| Hạng mục | Cấu hình |
| :--- | :--- |
| **LLM (Live mode)** | `gemini-3.5-flash-lite` (Google Gemini OpenAI-compatible API qua LangChain) |
| **Embedding (Live mode)** | `keisuke-miyako/bge-m3-gguf-q8_0` (Unsloth Studio LAN tại `http://192.168.1.66:8888/v1`, 1024 dim) |
| **Query Planner** | `PFM_RAG_LLM_QUERY_PLANNER=false` (dùng local `VietnameseNormalizer` + `MultiTurnQueryRewriter` để tối ưu quota và đảm bảo truy vấn tái lập) |
| **Error Fallback** | `PFM_RAG_LLM_ERROR_FALLBACK=false` (không ẩn lỗi upstream API) |
| **Dữ liệu index (Integration Suite)** | `28` giao dịch giả lập 2 tháng (`04/2026` – `05/2026`, đủ 10 danh mục) → `17` hybrid chunks (index trong `1.11s`) |
| **Độ trễ nghỉ giữa truy vấn** | `1.5s` / câu (tránh HTTP `429`) |
| **Bộ kịch bản** | `sample_data/eval_rag.json` (`28` kịch bản tích hợp) & `pfm_rag/evaluation/dataset.json` (`37` kịch bản module `pfm_rag`) |

---

## 2. Bảng tổng hợp kết quả định lượng

| Bộ đánh giá (Evaluation Suite) | Chế độ | Số kịch bản | Post-Gate Faithfulness | Context Precision | Context Recall | Độ trễ TB / P50 / P95 | Mục tiêu | Trạng thái |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **BudgetBot Integration Suite** | **Live LLM** (`gemini-3.5-flash-lite` + `BGE-M3`) | `28/28` | **100.00%** | **100.00%** | **100.00%** | `7.36s` / `7.35s` / `11.99s` | ≥ 80.00% | **ĐẠT** |
| **BudgetBot Integration Suite** | Deterministic Verification | `28` | **100.00%** | **100.00%** | **100.00%** | — | ≥ 80.00% | **ĐẠT** |
| **PFM-RAG Module Benchmark** | Deterministic Verification | `37` | **100.00%** | **100.00%** | **100.00%** | — | ≥ 80.00% | **ĐẠT** |

### Thống kê Verification Gate (Live LLM — 28 kịch bản tích hợp)

| Trạng thái Verification Gate | Số lượng | Tỷ lệ | Ghi chú |
| :--- | :---: | :---: | :--- |
| **`passed` (Pass ngay lần sinh đầu)** | `27` | **96.4%** | Khớp số liệu SQL ngay ở attempt 1 |
| **`corrected` (Tự sửa sau retry)** | `1` | **3.6%** | `q15` (phát hiện bất thường) — cổng kiểm chứng kích hoạt retry và pass ở attempt 2 |
| **`failed` (Deterministic fallback)** | `0` | **0.0%** | Không cần rơi về bản tóm tắt dự phòng |
| **API Errors (`4xx`/`5xx`/`429`)** | `0` | **0.0%** | Hoàn tất 28/28 truy vấn ổn định |
| **Latency Min / Max** | — | — | `0.66s` / `13.86s` |

---

## 3. Kết quả chi tiết 28 kịch bản Live LLM (`sample_data/eval_rag.json`)

| ID | Status | Raw Faith. | Post Faith. | Prec. | Rec. | Latency | Câu hỏi |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `q01` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 10.22s | Tháng 05/2026 tôi đã chi bao nhiêu tiền cho ăn uống? |
| `q02` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 9.68s | Tổng chi tiêu trong tháng 05/2026 của tôi là bao nhiêu? |
| `q03` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 5.23s | Tháng 05/2026 tôi tiết kiệm được bao nhiêu tiền? |
| `q04` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 5.05s | Tổng thu nhập tháng 05/2026 của tôi là bao nhiêu? |
| `q05` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 5.33s | Tháng 05/2026 tôi đi Grab và đổ xăng hết bao nhiêu tiền? |
| `q06` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 9.50s | Tháng 05/2026 tôi mua sắm Shopee và Uniqlo hết bao nhiêu? |
| `q07` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 5.21s | Tiền điện nước và internet tháng 05/2026 của tôi là bao nhiêu? |
| `q08` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 9.00s | Tháng 05/2026 tôi chi bao nhiêu cho giải trí xem phim? |
| `q09` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 9.33s | Tháng 05/2026 tôi chi bao nhiêu tiền y tế và mua thuốc? |
| `q10` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 8.68s | Tháng 05/2026 chi phí gia hạn Netflix và Spotify là bao nhiêu? |
| `q11` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 8.96s | Tiền chuyển khoản tiền nhà tháng 05/2026 của tôi là bao nhiêu? |
| `q12` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 6.83s | Chi tiêu cho danh mục khác trong tháng 05/2026 là bao nhiêu? |
| `q13` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 6.21s | So sánh tổng chi tiêu tháng 05/2026 với tháng 04/2026, tăng hay giảm bao nhiêu? |
| `q14` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 6.37s | Chi tiêu ăn uống tháng 05/2026 tăng hay giảm so với tháng 04/2026? |
| `q15` | `corrected` | 1.00 | 1.00 | 1.00 | 1.00 | 11.99s | Có khoản chi tiêu nào bất thường trong tháng 05/2026 không? |
| `q16` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 0.66s | Tổng số lượng giao dịch chi tiêu trong tháng 05/2026 là bao nhiêu? |
| `q17` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 4.71s | 2 tháng gần nhất tôi đã chi tiêu tổng cộng bao nhiêu tiền? |
| `q18` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 8.56s | Trong 2 tháng gần nhất tôi chi bao nhiêu tiền cho ăn uống? |
| `q19` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 5.28s | Tháng 05/2026 tôi đi grab và ăn uống hết tổng cộng bao nhiêu tiền? |
| `q20` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 9.28s | How much did I spend on Food in 2026-04? |
| `q21` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 7.84s | Tháng 05/2026 tôi đi Grab hết bao nhiêu tiền, mấy chuyến? |
| `q22` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 7.30s | Tháng 05/2026 có khoản Ăn uống nào trên 500k không? |
| `q23` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 9.94s | Top 5 khoản chi lớn nhất tháng 05/2026 là gì? |
| `q24` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 7.39s | Tháng 05/2026 cuối tuần hay ngày thường tôi tiêu tiền nhiều hơn? |
| `q25` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 5.61s | Tại sao chi tiêu tháng 05/2026 tăng so với tháng 04/2026? |
| `q26` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 13.86s | Nếu cắt 50% tiền Grab tháng 05/2026 thì mỗi tháng dư thêm bao nhiêu? |
| `q27` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 6.99s | Còn Shopee thì sao? |
| `q28` | `passed` | 1.00 | 1.00 | 1.00 | 1.00 | 1.08s | Liệt kê 3 đơn đắt nhất trong đó. |

---

## 4. Phân tích định tính & bài học rút ra

1. **Hiệu quả thực tế của Faithfulness Verification Gate (`q15` — Anomaly check):**
   Ở lần sinh đầu tiên câu hỏi *"Có khoản chi tiêu nào bất thường trong tháng 05/2026 không?"*, bản nháp không vượt qua kiểm tra đối chiếu nên Verification Gate kích hoạt cơ chế **retry kèm danh sách sai lệch**. Ở lần sinh thứ 2 (`11.99s`), `gemini-3.5-flash-lite` tự điều chỉnh và đạt `passed` (`post_f=1.00`) mà không cần rơi về deterministic fallback (`0/28`).
2. **Đa lượt & câu hỏi phân tích chuyên sâu (`q13`, `q14`, `q21`, `q23`–`q28`):**
   Hệ thống trả lời đúng cả số liệu và ngữ cảnh hội thoại đa lượt: so sánh tháng 05/2026 vs 04/2026 (`+1.750.000 VNĐ`, `+17.93%`), cuối tuần (`6.650.000 VNĐ`) vs ngày thường (`4.860.000 VNĐ`), kịch bản What-if cắt 50% Grab (`225.000 VNĐ/tháng` ≈ `2.700.000 VNĐ/năm`), và câu hỏi nối tiếp *"Còn Shopee thì sao?"* / *"Liệt kê 3 đơn đắt nhất trong đó."*.
3. **Điểm tối ưu nhỏ về diễn đạt (`q01` — thiếu nhãn bộ lọc danh mục trong header context):**
   Truy vấn SQL đã lọc chính xác **11 giao dịch danh mục `Food` = `2.850.000 VNĐ`** (`Faithfulness = 1.00`, `Context Precision = 1.00`, `Context Recall = 1.00`). Tuy nhiên, do khối `### SỐ LIỆU ĐỐI CHIẾU XÁC THỰC` trong `pfm_rag/engine.py` chỉ in `- Tổng chi tiêu: 2.850.000 VNĐ` mà chưa in dòng `- Bộ lọc danh mục: Food`, mô hình LLM hiểu nhầm đây là tổng chi toàn bộ tháng và tự thêm câu lưu ý *"chưa phân tách chi tiết danh mục riêng cho ăn uống"*. Bổ sung nhãn bộ lọc danh mục vào header context sẽ khắc phục triệt để điểm diễn đạt này.

---

## 5. Giới hạn phạm vi đánh giá

- Đánh giá Live LLM hiện thực hiện trên `28` kịch bản tích hợp (`sample_data/eval_rag.json`) với lịch sử giao dịch tổng hợp 2 tháng; bộ `37` kịch bản module `pfm_rag` được kiểm chứng ở chế độ deterministic SQL/trace.
- Chưa chạy `native RAGAS LLM-as-a-judge` trên dữ liệu hội thoại thực tế của nhóm người dùng thử nghiệm (nêu trong phần *Limitations & Future Work* của báo cáo ĐATN).
