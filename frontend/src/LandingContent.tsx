import { ArrowDown, ArrowRight, BookOpen, Check, ChevronRight, Code2, Database, FileText, GitPullRequest,
  Layers3, LockKeyhole, Network, Terminal } from 'lucide-react';
import { useState } from 'react';
import { Link } from 'react-router-dom';

const examples = [
  { project: 'Build platform', workspace: 'Infrastructure', writer: 'Codex', reader: 'Claude Code',
    records: [
      ['Decision', 'Resolve assets from the build root', 'Resolve paths from the configured build root to keep builds portable across CI workers.'],
      ['Verified fix', 'Run the artifact test from a clean directory', 'The test passes from a different working directory and catches relative path regressions.'],
      ['Handoff', 'Add the artifact check to CI', 'Path resolution is fixed. Wire the test into CI and verify it on a clean runner.'],
    ] },
  { project: 'Event API', workspace: 'Product engineering', writer: 'Gemini CLI', reader: 'Codex',
    records: [
      ['Decision', 'Deduplicate events by delivery ID', 'Use the provider delivery ID to identify retries. The event body can vary between deliveries.'],
      ['Failed approach', 'Hashing the raw event payload', 'Retry timestamps change the payload hash and let duplicate events through.'],
      ['Learned fact', 'Retries preserve the delivery ID', 'Both fixture deliveries share the same ID even though their timestamps differ.'],
    ] },
] as const;

const categories = [
  ['Technical decisions', 'Keep the rationale and trade-offs beside the decision.'],
  ['Failed approaches', 'Record dead ends so the next session can skip them.'],
  ['Verified fixes', 'Save the solution together with the check that passed.'],
  ['Learned facts', 'Retrieve what Geniffy learned from saved sources.'],
  ['Engineering records', 'Keep issue references, evidence, and conventions searchable.'],
  ['Agent handoffs', 'Pass along progress, blockers, and the next action.'],
] as const;

function MemoryPreview() {
  const [projectIndex, setProject] = useState(0);
  const [recordIndex, setRecord] = useState(0);
  const example = examples[projectIndex];
  const [kind, title, description] = example.records[recordIndex];
  return <div className="preview-stage" data-tilt><figure className="memory-preview tilt-surface" aria-labelledby="preview-caption">
    <figcaption id="preview-caption"><span className="hover-copy"><Network size={16} /> Project memory</span><small>Interactive example</small></figcaption>
    <div className="preview-projects" role="group" aria-label="Example projects">
      {examples.map(({ project }, index) => <button type="button" key={project} aria-pressed={index === projectIndex}
        onClick={() => { setProject(index); setRecord(0); }}><Layers3 size={14} />{project}</button>)}
    </div>
    <div className="preview-body">
      <div className="preview-path"><span>{example.workspace}</span><ChevronRight size={13} /><strong>{example.project}</strong></div>
      <div className="preview-ledger" role="group" aria-label="Example records">
        {example.records.map(([type, name], index) => <button type="button" key={name} aria-pressed={index === recordIndex} onClick={() => setRecord(index)}>
          <span className={index === 1 ? 'preview-type evidence-type' : 'preview-type'}>{type}</span>
          <span>{name}</span><ChevronRight size={13} />
        </button>)}
      </div>
      <div className="preview-detail" aria-live="polite">
        <div key={title} className="preview-record">
          <span className="preview-detail-kind"><FileText size={14} /> {kind}</span>
          <h2>{title}</h2><p>{description}</p>
        </div>
      </div>
      <div className="preview-transfer">
        <span><Terminal size={15} /><span><strong>{example.writer}</strong><small>Saves the record</small></span></span>
        <span className="preview-signal" aria-hidden="true"><ArrowRight size={16} /><i key={title} /></span>
        <span><Code2 size={15} /><span><strong>{example.reader}</strong><small>Recalls it later</small></span></span>
      </div>
    </div>
    <div className="preview-scope"><LockKeyhole size={13} /> Access scoped to {example.project}</div>
  </figure></div>;
}

function MemoryFlow() {
  return <div className="flow-stage" data-tilt><figure className="landing-flow tilt-surface" data-reveal="flow" aria-labelledby="flow-caption">
    <figcaption id="flow-caption"><Network size={16} aria-hidden="true" /><span className="hover-copy">Example memory flow</span></figcaption>
    <ol className="landing-flow-steps">
      <li className="flow-agent">
        <span className="flow-icon" aria-hidden="true"><Terminal size={21} /></span>
        <span><strong>Codex</strong><small>Save a verified fix</small></span>
      </li>
      <li className="flow-memory">
        <span className="flow-arrow" aria-hidden="true"><ArrowRight size={16} /></span>
        <span className="flow-icon" aria-hidden="true"><Database size={23} /></span>
        <strong>Shared project memory</strong>
      </li>
      <li className="flow-agent">
        <span className="flow-arrow" aria-hidden="true"><ArrowRight size={16} /></span>
        <span className="flow-icon" aria-hidden="true"><Code2 size={22} /></span>
        <span><strong>Claude Code</strong><small>Retrieve it in a fresh session</small></span>
      </li>
    </ol>
    <div className="flow-caption-detail">
      <span><Check size={14} aria-hidden="true" /> Verified fix</span>
      <small>Record, evidence, and next step travel together</small>
    </div>
  </figure></div>;
}

export function LandingContent() {
  return <main id="public-content" className="public-main">
    <section className="public-hero public-width" aria-labelledby="public-headline">
      <div className="hero-ornament" aria-hidden="true"><span /></div>
      <div className="public-intro">
        <p className="public-kicker"><span /> Engineering memory</p>
        <h1 id="public-headline"><span className="hero-line">Your AI forgets.</span><span className="hero-line hero-line-accent">Keep what<br className="hero-break" /> you learned.</span></h1>
        <p className="hero-description">MEMORA keeps the decisions, failed approaches, and verified fixes behind your code. Give each coding session the context to build on work you’ve already done.</p>
        <div className="public-actions">
          <span className="magnetic-slot" data-magnet><Link className="public-button public-primary" to="/signup">Get started <ArrowRight size={17} /></Link></span>
          <a className="public-button public-secondary" href="#how-it-works">See how it works <ArrowDown size={15} /></a>
        </div>
      </div>
      <MemoryPreview />
    </section>
    <section id="product" className="public-section public-width product-story" aria-labelledby="product-title">
      <div data-reveal="copy"><p className="public-kicker">Between sessions</p><h2 id="product-title">The next session shouldn’t start from zero.</h2></div>
      <div className="story-copy" data-reveal="copy"><p>A fix can ship while the reasoning stays buried in an agent’s transcript. The next agent opens the repo and has to work out what was already tried.</p>
        <p><strong>Give each project a durable record.</strong> Save the outcome, the evidence, and the next step in MEMORA. Search them from a fresh session or a different coding agent.</p></div>
      <MemoryFlow />
    </section>
    <div className="public-index">
      <section id="features" className="public-section public-width index-layout" aria-labelledby="features-title">
        <div data-reveal="copy"><p className="public-kicker"><BookOpen size={15} /> The memory index</p><h2 id="features-title">What MEMORA remembers</h2>
          <p className="section-note">From a single discovery to a handoff with everything the next agent needs.</p></div>
        <dl className="memory-index" data-reveal="index">{categories.map(([name, detail]) => <div key={name}><dt>{name}</dt><dd>{detail}</dd></div>)}</dl>
      </section>
    </div>
    <section id="how-it-works" className="public-section public-width" aria-labelledby="how-title">
      <h2 id="how-title" data-reveal="copy">How it works</h2>
      <ol className="public-steps" data-reveal="steps">
        <li><h3>Connect your agent</h3><p>Set up Codex, Claude Code, Gemini CLI, or another supported client from Agent Connections.</p></li>
        <li><h3>Save project knowledge</h3><p>Choose a project and save an engineering record with the details that matter.</p></li>
        <li><h3>Recall it next session</h3><p>Search for a decision, inspect its evidence, or pick up from a handoff.</p></li>
      </ol>
      <div className="access-story" data-reveal="copy">
        <div><p className="public-kicker"><GitPullRequest size={15} /> Multi-agent engineering</p><h3>One connection. Explicit project access.</h3>
          <p>Grant an account-level connection access to the projects it should work on. Each project keeps its own memory. You can remove access to one project or revoke the connection entirely.</p></div>
        <ul><li><Check size={16} /> Project-scoped Geniffy memory</li><li><Check size={16} /> Access you grant per project</li><li><Check size={16} /> Shared context across supported clients</li></ul>
      </div>
    </section>
    <section className="public-cta" data-reveal="cta"><div className="public-width">
      <h2>Give the next session a head start.</h2><span className="magnetic-slot" data-magnet><Link className="public-button public-primary" to="/signup">Get started <ArrowRight size={17} /></Link></span>
    </div></section>
  </main>;
}
