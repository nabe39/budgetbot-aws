import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { Alert } from 'react-native';
import api from '../api/client';
import { useLanguage } from './LanguageContext';
import { useAuth } from './AuthContext';
import { formatApiError } from '../utils/format';

const UploadContext = createContext(null);

const IMAGE_EXT_RE = /\.(png|jpe?g|webp|heic|heif)$/i;

function isImageUploadFile(file) {
  if (!file) return false;
  if (typeof file.mimeType === 'string' && file.mimeType.toLowerCase().startsWith('image/')) {
    return true;
  }
  return IMAGE_EXT_RE.test(file.name || file.uri || '');
}

export function useUpload() {
  const ctx = useContext(UploadContext);
  if (!ctx) throw new Error('useUpload must be used within UploadProvider');
  return ctx;
}

export function UploadProvider({ children }) {
  const { t } = useLanguage();
  const { user } = useAuth();
  const activeUserId = user?.user_id || null;
  const [reviewTransactions, setReviewTransactions] = useState([]);
  const [uploading, setUploading] = useState(false);
  const [batchProgress, setBatchProgress] = useState(null); // { current, total, filename }
  const [refreshTrigger, setRefreshTrigger] = useState(0);
  const pollRefs = useRef({});
  const activeUserIdRef = useRef(activeUserId);

  const triggerRefresh = useCallback(() => {
    setRefreshTrigger((p) => p + 1);
  }, []);

  const stopPolling = useCallback((jobId) => {
    if (pollRefs.current[jobId]) {
      clearInterval(pollRefs.current[jobId]);
      delete pollRefs.current[jobId];
    }
  }, []);

  const clearAllPolling = useCallback(() => {
    Object.values(pollRefs.current).forEach((intervalId) => clearInterval(intervalId));
    pollRefs.current = {};
  }, []);

  useEffect(() => {
    if (activeUserIdRef.current !== activeUserId) {
      activeUserIdRef.current = activeUserId;
      clearAllPolling();
      setReviewTransactions([]);
      setUploading(false);
      setBatchProgress(null);
    }
  }, [activeUserId, clearAllPolling]);

  useEffect(() => {
    return () => {
      clearAllPolling();
    };
  }, [clearAllPolling]);

  const handleCompletedData = useCallback(
    (jobId, data, { silent = false, previewUrl = null, sourceFilename = null } = {}) => {
      const rawTxns =
        data.all_transactions && data.all_transactions.length > 0
          ? data.all_transactions
          : data.needs_review || [];

      const txnsToReview = rawTxns.map((item) => ({
        ...item,
        sourceFile: item.source_file || sourceFilename || data.filename || null,
        sourceMode: data.source_mode || item.sourceMode || (previewUrl ? 'vision_image' : null),
        ...(previewUrl ? { previewUrl } : {}),
      }));

      if (!silent) {
        if (txnsToReview.length > 0) {
          const txnsWithJobId = txnsToReview.map((item) => ({ ...item, jobId }));
          setReviewTransactions((prev) => {
            const filtered = prev.filter((item) => item.jobId !== jobId);
            return [...filtered, ...txnsWithJobId];
          });
        } else {
          Alert.alert(
            t('common.notice'),
            `${sourceFilename || data.filename || 'Statement'}: ${t('upload.no_txns_found')}`
          );
        }
      }
      return txnsToReview;
    },
    [t]
  );

  const startPolling = useCallback(
    (jobId) => {
      if (pollRefs.current[jobId]) return;
      const startedUserId = activeUserIdRef.current;
      let consecutiveErrors = 0;

      const interval = setInterval(async () => {
        if (activeUserIdRef.current !== startedUserId || !startedUserId) {
          stopPolling(jobId);
          return;
        }
        try {
          const res = await api.get(`/upload/status/${encodeURIComponent(jobId)}`);
          if (activeUserIdRef.current !== startedUserId) {
            stopPolling(jobId);
            return;
          }
          consecutiveErrors = 0;
          const data = res.data;
          if (data.status === 'NOT_FOUND') {
            stopPolling(jobId);
            setUploading(false);
          } else if (data.status === 'COMPLETED') {
            stopPolling(jobId);
            setUploading(false);
            handleCompletedData(jobId, data);
          } else if (data.status === 'FAILED') {
            stopPolling(jobId);
            setUploading(false);
            Alert.alert(t('upload.process_error_title'), data.error_message || 'Upload failed');
          }
        } catch {
          consecutiveErrors += 1;
          if (consecutiveErrors >= 5) {
            stopPolling(jobId);
            setUploading(false);
            Alert.alert(t('upload.error_title'), t('upload.process_error_title'));
          }
        }
      }, 3000);
      pollRefs.current[jobId] = interval;
    },
    [handleCompletedData, stopPolling, t]
  );

  const submitUpload = useCallback(
    async (file, { silent = false } = {}) => {
      const startedUserId = activeUserIdRef.current;
      const formData = new FormData();
      formData.append('file', {
        uri: file.uri,
        name: file.name || 'receipt.jpg',
        type: file.mimeType || 'application/octet-stream',
      });

      if (!silent) setUploading(true);
      try {
        const res = await api.post('/upload?auto_commit=false', formData, {
          headers: { 'Content-Type': 'multipart/form-data' },
          timeout: 120000,
        });
        if (activeUserIdRef.current !== startedUserId) {
          return { success: false, filename: file.name, error: 'Session changed' };
        }
        const data = res.data || {};
        const { job_id, status } = data;

        if (status === 'FAILED' || data.error) {
          const errMsg = data.error || data.error_message || 'Upload failed';
          if (!silent) {
            setUploading(false);
            Alert.alert(t('upload.error_title'), `${file.name}: ${errMsg}`);
          }
          return { success: false, filename: file.name, error: errMsg, ...data };
        }

        if (status === 'COMPLETED') {
          if (!silent) setUploading(false);
          const previewUrl = isImageUploadFile(file) ? file.uri : null;
          const txnsToReview = handleCompletedData(job_id, data, {
            silent,
            previewUrl,
            sourceFilename: file.name || null,
          });
          return { success: true, job_id, filename: file.name, txnsToReview, ...data };
        }

        if (!silent) {
          startPolling(job_id);
        }
        return { success: true, job_id, filename: file.name, ...data };
      } catch (err) {
        if (activeUserIdRef.current !== startedUserId) {
          return { success: false, filename: file.name, error: 'Session changed' };
        }
        const errMsg = formatApiError(err, 'Upload failed');
        if (!silent) {
          setUploading(false);
          Alert.alert(t('upload.error_title'), `${file.name}: ${errMsg}`);
        }
        return { success: false, filename: file.name, error: errMsg };
      }
    },
    [handleCompletedData, startPolling, t]
  );

  const submitUploadBatch = useCallback(
    async (fileList) => {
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

      setUploading(true);
      try {
        for (let i = 0; i < files.length; i += 1) {
          if (activeUserIdRef.current !== startedUserId) {
            return { success: false, error: 'Session changed' };
          }
          const file = files[i];
          setBatchProgress({
            current: i + 1,
            total: files.length,
            filename: file.name || `file_${i + 1}`,
          });
          const res = await submitUpload(file, { silent: true });
          if (res && res.success) {
            succeededCount += 1;
            const txns = res.txnsToReview || res.all_transactions || res.needs_review || [];
            txns.forEach((t) => {
              aggregatedTxns.push({ ...t, jobId: res.job_id || batchId });
            });
          } else {
            failedFiles.push({
              filename: file.name || `file_${i + 1}`,
              error: res?.error || 'Upload failed',
            });
          }
        }
      } finally {
        if (activeUserIdRef.current === startedUserId) {
          setBatchProgress(null);
          setUploading(false);
        }
      }

      if (activeUserIdRef.current !== startedUserId) {
        return { success: false, error: 'Session changed' };
      }

      if (aggregatedTxns.length > 0) {
        setReviewTransactions((prev) => [...prev, ...aggregatedTxns]);
      } else if (failedFiles.length === 0) {
        Alert.alert(t('common.notice'), t('upload.no_txns_batch'));
      }

      if (failedFiles.length > 0) {
        const failedSummary = failedFiles
          .slice(0, 3)
          .map((f) => `${f.filename}: ${f.error}`)
          .join('\n');
        Alert.alert(
          t('upload.batch_failed_title')
            .replace('{failed}', String(failedFiles.length))
            .replace('{total}', String(files.length)),
          failedSummary
        );
      }

      return {
        success: succeededCount > 0,
        files_total: files.length,
        files_succeeded: succeededCount,
        files_failed: failedFiles.length,
        all_transactions: aggregatedTxns,
        errors: failedFiles,
      };
    },
    [submitUpload, t]
  );

  return (
    <UploadContext.Provider
      value={{
        reviewTransactions,
        setReviewTransactions,
        uploading,
        batchProgress,
        submitUpload,
        submitUploadBatch,
        refreshTrigger,
        triggerRefresh,
      }}
    >
      {children}
    </UploadContext.Provider>
  );
}
