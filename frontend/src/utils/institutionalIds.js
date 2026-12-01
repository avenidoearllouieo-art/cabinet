export function isNumericInstitutionalId(value) {
  return typeof value === 'string' && value.length > 0 && !/[^0-9]/.test(value)
}