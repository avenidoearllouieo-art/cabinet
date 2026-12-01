import { describe, expect, it } from 'vitest'
import { isNumericInstitutionalId } from './institutionalIds.js'

describe('isNumericInstitutionalId', () => {
  it('accepts ASCII digits and preserves leading zeros', () => {
    expect(isNumericInstitutionalId('00123456')).toBe(true)
  })

  it.each(['', '123\n', '123\r', '12 34', '123ABC', '12.34', '-12345', '1e10', '１２３'])('rejects %j', (value) => {
    expect(isNumericInstitutionalId(value)).toBe(false)
  })
})