// Форматування грошових сум бюджету поїздки.
// API віддає суми рядками ("1234.50") — нормалізуємо через Number.
const nf = new Intl.NumberFormat('uk-UA', {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2
})

export function formatMoney(value, currency = '₴') {
  const num = Number(value)
  if (!Number.isFinite(num)) return '—'
  return `${nf.format(num)} ${currency}`.trim()
}

export const MAX_RECORD_AMOUNT = '9999999999.99'

export function validateRecordAmount(value) {
  const input = String(value ?? '').trim()
  if (!input) return { error: 'Введіть суму.' }
  const match = /^(-?)(\d*)(?:[.,](\d+))?$/.exec(input)
  if (!match || (!match[2] && !match[3])) return { error: 'Введіть число, використовуючи кому або крапку як роздільник.' }
  const [, sign, whole, fraction = ''] = match
  const units = whole.replace(/^0+/, '') || '0'
  const significantFraction = fraction.replace(/0+$/, '')
  if (sign || (units === '0' && !significantFraction)) return { error: 'Сума має бути більшою за нуль.' }
  if (significantFraction.length > 2) return { error: 'Введіть суму без дробових копійок.' }
  if (units.length > MAX_RECORD_AMOUNT.indexOf('.')) {
    return { error: `Сума не може перевищувати ${formatMoney(MAX_RECORD_AMOUNT)}.` }
  }
  return { amount: `${units}.${significantFraction.padEnd(2, '0')}` }
}

export function decimalToCents(amount) {
  return BigInt(amount.replace('.', ''))
}

export function settlementAmount(value, maximum) {
  const { amount } = validateRecordAmount(value)
  return amount && Number(amount) <= Number(maximum) ? amount : null
}
