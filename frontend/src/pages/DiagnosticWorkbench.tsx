import { useEffect, useState } from 'react'
import { Activity, ArrowUpRight, BookOpen, CircleDot } from 'lucide-react'
import { Link } from 'react-router-dom'
import { RequestBuilder } from '../components/RequestBuilder'
import { DiagnosticResults } from '../components/DiagnosticResults'
import { API_BASE_URL, checkBackendHealth, diagnoseRequest, getApiErrorMessage } from '../services/diagnostics'
import type { DiagnosticReport } from '../types/diagnostics'

const DEFAULT_URL = 'https://jsonplaceholder.typicode.com/posts/1'

export function DiagnosticWorkbench() {
  const [url, setUrl] = useState(DEFAULT_URL)
  const [report, setReport] = useState<DiagnosticReport | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [backendOnline, setBackendOnline] = useState<boolean | null>(null)

  useEffect(() => {
    let active = true
    checkBackendHealth().then((online) => {
      if (active) setBackendOnline(online)
    })
    return () => { active = false }
  }, [])

  async function runDiagnostic(headers: Record<string, string>) {
    setLoading(true)
    setError(null)
    setReport(null)
    try {
      const result = await diagnoseRequest({ url: url.trim(), method: 'GET', headers })
      setReport(result)
    } catch (requestError) {
      setError(getApiErrorMessage(requestError))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <Link to="/" className="brand" aria-label="API Doctor home">
          <span className="brand-mark"><Activity size={17} strokeWidth={1.8} /></span>
          <span>api<span className="brand-accent">doctor</span></span>
        </Link>
        <nav className="top-nav" aria-label="Main navigation">
          <Link to="/" className="nav-item active"><CircleDot size={14} /> Inspector</Link>
          <a href={`${API_BASE_URL.replace(/\/$/, '')}/docs`} target="_blank" rel="noreferrer" className="nav-item"><BookOpen size={14} /> API docs <ArrowUpRight size={12} /></a>
        </nav>
        <div className="topbar-right"><span className={`service-status ${backendOnline === false ? 'service-offline' : ''}`} aria-live="polite"><span />{backendOnline === null ? 'Checking API' : backendOnline ? 'API online' : 'API offline'}</span></div>
      </header>

      <main className="workspace">
        <section className="page-intro">
          <div className="intro-copy"><div className="eyebrow"><span className="eyebrow-line" /> Request inspector</div><h1>Trace the response.<br /><span>Understand the failure.</span></h1><p>Inspect an API endpoint and get a grounded read on what the response is telling you.</p></div>
          <div className="intro-aside"><span className="aside-number mono">01 <i>/</i> 01</span><p>One request<br />A clearer signal</p></div>
        </section>

        <div className="workbench-grid">
          <RequestBuilder url={url} onUrlChange={setUrl} busy={loading} onSubmit={runDiagnostic} />
          <DiagnosticResults report={report} loading={loading} error={error} />
        </div>
      </main>
      <footer className="app-footer"><span>API Doctor <i>·</i> Diagnostic workbench</span><span>HTTP facts first <i>·</i> AI analysis second</span></footer>
    </div>
  )
}
