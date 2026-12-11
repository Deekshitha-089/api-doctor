import { useState } from 'react'
import { Braces, ChevronDown, CircleHelp, Plus, Send, Trash2 } from 'lucide-react'

interface HeaderRow {
  id: number
  name: string
  value: string
  enabled: boolean
}

interface RequestBuilderProps {
  url: string
  onUrlChange: (value: string) => void
  busy: boolean
  onSubmit: (headers: Record<string, string>) => void
}

const initialHeaders: HeaderRow[] = [
  { id: 1, name: 'Accept', value: 'application/json', enabled: true },
]

export function RequestBuilder({ url, onUrlChange, busy, onSubmit }: RequestBuilderProps) {
  const [headers, setHeaders] = useState(initialHeaders)
  const [body, setBody] = useState('')

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const activeHeaders = headers.reduce<Record<string, string>>((result, header) => {
      if (header.enabled && header.name.trim()) result[header.name.trim()] = header.value
      return result
    }, {})
    onSubmit(activeHeaders)
  }

  function updateHeader(id: number, key: 'name' | 'value', value: string) {
    setHeaders((current) => current.map((header) => header.id === id ? { ...header, [key]: value } : header))
  }

  function addHeader() {
    setHeaders((current) => [...current, { id: Date.now(), name: '', value: '', enabled: true }])
  }

  function removeHeader(id: number) {
    setHeaders((current) => current.filter((header) => header.id !== id))
  }

  return (
    <section className="panel request-panel" aria-labelledby="request-title">
      <div className="panel-heading">
        <div className="section-ident">
          <span className="section-index">01</span>
          <div>
            <h2 id="request-title">Request</h2>
            <p>Configure the endpoint to inspect</p>
          </div>
        </div>
        <span className="method-note"><span className="method-dot" /> GET only</span>
      </div>

      <form onSubmit={submit}>
        <label className="field-label" htmlFor="request-url">Target URL</label>
        <div className="url-row">
          <label className="method-select-wrap" aria-label="HTTP method">
            <select className="method-select" value="GET" disabled>
              <option value="GET">GET</option>
            </select>
            <ChevronDown className="method-chevron" size={14} strokeWidth={1.8} />
          </label>
          <input
            id="request-url"
            className="url-input mono"
            type="url"
            value={url}
            onChange={(event) => onUrlChange(event.target.value)}
            placeholder="https://jsonplaceholder.typicode.com/posts/1"
            autoComplete="url"
            required
          />
        </div>
        <p className="field-hint">HTTPS test endpoints only: httpbin.org and jsonplaceholder.typicode.com</p>

        <div className="subsection-heading">
          <div>
            <label className="field-label" htmlFor="headers-first">Headers</label>
            <p className="field-hint">Optional request metadata</p>
          </div>
          <button className="quiet-button" type="button" onClick={addHeader} aria-label="Add header">
            <Plus size={15} /> Add header
          </button>
        </div>
        <div className="headers-editor">
          {headers.length === 0 ? <p className="empty-inline">No request headers added</p> : headers.map((header, index) => (
            <div className="header-row" key={header.id}>
              <input
                className="header-toggle"
                type="checkbox"
                checked={header.enabled}
                onChange={(event) => setHeaders((current) => current.map((item) => item.id === header.id ? { ...item, enabled: event.target.checked } : item))}
                aria-label={`Enable header ${index + 1}`}
              />
              <input
                id={index === 0 ? 'headers-first' : undefined}
                className="header-input mono"
                value={header.name}
                onChange={(event) => updateHeader(header.id, 'name', event.target.value)}
                placeholder="Header name"
                aria-label={`Header ${index + 1} name`}
              />
              <input
                className="header-input mono"
                value={header.value}
                onChange={(event) => updateHeader(header.id, 'value', event.target.value)}
                placeholder="Value"
                aria-label={`Header ${index + 1} value`}
              />
              <button className="icon-button remove-header" type="button" onClick={() => removeHeader(header.id)} aria-label={`Remove header ${index + 1}`}>
                <Trash2 size={15} />
              </button>
            </div>
          ))}
        </div>
        <p className="security-note"><CircleHelp size={14} /> Credential headers are filtered before the target request</p>

        <div className="subsection-heading body-heading">
          <div>
            <label className="field-label" htmlFor="request-body">Request body</label>
            <p className="field-hint">Not sent by the current diagnostic API</p>
          </div>
          <span className="body-type"><Braces size={14} /> JSON</span>
        </div>
        <textarea
          id="request-body"
          className="body-editor mono"
          value={body}
          onChange={(event) => setBody(event.target.value)}
          placeholder={'{\n  "key": "value"\n}'}
          rows={4}
        />
        <p className="body-warning">The backend currently accepts GET requests without a body. This editor will activate when body support is added.</p>

        <button className="send-button" type="submit" disabled={busy || !url.trim()}>
          <span>{busy ? 'Running diagnostic' : 'Run diagnostic'}</span>
          {busy ? <span className="loading-mark" aria-hidden="true" /> : <Send size={16} strokeWidth={1.8} />}
        </button>
      </form>
    </section>
  )
}
