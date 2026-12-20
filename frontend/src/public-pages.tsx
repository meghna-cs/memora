import { ArrowDown, ArrowLeft, ArrowRight, ArrowUpRight, BookOpen, Check, CircleAlert, Code2, Database,
  GitPullRequest, History, Landmark, Layers3, Network, Plug, Route, ShieldCheck, Siren, Terminal } from 'lucide-react';
import { useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';
import { register, useAuth } from './auth';
import { dashboardPath, isInvitationReturn, workspacePath } from './routes';

const repository = 'https://github.com/meghna-cs/memora';
const productLinks = [['Product', '#product'], ['Features', '#features'], ['How it works', '#how-it-works']] as const;

function Wordmark() {
  return <Link className="public-brand" to="/" aria-label="MEMORA home">
    <span className="public-mark"><Network size={18} aria-hidden="true" /></span>MEMORA
  </Link>;
}

function SiteHeader() {
  return <header className="public-header">
    <div className="public-width public-header-inner">
      <Wordmark />
      <nav className="public-nav" aria-label="Product navigation">{productLinks.map(([label, anchor]) =>
        <a key={anchor} href={`/${anchor}`}>{label}</a>)}</nav>
      <div className="public-account-links">
        <Link className="public-login" to="/login">Login</Link>
        <Link className="public-button header-cta" to="/signup">Get started <ArrowUpRight size={14} aria-hidden="true" /></Link>
      </div>
    </div>
  </header>;
}

function SiteFooter() {
  return <footer className="public-footer">
    <div className="public-width public-footer-inner">
      <div><Wordmark /><p>The Collective Engineering Memory</p></div>
      <nav aria-label="Footer navigation">
        <a href="/#product">Product</a>
        <a href={`${repository}/blob/main/docs/setup.md`}>Documentation <ArrowUpRight size={13} aria-hidden="true" /></a>
        <a href={repository}>GitHub <ArrowUpRight size={13} aria-hidden="true" /></a>
      </nav>
    </div>
  </footer>;
}

const features = [
  [ShieldCheck, 'Dead-End Firewall', 'Surface failed approaches and verified alternatives before another agent repeats the same investigation.'],
  [Landmark, 'Architecture Guardian', 'Keep design decisions, alternatives, and trade-offs where the next agent can find them.'],
  [BookOpen, 'RepoMentor', 'Share repository entry points, ownership, runbook steps, and verification commands.'],
  [GitPullRequest, 'ReviewDNA', 'Capture recurring review findings and the checks that catch them.'],
  [Siren, 'IncidentMemory', 'Keep symptoms, root causes, resolutions, and prevention steps together.'],
  [Route, 'Agent Handoff OS', 'Hand over completed work, blockers, and evidence so another agent can pick up the task.'],
] as const;

const problems = [
  [History, 'Agents forget previous sessions.'],
  [Landmark, 'Developers re-explain the architecture.'],
  [Route, 'Different agents repeat rejected approaches.'],
  [CircleAlert, 'Debugging knowledge gets buried in old conversations.'],
] as const;

const steps = [
  [Layers3, 'Create a project', 'Choose the project whose engineering knowledge you want to share.'],
  [Plug, 'Connect agents', 'Configure Codex, Claude Code, or another supported client for the same project.'],
  [BookOpen, 'Retrieve context', 'Find relevant decisions, failed attempts, and verified fixes before starting a task.'],
  [Database, 'Preserve findings', 'Save useful knowledge with evidence and a source.'],
  [History, 'Reuse it', 'Continue in a fresh session or a different agent with the same project knowledge.'],
] as const;

function MemoryDiagram() {
  return <figure className="memory-diagram" aria-labelledby="memory-diagram-label">
    <figcaption id="memory-diagram-label"><Network size={15} aria-hidden="true" /> Example memory flow</figcaption>
    <div className="memory-diagram-graph">
      <div className="memory-agent codex-agent"><span className="memory-node-icon"><Terminal size={21} aria-hidden="true" /></span><span><strong>Codex</strong><small>Save a verified fix</small></span></div>
      <div className="memory-connector" aria-hidden="true"><ArrowRight size={14} /></div>
      <div className="memory-core"><span className="memory-node-icon"><Database size={24} aria-hidden="true" /></span><strong>Shared project memory</strong></div>
      <div className="memory-connector" aria-hidden="true"><ArrowRight size={14} /></div>
      <div className="memory-agent claude-agent"><span className="memory-node-icon"><Code2 size={22} aria-hidden="true" /></span><span><strong>Claude Code</strong><small>Retrieve it in a fresh session</small></span></div>
    </div>
    <div className="memory-diagram-foot"><span><Check size={13} aria-hidden="true" /> Verified fix</span><span>Record, evidence, and next step travel together</span></div>
  </figure>;
}

export function Homepage() {
  return <div className="public-site">
    <a className="skip-link" href="#public-content">Skip to content</a>
    <SiteHeader />
    <main id="public-content" className="public-main">
      <section className="public-hero" aria-labelledby="public-headline">
        <div className="public-width hero-layout">
          <p className="hero-product"><span /> The Collective Engineering Memory</p>
          <h1 id="public-headline">One shared engineering<br className="hero-break" /> memory for <span>every AI agent.</span></h1>
          <p className="hero-description">Save architectural decisions, verified fixes, and handoffs in one project memory. Give Codex and other supported coding agents the context to pick up where the last session ended.</p>
          <div className="public-actions">
            <Link className="public-button public-primary" to="/signup">Get started <ArrowRight size={17} aria-hidden="true" /></Link>
            <a className="public-button public-secondary" href="#how-it-works">See how it works <ArrowDown size={15} aria-hidden="true" /></a>
          </div>
          <MemoryDiagram />
        </div>
      </section>

      <section className="public-width public-section product-layout" aria-labelledby="problem-title">
        <div className="product-copy">
          <h2 id="problem-title">The next session shouldn’t start from zero.</h2>
          <p>Every new session can turn a solved problem back into an investigation.</p>
        </div>
        <ul className="problem-list" aria-label="What gets lost between sessions">
          {problems.map(([Icon, text]) => <li key={text}><span><Icon size={17} aria-hidden="true" /></span>{text}</li>)}
        </ul>
      </section>

      <section id="product" className="public-width public-section solution-section product-layout" aria-labelledby="product-title">
        <div className="product-copy">
          <h2 id="product-title">Give each agent the same project memory.</h2>
          <p>MEMORA gives Codex, Claude Code, and other supported agents one place to retrieve earlier decisions, evidence, and next steps.</p>
          <a className="public-text-link" href="#how-it-works">Explore the workflow <ArrowRight size={15} aria-hidden="true" /></a>
        </div>
        <article className="example-record" aria-label="Example engineering record">
          <header><span><Check size={13} aria-hidden="true" /> Verified fix</span><span>Example record</span></header>
          <h3>Resolve build assets from an absolute path</h3>
          <dl><dt>Evidence</dt><dd>The artifact test passes from a different working directory.</dd>
            <dt>Next step</dt><dd>Use the same check when changing the build path.</dd></dl>
        </article>
      </section>

      <section id="features" className="public-feature-section" aria-labelledby="features-title">
        <div className="public-width public-section">
          <div className="public-section-heading"><h2 id="features-title">Engineering knowledge worth keeping.</h2>
            <p>Capture the decisions and evidence that make the next task easier.</p></div>
          <div className="public-feature-grid">{features.map(([Icon, title, description]) => <article className="public-feature" key={title}>
            <span className="feature-icon"><Icon size={20} strokeWidth={1.7} aria-hidden="true" /></span>
            <h3>{title}</h3><p>{description}</p>
          </article>)}</div>
        </div>
      </section>

      <section id="how-it-works" className="public-width public-section" aria-labelledby="how-title">
        <div className="public-section-heading"><h2 id="how-title">How it works</h2><p>From one agent’s verified finding to the next agent’s starting point.</p></div>
        <ol className="public-steps">{steps.map(([Icon, title, description]) => <li key={title}>
          <span className="step-icon"><Icon size={20} aria-hidden="true" /></span><h3>{title}</h3><p>{description}</p>
        </li>)}</ol>
        <p className="integration-note"><CircleAlert size={17} aria-hidden="true" /> Automatic recall and saving depend on the coding client and its configured integration. Automatic behavior has not been verified across clients for production use.</p>
      </section>

      <section className="public-width public-section final-section" aria-labelledby="final-title">
        <div className="public-final"><Database size={25} aria-hidden="true" /><h2 id="final-title">Stop explaining your project. Start building on what your team already knows.</h2>
          <Link className="public-button public-primary" to="/signup">Get started <ArrowRight size={17} aria-hidden="true" /></Link></div>
      </section>
    </main>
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
        const result = await register(email, password);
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
