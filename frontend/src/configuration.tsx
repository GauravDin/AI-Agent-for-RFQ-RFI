import { useEffect, useState } from 'react'
import { Cpu, HardDrive, RefreshCw } from 'lucide-react'
import { get, send, type AIConfig } from './api'
import { Badge, ErrorPanel, Loading, Panel, bytes, human, useActions, useLoad } from './ui'

const configuration = (signal: AbortSignal) => get<AIConfig>('/api/ai/config', signal)

export function ConfigurationPage({ refreshHealth }: { refreshHealth: () => void }) {
  const [tab, setTab] = useState<'ollama' | 'cloud'>('ollama')
  const { value, error, busy, reload } = useLoad(configuration)
  const { pending, run } = useActions()
  const op = value?.operation
  const changing = op && ['checking', 'downloading', 'warming'].includes(op.state)
  const active = value?.active_model
  useEffect(() => {
    const clock = window.setInterval(() => void reload(), changing ? 1400 : 8000)
    return () => clearInterval(clock)
  }, [reload, changing])
  useEffect(() => { if (active) refreshHealth() }, [active, refreshHealth])

  return <div className="stack">
    <div className="button-row" role="group" aria-label="Model providers">
      <button className={`button ${tab === 'ollama' ? 'primary' : 'secondary'}`} aria-pressed={tab === 'ollama'} onClick={() => setTab('ollama')}>Ollama</button>
      <button className={`button ${tab === 'cloud' ? 'primary' : 'secondary'}`} aria-pressed={tab === 'cloud'} onClick={() => setTab('cloud')}>Cloud Models</button>
    </div>
    {tab === 'cloud' ? <Panel title="Cloud Models"><p className="muted">This installation runs locally. Ollama handles extraction, issue analysis and drafting.</p></Panel> :
      <Panel title="Ollama models" subtitle="Use a model to download it if needed, warm it in Ollama and apply it to all generation workflows."
        action={<button className="button secondary" disabled={busy} onClick={() => void reload()}><RefreshCw size={16} /> Refresh status</button>}>
        {error && <ErrorPanel error={error} retry={reload} />}
        {!value && !error && <Loading>Checking installed models…</Loading>}
        {value?.error && <ErrorPanel error={value.error} retry={reload} />}
        {op && <div className={`notice ${op.state === 'failed' ? 'error' : op.state === 'ready' ? 'success' : 'working'}`} role={op.state === 'failed' ? 'alert' : 'status'}>
          <Cpu size={17} /><span>{op.model} · {human(op.state)}{op.detail ? ` · ${human(op.detail)}` : ''}
            {op.state === 'downloading' && op.total && typeof op.completed === 'number' ? ` · ${bytes(op.completed)} of ${bytes(op.total)} for the current layer` : ''}</span>
        </div>}
        {value && <><div className="record-list">{value.models.map((model) => <article className="record" key={model.name}>
          <div className="item-head"><div className="file-title"><span className="file-icon"><Cpu size={20} /></span><div><h3>{model.label}</h3>
            <p className="meta">{model.name}{model.weight_gb !== null ? ` · ${model.weight_gb} GB download` : ''}</p></div></div>
            <button className="button secondary small" aria-label={`Use ${model.name}`} disabled={Boolean(value.error || changing || pending || (model.active && model.installed))}
              onClick={() => void run(`Preparing ${model.name}…`, () => send('/api/ai/config/use', { model: model.name }), reload)}>{model.active && model.installed ? 'In use' : 'Use'}</button></div>
          <div className="button-row"><Badge value={model.installed ? 'Installed' : 'Not installed'} />{model.active && <Badge value="active" />}
            {model.resident && <span className="meta">{model.bytes_in_vram === 0 ? 'Loaded on CPU' : model.bytes_in_vram && model.resident_size ? `${Math.round(100 * model.bytes_in_vram / model.resident_size)}% GPU resident · ${bytes(model.bytes_in_vram)} in VRAM` : 'Loaded in Ollama'}</span>}
            {model.name === 'qwen3:14b' && <span className="meta">Can require CPU offload on an 8 GB GPU</span>}</div>
        </article>)}</div>
          <p className="check" style={{ marginTop: 13 }}><HardDrive size={16} /> Knowledge embeddings use {value.embedding_model}.</p></>}
      </Panel>}
  </div>
}
