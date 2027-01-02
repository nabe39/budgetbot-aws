import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Modal,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  TouchableOpacity,
  View,
} from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import { SafeAreaView } from 'react-native-safe-area-context';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { PieChart } from 'react-native-gifted-charts';
import { Ionicons } from '@expo/vector-icons';
import { useFocusEffect } from '@react-navigation/native';
import api from '../api/client';
import { useAuth } from '../context/AuthContext';
import { useLanguage } from '../context/LanguageContext';
import { useUpload } from '../context/UploadContext';
import { formatCurrency, formatShortVND, formatApiError, parseVndInput } from '../utils/format';
import GlassCard from '../components/GlassCard';
import { COLORS } from '../theme';

const CATEGORY_OPTIONS = [
  'Food',
  'Transport',
  'Shopping',
  'Utilities',
  'Entertainment',
  'Health',
  'Subscriptions',
  'Other',
];

const GOAL_PRESETS = [
  { label: '5M', value: 5000000 },
  { label: '10M', value: 10000000 },
  { label: '20M', value: 20000000 },
  { label: '50M', value: 50000000 },
];

const SIM_PRESETS = [
  { label: '500k', value: 500000 },
  { label: '1.5M', value: 1500000 },
  { label: '3M', value: 3000000 },
  { label: '10M', value: 10000000 },
];

const CHART_COLORS = ['#18191b', '#4d7c0f', '#0284c7', '#d97706', '#7c3aed', '#dc2626', '#0d9488', '#db2777', '#65a30d', '#64748b'];

const buildCapsSignature = (fc) =>
  (fc?.cap_forecasts || [])
    .map((c) => `${String(c.category || '').toLowerCase()}:${Number(c.cap || 0)}`)
    .sort()
    .join('|');

const buildCategorySignature = (fc) =>
  Object.entries(fc?.by_category || {})
    .map(([k, v]) => `${String(k).toLowerCase()}:${Math.round(Number(v || 0))}`)
    .sort()
    .join('|');

const buildGoalsSignature = (goals) =>
  (goals || [])
    .map((g) => `${g.id || g.name}:${Math.round(Number(g.target_amount || 0))}:${Number(g.target_months || 0)}`)
    .sort()
    .join('|');

export default function CoachScreen({ navigation }) {
  const { user } = useAuth();
  const { t, getCategoryName, language, toggleLanguage } = useLanguage();
  const { refreshTrigger } = useUpload();

  const askAiDeeper = (promptText) => {
    if (!promptText || !navigation) return;
    navigation.navigate('Chat', {
      activeTab: 'chat',
      initialPrompt: promptText,
      autoSend: true,
      requestId: Date.now(),
    });
  };

  // Section 1: Forecast & Leaks
  const [forecast, setForecast] = useState(null);
  const [forecastLoading, setForecastLoading] = useState(true);
  const [forecastError, setForecastError] = useState('');
  const [quickCapping, setQuickCapping] = useState(null);

  // Section 2: Interactive Planner (Goal | Simulator)
  const [plannerTab, setPlannerTab] = useState('goal');
  const [goalName, setGoalName] = useState('');
  const [goalAmount, setGoalAmount] = useState('');
  const [goalMonths, setGoalMonths] = useState('6');
  const [goalPlan, setGoalPlan] = useState(null);
  const [goalLoading, setGoalLoading] = useState(false);
  const [savedGoals, setSavedGoals] = useState([]);
  const [goalSaving, setGoalSaving] = useState(false);
  const [applyingCutCat, setApplyingCutCat] = useState(null);
  const [appliedCapsMap, setAppliedCapsMap] = useState({});

  const [simName, setSimName] = useState('');
  const [simAmount, setSimAmount] = useState('');
  const [simCategory, setSimCategory] = useState('Shopping');
  const [simInstallments, setSimInstallments] = useState('1');
  const [simResult, setSimResult] = useState(null);
  const [simLoading, setSimLoading] = useState(false);
  const [simCatModalOpen, setSimCatModalOpen] = useState(false);

  // Section 3: Deep AI Coach Report
  const [insights, setInsights] = useState(null);
  const [suggestedCaps, setSuggestedCaps] = useState([]);
  const [chartData, setChartData] = useState([]);
  const [generatedAt, setGeneratedAt] = useState(null);
  const [reportMeta, setReportMeta] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [handlingCap, setHandlingCap] = useState(null);

  const hasMountedRef = useRef(false);

  const loadForecastAndGoals = useCallback(async () => {
    setForecastLoading(true);
    setForecastError('');
    try {
      const [fcRes, goalsRes] = await Promise.all([
        api.get('/coach/forecast'),
        api.get('/coach/goals'),
      ]);
      setForecast(fcRes.data);
      setSavedGoals(goalsRes.data?.goals || []);
    } catch (err) {
      setForecastError(t('coach.fail_forecast') + formatApiError(err, err.message));
    } finally {
      setForecastLoading(false);
    }
  }, [t]);

  useEffect(() => {
    loadForecastAndGoals();
  }, [loadForecastAndGoals, refreshTrigger]);

  useFocusEffect(
    useCallback(() => {
      if (!hasMountedRef.current) {
        hasMountedRef.current = true;
        return;
      }
      loadForecastAndGoals();
    }, [loadForecastAndGoals])
  );

  useEffect(() => {
    const resetCachedReport = () => {
      setInsights(null);
      setSuggestedCaps([]);
      setChartData([]);
      setGeneratedAt(null);
      setReportMeta(null);
      setError('');
    };
    if (!user?.user_id) {
      resetCachedReport();
      return;
    }
    let cancelled = false;
    AsyncStorage.getItem(`coach_report_${user.user_id}`)
      .then((cached) => {
        if (cancelled) return;
        if (!cached) {
          resetCachedReport();
          return;
        }
        let parsed;
        try {
          parsed = JSON.parse(cached);
        } catch {
          resetCachedReport();
          return;
        }
        setInsights(parsed.insights || null);
        setSuggestedCaps(parsed.suggested_caps || []);
        setChartData(parsed.chartData || []);
        setGeneratedAt(parsed.generated_at || null);
        const fallbackExpense = Array.isArray(parsed.chartData)
          ? parsed.chartData.reduce((sum, item) => sum + Number(item?.value || 0), 0)
          : null;
        setReportMeta({
          month: parsed.snapshot_month || null,
          expense: typeof parsed.snapshot_expense === 'number' ? parsed.snapshot_expense : fallbackExpense,
          income: typeof parsed.snapshot_income === 'number' ? parsed.snapshot_income : null,
          categoriesSignature: typeof parsed.snapshot_categories === 'string' ? parsed.snapshot_categories : null,
          goalsSignature: typeof parsed.snapshot_goals === 'string' ? parsed.snapshot_goals : null,
          capsSignature: typeof parsed.snapshot_caps === 'string' ? parsed.snapshot_caps : null,
          lang: parsed.snapshot_lang || null,
        });
      })
      .catch(() => {
        if (!cancelled) resetCachedReport();
      });
    return () => {
      cancelled = true;
    };
  }, [user?.user_id]);

  const handleQuickApplyCap = async (category, amount) => {
    setQuickCapping(category);
    try {
      await api.post('/caps', { category, amount });
      await loadForecastAndGoals();
    } catch (err) {
      Alert.alert(t('common.error'), t('coach.fail_cap') + formatApiError(err, err.message));
    } finally {
      setQuickCapping(null);
    }
  };

  const handleCalculateGoal = async () => {
    const numAmt = parseVndInput(goalAmount);
    const numMonths = parseInt(goalMonths, 10);
    if (!goalName.trim() || !Number.isFinite(numAmt) || numAmt <= 0 || !numMonths || numMonths < 1) {
      Alert.alert(t('common.missing_info'), t('coach.invalid_goal_input'));
      return;
    }
    setGoalLoading(true);
    try {
      const res = await api.post('/coach/goal-plan', {
        name: goalName.trim(),
        target_amount: numAmt,
        target_months: numMonths,
      });
      setGoalPlan(res.data);
      setAppliedCapsMap({});
    } catch (err) {
      Alert.alert(t('common.error'), formatApiError(err, err.message));
    } finally {
      setGoalLoading(false);
    }
  };

  const handleSaveGoal = async () => {
    const numAmt = parseVndInput(goalAmount);
    const numMonths = parseInt(goalMonths, 10);
    if (!goalName.trim() || !Number.isFinite(numAmt) || numAmt <= 0 || !numMonths || numMonths < 1) return;
    setGoalSaving(true);
    try {
      await api.post('/coach/goals', {
        name: goalName.trim(),
        target_amount: numAmt,
        target_months: numMonths,
      });
      await loadForecastAndGoals();
    } catch (err) {
      Alert.alert(t('common.error'), formatApiError(err, err.message));
    } finally {
      setGoalSaving(false);
    }
  };

  const handleDeleteGoal = async (goalId) => {
    try {
      await api.delete(`/coach/goals/${encodeURIComponent(goalId)}`);
      setSavedGoals((prev) => prev.filter((g) => g.id !== goalId));
    } catch (err) {
      Alert.alert(t('common.error'), formatApiError(err, err.message));
    }
  };

  const handleInspectSavedGoal = async (goal) => {
    setGoalName(goal.name);
    setGoalAmount(String(goal.target_amount));
    setGoalMonths(String(goal.target_months));
    setGoalLoading(true);
    try {
      const res = await api.post('/coach/goal-plan', {
        name: goal.name,
        target_amount: goal.target_amount,
        target_months: goal.target_months,
      });
      setGoalPlan(res.data);
      setAppliedCapsMap({});
    } catch (err) {
      Alert.alert(t('common.error'), formatApiError(err, err.message));
    } finally {
      setGoalLoading(false);
    }
  };

  const handleApplyCutCap = async (cut) => {
    setApplyingCutCat(cut.category);
    try {
      await api.post('/caps', { category: cut.category, amount: cut.suggested_cap });
      setAppliedCapsMap((prev) => ({ ...prev, [cut.category]: true }));
      await loadForecastAndGoals();
    } catch (err) {
      Alert.alert(t('common.error'), t('coach.fail_cap') + formatApiError(err, err.message));
    } finally {
      setApplyingCutCat(null);
    }
  };

  const handleSimulatePurchase = async () => {
    const numAmt = parseVndInput(simAmount);
    const inst = parseInt(simInstallments, 10) || 1;
    if (!simName.trim() || !Number.isFinite(numAmt) || numAmt <= 0) {
      Alert.alert(t('common.missing_info'), t('coach.invalid_sim_input'));
      return;
    }
    setSimLoading(true);
    try {
      const res = await api.post('/coach/simulate-purchase', {
        item_name: simName.trim(),
        amount: numAmt,
        category: simCategory,
        installments: inst,
      });
      setSimResult(res.data);
    } catch (err) {
      Alert.alert(t('common.error'), formatApiError(err, err.message));
    } finally {
      setSimLoading(false);
    }
  };

  const generateInsights = async () => {
    setLoading(true);
    setError('');
    try {
      const res = await api.get(`/coach?lang=${language}`, { timeout: 60000 });
      if (res.data.insights) {
        setInsights(res.data.insights);
        setSuggestedCaps(res.data.suggested_caps || []);
        setChartData(res.data.chartData || []);
        setGeneratedAt(res.data.generated_at || new Date().toISOString());
        const chartSum = (res.data.chartData || []).reduce((sum, item) => sum + Number(item?.value || 0), 0);
        const snapshot = {
          month: forecast?.month || null,
          expense: typeof forecast?.current_expense === 'number' ? forecast.current_expense : chartSum,
          income: typeof forecast?.current_income === 'number' ? forecast.current_income : null,
          categoriesSignature: forecast ? buildCategorySignature(forecast) : null,
          goalsSignature: buildGoalsSignature(savedGoals),
          capsSignature: forecast ? buildCapsSignature(forecast) : null,
          lang: language,
        };
        setReportMeta(snapshot);
        if (user?.user_id) {
          AsyncStorage.setItem(
            `coach_report_${user.user_id}`,
            JSON.stringify({
              ...res.data,
              snapshot_month: snapshot.month,
              snapshot_expense: snapshot.expense,
              snapshot_income: snapshot.income,
              snapshot_categories: snapshot.categoriesSignature,
              snapshot_goals: snapshot.goalsSignature,
              snapshot_caps: snapshot.capsSignature,
              snapshot_lang: snapshot.lang,
            })
          ).catch(() => {});
        }
      } else {
        setError(t('coach.no_insights'));
      }
    } catch (err) {
      setError(t('coach.fail_insights') + formatApiError(err, err.message));
    } finally {
      setLoading(false);
    }
  };

  const acceptCap = async (cap) => {
    setHandlingCap(cap.category);
    try {
      await api.post('/caps', { category: cap.category, amount: cap.suggested_cap });
      setSuggestedCaps((prev) => prev.filter((c) => c.category !== cap.category));
      await loadForecastAndGoals();
    } catch (err) {
      Alert.alert(t('common.error'), t('coach.fail_cap') + formatApiError(err, err.message));
    } finally {
      setHandlingCap(null);
    }
  };

  const ignoreCap = (category) => {
    setSuggestedCaps((prev) => prev.filter((c) => c.category !== category));
  };

  const visibleSuggestedCaps = useMemo(() => {
    const activeSet = new Set(
      (forecast?.cap_forecasts || []).map((c) => String(c.category || '').toLowerCase())
    );
    return (suggestedCaps || []).filter(
      (cap) => !activeSet.has(String(cap.category || '').toLowerCase())
    );
  }, [suggestedCaps, forecast]);

  const isReportStale = useMemo(() => {
    if (!insights || !forecast) return false;
    if (reportMeta?.month && forecast.month && reportMeta.month !== forecast.month) {
      return true;
    }
    if (
      reportMeta?.expense !== null &&
      reportMeta?.expense !== undefined &&
      Math.abs(Number(forecast.current_expense || 0) - Number(reportMeta.expense)) >= 1
    ) {
      return true;
    }
    if (
      reportMeta?.income !== null &&
      reportMeta?.income !== undefined &&
      Math.abs(Number(forecast.current_income || 0) - Number(reportMeta.income)) >= 1
    ) {
      return true;
    }
    if (
      reportMeta?.categoriesSignature !== null &&
      reportMeta?.categoriesSignature !== undefined &&
      reportMeta.categoriesSignature !== buildCategorySignature(forecast)
    ) {
      return true;
    }
    if (
      reportMeta?.goalsSignature !== null &&
      reportMeta?.goalsSignature !== undefined &&
      reportMeta.goalsSignature !== buildGoalsSignature(savedGoals)
    ) {
      return true;
    }
    if (
      reportMeta?.capsSignature !== null &&
      reportMeta?.capsSignature !== undefined &&
      reportMeta.capsSignature !== buildCapsSignature(forecast)
    ) {
      return true;
    }
    if (reportMeta?.lang && reportMeta.lang !== language) {
      return true;
    }
    return false;
  }, [insights, forecast, savedGoals, reportMeta, language]);

  const getStatusColors = (status) => {
    if (status === 'exceeded' || status === 'delay') {
      return { color: '#dc2626', bg: 'rgba(220, 38, 38, 0.12)' };
    }
    if (status === 'at_risk' || status === 'warning' || status === 'caution' || status === 'stretch') {
      return { color: '#d97706', bg: 'rgba(245, 158, 11, 0.14)' };
    }
    return { color: '#059669', bg: 'rgba(16, 185, 129, 0.12)' };
  };

  const getInsightStyle = (type) => {
    if (type === 'positive') {
      return { bg: '#f8faf4', border: '#4d7c0f', text: '#111214', desc: '#3f4247', icon: 'wallet-outline' };
    }
    if (type === 'warning') {
      return { bg: '#ffffff', border: '#b91c1c', text: '#111214', desc: '#52555a', icon: 'warning-outline' };
    }
    return { bg: '#fafaf8', border: '#111214', text: '#111214', desc: '#52555a', icon: 'bulb-outline' };
  };

  const pieItems = (chartData || []).map((entry, idx) => ({
    value: Math.abs(Number(entry.value) || 0),
    color: CHART_COLORS[idx % CHART_COLORS.length],
    label: getCategoryName(entry.name),
  }));

  const installmentChoices = [
    { value: '1', label: language === 'vi' ? '1 lần' : '1x' },
    { value: '3', label: language === 'vi' ? '3 tháng' : '3m' },
    { value: '6', label: language === 'vi' ? '6 tháng' : '6m' },
    { value: '12', label: language === 'vi' ? '12 tháng' : '12m' },
  ];

  const isEarlyMonth = Boolean(
    forecast &&
    (forecast.is_early_month || (forecast.is_current_month && Number(forecast.days_elapsed) <= 3))
  );
  const EARLY_PLACEHOLDER = '- - -';
  const hasPriorBaseline = Boolean(forecast?.baseline?.has_prior_history);

  return (
    <LinearGradient colors={COLORS.bgGradient} style={styles.container}>
      <SafeAreaView style={styles.safe} edges={['top']}>
        <ScrollView
          contentContainerStyle={styles.scroll}
          refreshControl={
            <RefreshControl refreshing={forecastLoading} onRefresh={loadForecastAndGoals} />
          }
        >
          {/* Header */}
          <View style={styles.header}>
            <Text style={styles.title}>{t('coach.screen_title')}</Text>
            <TouchableOpacity style={styles.langBtn} onPress={toggleLanguage}>
              <Text style={styles.langText}>{language.toUpperCase()}</Text>
            </TouchableOpacity>
          </View>

          {/* ==================== SECTION 1: FORECAST & LEAKS ==================== */}
          <GlassCard>
            <View style={styles.secHeaderRow}>
              <View style={{ flex: 1 }}>
                <View style={styles.secTitleRow}>
                  <Ionicons name="trending-up" size={18} color={COLORS.primary} />
                  <Text style={styles.secTitle}>{t('coach.forecast_title')}</Text>
                </View>
                <Text style={styles.secSub}>
                  {forecast
                    ? t('coach.forecast_subtitle_month')
                        .replace('{month}', forecast.month)
                        .replace('{elapsed}', String(forecast.days_elapsed))
                        .replace('{total}', String(forecast.days_in_month))
                    : t('coach.forecast_subtitle')}
                </Text>
              </View>
              <TouchableOpacity
                style={styles.refreshBtn}
                onPress={loadForecastAndGoals}
                disabled={forecastLoading}
              >
                <Ionicons name="refresh" size={16} color={COLORS.primary} />
              </TouchableOpacity>
            </View>

            {forecastError ? <Text style={styles.errorText}>{forecastError}</Text> : null}

            {forecastLoading && !forecast ? (
              <View style={styles.centerBox}>
                <ActivityIndicator color={COLORS.primary} />
                <Text style={styles.mutedText}>{t('coach.loading_forecast')}</Text>
              </View>
            ) : (
              forecast && (
                <View style={{ gap: 12 }}>
                  {forecast.is_early_month && (
                    <View style={styles.noticeBar}>
                      <Ionicons name="information-circle" size={16} color={COLORS.primary} />
                      <Text style={styles.noticeText}>{t('coach.early_month_note')}</Text>
                    </View>
                  )}

                  {/* 4 KPI Forecast Cards */}
                  <View style={styles.kpiGrid}>
                    <View style={styles.kpiTile}>
                      <Text style={styles.kpiLabel}>{t('coach.kpi_burn_rate')}</Text>
                      <Text
                        style={[
                          styles.kpiVal,
                          isEarlyMonth && { color: COLORS.textMuted },
                        ]}
                      >
                        {isEarlyMonth
                          ? EARLY_PLACEHOLDER
                          : `${formatShortVND(forecast.daily_burn_rate)}/${t('coach.day_short')}`}
                      </Text>
                      <Text style={styles.kpiMeta}>
                        {t('coach.kpi_spent_so_far')}: {formatShortVND(forecast.current_expense)}
                      </Text>
                    </View>

                    <View style={styles.kpiTile}>
                      <Text style={styles.kpiLabel}>{t('coach.kpi_projected_expense')}</Text>
                      <Text
                        style={[
                          styles.kpiVal,
                          { color: isEarlyMonth ? COLORS.textMuted : COLORS.error },
                        ]}
                      >
                        {isEarlyMonth
                          ? EARLY_PLACEHOLDER
                          : formatShortVND(forecast.projected_expense)}
                      </Text>
                      <Text style={styles.kpiMeta}>
                        {isEarlyMonth
                          ? `${t('coach.prev_month')}: ${formatShortVND(forecast.prev_month_expense)}`
                          : forecast.mom_change_pct !== null && forecast.mom_change_pct !== undefined
                            ? `${forecast.mom_change_pct > 0 ? '+' : ''}${forecast.mom_change_pct}% ${t('coach.vs_last_month')}`
                            : `${t('coach.prev_month')}: ${formatShortVND(forecast.prev_month_expense)}`}
                      </Text>
                    </View>

                    <View style={styles.kpiTile}>
                      <Text style={styles.kpiLabel}>{t('coach.kpi_projected_net')}</Text>
                      <Text
                        style={[
                          styles.kpiVal,
                          {
                            color: isEarlyMonth
                              ? COLORS.textMuted
                              : forecast.projected_net >= 0
                                ? COLORS.success
                                : COLORS.error,
                          },
                        ]}
                      >
                        {isEarlyMonth
                          ? EARLY_PLACEHOLDER
                          : `${forecast.projected_net >= 0 ? '+' : ''}${formatShortVND(forecast.projected_net)}`}
                      </Text>
                      <Text style={styles.kpiMeta}>
                        {t('coach.income_month')}: {formatShortVND(forecast.current_income)}
                        {!isEarlyMonth && forecast.income_estimated
                          ? (language === 'vi' ? ' (dự báo TB 3 tháng)' : ' (est. 3-mo avg)')
                          : ''}
                      </Text>
                    </View>

                    <View style={styles.kpiTile}>
                      <Text style={styles.kpiLabel}>{t('coach.kpi_baseline_surplus')}</Text>
                      <Text
                        style={[
                          styles.kpiVal,
                          {
                            color:
                              isEarlyMonth && !hasPriorBaseline
                                ? COLORS.textMuted
                                : (forecast.baseline?.avg_net || 0) >= 0
                                  ? COLORS.primary
                                  : COLORS.error,
                          },
                        ]}
                      >
                        {isEarlyMonth && !hasPriorBaseline
                          ? EARLY_PLACEHOLDER
                          : `${(forecast.baseline?.avg_net || 0) >= 0 ? '+' : ''}${formatShortVND(forecast.baseline?.avg_net || 0)}`}
                      </Text>
                      <Text style={styles.kpiMeta}>
                        {t('coach.days_remaining').replace('{days}', String(forecast.days_remaining))}
                      </Text>
                    </View>
                  </View>

                  {/* Cap Forecast */}
                  <View style={styles.subPanel}>
                    <View style={styles.subTitleRow}>
                      <Ionicons name="shield-checkmark-outline" size={16} color={COLORS.primary} />
                      <Text style={styles.subTitle}>{t('coach.cap_forecast_title')}</Text>
                    </View>

                    {forecast.cap_forecasts?.length > 0 ? (
                      <View style={{ gap: 8 }}>
                        {forecast.cap_forecasts.map((item) => {
                          const stColor = getStatusColors(item.status);
                          return (
                            <View key={item.category} style={styles.capForecastItem}>
                              <View style={styles.rowBetween}>
                                <Text style={styles.itemTitle}>{getCategoryName(item.category)}</Text>
                                <View style={[styles.badge, { backgroundColor: stColor.bg }]}>
                                  <Text style={[styles.badgeText, { color: stColor.color }]}>
                                    {t(`coach.status_${item.status}`)}
                                  </Text>
                                </View>
                              </View>
                              <Text style={styles.itemSub}>
                                {t('coach.spent_label')}: {formatShortVND(item.spent)} ({item.pct}%) ·{' '}
                                {t('coach.projected_label')}:{' '}
                                {isEarlyMonth ? EARLY_PLACEHOLDER : formatShortVND(item.projected_spend)} ·{' '}
                                {t('coach.cap_label')}: {formatShortVND(item.cap)}
                                {forecast.is_current_month && forecast.days_remaining > 0 && item.remaining > 0
                                  ? ` · ${t('coach.safe_daily')}: ${formatShortVND(item.safe_daily_allowance)}/${t('coach.day_short')}`
                                  : ''}
                              </Text>
                              <View style={styles.progressTrack}>
                                <View
                                  style={[
                                    styles.progressProjected,
                                    {
                                      width: `${isEarlyMonth ? 0 : Math.min(100, item.projected_pct)}%`,
                                      backgroundColor: stColor.color,
                                    },
                                  ]}
                                />
                                <View
                                  style={[
                                    styles.progressFill,
                                    {
                                      width: `${Math.min(100, item.pct)}%`,
                                      backgroundColor: stColor.color,
                                    },
                                  ]}
                                />
                              </View>
                              {(item.status === 'exceeded' || item.status === 'at_risk' || item.status === 'warning') && (
                                <View style={styles.askAiBtnRow}>
                                  <TouchableOpacity
                                    style={styles.askAiBtn}
                                    onPress={() =>
                                      askAiDeeper(
                                        language === 'vi'
                                          ? `Tại sao tháng này tiền ${getCategoryName(item.category)} (${item.category}) tăng mạnh và có nguy cơ vượt hạn mức ${formatCurrency(item.cap)} so với tháng trước?`
                                          : `Why is my ${item.category} spending surging and at risk of exceeding my ${formatCurrency(item.cap)} cap compared to last month?`
                                      )
                                    }
                                  >
                                    <Ionicons name="sparkles" size={12} color={COLORS.primaryDark} />
                                    <Text style={styles.askAiBtnText}>{t('coach.ask_ai_deep')}</Text>
                                  </TouchableOpacity>
                                </View>
                              )}
                            </View>
                          );
                        })}
                      </View>
                    ) : (
                      <Text style={styles.mutedText}>{t('coach.no_caps_yet')}</Text>
                    )}

                    {forecast.uncapped_top_categories?.length > 0 && (
                      <View style={styles.uncappedBox}>
                        <Text style={styles.uncappedLabel}>{t('coach.uncapped_suggest')}</Text>
                        <View style={styles.presetsRow}>
                          {forecast.uncapped_top_categories.map((u) => (
                            <TouchableOpacity
                              key={u.category}
                              style={styles.presetPill}
                              disabled={quickCapping === u.category}
                              onPress={() => handleQuickApplyCap(u.category, u.suggested_cap)}
                            >
                              <Text style={styles.presetText}>
                                + {getCategoryName(u.category)}: {formatShortVND(u.suggested_cap)}
                              </Text>
                            </TouchableOpacity>
                          ))}
                        </View>
                      </View>
                    )}
                  </View>

                  {/* Recurring Leaks */}
                  <View style={styles.subPanel}>
                    <View style={styles.subTitleRow}>
                      <Ionicons name="water-outline" size={16} color="#f59e0b" />
                      <Text style={styles.subTitle}>{t('coach.leaks_title')}</Text>
                    </View>
                    {forecast.recurring_leaks?.length > 0 ? (
                      <View style={{ gap: 8 }}>
                        {forecast.recurring_leaks.map((leak, idx) => (
                          <View key={idx} style={styles.listRowCol}>
                            <View style={styles.listRowHeader}>
                              <View style={{ flex: 1 }}>
                                <Text style={styles.itemTitle}>{leak.pattern}</Text>
                                <Text style={styles.itemSub}>
                                  {getCategoryName(leak.category)} · {leak.count} {t('coach.times_month')} · ~
                                  {formatShortVND(leak.annualized_impact)}/{t('coach.year_short')}
                                </Text>
                              </View>
                              <Text style={styles.rowAmt}>{formatCurrency(leak.total_amount)}</Text>
                            </View>
                            <View style={styles.askAiBtnRow}>
                              <TouchableOpacity
                                style={styles.askAiBtn}
                                onPress={() =>
                                  askAiDeeper(
                                    language === 'vi'
                                      ? `Nếu tôi cắt giảm 50% khoản chi lặp lại '${leak.pattern}' thì mỗi tháng và mỗi năm tiết kiệm thêm bao nhiêu?`
                                      : `If I cut 50% of my recurring '${leak.pattern}' spending, how much would I save per month and per year?`
                                  )
                                }
                              >
                                <Ionicons name="sparkles" size={12} color={COLORS.primaryDark} />
                                <Text style={styles.askAiBtnText}>{t('coach.ask_ai_deep')}</Text>
                              </TouchableOpacity>
                            </View>
                          </View>
                        ))}
                      </View>
                    ) : (
                      <Text style={styles.mutedText}>{t('coach.no_leaks')}</Text>
                    )}
                  </View>

                  {/* Anomalies */}
                  <View style={styles.subPanel}>
                    <View style={styles.subTitleRow}>
                      <Ionicons name="flash-outline" size={16} color={COLORS.error} />
                      <Text style={styles.subTitle}>{t('coach.anomalies_title')}</Text>
                    </View>
                    {forecast.anomalies?.length > 0 ? (
                      <View style={{ gap: 8 }}>
                        {forecast.anomalies.map((anom, idx) => (
                          <View key={anom.id || idx} style={styles.listRowCol}>
                            <View style={styles.listRowHeader}>
                              <View style={{ flex: 1 }}>
                                <Text style={styles.itemTitle}>{anom.description}</Text>
                                <Text style={styles.itemSub}>
                                  {anom.date} · {getCategoryName(anom.category)} · {anom.multiplier}x{' '}
                                  {t('coach.avg_label')} ({formatShortVND(anom.category_avg)})
                                </Text>
                              </View>
                              <Text style={styles.rowAmt}>{formatCurrency(anom.amount)}</Text>
                            </View>
                            <View style={styles.askAiBtnRow}>
                              <TouchableOpacity
                                style={styles.askAiBtn}
                                onPress={() =>
                                  askAiDeeper(
                                    language === 'vi'
                                      ? `Tại sao tháng này có khoản chi đột biến '${anom.description}' ở danh mục ${getCategoryName(anom.category)} (${anom.category}) so với tháng trước?`
                                      : `Why did I have an unusual spike '${anom.description}' in ${anom.category} this month compared to last month?`
                                  )
                                }
                              >
                                <Ionicons name="sparkles" size={12} color={COLORS.primaryDark} />
                                <Text style={styles.askAiBtnText}>{t('coach.ask_ai_deep')}</Text>
                              </TouchableOpacity>
                            </View>
                          </View>
                        ))}
                      </View>
                    ) : (
                      <Text style={styles.mutedText}>{t('coach.no_anomalies')}</Text>
                    )}
                  </View>
                </View>
              )
            )}
          </GlassCard>

          {/* ==================== SECTION 2: GOALS & SIMULATOR ==================== */}
          <GlassCard>
            <View style={styles.secTitleRow}>
              <Ionicons name="compass-outline" size={18} color={COLORS.primary} />
              <Text style={styles.secTitle}>{t('coach.planner_title')}</Text>
            </View>
            <Text style={[styles.secSub, { marginBottom: 10 }]}>{t('coach.planner_subtitle')}</Text>

            <View style={styles.tabGroup}>
              <TouchableOpacity
                style={[styles.tabBtn, plannerTab === 'goal' && styles.tabBtnActive]}
                onPress={() => setPlannerTab('goal')}
              >
                <Ionicons
                  name="disc-outline"
                  size={15}
                  color={plannerTab === 'goal' ? '#fff' : COLORS.textMuted}
                />
                <Text style={[styles.tabText, plannerTab === 'goal' && styles.tabTextActive]}>
                  {t('coach.tab_goals')}
                </Text>
              </TouchableOpacity>
              <TouchableOpacity
                style={[styles.tabBtn, plannerTab === 'simulator' && styles.tabBtnActive]}
                onPress={() => setPlannerTab('simulator')}
              >
                <Ionicons
                  name="scale-outline"
                  size={15}
                  color={plannerTab === 'simulator' ? '#fff' : COLORS.textMuted}
                />
                <Text style={[styles.tabText, plannerTab === 'simulator' && styles.tabTextActive]}>
                  {t('coach.tab_simulator')}
                </Text>
              </TouchableOpacity>
            </View>

            {plannerTab === 'goal' ? (
              <View style={{ gap: 12 }}>
                <View style={styles.subPanel}>
                  <Text style={styles.subTitle}>{t('coach.goal_form_title')}</Text>
                  <Text style={styles.inputLabel}>{t('coach.goal_name')}</Text>
                  <TextInput
                    style={styles.input}
                    value={goalName}
                    onChangeText={setGoalName}
                    placeholder={t('coach.goal_name_ph')}
                    placeholderTextColor={COLORS.textMuted}
                  />

                  <View style={styles.twoInputsRow}>
                    <View style={{ flex: 2 }}>
                      <Text style={styles.inputLabel}>{t('coach.goal_amount')}</Text>
                      <TextInput
                        style={styles.input}
                        value={goalAmount}
                        onChangeText={setGoalAmount}
                        placeholder="20000000"
                        keyboardType="numeric"
                        placeholderTextColor={COLORS.textMuted}
                      />
                    </View>
                    <View style={{ flex: 1 }}>
                      <Text style={styles.inputLabel}>{t('coach.goal_months')}</Text>
                      <TextInput
                        style={styles.input}
                        value={goalMonths}
                        onChangeText={setGoalMonths}
                        placeholder="6"
                        keyboardType="numeric"
                        placeholderTextColor={COLORS.textMuted}
                      />
                    </View>
                  </View>

                  <View style={styles.presetsRow}>
                    {GOAL_PRESETS.map((p) => (
                      <TouchableOpacity
                        key={p.label}
                        style={styles.presetPill}
                        onPress={() => setGoalAmount(String(p.value))}
                      >
                        <Text style={styles.presetText}>{p.label}</Text>
                      </TouchableOpacity>
                    ))}
                  </View>

                  <View style={styles.actionBtnRow}>
                    <TouchableOpacity
                      style={[styles.primaryBtnSm, goalLoading && { opacity: 0.7 }]}
                      onPress={handleCalculateGoal}
                      disabled={goalLoading}
                    >
                      <Text style={styles.primaryBtnText}>
                        {goalLoading ? t('coach.calculating') : t('coach.btn_plan_goal')}
                      </Text>
                    </TouchableOpacity>
                    <TouchableOpacity
                      style={[
                        styles.outlineBtnSm,
                        (goalSaving || !goalName.trim() || Number(goalAmount) <= 0) && { opacity: 0.5 },
                      ]}
                      disabled={goalSaving || !goalName.trim() || Number(goalAmount) <= 0}
                      onPress={handleSaveGoal}
                    >
                      <Text style={styles.outlineBtnText}>
                        {goalSaving ? t('coach.saving') : t('coach.btn_save_goal')}
                      </Text>
                    </TouchableOpacity>
                  </View>

                  {savedGoals.length > 0 && (
                    <View style={styles.savedGoalsWrap}>
                      <Text style={styles.uncappedLabel}>
                        {t('coach.saved_goals_title')} ({savedGoals.length})
                      </Text>
                      {savedGoals.map((g) => (
                        <View key={g.id} style={styles.listRowCol}>
                          <View style={styles.listRowHeader}>
                            <TouchableOpacity
                              style={{ flex: 1 }}
                              onPress={() => handleInspectSavedGoal(g)}
                            >
                              <Text style={styles.itemTitle}>{g.name}</Text>
                              <Text style={styles.itemSub}>
                                {formatCurrency(g.target_amount)} · {g.target_months} {t('coach.months_unit')} (
                                {formatShortVND(g.monthly_required)}/{t('coach.month_short')})
                              </Text>
                            </TouchableOpacity>
                            <TouchableOpacity
                              style={styles.iconActionBtn}
                              onPress={() => handleDeleteGoal(g.id)}
                            >
                              <Ionicons name="trash-outline" size={16} color={COLORS.error} />
                            </TouchableOpacity>
                          </View>
                          <View style={styles.askAiBtnRow}>
                            <TouchableOpacity
                              style={styles.askAiBtn}
                              onPress={() =>
                                askAiDeeper(
                                  language === 'vi'
                                    ? `Với tốc độ chi hiện tại, tôi có kịp đạt mục tiêu ${g.name} (${formatCurrency(g.target_amount)}) trong ${g.target_months} tháng không?`
                                    : `At my current spending pace, will I reach my '${g.name}' (${formatCurrency(g.target_amount)}) goal in ${g.target_months} months?`
                                )
                              }
                            >
                              <Ionicons name="sparkles" size={12} color={COLORS.primaryDark} />
                              <Text style={styles.askAiBtnText}>{t('coach.ask_ai_deep')}</Text>
                            </TouchableOpacity>
                          </View>
                        </View>
                      ))}
                    </View>
                  )}
                </View>

                {/* Goal Plan Result */}
                <View style={styles.subPanel}>
                  <Text style={styles.subTitle}>{t('coach.goal_result_title')}</Text>
                  {!goalPlan ? (
                    <Text style={styles.mutedText}>{t('coach.goal_empty_prompt')}</Text>
                  ) : (
                    <View style={{ gap: 10 }}>
                      <View style={styles.rowBetween}>
                        <Text style={styles.itemTitle}>{goalPlan.name}</Text>
                        <View
                          style={[
                            styles.badge,
                            { backgroundColor: getStatusColors(goalPlan.feasibility).bg },
                          ]}
                        >
                          <Text
                            style={[
                              styles.badgeText,
                              { color: getStatusColors(goalPlan.feasibility).color },
                            ]}
                          >
                            {t(`coach.goal_feas_${goalPlan.feasibility}`)}
                          </Text>
                        </View>
                      </View>

                      <View style={styles.miniMetricsRow}>
                        <View style={styles.miniMetric}>
                          <Text style={styles.miniLabel}>{t('coach.monthly_needed')}</Text>
                          <Text style={styles.miniVal}>
                            {formatShortVND(goalPlan.monthly_required)}
                          </Text>
                        </View>
                        <View style={styles.miniMetric}>
                          <Text style={styles.miniLabel}>{t('coach.current_surplus')}</Text>
                          <Text
                            style={[
                              styles.miniVal,
                              {
                                color:
                                  goalPlan.current_surplus >= 0 ? COLORS.success : COLORS.error,
                              },
                            ]}
                          >
                            {formatShortVND(goalPlan.current_surplus)}
                          </Text>
                        </View>
                        <View style={styles.miniMetric}>
                          <Text style={styles.miniLabel}>{t('coach.monthly_gap')}</Text>
                          <Text
                            style={[
                              styles.miniVal,
                              { color: goalPlan.monthly_gap > 0 ? COLORS.warn : COLORS.success },
                            ]}
                          >
                            {formatShortVND(goalPlan.monthly_gap)}
                          </Text>
                        </View>
                      </View>

                      {goalPlan.feasibility === 'stretch' && (
                        <View style={styles.noticeBar}>
                          <Ionicons name="time-outline" size={16} color={COLORS.primary} />
                          <Text style={styles.noticeText}>
                            {goalPlan.recommended_months != null && !goalPlan.requires_income_increase
                              ? t('coach.goal_stretch_hint').replace(
                                  '{months}',
                                  String(goalPlan.recommended_months)
                                )
                              : (language === 'vi'
                                  ? 'Ngay cả khi cắt giảm tối đa, ngân sách vẫn chưa đủ thặng dư dương. Cần tăng thu nhập hoặc giảm thêm chi phí cố định.'
                                  : 'Even with maximum discretionary cuts, cashflow remains negative. Increase income or reduce fixed expenses.')}
                          </Text>
                        </View>
                      )}

                      {goalPlan.recommended_cuts?.length > 0 && (
                        <View style={{ gap: 6 }}>
                          <Text style={styles.uncappedLabel}>{t('coach.goal_cuts_title')}</Text>
                          {goalPlan.recommended_cuts.map((cut) => (
                            <View key={cut.category} style={styles.listRow}>
                              <View style={{ flex: 1 }}>
                                <Text style={styles.itemTitle}>
                                  {getCategoryName(cut.category)}
                                </Text>
                                <Text style={styles.itemSub}>
                                  {t('coach.avg_spend')}: {formatShortVND(cut.avg_spend)} →{' '}
                                  {t('coach.suggest_cap_short')}: {formatShortVND(cut.suggested_cap)}
                                </Text>
                              </View>
                              <TouchableOpacity
                                style={[
                                  styles.primaryBtnXs,
                                  (applyingCutCat === cut.category || appliedCapsMap[cut.category]) && {
                                    opacity: 0.6,
                                  },
                                ]}
                                disabled={
                                  applyingCutCat === cut.category || appliedCapsMap[cut.category]
                                }
                                onPress={() => handleApplyCutCap(cut)}
                              >
                                <Text style={styles.primaryBtnText}>
                                  {appliedCapsMap[cut.category]
                                    ? t('coach.applied')
                                    : applyingCutCat === cut.category
                                    ? t('coach.saving')
                                    : t('coach.accept')}
                                </Text>
                              </TouchableOpacity>
                            </View>
                          ))}
                        </View>
                      )}
                    </View>
                  )}
                </View>
              </View>
            ) : (
              <View style={{ gap: 12 }}>
                {/* Purchase Simulator Form */}
                <View style={styles.subPanel}>
                  <Text style={styles.subTitle}>{t('coach.sim_form_title')}</Text>
                  <Text style={styles.inputLabel}>{t('coach.sim_item_name')}</Text>
                  <TextInput
                    style={styles.input}
                    value={simName}
                    onChangeText={setSimName}
                    placeholder={t('coach.sim_item_ph')}
                    placeholderTextColor={COLORS.textMuted}
                  />

                  <Text style={styles.inputLabel}>{t('coach.sim_amount')}</Text>
                  <TextInput
                    style={styles.input}
                    value={simAmount}
                    onChangeText={setSimAmount}
                    placeholder="3500000"
                    keyboardType="numeric"
                    placeholderTextColor={COLORS.textMuted}
                  />

                  <View style={[styles.presetsRow, { marginBottom: 10 }]}>
                    {SIM_PRESETS.map((p) => (
                      <TouchableOpacity
                        key={p.label}
                        style={styles.presetPill}
                        onPress={() => setSimAmount(String(p.value))}
                      >
                        <Text style={styles.presetText}>{p.label}</Text>
                      </TouchableOpacity>
                    ))}
                  </View>

                  <Text style={styles.inputLabel}>{t('coach.sim_category')}</Text>
                  <TouchableOpacity
                    style={styles.selectBtn}
                    onPress={() => setSimCatModalOpen(true)}
                  >
                    <Text style={styles.selectBtnText}>{getCategoryName(simCategory)}</Text>
                    <Ionicons name="chevron-down" size={14} color={COLORS.textMuted} />
                  </TouchableOpacity>

                  <Text style={styles.inputLabel}>{t('coach.sim_installments')}</Text>
                  <View style={[styles.presetsRow, { marginBottom: 12 }]}>
                    {installmentChoices.map((opt) => (
                      <TouchableOpacity
                        key={opt.value}
                        style={[
                          styles.presetPill,
                          simInstallments === opt.value && styles.presetPillActive,
                        ]}
                        onPress={() => setSimInstallments(opt.value)}
                      >
                        <Text
                          style={[
                            styles.presetText,
                            simInstallments === opt.value && { color: '#fff' },
                          ]}
                        >
                          {opt.label}
                        </Text>
                      </TouchableOpacity>
                    ))}
                  </View>

                  <TouchableOpacity
                    style={[styles.primaryBtnSm, simLoading && { opacity: 0.7 }]}
                    onPress={handleSimulatePurchase}
                    disabled={simLoading}
                  >
                    <Text style={styles.primaryBtnText}>
                      {simLoading ? t('coach.calculating') : t('coach.btn_simulate')}
                    </Text>
                  </TouchableOpacity>
                </View>

                {/* Simulator Result */}
                <View style={styles.subPanel}>
                  <Text style={styles.subTitle}>{t('coach.sim_result_title')}</Text>
                  {!simResult ? (
                    <Text style={styles.mutedText}>{t('coach.sim_empty_prompt')}</Text>
                  ) : (
                    <View style={{ gap: 10 }}>
                      <View style={styles.rowBetween}>
                        <Text style={styles.itemTitle}>{simResult.item_name}</Text>
                        <View
                          style={[
                            styles.badge,
                            { backgroundColor: getStatusColors(simResult.verdict).bg },
                          ]}
                        >
                          <Text
                            style={[
                              styles.badgeText,
                              { color: getStatusColors(simResult.verdict).color },
                            ]}
                          >
                            {t(`coach.sim_verdict_${simResult.verdict}`)}
                          </Text>
                        </View>
                      </View>

                      <View style={styles.miniMetricsRow}>
                        <View style={styles.miniMetric}>
                          <Text style={styles.miniLabel}>{t('coach.sim_monthly_hit')}</Text>
                          <Text style={styles.miniVal}>
                            {formatShortVND(simResult.monthly_hit)}
                          </Text>
                        </View>
                        <View style={styles.miniMetric}>
                          <Text style={styles.miniLabel}>{t('coach.sim_net_before')}</Text>
                          <Text style={styles.miniVal}>
                            {formatShortVND(simResult.projected_net_before)}
                          </Text>
                        </View>
                        <View style={styles.miniMetric}>
                          <Text style={styles.miniLabel}>{t('coach.sim_net_after')}</Text>
                          <Text
                            style={[
                              styles.miniVal,
                              {
                                color:
                                  simResult.projected_net_after >= 0 ? COLORS.success : COLORS.error,
                              },
                            ]}
                          >
                            {formatShortVND(simResult.projected_net_after)}
                          </Text>
                        </View>
                      </View>

                      {simResult.cap_limit !== null && (
                        <View style={styles.listRow}>
                          <View style={{ flex: 1 }}>
                            <Text style={styles.itemTitle}>
                              {t('coach.sim_cap_check').replace(
                                '{category}',
                                getCategoryName(simResult.category)
                              )}
                            </Text>
                            <Text style={styles.itemSub}>
                              {formatShortVND(simResult.cat_projected_after)} /{' '}
                              {formatShortVND(simResult.cap_limit)}
                            </Text>
                          </View>
                          <View
                            style={[
                              styles.badge,
                              {
                                backgroundColor: simResult.cap_exceeded
                                  ? 'rgba(220, 38, 38, 0.12)'
                                  : 'rgba(16, 185, 129, 0.12)',
                              },
                            ]}
                          >
                            <Text
                              style={[
                                styles.badgeText,
                                { color: simResult.cap_exceeded ? COLORS.error : COLORS.success },
                              ]}
                            >
                              {simResult.cap_exceeded
                                ? `${t('coach.over_by_short')} ${formatShortVND(simResult.cap_over_by)}`
                                : t('coach.within_cap')}
                            </Text>
                          </View>
                        </View>
                      )}

                      {simResult.total_goal_monthly > 0 && (
                        <View style={styles.listRow}>
                          <View style={{ flex: 1 }}>
                            <Text style={styles.itemTitle}>{t('coach.sim_goal_impact')}</Text>
                            <Text style={styles.itemSub}>
                              {t('coach.goals_need_monthly')}:{' '}
                              {formatShortVND(simResult.total_goal_monthly)}
                            </Text>
                          </View>
                          <View
                            style={[
                              styles.badge,
                              {
                                backgroundColor: simResult.impacts_goals
                                  ? 'rgba(245, 158, 11, 0.14)'
                                  : 'rgba(16, 185, 129, 0.12)',
                              },
                            ]}
                          >
                            <Text
                              style={[
                                styles.badgeText,
                                { color: simResult.impacts_goals ? COLORS.warn : COLORS.success },
                              ]}
                            >
                              {simResult.impacts_goals
                                ? t('coach.impacts_goal_yes')
                                : t('coach.impacts_goal_no')}
                            </Text>
                          </View>
                        </View>
                      )}

                      {simResult.verdict !== 'safe' &&
                        simResult.suggested_installments > simResult.installments && (
                          <View style={styles.noticeBar}>
                            <Ionicons name="bulb-outline" size={16} color={COLORS.primary} />
                            <Text style={styles.noticeText}>
                              {t('coach.sim_installment_hint').replace(
                                '{months}',
                                String(simResult.suggested_installments)
                              )}
                            </Text>
                          </View>
                        )}
                    </View>
                  )}
                </View>
              </View>
            )}
          </GlassCard>

          {/* ==================== SECTION 3: DEEP AI COACH REPORT ==================== */}
          <GlassCard style={styles.mainCard}>
            <View style={styles.heroHeaderRow}>
              <Ionicons name="color-wand" size={20} color={COLORS.primary} />
              <Text style={styles.heroTitle}>{t('coach.title')}</Text>
            </View>
            <Text style={styles.subtitle}>{t('coach.subtitle')}</Text>
            {generatedAt && (
              <Text style={styles.itemSub}>
                {t('coach.last_updated')}: {new Date(generatedAt).toLocaleString()}
              </Text>
            )}

            <TouchableOpacity
              style={[styles.ctaBtn, loading && { opacity: 0.7 }]}
              onPress={generateInsights}
              disabled={loading}
              activeOpacity={0.85}
            >
              {loading ? (
                <ActivityIndicator color="#fff" size="small" />
              ) : (
                <Ionicons name="flash" size={18} color="#fff" />
              )}
              <Text style={styles.ctaText}>
                {loading
                  ? t('coach.btn_analyzing')
                  : insights
                  ? t('coach.btn_regenerate')
                  : t('coach.btn_generate')}
              </Text>
            </TouchableOpacity>

            {error ? <Text style={styles.errorText}>{error}</Text> : null}

            {!insights && !loading && (
              <View style={styles.readyBox}>
                <Ionicons name="logo-android" size={38} color="#cbd5e1" />
                <Text style={styles.emptyText}>{t('coach.ready_prompt')}</Text>
              </View>
            )}

            {insights && isReportStale && (
              <View style={[styles.noticeBar, { marginTop: 10 }]}>
                <Ionicons name="time-outline" size={16} color={COLORS.primaryDark} />
                <Text style={styles.noticeText}>{t('coach.stale_notice')}</Text>
              </View>
            )}

            {insights && (
              <View style={{ width: '100%', gap: 14, marginTop: 8 }}>
                {pieItems.length > 0 && (
                  <View style={styles.subPanel}>
                    <Text style={styles.subTitle}>{t('coach.spending_distribution')}</Text>
                    <View style={styles.pieWrap}>
                      <PieChart data={pieItems} donut radius={82} innerRadius={48} />
                      <View style={styles.legend}>
                        {pieItems.map((item) => (
                          <View key={item.label} style={styles.legendRow}>
                            <View style={[styles.dot, { backgroundColor: item.color }]} />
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

                <Text style={styles.subTitle}>{t('coach.action_plan')}</Text>
                {insights.map((insight, idx) => {
                  const st = getInsightStyle(insight.type);
                  return (
                    <View
                      key={idx}
                      style={[
                        styles.insightBox,
                        { backgroundColor: st.bg, borderLeftColor: st.border },
                      ]}
                    >
                      <View style={styles.insightHeader}>
                        <View style={[styles.insightIconCircle, { backgroundColor: st.border }]}>
                          <Ionicons name={st.icon} size={18} color="#fff" />
                        </View>
                        <Text style={[styles.insightTitle, { color: st.text }]}>
                          {insight.title}
                        </Text>
                      </View>
                      <Text style={[styles.insightDesc, { color: st.desc }]}>
                        {insight.description}
                      </Text>

                      {insight.actionable_steps?.length > 0 && (
                        <View style={styles.stepsBox}>
                          <Text style={[styles.stepsHeading, { color: st.text }]}>
                            {t('coach.action_items')}
                          </Text>
                          {insight.actionable_steps.map((step, sIdx) => (
                            <View key={sIdx} style={styles.stepRow}>
                              <Ionicons
                                name="checkbox-outline"
                                size={16}
                                color={st.border}
                                style={{ marginTop: 2 }}
                              />
                              <Text style={styles.stepText}>{step}</Text>
                            </View>
                          ))}
                        </View>
                      )}
                    </View>
                  );
                })}

                {visibleSuggestedCaps.length > 0 && (
                  <View style={styles.subPanel}>
                    <Text style={styles.subTitle}>{t('coach.suggested_caps')}</Text>
                    {visibleSuggestedCaps.map((cap, idx) => {
                      const busy = handlingCap === cap.category;
                      return (
                        <View key={idx} style={styles.capCard}>
                          <Text style={styles.itemTitle}>{getCategoryName(cap.category)}</Text>
                          <Text style={styles.itemSub}>{cap.reason}</Text>
                          <Text style={styles.capAmt}>{formatCurrency(cap.suggested_cap)}</Text>
                          <View style={styles.actionBtnRow}>
                            <TouchableOpacity
                              style={styles.outlineBtnSm}
                              disabled={busy}
                              onPress={() => ignoreCap(cap.category)}
                            >
                              <Text style={styles.outlineBtnText}>{t('coach.ignore')}</Text>
                            </TouchableOpacity>
                            <TouchableOpacity
                              style={[styles.primaryBtnSm, busy && { opacity: 0.7 }]}
                              disabled={busy}
                              onPress={() => acceptCap(cap)}
                            >
                              <Text style={styles.primaryBtnText}>
                                {busy ? t('coach.saving') : t('coach.accept')}
                              </Text>
                            </TouchableOpacity>
                          </View>
                        </View>
                      );
                    })}
                  </View>
                )}
              </View>
            )}
          </GlassCard>
        </ScrollView>

        {/* Category Picker Modal for Simulator */}
        <Modal
          visible={simCatModalOpen}
          transparent
          animationType="fade"
          onRequestClose={() => setSimCatModalOpen(false)}
        >
          <Pressable style={styles.modalBackdrop} onPress={() => setSimCatModalOpen(false)}>
            <Pressable style={styles.pickerModal} onPress={() => {}}>
              <Text style={styles.subTitle}>{t('coach.sim_category')}</Text>
              <ScrollView style={{ maxHeight: 320 }}>
                {CATEGORY_OPTIONS.map((cat) => (
                  <TouchableOpacity
                    key={cat}
                    style={[
                      styles.pickerOption,
                      simCategory === cat && styles.pickerOptionActive,
                    ]}
                    onPress={() => {
                      setSimCategory(cat);
                      setSimCatModalOpen(false);
                    }}
                  >
                    <Text style={styles.pickerOptionText}>{getCategoryName(cat)}</Text>
                  </TouchableOpacity>
                ))}
              </ScrollView>
            </Pressable>
          </Pressable>
        </Modal>
      </SafeAreaView>
    </LinearGradient>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1 },
  safe: { flex: 1 },
  scroll: { padding: 16, paddingBottom: 110 },
  header: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 14,
  },
  title: { fontSize: 22, fontWeight: '800', color: COLORS.textMain },
  langBtn: {
    backgroundColor: COLORS.glassCard,
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: COLORS.glassBorder,
  },
  langText: { fontWeight: '700', fontSize: 12, color: COLORS.primaryDark },

  secHeaderRow: { flexDirection: 'row', justifyContent: 'space-between', gap: 10, marginBottom: 12 },
  secTitleRow: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  secTitle: { fontSize: 16, fontWeight: '800', color: COLORS.textMain, flexShrink: 1 },
  secSub: { fontSize: 12, color: COLORS.textMuted, marginTop: 3, lineHeight: 17 },
  refreshBtn: {
    width: 34,
    height: 34,
    borderRadius: 10,
    backgroundColor: '#fff',
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 1,
    borderColor: 'rgba(77, 124, 15, 0.2)',
  },

  centerBox: { paddingVertical: 20, alignItems: 'center', gap: 8 },
  mutedText: { fontSize: 13, color: COLORS.textMuted, textAlign: 'center', lineHeight: 18 },
  noticeBar: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    backgroundColor: 'rgba(77, 124, 15, 0.08)',
    borderRadius: 10,
    padding: 10,
  },
  noticeText: { flex: 1, fontSize: 12, color: COLORS.primaryDark, lineHeight: 17 },

  kpiGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 10 },
  kpiTile: {
    width: '48%',
    backgroundColor: '#fafaf8',
    borderRadius: 14,
    padding: 12,
    borderWidth: 1,
    borderColor: '#e2e2dd',
    shadowColor: '#111214',
    shadowOffset: { width: 0, height: 2 },
    shadowOpacity: 0.03,
    shadowRadius: 5,
    elevation: 1,
  },
  kpiLabel: { fontSize: 10, fontWeight: '700', color: COLORS.textMuted, textTransform: 'uppercase' },
  kpiVal: { fontSize: 15, fontWeight: '800', color: COLORS.textMain, marginTop: 4 },
  kpiMeta: { fontSize: 11, color: COLORS.textMuted, marginTop: 2 },

  subPanel: {
    backgroundColor: '#f7f7f5',
    borderRadius: 14,
    padding: 12,
    borderWidth: 1,
    borderColor: '#e2e2dd',
    gap: 8,
  },
  subTitleRow: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  subTitle: { fontSize: 14, fontWeight: '800', color: COLORS.textMain },

  capForecastItem: {
    backgroundColor: '#ffffff',
    borderRadius: 12,
    padding: 11,
    borderWidth: 1,
    borderColor: '#e6e6e2',
    gap: 4,
  },
  rowBetween: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', gap: 8 },
  badge: { paddingHorizontal: 8, paddingVertical: 2, borderRadius: 999 },
  badgeText: { fontSize: 10, fontWeight: '700' },
  progressTrack: {
    height: 6,
    backgroundColor: 'rgba(0,0,0,0.07)',
    borderRadius: 3,
    marginTop: 4,
    overflow: 'hidden',
    position: 'relative',
  },
  progressProjected: {
    position: 'absolute',
    top: 0,
    left: 0,
    bottom: 0,
    opacity: 0.3,
    borderRadius: 3,
  },
  progressFill: { height: '100%', borderRadius: 3 },

  uncappedBox: { marginTop: 4, paddingTop: 8, borderTopWidth: 1, borderTopColor: 'rgba(0,0,0,0.06)', gap: 6 },
  uncappedLabel: { fontSize: 12, fontWeight: '700', color: COLORS.textMuted },
  presetsRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  presetPill: {
    backgroundColor: 'rgba(77, 124, 15, 0.09)',
    paddingHorizontal: 10,
    paddingVertical: 6,
    borderRadius: 999,
  },
  presetPillActive: { backgroundColor: COLORS.primary },
  presetText: { fontSize: 12, fontWeight: '700', color: COLORS.primaryDark },

  listRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
    backgroundColor: '#ffffff',
    borderRadius: 12,
    padding: 11,
    borderWidth: 1,
    borderColor: '#e6e6e2',
  },
  itemTitle: { fontSize: 13, fontWeight: '700', color: COLORS.textMain },
  itemSub: { fontSize: 11, color: COLORS.textMuted, marginTop: 2 },
  rowAmt: { fontSize: 13, fontWeight: '800', color: COLORS.error },

  tabGroup: {
    flexDirection: 'row',
    backgroundColor: '#f2f2ee',
    borderRadius: 12,
    padding: 4,
    marginBottom: 12,
    borderWidth: 1,
    borderColor: '#e6e6e2',
  },
  tabBtn: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
    paddingVertical: 8,
    borderRadius: 9,
  },
  tabBtnActive: { backgroundColor: COLORS.primary },
  tabText: { fontSize: 12, fontWeight: '600', color: COLORS.textMuted },
  tabTextActive: { color: '#fff', fontWeight: '700' },

  inputLabel: { fontSize: 12, fontWeight: '700', color: COLORS.textMain, marginBottom: 4 },
  input: {
    backgroundColor: '#fff',
    borderWidth: 1,
    borderColor: '#cbd5e1',
    borderRadius: 10,
    paddingHorizontal: 10,
    paddingVertical: 8,
    fontSize: 13,
    color: COLORS.textMain,
    marginBottom: 8,
  },
  twoInputsRow: { flexDirection: 'row', gap: 8 },
  selectBtn: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    backgroundColor: '#fff',
    borderWidth: 1,
    borderColor: '#cbd5e1',
    borderRadius: 10,
    paddingHorizontal: 10,
    paddingVertical: 9,
    marginBottom: 8,
  },
  selectBtnText: { fontSize: 13, fontWeight: '600', color: COLORS.textMain },

  actionBtnRow: { flexDirection: 'row', gap: 8, marginTop: 8 },
  primaryBtnSm: {
    flex: 1,
    backgroundColor: COLORS.primary,
    borderRadius: 10,
    paddingVertical: 10,
    alignItems: 'center',
  },
  primaryBtnXs: {
    backgroundColor: COLORS.primary,
    borderRadius: 8,
    paddingHorizontal: 10,
    paddingVertical: 6,
  },
  primaryBtnText: { color: '#fff', fontSize: 12, fontWeight: '700' },
  outlineBtnSm: {
    flex: 1,
    borderWidth: 1,
    borderColor: COLORS.primary,
    borderRadius: 10,
    paddingVertical: 10,
    alignItems: 'center',
  },
  outlineBtnText: { color: COLORS.primary, fontSize: 12, fontWeight: '700' },
  savedGoalsWrap: { marginTop: 8, paddingTop: 8, borderTopWidth: 1, borderTopColor: 'rgba(0,0,0,0.06)', gap: 6 },
  iconActionBtn: { padding: 6 },

  miniMetricsRow: { flexDirection: 'row', gap: 8 },
  miniMetric: {
    flex: 1,
    backgroundColor: '#ffffff',
    borderRadius: 12,
    padding: 9,
    borderWidth: 1,
    borderColor: '#e6e6e2',
    alignItems: 'center',
  },
  miniLabel: { fontSize: 10, fontWeight: '600', color: COLORS.textMuted, textAlign: 'center' },
  miniVal: { fontSize: 13, fontWeight: '800', color: COLORS.textMain, marginTop: 2 },

  mainCard: { alignItems: 'center', gap: 10 },
  heroHeaderRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8 },
  heroTitle: { fontSize: 18, fontWeight: '800', color: COLORS.textMain, textAlign: 'center' },
  subtitle: { fontSize: 13, color: COLORS.textMuted, textAlign: 'center', lineHeight: 19 },
  ctaBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    backgroundColor: COLORS.primary,
    paddingHorizontal: 22,
    paddingVertical: 12,
    borderRadius: 999,
    marginTop: 4,
  },
  ctaText: { color: '#fff', fontSize: 14, fontWeight: '700' },
  errorText: { color: COLORS.error, fontSize: 13, textAlign: 'center' },
  readyBox: {
    width: '100%',
    alignItems: 'center',
    paddingVertical: 24,
    paddingHorizontal: 16,
    backgroundColor: '#fafaf8',
    borderRadius: 16,
    borderWidth: 1,
    borderColor: '#e6e6e2',
    gap: 10,
    marginTop: 6,
  },
  emptyText: { fontSize: 13, color: COLORS.textMuted, textAlign: 'center', lineHeight: 19 },

  pieWrap: { alignItems: 'center', gap: 12 },
  legend: { width: '100%', gap: 6 },
  legendRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  dot: { width: 10, height: 10, borderRadius: 5 },
  legendLabel: { flex: 1, fontSize: 13, color: COLORS.textMain },
  legendVal: { fontSize: 13, fontWeight: '700', color: COLORS.textMain },

  insightBox: { borderLeftWidth: 4, borderRadius: 12, padding: 12, gap: 6 },
  insightHeader: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  insightIconCircle: {
    width: 30,
    height: 30,
    borderRadius: 15,
    alignItems: 'center',
    justifyContent: 'center',
  },
  insightTitle: { flex: 1, fontSize: 14, fontWeight: '800' },
  insightDesc: { fontSize: 13, lineHeight: 18 },
  stepsBox: {
    backgroundColor: '#ffffff',
    borderRadius: 10,
    padding: 10,
    borderWidth: 1,
    borderColor: 'rgba(17, 18, 20, 0.08)',
    gap: 6,
  },
  stepsHeading: { fontSize: 11, fontWeight: '800', textTransform: 'uppercase' },
  stepRow: { flexDirection: 'row', alignItems: 'flex-start', gap: 8 },
  stepText: { flex: 1, fontSize: 13, color: COLORS.textMain, lineHeight: 18 },

  capCard: {
    backgroundColor: '#ffffff',
    borderRadius: 12,
    padding: 12,
    borderWidth: 1,
    borderColor: '#e6e6e2',
    gap: 4,
  },
  capAmt: { fontSize: 15, fontWeight: '800', color: COLORS.primary },

  listRowCol: {
    backgroundColor: '#ffffff',
    borderRadius: 12,
    padding: 12,
    borderWidth: 1,
    borderColor: '#e6e6e2',
    gap: 8,
  },
  listRowHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 10,
  },
  askAiBtnRow: {
    flexDirection: 'row',
    justifyContent: 'flex-end',
  },
  askAiBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    paddingHorizontal: 10,
    paddingVertical: 5,
    borderRadius: 999,
    backgroundColor: 'rgba(101, 163, 13, 0.12)',
    borderWidth: 1,
    borderColor: 'rgba(77, 124, 15, 0.25)',
  },
  askAiBtnText: {
    fontSize: 11,
    fontWeight: '700',
    color: COLORS.primaryDark,
  },

  modalBackdrop: {
    flex: 1,
    backgroundColor: 'rgba(15, 23, 42, 0.4)',
    justifyContent: 'center',
    alignItems: 'center',
    padding: 20,
  },
  pickerModal: {
    width: '100%',
    maxWidth: 320,
    backgroundColor: '#fff',
    borderRadius: 18,
    padding: 14,
    gap: 8,
  },
  pickerOption: { paddingVertical: 10, paddingHorizontal: 12, borderRadius: 10 },
  pickerOptionActive: { backgroundColor: 'rgba(77, 124, 15, 0.1)' },
  pickerOptionText: { fontSize: 14, fontWeight: '600', color: COLORS.textMain },
});
