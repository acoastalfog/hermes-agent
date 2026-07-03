import { beforeEach, describe, expect, it } from 'vitest'

import {
  $currentFastMode,
  $currentModel,
  $currentProvider,
  $currentReasoningEffort,
  resetSessionControlsToProfileDefaults,
  setCurrentFastMode,
  setCurrentModel,
  setCurrentProvider,
  setCurrentReasoningEffort,
  setProfileSessionDefaults
} from './session'

describe('fresh draft session defaults', () => {
  beforeEach(() => {
    setProfileSessionDefaults({ effort: 'high', fast: false, model: 'gpt-5.5', provider: 'helix-gpt-5.5' })
  })

  it('clears the prior session choice and restores the profile truth', () => {
    setCurrentModel('other')
    setCurrentProvider('other-provider')
    setCurrentReasoningEffort('low')
    setCurrentFastMode(true)

    resetSessionControlsToProfileDefaults()

    expect($currentModel.get()).toBe('gpt-5.5')
    expect($currentProvider.get()).toBe('helix-gpt-5.5')
    expect($currentReasoningEffort.get()).toBe('high')
    expect($currentFastMode.get()).toBe(false)
  })
})
