import React, { useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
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
import { LinearGradient } from 'expo-linear-gradient';
import { SafeAreaView, useSafeAreaInsets } from 'react-native-safe-area-context';
import AsyncStorage from '@react-native-async-storage/async-storage';
import Markdown from 'react-native-markdown-display';
import { Ionicons } from '@expo/vector-icons';
import api from '../api/client';
import { useAuth } from '../context/AuthContext';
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

const TWO_WAY_CATEGORIES = ['Transfer', 'Other'];

const getCategoryIcon = (category) => {
  switch ((category || '').toLowerCase()) {
    case 'food':
      return 'fast-food-outline';
    case 'transport':
      return 'car-outline';
    case 'utilities':
      return 'flash-outline';
    case 'shopping':
      return 'bag-handle-outline';
    case 'entertainment':
      return 'film-outline';
    case 'subscriptions':
      return 'repeat-outline';
    case 'health':
      return 'heart-outline';
    case 'income':
      return 'wallet-outline';
    case 'transfer':
      return 'swap-horizontal-outline';
    default:
      return 'receipt-outline';
  }
};

export default function ChatScreen({ route, navigation }) {
  const { user } = useAuth();
  const { t, getCategoryName, language, toggleLanguage } = useLanguage();
  const insets = useSafeAreaInsets();
  const scrollRef = useRef(null);

  const [activeTab, setActiveTab] = useState('transaction'); // 'transaction' | 'chat'
  const [chatInput, setChatInput] = useState('');
  const [txnInput, setTxnInput] = useState('');
  const [chatLoading, setChatLoading] = useState(false);
  const [txnLoading, setTxnLoading] = useState(false);
  const [dynamicSuggestions, setDynamicSuggestions] = useState([]);
  const [expandedEvidence, setExpandedEvidence] = useState({});
  const [catPickerTarget, setCatPickerTarget] = useState(null); // { msgIndex, itemIdx, currentCat }

  const [chatHistory, setChatHistory] = useState([
    { sender: 'bot', text: t('chat.welcome_chat') },
  ]);
  const [txnHistory, setTxnHistory] = useState([
    { sender: 'bot', text: t('chat.welcome_txn') },
  ]);

  const chatHistoryRef = useRef(chatHistory);
  chatHistoryRef.current = chatHistory;
  const handledRequestIdRef = useRef(null);

  useEffect(() => {
    if (!user?.user_id) return;
    const loadHistories = async () => {
      try {
        const [savedChat, savedTxn] = await AsyncStorage.multiGet([
          `chat_history_${user.user_id}`,
          `chat_txn_history_${user.user_id}`,
        ]);
        if (savedChat[1]) setChatHistory(JSON.parse(savedChat[1]));
        if (savedTxn[1]) setTxnHistory(JSON.parse(savedTxn[1]));
      } catch {
        // Ignore storage errors
      }
    };
    loadHistories();
  }, [user]);

  useEffect(() => {
    if (user?.user_id) {
      AsyncStorage.setItem(`chat_history_${user.user_id}`, JSON.stringify(chatHistory)).catch(() => {});
    }
  }, [chatHistory, user]);

  useEffect(() => {
    if (user?.user_id) {
      AsyncStorage.setItem(`chat_txn_history_${user.user_id}`, JSON.stringify(txnHistory)).catch(() => {});
    }
  }, [txnHistory, user]);

  useEffect(() => {
    if (!user?.user_id) return;
    let active = true;
    api
      .get('/chat/suggestions', { params: { lang: language } })
      .then((res) => {
        if (active && Array.isArray(res.data?.suggestions)) {
          setDynamicSuggestions(res.data.suggestions);
        }
      })
      .catch(() => {
        if (active) setDynamicSuggestions([]);
      });
    return () => {
      active = false;
    };
  }, [user, language]);

  useEffect(() => {
    setTimeout(() => scrollRef.current?.scrollToEnd({ animated: true }), 80);
  }, [chatHistory, txnHistory, activeTab, chatLoading, txnLoading]);

  const sendMessage = async (overrideMsg = null, forceTab = null) => {
    const targetTab = forceTab || activeTab;
    if (targetTab === 'chat') {
      const msg = (typeof overrideMsg === 'string' ? overrideMsg : chatInput).trim();
      if (!msg || chatLoading) return;
      const snapshotHistory = chatHistoryRef.current || [];
      setChatHistory((prev) => [...prev, { sender: 'user', text: msg }]);
      if (typeof overrideMsg !== 'string') setChatInput('');
      setChatLoading(true);

      try {
        const historyPayload = [];
        for (const h of snapshotHistory) {
          if (historyPayload.length === 0 && h.sender === 'bot') continue;
          if (h.status === 'error') continue;
          historyPayload.push({
            role: h.sender === 'user' ? 'user' : 'assistant',
            content: h.text,
          });
        }
        const res = await api.post(
          '/chat',
          { message: msg, history: historyPayload },
          { timeout: 180000 }
        );
        setChatHistory((prev) => [
          ...prev,
          {
            sender: 'bot',
            text: res.data.reply,
            evidence: res.data.evidence_transactions || res.data.evidence || [],
            metrics: res.data.metrics || null,
            summaryCards: res.data.summary_cards || [],
            verificationStatus: res.data.verification_status || null,
            faithfulnessScore: res.data.faithfulness_score ?? null,
          },
        ]);
      } catch (err) {
        const detail = err.response?.data?.detail || err.message;
        const errText = detail ? `${t('chat.error_connect')} (${detail})` : t('chat.error_connect');
        setChatHistory((prev) => [...prev, { sender: 'bot', status: 'error', text: errText }]);
      } finally {
        setChatLoading(false);
      }
    } else {
      const msg = txnInput.trim();
      if (!msg || txnLoading) return;
      setTxnHistory((prev) => [...prev, { sender: 'user', text: msg }]);
      setTxnInput('');
      setTxnLoading(true);

      try {
        const res = await api.post('/chat/transaction', { message: msg });
        const st = res.data.status;
        if (st === 'saved' || st === 'updated' || st === 'deleted') {
          setTxnHistory((prev) => [
            ...prev,
            {
              sender: 'bot',
              text: res.data.message || '',
              status: st,
              transaction: res.data.transaction,
              previous: res.data.previous || null,
            },
          ]);
        } else if (st === 'clarify_direction') {
          setTxnHistory((prev) => [
            ...prev,
            {
              sender: 'bot',
              text: res.data.detail || '',
              status: 'clarify_direction',
              draft: res.data.draft || null,
            },
          ]);
        } else if (st === 'batch_preview') {
          setTxnHistory((prev) => [
            ...prev,
            {
              sender: 'bot',
              text: res.data.message || '',
              status: 'batch_preview',
              items: res.data.items || [],
              saving: false,
            },
          ]);
        } else if (st === 'ambiguous') {
          setTxnHistory((prev) => [
            ...prev,
            {
              sender: 'bot',
              text: res.data.detail || '',
              status: 'ambiguous',
              action: res.data.action,
              candidates: res.data.candidates || [],
              updates: res.data.updates || null,
            },
          ]);
        } else {
          setTxnHistory((prev) => [
            ...prev,
            {
              sender: 'bot',
              text: res.data.detail || t('chat.error_parse'),
              status: 'error',
            },
          ]);
        }
      } catch (err) {
        const detail = err.response?.data?.detail || err.message;
        const errText = detail ? `${t('chat.error_connect')} (${detail})` : t('chat.error_connect');
        setTxnHistory((prev) => [...prev, { sender: 'bot', status: 'error', text: errText }]);
      } finally {
        setTxnLoading(false);
      }
    }
  };

  const handleResolveAmbiguous = async (msgIndex, candidate, action, updates) => {
    try {
      if (action === 'delete') {
        await api.delete(`/transactions/${encodeURIComponent(candidate.id)}`);
        setTxnHistory((prev) =>
          prev.map((m, idx) =>
            idx === msgIndex
              ? { sender: 'bot', status: 'deleted', transaction: candidate, text: '' }
              : m
          )
        );
      } else if (action === 'edit' && updates) {
        const res = await api.put(`/transactions/${encodeURIComponent(candidate.id)}`, updates);
        setTxnHistory((prev) =>
          prev.map((m, idx) =>
            idx === msgIndex
              ? {
                  sender: 'bot',
                  status: 'updated',
                  transaction: res.data.transaction || { ...candidate, ...updates },
                  previous: candidate,
                  text: '',
                }
              : m
          )
        );
      }
    } catch {
      setTxnHistory((prev) => [
        ...prev,
        { sender: 'bot', text: t('chat.error_connect'), status: 'error' },
      ]);
    }
  };

  const handleResolveDirection = async (msgIndex, draft, direction) => {
    if (direction === 'cancel' || !draft) {
      setTxnHistory((prev) =>
        prev.map((m, idx) =>
          idx === msgIndex ? { sender: 'bot', text: t('chat.batch_cancelled') } : m
        )
      );
      return;
    }
    try {
      const isIncome = direction === 'in';
      const payload = {
        date: draft.date,
        description: draft.description,
        amount: isIncome ? Math.abs(Number(draft.amount)) : -Math.abs(Number(draft.amount)),
        category: isIncome
          ? draft.inflow_category || 'Income'
          : draft.outflow_category || 'Transfer',
        confidence: 'high',
        engine: 'user_confirmed',
      };
      const res = await api.post('/transactions', payload);
      setTxnHistory((prev) =>
        prev.map((m, idx) =>
          idx === msgIndex
            ? { sender: 'bot', status: 'saved', transaction: res.data.transaction || payload, text: '' }
            : m
        )
      );
    } catch (err) {
      const detail = err.response?.data?.detail || err.message;
      setTxnHistory((prev) => [
        ...prev,
        {
          sender: 'bot',
          text: detail ? `${t('chat.error_connect')} (${detail})` : t('chat.error_connect'),
          status: 'error',
        },
      ]);
    }
  };

  const handleBatchItemCategoryChange = (msgIndex, itemIdx, newCat) => {
    setTxnHistory((prev) =>
      prev.map((m, idx) => {
        if (idx !== msgIndex || !Array.isArray(m.items)) return m;
        const nextItems = m.items.map((item, j) => {
          if (j !== itemIdx) return item;
          const absAmt = Math.abs(Number(item.amount) || 0);
          let nextAmount = item.amount;
          if (newCat === 'Income') {
            nextAmount = absAmt;
          } else if (!TWO_WAY_CATEGORIES.includes(newCat)) {
            nextAmount = -absAmt;
          }
          return {
            ...item,
            category: newCat,
            amount: nextAmount,
            needs_direction: false,
          };
        });
        return { ...m, items: nextItems };
      })
    );
  };

  const handleBatchItemDirectionToggle = (msgIndex, itemIdx) => {
    setTxnHistory((prev) =>
      prev.map((m, idx) => {
        if (idx !== msgIndex || !Array.isArray(m.items)) return m;
        const nextItems = m.items.map((item, j) => {
          if (j !== itemIdx) return item;
          const absAmt = Math.abs(Number(item.amount) || 0);
          const nextIn = !(Number(item.amount) >= 0);
          let nextCat = item.category;
          if (nextIn && !TWO_WAY_CATEGORIES.includes(nextCat) && nextCat !== 'Income') {
            nextCat = 'Income';
          } else if (!nextIn && nextCat === 'Income') {
            nextCat = 'Transfer';
          }
          return {
            ...item,
            category: nextCat,
            amount: nextIn ? absAmt : -absAmt,
            needs_direction: false,
          };
        });
        return { ...m, items: nextItems };
      })
    );
  };

  const handleBatchRemoveItem = (msgIndex, itemIdx) => {
    setTxnHistory((prev) =>
      prev.map((m, idx) => {
        if (idx !== msgIndex || !Array.isArray(m.items)) return m;
        const nextItems = m.items.filter((_, j) => j !== itemIdx);
        if (nextItems.length === 0) {
          return { sender: 'bot', text: t('chat.batch_cancelled') };
        }
        return { ...m, items: nextItems };
      })
    );
  };

  const handleBatchCancel = (msgIndex) => {
    setTxnHistory((prev) =>
      prev.map((m, idx) =>
        idx === msgIndex ? { sender: 'bot', text: t('chat.batch_cancelled') } : m
      )
    );
  };

  const handleBatchSaveAll = async (msgIndex) => {
    const targetMsg = txnHistory[msgIndex];
    if (!targetMsg || !Array.isArray(targetMsg.items) || targetMsg.items.length === 0 || targetMsg.saving) return;

    setTxnHistory((prev) => prev.map((m, idx) => (idx === msgIndex ? { ...m, saving: true } : m)));
    try {
      const payload = {
        transactions: targetMsg.items.map((it) => ({
          date: it.date,
          description: it.description,
          amount: Number(it.amount),
          category: it.category,
          confidence:
            it.needs_direction || it.category !== it.original_category
              ? 'high'
              : it.confidence || 'high',
          engine:
            it.category !== it.original_category || it.needs_direction
              ? 'user_confirmed'
              : it.engine || 'nlp_ml',
          original_category: it.original_category || it.category,
          original_confidence: it.original_confidence || it.confidence || 'high',
        })),
      };
      const res = await api.post('/transactions/batch', payload);
      const savedList = res.data.transactions || payload.transactions;
      setTxnHistory((prev) =>
        prev.map((m, idx) =>
          idx === msgIndex
            ? { sender: 'bot', status: 'batch_saved', transactions: savedList, text: '' }
            : m
        )
      );
    } catch (err) {
      setTxnHistory((prev) => prev.map((m, idx) => (idx === msgIndex ? { ...m, saving: false } : m)));
      const detail = err.response?.data?.detail || err.message;
      setTxnHistory((prev) => [
        ...prev,
        {
          sender: 'bot',
          text: detail ? `${t('chat.error_connect')} (${detail})` : t('chat.error_connect'),
          status: 'error',
        },
      ]);
    }
  };

  const clearHistory = () => {
    const isChat = activeTab === 'chat';
    Alert.alert(
      'Xác nhận',
      isChat ? t('chat.confirm_clear_chat') : t('chat.confirm_clear_txn'),
      [
        { text: t('txn.cancel'), style: 'cancel' },
        {
          text: 'Xóa',
          style: 'destructive',
          onPress: async () => {
            if (isChat) {
              setChatHistory([{ sender: 'bot', text: t('chat.welcome_chat') }]);
              if (user?.user_id) {
                await AsyncStorage.removeItem(`chat_history_${user.user_id}`);
              }
            } else {
              setTxnHistory([{ sender: 'bot', text: t('chat.welcome_txn') }]);
              if (user?.user_id) {
                await AsyncStorage.removeItem(`chat_txn_history_${user.user_id}`);
              }
            }
          },
        },
      ]
    );
  };

  // Handle incoming "Ask AI Deeper" prompt routed from CoachScreen
  useEffect(() => {
    const incomingPrompt = route?.params?.initialPrompt;
    const reqKey = route?.params?.requestId || incomingPrompt;
    if (!incomingPrompt || !user?.user_id) return;
    if (handledRequestIdRef.current === reqKey) return;
    handledRequestIdRef.current = reqKey;

    setActiveTab('chat');
    if (navigation?.setParams) {
      navigation.setParams({ initialPrompt: undefined, autoSend: undefined, requestId: undefined });
    }
    if (route?.params?.autoSend !== false) {
      setTimeout(() => {
        sendMessage(incomingPrompt, 'chat');
      }, 100);
    } else {
      setChatInput(incomingPrompt);
    }
  }, [route?.params?.initialPrompt, route?.params?.requestId, user]);

  const currentHistory = activeTab === 'chat' ? chatHistory : txnHistory;
  const currentLoading = activeTab === 'chat' ? chatLoading : txnLoading;
  const currentInputValue = activeTab === 'chat' ? chatInput : txnInput;
  const setCurrentInput = activeTab === 'chat' ? setChatInput : setTxnInput;

  const bottomPadding = Math.max(insets.bottom, 12) + 74;

  return (
    <LinearGradient colors={COLORS.bgGradient} style={styles.container}>
      <SafeAreaView style={styles.safe} edges={['top']}>
        <KeyboardAvoidingView
          style={{ flex: 1 }}
          behavior={Platform.OS === 'ios' ? 'padding' : undefined}
        >
          <View style={[styles.inner, { paddingBottom: bottomPadding }]}>
            {/* Header */}
            <View style={styles.header}>
              <View style={styles.headerLeft}>
                <Ionicons name="hardware-chip-outline" size={22} color={COLORS.primary} />
                <Text style={styles.title}>{t('chat.title')}</Text>
              </View>
              <View style={styles.headerActions}>
                <TouchableOpacity style={styles.iconBtn} onPress={toggleLanguage}>
                  <Text style={styles.langText}>{language.toUpperCase()}</Text>
                </TouchableOpacity>
                <TouchableOpacity style={styles.iconBtn} onPress={clearHistory}>
                  <Ionicons name="trash-outline" size={18} color={COLORS.error} />
                </TouchableOpacity>
              </View>
            </View>

            {/* Tab Switcher */}
            <View style={styles.tabGroup}>
              <TouchableOpacity
                style={[styles.tabBtn, activeTab === 'transaction' && styles.tabBtnActive]}
                onPress={() => setActiveTab('transaction')}
              >
                <Ionicons
                  name="receipt-outline"
                  size={15}
                  color={activeTab === 'transaction' ? '#fff' : COLORS.textMuted}
                />
                <Text
                  style={[
                    styles.tabBtnText,
                    activeTab === 'transaction' && styles.tabBtnTextActive,
                  ]}
                >
                  {t('chat.tab_transaction')}
                </Text>
              </TouchableOpacity>

              <TouchableOpacity
                style={[styles.tabBtn, activeTab === 'chat' && styles.tabBtnActive]}
                onPress={() => setActiveTab('chat')}
              >
                <Ionicons
                  name="chatbubbles-outline"
                  size={15}
                  color={activeTab === 'chat' ? '#fff' : COLORS.textMuted}
                />
                <Text
                  style={[
                    styles.tabBtnText,
                    activeTab === 'chat' && styles.tabBtnTextActive,
                  ]}
                >
                  {t('chat.tab_chat')}
                </Text>
              </TouchableOpacity>
            </View>

            <Text style={styles.descText}>
              {activeTab === 'chat' ? t('chat.chat_desc') : t('chat.txn_desc')}
            </Text>

            {/* Chat Messages */}
            <View style={styles.chatBox}>
              <ScrollView
                ref={scrollRef}
                contentContainerStyle={styles.chatScroll}
                showsVerticalScrollIndicator={false}
              >
                {currentHistory.map((msg, idx) => {
                  const isUser = msg.sender === 'user';
                  const isBatchOrWide = ['batch_preview', 'batch_saved'].includes(msg.status);

                  return (
                    <View
                      key={idx}
                      style={[
                        styles.bubble,
                        isUser ? styles.userBubble : styles.botBubble,
                        isBatchOrWide && { maxWidth: '98%', width: '98%' },
                      ]}
                    >
                      {!isUser && (
                        <View style={styles.botHeader}>
                          <View style={styles.botAvatar}>
                            <Ionicons name="sparkles" size={12} color={COLORS.primary} />
                          </View>
                          <Text style={styles.botName}>BudgetBot AI</Text>
                        </View>
                      )}

                      {isUser ? (
                        <Text style={styles.userText}>{msg.text}</Text>
                      ) : msg.status === 'error' ? (
                        <View style={styles.errorRow}>
                          <Ionicons name="alert-circle" size={16} color={COLORS.error} />
                          <Text style={styles.errorText}>{msg.text}</Text>
                        </View>
                      ) : ['saved', 'updated', 'deleted'].includes(msg.status) && msg.transaction ? (
                        (() => {
                          const isDeleted = msg.status === 'deleted';
                          const isUpdated = msg.status === 'updated';
                          const accentColor = isDeleted
                            ? COLORS.error
                            : isUpdated
                            ? COLORS.primary
                            : COLORS.success;
                          const headerTitle = isDeleted
                            ? t('chat.card_deleted')
                            : isUpdated
                            ? t('chat.card_updated')
                            : t('chat.card_saved');
                          const conf = (msg.transaction.confidence || 'high').toLowerCase();
                          const confStyle =
                            conf === 'high'
                              ? { bg: 'rgba(16, 185, 129, 0.12)', color: COLORS.success, label: t('chat.high_conf') }
                              : conf === 'medium'
                              ? { bg: 'rgba(245, 158, 11, 0.14)', color: COLORS.warn, label: t('chat.med_conf') }
                              : { bg: 'rgba(239, 68, 68, 0.12)', color: COLORS.error, label: t('chat.low_conf') };

                          return (
                            <View style={styles.txnCard}>
                              <View style={[styles.txnAccentBar, { backgroundColor: accentColor }]} />
                              <View style={styles.txnCardHeader}>
                                <Text style={[styles.txnCardTitle, { color: accentColor }]}>
                                  {headerTitle}
                                </Text>
                                {!isDeleted && (
                                  <View style={[styles.confPill, { backgroundColor: confStyle.bg }]}>
                                    <Text style={[styles.confPillText, { color: confStyle.color }]}>
                                      {confStyle.label}
                                    </Text>
                                  </View>
                                )}
                              </View>

                              <View style={styles.txnCardRow}>
                                <Text style={styles.txnCardLabel}>{t('chat.card_desc')}</Text>
                                <Text
                                  style={[
                                    styles.txnCardVal,
                                    isDeleted && { textDecorationLine: 'line-through' },
                                  ]}
                                >
                                  {msg.transaction.description}
                                </Text>
                              </View>

                              <View style={styles.txnCardRow}>
                                <Text style={styles.txnCardLabel}>{t('chat.card_date')}</Text>
                                <Text style={styles.txnCardVal}>{msg.transaction.date}</Text>
                              </View>

                              <View style={styles.txnCardRow}>
                                <Text style={styles.txnCardLabel}>{t('chat.card_cat')}</Text>
                                <View style={styles.catPill}>
                                  <Ionicons
                                    name={getCategoryIcon(msg.transaction.category)}
                                    size={12}
                                    color={COLORS.primaryDark}
                                  />
                                  <Text style={styles.catPillText}>
                                    {getCategoryName(msg.transaction.category)}
                                  </Text>
                                </View>
                              </View>

                              <View style={[styles.txnCardRow, styles.txnAmtRow]}>
                                <Text style={styles.txnCardLabel}>{t('chat.card_amt')}</Text>
                                <Text
                                  style={[
                                    styles.txnAmtVal,
                                    {
                                      color: isDeleted
                                        ? '#94a3b8'
                                        : msg.transaction.amount >= 0
                                        ? COLORS.success
                                        : COLORS.error,
                                      textDecorationLine: isDeleted ? 'line-through' : 'none',
                                    },
                                  ]}
                                >
                                  {msg.transaction.amount >= 0 ? '+' : '-'}
                                  {formatCurrency(Math.abs(msg.transaction.amount))}
                                </Text>
                              </View>
                            </View>
                          );
                        })()
                      ) : msg.status === 'clarify_direction' && msg.draft ? (
                        <View style={styles.clarifyCard}>
                          <View style={styles.clarifyHeader}>
                            <Ionicons name="help-circle" size={16} color="#b45309" />
                            <Text style={styles.clarifyTitle}>{msg.text}</Text>
                          </View>
                          <View style={styles.clarifyPreview}>
                            <Text style={styles.clarifyDesc}>
                              {msg.draft.description} ({msg.draft.date})
                            </Text>
                            <Text style={styles.clarifyAmt}>
                              {formatCurrency(Math.abs(Number(msg.draft.amount) || 0))}
                            </Text>
                          </View>
                          <View style={styles.clarifyActions}>
                            <TouchableOpacity
                              style={[styles.clarifyBtn, styles.clarifyInBtn]}
                              onPress={() => handleResolveDirection(idx, msg.draft, 'in')}
                            >
                              <Text style={[styles.clarifyBtnText, { color: '#047857' }]}>
                                {t('chat.clarify_inflow')}
                              </Text>
                            </TouchableOpacity>
                            <TouchableOpacity
                              style={[styles.clarifyBtn, styles.clarifyOutBtn]}
                              onPress={() => handleResolveDirection(idx, msg.draft, 'out')}
                            >
                              <Text style={[styles.clarifyBtnText, { color: COLORS.error }]}>
                                {t('chat.clarify_outflow')}
                              </Text>
                            </TouchableOpacity>
                            <TouchableOpacity
                              style={[styles.clarifyBtn, styles.clarifyCancelBtn]}
                              onPress={() => handleResolveDirection(idx, msg.draft, 'cancel')}
                            >
                              <Text style={[styles.clarifyBtnText, { color: COLORS.textMuted }]}>
                                {t('chat.clarify_cancel')}
                              </Text>
                            </TouchableOpacity>
                          </View>
                        </View>
                      ) : msg.status === 'batch_preview' && Array.isArray(msg.items) ? (
                        (() => {
                          const totalIn = msg.items.reduce(
                            (acc, it) =>
                              Number(it.amount) >= 0 ? acc + Math.abs(Number(it.amount) || 0) : acc,
                            0
                          );
                          const totalOut = msg.items.reduce(
                            (acc, it) =>
                              Number(it.amount) < 0 ? acc + Math.abs(Number(it.amount) || 0) : acc,
                            0
                          );

                          return (
                            <View style={styles.batchCard}>
                              <View style={styles.batchHeader}>
                                <View style={styles.batchTitleRow}>
                                  <Ionicons name="layers" size={15} color={COLORS.primaryDark} />
                                  <Text style={styles.batchTitle}>
                                    {t('chat.batch_title').replace('{count}', String(msg.items.length))}
                                  </Text>
                                </View>
                                <View style={styles.batchTotals}>
                                  {totalIn > 0 && (
                                    <Text style={[styles.batchTotalText, { color: COLORS.success }]}>
                                      +{formatCurrency(totalIn)}
                                    </Text>
                                  )}
                                  {totalOut > 0 && (
                                    <Text style={[styles.batchTotalText, { color: COLORS.error }]}>
                                      -{formatCurrency(totalOut)}
                                    </Text>
                                  )}
                                </View>
                              </View>

                              <View style={styles.batchList}>
                                {msg.items.map((item, itemIdx) => {
                                  const isIn = Number(item.amount) >= 0;
                                  return (
                                    <View
                                      key={itemIdx}
                                      style={[
                                        styles.batchItem,
                                        item.needs_direction && styles.batchItemWarn,
                                      ]}
                                    >
                                      <View style={styles.batchItemTop}>
                                        <View style={{ flex: 1 }}>
                                          <Text style={styles.batchItemDesc}>{item.description}</Text>
                                          <Text style={styles.batchItemDate}>
                                            {item.date}
                                            {item.needs_direction ? ` • ${t('chat.batch_needs_dir')}` : ''}
                                          </Text>
                                        </View>
                                        <Text
                                          style={[
                                            styles.batchItemAmt,
                                            { color: isIn ? COLORS.success : COLORS.error },
                                          ]}
                                        >
                                          {isIn ? '+' : '-'}
                                          {formatCurrency(Math.abs(Number(item.amount) || 0))}
                                        </Text>
                                      </View>

                                      <View style={styles.batchItemControls}>
                                        <TouchableOpacity
                                          style={styles.batchCatBtn}
                                          disabled={msg.saving}
                                          onPress={() =>
                                            setCatPickerTarget({
                                              msgIndex: idx,
                                              itemIdx,
                                              currentCat: item.category,
                                            })
                                          }
                                        >
                                          <Text style={styles.batchCatText}>
                                            {getCategoryName(item.category)}
                                          </Text>
                                          <Ionicons name="chevron-down" size={12} color={COLORS.textMuted} />
                                        </TouchableOpacity>

                                        <TouchableOpacity
                                          style={[
                                            styles.batchDirBtn,
                                            isIn ? styles.batchDirIn : styles.batchDirOut,
                                          ]}
                                          disabled={msg.saving}
                                          onPress={() => handleBatchItemDirectionToggle(idx, itemIdx)}
                                        >
                                          <Text
                                            style={[
                                              styles.batchDirText,
                                              { color: isIn ? '#047857' : COLORS.error },
                                            ]}
                                          >
                                            {isIn ? t('chat.batch_inflow_short') : t('chat.batch_outflow_short')}
                                          </Text>
                                        </TouchableOpacity>

                                        <TouchableOpacity
                                          style={styles.batchRemoveBtn}
                                          disabled={msg.saving}
                                          onPress={() => handleBatchRemoveItem(idx, itemIdx)}
                                        >
                                          <Ionicons name="close" size={15} color={COLORS.textMuted} />
                                        </TouchableOpacity>
                                      </View>
                                    </View>
                                  );
                                })}
                              </View>

                              <View style={styles.batchFooter}>
                                <TouchableOpacity
                                  style={styles.batchCancelBtn}
                                  disabled={msg.saving}
                                  onPress={() => handleBatchCancel(idx)}
                                >
                                  <Text style={styles.batchCancelText}>{t('chat.clarify_cancel')}</Text>
                                </TouchableOpacity>
                                <TouchableOpacity
                                  style={[styles.batchSaveBtn, msg.saving && { opacity: 0.7 }]}
                                  disabled={msg.saving}
                                  onPress={() => handleBatchSaveAll(idx)}
                                >
                                  <Text style={styles.batchSaveText}>
                                    {msg.saving
                                      ? '...'
                                      : t('chat.batch_save_all').replace('{count}', String(msg.items.length))}
                                  </Text>
                                </TouchableOpacity>
                              </View>
                            </View>
                          );
                        })()
                      ) : msg.status === 'batch_saved' && Array.isArray(msg.transactions) ? (
                        <View style={[styles.batchCard, { borderColor: 'rgba(16, 185, 129, 0.3)' }]}>
                          <View style={styles.batchTitleRow}>
                            <Ionicons name="checkmark-circle" size={16} color={COLORS.success} />
                            <Text style={[styles.batchTitle, { color: COLORS.success }]}>
                              {t('chat.batch_saved_title').replace(
                                '{count}',
                                String(msg.transactions.length)
                              )}
                            </Text>
                          </View>
                          {msg.transactions.map((it, tIdx) => {
                            const isIn = Number(it.amount) >= 0;
                            return (
                              <View key={it.id || tIdx} style={styles.batchSavedRow}>
                                <View style={{ flex: 1 }}>
                                  <Text style={styles.batchSavedDesc}>{it.description}</Text>
                                  <Text style={styles.batchItemDate}>
                                    {it.date} • {getCategoryName(it.category)}
                                  </Text>
                                </View>
                                <Text
                                  style={[
                                    styles.batchItemAmt,
                                    { color: isIn ? COLORS.success : COLORS.error },
                                  ]}
                                >
                                  {isIn ? '+' : '-'}
                                  {formatCurrency(Math.abs(Number(it.amount) || 0))}
                                </Text>
                              </View>
                            );
                          })}
                        </View>
                      ) : msg.status === 'ambiguous' && msg.candidates ? (
                        <View style={{ gap: 8 }}>
                          <Text style={{ fontWeight: '700', color: COLORS.warn, fontSize: 13 }}>
                            {msg.text}
                          </Text>
                          {msg.candidates.map((cand) => (
                            <View key={String(cand.id)} style={styles.candRow}>
                              <View style={{ flex: 1 }}>
                                <Text style={styles.candDesc}>{cand.description}</Text>
                                <Text style={styles.candSub}>
                                  {cand.date} • {getCategoryName(cand.category)} •{' '}
                                  {cand.amount >= 0 ? '+' : '-'}
                                  {formatCurrency(Math.abs(cand.amount))}
                                </Text>
                              </View>
                              <TouchableOpacity
                                style={[
                                  styles.candBtn,
                                  {
                                    backgroundColor:
                                      msg.action === 'delete'
                                        ? '#fee2e2'
                                        : 'rgba(77, 124, 15, 0.12)',
                                  },
                                ]}
                                onPress={() =>
                                  handleResolveAmbiguous(idx, cand, msg.action, msg.updates)
                                }
                              >
                                <Text
                                  style={[
                                    styles.candBtnText,
                                    {
                                      color:
                                        msg.action === 'delete' ? COLORS.error : COLORS.primary,
                                    },
                                  ]}
                                >
                                  {msg.action === 'delete'
                                    ? language === 'vi'
                                      ? 'Xóa'
                                      : 'Delete'
                                    : language === 'vi'
                                    ? 'Cập nhật'
                                    : 'Update'}
                                </Text>
                              </TouchableOpacity>
                            </View>
                          ))}
                        </View>
                      ) : (
                        <View style={{ gap: 8 }}>
                          <Markdown style={markdownStyles}>{msg.text || ''}</Markdown>

                          {/* Structured Summary KPI Cards (synced with Web Chat.jsx) */}
                          {Array.isArray(msg.summaryCards) && msg.summaryCards.length > 0 && (
                            <View style={styles.summaryCardsGrid}>
                              {msg.summaryCards.map((card, cIdx) => {
                                const toneStyle =
                                  card.tone === 'positive'
                                    ? {
                                        borderColor: 'rgba(16, 185, 129, 0.35)',
                                        backgroundColor: 'rgba(16, 185, 129, 0.07)',
                                        valColor: '#047857',
                                      }
                                    : card.tone === 'danger'
                                    ? {
                                        borderColor: 'rgba(239, 68, 68, 0.35)',
                                        backgroundColor: 'rgba(239, 68, 68, 0.07)',
                                        valColor: '#dc2626',
                                      }
                                    : card.tone === 'warning'
                                    ? {
                                        borderColor: 'rgba(245, 158, 11, 0.38)',
                                        backgroundColor: 'rgba(245, 158, 11, 0.08)',
                                        valColor: '#b45309',
                                      }
                                    : {
                                        borderColor: '#e2e2dd',
                                        backgroundColor: '#fafaf8',
                                        valColor: COLORS.textMain,
                                      };
                                return (
                                  <View
                                    key={cIdx}
                                    style={[
                                      styles.summaryCardItem,
                                      {
                                        borderColor: toneStyle.borderColor,
                                        backgroundColor: toneStyle.backgroundColor,
                                      },
                                    ]}
                                  >
                                    <Text style={styles.summaryCardLabel} numberOfLines={1}>
                                      {card.label}
                                    </Text>
                                    <Text
                                      style={[styles.summaryCardVal, { color: toneStyle.valColor }]}
                                      numberOfLines={1}
                                    >
                                      {card.value}
                                    </Text>
                                    {card.subtext ? (
                                      <Text style={styles.summaryCardSub} numberOfLines={2}>
                                        {card.subtext}
                                      </Text>
                                    ) : null}
                                  </View>
                                );
                              })}
                            </View>
                          )}

                          {/* Verification Badge + RAG Evidence Sources */}
                          {(msg.verificationStatus ||
                            (Array.isArray(msg.evidence) && msg.evidence.length > 0)) &&
                            (() => {
                              const vStatus = msg.verificationStatus || 'passed';
                              const vStyle =
                                vStatus === 'failed'
                                  ? {
                                      bg: 'rgba(245, 158, 11, 0.14)',
                                      color: '#b45309',
                                      label: t('chat.fallback_badge'),
                                      icon: 'server-outline',
                                    }
                                  : vStatus === 'corrected'
                                  ? {
                                      bg: 'rgba(77, 124, 15, 0.12)',
                                      color: COLORS.primaryDark,
                                      label: t('chat.corrected_badge'),
                                      icon: 'shield-checkmark',
                                    }
                                  : {
                                      bg: 'rgba(16, 185, 129, 0.12)',
                                      color: '#047857',
                                      label: t('chat.verified_badge'),
                                      icon: 'checkmark-circle',
                                    };
                              const scorePct =
                                msg.faithfulnessScore !== null &&
                                msg.faithfulnessScore !== undefined
                                  ? Math.round(msg.faithfulnessScore * 100)
                                  : null;

                              return (
                                <View style={styles.ragMetaWrap}>
                                  {msg.verificationStatus && (
                                    <View style={[styles.verifiedBadge, { backgroundColor: vStyle.bg }]}>
                                      <Ionicons name={vStyle.icon} size={13} color={vStyle.color} />
                                      <Text style={[styles.verifiedText, { color: vStyle.color }]}>
                                        {vStyle.label}
                                        {scorePct !== null
                                          ? ` • ${t('chat.faithfulness')}: ${scorePct}%`
                                          : ''}
                                      </Text>
                                    </View>
                                  )}

                                  {Array.isArray(msg.evidence) && msg.evidence.length > 0 && (
                                    <View style={styles.evidenceBox}>
                                      <TouchableOpacity
                                        style={styles.evidenceToggle}
                                        onPress={() =>
                                          setExpandedEvidence((prev) => ({
                                            ...prev,
                                            [idx]: !prev[idx],
                                          }))
                                        }
                                      >
                                        <Ionicons
                                          name={
                                            expandedEvidence[idx]
                                              ? 'caret-down'
                                              : 'caret-forward'
                                          }
                                          size={13}
                                          color={COLORS.primaryDark}
                                        />
                                        <Ionicons
                                          name="list-outline"
                                          size={14}
                                          color={COLORS.primaryDark}
                                        />
                                        <Text style={styles.evidenceTitle}>
                                          {t('chat.sources_title').replace(
                                            '{count}',
                                            String(msg.evidence.length)
                                          )}
                                        </Text>
                                      </TouchableOpacity>

                                      {expandedEvidence[idx] && (
                                        <View style={styles.evidenceList}>
                                          {msg.evidence.map((ev, evIdx) => {
                                            const isIn = Number(ev.amount) >= 0;
                                            return (
                                              <View key={ev.id || evIdx} style={styles.evidenceRow}>
                                                <View style={{ flex: 1 }}>
                                                  <Text style={styles.evidenceDesc}>
                                                    {ev.description}
                                                  </Text>
                                                  <Text style={styles.evidenceMeta}>
                                                    {ev.date} • {getCategoryName(ev.category)}
                                                  </Text>
                                                </View>
                                                <Text
                                                  style={[
                                                    styles.evidenceAmt,
                                                    { color: isIn ? COLORS.success : COLORS.error },
                                                  ]}
                                                >
                                                  {isIn ? '+' : '-'}
                                                  {formatCurrency(Math.abs(Number(ev.amount) || 0))}
                                                </Text>
                                              </View>
                                            );
                                          })}
                                        </View>
                                      )}
                                    </View>
                                  )}
                                </View>
                              );
                            })()}
                        </View>
                      )}
                    </View>
                  );
                })}

                {currentLoading && (
                  <View style={[styles.bubble, styles.botBubble, styles.loadingBubble]}>
                    <ActivityIndicator size="small" color={COLORS.primary} />
                    <Text style={styles.loadingText}>{t('chat.analyzing')}</Text>
                  </View>
                )}
              </ScrollView>
            </View>

            {/* Quick suggestion chips on Ask AI tab (dynamic from /chat/suggestions with fallback) */}
            {activeTab === 'chat' && (
              <ScrollView
                horizontal
                showsHorizontalScrollIndicator={false}
                style={styles.quickScroll}
                contentContainerStyle={styles.quickWrap}
              >
                {(dynamicSuggestions.length > 0
                  ? dynamicSuggestions.map((s) => s.text)
                  : [
                      t('chat.quick_q1'),
                      t('chat.quick_q2'),
                      t('chat.quick_q3'),
                      t('chat.quick_q4'),
                    ]
                ).map((q) => (
                  <TouchableOpacity
                    key={q}
                    style={styles.quickChip}
                    disabled={currentLoading}
                    onPress={() => sendMessage(q, 'chat')}
                  >
                    <Ionicons name="sparkles-outline" size={12} color={COLORS.primary} />
                    <Text style={styles.quickText}>{q}</Text>
                  </TouchableOpacity>
                ))}
              </ScrollView>
            )}

            {/* Input Bar */}
            <View style={styles.inputRow}>
              <TextInput
                style={[styles.input, activeTab === 'transaction' && styles.inputMultiline]}
                value={currentInputValue}
                onChangeText={setCurrentInput}
                placeholder={
                  activeTab === 'chat' ? t('chat.chat_placeholder') : t('chat.txn_placeholder')
                }
                placeholderTextColor={COLORS.textMuted}
                editable={!currentLoading}
                multiline={activeTab === 'transaction'}
                onSubmitEditing={() => activeTab === 'chat' && sendMessage()}
                returnKeyType={activeTab === 'chat' ? 'send' : 'default'}
              />
              <TouchableOpacity
                style={[styles.sendBtn, currentLoading && { opacity: 0.6 }]}
                onPress={() => sendMessage()}
                disabled={currentLoading}
              >
                <Ionicons name="send" size={18} color="#fff" />
              </TouchableOpacity>
            </View>
          </View>
        </KeyboardAvoidingView>

        {/* Modal chọn danh mục cho Batch Preview */}
        <Modal
          visible={!!catPickerTarget}
          transparent
          animationType="fade"
          onRequestClose={() => setCatPickerTarget(null)}
        >
          <Pressable style={styles.modalBackdrop} onPress={() => setCatPickerTarget(null)}>
            <Pressable style={styles.pickerModal} onPress={() => {}}>
              <Text style={styles.modalTitle}>{t('txn.field_category')}</Text>
              <ScrollView style={{ maxHeight: 340 }}>
                {STANDARD_CATEGORIES.map((cat) => (
                  <TouchableOpacity
                    key={cat}
                    style={[
                      styles.pickerOption,
                      catPickerTarget?.currentCat === cat && styles.pickerOptionActive,
                    ]}
                    onPress={() => {
                      handleBatchItemCategoryChange(
                        catPickerTarget.msgIndex,
                        catPickerTarget.itemIdx,
                        cat
                      );
                      setCatPickerTarget(null);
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

const markdownStyles = {
  body: { color: COLORS.textMain, fontSize: 14, lineHeight: 20 },
  heading3: { color: COLORS.primaryDark, fontSize: 15, fontWeight: '700', marginVertical: 4 },
  strong: { fontWeight: '700' },
  code_inline: {
    backgroundColor: 'rgba(77, 124, 15, 0.08)',
    color: COLORS.primaryDark,
    paddingHorizontal: 5,
    borderRadius: 4,
  },
  table: {
    borderWidth: 1,
    borderColor: '#e2e8f0',
    borderRadius: 8,
    marginTop: 6,
    marginBottom: 18,
    backgroundColor: '#ffffff',
    overflow: 'hidden',
    flex: 0,
    width: '100%',
  },
  thead: { backgroundColor: 'rgba(77, 124, 15, 0.08)' },
  tr: {
    flexDirection: 'row',
    borderBottomWidth: 1,
    borderColor: '#f1f5f9',
    flex: 0,
  },
  th: {
    flex: 1,
    paddingHorizontal: 6,
    paddingVertical: 5,
    fontSize: 11,
    fontWeight: '700',
    color: COLORS.textMuted,
  },
  td: {
    flex: 1,
    paddingHorizontal: 6,
    paddingVertical: 5,
    fontSize: 11,
    color: COLORS.textMain,
  },
};

const styles = StyleSheet.create({
  container: { flex: 1 },
  safe: { flex: 1 },
  inner: { flex: 1, paddingHorizontal: 16, paddingTop: 8 },
  header: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 10,
  },
  headerLeft: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  title: { fontSize: 20, fontWeight: '800', color: COLORS.textMain },
  headerActions: { flexDirection: 'row', gap: 8 },
  iconBtn: {
    backgroundColor: COLORS.glassCard,
    paddingHorizontal: 10,
    paddingVertical: 7,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: COLORS.glassBorder,
  },
  langText: { fontWeight: '700', fontSize: 12, color: COLORS.primaryDark },

  tabGroup: {
    flexDirection: 'row',
    backgroundColor: 'rgba(255,255,255,0.55)',
    borderRadius: 14,
    padding: 4,
    marginBottom: 8,
    borderWidth: 1,
    borderColor: COLORS.glassBorder,
  },
  tabBtn: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
    paddingVertical: 9,
    borderRadius: 10,
  },
  tabBtnActive: { backgroundColor: COLORS.primary },
  tabBtnText: { fontSize: 13, fontWeight: '600', color: COLORS.textMuted },
  tabBtnTextActive: { color: '#fff', fontWeight: '700' },
  descText: { fontSize: 12, color: COLORS.textMuted, marginBottom: 10 },

  chatBox: {
    flex: 1,
    backgroundColor: 'rgba(255,255,255,0.45)',
    borderRadius: 18,
    borderWidth: 1,
    borderColor: COLORS.glassBorder,
    padding: 10,
    marginBottom: 8,
  },
  chatScroll: { gap: 12, paddingBottom: 24 },
  bubble: {
    maxWidth: '90%',
    borderRadius: 16,
    padding: 12,
    flexShrink: 0,
  },
  userBubble: {
    alignSelf: 'flex-end',
    backgroundColor: COLORS.primary,
    borderBottomRightRadius: 4,
  },
  botBubble: {
    alignSelf: 'flex-start',
    backgroundColor: 'rgba(255,255,255,0.92)',
    borderBottomLeftRadius: 4,
    borderWidth: 1,
    borderColor: '#fff',
    paddingBottom: 18,
  },
  botHeader: { flexDirection: 'row', alignItems: 'center', gap: 6, marginBottom: 4 },
  botAvatar: {
    width: 20,
    height: 20,
    borderRadius: 6,
    backgroundColor: 'rgba(77, 124, 15, 0.1)',
    alignItems: 'center',
    justifyContent: 'center',
  },
  botName: { fontSize: 12, fontWeight: '700', color: COLORS.primaryDark },
  userText: { color: '#fff', fontSize: 14, lineHeight: 20 },
  errorRow: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  errorText: { color: COLORS.error, fontSize: 13, fontWeight: '500', flexShrink: 1 },
  loadingBubble: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  loadingText: { fontSize: 13, color: COLORS.textMuted },

  txnCard: {
    backgroundColor: '#fff',
    borderRadius: 12,
    padding: 10,
    borderWidth: 1,
    borderColor: 'rgba(226, 232, 240, 0.9)',
    overflow: 'hidden',
    gap: 6,
    minWidth: 230,
  },
  txnAccentBar: { position: 'absolute', top: 0, left: 0, right: 0, height: 3 },
  txnCardHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginTop: 2,
    gap: 6,
  },
  txnCardTitle: { fontSize: 13, fontWeight: '800' },
  confPill: { paddingHorizontal: 8, paddingVertical: 2, borderRadius: 999 },
  confPillText: { fontSize: 10, fontWeight: '700' },
  txnCardRow: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', gap: 8 },
  txnCardLabel: { fontSize: 12, color: COLORS.textMuted },
  txnCardVal: { fontSize: 13, fontWeight: '700', color: COLORS.textMain, flexShrink: 1, textAlign: 'right' },
  catPill: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 4,
    backgroundColor: COLORS.primaryLight,
    paddingHorizontal: 8,
    paddingVertical: 2,
    borderRadius: 10,
  },
  catPillText: { fontSize: 11, fontWeight: '700', color: COLORS.primaryDark },
  txnAmtRow: {
    marginTop: 2,
    paddingTop: 6,
    borderTopWidth: 1,
    borderTopColor: 'rgba(0,0,0,0.06)',
  },
  txnAmtVal: { fontSize: 15, fontWeight: '800' },

  clarifyCard: {
    backgroundColor: '#fff',
    borderRadius: 12,
    padding: 10,
    borderWidth: 1,
    borderColor: 'rgba(245, 158, 11, 0.35)',
    gap: 8,
    minWidth: 240,
  },
  clarifyHeader: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  clarifyTitle: { flex: 1, fontSize: 13, fontWeight: '700', color: '#b45309' },
  clarifyPreview: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    backgroundColor: '#f8fafc',
    padding: 8,
    borderRadius: 8,
    gap: 8,
  },
  clarifyDesc: { flex: 1, fontSize: 12, fontWeight: '700', color: COLORS.textMain },
  clarifyAmt: { fontSize: 12, fontWeight: '800', color: COLORS.textMain },
  clarifyActions: { flexDirection: 'row', gap: 6, flexWrap: 'wrap' },
  clarifyBtn: { paddingHorizontal: 10, paddingVertical: 7, borderRadius: 8, borderWidth: 1 },
  clarifyInBtn: { backgroundColor: 'rgba(16, 185, 129, 0.12)', borderColor: 'rgba(5, 150, 105, 0.25)' },
  clarifyOutBtn: { backgroundColor: 'rgba(239, 68, 68, 0.1)', borderColor: 'rgba(220, 38, 38, 0.22)' },
  clarifyCancelBtn: { backgroundColor: '#fff', borderColor: 'rgba(15, 23, 42, 0.12)' },
  clarifyBtnText: { fontSize: 12, fontWeight: '700' },

  batchCard: {
    backgroundColor: '#fff',
    borderRadius: 12,
    padding: 10,
    borderWidth: 1,
    borderColor: 'rgba(77, 124, 15, 0.22)',
    gap: 8,
  },
  batchHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    flexWrap: 'wrap',
    gap: 6,
  },
  batchTitleRow: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  batchTitle: { fontSize: 13, fontWeight: '800', color: COLORS.primaryDark },
  batchTotals: { flexDirection: 'row', gap: 8 },
  batchTotalText: { fontSize: 12, fontWeight: '800' },
  batchList: { gap: 6 },
  batchItem: {
    backgroundColor: '#f8fafc',
    borderRadius: 10,
    padding: 8,
    borderWidth: 1,
    borderColor: 'rgba(15, 23, 42, 0.08)',
    gap: 6,
  },
  batchItemWarn: {
    backgroundColor: 'rgba(245, 158, 11, 0.08)',
    borderColor: 'rgba(245, 158, 11, 0.35)',
  },
  batchItemTop: { flexDirection: 'row', justifyContent: 'space-between', gap: 8 },
  batchItemDesc: { fontSize: 13, fontWeight: '700', color: COLORS.textMain },
  batchItemDate: { fontSize: 11, color: COLORS.textMuted },
  batchItemAmt: { fontSize: 13, fontWeight: '800' },
  batchItemControls: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  batchCatBtn: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    backgroundColor: '#fff',
    borderWidth: 1,
    borderColor: 'rgba(15, 23, 42, 0.14)',
    borderRadius: 8,
    paddingHorizontal: 8,
    paddingVertical: 5,
  },
  batchCatText: { fontSize: 12, fontWeight: '600', color: COLORS.textMain },
  batchDirBtn: { paddingHorizontal: 8, paddingVertical: 5, borderRadius: 8, borderWidth: 1 },
  batchDirIn: { backgroundColor: 'rgba(16, 185, 129, 0.12)', borderColor: 'rgba(5, 150, 105, 0.3)' },
  batchDirOut: { backgroundColor: 'rgba(239, 68, 68, 0.1)', borderColor: 'rgba(220, 38, 38, 0.25)' },
  batchDirText: { fontSize: 11, fontWeight: '700' },
  batchRemoveBtn: { padding: 4 },
  batchFooter: { flexDirection: 'row', gap: 8, marginTop: 2 },
  batchCancelBtn: {
    flex: 1,
    paddingVertical: 8,
    borderRadius: 8,
    backgroundColor: 'rgba(0,0,0,0.06)',
    alignItems: 'center',
  },
  batchCancelText: { fontSize: 12, fontWeight: '700', color: COLORS.textMuted },
  batchSaveBtn: {
    flex: 2,
    paddingVertical: 8,
    borderRadius: 8,
    backgroundColor: COLORS.primary,
    alignItems: 'center',
  },
  batchSaveText: { fontSize: 12, fontWeight: '700', color: '#fff' },
  batchSavedRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    paddingVertical: 4,
    borderTopWidth: 1,
    borderTopColor: 'rgba(0,0,0,0.05)',
    gap: 8,
  },
  batchSavedDesc: { fontSize: 13, fontWeight: '700', color: COLORS.textMain },

  candRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    backgroundColor: '#fff',
    padding: 8,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: 'rgba(0,0,0,0.06)',
  },
  candDesc: { fontSize: 13, fontWeight: '700', color: COLORS.textMain },
  candSub: { fontSize: 11, color: COLORS.textMuted },
  candBtn: { paddingHorizontal: 10, paddingVertical: 6, borderRadius: 8 },
  candBtnText: { fontSize: 12, fontWeight: '700' },

  ragMetaWrap: {
    marginTop: 4,
    paddingTop: 8,
    borderTopWidth: 1,
    borderStyle: 'dashed',
    borderTopColor: 'rgba(15, 23, 42, 0.12)',
    gap: 8,
  },
  verifiedBadge: {
    flexDirection: 'row',
    alignItems: 'center',
    alignSelf: 'flex-start',
    gap: 5,
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderRadius: 999,
  },
  verifiedText: { fontSize: 11, fontWeight: '700' },
  evidenceBox: {
    backgroundColor: 'rgba(248, 250, 252, 0.95)',
    borderRadius: 10,
    borderWidth: 1,
    borderColor: 'rgba(15, 23, 42, 0.08)',
    padding: 8,
  },
  evidenceToggle: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  evidenceTitle: { flex: 1, fontSize: 12, fontWeight: '700', color: COLORS.primaryDark },
  evidenceList: { marginTop: 8, gap: 6 },
  evidenceRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    paddingTop: 6,
    borderTopWidth: 1,
    borderTopColor: 'rgba(15, 23, 42, 0.06)',
    gap: 8,
  },
  evidenceDesc: { fontSize: 12, fontWeight: '600', color: COLORS.textMain },
  evidenceMeta: { fontSize: 11, color: COLORS.textMuted },
  evidenceAmt: { fontSize: 12, fontWeight: '700' },

  summaryCardsGrid: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 8,
    marginTop: 2,
  },
  summaryCardItem: {
    flexGrow: 1,
    minWidth: '45%',
    borderRadius: 11,
    borderWidth: 1,
    paddingHorizontal: 10,
    paddingVertical: 8,
    gap: 2,
  },
  summaryCardLabel: {
    fontSize: 10,
    fontWeight: '700',
    color: COLORS.textMuted,
    textTransform: 'uppercase',
    letterSpacing: 0.3,
  },
  summaryCardVal: { fontSize: 14, fontWeight: '800' },
  summaryCardSub: { fontSize: 11, color: COLORS.textMuted },

  quickScroll: { maxHeight: 36, marginBottom: 8 },
  quickWrap: { gap: 6, alignItems: 'center' },
  quickChip: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 4,
    backgroundColor: 'rgba(255,255,255,0.85)',
    borderWidth: 1,
    borderColor: 'rgba(77, 124, 15, 0.25)',
    borderRadius: 999,
    paddingHorizontal: 10,
    paddingVertical: 6,
  },
  quickText: { fontSize: 12, fontWeight: '600', color: COLORS.primaryDark },

  inputRow: { flexDirection: 'row', gap: 8, alignItems: 'flex-end' },
  input: {
    flex: 1,
    backgroundColor: 'rgba(255,255,255,0.92)',
    borderWidth: 1,
    borderColor: COLORS.glassBorder,
    borderRadius: 14,
    paddingHorizontal: 14,
    paddingVertical: 11,
    fontSize: 14,
    color: COLORS.textMain,
  },
  inputMultiline: { maxHeight: 96, textAlignVertical: 'top' },
  sendBtn: {
    backgroundColor: COLORS.primary,
    width: 44,
    height: 44,
    borderRadius: 14,
    alignItems: 'center',
    justifyContent: 'center',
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
  },
  modalTitle: { fontSize: 16, fontWeight: '800', color: COLORS.textMain, marginBottom: 10 },
  pickerOption: { paddingVertical: 10, paddingHorizontal: 12, borderRadius: 10 },
  pickerOptionActive: { backgroundColor: 'rgba(77, 124, 15, 0.1)' },
  pickerOptionText: { fontSize: 14, fontWeight: '600', color: COLORS.textMain },
});
