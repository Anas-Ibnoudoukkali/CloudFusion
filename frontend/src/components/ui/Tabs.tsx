import { useId, useRef, type KeyboardEvent, type ReactNode } from 'react'

export function Tabs<T extends string>({ options, value, onChange, children }: {
  options: readonly { id: T; label: string }[]
  value: T
  onChange: (value: T) => void
  children: ReactNode
}) {
  const id = useId()
  const buttons = useRef<(HTMLButtonElement | null)[]>([])
  function move(event: KeyboardEvent, index: number) {
    let next: number
    if (event.key === 'ArrowRight') next = (index + 1) % options.length
    else if (event.key === 'ArrowLeft') next = (index - 1 + options.length) % options.length
    else if (event.key === 'Home') next = 0
    else if (event.key === 'End') next = options.length - 1
    else return
    event.preventDefault()
    onChange(options[next].id)
    buttons.current[next]?.focus()
  }

  return <>
    <div className="tabs" role="tablist" aria-label="Application details">
      {options.map((option, index) => <button
        key={option.id} type="button" id={`${id}-${option.id}`} role="tab" aria-selected={value === option.id}
        aria-controls={`${id}-panel`} tabIndex={value === option.id ? 0 : -1}
        ref={element => { buttons.current[index] = element }}
        onClick={() => onChange(option.id)} onKeyDown={event => move(event, index)}
      >{option.label}</button>)}
    </div>
    <div className="tab-content" id={`${id}-panel`} role="tabpanel" aria-labelledby={`${id}-${value}`} tabIndex={0}>
      {children}
    </div>
  </>
}
