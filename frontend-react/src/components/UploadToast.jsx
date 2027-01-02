import React from 'react';
import { useNavigate } from 'react-router-dom';
import { useUpload } from '../context/UploadContext';
import { useLanguage } from '../context/LanguageContext';
import './UploadToast.css';

function UploadToast() {
  const { jobs, toasts, removeToast, activeJobCount, batchProgress, setReviewTransactions } = useUpload();
  const { t } = useLanguage();
  const navigate = useNavigate();

  const handleToastClick = (toast) => {
    removeToast(toast.id);
    if (toast.type === 'success') {
      const isAlreadySaved = toast.jobId && jobs?.[toast.jobId]?.reviewed;
      if (!isAlreadySaved && toast.needsReview && toast.needsReview.length > 0) {
        const txnsWithJobId = toast.needsReview.map(t => {
          const { previewUrl, ...safeItem } = t;
          return { ...safeItem, jobId: toast.jobId };
        });
        setReviewTransactions(prev => {
          const filtered = prev.filter(t => t.jobId !== toast.jobId);
          return [...filtered, ...txnsWithJobId];
        });
      }
      navigate('/transactions');
    }
  };

  return (
    <>
      {/* Processing indicator - floating pill */}
      {(activeJobCount > 0 || batchProgress) && (
        <div className="upload-processing-pill">
          <span className="processing-spinner"></span>
          <span>
            {batchProgress
              ? t('toast.parsing_batch', {
                  current: batchProgress.current,
                  total: batchProgress.total,
                  filename: batchProgress.filename,
                })
              : t('toast.processing', { count: activeJobCount })}
          </span>
        </div>
      )}

      {/* Toast notifications */}
      <div className="toast-container">
        {toasts.map((toast) => (
          <div
            key={toast.id}
            className={`toast-item toast-${toast.type}`}
            onClick={() => handleToastClick(toast)}
          >
            <div className="toast-icon">
              {toast.type === 'success' ? (
                <i className="fa-solid fa-circle-check"></i>
              ) : (
                <i className="fa-solid fa-circle-xmark"></i>
              )}
            </div>
            <div className="toast-content">
              <div className="toast-title">{toast.title}</div>
              <div className="toast-message">{toast.message}</div>
              {toast.type === 'success' && (
                <div className="toast-action">{t('toast.view_txns')}</div>
              )}
            </div>
            <button
              className="toast-close"
              onClick={(e) => { e.stopPropagation(); removeToast(toast.id); }}
            >
              <i className="fa-solid fa-xmark"></i>
            </button>
          </div>
        ))}
      </div>
    </>
  );
}

export default UploadToast;
