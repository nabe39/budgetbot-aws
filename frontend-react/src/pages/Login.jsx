import { useState } from 'react';
import { useAuth } from '../context/AuthContext';
import { useNavigate, Link, useLocation } from 'react-router-dom';
import { useLanguage } from '../context/LanguageContext';
import './Auth.css';

export default function Login() {
  const { login, loading } = useAuth();
  const { t, language, toggleLanguage } = useLanguage();
  const navigate = useNavigate();
  const location = useLocation();
  const slideClass = location.state?.dir === 'back' ? 'auth-slide-back' : 'auth-slide-forward';
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState('');

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    if (!username.trim() || !password) {
      setError(
        language === 'vi'
          ? 'Vui lòng nhập tên đăng nhập và mật khẩu'
          : 'Please enter username and password'
      );
      return;
    }
    const result = await login(username.trim(), password);
    if (result.success) {
      navigate('/overview');
    } else {
      setError(result.error);
    }
  };

  return (
    <div className="auth-container">
      <div className="auth-bg-orb auth-bg-orb-1" />
      <div className="auth-bg-orb auth-bg-orb-2" />

      <div className="auth-shell">
        {/* Left Editorial Showcase */}
        <div className="auth-showcase">
          <div className="showcase-top">
            <div className="showcase-brand">
              <div className="showcase-brand-icon">
                <i className="fa-solid fa-wallet"></i>
              </div>
              <span className="showcase-brand-name">BudgetBot</span>
            </div>
            <span className="showcase-pill">
              <span className="showcase-pill-dot" />
              WEALTH AI
            </span>
          </div>

          <div className="showcase-hero">
            <h2 className="showcase-title">
              <span>{language === 'vi' ? 'Chuẩn mực mới cho' : 'A new standard in'}</span>
              {language === 'vi' ? 'quản lý tài chính cá nhân.' : 'personal wealth control.'}
            </h2>
            <p className="showcase-desc">
              {language === 'vi'
                ? 'Theo dõi dòng tiền, tự động phân loại sao kê tiếng Việt và nhận cảnh báo chi tiêu thông minh trong một nền tảng duy nhất.'
                : 'Track cashflow, auto-categorize Vietnamese statements, and get proactive spending alerts in one unified workspace.'}
            </p>
          </div>

          <div className="showcase-widget">
            <div className="widget-row">
              <div>
                <div className="widget-eyebrow">
                  {language === 'vi' ? 'HIỆU SUẤT TIẾT KIỆM' : 'SAVINGS VELOCITY'}
                </div>
                <div className="widget-metric">28.4%</div>
                <span className="widget-delta">
                  <i className="fa-solid fa-arrow-trend-up"></i>
                  {language === 'vi' ? '+4.2% so với tháng trước' : '+4.2% vs last month'}
                </span>
              </div>
              <div className="widget-bars" aria-hidden="true">
                <span className="widget-bar" style={{ height: '42%' }} />
                <span className="widget-bar" style={{ height: '58%' }} />
                <span className="widget-bar" style={{ height: '48%' }} />
                <span className="widget-bar" style={{ height: '70%' }} />
                <span className="widget-bar" style={{ height: '64%' }} />
                <span className="widget-bar highlight" style={{ height: '94%' }} />
              </div>
            </div>
          </div>

          <div className="showcase-pillars">
            <div className="pillar-item">
              <span className="pillar-num">[01]</span>
              <span>{language === 'vi' ? 'Phân loại giao dịch NLP tiếng Việt tự động' : 'Vietnamese NLP auto-categorization'}</span>
            </div>
            <div className="pillar-item">
              <span className="pillar-num">[02]</span>
              <span>{language === 'vi' ? 'Nhập sao kê CSV, Excel, PDF & ảnh hóa đơn' : 'Import CSV, Excel, PDF & receipt images'}</span>
            </div>
            <div className="pillar-item">
              <span className="pillar-num">[03]</span>
              <span>{language === 'vi' ? 'Cố vấn AI dự báo & kiểm soát hạn mức' : 'Proactive AI coach & budget caps'}</span>
            </div>
          </div>
        </div>

        {/* Right Crisp White Form Panel */}
        <div className="auth-panel">
          <div className="auth-panel-top">
            <div className="mobile-brand">
              <div className="mobile-brand-badge">
                <i className="fa-solid fa-wallet"></i>
              </div>
              <span className="mobile-brand-name">BudgetBot</span>
            </div>
            <button type="button" className="auth-lang-btn" onClick={toggleLanguage}>
              <i className="fa-solid fa-globe"></i>
              <span>{language === 'vi' ? 'VI' : 'EN'}</span>
            </button>
          </div>

          <div className={`auth-panel-inner ${slideClass}`}>
            <div className="auth-header">
              <div className="auth-eyebrow">
                {language === 'vi' ? 'CHÀO MỪNG TRỞ LẠI' : 'WELCOME BACK'}
              </div>
              <h1 className="auth-heading">{t('auth.signin_btn')}</h1>
              <p className="auth-subtitle">{t('auth.login_title')}</p>
            </div>

            <form onSubmit={handleSubmit} className="auth-form" noValidate>
            {error && (
              <div className="auth-error">
                <i className="fa-solid fa-circle-exclamation"></i>
                <span>{error}</span>
              </div>
            )}

            <div className="form-group">
              <label htmlFor="login-username">{t('auth.username')}</label>
              <div className="input-wrapper">
                <i className="fa-solid fa-user input-icon"></i>
                <input
                  id="login-username"
                  type="text"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder={t('auth.username')}
                  autoComplete="username"
                  required
                  autoFocus
                />
              </div>
            </div>

            <div className="form-group">
              <label htmlFor="login-password">{t('auth.password')}</label>
              <div className="input-wrapper has-toggle">
                <i className="fa-solid fa-lock input-icon"></i>
                <input
                  id="login-password"
                  type={showPassword ? 'text' : 'password'}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="••••••••"
                  autoComplete="current-password"
                  required
                />
                <button
                  type="button"
                  className="input-toggle-btn"
                  onClick={() => setShowPassword((prev) => !prev)}
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                >
                  <i className={`fa-regular ${showPassword ? 'fa-eye-slash' : 'fa-eye'}`}></i>
                </button>
              </div>
            </div>

            <button type="submit" className="auth-submit-btn" disabled={loading}>
              {loading ? (
                <>
                  <i className="fa-solid fa-spinner fa-spin"></i>
                  <span>{t('auth.signing_in')}</span>
                </>
              ) : (
                <>
                  <span>{t('auth.signin_btn')}</span>
                  <i className="fa-solid fa-arrow-right" style={{ fontSize: '0.8rem' }}></i>
                </>
              )}
            </button>
          </form>

            <p className="auth-footer">
              {t('auth.no_account')}{' '}
              <Link to="/register" state={{ dir: 'forward' }}>
                {t('auth.create_one')}
              </Link>
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
