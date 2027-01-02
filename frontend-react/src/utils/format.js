export const formatCurrency = (value) => {
  if (value === null || value === undefined || value === '') return '0đ';
  const num = Number(value);
  if (!Number.isFinite(num)) return '0đ';
  // Use vi-VN to format with dot as thousands separator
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

export const formatApiError = (err, fallback = 'An error occurred') => {
  const data = err?.response?.data;
  const detail = data?.detail;
  if (typeof detail === 'string' && detail.trim()) {
    return detail.trim();
  }
  if (Array.isArray(detail) && detail.length > 0) {
    const parts = detail
      .map((item) => {
        if (typeof item === 'string') return item;
        const field = Array.isArray(item?.loc)
          ? item.loc.filter((p) => p !== 'body').join('.')
          : '';
        const msg = item?.msg || JSON.stringify(item);
        return field ? `${field}: ${msg}` : msg;
      })
      .filter(Boolean);
    if (parts.length > 0) return parts.join('; ');
  }
  if (typeof data?.error === 'string' && data.error.trim()) return data.error.trim();
  if (typeof data?.message === 'string' && data.message.trim()) return data.message.trim();
  if (typeof err?.message === 'string' && err.message.trim()) return err.message.trim();
  return fallback;
};
