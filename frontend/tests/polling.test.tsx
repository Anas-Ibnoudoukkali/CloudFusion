import { act, renderHook } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { useResource } from '../src/hooks/useResource'

it('polls after a request settles, stops on terminal state and aborts on unmount', async () => {
  vi.useFakeTimers()
  try {
    let resolve!: (data: string) => void
    const firstRequest = new Promise<string>(done => { resolve = done })
    const load = vi.fn<(signal: AbortSignal) => Promise<string>>()
      .mockReturnValueOnce(firstRequest)
      .mockResolvedValueOnce('COMPLETED')
    const active = (status: string) => status === 'PENDING'
    const { result, unmount } = renderHook(() => useResource('evaluation', load, { interval: 1000, shouldPoll: active }))
    expect(result.current.loading).toBe(true)

    await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
    expect(load).toHaveBeenCalledTimes(1)
    await act(async () => { resolve('PENDING') })
    expect(result.current.data).toBe('PENDING')
    await act(async () => { await vi.advanceTimersByTimeAsync(1000) })
    expect(result.current.data).toBe('COMPLETED')
    await act(async () => { await vi.advanceTimersByTimeAsync(3000) })
    expect(load).toHaveBeenCalledTimes(2)
    const signal = load.mock.calls[0][0]
    unmount()
    expect(signal.aborted).toBe(true)
  } finally {
    vi.useRealTimers()
  }
})
