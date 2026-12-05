import { useEffect, useId, useRef, type ReactNode } from 'react'
import { Button, ErrorNotice } from './primitives'

export function ConfirmDialog({ open, onClose, onConfirm, title, children, confirmLabel, pending, error, danger = false, blocked = false }: {
  open: boolean
  onClose: () => void
  onConfirm: () => void
  title: string
  children: ReactNode
  confirmLabel: string
  pending: boolean
  error?: unknown
  danger?: boolean
  blocked?: boolean
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const id = useId()
  useEffect(() => {
    const element = dialog.current
    if (!element) return
    if (open && !element.open) element.showModal()
    if (!open && element.open) element.close()
  }, [open])

  return <dialog ref={dialog} className="dialog" aria-labelledby={id} onCancel={event => {
    event.preventDefault()
    if (!pending) onClose()
  }}>
    <h2 id={id}>{title}</h2>
    <div className="dialog-content">{children}</div>
    {Boolean(error) && <ErrorNotice error={error} />}
    <div className="actions">
      <Button onClick={onClose} disabled={pending}>Cancel</Button>
      <Button variant={danger ? 'danger' : 'primary'} onClick={onConfirm} disabled={pending || blocked}>
        {pending ? 'Submitting…' : confirmLabel}
      </Button>
    </div>
  </dialog>
}
