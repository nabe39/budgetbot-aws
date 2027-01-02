import React, { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { formatCurrency } from '../utils/format';
import { useAuth } from '../context/AuthContext';
import { useLanguage } from '../context/LanguageContext';
import './BudgetJars503020.css';

const STORAGE_KEY = 'budgetbot_jar_ratios_v1';
const DEFAULT_RATIOS = { needs: 50, wants: 30, savings: 20 };

const NEEDS_CATEGORIES = ['Food', 'Utilities', 'Transport', 'Health'];
const WANTS_CATEGORIES = ['Shopping', 'Entertainment', 'Subscriptions', 'Other'];

function loadSavedRatios(storageKey = STORAGE_KEY) {
  try {
    const raw = localStorage.getItem(storageKey);
    if (!raw) return DEFAULT_RATIOS;
    const parsed = JSON.parse(raw);
    const n = Number(parsed?.needs);
    const w = Number(parsed?.wants);
    const s = Number(parsed?.savings);
    if (
      Number.isFinite(n) && Number.isFinite(w) && Number.isFinite(s) &&
      n >= 0 && w >= 0 && s >= 0 &&
      Math.round(n + w + s) === 100
    ) {
      return { needs: n, wants: w, savings: s };
    }
  } catch {
    // Ignore storage errors
  }
  return DEFAULT_RATIOS;
}

function GlassJarSVG({ idSuffix, fillPercent, centerText, isCenterLabel, fillColor, fillTopColor, isOver }) {
  const clamped = Math.max(0, Math.min(100, fillPercent));
  const bodyTop = 30;
  const bodyHeight = 82;
  const liquidHeight = (clamped / 100) * bodyHeight;
  const liquidY = bodyTop + (bodyHeight - liquidHeight);
  const textLight = clamped >= 52;

  return (
    <div className="jar-svg-wrap">
      <svg className="jar-svg" viewBox="0 0 98 120" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        <defs>
          <clipPath id={`jar-clip-${idSuffix}`}>
            <rect x="15" y="29" width="68" height="84" rx="14" />
          </clipPath>
          <linearGradient id={`jar-grad-${idSuffix}`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={fillTopColor} />
            <stop offset="100%" stopColor={fillColor} />
          </linearGradient>
        </defs>

        {/* Minimal Lid */}
        <rect x="27" y="7" width="44" height="10" rx="4" fill="#141517" />
        <rect x="31" y="17" width="36" height="6" rx="2" fill="#2c2f34" />
        <rect x="28" y="23" width="42" height="5" rx="2.5" fill="#ecece8" stroke="#d4d4ce" strokeWidth="1" />

        {/* Jar Glass Body */}
        <rect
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
        <g clipPath={`url(#jar-clip-${idSuffix})`}>
          {clamped > 0 && (
            <>
              <rect
                className="jar-fill-rect"
                x="13"
                y={liquidY}
                width="72"
                height={liquidHeight + 6}
                fill={`url(#jar-grad-${idSuffix})`}
              />
              <ellipse
                cx="49"
                cy={liquidY}
                rx="34"
                ry="2.8"
                fill="rgba(255, 255, 255, 0.24)"
              />
            </>
          )}
        </g>

        {/* Subtle Glass Reflection */}
        <path
          d="M21 40 C21 36 23 34 25 34 L25 102 C23 102 21 100 21 96 Z"
          fill="rgba(255, 255, 255, 0.35)"
        />
      </svg>

      <span
        className={`jar-center-pct${isCenterLabel ? ' is-label' : ''}`}
        style={{ color: textLight ? '#ffffff' : '#111214' }}
      >
        {centerText}
      </span>
    </div>
  );
}

export default function BudgetJars503020({ summaryData, currentMonthLabel }) {
  const { user } = useAuth();
  const { language, getCategoryName } = useLanguage();
  const navigate = useNavigate();

  const storageKey = user?.user_id ? `${STORAGE_KEY}_${user.user_id}` : STORAGE_KEY;
  const [ratios, setRatios] = useState(() => loadSavedRatios(storageKey));
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(ratios);

  useEffect(() => {
    const next = loadSavedRatios(storageKey);
    setRatios(next);
    setDraft(next);
  }, [storageKey]);

  const metrics = useMemo(() => {
    const byCat = summaryData?.by_category || {};
    const totalIncome =
      summaryData?.total_income ??
      Object.values(byCat)
        .filter((v) => v.total > 0)
        .reduce((s, v) => s + v.total, 0);

    const totalExpense =
      summaryData?.total_expense ??
      Object.values(byCat)
        .filter((v) => v.total < 0)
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

    const sumCategories = (catList) =>
      catList.reduce((acc, cat) => acc + (expenseMap[cat] || 0), 0);

    const needsSpent = sumCategories(NEEDS_CATEGORIES);
    const wantsSpent = sumCategories(WANTS_CATEGORIES);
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

  const draftSum = Number(draft.needs || 0) + Number(draft.wants || 0) + Number(draft.savings || 0);
  const isDraftValid =
    Number.isFinite(draftSum) &&
    Number(draft.needs) >= 0 &&
    Number(draft.wants) >= 0 &&
    Number(draft.savings) >= 0 &&
    Math.abs(draftSum - 100) < 0.01;

  const handleSaveRatios = () => {
    if (!isDraftValid) return;
    const clean = {
      needs: Number(draft.needs),
      wants: Number(draft.wants),
      savings: Number(draft.savings),
    };
    setRatios(clean);
    try {
      localStorage.setItem(storageKey, JSON.stringify(clean));
    } catch {
      // Ignore storage error
    }
    setEditing(false);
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

    const needsTooltip = NEEDS_CATEGORIES.map((c) => getCategoryName(c)).join(', ');
    const wantsTooltip = WANTS_CATEGORIES.map((c) => getCategoryName(c)).join(', ');
    const savingsTooltip =
      language === 'vi'
        ? 'Thu nhập − (Thiết yếu + Mong muốn), không tính Chuyển khoản đi là tiêu dùng'
        : 'Income − (Needs + Wants), excluding outgoing transfers from consumption';

    return [
      {
        key: 'needs',
        ratio: ratios.needs,
        name: language === 'vi' ? 'Thiết yếu' : 'Needs',
        tooltip: needsTooltip,
        actual: needsSpent,
        target: needsTarget,
        fillPercent: needsPct,
        centerText: needsOver
          ? (language === 'vi' ? 'Vượt mức cho phép' : 'Over limit')
          : `${needsPct}%`,
        isCenterLabel: needsOver,
        isOver: needsOver,
        fillColor: needsOver ? '#b91c1c' : '#141517',
        fillTopColor: needsOver ? '#dc2626' : '#2d3138',
        statusTone: needsOver ? 'danger' : (needsPct >= 85 ? 'warn' : 'ok'),
        statusText: needsOver
          ? (language === 'vi' ? `Vượt ${formatCurrency(needsSpent - needsTarget)}` : `Over ${formatCurrency(needsSpent - needsTarget)}`)
          : (language === 'vi' ? `Còn ${formatCurrency(needsTarget - needsSpent)}` : `${formatCurrency(needsTarget - needsSpent)} left`),
      },
      {
        key: 'wants',
        ratio: ratios.wants,
        name: language === 'vi' ? 'Mong muốn' : 'Wants',
        tooltip: wantsTooltip,
        actual: wantsSpent,
        target: wantsTarget,
        fillPercent: wantsPct,
        centerText: wantsOver
          ? (language === 'vi' ? 'Vượt mức cho phép' : 'Over limit')
          : `${wantsPct}%`,
        isCenterLabel: wantsOver,
        isOver: wantsOver,
        fillColor: wantsOver ? '#b91c1c' : '#52555a',
        fillTopColor: wantsOver ? '#dc2626' : '#787c82',
        statusTone: wantsOver ? 'danger' : (wantsPct >= 85 ? 'warn' : 'ok'),
        statusText: wantsOver
          ? (language === 'vi' ? `Vượt ${formatCurrency(wantsSpent - wantsTarget)}` : `Over ${formatCurrency(wantsSpent - wantsTarget)}`)
          : (language === 'vi' ? `Còn ${formatCurrency(wantsTarget - wantsSpent)}` : `${formatCurrency(wantsTarget - wantsSpent)} left`),
      },
      {
        key: 'savings',
        ratio: ratios.savings,
        name: language === 'vi' ? 'Tiết kiệm' : 'Savings',
        tooltip: savingsTooltip,
        actual: jarSavings,
        target: savingsTarget,
        fillPercent: savingsPct,
        centerText: `${savingsPct}%`,
        isCenterLabel: false,
        isOver: savingsDeficit,
        fillColor: savingsDeficit ? '#b91c1c' : '#4d7c0f',
        fillTopColor: savingsDeficit ? '#dc2626' : '#84cc16',
        statusTone: savingsDeficit ? 'danger' : (savingsReached ? 'ok' : 'warn'),
        statusText: savingsDeficit
          ? (language === 'vi' ? `Thâm hụt ${formatCurrency(Math.abs(jarSavings))}` : `Deficit ${formatCurrency(Math.abs(jarSavings))}`)
          : (savingsReached
              ? (language === 'vi' ? 'Đạt mục tiêu' : 'Goal met')
              : (language === 'vi' ? `Thiếu ${formatCurrency(savingsTarget - jarSavings)}` : `${formatCurrency(savingsTarget - jarSavings)} to go`)),
      },
    ];
  }, [totalIncome, needsSpent, wantsSpent, jarSavings, ratios, language, getCategoryName]);

  return (
    <div className="card jars-section">
      <div className="jars-header">
        <div>
          <div className="synex-eyebrow">
            {language === 'vi' ? `QUY TẮC ${ratios.needs}/${ratios.wants}/${ratios.savings} · ${currentMonthLabel}` : `${ratios.needs}/${ratios.wants}/${ratios.savings} RULE · ${currentMonthLabel}`}
          </div>
          <h3 className="jars-title">
            {language === 'vi' ? '3 Lọ Tài Chính Tháng Này' : 'This Month’s 3 Money Jars'}
          </h3>
        </div>

        <button
          type="button"
          className="jars-config-btn"
          onClick={() => {
            setDraft(ratios);
            setEditing((prev) => !prev);
          }}
        >
          <i className="fa-solid fa-sliders"></i>
          <span>{language === 'vi' ? 'Tùy chỉnh' : 'Customize'}</span>
        </button>
      </div>

      {editing && (
        <div className="jars-editor">
          <div className="jars-editor-row">
            <div className="jars-editor-fields">
              <div className="jars-editor-field">
                <label>{language === 'vi' ? 'Thiết yếu (%)' : 'Needs (%)'}</label>
                <input
                  type="number"
                  min={0}
                  max={100}
                  value={draft.needs}
                  onChange={(e) => setDraft({ ...draft, needs: Number(e.target.value) })}
                />
              </div>
              <div className="jars-editor-field">
                <label>{language === 'vi' ? 'Mong muốn (%)' : 'Wants (%)'}</label>
                <input
                  type="number"
                  min={0}
                  max={100}
                  value={draft.wants}
                  onChange={(e) => setDraft({ ...draft, wants: Number(e.target.value) })}
                />
              </div>
              <div className="jars-editor-field">
                <label>{language === 'vi' ? 'Tiết kiệm (%)' : 'Savings (%)'}</label>
                <input
                  type="number"
                  min={0}
                  max={100}
                  value={draft.savings}
                  onChange={(e) => setDraft({ ...draft, savings: Number(e.target.value) })}
                />
              </div>
            </div>

            <div className="jars-editor-presets">
              <button type="button" className="jars-preset-btn" onClick={() => setDraft({ needs: 50, wants: 30, savings: 20 })}>
                50 / 30 / 20
              </button>
              <button type="button" className="jars-preset-btn" onClick={() => setDraft({ needs: 60, wants: 20, savings: 20 })}>
                60 / 20 / 20
              </button>
              <button type="button" className="jars-preset-btn" onClick={() => setDraft({ needs: 50, wants: 20, savings: 30 })}>
                50 / 20 / 30
              </button>
            </div>
          </div>

          <div className="jars-editor-footer">
            <span className={`jars-sum-indicator ${isDraftValid ? 'valid' : 'invalid'}`}>
              {language === 'vi' ? 'Tổng:' : 'Total:'} {draftSum}%
              {!isDraftValid && (language === 'vi' ? ' (cần bằng 100%)' : ' (must equal 100%)')}
            </span>
            <div style={{ display: 'flex', gap: '0.5rem' }}>
              <button type="button" className="btn-outline" style={{ padding: '0.35rem 0.9rem', fontSize: '0.78rem' }} onClick={() => setEditing(false)}>
                {language === 'vi' ? 'Hủy' : 'Cancel'}
              </button>
              <button
                type="button"
                className="btn-primary"
                style={{ padding: '0.35rem 0.95rem', fontSize: '0.78rem' }}
                disabled={!isDraftValid}
                onClick={handleSaveRatios}
              >
                {language === 'vi' ? 'Lưu' : 'Save'}
              </button>
            </div>
          </div>
        </div>
      )}

      {totalIncome <= 0 ? (
        <div className="jars-empty-income">
          <div className="jars-empty-left">
            <div className="jars-empty-icon">
              <i className="fa-solid fa-jar"></i>
            </div>
            <div>
              <h4>
                {language === 'vi'
                  ? 'Chưa có Thu nhập trong tháng này'
                  : 'No income recorded this month'}
              </h4>
              <p>
                {language === 'vi'
                  ? 'Thêm ít nhất 1 khoản Thu nhập để tự động chia 3 lọ 50/30/20.'
                  : 'Add an Income transaction to automatically calculate your 50/30/20 jars.'}
              </p>
            </div>
          </div>
          <button type="button" className="btn-primary" onClick={() => navigate('/transactions')}>
            {language === 'vi' ? 'Thêm thu nhập' : 'Add income'}
          </button>
        </div>
      ) : (
        <div className="jars-grid">
          {jars.map((jar) => (
            <div key={jar.key} className="jar-col" title={jar.tooltip}>
              <GlassJarSVG
                idSuffix={jar.key}
                fillPercent={jar.fillPercent}
                centerText={jar.centerText}
                isCenterLabel={jar.isCenterLabel}
                fillColor={jar.fillColor}
                fillTopColor={jar.fillTopColor}
                isOver={jar.isOver}
              />

              <h4 className="jar-name">
                {jar.name} <span className="jar-name-ratio">({jar.ratio}%)</span>
              </h4>

              <div className="jar-money-line">
                <strong>
                  {jar.actual < 0 ? '-' : ''}
                  {formatCurrency(Math.abs(jar.actual))}
                </strong>{' '}
                / {formatCurrency(jar.target)}
              </div>

              <div className={`jar-status-line ${jar.statusTone}`}>
                {jar.statusText}
              </div>
            </div>
          ))}
        </div>
      )}

      {totalIncome > 0 && transferOut > 0 && (
        <div
          style={{
            marginTop: '0.85rem',
            paddingTop: '0.65rem',
            borderTop: '1px dashed var(--border-color, #e6e6e2)',
            fontSize: '0.78rem',
            color: 'var(--text-muted)',
            display: 'flex',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: '0.4rem',
          }}
        >
          <span>
            <i className="fa-solid fa-right-left" style={{ marginRight: '6px', opacity: 0.7 }}></i>
            {language === 'vi'
              ? `Chuyển khoản chi (${formatCurrency(transferOut)}) không tính vào chi tiêu Thiết yếu/Mong muốn.`
              : `Outgoing transfers (${formatCurrency(transferOut)}) are excluded from Needs/Wants spending.`}
          </span>
          <span>
            {language === 'vi' ? 'Dòng tiền ròng sau CK:' : 'Net cash after transfers:'}{' '}
            <strong>
              {netCashFlow < 0 ? '-' : ''}
              {formatCurrency(Math.abs(netCashFlow))}
            </strong>
          </span>
        </div>
      )}
    </div>
  );
}

