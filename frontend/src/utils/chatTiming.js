export function chatTimingLabel(seconds, pending = false, failed = false) {
  if (pending) return '思考中…'
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return ''
  return `${failed ? '请求未完成 · 用时' : '思考用时'} ${seconds.toFixed(2)} 秒`
}
