import { useRef, useState } from 'react'

export function useAction() {
  const busy = useRef(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<unknown>()

  async function run<T>(action: () => Promise<T>) {
    if (busy.current) return
    busy.current = true
    setPending(true)
    setError(undefined)
    try {
      return await action()
    } catch (failure) {
      setError(failure)
    } finally {
      busy.current = false
      setPending(false)
    }
  }

  return { run, pending, error, clearError: () => setError(undefined) }
}
