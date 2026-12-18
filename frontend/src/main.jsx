import React from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';

const API = import.meta.env.VITE_API_URL || 'http://localhost:8000';
const languageNames = { en: 'English', hi: 'Hindi', te: 'Telugu', ta: 'Tamil', unknown: 'Unknown' };

async function api(path, options) {
  const response = await fetch(`${API}${path}`, options);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `Request failed (${response.status})`);
  return body;
}


function VoiceControls({ result }) {
  const [muted, setMuted] = React.useState(false);
  const [speaking, setSpeaking] = React.useState('');

  const speak = (message, language, speaker) => {
    if (!message || !window.speechSynthesis) return;

    window.speechSynthesis.cancel();
    setSpeaking('');

    if (muted) return;

    const languageCodes = {
      en: 'en-IN',
      hi: 'hi-IN',
      te: 'te-IN',
      ta: 'ta-IN'
    };

    const utterance = new SpeechSynthesisUtterance(message);
    utterance.lang = languageCodes[language] || 'en-IN';

    const voices = window.speechSynthesis.getVoices();
    const matching = voices.filter(voice =>
      voice.lang.toLowerCase().startsWith(utterance.lang.slice(0, 2))
    );

    if (matching.length) {
      const preferred = speaker === 'tom' ? 0 : matching.length - 1;
      utterance.voice = matching[preferred];
    }

    utterance.pitch = speaker === 'tom' ? 0.85 : 1.2;
    utterance.rate = speaker === 'tom' ? 0.92 : 1.05;

    utterance.onstart = () => setSpeaking(speaker);
    utterance.onend = () => setSpeaking('');
    utterance.onerror = () => setSpeaking('');

    window.speechSynthesis.speak(utterance);
  };

  React.useEffect(() => {
    return () => window.speechSynthesis?.cancel();
  }, []);

  const analysisText = [
    result.analysis?.insight,
    ...(result.analysis?.issues || []).map(issue =>
      `${issue.title}. ${issue.evidence || ''}`
    )
  ].filter(Boolean).join('. ');

  // These fields must be populated by the backend with actual BAND messages.
  const collaboration = result.collaboration || {};
  const tomResponse = collaboration.tom_response;
  const jerryResponse = collaboration.jerry_response;

  return (
    <div className="voice-controls">
      <h3>Voice playback</h3>

      <button className="ghost" onClick={() =>
        speak(result.original_text,
          result.detected_language || result.response_language, 'tom')
      }>
        🔊 Play customer feedback
      </button>

      <button className="ghost" disabled={!analysisText}
        onClick={() => speak(analysisText, 'en', 'jerry')}>
        🔊 Play analysis
      </button>

      <div className="agent-voice-controls">
        <h4>Tom & Jerry — Agent voices</h4>

        <button className="ghost" disabled={!tomResponse}
          onClick={() => speak(tomResponse, 'en', 'tom')}>
          🔊 Tom: Speak findings
        </button>

        <button className="ghost" disabled={!jerryResponse}
          onClick={() => speak(jerryResponse, 'en', 'jerry')}>
          🔊 Jerry: Speak independent review
        </button>

        {!tomResponse && !jerryResponse &&
          <p className="muted">
            Waiting for actual BAND responses from Tom and Jerry.
          </p>
        }

        {tomResponse && !jerryResponse &&
          <p className="muted">Tom's response received. Waiting for Jerry.</p>
        }
      </div>

      <button className="ghost" onClick={() => {
        window.speechSynthesis.cancel();
        setSpeaking('');
        setMuted(previous => !previous);
      }}>
        {muted ? 'Unmute' : 'Mute'}
      </button>

      <button className="ghost" onClick={() => {
        window.speechSynthesis.cancel();
        setSpeaking('');
      }}>
        Stop speaking
      </button>

      {speaking &&
        <p className="muted">
          Speaking: {speaking === 'tom' ? 'Tom' :
            speaking === 'jerry' ? 'Jerry' : speaking}
        </p>
      }
    </div>
  );
}


function MemoryState({ result }) {
  const statusText = (status) => (status || 'not available').replaceAll('_', ' ');
  return <section className="card result" aria-labelledby="analysis-title">
    <VoiceControls result={result} />
    <div className="section-heading"><div><span className="eyebrow">LATEST SUBMISSION</span><h2 id="analysis-title">Feedback analysis</h2></div><span className="pill">{statusText(result.status)}</span></div>
    <div className="status-grid">
      <div><small>Analysis</small><b>{statusText(result.analysis_status)} · {result.analysis_provider || 'unknown provider'}</b></div>
      <div><small>Hindsight recall</small><b>{statusText(result.memory_recall_status)}</b></div>
      <div><small>Hindsight retention</small><b>{statusText(result.memory_retain_status)}</b></div>
      <div><small>Supplied to Groq</small><b>{result.memory_supplied_to_groq ? 'Yes' : 'No'}</b></div>
      <div><small>Historical memory used</small><b>{result.memory_used && result.memory_references?.length ? 'Yes, cited reference(s) below' : 'No confirmed influence'}</b></div>
    </div>
    {['retry_pending', 'partial', 'failed_permanent'].includes(result.status) && <button className="ghost" onClick={async () => { try { const next = await api(`/api/feedback/${result.id}/retry`, { method: 'POST' }); window.dispatchEvent(new CustomEvent('feedback-retry', { detail: next })); } catch (e) { window.dispatchEvent(new CustomEvent('app-error', { detail: e.message })); } }}>Retry pending work</button>}
    <h3>Original feedback · {languageNames[result.detected_language] || 'Language pending'} detected</h3>
    <blockquote className="original-text">{result.original_text}</blockquote>
    <p className="muted">Response language: {languageNames[result.response_language] || result.response_language || 'not recorded'} · Detection confidence: {result.analysis?.language_confidence || 'not established'}</p>
    {result.analysis ? <>
      <div className="canonical"><small>Canonical issue summary (English retrieval context)</small><b>{result.canonical_issue || 'Unavailable'}</b></div>
      <p className="insight">{result.analysis.insight}</p>
      <div className="chips"><span>Sentiment: {result.analysis.sentiment || 'unknown'}</span>{(result.analysis.topics || []).map((topic) => <span key={topic}>{topic}</span>)}</div>
      <h3>Detected issues</h3>
      {(result.analysis.issues || []).map((issue, index) => <article className="issue" key={`${issue.title}-${index}`}>
        <div className="issuehead"><b>{issue.title}</b><span>{issue.severity || 'unknown'} severity</span></div>
        {issue.canonical_issue && <p className="muted">Canonical issue: {issue.canonical_issue}</p>}
        <p>Evidence: {issue.evidence}</p>
        <p className="muted">Historical classification: {issue.historical_classification || 'not assessed'}{issue.historical_explanation ? ` · ${issue.historical_explanation}` : ''}</p>
      </article>)}
      {result.analysis.historical_assessment && <article className="memory"><b>Historical assessment: {result.analysis.historical_assessment.classification}</b><p>{result.analysis.historical_assessment.explanation}</p></article>}
    </> : <p className="muted">Analysis is not available yet.</p>}
    <h3>Hindsight memories</h3>
    {result.memory_references?.length ? result.memory_references.map((memory) => <article className="memory" key={memory.memory_id}>
      <div className="issuehead"><b>Memory ID: {memory.memory_id}</b><span>{memory.type || 'Hindsight result'}</span></div>
      <p className="original-text">{memory.text}</p><small>{memory.explanation}</small>
    </article>) : result.memory_recall_status === 'succeeded' ? <p className="empty-state">No relevant memories found. Hindsight completed recall and returned zero references.</p>
      : ['retry_pending', 'not_attempted', 'queued', 'running', 'pending'].includes(result.memory_recall_status) ? <p className="empty-state">Recall is pending. No empty-result conclusion can be made yet.</p>
        : result.memory_recall_status === 'unavailable' ? <p className="empty-state">Hindsight is unavailable; memory recall has not completed.</p>
          : result.memory_recall_status === 'failed_permanent' ? <p className="empty-state">Hindsight recall failed after retries. No empty-result conclusion can be made.</p>
            : <p className="empty-state">Recall status is not available.</p>}
    <h3>Issue groups for this feedback</h3>
    {result.issue_groups?.length ? <div className="chips">{result.issue_groups.map((group) => <span key={group.id}>{group.title} · {group.recurrence_count} reports · {group.matching_mode}</span>)}</div> : <p className="muted">No issue group has been assigned.</p>}
  </section>;
}

function App() {
  const [text, setText] = React.useState('');
  const [language, setLanguage] = React.useState('en');
  const [result, setResult] = React.useState(null);
  const [issues, setIssues] = React.useState([]);
  const [emerging, setEmerging] = React.useState(null);
  const [releases, setReleases] = React.useState([]);
  const [releaseName, setReleaseName] = React.useState('');
  const [releaseDate, setReleaseDate] = React.useState('');
  const [releaseResult, setReleaseResult] = React.useState(null);
  const [agents, setAgents] = React.useState(null);
  const [health, setHealth] = React.useState(null);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState('');

  const refresh = React.useCallback(async () => {
    try {
      const [h, i, e, r, a] = await Promise.all([
        api('/api/health'), api('/api/issues'), api('/api/issues/emerging'), api('/api/releases'), api('/api/agents/verification'),
      ]);
      setHealth(h); setIssues(i); setEmerging(e); setReleases(r); setAgents(a); setError('');
    } catch (err) { setError(`Dashboard refresh failed: ${err.message}`); }
  }, []);

  React.useEffect(() => {
    refresh();
    const retry = (event) => setResult(event.detail);
    const appError = (event) => setError(event.detail);
    window.addEventListener('feedback-retry', retry);
    window.addEventListener('app-error', appError);
    return () => { window.removeEventListener('feedback-retry', retry); window.removeEventListener('app-error', appError); };
  }, [refresh]);

  async function submit(event) {
    event.preventDefault(); setBusy(true); setError('');
    try {
      const next = await api('/api/feedback', { method: 'POST', headers: { 'Content-Type': 'application/json', 'Idempotency-Key': crypto.randomUUID() }, body: JSON.stringify({ text, response_language: language }) });
      setResult(next); setText(''); await refresh();
    } catch (err) { setError(`Submission failed: ${err.message}`); }
    finally { setBusy(false); }
  }

  async function createRelease(event) {
    event.preventDefault(); setError('');
    try {
      const release = await api('/api/releases', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: releaseName, effective_at: new Date(releaseDate).toISOString(), description: '' }) });
      setReleaseName(''); setReleaseDate(''); setReleaseResult(null); await refresh();
      const impact = await api(`/api/releases/${release.id}/impact`); setReleaseResult(impact);
    } catch (err) { setError(`Release comparison failed: ${err.message}`); }
  }

  async function showRelease(id) {
    try { setReleaseResult(await api(`/api/releases/${id}/impact`)); } catch (err) { setError(err.message); }
  }

  return <main>
    <header><div><span className="eyebrow">CUSTOMER SIGNALS · HACKATHON DEMO</span><h1>EchoTrace</h1><p>Understand feedback in context, across languages and over time.</p></div><button className="ghost" onClick={refresh}>Refresh dashboard</button></header>
    <section className="status"><div className="section-heading"><b>Integration status</b><span className="muted">SQLite remains the source of truth for app records</span></div>
      {health ? <div className="chips">{Object.entries(health.integrations || {}).map(([name, value]) => <span key={name} className={value === 'configured' ? 'live' : 'blocked'}>{name}: {value.replaceAll('_', ' ')}</span>)}</div> : <span>Checking provider configuration…</span>}
      <small>Provider credentials are read by the backend only. Offline analysis is labeled and never presented as a live provider result.</small>
    </section>
    {error && <div className="error" role="alert">{error}</div>}
    <div className="grid">
      <section className="card"><span className="eyebrow">PRESERVE THE SOURCE</span><h2>Analyze feedback</h2><form onSubmit={submit}>
        <label htmlFor="feedback">Original customer message</label><textarea id="feedback" value={text} onChange={(event) => setText(event.target.value)} placeholder="Paste the customer's original feedback…" required minLength="2" maxLength="12000" />
        <div className="formrow"><label>Response language<select value={language} onChange={(event) => setLanguage(event.target.value)}><option value="en">English</option><option value="hi">Hindi</option><option value="te">Telugu</option><option value="ta">Tamil</option></select></label><button disabled={busy || text.trim().length < 2}>{busy ? 'Analyzing…' : 'Analyze feedback'}</button></div>
      </form><small>The original text is stored unchanged. Language detection is reported separately.</small></section>
      <section className="card"><div className="section-heading"><div><span className="eyebrow">SEMANTIC GROUPS</span><h2>Issue recurrence & priority</h2></div><span className="pill">{issues.length} groups</span></div>
        {issues.length ? issues.map((issue) => <article className="issue" key={issue.id}><div className="issuehead"><b>{issue.title}</b><span>{issue.frequency} feedback reports</span></div><p>{issue.explanation}</p><div className="chips"><span>{issue.recurring ? 'Recurring in feedback' : 'Single report so far'}</span><span>{issue.severity} severity</span><span>Priority {issue.priority_score}</span></div><p className="muted">{issue.priority_explanation}</p>
          {issue.historical_patterns?.length > 0 && <details><summary>Daily report counts</summary><p>{issue.historical_patterns.map((day) => `${day.day}: ${day.count}`).join(' · ')}</p></details>}
          {issue.examples?.length > 0 && <details><summary>Evidence ({issue.examples.length} feedback reports)</summary>{issue.examples.map((example) => <blockquote key={example.id} className="original-text">{example.original_text}<small>{example.created_at} · {example.rationale}</small></blockquote>)}</details>}
        </article>) : <p className="empty-state">No analyzed feedback groups yet.</p>}
      </section>
    </div>
    {result && <MemoryState result={result} />}
    <div className="grid lower-grid">
      <section className="card"><span className="eyebrow">RECENT VS BASELINE</span><h2>Emerging issues</h2>
        {emerging?.status === 'insufficient_history' && <p className="empty-state">Insufficient history for the comparison window. Emerging issues will appear only when the baseline is available and at least three recent reports support a signal.</p>}
        {emerging?.status === 'sufficient_history' && (emerging.emerging_issues.length ? emerging.emerging_issues.map((item) => <article className="issue" key={item.issue_id}><div className="issuehead"><b>{item.title}</b><span>{item.classification.replaceAll('_', ' ')} · score {item.signal_score}</span></div><p>{item.explanation}</p><small>{item.severity} severity · Recent and baseline volumes count feedback reports, not unique customers. Observational signal only.</small></article>) : <p className="empty-state">No emerging issue meets the evidence threshold: at least three recent reports and a newly appearing pattern or meaningful increase.</p>)}
      </section>
      <section className="card"><span className="eyebrow">OBSERVATIONAL COMPARISON</span><h2>Release impact</h2><form className="release-form" onSubmit={createRelease}><label>Release or change name<input value={releaseName} onChange={(event) => setReleaseName(event.target.value)} required /></label><label>Effective date and time<input type="datetime-local" value={releaseDate} onChange={(event) => setReleaseDate(event.target.value)} required /></label><button disabled={!releaseName || !releaseDate}>Compare before & after</button></form>
        {releases.length > 0 && <label>Saved comparisons<select defaultValue="" onChange={(event) => event.target.value && showRelease(event.target.value)}><option value="">Choose a release</option>{releases.map((release) => <option value={release.id} key={release.id}>{release.name} · {release.effective_at}</option>)}</select></label>}
        {releaseResult && <article className="memory"><b>{releaseResult.release.name}</b><p>{releaseResult.note}</p><div className="chips">{releaseResult.periods.map((period) => <span key={period.period}>{period.period}: {period.count} reports · {Object.entries(period.sentiment_counts).map(([sentiment, count]) => `${sentiment} ${count}`).join(', ')}</span>)}</div></article>}
      </section>
    </div>
    <section className="card agent-card"><span className="eyebrow">CROSS-AGENT VERIFICATION</span><h2>BAND Tom & Jerry</h2><p><b>Status: {agents?.status || 'checking'}</b></p><p>{agents?.reason || 'Checking whether real BAND agents are configured.'}</p><small>No agent activity or verification is shown unless real BAND agents return it. Manual setup: register/connect two BAND agents through the official account onboarding, configure their runtime identities and credentials in the backend environment, then integrate their live message/response workflow.</small></section>
    <footer>SQLite stores the original feedback, analysis, and issue counts. Hindsight provides long-term memory; only actual returned memory IDs cited by Groq count as historical influence. Unique customer identifiers are not collected.</footer>
  </main>;
}

createRoot(document.getElementById('root')).render(<App />);
