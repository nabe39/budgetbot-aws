import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useFocusEffect } from '@react-navigation/native';
import {
  ActionSheetIOS,
  ActivityIndicator,
  Alert,
  Platform,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  TouchableOpacity,
  View,
} from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import { StatusBar } from 'expo-status-bar';
import { SafeAreaView } from 'react-native-safe-area-context';
import * as DocumentPicker from 'expo-document-picker';
import * as ImagePicker from 'expo-image-picker';
import { BarChart, PieChart } from 'react-native-gifted-charts';
import { Ionicons } from '@expo/vector-icons';
import api from '../api/client';
import { useAuth } from '../context/AuthContext';
import { useLanguage } from '../context/LanguageContext';
import { useUpload } from '../context/UploadContext';
import { formatCurrency, formatShortVND } from '../utils/format';
import GlassCard from '../components/GlassCard';
import CalendarPickerModal from '../components/CalendarPickerModal';
import BudgetJars503020 from '../components/BudgetJars503020';
import { COLORS, SYNEX_CHART_COLORS } from '../theme';

export default function OverviewScreen({ navigation }) {
  const { user, logout } = useAuth();
  const { t, getCategoryName, language, toggleLanguage } = useLanguage();
  const { submitUploadBatch, uploading, batchProgress, refreshTrigger } = useUpload();
  const [summaryData, setSummaryData] = useState(null);

  const currentMonthStr = useMemo(() => {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
  }, []);

  const previousMonthStr = useMemo(() => {
    const now = new Date();
    const d = new Date(now.getFullYear(), now.getMonth() - 1, 1);
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
  }, []);

  // Default to current month, matching Web Overview.jsx
  const [periodMode, setPeriodMode] = useState('month'); // 'month' | 'all' | 'year'
  const [month, setMonth] = useState(() => {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
  });
  const [loading, setLoading] = useState(false);
  const [isCalendarOpen, setIsCalendarOpen] = useState(false);
  const [selectedTrend, setSelectedTrend] = useState(null);

  const isCustomPeriod = Boolean(month) && month !== currentMonthStr && month !== previousMonthStr;

  const availableMonthsSet = useMemo(() => {
    if (Array.isArray(summaryData?.available_months) && summaryData.available_months.length > 0) {
      return new Set(summaryData.available_months);
    }
    if (!summaryData?.monthly_trends) return new Set();
    return new Set(summaryData.monthly_trends.map((item) => item.month));
  }, [summaryData]);

  // Build chart trends:
  // - All-time mode with multi-year data: show chronological active months (up to last 12) so prior years aren't hidden.
  // - Month/year mode (or single-year all-time): show all 12 months (01..12) of the target calendar year.
  const last12MonthsTrends = useMemo(() => {
    const trends = summaryData?.monthly_trends || [];
    if (!month && trends.length > 0) {
      const years = new Set(
        trends.map((item) => String(item.month || '').slice(0, 4)).filter(Boolean)
      );
      if (years.size > 1) {
        return [...trends]
          .sort((a, b) => String(a.month).localeCompare(String(b.month)))
          .slice(-12);
      }
    }

    const trendMap = new Map(trends.map((item) => [item.month, item]));
    let targetYear = parseInt(currentMonthStr.slice(0, 4), 10);
    if (month && month.length >= 4) {
      const selectedY = parseInt(month.slice(0, 4), 10);
      if (!Number.isNaN(selectedY)) targetYear = selectedY;
    } else if (trends.length > 0) {
      const latestY = parseInt(trends[trends.length - 1].month.slice(0, 4), 10);
      if (!Number.isNaN(latestY) && latestY > targetYear) targetYear = latestY;
    }

    const result = [];
    for (let m = 1; m <= 12; m++) {
      const mKey = `${targetYear}-${String(m).padStart(2, '0')}`;
      const existing = trendMap.get(mKey);
      result.push(existing || { month: mKey, income: 0, expense: 0, net: 0 });
    }
    return result;
  }, [summaryData, currentMonthStr, month]);

  const requestSeqRef = useRef(0);
  const hasMountedRef = useRef(false);

  const fetchSummary = useCallback(async () => {
    const seq = ++requestSeqRef.current;
    setLoading(true);
    try {
      const suffix = month ? `?month=${month}` : '';
      const res = await api.get(`/summary${suffix}`);
      if (seq !== requestSeqRef.current) return;
      setSummaryData(res.data);
    } catch {
      if (seq !== requestSeqRef.current) return;
      setSummaryData(null);
    } finally {
      if (seq === requestSeqRef.current) {
        setLoading(false);
      }
    }
  }, [month]);

  useEffect(() => {
    setSelectedTrend(null);
    fetchSummary();
  }, [fetchSummary, refreshTrigger]);

  useFocusEffect(
    useCallback(() => {
      if (!hasMountedRef.current) {
        hasMountedRef.current = true;
        return;
      }
      fetchSummary();
    }, [fetchSummary])
  );

  const normalizeImageAssets = (assets = []) =>
    assets.map((asset, idx) => {
      const uriParts = (asset.uri || '').split('/');
      let name = asset.fileName || asset.name || uriParts[uriParts.length - 1] || `receipt_${Date.now()}_${idx + 1}.jpg`;
      // Convert .heic/.heif filenames to .jpg since quality < 1 re-encodes to JPEG on iOS
      if (/\.(heic|heif)$/i.test(name)) {
        name = name.replace(/\.(heic|heif)$/i, '.jpg');
      }
      const ext = name.split('.').pop()?.toLowerCase();
      const mimeType =
        ext === 'png'
          ? 'image/png'
          : ext === 'webp'
          ? 'image/webp'
          : 'image/jpeg';
      return {
        uri: asset.uri,
        name,
        mimeType: asset.mimeType && !/heic|heif/i.test(asset.mimeType) ? asset.mimeType : mimeType,
      };
    });

  const pickFromFiles = async () => {
    try {
      const result = await DocumentPicker.getDocumentAsync({
        multiple: true,
        type: [
          'text/csv',
          'text/plain',
          'application/pdf',
          'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
          'image/*',
        ],
      });
      if (result.canceled || !result.assets?.length) return;
      const preparedAssets = result.assets.map((asset, idx) => {
        const name = asset.name || asset.fileName || '';
        const isImg =
          (asset.mimeType && asset.mimeType.startsWith('image/')) ||
          /\.(png|jpe?g|webp|heic|heif)$/i.test(name);
        return isImg ? normalizeImageAssets([asset], idx)[0] : asset;
      });
      await submitUploadBatch(preparedAssets);
    } catch (err) {
      Alert.alert(language === 'vi' ? 'Lỗi upload' : 'Upload Error', err.message);
    }
  };

  const pickFromPhotoLibrary = async () => {
    try {
      const perm = await ImagePicker.requestMediaLibraryPermissionsAsync();
      if (!perm.granted) {
        Alert.alert(
          language === 'vi' ? 'Cần quyền truy cập ảnh' : 'Photo Access Required',
          language === 'vi'
            ? 'Vui lòng cấp quyền truy cập Thư viện ảnh trong Cài đặt để chọn ảnh hóa đơn.'
            : 'Please allow Photo Library access in Settings to select receipt photos.'
        );
        return;
      }
      const result = await ImagePicker.launchImageLibraryAsync({
        mediaTypes: ['images'],
        allowsMultipleSelection: true,
        quality: 0.85,
      });
      if (result.canceled || !result.assets?.length) return;
      await submitUploadBatch(normalizeImageAssets(result.assets));
    } catch (err) {
      Alert.alert(language === 'vi' ? 'Lỗi chọn ảnh' : 'Image Picker Error', err.message);
    }
  };

  const takeReceiptPhoto = async () => {
    try {
      const perm = await ImagePicker.requestCameraPermissionsAsync();
      if (!perm.granted) {
        Alert.alert(
          language === 'vi' ? 'Cần quyền camera' : 'Camera Access Required',
          language === 'vi'
            ? 'Vui lòng cấp quyền Camera trong Cài đặt để chụp ảnh hóa đơn.'
            : 'Please allow Camera access in Settings to take receipt photos.'
        );
        return;
      }
      const result = await ImagePicker.launchCameraAsync({
        mediaTypes: ['images'],
        quality: 0.85,
      });
      if (result.canceled || !result.assets?.length) return;
      await submitUploadBatch(normalizeImageAssets(result.assets));
    } catch (err) {
      Alert.alert(language === 'vi' ? 'Lỗi chụp ảnh' : 'Camera Error', err.message);
    }
  };

  const handleUpload = () => {
    const title = language === 'vi' ? 'Chọn nguồn tải lên' : 'Choose Upload Source';
    const optPhotos = language === 'vi' ? 'Chọn ảnh từ thư viện' : 'Choose from Photo Library';
    const optCamera = language === 'vi' ? 'Chụp ảnh hóa đơn' : 'Take Receipt Photo';
    const optFiles = language === 'vi' ? 'Chọn tệp (.csv, .xlsx, .txt, .pdf)' : 'Choose Files (.csv, .xlsx, .txt, .pdf)';
    const optCancel = language === 'vi' ? 'Hủy' : 'Cancel';

    if (Platform.OS === 'ios') {
      ActionSheetIOS.showActionSheetWithOptions(
        {
          title,
          options: [optPhotos, optCamera, optFiles, optCancel],
          cancelButtonIndex: 3,
        },
        (buttonIndex) => {
          if (buttonIndex === 0) pickFromPhotoLibrary();
          else if (buttonIndex === 1) takeReceiptPhoto();
          else if (buttonIndex === 2) pickFromFiles();
        }
      );
    } else {
      Alert.alert(
        title,
        language === 'vi'
          ? 'Bạn muốn chọn ảnh hóa đơn hay tệp sao kê?'
          : 'Select receipt photos or statement files:',
        [
          { text: optPhotos, onPress: pickFromPhotoLibrary },
          { text: optCamera, onPress: takeReceiptPhoto },
          { text: optFiles, onPress: pickFromFiles },
        ],
        { cancelable: true }
      );
    }
  };

  const formatPeriodLabel = (val) => {
    if (!val) return t('overview.pick_month');
    if (val.length === 4) {
      return language === 'vi' ? `Năm ${val}` : `Year ${val}`;
    }
    const [y, m] = val.split('-');
    return language === 'vi' ? `Tháng ${m}/${y}` : `${m}/${y}`;
  };

  const byCat = summaryData?.by_category || {};
  const hasData = !!summaryData && Object.keys(byCat).length > 0;

  const totalIncome =
    summaryData?.total_income ??
    Object.values(byCat)
      .filter((v) => (v?.total ?? 0) > 0)
      .reduce((s, v) => s + v.total, 0);

  const totalExpense =
    summaryData?.total_expense ??
    Object.values(byCat)
      .filter((v) => (v?.total ?? 0) < 0)
      .reduce((s, v) => s + Math.abs(v.total), 0);

  const net = summaryData?.net_savings ?? totalIncome - totalExpense;
  const savingsRate =
    summaryData?.savings_rate ??
    (totalIncome > 0 ? Math.round((net / totalIncome) * 100) : 0);

  let savingsBadge = {
    text: t('savings.outstanding'),
    bg: '#e4f0c5',
    color: COLORS.success,
  };
  if (savingsRate < 0) {
    savingsBadge = {
      text: t('savings.deficit'),
      bg: '#fee2e2',
      color: COLORS.error,
    };
  } else if (savingsRate < 20) {
    savingsBadge = {
      text: t('savings.low'),
      bg: '#fef3c7',
      color: COLORS.warn,
    };
  } else if (savingsRate < 50) {
    savingsBadge = {
      text: t('savings.healthy'),
      bg: '#e4f0c5',
      color: COLORS.success,
    };
  }

  const pieData = (
    Array.isArray(summaryData?.spending_allocation)
      ? summaryData.spending_allocation
          .filter((item) => item.category !== 'Income' && Number(item.amount) > 0)
          .map((item) => ({ cat: item.category, val: Number(item.amount) }))
      : Object.entries(byCat)
          .filter(([cat, val]) => cat !== 'Income' && (val?.total ?? 0) < 0)
          .map(([cat, val]) => ({ cat, val: Math.abs(val.total) }))
  )
    .sort((a, b) => b.val - a.val)
    .map((entry, idx) => ({
      value: entry.val,
      color: SYNEX_CHART_COLORS[idx % SYNEX_CHART_COLORS.length],
      label: getCategoryName(entry.cat),
    }));

  const barData = useMemo(() => {
    const items = [];
    last12MonthsTrends.forEach((mItem) => {
      const parts = (mItem.month || '').split('-');
      const shortLabel = parts.length === 2 ? `${parts[1]}/${parts[0].slice(2)}` : mItem.month;
      const isSelected = selectedTrend?.month === mItem.month;
      items.push({
        value: mItem.income || 0,
        label: shortLabel,
        spacing: 4,
        labelWidth: 36,
        frontColor: isSelected ? '#4d7c0f' : '#65a30d',
        onPress: () => setSelectedTrend(mItem),
      });
      items.push({
        value: mItem.expense || 0,
        frontColor: isSelected ? '#000000' : '#18191b',
        onPress: () => setSelectedTrend(mItem),
      });
    });
    return items;
  }, [last12MonthsTrends, selectedTrend]);

  return (
    <LinearGradient colors={COLORS.bgGradient} style={styles.container}>
      <StatusBar style="dark" />
      <SafeAreaView style={styles.safe} edges={['top']}>
        <ScrollView
          contentContainerStyle={styles.scroll}
          refreshControl={<RefreshControl refreshing={loading} onRefresh={fetchSummary} />}
        >
          {/* Editorial Header */}
          <View style={styles.header}>
            <View>
              <Text style={styles.headerEyebrow}>
                {language === 'vi' ? 'TỔNG QUAN TÀI CHÍNH' : 'WEALTH OVERVIEW'}
              </Text>
              <Text style={styles.title}>{t('overview.title')}</Text>
              <Text style={styles.welcome}>
                {user?.full_name || user?.username || 'BudgetBot'}
              </Text>
            </View>
            <View style={styles.headerActions}>
              <TouchableOpacity style={styles.langPill} onPress={toggleLanguage}>
                <Text style={styles.langLabel}>{language.toUpperCase()}</Text>
              </TouchableOpacity>
              <TouchableOpacity style={styles.iconBtn} onPress={logout}>
                <Ionicons name="log-out-outline" size={18} color={COLORS.textSecondary} />
              </TouchableOpacity>
            </View>
          </View>

          {/* Card 1: Compact Synex Upload Bar */}
          <GlassCard style={styles.uploadCard}>
            <TouchableOpacity
              style={styles.uploadRow}
              onPress={handleUpload}
              disabled={uploading}
              activeOpacity={0.78}
            >
              <View style={styles.uploadIconBadge}>
                {uploading ? (
                  <ActivityIndicator size="small" color={COLORS.accentLimeBright} />
                ) : (
                  <Ionicons name="cloud-upload-outline" size={20} color={COLORS.accentLimeBright} />
                )}
              </View>
              <View style={{ flex: 1 }}>
                <Text style={styles.uploadTitle} numberOfLines={1}>
                  {batchProgress
                    ? language === 'vi'
                      ? `Đang đọc ${batchProgress.current}/${batchProgress.total}: ${batchProgress.filename}`
                      : `Parsing ${batchProgress.current}/${batchProgress.total}: ${batchProgress.filename}`
                    : t('overview.upload_title')}
                </Text>
                <Text style={styles.uploadSub} numberOfLines={1}>
                  .csv, .xlsx, .txt, .pdf, .png, .jpg, .webp
                </Text>
              </View>
              <View style={styles.uploadBtnPill}>
                <Text style={styles.uploadBtnText}>
                  {uploading
                    ? '...'
                    : language === 'vi'
                    ? 'Tải lên'
                    : 'Upload'}
                </Text>
              </View>
            </TouchableOpacity>
          </GlassCard>

          {/* Card 2: Spending Summary */}
          <GlassCard>
            <View style={styles.summaryHeader}>
              <Text style={styles.summaryTitle}>{t('overview.spending_summary')}</Text>
              <View style={styles.activeFilterRow}>
                <Ionicons
                  name={month ? 'calendar-outline' : 'globe-outline'}
                  size={13}
                  color={month ? COLORS.accentMoss : COLORS.textMuted}
                />
                <Text
                  style={[
                    styles.activeFilterText,
                    month && { color: COLORS.accentMoss, fontWeight: '600' },
                  ]}
                >
                  {month
                    ? language === 'vi'
                      ? `Đang xem: ${formatPeriodLabel(month)}`
                      : `Viewing: ${formatPeriodLabel(month)}`
                    : t('overview.all_time')}
                </Text>
              </View>
            </View>

            {/* Quick filter tabs (Current Month -> Previous Month -> All Time) + Calendar */}
            <View style={styles.filterControls}>
              <View style={styles.pillGroup}>
                <TouchableOpacity
                  style={[styles.pillTab, month === currentMonthStr && styles.pillTabActive]}
                  onPress={() => {
                    setPeriodMode('month');
                    setMonth(currentMonthStr);
                  }}
                >
                  <Text
                    style={[
                      styles.pillText,
                      month === currentMonthStr && styles.pillTextActive,
                    ]}
                  >
                    {t('overview.current_month')}
                  </Text>
                </TouchableOpacity>

                <TouchableOpacity
                  style={[styles.pillTab, month === previousMonthStr && styles.pillTabActive]}
                  onPress={() => {
                    setPeriodMode('month');
                    setMonth(previousMonthStr);
                  }}
                >
                  <Text
                    style={[
                      styles.pillText,
                      month === previousMonthStr && styles.pillTextActive,
                    ]}
                  >
                    {t('overview.previous_month')}
                  </Text>
                </TouchableOpacity>

                <TouchableOpacity
                  style={[styles.pillTab, month === '' && styles.pillTabActive]}
                  onPress={() => {
                    setPeriodMode('all');
                    setMonth('');
                  }}
                >
                  <Text style={[styles.pillText, month === '' && styles.pillTextActive]}>
                    {t('overview.all_time')}
                  </Text>
                </TouchableOpacity>
              </View>

              <View style={styles.calendarBtnRow}>
                <TouchableOpacity
                  style={[styles.calendarBtn, isCustomPeriod && styles.calendarBtnActive]}
                  onPress={() => setIsCalendarOpen(true)}
                >
                  <Ionicons
                    name="calendar-outline"
                    size={14}
                    color={isCustomPeriod ? COLORS.textMain : COLORS.textSecondary}
                  />
                  <Text
                    style={[
                      styles.calendarBtnText,
                      isCustomPeriod && { color: COLORS.textMain, fontWeight: '700' },
                    ]}
                  >
                    {isCustomPeriod ? formatPeriodLabel(month) : t('overview.pick_month')}
                  </Text>
                  <Ionicons name="chevron-down" size={13} color={COLORS.textMuted} />
                </TouchableOpacity>

                {isCustomPeriod ? (
                  <TouchableOpacity
                    style={styles.clearMonthBtn}
                    onPress={() => {
                      setPeriodMode('month');
                      setMonth(currentMonthStr);
                    }}
                  >
                    <Ionicons name="close" size={15} color={COLORS.error} />
                  </TouchableOpacity>
                ) : null}
              </View>
            </View>

            {loading && !summaryData ? (
              <View style={styles.centerBox}>
                <ActivityIndicator color={COLORS.primary} />
              </View>
            ) : !hasData ? (
              <Text style={styles.emptyText}>{t('overview.no_data')}</Text>
            ) : (
              <View style={styles.dataSection}>
                {/* 4 Synex KPI Tiles (2x2) */}
                <View style={styles.kpiGrid}>
                  {/* Hero Net Savings — Dark Moss */}
                  <LinearGradient
                    colors={COLORS.darkMossGradient}
                    style={[styles.kpiTile, styles.kpiHeroTile]}
                  >
                    <View style={styles.kpiEyebrowRow}>
                      <Ionicons name="wallet-outline" size={12} color={COLORS.accentLimeBright} />
                      <Text style={[styles.kpiLabel, { color: '#b7c7a8' }]} numberOfLines={1}>
                        {t('overview.net_savings')}
                      </Text>
                    </View>
                    <Text
                      style={[
                        styles.kpiVal,
                        { color: net >= 0 ? '#ffffff' : '#fca5a5' },
                      ]}
                      numberOfLines={1}
                      adjustsFontSizeToFit
                    >
                      {net >= 0 ? '' : '-'}
                      {formatCurrency(Math.abs(net))}
                    </Text>
                  </LinearGradient>

                  {/* Total Income */}
                  <View style={styles.kpiTile}>
                    <Text style={styles.kpiLabel} numberOfLines={1}>
                      {t('overview.total_income')}
                    </Text>
                    <Text style={styles.kpiVal} numberOfLines={1} adjustsFontSizeToFit>
                      {formatCurrency(totalIncome)}
                    </Text>
                  </View>

                  {/* Total Expenses */}
                  <View style={styles.kpiTile}>
                    <Text style={styles.kpiLabel} numberOfLines={1}>
                      {t('overview.total_expenses')}
                    </Text>
                    <Text style={styles.kpiVal} numberOfLines={1} adjustsFontSizeToFit>
                      {formatCurrency(totalExpense)}
                    </Text>
                  </View>

                  {/* Savings Rate — Soft Cream-Olive */}
                  <View style={[styles.kpiTile, styles.kpiOliveTile]}>
                    <Text style={[styles.kpiLabel, { color: COLORS.success }]} numberOfLines={1}>
                      {t('overview.savings_rate')}
                    </Text>
                    <View style={styles.rateValueRow}>
                      <Text
                        style={[styles.kpiVal, { marginTop: 0, flexShrink: 1 }]}
                        numberOfLines={1}
                        adjustsFontSizeToFit
                      >
                        {savingsRate}%
                      </Text>
                      <View style={[styles.rateBadge, { backgroundColor: savingsBadge.bg }]}>
                        <Text
                          style={[styles.rateBadgeText, { color: savingsBadge.color }]}
                          numberOfLines={1}
                        >
                          {savingsBadge.text}
                        </Text>
                      </View>
                    </View>
                    <View style={styles.progressTrack}>
                      <View
                        style={[
                          styles.progressFill,
                          {
                            width: `${Math.max(0, Math.min(100, savingsRate))}%`,
                            backgroundColor: savingsBadge.color,
                          },
                        ]}
                      />
                    </View>
                  </View>
                </View>

                {/* Top 3 Drivers — Podium Chart (2 - 1 - 3) */}
                {summaryData.top_3_drivers?.length > 0 && (() => {
                  const drivers = summaryData.top_3_drivers.slice(0, 3);
                  const top3Sum = drivers.reduce((s, d) => s + Math.abs(d.total || 0), 0);
                  const top3Share = totalExpense > 0 ? Math.round((top3Sum / totalExpense) * 100) : 0;
                  const podiumOrder =
                    drivers.length === 3 ? [1, 0, 2] : drivers.length === 2 ? [1, 0] : [0];
                  const maxAmount = Math.max(...drivers.map((d) => Math.abs(d.total || 0)), 1);

                  const rankThemes = {
                    0: {
                      rank: 1,
                      gradient: ['#86efac', '#5eead4'],
                      dotColor: '#4ade80',
                      textColor: '#065f46',
                      pctBg: '#bbf7d0',
                      pctColor: '#047857',
                      minHeight: 132,
                    },
                    1: {
                      rank: 2,
                      gradient: ['#dbeafe', '#bfdbfe'],
                      dotColor: '#93c5fd',
                      textColor: '#0f172a',
                      pctBg: 'transparent',
                      pctColor: '#475569',
                      minHeight: 100,
                    },
                    2: {
                      rank: 3,
                      gradient: ['#fee2e2', '#fecaca'],
                      dotColor: '#fca5a5',
                      textColor: '#991b1b',
                      pctBg: 'transparent',
                      pctColor: '#475569',
                      minHeight: 76,
                    },
                  };

                  return (
                    <View style={styles.top3Box}>
                      <View style={styles.top3Header}>
                        <View style={styles.top3TitleRow}>
                          <View style={styles.mossDot} />
                          <Text style={styles.top3Title}>{t('overview.top_drivers')}</Text>
                        </View>
                        {totalExpense > 0 && (
                          <View style={styles.top3SharePill}>
                            <Text style={styles.top3ShareText}>
                              {language === 'vi'
                                ? `Chiếm ${top3Share}%`
                                : `${top3Share}% total`}
                            </Text>
                          </View>
                        )}
                      </View>

                      <View style={styles.podiumCard}>
                        <View style={styles.podiumColumns}>
                          {podiumOrder.map((idx) => {
                            const d = drivers[idx];
                            const theme = rankThemes[idx];
                            const absVal = Math.abs(d.total || 0);
                            const pct =
                              totalExpense > 0
                                ? ((absVal / totalExpense) * 100).toFixed(1)
                                : '0.0';
                            const barHeight = Math.max(
                              theme.minHeight,
                              Math.round((absVal / maxAmount) * 145)
                            );

                            return (
                              <View key={d.category} style={styles.podiumCol}>
                                <View
                                  style={[
                                    styles.pctBadge,
                                    theme.rank === 1 && {
                                      backgroundColor: theme.pctBg,
                                      paddingHorizontal: 10,
                                      paddingVertical: 3,
                                      borderRadius: 999,
                                    },
                                  ]}
                                >
                                  <Text
                                    style={[
                                      styles.pctText,
                                      {
                                        color: theme.pctColor,
                                        fontWeight: theme.rank === 1 ? '800' : '600',
                                      },
                                    ]}
                                  >
                                    {pct}%
                                  </Text>
                                </View>

                                <LinearGradient
                                  colors={theme.gradient}
                                  style={[styles.podiumBar, { height: barHeight }]}
                                >
                                  <Text style={[styles.podiumAmount, { color: theme.textColor }]}>
                                    {formatShortVND(absVal)}
                                  </Text>
                                </LinearGradient>
                              </View>
                            );
                          })}
                        </View>
                      </View>

                      {/* Panel chú thích danh mục tương ứng với màu 3 cột */}
                      <View style={styles.podiumLegendPanel}>
                        {drivers.map((d, idx) => {
                          const theme = rankThemes[idx];
                          return (
                            <View key={d.category} style={styles.podiumLegendItem}>
                              <View
                                style={[
                                  styles.podiumLegendDot,
                                  { backgroundColor: theme.dotColor },
                                ]}
                              />
                              <Text style={styles.podiumLegendText} numberOfLines={1}>
                                #{theme.rank} {getCategoryName(d.category)}
                              </Text>
                            </View>
                          );
                        })}
                      </View>
                    </View>
                  );
                })()}

                {/* 12-Month Bar Chart */}
                {barData.length > 0 && (
                  <View style={styles.chartBlock}>
                    <Text style={styles.subSectionTitle}>
                      {t('overview.monthly_comparison')}
                    </Text>
                    <View style={styles.barLegend}>
                      <View style={styles.barLegendItem}>
                        <View style={[styles.dot, { backgroundColor: '#65a30d' }]} />
                        <Text style={styles.barLegendText}>{t('overview.income_bar')}</Text>
                      </View>
                      <View style={styles.barLegendItem}>
                        <View style={[styles.dot, { backgroundColor: '#18191b' }]} />
                        <Text style={styles.barLegendText}>{t('overview.expense_bar')}</Text>
                      </View>
                    </View>
                    <ScrollView horizontal showsHorizontalScrollIndicator={false}>
                      <BarChart
                        data={barData}
                        barWidth={13}
                        spacing={18}
                        roundedTop
                        noOfSections={4}
                        yAxisThickness={0}
                        xAxisThickness={1}
                        xAxisColor="#e6e6e2"
                        yAxisTextStyle={{ color: COLORS.textMuted, fontSize: 10 }}
                        xAxisLabelTextStyle={{ color: COLORS.textMuted, fontSize: 10 }}
                        formatYLabel={(val) => formatShortVND(Number(val))}
                        height={176}
                      />
                    </ScrollView>

                    {selectedTrend ? (
                      (() => {
                        const incVal = selectedTrend.income || 0;
                        const expVal = selectedTrend.expense || 0;
                        const netVal = incVal - expVal;
                        const parts = (selectedTrend.month || '').split('-');
                        const monthTitle =
                          parts.length === 2
                            ? language === 'vi'
                              ? `Tháng ${parts[1]}/${parts[0]}`
                              : `${parts[1]}/${parts[0]}`
                            : selectedTrend.month;

                        return (
                          <View style={styles.trendDetailCard}>
                            <View style={styles.trendDetailHeader}>
                              <Text style={styles.trendDetailTitle}>{monthTitle}</Text>
                              <TouchableOpacity onPress={() => setSelectedTrend(null)}>
                                <Ionicons name="close-circle" size={18} color={COLORS.textMuted} />
                              </TouchableOpacity>
                            </View>
                            <View style={styles.trendDetailRow}>
                              <Text style={styles.trendLabel}>{t('overview.income_bar')}</Text>
                              <Text style={[styles.trendValue, { color: COLORS.success }]}>
                                +{formatCurrency(incVal)}
                              </Text>
                            </View>
                            <View style={styles.trendDetailRow}>
                              <Text style={styles.trendLabel}>{t('overview.expense_bar')}</Text>
                              <Text style={[styles.trendValue, { color: COLORS.textMain }]}>
                                -{formatCurrency(expVal)}
                              </Text>
                            </View>
                            <View style={[styles.trendDetailRow, styles.trendNetRow]}>
                              <Text style={styles.trendLabel}>{t('overview.net_savings')}</Text>
                              <Text
                                style={[
                                  styles.trendValue,
                                  { color: netVal >= 0 ? COLORS.success : COLORS.error },
                                ]}
                              >
                                {netVal >= 0 ? '+' : '-'}
                                {formatCurrency(Math.abs(netVal))}
                              </Text>
                            </View>
                          </View>
                        );
                      })()
                    ) : (
                      <Text style={styles.trendHint}>
                        {language === 'vi'
                          ? 'Chạm vào cột tháng bất kỳ để xem chi tiết thu chi.'
                          : 'Tap any month bar to view details.'}
                      </Text>
                    )}
                  </View>
                )}

                {/* Spending Allocation Donut */}
                {pieData.length > 0 && (
                  <View style={styles.chartBlock}>
                    <Text style={styles.subSectionTitle}>
                      {t('overview.spending_by_category')}
                    </Text>
                    <View style={styles.pieWrap}>
                      <PieChart data={pieData} donut radius={78} innerRadius={48} />
                      <View style={styles.legend}>
                        {pieData.map((item) => (
                          <View key={item.label} style={styles.legendRow}>
                            <View style={[styles.squareDot, { backgroundColor: item.color }]} />
                            <Text style={styles.legendLabel} numberOfLines={1}>
                              {item.label}
                            </Text>
                            <Text style={styles.legendVal}>{formatCurrency(item.value)}</Text>
                          </View>
                        ))}
                      </View>
                    </View>
                  </View>
                )}
              </View>
            )}
          </GlassCard>

          {/* 50 / 30 / 20 Money Jars — ONLY on Current Month tab */}
          {!loading && month === currentMonthStr && (
            <BudgetJars503020
              summaryData={summaryData}
              currentMonthLabel={
                language === 'vi'
                  ? `THÁNG ${currentMonthStr.split('-')[1]}/${currentMonthStr.split('-')[0]}`
                  : currentMonthStr
              }
              onNavigateTransactions={() => navigation?.navigate?.('Transactions')}
            />
          )}
        </ScrollView>

        <CalendarPickerModal
          visible={isCalendarOpen}
          mode={isCustomPeriod ? periodMode : 'all'}
          value={isCustomPeriod ? month : ''}
          modes={['all', 'month', 'year']}
          availableMonths={availableMonthsSet}
          language={language}
          onChange={(newMode, newVal) => {
            setPeriodMode(newMode);
            setMonth(newVal);
          }}
          onClose={() => setIsCalendarOpen(false)}
        />
      </SafeAreaView>
    </LinearGradient>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1 },
  safe: { flex: 1 },
  scroll: { padding: 16, paddingBottom: 112 },
  header: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 14,
  },
  headerEyebrow: {
    fontSize: 10,
    fontWeight: '700',
    letterSpacing: 1,
    color: COLORS.textMuted,
    marginBottom: 2,
  },
  title: { fontSize: 22, fontWeight: '800', color: COLORS.textMain, letterSpacing: -0.4 },
  welcome: { fontSize: 13, color: COLORS.textMuted, marginTop: 1 },
  headerActions: { flexDirection: 'row', gap: 8 },
  langPill: {
    backgroundColor: '#111214',
    paddingHorizontal: 12,
    paddingVertical: 7,
    borderRadius: 999,
    alignItems: 'center',
    justifyContent: 'center',
  },
  langLabel: { fontSize: 11.5, fontWeight: '800', color: '#ffffff', letterSpacing: 0.4 },
  iconBtn: {
    backgroundColor: '#ffffff',
    paddingHorizontal: 10,
    paddingVertical: 7,
    borderRadius: 999,
    borderWidth: 1,
    borderColor: COLORS.glassBorder,
    alignItems: 'center',
    justifyContent: 'center',
  },
  uploadCard: { padding: 12 },
  uploadRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    borderWidth: 1.2,
    borderStyle: 'dashed',
    borderColor: COLORS.borderStrong,
    borderRadius: 12,
    padding: 11,
    backgroundColor: COLORS.bgCanvas,
  },
  uploadIconBadge: {
    width: 38,
    height: 38,
    borderRadius: 10,
    backgroundColor: '#141517',
    alignItems: 'center',
    justifyContent: 'center',
  },
  uploadTitle: { fontSize: 13.5, fontWeight: '700', color: COLORS.textMain },
  uploadSub: { fontSize: 11, color: COLORS.textMuted, marginTop: 1 },
  uploadBtnPill: {
    paddingHorizontal: 12,
    paddingVertical: 7,
    borderRadius: 999,
    backgroundColor: COLORS.primary,
  },
  uploadBtnText: { fontSize: 11.5, fontWeight: '700', color: '#ffffff' },
  summaryHeader: { marginBottom: 12 },
  summaryTitle: { fontSize: 16.5, fontWeight: '800', color: COLORS.textMain },
  activeFilterRow: { flexDirection: 'row', alignItems: 'center', gap: 5, marginTop: 3 },
  activeFilterText: { fontSize: 12, color: COLORS.textMuted },
  filterControls: { gap: 10, marginBottom: 14 },
  pillGroup: {
    flexDirection: 'row',
    backgroundColor: '#f1f1ee',
    borderRadius: 999,
    padding: 3,
    borderWidth: 1,
    borderColor: COLORS.glassBorder,
  },
  pillTab: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    paddingVertical: 7,
    borderRadius: 999,
  },
  pillTabActive: {
    backgroundColor: COLORS.primary,
  },
  pillText: { fontSize: 12, fontWeight: '600', color: COLORS.textSecondary },
  pillTextActive: { color: '#ffffff', fontWeight: '700' },
  calendarBtnRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  calendarBtn: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
    backgroundColor: '#fafaf8',
    borderWidth: 1,
    borderColor: COLORS.glassBorder,
    borderRadius: 999,
    paddingVertical: 8,
    paddingHorizontal: 12,
  },
  calendarBtnActive: {
    borderColor: COLORS.textMain,
    backgroundColor: '#ffffff',
  },
  calendarBtnText: { fontSize: 12.5, fontWeight: '600', color: COLORS.textSecondary },
  clearMonthBtn: {
    width: 34,
    height: 34,
    borderRadius: 999,
    backgroundColor: COLORS.errorBg,
    borderWidth: 1,
    borderColor: '#fecaca',
    alignItems: 'center',
    justifyContent: 'center',
  },
  centerBox: { paddingVertical: 28, alignItems: 'center' },
  emptyText: { textAlign: 'center', color: COLORS.textMuted, paddingVertical: 24, fontSize: 13.5 },
  dataSection: { gap: 16 },
  kpiGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 10 },
  kpiTile: {
    width: '48.2%',
    backgroundColor: '#fafaf8',
    borderWidth: 1,
    borderColor: COLORS.glassBorder,
    borderRadius: 14,
    padding: 12,
  },
  kpiHeroTile: {
    borderColor: '#2b3c22',
  },
  kpiOliveTile: {
    backgroundColor: COLORS.accentMossSoft,
    borderColor: COLORS.accentMossBorder,
  },
  kpiEyebrowRow: { flexDirection: 'row', alignItems: 'center', gap: 5 },
  kpiLabel: {
    fontSize: 10,
    fontWeight: '700',
    letterSpacing: 0.6,
    textTransform: 'uppercase',
    color: COLORS.textMuted,
  },
  kpiVal: { fontSize: 16.5, fontWeight: '800', color: COLORS.textMain, marginTop: 6 },
  rateValueRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 6,
    marginTop: 6,
    flexWrap: 'wrap',
  },
  rateBadge: {
    paddingHorizontal: 6,
    paddingVertical: 2,
    borderRadius: 999,
    maxWidth: '100%',
    flexShrink: 1,
  },
  rateBadgeText: { fontSize: 9.5, fontWeight: '700' },
  progressTrack: {
    height: 4,
    backgroundColor: 'rgba(17, 18, 20, 0.08)',
    borderRadius: 999,
    marginTop: 7,
    overflow: 'hidden',
  },
  progressFill: { height: '100%', borderRadius: 999 },
  top3Box: {
    padding: 12,
    borderRadius: 14,
    backgroundColor: '#f7f7f5',
    borderWidth: 1,
    borderColor: COLORS.glassBorder,
  },
  top3Header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: 10,
  },
  top3TitleRow: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  mossDot: { width: 7, height: 7, borderRadius: 4, backgroundColor: '#65a30d' },
  top3Title: {
    fontSize: 11,
    fontWeight: '800',
    letterSpacing: 0.8,
    textTransform: 'uppercase',
    color: COLORS.textMain,
  },
  top3SharePill: {
    paddingHorizontal: 8,
    paddingVertical: 2,
    borderRadius: 999,
    backgroundColor: '#ffffff',
    borderWidth: 1,
    borderColor: '#e2e2dd',
  },
  top3ShareText: { fontSize: 10.5, fontWeight: '700', color: COLORS.success },
  podiumCard: {
    backgroundColor: '#ffffff',
    borderRadius: 14,
    paddingTop: 14,
    paddingHorizontal: 10,
    paddingBottom: 10,
    borderWidth: 1,
    borderColor: COLORS.glassBorder,
  },
  podiumColumns: {
    flexDirection: 'row',
    alignItems: 'flex-end',
    justifyContent: 'space-between',
    gap: 8,
  },
  podiumCol: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'flex-end',
  },
  pctBadge: { marginBottom: 6 },
  pctText: { fontSize: 12 },
  podiumBar: {
    width: '100%',
    borderTopLeftRadius: 14,
    borderTopRightRadius: 14,
    paddingHorizontal: 6,
    paddingVertical: 10,
    alignItems: 'center',
    justifyContent: 'center',
    gap: 4,
  },
  podiumRank: { fontSize: 28, fontWeight: '800', lineHeight: 32 },
  podiumCat: { fontSize: 12, fontWeight: '700', textAlign: 'center' },
  podiumAmount: { fontSize: 16, fontWeight: '800' },
  podiumLegendPanel: {
    marginTop: 8,
    backgroundColor: '#ffffff',
    borderRadius: 12,
    paddingHorizontal: 12,
    paddingVertical: 10,
    borderWidth: 1,
    borderColor: COLORS.glassBorder,
    gap: 7,
  },
  podiumLegendItem: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
  },
  podiumLegendDot: {
    width: 10,
    height: 10,
    borderRadius: 5,
  },
  podiumLegendText: {
    flex: 1,
    fontSize: 12.5,
    fontWeight: '600',
    color: COLORS.textMain,
  },
  top3List: { gap: 8 },
  top3Card: {
    padding: 11,
    borderRadius: 12,
    borderWidth: 1.2,
  },
  top3CardTop: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: 4,
  },
  top3CardLeft: { flexDirection: 'row', alignItems: 'center', gap: 7, flex: 1 },
  rankBadge: { paddingHorizontal: 7, paddingVertical: 2, borderRadius: 999 },
  rankBadgeText: { fontSize: 10, fontWeight: '800' },
  top3Cat: { fontSize: 13.5, fontWeight: '700', color: COLORS.textMain, flex: 1 },
  top3Pct: { fontSize: 12, fontWeight: '700' },
  top3Amt: { fontSize: 16, fontWeight: '800', color: COLORS.textMain },
  chartBlock: {
    paddingTop: 12,
    borderTopWidth: 1,
    borderTopColor: '#ecece8',
  },
  subSectionTitle: { fontSize: 14.5, fontWeight: '800', color: COLORS.textMain, marginBottom: 8 },
  barLegend: { flexDirection: 'row', gap: 14, marginBottom: 8 },
  barLegendItem: { flexDirection: 'row', alignItems: 'center', gap: 5 },
  barLegendText: { fontSize: 12, fontWeight: '600', color: COLORS.textSecondary },
  dot: { width: 8, height: 8, borderRadius: 4 },
  squareDot: { width: 8, height: 8, borderRadius: 2 },
  trendHint: {
    fontSize: 11.5,
    color: COLORS.textMuted,
    textAlign: 'center',
    marginTop: 8,
  },
  trendDetailCard: {
    marginTop: 10,
    padding: 12,
    borderRadius: 12,
    backgroundColor: '#fafaf8',
    borderWidth: 1,
    borderColor: COLORS.glassBorder,
    gap: 5,
  },
  trendDetailHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: 4,
  },
  trendDetailTitle: { fontSize: 13.5, fontWeight: '700', color: COLORS.textMain },
  trendDetailRow: { flexDirection: 'row', justifyContent: 'space-between' },
  trendNetRow: {
    marginTop: 4,
    paddingTop: 6,
    borderTopWidth: 1,
    borderTopColor: '#ecece8',
  },
  trendLabel: { fontSize: 12.5, color: COLORS.textSecondary, fontWeight: '600' },
  trendValue: { fontSize: 12.5, fontWeight: '800' },
  pieWrap: { alignItems: 'center', gap: 14, marginTop: 4 },
  legend: { width: '100%', gap: 7 },
  legendRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  legendLabel: { flex: 1, fontSize: 13, fontWeight: '600', color: COLORS.textMain },
  legendVal: { fontSize: 13, fontWeight: '700', color: COLORS.textMain },
});
