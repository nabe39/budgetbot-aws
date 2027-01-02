let activeErrorLanguage = 'vi';

export const setErrorLanguage = (lang) => {
  if (lang === 'vi' || lang === 'en') {
    activeErrorLanguage = lang;
  }
};

export const formatCurrency = (value) => {
  if (value === null || value === undefined || value === '') {
    return '0đ';
  }
  const num = Number(value);
  if (!Number.isFinite(num)) {
    return '0đ';
  }
  return new Intl.NumberFormat('vi-VN').format(Math.round(num)) + 'đ';
};

export const formatShortVND = (value) => {
  const num = Number(value);
  if (!Number.isFinite(num) || Math.abs(num) < 1) return '0đ';
  const abs = Math.abs(num);
  if (abs >= 999_950_000) {
    return (num / 1_000_000_000).toFixed(1).replace(/\.0$/, '') + 'B';
  }
  if (abs >= 999_500) {
    return (num / 1_000_000).toFixed(1).replace(/\.0$/, '') + 'M';
  }
  if (abs >= 1_000) {
    return (num / 1_000).toFixed(0) + 'k';
  }
  return String(Math.round(num)) + 'đ';
};

/**
 * Parse Vietnamese monetary input (VND) safely even when users enter '.' or ',' as thousands separators.
 * Examples: "50.000" -> 50000, "5.000.000" -> 5000000, "50,000" -> 50000, "1.250.000,50" -> 1250000.5
 */
export const parseVndInput = (rawValue) => {
  if (typeof rawValue === 'number') {
    return Number.isFinite(rawValue) ? rawValue : NaN;
  }
  const s = String(rawValue || '').trim().replace(/\s+/g, '');
  if (!s) return NaN;
  const cleaned = s.replace(/[^\d.,-]/g, '');
  if (!cleaned || cleaned === '-') return NaN;
  const isNeg = cleaned.startsWith('-');
  let unsigned = isNeg ? cleaned.slice(1) : cleaned;
  if (!unsigned) return NaN;

  if (unsigned.includes('.') && unsigned.includes(',')) {
    if (unsigned.lastIndexOf(',') > unsigned.lastIndexOf('.')) {
      unsigned = unsigned.replace(/\./g, '').replace(',', '.');
    } else {
      unsigned = unsigned.replace(/,/g, '');
    }
  } else if (unsigned.includes('.')) {
    const parts = unsigned.split('.');
    if (parts.length > 2 || (parts.length === 2 && parts[1].length === 3)) {
      unsigned = unsigned.replace(/\./g, '');
    }
  } else if (unsigned.includes(',')) {
    const parts = unsigned.split(',');
    if (parts.length > 2 || (parts.length === 2 && parts[1].length === 3)) {
      unsigned = unsigned.replace(/,/g, '');
    } else {
      unsigned = unsigned.replace(',', '.');
    }
  }

  const parsed = Number(unsigned);
  if (!Number.isFinite(parsed)) return NaN;
  return isNeg ? -parsed : parsed;
};

const FIELD_LABELS_VI = {
  username: 'Tên đăng nhập',
  password: 'Mật khẩu',
  full_name: 'Họ và tên',
  date: 'Ngày giao dịch',
  description: 'Mô tả',
  amount: 'Số tiền',
  category: 'Danh mục',
  name: 'Tên mục tiêu',
  target_amount: 'Số tiền mục tiêu',
  target_months: 'Số tháng mục tiêu',
  item_name: 'Tên khoản mua sắm',
  installments: 'Số kỳ trả góp',
  message: 'Nội dung tin nhắn',
  month: 'Tháng',
  year: 'Năm',
};

const ERROR_PATTERNS_VI = [
  [/^invalid credentials$/i, 'Tên đăng nhập hoặc mật khẩu không đúng'],
  [/^username already taken$/i, 'Tên đăng nhập đã tồn tại, vui lòng chọn tên khác'],
  [/^account is deactivated$/i, 'Tài khoản đã bị vô hiệu hóa'],
  [/^user account no longer exists$/i, 'Tài khoản không còn tồn tại, vui lòng đăng nhập lại'],
  [/^user not found$/i, 'Không tìm thấy tài khoản'],
  [/^(token expired|invalid token|missing or invalid authorization header|token payload missing sub claim)$/i, 'Phiên đăng nhập đã hết hạn, vui lòng đăng nhập lại'],
  [/^full name cannot be empty$/i, 'Họ và tên không được để trống'],
  [/^full name cannot exceed 255 characters$/i, 'Họ và tên không được vượt quá 255 ký tự'],
  [/^username cannot be empty$/i, 'Tên đăng nhập không được để trống'],
  [/^username cannot exceed 100 characters$/i, 'Tên đăng nhập không được vượt quá 100 ký tự'],
  [/^password cannot be empty$/i, 'Mật khẩu không được để trống'],
  [/^password must be at least 6 characters$/i, 'Mật khẩu phải có ít nhất 6 ký tự'],
  [/^password cannot exceed 72 bytes$/i, 'Mật khẩu không được vượt quá 72 ký tự'],
  [/^transaction not found$/i, 'Không tìm thấy giao dịch'],
  [/^goal not found$/i, 'Không tìm thấy mục tiêu tiết kiệm'],
  [/^override not found$/i, 'Không tìm thấy quy tắc phân loại'],
  [/^no fields to update$/i, 'Không có thông tin nào cần cập nhật'],
  [/^transaction description cannot be empty$/i, 'Mô tả giao dịch không được để trống'],
  [/^transaction description cannot exceed 500 characters$/i, 'Mô tả giao dịch không được vượt quá 500 ký tự'],
  [/^goal name cannot be empty$/i, 'Tên mục tiêu không được để trống'],
  [/^item name cannot be empty$/i, 'Tên khoản mua sắm không được để trống'],
  [/^message cannot be empty$/i, 'Nội dung tin nhắn không được để trống'],
  [/^message cannot exceed 4000 characters$/i, 'Nội dung tin nhắn không được vượt quá 4.000 ký tự'],
  [/^date must be a valid calendar date in yyyy-mm-dd format$/i, 'Ngày giao dịch không hợp lệ (định dạng YYYY-MM-DD)'],
  [/^invalid month format/i, 'Định dạng tháng không hợp lệ (YYYY-MM)'],
  [/^invalid year format/i, 'Định dạng năm không hợp lệ (YYYY)'],
  [/^budget cap category must be a valid expense category/i, 'Danh mục hạn mức phải là danh mục chi tiêu hợp lệ (không áp dụng cho Thu nhập/Chuyển khoản)'],
  [/^simulated purchase category must be a valid expense category/i, 'Danh mục mua sắm dự kiến không hợp lệ'],
  [/^unsupported category:/i, 'Danh mục không hợp lệ'],
  [/^amount must be a finite non-zero number/i, 'Số tiền phải khác 0 và nằm trong giới hạn hợp lệ'],
  [/^(amount must be a finite number between 0 and|budget cap amount must be greater than 0)/i, 'Số tiền phải lớn hơn 0 và hợp lệ'],
  [/^empty file$/i, 'Tệp tải lên đang trống'],
  [/^no files provided$/i, 'Vui lòng chọn ít nhất một tệp'],
  [/^rag service is disabled$/i, 'Dịch vụ hỏi đáp AI đang tạm tắt'],
  [/^network error$/i, 'Không thể kết nối máy chủ, vui lòng kiểm tra lại mạng'],
  [/^timeout of \d+ms exceeded$/i, 'Yêu cầu quá thời gian chờ, vui lòng thử lại'],
  [/^login failed\.?( check api connection\.?)?$/i, 'Đăng nhập thất bại. Vui lòng kiểm tra thông tin hoặc kết nối máy chủ.'],
  [/^registration failed\.?$/i, 'Đăng ký thất bại. Vui lòng thử lại.'],
  [/^upload failed$/i, 'Tải tệp lên thất bại'],
  [/^an error occurred$/i, 'Đã xảy ra lỗi, vui lòng thử lại'],
];

const translateSingleErrorVi = (raw) => {
  const cleaned = String(raw || '').trim().replace(/^Value error,\s*/i, '');
  if (!cleaned) return '';

  for (const [pattern, viMsg] of ERROR_PATTERNS_VI) {
    if (pattern.test(cleaned)) return viMsg;
  }

  let m = cleaned.match(/^Input should be greater than (\d+(?:\.\d+)?)$/i);
  if (m) return `phải lớn hơn ${m[1]}`;

  m = cleaned.match(/^Input should be greater than or equal to (\d+(?:\.\d+)?)$/i);
  if (m) return `tối thiểu là ${m[1]}`;

  m = cleaned.match(/^Input should be less than or equal to (\d+(?:\.\d+)?)$/i);
  if (m) return `tối đa là ${m[1]}`;

  m = cleaned.match(/^String should have at least (\d+) characters?$/i);
  if (m) return `cần tối thiểu ${m[1]} ký tự`;

  m = cleaned.match(/^String should have at most (\d+) characters?$/i);
  if (m) return `không được vượt quá ${m[1]} ký tự`;

  if (/^Field required$/i.test(cleaned)) return 'không được để trống';
  if (/^Input should be a valid (number|integer|float)/i.test(cleaned)) return 'phải là số hợp lệ';
  if (/^Input should be a valid string/i.test(cleaned)) return 'phải là chuỗi ký tự hợp lệ';

  return cleaned;
};

export const formatApiError = (err, fallback = 'An error occurred', explicitLang = null) => {
  const lang = explicitLang === 'vi' || explicitLang === 'en' ? explicitLang : activeErrorLanguage;
  const isVi = lang === 'vi';
  const localize = (msg) => (isVi ? translateSingleErrorVi(msg) : String(msg || '').replace(/^Value error,\s*/i, ''));

  const data = err?.response?.data;
  const detail = data?.detail;
  if (typeof detail === 'string' && detail.trim()) {
    return localize(detail.trim());
  }
  if (Array.isArray(detail) && detail.length > 0) {
    const parts = detail
      .map((item) => {
        if (typeof item === 'string') return localize(item);
        const rawField = Array.isArray(item?.loc)
          ? item.loc.filter((p) => p !== 'body').join('.')
          : '';
        const rawMsg = item?.msg || JSON.stringify(item);
        const translatedMsg = localize(rawMsg);
        if (!rawField) return translatedMsg;
        if (isVi) {
          const isCompleteSentence =
            /^[A-ZÀÁÂÃÈÉÊÌÍÒÓÔÕÙÚĂĐĨŨƠƯẠ-Ỹ]/.test(translatedMsg);
          if (isCompleteSentence) return translatedMsg;
          const baseKey = rawField.split('.').pop();
          const fieldLabel = FIELD_LABELS_VI[baseKey] || rawField;
          return `${fieldLabel} ${translatedMsg}`;
        }
        return `${rawField}: ${translatedMsg}`;
      })
      .filter(Boolean);
    if (parts.length > 0) return parts.join('; ');
  }
  if (typeof data?.error === 'string' && data.error.trim()) return localize(data.error.trim());
  if (typeof data?.message === 'string' && data.message.trim()) return localize(data.message.trim());
  if (typeof err?.message === 'string' && err.message.trim()) return localize(err.message.trim());
  return localize(fallback);
};
