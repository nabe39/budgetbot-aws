import React, { useMemo, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Modal,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TouchableOpacity,
  View,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import api from '../api/client';
import { useUpload } from '../context/UploadContext';
import { useLanguage } from '../context/LanguageContext';
import { formatCurrency } from '../utils/format';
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

const EXPENSE_CATEGORIES = [
  'Food',
  'Transport',
  'Shopping',
  'Utilities',
  'Entertainment',
  'Health',
  'Subscriptions',
];

export default function ReviewModal() {
  const insets = useSafeAreaInsets();
  const { reviewTransactions, setReviewTransactions, triggerRefresh } = useUpload();
  const { t, getCategoryName, getConfidenceLabel } = useLanguage();
  const [activeTab, setActiveTab] = useState('all'); // 'all' | 'attention' | 'high'
  const [saving, setSaving] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [catTarget, setCatTarget] = useState(null); // { originalIndex, currentCat }

  const attentionCount = useMemo(() => {
    if (!Array.isArray(reviewTransactions)) return 0;
    return reviewTransactions.filter((x) => (x.confidence || '').toLowerCase() !== 'high').length;
  }, [reviewTransactions]);

  const highCount = useMemo(() => {
    if (!Array.isArray(reviewTransactions)) return 0;
    return reviewTransactions.filter((x) => (x.confidence || '').toLowerCase() === 'high').length;
  }, [reviewTransactions]);

  const summary = useMemo(() => {
    let inc = 0;
    let exp = 0;
    if (Array.isArray(reviewTransactions)) {
      for (const item of reviewTransactions) {
        const amt = Number(item.amount) || 0;
        if (item.category === 'Income' || amt > 0) inc += Math.abs(amt);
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
        const conf = (item.confidence || '').toLowerCase();
        if (activeTab === 'attention') return conf !== 'high';
        if (activeTab === 'high') return conf === 'high';
        return true;
      });
  }, [reviewTransactions, activeTab]);

  const handleCategoryChange = (originalIndex, newCat) => {
    setReviewTransactions((prev) => {
      const updated = [...prev];
      const prevItem = updated[originalIndex];
      if (!prevItem) return prev;
      const item = {
        ...prevItem,
        originalCategory: prevItem.originalCategory ?? prevItem.category,
        category: newCat,
      };
      if (newCat === 'Income') {
        item.amount = Math.abs(Number(item.amount) || 0);
      } else if (EXPENSE_CATEGORIES.includes(newCat)) {
        item.amount = -Math.abs(Number(item.amount) || 0);
      }
      updated[originalIndex] = item;
      return updated;
    });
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
        onPress: () => setReviewTransactions([]),
      },
    ]);
  };

  const handleSaveAll = async () => {
    if (!reviewTransactions || reviewTransactions.length === 0) return;
    setSaving(true);
    setErrorMsg('');
    try {
      const cleanTxns = reviewTransactions.map(({ jobId, ...rest }) => {
        let amt = Number(rest.amount) || 0;
        if (rest.category === 'Income') {
          amt = Math.abs(amt);
        } else if (EXPENSE_CATEGORIES.includes(rest.category)) {
          amt = -Math.abs(amt);
        }
        return {
          date: rest.date,
          description: rest.description,
          amount: amt,
          category: rest.category || 'Other',
          confidence: 'high',
          engine: 'user_confirmed',
          ...(rest.confidence ? { original_confidence: rest.confidence } : {}),
          ...(rest.originalCategory && rest.originalCategory !== rest.category
            ? { original_category: rest.originalCategory }
            : {}),
        };
      });

      await api.post('/transactions/batch', { transactions: cleanTxns }, { timeout: 120000 });
      setReviewTransactions([]);
      triggerRefresh();
      Alert.alert(t('common.success'), t('review.saved_success').replace('{count}', String(cleanTxns.length)));
    } catch (err) {
      setErrorMsg(t('review.batch_failed') + (err.response?.data?.detail || err.message));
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

  const visible = Array.isArray(reviewTransactions) && reviewTransactions.length > 0;

  return (
    <Modal visible={visible} animationType="slide" onRequestClose={handleDiscard}>
      <View style={styles.container}>
        {/* Header */}
        <View style={[styles.header, { paddingTop: Math.max(insets.top, 16) + 10 }]}>
          <View style={{ flex: 1 }}>
            <Text style={styles.title}>{t('review.title')}</Text>
            <Text style={styles.subtitle}>
              {t('review.subtitle').replace('{count}', String(reviewTransactions.length))}
            </Text>
          </View>
          <TouchableOpacity style={styles.closeBtn} onPress={handleDiscard} disabled={saving}>
            <Ionicons name="close" size={22} color={COLORS.textMain} />
          </TouchableOpacity>
        </View>

        {/* Summary Strip */}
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

        {/* Filter Tabs */}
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

        {errorMsg ? <Text style={styles.errorText}>{errorMsg}</Text> : null}

        {/* List */}
        <ScrollView contentContainerStyle={styles.listContent}>
          {visibleTransactions.map((txn) => {
            const amt = Number(txn.amount) || 0;
            const isIn = txn.category === 'Income' || amt > 0;
            const confSt = getConfStyle(txn.confidence);
            return (
              <View key={txn.originalIndex} style={styles.rowCard}>
                <View style={styles.rowTop}>
                  <View style={{ flex: 1 }}>
                    <Text style={styles.rowDesc}>{txn.description}</Text>
                    <Text style={styles.rowDate}>{txn.date}</Text>
                  </View>
                  <Text style={[styles.rowAmt, { color: isIn ? COLORS.success : COLORS.error }]}>
                    {isIn ? '+' : '-'}
                    {formatCurrency(Math.abs(amt))}
                  </Text>
                </View>

                <View style={styles.rowBottom}>
                  <View style={[styles.confBadge, { backgroundColor: confSt.bg }]}>
                    <Text style={[styles.confText, { color: confSt.color }]}>
                      {getConfidenceLabel(txn.confidence || 'low')}
                    </Text>
                  </View>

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
                    <Ionicons name="chevron-down" size={14} color={COLORS.textMuted} />
                  </TouchableOpacity>

                  <TouchableOpacity
                    style={styles.removeBtn}
                    disabled={saving}
                    onPress={() => handleRemoveRow(txn.originalIndex)}
                  >
                    <Ionicons name="trash-outline" size={17} color={COLORS.error} />
                  </TouchableOpacity>
                </View>
              </View>
            );
          })}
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
      </View>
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
  title: { fontSize: 18, fontWeight: '800', color: COLORS.textMain },
  subtitle: { fontSize: 12, color: COLORS.textMuted, marginTop: 2 },
  closeBtn: { padding: 6, borderRadius: 10, backgroundColor: 'rgba(0,0,0,0.05)' },

  summaryRow: { flexDirection: 'row', gap: 8, padding: 12 },
  summaryPill: {
    flex: 1,
    backgroundColor: '#fff',
    borderRadius: 12,
    padding: 10,
    borderWidth: 1,
    borderColor: 'rgba(226, 232, 240, 0.9)',
  },
  sumLabel: { fontSize: 10, fontWeight: '700', color: COLORS.textMuted, textTransform: 'uppercase' },
  sumVal: { fontSize: 13, fontWeight: '800', marginTop: 3 },

  tabGroup: {
    flexDirection: 'row',
    marginHorizontal: 12,
    marginBottom: 10,
    backgroundColor: 'rgba(255,255,255,0.7)',
    borderRadius: 12,
    padding: 4,
  },
  tabBtn: { flex: 1, paddingVertical: 8, borderRadius: 9, alignItems: 'center' },
  tabBtnActive: { backgroundColor: COLORS.primary },
  tabText: { fontSize: 11, fontWeight: '600', color: COLORS.textMuted },
  tabTextActive: { color: '#fff', fontWeight: '700' },

  errorText: { color: COLORS.error, fontSize: 12, paddingHorizontal: 16, marginBottom: 6 },
  listContent: { padding: 12, gap: 10, paddingBottom: 24 },
  rowCard: {
    backgroundColor: '#fff',
    borderRadius: 14,
    padding: 12,
    borderWidth: 1,
    borderColor: 'rgba(226, 232, 240, 0.9)',
    gap: 8,
  },
  rowTop: { flexDirection: 'row', justifyContent: 'space-between', gap: 10 },
  rowDesc: { fontSize: 14, fontWeight: '700', color: COLORS.textMain },
  rowDate: { fontSize: 11, color: COLORS.textMuted, marginTop: 2 },
  rowAmt: { fontSize: 14, fontWeight: '800' },
  rowBottom: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  confBadge: { paddingHorizontal: 8, paddingVertical: 4, borderRadius: 8 },
  confText: { fontSize: 11, fontWeight: '700' },
  catBtn: {
    flex: 1,
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    backgroundColor: '#f8fafc',
    borderWidth: 1,
    borderColor: '#cbd5e1',
    borderRadius: 8,
    paddingHorizontal: 10,
    paddingVertical: 6,
  },
  catBtnText: { fontSize: 12, fontWeight: '600', color: COLORS.textMain },
  removeBtn: { padding: 6, borderRadius: 8, backgroundColor: 'rgba(220, 38, 38, 0.08)' },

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
});
