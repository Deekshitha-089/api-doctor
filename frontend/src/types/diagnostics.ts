export interface DiagnosticRequest {
  url: string
  method: 'GET'
  headers?: Record<string, string>
}

export interface AIAnalysis {
  available: true
  summary: string
  likely_cause: string
  evidence: string[]
  recommended_actions: string[]
  confidence: number
  limitations: string[]
}

export interface AIAnalysisUnavailable {
  available: false
  reason: string
  message: string
}

export interface DiagnosticReport {
  url: string
  method: 'GET'
  status_code: number | null
  classification: string
  response_time_ms: number | null
  response_headers: Record<string, string>
  response_body: string | null
  body_truncated: boolean
  diagnostic_message: string
  ai_analysis: AIAnalysis | AIAnalysisUnavailable
}
