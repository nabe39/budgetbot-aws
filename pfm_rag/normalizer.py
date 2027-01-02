"""
Vietnamese temporal and category normalizer for BudgetBot.
Implements ADR 0005: Converts conversational Vietnamese expressions and slang
into structured ISO date boundaries, categories, and analysis intents.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import re
import unicodedata
from typing import Dict, List, Optional, Tuple

from pfm_rag.schema import NormalizedQuery, TemporalScope
from pfm_rag.time_utils import now_local_naive


def strip_vietnamese_diacritics(text: str) -> str:
    """Lowercases and removes Vietnamese diacritics for accent-insensitive matching."""
    s = str(text or "").strip().lower().replace("đ", "d")
    nfd = unicodedata.normalize("NFD", s)
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")

# Standardized canonical expense categories
CANONICAL_CATEGORIES = [
    "Ăn uống",
    "Di chuyển",
    "Hóa đơn & Nhà ở",
    "Mua sắm",
    "Giải trí",
    "Y tế & Sức khỏe",
    "Giáo dục",
    "Khác",
]

# Aliases and colloquial terms mapped to canonical categories
CATEGORY_ALIASES: Dict[str, str] = {
    # Ăn uống
    "ăn uống": "Ăn uống",
    "tiền ăn": "Ăn uống",
    "ăn trưa": "Ăn uống",
    "ăn tối": "Ăn uống",
    "ăn sáng": "Ăn uống",
    "cơm": "Ăn uống",
    "bún": "Ăn uống",
    "phở": "Ăn uống",
    "trà sữa": "Ăn uống",
    "cf": "Ăn uống",
    "cà phê": "Ăn uống",
    "cafe": "Ăn uống",
    "nhà hàng": "Ăn uống",
    "đồ ăn": "Ăn uống",
    "ăn vặt": "Ăn uống",
    "nhậu": "Ăn uống",
    # Di chuyển
    "di chuyển": "Di chuyển",
    "xăng": "Di chuyển",
    "đổ xăng": "Di chuyển",
    "grab": "Di chuyển",
    "be": "Di chuyển",
    "xanh sm": "Di chuyển",
    "gửi xe": "Di chuyển",
    "sửa xe": "Di chuyển",
    "rửa xe": "Di chuyển",
    "xe bus": "Di chuyển",
    "vé xe": "Di chuyển",
    # Hóa đơn & Nhà ở
    "hóa đơn": "Hóa đơn & Nhà ở",
    "tiền nhà": "Hóa đơn & Nhà ở",
    "tiền trọ": "Hóa đơn & Nhà ở",
    "tiền phòng": "Hóa đơn & Nhà ở",
    "điện nước": "Hóa đơn & Nhà ở",
    "tiền điện": "Hóa đơn & Nhà ở",
    "tiền nước": "Hóa đơn & Nhà ở",
    "internet": "Hóa đơn & Nhà ở",
    "wifi": "Hóa đơn & Nhà ở",
    # Mua sắm
    "mua sắm": "Mua sắm",
    "shopee": "Mua sắm",
    "lazada": "Mua sắm",
    "tiki": "Mua sắm",
    "quần áo": "Mua sắm",
    "giày dép": "Mua sắm",
    "mỹ phẩm": "Mua sắm",
    "siêu thị": "Mua sắm",
    # Giải trí
    "giải trí": "Giải trí",
    "xem phim": "Giải trí",
    "cgv": "Giải trí",
    "netflix": "Giải trí",
    "spotify": "Giải trí",
    "du lịch": "Giải trí",
    "karaoke": "Giải trí",
    "game": "Giải trí",
    "nạp game": "Giải trí",
    # Y tế
    "y tế": "Y tế & Sức khỏe",
    "sức khỏe": "Y tế & Sức khỏe",
    "thuốc": "Y tế & Sức khỏe",
    "nhà thuốc": "Y tế & Sức khỏe",
    "bệnh viện": "Y tế & Sức khỏe",
    "khám bệnh": "Y tế & Sức khỏe",
    "gym": "Giải trí",
    # Giáo dục
    "giáo dục": "Giáo dục",
    "học phí": "Giáo dục",
    "sách": "Giáo dục",
    "khóa học": "Giáo dục",
}

# BudgetBot standardized 10 PascalCase categories (docs/local/01_checklist_thong_nhat_nlp_rag.md)
BUDGETBOT_CANONICAL_CATEGORIES = [
    "Food",
    "Transport",
    "Shopping",
    "Utilities",
    "Entertainment",
    "Health",
    "Subscriptions",
    "Income",
    "Transfer",
    "Other",
]

BUDGETBOT_CATEGORY_ALIASES: Dict[str, str] = {
    # Food
    "food": "Food",
    "ăn uống": "Food",
    "an uong": "Food",
    "tiền ăn": "Food",
    "tien an": "Food",
    "ăn sáng": "Food",
    "an sang": "Food",
    "ăn trưa": "Food",
    "an trua": "Food",
    "ăn tối": "Food",
    "an toi": "Food",
    "cơm": "Food",
    "bún": "Food",
    "phở": "Food",
    "trà sữa": "Food",
    "cf": "Food",
    "cà phê": "Food",
    "ca phe": "Food",
    "cafe": "Food",
    "coffee": "Food",
    "nhà hàng": "Food",
    "đồ ăn": "Food",
    "ăn vặt": "Food",
    "nhậu": "Food",
    "highlands": "Food",
    "starbucks": "Food",
    "grabfood": "Food",
    "shopeefood": "Food",
    "thực phẩm": "Food",
    "rau củ": "Food",
    "thịt cá": "Food",
    "bách hóa xanh": "Food",
    "đi chợ": "Food",
    # Transport
    "transport": "Transport",
    "transportation": "Transport",
    "di chuyển": "Transport",
    "di chuyen": "Transport",
    "đi lại": "Transport",
    "di lai": "Transport",
    "xăng": "Transport",
    "đổ xăng": "Transport",
    "grab": "Transport",
    "grabcar": "Transport",
    "grabbike": "Transport",
    "đặt be": "Transport",
    "đi be": "Transport",
    "xe be": "Transport",
    "bebike": "Transport",
    "be bike": "Transport",
    "be car": "Transport",
    "xanh sm": "Transport",
    "taxi": "Transport",
    "gửi xe": "Transport",
    "sửa xe": "Transport",
    "rửa xe": "Transport",
    "xe bus": "Transport",
    "vé xe": "Transport",
    "petrolimex": "Transport",
    "petrol": "Transport",
    # Shopping
    "shopping": "Shopping",
    "mua sắm": "Shopping",
    "mua sam": "Shopping",
    "shopee": "Shopping",
    "lazada": "Shopping",
    "tiki": "Shopping",
    "quần áo": "Shopping",
    "giày dép": "Shopping",
    "mỹ phẩm": "Shopping",
    "siêu thị": "Shopping",
    "winmart": "Shopping",
    "vincom": "Shopping",
    "mua đồ": "Shopping",
    "sách": "Shopping",
    "quà tặng": "Shopping",
    "tặng quà": "Shopping",
    "mua quà": "Shopping",
    "mừng cưới": "Shopping",
    "tiền mừng": "Shopping",
    # Utilities
    "utilities": "Utilities",
    "utility": "Utilities",
    "hóa đơn": "Utilities",
    "hoa don": "Utilities",
    "tiện ích": "Utilities",
    "tien ich": "Utilities",
    "điện nước": "Utilities",
    "tiền điện": "Utilities",
    "tiền nước": "Utilities",
    "internet": "Utilities",
    "wifi": "Utilities",
    "evn": "Utilities",
    "fpt": "Utilities",
    "viettel": "Utilities",
    "vnpt": "Utilities",
    "sawaco": "Utilities",
    "tiền nhà": "Utilities",
    "tiền trọ": "Utilities",
    "tiền phòng": "Utilities",
    "phòng trọ": "Utilities",
    "thuê nhà": "Utilities",
    "chung cư": "Utilities",
    # Entertainment
    "entertainment": "Entertainment",
    "giải trí": "Entertainment",
    "giai tri": "Entertainment",
    "xem phim": "Entertainment",
    "cgv": "Entertainment",
    "lotte cinema": "Entertainment",
    "du lịch": "Entertainment",
    "karaoke": "Entertainment",
    "game": "Entertainment",
    "nạp game": "Entertainment",
    "concert": "Entertainment",
    "steam": "Entertainment",
    "gym": "Entertainment",
    # Health
    "health": "Health",
    "y tế": "Health",
    "y te": "Health",
    "sức khỏe": "Health",
    "suc khoe": "Health",
    "thuốc": "Health",
    "nhà thuốc": "Health",
    "bệnh viện": "Health",
    "khám bệnh": "Health",
    "pharmacity": "Health",
    "long châu": "Health",
    "long chau": "Health",
    # Subscriptions
    "subscriptions": "Subscriptions",
    "subscription": "Subscriptions",
    "dịch vụ định kỳ": "Subscriptions",
    "dich vu dinh ky": "Subscriptions",
    "định kỳ": "Subscriptions",
    "netflix": "Subscriptions",
    "spotify": "Subscriptions",
    "icloud": "Subscriptions",
    "chatgpt": "Subscriptions",
    "github": "Subscriptions",
    "youtube premium": "Subscriptions",
    "thuê bao": "Subscriptions",
    "gia hạn": "Subscriptions",
    # Transfer
    "transfer": "Transfer",
    "chuyển khoản": "Transfer",
    "chuyen khoan": "Transfer",
    "chuyển tiền": "Transfer",
    "chuyen tien": "Transfer",
    "gửi tiết kiệm": "Transfer",
    "gui tiet kiem": "Transfer",
    "chuyển tiền tiết kiệm": "Transfer",
    "chuyen tien tiet kiem": "Transfer",
    "quỹ tiết kiệm": "Transfer",
    "trả nợ": "Transfer",
    "tra no": "Transfer",
    "nạp ví": "Transfer",
    # Income
    "income": "Income",
    "thu nhập": "Income",
    "thu nhap": "Income",
    "lương": "Income",
    "luong": "Income",
    "salary": "Income",
    "tiền thưởng": "Income",
    "thưởng": "Income",
    "hoàn tiền": "Income",
    "lì xì": "Income",
    "doanh thu": "Income",
    # Other
    "other category": "Other",
    "danh mục khác": "Other",
    "danh muc khac": "Other",
    "mục khác": "Other",
    "nhóm khác": "Other",
    "chi phí khác": "Other",
}

_COMPARATIVE_KEYWORDS = [
    "so với",
    "so sánh",
    "hơn",
    "tăng",
    "giảm",
    "chênh lệch",
    "thay đổi",
    "xu hướng",
    "từng tháng",
    "qua các tháng",
    "compare",
    "comparison",
    "trend",
    "higher",
    "lower",
    "increase",
    "decrease",
    "change",
]

# Explicit comparison markers always win, even over anomaly vocabulary
# ("tăng đột biến so với tháng trước" is a comparison question).
_EXPLICIT_COMPARISON_KEYWORDS = ["so với", "so sánh", "chênh lệch", "compare", "comparison", "versus", "difference"]

# Strong anomaly vocabulary beats generic comparative words such as "tăng"/"giảm"
# ("khoản chi bất thường hoặc tăng đột biến trong tháng 5" is an anomaly question).
_STRONG_ANOMALY_KEYWORDS = ["bất thường", "đột biến", "kỷ lục", "anomaly", "anomalies", "unusual", "outlier", "spike"]

# Superlatives only signal an anomaly/outlier lookup when nothing comparative is present.
_SUPERLATIVE_KEYWORDS = ["lớn nhất", "cao nhất", "nhiều nhất", "đắt nhất", "highest", "largest", "biggest", "most expensive"]

_METRIC_KEYWORDS = [
    "bao nhiêu",
    "bao nhieu",
    "tổng",
    "tong",
    "hết",
    "mất",
    "chi bao nhiêu",
    "chi bao nhieu",
    "tốn bao nhiêu",
    "ton bao nhieu",
    "mấy chuyến",
    "may chuyen",
    "bao nhiêu lần",
    "bao nhieu lan",
    "số giao dịch",
    "so giao dich",
    "số lượng",
    "so luong",
    "bao nhiêu giao dịch",
    "bao nhieu giao dich",
    "mấy giao dịch",
    "may giao dich",
    "liệt kê",
    "liet ke",
    "danh sách",
    "danh sach",
    "giao dịch nào",
    "giao dich nao",
    "thống kê",
    "thong ke",
    "hạn mức",
    "han muc",
    "ngân sách",
    "ngan sach",
    "how much",
    "how many",
    "total",
    "summary",
    "spending",
    "spent",
    "income",
    "budget",
    "cap",
    "limit",
    "top ",
]

_LIST_QUERY_KEYWORDS = [
    "so giao dich",
    "so luong giao dich",
    "bao nhieu giao dich",
    "may giao dich",
    "liet ke",
    "danh sach",
    "tat ca giao dich",
    "toan bo giao dich",
    "cac giao dich",
    "nhung giao dich",
    "giao dich nao",
    "list transactions",
    "all transactions",
    "how many transactions",
    "number of transactions",
    "transaction count",
    "show transactions",
]

_EXPENSE_ONLY_LIST_CUES = [
    "khoan chi",
    "chi tieu",
    "da chi",
    "giao dich chi",
    "chi ra",
    "expense",
    "expenses",
    "spending",
    "spent",
]

_INCOME_ONLY_LIST_CUES = [
    "khoan thu",
    "thu nhap",
    "giao dich thu",
    "tien vao",
    "luong",
    "income",
    "salary",
]

# Known merchant / brand tokens for exact + diacritic-insensitive SQL lookup.
# Mapped to canonical lookup keyword (normalized lowercase).
_KNOWN_MERCHANT_ALIASES: Dict[str, str] = {
    "grabfood": "grabfood",
    "grabcar": "grabcar",
    "grabbike": "grabbike",
    "grab": "grab",
    "shopeefood": "shopeefood",
    "shopee": "shopee",
    "lazada": "lazada",
    "tiki": "tiki",
    "tiktok shop": "tiktok shop",
    "sendo": "sendo",
    "highlands": "highland",
    "highland": "highland",
    "phúc long": "phuc long",
    "phuc long": "phuc long",
    "katinat": "katinat",
    "starbucks": "starbucks",
    "the coffee house": "coffee house",
    "trung nguyên": "trung nguyen",
    "trung nguyen": "trung nguyen",
    "gong cha": "gong cha",
    "koi the": "koi",
    "tocotoco": "tocotoco",
    "mixue": "mixue",
    "cộng cà phê": "cong ca phe",
    "phê la": "phe la",
    "phe la": "phe la",
    "cgv": "cgv",
    "lotte cinema": "lotte",
    "galaxy cinema": "galaxy",
    "netflix": "netflix",
    "spotify": "spotify",
    "youtube premium": "youtube",
    "icloud": "icloud",
    "chatgpt": "chatgpt",
    "github": "github",
    "uniqlo": "uniqlo",
    "zara": "zara",
    "winmart": "winmart",
    "vinmart": "vinmart",
    "bách hóa xanh": "bach hoa xanh",
    "bach hoa xanh": "bach hoa xanh",
    "coopmart": "coopmart",
    "aeon": "aeon",
    "circle k": "circle k",
    "gs25": "gs25",
    "familymart": "familymart",
    "petrolimex": "petrolimex",
    "pvoil": "pvoil",
    "xanh sm": "xanh sm",
    "bebike": "be",
    "be bike": "be",
    "be car": "be",
    "đi be": "be",
    "đặt be": "be",
    "mai linh": "mai linh",
    "vinasun": "vinasun",
    "fpt": "fpt",
    "viettel": "viettel",
    "vnpt": "vnpt",
    "evn": "evn",
    "sawaco": "sawaco",
    "long châu": "long chau",
    "long chau": "long chau",
    "pharmacity": "pharmacity",
    "an khang": "an khang",
    "đổ xăng": "xang",
    "do xang": "xang",
    "xăng xe": "xang",
    "xang xe": "xang",
    "xem phim": "phim",
    "nhà thuốc": "thuoc",
    "tiền điện": "dien",
    "tiền nước": "nuoc",
    "internet": "internet",
    "wifi": "wifi",
}

# Semantic concept groups: trigger phrases -> expanded brand/keyword terms for hybrid vector + SQL recall.
SEMANTIC_CONCEPTS: Dict[str, Dict[str, List[str]]] = {
    "coffee_tea": {
        "triggers": [
            "cà phê",
            "ca phe",
            "cafe",
            "coffee",
            "cf",
            "trà sữa",
            "tra sua",
            "milk tea",
            "trà đào",
            "tra dao",
            "đồ uống",
            "do uong",
            "nước uống",
        ],
        "expansions": [
            "ca phe",
            "cafe",
            "coffee",
            "cf",
            "tra sua",
            "milk tea",
            "highland",
            "phuc long",
            "katinat",
            "starbucks",
            "coffee house",
            "trung nguyen",
            "gong cha",
            "koi",
            "tocotoco",
            "mixue",
            "phe la",
            "cong",
            "tra dao",
            "matcha",
            "latte",
            "espresso",
            "tra chanh",
        ],
    },
    "ride_hailing": {
        "triggers": ["xe công nghệ", "xe cong nghe", "gọi xe", "goi xe", "xe ôm", "xe om", "taxi"],
        "expansions": ["grab", "grabbike", "grabcar", "xanh sm", "bebike", "becar", "taxi", "mai linh", "vinasun"],
    },
    "ecommerce": {
        "triggers": ["sàn tmđt", "thương mại điện tử", "mua online", "đặt hàng online", "mua hàng mạng"],
        "expansions": ["shopee", "lazada", "tiki", "tiktok shop", "sendo"],
    },
    "drinking_party": {
        "triggers": ["ăn nhậu", "an nhau", "nhậu", "bia rượu", "liên hoan", "tiệc tùng", "party"],
        "expansions": ["nhau", "bia", "ruou", "tiec", "lien hoan", "hai san", "lau", "nuong", "pub", "bar", "party"],
    },
    "gift_event": {
        "triggers": ["quà sinh nhật", "qua sinh nhat", "quà tặng", "qua tang", "đám cưới", "dam cuoi", "mừng cưới", "hiếu hỉ"],
        "expansions": ["qua", "sinh nhat", "dam cuoi", "mung cuoi", "tien mung", "tang qua", "hoa"],
    },
    "streaming_subs": {
        "triggers": ["gói đăng ký", "goi dang ky", "dịch vụ số", "streaming", "phim nhạc"],
        "expansions": ["netflix", "spotify", "youtube", "icloud", "chatgpt", "vieon", "fpt play", "apple"],
    },
}

# Explicit broad category words (when user asks for the whole category rather than one merchant)
_BROAD_CATEGORY_TERMS = {
    "ăn uống",
    "an uong",
    "tiền ăn",
    "tien an",
    "food",
    "di chuyển",
    "di chuyen",
    "đi lại",
    "di lai",
    "transport",
    "transportation",
    "mua sắm",
    "mua sam",
    "shopping",
    "hóa đơn",
    "hoa don",
    "tiện ích",
    "tien ich",
    "utilities",
    "utility",
    "điện nước",
    "tiền nhà",
    "tiền trọ",
    "tiền phòng",
    "giải trí",
    "giai tri",
    "entertainment",
    "y tế",
    "y te",
    "sức khỏe",
    "suc khoe",
    "health",
    "dịch vụ định kỳ",
    "subscriptions",
    "subscription",
    "chuyển khoản",
    "chuyen khoan",
    "chuyển tiền",
    "transfer",
    "thu nhập",
    "thu nhap",
    "lương",
    "salary",
    "income",
    "danh mục khác",
    "other category",
}

_WHY_KEYWORDS = [
    "tại sao",
    "tai sao",
    "vì sao",
    "vi sao",
    "nguyên nhân",
    "nguyen nhan",
    "do đâu",
    "do dau",
    "lý do",
    "ly do",
    "why",
    "what caused",
    "reason for",
]

_WHAT_IF_KEYWORDS = [
    "nếu cắt",
    "neu cat",
    "nếu giảm",
    "neu giam",
    "cắt giảm",
    "cat giam",
    "giảm bớt",
    "giam bot",
    "rút ngắn",
    "rut ngan",
    "dư thêm bao nhiêu",
    "du them bao nhieu",
    "tiết kiệm thêm bao nhiêu",
    "what if",
    "if i cut",
    "if i reduce",
]

_GOAL_KEYWORDS = [
    "mục tiêu",
    "muc tieu",
    "goal",
    "goals",
    "kịp đạt",
    "kip dat",
    "đạt được mục tiêu",
    "bao lâu thì đủ",
    "mấy tháng thì đủ",
    "mất bao lâu",
    "mat bao lau",
    "bao lâu nữa",
    "bao lau nua",
    "tháng mấy là đủ",
    "thang may la du",
    "tháng mấy thì đủ",
    "thang may thi du",
    "đủ mua",
    "du mua",
    "đủ tiền mua",
    "du tien mua",
    "khi nào đủ",
    "khi nao du",
    "how long until",
    "when will i reach",
    "when can i afford",
    "save for",
    "savings target",
]

_LEAK_KEYWORDS = [
    "rò rỉ",
    "ro ri",
    "lặp lại",
    "lap lai",
    "chi nhỏ lẻ",
    "lãng phí",
    "recurring",
    "leak",
    "leaks",
]

_FORECAST_KEYWORDS = [
    "tốc độ chi",
    "toc do chi",
    "dự báo",
    "du bao",
    "dự kiến cuối tháng",
    "cuối tháng sẽ",
    "vỡ hạn mức",
    "nguy cơ vượt",
    "burn rate",
    "run rate",
    "forecast",
    "projected",
]

_WEEKEND_KEYWORDS = ["cuối tuần", "cuoi tuan", "weekend", "weekends"]
_WEEKDAY_KEYWORDS = ["ngày thường", "ngay thuong", "trong tuần", "trong tuan", "ngày làm việc", "ngay lam viec", "weekday", "weekdays"]
_WEEKDAY_GROUP_PHRASES = [
    "những thứ nào",
    "nhung thu nao",
    "thứ nào trong tuần",
    "thu nao trong tuan",
    "thứ mấy trong tuần",
    "thu may trong tuan",
    "vào thứ mấy",
    "vao thu may",
    "vào những thứ nào",
    "vao nhung thu nao",
    "các thứ trong tuần",
    "cac thu trong tuan",
    "ngày nào trong tuần",
    "ngay nao trong tuan",
    "theo thứ",
    "theo thu",
    "tập trung vào thứ",
    "tap trung vao thu",
    "tập trung nhiều vào những thứ",
    "tap trung nhieu vao nhung thu",
    "tập trung nhiều vào thứ",
    "tap trung nhieu vao thu",
    "which day of the week",
    "days of the week",
    "day of week",
    "by weekday",
    "by day of week",
]

# Stopwords excluded from proper-name entity extraction
_PROPER_NAME_STOPWORDS = {
    "tháng", "thang", "quý", "quy", "năm", "nam", "tuần", "tuan", "ngày", "ngay",
    "hôm", "hom", "tôi", "toi", "mình", "minh", "bạn", "ban", "ăn", "an", "uống",
    "uong", "mua", "chi", "tiêu", "tieu", "tiền", "tien", "khoản", "khoan", "đồng",
    "vnđ", "vnd", "top", "goal", "goals", "food", "transport", "shopping", "utilities",
    "entertainment", "health", "subscriptions", "income", "transfer", "other",
    "laptop", "iphone", "macbook", "xe", "nhà", "nha", "điện", "nước", "phòng",
    "grab", "shopee", "lazada", "tiki", "highlands", "starbucks", "netflix", "spotify",
}


def _parse_vn_amount(raw_num: str, unit: Optional[str]) -> Optional[float]:
    """Parses Vietnamese/English monetary shorthand like '500k', '1.5tr', '20 triệu', '500.000'."""
    s = raw_num.strip()
    if not s:
        return None
    u = (unit or "").strip().lower()
    if u in ("k", "nghìn", "nghin", "ngàn", "ngan"):
        val = float(s.replace(",", "."))
        return val * 1_000.0
    if u in ("tr", "triệu", "trieu", "m", "million"):
        val = float(s.replace(",", "."))
        return val * 1_000_000.0
    if u in ("tỷ", "ty", "tỉ", "ti", "b", "billion"):
        val = float(s.replace(",", "."))
        return val * 1_000_000_000.0
    # Plain number with dot or comma thousand separators
    if re.match(r"^\d{1,3}(?:\.\d{3})+$", s):
        return float(s.replace(".", ""))
    if re.match(r"^\d{1,3}(?:,\d{3})+$", s):
        return float(s.replace(",", ""))
    try:
        return float(s.replace(",", "."))
    except ValueError:
        return None

_ENGLISH_MONTH_MAP: Dict[str, int] = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sept": 9,
    "sep": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}


def get_month_range(year: int, month: int) -> Tuple[datetime, datetime]:
    start_date = datetime(year, month, 1, 0, 0, 0)
    if month == 12:
        end_date = datetime(year + 1, 1, 1, 0, 0, 0) - timedelta(microseconds=1)
    else:
        end_date = datetime(year, month + 1, 1, 0, 0, 0) - timedelta(microseconds=1)
    return start_date, end_date


def _shift_months(year: int, month: int, delta_months: int) -> Tuple[int, int]:
    total = (year * 12 + (month - 1)) + delta_months
    return total // 12, (total % 12) + 1


def get_quarter_range(year: int, quarter: int) -> Tuple[datetime, datetime]:
    start_month = (quarter - 1) * 3 + 1
    end_month = start_month + 2
    start_date, _ = get_month_range(year, start_month)
    _, end_date = get_month_range(year, end_month)
    return start_date, end_date


def get_year_range(year: int) -> Tuple[datetime, datetime]:
    return (
        datetime(year, 1, 1, 0, 0, 0),
        datetime(year + 1, 1, 1, 0, 0, 0) - timedelta(microseconds=1),
    )


# Backward-compatible alias
_get_month_range = get_month_range


class VietnameseNormalizer:
    """
    Parses conversational Vietnamese (and bilingual English) queries to extract temporal bounds,
    spending categories, and analysis intents.
    """

    def __init__(
        self,
        reference_time: Optional[datetime] = None,
        taxonomy: str = "vietnamese",
        category_aliases: Optional[Dict[str, str]] = None,
    ):
        self._fixed_reference_time = reference_time
        self.taxonomy = taxonomy
        if category_aliases is not None:
            self.category_aliases = dict(category_aliases)
        elif taxonomy == "budgetbot":
            self.category_aliases = dict(BUDGETBOT_CATEGORY_ALIASES)
        elif taxonomy == "vietnamese":
            self.category_aliases = dict(CATEGORY_ALIASES)
        else:
            raise ValueError(f"Unknown taxonomy '{taxonomy}'. Expected 'vietnamese' or 'budgetbot'.")

    @property
    def reference_time(self) -> datetime:
        """Returns the fixed reference time if configured, otherwise the live local time (APP_TIMEZONE)."""
        return self._fixed_reference_time or now_local_naive()

    def parse_temporal_scopes_with_meta(
        self,
        query: str,
        now: Optional[datetime] = None,
    ) -> Tuple[List[TemporalScope], bool]:
        q = query.lower()
        q_ascii = strip_vietnamese_diacritics(query)
        ref = now or self.reference_time
        scopes: List[TemporalScope] = []

        def _add_scope(scope: TemporalScope) -> None:
            if not any(sc.period_key == scope.period_key for sc in scopes):
                scopes.append(scope)

        # 1. Multi-month rolling windows: "3 tháng gần nhất", "3 thang gan day", "last 3 months"
        multi_month_match = re.search(
            r"\b(\d{1,2})\s*thang\s*(?:gan nhat|gan day|vua qua|qua)\b", q_ascii
        )
        en_multi_month_match = re.search(r"\b(?:last|past)\s+(\d{1,2})\s+months?\b", q_ascii)
        active_multi_match = multi_month_match or en_multi_month_match
        matched_multi_month = False
        if active_multi_match:
            n_months = int(active_multi_match.group(1))
            if 2 <= n_months <= 24:
                matched_multi_month = True
                wants_breakdown = any(
                    kw in q_ascii
                    for kw in [
                        "so sanh",
                        "xu huong",
                        "tung thang",
                        "qua cac thang",
                        "compare",
                        "trend",
                        "monthly",
                        "by month",
                    ]
                )
                if wants_breakdown:
                    # Emit newest-to-oldest discrete monthly scopes for multi-period comparison
                    for offset in range(n_months):
                        y, m = _shift_months(ref.year, ref.month, -offset)
                        s, e = get_month_range(y, m)
                        _add_scope(
                            TemporalScope(
                                start_date=s,
                                end_date=e,
                                label=f"Tháng {m:02d}/{y}",
                                period_key=f"{y}-{m:02d}",
                            )
                        )
                else:
                    start_y, start_m = _shift_months(ref.year, ref.month, -(n_months - 1))
                    s, _ = get_month_range(start_y, start_m)
                    _, e = get_month_range(ref.year, ref.month)
                    _add_scope(
                        TemporalScope(
                            start_date=s,
                            end_date=e,
                            label=f"{n_months} tháng gần nhất ({start_m:02d}/{start_y} - {ref.month:02d}/{ref.year})",
                            period_key=f"LAST-{n_months}M",
                        )
                    )

        # 2. Explicit quarters: "quý 2/2026", "quy 1", "q2/2026"
        quarter_matches = re.findall(r"\b(?:quy|q)\s*([1-4])(?:[\/\-](\d{4}))?\b", q_ascii)
        for q_str, y_str in quarter_matches:
            q_num = int(q_str)
            year = int(y_str) if y_str else ref.year
            s, e = get_quarter_range(year, q_num)
            _add_scope(
                TemporalScope(
                    start_date=s,
                    end_date=e,
                    label=f"Quý {q_num}/{year}",
                    period_key=f"{year}-Q{q_num}",
                )
            )

        # Relative quarters: "quý này", "quý trước" (accent-insensitive)
        curr_q = (ref.month - 1) // 3 + 1
        if "quy nay" in q_ascii or "quy hien tai" in q_ascii or "this quarter" in q_ascii:
            s, e = get_quarter_range(ref.year, curr_q)
            _add_scope(
                TemporalScope(
                    start_date=s,
                    end_date=e,
                    label=f"Quý {curr_q}/{ref.year}",
                    period_key=f"{ref.year}-Q{curr_q}",
                )
            )
        if "quy truoc" in q_ascii or "quy vua roi" in q_ascii or "last quarter" in q_ascii or "previous quarter" in q_ascii:
            prev_q = 4 if curr_q == 1 else curr_q - 1
            prev_q_y = ref.year - 1 if curr_q == 1 else ref.year
            s, e = get_quarter_range(prev_q_y, prev_q)
            _add_scope(
                TemporalScope(
                    start_date=s,
                    end_date=e,
                    label=f"Quý {prev_q}/{prev_q_y}",
                    period_key=f"{prev_q_y}-Q{prev_q}",
                )
            )

        # 3. Explicit months: "tháng 5/2026", "thang 5", "t4", bare "2026-05", bare "05/2026", English month names
        has_weekday_abbrev_ctx = bool(
            re.search(r"\b(?:cuoi tuan|trong tuan|ngay thuong|thu\s*[2-7]|cn|chu nhat|t[2-6]\s*[-–]\s*t[2-7]|t7\s*[-–,/]?\s*cn)\b", q_ascii)
        )
        pattern_month_year = re.findall(r"\b(?:thang|t)\s*(\d{1,2})(?:[\/\-](\d{4}))?\b", q_ascii)
        if pattern_month_year:
            for m_str, y_str in pattern_month_year:
                month = int(m_str)
                if 1 <= month <= 12:
                    year = int(y_str) if y_str else ref.year
                    is_explicit_thang = f"thang {m_str}" in q_ascii or f"thang {month}" in q_ascii
                    is_t_shorthand = f"t{m_str}" in q_ascii and not is_explicit_thang
                    if is_t_shorthand and not y_str and 2 <= month <= 7 and has_weekday_abbrev_ctx:
                        continue
                    if is_explicit_thang or is_t_shorthand:
                        s, e = get_month_range(year, month)
                        _add_scope(
                            TemporalScope(
                                start_date=s,
                                end_date=e,
                                label=f"Tháng {month:02d}/{year}",
                                period_key=f"{year}-{month:02d}",
                            )
                        )

        # Mask full dates and quarter strings before matching bare YYYY-MM / MM/YYYY
        q_bare = re.sub(r"\b(?:quy|q)\s*[1-4](?:[\/\-]\d{4})?\b", " ", q_ascii)
        q_bare = re.sub(r"\b\d{1,2}[\/\-]\d{1,2}[\/\-]\d{4}\b", " ", q_bare)
        q_bare = re.sub(r"\b\d{4}[\/\-]\d{1,2}[\/\-]\d{1,2}\b", " ", q_bare)

        for y_str, m_str in re.findall(r"(?<!\d[\/\-])\b(\d{4})[\/\-](0?[1-9]|1[0-2])\b(?![\/\-]\d)", q_bare):
            yr, mo = int(y_str), int(m_str)
            if 1990 <= yr <= 2100:
                s, e = get_month_range(yr, mo)
                _add_scope(
                    TemporalScope(
                        start_date=s,
                        end_date=e,
                        label=f"Tháng {mo:02d}/{yr}",
                        period_key=f"{yr}-{mo:02d}",
                    )
                )

        for m_str, y_str in re.findall(r"(?<!\d[\/\-])\b(0?[1-9]|1[0-2])[\/\-](\d{4})\b(?![\/\-]\d)", q_bare):
            mo, yr = int(m_str), int(y_str)
            if 1990 <= yr <= 2100:
                s, e = get_month_range(yr, mo)
                _add_scope(
                    TemporalScope(
                        start_date=s,
                        end_date=e,
                        label=f"Tháng {mo:02d}/{yr}",
                        period_key=f"{yr}-{mo:02d}",
                    )
                )

        # English month names ("March 2026", "in April", "May 2026")
        # Require explicit preposition, year, or capitalized 'May' to avoid colliding with Vietnamese "may".
        en_month_pattern = (
            r"\b(?:(?P<prep>in|for|of|during|on|vs|versus|from|to)\s+)?"
            r"(?P<month>january|february|march|april|may|june|july|august|september|sept|october|november|december|"
            r"jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec)"
            r"(?:\s+(?P<year>\d{4}))?\b"
        )
        for m_obj in re.finditer(en_month_pattern, query, flags=re.IGNORECASE):
            raw_month = m_obj.group("month")
            prep = m_obj.group("prep")
            y_str = m_obj.group("year")
            if raw_month.lower() == "may" and not prep and not y_str and raw_month[0] != "M":
                continue
            if len(raw_month) == 3 and raw_month.lower() != "may" and not prep and not y_str:
                continue
            mo = _ENGLISH_MONTH_MAP[raw_month.lower()]
            yr = int(y_str) if y_str else ref.year
            s, e = get_month_range(yr, mo)
            _add_scope(
                TemporalScope(
                    start_date=s,
                    end_date=e,
                    label=f"Tháng {mo:02d}/{yr}",
                    period_key=f"{yr}-{mo:02d}",
                )
            )

        # 4. Relative month terms (accent-insensitive; skip "thang qua" if already consumed by "N thang qua")
        has_explicit_month_number = bool(pattern_month_year) or bool(re.search(r"\b(?:trong|cua)\s+thang\s+(?:truoc|vua|qua|\d)", q_ascii))
        if (
            "thang nay" in q_ascii
            or "thang hien tai" in q_ascii
            or "this month" in q_ascii
            or "current month" in q_ascii
            or (
                not scopes
                and not has_explicit_month_number
                and re.search(r"\b(?:trong|cua)\s+thang\b", q_ascii)
            )
        ):
            s, e = get_month_range(ref.year, ref.month)
            _add_scope(
                TemporalScope(
                    start_date=s,
                    end_date=e,
                    label=f"Tháng {ref.month:02d}/{ref.year}",
                    period_key=f"{ref.year}-{ref.month:02d}",
                )
            )

        has_prev_month = (
            "thang truoc" in q_ascii
            or "thang vua roi" in q_ascii
            or ("thang qua" in q_ascii and not matched_multi_month)
            or "last month" in q_ascii
            or "previous month" in q_ascii
        )
        if has_prev_month:
            prev_y, prev_m = _shift_months(ref.year, ref.month, -1)
            s, e = get_month_range(prev_y, prev_m)
            _add_scope(
                TemporalScope(
                    start_date=s,
                    end_date=e,
                    label=f"Tháng {prev_m:02d}/{prev_y}",
                    period_key=f"{prev_y}-{prev_m:02d}",
                )
            )

        # 5. Relative week terms (accent-insensitive)
        if "tuan nay" in q_ascii or "this week" in q_ascii or "current week" in q_ascii:
            start_of_week = ref - timedelta(days=ref.weekday())
            start_of_week = datetime(start_of_week.year, start_of_week.month, start_of_week.day, 0, 0, 0)
            end_of_week = start_of_week + timedelta(days=7) - timedelta(microseconds=1)
            _add_scope(
                TemporalScope(
                    start_date=start_of_week,
                    end_date=end_of_week,
                    label="Tuần này",
                    period_key=f"W-{ref.isocalendar()[1]}",
                )
            )

        if (
            "tuan truoc" in q_ascii
            or "tuan roi" in q_ascii
            or "tuan vua roi" in q_ascii
            or "last week" in q_ascii
            or "previous week" in q_ascii
        ):
            start_of_week = ref - timedelta(days=ref.weekday() + 7)
            start_of_week = datetime(start_of_week.year, start_of_week.month, start_of_week.day, 0, 0, 0)
            end_of_week = start_of_week + timedelta(days=7) - timedelta(microseconds=1)
            _add_scope(
                TemporalScope(
                    start_date=start_of_week,
                    end_date=end_of_week,
                    label="Tuần trước",
                    period_key="W-prev",
                )
            )

        # 6. Relative day terms: "hôm nay", "hôm qua", "today", "yesterday" (accent-insensitive)
        if "hom nay" in q_ascii or re.search(r"\btoday\b", q_ascii):
            day_start = datetime(ref.year, ref.month, ref.day, 0, 0, 0)
            day_end = day_start + timedelta(days=1) - timedelta(microseconds=1)
            _add_scope(
                TemporalScope(
                    start_date=day_start,
                    end_date=day_end,
                    label=f"Hôm nay ({ref.strftime('%d/%m/%Y')})",
                    period_key=ref.strftime("%Y-%m-%d"),
                )
            )

        if "hom qua" in q_ascii or re.search(r"\byesterday\b", q_ascii):
            yest = ref - timedelta(days=1)
            day_start = datetime(yest.year, yest.month, yest.day, 0, 0, 0)
            day_end = day_start + timedelta(days=1) - timedelta(microseconds=1)
            _add_scope(
                TemporalScope(
                    start_date=day_start,
                    end_date=day_end,
                    label=f"Hôm qua ({yest.strftime('%d/%m/%Y')})",
                    period_key=yest.strftime("%Y-%m-%d"),
                )
            )

        # 7. Yearly scopes (only if no narrower month/quarter/day scope already matched)
        if not scopes:
            if "nam nay" in q_ascii or "nam hien tai" in q_ascii or "this year" in q_ascii:
                s, e = get_year_range(ref.year)
                _add_scope(
                    TemporalScope(
                        start_date=s,
                        end_date=e,
                        label=f"Năm {ref.year}",
                        period_key=str(ref.year),
                    )
                )
            if "nam ngoai" in q_ascii or "nam truoc" in q_ascii or "last year" in q_ascii or "previous year" in q_ascii:
                s, e = get_year_range(ref.year - 1)
                _add_scope(
                    TemporalScope(
                        start_date=s,
                        end_date=e,
                        label=f"Năm {ref.year - 1}",
                        period_key=str(ref.year - 1),
                    )
                )
            for y_str in re.findall(r"\b(?:nam|in)\s+(\d{4})\b", q_ascii):
                yr = int(y_str)
                if 1990 <= yr <= 2100:
                    s, e = get_year_range(yr)
                    _add_scope(
                        TemporalScope(
                            start_date=s,
                            end_date=e,
                            label=f"Năm {yr}",
                            period_key=str(yr),
                        )
                    )

        # 8. Explicit all-time scope when no narrower scope matched
        if not scopes and any(
            kw in q_ascii
            for kw in (
                "all time",
                "all-time",
                "toan bo",
                "tat ca cac thang",
                "tu truoc den nay",
            )
        ):
            _add_scope(
                TemporalScope(
                    start_date=datetime(2000, 1, 1, 0, 0, 0),
                    end_date=datetime(2100, 12, 31, 23, 59, 59),
                    label="Toàn bộ thời gian",
                    period_key="ALL",
                )
            )

        has_explicit = bool(scopes)

        # Default fallback to current month if no temporal scope mentioned
        if not scopes:
            s, e = get_month_range(ref.year, ref.month)
            _add_scope(
                TemporalScope(
                    start_date=s,
                    end_date=e,
                    label=f"Tháng {ref.month:02d}/{ref.year}",
                    period_key=f"{ref.year}-{ref.month:02d}",
                )
            )

        return scopes, has_explicit

    def parse_temporal_scopes(
        self,
        query: str,
        now: Optional[datetime] = None,
    ) -> List[TemporalScope]:
        scopes, _ = self.parse_temporal_scopes_with_meta(query, now=now)
        return scopes

    def extract_categories_with_exclusions(self, query: str) -> Tuple[List[str], List[str]]:
        """Extracts (included_categories, excluded_categories), honoring VN/EN negation phrases."""
        q = unicodedata.normalize("NFC", query or "").lower()
        # Mask non-category phrases that contain category alias substrings (e.g., "danh sách" -> "sách",
        # "ngày thường" / "bất thường" / accented "thường" -> unaccented "thuong" = "thưởng"/Income)
        q_masked = re.sub(r"\bdanh\s+s[aá]ch\b", " ", q)
        q_masked = re.sub(
            r"\b(?:ng[aà]y\s+th[uư][oờơ]ng|b[aấ]t\s+th[uư][oờơ]ng|b[iì]nh\s+th[uư][oờơ]ng|"
            r"th[oô]ng\s+th[uư][oờơ]ng|th[uư][oờơ]ng\s+xuy[eê]n|th[uư][oờơ]ng\s+ng[aà]y|"
            r"th[uư][oờơ]ng\s+ni[eê]n|thường)\b",
            " ",
            q_masked,
        )
        q_ascii = strip_vietnamese_diacritics(q_masked)

        neg_preamble = (
            r"(?:^|\s)(?:khong\s+nam\s+trong|ko\s+nam\s+trong|k\s+nam\s+trong|"
            r"khong\s+thuoc|ko\s+thuoc|k\s+thuoc|"
            r"khong\s+phai|ko\s+phai|"
            r"ngoai\s+tru|ngoai|"
            r"tru\s+ra|tru|"
            r"khong|ko|"
            r"not\s+in|other\s+than|excluding|exclude|except|without)"
            r"(?:\s+(?:cac|nhung|the|muc|danh\s+muc|nhom|loai|category|categories))*\s*$"
        )

        included: List[str] = []
        excluded: List[str] = []
        for alias, canonical in self.category_aliases.items():
            alias_low = alias.lower()
            alias_ascii = strip_vietnamese_diacritics(alias_low)
            match_spans: List[Tuple[int, int]] = []
            for m in re.finditer(r"\b" + re.escape(alias_low) + r"\b", q_masked):
                match_spans.append((m.start(), m.end()))
            if not match_spans:
                if (
                    (" " in alias_ascii and len(alias_ascii) >= 5)
                    or len(alias_ascii) >= 4
                ) and alias_ascii not in ("sach", "nhau", "xang", "diem", "luot", "tien", "ngan", "tiet"):
                    for m in re.finditer(r"\b" + re.escape(alias_ascii) + r"\b", q_ascii):
                        match_spans.append((m.start(), m.end()))
            if not match_spans:
                continue

            # Determine if ANY match of this alias is immediately preceded by a negation preamble
            is_negated = False
            for start_idx, _end_idx in match_spans:
                # Inspect up to 50 chars before the match in normalized ASCII space
                prefix_raw = q_masked[max(0, start_idx - 55) : start_idx]
                prefix_ascii = strip_vietnamese_diacritics(prefix_raw)
                # Ensure prefix wasn't matched against q_ascii indices
                if len(q_ascii) == len(q_masked):
                    prefix_check = q_ascii[max(0, start_idx - 55) : start_idx]
                else:
                    prefix_check = prefix_ascii
                if re.search(neg_preamble, prefix_check):
                    is_negated = True
                    break

            if is_negated:
                if canonical not in excluded:
                    excluded.append(canonical)
            elif canonical not in included:
                included.append(canonical)

        included = [c for c in included if c not in excluded]
        return included, excluded

    def extract_categories(self, query: str) -> List[str]:
        included, _excluded = self.extract_categories_with_exclusions(query)
        return included

    def extract_list_intent(self, query: str, target_categories: List[str]) -> Tuple[bool, bool]:
        """Detects listing/counting queries and whether both expenses and income should be included."""
        q_ascii = strip_vietnamese_diacritics(query)
        list_regex_patterns = (
            r"\b(?:list|show|display|get)\b(?:\s+\w+){0,4}\s+\b(?:transactions?|expenses?|items?|records?|spending)\b",
            r"\ball\b(?:\s+\w+){0,3}\s+\b(?:transactions?|expenses?)\b",
            r"\b(?:how\s+many|number\s+of|count\s+of)\b(?:\s+\w+){0,3}\s+\b(?:transactions?|expenses?)\b",
            r"\b(?:liet\s+ke|danh\s+sach|hien\s+thi|xem\s+tat\s+ca)\b",
        )
        is_list = self._has_keyword(q_ascii, _LIST_QUERY_KEYWORDS) or any(
            re.search(pat, q_ascii) for pat in list_regex_patterns
        )
        if not is_list:
            return False, False
        if target_categories:
            return True, False
        only_expense = self._has_keyword(q_ascii, _EXPENSE_ONLY_LIST_CUES)
        only_income = self._has_keyword(q_ascii, _INCOME_ONLY_LIST_CUES)
        include_all = not (only_expense or only_income)
        return True, include_all

    @staticmethod
    def _has_keyword(q: str, keywords: List[str]) -> bool:
        for kw in keywords:
            if " " in kw or any(ord(ch) > 127 for ch in kw):
                if kw in q:
                    return True
            else:
                if re.search(r"\b" + re.escape(kw) + r"\b", q):
                    return True
        return False

    def extract_amount_range(self, query: str) -> Tuple[Optional[float], Optional[float]]:
        """Extracts optional (min_amount, max_amount) transaction filters from Vietnamese/English text."""
        q = query.lower()
        num_unit = r"(\d+(?:[.,]\d{3})*(?:[.,]\d+)?)\s*(k|nghìn|nghin|ngàn|ngan|tr|triệu|trieu|tỷ|ty|tỉ|ti|vnđ|vnd|đồng|đ|m)?"

        # 1. Range: "từ 100k đến 500k", "between 100k and 500k", "from 200k to 1tr"
        range_pat = (
            rf"(?:từ|tu|khoảng|khoang|between|from)\s+{num_unit}\s*(?:đến|den|tới|toi|and|to|-)\s*{num_unit}"
        )
        m_range = re.search(range_pat, q)
        if m_range:
            v1 = _parse_vn_amount(m_range.group(1), m_range.group(2))
            v2 = _parse_vn_amount(m_range.group(3), m_range.group(4))
            if v1 is not None and v2 is not None and max(v1, v2) >= 1000:
                return min(v1, v2), max(v1, v2)

        min_amt: Optional[float] = None
        max_amt: Optional[float] = None

        # 2. Lower bound: "trên 500k", "lớn hơn 500.000", "> 500k", ">= 1 triệu", "over 500k"
        min_pat = rf"(?:trên|tren|lớn hơn|lon hon|nhiều hơn|nhieu hon|từ|tu|>=|>|over|above|more than|at least)\s*{num_unit}(?:\s*trở lên|\s*tro len)?"
        for m in re.finditer(min_pat, q):
            prefix = m.group(0)
            # Avoid matching bare "từ" unless followed by "trở lên" or a unit
            if re.match(r"^(?:từ|tu)\b", prefix) and "trở lên" not in prefix and "tro len" not in prefix:
                continue
            val = _parse_vn_amount(m.group(1), m.group(2))
            if val is not None and val >= 1000:
                min_amt = val
                break

        # 3. Upper bound: "dưới 200k", "nhỏ hơn 200k", "< 200k", "<= 500k", "under 200k", "below 200k"
        max_pat = rf"(?:dưới|duoi|nhỏ hơn|nho hon|ít hơn|it hon|tối đa|toi da|<=|<|under|below|less than|at most)\s*{num_unit}"
        for m in re.finditer(max_pat, q):
            val = _parse_vn_amount(m.group(1), m.group(2))
            if val is not None and val >= 1000:
                max_amt = val
                break

        return min_amt, max_amt

    def extract_top_n(self, query: str) -> Optional[int]:
        """Extracts Top-N ranking limit (e.g. 'Top 5 khoản chi lớn nhất', '5 đơn đắt nhất')."""
        q = query.lower()
        patterns = [
            r"\btop\s*(\d{1,2})\b",
            r"\b(\d{1,2})\s*(?:khoản chi|khoan chi|giao dịch|giao dich|đơn hàng|don hang|đơn|don|hóa đơn|hoa don|khoản|khoan|chuyến|chuyen|mục|muc|items?|transactions?|expenses?|orders?)\s*(?:lớn nhất|lon nhat|đắt nhất|dat nhat|cao nhất|cao nhat|nhiều tiền nhất|nhiều nhất|nhieu nhat|largest|biggest|highest|most expensive)\b",
            r"\b(\d{1,2})\s*(?:largest|biggest|highest|most expensive)\s*(?:expenses?|transactions?|purchases?|orders?)\b",
        ]
        for pat in patterns:
            m = re.search(pat, q)
            if m:
                n = int(m.group(1))
                if 1 <= n <= 20:
                    return n
        return None

    def extract_weekday_group_intent(self, query: str) -> bool:
        """Detects queries asking for spending distribution across the 7 days of the week."""
        q = query.lower()
        q_ascii = strip_vietnamese_diacritics(q)
        return self._has_keyword(q, _WEEKDAY_GROUP_PHRASES) or self._has_keyword(q_ascii, _WEEKDAY_GROUP_PHRASES)

    def extract_weekdays(self, query: str) -> Optional[List[int]]:
        """
        Deterministically extracts specific Python weekday integers (0=Mon .. 6=Sun)
        from Vietnamese/English phrases while avoiding ordinals like 'lần thứ 2'.
        """
        q_ascii = strip_vietnamese_diacritics(query.lower())
        weekday_patterns: List[Tuple[str, int]] = [
            (r"(?<!lan\s)\bthu\s*(?:2|hai)\b|\bmonday\b", 0),
            (r"(?<!lan\s)\bthu\s*(?:3|ba)\b|\btuesday\b", 1),
            (r"(?<!lan\s)\bthu\s*(?:4|tu)\b|\bwednesday\b", 2),
            (r"(?<!lan\s)\bthu\s*(?:5|nam)\b|\bthursday\b", 3),
            (r"(?<!lan\s)\bthu\s*(?:6|sau)\b|\bfriday\b", 4),
            (r"(?<!lan\s)\bthu\s*(?:7|bay)\b|\bsaturday\b", 5),
            (r"\bchu\s+nhat\b|\bsunday\b", 6),
        ]
        found: List[int] = []
        for pat, wd in weekday_patterns:
            if re.search(pat, q_ascii) and wd not in found:
                found.append(wd)
        return found or None

    def extract_day_type(self, query: str, *, explicit_weekdays: Optional[List[int]] = None, is_weekday_group: bool = False) -> Optional[str]:
        """Detects weekend/weekday filter or weekend-vs-weekday comparison."""
        q = query.lower()
        has_weekend = self._has_keyword(q, _WEEKEND_KEYWORDS) or (
            bool(explicit_weekdays) and 5 in explicit_weekdays and 6 in explicit_weekdays
        )
        has_weekday = self._has_keyword(q, _WEEKDAY_KEYWORDS)
        if has_weekend and has_weekday:
            return "compare"
        if is_weekday_group:
            # Queries like 'những thứ nào trong tuần' ask for a 7-day breakdown, NOT Mon-Fri only
            return None
        if explicit_weekdays:
            return None
        if has_weekend:
            return "weekend"
        if has_weekday:
            return "weekday"
        return None

    def extract_advisor_signals(self, query: str) -> Tuple[Optional[str], Optional[float], bool]:
        """Detects advisor/what-if/goal/leak/forecast intents, cut percentage, and root-cause 'Why' flag."""
        q = query.lower()
        is_why = self._has_keyword(q, _WHY_KEYWORDS)

        cut_pct: Optional[float] = None
        m_pct = re.search(r"(\d+(?:[.,]\d+)?)\s*%", q)
        if m_pct:
            pct_val = float(m_pct.group(1).replace(",", "."))
            if 1.0 <= pct_val <= 100.0:
                cut_pct = pct_val
        elif "một nửa" in q or "mot nua" in q or "giảm nửa" in q or "cắt nửa" in q or "half" in q:
            cut_pct = 50.0

        advisor_intent: Optional[str] = None
        if self._has_keyword(q, _WHAT_IF_KEYWORDS):
            advisor_intent = "what_if"
            if cut_pct is None:
                cut_pct = 50.0
        elif self._has_keyword(q, _GOAL_KEYWORDS):
            advisor_intent = "goal"
        elif self._has_keyword(q, _LEAK_KEYWORDS):
            advisor_intent = "leak"
        elif self._has_keyword(q, _FORECAST_KEYWORDS):
            advisor_intent = "forecast"

        return advisor_intent, cut_pct, is_why

    def extract_keywords_and_concepts(
        self,
        query: str,
        target_categories: List[str],
    ) -> Tuple[List[str], List[str], bool]:
        """
        Extracts merchant/brand keywords, proper-name search entities, and fuzzy semantic concepts.
        Returns (search_keywords, semantic_concepts, use_keyword_filter).
        """
        q = query.lower()
        q_no_examples = re.split(r"\b(?:như|ví dụ|chẳng hạn|for example|such as)\b", q, maxsplit=1)[0]

        keywords: List[str] = []
        concepts: List[str] = []
        non_category_entities: List[str] = []

        def _add_kw(term: str) -> None:
            t = term.strip().lower()
            if t and t not in keywords:
                keywords.append(t)

        # 1. Explicit quoted terms ("..." or '...')
        for quoted in re.findall(r'["\']([^"\']{2,40})["\']', query):
            cleaned = quoted.strip()
            if cleaned:
                _add_kw(cleaned)
                non_category_entities.append(cleaned.lower())

        # 2. Proper-name / person entity patterns (e.g. "liên quan đến Minh", "chuyển cho Lan")
        person_patterns = [
            r"(?:liên quan đến|lien quan den|liên quan tới|gửi cho|gui cho|chuyển cho|chuyen cho|nhận từ|nhan tu|trả cho|tra cho|với bạn|cho bạn|cho anh|cho chị)\s+([A-ZÀ-ỸĐ][a-zà-ỹđ]+(?:\s+[A-ZÀ-ỸĐ][a-zà-ỹđ]+){0,2})",
            r"(?:related to|from|to)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,1})",
        ]
        for pat in person_patterns:
            for m in re.finditer(pat, query):
                candidate = m.group(1).strip()
                cand_low = candidate.lower()
                # Skip if it's a stopword, temporal phrase, or already a category/merchant
                first_tok = cand_low.split()[0]
                if (
                    cand_low not in _PROPER_NAME_STOPWORDS
                    and first_tok not in _PROPER_NAME_STOPWORDS
                    and len(candidate) >= 2
                ):
                    _add_kw(candidate)
                    non_category_entities.append(cand_low)

        # 3. Semantic concepts (e.g., "cà phê / trà sữa" -> coffee_tea)
        for concept_key, cfg in SEMANTIC_CONCEPTS.items():
            for trig in cfg["triggers"]:
                if self._has_keyword(q_no_examples, [trig]):
                    if concept_key not in concepts:
                        concepts.append(concept_key)
                    _add_kw(trig)
                    break

        # 4. Known merchants / brands (sort longest first so "grabfood" beats "grab")
        sorted_merchants = sorted(_KNOWN_MERCHANT_ALIASES.items(), key=lambda kv: len(kv[0]), reverse=True)
        matched_spans: List[Tuple[int, int]] = []
        for alias, canonical_kw in sorted_merchants:
            pat = r"\b" + re.escape(alias) + r"\b" if not any(ord(c) > 127 for c in alias) else re.escape(alias)
            for m in re.finditer(pat, q_no_examples):
                s_idx, e_idx = m.start(), m.end()
                if any(not (e_idx <= ms or s_idx >= me) for ms, me in matched_spans):
                    continue
                matched_spans.append((s_idx, e_idx))
                _add_kw(canonical_kw)

        # Decide whether SQL filtering should narrow down by keywords/concepts or keep full category totals.
        has_broad_category = self._has_keyword(q_no_examples, list(_BROAD_CATEGORY_TERMS))

        # Detect explicit union of a sub-keyword with its own broad category (e.g. 'đi cf và ăn uống', 'cà phê và đồ ăn')
        # vs narrowing prepositions (e.g. 'mua sắm trên Shopee', 'ăn uống ở Highlands').
        q_no_ex_ascii = strip_vietnamese_diacritics(q_no_examples)
        broad_ascii_terms = [strip_vietnamese_diacritics(b) for b in _BROAD_CATEGORY_TERMS]
        matched_broad_terms = [b for b in broad_ascii_terms if b and b in q_no_ex_ascii]
        has_broad_union_conjunction = False
        if matched_broad_terms and (keywords or concepts):
            for b_term in matched_broad_terms:
                if re.search(rf"\b(?:va|voi|cung|and)\s+{re.escape(b_term)}\b", q_no_ex_ascii) or re.search(
                    rf"\b{re.escape(b_term)}\s+(?:va|voi|cung|and)\b", q_no_ex_ascii
                ):
                    has_broad_union_conjunction = True
                    break

        # Check if multiple categories are requested and at least one is a broad category without a merchant/concept
        # Example: "Tháng 05/2026 tôi đi grab và ăn uống hết tổng cộng bao nhiêu tiền?"
        use_keyword_filter = False
        if non_category_entities:
            # Explicit person/entity (e.g. "Minh") ALWAYS filters
            use_keyword_filter = True
        elif has_broad_union_conjunction:
            # E.g. "đi cf và ăn uống" -> broad category (Food) already encompasses cf; do NOT narrow away other Food txns
            use_keyword_filter = False
        elif keywords or concepts:
            # If query mentions specific merchant(s)/concept(s):
            # - If NO broad category term was mentioned -> filter strictly (e.g. "đi Grab", "chi Shopee", "cà phê / trà sữa")
            # - If a single category + merchant was mentioned like "mua sắm trên Shopee" -> filter by Shopee
            # - If multiple categories AND a broad category term was mentioned (e.g. "đi grab và ăn uống") -> do NOT narrow away the broad category
            if not has_broad_category:
                use_keyword_filter = True
            elif len(target_categories) <= 1 and any(
                kw in _KNOWN_MERCHANT_ALIASES.values() for kw in keywords
            ) and not any(
                broad in q_no_examples
                for broad in ("tiền nhà", "tiền trọ", "hóa đơn", "điện nước", "y tế", "giải trí")
            ):
                # e.g., "mua sắm trên Shopee" or "mua sắm Shopee và Uniqlo"
                use_keyword_filter = True

        return keywords, concepts, use_keyword_filter

    def detect_intent(
        self,
        query: str,
        scopes: List[TemporalScope],
        *,
        day_type: Optional[str] = None,
        advisor_intent: Optional[str] = None,
        top_n: Optional[int] = None,
        is_list_query: bool = False,
    ) -> Tuple[str, bool]:
        """
        Intent precedence (first match wins):
        1. Two or more explicit periods, or an explicit comparison marker -> comparison
        2. Strong anomaly vocabulary ("bất thường", "đột biến", ...)       -> anomaly_check
        3. Any other comparative word ("tăng", "giảm", "hơn", ...)         -> comparison
        4. Superlatives ("lớn nhất", "cao nhất", ...)                      -> anomaly_check (or metric_lookup for Top-N)
        5. Metric vocabulary ("bao nhiêu", "tổng", ...)                    -> metric_lookup
        6. Otherwise                                                       -> semantic_search
        """
        q = query.lower()
        # Do not treat budget-cap comparisons, amount-range comparisons ("lớn hơn 500k"),
        # weekend-vs-weekday comparisons, or what-if cutbacks ("cắt giảm 50%") as multi-period MoM comparisons.
        q_cmp = re.sub(
            r"\b(?:so\s+với|so|với|hơn|compared?\s+to|vs\.?|versus)\s+"
            r"(?:hạn\s+mức|ngân\s+sách|ban\s+đầu|ban\s+dau|lúc\s+đầu|luc\s+dau|"
            r"kế\s+hoạch|ke\s+hoach|mục\s+tiêu|muc\s+tieu|dự\s+kiến|du\s+kien|"
            r"cap|budget|limit|initial|original|plan|goal|target)\b",
            " ",
            q,
        )
        q_cmp = re.sub(
            r"\b(?:lớn\s+hơn|nhỏ\s+hơn|nhiều\s+hơn|ít\s+hơn|cao\s+hơn|thấp\s+hơn)\s+\d+(?:[.,]\d+)*\s*(?:k|nghìn|tr|triệu|vnđ|vnd|đ)?\b",
            " ",
            q_cmp,
        )
        q_cmp = re.sub(r"\b(?:cắt\s+giảm|nếu\s+giảm|giảm\s+bớt)\b", " ", q_cmp)

        if day_type == "compare" and len(scopes) <= 1:
            return "metric_lookup", False

        if advisor_intent in ("what_if", "goal", "forecast", "leak") and len(scopes) <= 1:
            if not self._has_keyword(q_cmp, _EXPLICIT_COMPARISON_KEYWORDS):
                return "general_advice", False

        if len(scopes) > 1 or self._has_keyword(q_cmp, _EXPLICIT_COMPARISON_KEYWORDS) or re.search(r"\bvs\.?\b", q_cmp):
            return "comparison", True

        if self._has_keyword(q, _STRONG_ANOMALY_KEYWORDS):
            return "anomaly_check", False

        if self._has_keyword(q_cmp, _COMPARATIVE_KEYWORDS):
            return "comparison", True

        if top_n is not None or is_list_query:
            return "metric_lookup", False

        if self._has_keyword(q, _SUPERLATIVE_KEYWORDS):
            return "anomaly_check", False

        q_ascii = strip_vietnamese_diacritics(q)
        if self._has_keyword(q, _METRIC_KEYWORDS) or self._has_keyword(q_ascii, _METRIC_KEYWORDS):
            return "metric_lookup", False

        return "semantic_search", False

    def normalize(self, query: str) -> NormalizedQuery:
        query = unicodedata.normalize("NFC", query or "")
        now = self.reference_time
        scopes, has_explicit = self.parse_temporal_scopes_with_meta(query, now=now)
        categories, excluded_categories = self.extract_categories_with_exclusions(query)
        min_amount, max_amount = self.extract_amount_range(query)
        top_n = self.extract_top_n(query)
        is_weekday_group = self.extract_weekday_group_intent(query)
        explicit_weekdays = self.extract_weekdays(query)
        day_type = self.extract_day_type(
            query,
            explicit_weekdays=explicit_weekdays,
            is_weekday_group=is_weekday_group,
        )
        if day_type == "compare":
            explicit_weekdays = None
        group_by = "weekday" if is_weekday_group and day_type != "compare" else None
        advisor_intent, what_if_cut_pct, is_why_query = self.extract_advisor_signals(query)
        search_keywords, semantic_concepts, use_keyword_filter = self.extract_keywords_and_concepts(
            query, categories
        )
        is_list_query, include_all_types = self.extract_list_intent(query, categories)

        intent, is_comparative = self.detect_intent(
            query,
            scopes,
            day_type=day_type,
            advisor_intent=advisor_intent,
            top_n=top_n,
            is_list_query=is_list_query,
        )
        if group_by == "weekday" and not is_comparative:
            intent = "metric_lookup"

        # If comparative but only 1 scope parsed, pair with the matching preceding granularity
        if is_comparative and len(scopes) == 1:
            sole = scopes[0]
            pk = str(sole.period_key or "")
            if pk.startswith("W-"):
                prev_start = sole.start_date - timedelta(days=7)
                prev_end = sole.end_date - timedelta(days=7)
                scopes.append(
                    TemporalScope(
                        start_date=prev_start,
                        end_date=prev_end,
                        label="Tuần trước",
                        period_key="W-prev" if pk != "W-prev" else "W-prev2",
                    )
                )
            elif re.match(r"^(\d{4})-Q([1-4])$", pk):
                m_q = re.match(r"^(\d{4})-Q([1-4])$", pk)
                assert m_q is not None
                qy, qq = int(m_q.group(1)), int(m_q.group(2))
                pq_y, pq_q = (qy - 1, 4) if qq == 1 else (qy, qq - 1)
                ps, pe = get_quarter_range(pq_y, pq_q)
                scopes.append(
                    TemporalScope(
                        start_date=ps,
                        end_date=pe,
                        label=f"Quý {pq_q}/{pq_y}",
                        period_key=f"{pq_y}-Q{pq_q}",
                    )
                )
            elif len(pk) == 4 and pk.isdigit():
                py = int(pk) - 1
                ps, pe = get_year_range(py)
                scopes.append(
                    TemporalScope(
                        start_date=ps,
                        end_date=pe,
                        label=f"Năm {py}",
                        period_key=str(py),
                    )
                )
            else:
                curr_s, curr_e = get_month_range(now.year, now.month)
                curr_scope = TemporalScope(
                    start_date=curr_s,
                    end_date=curr_e,
                    label=f"Tháng {now.month:02d}/{now.year}",
                    period_key=f"{now.year}-{now.month:02d}",
                )
                if sole.period_key != curr_scope.period_key:
                    scopes.insert(0, curr_scope)
                else:
                    prev_y, prev_m = _shift_months(now.year, now.month, -1)
                    prev_s, prev_e = get_month_range(prev_y, prev_m)
                    scopes.append(
                        TemporalScope(
                            start_date=prev_s,
                            end_date=prev_e,
                            label=f"Tháng {prev_m:02d}/{prev_y}",
                            period_key=f"{prev_y}-{prev_m:02d}",
                        )
                    )

        return NormalizedQuery(
            original_query=query,
            intent=intent,  # type: ignore
            is_comparative=is_comparative,
            temporal_scopes=scopes,
            has_explicit_temporal_scope=has_explicit,
            target_categories=categories,
            excluded_categories=excluded_categories,
            search_keywords=search_keywords,
            semantic_concepts=semantic_concepts,
            min_amount=min_amount,
            max_amount=max_amount,
            top_n=top_n,
            day_type=day_type,  # type: ignore
            advisor_intent=advisor_intent,  # type: ignore
            is_why_query=is_why_query,
            what_if_cut_pct=what_if_cut_pct,
            use_keyword_filter=use_keyword_filter,
            is_list_query=is_list_query,
            include_all_types=include_all_types,
            weekdays=explicit_weekdays,
            group_by=group_by,
        )
