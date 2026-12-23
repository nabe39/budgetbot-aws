# Báo Cáo Kiểm Tra Độ Khớp Dự Án & Bản Nháp Mô Tả Giao Diện Mục 4.1

> **Tài liệu được kiểm tra:** `docs/report/BaoCaoDoAnTotNghiep.docx`  
> **Đối chiếu với mã nguồn thực tế:** `src/`, `pfm_rag/`, `frontend-react/`, `mobile-expo/`, `database/migrations/`, `sample_data/`, `tests/`  
> **Lưu ý:** Toàn bộ nội dung kiểm tra và bản nháp mô tả được xuất riêng ra tệp Markdown này để bạn duyệt trước — **không chỉnh sửa trực tiếp vào file `.docx` hay mã nguồn dự án.**

---

## Tóm Tắt Nhanh

| Hạng mục | Số lượng phát hiện | Mức độ / Ghi chú |
| :--- | :---: | :--- |
| 🔴 **Nghiêm trọng** (số liệu thực nghiệm NLP, ngưỡng NFR, tổng test `pytest`) | **3** | Bắt buộc đồng bộ trước khi nộp / bảo vệ |
| 🟠 **Quan trọng** (sai lệch luồng nghiệp vụ, API, cấu hình so với code) | **11** | **Đã sửa xong code 3 mục (#2, #4, #5)**; **8 mục còn lại** đã soạn sẵn câu chữ tiếng Anh đồng bộ ở Mục 1.2.1 |
| 🟡 **Hình ảnh, biểu đồ & trình bày `.docx`** | **10** | Có ảnh bị lật ngược gương (Figure 4.6), lệch ngôn ngữ (Figure 4.16), thiếu bảng trong `LIST OF TABLES` |
| ✅ **Các hạng mục đã khớp tốt** | — | Liệt kê ở Mục 1.4 để yên tâm giữ nguyên |
| 📝 **Bản nháp mô tả luồng giao diện Mục 4.1** | **18 hình** | Đầy đủ `Figure 4.1` → `Figure 4.18` (gồm cả bản **tiếng Anh** dán thẳng vào báo cáo và bản **tiếng Việt** để rà soát) |

---

## PHẦN 1: Các Điểm Chưa Khớp Giữa `BaoCaoDoAnTotNghiep.docx` Và Hệ Thống Thực Tế

### 1.1. 🔴 Mức Độ Nghiêm Trọng (Sai Lệch Số Liệu Thực Nghiệm & Kiểm Thử)

#### 1. Bốn bộ số liệu NLP mâu thuẫn nội bộ báo cáo và lệch với kết quả chạy `eval_nlp.py` thực tế

Khi chạy trực tiếp `python scripts/eval_nlp.py` trên `sample_data/eval_nlp.csv` (174 mẫu) bằng pipeline hiện tại (`src/nlp/predictor.py` + `src/nlp/classifier_model.joblib`), kết quả thực tế là:

- **Accuracy:** **83.33%** (`145 / 174`, **29 mẫu sai**)
- **Macro Precision:** **84.69%** | **Macro Recall:** **83.34%** | **Macro F1:** **83.29%** | **Weighted F1:** **83.09%**
- **Độ trễ trung bình:** **1.29 ms / mẫu** (`225.05 ms` / 174 mẫu)
- **Phân tầng độ tin cậy thực tế:**
  - `high`: **108 mẫu** (62.1%) — Accuracy **89.81%**
  - `medium`: **34 mẫu** (19.5%) — Accuracy **88.24%**
  - `low`: **32 mẫu** (18.4%) — Accuracy **56.25%**

Tuy nhiên, trong `BaoCaoDoAnTotNghiep.docx` hiện đang trộn lẫn **4 bộ số liệu khác nhau**:

| Bộ số liệu | Giá trị ghi trong báo cáo | Vị trí xuất hiện | Nguồn gốc / Mâu thuẫn |
| :---: | :--- | :--- | :--- |
| **Bộ 1** | `89.66% Acc` / `89.47% Macro F1` / `1.03 ms/mẫu` | Executive Summary, Mục 2.5.1, Mục 3.8.2, Mục 4.2.2 (đoạn văn), Mục 5.1 Conclusions | Lấy từ file cũ `docs/report/bao_cao_danh_gia_nlp_thuc_nghiem.md` trước khi mở rộng luật regex P2P/Transfer/Food/Utilities |
| **Bộ 2** | `high`: 101 mẫu (58.0%) – **98.02%**<br>`medium`: 41 mẫu (23.6%) – **90.24%**<br>`low`: 32 mẫu (18.4%) – **56.25%** | **Table 4.2** (Mục 4.2.2) | Tổng số mẫu đúng là `99 + 37 + 18 = 154/174 = 88.51%`, **mâu thuẫn trực tiếp với con số 89.66% ngay đoạn văn phía trên Table 4.2** |
| **Bộ 3** | `high`: **95.37%** \| `low`: **63.64%** | **Mục 4.3** (Efficiency Impact Analysis) | Lấy từ mục 4 của `bao_cao_danh_gia_nlp_thuc_nghiem.md` (108/44/22 mẫu → `103 + 39 + 14 = 156/174 = 89.66%`) |
| **Bộ 4** | `88.51% baseline → 83.33% post-P2P`, `high-tier = 89.81%`, `low-tier = 56.25%` | **Mục 4.2.1**, **Table 4.4 (Cycle 2)**, **Mục 5.2 (Limitations)** | Khớp với code hiện tại nhưng lại trái ngược với Bộ 1, 2, 3 ngay trong cùng Chương 4 |

**Hướng xử lý khuyến nghị (chọn 1 trong 2 phương án):**
- **Phương án A (tốt nhất):** Tinh chỉnh lại các luật regex gây bắt nhầm trong `src/nlp/predictor.py`:
  - Cụm `"tiết kiệm"` trong *"Tien lai tien gui tiet kiem ky han 6 thang"* và *"BIDV tra lai tien gui tiet kiem online thang 04"* đang bị `transfer_intent_heuristic` bắt sang `Transfer` (confidence 0.90) thay vì `Income`.
  - Cụm `"phòng trọ"` / `"tiền phòng"` trong *"Chuyen tien tra tien phong tro thang 02"* và *"CHUYEN KHOAN TIEN PHONG"* đang bị `utilities_intent_heuristic` bắt sang `Utilities` thay vì `Transfer`.
  - Cụm `"thực phẩm"` trong *"WinMart+ Pham Ngoc Thach mua thuc pham"* và *"Shopee mua thuc pham kho an lien"* đang bị `food_intent_heuristic` bắt sang `Food` thay vì `Shopping`.
  - Sau khi sửa, chạy lại `python eval_nlp.py` và dùng **duy nhất 1 bộ số liệu** cho toàn bộ báo cáo (Executive Summary, Chương 2, 3, 4, 5 và Table 4.2).
- **Phương án B (giữ nguyên code):** Đồng bộ toàn bộ báo cáo về bộ số liệu chạy thực tế hiện tại (**83.33% Accuracy / 83.29% Macro F1 / 1.29 ms/mẫu**; `high` 108 – 89.81%, `medium` 34 – 88.24%, `low` 32 – 56.25%) và điều chỉnh lại chỉ tiêu NFR cho nhất quán.

---

#### 2. Vi phạm ngưỡng NFR `Macro F1 >= 85%` trên mã nguồn hiện tại
- **Trong báo cáo (Mục 2.3.2 — Non-Functional Requirements):** đặt mục tiêu `NLP model achieves a minimum Macro F1 score of 85% or higher`.
- **Thực tế hiện tại:** `python eval_nlp.py` đạt **Macro F1 = 83.29%** (thấp hơn ngưỡng 85%). Đồng thời test case `tests/test_eval_nlp.py::test_eval_nlp_execution` đang **FAIL** tại `assert results["confidence_analysis"]["high"]["accuracy"] > 0.90` vì đo được **89.81%** (`0.898148...`).

---

#### 3. Sai tổng số test case `pytest`
- **Trong báo cáo (Mục 4.2.1, Table 4.4 Cycle 3, Mục 4.4.3):** ghi **141 test cases** (`138 passed, 1 failed, 2 skipped`; khi có live LLM: `140 passed, 0 skipped`).
- **Thực tế chạy `python -m pytest -q`:** có **142 test cases** (`139 passed, 1 failed, 2 skipped`).

---

### 1.2. 🟠 Mức Độ Quan Trọng (Sai Lệch Luồng Nghiệp Vụ, API & Cấu Hình So Với Code)

| STT | Hạng mục | Nội dung trong báo cáo | Thực tế / Trạng thái sau dọn dẹp | Xử lý |
| :---: | :--- | :--- | :--- | :--- |
| **1** | **FR-12** (Gợi ý NLP thời gian thực khi nhập form) | Mục 2.3.1 (FR-12), Hình 3.5 & 3.17 mô tả khi người dùng nhập mô tả ở form thêm giao dịch, UI tự gợi ý danh mục ngay (`POST /predict`). | Cả Web `Transactions.jsx` và Mobile `TransactionsScreen.js` mặc định `category = 'Food'` và gửi thẳng `POST /transactions` (NLP thực tế chạy ở `/upload`, `/chat/transaction`, hoặc API `/transactions` khi bỏ trống `category`). | 📝 **Cập nhật báo cáo** (Mục 1.2.1 #1) |
| **2** | **Danh mục `"Housing"` dư trên màn hình Limits** | Báo cáo khẳng định thống nhất 10 danh mục chuẩn: `Food, Transport, Shopping, Utilities, Entertainment, Health, Subscriptions, Income, Transfer, Other`. | Đã xóa `'Housing'` khỏi `CATEGORY_OPTIONS` và xóa khóa `'cat.Housing'` khỏi cả Web (`Limits.jsx`, `LanguageContext.jsx`) lẫn Mobile (`LimitsScreen.js`, `LanguageContext.js`). Màn hình Limits hiện còn đúng **9 danh mục** chi tiêu/chuyển khoản chuẩn. | ✅ **Đã sửa code** |
| **3** | **Endpoint batch upload** (`POST /upload/batch` vs `POST /upload`) | Mục 3.1 và Table 3.4 nêu luồng upload nhiều file gọi `/upload/batch`. | Web (`UploadContext.jsx`) và Mobile (`UploadContext.js`) gửi tuần tự từng tệp qua `POST /upload?auto_commit=false` để hiển thị tiến trình `batchProgress`. `POST /upload/batch` vẫn được cung cấp ở backend (`src/app.py`) cho tích hợp API trực tiếp. | 📝 **Cập nhật báo cáo** (Mục 1.2.1 #3) |
| **4** | **Trang đích sau đăng nhập (Web)** | Activity 3.3 và Sequence 3.15 ghi sau khi đăng nhập sẽ chuyển tới *Main Dashboard (`Overview`)*. | Đã sửa `frontend-react/src/pages/Login.jsx` từ `navigate('/transactions')` sang `navigate('/overview')`, khớp với route `/` của Web, tab mặc định `Overview` trên Mobile và sơ đồ Chương 3. | ✅ **Đã sửa code** |
| **5** | **Tìm kiếm không dấu & quy tắc dấu tiền trên Mobile** | Mục 3.7.2 mô tả chung Web và Mobile đều hỗ trợ tìm kiếm không phân biệt dấu (*accent-insensitive*). | Đã đồng bộ `mobile-expo/src/screens/TransactionsScreen.js` khớp với Web `Transactions.jsx`: thêm `normalizeForSearch()` (tìm không dấu + tìm theo số tiền), thêm `TWO_WAY_CATEGORIES` / `resolveAmountByCategory()` / `getNextTypeForCategory()`, và gửi `engine: 'user_confirmed'` khi đổi danh mục lúc sửa. | ✅ **Đã sửa code** |
| **6** | **Validate `amount > 0` cho hạn mức `/caps`** | Table 3.7 nêu `Amounts <= 0 are rejected`. | Giữ nguyên theo thiết kế hiện tại: **Frontend Web/Mobile** chặn `amount <= 0`; Backend `src/app.py` (`CapRequest`) chưa validate `> 0`; PostgreSQL (`001_init_schema.sql`) ràng buộc `CHECK (amount >= 0)`. | 📝 **Cập nhật báo cáo** (Mục 1.2.1 #6) |
| **7** | **Chiến lược Chunking của ChromaDB** | Mục 2.5.2 & Mục 4.3 khẳng định hệ thống *không đánh chỉ mục từng giao dịch riêng lẻ* mà chỉ lưu 2 loại Aggregated Chunk (`overview` và `category`). | `pfm_rag/schema.py` và `src/rag/service.py` thực tế lưu **4 loại chunk**: `overview`, `category`, `recent_highlight`, và `transaction` (dùng cho tìm kiếm ngữ nghĩa theo món/thương hiệu như `"cà phê / trà sữa"`). | 📝 **Cập nhật báo cáo** (Mục 1.2.1 #7) |
| **8** | **Streaming LLM tại `/chat`** | Mục 3.1 / 3.3.11 nhắc *"streamed LLM generation"*. | Streaming chỉ chạy **nội bộ** giữa `LangChainLLMProvider` và LLM server để tránh timeout. Endpoint `POST /chat` trả về **JSON hoàn chỉnh** sau khi kiểm duyệt qua `FaithfulnessVerifier`. | 📝 **Cập nhật báo cáo** (Mục 1.2.1 #8) |
| **9** | **FR-04 (Xóa nhiều) & UI cho `/nlp/overrides`** | FR-04 ghi *"delete one or more"*. Backend có API `GET/DELETE /nlp/overrides`. | Giữ gọn UI hiện tại: hỗ trợ **xóa từng giao dịch đơn lẻ** (khớp Activity 3.8); API `/nlp/overrides` sẵn ở backend, UI quản lý danh sách quy tắc đưa vào hướng phát triển. | 📝 **Cập nhật báo cáo** (Mục 1.2.1 #9) |
| **10** | **Mặc định `AI_BACKEND=local`** | Báo cáo nhấn mạnh `Logistic Regression` là bộ phân loại mặc định của hệ thống. | Giữ nguyên `AI_BACKEND=local` trong `src/config.py`, `.env` và `.env.example` (`LocalAI`: khớp từ khóa trước rồi fallback sang `LogisticRegression`), có thể đổi sang `AI_BACKEND=nlp_ml` để chạy ML trước. | 📝 **Cập nhật báo cáo** (Mục 1.2.1 #10) |
| **11** | **Lưu trữ tỷ lệ 50/30/20** | Mô tả có thể gây hiểu nhầm tỷ lệ tùy chỉnh 50/30/20 được đồng bộ qua DB giữa Web và Mobile. | Giữ nguyên lưu cục bộ từng thiết bị (`localStorage` trên Web, `AsyncStorage` trên Mobile), không lưu trong PostgreSQL. | 📝 **Cập nhật báo cáo** (Mục 1.2.1 #11) |

#### 1.2.1. Câu Chữ Tiếng Anh Đề Xuất Để Đồng Bộ Báo Cáo (8 Điểm Giữ Nguyên Thiết Kế Code)

1. **#1 — FR-12 (NLP Auto-Categorization Trigger):**
   > Automatic NLP categorization is invoked seamlessly during statement/receipt ingestion (`POST /upload`), natural-language chat logging (`POST /chat/transaction`), and API calls to `POST /transactions` when the category is omitted. In the manual Add Transaction modal on Web and Mobile, users explicitly choose a category (defaulting to `Food`) before submission for full control over ledger entries.
2. **#3 — Multi-File Upload Flow (`POST /upload?auto_commit=false` vs `POST /upload/batch`):**
   > On both Web (`UploadContext.jsx`) and Mobile (`UploadContext.js`), multi-file selections are uploaded sequentially via `POST /upload?auto_commit=false` so the client can display real-time per-file progress (`batchProgress`) and isolate individual file errors before aggregating extracted rows into `ReviewModal`. A consolidated `POST /upload/batch` endpoint is also exposed in `src/app.py` for direct batch API integrations.
3. **#6 — Budget Cap Amount Validation (`POST /caps`):**
   > Positive spending limits (`amount > 0`) are validated on the Web and Mobile client interfaces (`Limits.jsx` / `LimitsScreen.js`) prior to submission, while the PostgreSQL `budget_caps` table enforces `CHECK (amount >= 0)` at the persistence layer.
4. **#7 — Hybrid Chunking Strategy in ChromaDB (4 Chunk Types):**
   > Rather than relying solely on raw row-level indexing, BUDGETBOT implements a **hybrid chunking strategy** stored in ChromaDB (`pfm_rag/schema.py`): monthly `overview` and `category` **Aggregated Chunks** (plus `recent_highlight` summaries) power accurate macro comparisons and trend retrieval, while lightweight `transaction`-level chunks supplement semantic merchant and item lookups (e.g., *"coffee / milk tea"*).
5. **#8 — Internal LLM Streaming vs Verified JSON Response (`POST /chat`):**
   > Token streaming is enabled **internally** between FastAPI (`LangChainLLMProvider`) and the configured LLM server to prevent HTTP/tunnel timeouts on long generations. After completing the response and validating every numerical figure through `FaithfulnessVerifier`, the `POST /chat` endpoint returns a single structured JSON payload to the client.
6. **#9 — FR-04 Single-Record Deletion & `/nlp/overrides` API:**
   > FR-04 currently supports single-transaction deletion with explicit user confirmation (consistent with Figure 3.8). Additionally, the backend exposes `GET /nlp/overrides` and `DELETE /nlp/overrides/{id}` for inspecting and removing learned HITL rules; a dedicated self-service management screen is noted as a future UI enhancement.
7. **#10 — Dual `AI_BACKEND` Modes (`local` Default vs `nlp_ml`):**
   > The runtime supports two configurable classification modes via `AI_BACKEND`: the default `local` mode (`LocalAI`) applies high-precision bilingual keyword and intent rules first and falls back to the trained `pyvi` + TF-IDF + `LogisticRegression` pipeline when no rule matches, whereas `nlp_ml` runs ML-first inference directly via `predict_transaction()`.
8. **#11 — Client-Local Persistence for 50/30/20 Jar Ratios:**
   > Custom 50/30/20 budget allocation ratios (`BudgetJars503020`) are persisted locally on each device (`localStorage` on Web and `AsyncStorage` on Mobile), keeping the PostgreSQL schema focused on core financial records.

---

### 1.3. 🟡 Mức Độ Hình Ảnh, Biểu Đồ & Trình Bày Trong `BaoCaoDoAnTotNghiep.docx`

1. **`Figure 4.6` (trang 69 / PDF trang 83) — Ảnh chụp App thứ 3 bị LẬT NGƯỢC GƯƠNG (Mirror Flip):**
   - Ảnh phía dưới trong `Figure 4.6: Overview Analytics Dashboard App Screen` bị đảo ngược toàn bộ chữ từ trái sang phải (*"3 Lọ Tài Chính Tháng Này"*, *"Chi tiêu theo Danh mục"*). **Bắt buộc thay bằng ảnh đúng chiều.**
2. **`Figure 4.16` (trang 76–77 / PDF trang 90–91) — Lệch ngôn ngữ & bị tách trang:**
   - 4 ảnh trên trang 76 đang để giao diện tiếng Anh (`EN`) trong khi các hình `4.1–4.15` và `4.17–4.18` đều chụp tiếng Việt (`VI`), đồng thời cụm ảnh trải dài qua 2 trang. Nên chụp lại đồng nhất tiếng Việt và căn gọn bố cục.
3. **`Figure 4.3` (trang 66 / PDF trang 80) — Con số trang trí `96.2%` gây hiểu nhầm:**
   - Khung minh họa bên trái trang Đăng ký (`Register.jsx`) hiển thị cứng `96.2% ĐỘ CHÍNH XÁC PHÂN LOẠI`, khác với số liệu thực nghiệm trong Chương 4 (`89.66%` / `83.33%`). Nên ghi chú đây là hình minh họa UI showcase hoặc chỉnh khớp số liệu thực nghiệm trước khi chụp lại.
4. **`Figure 4.11` (trang 72 / PDF trang 86) — Cắt chữ đầu khung chat:**
   - Dòng hướng dẫn trên cùng bị cắt ngang nửa chữ do vị trí thanh cuộn khi chụp màn hình.
5. **`Figure 4.12` & `Figure 4.14` (Ask AI Web & App):**
   - Hiện mới chụp màn hình trống chưa có hội thoại. Nên bổ sung ảnh chụp có câu hỏi thực tế kèm câu trả lời Markdown, **Summary KPI Cards** và **bảng giao dịch bằng chứng** để làm rõ điểm mạnh RAG.
6. **Mục 4.1.1 (trang 65 / PDF trang 79) — Lỗi đánh số danh sách:**
   - 3 dòng liệt kê runtime đều bị lặp số `1.`, `1.`, `1.` thay vì `1.`, `2.`, `3.`.
7. **Đánh số bảng & `LIST OF TABLES` chưa cập nhật:**
   - Chương 3 nhảy số bảng từ `Table 2.2` thẳng sang `Table 3.3` (thiếu `Table 3.1`, `Table 3.2`).
   - `LIST OF TABLES` chỉ dừng ở `Table 3.12`, **thiếu toàn bộ `Table 4.1` → `Table 4.5`** (cần nhấn chuột phải → *Update Field* trong Word).
8. **`Figure 3.27` (ERD, trang 58 / PDF trang 72):**
   - Đang đặt tên thực thể PascalCase số ít (`User`, `Transaction`, `BudgetCap`, `SavingsGoal`, `CategoryOverride` — thiếu tiền tố `User`), thiếu kiểu dữ liệu SQL và ký hiệu `UK`, chưa đồng nhất với bảng đặc tả `Table 3.8–3.12` (`users`, `transactions`, `budget_caps`, `savings_goals`, `user_category_overrides`).
9. **`Figure 3.26` (Class Diagram, trang 57 / PDF trang 71):**
   - Khác biệt nhỏ tên hàm/vị trí module so với code thực tế: `verifyToken()` trong hình vs `decode_token()` / `get_current_user()` trong `src/auth.py`; `createGoal()` thực tế nằm ở `src/adapters/goals.py` thay vì `AdvisorService`.
10. **Lỗi chính tả nhỏ:** Mục 1.1.3 ghi `"retrive"` → sửa thành `"retrieve"`.

---

### 1.4. ✅ Các Hạng Mục Đã Khớp Tốt Với Hệ Thống (Giữ Nguyên)

- **Schema PostgreSQL 15+ (5 bảng):** `users`, `transactions`, `budget_caps`, `savings_goals`, `user_category_overrides` khớp hoàn toàn với `database/migrations/001_init_schema.sql` và `003_sync_constraints_and_cleanup.sql`.
- **Ngăn xếp công nghệ:** React 19 (`^19.2.6`) + Vite + Recharts (`^3.8.1`) trên Web; Expo SDK 58 (`~58.0.26`) + React Native (`0.88.1`) + `react-native-gifted-charts` trên Mobile.
- **Hệ màu thiết kế Synex Editorial:** `#f7f7f5` (nền canvas), `#111214` (chữ chính), `#4d7c0f` – `#65a30d` (moss/lime accents) khớp với `frontend-react/src/index.css` và `mobile-expo/src/theme.js`.
- **Số lượng API backend:** `src/app.py` cung cấp **33 RESTful endpoints** (+ route gốc `/` khi `SERVE_FRONTEND=true`), khớp với mô tả *"over 30 RESTful endpoints"*.
- **Mô hình NLP đóng gói sẵn:** `classifier_model.joblib` đúng là `LogisticRegression(C=5.0)`; `tfidf_vectorizer.joblib` đúng là `TfidfVectorizer(ngram_range=(1, 2), max_features=3000)` với kích thước từ vựng thực tế `2,164` terms.
- **Kết quả đánh giá RAG (chế độ deterministic/mock):**
  - `python eval_rag.py --mock`: **28 kịch bản** (`17 chunks`), đạt **100.00%** Faithfulness / Context Precision / Context Recall.
  - `python -m pfm_rag.evaluation.runner`: **37 kịch bản** (`33 transactions`), đạt **100.00%** Faithfulness / Context Precision / Context Recall.

---

## PHẦN 2: Mô Tả Ngắn Gọn Luồng Giao Diện Cho Chương 4 — Mục 4.1 (`Figure 4.1` → `Figure 4.18`)

Mỗi màn hình gồm **2–3 dòng tiếng Anh** (dán trực tiếp vào `BaoCaoDoAnTotNghiep.docx`) và **2–3 dòng tiếng Việt** (để bạn kiểm tra nội dung nhanh).

### 2.1. Authentication Flow (`Figure 4.1` – `Figure 4.4`)

#### Figure 4.1: Login Web Screen (`Login.jsx`)
- **EN:** Allows returning users to authenticate via username and password (`POST /login`) with instant password visibility toggle and VI/EN language switching. Upon bcrypt verification and HS256 JWT issuance, the Web client stores the session token and redirects the user into the authenticated workspace.
- **VI:** Cho phép người dùng đăng nhập bằng tài khoản và mật khẩu (`POST /login`), hỗ trợ ẩn/hiện mật khẩu và chuyển đổi ngôn ngữ VI/EN. Sau khi backend xác thực mật khẩu bcrypt và cấp JWT HS256, giao diện lưu phiên đăng nhập và chuyển người dùng vào không gian quản lý tài chính.

#### Figure 4.2: Login App Screen (`LoginScreen.js`)
- **EN:** Provides a mobile-optimized sign-in flow matching the Web credentials workflow (`POST /login`), persisting the returned JWT token securely in `AsyncStorage`. Once authenticated, `AppNavigator` switches from the auth stack to the bottom-tab navigation starting at the Overview dashboard.
- **VI:** Cung cấp luồng đăng nhập tối ưu cho thiết bị di động (`POST /login`) và lưu trữ JWT trong `AsyncStorage` để duy trì phiên. Khi xác thực thành công, ứng dụng tự động chuyển từ ngăn xếp xác thực sang thanh điều hướng chính bắt đầu tại màn hình Tổng quan.

#### Figure 4.3: Registration Web Screen (`Register.jsx`)
- **EN:** Enables new users to create an isolated financial account by submitting their full name, unique username, and password (minimum 6 characters) to `POST /register`. The backend validates uniqueness, hashes the password with bcrypt, persists the record in PostgreSQL, and redirects the user to the Login screen upon success.
- **VI:** Cho phép người dùng mới tạo tài khoản tách biệt dữ liệu bằng cách nhập họ tên, tên đăng nhập và mật khẩu (tối thiểu 6 ký tự) gửi qua `POST /register`. Hệ thống kiểm tra trùng lặp, băm mật khẩu bằng bcrypt, lưu vào PostgreSQL rồi chuyển về màn hình Đăng nhập.

#### Figure 4.4: Registration App Screen (`RegisterScreen.js`)
- **EN:** Mirrors the Web onboarding flow on mobile with native input validation and real-time feedback while registering via `POST /register`. After creating the account in PostgreSQL, the screen notifies the user and navigates back to the Login screen to begin a JWT-authenticated session.
- **VI:** Tái hiện luồng đăng ký tài khoản trên di động với kiểm tra hợp lệ trực tiếp và gọi API `POST /register`. Sau khi khởi tạo tài khoản thành công trong PostgreSQL, ứng dụng hiển thị thông báo và điều hướng quay lại màn hình Đăng nhập.

---

### 2.2. Overview Analytics Dashboard (`Figure 4.5` – `Figure 4.6`)

#### Figure 4.5: Overview Analytics Dashboard Web Screen (`Overview.jsx`)
- **EN:** Serves as the central analytics hub, fetching `GET /summary` across All Time, Month, or Year scopes to display four KPI cards (Income, Expense, Net Savings, Savings Rate), customizable 50/30/20 budget jars, Top-3 expense drivers, and interactive Recharts graphs. Users can also drag-and-drop multiple CSV/Excel/PDF statements or receipt photos (`POST /upload?auto_commit=false`) to trigger AI extraction and open the HITL `ReviewModal`.
- **VI:** Là trung tâm thống kê tài chính, gọi `GET /summary` theo kỳ (Toàn thời gian/Tháng/Năm) để hiển thị 4 thẻ KPI, 3 lọ ngân sách 50/30/20, Top 3 khoản chi và biểu đồ Recharts tương tác. Người dùng có thể kéo thả nhiều file sao kê CSV/Excel/PDF hoặc ảnh hóa đơn (`POST /upload?auto_commit=false`) để AI trích xuất và mở hộp thoại kiểm duyệt `ReviewModal`.

#### Figure 4.6: Overview Analytics Dashboard App Screen (`OverviewScreen.js`)
- **EN:** Delivers full dashboard parity on mobile with period filtering, four KPI summaries, interactive 50/30/20 jars, a 2-1-3 podium Top-3 spending chart, and `react-native-gifted-charts` monthly/category visualizations. It additionally integrates native Photo Library, Camera capture, and Document Picker buttons to upload receipts and statements directly into the HITL review workflow.
- **VI:** Cung cấp đầy đủ tính năng tổng quan trên di động gồm lọc kỳ, 4 chỉ số KPI, 3 lọ 50/30/20, biểu đồ bục xếp hạng Top 3 khoản chi và biểu đồ cột/tròn tương tác. Màn hình tích hợp nút chọn Thư viện ảnh, chụp Camera và chọn Tệp tài liệu để tải hóa đơn/sao kê trực tiếp vào luồng duyệt HITL.

---

### 2.3. Transaction Management & Manual Entry (`Figure 4.7` – `Figure 4.10`)

#### Figure 4.7: Transaction Management Web Screen (`Transactions.jsx`)
- **EN:** Displays the user's ledger fetched from `GET /transactions` with multi-criteria filtering (All/Day/Month/Year calendar picker, 10-category filter, accent-insensitive keyword search), column sorting, pagination (10/20/50 rows), and color-coded AI confidence badges. Each row provides Edit (`PUT /transactions/{id}`, automatically recording category changes into `user_category_overrides`) and Delete (`DELETE /transactions/{id}`) actions synced with ChromaDB.
- **VI:** Hiển thị sổ giao dịch từ `GET /transactions` kèm bộ lọc đa tiêu chí (lịch Ngày/Tháng/Năm, 10 danh mục, tìm kiếm không dấu), sắp xếp, phân trang (10/20/50 dòng) và nhãn độ tin cậy AI. Mỗi dòng hỗ trợ Sửa (`PUT /transactions/{id}`, tự động ghi nhận phản hồi học lại vào `user_category_overrides`) và Xóa (`DELETE /transactions/{id}`) đồng bộ với ChromaDB.

#### Figure 4.8: Add Transaction Web Screen (`Transactions.jsx` – Add Modal)
- **EN:** Opens an inline modal allowing users to record a new transaction by specifying date, description, category, cashflow direction (for Income or two-way Transfer/Other entries), and amount. Submitting sends `POST /transactions` to persist the record in PostgreSQL, incrementally re-index the corresponding ChromaDB chunk, and immediately refresh the ledger.
- **VI:** Mở hộp thoại cho phép nhập nhanh giao dịch mới gồm ngày, mô tả, danh mục, chiều dòng tiền (Thu/Chi cho nhóm hai chiều) và số tiền. Khi xác nhận, hệ thống gửi `POST /transactions` để lưu vào PostgreSQL, cập nhật chỉ mục ChromaDB và làm mới bảng giao dịch tức thì.

#### Figure 4.9: Transaction Management App Screen (`TransactionsScreen.js`)
- **EN:** Presents a touch-friendly transaction history list (`GET /transactions`) with summary totals, keyword search, calendar/category filter modals, pagination, and confidence badges. Tapping a record's edit or delete control updates or removes the entry in PostgreSQL while keeping HITL overrides and RAG embeddings synchronized.
- **VI:** Hiển thị danh sách lịch sử giao dịch tối ưu thao tác chạm (`GET /transactions`) kèm thanh tóm tắt thu chi, ô tìm kiếm, bộ lọc lịch/danh mục, phân trang và huy hiệu độ tin cậy. Thao tác sửa hoặc xóa trên từng thẻ giao dịch sẽ cập nhật PostgreSQL đồng thời đồng bộ bộ nhớ HITL và chỉ mục RAG.

#### Figure 4.10: Add Transaction App Screen (`TransactionsScreen.js` – Add Modal)
- **EN:** Provides a native bottom-sheet modal with a custom date picker, category chips, directional toggle, and numeric amount input for rapid on-the-go expense logging. Confirming triggers `POST /transactions`, updating both PostgreSQL and ChromaDB before refreshing the mobile transaction list.
- **VI:** Cung cấp hộp thoại nhập liệu di động với bộ chọn ngày, thẻ chọn danh mục, nút chuyển chiều thu/chi và ô nhập số tiền nhanh khi đang di chuyển. Khi nhấn lưu, ứng dụng gọi `POST /transactions` để ghi nhận vào PostgreSQL, đồng bộ ChromaDB và cập nhật danh sách ngay lập tức.

---

### 2.4. AI Money Assistant — Natural-Language Entry & RAG Q&A (`Figure 4.11` – `Figure 4.14`)

#### Figure 4.11: AI Money Assistant Web – Natural-Language Transaction Entry (`Chat.jsx`, Tab 1)
- **EN:** Enables conversational expense logging by sending free-form Vietnamese or English messages (including multi-item entries, edits, or deletions) to `POST /chat/transaction`. The backend parses amounts/dates, runs NLP + `user_memory` categorization, prompts for direction confirmation when ambiguous, and renders interactive transaction confirmation cards.
- **VI:** Cho phép ghi chép giao dịch bằng câu chat tiếng Việt/Anh tự nhiên (hỗ trợ nhập nhiều khoản cùng lúc, sửa hoặc xóa giao dịch) qua `POST /chat/transaction`. Backend tự tách số tiền/ngày, phân loại NLP + `user_memory`, hỏi xác nhận chiều thu/chi nếu mơ hồ và hiển thị thẻ giao dịch tương tác ngay trong khung chat.

#### Figure 4.12: AI Money Assistant Web – Ask AI (`Chat.jsx`, Tab 2)
- **EN:** Hosts the multi-turn RAG Q&A assistant, preloading four personalized prompt chips from `GET /chat/suggestions` based on live leaks, cap risks, and savings goals. Submitted questions call `POST /chat` to combine deterministic SQL metrics, ChromaDB semantic retrieval, and `FaithfulnessVerifier`, rendering verified Markdown answers, Summary KPI Cards, and clickable transaction evidence.
- **VI:** Là giao diện hỏi đáp tài chính đa lượt dựa trên RAG, tự động tải 4 gợi ý cá nhân hóa từ `GET /chat/suggestions` theo rò rỉ chi tiêu, hạn mức và mục tiêu. Khi gửi câu hỏi qua `POST /chat`, hệ thống kết hợp số liệu SQL, truy xuất ChromaDB và `FaithfulnessVerifier` để trả về phân tích Markdown, thẻ KPI tóm tắt và danh sách giao dịch bằng chứng.

#### Figure 4.13: AI Money Assistant App – Natural-Language Transaction Entry (`ChatScreen.js`, Tab 1)
- **EN:** Brings rapid natural-language transaction logging (`POST /chat/transaction`) to mobile chat, letting users type casual messages like "Ăn sáng 30k, cà phê 25k" to auto-split and classify items. Saved records appear immediately as structured confirmation cards with inline editing or undo options.
- **VI:** Mang trải nghiệm ghi chi tiêu nhanh bằng ngôn ngữ tự nhiên (`POST /chat/transaction`) lên di động, cho phép nhắn nhiều khoản trong một câu để hệ thống tự tách và phân loại. Các giao dịch đã lưu hiển thị ngay dưới dạng thẻ xác nhận có thể chỉnh sửa hoặc hoàn tác nhanh.

#### Figure 4.14: AI Money Assistant App – Ask AI (`ChatScreen.js`, Tab 2)
- **EN:** Provides the mobile conversational RAG interface with dynamic suggestion chips (`GET /chat/suggestions`) and multi-turn investigative querying (`POST /chat`). Responses render formatted Markdown, verified KPI highlights, and expandable transaction evidence cards directly on screen without leaving the chat flow.
- **VI:** Cung cấp giao diện hỏi đáp RAG trên di động với các chip câu hỏi gợi ý động (`GET /chat/suggestions`) và hỏi đáp nối tiếp đa lượt (`POST /chat`). Kết quả hiển thị Markdown định dạng chuẩn, thẻ KPI đã xác thực và danh sách giao dịch bằng chứng ngay trong luồng hội thoại.

---

### 2.5. AI Budget Coach & Savings Goals (`Figure 4.15` – `Figure 4.16`)

#### Figure 4.15: AI Budget Coach Web Screen (`Coach.jsx`)
- **EN:** Consolidates proactive financial coaching across three panels: monthly run-rate forecasts, cap risk warnings, recurring spending leaks, and Z-score anomalies (`GET /coach/forecast`); an interactive Savings Goal Planner (`/coach/goal-plan`, `/coach/goals`) and Purchase Impact Simulator (`/coach/simulate-purchase`); and on-demand AI Deep Insights (`GET /coach`) with one-click Quick-Cap adoption and "Ask AI Deeper" drill-down into RAG Chat.
- **VI:** Tổng hợp cố vấn tài chính chủ động gồm 3 khu vực: dự báo tốc độ chi cuối tháng, cảnh báo vượt hạn mức, rò rỉ chi tiêu lặp lại và bất thường Z-score (`GET /coach/forecast`); công cụ lập kế hoạch Mục tiêu tiết kiệm và Giả lập mua sắm; cùng Phân tích chuyên sâu AI (`GET /coach`) hỗ trợ áp dụng Quick-Cap một chạm và nút "Hỏi AI sâu hơn" chuyển sang RAG Chat.

#### Figure 4.16: AI Budget Coach App Screen (`CoachScreen.js`)
- **EN:** Delivers the complete proactive coaching workflow in a vertically scrollable mobile layout synced with `/coach/forecast`, `/coach/goals`, `/coach/simulate-purchase`, and `/coach`. Users can inspect projected burn rates, test purchase feasibility, save or delete savings goals, apply suggested category caps, and jump straight into contextual RAG follow-ups.
- **VI:** Tái hiện trọn vẹn luồng cố vấn tài chính chủ động theo bố cục cuộn dọc trên di động, đồng bộ với `/coach/forecast`, `/coach/goals`, `/coach/simulate-purchase` và `/coach`. Người dùng có thể xem dự báo tốc độ chi, giả lập tác động mua sắm, lưu mục tiêu tiết kiệm, đặt nhanh hạn mức gợi ý và chuyển thẳng sang hỏi đáp RAG theo ngữ cảnh.

---

### 2.6. Spending Caps & Alerts (`Figure 4.17` – `Figure 4.18`)

#### Figure 4.17: Spending Caps & Alerts Web Screen (`Limits.jsx`)
- **EN:** Monitors monthly or annualized category spending limits by fetching `GET /caps` and `GET /summary?month=...` in parallel to compute four KPI summary pills, live alert banners, and adaptive progress bars (Green <80%, Yellow 80–100%, Red >100%). Users can add, update (`POST /caps`), or remove (`DELETE /caps/{category}`) caps via a modal with quick-amount presets and instant threshold recalculation.
- **VI:** Theo dõi hạn mức chi tiêu theo tháng hoặc năm bằng cách gọi song song `GET /caps` và `GET /summary?month=...` để hiển thị 4 thẻ KPI tổng quan, biểu ngữ cảnh báo và thanh tiến độ 3 mức (Xanh <80%, Vàng 80–100%, Đỏ >100%). Người dùng có thể thêm, sửa (`POST /caps`) hoặc xóa (`DELETE /caps/{category}`) hạn mức qua hộp thoại kèm nút chọn nhanh mức tiền.

#### Figure 4.18: Spending Caps & Alerts App Screen (`LimitsScreen.js`)
- **EN:** Mirrors the budget capping and alert engine on mobile with month/year navigation, real-time warning/exceeded banners, and color-coded category limit cards. Tapping the add or edit control opens a bottom-sheet modal (`POST /caps`, `DELETE /caps/{category}`) that validates positive amounts and refreshes utilization bars immediately.
- **VI:** Đồng bộ hoàn toàn tính năng quản lý hạn mức và cảnh báo trên di động với bộ chuyển tháng/năm, biểu ngữ cảnh báo chạm/vượt ngưỡng và thẻ tiến độ đổi màu theo tỷ lệ chi. Nhấn thêm hoặc sửa sẽ mở hộp thoại cấu hình (`POST /caps`, `DELETE /caps/{category}`), kiểm tra số tiền hợp lệ và cập nhật thanh tiến độ ngay lập tức.

---

## PHẦN 3: Checklist Hành Động Nhanh Trước Khi Nộp / Bảo Vệ

### A. Cần ưu tiên sửa ngay (Critical)
- [ ] **Thống nhất 1 bộ số liệu NLP duy nhất** trên toàn báo cáo (Executive Summary, Mục 2.5.1, Mục 3.8.2, Mục 4.2.1, Mục 4.2.2, **Table 4.2**, Mục 4.3, Table 4.4, Mục 5.1, Mục 5.2).
- [ ] **Xử lý chênh lệch `test_eval_nlp_execution` (`89.81%` vs `> 90%`)** và ngưỡng NFR `Macro F1 >= 85%` (hiện code đo được `83.29%` do 3 nhóm regex chồng lấn trong `src/nlp/predictor.py`).
- [ ] **Cập nhật số test case `pytest`** từ `141` → **`142`** (`139 passed, 1 failed, 2 skipped`).
- [ ] **Thay ảnh thứ 3 của `Figure 4.6`** (đang bị lật ngược gương).

### B. Đồng bộ kỹ thuật & hình thức trong `.docx`
- [ ] Dán các đoạn mô tả **2–3 dòng tiếng Anh** ở **Phần 2** vào từng hình `Figure 4.1` → `Figure 4.18` ở Mục 4.1.
- [ ] Chụp lại **`Figure 4.16`** (sang tiếng Việt `VI` và gom gọn bố cục), **`Figure 4.11`** (tránh cắt chữ đầu khung chat), bổ sung ảnh hội thoại mẫu có Markdown/KPI/bằng chứng cho **`Figure 4.12` & `Figure 4.14`**.
- [ ] Ghi chú hoặc chỉnh sửa `96.2%` ở **`Figure 4.3`**, sửa `1., 1., 1.` thành `1., 2., 3.` ở **Mục 4.1.1**, sửa `"retrive"` → `"retrieve"` ở **Mục 1.1.3**.
- [x] **Đã sửa code — Bỏ `'Housing'` và `'cat.Housing'`** khỏi cả Web (`Limits.jsx`, `LanguageContext.jsx`) lẫn Mobile (`LimitsScreen.js`, `LanguageContext.js`).
- [x] **Đã sửa code — Đồng bộ chuyển hướng sau đăng nhập Web** (`Login.jsx` → `navigate('/overview')`) khớp với Mobile và sơ đồ Chương 3.
- [x] **Đã sửa code — Đồng bộ Mobile `TransactionsScreen.js` khớp Web `Transactions.jsx`** (tìm kiếm không phân biệt dấu + số tiền, quy tắc dấu tiền theo danh mục, `engine: 'user_confirmed'` khi đổi danh mục lúc sửa).
- [ ] **Cập nhật mô tả trong `.docx` theo Mục 1.2.1** cho 8 điểm giữ nguyên thiết kế hiện tại: FR-12 (`Transactions.jsx` chọn tay), luồng `POST /upload?auto_commit=false`, `CHECK (amount >= 0)` trên DB, 4 loại chunk ChromaDB, internal LLM streaming, FR-04 xóa đơn lẻ & API `/nlp/overrides`, mặc định `AI_BACKEND=local`, và `localStorage`/`AsyncStorage` cho 50/30/20.
- [ ] Rà soát **`Figure 3.26` (Class Diagram)**, **`Figure 3.27` (ERD)** và đánh số lại **`Table 3.3–3.12`**, sau đó **Update Field** cho `LIST OF TABLES` để hiện đủ **`Table 4.1` – `Table 4.5`**.
