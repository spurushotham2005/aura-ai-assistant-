import React, { useEffect, useState } from 'react';
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  Eye,
  EyeOff,
  KeyRound,
  Lock,
  Mail,
  ShieldAlert,
  User,
} from 'lucide-react';
import { api } from '../../services/api';
import { AuraLogoMark } from '../common/AuraLogo';

const inflightGoogleCallbacks = new Map();

function GoogleGlyph() {
  return (
    <svg width="17" height="17" viewBox="0 0 24 24" aria-hidden="true">
      <path
        fill="#EA4335"
        d="M12 10.2v3.9h5.45c-.24 1.25-.96 2.31-2.04 3.02l3.3 2.56c1.92-1.77 3.03-4.38 3.03-7.48 0-.72-.06-1.41-.19-2.08H12z"
      />
      <path
        fill="#34A853"
        d="M12 22c2.7 0 4.97-.9 6.63-2.42l-3.3-2.56c-.92.62-2.09.99-3.33.99-2.56 0-4.73-1.73-5.51-4.05H3.09v2.64A10 10 0 0 0 12 22z"
      />
      <path
        fill="#FBBC05"
        d="M6.49 13.96A6.01 6.01 0 0 1 6.18 12c0-.68.12-1.34.31-1.96V7.4H3.09A10 10 0 0 0 2 12c0 1.61.39 3.13 1.09 4.6l3.4-2.64z"
      />
      <path
        fill="#4285F4"
        d="M12 6.02c1.47 0 2.79.51 3.83 1.5l2.87-2.87C16.96 3.02 14.7 2 12 2A10 10 0 0 0 3.09 7.4l3.4 2.64C7.27 7.75 9.44 6.02 12 6.02z"
      />
    </svg>
  );
}

function SecurityChallengeField({ challengeState, onAnswerChange }) {
  if (!challengeState?.required) return null;
  return (
    <label className="auth-challenge-box">
      <div className="auth-challenge-head">
        <ShieldAlert size={14} />
        <span>Security Verification</span>
      </div>
      <p className="auth-challenge-prompt">{challengeState.prompt}</p>
      <div className="auth-input-wrap">
        <KeyRound size={15} />
        <input
          type="text"
          required
          value={challengeState.answer}
          onChange={(e) => onAnswerChange(e.target.value)}
          placeholder="Enter verification answer"
          inputMode="numeric"
        />
      </div>
    </label>
  );
}

function AuthAmbientStage({ reducedMotion = false, children }) {
  return (
    <div className={`auth-shell auth-shell--auth-bg ${reducedMotion ? 'auth-shell--reduced' : ''}`}>
      {children}
    </div>
  );
}

function ProviderStatusBanner({ status, mode = 'login' }) {
  if (!status) return null;
  const missingList = [];
  if (mode === 'forgot' && !status.email_configured) {
    missingList.push('Email (SMTP / Resend)');
  }
  if (!status.google_oauth_configured) {
    missingList.push('Google OAuth');
  }
  if (missingList.length === 0) return null;

  return (
    <div className="auth-provider-notice" role="status">
      <AlertCircle size={15} className="auth-notice-icon" />
      <div>
        <strong>Setup Required:</strong> {missingList.join(' · ')} not yet configured on the
        backend. Unconfigured providers fail closed without simulation.
      </div>
    </div>
  );
}

function OrbitalSpinner() {
  return <span className="auth-orbital-spinner" aria-hidden="true" />;
}

export function AuthPages({
  route,
  search,
  navigate,
  providersStatus,
  reducedMotion = false,
  onAuthSuccess,
  onEnterGuestMode,
}) {
  const queryParams = new URLSearchParams(search || '');
  const initialEmail = queryParams.get('email') || '';
  const initialResetToken = queryParams.get('token') || '';

  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);

  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState(initialEmail);
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [otpCode, setOtpCode] = useState('');

  const [resetToken, setResetToken] = useState(initialResetToken);
  const [newPassword, setNewPassword] = useState('');

  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [successMsg, setSuccessMsg] = useState('');
  const [cooldown, setCooldown] = useState(0);
  const [remainingAttempts, setRemainingAttempts] = useState(null);
  const [lockoutSeconds, setLockoutSeconds] = useState(0);
  const [challengeState, setChallengeState] = useState({
    required: false,
    token: '',
    prompt: '',
    answer: '',
  });

  useEffect(() => {
    const authError = queryParams.get('auth_error');
    setErrorMsg(authError ? authError.slice(0, 240) : '');
    setSuccessMsg('');
    setOtpCode('');
    setRemainingAttempts(null);
    setLockoutSeconds(0);
    setChallengeState({ required: false, token: '', prompt: '', answer: '' });
    if (authError && typeof window !== 'undefined' && window.history?.replaceState) {
      window.history.replaceState({}, '', route);
    }
    if (queryParams.get('email')) {
      setEmail(queryParams.get('email'));
    }
    if (queryParams.get('token')) {
      setResetToken(queryParams.get('token'));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [route, search]);

  useEffect(() => {
    if (cooldown <= 0) return undefined;
    const t = setTimeout(() => setCooldown((c) => Math.max(0, c - 1)), 1000);
    return () => clearTimeout(t);
  }, [cooldown]);

  useEffect(() => {
    if (lockoutSeconds <= 0) return undefined;
    const t = setTimeout(() => setLockoutSeconds((s) => Math.max(0, s - 1)), 1000);
    return () => clearTimeout(t);
  }, [lockoutSeconds]);

  useEffect(() => {
    if (route !== '/auth/callback') return undefined;
    const code = queryParams.get('code');
    const state = queryParams.get('state');
    const oauthErr = queryParams.get('error');

    if (oauthErr) {
      setErrorMsg(`Google sign-in declined: ${oauthErr}`);
      return undefined;
    }
    if (!code || !state) {
      setErrorMsg('Invalid Google OAuth callback parameters.');
      return undefined;
    }

    const callbackKey = `${state}:${code}`;
    let callbackPromise = inflightGoogleCallbacks.get(callbackKey);
    if (!callbackPromise) {
      callbackPromise = api.auth.completeGoogleCallback({ code, state });
      inflightGoogleCallbacks.set(callbackKey, callbackPromise);
    }

    let active = true;
    setLoading(true);
    callbackPromise
      .then((res) => {
        if (!active) return;
        onAuthSuccess(res, res.redirect_to || '/dashboard');
      })
      .catch((err) => {
        inflightGoogleCallbacks.delete(callbackKey);
        if (!active) return;
        setErrorMsg(err.message || 'Could not complete Google authentication.');
        setLoading(false);
      });

    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [route, search]);

  const handleGoogleClick = async () => {
    setErrorMsg('');
    setLoading(true);
    try {
      const res = await api.auth.startGoogleAuth();
      window.location.assign(res.authorize_url);
    } catch (err) {
      setErrorMsg(err.message || 'Google Sign-In is not configured on the backend.');
      setLoading(false);
    }
  };

  const guestEnabled = providersStatus?.guest_mode_enabled !== false;
  const guestLimit = Number(providersStatus?.guest_request_limit || 5);

  const handleGuestClick = async () => {
    if (!onEnterGuestMode || !guestEnabled) return;
    setErrorMsg('');
    setLoading(true);
    try {
      await onEnterGuestMode();
    } catch (err) {
      setErrorMsg(err?.message || 'Guest mode is currently unavailable.');
      setLoading(false);
    }
  };

  if (route === '/auth/callback') {
    return (
      <AuthAmbientStage reducedMotion={reducedMotion}>
        <div className="auth-card auth-card-enter" style={{ textAlign: 'center' }}>
          <AuraLogoMark size={42} animated={!reducedMotion} showSubtitle={false} />
          <h1 className="auth-title" style={{ marginTop: 8 }}>
            Completing Google Sign-In
          </h1>
          {loading ? (
            <div className="auth-callback-loading">
              <OrbitalSpinner />
              <p className="auth-subtitle">Verifying identity cryptographically on backend...</p>
            </div>
          ) : errorMsg ? (
            <>
              <div className="auth-alert auth-alert--error" role="alert">
                <AlertCircle size={15} />
                <span>{errorMsg}</span>
              </div>
              <button
                type="button"
                className="auth-btn auth-btn--primary"
                onClick={() => navigate('/login')}
              >
                Return to Sign In
              </button>
            </>
          ) : null}
        </div>
      </AuthAmbientStage>
    );
  }

  if (route === '/verify-email') {
    const handleVerifyEmailSubmit = async (e) => {
      e.preventDefault();
      setErrorMsg('');
      setSuccessMsg('');
      setLoading(true);
      try {
        const res = await api.auth.verifyEmail({ email, code: otpCode });
        onAuthSuccess(res, '/dashboard');
      } catch (err) {
        setErrorMsg(err.message || 'Verification failed.');
      } finally {
        setLoading(false);
      }
    };

    const handleResendEmail = async () => {
      setErrorMsg('');
      setSuccessMsg('');
      setLoading(true);
      try {
        const res = await api.auth.resendEmailVerification(email);
        setSuccessMsg(res.message);
        setCooldown(60);
      } catch (err) {
        setErrorMsg(err.message || 'Could not resend verification email.');
      } finally {
        setLoading(false);
      }
    };

    return (
      <AuthAmbientStage reducedMotion={reducedMotion}>
        <div className="auth-card auth-card-enter">
          <div className="auth-brand-head">
            <AuraLogoMark size={38} animated={!reducedMotion} showSubtitle={false} />
            <span className="auth-badge">EMAIL VERIFICATION</span>
          </div>
          <h1 className="auth-title">Verify Your Email</h1>
          <p className="auth-subtitle">
            Enter the 6-digit verification code sent to <strong>{email || 'your email'}</strong>.
          </p>

          {errorMsg && (
            <div className="auth-alert auth-alert--error" role="alert">
              <AlertCircle size={15} />
              <span>{errorMsg}</span>
            </div>
          )}
          {successMsg && (
            <div className="auth-alert auth-alert--success" role="status">
              <CheckCircle2 size={15} />
              <span>{successMsg}</span>
            </div>
          )}

          <form onSubmit={handleVerifyEmailSubmit} className="auth-form">
            <label className="auth-field">
              <span>Email Address</span>
              <div className="auth-input-wrap">
                <Mail size={15} />
                <input
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="you@example.com"
                />
              </div>
            </label>

            <label className="auth-field">
              <span>Verification Code</span>
              <div className="auth-input-wrap">
                <KeyRound size={15} />
                <input
                  type="text"
                  required
                  value={otpCode}
                  onChange={(e) => setOtpCode(e.target.value)}
                  placeholder="6-digit verification code"
                />
              </div>
            </label>

            <button type="submit" className="auth-btn auth-btn--primary" disabled={loading}>
              {loading && <OrbitalSpinner />}
              <span>{loading ? 'Verifying...' : 'Verify & Continue'}</span>
            </button>

            <button
              type="button"
              className="auth-btn auth-btn--secondary"
              disabled={loading || cooldown > 0}
              onClick={handleResendEmail}
            >
              <span>{cooldown > 0 ? `Resend in ${cooldown}s` : 'Resend Verification Code'}</span>
            </button>
          </form>

          <div className="auth-footer-links">
            <button type="button" className="auth-link-btn" onClick={() => navigate('/login')}>
              Back to Sign In
            </button>
          </div>
        </div>
      </AuthAmbientStage>
    );
  }

  if (route === '/reset-password') {
    const handleResetConfirm = async (e) => {
      e.preventDefault();
      setErrorMsg('');
      setSuccessMsg('');
      setLoading(true);
      try {
        const res = await api.auth.resetPassword({
          token: resetToken.trim(),
          new_password: newPassword,
          confirm_password: confirmPassword,
        });
        setSuccessMsg(res.message);
        setTimeout(() => navigate('/login'), 1100);
      } catch (err) {
        setErrorMsg(err.message || 'Password reset failed.');
      } finally {
        setLoading(false);
      }
    };

    return (
      <AuthAmbientStage reducedMotion={reducedMotion}>
        <div className="auth-card auth-card-enter">
          <div className="auth-brand-head">
            <AuraLogoMark size={38} animated={!reducedMotion} showSubtitle={false} />
            <span className="auth-badge">RESET PASSWORD</span>
          </div>
          <h1 className="auth-title">Choose a New Password</h1>
          <p className="auth-subtitle">
            Confirm your reset token and set a new password. Existing sessions will be signed out.
          </p>

          {errorMsg && (
            <div className="auth-alert auth-alert--error" role="alert">
              <AlertCircle size={15} />
              <span>{errorMsg}</span>
            </div>
          )}
          {successMsg && (
            <div className="auth-alert auth-alert--success" role="status">
              <CheckCircle2 size={15} />
              <span>{successMsg}</span>
            </div>
          )}

          <form onSubmit={handleResetConfirm} className="auth-form">
            <label className="auth-field">
              <span>Reset Token</span>
              <div className="auth-input-wrap">
                <KeyRound size={15} />
                <input
                  type="text"
                  required
                  value={resetToken}
                  onChange={(e) => setResetToken(e.target.value)}
                  placeholder="Paste reset token from email link"
                />
              </div>
            </label>

            <label className="auth-field">
              <span>New Password</span>
              <div className="auth-input-wrap">
                <Lock size={15} />
                <input
                  type={showPassword ? 'text' : 'password'}
                  required
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  placeholder="Min 8 chars with letters & numbers"
                />
                <button
                  type="button"
                  className="auth-eye-btn"
                  onClick={() => setShowPassword((v) => !v)}
                  aria-label="Toggle password visibility"
                >
                  {showPassword ? <EyeOff size={15} /> : <Eye size={15} />}
                </button>
              </div>
            </label>

            <label className="auth-field">
              <span>Confirm New Password</span>
              <div className="auth-input-wrap">
                <Lock size={15} />
                <input
                  type={showConfirmPassword ? 'text' : 'password'}
                  required
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  placeholder="Re-enter new password"
                />
                <button
                  type="button"
                  className="auth-eye-btn"
                  onClick={() => setShowConfirmPassword((v) => !v)}
                  aria-label="Toggle confirm password visibility"
                >
                  {showConfirmPassword ? <EyeOff size={15} /> : <Eye size={15} />}
                </button>
              </div>
            </label>

            <button type="submit" className="auth-btn auth-btn--primary" disabled={loading}>
              {loading && <OrbitalSpinner />}
              <span>{loading ? 'Updating Password...' : 'Save New Password'}</span>
            </button>
          </form>

          <div className="auth-footer-links">
            <button type="button" className="auth-link-btn" onClick={() => navigate('/login')}>
              Back to Sign In
            </button>
          </div>
        </div>
      </AuthAmbientStage>
    );
  }

  if (route === '/forgot-password') {
    const handleForgotRequest = async (e) => {
      e.preventDefault();
      setErrorMsg('');
      setSuccessMsg('');
      setLoading(true);
      try {
        const res = await api.auth.forgotPassword(email);
        setSuccessMsg(res.message);
      } catch (err) {
        setErrorMsg(err.message || 'Could not send reset email.');
      } finally {
        setLoading(false);
      }
    };

    return (
      <AuthAmbientStage reducedMotion={reducedMotion}>
        <div className="auth-card auth-card-enter">
          <div className="auth-brand-head">
            <AuraLogoMark size={38} animated={!reducedMotion} showSubtitle={false} />
            <span className="auth-badge">ACCOUNT RECOVERY</span>
          </div>
          <h1 className="auth-title">Reset Password</h1>
          <p className="auth-subtitle">
            Enter your registered email to receive a secure, time-limited password reset link.
          </p>

          <ProviderStatusBanner status={providersStatus} mode="forgot" />

          {errorMsg && (
            <div className="auth-alert auth-alert--error" role="alert">
              <AlertCircle size={15} />
              <span>{errorMsg}</span>
            </div>
          )}
          {successMsg && (
            <div className="auth-alert auth-alert--success" role="status">
              <CheckCircle2 size={15} />
              <span>{successMsg}</span>
            </div>
          )}

          <form onSubmit={handleForgotRequest} className="auth-form">
            <label className="auth-field">
              <span>Registered Email Address</span>
              <div className="auth-input-wrap">
                <Mail size={15} />
                <input
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="you@example.com"
                />
              </div>
            </label>

            <button type="submit" className="auth-btn auth-btn--primary" disabled={loading}>
              {loading && <OrbitalSpinner />}
              <span>{loading ? 'Sending Reset Link...' : 'Send Reset Link'}</span>
            </button>
          </form>

          <div className="auth-footer-links">
            <button type="button" className="auth-link-btn" onClick={() => navigate('/reset-password')}>
              Have a reset token?
            </button>
            <span className="auth-dot-sep">·</span>
            <button type="button" className="auth-link-btn" onClick={() => navigate('/login')}>
              Back to Sign In
            </button>
          </div>
        </div>
      </AuthAmbientStage>
    );
  }

  if (route === '/register') {
    const handleEmailRegister = async (e) => {
      e.preventDefault();
      setErrorMsg('');
      setSuccessMsg('');
      setLoading(true);
      try {
        const res = await api.auth.registerEmail({
          full_name: fullName,
          email,
          password,
          confirm_password: confirmPassword,
        });
        if (res?.verification_required) {
          navigate(`/verify-email?email=${encodeURIComponent(email)}`);
        } else if (res?.user) {
          onAuthSuccess(res, res.redirect_to || '/dashboard');
        } else {
          navigate('/login');
        }
      } catch (err) {
        setErrorMsg(err.message || 'Registration failed.');
      } finally {
        setLoading(false);
      }
    };

    return (
      <AuthAmbientStage reducedMotion={reducedMotion}>
        <div className="auth-card auth-card-enter">
          <div className="auth-brand-head">
            <AuraLogoMark size={38} animated={!reducedMotion} showSubtitle={false} />
            <span className="auth-badge">CREATE ACCOUNT</span>
          </div>

          <h1 className="auth-title">Create Account</h1>
          <p className="auth-subtitle">
            Private, multi-agent AI workspace with isolated chats, memory, research, and voice.
          </p>

          <ProviderStatusBanner status={providersStatus} mode="register" />

          {errorMsg && (
            <div className="auth-alert auth-alert--error" role="alert">
              <AlertCircle size={15} />
              <span>{errorMsg}</span>
            </div>
          )}
          {successMsg && (
            <div className="auth-alert auth-alert--success" role="status">
              <CheckCircle2 size={15} />
              <span>{successMsg}</span>
            </div>
          )}

          <form onSubmit={handleEmailRegister} className="auth-form">
            <label className="auth-field">
              <span>Full Name</span>
              <div className="auth-input-wrap">
                <User size={15} />
                <input
                  type="text"
                  required
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Your full name"
                  autoComplete="name"
                />
              </div>
            </label>

            <label className="auth-field">
              <span>Email Address</span>
              <div className="auth-input-wrap">
                <Mail size={15} />
                <input
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="you@example.com"
                  autoComplete="email"
                />
              </div>
            </label>

            <label className="auth-field">
              <span>Password</span>
              <div className="auth-input-wrap">
                <Lock size={15} />
                <input
                  type={showPassword ? 'text' : 'password'}
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Min 8 chars with letters & numbers"
                  autoComplete="new-password"
                />
                <button
                  type="button"
                  className="auth-eye-btn"
                  onClick={() => setShowPassword((v) => !v)}
                  aria-label="Toggle password visibility"
                >
                  {showPassword ? <EyeOff size={15} /> : <Eye size={15} />}
                </button>
              </div>
            </label>

            <label className="auth-field">
              <span>Confirm Password</span>
              <div className="auth-input-wrap">
                <Lock size={15} />
                <input
                  type={showConfirmPassword ? 'text' : 'password'}
                  required
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  placeholder="Re-enter password"
                  autoComplete="new-password"
                />
                <button
                  type="button"
                  className="auth-eye-btn"
                  onClick={() => setShowConfirmPassword((v) => !v)}
                  aria-label="Toggle confirm password visibility"
                >
                  {showConfirmPassword ? <EyeOff size={15} /> : <Eye size={15} />}
                </button>
              </div>
            </label>

            <button type="submit" className="auth-btn auth-btn--primary" disabled={loading}>
              {loading && <OrbitalSpinner />}
              <span>{loading ? 'Creating Account...' : 'Create Account'}</span>
            </button>
          </form>

          <div className="auth-divider">
            <span>or</span>
          </div>

          <button
            type="button"
            className="auth-btn auth-btn--google"
            disabled={loading}
            onClick={handleGoogleClick}
            title={
              providersStatus?.google_oauth_configured
                ? 'Continue with Google OAuth 2.0'
                : 'Google OAuth credentials not yet configured in backend/.env'
            }
          >
            <GoogleGlyph />
            <span>Continue with Google</span>
          </button>

          {guestEnabled && onEnterGuestMode && (
            <>
              <button
                type="button"
                className="auth-btn auth-btn--guest"
                disabled={loading}
                onClick={handleGuestClick}
              >
                <span>Continue as Guest</span>
              </button>
              <p className="auth-guest-hint">
                Try {guestLimit} free AI requests without creating an account.
              </p>
            </>
          )}

          <div className="auth-footer-links">
            <span>Already have an account?</span>
            <button type="button" className="auth-link-btn" onClick={() => navigate('/login')}>
              Sign In
            </button>
          </div>
        </div>
      </AuthAmbientStage>
    );
  }

  // Unified Single Login Page (/login)
  const applyLoginSecurityError = (err, fallbackMessage) => {
    const details = err?.details || {};
    const retryAfter = Number(details.retry_after_seconds || 0);
    const isBlocked =
      retryAfter > 0 || err?.code === 'LOGIN_TEMPORARILY_BLOCKED' || err?.status === 429;

    if (isBlocked) {
      setLockoutSeconds(retryAfter > 0 ? retryAfter : 60);
      setRemainingAttempts(0);
      setErrorMsg('');
    } else {
      if (typeof details.remaining_attempts === 'number') {
        setRemainingAttempts(details.remaining_attempts);
      }
      setErrorMsg(err?.message || fallbackMessage);
    }

    if (details.challenge_required && details.challenge_token && details.challenge_prompt) {
      setChallengeState({
        required: true,
        token: details.challenge_token,
        prompt: details.challenge_prompt,
        answer: '',
      });
    } else if (err?.code === 'INVALID_CHALLENGE' && details.challenge_token) {
      setChallengeState((prev) => ({
        required: true,
        token: details.challenge_token,
        prompt: details.challenge_prompt || prev.prompt,
        answer: '',
      }));
    }
  };

  const resetLoginSecurityState = () => {
    setRemainingAttempts(null);
    setLockoutSeconds(0);
    setChallengeState({ required: false, token: '', prompt: '', answer: '' });
  };

  const withChallengePayload = (fields) =>
    challengeState.required && challengeState.token
      ? {
          ...fields,
          challenge_token: challengeState.token,
          challenge_answer: challengeState.answer.trim(),
        }
      : { ...fields };

  const handleEmailLogin = async (e) => {
    e.preventDefault();
    if (lockoutSeconds > 0) return;
    setErrorMsg('');
    setSuccessMsg('');
    setLoading(true);
    try {
      const res = await api.auth.loginEmail(withChallengePayload({ email, password }));
      resetLoginSecurityState();
      onAuthSuccess(res, '/dashboard');
    } catch (err) {
      applyLoginSecurityError(err, 'Sign in failed.');
      if (err.code === 'EMAIL_NOT_VERIFIED') {
        setTimeout(() => navigate(`/verify-email?email=${encodeURIComponent(email)}`), 900);
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <AuthAmbientStage reducedMotion={reducedMotion}>
      <div className="auth-card auth-card-enter">
        <div className="auth-brand-head">
          <AuraLogoMark size={40} animated={!reducedMotion} showSubtitle={false} />
          <span className="auth-badge">AURA ID</span>
        </div>

        <h1 className="auth-title">Welcome Back</h1>
        <p className="auth-subtitle">Intelligence Beyond Imagination.</p>

        <ProviderStatusBanner status={providersStatus} mode="login" />

        {lockoutSeconds > 0 && (
          <div className="auth-lockout-banner" role="alert" aria-live="polite">
            <Clock size={16} />
            <div className="auth-lockout-copy">
              <strong>Too many failed attempts</strong>
              <span>
                You can try signing in again in <b className="auth-lockout-timer">{lockoutSeconds}s</b>.
              </span>
            </div>
          </div>
        )}

        {errorMsg && lockoutSeconds === 0 && (
          <div className="auth-alert auth-alert--error" role="alert">
            <AlertCircle size={15} />
            <div className="auth-alert-body">
              <span>{errorMsg}</span>
              {typeof remainingAttempts === 'number' && (
                <div className="auth-attempts-pill">
                  {remainingAttempts > 0
                    ? `${remainingAttempts} attempt${remainingAttempts === 1 ? '' : 's'} remaining before 60s pause`
                    : '0 attempts remaining — next failure pauses sign-in for 60s'}
                </div>
              )}
            </div>
          </div>
        )}
        {successMsg && (
          <div className="auth-alert auth-alert--success" role="status">
            <CheckCircle2 size={15} />
            <span>{successMsg}</span>
          </div>
        )}

        <form onSubmit={handleEmailLogin} className="auth-form">
          <label className="auth-field">
            <span>Email Address</span>
            <div className="auth-input-wrap">
              <Mail size={15} />
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                autoComplete="email"
              />
            </div>
          </label>

          <label className="auth-field">
            <div className="auth-field-row">
              <span>Password</span>
              <button
                type="button"
                className="auth-link-btn"
                onClick={() => navigate('/forgot-password')}
              >
                Forgot Password?
              </button>
            </div>
            <div className="auth-input-wrap">
              <Lock size={15} />
              <input
                type={showPassword ? 'text' : 'password'}
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Enter your password"
                autoComplete="current-password"
              />
              <button
                type="button"
                className="auth-eye-btn"
                onClick={() => setShowPassword((v) => !v)}
                aria-label="Toggle password visibility"
              >
                {showPassword ? <EyeOff size={15} /> : <Eye size={15} />}
              </button>
            </div>
          </label>

          <SecurityChallengeField
            challengeState={challengeState}
            onAnswerChange={(answer) =>
              setChallengeState((prev) => ({ ...prev, answer }))
            }
          />

          <button
            type="submit"
            className="auth-btn auth-btn--primary"
            disabled={loading || lockoutSeconds > 0}
          >
            {loading ? <OrbitalSpinner /> : lockoutSeconds > 0 ? <Clock size={15} /> : null}
            <span>
              {loading
                ? 'Signing in...'
                : lockoutSeconds > 0
                ? `Try again in ${lockoutSeconds}s`
                : 'Sign In'}
            </span>
          </button>
        </form>

        <div className="auth-divider">
          <span>or</span>
        </div>

        <button
          type="button"
          className="auth-btn auth-btn--google"
          disabled={loading}
          onClick={handleGoogleClick}
          title={
            providersStatus?.google_oauth_configured
              ? 'Sign in with Google'
              : 'Google OAuth credentials not yet configured in backend/.env'
          }
        >
          <GoogleGlyph />
          <span>Continue with Google</span>
        </button>

        {guestEnabled && onEnterGuestMode && (
          <>
            <button
              type="button"
              className="auth-btn auth-btn--guest"
              disabled={loading}
              onClick={handleGuestClick}
            >
              <span>Continue as Guest</span>
            </button>
            <p className="auth-guest-hint">
              Try {guestLimit} free AI requests without creating an account.
            </p>
          </>
        )}

        <div className="auth-footer-links">
          <span>New to AURA AI?</span>
          <button type="button" className="auth-link-btn" onClick={() => navigate('/register')}>
            Create Account
          </button>
        </div>
      </div>
    </AuthAmbientStage>
  );
}
