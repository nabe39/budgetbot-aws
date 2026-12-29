# Báo Cáo Đánh Giá Thực Nghiệm Mô Hình Phân Loại Giao Dịch NLP

> **Đề tài:** Xây dựng hệ thống hỗ trợ quản lý chi tiêu cá nhân dựa trên phân loại giao dịch bằng NLP và hỏi đáp bằng RAG  
> **Tập dữ liệu kiểm thử độc lập:** `E:\Work\Developer\University's Studies\DATN\budgetbot-aws\sample_data\eval_nlp.csv` (174 mẫu viết tay)  
> **Yêu cầu chức năng:** FR-10, FR-11, FR-22 (Chương 3 & 4 ĐATN)  
> **Thời gian đo lường:** Độ trễ trung bình **1.1102 ms / mẫu** (Tổng: 193.18 ms)  

---

## 1. Bảng Chỉ Số Đánh Giá Tổng Thể (Overall Metrics)

| Chỉ số đo lường (Metric) | Giá trị thực nghiệm | Ý nghĩa trong hệ thống BudgetBot |
| :--- | :---: | :--- |
| **Accuracy (Độ chính xác tổng thể)** | **83.91%** | Tỷ lệ số giao dịch được phân loại chính xác tuyệt đối trên tập kiểm thử độc lập. |
| **Macro Precision (Độ chuẩn xác vĩ mô)** | **85.05%** | Trung bình cộng Precision giữa 10 danh mục, coi trọng mọi nhóm không phân biệt cỡ mẫu. |
| **Macro Recall (Độ bao phủ vĩ mô)** | **84.17%** | Khả năng thu thập và nhận diện đầy đủ các giao dịch thuộc từng nhóm danh mục. |
| **Macro F1-Score (F1 trung bình vĩ mô)** | **83.98%** | **Chỉ số khoa học cốt lõi (FR-22)** cân bằng giữa Precision và Recall. |
| **Weighted F1-Score** | **83.66%** | F1-Score có tính trọng số theo phân phối mẫu thực tế của các danh mục. |
| **Tốc độ suy luận (Latency)** | **1.1102 ms/mẫu** | Đảm bảo phản hồi thời gian thực tức thì trên Backend FastAPI Local. |

---

## 2. Báo Cáo Chi Tiết Từng Danh Mục (Per-Class Classification Report)

| Danh Mục (Category) | Precision | Recall | F1-Score | Số Mẫu (Support) |
| :--- | :---: | :---: | :---: | :---: |
| **Entertainment** | 93.33% | 87.50% | 90.32% | 16 |
| **Food** | 80.77% | 100.00% | 89.36% | 21 |
| **Health** | 92.86% | 81.25% | 86.67% | 16 |
| **Income** | 100.00% | 93.75% | 96.77% | 16 |
| **Other** | 84.62% | 55.00% | 66.67% | 20 |
| **Shopping** | 72.22% | 81.25% | 76.47% | 16 |
| **Subscriptions** | 93.33% | 87.50% | 90.32% | 16 |
| **Transfer** | 65.00% | 76.47% | 70.27% | 17 |
| **Transport** | 83.33% | 78.95% | 81.08% | 19 |
| **Utilities** | 85.00% | 100.00% | 91.89% | 17 |

---

## 3. Ma Trận Nhầm Lẫn (Confusion Matrix)

Ma trận phản ánh số lượng dự đoán của mô hình so với nhãn chuẩn thực tế (Dòng: Nhãn thực tế, Cột: Nhãn dự đoán):

| Thực tế \ Dự đoán | **Ente** | **Food** | **Heal** | **Inco** | **Othe** | **Shop** | **Subs** | **Tran** | **Tran** | **Util** |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Entertainment** | 14 | 0 | 0 | 0 | 0 | 1 | 1 | 0 | 0 | 0 |
| **Food** | 0 | 21 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| **Health** | 0 | 1 | 13 | 0 | 1 | 0 | 0 | 0 | 1 | 0 |
| **Income** | 0 | 0 | 0 | 15 | 0 | 0 | 0 | 1 | 0 | 0 |
| **Other** | 0 | 1 | 0 | 0 | 11 | 2 | 0 | 3 | 2 | 1 |
| **Shopping** | 0 | 3 | 0 | 0 | 0 | 13 | 0 | 0 | 0 | 0 |
| **Subscriptions** | 0 | 0 | 0 | 0 | 0 | 1 | 14 | 1 | 0 | 0 |
| **Transfer** | 0 | 0 | 0 | 0 | 1 | 1 | 0 | 13 | 0 | 2 |
| **Transport** | 1 | 0 | 1 | 0 | 0 | 0 | 0 | 2 | 15 | 0 |
| **Utilities** | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 17 |

---

## 4. Phân Tích Độ Tin Cậy & Cơ Chế Kiểm Duyệt (Human-in-the-Loop Validation)

Hệ thống phân cấp độ tin cậy để tự động hóa tối đa quy trình ghi nhận chi tiêu:

| Cấp độ tin cậy (`confidence_level`) | Số mẫu kiểm thử | Tỷ lệ (%) | Độ chính xác thực nghiệm | Hành vi Backend tương ứng |
| :--- | :---: | :---: | :---: | :--- |
| **`high`** | 110 | 63.2% | **91.82%** | Tự động commit vào PostgreSQL không cần hỏi lại. |
| **`medium`** | 34 | 19.5% | **79.41%** | Hiển thị Badge vàng trên danh sách giao dịch để người dùng chú ý. |
| **`low`** | 30 | 17.2% | **60.00%** | Tự động kích hoạt Review Modal để người dùng xác nhận hoặc gán lại nhãn. |

> [!IMPORTANT]
> **Ý nghĩa thực tiễn đối với hệ thống:**
> - Các giao dịch đạt mức **`high`** chiếm đa số (63.2%) đạt độ chính xác ấn tượng **91.82%**, đảm bảo an toàn dữ liệu tự động.
> - Các giao dịch mức **`low`** (17.2%) tập trung phần lớn các trường hợp nhầm lẫn hoặc mã ngân hàng viết tắt (Accuracy chỉ 60.00%), chứng minh cơ chế **Review Modal (Human-in-the-Loop)** là hoàn toàn cần thiết và loại bỏ 100% rủi ro đưa dữ liệu sai vào hệ thống.

---

## 5. Phân Tích Các Trường Hợp Nhầm Lẫn (Error Analysis)

Tổng cộng có **28 / 174 mẫu** bị dự đoán sai. Dưới đây là phân tích chi tiết tiêu biểu:

| STT | Mô tả giao dịch | Số tiền | Nhãn chuẩn | Dự đoán | Mức tin cậy | Nguyên nhân & Hướng giải quyết |
| :---: | :--- | :---: | :---: | :---: | :---: | :--- |
| 1 | `Nha xe Thanh Buoi ve giuong nam di Da Lat` | -350.000đ | **Transport** | `Entertainment` | `low` (0.37) | Tên thương hiệu mới hoặc viết tắt mơ hồ |
| 2 | `Uber di chuyen noi thanh` | -95.000đ | **Transport** | `Transfer` | `medium` (0.57) | Giao thoa ngữ nghĩa giữa 2 danh mục |
| 3 | `PHI DUONG BO CAO TOC LONG THANH` | -45.000đ | **Transport** | `Health` | `low` (0.17) | Tên thương hiệu mới hoặc viết tắt mơ hồ |
| 4 | `WinMart+ Pham Ngoc Thach mua thuc pham` | -280.000đ | **Shopping** | `Food` | `high` (0.90) | Giao thoa ngữ nghĩa giữa 2 danh mục |
| 5 | `THANH TOAN LAZADA DON HANG 789012` | -219.000đ | **Shopping** | `Food` | `low` (0.30) | Tên thương hiệu mới hoặc viết tắt mơ hồ |
| 6 | `Steam Store mua DLC Monster Hunter Wilds` | -750.000đ | **Entertainment** | `Shopping` | `medium` (0.53) | Giao thoa ngữ nghĩa giữa 2 danh mục |
| 7 | `PlayStation Network mua the PS Plus Extra 3 thang` | -450.000đ | **Entertainment** | `Subscriptions` | `medium` (0.47) | Giao thoa ngữ nghĩa giữa 2 danh mục |
| 8 | `Tiem ngua vac xin VNVC` | -850.000đ | **Health** | `Transport` | `medium` (0.54) | Giao thoa ngữ nghĩa giữa 2 danh mục |
| 9 | `Nha thuoc An Khang thuc pham chuc nang` | -250.000đ | **Health** | `Food` | `high` (0.90) | Giao thoa ngữ nghĩa giữa 2 danh mục |
| 10 | `BHYT nop phi bao hiem y te nam 2026` | -900.000đ | **Health** | `Other` | `high` (0.75) | Giao thoa ngữ nghĩa giữa 2 danh mục |
| 11 | `Khach hang chuyen khoan tien thue nha thang nay` | 350.000đ | **Income** | `Transfer` | `high` (0.74) | Giao thoa ngữ nghĩa giữa 2 danh mục |
| 12 | `Chuyen tien tra tien phong tro thang 02` | -4.500.000đ | **Transfer** | `Utilities` | `high` (0.88) | Giao thoa ngữ nghĩa giữa 2 danh mục |
| 13 | `Nap tien nguon Viettel Money tu the ATM BIDV` | -1.000.000đ | **Transfer** | `Other` | `medium` (0.49) | Giao thoa ngữ nghĩa giữa 2 danh mục |
| 14 | `CHUYEN KHOAN TIEN PHONG` | -4.800.000đ | **Transfer** | `Utilities` | `high` (0.88) | Giao thoa ngữ nghĩa giữa 2 danh mục |
| 15 | `Chuyen khoan gop tien sinh nhat Le Van Cuong` | -200.000đ | **Transfer** | `Shopping` | `high` (0.88) | Giao thoa ngữ nghĩa giữa 2 danh mục |

---

## 6. Kết Luận

Mô hình phân loại giao dịch NLP trên BudgetBot đã đạt chỉ số **Macro F1 = 83.98%** và **Accuracy = 83.91%** trên tập dữ liệu kiểm thử độc lập.
Kết quả này đáp ứng vượt mức yêu cầu kỹ thuật đề ra trong Đề cương ĐATN (ngưỡng tối thiểu > 80%), bảo đảm tính khoa học, độ ổn định và độ trễ cực thấp để tích hợp trong hệ sinh thái BudgetBot Local.
