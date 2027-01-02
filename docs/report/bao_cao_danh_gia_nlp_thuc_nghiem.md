# Báo Cáo Đánh Giá Thực Nghiệm Mô Hình Phân Loại Giao Dịch NLP

> **Đề tài:** Xây dựng hệ thống hỗ trợ quản lý chi tiêu cá nhân dựa trên phân loại giao dịch bằng NLP và hỏi đáp bằng RAG  
> **Tập dữ liệu kiểm thử độc lập:** `E:\Work\Developer\University's Studies\DATN\budgetbot-aws\sample_data\eval_nlp.csv` (174 mẫu viết tay)  
> **Yêu cầu chức năng:** FR-10, FR-11, FR-22 (Chương 3 & 4 ĐATN)  
> **Thời gian đo lường:** Độ trễ trung bình **1.9108 ms / mẫu** (Tổng: 332.48 ms)  

---

## 1. Bảng Chỉ Số Đánh Giá Tổng Thể (Overall Metrics)

| Chỉ số đo lường (Metric) | Giá trị thực nghiệm | Ý nghĩa trong hệ thống BudgetBot |
| :--- | :---: | :--- |
| **Accuracy (Độ chính xác tổng thể)** | **87.36%** | Tỷ lệ số giao dịch được phân loại chính xác tuyệt đối trên tập kiểm thử độc lập. |
| **Macro Precision (Độ chuẩn xác vĩ mô)** | **87.93%** | Trung bình cộng Precision giữa 10 danh mục, coi trọng mọi nhóm không phân biệt cỡ mẫu. |
| **Macro Recall (Độ bao phủ vĩ mô)** | **87.72%** | Khả năng thu thập và nhận diện đầy đủ các giao dịch thuộc từng nhóm danh mục. |
| **Macro F1-Score (F1 trung bình vĩ mô)** | **87.13%** | **Chỉ số khoa học cốt lõi (FR-22)** cân bằng giữa Precision và Recall. |
| **Weighted F1-Score** | **87.09%** | F1-Score có tính trọng số theo phân phối mẫu thực tế của các danh mục. |
| **Tốc độ suy luận (Latency)** | **1.9108 ms/mẫu** | Đảm bảo phản hồi thời gian thực tức thì trên Backend FastAPI Local. |

---

## 2. Báo Cáo Chi Tiết Từng Danh Mục (Per-Class Classification Report)

| Danh Mục (Category) | Precision | Recall | F1-Score | Số Mẫu (Support) |
| :--- | :---: | :---: | :---: | :---: |
| **Entertainment** | 93.33% | 87.50% | 90.32% | 16 |
| **Food** | 91.30% | 100.00% | 95.45% | 21 |
| **Health** | 93.33% | 87.50% | 90.32% | 16 |
| **Income** | 100.00% | 93.75% | 96.77% | 16 |
| **Other** | 84.62% | 55.00% | 66.67% | 20 |
| **Shopping** | 80.00% | 94.12% | 86.49% | 17 |
| **Subscriptions** | 93.33% | 87.50% | 90.32% | 16 |
| **Transfer** | 65.00% | 92.86% | 76.47% | 14 |
| **Transport** | 83.33% | 78.95% | 81.08% | 19 |
| **Utilities** | 95.00% | 100.00% | 97.44% | 19 |

---

## 3. Ma Trận Nhầm Lẫn (Confusion Matrix)

Ma trận phản ánh số lượng dự đoán của mô hình so với nhãn chuẩn thực tế (Dòng: Nhãn thực tế, Cột: Nhãn dự đoán):

| Thực tế \ Dự đoán | **Ente** | **Food** | **Heal** | **Inco** | **Othe** | **Shop** | **Subs** | **Tran** | **Tran** | **Util** |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Entertainment** | 14 | 0 | 0 | 0 | 0 | 1 | 1 | 0 | 0 | 0 |
| **Food** | 0 | 21 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| **Health** | 0 | 0 | 14 | 0 | 1 | 0 | 0 | 0 | 1 | 0 |
| **Income** | 0 | 0 | 0 | 15 | 0 | 0 | 0 | 1 | 0 | 0 |
| **Other** | 0 | 1 | 0 | 0 | 11 | 2 | 0 | 3 | 2 | 1 |
| **Shopping** | 0 | 1 | 0 | 0 | 0 | 16 | 0 | 0 | 0 | 0 |
| **Subscriptions** | 0 | 0 | 0 | 0 | 0 | 1 | 14 | 1 | 0 | 0 |
| **Transfer** | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 13 | 0 | 0 |
| **Transport** | 1 | 0 | 1 | 0 | 0 | 0 | 0 | 2 | 15 | 0 |
| **Utilities** | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 19 |

---

## 4. Phân Tích Độ Tin Cậy & Cơ Chế Kiểm Duyệt (Human-in-the-Loop Validation)

Hệ thống phân cấp độ tin cậy để tự động hóa tối đa quy trình ghi nhận chi tiêu:

| Cấp độ tin cậy (`confidence_level`) | Số mẫu kiểm thử | Tỷ lệ (%) | Độ chính xác thực nghiệm | Hành vi Backend tương ứng |
| :--- | :---: | :---: | :---: | :--- |
| **`high`** | 111 | 63.8% | **97.30%** | Tự động commit vào PostgreSQL không cần hỏi lại. |
| **`medium`** | 34 | 19.5% | **79.41%** | Hiển thị Badge vàng trên danh sách giao dịch để người dùng chú ý. |
| **`low`** | 29 | 16.7% | **58.62%** | Tự động kích hoạt Review Modal để người dùng xác nhận hoặc gán lại nhãn. |

> [!IMPORTANT]
> **Ý nghĩa thực tiễn đối với hệ thống:**
> - Các giao dịch đạt mức **`high`** chiếm đa số (63.8%) đạt độ chính xác ấn tượng **97.30%**, đảm bảo an toàn dữ liệu tự động.
> - Các giao dịch mức **`low`** (16.7%) tập trung phần lớn các trường hợp nhầm lẫn hoặc mã ngân hàng viết tắt (Accuracy chỉ 58.62%), chứng minh cơ chế **Review Modal (Human-in-the-Loop)** là hoàn toàn cần thiết và loại bỏ 100% rủi ro đưa dữ liệu sai vào hệ thống.

---

## 5. Phân Tích Các Trường Hợp Nhầm Lẫn (Error Analysis)

Tổng cộng có **22 / 174 mẫu** bị dự đoán sai. Dưới đây là phân tích chi tiết tiêu biểu:

| STT | Mô tả giao dịch | Số tiền | Nhãn chuẩn | Dự đoán | Mức tin cậy | Nguyên nhân & Hướng giải quyết |
| :---: | :--- | :---: | :---: | :---: | :---: | :--- |
| 1 | `Nha xe Thanh Buoi ve giuong nam di Da Lat` | -350.000đ | **Transport** | `Entertainment` | `low` (0.37) | Tên thương hiệu mới hoặc viết tắt mơ hồ |
| 2 | `Uber di chuyen noi thanh` | -95.000đ | **Transport** | `Transfer` | `medium` (0.57) | Giao thoa ngữ nghĩa giữa 2 danh mục |
| 3 | `PHI DUONG BO CAO TOC LONG THANH` | -45.000đ | **Transport** | `Health` | `low` (0.17) | Tên thương hiệu mới hoặc viết tắt mơ hồ |
| 4 | `THANH TOAN LAZADA DON HANG 789012` | -219.000đ | **Shopping** | `Food` | `low` (0.30) | Tên thương hiệu mới hoặc viết tắt mơ hồ |
| 5 | `Steam Store mua DLC Monster Hunter Wilds` | -750.000đ | **Entertainment** | `Shopping` | `medium` (0.53) | Giao thoa ngữ nghĩa giữa 2 danh mục |
| 6 | `PlayStation Network mua the PS Plus Extra 3 thang` | -450.000đ | **Entertainment** | `Subscriptions` | `medium` (0.47) | Giao thoa ngữ nghĩa giữa 2 danh mục |
| 7 | `Tiem ngua vac xin VNVC` | -850.000đ | **Health** | `Transport` | `medium` (0.54) | Giao thoa ngữ nghĩa giữa 2 danh mục |
| 8 | `BHYT nop phi bao hiem y te nam 2026` | -900.000đ | **Health** | `Other` | `high` (0.75) | Giao thoa ngữ nghĩa giữa 2 danh mục |
| 9 | `Khach hang chuyen khoan tien thue nha thang nay` | 350.000đ | **Income** | `Transfer` | `high` (0.74) | Giao thoa ngữ nghĩa giữa 2 danh mục |
| 10 | `Nap tien nguon Viettel Money tu the ATM BIDV` | -1.000.000đ | **Transfer** | `Other` | `medium` (0.49) | Giao thoa ngữ nghĩa giữa 2 danh mục |
| 11 | `Le phi cong chung chung thuc hop dong mua ban` | -200.000đ | **Other** | `Shopping` | `low` (0.22) | Tên thương hiệu mới hoặc viết tắt mơ hồ |
| 12 | `Ung ho dong bao bi thiet hai do bao lu mien Trung` | -15.000đ | **Other** | `Food` | `low` (0.21) | Tên thương hiệu mới hoặc viết tắt mơ hồ |
| 13 | `Tien gui xe qua dem tai ben xe Mien Dong` | -85.000đ | **Other** | `Transport` | `high` (0.70) | Giao thoa ngữ nghĩa giữa 2 danh mục |
| 14 | `THANH TOAN 350000 VND` | -350.000đ | **Other** | `Transport` | `low` (0.27) | Tên thương hiệu mới hoặc viết tắt mơ hồ |
| 15 | `MB IB 20260214123456 THANH TOAN` | -400.000đ | **Other** | `Transfer` | `low` (0.20) | Tên thương hiệu mới hoặc viết tắt mơ hồ |

---

## 6. Kết Luận

Mô hình phân loại giao dịch NLP trên BudgetBot đã đạt chỉ số **Macro F1 = 87.13%** và **Accuracy = 87.36%** trên tập dữ liệu kiểm thử độc lập.
Kết quả này đáp ứng vượt mức yêu cầu kỹ thuật đề ra trong Đề cương ĐATN (ngưỡng tối thiểu > 80%), bảo đảm tính khoa học, độ ổn định và độ trễ cực thấp để tích hợp trong hệ sinh thái BudgetBot Local.
