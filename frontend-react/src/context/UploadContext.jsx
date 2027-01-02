import React, { createContext, useContext, useState, useRef, useCallback, useEffect } from 'react';
import apiClient from '../api/client';
import { formatApiError } from '../utils/format';
import { useLanguage } from './LanguageContext';
import { useAuth } from './AuthContext';

const UploadContext = createContext(null);

const IMAGE_EXT_RE = /\.(png|jpe?g|webp)$/i;

function isImageUploadFile(file) {
  if (!file) return false;
  if (typeof file.type === 'string' && file.type.toLowerCase().startsWith('image/')) {
    return true;
  }
  return IMAGE_EXT_RE.test(file.name || '');
}

export function useUpload() {
  return useContext(UploadContext);
}

export function UploadProvider({ children }) {
  const { t } = useLanguage();
  const { user } = useAuth();
  const activeUserId = user?.user_id || null;
  // Active jobs: { [jobId]: { status, filename, ... } }
  const [jobs, setJobs] = useState({});
  // Batch upload live progress: { current, total, filename } | null
  const [batchProgress, setBatchProgress] = useState(null);
  // Toast notification queue
  const [toasts, setToasts] = useState([]);
  const [reviewTransactions, setReviewTransactionsState] = useState([]);

  // Refresh trigger to avoid window.reload()
  const [refreshTrigger, setRefreshTrigger] = useState(0);
  const triggerRefresh = useCallback(() => setRefreshTrigger(p => p + 1), []);

  const pollRefs = useRef({});
  const objectUrlsRef = useRef(new Set());
  const toastSeqRef = useRef(0);
  const activeUserIdRef = useRef(activeUserId);

  const releaseAllResources = useCallback(() => {
    Object.values(pollRefs.current).forEach((intervalId) => clearInterval(intervalId));
    pollRefs.current = {};
    for (const url of Array.from(objectUrlsRef.current)) {
      try {
        URL.revokeObjectURL(url);
      } catch {
        // Ignore cleanup errors
      }
    }
    objectUrlsRef.current.clear();
  }, []);

  const revokeUnusedUrls = useCallback((nextList) => {
    const activeUrls = new Set();
    if (Array.isArray(nextList)) {
      for (const item of nextList) {
        if (item && typeof item.previewUrl === 'string' && item.previewUrl.startsWith('blob:')) {
          activeUrls.add(item.previewUrl);
        }
      }
    }
    for (const url of Array.from(objectUrlsRef.current)) {
      if (!activeUrls.has(url)) {
        try {
          URL.revokeObjectURL(url);
        } catch {
          // Ignore revoke errors on already-released URLs
        }
        objectUrlsRef.current.delete(url);
      }
    }
  }, []);

  const setReviewTransactions = useCallback((updater) => {
    setReviewTransactionsState((prev) => {
      const next = typeof updater === 'function' ? updater(prev) : updater;
      revokeUnusedUrls(next);
      return next;
    });
  }, [revokeUnusedUrls]);

  useEffect(() => {
    if (activeUserIdRef.current !== activeUserId) {
      activeUserIdRef.current = activeUserId;
      releaseAllResources();
      setJobs({});
      setBatchProgress(null);
      setToasts([]);
      setReviewTransactionsState([]);
    }
  }, [activeUserId, releaseAllResources]);

  useEffect(() => {
    return () => {
      releaseAllResources();
    };
  }, [releaseAllResources]);

  const addToast = useCallback((toast) => {
    const id = `${Date.now()}_${++toastSeqRef.current}`;
    setToasts(prev => [...prev, { id, ...toast }]);
    // Auto-dismiss after 8 seconds if not clicked
    setTimeout(() => {
      setToasts(prev => prev.filter(t => t.id !== id));
    }, 8000);
    return id;
  }, []);

  const removeToast = useCallback((id) => {
    setToasts(prev => prev.filter(t => t.id !== id));
  }, []);

  const startPolling = useCallback((jobId) => {
    if (pollRefs.current[jobId]) return; // Already polling
    const startedUserId = activeUserIdRef.current;
    let consecutiveErrors = 0;

    const stopPolling = () => {
      if (pollRefs.current[jobId]) {
        clearInterval(pollRefs.current[jobId]);
        delete pollRefs.current[jobId];
      }
    };

    const interval = setInterval(async () => {
      if (activeUserIdRef.current !== startedUserId || !startedUserId) {
        stopPolling();
        return;
      }
      try {
        const res = await apiClient.get(`/upload/status/${encodeURIComponent(jobId)}`);
        if (activeUserIdRef.current !== startedUserId) {
          stopPolling();
          return;
        }
        consecutiveErrors = 0;
        const data = res.data;

        setJobs(prev => ({
          ...prev,
          [jobId]: data,
        }));

        if (data.status === 'NOT_FOUND') {
          stopPolling();
        } else if (data.status === 'COMPLETED') {
          stopPolling();

          const txnsToReview = data.all_transactions && data.all_transactions.length > 0
            ? data.all_transactions
            : (data.needs_review || []);

          const reviewCount = txnsToReview.length;
          const msg = t('toast.review_msg', { filename: data.filename, count: data.rows_parsed || reviewCount });
          const title = t('toast.review_title');

          if (reviewCount > 0) {
            const txnsWithJobId = txnsToReview.map(t => ({ ...t, jobId }));
            setReviewTransactions(prev => {
              const filtered = prev.filter(t => t.jobId !== jobId);
              return [...filtered, ...txnsWithJobId];
            });
          }

          addToast({
            type: 'success',
            title: title,
            message: msg,
            jobId,
            needsReview: txnsToReview,
          });
        } else if (data.status === 'FAILED') {
          stopPolling();

          addToast({
            type: 'error',
            title: t('toast.upload_failed'),
            message: `${data.filename}: ${data.error_message || 'Unknown error'}`,
            jobId,
          });
        }
      } catch (err) {
        consecutiveErrors += 1;
        console.error('Polling error:', err);
        if (consecutiveErrors >= 5) {
          stopPolling();
        }
      }
    }, 3000); // Poll every 3 seconds

    pollRefs.current[jobId] = interval;
  }, [addToast, setReviewTransactions, t]);

  const submitUpload = useCallback(async (file, { silent = false } = {}) => {
    const startedUserId = activeUserIdRef.current;
    const fd = new FormData();
    fd.append('file', file);

    let previewUrl = null;
    if (isImageUploadFile(file)) {
      previewUrl = URL.createObjectURL(file);
      objectUrlsRef.current.add(previewUrl);
    }

    const releasePreview = () => {
      if (previewUrl) {
        try {
          URL.revokeObjectURL(previewUrl);
        } catch {
          // Ignore revoke errors
        }
        objectUrlsRef.current.delete(previewUrl);
        previewUrl = null;
      }
    };

    const tempId = `local_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
    setJobs(prev => ({
      ...prev,
      [tempId]: { status: 'PROCESSING', filename: file.name, job_id: tempId },
    }));

    try {
      // Call upload with auto_commit=false so user can review all parsed transactions before saving
      const res = await apiClient.post('/upload?auto_commit=false', fd, {
        headers: { 'Content-Type': 'multipart/form-data' },
        timeout: 120000,
      });

      if (activeUserIdRef.current !== startedUserId) {
        releasePreview();
        return { success: false, filename: file.name, error: 'Session changed' };
      }

      const data = res.data || {};
      const { job_id = tempId, filename = file.name, status } = data;

      setJobs(prev => {
        const next = { ...prev };
        delete next[tempId];
        next[job_id] = { status: status || 'COMPLETED', filename, job_id };
        return next;
      });

      if (status === 'FAILED' || data.error) {
        releasePreview();
        const errMsg = data.error || data.error_message || 'Upload failed';
        if (!silent) {
          addToast({
            type: 'error',
            title: t('toast.upload_failed'),
            message: `${filename}: ${errMsg}`,
            jobId: job_id,
          });
        }
        return { success: false, filename, error: errMsg, ...data };
      }

      // If already completed synchronously (local dev mode or immediate processing)
      if (status === 'COMPLETED') {
        const rawTxns = data.all_transactions && data.all_transactions.length > 0
          ? data.all_transactions
          : (data.needs_review || []);

        const txnsToReview = rawTxns.map((t) => ({
          ...t,
          sourceFile: t.source_file || filename,
          sourceMode: data.source_mode || t.sourceMode || (previewUrl ? 'vision_image' : null),
          ...(previewUrl ? { previewUrl } : {}),
        }));

        const reviewCount = txnsToReview.length;
        if (reviewCount === 0) {
          releasePreview();
        }
        const msg = t('toast.review_msg', { filename, count: data.rows_parsed || reviewCount });
        const title = t('toast.review_title');

        if (!silent && reviewCount > 0) {
          const txnsWithJobId = txnsToReview.map(t => ({ ...t, jobId: job_id }));
          setReviewTransactions(prev => {
            const filtered = prev.filter(t => t.jobId !== job_id);
            return [...filtered, ...txnsWithJobId];
          });
        }

        if (!silent) {
          addToast({
            type: reviewCount > 0 ? 'success' : 'warning',
            title: reviewCount > 0 ? title : t('toast.upload_failed'),
            message:
              reviewCount > 0
                ? msg
                : (t('toast.no_txns_extracted', { filename }) || `${filename}: 0 transactions extracted.`),
            jobId: job_id,
            needsReview: txnsToReview,
          });
        }

        return { success: true, job_id, filename, txnsToReview, ...data };
      }

      releasePreview();
      // Start polling for this job
      startPolling(job_id);
      return { success: true, job_id, filename, ...data };
    } catch (err) {
      releasePreview();
      if (activeUserIdRef.current !== startedUserId) {
        return { success: false, filename: file.name, error: 'Session changed' };
      }
      setJobs(prev => {
        const next = { ...prev };
        delete next[tempId];
        return next;
      });
      const errMsg = formatApiError(err, 'Upload failed');
      if (!silent) {
        addToast({
          type: 'error',
          title: t('toast.upload_failed'),
          message: `${file.name}: ${errMsg}`,
        });
      }
      return { success: false, filename: file.name, error: errMsg };
    }
  }, [addToast, setReviewTransactions, startPolling, t]);

  const submitUploadBatch = useCallback(async (fileList) => {
    const files = Array.from(fileList || []).filter(Boolean);
    if (files.length === 0) return { success: false, error: 'No files selected' };
    if (files.length === 1) {
      return submitUpload(files[0]);
    }

    const batchId = `batch_${Date.now()}`;
    const startedUserId = activeUserIdRef.current;
    const aggregatedTxns = [];
    const failedFiles = [];
    let succeededCount = 0;

    try {
      for (let i = 0; i < files.length; i += 1) {
        if (activeUserIdRef.current !== startedUserId) {
          return { success: false, error: 'Session changed' };
        }
        const file = files[i];
        setBatchProgress({ current: i + 1, total: files.length, filename: file.name });
        const res = await submitUpload(file, { silent: true });
        if (res && res.success) {
          succeededCount += 1;
          const txns = res.txnsToReview || res.all_transactions || res.needs_review || [];
          txns.forEach(t => {
            aggregatedTxns.push({ ...t, jobId: res.job_id || batchId });
          });
        } else {
          failedFiles.push({
            filename: file.name,
            error: res?.error || 'Upload failed',
          });
        }
      }
    } finally {
      if (activeUserIdRef.current === startedUserId) {
        setBatchProgress(null);
      }
    }

    if (activeUserIdRef.current !== startedUserId) {
      return { success: false, error: 'Session changed' };
    }

    if (aggregatedTxns.length > 0) {
      setReviewTransactions(prev => [...prev, ...aggregatedTxns]);
      addToast({
        type: 'success',
        title: t('toast.batch_read_title', { succeeded: succeededCount, total: files.length }),
        message: t('toast.batch_read_msg', { count: aggregatedTxns.length }),
        jobId: batchId,
        needsReview: aggregatedTxns,
      });
    }

    if (failedFiles.length > 0) {
      const failedSummary = failedFiles
        .slice(0, 3)
        .map(f => `${f.filename} (${f.error})`)
        .join('; ');
      addToast({
        type: 'error',
        title: t('toast.batch_failed_title', { count: failedFiles.length }),
        message: failedSummary,
      });
    }

    return {
      success: succeededCount > 0,
      files_total: files.length,
      files_succeeded: succeededCount,
      files_failed: failedFiles.length,
      all_transactions: aggregatedTxns,
      errors: failedFiles,
    };
  }, [addToast, setReviewTransactions, submitUpload, t]);

  // Count active (processing) jobs
  const activeJobCount = Object.values(jobs).filter(
    j => j.status === 'PENDING' || j.status === 'PROCESSING'
  ).length;

  const markJobsReviewed = useCallback((jobIds = []) => {
    const idSet = new Set((jobIds || []).filter(Boolean));
    if (idSet.size === 0) return;
    setJobs(prev => {
      const next = { ...prev };
      for (const id of idSet) {
        if (next[id]) {
          next[id] = { ...next[id], status: 'SAVED', reviewed: true };
        }
      }
      return next;
    });
    setToasts(prev => prev.filter(toast => !(toast.jobId && idSet.has(toast.jobId))));
  }, []);

  const value = {
    jobs,
    toasts,
    activeJobCount,
    batchProgress,
    reviewTransactions,
    setReviewTransactions,
    markJobsReviewed,
    submitUpload,
    submitUploadBatch,
    removeToast,
    refreshTrigger,
    triggerRefresh,
  };

  return (
    <UploadContext.Provider value={value}>
      {children}
    </UploadContext.Provider>
  );
}
