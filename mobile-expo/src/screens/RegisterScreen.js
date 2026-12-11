import React, { useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  KeyboardAvoidingView,
  Platform,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  TouchableOpacity,
  View,
} from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import { StatusBar } from 'expo-status-bar';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { useAuth } from '../context/AuthContext';
import { useLanguage } from '../context/LanguageContext';

export default function RegisterScreen({ navigation }) {
  const { register, loading } = useAuth();
  const { t, language, toggleLanguage } = useLanguage();
  const [fullName, setFullName] = useState('');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [focusedField, setFocusedField] = useState(null);
  const [error, setError] = useState('');

  const handleSubmit = async () => {
    setError('');
    if (!fullName.trim() || !username.trim() || !password) {
      setError(
        language === 'vi'
          ? 'Vui lòng điền đầy đủ thông tin'
          : 'Please fill in all fields'
      );
      return;
    }
    if (password.length < 6) {
      setError(
        language === 'vi'
          ? 'Mật khẩu cần tối thiểu 6 ký tự'
          : 'Password must be at least 6 characters'
      );
      return;
    }
    const result = await register(fullName.trim(), username.trim(), password);
    if (result.success) {
      Alert.alert(
        language === 'vi' ? 'Thành công' : 'Success',
        language === 'vi'
          ? 'Tạo tài khoản thành công, vui lòng đăng nhập.'
          : 'Account created successfully, please sign in.'
      );
      navigation.replace('Login');
    } else {
      setError(result.error);
    }
  };

  return (
    <LinearGradient colors={['#0d1528', '#080d1a', '#060912']} style={styles.container}>
      <StatusBar style="light" />
      <View style={styles.orbTop} pointerEvents="none" />
      <View style={styles.orbBottom} pointerEvents="none" />

      <SafeAreaView style={styles.safe}>
        <View style={styles.topBar}>
          <TouchableOpacity style={styles.langBtn} onPress={toggleLanguage} activeOpacity={0.8}>
            <Ionicons name="globe-outline" size={14} color="#cbd5e1" />
            <Text style={styles.langText}>{language === 'vi' ? 'VI' : 'EN'}</Text>
          </TouchableOpacity>
        </View>

        <KeyboardAvoidingView
          behavior={Platform.OS === 'ios' ? 'padding' : undefined}
          style={styles.flex}
        >
          <ScrollView
            contentContainerStyle={styles.scrollContent}
            keyboardShouldPersistTaps="handled"
            showsVerticalScrollIndicator={false}
          >
            <View style={styles.card}>
              <View style={styles.header}>
                <LinearGradient
                  colors={['#2563eb', '#6366f1']}
                  start={{ x: 0, y: 0 }}
                  end={{ x: 1, y: 1 }}
                  style={styles.brandBadge}
                >
                  <Ionicons name="wallet-outline" size={22} color="#ffffff" />
                </LinearGradient>
                <Text style={styles.logo}>BudgetBot</Text>
                <Text style={styles.subtitle}>{t('auth.register_title')}</Text>
              </View>

              {/* Segmented Tabs */}
              <View style={styles.tabTrack}>
                <TouchableOpacity
                  style={styles.tabItem}
                  onPress={() => navigation.replace('Login')}
                  activeOpacity={0.75}
                >
                  <Text style={styles.tabText}>{t('auth.signin_btn')}</Text>
                </TouchableOpacity>
                <View style={[styles.tabItem, styles.tabItemActive]}>
                  <Text style={[styles.tabText, styles.tabTextActive]}>
                    {t('auth.signup_btn')}
                  </Text>
                </View>
              </View>

              {error ? (
                <View style={styles.errorBox}>
                  <Ionicons name="alert-circle-outline" size={16} color="#fca5a5" />
                  <Text style={styles.errorText}>{error}</Text>
                </View>
              ) : null}

              <Text style={styles.label}>{t('auth.full_name')}</Text>
              <View
                style={[
                  styles.inputWrap,
                  focusedField === 'fullName' && styles.inputWrapFocused,
                ]}
              >
                <Ionicons
                  name="id-card-outline"
                  size={17}
                  color={focusedField === 'fullName' ? '#818cf8' : '#64748b'}
                  style={styles.inputIcon}
                />
                <TextInput
                  style={styles.input}
                  value={fullName}
                  onChangeText={setFullName}
                  placeholder="Nguyen Van A"
                  placeholderTextColor="#475569"
                  onFocus={() => setFocusedField('fullName')}
                  onBlur={() => setFocusedField(null)}
                  returnKeyType="next"
                />
              </View>

              <Text style={styles.label}>{t('auth.username')}</Text>
              <View
                style={[
                  styles.inputWrap,
                  focusedField === 'username' && styles.inputWrapFocused,
                ]}
              >
                <Ionicons
                  name="person-outline"
                  size={17}
                  color={focusedField === 'username' ? '#818cf8' : '#64748b'}
                  style={styles.inputIcon}
                />
                <TextInput
                  style={styles.input}
                  value={username}
                  onChangeText={setUsername}
                  placeholder="nguyenvana"
                  placeholderTextColor="#475569"
                  autoCapitalize="none"
                  autoCorrect={false}
                  onFocus={() => setFocusedField('username')}
                  onBlur={() => setFocusedField(null)}
                  returnKeyType="next"
                />
              </View>

              <Text style={styles.label}>{t('auth.password')}</Text>
              <View
                style={[
                  styles.inputWrap,
                  styles.passwordWrap,
                  focusedField === 'password' && styles.inputWrapFocused,
                ]}
              >
                <Ionicons
                  name="lock-closed-outline"
                  size={17}
                  color={focusedField === 'password' ? '#818cf8' : '#64748b'}
                  style={styles.inputIcon}
                />
                <TextInput
                  style={styles.input}
                  value={password}
                  onChangeText={setPassword}
                  placeholder="••••••••"
                  placeholderTextColor="#475569"
                  secureTextEntry={!showPassword}
                  onFocus={() => setFocusedField('password')}
                  onBlur={() => setFocusedField(null)}
                  returnKeyType="done"
                  onSubmitEditing={handleSubmit}
                />
                <TouchableOpacity
                  onPress={() => setShowPassword((prev) => !prev)}
                  style={styles.eyeBtn}
                  hitSlop={{ top: 8, bottom: 8, left: 8, right: 8 }}
                >
                  <Ionicons
                    name={showPassword ? 'eye-off-outline' : 'eye-outline'}
                    size={18}
                    color="#64748b"
                  />
                </TouchableOpacity>
              </View>
              <Text style={styles.hintText}>
                {language === 'vi' ? 'Tối thiểu 6 ký tự' : 'Minimum 6 characters'}
              </Text>

              <TouchableOpacity
                onPress={handleSubmit}
                disabled={loading}
                activeOpacity={0.85}
                style={styles.ctaWrap}
              >
                <LinearGradient
                  colors={['#2563eb', '#6366f1']}
                  start={{ x: 0, y: 0 }}
                  end={{ x: 1, y: 0 }}
                  style={[styles.primaryBtn, loading && styles.disabledBtn]}
                >
                  {loading ? (
                    <ActivityIndicator size="small" color="#ffffff" />
                  ) : (
                    <Text style={styles.primaryBtnText}>{t('auth.signup_btn')}</Text>
                  )}
                </LinearGradient>
              </TouchableOpacity>

              <View style={styles.footer}>
                <Text style={styles.footerText}>{t('auth.have_account')} </Text>
                <TouchableOpacity onPress={() => navigation.replace('Login')}>
                  <Text style={styles.linkText}>{t('auth.sign_in_link')}</Text>
                </TouchableOpacity>
              </View>
            </View>
          </ScrollView>
        </KeyboardAvoidingView>
      </SafeAreaView>
    </LinearGradient>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1 },
  flex: { flex: 1 },
  safe: { flex: 1, paddingHorizontal: 20 },
  orbTop: {
    position: 'absolute',
    width: 260,
    height: 260,
    borderRadius: 130,
    backgroundColor: 'rgba(37, 99, 235, 0.16)',
    top: -80,
    right: -70,
  },
  orbBottom: {
    position: 'absolute',
    width: 240,
    height: 240,
    borderRadius: 120,
    backgroundColor: 'rgba(99, 102, 241, 0.14)',
    bottom: -70,
    left: -70,
  },
  topBar: {
    flexDirection: 'row',
    justifyContent: 'flex-end',
    paddingTop: 6,
  },
  langBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    backgroundColor: 'rgba(15, 23, 42, 0.78)',
    borderWidth: 1,
    borderColor: 'rgba(148, 163, 184, 0.2)',
    paddingHorizontal: 11,
    paddingVertical: 6,
    borderRadius: 999,
  },
  langText: { fontSize: 12, fontWeight: '700', color: '#cbd5e1', letterSpacing: 0.4 },
  scrollContent: {
    flexGrow: 1,
    justifyContent: 'center',
    paddingVertical: 16,
  },
  card: {
    backgroundColor: 'rgba(15, 23, 42, 0.88)',
    borderWidth: 1,
    borderColor: 'rgba(148, 163, 184, 0.16)',
    borderRadius: 22,
    paddingHorizontal: 22,
    paddingTop: 24,
    paddingBottom: 20,
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 16 },
    shadowOpacity: 0.45,
    shadowRadius: 28,
    elevation: 10,
  },
  header: { alignItems: 'center', marginBottom: 18 },
  brandBadge: {
    width: 44,
    height: 44,
    borderRadius: 13,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 10,
  },
  logo: {
    fontSize: 22,
    fontWeight: '800',
    color: '#f8fafc',
    letterSpacing: -0.3,
  },
  subtitle: {
    fontSize: 13,
    color: '#94a3b8',
    textAlign: 'center',
    marginTop: 4,
  },
  tabTrack: {
    flexDirection: 'row',
    backgroundColor: 'rgba(7, 11, 20, 0.85)',
    borderWidth: 1,
    borderColor: 'rgba(148, 163, 184, 0.12)',
    borderRadius: 12,
    padding: 4,
    marginBottom: 18,
  },
  tabItem: {
    flex: 1,
    paddingVertical: 8,
    borderRadius: 9,
    alignItems: 'center',
    justifyContent: 'center',
  },
  tabItemActive: {
    backgroundColor: '#1e293b',
    borderWidth: 1,
    borderColor: 'rgba(99, 102, 241, 0.35)',
  },
  tabText: {
    fontSize: 13,
    fontWeight: '600',
    color: '#94a3b8',
  },
  tabTextActive: {
    color: '#ffffff',
  },
  errorBox: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    backgroundColor: 'rgba(239, 68, 68, 0.12)',
    borderWidth: 1,
    borderColor: 'rgba(239, 68, 68, 0.32)',
    paddingHorizontal: 12,
    paddingVertical: 9,
    borderRadius: 10,
    marginBottom: 14,
  },
  errorText: {
    flex: 1,
    color: '#fca5a5',
    fontSize: 12.5,
    lineHeight: 17,
  },
  label: {
    fontSize: 12,
    fontWeight: '600',
    color: '#cbd5e1',
    marginBottom: 6,
  },
  inputWrap: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: 'rgba(11, 17, 32, 0.9)',
    borderWidth: 1,
    borderColor: 'rgba(148, 163, 184, 0.18)',
    borderRadius: 11,
    height: 46,
    paddingHorizontal: 12,
    marginBottom: 12,
  },
  passwordWrap: {
    marginBottom: 5,
  },
  inputWrapFocused: {
    borderColor: '#6366f1',
    backgroundColor: 'rgba(15, 23, 42, 0.98)',
  },
  inputIcon: { marginRight: 9 },
  input: {
    flex: 1,
    fontSize: 14.5,
    color: '#f8fafc',
    paddingVertical: 0,
  },
  eyeBtn: { paddingLeft: 8 },
  hintText: {
    fontSize: 11.5,
    color: '#64748b',
    marginBottom: 12,
  },
  ctaWrap: { marginTop: 4 },
  primaryBtn: {
    height: 46,
    borderRadius: 11,
    alignItems: 'center',
    justifyContent: 'center',
  },
  disabledBtn: { opacity: 0.65 },
  primaryBtnText: { color: '#ffffff', fontSize: 15, fontWeight: '700', letterSpacing: 0.2 },
  footer: {
    flexDirection: 'row',
    justifyContent: 'center',
    marginTop: 16,
  },
  footerText: { color: '#64748b', fontSize: 13 },
  linkText: { color: '#818cf8', fontSize: 13, fontWeight: '700' },
});
