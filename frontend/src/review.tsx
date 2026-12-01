import { useCallback, useState } from 'react'
import { ClipboardList, Download, History, ListChecks, Plus, ShieldCheck } from 'lucide-react'
import { download, get, roles, type Audit, type WorkItem } from './api'
import { Badge, Dialog, Empty, ErrorPanel, Form, Loading, Panel, date, dateTime, human, useActions, useLoad } from './ui'
import { NoRecords, useSave, useWorkspace } from './workspace'

type WorkKind = 'task' | 'clarification'

export function WorkPage() {
  return <div className="stack"><WorkList kind="task" /><WorkList kind="clarification" /></div>
}

function WorkList({ kind }: { kind: WorkKind }) {
  const { tasks, clarifications, requirementName, requirements } = useWorkspace()
  const { pending } = useActions()
  const save = useSave()
  const [open, setOpen] = useState(false)
  const [item, setItem] = useState<WorkItem>()
  const all = kind === 'task' ? tasks : clarifications
  return <Panel title={kind === 'task' ? 'Tasks' : 'Clarifications'} subtitle={kind === 'task' ? 'Assign owners and track outstanding work.' : 'Record questions and their answers.'}
    action={<button className="button secondary" disabled={Boolean(pending)} onClick={() => { setItem(undefined); setOpen(true) }}><Plus size={17} />{kind === 'task' ? 'Add task' : 'Add clarification'}</button>}>
    {all.length ? <div className="record-list">{[...all].reverse().map((record) => <article className="record" key={record.id}>
      <div className="item-head"><div><h3>{record.title}</h3><p className="meta">{record.owner || 'Unassigned'}{record.due_date && ` · Due ${date(record.due_date)}`}</p></div><Badge value={record.status} /></div>
      {record.requirement_id && <p className="meta">Linked requirement · {requirementName(record.requirement_id)}</p>}
      {record.answer && <p className="source-text">{record.answer}</p>}{record.notes && <p className="muted preserved">{record.notes}</p>}
      <button className="button secondary small" disabled={Boolean(pending)} onClick={() => { setItem(record); setOpen(true) }}>Edit {kind}</button>
    </article>)}</div> : <Empty title={`No ${kind === 'task' ? 'tasks' : 'clarifications'} yet`} icon={<ClipboardList size={23} />} />}
    {open && <Dialog title={`${item ? 'Edit' : 'Add'} ${kind}`} onClose={() => setOpen(false)}><Form submit={`Save ${kind}`} fields={[
      { name: 'title', label: kind === 'task' ? 'Task title' : 'Clarification question', value: item?.title, required: true, maxLength: 300, wide: true },
      { name: 'owner', label: 'Owner', value: item?.owner }, { name: 'due_date', label: 'Due date', type: item?.due_date && !/^\d{4}-\d{2}-\d{2}$/.test(item.due_date) ? 'text' : 'date', value: item?.due_date },
      { name: 'status', label: 'Status', options: ['open', 'in_progress', 'closed'], value: item?.status },
      { name: 'requirement_id', label: 'Linked requirement', value: item?.requirement_id ?? '', options: [{ label: 'No linked requirement', value: '' }, ...requirements.map((req) => ({ value: req.id, label: req.statement }))] },
      { name: 'answer', label: kind === 'task' ? 'Resolution' : 'Answer', type: 'textarea', value: item?.answer }, { name: 'notes', label: 'Notes', type: 'textarea', value: item?.notes },
    ]} onSubmit={(values) => void save(`/work/${kind}${item ? `/${item.id}` : ''}`, { ...values, requirement_id: values.requirement_id || null }, `Saving ${kind}…`, `${human(kind)} saved.`, () => setOpen(false), item ? 'PATCH' : 'POST')} /></Dialog>}
  </Panel>
}

const formats = [{ ext: 'xlsx', name: 'Compliance matrix', type: 'Excel' }, { ext: 'docx', name: 'Response document', type: 'Word' }, { ext: 'pdf', name: 'Compliance summary', type: 'PDF' }, { ext: 'json', name: 'Workspace data', type: 'JSON' }, { ext: 'zip', name: 'Complete pilot package', type: 'ZIP' }]

export function ReviewPage() {
  const { base, workspace, validation, requirements, issues, addenda, tasks, clarifications, approvals, drafts, submissions, outcomes, reload, docName, requirementName } = useWorkspace()
  const { pending, run } = useActions()
  const save = useSave()
  const [dialog, setDialog] = useState<'approval' | 'submission' | 'outcome'>()
  const close = () => setDialog(undefined)
  function detail(id: string) {
    const issue = issues.find((item) => item.id === id)
    const comparison = addenda.find((item) => item.id === id)
    const draft = drafts.find((item) => item.id === id)
    return requirements.find((item) => item.id === id)?.statement ?? [...tasks, ...clarifications].find((item) => item.id === id)?.title ?? issue?.description ??
      (comparison ? `${docName(comparison.old_document_id)} to ${docName(comparison.new_document_id)}` : draft ? requirementName(draft.requirement_id) : id)
  }
  return <div className="stack">
    <Panel title="Validation checks" subtitle="Resolve blocking checks and record specialist input before relying on an export." action={<button className="button secondary" onClick={reload}><ListChecks size={16} /> Refresh checks</button>}>
      <div className="validation-metrics"><div><strong>{validation.blocking_count}</strong><span>Blocking checks</span></div><div><strong>{validation.manual_review_count}</strong><span>Manual checks</span></div></div>
      <div className="table-scroll"><table><thead><tr><th scope="col">Check</th><th scope="col">Detail</th><th scope="col">Status</th></tr></thead><tbody>
        {validation.checks.map((check, index) => <tr key={index}><td>{human(check.code.toLowerCase())}</td><td>{detail(check.detail)}</td><td><Badge value={check.status} /></td></tr>)}
      </tbody></table></div>
    </Panel>
    <Panel title="Specialist approvals" subtitle="Pilot approval records for SME, finance, legal, security and executive review." action={<button className="button secondary" disabled={Boolean(pending)} onClick={() => setDialog('approval')}><ShieldCheck size={17} />Record decision</button>}>
      <div className="approval-grid">{roles.map((role) => {
        const current = approvals.find((item) => item.role === role && item.current)
        return <div className="approval" key={role}><strong>{human(role)}</strong><Badge value={current?.decision ?? 'pending'} />{current && <small>{current.reviewer}</small>}</div>
      })}</div>
      {approvals.length > 0 && <details className="details"><summary>Decision history</summary><div className="record-list">{[...approvals].reverse().map((item) => <article className="record" key={item.id}>
        <div className="item-head"><div><h3>{human(item.role)} · {item.reviewer}</h3><p className="meta">{dateTime(item.updated_at)}{item.invalidated_by && ` · ${human(item.invalidated_by)}`}</p></div><div className="badges"><Badge value={item.decision} /><Badge value={item.current ? 'current' : 'historical'} /></div></div><p>{item.rationale}</p>
      </article>)}</div></details>}
    </Panel>
    <Panel title="Pilot exports" subtitle={validation.production_release_supported ? 'Download workspace files in the format you need.' : 'Exports are pilot drafts for internal review. Submission happens outside this application.'}>
      <div className="export-grid">{formats.map(({ ext, name, type }) => <button key={ext} className="export-button" disabled={Boolean(pending)} onClick={() => void run(`Preparing ${type} export…`, () => download(`${base}/export/${ext}`, `pilot-${workspace.id}.${ext}`), undefined, `${type} export downloaded.`)}><Download size={18} /><span><strong>{name}</strong><small>{type}</small></span></button>)}</div>
    </Panel>
    <Panel title="External submissions" subtitle="Record a receipt once the bid has been submitted through its official channel." action={<button className="button secondary" disabled={Boolean(pending)} onClick={() => setDialog('submission')}><Plus size={17} />Record submission</button>}>
      {submissions.length ? <div className="record-list">{[...submissions].reverse().map((item) => <article key={item.id} className="record"><h3>{item.method} · {item.version}</h3><p className="meta">Submitted {dateTime(item.submitted_at)}</p><p>{item.confirmation}</p></article>)}</div> : <NoRecords title="No submission receipts" />}
    </Panel>
    <Panel title="Bid outcomes" subtitle="Capture the customer decision, feedback and lessons learned." action={<button className="button secondary" disabled={Boolean(pending)} onClick={() => setDialog('outcome')}><Plus size={17} />Record outcome</button>}>
      {outcomes.length ? <div className="record-list">{[...outcomes].reverse().map((item) => <article key={item.id} className="record"><div className="item-head"><span className="meta">{dateTime(item.updated_at)}</span><Badge value={item.outcome} /></div>{item.feedback && <p className="preserved">{item.feedback}</p>}{item.lessons && <p className="source-text">{item.lessons}</p>}</article>)}</div> : <NoRecords title="No outcomes recorded" />}
    </Panel>
    {dialog === 'approval' && <Dialog title="Record specialist decision" onClose={close}><Form submit="Save decision" fields={[
      { name: 'role', label: 'Review role', options: roles }, { name: 'decision', label: 'Decision', options: ['approved', 'rejected'] }, { name: 'reviewer', label: 'Reviewer', required: true }, { name: 'rationale', label: 'Rationale', type: 'textarea', required: true },
    ]} onSubmit={(v) => void save('/approvals', v, 'Recording specialist decision…', 'Specialist decision recorded.', close)} /></Dialog>}
    {dialog === 'submission' && <Dialog title="Record external submission" onClose={close}><Form submit="Save submission" fields={[
      { name: 'method', label: 'Submission method', required: true }, { name: 'version', label: 'Submitted version', required: true }, { name: 'submitted_at', label: 'Submission date and time (local)', type: 'datetime-local', required: true }, { name: 'confirmation', label: 'Confirmation or reference', type: 'textarea', required: true },
    ]} onSubmit={(v) => void save('/submissions', { ...v, submitted_at: new Date(v.submitted_at).toISOString() }, 'Recording external submission…', 'Submission receipt recorded.', close)} /></Dialog>}
    {dialog === 'outcome' && <Dialog title="Record bid outcome" onClose={close}><Form submit="Save outcome" fields={[
      { name: 'outcome', label: 'Outcome', options: ['pending', 'won', 'lost', 'withdrawn'] }, { name: 'feedback', label: 'Customer feedback', type: 'textarea' }, { name: 'lessons', label: 'Lessons learned', type: 'textarea' },
    ]} onSubmit={(v) => void save('/outcomes', v, 'Recording bid outcome…', 'Outcome recorded.', close)} /></Dialog>}
  </div>
}

export function AuditPage() {
  const { base } = useWorkspace()
  const [filter, setFilter] = useState('all')
  const [page, setPage] = useState(0)
  const load = useCallback((signal: AbortSignal) => get<Audit[]>(`${base}/audit`, signal), [base])
  const result = useLoad(load)
  const events = result.value ?? []
  const actions = [...new Set(events.map((event) => event.action))].sort()
  const filtered = events.filter((event) => filter === 'all' || event.action === filter).reverse()
  const pageSize = 30
  return <Panel title="Audit log" subtitle="Workspace history, including reviews, document downloads and exports." action={<button className="button secondary" onClick={result.reload}>Refresh audit</button>}>
    {result.error ? <ErrorPanel error={result.error} retry={result.reload} /> : !result.value ? <Loading>Loading audit events…</Loading> : events.length ? <>
      <div className="filters"><select aria-label="Filter audit actions" value={filter} onChange={(e) => { setFilter(e.target.value); setPage(0) }}><option value="all">All actions</option>{actions.map((action) => <option key={action} value={action}>{human(action)}</option>)}</select><span className="muted">{filtered.length} events</span></div>
      <div className="record-list">{filtered.slice(page * pageSize, (page + 1) * pageSize).map((event) => <details key={event.seq} className="record audit-record"><summary><span>{human(event.action)}</span><small>{dateTime(event.at)} · {human(event.actor)}</small></summary><pre>{JSON.stringify(event.payload, null, 2)}</pre></details>)}</div>
      {filtered.length > pageSize && <div className="pagination"><span>Page {page + 1} of {Math.ceil(filtered.length / pageSize)}</span><div className="button-row"><button className="button secondary small" disabled={!page} onClick={() => setPage(page - 1)}>Previous</button><button className="button secondary small" disabled={(page + 1) * pageSize >= filtered.length} onClick={() => setPage(page + 1)}>Next</button></div></div>}
    </> : <Empty title="No audit events" icon={<History size={23} />} />}
  </Panel>
}
