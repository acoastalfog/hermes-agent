import type { ModelCapabilities, ModelSessionControls } from '@/types/hermes'

const LEGACY_EFFORTS = ['minimal', 'low', 'medium', 'high', 'xhigh']

export function sessionControls(capabilities?: ModelCapabilities): ModelSessionControls | undefined {
  return capabilities?.controls_error ? undefined : capabilities?.controls
}

export function reasoningChoices(capabilities?: ModelCapabilities): string[] {
  const policy = sessionControls(capabilities)?.reasoning

  if (!policy) {
    return capabilities?.reasoning === false ? [] : LEGACY_EFFORTS
  }

  return policy.mode === 'selectable' ? policy.allowed : []
}

export function effectiveReasoningValue(capabilities: ModelCapabilities | undefined, current = ''): string {
  const policy = sessionControls(capabilities)?.reasoning

  if (!policy) {
    return current
  }

  if (policy.mode === 'none') {
    return 'none'
  }

  if (policy.mode === 'fixed') {
    return policy.value
  }

  return policy.allowed.includes(current) ? current : policy.default
}

export function fastIsSelectable(capabilities?: ModelCapabilities): boolean {
  const policy = sessionControls(capabilities)?.fast

  return policy ? policy.mode === 'selectable' : capabilities?.fast === true
}

export function fixedReasoningLabel(capabilities?: ModelCapabilities): string | undefined {
  const policy = sessionControls(capabilities)?.reasoning

  return policy?.mode === 'fixed' ? policy.label : undefined
}

export function fixedFastLabel(capabilities?: ModelCapabilities): string | undefined {
  const policy = sessionControls(capabilities)?.fast

  return policy?.mode === 'fixed' ? policy.label : undefined
}
