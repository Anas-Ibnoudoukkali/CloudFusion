const dateTime = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' })
const number = new Intl.NumberFormat(undefined, { maximumFractionDigits: 3 })

export function dateLabel(value: string | null) {
  return value ? dateTime.format(new Date(value)) : '—'
}
export const numberLabel = (value: number) => number.format(value)
export const shortId = (value: string) => value.slice(0, 8)
export const repositoryName = (url: string) => url.replace(/^https:\/\/github\.com\//, '')
export const humanize = (value: string) => {
  const words = value.replace(/[_-]/g, ' ').toLowerCase()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

export function duration(start: string | null, end: string | null) {
  if (!start || !end) return '—'
  const seconds = Math.round((Date.parse(end) - Date.parse(start)) / 1000)
  if (seconds < 0 || !Number.isFinite(seconds)) return '—'
  if (seconds < 60) return `${seconds}s`
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  return hours ? `${hours}h ${minutes}m` : `${minutes}m ${seconds % 60}s`
}

export function safeHttpUrl(value: string) {
  try {
    const url = new URL(value)
    return ['https:', 'http:'].includes(url.protocol) ? url.href : undefined
  } catch {
    return undefined
  }
}
