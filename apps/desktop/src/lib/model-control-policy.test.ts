import { describe, expect, it } from 'vitest'

import {
  effectiveReasoningValue,
  fixedFastLabel,
  fastIsSelectable,
  fixedReasoningLabel,
  reasoningChoices
} from './model-control-policy'

const selectable = {
  fast: false,
  reasoning: false,
  controls: {
    reasoning: { mode: 'selectable' as const, allowed: ['low', 'medium', 'high'], default: 'high' },
    fast: { mode: 'none' as const }
  }
}

describe('structured model controls', () => {
  it('uses only declared efforts and rejects stale values via the default', () => {
    expect(reasoningChoices(selectable)).toEqual(['low', 'medium', 'high'])
    expect(effectiveReasoningValue(selectable, 'xhigh')).toBe('high')
    expect(effectiveReasoningValue(selectable, 'low')).toBe('low')
    expect(fastIsSelectable(selectable)).toBe(false)
  })

  it('renders fixed reasoning as a label with no choices', () => {
    const fixed = {
      fast: false,
      reasoning: false,
      controls: {
        reasoning: { mode: 'fixed' as const, value: 'high', label: 'Router fixed' },
        fast: { mode: 'none' as const }
      }
    }

    expect(reasoningChoices(fixed)).toEqual([])
    expect(effectiveReasoningValue(fixed, 'low')).toBe('high')
    expect(fixedReasoningLabel(fixed)).toBe('Router fixed')
  })

  it('renders fixed Fast as a label without an interactive toggle', () => {
    const fixed = {
      fast: false,
      reasoning: false,
      controls: {
        reasoning: { mode: 'none' as const },
        fast: { mode: 'fixed' as const, value: false, label: 'Standard latency' }
      }
    }

    expect(fastIsSelectable(fixed)).toBe(false)
    expect(fixedFastLabel(fixed)).toBe('Standard latency')
  })
})
