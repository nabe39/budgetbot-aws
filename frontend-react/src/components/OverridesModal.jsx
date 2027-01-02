import React, { useEffect, useState, useCallback } from 'react';
import apiClient from '../api/client';
import { formatApiError } from '../utils/format';
import { useLanguage } from '../context/LanguageContext';

export default function OverridesModal({ open, onClose }) {
  const { language, getCategoryName } = useLanguage();
  const [overrides, setOverrides] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [deletingId, setDeletingId] = useState(null);

  const loadOverrides = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const res = await apiClient.get('/nlp/overrides');
      setOverrides(Array.isArray(res.data?.overrides) ? res.data.overrides : []);
    } catch (err) {
      setError(formatApiError(err, language === 'vi' ? 'Không tải được quy tắc' : 'Failed to load rules'));
    } finally {
      setLoading(false);
    }
  }, [language]);

  useEffect(() => {
    if (open) {
      loadOverrides();
    }
  }, [open, loadOverrides]);

  const handleDelete = async (id) => {
    setDeletingId(id);
    try {
      await apiClient.delete(`/nlp/overrides/${encodeURIComponent(id)}`);
      setOverrides((prev) => prev.filter((item) => item.id !== id));
    } catch (err) {
      setError(formatApiError(err, language === 'vi' ? 'Không xóa được quy tắc' : 'Failed to delete rule'));
    } finally {
      setDeletingId(null);
    }
  };

  if (!open) return null;

  return (
    <div className="txn-modal-overlay" onClick={onClose}>
      <div
        className="txn-modal-card"
        style={{ maxWidth: '580px' }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="txn-modal-header">
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.65rem' }}>
            <div className="txn-modal-icon">
              <i className="fa-solid fa-wand-magic-sparkles"></i>
            </div>
            <div>
              <h3 style={{ margin: 0, fontSize: '1.08rem', fontWeight: 700 }}>
                {language === 'vi' ? 'Quy tắc phân loại đã học' : 'Learned Category Rules'}
              </h3>
              <p style={{ margin: 0, fontSize: '0.8rem', color: 'var(--text-muted)' }}>
                {language === 'vi'
                  ? 'Các ghi nhớ cá nhân từ những lần bạn sửa danh mục giao dịch.'
                  : 'Personal memory learned from your manual category corrections.'}
              </p>
            </div>
          </div>
          <button type="button" className="txn-modal-close" onClick={onClose}>
            <i className="fa-solid fa-xmark"></i>
          </button>
        </div>

        {error && (
          <div style={{ color: 'var(--error)', fontSize: '0.84rem', marginBottom: '0.75rem' }}>
            {error}
          </div>
        )}

        {loading ? (
          <div style={{ textAlign: 'center', padding: '1.5rem', color: 'var(--text-muted)' }}>
            {language === 'vi' ? 'Đang tải...' : 'Loading...'}
          </div>
        ) : overrides.length === 0 ? (
          <div style={{ textAlign: 'center', padding: '1.5rem', color: 'var(--text-muted)', fontSize: '0.88rem' }}>
            {language === 'vi'
              ? 'Chưa có quy tắc cá nhân nào được lưu.'
              : 'No personal category rules saved yet.'}
          </div>
        ) : (
          <div style={{ maxHeight: '340px', overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
            {overrides.map((item) => (
              <div
                key={item.id}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: '0.75rem',
                  padding: '0.65rem 0.85rem',
                  border: '1px solid var(--border-color, #e6e6e2)',
                  borderRadius: '10px',
                  background: '#fafaf8',
                }}
              >
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div style={{ fontWeight: 600, fontSize: '0.88rem', color: 'var(--text-main)' }}>
                    {item.raw_description || item.normalized_desc}
                  </div>
                  <div style={{ fontSize: '0.78rem', color: 'var(--text-muted)', marginTop: '2px' }}>
                    → <strong style={{ color: 'var(--primary)' }}>{getCategoryName(item.corrected_category || item.category)}</strong>
                    {item.hit_count ? ` · ${item.hit_count}×` : ''}
                  </div>
                </div>
                <button
                  type="button"
                  className="btn-outline"
                  disabled={deletingId === item.id}
                  onClick={() => handleDelete(item.id)}
                  style={{ padding: '0.35rem 0.65rem', fontSize: '0.76rem', color: 'var(--error)' }}
                >
                  <i className="fa-solid fa-trash-can"></i>
                </button>
              </div>
            ))}
          </div>
        )}

        <div className="txn-modal-actions" style={{ marginTop: '1rem' }}>
          <button type="button" className="btn-outline" onClick={onClose}>
            {language === 'vi' ? 'Đóng' : 'Close'}
          </button>
        </div>
      </div>
    </div>
  );
}
