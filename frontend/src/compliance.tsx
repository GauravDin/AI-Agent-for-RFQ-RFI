import { useState } from 'react'
import { ClipboardCheck, FilePenLine, ListFilter, Search, Sparkles } from 'lucide-react'
import { categories, dispositions, mandatory, priorities, reviews, type Draft, type Issue, type Requirement } from './api'
import { Badge, Dialog, Empty, Form, Panel, dateTime, human, useActions } from './ui'
import { Cite, NoRecords, useSave, useWorkspace } from './workspace'

export function CompliancePage() {
  const { requirements, docName, source } = useWorkspace()
  const { pending } = useActions()
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('all')
  const [category, setCategory] = useState('all')
  const [includeSuperseded, setIncludeSuperseded] = useState(false)
  const [selected, setSelected] = useState<string[]>([])
  const [editing, setEditing] = useState<string>()
  const [analyzing, setAnalyzing] = useState(false)
  const save = useSave()
  const eligible = selected.filter((id) => requirements.some((item) => item.id === id && item.active && item.review !== 'rejected'))
  const editingItem = requirements.find((item) => item.id === editing)
  const shown = requirements.filter((item) => (includeSuperseded || item.active) && (status === 'all' || status === item.review) &&
    (category === 'all' || category === item.category) && [item.statement, item.owner, docName(item.document_id)].some((text) => text.toLowerCase().includes(query.trim().toLowerCase())))
  return <div className="stack">
    <Panel title="Compliance matrix" subtitle="Review requirements against their citations and record a disposition and response." action={<span className="count-label">{requirements.filter((item) => item.active).length} active</span>}>
      {requirements.length > 0 ? <>
        <div className="filters"><label className="filter-search"><Search size={17} /><input type="search" placeholder="Search requirements" aria-label="Search requirements" value={query} onChange={(e) => setQuery(e.target.value)} /></label>
          <select aria-label="Filter by review" value={status} onChange={(e) => setStatus(e.target.value)}><option value="all">All review states</option>{reviews.map((value) => <option key={value} value={value}>{human(value)}</option>)}</select>
          <select aria-label="Filter by category" value={category} onChange={(e) => setCategory(e.target.value)}><option value="all">All categories</option>{categories.map((value) => <option key={value} value={value}>{human(value)}</option>)}</select>
          <label className="check"><input type="checkbox" checked={includeSuperseded} onChange={(e) => setIncludeSuperseded(e.target.checked)} /> Include superseded</label>
        </div>
        <div className="selection-bar"><span>{shown.length} shown · {eligible.length} selected</span><div className="button-row">{eligible.length > 0 && <button className="button quiet small" onClick={() => setSelected([])}>Clear selection</button>}
          <button className="button secondary small" disabled={Boolean(pending) || eligible.length < 2} onClick={() => setAnalyzing(true)}><Sparkles size={16} /> Analyze selected</button>
        </div></div>
        {shown.length > 0 ? <div className="table-scroll"><table><thead><tr><th scope="col"><span className="sr-only">Select</span></th><th scope="col">Requirement and source</th><th scope="col">Category</th><th scope="col">Mandatory</th><th scope="col">Review / disposition</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead><tbody>
          {shown.map((item) => <tr key={item.id}>
            <td><input type="checkbox" aria-label={`Select ${item.statement}`} checked={eligible.includes(item.id)} disabled={!item.active || item.review === 'rejected' || (eligible.length >= 30 && !eligible.includes(item.id))} onChange={(e) => setSelected(e.target.checked ? [...eligible, item.id] : eligible.filter((id) => id !== item.id))} /></td>
            <td className="statement-cell"><strong>{item.statement}</strong><p className="meta">{human(item.type)} · {docName(item.document_id)}</p>{item.evidence[0] && <button className="text-button" onClick={() => source(item.evidence[0])}>{item.evidence[0].locator} · Source evidence</button>}</td>
            <td>{human(item.category)}</td><td>{human(item.mandatory)}</td><td><Badge value={item.active ? item.review : 'superseded'} /><p className="meta">{human(item.disposition)}</p></td>
            <td><button className="button secondary small" onClick={() => setEditing(item.id)}>{item.active ? 'Review' : 'View'}</button></td>
          </tr>)}
        </tbody></table></div> : <Empty title="No matching requirements" icon={<ListFilter size={22} />}>Adjust the search or review filters.</Empty>}
      </> : <Empty title="No requirements yet" icon={<ClipboardCheck size={24} />}>Extract requirements from a bid file or add a requirement from its source blocks in Documents.</Empty>}
    </Panel>
    <Issues />
    {editingItem && <RequirementReview key={`${editingItem.id}-${editingItem.revision}`} item={editingItem} close={() => setEditing(undefined)} />}
    {analyzing && <Dialog title="Analyze selected requirements" onClose={() => setAnalyzing(false)}>
      <p className="muted">Ollama will compare the {eligible.length} selected requirements and their source blocks for conflicts, ambiguities and clarification needs.</p>
      <Form fields={[]} submit="Run issue analysis" onSubmit={() => void save<{ issues: Issue[]; rejected: number }>('/issues/analyze', { requirement_ids: eligible }, 'Ollama is analyzing the selected requirements…', (result) => `${result.issues.length} issues saved · ${result.rejected} outputs rejected by evidence validation.`, () => { setAnalyzing(false); setSelected([]) })} />
    </Dialog>}
  </div>
}

function RequirementReview({ item, close }: { item: Requirement; close: () => void }) {
  const save = useSave()
  return <Dialog title={item.active ? 'Review requirement' : 'View superseded requirement'} onClose={close} wide>
    <div className="badges"><Badge value={item.review} /><Badge value={item.type} /><span className="meta">Revision {item.revision}{item.model ? ` · ${item.model}` : ' · Manually authored'}</span></div>
    {item.ambiguity && <p className="warning-copy">{item.ambiguity}</p>}
    {item.source_context && <p className="source-context">{item.source_context}</p>}
    {item.verification_flags?.length ? <p className="warning-copy">Verify against the source · {item.verification_flags.map(human).join(' · ')}</p> : null}
    <Cite citations={item.evidence} />
    {item.active ? <Form submit="Save requirement review" fields={[
      { name: 'statement', label: 'Requirement statement', type: 'textarea', value: item.statement, maxLength: 4000, required: true },
      { name: 'category', label: 'Category', options: categories, value: item.category },
      { name: 'mandatory', label: 'Mandatory', options: mandatory, value: item.mandatory },
      { name: 'priority', label: 'Priority', options: priorities, value: item.priority },
      { name: 'review', label: 'Review decision', options: reviews, value: item.review },
      { name: 'disposition', label: 'Disposition', options: dispositions, value: item.disposition },
      { name: 'owner', label: 'Owner', value: item.owner },
      { name: 'response', label: 'Human-reviewed response', type: 'textarea', value: item.response },
      { name: 'rationale', label: 'Review rationale', type: 'textarea', value: item.rationale, required: true },
    ]} onSubmit={(v) => void save(`/requirements/${item.id}`, { ...v, expected_revision: item.revision }, 'Saving requirement review…', 'Requirement review saved.', close, 'PATCH')} /> : <>
      <h3>{item.statement}</h3><p className="meta">{human(item.category)} · Mandatory {human(item.mandatory)} · Priority {human(item.priority)} · {human(item.disposition)}</p>
      {item.response && <p className="source-text">{item.response}</p>}{item.rationale && <p>{item.rationale}</p>}
    </>}
  </Dialog>
}

function Issues() {
  const { issues, requirements, requirementName } = useWorkspace()
  const { pending } = useActions()
  const [editing, setEditing] = useState<Issue>()
  const save = useSave()
  return <Panel title="Issue analysis" subtitle="Review AI findings for the requirements explicitly selected for analysis.">
    {issues.length ? <div className="record-list">{[...issues].reverse().map((item) => {
      const changed = Object.entries(item.requirement_revisions ?? {}).some(([id, revision]) => requirements.find((req) => req.id === id)?.revision !== revision)
      return <article className="record" key={item.id}><div className="item-head"><h3>{human(item.kind)}</h3><div className="badges"><Badge value={item.review} />{changed && <Badge value="source_revised" />}</div></div>
        <p>{item.description}</p>{item.question && <p className="source-text">Suggested clarification · {item.question}</p>}
        <details className="details"><summary>Affected requirements and evidence</summary><ul>{item.requirement_ids.map((id) => <li key={id}>{requirementName(id)}</li>)}</ul><Cite citations={item.evidence} /></details>
        {item.review_rationale && <p className="meta">{item.review_rationale}</p>}
        <button className="button secondary small" disabled={Boolean(pending)} onClick={() => setEditing(item)}>Review issue</button>
      </article>
    })}</div> : <NoRecords title="No issue findings">Select two to thirty active requirements in the matrix to run a cross-check.</NoRecords>}
    {editing && <Dialog title="Review issue" onClose={() => setEditing(undefined)}><p>{editing.description}</p><Cite citations={editing.evidence} /><Form submit="Save issue review" fields={[
      { name: 'decision', label: 'Decision', options: ['confirmed', 'dismissed'], value: editing.review === 'pending' ? undefined : editing.review },
      { name: 'rationale', label: 'Review rationale', type: 'textarea', value: editing.review_rationale, required: true },
    ]} onSubmit={(v) => void save(`/issues/${editing.id}/review?${new URLSearchParams(v)}`, undefined, 'Saving issue review…', 'Issue review recorded.', () => setEditing(undefined))} /></Dialog>}
  </Panel>
}

export function ResponsesPage() {
  const { requirements, drafts, requirementName } = useWorkspace()
  const accepted = requirements.filter((item) => item.active && item.review === 'accepted')
  const save = useSave()
  const { pending } = useActions()
  const [editing, setEditing] = useState<string>()
  const editingDraft = drafts.find((item) => item.id === editing)
  return <div className="stack">
    <Panel title="Generate a draft" subtitle="Ollama uses eligible company evidence and reports any gaps. Review every claim before using the draft.">
      {accepted.length ? <Form submit="Generate draft" fields={[{ name: 'requirement', label: 'Accepted requirement', options: [{ value: '', label: 'Select a requirement' }, ...accepted.map((item) => ({ value: item.id, label: item.statement }))], required: true, wide: true }]}
        onSubmit={(v) => void save<Draft>(`/requirements/${v.requirement}/draft`, undefined, 'Ollama is retrieving evidence and drafting a response…', (draft) => `Draft saved · ${draft.claims.length} supported claims · ${draft.gaps.length} gaps.`, (draft) => setEditing(draft.id))} />
      : <Empty title="No accepted requirements" icon={<FilePenLine size={23} />}>Accept an active requirement in Compliance before drafting a response.</Empty>}
    </Panel>
    <Panel title="Response drafts" subtitle="Record the final human-reviewed response on the requirement in Compliance.">
      {drafts.length ? <div className="record-list">{[...drafts].reverse().map((item) => <article className="record" key={item.id}>
        <div className="item-head"><div><h3>{requirementName(item.requirement_id)}</h3><p className="meta">{item.model} · {human(item.retrieval_mode)} retrieval · {dateTime(item.updated_at)}</p></div><Badge value={item.stale ? 'stale' : item.review} /></div>
        <p className="muted">{item.claims.length} claims · {item.gaps.length} gaps{item.invalidated_by && ` · ${human(item.invalidated_by)}`}</p>
        {item.response && <p className="truncate-copy">{item.response}</p>}
        <button className="button secondary small" disabled={Boolean(pending)} onClick={() => setEditing(item.id)}>{item.stale ? 'View draft' : 'Review draft'}</button>
      </article>)}</div> : <NoRecords title="No drafts recorded">Generate a draft for an accepted requirement.</NoRecords>}
    </Panel>
    {editingDraft && <DraftDialog key={`${editingDraft.id}-${editingDraft.revision}`} item={editingDraft} close={() => setEditing(undefined)} />}
  </div>
}

function DraftDialog({ item, close }: { item: Draft; close: () => void }) {
  const save = useSave()
  const { requirementName } = useWorkspace()
  return <Dialog title={item.stale ? 'View stale draft' : 'Review response draft'} onClose={close} wide>
    <h3>{requirementName(item.requirement_id)}</h3><p className="meta">Draft revision {item.revision} · Requirement revision {item.requirement_revision} · {item.model}</p>
    {item.claims.map((claim, index) => <div className="source-block" key={index}><p>{claim.text}</p><Cite citations={claim.evidence} /></div>)}
    {item.gaps.length > 0 && <div className="warning-copy"><strong>Evidence gaps</strong><ul className="plain-list">{item.gaps.map((gap, index) => <li key={index}>{gap}</li>)}</ul></div>}
    {item.stale ? <div className="source-text">{item.response || 'No draft response was generated.'}</div> : <Form submit="Save draft review" fields={[
      { name: 'review', label: 'Review decision', options: item.claims.length ? reviews : ['pending', 'rejected'], value: item.review },
      { name: 'response', label: 'Reviewed draft response', type: 'textarea', value: item.response, maxLength: 30000 },
      { name: 'rationale', label: 'Review rationale', type: 'textarea', value: item.rationale, required: true },
    ]} onSubmit={(v) => void save(`/drafts/${item.id}`, { ...v, expected_revision: item.revision }, 'Saving draft review…', 'Draft review saved.', close, 'PATCH')} />}
  </Dialog>
}
