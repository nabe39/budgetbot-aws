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
import { COLORS } from '../theme';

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
      if (navigation.canGoBack()) {
        navigation.goBack();
      } else {
        navigation.navigate('Login');
      }
    } else {
      setError(result.error);
    }
  };

  return (
    <LinearGradient colors={['#eff4e4', '#f7f7f5', '#f1f1ee']} style={styles.container}>
      <StatusBar style="dark" />
      <SafeAreaView style={styles.safe}>
        <View style={styles.topBar}>
          <View style={styles.brandRow}>
            <View style={styles.brandBadge}>
              <Ionicons name="wallet-outline" size={18} color={COLORS.accentLimeBright} />
            </View>
            <Text style={styles.brandName}>BudgetBot</Text>
          </View>
          <TouchableOpacity style={styles.langBtn} onPress={toggleLanguage} activeOpacity={0.8}>
            <Ionicons name="globe-outline" size={14} color={COLORS.textMain} />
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
                <Text style={styles.eyebrow}>
                  {language === 'vi' ? 'TẠO TÀI KHOẢN MỚI' : 'GET STARTED'}
                </Text>
                <Text style={styles.heading}>{t('auth.signup_btn')}</Text>
                <Text style={styles.subtitle}>{t('auth.register_title')}</Text>
              </View>

              {error ? (
                <View style={styles.errorBox}>
                  <Ionicons name="alert-circle-outline" size={16} color={COLORS.error} />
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
                  color={focusedField === 'fullName' ? COLORS.textMain : '#9ca0a6'}
                  style={styles.inputIcon}
                />
                <TextInput
                  style={styles.input}
                  value={fullName}
                  onChangeText={setFullName}
                  placeholder="Nguyen Van A"
                  placeholderTextColor="#a1a5ab"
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
                  color={focusedField === 'username' ? COLORS.textMain : '#9ca0a6'}
                  style={styles.inputIcon}
                />
                <TextInput
                  style={styles.input}
                  value={username}
                  onChangeText={setUsername}
                  placeholder="nguyenvana"
                  placeholderTextColor="#a1a5ab"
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
                  color={focusedField === 'password' ? COLORS.textMain : '#9ca0a6'}
                  style={styles.inputIcon}
                />
                <TextInput
                  style={styles.input}
                  value={password}
                  onChangeText={setPassword}
                  placeholder="••••••••"
                  placeholderTextColor="#a1a5ab"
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
                    color="#787c82"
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
                style={[styles.primaryBtn, loading && styles.disabledBtn]}
              >
                {loading ? (
                  <ActivityIndicator size="small" color="#ffffff" />
                ) : (
                  <View style={styles.btnInner}>
                    <Text style={styles.primaryBtnText}>{t('auth.signup_btn')}</Text>
                    <Ionicons name="arrow-forward" size={16} color="#ffffff" />
                  </View>
                )}
              </TouchableOpacity>

              <View style={styles.footer}>
                <Text style={styles.footerText}>{t('auth.have_account')} </Text>
                <TouchableOpacity
                  onPress={() =>
                    navigation.canGoBack() ? navigation.goBack() : navigation.navigate('Login')
                  }
                >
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
  topBar: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingTop: 8,
    paddingBottom: 4,
  },
  brandRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
  },
  brandBadge: {
    width: 34,
    height: 34,
    borderRadius: 10,
    backgroundColor: '#141517',
    alignItems: 'center',
    justifyContent: 'center',
  },
  brandName: {
    fontSize: 18,
    fontWeight: '800',
    color: COLORS.textMain,
    letterSpacing: -0.4,
  },
  langBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    backgroundColor: '#ffffff',
    borderWidth: 1,
    borderColor: COLORS.glassBorder,
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: 999,
  },
  langText: { fontSize: 12, fontWeight: '700', color: COLORS.textMain, letterSpacing: 0.4 },
  scrollContent: {
    flexGrow: 1,
    justifyContent: 'center',
    paddingVertical: 18,
  },
  card: {
    backgroundColor: '#ffffff',
    borderWidth: 1,
    borderColor: COLORS.glassBorder,
    borderRadius: 20,
    paddingHorizontal: 22,
    paddingTop: 24,
    paddingBottom: 22,
    shadowColor: '#111214',
    shadowOffset: { width: 0, height: 10 },
    shadowOpacity: 0.06,
    shadowRadius: 24,
    elevation: 4,
  },
  header: { marginBottom: 18 },
  eyebrow: {
    fontSize: 11,
    fontWeight: '700',
    letterSpacing: 1,
    color: COLORS.accentMoss,
    marginBottom: 4,
  },
  heading: {
    fontSize: 24,
    fontWeight: '800',
    color: COLORS.textMain,
    letterSpacing: -0.5,
  },
  subtitle: {
    fontSize: 13.5,
    color: COLORS.textMuted,
    marginTop: 4,
  },
  tabTrack: {
    flexDirection: 'row',
    backgroundColor: '#f3f3f0',
    borderWidth: 1,
    borderColor: COLORS.glassBorder,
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
    backgroundColor: '#ffffff',
    borderWidth: 1,
    borderColor: '#e2e2dd',
    shadowColor: '#111214',
    shadowOffset: { width: 0, height: 1 },
    shadowOpacity: 0.06,
    shadowRadius: 3,
    elevation: 1,
  },
  tabText: {
    fontSize: 13,
    fontWeight: '600',
    color: '#6e7175',
  },
  tabTextActive: {
    color: COLORS.textMain,
    fontWeight: '700',
  },
  errorBox: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    backgroundColor: COLORS.errorBg,
    borderWidth: 1,
    borderColor: '#fecaca',
    paddingHorizontal: 12,
    paddingVertical: 9,
    borderRadius: 10,
    marginBottom: 14,
  },
  errorText: {
    flex: 1,
    color: COLORS.error,
    fontSize: 12.5,
    lineHeight: 17,
  },
  label: {
    fontSize: 12,
    fontWeight: '600',
    color: '#3f4247',
    marginBottom: 6,
  },
  inputWrap: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: '#fafaf8',
    borderWidth: 1,
    borderColor: '#e2e2dd',
    borderRadius: 11,
    height: 46,
    paddingHorizontal: 12,
    marginBottom: 12,
  },
  passwordWrap: {
    marginBottom: 5,
  },
  inputWrapFocused: {
    borderColor: COLORS.textMain,
    backgroundColor: '#ffffff',
  },
  inputIcon: { marginRight: 9 },
  input: {
    flex: 1,
    fontSize: 14.5,
    color: COLORS.textMain,
    paddingVertical: 0,
  },
  eyeBtn: { paddingLeft: 8 },
  hintText: {
    fontSize: 11.5,
    color: COLORS.textMuted,
    marginBottom: 12,
  },
  primaryBtn: {
    marginTop: 4,
    height: 46,
    borderRadius: 999,
    backgroundColor: COLORS.primary,
    alignItems: 'center',
    justifyContent: 'center',
    shadowColor: '#111214',
    shadowOffset: { width: 0, height: 6 },
    shadowOpacity: 0.16,
    shadowRadius: 12,
    elevation: 3,
  },
  btnInner: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
  },
  disabledBtn: { opacity: 0.55 },
  primaryBtnText: { color: '#ffffff', fontSize: 15, fontWeight: '700', letterSpacing: 0.1 },
  footer: {
    flexDirection: 'row',
    justifyContent: 'center',
    marginTop: 18,
  },
  footerText: { color: COLORS.textMuted, fontSize: 13 },
  linkText: { color: COLORS.textMain, fontSize: 13, fontWeight: '700' },
});
