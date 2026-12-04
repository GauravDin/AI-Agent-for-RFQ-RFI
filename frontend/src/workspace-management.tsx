import { ApiError, send, type Workspace } from './api'
import { Dialog, Form, useActions } from './ui'

export function WorkspaceForm({ workspace, close, saved }: {
  workspace?: Workspace; close: () => void; saved: (workspace: Workspace) => void | Promise<void>
}) {
  const { run } = useActions()
  const editing = Boolean(workspace)
  const dueDate = workspace?.due_date
  const dateInput = !dueDate || /^\d{4}-\d{2}-\d{2}$/.test(dueDate)
  return <Dialog title={editing ? 'Edit workspace' : 'Create workspace'} onClose={close}>
    <Form submit={editing ? 'Save changes' : 'Create workspace'} fields={[
      { name: 'title', label: 'Opportunity title', value: workspace?.title, maxLength: 200, required: true, wide: true },
      { name: 'event_type', label: 'Event type', value: workspace?.event_type ?? 'RFP', options: ['RFP', 'RFQ', 'RFI', 'other'] },
      { name: 'customer', label: 'Customer', value: workspace?.customer },
      { name: 'owner', label: 'Owner', value: workspace?.owner },
      { name: 'business_unit', label: 'Business unit', value: workspace?.business_unit },
      { name: 'region', label: 'Region', value: workspace?.region },
      { name: 'currency', label: 'Currency', value: workspace?.currency },
      { name: 'confidentiality', label: 'Confidentiality', value: workspace?.confidentiality ?? 'confidential' },
      { name: 'due_date', label: 'Due date', value: dueDate, type: dateInput ? 'date' : 'text' },
      { name: 'status', label: 'Status', value: workspace?.status ?? 'intake' },
    ]} onSubmit={(values) => {
      values.title = values.title.trim()
      if (workspace) {
        const changed = Object.fromEntries(Object.entries(values).filter(([key, value]) => value !== (workspace[key as keyof Workspace] ?? '')))
        void run('Saving workspace…', () => send<Workspace>(`/api/workspaces/${workspace.id}`, {
          ...changed, expected_revision: workspace.revision ?? 1,
        }, 'PATCH'), saved, 'Workspace updated.')
      } else {
        void run('Creating workspace…', () => send<Workspace>('/api/workspaces', values), saved, 'Workspace created.')
      }
    }} />
  </Dialog>
}

export function DeleteWorkspaceDialog({ workspace, close, deleted }: {
  workspace: Workspace; close: () => void; deleted: () => void | Promise<void>
}) {
  const { run, pending, clear } = useActions()
  return <Dialog title="Delete workspace" onClose={close}>
    <p>Move <strong>{workspace.title}</strong> to Trash?</p>
    <p className="muted">Its documents, requirements, and audit history will be hidden from the active workspace. You can restore them together from Trash.</p>
    <div className="form-actions workspace-actions">
      <button className="button secondary" disabled={Boolean(pending)} onClick={() => { clear(); close() }}>Cancel</button>
      <button className="button danger" disabled={Boolean(pending)} onClick={() => void run('Moving workspace to Trash…',
        () => send(`/api/workspaces/${workspace.id}?expected_revision=${workspace.revision ?? 1}`, undefined, 'DELETE'),
        deleted, 'Workspace moved to Trash.')}>Move to Trash</button>
    </div>
  </Dialog>
}

export function EmptyTrashDialog({ workspaces, close, refresh }: {
  workspaces: Workspace[]; close: () => void; refresh: () => Promise<void>
}) {
  const { run, pending, clear } = useActions()
  const count = workspaces.length
  const expected_revisions = Object.fromEntries(workspaces.map((item) => [item.id, item.revision ?? 1]))
  return <Dialog title="Empty Workspace Trash" onClose={close}>
    <p>Permanently delete {count} {count === 1 ? 'workspace' : 'workspaces'} from Trash?</p>
    <p className="muted">Their documents, requirements, and audit history will be permanently removed.</p>
    <div className="form-actions workspace-actions">
      <button className="button secondary" disabled={Boolean(pending)} onClick={() => { clear(); close() }}>Cancel</button>
      <button className="button danger" disabled={Boolean(pending)} onClick={() => void run('Emptying Workspace Trash…', async () => {
        try {
          return await send<{ deleted_count: number }>('/api/workspaces/trash', { expected_revisions }, 'DELETE')
        } catch (error) {
          if (error instanceof ApiError && error.status === 409) {
            await refresh()
            close()
          }
          throw error
        }
      }, async () => { close(); await refresh() }, ({ deleted_count }) => `${deleted_count} ${deleted_count === 1 ? 'workspace' : 'workspaces'} permanently deleted.`)}>Delete all permanently</button>
    </div>
  </Dialog>
}
