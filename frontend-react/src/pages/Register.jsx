import { useState } from 'react';
import { useAuth } from '../context/AuthContext';
import { useNavigate, Link } from 'react-router-dom';
import { useLanguage } from '../context/LanguageContext';
import './Auth.css';

export default function Register() {
  const { register, loading } = useAuth();
  const { t, language, toggleLanguage } = useLanguage();
  const navigate = useNavigate();
  const [fullName, setFullName] = useState('');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    setSuccess('');

    if (password.length < 6) {
      setError(language === 'vi' ? 'Mật khẩu cần tối thiểu 6 ký tự' : 'Password must be at least 6 characters');
      return;
    }

    const result = await register(fullName.trim(), username.trim(), password);
    if (result.success) {
      setSuccess(t('auth.account_created'));
      setTimeout(() => navigate('/login'), 1200);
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
              <span>{language === 'vi' ? 'Bắt đầu kiểm soát' : 'Take full control of'}</span>
              {language === 'vi' ? 'từng khoản chi tiêu hôm nay.' : 'every financial decision.'}
            </h2>
            <p className="showcase-desc">
              {language === 'vi'
                ? 'Tạo tài khoản trong 30 giây để trải nghiệm bảng điều khiển tài chính trực quan, nhập sao kê nhanh và trợ lý hỏi đáp thông minh.'
                : 'Create your account in 30 seconds for visual cashflow analytics, instant statement import, and smart financial guidance.'}
            </p>
          </div>

          <div className="showcase-widget">
            <div className="widget-row">
              <div>
                <div className="widget-eyebrow">
                  {language === 'vi' ? 'ĐỘ CHÍNH XÁC PHÂN LOẠI' : 'NLP ACCURACY'}
                </div>
                <div className="widget-metric">96.2%</div>
                <span className="widget-delta">
                  <i className="fa-solid fa-sparkles"></i>
                  {language === 'vi' ? 'Tự học theo thói quen chi tiêu' : 'Adapts to your habits'}
                </span>
              </div>
              <div className="widget-bars" aria-hidden="true">
                <span className="widget-bar" style={{ height: '50%' }} />
                <span className="widget-bar" style={{ height: '65%' }} />
                <span className="widget-bar" style={{ height: '74%' }} />
                <span className="widget-bar" style={{ height: '82%' }} />
                <span className="widget-bar" style={{ height: '88%' }} />
                <span className="widget-bar highlight" style={{ height: '98%' }} />
              </div>
            </div>
          </div>

          <div className="showcase-pillars">
            <div className="pillar-item">
              <span className="pillar-num">[01]</span>
              <span>{language === 'vi' ? 'Dữ liệu tách biệt & bảo mật riêng từng tài khoản' : 'Private, isolated per-user financial store'}</span>
            </div>
            <div className="pillar-item">
              <span className="pillar-num">[02]</span>
              <span>{language === 'vi' ? 'Thiết lập hạn mức & mục tiêu tiết kiệm linh hoạt' : 'Flexible category caps & savings goals'}</span>
            </div>
            <div className="pillar-item">
              <span className="pillar-num">[03]</span>
              <span>{language === 'vi' ? 'Đồng bộ mượt mà giữa Web và ứng dụng Mobile' : 'Seamless sync across Web & Mobile'}</span>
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

          <div className="auth-header">
            <div className="auth-eyebrow">
              {language === 'vi' ? 'TẠO TÀI KHOẢN MỚI' : 'GET STARTED'}
            </div>
            <h1 className="auth-heading">{t('auth.signup_btn')}</h1>
            <p className="auth-subtitle">{t('auth.register_title')}</p>
          </div>

          <div className="auth-tabs" role="tablist">
            <Link to="/login" className="auth-tab" role="tab" aria-selected="false">
              {t('auth.signin_btn')}
            </Link>
            <Link to="/register" className="auth-tab active" role="tab" aria-selected="true">
              {t('auth.signup_btn')}
            </Link>
          </div>

          <form onSubmit={handleSubmit} className="auth-form">
            {error && (
              <div className="auth-error">
                <i className="fa-solid fa-circle-exclamation"></i>
                <span>{error}</span>
              </div>
            )}
            {success && (
              <div className="auth-success">
                <i className="fa-solid fa-circle-check"></i>
                <span>{success}</span>
              </div>
            )}

            <div className="form-group">
              <label htmlFor="reg-fullname">{t('auth.fullname')}</label>
              <div className="input-wrapper">
                <i className="fa-regular fa-id-card input-icon"></i>
                <input
                  id="reg-fullname"
                  type="text"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Nguyen Van A"
                  autoComplete="name"
                  required
                  autoFocus
                />
              </div>
            </div>

            <div className="form-group">
              <label htmlFor="reg-username">{t('auth.username')}</label>
              <div className="input-wrapper">
                <i className="fa-solid fa-user input-icon"></i>
                <input
                  id="reg-username"
                  type="text"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="nguyenvana"
                  autoComplete="username"
                  required
                />
              </div>
            </div>

            <div className="form-group">
              <label htmlFor="reg-password">{t('auth.password')}</label>
              <div className="input-wrapper has-toggle">
                <i className="fa-solid fa-lock input-icon"></i>
                <input
                  id="reg-password"
                  type={showPassword ? 'text' : 'password'}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="••••••••"
                  autoComplete="new-password"
                  minLength={6}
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
              <span className="input-hint">
                {language === 'vi' ? 'Tối thiểu 6 ký tự' : 'Minimum 6 characters'}
              </span>
            </div>

            <button type="submit" className="auth-submit-btn" disabled={loading}>
              {loading ? (
                <>
                  <i className="fa-solid fa-spinner fa-spin"></i>
                  <span>{t('auth.creating')}</span>
                </>
              ) : (
                <>
                  <span>{t('auth.signup_btn')}</span>
                  <i className="fa-solid fa-arrow-right" style={{ fontSize: '0.8rem' }}></i>
                </>
              )}
            </button>
          </form>

          <p className="auth-footer">
            {t('auth.has_account')} <Link to="/login">{t('auth.signin_link')}</Link>
          </p>
        </div>
      </div>
    </div>
  );
}
