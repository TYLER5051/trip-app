export const itemQuantityError = 'Кількість має бути цілим числом від 1 до 1000.'

export const parseItemQuantity = value => {
  if (typeof value !== 'number' && (typeof value !== 'string' || !value.trim())) return null
  const quantity = Number(value)
  return Number.isInteger(quantity) && quantity >= 1 && quantity <= 1000 ? quantity : null
}