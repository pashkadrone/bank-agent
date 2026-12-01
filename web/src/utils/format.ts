// Форматирование сумм и названий клиентов без погрешностей float.

export function parseCents(raw: string | null | undefined): number {
  if (!raw) return 0
  const cleaned = raw.trim().replace(/\s+/g, '').replace(',', '.')
  const sign = cleaned.startsWith('-') ? -1 : 1
  const unsigned = cleaned.replace(/^[+-]/, '')
  const [intPart = '0', fracPart = ''] = unsigned.split('.')
  const whole = Number.parseInt(intPart, 10)
  const cents = Number.parseInt(fracPart.padEnd(2, '0').slice(0, 2), 10)
  if (Number.isNaN(whole) || Number.isNaN(cents)) return 0
  return sign * (whole * 100 + cents)
}

export function formatCents(totalCents: number): string {
  const sign = totalCents < 0 ? '− ' : ''
  const abs = Math.abs(totalCents)
  const whole = Math.floor(abs / 100)
  const frac = String(abs % 100).padStart(2, '0')
  const grouped = String(whole).replace(/\B(?=(\d{3})+(?!\d))/g, '\u00A0')
  return `${sign}${grouped},${frac}`
}

export function formatMoney(raw: string | null | undefined): string {
  return formatCents(parseCents(raw))
}

export function sumByCurrency(accounts: { balance: string; currency: string }[]): { currency: string; total: string }[] {
  const totals = new Map<string, number>()
  for (const acc of accounts) {
    totals.set(acc.currency, (totals.get(acc.currency) ?? 0) + parseCents(acc.balance))
  }
  return Array.from(totals.entries()).map(([currency, cents]) => ({
    currency,
    total: formatCents(cents),
  }))
}

export function shortClientName(name: string): string {
  return name.replace(/^Индивидуальный предприниматель\s+/i, 'ИП ')
}

export function last4(accountNumber: string): string {
  return accountNumber.slice(-4)
}
