import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { chromium } from '../.runtime/browser-test/node_modules/playwright-core/index.mjs'

const url = 'http://127.0.0.1:5173'
const long = 360_000
const browser = await chromium.launch({ channel: process.env.RFP_TEST_BROWSER || 'msedge' })
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, acceptDownloads: true })
const page = await context.newPage()
page.setDefaultTimeout(20_000)
const errors = []
page.on('pageerror', (error) => errors.push(error.message))
const button = (name, scope = page) => scope.getByRole('button', { name, exact: true })
const dialog = (name) => page.getByRole('dialog', { name, exact: true })
const label = (name, scope = page) => scope.getByLabel(name, { exact: false })
async function note(text) {
  const notice = page.getByRole('status').filter({ hasText: text })
  await notice.waitFor({ timeout: long })
  return notice.textContent()
}
const visible = (text) => page.getByText(text, { exact: true }).first().waitFor()
const nav = (name) => page.getByRole('navigation').getByRole('link', { name, exact: true }).click()

async function upload(filename, contents, role = 'bid') {
  const knowledge = role === 'knowledge'
  const title = knowledge ? 'Upload knowledge' : 'Upload documents'
  await button(title).click()
  const modal = dialog(title)
  if (role === 'addendum') await label('Document role', modal).selectOption(role)
  await modal.locator('input[type=file]').setInputFiles({ name: filename, mimeType: 'text/plain', buffer: Buffer.from(contents) })
  await button('Upload and parse', modal).click()
  await note('Upload processed')
}

async function extract(filename) {
  const card = page.locator('article').filter({ has: page.getByRole('heading', { name: filename, exact: true }) }).first()
  await button('Extract requirements', card).click()
  const modal = dialog('Extract requirements')
  await label('Run targeted recall', modal).uncheck()
  await button('Start extraction', modal).click()
  await note('Extraction queued')
  const run = page.locator('section').filter({ has: page.getByRole('heading', { name: 'Extraction runs', exact: true }) })
    .locator('article').filter({ has: page.getByRole('heading', { name: filename, exact: true }) }).first()
  await run.getByText('Complete', { exact: true }).waitFor({ timeout: long })
  assert.match(await run.textContent(), /[1-9]\d* new requirements/)
}

async function fillReview(row) {
  await button('Review', row).click()
  const modal = dialog('Review requirement')
  await label('Review decision', modal).selectOption('accepted')
  await label('Disposition', modal).selectOption('compliant')
  await label('Human-reviewed response', modal).fill('Reviewed and supported by the applicable policy.')
  await label('Review rationale', modal).fill('Verified against the quoted source and applicable policy.')
  await button('Save requirement review', modal).click()
  await note('Requirement review saved')
}

async function form({ open, title, fields, submit, success }) {
  await button(open).click()
  const modal = dialog(title)
  for (const [name, value] of Object.entries(fields)) {
    const input = label(name, modal)
    if (await input.evaluate((element) => element.tagName === 'SELECT')) await input.selectOption(value)
    else await input.fill(value)
  }
  await button(submit, modal).click()
  await note(success)
}

try {
  await page.goto(url)
  await visible('Local API connected')
  await page.getByRole('link', { name: 'AI Configuration' }).click()
  await button('Cloud Models').click()
  await visible('This installation runs locally. Ollama handles extraction, issue analysis and drafting.')
  await button('Ollama').click()
  const chosen = 'qwen3.5:4b'
  for (const model of ['qwen3:4b', chosen]) {
    const use = button(`Use ${model}`)
    await use.waitFor()
    if (await use.textContent() !== 'In use') {
      await use.click()
      await page.getByRole('status').filter({ hasText: `${model} · Ready` }).waitFor({ timeout: long })
      assert.equal(await use.textContent(), 'In use')
    }
  }
  await page.getByRole('navigation').getByRole('link', { name: 'Workspaces', exact: true }).click()
  console.log('AI Configuration switched between installed models and showed local-only cloud settings')
  await button('New workspace').first().click()
  const title = `Browser RFQ test ${Date.now()}`
  const create = dialog('Create workspace')
  await label('Opportunity title', create).fill(title)
  await label('Event type', create).selectOption('RFQ')
  await label('Customer', create).fill('QA procurement')
  await button('Create workspace', create).click()
  await page.getByRole('heading', { name: title, exact: true }).waitFor()
  const workspaceId = new URL(page.url()).hash.split('/')[1]
  console.log(`Workspace ${workspaceId} created through the browser`)
  await page.screenshot({ path: '.runtime/browser-overview.png' })

  await nav('Documents')
  const originalText = 'The supplier shall retain audit logs for 30 days.'
  await upload('original.txt', originalText)
  const original = page.locator('article').filter({ has: page.getByRole('heading', { name: 'original.txt' }) }).first()
  const [originalDownload] = await Promise.all([page.waitForEvent('download'), button('Original', original).click()])
  assert.equal(await readFile(await originalDownload.path(), 'utf8'), originalText)
  await button('View source', original).click()
  const source = dialog('Document source')
  await source.getByText(originalText, { exact: true }).waitFor()
  await button('Add requirement from block', source).click()
  const manual = dialog('Add a requirement')
  await label('Requirement statement', manual).fill('Confirm the audit log retention period.')
  await label('Rationale', manual).fill('Track the retention policy separately for manual review.')
  await button('Add requirement', manual).click()
  await manual.waitFor({ state: 'hidden' })
  await button('Close dialog', source).click()
  await upload('revision.txt', 'The supplier shall retain audit logs for 90 days.', 'addendum')
  await extract('original.txt')
  await extract('revision.txt')
  await button('View source coverage').first().click()
  await dialog('Source coverage').getByText('Classified', { exact: true }).waitFor()
  await button('Close dialog', dialog('Source coverage')).click()
  console.log('Uploaded, parsed and downloaded real source files, added a manual requirement, and extracted both bid versions with Ollama')

  await nav('Compliance')
  await visible('Confirm the audit log retention period.')
  const filter = label('Search requirements')
  const rows = page.getByRole('row').filter({ has: button('Review') })
  await filter.fill('retention period')
  const first = rows.first()
  await first.getByRole('button', { name: /Source evidence/ }).click()
  const evidence = dialog('Source evidence')
  assert.equal(await evidence.locator('mark').textContent(), originalText)
  await button('Close dialog', evidence).click()
  await filter.fill('')
  const machineRows = page.getByRole('row').filter({ hasText: /30 days|90 days/ }).filter({ has: button('Review') })
  assert.ok(await machineRows.count() >= 2)
  await machineRows.first().getByRole('checkbox').check()
  await machineRows.last().getByRole('checkbox').check()
  await button('Analyze selected').click()
  await button('Run issue analysis', dialog('Analyze selected requirements')).click()
  const analysis = await note(/issues saved/)
  const issues = button('Review issue')
  const issueCount = await issues.count()
  assert.equal(issueCount, Number(analysis.match(/^(\d+) issues saved/)[1]))
  if (!issueCount) await visible('No issue findings')
  for (let index = 0; index < issueCount; index++) {
    await issues.nth(index).click()
    const issue = dialog('Review issue')
    await label('Decision', issue).selectOption('confirmed')
    await label('Review rationale', issue).fill('The two documents specify different retention periods.')
    await button('Save issue review', issue).click()
    await note('Issue review recorded')
  }
  for (let index = 0, count = await rows.count(); index < count; index++) await fillReview(rows.nth(index))
  console.log(`Verified highlighted citations and requirement reviews. Live issue analysis returned ${issueCount} verified ${issueCount === 1 ? 'finding' : 'findings'}.`)

  await nav('Documents')
  const comparison = dialog('Compare document versions')
  await button('Compare versions').click()
  await label('Original version', comparison).selectOption({ label: 'original.txt' })
  await label('Revised version', comparison).selectOption({ label: 'revision.txt' })
  await label('Comparison rationale', comparison).fill('The addendum replaces the retention terms.')
  await button('Compare versions', comparison).click()
  await note('Version comparison recorded')
  await form({ open: 'Acknowledge changes', title: 'Acknowledge addendum changes', fields: { 'Review rationale': 'Compared the changed source blocks.' }, submit: 'Acknowledge changes', success: 'Addendum changes acknowledged' })
  await form({ open: 'Supersede original', title: 'Supersede the original document', fields: { 'Replacement rationale': 'The revised source explicitly replaces the original.' }, submit: 'Supersede original', success: 'Original document superseded' })

  await nav('Knowledge')
  await upload('policy.txt', 'Our security policy retains audit logs for 90 days. Audit logs are retained for 90 days after creation.', 'knowledge')
  await form({ open: 'Review knowledge', title: 'Review knowledge source', fields: { 'Knowledge owner': 'Policy owner', 'Rationale': 'Approved as an authoritative reference for this opportunity.' }, submit: 'Save knowledge decision', success: 'Knowledge decision recorded' })
  await button('Index approved sources').click()
  await note(/[1-9]\d* source blocks indexed/)
  await label('Search query').fill('audit log retention')
  await button('Search evidence').click()
  await note('Evidence search complete')
  await visible('Hybrid')
  await page.getByRole('button', { name: /policy\.txt · Line/ }).click()
  await dialog('Source evidence').getByText(/Our security policy/).waitFor()
  await button('Close dialog', dialog('Source evidence')).click()

  await nav('Responses')
  await label('Accepted requirement').selectOption({ index: 1 })
  await button('Generate draft').click()
  const draft = dialog('Review response draft')
  await draft.waitFor({ timeout: long })
  assert.ok(await draft.locator('.citation').count(), 'Expected at least one verified draft citation')
  await label('Review decision', draft).selectOption('accepted')
  await label('Review rationale', draft).fill('Verified the quoted approved knowledge.')
  await button('Save draft review', draft).click()
  await note('Draft review saved')
  console.log('Verified version comparison and supersession, live embedding and hybrid search, and live cited draft generation and review')

  await nav('Tasks & clarifications')
  await form({ open: 'Add task', title: 'Add task', fields: { 'Task title': 'Confirm retention policy owner', 'Owner': 'QA reviewer' }, submit: 'Save task', success: 'Task saved' })
  await form({ open: 'Edit task', title: 'Edit task', fields: { 'Status': 'closed', 'Resolution': 'Policy owner confirmed ownership.' }, submit: 'Save task', success: 'Task saved' })
  await form({ open: 'Add clarification', title: 'Add clarification', fields: { 'Clarification question': 'When does retention start?', 'Status': 'closed', 'Answer': 'On creation of an audit log.' }, submit: 'Save clarification', success: 'Clarification saved' })
  await form({ open: 'Edit clarification', title: 'Edit clarification', fields: { 'Notes': 'Verified by reviewer.' }, submit: 'Save clarification', success: 'Clarification saved' })

  await nav('Review & export')
  for (const role of ['SME', 'finance', 'legal', 'security', 'executive']) {
    await form({ open: 'Record decision', title: 'Record specialist decision', fields: { 'Review role': role, 'Reviewer': 'QA reviewer', 'Rationale': 'Reviewed the retained requirements for pilot purposes.' }, submit: 'Save decision', success: 'Specialist decision recorded' })
  }
  assert.equal(await page.locator('.validation-metrics strong').first().textContent(), '0')
  await form({ open: 'Record submission', title: 'Record external submission', fields: { 'Submission method': 'Customer portal', 'Submitted version': '1', 'Submission date and time': '2026-12-01T11:00', 'Confirmation or reference': 'QA receipt 123' }, submit: 'Save submission', success: 'Submission receipt recorded' })
  await form({ open: 'Record outcome', title: 'Record bid outcome', fields: { 'Outcome': 'won', 'Customer feedback': 'QA outcome only', 'Lessons learned': 'Review cited evidence.' }, submit: 'Save outcome', success: 'Outcome recorded' })
  const [archive] = await Promise.all([page.waitForEvent('download'), page.getByRole('button', { name: /Complete pilot package/ }).click()])
  assert.equal((await readFile(await archive.path())).subarray(0, 2).toString(), 'PK')
  await nav('Audit log')
  await label('Filter audit actions').selectOption('pilot_export')
  await page.locator('.audit-record summary').getByText('Pilot export', { exact: true }).waitFor()
  console.log('Verified work item edits, all five approvals, external submission and outcome records, ZIP download and audit history')

  await page.setViewportSize({ width: 390, height: 844 })
  await button('Open navigation').click()
  await nav('Overview')
  await page.getByRole('heading', { name: title, exact: true }).waitFor()
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true)
  await page.screenshot({ path: '.runtime/browser-mobile.png' })

  const revisedTitle = `${title} updated`
  await form({ open: 'Edit workspace', title: 'Edit workspace', fields: { 'Opportunity title': revisedTitle, 'Owner': 'Browser reviewer' }, submit: 'Save changes', success: 'Workspace updated' })
  await page.getByRole('heading', { name: revisedTitle, exact: true }).waitFor()
  await visible('Browser reviewer')
  await button('Delete workspace').click()
  await button('Cancel', dialog('Delete workspace')).click()
  await page.getByRole('heading', { name: revisedTitle, exact: true }).waitFor()

  await page.setViewportSize({ width: 1440, height: 1000 })
  await nav('Workspaces')
  await form({ open: `Edit ${revisedTitle}`, title: 'Edit workspace', fields: { 'Due date': '2027-01-14', 'Region': 'APAC' }, submit: 'Save changes', success: 'Workspace updated' })
  await button(`Delete ${revisedTitle}`).click()
  await button('Move to Trash', dialog('Delete workspace')).click()
  await note('Workspace moved to Trash')
  assert.equal(await page.getByRole('link', { name: `Open ${revisedTitle}`, exact: true }).count(), 0)
  await page.goto(`${url}/#/${workspaceId}/overview`)
  await page.getByRole('alert').filter({ hasText: 'Workspace not found' }).waitFor()
  await nav('Workspaces')
  await page.getByRole('link', { name: 'Trash', exact: true }).click()
  await button(`Restore ${revisedTitle}`).click()
  await note('Workspace restored')
  assert.equal(await button(`Restore ${revisedTitle}`).count(), 0)
  await page.getByRole('link', { name: 'Active workspaces', exact: true }).click()
  await page.getByRole('link', { name: `Open ${revisedTitle}`, exact: true }).click()
  await page.getByRole('heading', { name: revisedTitle, exact: true }).waitFor()
  await visible('APAC')
  await nav('Documents')
  const restoredDocument = page.getByRole('article')
    .filter({ has: page.getByRole('heading', { name: 'revision.txt', exact: true }) })
    .filter({ has: button('Original') })
  const [restoredDownload] = await Promise.all([page.waitForEvent('download'), button('Original', restoredDocument).click()])
  assert.equal(await readFile(await restoredDownload.path(), 'utf8'), 'The supplier shall retain audit logs for 90 days.')
  assert.deepEqual(errors, [])
  console.log(`Browser end-to-end passed for ${workspaceId}, including mobile editing, deletion, stale links, and restoration with records intact`)
} catch (error) {
  await page.screenshot({ path: '.runtime/browser-failure.png', fullPage: true }).catch(() => {})
  console.error('Browser test failed at', page.url())
  throw error
} finally {
  await browser.close()
}
