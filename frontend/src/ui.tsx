import { createContext, useCallback, useContext, useEffect, useRef, useState, type FormEvent, type MouseEventHandler, type ReactNode } from 'react'
import { AlertCircle, CheckCircle2, ChevronDown, LoaderCircle, X, type LucideIcon } from 'lucide-react'

export const human = (value: string) => value.replaceAll('_', ' ').replace(/^[a-z]/, (letter) => letter.toUpperCase())
export const date = (value?: string | null) => {
  if (!value) return '—'
  const parsed = new Date(value.length === 10 ? `${value}T00:00:00` : value)
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' })
}
export const dateTime = (value?: string | null) => value ? new Date(value).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : '—'
export const localInput = (value?: string | null) => {
  if (!value) return ''
  const d = new Date(value)
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}
export const bytes = (value: number) => value >= 1048576 ? `${(value / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(value / 1024))} KB`
export const message = (error: unknown) => error instanceof Error ? error.message : 'Something went wrong. Refresh and try again.'

type IconActionProps = { label: string; icon: LucideIcon; tone?: 'primary' | 'secondary' | 'danger' } & (
  { href: string; onClick?: MouseEventHandler<HTMLAnchorElement> } |
  { href?: undefined; onClick: MouseEventHandler<HTMLButtonElement>; disabled?: boolean }
)

export function IconAction({ label, icon: Icon, tone = 'secondary', ...action }: IconActionProps) {
  const attributes = { className: `button icon-action ${tone}`, title: label, 'aria-label': label }
  const icon = <Icon size={17} aria-hidden="true" />
  return action.href !== undefined
    ? <a {...attributes} href={action.href} onClick={action.onClick}>{icon}</a>
    : <button {...attributes} type="button" onClick={action.onClick} disabled={action.disabled}>{icon}</button>
}

export function Badge({ value }: { value: string }) {
  const positive = ['accepted', 'complete', 'parsed', 'approved', 'closed', 'reviewed', 'compliant', 'won', 'active', 'ready']
  const negative = ['fail', 'failed', 'rejected', 'error', 'non_compliant', 'stale', 'revoked', 'expired', 'lost']
  const caution = ['running', 'queued', 'interrupted', 'in_progress', 'pending', 'review_required', 'manual_review_required', 'manual_review', 'partial', 'unsupported', 'confirmed']
  const tone = positive.includes(value) ? 'positive' : negative.includes(value) ? 'negative' : caution.includes(value) ? 'caution' : 'neutral'
  return <span className={`badge ${tone}`}>{human(value)}</span>
}

export function Panel({ title, subtitle, action, children }: { title?: string; subtitle?: string; action?: ReactNode; children: ReactNode }) {
  return <section className="panel">
    {(title || action) && <div className="panel-head"><div>{title && <h2>{title}</h2>}{subtitle && <p>{subtitle}</p>}</div>{action}</div>}
    {children}
  </section>
}

export function Empty({ title, children, icon }: { title: string; children?: ReactNode; icon?: ReactNode }) {
  return <div className="empty">{icon && <div className="empty-icon">{icon}</div>}<h3>{title}</h3>{children && <div className="empty-copy">{children}</div>}</div>
}

export function Loading({ children = 'Loading records…' }: { children?: ReactNode }) {
  return <div className="loading" role="status"><LoaderCircle className="animate-spin" size={19} />{children}</div>
}

export function ErrorPanel({ error, retry }: { error: string; retry?: () => void }) {
  return <div className="notice error" role="alert"><AlertCircle size={19} /><span>{error}</span>{retry && <button className="button secondary small" onClick={retry}>Retry</button>}</div>
}

export function useLoad<T>(load: (signal: AbortSignal) => Promise<T>) {
  const [value, setValue] = useState<T>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(true)
  const active = useRef<AbortController | null>(null)
  const reload = useCallback(async () => {
    active.current?.abort()
    const controller = new AbortController()
    active.current = controller
    setBusy(true)
    setError('')
    try {
      const data = await load(controller.signal)
      if (!controller.signal.aborted) setValue(data)
    } catch (err) {
      if (!controller.signal.aborted) setError(message(err))
    } finally {
      if (!controller.signal.aborted) setBusy(false)
    }
  }, [load])
  useEffect(() => {
    void reload()
    return () => active.current?.abort()
  }, [reload])
  return { value, error, busy, reload }
}

type ActionState = {
  pending: string; error: string; success: string; clear: () => void
  run: <T>(label: string, request: () => Promise<T>, success?: (value: T) => void | Promise<void>, notice?: string | ((value: T) => string)) => Promise<boolean>
}
const ActionContext = createContext<ActionState | null>(null)
export function useActions() {
  const actions = useContext(ActionContext)
  if (!actions) throw new Error('Action provider missing')
  return actions
}

export function Actions({ children }: { children: ReactNode }) {
  const [pending, setPending] = useState('')
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  const locked = useRef(false)
  const clear = () => { setError(''); setSuccess('') }
  const run: ActionState['run'] = async (label, request, onSuccess, notice) => {
    if (locked.current) return false
    locked.current = true
    clear()
    setPending(label)
    try {
      const result = await request()
      await onSuccess?.(result)
      setSuccess(typeof notice === 'function' ? notice(result) : notice ?? '')
      return true
    } catch (err) {
      setError(message(err))
      return false
    } finally {
      locked.current = false
      setPending('')
    }
  }
  return <ActionContext.Provider value={{ pending, error, success, clear, run }}>{children}</ActionContext.Provider>
}

export function ActionNotice({ inDialog = false }: { inDialog?: boolean }) {
  const { pending, error, success, clear } = useActions()
  if (pending) return <div className="notice working" role="status"><LoaderCircle size={18} className="animate-spin" />{pending}</div>
  if (error) return <ErrorPanel error={error} />
  if (success && !inDialog) return <div className="notice success" role="status"><CheckCircle2 size={18} /><span>{success}</span><button className="icon-button" aria-label="Dismiss notification" onClick={clear}><X size={16} /></button></div>
  return null
}

export function Dialog({ title, children, onClose, wide = false }: { title: string; children: ReactNode; onClose: () => void; wide?: boolean }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const { pending, clear } = useActions()
  useEffect(() => { if (dialog.current && !dialog.current.open) dialog.current.showModal() }, [])
  const close = () => { clear(); onClose() }
  return <dialog ref={dialog} className={wide ? 'dialog wide' : 'dialog'} aria-label={title} onCancel={(e) => { e.preventDefault(); if (!pending) close() }}>
    <div className="dialog-head"><h2>{title}</h2><button type="button" className="icon-button" aria-label="Close dialog" onClick={close} disabled={Boolean(pending)}><X size={20} /></button></div>
    <div className="dialog-body"><ActionNotice inDialog />{children}</div>
  </dialog>
}

type Option = string | { value: string; label: string }
type Field = {
  name: string; label: string; value?: string; options?: readonly Option[]; type?: string; required?: boolean;
  min?: number; max?: number; step?: number; maxLength?: number; minLength?: number; wide?: boolean; hint?: string
}

export function Form({ fields, onSubmit, submit, children }: { fields: Field[]; onSubmit: (values: Record<string, string>) => void; submit: string; children?: ReactNode }) {
  const { pending } = useActions()
  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    onSubmit(Object.fromEntries(new FormData(event.currentTarget)) as Record<string, string>)
  }
  return <form onSubmit={handleSubmit}>
    <fieldset disabled={Boolean(pending)}>
      <div className="form-grid">
        {fields.map((field) => <label key={field.name} className={field.wide || field.type === 'textarea' ? 'field wide-field' : 'field'}>
          <span>{field.label}{field.required && <span className="required" aria-hidden="true"> *</span>}</span>
          {field.options ? <div className="select-wrap"><select name={field.name} defaultValue={field.value} required={field.required}>
            {field.options.map((option) => typeof option === 'string' ? <option key={option} value={option}>{human(option)}</option> : <option key={option.value} value={option.value}>{option.label}</option>)}
          </select><ChevronDown size={16} aria-hidden="true" /></div>
            : field.type === 'textarea' ? <textarea name={field.name} defaultValue={field.value} minLength={field.minLength} maxLength={field.maxLength} required={field.required} />
            : <input name={field.name} type={field.type || 'text'} defaultValue={field.value} min={field.min} max={field.max} step={field.step} minLength={field.minLength} maxLength={field.maxLength} required={field.required} />}
          {field.hint && <small>{field.hint}</small>}
        </label>)}
      </div>
      {children}
      <div className="form-actions"><button className="button primary" type="submit">{submit}</button></div>
    </fieldset>
  </form>
}
