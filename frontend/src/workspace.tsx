import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react'
import { Download, FileText } from 'lucide-react'
import { download, get, send, type Addendum, type Approval, type Block, type Citation, type Document, type Draft, type Health, type Issue, type Outcome, type Requirement, type Run, type Submission, type Validation, type WorkItem, type Workspace } from './api'
import { Dialog, Empty, ErrorPanel, IconAction, Loading, dateTime, human, useActions, useLoad } from './ui'

export function loadWorkspace(base: string, signal: AbortSignal) {
  return Promise.all([
    get<Workspace>(base, signal), get<Document[]>(`${base}/documents`, signal), get<Run[]>(`${base}/runs`, signal),
    get<Requirement[]>(`${base}/requirements`, signal), get<Issue[]>(`${base}/issues`, signal), get<Draft[]>(`${base}/drafts`, signal),
    get<WorkItem[]>(`${base}/work/task`, signal), get<WorkItem[]>(`${base}/work/clarification`, signal),
    get<Validation>(`${base}/validation`, signal), get<Approval[]>(`${base}/approvals`, signal),
    get<Addendum[]>(`${base}/history/addendum`, signal), get<Submission[]>(`${base}/history/submission`, signal),
    get<Outcome[]>(`${base}/history/outcome`, signal),
  ]).then(([workspace, documents, runs, requirements, issues, drafts, tasks, clarifications, validation, approvals, addenda, submissions, outcomes]) => ({
    workspace, documents, runs, requirements, issues, drafts, tasks, clarifications, validation, approvals, addenda, submissions, outcomes,
  }))
}

export type WorkspaceData = Awaited<ReturnType<typeof loadWorkspace>>
type EvidenceRef = { block_id: string; quote?: string; start?: number; end?: number }
type WorkspaceContext = WorkspaceData & {
  base: string; health?: Health; reload: () => Promise<void>; source: (reference: EvidenceRef) => void;
  docName: (id: string) => string; requirementName: (id: string) => string
}
const Context = createContext<WorkspaceContext | null>(null)
export function useWorkspace() {
  const context = useContext(Context)
  if (!context) throw new Error('Workspace context missing')
  return context
}

export function WorkspaceProvider({ data, base, health, reload, children }: { data: WorkspaceData; base: string; health?: Health; reload: () => Promise<void>; children: ReactNode }) {
  const [evidence, setEvidence] = useState<EvidenceRef>()
  const docName = (id: string) => data.documents.find((doc) => doc.id === id)?.name ?? id
  const requirementName = (id: string) => data.requirements.find((item) => item.id === id)?.statement ?? id
  return <Context.Provider value={{ ...data, base, health, reload, source: setEvidence, docName, requirementName }}>
    {children}
    {evidence && <EvidenceDialog key={evidence.block_id} evidence={evidence} close={() => setEvidence(undefined)} />}
  </Context.Provider>
}

export function useSave() {
  const { base, reload } = useWorkspace()
  const { run } = useActions()
  return <T,>(path: string, body: unknown, label: string, notice: string | ((data: T) => string), done?: (data: T) => void, method = 'POST') =>
    run(label, () => send<T>(`${base}${path}`, body, method), async (value) => { await reload(); done?.(value) }, notice)
}

export function useExtractionRuns() {
  const { runs, base, reload } = useWorkspace()
  const [liveRuns, setLiveRuns] = useState<Run[]>()
  const displayedRuns = liveRuns ?? runs
  const active = displayedRuns.some((run) => run.status === 'queued' || run.status === 'running')

  useEffect(() => {
    if (!active) return
    const controller = new AbortController()
    let checking = false
    const timer = window.setInterval(() => {
      if (checking) return
      checking = true
      void get<Run[]>(`${base}/runs`, controller.signal).then((rows) => {
        if (controller.signal.aborted) return
        setLiveRuns(rows)
        if (!rows.some((row) => row.status === 'queued' || row.status === 'running')) {
          void reload().then(() => setLiveRuns(undefined))
        }
      }).catch(() => { /* Keep the last confirmed activity during a connection interruption. */ }).finally(() => { checking = false })
    }, 1800)
    return () => { window.clearInterval(timer); controller.abort() }
  }, [base, active, reload])

  return { runs: displayedRuns, active, clearLiveRuns: () => setLiveRuns(undefined) }
}

export function Cite({ citations }: { citations: Citation[] }) {
  const { source, docName } = useWorkspace()
  return <ul className="citations">{citations.map((citation, index) => <li key={`${citation.block_id}-${index}`}>
    <button className="citation" onClick={() => source(citation)}><FileText size={17} /><span><strong>{docName(citation.document_id)} · {citation.locator}</strong><q>{citation.original_quote ?? citation.quote}</q></span></button>
  </li>)}</ul>
}

export function Original({ document: file }: { document: Document }) {
  const { base } = useWorkspace()
  const { run, pending } = useActions()
  return <IconAction icon={Download} label="Download original" disabled={Boolean(pending)} onClick={() => void run('Downloading original…', () => download(`${base}/documents/${file.id}/original`, file.name))} />
}

function highlighted(text: string, {quote, start, end}: EvidenceRef) {
  if (!quote) return text
  if (start !== undefined && end !== undefined && start >= 0 && end > start) {
    const points = Array.from(text)
    const snippet = points.slice(start, end).join('')
    if (end <= points.length && snippet.trim().replace(/\s+/gu, ' ') === quote.trim().replace(/\s+/gu, ' ')) {
      return <>{points.slice(0, start).join('')}<mark>{snippet}</mark>{points.slice(end).join('')}</>
    }
  }
  const pattern = quote.trim().split(/\s+/).map((word) => word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s+')
  const match = pattern && new RegExp(pattern, 'u').exec(text)
  if (!match) return text
  return <>{text.slice(0, match.index)}<mark>{match[0]}</mark>{text.slice(match.index + match[0].length)}</>
}

function EvidenceDialog({ evidence, close }: { evidence: EvidenceRef; close: () => void }) {
  const { base, documents } = useWorkspace()
  const loader = useCallback((signal: AbortSignal) => get<Block>(`${base}/evidence/${evidence.block_id}`, signal), [base, evidence.block_id])
  const result = useLoad(loader)
  const file = documents.find((item) => item.id === result.value?.document_id)
  const b = result.value
  return <Dialog title="Source evidence" onClose={close} wide>
    {result.error ? <ErrorPanel error={result.error} retry={result.reload} /> : !b ? <Loading>Loading source evidence…</Loading> : <>
      <div className="item-head"><div><h3>{file?.name ?? 'Source document'}</h3><p className="muted">{b.locator} · {human(b.method)} · {human(b.kind)}</p></div>{file && <Original document={file} />}</div>
      {b.context && <p className="source-context">{b.context}</p>}
      <div className="source-text">{highlighted(b.text, evidence)}</div>
      {Object.keys(b.meta).length > 0 && <details className="details"><summary>Source metadata</summary><pre>{JSON.stringify(b.meta, null, 2)}</pre></details>}
      {file && <p className="meta">Uploaded {dateTime(file.created_at)}</p>}
    </>}
  </Dialog>
}

export function NoRecords({ title, children }: { title: string; children?: ReactNode }) {
  return <Empty title={title} icon={<FileText size={22} />}>{children}</Empty>
}
