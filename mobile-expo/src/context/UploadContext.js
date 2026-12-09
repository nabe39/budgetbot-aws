import React, { createContext, useCallback, useContext, useRef, useState } from 'react';
import { Alert } from 'react-native';
import api from '../api/client';

const UploadContext = createContext(null);

export function useUpload() {
  const ctx = useContext(UploadContext);
  if (!ctx) throw new Error('useUpload must be used within UploadProvider');
  return ctx;
}

export function UploadProvider({ children }) {
  const [reviewTransactions, setReviewTransactions] = useState([]);
  const [uploading, setUploading] = useState(false);
  const [refreshTrigger, setRefreshTrigger] = useState(0);
  const pollRefs = useRef({});

  const triggerRefresh = useCallback(() => {
    setRefreshTrigger((p) => p + 1);
  }, []);

  const stopPolling = useCallback((jobId) => {
    if (pollRefs.current[jobId]) {
      clearInterval(pollRefs.current[jobId]);
      delete pollRefs.current[jobId];
    }
  }, []);

  const handleCompletedData = useCallback((jobId, data) => {
    const txnsToReview =
      data.all_transactions && data.all_transactions.length > 0
        ? data.all_transactions
        : data.needs_review || [];

    if (txnsToReview.length > 0) {
      const txnsWithJobId = txnsToReview.map((t) => ({ ...t, jobId }));
      setReviewTransactions((prev) => {
        const filtered = prev.filter((t) => t.jobId !== jobId);
        return [...filtered, ...txnsWithJobId];
      });
    } else {
      Alert.alert(
        'Thông báo',
        `${data.filename || 'Sao kê'}: không tìm thấy giao dịch nào để duyệt.`
      );
    }
  }, []);

  const startPolling = useCallback(
    (jobId) => {
      if (pollRefs.current[jobId]) return;
      const interval = setInterval(async () => {
        try {
          const res = await api.get(`/upload/status/${encodeURIComponent(jobId)}`);
          const data = res.data;
          if (data.status === 'COMPLETED') {
            stopPolling(jobId);
            setUploading(false);
            handleCompletedData(jobId, data);
          } else if (data.status === 'FAILED') {
            stopPolling(jobId);
            setUploading(false);
            Alert.alert('Lỗi xử lý sao kê', data.error_message || 'Upload failed');
          }
        } catch {
          // Keep polling on transient network error
        }
      }, 3000);
      pollRefs.current[jobId] = interval;
    },
    [handleCompletedData, stopPolling]
  );

  const submitUpload = useCallback(
    async (file) => {
      const formData = new FormData();
      formData.append('file', {
        uri: file.uri,
        name: file.name,
        type: file.mimeType || 'application/octet-stream',
      });

      setUploading(true);
      try {
        const res = await api.post('/upload?auto_commit=false', formData, {
          headers: { 'Content-Type': 'multipart/form-data' },
          timeout: 60000,
        });
        const { job_id, status } = res.data;
        if (status === 'COMPLETED') {
          setUploading(false);
          handleCompletedData(job_id, res.data);
        } else {
          startPolling(job_id);
        }
        return { success: true, ...res.data };
      } catch (err) {
        setUploading(false);
        Alert.alert('Lỗi upload', err.response?.data?.detail || err.message);
        return { success: false, error: err.message };
      }
    },
    [handleCompletedData, startPolling]
  );

  return (
    <UploadContext.Provider
      value={{
        reviewTransactions,
        setReviewTransactions,
        uploading,
        submitUpload,
        refreshTrigger,
        triggerRefresh,
      }}
    >
      {children}
    </UploadContext.Provider>
  );
}
