import React, { useEffect, useMemo, useState } from 'react';
import { StyleSheet, Text, TextInput, TouchableOpacity, View } from 'react-native';
import AsyncStorage from '@react-native-async-storage/async-storage';
import Svg, {
  ClipPath,
  Defs,
  Ellipse,
  LinearGradient as SvgLinearGradient,
  Path,
  Rect,
  Stop,
} from 'react-native-svg';
import { Ionicons } from '@expo/vector-icons';
import { useAuth } from '../context/AuthContext';
import { useLanguage } from '../context/LanguageContext';
import { formatShortVND } from '../utils/format';
import GlassCard from './GlassCard';
import { COLORS } from '../theme';

const STORAGE_KEY = 'budgetbot_jar_ratios_v1';
const DEFAULT_RATIOS = { needs: 50, wants: 30, savings: 20 };

const NEEDS_CATEGORIES = ['Food', 'Utilities', 'Transport', 'Health'];
const WANTS_CATEGORIES = ['Shopping', 'Entertainment', 'Subscriptions', 'Other'];

function GlassJarSVG({ idSuffix, fillPercent, centerText, isCenterLabel, fillColor, fillTopColor, isOver }) {
  const clamped = Math.max(0, Math.min(100, fillPercent));
  const bodyTop = 30;
  const bodyHeight = 82;
  const liquidHeight = (clamped / 100) * bodyHeight;
  const liquidY = bodyTop + (bodyHeight - liquidHeight);
  const textLight = clamped >= 52;

  return (
    <View style={styles.jarSvgWrap}>
      <Svg width={78} height={96} viewBox="0 0 98 120">
        <Defs>
          <ClipPath id={`jar-clip-${idSuffix}`}>
            <Rect x="15" y="29" width="68" height="84" rx="14" />
          </ClipPath>
          <SvgLinearGradient id={`jar-grad-${idSuffix}`} x1="0" y1="0" x2="0" y2="1">
            <Stop offset="0%" stopColor={fillTopColor} />
            <Stop offset="100%" stopColor={fillColor} />
          </SvgLinearGradient>
        </Defs>

        {/* Minimal Lid */}
        <Rect x="27" y="7" width="44" height="10" rx="4" fill="#141517" />
        <Rect x="31" y="17" width="36" height="6" rx="2" fill="#2c2f34" />
        <Rect x="28" y="23" width="42" height="5" rx="2.5" fill="#ecece8" stroke="#d4d4ce" strokeWidth="1" />

        {/* Jar Glass Body */}
        <Rect
          x="13"
          y="28"
          width="72"
          height="86"
          rx="16"
          fill="#fafaf8"
          stroke={isOver ? '#dc2626' : '#d4d4ce'}
          strokeWidth="1.5"
        />

        {/* Liquid Fill */}
        {clamped > 0 && (
          <Rect
            x="13"
            y={liquidY}
            width="72"
            height={liquidHeight + 6}
            fill={`url(#jar-grad-${idSuffix})`}
            clipPath={`url(#jar-clip-${idSuffix})`}
          />
        )}
        {clamped > 0 && (
          <Ellipse
            cx="49"
            cy={liquidY}
            rx="33"
            ry="2.6"
            fill="rgba(255, 255, 255, 0.24)"
            clipPath={`url(#jar-clip-${idSuffix})`}
          />
        )}

        {/* Glass Specular Reflection */}
        <Path
          d="M21 40 C21 36 23 34 25 34 L25 102 C23 102 21 100 21 96 Z"
          fill="rgba(255, 255, 255, 0.35)"
        />
      </Svg>

      <View style={styles.jarCenterOverlay} pointerEvents="none">
        <Text
          style={[
            styles.jarCenterText,
            isCenterLabel && styles.jarCenterLabel,
            { color: textLight ? '#ffffff' : '#111214' },
          ]}
        >
          {centerText}
        </Text>
      </View>
    </View>
  );
}

export default function BudgetJars503020({ summaryData, currentMonthLabel, onNavigateTransactions }) {
  const { user } = useAuth();
  const { language } = useLanguage();
  const storageKey = user?.user_id ? `${STORAGE_KEY}_${user.user_id}` : STORAGE_KEY;
  const [ratios, setRatios] = useState(DEFAULT_RATIOS);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState({ needs: '50', wants: '30', savings: '20' });

  useEffect(() => {
    let mounted = true;
    AsyncStorage.getItem(storageKey)
      .then((raw) => {
        if (!mounted) return;
        if (!raw) {
          setRatios(DEFAULT_RATIOS);
          setDraft({ needs: '50', wants: '30', savings: '20' });
          return;
        }
        const parsed = JSON.parse(raw);
        const n = Number(parsed?.needs);
        const w = Number(parsed?.wants);
        const s = Number(parsed?.savings);
        if (
          Number.isFinite(n) && Number.isFinite(w) && Number.isFinite(s) &&
          n >= 0 && w >= 0 && s >= 0 &&
          Math.round(n + w + s) === 100
        ) {
          setRatios({ needs: n, wants: w, savings: s });
          setDraft({ needs: String(n), wants: String(w), savings: String(s) });
        } else {
          setRatios(DEFAULT_RATIOS);
        }
      })
      .catch(() => {
        if (mounted) setRatios(DEFAULT_RATIOS);
      });
    return () => {
      mounted = false;
    };
  }, [storageKey]);

  const metrics = useMemo(() => {
    const byCat = summaryData?.by_category || {};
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

    const expenseMap = {};
    if (Array.isArray(summaryData?.spending_allocation)) {
      summaryData.spending_allocation.forEach((item) => {
        if (item.category !== 'Income' && Number(item.amount) > 0) {
          expenseMap[item.category] = Number(item.amount);
        }
      });
    } else {
      Object.entries(byCat).forEach(([cat, entry]) => {
        if (entry && entry.total < 0) expenseMap[cat] = Math.abs(entry.total);
      });
    }

    const sumCats = (list) => list.reduce((acc, cat) => acc + (expenseMap[cat] || 0), 0);

    const needsSpent = sumCats(NEEDS_CATEGORIES);
    const wantsSpent = sumCats(WANTS_CATEGORIES);
    const transferIn = Number(summaryData?.transfer_in ?? 0);
    const transferOut = Number(summaryData?.transfer_out ?? expenseMap.Transfer ?? 0);
    const operatingIncome = Number(
      summaryData?.operating_income ?? Math.max(0, totalIncome - transferIn)
    );
    const operatingExpense = Number(
      summaryData?.operating_expense ?? (needsSpent + wantsSpent)
    );
    const jarSavings = operatingIncome - operatingExpense;
    const netCashFlow = summaryData?.net_savings ?? totalIncome - totalExpense;

    return {
      totalIncome: operatingIncome,
      needsSpent,
      wantsSpent,
      transferOut,
      jarSavings,
      netCashFlow,
    };
  }, [summaryData]);

  const parseRatio = (v) => {
    const cleaned = String(v ?? '').trim().replace(',', '.');
    if (!cleaned) return 0;
    const num = Number(cleaned);
    return Number.isFinite(num) ? num : NaN;
  };
  const draftNums = {
    needs: parseRatio(draft.needs),
    wants: parseRatio(draft.wants),
    savings: parseRatio(draft.savings),
  };
  const draftSum = draftNums.needs + draftNums.wants + draftNums.savings;
  const isDraftValid =
    Number.isFinite(draftSum) &&
    draftNums.needs >= 0 &&
    draftNums.wants >= 0 &&
    draftNums.savings >= 0 &&
    Math.abs(draftSum - 100) < 0.01;

  const handleSave = async () => {
    if (!isDraftValid) return;
    setRatios(draftNums);
    setEditing(false);
    try {
      await AsyncStorage.setItem(storageKey, JSON.stringify(draftNums));
    } catch {
      // Ignore storage error
    }
  };

  const { totalIncome, needsSpent, wantsSpent, transferOut, jarSavings, netCashFlow } = metrics;

  const jars = useMemo(() => {
    if (totalIncome <= 0) return [];

    const needsTarget = (totalIncome * ratios.needs) / 100;
    const wantsTarget = (totalIncome * ratios.wants) / 100;
    const savingsTarget = (totalIncome * ratios.savings) / 100;

    const needsPct = needsTarget > 0 ? Math.round((needsSpent / needsTarget) * 100) : 0;
    const wantsPct = wantsTarget > 0 ? Math.round((wantsSpent / wantsTarget) * 100) : 0;
    const savingsPct = savingsTarget > 0 ? Math.max(0, Math.round((jarSavings / savingsTarget) * 100)) : 0;

    const needsOver = needsSpent > needsTarget;
    const wantsOver = wantsSpent > wantsTarget;
    const savingsDeficit = jarSavings < 0;
    const savingsReached = jarSavings >= savingsTarget && savingsTarget > 0;

    return [
      {
        key: 'needs',
        ratio: ratios.needs,
        name: language === 'vi' ? 'Thiết yếu' : 'Needs',
        actual: needsSpent,
        target: needsTarget,
        fillPercent: needsPct,
        centerText: needsOver
          ? (language === 'vi' ? 'Vượt mức\ncho phép' : 'Over\nlimit')
          : `${needsPct}%`,
        isCenterLabel: needsOver,
        isOver: needsOver,
        fillColor: needsOver ? '#b91c1c' : '#141517',
        fillTopColor: needsOver ? '#dc2626' : '#2d3138',
        statusColor: needsOver ? COLORS.error : (needsPct >= 85 ? COLORS.warn : COLORS.success),
        statusText: needsOver
          ? (language === 'vi' ? `Vượt ${formatShortVND(needsSpent - needsTarget)}` : `Over ${formatShortVND(needsSpent - needsTarget)}`)
          : (language === 'vi' ? `Còn ${formatShortVND(needsTarget - needsSpent)}` : `${formatShortVND(needsTarget - needsSpent)} left`),
      },
      {
        key: 'wants',
        ratio: ratios.wants,
        name: language === 'vi' ? 'Mong muốn' : 'Wants',
        actual: wantsSpent,
        target: wantsTarget,
        fillPercent: wantsPct,
        centerText: wantsOver
          ? (language === 'vi' ? 'Vượt mức\ncho phép' : 'Over\nlimit')
          : `${wantsPct}%`,
        isCenterLabel: wantsOver,
        isOver: wantsOver,
        fillColor: wantsOver ? '#b91c1c' : '#52555a',
        fillTopColor: wantsOver ? '#dc2626' : '#787c82',
        statusColor: wantsOver ? COLORS.error : (wantsPct >= 85 ? COLORS.warn : COLORS.success),
        statusText: wantsOver
          ? (language === 'vi' ? `Vượt ${formatShortVND(wantsSpent - wantsTarget)}` : `Over ${formatShortVND(wantsSpent - wantsTarget)}`)
          : (language === 'vi' ? `Còn ${formatShortVND(wantsTarget - wantsSpent)}` : `${formatShortVND(wantsTarget - wantsSpent)} left`),
      },
      {
        key: 'savings',
        ratio: ratios.savings,
        name: language === 'vi' ? 'Tiết kiệm' : 'Savings',
        actual: jarSavings,
        target: savingsTarget,
        fillPercent: savingsPct,
        centerText: `${savingsPct}%`,
        isCenterLabel: false,
        isOver: savingsDeficit,
        fillColor: savingsDeficit ? '#b91c1c' : '#4d7c0f',
        fillTopColor: savingsDeficit ? '#dc2626' : '#84cc16',
        statusColor: savingsDeficit ? COLORS.error : (savingsReached ? COLORS.success : COLORS.warn),
        statusText: savingsDeficit
          ? (language === 'vi' ? `Âm ${formatShortVND(Math.abs(jarSavings))}` : `-${formatShortVND(Math.abs(jarSavings))}`)
          : (savingsReached
              ? (language === 'vi' ? 'Đạt mục tiêu' : 'Goal met')
              : (language === 'vi' ? `Thiếu ${formatShortVND(savingsTarget - jarSavings)}` : `Need ${formatShortVND(savingsTarget - jarSavings)}`)),
      },
    ];
  }, [totalIncome, needsSpent, wantsSpent, jarSavings, ratios, language]);

  return (
    <GlassCard style={styles.card}>
      <View style={styles.header}>
        <View style={{ flex: 1 }}>
          <Text style={styles.eyebrow}>
            {language === 'vi'
              ? `QUY TẮC ${ratios.needs}/${ratios.wants}/${ratios.savings} · ${currentMonthLabel}`
              : `${ratios.needs}/${ratios.wants}/${ratios.savings} RULE · ${currentMonthLabel}`}
          </Text>
          <Text style={styles.title}>
            {language === 'vi' ? '3 Lọ Tài Chính Tháng Này' : "This Month's 3 Money Jars"}
          </Text>
        </View>
        <TouchableOpacity
          style={styles.configBtn}
          onPress={() => {
            setDraft({
              needs: String(ratios.needs),
              wants: String(ratios.wants),
              savings: String(ratios.savings),
            });
            setEditing((prev) => !prev);
          }}
        >
          <Ionicons name="options-outline" size={14} color={COLORS.textSecondary} />
          <Text style={styles.configBtnText}>{language === 'vi' ? 'Tùy chỉnh' : 'Edit'}</Text>
        </TouchableOpacity>
      </View>

      {editing && (
        <View style={styles.editorBox}>
          <View style={styles.editorFields}>
            <View style={styles.fieldCol}>
              <Text style={styles.fieldLabel}>{language === 'vi' ? 'Thiết yếu %' : 'Needs %'}</Text>
              <TextInput
                style={styles.fieldInput}
                keyboardType="numeric"
                value={draft.needs}
                onChangeText={(v) => setDraft({ ...draft, needs: v })}
              />
            </View>
            <View style={styles.fieldCol}>
              <Text style={styles.fieldLabel}>{language === 'vi' ? 'Mong muốn %' : 'Wants %'}</Text>
              <TextInput
                style={styles.fieldInput}
                keyboardType="numeric"
                value={draft.wants}
                onChangeText={(v) => setDraft({ ...draft, wants: v })}
              />
            </View>
            <View style={styles.fieldCol}>
              <Text style={styles.fieldLabel}>{language === 'vi' ? 'Tiết kiệm %' : 'Savings %'}</Text>
              <TextInput
                style={styles.fieldInput}
                keyboardType="numeric"
                value={draft.savings}
                onChangeText={(v) => setDraft({ ...draft, savings: v })}
              />
            </View>
          </View>

          <View style={styles.presetsRow}>
            {[
              [50, 30, 20],
              [60, 20, 20],
              [50, 20, 30],
            ].map(([n, w, s]) => (
              <TouchableOpacity
                key={`${n}-${w}-${s}`}
                style={styles.presetBtn}
                onPress={() => setDraft({ needs: String(n), wants: String(w), savings: String(s) })}
              >
                <Text style={styles.presetBtnText}>{`${n}/${w}/${s}`}</Text>
              </TouchableOpacity>
            ))}
          </View>

          <View style={styles.editorFooter}>
            <Text style={[styles.sumText, { color: isDraftValid ? COLORS.success : COLORS.error }]}>
              {language === 'vi' ? 'Tổng:' : 'Total:'} {draftSum}%
            </Text>
            <View style={{ flexDirection: 'row', gap: 8 }}>
              <TouchableOpacity style={styles.cancelBtn} onPress={() => setEditing(false)}>
                <Text style={styles.cancelBtnText}>{language === 'vi' ? 'Hủy' : 'Cancel'}</Text>
              </TouchableOpacity>
              <TouchableOpacity
                style={[styles.saveBtn, !isDraftValid && { opacity: 0.45 }]}
                disabled={!isDraftValid}
                onPress={handleSave}
              >
                <Text style={styles.saveBtnText}>{language === 'vi' ? 'Lưu' : 'Save'}</Text>
              </TouchableOpacity>
            </View>
          </View>
        </View>
      )}

      {totalIncome <= 0 ? (
        <View style={styles.emptyBox}>
          <Text style={styles.emptyTitle}>
            {language === 'vi' ? 'Chưa có Thu nhập tháng này' : 'No income this month'}
          </Text>
          <Text style={styles.emptySub}>
            {language === 'vi'
              ? 'Thêm 1 khoản Thu nhập để tự động chia 3 lọ 50/30/20.'
              : 'Add an Income transaction to calculate your 50/30/20 jars.'}
          </Text>
          {onNavigateTransactions && (
            <TouchableOpacity style={styles.emptyBtn} onPress={onNavigateTransactions}>
              <Text style={styles.emptyBtnText}>
                {language === 'vi' ? 'Thêm thu nhập' : 'Add income'}
              </Text>
            </TouchableOpacity>
          )}
        </View>
      ) : (
        <View style={styles.jarsRow}>
          {jars.map((jar, idx) => (
            <View key={jar.key} style={[styles.jarCol, idx < jars.length - 1 && styles.jarColDivider]}>
              <GlassJarSVG
                idSuffix={jar.key}
                fillPercent={jar.fillPercent}
                centerText={jar.centerText}
                isCenterLabel={jar.isCenterLabel}
                fillColor={jar.fillColor}
                fillTopColor={jar.fillTopColor}
                isOver={jar.isOver}
              />

              <Text style={styles.jarName} numberOfLines={1}>
                {jar.name} <Text style={styles.jarRatio}>({jar.ratio}%)</Text>
              </Text>

              <Text style={styles.jarMoney} numberOfLines={1}>
                <Text style={styles.jarMoneyBold}>
                  {jar.actual < 0 ? '-' : ''}
                  {formatShortVND(Math.abs(jar.actual))}
                </Text>
                {' / '}
                {formatShortVND(jar.target)}
              </Text>

              <Text style={[styles.jarStatus, { color: jar.statusColor }]} numberOfLines={1}>
                {jar.statusText}
              </Text>
            </View>
          ))}
        </View>
      )}

      {totalIncome > 0 && transferOut > 0 && (
        <View style={styles.transferNote}>
          <Text style={styles.transferNoteText}>
            {language === 'vi'
              ? `CK chi (${formatShortVND(transferOut)}) không tính vào chi tiêu · Dòng tiền ròng: ${netCashFlow < 0 ? '-' : ''}${formatShortVND(Math.abs(netCashFlow))}`
              : `Transfers out (${formatShortVND(transferOut)}) excluded from spending · Net cash: ${netCashFlow < 0 ? '-' : ''}${formatShortVND(Math.abs(netCashFlow))}`}
          </Text>
        </View>
      )}
    </GlassCard>
  );
}

const styles = StyleSheet.create({
  card: { padding: 16 },
  transferNote: {
    marginTop: 10,
    paddingTop: 8,
    borderTopWidth: 1,
    borderTopColor: 'rgba(17, 18, 20, 0.08)',
  },
  transferNoteText: {
    fontSize: 11,
    color: COLORS.textMuted,
    textAlign: 'center',
  },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
    paddingBottom: 12,
    marginBottom: 12,
    borderBottomWidth: 1,
    borderBottomColor: '#ecece8',
  },
  eyebrow: {
    fontSize: 10,
    fontWeight: '700',
    letterSpacing: 0.9,
    color: COLORS.textMuted,
    marginBottom: 2,
  },
  title: {
    fontSize: 15.5,
    fontWeight: '800',
    color: COLORS.textMain,
  },
  configBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 4,
    paddingHorizontal: 10,
    paddingVertical: 5,
    borderRadius: 999,
    borderWidth: 1,
    borderColor: '#e2e2dd',
    backgroundColor: '#ffffff',
  },
  configBtnText: {
    fontSize: 11.5,
    fontWeight: '600',
    color: COLORS.textSecondary,
  },
  editorBox: {
    padding: 12,
    borderRadius: 12,
    backgroundColor: '#fafaf8',
    borderWidth: 1,
    borderColor: COLORS.glassBorder,
    marginBottom: 12,
    gap: 10,
  },
  editorFields: { flexDirection: 'row', gap: 8 },
  fieldCol: { flex: 1 },
  fieldLabel: { fontSize: 11, fontWeight: '600', color: COLORS.textSecondary, marginBottom: 4 },
  fieldInput: {
    backgroundColor: '#ffffff',
    borderWidth: 1,
    borderColor: COLORS.borderStrong,
    borderRadius: 8,
    paddingVertical: 6,
    textAlign: 'center',
    fontSize: 14,
    fontWeight: '700',
    color: COLORS.textMain,
  },
  presetsRow: { flexDirection: 'row', gap: 6 },
  presetBtn: {
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderRadius: 999,
    backgroundColor: '#ffffff',
    borderWidth: 1,
    borderColor: '#e2e2dd',
  },
  presetBtnText: { fontSize: 11, fontWeight: '600', color: COLORS.textSecondary },
  editorFooter: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingTop: 8,
    borderTopWidth: 1,
    borderTopColor: '#ecece8',
  },
  sumText: { fontSize: 12.5, fontWeight: '700' },
  cancelBtn: {
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: 999,
    borderWidth: 1,
    borderColor: COLORS.borderStrong,
    backgroundColor: '#ffffff',
  },
  cancelBtnText: { fontSize: 12, fontWeight: '600', color: COLORS.textMain },
  saveBtn: {
    paddingHorizontal: 14,
    paddingVertical: 6,
    borderRadius: 999,
    backgroundColor: COLORS.primary,
  },
  saveBtnText: { fontSize: 12, fontWeight: '700', color: '#ffffff' },
  emptyBox: {
    padding: 14,
    borderRadius: 12,
    backgroundColor: '#fafaf8',
    borderWidth: 1,
    borderStyle: 'dashed',
    borderColor: COLORS.borderStrong,
    alignItems: 'center',
    gap: 6,
  },
  emptyTitle: { fontSize: 13.5, fontWeight: '700', color: COLORS.textMain },
  emptySub: { fontSize: 12, color: COLORS.textMuted, textAlign: 'center' },
  emptyBtn: {
    marginTop: 4,
    paddingHorizontal: 16,
    paddingVertical: 8,
    borderRadius: 999,
    backgroundColor: COLORS.primary,
  },
  emptyBtnText: { color: '#ffffff', fontSize: 12.5, fontWeight: '700' },
  jarsRow: {
    flexDirection: 'row',
    alignItems: 'flex-start',
  },
  jarCol: {
    flex: 1,
    alignItems: 'center',
    paddingHorizontal: 4,
    paddingVertical: 4,
  },
  jarColDivider: {
    borderRightWidth: 1,
    borderRightColor: '#ecece8',
  },
  jarSvgWrap: {
    width: 78,
    height: 96,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 8,
  },
  jarCenterOverlay: {
    position: 'absolute',
    top: 30,
    bottom: 8,
    left: 10,
    right: 10,
    alignItems: 'center',
    justifyContent: 'center',
  },
  jarCenterText: {
    fontSize: 13,
    fontWeight: '800',
    textAlign: 'center',
  },
  jarCenterLabel: {
    fontSize: 9.5,
    fontWeight: '700',
    lineHeight: 11.5,
  },
  jarName: {
    fontSize: 12,
    fontWeight: '700',
    color: COLORS.textMain,
    textAlign: 'center',
  },
  jarRatio: {
    fontWeight: '600',
    color: COLORS.textMuted,
  },
  jarMoney: {
    marginTop: 3,
    fontSize: 11,
    color: COLORS.textMuted,
    textAlign: 'center',
  },
  jarMoneyBold: {
    fontWeight: '800',
    color: COLORS.textMain,
  },
  jarStatus: {
    marginTop: 3,
    fontSize: 10.5,
    fontWeight: '700',
    textAlign: 'center',
  },
});
