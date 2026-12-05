import { useCallback, useEffect, useState } from 'react'
import { ApiError } from '../api/client'

interface ResourceState<T> {
  key: string
  data?: T
  error?: unknown
  pending: boolean
}
interface Options<T> {
  enabled?: boolean
  interval?: number
  shouldPoll?: (data: T) => boolean
}

export function useResource<T>(
  key: string,
  load: (signal: AbortSignal) => Promise<T>,
  { enabled = true, interval, shouldPoll }: Options<T> = {},
) {
  const [version, setVersion] = useState(0)
  const [state, setState] = useState<ResourceState<T>>({ key, pending: enabled })
  const refresh = useCallback(() => setVersion(value => value + 1), [])

  useEffect(() => {
    if (!enabled) return
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined

    async function fetchData() {
      setState(current => ({
        key, pending: true,
        ...(current.key === key ? { data: current.data, error: current.error } : {}),
      }))
      let again = true
      try {
        const data = await load(controller.signal)
        if (controller.signal.aborted) return
        again = shouldPoll?.(data) ?? true
        setState({ key, data, pending: false })
      } catch (error) {
        if (controller.signal.aborted) return
        again = !(error instanceof ApiError && [400, 404, 422].includes(error.status))
        setState(current => ({ ...current, key, error, pending: false }))
      }
      if (interval && again) timer = setTimeout(fetchData, interval)
    }

    void fetchData()
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [key, load, enabled, interval, shouldPoll, version])

  const current: ResourceState<T> = state.key === key && enabled ? state : { key, pending: enabled }
  return { ...current, loading: current.pending && current.data === undefined && !current.error, refresh }
}
