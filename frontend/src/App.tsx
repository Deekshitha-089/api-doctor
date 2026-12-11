import { Navigate, Route, Routes } from 'react-router-dom'
import { DiagnosticWorkbench } from './pages/DiagnosticWorkbench'

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<DiagnosticWorkbench />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
