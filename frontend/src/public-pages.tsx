import { ArrowLeft, ArrowRight, ArrowUpRight, CircleAlert, Network } from 'lucide-react';
import { LandingContent } from './LandingContent';
import { useLandingMotion } from './useLandingMotion';
import { useEffect, useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';
import { register, useAuth } from './auth';
import { dashboardPath, isInvitationReturn, workspacePath } from './routes';

const repository = 'https://github.com/meghna-cs/memora';
const productLinks = [['Product', '#product'], ['What it remembers', '#features'], ['How it works', '#how-it-works']] as const;

function Wordmark() {
  return <Link className="public-brand" to="/" aria-label="MEMORA home">
    <span className="public-mark"><Network size={18} aria-hidden="true" /></span><span>MEMORA</span>
  </Link>;
}

function SiteHeader() {
  return <header className="public-header">
    <div className="public-width public-header-inner">
      <div className="header-brand-slot" data-magnet><Wordmark /></div>
      <nav className="public-nav" aria-label="Product navigation">{productLinks.map(([label, anchor]) =>
        <Link key={anchor} to={`/${anchor}`}>{label}</Link>)}</nav>
      <div className="public-account-links">
        <span className="header-control-slot" data-magnet><Link className="public-login" to="/login">Login</Link></span>
        <span className="header-control-slot" data-magnet><Link className="public-button header-cta" to="/signup">Get started <ArrowUpRight size={14} aria-hidden="true" /></Link></span>
      </div>
    </div>
  </header>;
}

function SiteFooter() {
  return <footer className="public-footer">
    <div className="public-width public-footer-inner">
      <div><Wordmark /><p>Engineering memory across agents and sessions</p></div>
      <nav aria-label="Footer navigation">
        <Link to="/#product">Product</Link>
        <a href={`${repository}/blob/main/docs/setup.md`}>Documentation <ArrowUpRight size={13} aria-hidden="true" /></a>
        <a href={repository}>GitHub <ArrowUpRight size={13} aria-hidden="true" /></a>
      </nav>
    </div>
  </footer>;
}

export function Homepage() {
  const motion = useLandingMotion();
  const { hash } = useLocation();
  useEffect(() => {
    const section = productLinks.find(([, anchor]) => anchor === hash)?.[1];
    if (section) document.getElementById(section.slice(1))?.scrollIntoView();
  }, [hash]);
  return <div ref={motion} className="public-site motion-landing">
    <div className="landing-light" aria-hidden="true" />
    <a className="skip-link" href="#public-content">Skip to content</a>
    <SiteHeader />
    <LandingContent />
    <SiteFooter />
  </div>;
}

export function AccountPage({ mode }: { mode: 'login' | 'signup' }) {
  const signup = mode === 'signup';
  const auth = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [pending, setPending] = useState(false);
  const [invalid, setInvalid] = useState('');
  const state = location.state as { next?: string; registration?: string } | null;
  const next = state?.next && (/^\/app(?:[/?]|$)/.test(state.next) || isInvitationReturn(state.next))
    ? state.next : dashboardPath();
  if (auth.user) return <Navigate to={next} replace />;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const form = event.currentTarget;
    const data = new FormData(form);
    const email = String(data.get('email')).trim();
    const password = String(data.get('password'));
    setInvalid('');
    if (signup && password !== data.get('confirm')) {
      setInvalid('Passwords must match.');
      form.querySelector<HTMLInputElement>('#account-confirm')?.focus();
      return;
    }
    setPending(true);
    try {
      if (signup) {
        const result = await register(email, password, String(data.get('signup-code') ?? '').trim() || undefined);
        form.reset();
        navigate('/login', { replace: true, state: { registration: result.message, next } });
      } else {
        await auth.login(email, password);
        form.reset();
      }
    } catch (error) {
      setInvalid(error instanceof Error ? error.message : 'Could not submit the form. Please try again.');
    } finally {
      setPending(false);
    }
  }

  return <div className="public-site public-account-page">
    <SiteHeader />
    <main className="public-main account-main">
      <div className="account-card">
        <Link className="public-text-link" to="/"><ArrowLeft size={15} aria-hidden="true" /> Back to MEMORA</Link>
        <h1>{signup ? 'Create an account' : 'Log in to MEMORA'}</h1>
        {state?.registration && <p className="account-notice" role="status">{state.registration}</p>}
        {(invalid || auth.error) && <p className="account-notice" role="alert"><CircleAlert size={18} aria-hidden="true" />{invalid || auth.error}</p>}
        <form aria-label={signup ? 'Create an account' : 'Log in'} onSubmit={(event) => void submit(event)}>
          <fieldset disabled={pending || auth.user === undefined}>
            <label htmlFor="account-email">Email</label><input id="account-email" name="email" type="email" required maxLength={254} placeholder="you@example.com" autoComplete="email" />
            <label htmlFor="account-password">Password</label><input id="account-password" name="password" type="password" required minLength={signup ? 12 : undefined} maxLength={128} autoComplete={signup ? 'new-password' : 'current-password'} aria-describedby={signup ? 'password-length' : undefined} />
            {signup && <><small id="password-length">Use at least 12 characters.</small><label htmlFor="account-confirm">Confirm password</label><input id="account-confirm" name="confirm" type="password" required maxLength={128} autoComplete="new-password" /></>}
            {signup && <><label htmlFor="account-signup-code">Signup code (if required)</label><input id="account-signup-code" name="signup-code" type="password" maxLength={80} autoComplete="off" /></>}
            <button className="public-button public-primary" type="submit">{pending ? 'Please wait…' : signup ? 'Create account' : 'Log in'}</button>
          </fieldset>
        </form>
        <Link className="account-switch" to={signup ? '/login' : '/signup'} state={{ next }}>{signup ? 'Already registered? Log in' : 'Create an account'}</Link>
      </div>
    </main>
    <SiteFooter />
  </div>;
}

export function PublicUnavailable({ account }: { account?: { email: string; action: ReactNode; error: string } }) {
  return <div className="public-site public-account-page">
    <SiteHeader />
    <main className="public-main account-main">
      <div className="account-card">
        <h1>{account ? 'Your MEMORA account' : 'Page not found'}</h1>
        {account ? <><p>Signed in as <strong>{account.email}</strong>. The local demo requires its designated owner account.</p>
          <Link className="public-button public-primary" to={workspacePath()}>Go to workspaces <ArrowRight size={16} /></Link>
          {account.action}{account.error && <p role="alert">{account.error}</p>}</>
          : <Link className="public-button public-primary" to="/"><ArrowLeft size={16} aria-hidden="true" /> Back to homepage</Link>}
      </div>
    </main>
    <SiteFooter />
  </div>;
}
