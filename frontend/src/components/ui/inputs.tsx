import { ChevronDown, Search } from 'lucide-react'
import { useId, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes } from 'react'
import { providers, type Provider } from '../../api/contracts'
import { ProviderMark } from './primitives'

export function Field({ label, hint, error, ...props }:
  InputHTMLAttributes<HTMLInputElement> & { label: string; hint?: string; error?: string }) {
  const id = useId()
  const description = [hint && `${id}-hint`, error && `${id}-error`].filter(Boolean).join(' ')
  return <div className="form-field">
    <label htmlFor={id}>{label}</label>
    <input id={id} className="input font-mono" aria-invalid={Boolean(error)} aria-describedby={description || undefined} {...props} />
    {hint && <span className="field-hint" id={`${id}-hint`}>{hint}</span>}
    {error && <span className="field-error" role="alert" id={`${id}-error`}>{error}</span>}
  </div>
}

export function SelectField({ label, children, visibleLabel = false, ...props }:
  SelectHTMLAttributes<HTMLSelectElement> & { label: string; children: ReactNode; visibleLabel?: boolean }) {
  const id = useId()
  return <div className={visibleLabel ? 'form-field' : undefined}>
    <label className={visibleLabel ? undefined : 'sr-only'} htmlFor={id}>{label}</label>
    <div className="select-wrap">
      <select className="input" id={id} {...props}>{children}</select>
      <ChevronDown size={16} aria-hidden="true" />
    </div>
  </div>
}

export function SearchField({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) {
  return <label className="search-field">
    <Search size={17} aria-hidden="true" />
    <span className="sr-only">{label}</span>
    <input className="input" type="search" placeholder={label} value={value} onChange={event => onChange(event.target.value)} />
  </label>
}

export function ProviderFields({ value, onChange, options = providers, error, disabled }:
  { value: Provider[]; onChange: (value: Provider[]) => void; options?: readonly Provider[]; error?: string; disabled?: boolean }) {
  const id = useId()
  return <fieldset className="provider-fields" disabled={disabled} aria-describedby={error ? id : undefined}>
    <legend>Target providers</legend>
    <div className="provider-options">
      {options.map(provider => <label key={provider}>
        <input type="checkbox" checked={value.includes(provider)} onChange={event => (
          onChange(event.target.checked ? [...value, provider] : value.filter(item => item !== provider))
        )} aria-label={provider} />
        <ProviderMark provider={provider} />
      </label>)}
    </div>
    {error && <span className="field-error" role="alert" id={id}>{error}</span>}
  </fieldset>
}
