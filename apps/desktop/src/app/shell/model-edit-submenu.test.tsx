import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuSub,
  DropdownMenuSubTrigger
} from '@/components/ui/dropdown-menu'
import { $activeSessionId, $currentFastMode, $currentReasoningEffort } from '@/store/session'
import type { ModelCapabilities } from '@/types/hermes'

import { type FastControl, ModelEditSubmenu } from './model-edit-submenu'

// Radix calls these on open; jsdom doesn't implement them.
beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn()
  Element.prototype.hasPointerCapture = vi.fn(() => false)
  Element.prototype.releasePointerCapture = vi.fn()
})

beforeEach(() => {
  $activeSessionId.set(null)
  $currentFastMode.set(false)
  $currentReasoningEffort.set('medium')
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

// Render the submenu inside an open menu/sub so its content (switches) mounts.
function renderSubmenu(opts: {
  capabilities?: ModelCapabilities
  fastControl: FastControl
  requestGateway: () => Promise<unknown>
}) {
  return render(
    <DropdownMenu open>
      <DropdownMenuContent>
        <DropdownMenuSub open>
          <DropdownMenuSubTrigger>edit</DropdownMenuSubTrigger>
          <ModelEditSubmenu
            capabilities={opts.capabilities}
            effort="medium"
            fastControl={opts.fastControl}
            isActive
            model="m1"
            onSelectModel={vi.fn()}
            provider="p1"
            requestGateway={opts.requestGateway as never}
          />
        </DropdownMenuSub>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

// Editing before a live session exists is draft-only; it never calls the
// gateway or persists into a later draft.
describe('ModelEditSubmenu no-session guard', () => {
  it('param fast: updates the draft but skips the gateway without a session', () => {
    const requestGateway = vi.fn().mockResolvedValue({})
    renderSubmenu({
      capabilities: { fast: true, reasoning: false },
      fastControl: { kind: 'param', on: false },
      requestGateway
    })

    fireEvent.click(screen.getByRole('switch'))

    expect($currentFastMode.get()).toBe(true)
    expect(requestGateway).not.toHaveBeenCalled()
  })

  it('reasoning: updates the draft but skips the gateway without a session', () => {
    const requestGateway = vi.fn().mockResolvedValue({})
    renderSubmenu({
      capabilities: { fast: false, reasoning: true },
      fastControl: { kind: 'none' },
      requestGateway
    })

    // Thinking starts on (medium); toggling it off routes through patchReasoning.
    fireEvent.click(screen.getByRole('switch'))

    expect($currentReasoningEffort.get()).toBe('none')
    expect(requestGateway).not.toHaveBeenCalled()
  })

  it('param fast: pushes to the gateway once a session is active', async () => {
    const requestGateway = vi.fn().mockResolvedValue({})
    $activeSessionId.set('sess1')
    renderSubmenu({
      capabilities: { fast: true, reasoning: false },
      fastControl: { kind: 'param', on: false },
      requestGateway
    })

    fireEvent.click(screen.getByRole('switch'))

    expect(requestGateway).toHaveBeenCalledWith('config.set', { key: 'fast', session_id: 'sess1', value: 'fast' })
  })

  it('structured GPT exposes only Low, Medium, High and no switches', () => {
    renderSubmenu({
      capabilities: {
        fast: false,
        reasoning: false,
        controls: {
          reasoning: { mode: 'selectable', allowed: ['low', 'medium', 'high'], default: 'high' },
          fast: { mode: 'none' }
        }
      },
      fastControl: { kind: 'none' },
      requestGateway: vi.fn().mockResolvedValue({})
    })

    expect(screen.queryByRole('switch')).toBeNull()
    expect(screen.getAllByRole('menuitemradio')).toHaveLength(3)
    expect(screen.queryByText('Minimal')).toBeNull()
    expect(screen.queryByText('Max')).toBeNull()
  })
})
