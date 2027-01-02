import React, { useState, useMemo, useEffect } from 'react';
import { useUpload } from '../context/UploadContext';
import apiClient from '../api/client';
import { formatCurrency, formatApiError } from '../utils/format';
import { useNavigate } from 'react-router-dom';
import { useLanguage } from '../context/LanguageContext';
import GlassSelect from './GlassSelect';
import './ReviewModal.css';

const STANDARD_CATEGORIES = [
  'Food',
  'Transport',
  'Shopping',
  'Utilities',
  'Entertainment',
  'Health',
  'Subscriptions',
  'Income',
  'Transfer',
  'Other',
];

const EXPENSE_CATEGORIES = new Set([
  'Food',
  'Transport',
  'Shopping',
  'Utilities',
  'Entertainment',
  'Health',
  'Subscriptions',
]);

function formatAmountDigits(value) {
  const num = Number(value);
  if (!Number.isFinite(num) || num === 0) return '';
  return Math.round(Math.abs(num)).toLocaleString('vi-VN');
}

function ReviewModal() {
  const { reviewTransactions, setReviewTransactions, markJobsReviewed, triggerRefresh } = useUpload();
  const { t, getCategoryName, getConfidenceLabel } = useLanguage();
  const [activeTab, setActiveTab] = useState('all'); // 'all' | 'attention' | 'high'
  const [saving, setSaving] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [selectedPreviewUrl, setSelectedPreviewUrl] = useState(null);
  const [zoomedImageUrl, setZoomedImageUrl] = useState(null);
  const navigate = useNavigate();

  // All Hooks MUST stay above any conditional return
  const attentionCount = useMemo(() => {
    if (!Array.isArray(reviewTransactions)) return 0;
    return reviewTransactions.filter(item => (item.confidence || '').toLowerCase() !== 'high').length;
  }, [reviewTransactions]);

  const highCount = useMemo(() => {
    if (!Array.isArray(reviewTransactions)) return 0;
    return reviewTransactions.filter(item => (item.confidence || '').toLowerCase() === 'high').length;
  }, [reviewTransactions]);

  const uniquePreviews = useMemo(() => {
    if (!Array.isArray(reviewTransactions)) return [];
    const seen = new Set();
    const list = [];
    for (const item of reviewTransactions) {
      if (item.previewUrl && !seen.has(item.previewUrl)) {
        seen.add(item.previewUrl);
        list.push({
          url: item.previewUrl,
          filename: item.sourceFile || item.source_file || t('review.receipt_preview'),
        });
      }
    }
    return list;
  }, [reviewTransactions, t]);

  const hasImagePreview = uniquePreviews.length > 0;
  const activePreview = useMemo(() => {
    if (!hasImagePreview) return null;
    return uniquePreviews.find(p => p.url === selectedPreviewUrl) || uniquePreviews[0];
  }, [hasImagePreview, uniquePreviews, selectedPreviewUrl]);

  useEffect(() => {
    if (!hasImagePreview) {
      setSelectedPreviewUrl(null);
      setZoomedImageUrl(null);
      return;
    }
    if (!selectedPreviewUrl || !uniquePreviews.some(p => p.url === selectedPreviewUrl)) {
      setSelectedPreviewUrl(uniquePreviews[0].url);
    }
  }, [hasImagePreview, uniquePreviews, selectedPreviewUrl]);

  useEffect(() => {
    if (!zoomedImageUrl) return undefined;
    const onKeyDown = (e) => {
      if (e.key === 'Escape') setZoomedImageUrl(null);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [zoomedImageUrl]);

  const summary = useMemo(() => {
    let inc = 0;
    let exp = 0;
    if (Array.isArray(reviewTransactions)) {
      for (const item of reviewTransactions) {
        const amt = Number(item.amount) || 0;
        const isPos =
          typeof item._isPositive === 'boolean'
            ? item._isPositive
            : item.category === 'Income' || amt > 0;
        if (isPos) {
          inc += Math.abs(amt);
        } else {
          exp += Math.abs(amt);
        }
      }
    }
    return {
      income: inc,
      expense: exp,
      net: inc - exp,
    };
  }, [reviewTransactions]);

  const visibleTransactions = useMemo(() => {
    if (!Array.isArray(reviewTransactions)) return [];
    return reviewTransactions
      .map((item, originalIndex) => ({ ...item, originalIndex }))
      .filter((item) => {
        if (reviewTransactions.length <= 1) return true;
        const conf = (item.confidence || '').toLowerCase();
        if (activeTab === 'attention') return conf !== 'high';
        if (activeTab === 'high') return conf === 'high';
        return true;
      });
  }, [reviewTransactions, activeTab]);

  const updateRow = (originalIndex, patchFn) => {
    setReviewTransactions((prev) => {
      const updated = [...prev];
      if (!updated[originalIndex]) return prev;
      updated[originalIndex] = patchFn(updated[originalIndex]);
      return updated;
    });
  };

  const handleReviewCategoryChange = (originalIndex, newCat) => {
    updateRow(originalIndex, (prevItem) => {
      const prevPositive =
        typeof prevItem._isPositive === 'boolean'
          ? prevItem._isPositive
          : prevItem.category === 'Income' || Number(prevItem.amount) > 0;
      const item = {
        ...prevItem,
        originalCategory: prevItem.originalCategory ?? prevItem.category,
        category: newCat,
        is_refund: false,
      };
      if (newCat === 'Income') {
        item.amount = Math.abs(Number(item.amount) || 0);
        item._isPositive = true;
      } else if (EXPENSE_CATEGORIES.has(newCat)) {
        item.amount = -Math.abs(Number(item.amount) || 0);
        item._isPositive = false;
      } else {
        item._isPositive = prevPositive;
      }
      return item;
    });
  };

  const handleToggleSign = (originalIndex) => {
    updateRow(originalIndex, (prevItem) => {
      const absAmt = Math.abs(Number(prevItem.amount) || 0);
      const currentlyPositive =
        typeof prevItem._isPositive === 'boolean'
          ? prevItem._isPositive
          : prevItem.category === 'Income' || Number(prevItem.amount) > 0;
      const nextPositive = !currentlyPositive;
      let nextCategory = prevItem.category;
      if (nextPositive && EXPENSE_CATEGORIES.has(prevItem.category)) {
        nextCategory = 'Income';
      } else if (!nextPositive && prevItem.category === 'Income') {
        nextCategory = 'Other';
      }
      return {
        ...prevItem,
        originalCategory: prevItem.originalCategory ?? prevItem.category,
        category: nextCategory,
        amount: nextPositive ? absAmt : -absAmt,
        _isPositive: nextPositive,
        is_refund: false,
      };
    });
  };

  const handleAmountChange = (originalIndex, rawValue) => {
    const digitsOnly = String(rawValue || '').replace(/\D/g, '');
    updateRow(originalIndex, (prevItem) => {
      const currentlyPositive =
        typeof prevItem._isPositive === 'boolean'
          ? prevItem._isPositive
          : prevItem.category === 'Income' || Number(prevItem.amount) > 0;
      if (!digitsOnly) {
        return { ...prevItem, amount: 0, _amountEmpty: true, _isPositive: currentlyPositive };
      }
      const absAmt = Number(digitsOnly);
      return {
        ...prevItem,
        amount: currentlyPositive ? absAmt : -absAmt,
        _amountEmpty: false,
        _isPositive: currentlyPositive,
      };
    });
  };

  const handleDescriptionChange = (originalIndex, value) => {
    updateRow(originalIndex, (prevItem) => ({
      ...prevItem,
      description: value,
    }));
  };

  const handleDateChange = (originalIndex, value) => {
    updateRow(originalIndex, (prevItem) => ({
      ...prevItem,
      date: value,
    }));
  };

  const handleRemoveRow = (originalIndex) => {
    setReviewTransactions((prev) => prev.filter((_, i) => i !== originalIndex));
  };

  const handleReviewSave = async () => {
    const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
    for (let i = 0; i < reviewTransactions.length; i += 1) {
      const row = reviewTransactions[i];
      const absAmt = Math.abs(Number(row.amount));
      if (!Number.isFinite(absAmt) || absAmt <= 0) {
        setErrorMsg(`${t('review.batch_failed')}#${i + 1}: Số tiền phải lớn hơn 0.`);
        return;
      }
      if (!ISO_DATE_RE.test(String(row.date || '').trim())) {
        setErrorMsg(`${t('review.batch_failed')}#${i + 1}: Ngày không hợp lệ (YYYY-MM-DD).`);
        return;
      }
    }
    setSaving(true);
    setErrorMsg('');
    try {
      const jobIdsToMark = Array.from(new Set(reviewTransactions.map((r) => r.jobId).filter(Boolean)));
      const cleanTxns = reviewTransactions.map((rest) => {
        const rawAmt = Number(rest.amount) || 0;
        const cat = rest.category || 'Other';
        const isPos =
          typeof rest._isPositive === 'boolean'
            ? rest._isPositive
            : cat === 'Income' || rawAmt > 0;
        const isRefund = Boolean(EXPENSE_CATEGORIES.has(cat) && isPos && (rest.is_refund || rawAmt > 0));
        let amt = isPos ? Math.abs(rawAmt) : -Math.abs(rawAmt);
        if (cat === 'Income') {
          amt = Math.abs(rawAmt);
        } else if (EXPENSE_CATEGORIES.has(cat)) {
          amt = isRefund ? Math.abs(rawAmt) : -Math.abs(rawAmt);
        }

        return {
          date: String(rest.date).trim(),
          description: (rest.description || '').trim() || rest.sourceFile || t('review.default_desc'),
          amount: amt,
          category: cat,
          confidence: 'high',
          engine: 'user_confirmed',
          ...(isRefund ? { is_refund: true } : {}),
          ...(rest.confidence ? { original_confidence: rest.confidence } : {}),
          ...(rest.originalCategory && rest.originalCategory !== cat
            ? { original_category: rest.originalCategory }
            : {}),
        };
      });

      const BATCH_CHUNK_SIZE = 250;
      let savedCount = 0;
      try {
        for (let offset = 0; offset < cleanTxns.length; offset += BATCH_CHUNK_SIZE) {
          const chunk = cleanTxns.slice(offset, offset + BATCH_CHUNK_SIZE);
          await apiClient.post('/transactions/batch', { transactions: chunk });
          savedCount += chunk.length;
        }
      } catch (chunkErr) {
        if (savedCount > 0) {
          setReviewTransactions((prev) => prev.slice(savedCount));
          if (typeof triggerRefresh === 'function') {
            triggerRefresh();
          }
        }
        throw chunkErr;
      }
      if (typeof markJobsReviewed === 'function') {
        markJobsReviewed(jobIdsToMark);
      }
      setReviewTransactions([]);
      setZoomedImageUrl(null);

      if (typeof triggerRefresh === 'function') {
        triggerRefresh();
      }
      navigate('/transactions', { replace: true });
    } catch (err) {
      setErrorMsg(t('review.batch_failed') + formatApiError(err, err.message));
    } finally {
      setSaving(false);
    }
  };

  const renderConfidenceBadge = (confidence) => {
    const conf = (confidence || 'low').toLowerCase();
    const label = getConfidenceLabel(confidence || 'low');
    if (conf === 'high') {
      return (
        <span className="badge-confidence badge-confidence-high">
          <i className="fa-solid fa-circle-check"></i> {label}
        </span>
      );
    }
    if (conf === 'medium') {
      return (
        <span className="badge-confidence badge-confidence-medium">
          <i className="fa-solid fa-triangle-exclamation"></i> {label}
        </span>
      );
    }
    return (
      <span className="badge-confidence badge-confidence-low">
        <i className="fa-solid fa-circle-exclamation"></i> {label}
      </span>
    );
  };

  if (!reviewTransactions || reviewTransactions.length === 0) return null;

  const isMulti = reviewTransactions.length > 1;

  return (
    <>
      <div className="review-modal-overlay">
        <div className={`review-modal-card ${hasImagePreview ? 'has-preview' : ''}`}>
          {/* Header */}
          <div className="review-modal-header">
            <div className="review-title-group">
              <div className="review-title-icon">
                <i className={hasImagePreview ? 'fa-solid fa-receipt' : 'fa-solid fa-file-invoice-dollar'}></i>
              </div>
              <div>
                <div className="review-title-row">
                  <h3>{hasImagePreview ? t('review.title_receipt') : t('review.title')}</h3>
                  {isMulti && (
                    <span className="review-count-pill">{reviewTransactions.length}</span>
                  )}
                </div>
                <p className="review-subtitle">
                  {t('review.desc', { count: reviewTransactions.length })}
                </p>
              </div>
            </div>
            <button
              type="button"
              className="review-close-btn"
              onClick={() => setReviewTransactions([])}
              disabled={saving}
              title={t('review.cancel')}
            >
              <i className="fa-solid fa-xmark"></i>
            </button>
          </div>

          {/* Body */}
          <div className="review-modal-body">
            {isMulti && (
              <>
                <div className="review-summary-strip">
                  <div className="review-summary-item">
                    <span className="review-summary-label">{t('review.summary_est_income')}</span>
                    <span className="review-summary-val income">+{formatCurrency(summary.income)}</span>
                  </div>
                  <div className="review-summary-item">
                    <span className="review-summary-label">{t('review.summary_est_expense')}</span>
                    <span className="review-summary-val expense">-{formatCurrency(summary.expense)}</span>
                  </div>
                  <div className="review-summary-item">
                    <span className="review-summary-label">{t('txn.net_balance')}</span>
                    <span className={`review-summary-val ${summary.net >= 0 ? 'income' : 'expense'}`}>
                      {summary.net >= 0 ? '+' : ''}{formatCurrency(summary.net)}
                    </span>
                  </div>
                </div>

                <div className="review-filter-tabs">
                  <button
                    type="button"
                    className={`review-tab-btn ${activeTab === 'all' ? 'active' : ''}`}
                    onClick={() => setActiveTab('all')}
                  >
                    <i className="fa-solid fa-list-ul"></i>
                    {t('review.tab_all', { count: reviewTransactions.length })}
                  </button>
                  <button
                    type="button"
                    className={`review-tab-btn ${activeTab === 'attention' ? 'active' : ''}`}
                    onClick={() => setActiveTab('attention')}
                  >
                    <i
                      className="fa-solid fa-triangle-exclamation"
                      style={{ color: activeTab === 'attention' ? '#fff' : '#f59e0b' }}
                    ></i>
                    {t('review.tab_attention', { count: attentionCount })}
                  </button>
                  <button
                    type="button"
                    className={`review-tab-btn ${activeTab === 'high' ? 'active' : ''}`}
                    onClick={() => setActiveTab('high')}
                  >
                    <i
                      className="fa-solid fa-circle-check"
                      style={{ color: activeTab === 'high' ? '#fff' : '#10b981' }}
                    ></i>
                    {t('review.tab_high', { count: highCount })}
                  </button>
                </div>
              </>
            )}

            {errorMsg && (
              <div className="review-error-banner">
                <i className="fa-solid fa-circle-exclamation"></i>
                <span>{errorMsg}</span>
              </div>
            )}

            {hasImagePreview ? (
              <div className="review-receipt-layout">
                {/* Left: Receipt Image Preview */}
                <aside className="review-preview-pane">
                  <div
                    className="review-preview-frame"
                    role="button"
                    tabIndex={0}
                    onClick={() => activePreview && setZoomedImageUrl(activePreview.url)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        if (activePreview) setZoomedImageUrl(activePreview.url);
                      }
                    }}
                    title={t('review.zoom_hint')}
                  >
                    {activePreview && (
                      <img
                        src={activePreview.url}
                        alt={activePreview.filename}
                        className="review-preview-img"
                      />
                    )}
                    <span className="review-preview-zoom-pill">
                      <i className="fa-solid fa-magnifying-glass-plus"></i>
                      {t('review.zoom_hint')}
                    </span>
                  </div>

                  {activePreview && (
                    <div className="review-preview-caption" title={activePreview.filename}>
                      <i className="fa-regular fa-image"></i>
                      <span>{activePreview.filename}</span>
                    </div>
                  )}

                  {uniquePreviews.length > 1 && (
                    <div className="review-preview-thumbs">
                      {uniquePreviews.map((p) => (
                        <button
                          key={p.url}
                          type="button"
                          className={`review-thumb-btn ${activePreview?.url === p.url ? 'active' : ''}`}
                          onClick={() => setSelectedPreviewUrl(p.url)}
                          title={p.filename}
                        >
                          <img src={p.url} alt={p.filename} />
                        </button>
                      ))}
                    </div>
                  )}
                </aside>

                {/* Right: Editable Transaction Cards */}
                <div className="review-cards-pane">
                  {visibleTransactions.length === 0 ? (
                    <div className="review-empty-state">
                      <i className="fa-regular fa-folder-open"></i>
                      <span>{t('review.empty_filter')}</span>
                    </div>
                  ) : (
                    visibleTransactions.map((txn) => {
                      const isPositive =
                        typeof txn._isPositive === 'boolean'
                          ? txn._isPositive
                          : txn.category === 'Income' || Number(txn.amount) > 0;
                      const isSelectedCard = txn.previewUrl && activePreview?.url === txn.previewUrl;
                      return (
                        <div
                          key={txn.originalIndex}
                          className={`review-receipt-card ${isSelectedCard ? 'is-active' : ''}`}
                          onClick={() => txn.previewUrl && setSelectedPreviewUrl(txn.previewUrl)}
                        >
                          <div className="review-card-top">
                            <div className="review-card-badges">
                              <button
                                type="button"
                                className={`review-type-pill ${isPositive ? 'income' : 'expense'}`}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  handleToggleSign(txn.originalIndex);
                                }}
                                disabled={saving}
                              >
                                <i className={`fa-solid ${isPositive ? 'fa-arrow-down-left' : 'fa-arrow-up-right'}`}></i>
                                {isPositive ? t('review.type_income') : t('review.type_expense')}
                              </button>
                              {renderConfidenceBadge(txn.confidence)}
                            </div>

                            {isMulti && (
                              <button
                                type="button"
                                className="review-btn-delete"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  handleRemoveRow(txn.originalIndex);
                                }}
                                disabled={saving}
                                title={t('review.delete_item_tooltip')}
                              >
                                <i className="fa-regular fa-trash-can"></i>
                              </button>
                            )}
                          </div>

                          <div className="review-field">
                            <label className="review-field-label">{t('review.field_desc')}</label>
                            <input
                              type="text"
                              className="review-input"
                              value={txn.description || ''}
                              onChange={(e) => handleDescriptionChange(txn.originalIndex, e.target.value)}
                              disabled={saving}
                            />
                          </div>

                          <div className="review-field-grid">
                            <div className="review-field">
                              <label className="review-field-label">{t('review.field_amount')}</label>
                              <div className={`review-amount-input-wrap ${isPositive ? 'positive' : 'negative'}`}>
                                <span className="review-amount-sign">{isPositive ? '+' : '-'}</span>
                                <input
                                  type="text"
                                  inputMode="numeric"
                                  className="review-input review-amount-input"
                                  value={txn._amountEmpty ? '' : formatAmountDigits(txn.amount)}
                                  onChange={(e) => handleAmountChange(txn.originalIndex, e.target.value)}
                                  disabled={saving}
                                  placeholder="0"
                                />
                                <span className="review-amount-suffix">đ</span>
                              </div>
                            </div>

                            <div className="review-field">
                              <label className="review-field-label">{t('review.field_date')}</label>
                              <input
                                type="date"
                                className="review-input"
                                value={txn.date || ''}
                                onChange={(e) => handleDateChange(txn.originalIndex, e.target.value)}
                                disabled={saving}
                              />
                            </div>
                          </div>

                          <div className="review-field">
                            <label className="review-field-label">{t('review.field_category')}</label>
                            <GlassSelect
                              fullWidth
                              value={txn.category || 'Other'}
                              options={STANDARD_CATEGORIES.map(cat => ({ value: cat, label: getCategoryName(cat) }))}
                              onChange={(newCat) => handleReviewCategoryChange(txn.originalIndex, newCat)}
                              disabled={saving}
                            />
                          </div>
                        </div>
                      );
                    })
                  )}
                </div>
              </div>
            ) : (
              <>
                {/* Statement list header */}
                <div className="review-list-header">
                  <div>{t('review.col_info')}</div>
                  <div>{t('review.col_amount')}</div>
                  <div>{t('review.col_confidence')}</div>
                  <div>{t('review.col_category')}</div>
                  <div style={{ textAlign: 'center' }}>{t('review.col_action')}</div>
                </div>

                {visibleTransactions.length === 0 ? (
                  <div className="review-empty-state">
                    <i className="fa-regular fa-folder-open"></i>
                    <span>{t('review.empty_filter')}</span>
                  </div>
                ) : (
                  <div className="review-list">
                    {visibleTransactions.map((txn) => {
                      const isPositive =
                        typeof txn._isPositive === 'boolean'
                          ? txn._isPositive
                          : txn.category === 'Income' || Number(txn.amount) > 0;
                      return (
                        <div key={txn.originalIndex} className="review-item-row">
                          <div className="review-item-info">
                            <input
                              type="text"
                              className="review-inline-desc-input"
                              value={txn.description || ''}
                              onChange={(e) => handleDescriptionChange(txn.originalIndex, e.target.value)}
                              disabled={saving}
                              title={txn.description}
                            />
                            <input
                              type="date"
                              className="review-inline-date-input"
                              value={txn.date || ''}
                              onChange={(e) => handleDateChange(txn.originalIndex, e.target.value)}
                              disabled={saving}
                            />
                          </div>

                          <div className={`review-amount-input-wrap compact ${isPositive ? 'positive' : 'negative'}`}>
                            <button
                              type="button"
                              className="review-amount-sign"
                              onClick={() => handleToggleSign(txn.originalIndex)}
                              disabled={saving}
                              title={isPositive ? t('review.type_income') : t('review.type_expense')}
                              style={{ background: 'transparent', border: 'none', cursor: saving ? 'default' : 'pointer', padding: '0 2px', color: 'inherit', fontWeight: 700 }}
                            >
                              {isPositive ? '+' : '-'}
                            </button>
                            <input
                              type="text"
                              inputMode="numeric"
                              className="review-input review-amount-input"
                              value={txn._amountEmpty ? '' : formatAmountDigits(txn.amount)}
                              onChange={(e) => handleAmountChange(txn.originalIndex, e.target.value)}
                              disabled={saving}
                              placeholder="0"
                            />
                            <span className="review-amount-suffix">đ</span>
                          </div>

                          <div className="review-item-confidence">
                            {renderConfidenceBadge(txn.confidence)}
                          </div>

                          <div>
                            <GlassSelect
                              fullWidth
                              alignRight
                              value={txn.category || 'Other'}
                              options={STANDARD_CATEGORIES.map(cat => ({ value: cat, label: getCategoryName(cat) }))}
                              onChange={(newCat) => handleReviewCategoryChange(txn.originalIndex, newCat)}
                              disabled={saving}
                            />
                          </div>

                          <div style={{ display: 'flex', justifyContent: 'center' }}>
                            <button
                              type="button"
                              className="review-btn-delete"
                              onClick={() => handleRemoveRow(txn.originalIndex)}
                              disabled={saving}
                              title={t('review.delete_item_tooltip')}
                            >
                              <i className="fa-regular fa-trash-can"></i>
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </>
            )}
          </div>

          {/* Footer */}
          <div className="review-modal-footer">
            <div className="review-footer-status">
              <i className="fa-solid fa-list-check" style={{ color: '#4d7c0f' }}></i>
              <span>{t('review.ready_count', { count: reviewTransactions.length })}</span>
            </div>

            <div className="review-footer-actions">
              <button
                type="button"
                className="btn-outline"
                onClick={() => setReviewTransactions([])}
                style={{ borderColor: '#cbd5e1', color: '#475569' }}
                disabled={saving}
              >
                {t('review.cancel')}
              </button>
              <button
                type="button"
                className="btn-primary review-confirm-btn"
                onClick={handleReviewSave}
                disabled={saving || reviewTransactions.length === 0}
              >
                {saving ? (
                  <>
                    <span className="spinner" style={{ width: '14px', height: '14px' }}></span>
                    {t('review.saving')}
                  </>
                ) : (
                  <>
                    <i className="fa-solid fa-check"></i>
                    {t('review.confirm')}
                  </>
                )}
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* Fullscreen Lightbox for Receipt Image Zoom */}
      {zoomedImageUrl && (
        <div
          className="review-lightbox-overlay"
          onClick={() => setZoomedImageUrl(null)}
          role="dialog"
          aria-modal="true"
        >
          <button
            type="button"
            className="review-lightbox-close"
            onClick={() => setZoomedImageUrl(null)}
            aria-label={t('review.cancel')}
          >
            <i className="fa-solid fa-xmark"></i>
          </button>
          <img
            src={zoomedImageUrl}
            alt={t('review.receipt_preview')}
            className="review-lightbox-img"
            onClick={(e) => e.stopPropagation()}
          />
        </div>
      )}
    </>
  );
}

export default ReviewModal;
