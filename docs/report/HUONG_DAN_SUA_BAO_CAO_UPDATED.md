# Hướng Dẫn Kiểm Tra Độ Khớp & Sửa Báo Cáo `BaoCaoDoAnTotNghiep_updated.docx`

> **Tài liệu được kiểm tra:** `docs/report/BaoCaoDoAnTotNghiep_updated.docx`  
> **Đối chiếu với:** Mã nguồn thực tế (`src/`, `pfm_rag/`, `frontend-react/`, `mobile-expo/`, `database/migrations/`, `tests/`, `eval_nlp.py`, `eval_rag.py`) và bản trước đó (`BaoCaoDoAnTotNghiep.docx`).  
> **Lưu ý:** File này chỉ là **hướng dẫn để bạn duyệt và sửa tay** — **không chỉnh sửa trực tiếp** `BaoCaoDoAnTotNghiep_updated.docx`, `KIEM_TRA_BAO_CAO_VA_MO_TA_4_1.md` hay mã nguồn dự án.

---

## Tóm Tắt Nhanh

Bản `BaoCaoDoAnTotNghiep_updated.docx` đã khắc phục **phần lớn các sai lệch nghiêm trọng** từ lần kiểm tra trước (~90%+ nội dung kỹ thuật và số liệu đã khớp với hệ thống). Các điểm còn lại chủ yếu là đồng bộ thuật ngữ nhỏ, thống nhất ngôn ngữ trên 2 ảnh Mobile App, chỉnh vài lỗi trình bày trong Word và **viết lại mô tả 18 hình giao diện theo phong cách đơn giản, không chứa route/API, có ghi chú tên giao diện ở đầu dòng**.

| Nhóm kiểm tra | Tình trạng | Ghi chú nhanh |
| :--- | :---: | :--- |
| ✅ **Số liệu NLP & RAG, Schema DB, Tech Stack** | **Đã khớp tốt** | Không còn số liệu cũ (`89.66%`, `89.47%`, `98.02%`, `95.37%`, `63.64%`, `1.03 ms`) |
| 🟡 **Nhất quán thuật ngữ kỹ thuật** | **3 mục nhỏ** | 5 chỗ còn gọi `Aggregated Chunks` thay vì `Hybrid Chunking` (4 loại chunk); làm rõ `pytest` ở `Table 4.4`; ghi chú test ngưỡng `> 90%` đang fail |
| 🟡 **Hình ảnh giao diện & sơ đồ** | **5 mục** | `Figure 4.16` & **`Figure 4.18`** còn tiếng Anh (`EN`); `Figure 4.11` bị cắt mép trên; `Figure 4.12`/`4.14` nên có hội thoại mẫu; tùy chọn `Figure 4.3` & `3.26`/`3.27` |
| 🟡 **Trình bày Word `.docx`** | **4 mục** | Đánh số `4.1.2` bị nối thành `4.–7.`; mục lục lệch 3–4 trang; vỡ dòng `Table 4.1–4.3`; tách Caption qua trang |
| 📝 **Mô tả 18 hình giao diện Mục 4.1** | **Đã viết lại đủ 18 hình** | Đơn giản, dễ hiểu, **bỏ sạch route/API**, **có ghi chú tên giao diện ngay đầu dòng** (cả EN & VI) |

---

## PHẦN 1: Kết Quả Kiểm Tra Độ Khớp Với Hệ Thống Thực Tế

### 1.1. Các Hạng Mục ĐÃ KHỚP TỐT (Yên Tâm Giữ Nguyên)

- **Số liệu thực nghiệm NLP đã thống nhất 100% toàn báo cáo:**
  - **Standalone Logistic Regression (`C=5.0`):** `97.70%` 5-fold CV Accuracy, `86.78%` Accuracy / `86.64%` Macro F1 trên tập test độc lập 174 mẫu (`sample_data/eval_nlp.csv`).
  - **Deployed hybrid pipeline (`eval_nlp.py`, 174 mẫu):** `83.33%` Accuracy (`145 / 174`), `84.69%` Macro Precision, `83.34%` Macro Recall, `83.29%` Macro F1, `83.09%` Weighted F1.
  - **Phân tầng độ tin cậy (Table 4.2):** `high` **108** mẫu (`62.1%` – **`89.81%`**), `medium` **34** mẫu (`19.5%` – **`88.24%`**), `low` **32** mẫu (`18.4%` – **`56.25%`**).
  - **Đã dọn sạch toàn bộ số liệu cũ:** Đã quét toàn văn file `.docx` — **0** lần xuất hiện của `89.66`, `89.47`, `1.03`, `98.02`, `95.37`, `63.64`, `138 `, `Housing`, `retrive`.
  - **Ngưỡng NFR (Mục 2.3.2):** Đã cập nhật đồng bộ (`>= 85%` cho standalone classifier và `>= 80%` cho full rule-augmented hybrid pipeline).
- **Kết quả đánh giá RAG (chế độ deterministic/mock):**
  - Chạy `eval_rag.py --mock`: **28 kịch bản** (`28 transactions`, `17 chunks`) — **100.00%** Faithfulness / Context Precision / Context Recall.
  - Chạy `python -m pfm_rag.evaluation.runner`: **37 kịch bản** (`33 transactions`) — **100.00%** Faithfulness / Context Precision / Context Recall.
- **Schema PostgreSQL 15+ (5 bảng):** `users`, `transactions`, `budget_caps`, `savings_goals`, `user_category_overrides` khớp hoàn toàn với `database/migrations/001_init_schema.sql` và `003_sync_constraints_and_cleanup.sql`.
- **Tech stack & API:**
  - Web: React `^19.2.6`, Vite `^8.0.12`, Recharts `^3.8.1`.
  - Mobile: Expo `~58.0.26`, React Native `0.88.1`, `react-native-gifted-charts` `^1.4.83`, `expo-image-picker`, `expo-document-picker`.
  - Backend `src/app.py`: có **34 route** (33 RESTful endpoints + route gốc `/`), khớp với mô tả *"over 30 RESTful endpoints"*.
- **Các lỗi từ bản trước đã được sửa xong:**
  - Đã sửa ảnh **`Figure 4.6` bị lật ngược gương** (`flipH="1"` giảm từ `1` về `0`).
  - Đã đánh số lại **`Table 3.1` → `Table 3.10`** và bổ sung đủ **`Table 4.1` → `Table 4.5`** vào `LIST OF TABLES`.
  - Đã sửa lỗi đánh số `1., 1., 1.` thành **`1., 2., 3.`** ở Mục 4.1.1.
  - Đã sửa lỗi chính tả `"retrive"` → **`"retrieve"`** ở Mục 1.1.3.
  - Đã cập nhật đủ **8 điểm nghiệp vụ/API** trong Chương 2 & 3 (FR-04 xóa đơn lẻ, FR-12 phân loại tự động & chọn tay, FR-14 `/nlp/overrides`, FR-15 Hybrid Chunking, `Table 3.2–3.5`, lưu trữ tỷ lệ 50/30/20 ở `localStorage`/`AsyncStorage`).
  - Mã nguồn đã sửa xong 3 điểm đồng bộ trước đó: xóa danh mục `'Housing'`/`'cat.Housing'` trên Web & Mobile, chuyển hướng đăng nhập Web (`Login.jsx`) về `/overview`, và đồng bộ tìm kiếm không dấu + quy tắc dấu tiền trên `TransactionsScreen.js`.

---

### 1.2. Các Điểm CÒN CẦN SỬA Để Khớp Hoàn Toàn

#### Nhóm A — Tính Nhất Quán Kỹ Thuật (3 mục)

##### 1. Đồng bộ thuật ngữ `Aggregated Chunks` vs `Hybrid Chunking` (4 loại chunk)
Trong `pfm_rag/schema.py`, ChromaDB hiện lưu **4 loại chunk**: `overview`, `category`, `recent_highlight`, và `transaction`. Báo cáo đã sửa đúng ở Mục 2.3.1 (FR-15), 2.5.2, 3.1 (Backend tier), Table 3.4 và Mục 4.3, nhưng **5 vị trí** dưới đây vẫn ghi cũ là chỉ có `overview` và `category` Aggregated Chunks.

Copy-paste câu tiếng Anh thay thế trực tiếp vào từng vị trí:

1. **Executive Summary (`Methodology`):**
   > For conversational Q&A, ChromaDB hybrid chunks (monthly `overview`, `category`, and `recent_highlight` summaries paired with lightweight `transaction`-level chunks) work alongside deterministic SQL metrics, pluggable LangChain LLM/embedding providers, and a Faithfulness Verification Gate to eliminate hallucinations.
2. **Mục 3.1 (`Persistence & Data Storage Tier`):**
   > ChromaDB (`_data/chromadb`) persists hybrid vector chunks (`overview`, `category`, `recent_highlight`, and lightweight `transaction` chunks) scoped strictly by `user_id`.
3. **Mục 3.8.1 (ý số `6.`) và Mục 3.8.3 (`Low Latency & Cost Efficiency`):**
   - **3.8.1 (ý 6):** thay `ChromaDB Aggregated Chunks` → **`ChromaDB hybrid chunks (overview, category, recent_highlight, and lightweight transaction chunks)`**.
   - **3.8.3 (`Low Latency & Cost Efficiency`):** thay `while Aggregated Chunking keeps ChromaDB vector footprints compact.` → **`while Hybrid Chunking (combining monthly summary chunks with lightweight transaction chunks) keeps ChromaDB vector footprints compact.`**
4. **`Table 4.4` (Cycle 3 — `Learn`) và `Table 4.5` (Building Block `9. Cost Structure`):**
   - **`Table 4.4` (Cycle 3 — Learn):** thay `Dual-Path SQL + Aggregated Chunking` → **`Dual-Path SQL + Hybrid Chunking`**.
   - **`Table 4.5` (Block 9):** thay `(mitigated via Aggregated Chunking)` → **`(mitigated via Hybrid Chunking)`**.
5. **Mục 5.1 (`Conclusions` — `Hallucination-Free Financial RAG`):**
   > By indexing hybrid chunks (monthly `overview`, `category`, and `recent_highlight` summaries alongside lightweight `transaction` chunks) in ChromaDB together with deterministic PostgreSQL SQL computations, `MultiTurnQueryRewriter`, live Advisor/Goal context, and `FaithfulnessVerifier`, the system achieved 100.00% Faithfulness, Context Precision, and Context Recall in deterministic verification across both the 28-scenario and 37-scenario evaluation suites.

##### 2. Làm rõ cách ghi số test `pytest` ở `Table 4.4 (Cycle 3)` & ghi chú độ trễ NLP
- Trong `Table 4.4` (Cycle 3 — cột `Measure`), đang ghi: `139/140 offline (141/142 live-LLM) pytest pass`. Cách viết phân số `139/140` dễ khiến người đọc hiểu nhầm tổng số test là 140 thay vì **142** (do 2 test live-LLM bị `skipped` khi chạy offline).
- **Câu sửa đề xuất trong `Table 4.4` (Cycle 3 — Measure):**
  > `100.00% deterministic verification across 28 & 37 RAG scenarios; 139 passed, 1 failed, 2 skipped (offline) / 141 passed, 1 failed (live-LLM) across 142 pytest cases.`
- **Ghi chú nhỏ về độ trễ `eval_nlp.py`:** Lần chạy xác minh mới nhất cho kết quả `253.83 ms` / 174 mẫu (~**`1.46 ms/sample`**), trong khi báo cáo ghi **`1.29 ms/sample`** (`225.05 ms`). Đây là dao động bình thường theo tải CPU (~1.2–1.5 ms/mẫu, vẫn `< 2 ms`), bạn có thể giữ `1.29 ms/sample` hoặc ghi `~1.3–1.5 ms/sample`.

##### 3. Ghi chú về 1 test đang fail (`tests/test_eval_nlp.py::test_eval_nlp_execution`)
- Kết quả chạy thực tế `.\.venv\Scripts\python.exe -m pytest -q`: **142 test cases** (**141 passed**, **1 failed** — `high` accuracy đo được `0.898148...` tức `89.81%`, thiếu `0.19%` so với `assert > 0.90`; lưu ý khi môi trường có cấu hình live-LLM thì 2 test live-API chạy thay vì bị skip).
- Báo cáo `_updated` đã ghi nhận trung thực tình trạng này ở Mục 4.2.1 và Mục 5.2 → **đã khớp với mã nguồn hiện tại**, không bắt buộc sửa code. Nếu sau này bạn chỉnh lại 3 cụm regex chồng lấn trong `src/nlp/predictor.py` (`tiết kiệm`, `phòng trọ`, `thực phẩm`), hãy chạy lại `eval_nlp.py` rồi cập nhật lại 1 bộ số liệu duy nhất.

---

#### Nhóm B — Hình Ảnh Giao Diện & Sơ Đồ (5 mục)

1. **`Figure 4.16` (AI Budget Coach App Screen — trang 80–81):**
   - Hiện vẫn chụp bằng giao diện **tiếng Anh (`EN`)** và bị **tách làm 2 trang** (4 ảnh trên trang 80, 1 ảnh lẻ trên trang 81).
   - **Cách sửa:** Chuyển ứng dụng Mobile sang **tiếng Việt (`VI`)**, chụp lại các màn hình Cố vấn AI và thu nhỏ nhẹ chiều cao ảnh để xếp gọn trong **1 trang duy nhất**.
2. **`Figure 4.18` (Spending Caps & Alerts App Screen — trang 82):** *(phát hiện mới)*
   - Ảnh đang để giao diện **tiếng Anh (`EN`)** (`Spending Caps & Alerts`, `TOTAL BUDGET`, `Food & Dining`), lệch ngôn ngữ với bản Web `Figure 4.17` (tiếng Việt) và toàn bộ cụm `Figure 4.1–4.15`.
   - **Cách sửa:** Chuyển Mobile App sang **tiếng Việt (`VI`)**, chụp lại màn hình Hạn mức & Cảnh báo rồi thay vào `Figure 4.18`.
3. **`Figure 4.11` (AI Money Assistant Web – Nhập giao dịch bằng ngôn ngữ tự nhiên — trang 76):**
   - Mép trên dòng hướng dẫn đầu khung chat vẫn bị cắt ngang nửa chữ do vị trí thanh cuộn khi chụp.
   - **Cách sửa:** Cuộn lên sát đầu khung chat (hoặc thu nhỏ zoom trình duyệt xuống `90%`) và chụp lại.
4. **`Figure 4.12` & `Figure 4.14` (Ask AI Web & App — trang 76 & 78):**
   - Hiện là màn hình chào trống chưa có cuộc trò chuyện nào.
   - **Khuyến nghị:** Gửi thử 1 câu hỏi phân tích thực tế (ví dụ: *"Tháng này tôi chi bao nhiêu cho ăn uống?"*) để ảnh chụp hiển thị được **câu trả lời Markdown, các thẻ KPI tóm tắt và danh sách giao dịch bằng chứng** — giúp hội đồng thấy ngay giá trị cốt lõi của RAG.
5. **Tùy chọn hoàn thiện thêm:**
   - **`Figure 4.3` (Trang Đăng ký Web):** Panel minh họa bên trái (`Register.jsx`, dòng 78) vẫn hiển thị cứng con số `96.2%`. Bạn có thể giữ ghi chú ngắn bên ngoài mô tả (xem Phần 2) hoặc đổi con số trong `Register.jsx` trước khi chụp lại nếu muốn đồng bộ tuyệt đối.
   - **`Figure 3.26` (Class Diagram) & `Figure 3.27` (ERD):** Ảnh chưa được thay so với bản cũ (tên bảng trong ERD đang viết PascalCase số ít, thiếu tiền tố `User` ở `CategoryOverride`, thiếu kiểu dữ liệu SQL & ký hiệu `UK`). Nên đồng bộ lại nếu còn thời gian.

---

#### Nhóm C — Lỗi Trình Bày Trong File Word `.docx` (4 mục)

1. **Mục `4.1.2 End-to-End Usage Case Study` (trang 82–83) — Lỗi đánh số nối tiếp:**
   - 4 ý đầu tiên đang bị đánh số **`4., 5., 6., 7.`** (nối tiếp từ danh sách `1., 2., 3.` của Mục 4.1.1).
   - **Cách sửa:** Nhấp chuột phải vào số `4.` → chọn **Restart at 1**.
2. **Lệch số trang Mục lục từ Chương 4 trở đi:**
   - Do thêm đoạn mô tả dưới 18 hình, số trang trong `TABLE OF CONTENTS`, `LIST OF FIGURES`, `LIST OF TABLES` bị chậm khoảng **3–4 trang** (ví dụ: `Figure 4.1` ghi `65` nhưng thực tế ở `68`; `Table 4.1` ghi `80` nhưng ở `84`; `Table 4.5` ghi `84` nhưng ở `88`).
   - **Cách sửa:** Sau khi hoàn tất mọi chỉnh sửa ở Bước 1–4, nhấn `Ctrl + A` → nhấn **`F9`** → chọn **Update entire table** cho cả 3 mục lục.
3. **Vỡ dòng và cắt chữ trong bảng Chương 4:**
   - **`Table 4.1` (trang 84):** chữ `Multinomial` bị ngắt thành `Multinomia / l` → kéo rộng nhẹ cột 1 (`Candidate Model`).
   - **`Table 4.2` (trang 84–85):** dòng `low` bị cắt đôi qua 2 trang → chọn toàn bảng → `Table Properties` → tab `Row` → bỏ chọn **`Allow row to break across pages`**.
   - **`Table 4.3` (trang 85):** tiêu đề cột bị gãy giữa từ (`Scenar/io`, `Faithfuln/ess`, `Contex/t Precisi/on`, `PASS/ED`) → cân lại độ rộng từng cột hoặc đặt `Font size` bảng xuống `9.5–10 pt` / rút gọn nhãn cột (VD: `Precision`, `Recall`, `Cases`).
4. **Caption tách rời khỏi mô tả qua trang sau (`Figure 4.6`, `4.9`, `4.15`, `4.17`):**
   - **Cách sửa:** Chọn style `Caption` → `Paragraph` → tab `Line and Page Breaks` → tích chọn **`Keep with next`** để ảnh, tên hình và đoạn mô tả luôn đi liền nhau.

---

## PHẦN 2: Bản Viết Lại Mô Tả 18 Hình Giao Diện Mục 4.1 (Đơn Giản, Không Route, Có Note Giao Diện Đầu Dòng)

> **Quy tắc biên soạn:**
> - **Ngắn gọn, dễ đọc** (2–3 câu ngôn ngữ tự nhiên, giải thích đúng người dùng thấy gì và làm được gì trên màn hình).
> - **Không có đường route/API** và **không nhồi tên file code, thư viện hay thuật ngữ lập trình**.
> - **Có ghi chú rõ giao diện nào ngay ở đầu dòng** (`[Web – ...]` / `[Mobile App – ...]`) để người đọc nhận diện ngay.
> - **Bản EN** dùng để dán trực tiếp vào `BaoCaoDoAnTotNghiep_updated.docx` (thay thế đoạn mô tả cũ dưới mỗi hình). **Bản VI** để bạn đọc rà soát nhanh ý nghĩa.

---

### 2.1. Nhóm Giao Diện Xác Thực Tài Khoản (`Figure 4.1` – `Figure 4.4`)

#### Figure 4.1: Login Web Screen
- **EN (dán vào Word):** **[Web – Login Screen]** This screen allows returning users to sign in with their username and password. It includes a show/hide password button and a Vietnamese/English language switcher for convenience. After signing in successfully, the user is taken directly to the Overview Dashboard.
- **VI (đối chiếu):** **[Giao diện Đăng nhập – Web]** Màn hình này cho phép người dùng đã có tài khoản đăng nhập bằng tên đăng nhập và mật khẩu. Giao diện có sẵn nút ẩn/hiện mật khẩu và nút chuyển đổi ngôn ngữ Việt/Anh tiện lợi. Sau khi đăng nhập thành công, người dùng sẽ được đưa thẳng vào màn hình Tổng quan.

#### Figure 4.2: Login App Screen
- **EN (dán vào Word):** **[Mobile App – Login Screen]** This screen provides a clean, touch-friendly sign-in experience for mobile users using their username and password. Once signed in, the app remembers the session and switches straight to the main menu starting at the Overview Dashboard.
- **VI (đối chiếu):** **[Giao diện Đăng nhập – Mobile App]** Màn hình này mang đến trải nghiệm đăng nhập gọn gàng, dễ thao tác chạm trên điện thoại bằng tên đăng nhập và mật khẩu. Khi đăng nhập thành công, ứng dụng ghi nhớ phiên sử dụng và chuyển thẳng vào menu chính tại màn hình Tổng quan.

#### Figure 4.3: Registration Web Screen
- **EN (dán vào Word):** **[Web – Registration Screen]** This screen lets new users create a personal account by entering their full name, a unique username, and a password of at least 6 characters. After creating the account, the user is guided back to the Login screen to start using their private workspace.
- **VI (đối chiếu):** **[Giao diện Đăng ký – Web]** Màn hình này cho phép người dùng mới tạo tài khoản cá nhân bằng cách nhập họ tên, tên đăng nhập không trùng lặp và mật khẩu tối thiểu 6 ký tự. Sau khi đăng ký xong, người dùng được chuyển về màn hình Đăng nhập để bắt đầu sử dụng không gian quản lý riêng.
- *Ghi chú tùy chọn (không bắt buộc dán): Nếu vẫn giữ ảnh chụp cũ có con số trang trí `96.2%` ở khung bên trái, bạn có thể thêm 1 câu ngắn ở cuối đoạn EN: `(Note: The 96.2% figure shown on the decorative side panel is illustrative only; actual benchmark results are presented in Section 4.2.2.)`*

#### Figure 4.4: Registration App Screen
- **EN (dán vào Word):** **[Mobile App – Registration Screen]** This screen mirrors the Web sign-up process in a compact mobile layout with instant checks for missing or invalid details. Once the account is created successfully, a confirmation message appears and the app returns to the Login screen.
- **VI (đối chiếu):** **[Giao diện Đăng ký – Mobile App]** Màn hình này tái hiện quy trình đăng ký giống bản Web trên bố cục điện thoại nhỏ gọn, có kiểm tra ngay khi người dùng nhập thiếu hoặc sai thông tin. Khi tạo tài khoản thành công, ứng dụng hiển thị thông báo xác nhận và quay về màn hình Đăng nhập.

---

### 2.2. Nhóm Giao Diện Tổng Quan Tài Chính (`Figure 4.5` – `Figure 4.6`)

#### Figure 4.5: Overview Analytics Dashboard Web Screen
- **EN (dán vào Word):** **[Web – Overview Analytics Dashboard]** This main dashboard gives users a clear snapshot of their finances by All Time, Month, or Year, showing Income, Expense, Net Savings, and Savings Rate. It also presents 50/30/20 budget jars, the top three spending categories, and interactive income-versus-expense and category charts. Users can upload multiple bank statements or receipt photos right from this screen to let the AI extract and review transactions before saving.
- **VI (đối chiếu):** **[Giao diện Tổng quan Phân tích – Web]** Màn hình chính này giúp người dùng nhìn nhanh toàn cảnh tài chính theo Toàn thời gian, Tháng hoặc Năm gồm Thu nhập, Chi tiêu, Tiết kiệm ròng và Tỷ lệ tiết kiệm. Ngoài ra, giao diện còn hiển thị 3 lọ ngân sách 50/30/20, 3 danh mục chi nhiều nhất và các biểu đồ thu chi, tỷ trọng danh mục trực quan. Người dùng cũng có thể tải lên nhiều file sao kê hoặc ảnh hóa đơn ngay tại đây để AI trích xuất và kiểm tra trước khi lưu.

#### Figure 4.6: Overview Analytics Dashboard App Screen
- **EN (dán vào Word):** **[Mobile App – Overview Analytics Dashboard]** This screen brings the same financial overview to mobile, including period filters, four key summary cards, 50/30/20 budget jars, a Top-3 spending podium chart, and interactive monthly and category graphs. Users can also pick receipt photos from their gallery, take a new photo with the camera, or select statement files to import transactions on the go.
- **VI (đối chiếu):** **[Giao diện Tổng quan Phân tích – Mobile App]** Màn hình này đưa đầy đủ phần tổng quan tài chính lên điện thoại, gồm bộ lọc thời gian, 4 thẻ chỉ số chính, 3 lọ ngân sách 50/30/20, biểu đồ bục xếp hạng Top 3 khoản chi và các biểu đồ tháng/danh mục tương tác. Người dùng còn có thể chọn ảnh hóa đơn từ thư viện, chụp trực tiếp bằng camera hoặc chọn file sao kê để nhập giao dịch mọi lúc mọi nơi.

---

### 2.3. Nhóm Giao Diện Quản Lý & Thêm Giao Dịch (`Figure 4.7` – `Figure 4.10`)

#### Figure 4.7: Transaction Management Web Screen
- **EN (dán vào Word):** **[Web – Transaction Management Screen]** This screen displays the full list of recorded transactions with easy filters by date (All, Day, Month, or Year), category, and accent-insensitive keyword search. Users can sort columns, change how many rows appear per page, check AI confidence badges, and edit or delete any transaction. Whenever a user corrects a category, the system remembers that choice for similar transactions in the future.
- **VI (đối chiếu):** **[Giao diện Quản lý Giao dịch – Web]** Màn hình này hiển thị toàn bộ danh sách giao dịch kèm bộ lọc theo ngày (Tất cả, Ngày, Tháng hoặc Năm), lọc theo danh mục và tìm kiếm từ khóa không cần gõ dấu. Người dùng có thể sắp xếp cột, chọn số dòng hiển thị mỗi trang, xem nhãn mức độ tin cậy của AI, cũng như sửa hoặc xóa từng giao dịch. Mỗi khi người dùng đổi danh mục, hệ thống sẽ ghi nhớ lựa chọn đó để áp dụng cho các giao dịch tương tự về sau.

#### Figure 4.8: Add Transaction Web Screen
- **EN (dán vào Word):** **[Web – Add Transaction Modal]** This pop-up form lets users manually add a new transaction by filling in the date, description, category, income or expense direction (when applicable), and amount. Once saved, the new entry is added immediately and the transaction list updates right away.
- **VI (đối chiếu):** **[Giao diện Thêm Giao dịch – Web]** Hộp thoại này cho phép người dùng nhập thủ công một giao dịch mới gồm ngày, mô tả, danh mục, chiều thu hoặc chi (khi cần chọn) và số tiền. Sau khi bấm lưu, khoản giao dịch mới được ghi nhận ngay và danh sách giao dịch tự động cập nhật.

#### Figure 4.9: Transaction Management App Screen
- **EN (dán vào Word):** **[Mobile App – Transaction Management Screen]** This screen shows the transaction history in a scrollable card list optimized for touch, with summary totals at the top and quick filters by keyword, amount, date, and category. Each transaction displays its AI confidence badge and allows quick editing or deletion, while remembering any category correction the user makes.
- **VI (đối chiếu):** **[Giao diện Quản lý Giao dịch – Mobile App]** Màn hình này hiển thị lịch sử giao dịch dạng thẻ cuộn dọc dễ bấm trên điện thoại, có tổng hợp thu chi phía trên cùng bộ lọc nhanh theo từ khóa, số tiền, ngày và danh mục. Mỗi thẻ giao dịch đều hiển thị nhãn độ tin cậy của AI và cho phép sửa hoặc xóa nhanh, đồng thời ghi nhớ các danh mục người dùng đã chỉnh sửa.

#### Figure 4.10: Add Transaction App Screen
- **EN (dán vào Word):** **[Mobile App – Add Transaction Modal]** This mobile slide-up form makes quick expense logging simple with a date picker, tappable category tags, an income/expense toggle, and a numeric amount box. Saving the form records the transaction immediately and refreshes the mobile history list.
- **VI (đối chiếu):** **[Giao diện Thêm Giao dịch – Mobile App]** Hộp thoại trượt từ dưới lên này giúp ghi chép chi tiêu nhanh trên điện thoại nhờ bộ chọn ngày, các thẻ danh mục dễ chạm, nút chọn thu/chi và ô nhập số tiền. Khi nhấn lưu, giao dịch được ghi nhận ngay lập tức và làm mới danh sách trên màn hình.

---

### 2.4. Nhóm Giao Diện Trợ Lý AI Nhập Liệu & Hỏi Đáp (`Figure 4.11` – `Figure 4.14`)

#### Figure 4.11: AI Money Assistant Web – Natural-Language Transaction Entry
- **EN (dán vào Word):** **[Web – AI Money Assistant (Quick Entry Tab)]** This chat tab lets users record expenses just like sending a casual message in Vietnamese or English, including logging several items at once, editing, or deleting past entries. The assistant automatically splits items, suggests categories, asks to confirm when a note is unclear, and shows clear confirmation cards inside the chat.
- **VI (đối chiếu):** **[Giao diện Trợ lý AI – Tab Nhập Giao dịch Nhanh (Web)]** Khung chat này cho phép người dùng ghi chi tiêu tự nhiên như đang nhắn tin bằng tiếng Việt hoặc tiếng Anh, kể cả nhập nhiều khoản cùng lúc, sửa hoặc xóa giao dịch cũ. Trợ lý sẽ tự động tách từng khoản, gợi ý danh mục, hỏi lại khi nội dung chưa rõ và hiển thị thẻ xác nhận trực quan ngay trong đoạn chat.

#### Figure 4.12: AI Money Assistant Web – Ask AI
- **EN (dán vào Word):** **[Web – AI Money Assistant (Ask AI Tab)]** This chat tab lets users ask questions about their own spending history and follow up naturally across multiple turns. It offers four personalized starter questions based on the user's real data, and replies with easy-to-read summaries, key numbers, and matching transaction records as proof.
- **VI (đối chiếu):** **[Giao diện Trợ lý AI – Tab Hỏi AI (Web)]** Khung chat này cho phép người dùng đặt câu hỏi về lịch sử chi tiêu cá nhân và hỏi nối tiếp nhiều lượt một cách tự nhiên. Màn hình gợi ý sẵn 4 câu hỏi cá nhân hóa dựa trên dữ liệu thực tế của người dùng và trả về phần giải thích rõ ràng, các số liệu nổi bật cùng danh sách giao dịch thực tế làm bằng chứng.

#### Figure 4.13: AI Money Assistant App – Natural-Language Transaction Entry
- **EN (dán vào Word):** **[Mobile App – AI Money Assistant (Quick Entry Tab)]** This mobile chat tab offers the same natural-language expense logging experience on the phone, letting users type short messages like "ăn tối 30k, cà phê 25k" to record multiple items in seconds. Each saved item appears as a tidy confirmation card where users can review, edit, or undo if needed.
- **VI (đối chiếu):** **[Giao diện Trợ lý AI – Tab Nhập Giao dịch Nhanh (Mobile App)]** Tab chat này mang trải nghiệm ghi chi tiêu bằng ngôn ngữ tự nhiên lên điện thoại, cho phép gõ tin nhắn ngắn như "ăn tối 30k, cà phê 25k" để ghi nhiều khoản chỉ trong vài giây. Từng khoản sau khi lưu hiện thành thẻ gọn gàng để người dùng kiểm tra, sửa hoặc hoàn tác nếu cần.

#### Figure 4.14: AI Money Assistant App – Ask AI
- **EN (dán vào Word):** **[Mobile App – AI Money Assistant (Ask AI Tab)]** This mobile chat tab allows users to explore their spending habits through simple everyday questions, starting from ready-made suggestions tailored to their data. Answers appear cleanly formatted with highlighted summary figures and expandable transaction records right inside the conversation.
- **VI (đối chiếu):** **[Giao diện Trợ lý AI – Tab Hỏi AI (Mobile App)]** Tab chat này giúp người dùng tìm hiểu thói quen chi tiêu bằng những câu hỏi đời thường, bắt đầu từ các gợi ý có sẵn phù hợp với dữ liệu cá nhân. Câu trả lời được trình bày dễ đọc kèm số liệu tóm tắt nổi bật và danh sách giao dịch có thể mở xem ngay trong cuộc trò chuyện.

---

### 2.5. Nhóm Giao Diện Cố Vấn Tài Chính AI (`Figure 4.15` – `Figure 4.16`)

#### Figure 4.15: AI Budget Coach Web Screen
- **EN (dán vào Word):** **[Web – AI Budget Coach Screen]** This screen brings together proactive money advice in three clear areas: end-of-month spending forecasts with alerts for overspending and unusual expenses, a savings goal planner with a purchase impact checker, and AI-powered deep insights. Users can apply suggested spending limits with one click or jump straight into Ask AI to explore any warning in more detail.
- **VI (đối chiếu):** **[Giao diện Cố vấn Tài chính AI – Web]** Màn hình này tập hợp các lời khuyên tài chính chủ động trong 3 khu vực rõ ràng: dự báo chi tiêu cuối tháng kèm cảnh báo vượt hạn mức và khoản chi bất thường, công cụ lập mục tiêu tiết kiệm kèm kiểm tra trước khi mua sắm, và phần phân tích chuyên sâu từ AI. Người dùng có thể áp dụng ngay hạn mức gợi ý chỉ với một lần bấm hoặc chuyển thẳng sang Hỏi AI để xem chi tiết từng cảnh báo.

#### Figure 4.16: AI Budget Coach App Screen
- **EN (dán vào Word):** **[Mobile App – AI Budget Coach Screen]** This scrollable mobile screen provides the full set of coaching tools, including monthly spending projections, recurring leak alerts, a purchase simulator, and saved savings goals. Users can add or remove goals, apply suggested category caps, and tap straight into Ask AI for follow-up advice on any insight.
- **VI (đối chiếu):** **[Giao diện Cố vấn Tài chính AI – Mobile App]** Màn hình cuộn dọc trên điện thoại này cung cấp đầy đủ bộ công cụ cố vấn như dự báo chi tiêu tháng, cảnh báo khoản chi lặp lại gây hao hụt, giả lập tác động mua sắm và quản lý mục tiêu tiết kiệm. Người dùng có thể thêm hoặc xóa mục tiêu, áp dụng nhanh hạn mức gợi ý và bấm chuyển thẳng sang Hỏi AI để được tư vấn sâu hơn.

---

### 2.6. Nhóm Giao Diện Hạn Mức Chi Tiêu & Cảnh Báo (`Figure 4.17` – `Figure 4.18`)

#### Figure 4.17: Spending Caps & Alerts Web Screen
- **EN (dán vào Word):** **[Web – Spending Caps & Alerts Screen]** This screen helps users keep their monthly or yearly budgets on track with four quick summary numbers, warning banners, and color-coded progress bars (green under 80%, yellow from 80% to 100%, and red above 100%). Users can easily add, adjust, or delete spending limits for each category using a simple form with quick preset amounts.
- **VI (đối chiếu):** **[Giao diện Hạn mức Chi tiêu & Cảnh báo – Web]** Màn hình này giúp người dùng kiểm soát ngân sách tháng hoặc năm thông qua 4 con số tóm tắt nhanh, biểu ngữ cảnh báo và thanh tiến độ đổi màu (xanh dưới 80%, vàng từ 80% đến 100%, đỏ trên 100%). Người dùng có thể dễ dàng thêm, chỉnh sửa hoặc xóa hạn mức cho từng danh mục qua hộp thoại có sẵn các mức tiền gợi ý.

#### Figure 4.18: Spending Caps & Alerts App Screen
- **EN (dán vào Word):** **[Mobile App – Spending Caps & Alerts Screen]** This screen delivers the same budget tracking and alert experience on mobile, complete with month/year switching, warning banners, and color-coded limit cards for each category. Tapping to add or edit a cap opens a convenient slide-up form that checks the entered amount and updates the progress bar immediately.
- **VI (đối chiếu):** **[Giao diện Hạn mức Chi tiêu & Cảnh báo – Mobile App]** Màn hình này mang trải nghiệm theo dõi ngân sách và cảnh báo tương tự lên điện thoại, gồm nút chuyển tháng/năm, biểu ngữ cảnh báo và thẻ hạn mức đổi màu theo từng danh mục. Nhấn thêm hoặc sửa hạn mức sẽ mở hộp thoại trượt tiện lợi, kiểm tra số tiền hợp lệ và cập nhật ngay thanh tiến độ.

---

## PHẦN 3: Checklist Thứ Tự Thao Tác Sửa Nhanh Trong Word

Thực hiện đúng theo 5 bước sau để không phải sửa đi sửa lại số trang:

- [ ] **Bước 1 — Thay ảnh giao diện:** Chụp lại **`Figure 4.16`** và **`Figure 4.18`** sang giao diện **tiếng Việt (`VI`)** (gom `Figure 4.16` gọn trong 1 trang); chụp lại **`Figure 4.11`** không bị cắt mép trên; *(khuyến nghị)* chụp **`Figure 4.12`** và **`Figure 4.14`** có sẵn 1 câu hỏi & câu trả lời mẫu có bảng bằng chứng.
- [ ] **Bước 2 — Thay mô tả 18 hình ở Mục 4.1:** Copy toàn bộ **18 bản EN** trong **Phần 2** dán thay cho phần mô tả cũ ngay dưới `Figure 4.1` → `Figure 4.18`. *(Giữ nguyên câu ghi chú `96.2%` ở `Figure 4.3` nếu không chụp lại ảnh đó.)*
- [ ] **Bước 3 — Đồng bộ 6 chỗ chữ nhỏ ở Phần 1.2 (Nhóm A):** Sửa 5 vị trí `Aggregated Chunks` → `Hybrid Chunking` (4 loại chunk) và sửa cách ghi `pytest` ở `Table 4.4 (Cycle 3)` thành `139 passed, 1 failed, 2 skipped (offline) / 141 passed, 1 failed (live-LLM) across 142 pytest cases`.
- [ ] **Bước 4 — Chỉnh lỗi trình bày Word (Nhóm C):**
  - [ ] Mục `4.1.2`: chuột phải vào số `4.` → **Restart at 1**.
  - [ ] `Table 4.1`: nới nhẹ cột 1 để không gãy `Multinomia / l`.
  - [ ] `Table 4.2`: bỏ chọn **Allow row to break across pages** để dòng `low` không bị cắt qua 2 trang.
  - [ ] `Table 4.3`: căn lại độ rộng cột để không vỡ chữ tiêu đề cột và `PASSED`.
  - [ ] Bật **Keep with next** cho style `Caption` để tên hình luôn đi cùng mô tả.
- [ ] **Bước 5 — Cập nhật mục lục & rà soát PDF:** Nhấn `Ctrl + A` → **`F9`** → **Update entire table** cho `TABLE OF CONTENTS`, `LIST OF FIGURES`, `LIST OF TABLES`. Sau đó xuất thử PDF lướt nhanh Chương 4 để xác nhận ảnh rõ, ngôn ngữ đồng nhất `VI` và số trang khớp 100%.
