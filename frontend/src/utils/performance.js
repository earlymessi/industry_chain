import { api } from '../api/client'

export function reportPerformance(action, started, extra = {}) {
  const duration_sec = Math.max(0, performance.now() - started) / 1000
  // Reporting is independent of the business operation and never blocks the UI.
  void api.post('/api/performance/browser', { action, duration_sec, ...extra }).catch(() => {})
  return duration_sec
}
