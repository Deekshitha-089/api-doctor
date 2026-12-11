import { useState } from 'react'
import { AlertTriangle, BrainCircuit, Check, ChevronRight, Clock3, Copy, FileJson, ShieldCheck } from 'lucide-react'
import type { AIAnalysis, AIAnalysisUnavailable, DiagnosticReport } from '../types/diagnostics'

interface DiagnosticResultsProps {
  report: DiagnosticReport | null
  loading: boolean
  error: string | null
}

function formatDuration(value: number | null) {
  if (value === null) return '—'
  return value < 1000 ? `${value.toFixed(value % 1 === 0 ? 0 : 1)} ms` : `${(value / 1000).toFixed(2)} s`
}

function formattedBody(body: string | null) {
  if (body === null || body.length === 0) return 'The endpoint returned an empty response body'
  try {
    return JSON.stringify(JSON.parse(body), null, 2)
  } catch {
    return body
  }
}

function ResponseDetails({ report }: { report: DiagnosticReport }) {
  const [tab, setTab] = useState<'body' | 'headers'>('body')
  const [copied, setCopied] = useState(false)
  const body = formattedBody(report.response_body)

  async function copyBody() {
    await navigator.clipboard.writeText(body)
    setCopied(true)
    window.setTimeout(() => setCopied(false), 1400)
  }

  return (
    <section className="panel response-panel" aria-label="Response details">
      <div className="tabs-row">
        <div className="tabs" role="tablist" aria-label="Response data">
          <button className={`tab ${tab === 'body' ? 'active' : ''}`} onClick={() => setTab('body')} role="tab" aria-selected={tab === 'body'}>
            <FileJson size={15} /> Body
          </button>
          <button className={`tab ${tab === 'headers' ? 'active' : ''}`} onClick={() => setTab('headers')} role="tab" aria-selected={tab === 'headers'}>
            Headers <span className="tab-count">{Object.keys(report.response_headers).length}</span>
          </button>
        </div>
        {tab === 'body' && <button className="copy-button" onClick={copyBody} type="button" aria-label="Copy response body">
          {copied ? <Check size={14} /> : <Copy size={14} />} {copied ? 'Copied' : 'Copy'}
        </button>}
      </div>
      {tab === 'body' ? (
        <pre className="code-viewer"><code>{body}</code></pre>
      ) : (
        <div className="response-headers">
          {Object.entries(report.response_headers).length === 0 ? <p className="empty-inline">No response headers were available</p> : Object.entries(report.response_headers).map(([name, value]) => (
            <div className="response-header" key={name}>
              <span className="header-name mono">{name}</span>
              <span className="header-value mono">{value}</span>
            </div>
          ))}
        </div>
      )}
      {report.body_truncated && <p className="truncated-note"><AlertTriangle size={14} /> Response body was limited by the backend safety cap</p>}
    </section>
  )
}

function AvailableAnalysis({ analysis }: { analysis: AIAnalysis }) {
  return (
    <div className="analysis-content">
      <div className="analysis-summary">
        <p>{analysis.summary}</p>
        <div className="confidence-row">
          <span>Confidence</span>
          <div className="confidence-track" aria-label={`Confidence ${Math.round(analysis.confidence * 100)} percent`}>
            <span style={{ width: `${Math.round(analysis.confidence * 100)}%` }} />
          </div>
          <strong className="mono">{Math.round(analysis.confidence * 100)}%</strong>
        </div>
      </div>
      <div className="analysis-section">
        <h4>Likely cause</h4>
        <p>{analysis.likely_cause}</p>
      </div>
      <div className="analysis-section">
        <h4>Evidence</h4>
        <ul className="evidence-list">{analysis.evidence.map((item, index) => <li key={`${item}-${index}`}><span className="evidence-marker" />{item}</li>)}</ul>
      </div>
      <div className="analysis-section">
        <h4>Recommended actions</h4>
        <ol className="recommendation-list">{analysis.recommended_actions.map((item, index) => <li key={`${item}-${index}`}><span>{String(index + 1).padStart(2, '0')}</span>{item}</li>)}</ol>
      </div>
      {analysis.limitations.length > 0 && <div className="limitations-note"><ShieldCheck size={15} /><span>{analysis.limitations.join(' ')}</span></div>}
    </div>
  )
}

function UnavailableAnalysis({ analysis }: { analysis: AIAnalysisUnavailable }) {
  return (
    <div className="analysis-unavailable">
      <div className="unavailable-icon"><BrainCircuit size={17} /></div>
      <div><h4>Analysis unavailable</h4><p>{analysis.message}</p><span className="reason-code mono">{analysis.reason.replaceAll('_', ' ')}</span></div>
    </div>
  )
}

function AnalysisPanel({ report }: { report: DiagnosticReport }) {
  const analysis = report.ai_analysis
  return (
    <section className="panel analysis-panel" aria-labelledby="analysis-title">
      <div className="panel-heading analysis-heading">
        <div className="section-ident">
          <span className="section-index">03</span>
          <div><h2 id="analysis-title">Diagnosis</h2><p>Grounded in the response evidence</p></div>
        </div>
        <span className={`analysis-state ${analysis.available ? 'is-available' : ''}`}>
          <span />{analysis.available ? 'Analysis ready' : 'Unavailable'}
        </span>
      </div>
      {analysis.available ? <AvailableAnalysis analysis={analysis} /> : <UnavailableAnalysis analysis={analysis} />}
    </section>
  )
}

export function DiagnosticResults({ report, loading, error }: DiagnosticResultsProps) {
  if (loading) {
    return (
      <div className="result-state panel" aria-live="polite">
        <span className="trace-loader" />
        <div><h2>Following the response</h2><p>Checking the endpoint, reading its response and preparing a diagnosis</p></div>
      </div>
    )
  }

  if (error) {
    return (
      <div className="result-state error-state panel" role="alert">
        <div className="state-icon error-icon"><AlertTriangle size={20} /></div>
        <div><p className="state-kicker">Request could not be completed</p><h2>Backend connection interrupted</h2><p>{error}</p><p className="state-help">Confirm the FastAPI server is running at the configured backend URL, then try again.</p></div>
      </div>
    )
  }

  if (!report) {
    return (
      <div className="empty-state panel">
        <div className="empty-visual" aria-hidden="true"><span className="trace-line" /><span className="trace-point" /><span className="trace-node node-one" /><span className="trace-node node-two" /><span className="trace-node node-three" /></div>
        <span className="empty-step">Waiting for a target</span>
        <h2>Every response leaves a trace</h2>
        <p>Enter an allowlisted endpoint to inspect its status, timing and response, then review an evidence-based diagnosis.</p>
        <div className="empty-legend"><span><i className="legend-dot" /> HTTP signal</span><ChevronRight size={14} /><span>Evidence</span><ChevronRight size={14} /><span>Diagnosis</span></div>
      </div>
    )
  }

  const success = report.classification === 'success'
  const statusLabel = report.status_code === null ? report.classification.replaceAll('_', ' ') : `HTTP ${report.status_code}`

  return (
    <div className="results-stack">
      <section className="panel overview-panel" aria-label="Response overview">
        <div className="overview-topline"><div className="section-ident"><span className="section-index">02</span><div><h2>Response</h2><p>Observed from the target endpoint</p></div></div><span className="mono response-method">{report.method}</span></div>
        <div className="response-overview">
          <div className="status-block">
            <span className={`status-light ${success ? 'good' : 'bad'}`} />
            <div><span className="metric-label">Status</span><strong className={`status-value ${success ? 'good-text' : 'bad-text'}`}>{statusLabel}</strong></div>
          </div>
          <div className="metric-divider" />
          <div className="latency-block"><Clock3 size={16} /><div><span className="metric-label">Response time</span><strong className="latency-value mono">{formatDuration(report.response_time_ms)}</strong></div></div>
          <div className="metric-divider wide-divider" />
          <div className="classification-block"><span className="metric-label">Classification</span><span className="classification-value">{report.classification.replaceAll('_', ' ')}</span></div>
        </div>
        <p className="diagnostic-message">{report.diagnostic_message}</p>
        <div className="request-target mono"><span className="target-rule" />{report.url}</div>
      </section>
      <ResponseDetails report={report} />
      <AnalysisPanel report={report} />
    </div>
  )
}
