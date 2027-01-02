import React, { useCallback, useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Modal,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TouchableOpacity,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import api from '../api/client';
import { useLanguage } from '../context/LanguageContext';
import { formatApiError } from '../utils/format';
import { COLORS } from '../theme';

export default function OverridesModal({ visible, onClose }) {
  const { language, getCategoryName } = useLanguage();
  const [overrides, setOverrides] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [deletingId, setDeletingId] = useState(null);

  const loadOverrides = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const res = await api.get('/nlp/overrides');
      setOverrides(Array.isArray(res.data?.overrides) ? res.data.overrides : []);
    } catch (err) {
      setError(formatApiError(err, language === 'vi' ? 'Không tải được quy tắc' : 'Failed to load rules'));
    } finally {
      setLoading(false);
    }
  }, [language]);

  useEffect(() => {
    if (visible) {
      loadOverrides();
    }
  }, [visible, loadOverrides]);

  const handleDelete = async (id) => {
    setDeletingId(id);
    try {
      await api.delete(`/nlp/overrides/${encodeURIComponent(id)}`);
      setOverrides((prev) => prev.filter((item) => item.id !== id));
    } catch (err) {
      setError(formatApiError(err, language === 'vi' ? 'Không xóa được quy tắc' : 'Failed to delete rule'));
    } finally {
      setDeletingId(null);
    }
  };

  return (
    <Modal visible={visible} transparent animationType="fade" onRequestClose={onClose}>
      <Pressable style={styles.overlay} onPress={onClose}>
        <Pressable style={styles.card} onPress={() => {}}>
          <View style={styles.header}>
            <View style={{ flex: 1 }}>
              <Text style={styles.title}>
                {language === 'vi' ? 'Quy tắc phân loại đã học' : 'Learned Category Rules'}
              </Text>
              <Text style={styles.subtitle}>
                {language === 'vi'
                  ? 'Ghi nhớ cá nhân từ các lần bạn chỉnh sửa danh mục.'
                  : 'Personal memory from your category corrections.'}
              </Text>
            </View>
            <TouchableOpacity onPress={onClose} style={styles.closeBtn}>
              <Ionicons name="close" size={20} color={COLORS.textMuted} />
            </TouchableOpacity>
          </View>

          {Boolean(error) && <Text style={styles.errorText}>{error}</Text>}

          {loading ? (
            <View style={styles.centerBox}>
              <ActivityIndicator size="small" color={COLORS.primary} />
            </View>
          ) : overrides.length === 0 ? (
            <View style={styles.centerBox}>
              <Text style={styles.emptyText}>
                {language === 'vi'
                  ? 'Chưa có quy tắc cá nhân nào được lưu.'
                  : 'No personal category rules saved yet.'}
              </Text>
            </View>
          ) : (
            <ScrollView style={styles.list} contentContainerStyle={{ gap: 8 }}>
              {overrides.map((item) => (
                <View key={item.id} style={styles.row}>
                  <View style={{ flex: 1 }}>
                    <Text style={styles.desc} numberOfLines={2}>
                      {item.raw_description || item.normalized_desc}
                    </Text>
                    <Text style={styles.meta}>
                      → {getCategoryName(item.corrected_category || item.category)}
                      {item.hit_count ? ` · ${item.hit_count}×` : ''}
                    </Text>
                  </View>
                  <TouchableOpacity
                    disabled={deletingId === item.id}
                    onPress={() => handleDelete(item.id)}
                    style={styles.deleteBtn}
                  >
                    <Ionicons name="trash-outline" size={16} color={COLORS.error} />
                  </TouchableOpacity>
                </View>
              ))}
            </ScrollView>
          )}

          <TouchableOpacity style={styles.doneBtn} onPress={onClose}>
            <Text style={styles.doneBtnText}>{language === 'vi' ? 'Đóng' : 'Close'}</Text>
          </TouchableOpacity>
        </Pressable>
      </Pressable>
    </Modal>
  );
}

const styles = StyleSheet.create({
  overlay: {
    flex: 1,
    backgroundColor: 'rgba(17, 18, 20, 0.45)',
    justifyContent: 'center',
    padding: 20,
  },
  card: {
    backgroundColor: '#fff',
    borderRadius: 18,
    padding: 18,
    maxHeight: '78%',
    gap: 12,
  },
  header: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: 10,
  },
  title: {
    fontSize: 16,
    fontWeight: '700',
    color: COLORS.textMain,
  },
  subtitle: {
    fontSize: 12,
    color: COLORS.textMuted,
    marginTop: 2,
  },
  closeBtn: {
    padding: 4,
  },
  errorText: {
    fontSize: 12,
    color: COLORS.error,
  },
  centerBox: {
    paddingVertical: 28,
    alignItems: 'center',
  },
  emptyText: {
    fontSize: 13,
    color: COLORS.textMuted,
    textAlign: 'center',
  },
  list: {
    maxHeight: 320,
  },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    padding: 11,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: COLORS.glassBorder,
    backgroundColor: '#fafaf8',
  },
  desc: {
    fontSize: 13,
    fontWeight: '600',
    color: COLORS.textMain,
  },
  meta: {
    fontSize: 12,
    color: COLORS.primary,
    marginTop: 2,
  },
  deleteBtn: {
    padding: 8,
    borderRadius: 8,
    backgroundColor: 'rgba(220, 38, 38, 0.08)',
  },
  doneBtn: {
    alignSelf: 'flex-end',
    paddingHorizontal: 16,
    paddingVertical: 9,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: COLORS.borderStrong,
  },
  doneBtnText: {
    fontSize: 13,
    fontWeight: '600',
    color: COLORS.textMain,
  },
});
