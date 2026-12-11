type NaiveTimeZone = 'utc' | 'utc+8'

function formatDateTime(
  value: string | null | undefined,
  naiveTimeZone: NaiveTimeZone,
): string {
  if (!value) return '-'

  const trimmed = value.trim()
  const hasTimeZone = /(?:Z|[+-]\d{2}:\d{2})$/i.test(trimmed)
  const isoValue = hasTimeZone
    ? trimmed
    : `${trimmed.replace(' ', 'T')}${naiveTimeZone === 'utc' ? 'Z' : '+08:00'}`
  const date = new Date(isoValue)
  if (Number.isNaN(date.getTime())) return value

  const parts = new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(date)
  const part = (type: Intl.DateTimeFormatPartTypes) =>
    parts.find((item) => item.type === type)?.value ?? ''

  return `${part('year')}-${part('month')}-${part('day')} ${part('hour')}:${part('minute')}:${part('second')}`
}

export function formatUtcDateTime(value: string | null | undefined): string {
  return formatDateTime(value, 'utc')
}

export function formatShanghaiDateTime(
  value: string | null | undefined,
): string {
  return formatDateTime(value, 'utc+8')
}
