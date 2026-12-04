import { StrictMode, useCallback, useEffect, useState, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { BookOpen, Boxes, BriefcaseBusiness, CheckCircle2, ChevronLeft, ChevronRight, ClipboardCheck, ClipboardList, Cpu, FilePenLine, Files, FolderOpen, History, LayoutDashboard, Menu, Pencil, Plus, RefreshCw, RotateCcw, Search, ShieldCheck, SquareTerminal, Trash2, X } from 'lucide-react'
import { get, sections, send, type Health, type Section, type Workspace } from './api'
import { CompliancePage, ResponsesPage } from './compliance'
import { ConfigurationPage } from './configuration'
import { DocumentsPage, KnowledgePage } from './documents'
import { AuditPage, ReviewPage, WorkPage } from './review'
import { ActionNotice, Actions, Badge, Empty, ErrorPanel, IconAction, Loading, Panel, date, useActions, useLoad } from './ui'
import { WorkspaceProvider, loadWorkspace, useWorkspace } from './workspace'
import { DeleteWorkspaceDialog, EmptyTrashDialog, WorkspaceForm } from './workspace-management'
import './styles.css'

const navigation = {
  overview: { title: 'Overview', icon: LayoutDashboard, intro: 'Workspace details and bid progress.' },
  documents: { title: 'Documents', icon: Files, intro: 'Manage source files, extraction and version changes.' },
  compliance: { title: 'Compliance', icon: ClipboardCheck, intro: 'Read requirements in plain language and record compliance decisions.' },
  knowledge: { title: 'Knowledge', icon: BookOpen, intro: 'Manage the approved sources that support AI responses.' },
  responses: { title: 'Responses', icon: FilePenLine, intro: 'Draft evidence-backed responses and review each claim.' },
  work: { title: 'Tasks & clarifications', icon: ClipboardList, intro: 'Assign follow-up work and capture answers.' },
  review: { title: 'Review & export', icon: ShieldCheck, intro: 'Check readiness, record decisions and download pilot files.' },
  audit: { title: 'Audit log', icon: History, intro: 'Trace decisions and changes to their source records.' },
} satisfies Record<Section, { title: string; icon: typeof LayoutDashboard; intro: string }>

function href(id: string, section: Section = 'overview') { return `#/${id}/${section}` }
function route() {
  const [, id, name] = window.location.hash.split('/')
  return { id: /^[a-f0-9]{32}$/i.test(id ?? '') ? id : undefined, configuration: id === 'ai', trash: id === 'trash', section: sections.includes(name as Section) ? name as Section : 'overview' as const }
}

function Shell({ id, workspace, section, health, connection, children, configuration = false }: { id?: string; workspace?: Workspace; section: Section; health?: Health; connection: 'online' | 'offline' | 'connecting'; children: ReactNode; configuration?: boolean }) {
  const [mobile, setMobile] = useState(false)
  const { pending } = useActions()
  return <div className="shell">
    <a href="#main-content" onClick={(e) => { e.preventDefault(); document.getElementById('main-content')?.focus() }} className="skip-link">Skip to content</a>
    {mobile && <button className="nav-backdrop" onClick={() => setMobile(false)} aria-label="Close navigation" />}
    <aside className={mobile ? 'sidebar mobile-open' : 'sidebar'} aria-label="Main navigation">
      <div className="brand"><a href="#/" onClick={() => setMobile(false)}><span className="brand-mark"><Boxes size={24} /></span><span>Bid Workspace<small>Procurement response</small></span></a><button className="icon-button mobile-close" aria-label="Close navigation" onClick={() => setMobile(false)}><X size={21} /></button></div>
      <nav><a className={`nav-link ${id || configuration ? '' : 'selected'}`} href="#/" aria-current={id || configuration ? undefined : 'page'} onClick={() => setMobile(false)}><FolderOpen size={19} /> Workspaces</a>
        {id && <><div className="nav-group-label">{workspace?.title ?? 'Workspace'}</div>{sections.map((key) => {
          const { title, icon: Icon } = navigation[key]
          return <a className={`nav-link ${section === key ? 'selected' : ''}`} key={key} href={href(id, key)} aria-current={section === key ? 'page' : undefined} onClick={() => setMobile(false)}><Icon size={18} /> {title}</a>
        })}</>}
      </nav>
      <div className="sidebar-footer"><a href="#/ai" className={`nav-link ${configuration ? 'selected' : ''}`} aria-current={configuration ? 'page' : undefined} onClick={() => setMobile(false)}><Cpu size={18} /> AI Configuration</a><a href="http://127.0.0.1:8000/docs" target="_blank" rel="noreferrer" className="nav-link"><SquareTerminal size={18} /> API testing</a><div className="local-label">Local single-operator pilot</div></div>
    </aside>
    <div className="stage">
      <header className="topbar">
        <div className="breadcrumbs"><button className="icon-button menu-button" aria-label="Open navigation" aria-expanded={mobile} onClick={() => setMobile(true)}><Menu size={22} /></button>
          {id ? <><a href="#/">Workspaces</a><ChevronRight size={15} /><span>{workspace?.title ?? 'Workspace'}</span></> : configuration ? <><Cpu size={17} /><span>AI Configuration</span></> : <><BriefcaseBusiness size={17} /><span>Workspaces</span></>}
        </div>
        <span className={`connection ${connection}`} title={health ? `Generation ${health.model} · Embeddings ${health.embedding}` : undefined}><span />{connection === 'online' ? 'Local API connected' : connection === 'connecting' ? 'Connecting to local API…' : 'Local API offline'}</span>
      </header>
      <main id="main-content" tabIndex={-1} className="content" aria-busy={Boolean(pending)}>{children}</main>
    </div>
  </div>
}

function Heading({ title, intro, action }: { title: string; intro: string; action?: ReactNode }) {
  return <div className="page-heading"><div><h1>{title}</h1><p>{intro}</p></div>{action}</div>
}

function Metrics({ items }: { items: { label: string; value: number; icon: typeof Files; tone?: string }[] }) {
  return <div className="metrics">{items.map(({ label, value, icon: Icon, tone = '' }) => <div className="metric" key={label}><span className={`metric-icon ${tone}`}><Icon size={20} /></span><div><strong>{value}</strong><span>{label}</span></div></div>)}</div>
}

const healthLoad = (signal: AbortSignal) => get<Health>('/health', signal)
const indexLoad = (signal: AbortSignal) => get<Workspace[]>('/api/workspaces', signal)
const trashLoad = (signal: AbortSignal) => get<Workspace[]>('/api/workspaces?deleted=true', signal)

function WorkspacesPage({ health, section, refreshHealth, trash }: { health?: Health; section: Section; refreshHealth: () => void; trash: boolean }) {
  const [query, setQuery] = useState('')
  const [create, setCreate] = useState(false)
  const [edit, setEdit] = useState<Workspace>()
  const [remove, setRemove] = useState<Workspace>()
  const [emptyTrash, setEmptyTrash] = useState<Workspace[]>()
  const { run, pending, clear } = useActions()
  const result = useLoad(trash ? trashLoad : indexLoad)
  const all = result.value ?? []
  const shown = all.filter((item) => [item.title, item.customer, item.event_type, item.owner].some((text) => text?.toLowerCase().includes(query.trim().toLowerCase())))
  const busy = result.busy || Boolean(result.error) || Boolean(pending)
  const createButton = <IconAction icon={Plus} label="New workspace" tone="primary" disabled={busy} onClick={() => setCreate(true)} />
  return <Shell section={section} health={health} connection={result.error ? 'offline' : result.value ? 'online' : 'connecting'}>
    <Heading title={trash ? 'Workspace Trash' : 'Workspaces'} intro={trash ? 'Restore workspaces or permanently empty Trash.' : 'Manage inbound RFPs, RFQs and RFIs from intake through review.'}
      action={<div className="workspace-actions">{trash ? <><a className="button secondary" href="#/" onClick={clear}><ChevronLeft size={17} /> Active workspaces</a>
        <IconAction icon={Trash2} label="Empty Trash" tone="danger" disabled={busy || !all.length} onClick={() => setEmptyTrash(all)} /></>
        : <><a className="button secondary" href="#/trash" onClick={clear}><Trash2 size={17} /> Trash</a>{createButton}</>}</div>} />
    <ActionNotice />
    {result.error && <ErrorPanel error={result.error} retry={() => { result.reload(); refreshHealth() }} />}
    {!result.value ? result.error ? null : <Loading>Loading workspaces…</Loading> : <div className="stack">
      {!trash && <Metrics items={[
        { label: 'Total workspaces', value: all.length, icon: FolderOpen }, { label: 'RFP workspaces', value: all.filter((item) => item.event_type === 'RFP').length, icon: Files, tone: 'blue' },
        { label: 'RFQ workspaces', value: all.filter((item) => item.event_type === 'RFQ').length, icon: ClipboardCheck, tone: 'teal' }, { label: 'RFI workspaces', value: all.filter((item) => item.event_type === 'RFI').length, icon: BookOpen, tone: 'purple' },
      ]} />}
      <Panel title={trash ? 'Deleted workspaces' : 'All workspaces'} action={all.length > 0 && <label className="filter-search"><Search size={17} /><input type="search" aria-label="Search workspaces" placeholder="Search workspaces" value={query} onChange={(e) => setQuery(e.target.value)} /></label>}>
        {shown.length ? <div className="table-scroll"><table><thead><tr><th scope="col">Opportunity</th><th scope="col">Type</th><th scope="col">Owner</th><th scope="col">{trash ? 'Deleted' : 'Due date'}</th><th scope="col">Status</th><th scope="col"><span className="sr-only">Workspace actions</span></th></tr></thead>
          <tbody>{shown.map((item) => <tr key={item.id}>
            <td>{trash ? <strong>{item.title}</strong> : <a className="table-link" href={href(item.id)}>{item.title}</a>}<p className="meta">{item.customer || 'Customer unspecified'}</p></td>
            <td><Badge value={item.event_type} /></td><td>{item.owner || '—'}</td><td>{date(trash ? item.deleted_at : item.due_date)}</td><td><Badge value={item.status} /></td>
            <td><div className="workspace-actions">{trash ? <IconAction icon={RotateCcw} label={`Restore ${item.title}`} disabled={busy} onClick={() => void run('Restoring workspace…',
              () => send(`/api/workspaces/${item.id}/restore?expected_revision=${item.revision ?? 1}`), result.reload, 'Workspace restored.')} />
              : <><IconAction icon={FolderOpen} label={`Open ${item.title}`} href={href(item.id)} />
                <IconAction icon={Pencil} label={`Edit ${item.title}`} disabled={busy} onClick={() => setEdit(item)} />
                <IconAction icon={Trash2} label={`Delete ${item.title}`} disabled={busy} onClick={() => setRemove(item)} /></>}</div></td>
          </tr>)}</tbody>
        </table></div> : <Empty title={all.length ? 'No matching workspaces' : trash ? 'Trash is empty' : 'Create your first workspace'} icon={trash ? <Trash2 size={26} /> : <FolderOpen size={26} />}>
          {all.length ? 'Try a different title, customer or owner.' : trash ? undefined : <div className="empty-action">{createButton}</div>}
        </Empty>}
      </Panel>
    </div>}
    {create && <WorkspaceForm close={() => setCreate(false)} saved={(workspace) => { setCreate(false); window.location.hash = href(workspace.id) }} />}
    {edit && <WorkspaceForm workspace={edit} close={() => setEdit(undefined)} saved={async () => { setEdit(undefined); await result.reload() }} />}
    {remove && <DeleteWorkspaceDialog workspace={remove} close={() => setRemove(undefined)} deleted={async () => { setRemove(undefined); await result.reload() }} />}
    {emptyTrash && <EmptyTrashDialog workspaces={emptyTrash} close={() => setEmptyTrash(undefined)} refresh={result.reload} />}
  </Shell>
}

const page = { overview: Overview, documents: DocumentsPage, compliance: CompliancePage, knowledge: KnowledgePage, responses: ResponsesPage, work: WorkPage, review: ReviewPage, audit: AuditPage }

function WorkspacePage({ id, section, health, refreshHealth }: { id: string; section: Section; health?: Health; refreshHealth: () => void }) {
  const [editing, setEditing] = useState(false)
  const [removing, setRemoving] = useState(false)
  const { pending } = useActions()
  const base = `/api/workspaces/${id}`
  const loader = useCallback((signal: AbortSignal) => loadWorkspace(base, signal), [base])
  const result = useLoad(loader)
  const SectionPage = page[section]
  const reload = () => { result.reload(); refreshHealth() }
  const workspace = result.error ? undefined : result.value?.workspace
  const busy = result.busy || Boolean(pending)
  return <Shell id={id} workspace={workspace} section={section} health={health} connection={result.error ? health ? 'online' : 'offline' : result.value ? 'online' : 'connecting'}>
    <Heading title={section === 'overview' && workspace ? workspace.title : navigation[section].title} intro={navigation[section].intro}
      action={workspace && <div className="workspace-actions">
        <button className="button secondary" onClick={reload} disabled={busy}><RefreshCw size={17} className={result.busy ? 'animate-spin' : ''} /> Refresh</button>
        {section === 'overview' && <><IconAction icon={Pencil} label="Edit workspace" onClick={() => setEditing(true)} disabled={busy} />
          <IconAction icon={Trash2} label="Delete workspace" onClick={() => setRemoving(true)} disabled={busy} /></>}
      </div>} />
    <ActionNotice />
    {result.error && <ErrorPanel error={result.error} retry={reload} />}
    {!result.value || result.error ? result.error ? <a className="button secondary" href="#/"><ChevronLeft size={17} /> All workspaces</a> : <Loading>Loading workspace…</Loading>
      : <WorkspaceProvider data={result.value} base={base} health={health} reload={result.reload}><SectionPage key={section} /></WorkspaceProvider>}
    {workspace && editing && <WorkspaceForm workspace={workspace} close={() => setEditing(false)} saved={async () => { setEditing(false); await result.reload() }} />}
    {workspace && removing && <DeleteWorkspaceDialog workspace={workspace} close={() => setRemoving(false)} deleted={() => { setRemoving(false); window.location.hash = '#/trash' }} />}
  </Shell>
}

function Overview() {
  const { workspace: item, documents, requirements, validation, tasks, clarifications, health } = useWorkspace()
  const active = requirements.filter((record) => record.active)
  const steps: { section: Section; label: string; summary: string }[] = [
    { section: 'documents', label: 'Manage bid documents', summary: `${documents.filter((file) => file.active && file.role !== 'knowledge').length} active bid sources` },
    { section: 'compliance', label: 'Review compliance', summary: `${active.filter((record) => record.review === 'pending').length} requirements pending review` },
    { section: 'work', label: 'Track open work', summary: `${[...tasks, ...clarifications].filter((record) => record.status !== 'closed').length} open tasks and clarifications` },
    { section: 'review', label: 'Review & export', summary: `${validation.manual_review_count} manual ${validation.manual_review_count === 1 ? 'check' : 'checks'}` },
  ]
  return <div className="stack">
    <Metrics items={[
      { label: 'Documents', value: documents.length, icon: Files, tone: 'blue' }, { label: 'Active requirements', value: active.length, icon: ClipboardList },
      { label: 'Accepted requirements', value: active.filter((record) => record.review === 'accepted').length, icon: CheckCircle2, tone: 'teal' }, { label: 'Blocking checks', value: validation.blocking_count, icon: ShieldCheck, tone: 'amber' },
    ]} />
    <div className="overview-grid">
      <Panel title="Bid workflow"><div className="workflow">{steps.map(({ section, label, summary }) => {
        const Icon = navigation[section].icon
        return <a className="workflow-link" key={section} href={href(item.id, section)}><span className="workflow-icon"><Icon size={19} /></span><span><strong>{label}</strong><small>{summary}</small></span><ChevronRight size={17} aria-hidden="true" /></a>
      })}</div></Panel>
      <Panel title="Opportunity details" action={<Badge value={item.status} />}><dl className="metadata">
        {[[ 'Event type', item.event_type ], ['Customer', item.customer], ['Owner', item.owner], ['Business unit', item.business_unit], ['Region', item.region], ['Currency', item.currency], ['Confidentiality', item.confidentiality], ['Due date', date(item.due_date)], ['Created', date(item.created_at)]].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value || '—'}</dd></div>)}
      </dl></Panel>
    </div>
    {health && <Panel title="AI configuration"><dl className="metadata two"><div><dt>Generation model</dt><dd>{health.model}</dd></div><div><dt>Local embedding model</dt><dd>{health.embedding}</dd></div></dl></Panel>}
  </div>
}

function App() {
  const [current, setCurrent] = useState(route)
  const health = useLoad(healthLoad)
  useEffect(() => {
    function sync() { setCurrent(route()); window.scrollTo(0, 0) }
    window.addEventListener('hashchange', sync)
    return () => window.removeEventListener('hashchange', sync)
  }, [])
  return <Actions key={current.id ?? (current.configuration ? 'configuration' : 'index')}>{current.configuration ?
    <Shell configuration section="overview" health={health.value} connection={health.error ? 'offline' : health.value ? 'online' : 'connecting'}>
      <Heading title="AI Configuration" intro="Choose a generation model and a local embedding model." />
      <ActionNotice /><ConfigurationPage refreshHealth={health.reload} />
    </Shell> : current.id
    ? <WorkspacePage id={current.id} section={current.section} health={health.error ? undefined : health.value} refreshHealth={health.reload} />
    : <WorkspacesPage key={current.trash ? 'trash' : 'active'} trash={current.trash} section={current.section} health={health.error ? undefined : health.value} refreshHealth={health.reload} />}</Actions>
}

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>)
