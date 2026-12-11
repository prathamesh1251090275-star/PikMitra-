import React, { useState } from 'react';
import { useFarm } from '../context/FarmContext';
import { DISTRICTS } from '../data/locations';
import loginFarmerHero from '../assets/images/login_farmer_hero_1796968750939.jpg';
import {
  Sprout,
  Lock,
  Phone,
  User,
  Eye,
  EyeOff,
  AlertCircle,
  ShieldCheck,
  MapPin,
} from 'lucide-react';

export default function Login() {
  const { lang, setLang, t, district, loginFarmer, registerFarmer } = useFarm();

  const [mode, setMode] = useState('signin'); // 'signin' | 'register'
  const [fullName, setFullName] = useState('');
  const [phone, setPhone] = useState('');
  const [pin, setPin] = useState('');
  const [confirmPin, setConfirmPin] = useState('');
  const [selectedDistrict, setSelectedDistrict] = useState(district || 'Latur');
  const [showPin, setShowPin] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [imgError, setImgError] = useState(false);

  const switchMode = (nextMode) => {
    setMode(nextMode);
    setErrorMsg('');
    setPin('');
    setConfirmPin('');
  };

  const handlePhoneChange = (e) => {
    const cleaned = e.target.value.replace(/\D/g, '').slice(0, 10);
    setPhone(cleaned);
    if (errorMsg) setErrorMsg('');
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (submitting) return;
    setErrorMsg('');

    const cleanPhone = phone.replace(/\D/g, '');
    if (!/^[6-9]\d{9}$/.test(cleanPhone)) {
      setErrorMsg(
        lang === 'mr'
          ? 'कृपया वैध १० अंकी मोबाईल नंबर टाका.'
          : 'Please enter a valid 10-digit mobile number.'
      );
      return;
    }

    const cleanPin = pin.trim();
    if (cleanPin.length < 4 || cleanPin.length > 20 || /\s/.test(cleanPin)) {
      setErrorMsg(
        lang === 'mr'
          ? 'सुरक्षा पिन किमान ४ अंकांचा/अक्षरांचा असावा (स्पेसशिवाय).'
          : 'Security PIN must be 4 to 20 characters without spaces.'
      );
      return;
    }

    if (mode === 'register') {
      const cleanName = fullName.trim();
      if (cleanName.length < 2) {
        setErrorMsg(
          lang === 'mr'
            ? 'कृपया शेतकऱ्याचे पूर्ण नाव टाका.'
            : 'Please enter the farmer name.'
        );
        return;
      }
      if (cleanPin !== confirmPin.trim()) {
        setErrorMsg(
          lang === 'mr'
            ? 'दोन्ही पिन जुळत नाहीत. कृपया पुन्हा तपासा.'
            : 'Security PIN and confirmation do not match.'
        );
        return;
      }
    }

    setSubmitting(true);
    try {
      if (mode === 'signin') {
        await loginFarmer({ phone: cleanPhone, pin: cleanPin });
      } else {
        await registerFarmer({
          fullName: fullName.trim(),
          phone: cleanPhone,
          pin: cleanPin,
          confirmPin: confirmPin.trim(),
          district: selectedDistrict,
        });
      }
    } catch (err) {
      setErrorMsg(
        err?.message ||
          (lang === 'mr'
            ? 'प्रवेश करताना अडचण आली. कृपया पुन्हा प्रयत्न करा.'
            : 'Sign-in failed. Please check your details and try again.')
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="mobile-screen login-screen">
      {/* Compact top bar with language toggle */}
      <div className="login-top-bar">
        <div className="login-brand-mini">
          <Sprout size={20} color="#1B5E20" strokeWidth={2.5} />
          <span>{t('loginTitle')}</span>
        </div>

        <div className="lang-toggle" role="group" aria-label="Language toggle">
          <button
            type="button"
            className={`lang-btn ${lang === 'mr' ? 'active' : ''}`}
            onClick={() => setLang('mr')}
          >
            मराठी
          </button>
          <button
            type="button"
            className={`lang-btn ${lang === 'en' ? 'active' : ''}`}
            onClick={() => setLang('en')}
          >
            EN
          </button>
        </div>
      </div>

      {/* Hero Farmer Picture with subtle title & little subtitle */}
      <section className="login-hero-frame">
        {!imgError ? (
          <img
            src={loginFarmerHero}
            alt={
              lang === 'mr'
                ? 'हिरव्या शेतात उभा असलेला महाराष्ट्रातील आनंदी शेतकरी'
                : 'Confident Maharashtra farmer standing in sunlit green soybean field'
            }
            className="login-hero-image"
            referrerPolicy="no-referrer"
            onError={() => setImgError(true)}
          />
        ) : (
          <div className="login-hero-fallback" aria-hidden="true">
            <Sprout size={44} color="#E8F5E9" strokeWidth={2} />
          </div>
        )}
        <div className="login-hero-scrim">
          <h1 className="login-hero-title">{t('loginTitle')}</h1>
          <p className="login-hero-subtitle">{t('loginSubtitle')}</p>
        </div>
      </section>

      {/* Authentication Card */}
      <section className="login-body">
        <div className="login-card">
          <div className="login-card-header">
            <ShieldCheck size={18} color="#1B5E20" aria-hidden="true" />
            <h2 className="login-card-heading">{t('loginWelcomeHeading')}</h2>
          </div>

          {/* Segmented Sign In / Register Switch */}
          <div className="login-tabs" role="tablist" aria-label="Authentication mode">
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'signin'}
              className={`login-tab-btn ${mode === 'signin' ? 'active' : ''}`}
              onClick={() => switchMode('signin')}
            >
              {t('loginTabSignIn')}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'register'}
              className={`login-tab-btn ${mode === 'register' ? 'active' : ''}`}
              onClick={() => switchMode('register')}
            >
              {t('loginTabRegister')}
            </button>
          </div>

          <form onSubmit={handleSubmit} className="login-form" noValidate>
            {mode === 'register' && (
              <div className="login-field">
                <label htmlFor="login-full-name" className="login-label">
                  {t('farmerNameLabel')}
                </label>
                <div className="login-input-wrap">
                  <User size={18} className="login-input-icon" aria-hidden="true" />
                  <input
                    id="login-full-name"
                    type="text"
                    autoComplete="name"
                    maxLength={80}
                    value={fullName}
                    onChange={(e) => {
                      setFullName(e.target.value);
                      if (errorMsg) setErrorMsg('');
                    }}
                    placeholder={t('farmerNamePlaceholder')}
                    className="login-input"
                  />
                </div>
              </div>
            )}

            <div className="login-field">
              <label htmlFor="login-phone" className="login-label">
                {t('mobileLabel')}
              </label>
              <div className="login-input-wrap">
                <Phone size={18} className="login-input-icon" aria-hidden="true" />
                <span className="login-phone-prefix">+91</span>
                <input
                  id="login-phone"
                  type="tel"
                  inputMode="numeric"
                  autoComplete="tel-national"
                  maxLength={10}
                  value={phone}
                  onChange={handlePhoneChange}
                  placeholder={t('mobilePlaceholder')}
                  className="login-input login-input-phone"
                />
              </div>
            </div>

            {mode === 'register' && (
              <div className="login-field">
                <label htmlFor="login-district" className="login-label">
                  {t('selectDistrictLabel')}
                </label>
                <div className="login-input-wrap">
                  <MapPin size={18} className="login-input-icon" aria-hidden="true" />
                  <select
                    id="login-district"
                    value={selectedDistrict}
                    onChange={(e) => setSelectedDistrict(e.target.value)}
                    className="login-input login-select"
                  >
                    {DISTRICTS.map((d) => (
                      <option key={d.id} value={d.id}>
                        {lang === 'mr' ? d.name_mr : d.name_en}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
            )}

            <div className="login-field">
              <label htmlFor="login-pin" className="login-label">
                {t('pinLabel')}
              </label>
              <div className="login-input-wrap">
                <Lock size={18} className="login-input-icon" aria-hidden="true" />
                <input
                  id="login-pin"
                  type={showPin ? 'text' : 'password'}
                  inputMode="numeric"
                  autoComplete={mode === 'signin' ? 'current-password' : 'new-password'}
                  maxLength={20}
                  value={pin}
                  onChange={(e) => {
                    setPin(e.target.value);
                    if (errorMsg) setErrorMsg('');
                  }}
                  placeholder={t('pinPlaceholder')}
                  className="login-input"
                />
                <button
                  type="button"
                  className="login-pin-toggle"
                  onClick={() => setShowPin((prev) => !prev)}
                  aria-label={showPin ? 'Hide PIN' : 'Show PIN'}
                >
                  {showPin ? <EyeOff size={18} /> : <Eye size={18} />}
                </button>
              </div>
            </div>

            {mode === 'register' && (
              <div className="login-field">
                <label htmlFor="login-confirm-pin" className="login-label">
                  {t('confirmPinLabel')}
                </label>
                <div className="login-input-wrap">
                  <Lock size={18} className="login-input-icon" aria-hidden="true" />
                  <input
                    id="login-confirm-pin"
                    type={showPin ? 'text' : 'password'}
                    inputMode="numeric"
                    autoComplete="new-password"
                    maxLength={20}
                    value={confirmPin}
                    onChange={(e) => {
                      setConfirmPin(e.target.value);
                      if (errorMsg) setErrorMsg('');
                    }}
                    placeholder={t('confirmPinPlaceholder')}
                    className="login-input"
                  />
                </div>
              </div>
            )}

            {errorMsg && (
              <div className="login-error-box" role="alert">
                <AlertCircle size={18} className="login-error-icon" aria-hidden="true" />
                <span>{errorMsg}</span>
              </div>
            )}

            <button
              type="submit"
              disabled={submitting}
              className="login-submit-btn"
            >
              {submitting
                ? mode === 'signin'
                  ? t('signingInBtn')
                  : t('registeringBtn')
                : mode === 'signin'
                  ? t('signInBtn')
                  : t('registerBtn')}
            </button>
          </form>

          <p className="login-security-note">{t('loginSecurityNote')}</p>
        </div>
      </section>
    </div>
  );
}
