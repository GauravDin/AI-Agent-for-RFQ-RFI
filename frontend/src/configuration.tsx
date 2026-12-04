import { useEffect, useState } from 'react'
import { Cloud, Cpu, HardDrive, RefreshCw } from 'lucide-react'
import { get, send, type AIConfig, type LocalModel } from './api'
import { Badge, ErrorPanel, Loading, Panel, bytes, human, useActions, useLoad } from './ui'

const configuration = (signal: AbortSignal) => get<AIConfig>('/api/ai/config', signal)

function LocalModels({ models, kind, disabled, use }: {
  models: LocalModel[]; kind: 'generation' | 'embedding'; disabled: boolean; use: (model: string, kind: 'generation' | 'embedding') => void
}) {
  const Icon = kind === 'embedding' ? HardDrive : Cpu
  return <div className="record-list">{models.map((model) => <article className="record" key={model.name}>
    <div className="item-head"><div className="file-title"><span className="file-icon"><Icon size={20} /></span><div><h3>{model.label}</h3>
      <p className="meta">{model.name}{model.weight_gb !== null ? ` · ${model.weight_gb} GB download` : ''}</p></div></div>
      <button className="button secondary small" aria-label={`Use ${model.name}`} disabled={disabled || (model.active && model.installed)}
        onClick={() => use(model.name, kind)}>{model.active && model.installed ? 'In use' : 'Use'}</button></div>
    <div className="button-row"><Badge value={model.installed ? 'Installed' : 'Not installed'} />{model.active && <Badge value="active" />}
      {model.resident && <span className="meta">{model.bytes_in_vram === 0 ? 'Loaded on CPU' : model.bytes_in_vram && model.resident_size ? `${Math.round(100 * model.bytes_in_vram / model.resident_size)}% GPU resident · ${bytes(model.bytes_in_vram)} in VRAM` : 'Loaded in Ollama'}</span>}
      {model.offload && <span className="meta">Can require CPU offload on an 8 GB GPU</span>}
    </div>
  </article>)}</div>
}

function ClaudeModels({ value, busy, reload }: { value: AIConfig; busy: boolean; reload: () => Promise<void> }) {
  const [key, setKey] = useState('')
  const [consent, setConsent] = useState(false)
  const { run } = useActions()
  const connect = (model: string) => void run(`Checking ${model} access…`, () => send('/api/ai/config/claude', {
    model, ...(key.trim() ? { api_key: key.trim() } : {}), consent,
  }), async () => { setKey(''); setConsent(false); await reload() }, 'Claude model activated.')
  return <Panel title="Claude" subtitle="Use your Anthropic API key to activate a hosted generation model.">
    <div className="stack">
      <div className="notice working"><Cloud size={18} /><span>While Claude is active, AI workflows can send document excerpts and selected page images to Anthropic. API generation may incur charges. Parsing and embeddings run locally.</span></div>
      <label className="field"><span>Claude API key</span><input type="password" autoComplete="off" spellCheck={false} value={key}
        maxLength={768} disabled={busy} placeholder={value.claude.key_saved ? 'Paste a new key to replace the saved key' : 'Paste your Anthropic API key'} onChange={(event) => setKey(event.target.value)} />
        <small>{value.claude.key_saved ? 'A key is saved for this Windows account.' : 'The key is encrypted for your Windows account.'}</small></label>
      <label className="check"><input type="checkbox" checked={consent} disabled={busy} onChange={(event) => setConsent(event.target.checked)} />
        I authorize sending selected workspace content to Anthropic and understand that usage may be billed.</label>
      <div className="record-list">{value.claude.models.map((model) => <article className="record" key={model.name}>
        <div className="item-head"><div><h3>{model.label}</h3><p className="meta">{model.name}</p></div>
          <button className="button secondary small" aria-label={`Use ${model.name}`}
            disabled={busy || !consent || (!key.trim() && (!value.claude.key_saved || model.active))}
            onClick={() => connect(model.name)}>{model.active ? (key.trim() ? 'Replace key' : 'In use') : 'Use'}</button></div>
      </article>)}</div>
      {value.claude.key_saved && <div><button className="button secondary" disabled={busy}
        onClick={() => void run('Removing Claude key…', () => send('/api/ai/config/claude', undefined, 'DELETE'),
          async () => { setKey(''); setConsent(false); await reload() }, 'Claude key removed. Ollama is active.')}>Remove Claude key</button></div>}
    </div>
  </Panel>
}

export function ConfigurationPage({ refreshHealth }: { refreshHealth: () => void }) {
  const [tab, setTab] = useState<'ollama' | 'cloud'>('ollama')
  const { value, error, busy, reload } = useLoad(configuration)
  const { pending, run } = useActions()
  const op = value?.operation
  const changing = Boolean(op && ['checking', 'downloading', 'warming'].includes(op.state))
  const disabled = changing || Boolean(pending)
  const active = value?.active_model
  const embedding = value?.embedding_model
  useEffect(() => {
    const clock = window.setInterval(() => void reload(), changing ? 1400 : 8000)
    return () => clearInterval(clock)
  }, [reload, changing])
  useEffect(() => { if (active) refreshHealth() }, [active, embedding, refreshHealth])
  const useLocal = (model: string, kind: 'generation' | 'embedding') => void run(`Preparing ${model}…`,
    () => send('/api/ai/config/use', { model, kind }), reload)

  return <div className="stack">
    <div className="button-row" role="group" aria-label="Model providers">
      <button className={`button ${tab === 'ollama' ? 'primary' : 'secondary'}`} disabled={Boolean(pending)} aria-pressed={tab === 'ollama'} onClick={() => setTab('ollama')}>Ollama</button>
      <button className={`button ${tab === 'cloud' ? 'primary' : 'secondary'}`} disabled={Boolean(pending)} aria-pressed={tab === 'cloud'} onClick={() => setTab('cloud')}>Cloud Models</button>
    </div>
    {error && <ErrorPanel error={error} retry={reload} />}
    {!value && !error && <Loading>Checking model configuration…</Loading>}
    {value && <p className="meta">Active generation model <strong>{value.active_model}</strong> · Local embeddings <strong>{value.embedding_model}</strong></p>}
    {op && (tab === 'ollama' ? op.kind !== 'claude' : op.kind === 'claude') && <div className={`notice ${op.state === 'failed' ? 'error' : op.state === 'ready' ? 'success' : 'working'}`} role={op.state === 'failed' ? 'alert' : 'status'}>
      <Cpu size={17} /><span>{op.model} · {human(op.state)}{op.detail ? ` · ${human(op.detail)}` : ''}
        {op.state === 'downloading' && op.total && typeof op.completed === 'number' ? ` · ${bytes(op.completed)} of ${bytes(op.total)} for the current layer` : ''}</span>
    </div>}
    {value && (tab === 'cloud' ? <ClaudeModels value={value} busy={disabled} reload={reload} /> : <>
      <Panel title="Ollama generation models" subtitle="Use a model for extraction, issue analysis, and drafting. Ollama downloads missing models."
        action={<button className="button secondary" disabled={busy} onClick={() => void reload()}><RefreshCw size={16} /> Refresh status</button>}>
        {value.error && <ErrorPanel error={value.error} retry={reload} />}
        <LocalModels models={value.models} kind="generation" disabled={disabled || Boolean(value.error)} use={useLocal} />
      </Panel>
      <Panel title="Ollama embedding models" subtitle="Embeddings support knowledge search and draft retrieval. Re-index approved knowledge after changing models.">
        <LocalModels models={value.embedding_models} kind="embedding" disabled={disabled || Boolean(value.error)} use={useLocal} />
      </Panel>
    </>)}
  </div>
}
