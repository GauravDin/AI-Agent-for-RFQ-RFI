import { useCallback, useState, type FormEvent, type ReactNode } from 'react'
import { Activity, BookOpen, ClipboardCheck, FilePlus2, FileSearch, FileText, GitCompareArrows, Pencil, Trash2, Upload } from 'lucide-react'
import { categories, factTypes, get, mandatory, priorities, type Addendum, type Block, type Coverage, type Document, type Run, type UploadResult } from './api'
import { Badge, Dialog, Empty, ErrorPanel, Form, IconAction, Loading, Panel, bytes, dateTime, human, localInput, useActions, useLoad } from './ui'
import { NoRecords, Original, useExtractionRuns, useSave, useWorkspace } from './workspace'

export function UploadButton({ knowledge = false, result }: { knowledge?: boolean; result: (rows: UploadResult[]) => void }) {
  const [open, setOpen] = useState(false)
  const { health } = useWorkspace()
  const save = useSave()
  const { pending } = useActions()
  const formats = health?.formats.join(',')
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    data.set('ocr', data.has('ocr') ? 'true' : 'false')
    data.set('tables', data.has('tables') ? 'true' : 'false')
    void save<{ results: UploadResult[] }>('/documents', data, 'Uploading and parsing source files…', 'Upload processed. Review the results for each file.', (payload) => { result(payload.results); setOpen(false) })
  }
  return <>
    <IconAction icon={Upload} label={knowledge ? 'Upload knowledge' : 'Upload documents'} tone="primary" disabled={Boolean(pending)} onClick={() => setOpen(true)} />
    {open && <Dialog title={knowledge ? 'Upload knowledge' : 'Upload documents'} onClose={() => setOpen(false)}>
      <form onSubmit={submit}><fieldset disabled={Boolean(pending)} className="upload-form">
        {knowledge ? <input name="role" type="hidden" value="knowledge" /> : <label className="field"><span>Document role</span><select name="role" defaultValue="bid"><option value="bid">Bid document</option><option value="addendum">Addendum</option></select></label>}
        <label className="upload-target"><FilePlus2 size={25} /><strong>Select files</strong><input name="files" type="file" multiple required accept={formats} /><small>Up to 100 files and 100 MiB per upload. Individual source files can be up to 40 MiB.</small></label>
        <label className="check"><input type="checkbox" name="ocr" defaultChecked /> Read scanned text with OCR</label>
        <label className="check"><input type="checkbox" name="tables" defaultChecked /> Detect tables in PDFs</label>
        <div className="form-actions"><button type="submit" className="button primary"><Upload size={16} />Upload and parse</button></div>
      </fieldset></form>
    </Dialog>}
  </>
}

export function UploadResults({ rows }: { rows: UploadResult[] }) {
  if (!rows.length) return null
  return <Panel title="Latest upload"><ul className="result-list">{rows.map((item, index) => <li key={`${item.name}-${index}`}>
    <div className="item-head"><strong>{item.name}</strong><Badge value={item.status} /></div>
    {item.blocks !== undefined && <p className="meta">{item.blocks} readable blocks</p>}
    {item.detail && <p>{item.detail}</p>}{item.warnings?.map((warning) => <p className="warning-copy" key={warning}>{warning}</p>)}
  </li>)}</ul></Panel>
}

export function FileCard({ file, children }: { file: Document; children?: ReactNode }) {
  const [browse, setBrowse] = useState(false)
  return <article className="record">
    <div className="item-head"><div className="file-title"><span className="file-icon"><FileText size={21} /></span><div><h3>{file.name}</h3><p className="meta">{human(file.role)} · {bytes(file.size)} · {file.block_count} blocks</p></div></div>
      <div className="badges"><Badge value={file.parse_status} />{!file.active && <Badge value="superseded" />}</div></div>
    {file.warnings.length > 0 && <details className="details warning-copy"><summary>{file.warnings.length} parser {file.warnings.length === 1 ? 'warning' : 'warnings'}</summary><ul>{file.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul></details>}
    <div className="button-row"><IconAction icon={FileSearch} label="View source" disabled={!file.block_count} onClick={() => setBrowse(true)} /><Original document={file} />{children}</div>
    {browse && <DocumentBlocks file={file} onClose={() => setBrowse(false)} />}
  </article>
}

function DocumentBlocks({ file, onClose }: { file: Document; onClose: () => void }) {
  const { base } = useWorkspace()
  const [offset, setOffset] = useState(0)
  const [manual, setManual] = useState<{ block: Block; quote: string }>()
  const limit = 25
  const load = useCallback((signal: AbortSignal) => get<{ total: number; items: Block[] }>(`${base}/documents/${file.id}/blocks?offset=${offset}&limit=${limit}`, signal), [base, file.id, offset])
  const result = useLoad(load)
  return <Dialog title="Document source" onClose={onClose} wide>
    <div className="item-head"><div><h3>{file.name}</h3><p className="muted">{file.block_count} source blocks · {dateTime(file.created_at)}</p></div><Original document={file} /></div>
    {result.error ? <ErrorPanel error={result.error} retry={result.reload} /> : result.busy || !result.value ? <Loading>Loading source blocks…</Loading> : <>
      <div className="source-list">{result.value.items.map((b) => <article className="source-block" key={b.id}>
        <div className="item-head"><h3>{b.locator}</h3><span className="meta">{human(b.kind)} · {human(b.method)}</span></div>
        {b.context && <p className="source-context">{b.context}</p>}
        <div className="source-text">{b.text}</div>
        {Object.keys(b.meta).length > 0 && <details className="details"><summary>Source metadata</summary><pre>{JSON.stringify(b.meta, null, 2)}</pre></details>}
        {file.active && file.role !== 'knowledge' && <IconAction icon={FilePlus2} label="Add requirement from block" onClick={() => setManual({ block: b, quote: b.text.length <= 5800 ? b.text : '' })} />}
      </article>)}</div>
      {result.value.total > limit && <div className="pagination"><span>{offset + 1}–{Math.min(offset + limit, result.value.total)} of {result.value.total}</span><div className="button-row">
        <button className="button secondary small" disabled={!offset} onClick={() => setOffset(offset - limit)}>Previous</button>
        <button className="button secondary small" disabled={offset + limit >= result.value.total} onClick={() => setOffset(offset + limit)}>Next</button>
      </div></div>}
    </>}
    {manual && <ManualRequirement block={manual.block} quote={manual.quote} close={() => setManual(undefined)} />}
  </Dialog>
}

function ManualRequirement({ block, quote, close }: { block: Block; quote: string; close: () => void }) {
  const save = useSave()
  return <Dialog title="Add a requirement" onClose={close}><p className="muted">Use a continuous quotation from {block.locator} to anchor the requirement.</p>
    {!quote && <details className="details"><summary>Read source text</summary><div className="source-text">{block.text}</div></details>}
    <Form submit="Add requirement" fields={[
      { name: 'statement', label: 'Requirement statement', type: 'textarea', minLength: 3, maxLength: 4000, required: true },
      { name: 'type', label: 'Type', options: factTypes }, { name: 'category', label: 'Category', options: categories },
      { name: 'mandatory', label: 'Mandatory', options: mandatory }, { name: 'priority', label: 'Priority', options: priorities },
      { name: 'quote', label: 'Exact source quote', type: 'textarea', value: quote, minLength: 3, maxLength: 5800, required: true },
      { name: 'ambiguity', label: 'Ambiguity or uncertainty', type: 'textarea' },
      { name: 'rationale', label: 'Rationale', type: 'textarea', required: true },
    ]} onSubmit={({ quote: exact, ...body }) => void save('/requirements', { ...body, evidence: [{ block_id: block.id, quote: exact }] }, 'Saving requirement…', 'Requirement added to the compliance matrix.', close)} />
  </Dialog>
}

export function DocumentsPage() {
  const { documents, reload, health, workspace } = useWorkspace()
  const { runs, active, clearLiveRuns } = useExtractionRuns()
  const { pending, clear } = useActions()
  const [submitted, setSubmitted] = useState<UploadResult[]>([])
  const [extract, setExtract] = useState<Document>()
  const [reparse, setReparse] = useState<Document>()
  const [edit, setEdit] = useState<Document>()
  const [remove, setRemove] = useState<Document>()
  const files = documents.filter((item) => item.role !== 'knowledge')
  const save = useSave()
  const latestRuns = new Map(runs.map((run) => [run.document_id, run]))
  return <div className="stack">
    <Panel title="Bid documents" subtitle="Upload the original request and any addenda to start building the compliance matrix." action={<UploadButton result={setSubmitted} />}>
      {files.length ? <div className="record-list">{files.map((file) => {
        const latest = latestRuns.get(file.id)
        const running = active && latest && ['queued', 'running'].includes(latest.status)
        return <FileCard file={file} key={file.id}>
        <Badge value={running ? latest.status : file.extraction_status} />
        <button className="button secondary small" disabled={!file.active || !file.block_count || Boolean(pending) || active} onClick={() => setExtract(file)}>
          <Activity size={16} />Extract requirements
        </button>
        <IconAction icon={Pencil} label="Edit document" disabled={Boolean(pending) || active} onClick={() => setEdit(file)} />
        <IconAction icon={Trash2} label="Delete document" disabled={Boolean(pending) || active} onClick={() => setRemove(file)} />
        {file.active && (!file.parser_version || file.parse_status === 'review_required' || (health?.parser_version && health.parser_version !== file.parser_version)) && <button className="button secondary small" disabled={Boolean(pending) || active} onClick={() => setReparse(file)}>Refresh source parsing</button>}
        {!file.active && file.superseded_by && <ReplacementName id={file.superseded_by} />}
      </FileCard>})}</div> : <Empty title="No bid documents yet" icon={<FileText size={24} />}>Upload the request, attachments or a ZIP archive.</Empty>}
    </Panel>
    <UploadResults rows={submitted} />
    <Addenda />
    <Panel title="Extraction runs" action={<div className="button-row">
      {runs.some((run) => (run.accounted_segments ?? 0) > 0 || (run.created_requirements ?? 0) > 0) && <IconAction icon={ClipboardCheck} label="Open actionable checklist" href={'#/' + workspace.id + '/compliance'} />}
      <button className="button secondary small" onClick={reload}>Refresh runs</button></div>}>
      {runs.length ? <div className="record-list">{[...runs].reverse().map((run) => <RunRecord key={run.id} run={run} />)}</div> : <NoRecords title="No extraction runs">Extraction runs will appear here when started.</NoRecords>}
    </Panel>
    {edit && <Dialog title="Edit document" onClose={() => setEdit(undefined)}>
      <Form submit="Save document" fields={[
        { name: 'name', label: 'Filename', value: edit.name, maxLength: 255, required: true, wide: true, hint: 'Keep the original file extension.' },
        ...(edit.active ? [{ name: 'role', label: 'Document role', value: edit.role, options: [{ value: 'bid', label: 'Bid document' }, { value: 'addendum', label: 'Addendum' }] }] : []),
      ]} onSubmit={({ name, role = edit.role }) => void save(`/documents/${edit.id}`, { name, role, expected_revision: edit.revision ?? 1 }, 'Saving document…', 'Document updated.', () => setEdit(undefined), 'PATCH')} />
    </Dialog>}
    {remove && <Dialog title="Delete document" onClose={() => setRemove(undefined)}>
      <p>Permanently delete <strong>{remove.name}</strong>?</p>
      <p className="muted">Its original file, extraction runs, and requirements that rely solely on this document will be removed.</p>
      <div className="form-actions button-row">
        <button className="button secondary" disabled={Boolean(pending)} onClick={() => { clear(); setRemove(undefined) }}>Cancel</button>
        <button className="button danger" disabled={Boolean(pending)} onClick={() => void save(`/documents/${remove.id}?expected_revision=${remove.revision ?? 1}`, undefined, 'Deleting document…', 'Document deleted.', () => { setSubmitted([]); clearLiveRuns(); setRemove(undefined) }, 'DELETE')}>Delete permanently</button>
      </div>
    </Dialog>}
    {extract && <Dialog title="Extract requirements" onClose={() => setExtract(undefined)}>
      <p className="muted">{extract.name}. Extracted records will be available for human review in Compliance.</p>
      {extract.extraction_status !== 'not_started' && <p className="muted">Matching settings reuse a completed run or resume a retryable run. Changing the model, source version, or settings starts a new run.</p>}
      <Form submit="Start extraction" fields={[]} onSubmit={(v) => {
        void save<Run>(`/documents/${extract.id}/extract`, { second_pass: v.second_pass === 'on', background: true }, 'Queuing extraction…', (run) => run.status === 'queued' ? 'Extraction queued. Follow progress in Extraction runs.' : 'The existing run already covers these settings. Review its findings in Extraction runs.', () => { clearLiveRuns(); setExtract(undefined) })
      }}><label className="check"><input type="checkbox" name="second_pass" defaultChecked={latestRuns.get(extract.id)?.second_pass ?? true} /> Run targeted recall and semantic checks</label></Form>
    </Dialog>}
    {reparse && <Dialog title="Refresh source parsing" onClose={() => setReparse(undefined)}>
      <p className="muted">Reparse {reparse.name} using the current layout and OCR settings. Existing requirements, citations and extraction history are kept.</p>
      <Form submit="Reparse document" fields={[]} onSubmit={(v) => void save(`/documents/${reparse.id}/reparse`, { ocr: v.ocr === 'on', tables: v.tables === 'on' }, 'Refreshing source parsing…', 'Source parsing checked.', () => setReparse(undefined))}>
        <label className="check"><input type="checkbox" name="ocr" defaultChecked /> Read scanned text with OCR</label>
        <label className="check"><input type="checkbox" name="tables" defaultChecked /> Detect tables in PDFs</label>
      </Form>
    </Dialog>}
  </div>
}

function ReplacementName({ id }: { id: string }) {
  const { docName } = useWorkspace()
  return <span className="meta">Replaced by {docName(id)}</span>
}

const stageCopy: Record<string, { title: string; detail: string }> = {
  visual: { title: 'Reviewing page layout', detail: 'Inspecting flagged pages for visual details that affect how the source should be read.' },
  first: { title: 'Finding requirements', detail: 'Reading source clauses and table rows to identify obligations, deadlines, and conditions.' },
  recall: { title: 'Checking for missed requirements', detail: 'Revisiting source material where the first pass may have missed a condition or obligation.' },
  verify: { title: 'Checking against the source', detail: 'Comparing requirements with the cited text and checking for changes in meaning, scope, or figures.' },
  consolidate: { title: 'Comparing similar requirements', detail: 'Checking whether requirements describe the same obligation or need separate review.' },
  explain: { title: 'Writing plain-language explanations', detail: 'Rephrasing dense wording and checking that the explanation preserves the source meaning.' },
}

function RunRecord({ run }: { run: Run }) {
  const { docName, source, health } = useWorkspace()
  const [coverage, setCoverage] = useState(false)
  const running = run.status === 'running'
  const current = running ? stageCopy[run.phase ?? ''] : undefined
  const stages = (run.activity_stages ?? []).filter((stage) => Object.hasOwn(stageCopy, stage))
  const batchName = (batch: number | string) => typeof batch === 'number' ? batch + 1 : batch
  const sourceReview = run.needs_review?.length ?? 0
  const visualReview = run.visual_review?.filter((item) => item.review).length ?? 0
  const fallbackCount = run.source_text_fallbacks?.length ?? 0
  const older = Boolean(health?.extraction_plan_version && (run.plan_version ?? 0) < health.extraction_plan_version)
  return <article className="record"><div className="item-head"><div><h3>{docName(run.document_id)}</h3><p className="meta">{run.model} · {dateTime(run.updated_at)}</p></div><Badge value={run.status} /></div>
    <p className="muted" aria-live="polite">{current ? current.title : running ? 'Preparing the document for extraction.' :
      run.status === 'queued' ? 'Waiting for the model to begin.' : run.status === 'complete' ? 'Results are ready in Compliance.' : null}</p>
    {stages.length > 0 && <details className="details" open>
      <summary>Extraction activity</summary>
      <ol className="extraction-activity">{stages.map((stage) => <li key={stage} aria-current={running && stage === run.phase ? 'step' : undefined}>
        <strong>{stageCopy[stage].title}</strong><p className="meta">{stageCopy[stage].detail}</p>
      </li>)}</ol>
    </details>}
    {Boolean(run.suppressed_duplicates || run.possible_duplicates) && <p className="meta">{run.suppressed_duplicates ?? 0} duplicates withheld · {run.possible_duplicates ?? 0} possible duplicates for review</p>}
    {run.status === 'failed' && <p className="warning-copy">No source batch completed. Check the failure details before retrying.</p>}
    {run.status === 'interrupted' && <p className="warning-copy">The run stopped before finishing. Resume to continue from saved checkpoints.</p>}
    {run.status === 'partial' && older &&
      <p className="meta">This run used an earlier extraction version. Open Run details to see its saved findings.</p>}
    {run.status === 'partial' && !older && <p className="warning-copy">
      {run.failed_batches.length || run.rejected.length ? 'Saved results are available.' : 'Extraction finished.'}
      {run.failed_batches.length > 0 && <> {run.failed_batches.length} {run.failed_batches.length === 1 ? 'batch needs' : 'batches need'} retry.</>}
      {run.rejected.length > 0 && <> {run.rejected.length} rejected {run.rejected.length === 1 ? 'selection can' : 'selections can'} be retried.</>}
      {sourceReview + visualReview > 0 && <> {sourceReview + visualReview} {sourceReview + visualReview === 1 ? 'source item needs' : 'source items need'} review.</>}
    </p>}
    {fallbackCount > 0 && <p className="meta">Kept exact source wording for {fallbackCount} {fallbackCount === 1 ? 'segment' : 'segments'} after checking the proposed rewrites.</p>}
    <details id={'extraction-run-' + run.id} className="details"><summary>Run details</summary><p className="meta">Prompt {run.prompt_version}{run.digest && <> · Digest {run.digest}</>}</p>
      {run.failed_batches.map((batch) => <div key={batch.batch}><p className="warning-copy">Batch {batchName(batch.batch)} · {batch.stage && `${human(batch.stage)} · `}{batch.reason}</p><div className="button-row">{batch.block_ids.map((id, i) => <button key={id} className="button quiet small" onClick={() => source({ block_id: id })}>Source block {i + 1}</button>)}</div></div>)}
      {run.rejected.map((item, index) => <p key={index} className="warning-copy">Batch {batchName(item.batch)} · {human(item.reason)}{item.statement && ` · ${item.statement}`}</p>)}
      {run.needs_review?.map((item, index) => <button className="button quiet small" key={`${item.block_id}-${index}`} onClick={() => source({ block_id: item.block_id })}>{item.locator} · {human(item.reason)}</button>)}
      {run.visual_review?.map((item) => <p key={item.index} className={item.review ? 'warning-copy' : 'meta'}>{item.locator} · Visual review {human(item.state).toLowerCase()}{item.layout ? ` · ${human(item.layout)}` : ''}{item.reason ? ` · ${human(item.reason)}` : ''}{item.regions.length ? ` · ${item.regions.map(human).join(', ')}` : ''}</p>)}
    </details>
    {run.source_blocks !== undefined && <IconAction icon={FileSearch} label="View source coverage" onClick={() => setCoverage(true)} />}
    {coverage && <CoverageDialog id={run.id} close={() => setCoverage(false)} />}
  </article>
}

function CoverageDialog({ id, close }: { id: string; close: () => void }) {
  const { base, source } = useWorkspace()
  const [offset, setOffset] = useState(0)
  const limit = 50
  const load = useCallback((signal: AbortSignal) => get<{ total: number; items: Coverage[] }>(`${base}/runs/${id}/coverage?offset=${offset}&limit=${limit}`, signal), [base, id, offset])
  const result = useLoad(load)
  return <Dialog title="Source coverage" onClose={close} wide>
    <p className="muted">Each segment shows its extraction state. A processed segment can contain no extractable requirement.</p>
    {result.error ? <ErrorPanel error={result.error} retry={result.reload} /> : result.busy || !result.value ? <Loading /> : <>
      {result.value.total === 0 ? <p className="muted">Detailed coverage is unavailable for this run version.</p> :
      <div className="table-scroll"><table><thead><tr><th scope="col">Source</th><th scope="col">Extraction state</th></tr></thead><tbody>
        {result.value.items.map((item) => <tr key={item.segment}><td><button className="text-button" onClick={() => source({ block_id: item.block_id })}>{item.locator} · Segment {Number(item.segment) + 1}</button></td><td><Badge value={item.status} />{item.reason && <p className="meta">{human(item.reason)}</p>}</td></tr>)}
      </tbody></table></div>}
      {result.value.total > limit && <div className="pagination"><span>{offset + 1}–{Math.min(offset + limit, result.value.total)} of {result.value.total}</span><div className="button-row">
        <button className="button secondary small" disabled={!offset} onClick={() => setOffset(offset - limit)}>Previous</button>
        <button className="button secondary small" disabled={offset + limit >= result.value.total} onClick={() => setOffset(offset + limit)}>Next</button>
      </div></div>}
    </>}
  </Dialog>
}

function Addenda() {
  const { documents, addenda, docName, source, requirementName, tasks, drafts } = useWorkspace()
  const [compare, setCompare] = useState(false)
  const [acknowledge, setAcknowledge] = useState<Addendum>()
  const [replace, setReplace] = useState<Addendum>()
  const { pending } = useActions()
  const save = useSave()
  const files = documents.filter((file) => file.role !== 'knowledge')
  const documentOptions = [{ value: '', label: 'Select a document' }, ...files.map((file) => ({ value: file.id, label: file.name }))]
  return <Panel title="Addenda and revisions" subtitle="Compare source versions, review downstream impact, and supersede full replacements." action={<IconAction icon={GitCompareArrows} label="Compare versions" disabled={files.length < 2 || Boolean(pending)} onClick={() => setCompare(true)} />}>
    {addenda.length ? <div className="record-list">{[...addenda].reverse().map((item) => {
      const activePair = [item.old_document_id, item.new_document_id].every((id) => files.some((file) => file.id === id && file.active))
      return <article key={item.id} className="record"><div className="item-head"><div><h3>{docName(item.old_document_id)} <span className="muted">to</span> {docName(item.new_document_id)}</h3><p className="meta">{item.changes.length} change groups · {item.affected_requirement_ids.length} requirements · {item.affected_task_ids.length} tasks · {item.affected_draft_ids.length} drafts</p></div><Badge value={item.status} /></div>
        <p className="muted">{item.rationale}</p>
        <details className="details"><summary>Source changes and impact</summary><p>Pricing impact · {human(item.pricing_impact)}</p>
          {item.changes.map((change, index) => <div className="change" key={index}><strong>{human(change.type)}</strong><div className="button-row">{change.old_block_ids.map((id, i) => <button key={id} className="button quiet small" onClick={() => source({ block_id: id })}>Old source {i + 1}</button>)}{change.new_block_ids.map((id, i) => <button key={id} className="button quiet small" onClick={() => source({ block_id: id })}>New source {i + 1}</button>)}</div></div>)}
          <ul>{item.affected_requirement_ids.map((id) => <li key={id}>Requirement · {requirementName(id)}</li>)}{item.affected_task_ids.map((id) => <li key={id}>Task · {tasks.find((task) => task.id === id)?.title ?? id}</li>)}{item.affected_draft_ids.map((id) => <li key={id}>Draft · {requirementName(drafts.find((draft) => draft.id === id)?.requirement_id ?? id)}</li>)}</ul>
          {item.review_rationale && <p>Review rationale · {item.review_rationale}</p>}
        </details>
        <div className="button-row">{item.status !== 'reviewed' ? <button className="button secondary small" disabled={Boolean(pending)} onClick={() => setAcknowledge(item)}>Acknowledge changes</button> : activePair && <button className="button secondary small" disabled={Boolean(pending)} onClick={() => setReplace(item)}>Supersede original</button>}</div>
      </article>
    })}</div> : <NoRecords title="No version comparisons">{files.length < 2 ? 'Upload two bid versions to compare them.' : 'Select the original and revised documents to see the changes.'}</NoRecords>}
    {compare && <Dialog title="Compare document versions" onClose={() => setCompare(false)}><Form submit="Compare versions" fields={[
      { name: 'old_document_id', label: 'Original version', options: documentOptions, required: true }, { name: 'new_document_id', label: 'Revised version', options: documentOptions, required: true },
      { name: 'rationale', label: 'Comparison rationale', type: 'textarea', required: true },
    ]} onSubmit={(values) => void save('/addenda/compare', values, 'Comparing document source…', 'Version comparison recorded.', () => setCompare(false))} /></Dialog>}
    {acknowledge && <Dialog title="Acknowledge addendum changes" onClose={() => setAcknowledge(undefined)}><Form submit="Acknowledge changes" fields={[{ name: 'rationale', label: 'Review rationale', type: 'textarea', required: true }]} onSubmit={(v) => void save(`/addenda/${acknowledge.id}/acknowledge?${new URLSearchParams(v)}`, undefined, 'Saving acknowledgement…', 'Addendum changes acknowledged.', () => setAcknowledge(undefined))} /></Dialog>}
    {replace && <Dialog title="Supersede the original document" onClose={() => setReplace(undefined)}>
      <p className="muted">This deactivates requirements from {docName(replace.old_document_id)} and invalidates associated drafts. Use it only when {docName(replace.new_document_id)} fully replaces that document. Complete extraction and review of the replacement first.</p>
      <Form submit="Supersede original" fields={[{ name: 'rationale', label: 'Replacement rationale', type: 'textarea', required: true }]} onSubmit={(v) => void save(`/documents/${replace.old_document_id}/supersede`, { ...v, replacement_document_id: replace.new_document_id }, 'Superseding document…', 'Original document superseded.', () => setReplace(undefined))} />
    </Dialog>}
  </Panel>
}

export function KnowledgePage() {
  const { documents, docName, source } = useWorkspace()
  const { pending } = useActions()
  const save = useSave()
  const [submitted, setSubmitted] = useState<UploadResult[]>([])
  const [approval, setApproval] = useState<Document>()
  const [results, setResults] = useState<{ items: Block[]; mode: string }>()
  const files = documents.filter((item) => item.role === 'knowledge')
  const eligible = files.filter((file) => file.active && file.approved && (!file.expires_at || new Date(file.expires_at).getTime() > Date.now()))
  return <div className="stack">
    <Panel title="Knowledge library" subtitle="Approve company sources for this workspace before they can support AI drafts." action={<UploadButton knowledge result={setSubmitted} />}>
      {files.length ? <div className="record-list">{files.map((file) => <FileCard key={file.id} file={file}>
        <Badge value={file.approved ? eligible.includes(file) ? 'approved' : 'expired' : file.owner ? 'revoked' : 'pending'} />
        {file.owner && <span className="meta">{file.owner}{file.expires_at && ` · Expires ${dateTime(file.expires_at)}`}</span>}
        <IconAction icon={ClipboardCheck} label="Review knowledge" disabled={!file.active || !file.block_count || Boolean(pending)} onClick={() => setApproval(file)} />
        {file.rationale && <details className="details full-width"><summary>Approval rationale</summary><p>{file.rationale}</p></details>}
      </FileCard>)}</div> : <Empty title="No knowledge sources yet" icon={<BookOpen size={24} />}>Upload policies, certifications or approved reference material.</Empty>}
    </Panel>
    <UploadResults rows={submitted} />
    <Panel title="Evidence search" subtitle={`${eligible.length} eligible ${eligible.length === 1 ? 'source' : 'sources'} in this workspace.`} action={<button className="button secondary" disabled={!eligible.length || Boolean(pending)} onClick={() => void save<{ indexed: number }>('/knowledge/index', undefined, 'Ollama is indexing approved sources…', (data) => `${data.indexed} source blocks indexed.`)}>Index approved sources</button>}>
      <Form submit="Search evidence" fields={[{ name: 'query', label: 'Search query', required: true, maxLength: 4000 }, { name: 'k', label: 'Maximum results', type: 'number', min: 1, max: 15, value: '8', required: true }]}
        onSubmit={(v) => void save('/knowledge/search', { query: v.query, k: Number(v.k) }, 'Searching approved evidence…', 'Evidence search complete.', setResults)} />
      {results && <div className="search-results"><div className="item-head"><h3>{results.items.length} results</h3><Badge value={results.mode} /></div>
        {results.items.length ? <div className="record-list">{results.items.map((b) => <button className="citation" key={b.id} onClick={() => source({ block_id: b.id })}><FileSearch size={17} /><span><strong>{docName(b.document_id)} · {b.locator}</strong><q>{b.text}</q></span></button>)}</div> : <p className="muted">No matching approved evidence was returned.</p>}
      </div>}
    </Panel>
    {approval && <Dialog title="Review knowledge source" onClose={() => setApproval(undefined)}><p className="muted">{approval.name}</p><Form submit="Save knowledge decision" fields={[
      { name: 'approved', label: 'Decision', options: [{ value: 'true', label: 'Approve for use' }, { value: 'false', label: 'Revoke or withhold' }], value: approval.approved ? 'true' : undefined },
      { name: 'owner', label: 'Knowledge owner', value: approval.owner, required: true },
      { name: 'expires_at', label: 'Expiry in local time', type: 'datetime-local', value: localInput(approval.expires_at) },
      { name: 'rationale', label: 'Rationale', type: 'textarea', required: true },
    ]} onSubmit={(v) => void save(`/documents/${approval.id}/knowledge-approval`, { ...v, approved: v.approved === 'true', expires_at: v.expires_at ? new Date(v.expires_at).toISOString() : null }, 'Saving knowledge decision…', 'Knowledge decision recorded.', () => { setApproval(undefined); setResults(undefined) })} /></Dialog>}
  </div>
}
