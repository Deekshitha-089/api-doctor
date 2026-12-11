import axios from 'axios'
import type { DiagnosticReport, DiagnosticRequest } from '../types/diagnostics'

export const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || '/api'

const api = axios.create({
  baseURL: API_BASE_URL,
  headers: { 'Content-Type': 'application/json' },
  // Leaves room for the diagnostic deadline plus a bounded LLM analysis.
  timeout: 45_000,
})

export async function diagnoseRequest(payload: DiagnosticRequest): Promise<DiagnosticReport> {
  const response = await api.post<DiagnosticReport>('/diagnose', payload)
  return response.data
}

export async function checkBackendHealth(): Promise<boolean> {
  try {
    const response = await api.get<{ status?: string }>('/health', { timeout: 4000 })
    return response.data.status === 'healthy'
  } catch {
    return false
  }
}

export function getApiErrorMessage(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) return 'The request did not match the diagnostic API schema'
    if (error.code === 'ECONNABORTED') return 'The diagnostic request took too long to complete'
    if (!error.response) {
      return 'Could not reach the backend. Check that FastAPI is running and the frontend API URL is correct'
    }
    return `The backend returned HTTP ${error.response.status}`
  }
  return 'Something unexpected interrupted the diagnostic request'
}
