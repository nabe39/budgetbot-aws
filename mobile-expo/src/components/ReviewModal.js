import React, { useEffect, useMemo, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Image,
  KeyboardAvoidingView,
  Modal,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  TouchableOpacity,
  View,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import api from '../api/client';
import { useUpload } from '../context/UploadContext';
import { useLanguage } from '../context/LanguageContext';
import { useAuth } from '../context/AuthContext';
import { formatCurrency, formatApiError } from '../utils/format';
import DatePickerModal from './DatePickerModal';
import { COLORS } from '../theme';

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

function getLocalTodayIso() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

export default function ReviewModal() {
  const insets = useSafeAreaInsets();
  const { isAuthenticated } = useAuth();
  const { reviewTransactions, setReviewTransactions, triggerRefresh } = useUpload();
  const { t, getCategoryName, getConfidenceLabel } = useLanguage();
  const [activeTab, setActiveTab] = useState('all'); // 'all' | 'attention' | 'high'
  const [saving, setSaving] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [catTarget, setCatTarget] = useState(null); // { originalIndex, currentCat }
  const [dateTarget, setDateTarget] = useState(null); // { originalIndex, currentDate }
  const [selectedPreviewUrl, setSelectedPreviewUrl] = useState(null);
  const [zoomedImageUrl, setZoomedImageUrl] = useState(null);

  const attentionCount = useMemo(() => {
    if (!Array.isArray(reviewTransactions)) return 0;
    return reviewTransactions.filter((x) => (x.confidence || '').toLowerCase() !== 'high').length;
  }, [reviewTransactions]);

  const highCount = useMemo(() => {
    if (!Array.isArray(reviewTransactions)) return 0;
    return reviewTransactions.filter((x) => (x.confidence || '').toLowerCase() === 'high').length;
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
    return uniquePreviews.find((p) => p.url === selectedPreviewUrl) || uniquePreviews[0];
  }, [hasImagePreview, uniquePreviews, selectedPreviewUrl]);

  useEffect(() => {
    if (!hasImagePreview) {
      setSelectedPreviewUrl(null);
      setZoomedImageUrl(null);
      return;
    }
    if (!selectedPreviewUrl || !uniquePreviews.some((p) => p.url === selectedPreviewUrl)) {
      setSelectedPreviewUrl(uniquePreviews[0].url);
    }
  }, [hasImagePreview, uniquePreviews, selectedPreviewUrl]);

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
        if (isPos) inc += Math.abs(amt);
        else exp += Math.abs(amt);
      }
    }
    return { income: inc, expense: exp, net: inc - exp };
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

  const handleCategoryChange = (originalIndex, newCat) => {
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
      let nextCat = prevItem.category || 'Other';
      if (nextPositive && EXPENSE_CATEGORIES.has(nextCat)) {
        nextCat = 'Income';
      } else if (!nextPositive && nextCat === 'Income') {
        nextCat = 'Other';
      }
      return {
        ...prevItem,
        originalCategory: prevItem.originalCategory ?? prevItem.category,
        category: nextCat,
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
        return {
          ...prevItem,
          amount: 0,
          _amountEmpty: true,
          _isPositive: currentlyPositive,
          is_refund: Boolean(prevItem.is_refund && currentlyPositive),
        };
      }
      const absAmt = Number(digitsOnly);
      return {
        ...prevItem,
        amount: currentlyPositive ? absAmt : -absAmt,
        _amountEmpty: false,
        _isPositive: currentlyPositive,
        is_refund: Boolean(prevItem.is_refund && currentlyPositive),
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

  const handleDiscard = () => {
    Alert.alert(t('common.confirm'), t('review.discard_confirm'), [
      { text: t('txn.cancel'), style: 'cancel' },
      {
        text: t('review.discard_btn'),
        style: 'destructive',
        onPress: () => {
          setZoomedImageUrl(null);
          setReviewTransactions([]);
        },
      },
    ]);
  };

  const handleSaveAll = async () => {
    if (!reviewTransactions || reviewTransactions.length === 0) return;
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
          await api.post('/transactions/batch', { transactions: chunk }, { timeout: 120000 });
          savedCount += chunk.length;
        }
      } catch (chunkErr) {
        if (savedCount > 0) {
          setReviewTransactions((prev) => prev.slice(savedCount));
          triggerRefresh();
        }
        throw chunkErr;
      }
      setReviewTransactions([]);
      setZoomedImageUrl(null);
      triggerRefresh();
      Alert.alert(
        t('common.success'),
        t('review.saved_success').replace('{count}', String(cleanTxns.length))
      );
    } catch (err) {
      setErrorMsg(t('review.batch_failed') + formatApiError(err, err.message));
    } finally {
      setSaving(false);
    }
  };

  const getConfStyle = (conf) => {
    const c = (conf || 'low').toLowerCase();
    if (c === 'high') return { bg: 'rgba(5, 150, 105, 0.14)', color: COLORS.success };
    if (c === 'medium') return { bg: 'rgba(217, 119, 6, 0.14)', color: COLORS.warn };
    return { bg: 'rgba(220, 38, 38, 0.14)', color: COLORS.error };
  };

  const visible = isAuthenticated && Array.isArray(reviewTransactions) && reviewTransactions.length > 0;
  const isMulti = visible && reviewTransactions.length > 1;

  if (!isAuthenticated) return null;

  return (
    <Modal visible={visible} animationType="slide" onRequestClose={handleDiscard}>
      <KeyboardAvoidingView
        style={styles.container}
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
      >
        {/* Header */}
        <View style={[styles.header, { paddingTop: Math.max(insets.top, 16) + 10 }]}>
          <View style={styles.headerIconBox}>
            <Ionicons
              name={hasImagePreview ? 'receipt-outline' : 'document-text-outline'}
              size={20}
              color={COLORS.accentLimeBright}
            />
          </View>
          <View style={{ flex: 1 }}>
            <Text style={styles.title} numberOfLines={1}>
              {hasImagePreview ? t('review.title_receipt') : t('review.title')}
            </Text>
            <Text style={styles.subtitle}>
              {t('review.subtitle').replace('{count}', String(reviewTransactions.length))}
            </Text>
          </View>
          <TouchableOpacity style={styles.closeBtn} onPress={handleDiscard} disabled={saving}>
            <Ionicons name="close" size={22} color={COLORS.textMain} />
          </TouchableOpacity>
        </View>

        <ScrollView
          contentContainerStyle={styles.scrollContent}
          keyboardShouldPersistTaps="handled"
          showsVerticalScrollIndicator={false}
        >
          {/* Multi-row Summary Strip & Filter Tabs */}
          {isMulti && (
            <>
              <View style={styles.summaryRow}>
                <View style={styles.summaryPill}>
                  <Text style={styles.sumLabel}>{t('txn.total_income')}</Text>
                  <Text style={[styles.sumVal, { color: COLORS.success }]}>
                    +{formatCurrency(summary.income)}
                  </Text>
                </View>
                <View style={styles.summaryPill}>
                  <Text style={styles.sumLabel}>{t('txn.total_expense')}</Text>
                  <Text style={[styles.sumVal, { color: COLORS.error }]}>
                    -{formatCurrency(summary.expense)}
                  </Text>
                </View>
                <View style={styles.summaryPill}>
                  <Text style={styles.sumLabel}>{t('txn.net_balance')}</Text>
                  <Text
                    style={[
                      styles.sumVal,
                      { color: summary.net >= 0 ? COLORS.success : COLORS.error },
                    ]}
                  >
                    {summary.net >= 0 ? '+' : '-'}
                    {formatCurrency(Math.abs(summary.net))}
                  </Text>
                </View>
              </View>

              <View style={styles.tabGroup}>
                <TouchableOpacity
                  style={[styles.tabBtn, activeTab === 'all' && styles.tabBtnActive]}
                  onPress={() => setActiveTab('all')}
                >
                  <Text style={[styles.tabText, activeTab === 'all' && styles.tabTextActive]}>
                    {t('review.tab_all')} ({reviewTransactions.length})
                  </Text>
                </TouchableOpacity>
                <TouchableOpacity
                  style={[styles.tabBtn, activeTab === 'attention' && styles.tabBtnActive]}
                  onPress={() => setActiveTab('attention')}
                >
                  <Text style={[styles.tabText, activeTab === 'attention' && styles.tabTextActive]}>
                    {t('review.tab_attention')} ({attentionCount})
                  </Text>
                </TouchableOpacity>
                <TouchableOpacity
                  style={[styles.tabBtn, activeTab === 'high' && styles.tabBtnActive]}
                  onPress={() => setActiveTab('high')}
                >
                  <Text style={[styles.tabText, activeTab === 'high' && styles.tabTextActive]}>
                    {t('review.tab_high')} ({highCount})
                  </Text>
                </TouchableOpacity>
              </View>
            </>
          )}

          {errorMsg ? (
            <View style={styles.errorBanner}>
              <Ionicons name="alert-circle" size={16} color={COLORS.error} />
              <Text style={styles.errorText}>{errorMsg}</Text>
            </View>
          ) : null}

          {/* Receipt Image Preview Pane (synced with Web ReviewModal.jsx) */}
          {hasImagePreview && activePreview && (
            <View style={styles.previewCard}>
              <TouchableOpacity
                style={styles.previewFrame}
                activeOpacity={0.85}
                onPress={() => setZoomedImageUrl(activePreview.url)}
              >
                <Image
                  source={{ uri: activePreview.url }}
                  style={styles.previewImg}
                  resizeMode="contain"
                />
                <View style={styles.zoomPill}>
                  <Ionicons name="search-outline" size={13} color="#fff" />
                  <Text style={styles.zoomPillText}>{t('review.zoom_hint')}</Text>
                </View>
              </TouchableOpacity>

              <View style={styles.previewCaptionRow}>
                <Ionicons name="image-outline" size={14} color={COLORS.textMuted} />
                <Text style={styles.previewCaption} numberOfLines={1}>
                  {activePreview.filename}
                </Text>
              </View>

              {uniquePreviews.length > 1 && (
                <ScrollView
                  horizontal
                  showsHorizontalScrollIndicator={false}
                  contentContainerStyle={styles.thumbsRow}
                >
                  {uniquePreviews.map((p) => {
                    const isAct = activePreview.url === p.url;
                    return (
                      <TouchableOpacity
                        key={p.url}
                        style={[styles.thumbBtn, isAct && styles.thumbBtnActive]}
                        onPress={() => setSelectedPreviewUrl(p.url)}
                      >
                        <Image source={{ uri: p.url }} style={styles.thumbImg} resizeMode="cover" />
                      </TouchableOpacity>
                    );
                  })}
                </ScrollView>
              )}
            </View>
          )}

          {/* Editable Transaction Cards */}
          {visibleTransactions.length === 0 ? (
            <View style={styles.emptyBox}>
              <Ionicons name="folder-open-outline" size={28} color={COLORS.textMuted} />
              <Text style={styles.emptyText}>{t('review.empty_filter')}</Text>
            </View>
          ) : (
            visibleTransactions.map((txn) => {
              const isIn =
                typeof txn._isPositive === 'boolean'
                  ? txn._isPositive
                  : txn.category === 'Income' || Number(txn.amount) > 0;
              const confSt = getConfStyle(txn.confidence);
              const isSelectedCard = hasImagePreview && txn.previewUrl && activePreview?.url === txn.previewUrl;

              return (
                <Pressable
                  key={txn.originalIndex}
                  style={[styles.rowCard, isSelectedCard && styles.rowCardActive]}
                  onPress={() => txn.previewUrl && setSelectedPreviewUrl(txn.previewUrl)}
                >
                  {/* Top Badges & Delete */}
                  <View style={styles.cardTopRow}>
                    <View style={styles.cardBadgesLeft}>
                      <TouchableOpacity
                        style={[
                          styles.typePill,
                          {
                            backgroundColor: isIn
                              ? 'rgba(77, 124, 15, 0.12)'
                              : 'rgba(220, 38, 38, 0.10)',
                          },
                        ]}
                        disabled={saving}
                        onPress={() => handleToggleSign(txn.originalIndex)}
                      >
                        <Ionicons
                          name={isIn ? 'arrow-down-outline' : 'arrow-up-outline'}
                          size={12}
                          color={isIn ? COLORS.success : COLORS.error}
                        />
                        <Text
                          style={[
                            styles.typePillText,
                            { color: isIn ? COLORS.success : COLORS.error },
                          ]}
                        >
                          {isIn ? t('review.type_income') : t('review.type_expense')}
                        </Text>
                      </TouchableOpacity>

                      <View style={[styles.confBadge, { backgroundColor: confSt.bg }]}>
                        <Text style={[styles.confText, { color: confSt.color }]}>
                          {getConfidenceLabel(txn.confidence || 'low')}
                        </Text>
                      </View>
                    </View>

                    {isMulti && (
                      <TouchableOpacity
                        style={styles.removeBtn}
                        disabled={saving}
                        onPress={() => handleRemoveRow(txn.originalIndex)}
                      >
                        <Ionicons name="trash-outline" size={16} color={COLORS.error} />
                      </TouchableOpacity>
                    )}
                  </View>

                  {/* Description Input */}
                  <View style={styles.fieldBlock}>
                    <Text style={styles.fieldLabel}>{t('review.field_desc')}</Text>
                    <TextInput
                      style={styles.textInput}
                      value={txn.description || ''}
                      onChangeText={(val) => handleDescriptionChange(txn.originalIndex, val)}
                      editable={!saving}
                      placeholder={t('review.default_desc')}
                      placeholderTextColor={COLORS.textMuted}
                    />
                  </View>

                  {/* Amount & Date Row */}
                  <View style={styles.fieldGridRow}>
                    <View style={[styles.fieldBlock, { flex: 1.15 }]}>
                      <Text style={styles.fieldLabel}>{t('review.field_amount')}</Text>
                      <View
                        style={[
                          styles.amountWrap,
                          { borderColor: isIn ? 'rgba(77, 124, 15, 0.35)' : 'rgba(220, 38, 38, 0.32)' },
                        ]}
                      >
                        <Text
                          style={[
                            styles.amountSign,
                            { color: isIn ? COLORS.success : COLORS.error },
                          ]}
                        >
                          {isIn ? '+' : '-'}
                        </Text>
                        <TextInput
                          style={[
                            styles.amountInput,
                            { color: isIn ? COLORS.success : COLORS.error },
                          ]}
                          keyboardType="numeric"
                          value={txn._amountEmpty ? '' : formatAmountDigits(txn.amount)}
                          onChangeText={(val) => handleAmountChange(txn.originalIndex, val)}
                          editable={!saving}
                          placeholder="0"
                          placeholderTextColor={COLORS.textMuted}
                        />
                        <Text style={styles.amountSuffix}>đ</Text>
                      </View>
                    </View>

                    <View style={[styles.fieldBlock, { flex: 0.95 }]}>
                      <Text style={styles.fieldLabel}>{t('review.field_date')}</Text>
                      <TouchableOpacity
                        style={styles.dateBtn}
                        disabled={saving}
                        onPress={() =>
                          setDateTarget({
                            originalIndex: txn.originalIndex,
                            currentDate: txn.date || getLocalTodayIso(),
                          })
                        }
                      >
                        <Ionicons name="calendar-outline" size={14} color={COLORS.textMuted} />
                        <Text style={styles.dateBtnText} numberOfLines={1}>
                          {txn.date || 'YYYY-MM-DD'}
                        </Text>
                      </TouchableOpacity>
                    </View>
                  </View>

                  {/* Category Dropdown */}
                  <View style={styles.fieldBlock}>
                    <Text style={styles.fieldLabel}>{t('review.field_category')}</Text>
                    <TouchableOpacity
                      style={styles.catBtn}
                      disabled={saving}
                      onPress={() =>
                        setCatTarget({
                          originalIndex: txn.originalIndex,
                          currentCat: txn.category || 'Other',
                        })
                      }
                    >
                      <Text style={styles.catBtnText}>
                        {getCategoryName(txn.category || 'Other')}
                      </Text>
                      <Ionicons name="chevron-down" size={15} color={COLORS.textMuted} />
                    </TouchableOpacity>
                  </View>
                </Pressable>
              );
            })
          )}
        </ScrollView>

        {/* Footer */}
        <View style={[styles.footer, { paddingBottom: Math.max(insets.bottom, 14) + 6 }]}>
          <TouchableOpacity style={styles.discardBtn} onPress={handleDiscard} disabled={saving}>
            <Text style={styles.discardText}>{t('review.discard_btn')}</Text>
          </TouchableOpacity>
          <TouchableOpacity
            style={[styles.saveBtn, saving && { opacity: 0.7 }]}
            onPress={handleSaveAll}
            disabled={saving}
          >
            {saving ? (
              <ActivityIndicator color="#fff" size="small" />
            ) : (
              <Text style={styles.saveText}>
                {t('review.save_btn').replace('{count}', String(reviewTransactions.length))}
              </Text>
            )}
          </TouchableOpacity>
        </View>

        {/* Category Picker Modal */}
        <Modal
          visible={!!catTarget}
          transparent
          animationType="fade"
          onRequestClose={() => setCatTarget(null)}
        >
          <Pressable style={styles.modalBackdrop} onPress={() => setCatTarget(null)}>
            <Pressable style={styles.pickerModal} onPress={() => {}}>
              <Text style={styles.pickerTitle}>{t('txn.field_category')}</Text>
              <ScrollView style={{ maxHeight: 340 }}>
                {STANDARD_CATEGORIES.map((cat) => (
                  <TouchableOpacity
                    key={cat}
                    style={[
                      styles.pickerOption,
                      catTarget?.currentCat === cat && styles.pickerOptionActive,
                    ]}
                    onPress={() => {
                      handleCategoryChange(catTarget.originalIndex, cat);
                      setCatTarget(null);
                    }}
                  >
                    <Text style={styles.pickerOptionText}>{getCategoryName(cat)}</Text>
                  </TouchableOpacity>
                ))}
              </ScrollView>
            </Pressable>
          </Pressable>
        </Modal>

        {/* Date Picker Modal */}
        <DatePickerModal
          visible={!!dateTarget}
          value={dateTarget?.currentDate}
          onClose={() => setDateTarget(null)}
          onSelect={(newDate) => {
            if (dateTarget) {
              handleDateChange(dateTarget.originalIndex, newDate);
            }
            setDateTarget(null);
          }}
        />

        {/* Fullscreen Zoom Lightbox Modal */}
        <Modal
          visible={!!zoomedImageUrl}
          transparent
          animationType="fade"
          onRequestClose={() => setZoomedImageUrl(null)}
        >
          <View style={styles.lightboxOverlay}>
            <TouchableOpacity
              style={[styles.lightboxCloseBtn, { top: Math.max(insets.top, 16) + 10 }]}
              onPress={() => setZoomedImageUrl(null)}
            >
              <Ionicons name="close" size={24} color="#fff" />
            </TouchableOpacity>
            {zoomedImageUrl && (
              <Image
                source={{ uri: zoomedImageUrl }}
                style={styles.lightboxImg}
                resizeMode="contain"
              />
            )}
          </View>
        </Modal>
      </KeyboardAvoidingView>
    </Modal>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: '#f7f7f5' },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 12,
    paddingHorizontal: 16,
    paddingBottom: 14,
    borderBottomWidth: 1,
    borderBottomColor: 'rgba(15, 23, 42, 0.08)',
    backgroundColor: '#fff',
  },
  headerIconBox: {
    width: 38,
    height: 38,
    borderRadius: 12,
    backgroundColor: COLORS.primary,
    alignItems: 'center',
    justifyContent: 'center',
  },
  title: { fontSize: 17, fontWeight: '800', color: COLORS.textMain },
  subtitle: { fontSize: 12, color: COLORS.textMuted, marginTop: 2 },
  closeBtn: { padding: 6, borderRadius: 10, backgroundColor: 'rgba(0,0,0,0.05)' },

  scrollContent: { padding: 12, gap: 12, paddingBottom: 28 },

  summaryRow: { flexDirection: 'row', gap: 8 },
  summaryPill: {
    flex: 1,
    backgroundColor: '#fff',
    borderRadius: 12,
    padding: 10,
    borderWidth: 1,
    borderColor: '#e6e6e2',
  },
  sumLabel: { fontSize: 10, fontWeight: '700', color: COLORS.textMuted, textTransform: 'uppercase' },
  sumVal: { fontSize: 13, fontWeight: '800', marginTop: 3 },

  tabGroup: {
    flexDirection: 'row',
    backgroundColor: '#fff',
    borderRadius: 12,
    padding: 4,
    borderWidth: 1,
    borderColor: '#e6e6e2',
  },
  tabBtn: { flex: 1, paddingVertical: 8, borderRadius: 9, alignItems: 'center' },
  tabBtnActive: { backgroundColor: COLORS.primary },
  tabText: { fontSize: 11, fontWeight: '600', color: COLORS.textMuted },
  tabTextActive: { color: '#fff', fontWeight: '700' },

  errorBanner: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    backgroundColor: '#fef2f2',
    borderWidth: 1,
    borderColor: '#fecaca',
    borderRadius: 12,
    padding: 10,
  },
  errorText: { flex: 1, color: COLORS.error, fontSize: 12, fontWeight: '600' },

  previewCard: {
    backgroundColor: '#fff',
    borderRadius: 16,
    padding: 10,
    borderWidth: 1,
    borderColor: '#e6e6e2',
    gap: 8,
  },
  previewFrame: {
    width: '100%',
    height: 220,
    borderRadius: 12,
    backgroundColor: '#111214',
    overflow: 'hidden',
    position: 'relative',
  },
  previewImg: { width: '100%', height: '100%' },
  zoomPill: {
    position: 'absolute',
    right: 10,
    bottom: 10,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    backgroundColor: 'rgba(17, 18, 20, 0.78)',
    paddingHorizontal: 10,
    paddingVertical: 5,
    borderRadius: 999,
  },
  zoomPillText: { color: '#fff', fontSize: 11, fontWeight: '600' },
  previewCaptionRow: { flexDirection: 'row', alignItems: 'center', gap: 6, paddingHorizontal: 2 },
  previewCaption: { flex: 1, fontSize: 12, color: COLORS.textMuted, fontWeight: '600' },
  thumbsRow: { gap: 8, paddingTop: 2 },
  thumbBtn: {
    width: 52,
    height: 52,
    borderRadius: 10,
    overflow: 'hidden',
    borderWidth: 2,
    borderColor: 'transparent',
  },
  thumbBtnActive: { borderColor: COLORS.accentLimeBright },
  thumbImg: { width: '100%', height: '100%' },

  emptyBox: {
    alignItems: 'center',
    justifyContent: 'center',
    paddingVertical: 32,
    gap: 8,
    backgroundColor: '#fff',
    borderRadius: 14,
    borderWidth: 1,
    borderColor: '#e6e6e2',
  },
  emptyText: { fontSize: 13, color: COLORS.textMuted, fontWeight: '600' },

  rowCard: {
    backgroundColor: '#fff',
    borderRadius: 16,
    padding: 14,
    borderWidth: 1,
    borderColor: '#e6e6e2',
    gap: 10,
  },
  rowCardActive: {
    borderColor: COLORS.accentMoss,
  },
  cardTopRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
  },
  cardBadgesLeft: { flexDirection: 'row', alignItems: 'center', gap: 8, flexWrap: 'wrap' },
  typePill: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 4,
    paddingHorizontal: 9,
    paddingVertical: 5,
    borderRadius: 999,
  },
  typePillText: { fontSize: 11, fontWeight: '700' },
  confBadge: { paddingHorizontal: 8, paddingVertical: 4, borderRadius: 8 },
  confText: { fontSize: 11, fontWeight: '700' },
  removeBtn: { padding: 6, borderRadius: 8, backgroundColor: 'rgba(220, 38, 38, 0.08)' },

  fieldBlock: { gap: 4 },
  fieldLabel: {
    fontSize: 11,
    fontWeight: '700',
    color: COLORS.textMuted,
    textTransform: 'uppercase',
    letterSpacing: 0.3,
  },
  textInput: {
    backgroundColor: '#fafaf8',
    borderWidth: 1,
    borderColor: '#d4d4ce',
    borderRadius: 10,
    paddingHorizontal: 11,
    paddingVertical: 9,
    fontSize: 14,
    fontWeight: '600',
    color: COLORS.textMain,
  },
  fieldGridRow: { flexDirection: 'row', gap: 10 },
  amountWrap: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: '#fafaf8',
    borderWidth: 1,
    borderRadius: 10,
    paddingHorizontal: 10,
  },
  amountSign: { fontSize: 15, fontWeight: '800', marginRight: 2 },
  amountInput: {
    flex: 1,
    paddingVertical: 9,
    fontSize: 14,
    fontWeight: '800',
  },
  amountSuffix: { fontSize: 13, fontWeight: '700', color: COLORS.textMuted, marginLeft: 2 },
  dateBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    backgroundColor: '#fafaf8',
    borderWidth: 1,
    borderColor: '#d4d4ce',
    borderRadius: 10,
    paddingHorizontal: 10,
    paddingVertical: 10,
  },
  dateBtnText: { fontSize: 13, fontWeight: '600', color: COLORS.textMain },
  catBtn: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    backgroundColor: '#fafaf8',
    borderWidth: 1,
    borderColor: '#d4d4ce',
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 10,
  },
  catBtnText: { fontSize: 13, fontWeight: '600', color: COLORS.textMain },

  footer: {
    flexDirection: 'row',
    gap: 10,
    padding: 14,
    backgroundColor: '#fff',
    borderTopWidth: 1,
    borderTopColor: 'rgba(15, 23, 42, 0.08)',
  },
  discardBtn: {
    flex: 1,
    paddingVertical: 12,
    borderRadius: 12,
    backgroundColor: 'rgba(0,0,0,0.06)',
    alignItems: 'center',
  },
  discardText: { fontSize: 14, fontWeight: '700', color: COLORS.textMuted },
  saveBtn: {
    flex: 2,
    paddingVertical: 12,
    borderRadius: 12,
    backgroundColor: COLORS.primary,
    alignItems: 'center',
  },
  saveText: { fontSize: 14, fontWeight: '700', color: '#fff' },

  modalBackdrop: {
    flex: 1,
    backgroundColor: 'rgba(15, 23, 42, 0.4)',
    justifyContent: 'center',
    alignItems: 'center',
    padding: 20,
  },
  pickerModal: { width: '100%', maxWidth: 320, backgroundColor: '#fff', borderRadius: 18, padding: 14 },
  pickerTitle: { fontSize: 16, fontWeight: '800', color: COLORS.textMain, marginBottom: 10 },
  pickerOption: { paddingVertical: 10, paddingHorizontal: 12, borderRadius: 10 },
  pickerOptionActive: { backgroundColor: 'rgba(77, 124, 15, 0.1)' },
  pickerOptionText: { fontSize: 14, fontWeight: '600', color: COLORS.textMain },

  lightboxOverlay: {
    flex: 1,
    backgroundColor: 'rgba(0, 0, 0, 0.94)',
    justifyContent: 'center',
    alignItems: 'center',
    padding: 16,
  },
  lightboxCloseBtn: {
    position: 'absolute',
    right: 16,
    zIndex: 10,
    width: 40,
    height: 40,
    borderRadius: 20,
    backgroundColor: 'rgba(255,255,255,0.18)',
    alignItems: 'center',
    justifyContent: 'center',
  },
  lightboxImg: { width: '100%', height: '82%' },
});
