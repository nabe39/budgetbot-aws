import React, { useState, useEffect, useMemo, useRef } from 'react';
import apiClient from '../api/client';
import { formatCurrency, formatShortVND } from '../utils/format';
import {
  PieChart,
  Pie,
  Cell,
  Tooltip,
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Legend
} from 'recharts';
import { useUpload } from '../context/UploadContext';
import { useLanguage } from '../context/LanguageContext';
import CalendarPicker from '../components/CalendarPicker';
import BudgetJars503020 from '../components/BudgetJars503020';

function Overview() {
  const [loading, setLoading] = useState(false);
  const [summaryData, setSummaryData] = useState(null);
  const { submitUploadBatch, refreshTrigger } = useUpload();
  const { t, getCategoryName, language } = useLanguage();
  // Helper strings for current and previous month (e.g. 2026-12)
  const currentMonthStr = useMemo(() => {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
  }, []);

  const previousMonthStr = useMemo(() => {
    const now = new Date();
    const d = new Date(now.getFullYear(), now.getMonth() - 1, 1);
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
  }, []);

  const [periodMode, setPeriodMode] = useState('month'); // 'month' | 'all' | 'year'
  const [month, setMonth] = useState(() => {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
  });

  // Set of months that have data across all years (prefer available_months over monthly_trends)
  const availableMonthsSet = useMemo(() => {
    if (Array.isArray(summaryData?.available_months) && summaryData.available_months.length > 0) {
      return new Set(summaryData.available_months);
    }
    if (!summaryData || !summaryData.monthly_trends) return new Set();
    return new Set(summaryData.monthly_trends.map(item => item.month));
  }, [summaryData]);

  // Build chart trends:
  // - All-time mode with multi-year data: show chronological active months (up to last 12) so prior years aren't hidden.
  // - Month/year mode (or single-year all-time): show all 12 months (01..12) of the target calendar year.
  const last12MonthsTrends = useMemo(() => {
    const trends = summaryData?.monthly_trends || [];
    if (!month && trends.length > 0) {
      const years = new Set(trends.map(item => String(item.month || '').slice(0, 4)).filter(Boolean));
      if (years.size > 1) {
        return [...trends]
          .sort((a, b) => String(a.month).localeCompare(String(b.month)))
          .slice(-12);
      }
    }

    const trendMap = new Map(trends.map(item => [item.month, item]));
    let targetYear = parseInt(currentMonthStr.slice(0, 4), 10);
    if (month && month.length >= 4) {
      const selectedY = parseInt(month.slice(0, 4), 10);
      if (!isNaN(selectedY)) targetYear = selectedY;
    } else if (trends.length > 0) {
      const latestY = parseInt(trends[trends.length - 1].month.slice(0, 4), 10);
      if (!isNaN(latestY) && latestY > targetYear) targetYear = latestY;
    }

    const result = [];
    for (let m = 1; m <= 12; m++) {
      const mKey = `${targetYear}-${String(m).padStart(2, '0')}`;
      const existing = trendMap.get(mKey);
      result.push(
        existing || { month: mKey, income: 0, expense: 0, net: 0 }
      );
    }
    return result;
  }, [summaryData, currentMonthStr, month]);

  const requestSeqRef = useRef(0);

  // Fetch summary and transactions
  const fetchData = async () => {
    const seq = ++requestSeqRef.current;
    setLoading(true);
    try {
      const urlSuffix = month ? `?month=${month}` : '';
      const sumRes = await apiClient.get(`/summary${urlSuffix}`);
      if (seq !== requestSeqRef.current) return;
      setSummaryData(sumRes.data);
    } catch (err) {
      if (seq !== requestSeqRef.current) return;
      console.error(err);
    } finally {
      if (seq === requestSeqRef.current) {
        setLoading(false);
      }
    }
  };

  useEffect(() => {
    fetchData();
  }, [month, refreshTrigger]);

  const handleUpload = async (fileList) => {
    const files = Array.from(fileList || []).filter(Boolean);
    if (files.length === 0) return;
    await submitUploadBatch(files);
  };

  const handleDragOver = (e) => { e.preventDefault(); e.currentTarget.classList.add('dragover'); };
  const handleDragLeave = (e) => { e.preventDefault(); e.currentTarget.classList.remove('dragover'); };
  const handleDrop = (e) => {
    e.preventDefault();
    e.currentTarget.classList.remove('dragover');
    if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
      handleUpload(e.dataTransfer.files);
    }
  };

  // Format month for Bar Chart XAxis (e.g. 2026-05 -> 05/26)
  const formatMonthAxis = (mStr) => {
    if (!mStr || mStr.length < 7) return mStr;
    const parts = mStr.split('-');
    return `${parts[1]}/${parts[0].slice(2)}`;
  };

  // Custom Bar Chart Tooltip without gray hover background
  const CustomBarTooltip = ({ active, payload, label }) => {
    if (active && payload && payload.length) {
      const incVal = payload.find(p => p.dataKey === 'income')?.value || 0;
      const expVal = payload.find(p => p.dataKey === 'expense')?.value || 0;
      const netVal = incVal - expVal;

      let formattedMonth = label;
      if (label && label.length >= 7) {
        const [y, m] = label.split('-');
        formattedMonth = language === 'vi' ? `Tháng ${m}/${y}` : `${m}/${y}`;
      }

      return (
        <div style={{
          background: '#ffffff',
          borderRadius: '12px',
          padding: '0.8rem 1rem',
          boxShadow: '0 8px 28px rgba(17, 18, 20, 0.1)',
          border: '1px solid #e6e6e2',
          minWidth: '190px',
          fontSize: '0.82rem'
        }}>
          <div style={{ fontWeight: 700, color: '#111214', marginBottom: '0.5rem', display: 'flex', alignItems: 'center', gap: '6px' }}>
            <i className="fa-regular fa-calendar" style={{ color: '#4d7c0f' }}></i>
            {formattedMonth}
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', gap: '1rem', marginBottom: '0.3rem' }}>
            <span style={{ color: '#52555a', fontWeight: 500 }}>{t('overview.income_bar')}</span>
            <strong className="tabular-nums" style={{ color: '#3f6212' }}>+{formatCurrency(incVal)}</strong>
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', gap: '1rem', marginBottom: '0.35rem' }}>
            <span style={{ color: '#52555a', fontWeight: 500 }}>{t('overview.expense_bar')}</span>
            <strong className="tabular-nums" style={{ color: '#111214' }}>-{formatCurrency(expVal)}</strong>
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', gap: '1rem', paddingTop: '0.4rem', borderTop: '1px solid #ecece8' }}>
            <span style={{ color: '#52555a', fontWeight: 600 }}>{t('txn.net_balance')}</span>
            <strong className="tabular-nums" style={{ color: netVal >= 0 ? '#3f6212' : '#b91c1c' }}>
              {netVal >= 0 ? '+' : ''}{formatCurrency(netVal)}
            </strong>
          </div>
        </div>
      );
    }
    return null;
  };

  return (
    <div>
      {/* COMPACT UPLOAD SECTION */}
      <div className="card" style={{ padding: '1.15rem 1.4rem', marginBottom: '1.25rem' }}>
        <label
          className="drop"
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: '1rem',
            padding: '1rem 1.25rem',
            textAlign: 'left'
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.95rem' }}>
            <div style={{
              width: '42px',
              height: '42px',
              borderRadius: '11px',
              background: '#141517',
              color: '#a3e635',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              flexShrink: 0
            }}>
              <i className="fa-solid fa-cloud-arrow-up" style={{ fontSize: '1.05rem', margin: 0, color: '#a3e635' }}></i>
            </div>
            <div>
              <p style={{ margin: 0, color: '#111214', fontWeight: 600, fontSize: '0.92rem' }}>{t('overview.upload_title')}</p>
              <p style={{ margin: '2px 0 0', fontSize: '0.78rem', color: 'var(--text-muted)' }}>{t('overview.upload_sub')}</p>
            </div>
          </div>
          <span style={{
            padding: '0.48rem 1rem',
            borderRadius: '999px',
            background: '#111214',
            color: '#ffffff',
            fontSize: '0.8rem',
            fontWeight: 600,
            whiteSpace: 'nowrap'
          }}>
            {language === 'vi' ? 'Chọn tệp / ảnh' : 'Select files'}
          </span>
          <input
            type="file"
            multiple
            accept=".csv,.txt,.xlsx,.pdf,.png,.jpg,.jpeg,.webp"
            style={{ display: 'none' }}
            onChange={(e) => {
              handleUpload(e.target.files);
              e.target.value = '';
            }}
          />
        </label>
      </div>

      {/* SUMMARY SECTION */}
      <div className="card">
        {/* Header & Filter Controls */}
        <div style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          marginBottom: '1.5rem',
          flexWrap: 'wrap',
          gap: '1rem',
          position: 'relative',
          zIndex: 20
        }}>
          <div>
            <div className="synex-eyebrow" style={{ marginBottom: '0.25rem' }}>
              {language === 'vi' ? 'TỔNG QUAN TÀI CHÍNH' : 'WEALTH OVERVIEW'}
            </div>
            <h3 style={{ margin: 0, fontSize: '1.25rem', fontWeight: 700, color: '#111214' }}>
              {t('overview.spending_summary')}
            </h3>
            {month ? (
                <span style={{ fontSize: '0.8rem', color: 'var(--accent-moss)', fontWeight: 600, display: 'inline-flex', alignItems: 'center', gap: '5px', marginTop: '0.3rem' }}>
                  <i className="fa-regular fa-calendar-check"></i>
                  {month.length === 4
                    ? (language === 'vi' ? `Đang xem: Năm ${month}` : `Viewing: ${month}`)
                    : (language === 'vi' ? `Đang xem: Tháng ${month.split('-')[1]}/${month.split('-')[0]}` : `Viewing: ${month}`)}
                </span>
                ) : (
                  <span style={{ fontSize: '0.8rem', color: 'var(--text-muted)', display: 'inline-flex', alignItems: 'center', gap: '5px', marginTop: '0.3rem' }}>
                    <i className="fa-solid fa-globe"></i>
                    {t('overview.all_time')}
                  </span>
            )}
                </div>

                {/* Filter Pills (Tabs) & Visual Calendar Picker */}
                <div style={{ display: 'flex', alignItems: 'center', gap: '0.65rem', flexWrap: 'wrap' }}>
                  <div style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    background: '#f1f1ee',
                    padding: '3px',
                    borderRadius: '999px',
                    border: '1px solid #e6e6e2'
                  }}>
                    <button
                      type="button"
                      onClick={() => { setPeriodMode('month'); setMonth(currentMonthStr); }}
                      style={{
                        background: month === currentMonthStr ? '#111214' : 'transparent',
                        color: month === currentMonthStr ? '#ffffff' : '#52555a',
                        border: 'none',
                        padding: '0.4rem 0.9rem',
                        borderRadius: '999px',
                        fontSize: '0.8rem',
                        fontWeight: 600,
                        cursor: 'pointer',
                        transition: 'all 0.18s ease'
                      }}
                    >
                      {t('overview.current_month')}
                    </button>
                    <button
                      type="button"
                      onClick={() => { setPeriodMode('month'); setMonth(previousMonthStr); }}
                      style={{
                        background: month === previousMonthStr ? '#111214' : 'transparent',
                        color: month === previousMonthStr ? '#ffffff' : '#52555a',
                        border: 'none',
                        padding: '0.4rem 0.9rem',
                        borderRadius: '999px',
                        fontSize: '0.8rem',
                        fontWeight: 600,
                        cursor: 'pointer',
                        transition: 'all 0.18s ease'
                      }}
                    >
                      {t('overview.previous_month')}
                    </button>
                    <button
                      type="button"
                      onClick={() => { setPeriodMode('all'); setMonth(''); }}
                      style={{
                        background: month === '' ? '#111214' : 'transparent',
                        color: month === '' ? '#ffffff' : '#52555a',
                        border: 'none',
                        padding: '0.4rem 0.9rem',
                        borderRadius: '999px',
                        fontSize: '0.8rem',
                        fontWeight: 600,
                        cursor: 'pointer',
                        transition: 'all 0.18s ease',
                        display: 'flex',
                        alignItems: 'center',
                        gap: '5px'
                      }}
                    >
                      {t('overview.all_time')}
                    </button>
                  </div>

                  {(() => {
                    const isCustomPeriod = Boolean(month) && month !== currentMonthStr && month !== previousMonthStr;
                    return (
                      <CalendarPicker
                        mode={isCustomPeriod ? periodMode : 'all'}
                        value={isCustomPeriod ? month : ''}
                        onChange={(newMode, newVal) => {
                          setPeriodMode(newMode);
                          setMonth(newVal);
                        }}
                        modes={['all', 'month', 'year']}
                        availableMonths={availableMonthsSet}
                        alignRight
                      />
                    );
                  })()}
                </div>
              </div>

        {loading ? (
              <div style={{ textAlign: 'center', padding: '2rem' }}><span className="spinner"></span></div>
            ) : (!summaryData || !summaryData.by_category || Object.keys(summaryData.by_category).length === 0) ? (
              <div style={{ textAlign: 'center', padding: '2rem', color: 'var(--text-muted)' }}>{t('overview.no_data')}</div>
            ) : (
              <>
                {/* 1. 4 SUMMARY TOTAL TILES — SYNEX WEALTH CARDS */}
                <div className="summary-totals" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(205px, 1fr))', gap: '1rem', marginBottom: '1.75rem' }}>
                  {(() => {
                    const byCat = summaryData.by_category || {};
                    const totalIncome = summaryData.total_income ?? Object.values(byCat).filter(v => v.total > 0).reduce((s, v) => s + v.total, 0);
                    const totalExpense = summaryData.total_expense ?? Object.values(byCat).filter(v => v.total < 0).reduce((s, v) => s + Math.abs(v.total), 0);
                    const net = summaryData.net_savings ?? (totalIncome - totalExpense);
                    const savingsRate = summaryData.savings_rate ?? (totalIncome > 0 ? Math.round((net / totalIncome) * 100) : 0);

                    let savingsBadge = { text: t('savings.outstanding'), bg: '#e4f0c5', color: '#3f6212', icon: 'fa-arrow-trend-up' };
                    if (savingsRate < 0) {
                      savingsBadge = { text: t('savings.deficit'), bg: '#fee2e2', color: '#b91c1c', icon: 'fa-triangle-exclamation' };
                    } else if (savingsRate < 20) {
                      savingsBadge = { text: t('savings.low'), bg: '#fef3c7', color: '#b45309', icon: 'fa-circle-exclamation' };
                    } else if (savingsRate < 50) {
                      savingsBadge = { text: t('savings.healthy'), bg: '#e4f0c5', color: '#3f6212', icon: 'fa-circle-check' };
                    }

                    return (
                      <>
                        {/* Hero Net Savings — Dark Moss Organic Card */}
                        <div className="total-tile" style={{
                          padding: '1.25rem 1.35rem',
                          background: 'var(--accent-dark-moss)',
                          borderRadius: '16px',
                          border: '1px solid #2b3c22',
                          color: '#ffffff',
                          display: 'flex',
                          flexDirection: 'column',
                          justifyContent: 'space-between'
                        }}>
                          <div className="synex-eyebrow" style={{ color: '#b7c7a8', display: 'flex', alignItems: 'center', gap: '6px' }}>
                            <i className="fa-solid fa-wallet" style={{ color: '#a3e635' }}></i>
                            {t('overview.net_savings')}
                          </div>
                          <div className="tabular-nums" style={{ fontSize: '1.65rem', fontWeight: 800, marginTop: '0.55rem', color: net >= 0 ? '#ffffff' : '#fca5a5', letterSpacing: '-0.02em' }}>
                            {net >= 0 ? '' : '-'}{formatCurrency(Math.abs(net))}
                          </div>
                        </div>

                        {/* Total Income */}
                        <div className="total-tile" style={{
                          padding: '1.25rem 1.35rem',
                          background: '#fafaf8',
                          borderRadius: '16px',
                          border: '1px solid #e6e6e2'
                        }}>
                          <div className="synex-eyebrow" style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                            <i className="fa-solid fa-arrow-down-left" style={{ color: '#4d7c0f' }}></i>
                            {t('overview.total_income')}
                          </div>
                          <div className="tabular-nums" style={{ fontSize: '1.65rem', fontWeight: 800, marginTop: '0.55rem', color: '#111214', letterSpacing: '-0.02em' }}>
                            {formatCurrency(totalIncome)}
                          </div>
                        </div>

                        {/* Total Expenses */}
                        <div className="total-tile" style={{
                          padding: '1.25rem 1.35rem',
                          background: '#fafaf8',
                          borderRadius: '16px',
                          border: '1px solid #e6e6e2'
                        }}>
                          <div className="synex-eyebrow" style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                            <i className="fa-solid fa-arrow-up-right" style={{ color: '#b91c1c' }}></i>
                            {t('overview.total_expenses')}
                          </div>
                          <div className="tabular-nums" style={{ fontSize: '1.65rem', fontWeight: 800, marginTop: '0.55rem', color: '#111214', letterSpacing: '-0.02em' }}>
                            {formatCurrency(totalExpense)}
                          </div>
                        </div>

                        {/* Savings Rate — Soft Cream-Olive Highlight Card */}
                        <div className="total-tile" style={{
                          padding: '1.25rem 1.35rem',
                          background: 'var(--accent-moss-soft)',
                          borderRadius: '16px',
                          border: '1px solid var(--accent-moss-border)'
                        }}>
                          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.4rem' }}>
                            <div className="synex-eyebrow" style={{ color: '#3f6212' }}>
                              {t('overview.savings_rate')}
                            </div>
                            <span style={{ fontSize: '0.7rem', fontWeight: 700, padding: '2px 8px', borderRadius: '999px', background: savingsBadge.bg, color: savingsBadge.color }}>
                              {savingsBadge.text}
                            </span>
                          </div>
                          <div className="tabular-nums" style={{ fontSize: '1.65rem', fontWeight: 800, marginTop: '0.45rem', color: '#111214', letterSpacing: '-0.02em' }}>
                            {savingsRate}%
                          </div>
                          <div style={{ height: '5px', background: 'rgba(17,18,20,0.08)', borderRadius: '999px', marginTop: '0.55rem', overflow: 'hidden' }}>
                            <div style={{ height: '100%', width: `${Math.max(0, Math.min(100, savingsRate))}%`, background: savingsBadge.color, borderRadius: '999px', transition: 'width 0.6s ease' }}></div>
                          </div>
                        </div>
                      </>
                    );
                  })()}
                </div>

                {/* TOP 3 DRIVERS — HIGHLIGHTED 3-CARD SPOTLIGHT */}
                {summaryData.top_3_drivers && summaryData.top_3_drivers.length > 0 && (() => {
                  const totalExp = summaryData.total_expense
                    ?? Object.values(summaryData.by_category || {}).filter(v => v.total < 0).reduce((s, v) => s + Math.abs(v.total), 0);
                  const top3Sum = summaryData.top_3_drivers.reduce((s, d) => s + Math.abs(d.total || 0), 0);
                  const top3Share = totalExp > 0 ? Math.round((top3Sum / totalExp) * 100) : 0;

                  const rankStyles = [
                    {
                      badgeBg: '#111214',
                      badgeColor: '#a3e635',
                      cardBg: '#ffffff',
                      cardBorder: '#111214',
                      barColor: '#111214',
                      accentBar: '#65a30d',
                    },
                    {
                      badgeBg: '#4d7c0f',
                      badgeColor: '#ffffff',
                      cardBg: '#f9fbf4',
                      cardBorder: '#d9e8b8',
                      barColor: '#4d7c0f',
                      accentBar: '#4d7c0f',
                    },
                    {
                      badgeBg: '#e6e6e2',
                      badgeColor: '#111214',
                      cardBg: '#fafaf8',
                      cardBorder: '#e6e6e2',
                      barColor: '#52555a',
                      accentBar: '#858990',
                    },
                  ];

                  return (
                    <div style={{
                      marginBottom: '2rem',
                      padding: '1.15rem 1.25rem',
                      background: '#f7f7f5',
                      borderRadius: '16px',
                      border: '1px solid #e6e6e2'
                    }}>
                      <div style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        flexWrap: 'wrap',
                        gap: '0.5rem',
                        marginBottom: '0.95rem'
                      }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '0.55rem' }}>
                          <span style={{
                            width: '8px',
                            height: '8px',
                            borderRadius: '50%',
                            background: '#65a30d',
                            display: 'inline-block'
                          }}></span>
                          <span style={{
                            fontSize: '0.82rem',
                            fontWeight: 800,
                            letterSpacing: '0.07em',
                            textTransform: 'uppercase',
                            color: '#111214'
                          }}>
                            {t('overview.top_drivers')}
                          </span>
                        </div>
                        {totalExp > 0 && (
                          <span style={{
                            fontSize: '0.75rem',
                            fontWeight: 700,
                            padding: '3px 10px',
                            borderRadius: '999px',
                            background: '#ffffff',
                            border: '1px solid #e2e2dd',
                            color: '#3f6212'
                          }}>
                            {language === 'vi'
                              ? `Chiếm ${top3Share}% tổng chi tiêu`
                              : `${top3Share}% of total expenses`}
                          </span>
                        )}
                      </div>

                      <div style={{
                        display: 'grid',
                        gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))',
                        gap: '0.9rem'
                      }}>
                        {summaryData.top_3_drivers.map((d, i) => {
                          const st = rankStyles[i] || rankStyles[2];
                          const amt = Math.abs(d.total || 0);
                          const pct = totalExp > 0 ? Math.round((amt / totalExp) * 100) : 0;
                          return (
                            <div key={d.category} style={{
                              position: 'relative',
                              padding: '1rem 1.15rem',
                              background: st.cardBg,
                              borderRadius: '14px',
                              border: `1.5px solid ${st.cardBorder}`,
                              boxShadow: i === 0 ? '0 8px 22px rgba(17, 18, 20, 0.08)' : '0 2px 8px rgba(17, 18, 20, 0.03)',
                              display: 'flex',
                              flexDirection: 'column',
                              gap: '0.55rem'
                            }}>
                              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '0.5rem' }}>
                                <span style={{
                                  display: 'inline-flex',
                                  alignItems: 'center',
                                  gap: '6px'
                                }}>
                                  <span style={{
                                    padding: '2px 8px',
                                    borderRadius: '999px',
                                    background: st.badgeBg,
                                    color: st.badgeColor,
                                    fontSize: '0.7rem',
                                    fontWeight: 800,
                                    letterSpacing: '0.04em'
                                  }}>
                                    #0{i + 1}
                                  </span>
                                  <strong style={{ color: '#111214', fontSize: '0.94rem' }}>
                                    {getCategoryName(d.category)}
                                  </strong>
                                </span>
                                <span className="tabular-nums" style={{
                                  fontSize: '0.78rem',
                                  fontWeight: 700,
                                  color: i === 0 ? '#4d7c0f' : '#52555a'
                                }}>
                                  {pct}%
                                </span>
                              </div>

                              <div className="tabular-nums" style={{
                                fontSize: '1.28rem',
                                fontWeight: 800,
                                color: '#111214',
                                letterSpacing: '-0.02em'
                              }}>
                                {formatCurrency(amt)}
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  );
                })()}

                {/* 2. 12-MONTH BAR CHART */}
                {last12MonthsTrends.length > 0 && (
                  <div style={{ marginBottom: '2.25rem' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1rem', borderBottom: '1px solid #ecece8', paddingBottom: '0.65rem' }}>
                      <h4 style={{ margin: 0, fontSize: '1rem', fontWeight: 700, color: '#111214' }}>
                        {t('overview.monthly_comparison')}
                      </h4>
                      <span className="synex-eyebrow">
                        {(() => {
                          const firstY = last12MonthsTrends[0]?.month?.slice(0, 4) || '';
                          const lastY = last12MonthsTrends[last12MonthsTrends.length - 1]?.month?.slice(0, 4) || firstY;
                          const yearLabel = firstY && lastY && firstY !== lastY ? `${firstY}–${lastY}` : firstY;
                          const countLabel = last12MonthsTrends.length;
                          return language === 'vi'
                            ? `NĂM ${yearLabel} · ${countLabel} THÁNG`
                            : `YEAR ${yearLabel} · ${countLabel} MONTHS`;
                        })()}
                      </span>
                    </div>
                    <div style={{ height: '300px', width: '100%' }}>
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart
                          data={last12MonthsTrends}
                          margin={{ top: 10, right: 12, left: 6, bottom: 5 }}
                        >
                          <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#ecece8" />
                          <XAxis
                            dataKey="month"
                            tickFormatter={formatMonthAxis}
                            interval={0}
                            stroke="#858990"
                            fontSize={11.5}
                            tickLine={false}
                            axisLine={{ stroke: '#e6e6e2' }}
                          />
                          <YAxis
                            tickFormatter={formatShortVND}
                            stroke="#858990"
                            fontSize={11.5}
                            tickLine={false}
                            axisLine={false}
                          />
                          <Tooltip
                            cursor={{ fill: 'rgba(17, 18, 20, 0.03)' }}
                            content={<CustomBarTooltip />}
                          />
                          <Legend
                            verticalAlign="top"
                            align="right"
                            iconType="circle"
                            iconSize={8}
                            wrapperStyle={{ paddingBottom: '10px', fontSize: '0.8rem' }}
                            formatter={(value) => (
                              <span style={{ color: '#52555a', fontWeight: 600 }}>
                                {value === 'income' ? t('overview.income_bar') : t('overview.expense_bar')}
                              </span>
                            )}
                          />
                          <Bar
                            dataKey="income"
                            name="income"
                            fill="#65a30d"
                            radius={[5, 5, 0, 0]}
                            maxBarSize={32}
                          />
                          <Bar
                            dataKey="expense"
                            name="expense"
                            fill="#18191b"
                            radius={[5, 5, 0, 0]}
                            maxBarSize={32}
                          />
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                  </div>
                )}

                {/* 3. SPENDING ALLOCATION DONUT & LIST */}
                <div>
                  <h4 style={{ marginTop: 0, marginBottom: '1.25rem', fontSize: '1rem', fontWeight: 700, color: '#111214', borderBottom: '1px solid #ecece8', paddingBottom: '0.65rem' }}>
                    {t('overview.spending_by_category')}
                  </h4>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: '2rem', alignItems: 'center' }}>
                    <div style={{ flex: '1 1 280px', height: '280px' }}>
                      {(() => {
                        const data = Array.isArray(summaryData.spending_allocation)
                          ? summaryData.spending_allocation
                              .filter(item => item.category !== 'Income' && Number(item.amount) > 0)
                              .map(item => ({ name: getCategoryName(item.category), rawName: item.category, value: Number(item.amount) }))
                              .sort((a, b) => b.value - a.value)
                          : Object.entries(summaryData.by_category || {})
                              .filter(([_, v]) => v.total < 0)
                              .map(([name, v]) => ({ name: getCategoryName(name), rawName: name, value: Math.abs(v.total) }))
                              .sort((a, b) => b.value - a.value);

                        const COLORS = ['#18191b', '#4d7c0f', '#65a30d', '#84cc16', '#52555a', '#858990', '#a16207', '#365314'];

                        if (data.length === 0) return <div style={{ textAlign: 'center', color: 'var(--text-muted)', marginTop: '50px' }}>{t('overview.no_data')}</div>;

                        return (
                          <ResponsiveContainer width="100%" height="100%">
                            <PieChart>
                              <Pie
                                data={data}
                                cx="50%"
                                cy="50%"
                                innerRadius={72}
                                outerRadius={102}
                                paddingAngle={3}
                                dataKey="value"
                                stroke="none"
                                cornerRadius={4}
                              >
                                {data.map((entry, index) => (
                                  <Cell key={`cell-${index}`} fill={COLORS[index % COLORS.length]} />
                                ))}
                              </Pie>
                              <Tooltip
                                formatter={(value) => formatCurrency(value)}
                                contentStyle={{ borderRadius: '10px', border: '1px solid #e6e6e2', boxShadow: '0 8px 24px rgba(17,18,20,0.08)', fontSize: '0.84rem' }}
                              />
                            </PieChart>
                          </ResponsiveContainer>
                        );
                      })()}
                    </div>

                    <div style={{ flex: '1 1 340px' }}>
                      {(() => {
                        const COLORS = ['#18191b', '#4d7c0f', '#65a30d', '#84cc16', '#52555a', '#858990', '#a16207', '#365314', '#b45309'];
                        const expenseItems = summaryData.spending_allocation
                          ? summaryData.spending_allocation.filter(item => item.category !== 'Income' && item.amount > 0).sort((a, b) => b.amount - a.amount)
                          : Object.entries(summaryData.by_category || {}).filter(([_, v]) => v.total < 0).map(([cat, v]) => ({
                            category: cat,
                            amount: Math.abs(v.total),
                            percentage: summaryData.total_expense ? Math.round((Math.abs(v.total) / summaryData.total_expense) * 100) : 0
                          })).sort((a, b) => b.amount - a.amount);

                        if (expenseItems.length === 0) {
                          return <div style={{ color: 'var(--text-muted)', textAlign: 'center', padding: '2rem' }}>{t('overview.no_data')}</div>;
                        }

                        return expenseItems.map((item, idx) => {
                          const color = COLORS[idx % COLORS.length];
                          return (
                            <div key={item.category} style={{ display: 'grid', gridTemplateColumns: '132px 1fr 48px 110px', alignItems: 'center', gap: '0.9rem', marginBottom: '0.8rem' }}>
                              <div style={{ fontWeight: 600, fontSize: '0.86rem', color: '#111214', display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                                <span style={{ width: '8px', height: '8px', borderRadius: '2px', background: color, display: 'inline-block', flexShrink: 0 }}></span>
                                {getCategoryName(item.category)}
                              </div>
                              <div style={{ height: '7px', background: '#f1f1ee', borderRadius: '999px', overflow: 'hidden' }}>
                                <div style={{ height: '100%', borderRadius: '999px', transition: 'width 0.6s ease', width: `${Math.min(100, item.percentage)}%`, background: color }}></div>
                              </div>
                              <div className="tabular-nums" style={{ fontSize: '0.78rem', fontWeight: 700, color: '#52555a', textAlign: 'right' }}>
                                {item.percentage}%
                              </div>
                              <div className="tabular-nums" style={{ textAlign: 'right', fontWeight: 700, fontSize: '0.86rem', color: '#111214' }}>
                                {formatCurrency(item.amount)}
                              </div>
                            </div>
                          );
                        });
                      })()}
                    </div>
                  </div>
                </div>
              </>
            )}
          </div>

          {/* 50 / 30 / 20 MONEY JARS — ONLY ON CURRENT MONTH TAB */}
          {!loading && month === currentMonthStr && (
            <BudgetJars503020
              summaryData={summaryData}
              currentMonthLabel={
                language === 'vi'
                  ? `THÁNG ${currentMonthStr.split('-')[1]}/${currentMonthStr.split('-')[0]}`
                  : currentMonthStr
              }
            />
          )}
        </div>
        );
}

export default Overview;
