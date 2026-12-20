import { expect, test } from '@playwright/test';

test('offline navigation, empty data, filters, validation and request errors', async ({ page }) => {
  let releaseList: () => void = () => {};
  const release = new Promise<void>((resolve) => { releaseList = resolve; });
  let waitForRecords = true;
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/auth/me') return route.fulfill({ json: { id: 'demo-owner', email: 'owner@example.com', demo_access: true } });
    if (path.endsWith('/geniffy/status')) return route.fulfill({ json: { connected: false, key_configured: false } });
    if (path.endsWith('/api/projects')) return route.fulfill({ json: [
      { id: 'memora', name: 'MEMORA', space: 'team_nova', repository: '', credential_configured: true },
    ] });
    if (path.endsWith('/benchmarks')) return route.fulfill({ json: [] });
    if (path.endsWith('/activity')) return route.fulfill({ status: 503, json: { detail: 'Geniffy could not be reached.' } });
    if (path.endsWith('/memories') && waitForRecords) await release;
    return route.fulfill({ json: { items: [], total: 0, categories: {} } });
  });
  await page.goto('/app');
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible();
  await expect(page.getByRole('status', { name: 'Loading section' }).first()).toBeVisible();
  waitForRecords = false;
  releaseList();
  await expect(page.getByText('Geniffy could not be reached.')).toBeVisible();
  await page.getByRole('link', { name: 'Memory Explorer' }).click();
  await expect(page.getByRole('heading', { name: 'Memory Explorer' })).toBeVisible();
  await expect(page.getByText('No engineering records match this view.')).toBeVisible();
  const filtered = page.waitForRequest((request) => new URL(request.url()).searchParams.get('category') === 'FAILED_APPROACH');
  await page.getByRole('combobox', { name: 'Type', exact: true }).selectOption('FAILED_APPROACH');
  await filtered;
  await page.getByRole('button', { name: 'Add record' }).click();
  await page.getByRole('button', { name: 'Submit to Geniffy' }).click();
  expect(await page.getByLabel('Title').evaluate((input) => (input as HTMLInputElement).validity.valueMissing)).toBe(true);
  for (const name of ['Projects', 'Review Queue', 'Agent Handoffs', 'Workflow Studio', 'Analytics', 'Settings']) {
    await page.getByRole('navigation').getByRole('link', { name }).click();
    await expect(page.getByRole('heading', { name, exact: true })).toBeVisible();
  }
});

test('deleting a source removes it from cached Overview before the refresh returns', async ({ page }) => {
  const deleted = { id: 'discarded', title: 'Discarded source', type: 'DECISION', summary: 'Test only' };
  const retained = { id: 'retained', title: 'Retained source', type: 'DECISION', summary: 'Test only' };
  let removed = false;
  let release!: () => void;
  const blocked = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/auth/me') return route.fulfill({ json: { id: 'demo-owner', email: 'owner@example.com', demo_access: true } });
    if (path === '/api/projects') return route.fulfill({ json: [{ id: 'memora', name: 'MEMORA', space: 'team_nova' }] });
    if (path.endsWith('/geniffy/status')) return route.fulfill({ json: { connected: false } });
    if (path.endsWith('/memories/discarded')) {
      if (route.request().method() === 'DELETE') {
        removed = true;
        return route.fulfill({ status: 204 });
      }
      return route.fulfill({ json: deleted });
    }
    if (path.endsWith('/memories')) {
      if (removed) await blocked;
      const items = removed ? [retained] : [deleted, retained];
      return route.fulfill({ json: { items, total: items.length } });
    }
    return route.fulfill({ json: { items: [], total: 0, categories: {} } });
  });
  try {
    await page.goto('/app');
    await page.getByRole('link', { name: /Discarded source/ }).click();
    await page.getByRole('button', { name: 'Delete Geniffy source' }).click();
    await page.getByRole('button', { name: 'Confirm source deletion' }).click();
    await expect(page.getByRole('heading', { name: 'Memory Explorer' })).toBeVisible();
    await page.getByRole('navigation').getByRole('link', { name: 'Overview' }).click();
    await expect(page.getByRole('link', { name: /Retained source/ })).toBeVisible();
    await expect(page.getByRole('link', { name: /Discarded source/ })).toHaveCount(0);
    await expect(page.getByText('Refreshing…').first()).toBeVisible();
  } finally {
    release();
  }
});

test('mobile workspace, project dialog, workflow submission, and safe deletion', async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const record = {
    id: 'source1', type: 'ARCHITECTURE', title: 'Separate the audit store', summary: 'A test decision', details: '',
    source_agent: 'Agent A', learning_status: 'learned', created_at: '2026-12-18T00:00:00Z', updated_at: '2026-12-18T00:00:00Z',
  };
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/auth/me') return route.fulfill({ json: { id: 'demo-owner', email: 'owner@example.com', demo_access: true } });
    const method = route.request().method();
    if (path.endsWith('/geniffy/status')) return route.fulfill({ json: { space: 'team_nova', connected: false } });
    if (path.endsWith('/api/projects') && method === 'GET') return route.fulfill({ json: [
      { id: 'memora', name: 'MEMORA', space: 'team_nova', repository: '', credential_configured: true },
    ] });
    if (path.endsWith('/benchmarks')) return route.fulfill({ json: [] });
    if (method === 'DELETE') return route.fulfill({ status: 204 });
    if (method === 'POST') return route.fulfill({ status: 201, json: record });
    if (path.endsWith('/memories/source1')) return route.fulfill({ json: record });
    return route.fulfill({ json: { items: [], total: 0 } });
  });
  await page.goto('/app');
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await expect(page.getByRole('button', { name: 'Sign out' })).toBeVisible();
  await page.screenshot({ path: info.outputPath('mobile-overview.png'), fullPage: true });
  await page.getByRole('link', { name: 'Start with project memory' }).click();
  await expect(page.getByLabel('Task or error')).toBeFocused();
  await expect(page.getByRole('combobox', { name: 'Recall mode' })).toHaveValue('briefing');
  await page.getByRole('navigation', { name: 'Main navigation' }).getByRole('link', { name: 'Projects' }).click();
  await page.getByRole('button', { name: 'Register project' }).click();
  const project = page.getByRole('dialog', { name: 'Register a project' });
  await expect(project).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(project).toHaveCount(0);
  await page.getByRole('button', { name: 'Register project' }).click();
  await project.getByLabel('Project name').fill('Mobile validation');
  await project.getByLabel('Project ID').fill('mobile-validation');
  await project.getByLabel('Geniffy space').fill('mobile_test');
  await project.getByRole('button', { name: 'Register project' }).click();
  await expect(page.getByText('Project registered.')).toBeVisible();
  await page.getByRole('navigation', { name: 'Main navigation' }).getByRole('link', { name: 'Workflow Studio' }).click();
  await page.getByRole('link', { name: /Architecture Guardian/ }).click();
  await page.getByRole('button', { name: 'Create record' }).click();
  const form = page.getByRole('dialog', { name: 'Create Architecture Guardian record' });
  for (const title of ['Title', 'Decision', 'Context', 'Alternatives, one per line', 'Trade-offs', 'Consequences',
    'Source agent', 'File, issue or review reference', 'Evidence']) {
    await form.getByLabel(title, { exact: true }).fill(`Example ${title}`);
  }
  const submitted = page.waitForRequest((request) => request.method() === 'POST' && request.url().endsWith('/workflows'));
  await form.getByRole('button', { name: 'Save to Geniffy' }).click();
  expect((await submitted).postDataJSON().workflow).toBe('architecture');
  await expect(page.getByText('Source saved to Geniffy.', { exact: false })).toBeVisible();
  for (const title of ['RepoMentor', 'ReviewDNA', 'IncidentMemory']) {
    await page.getByRole('link', { name: title }).click();
    await expect(page.getByRole('heading', { name: title })).toBeVisible();
  }
  await page.goto('/app/memory/source1');
  await page.getByRole('button', { name: 'Delete Geniffy source' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click();
  await expect(page.getByRole('heading', { name: record.title })).toBeVisible();
  await page.getByRole('button', { name: 'Delete Geniffy source' }).click();
  const deletion = page.waitForRequest((request) => request.method() === 'DELETE');
  await page.getByRole('button', { name: 'Confirm source deletion' }).click();
  expect((await deletion).url()).toContain('/memories/source1');
  await expect(page).toHaveURL(/\/memory$/);
});

test('handoff continuation, fact correction, review and benchmark controls', async ({ page }) => {
  const handoff = {
    id: 'handoff1', type: 'HANDOFF', title: 'Review the new route', summary: 'Hand off verification',
    source_agent: 'Agent A', learning_status: 'learned', created_at: '2026-12-18T00:00:00Z', updated_at: '2026-12-18T00:00:00Z',
    handoff: { task: 'Review the new route', source_agent: 'Agent A', status: 'handoff_pending', completed: ['Defined route'],
      next_steps: ['Verify response'], blockers: [], verified_findings: [], failed_attempts: [], files_modified: [], related_memories: [] },
  };
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/auth/me') return route.fulfill({ json: { id: 'demo-owner', email: 'owner@example.com', demo_access: true } });
    if (path.endsWith('/api/projects')) return route.fulfill({ json: [
      { id: 'memora', name: 'MEMORA', space: 'team_nova', repository: '', credential_configured: true },
    ] });
    if (path.endsWith('/geniffy/status')) return route.fulfill({ json: { space: 'team_nova', connected: false } });
    if (path.endsWith('/review')) return route.fulfill({ json: { items: [{ id: 1, title: 'Draft rule', status: 'draft' }], review_first: false, drafts: 1 } });
    if (path.endsWith('/review/decided')) return route.fulfill({ json: { findings: [{ id: 2, title: 'Accepted rule', status: 'approved' }] } });
    if (path.endsWith('/memories/handoff1')) return route.fulfill({ json: handoff });
    if (path.endsWith('/facts/42')) return route.fulfill({ json: { memory: { text: 'Test fact' }, history: ['Prior fact'] } });
    if (route.request().method() !== 'GET') return route.fulfill({ json: {} });
    if (path.endsWith('/benchmarks')) return route.fulfill({ json: [] });
    return route.fulfill({ json: { items: [], total: 0 } });
  });
  await page.goto('/app/memory/handoff1');
  await expect(page.getByText('Unassigned')).toBeVisible();
  await page.getByRole('button', { name: 'Update handoff' }).click();
  await page.getByLabel('Receiving agent').fill('Agent B');
  await page.getByRole('combobox', { name: 'Status', exact: true }).selectOption('completed');
  const update = page.waitForRequest((request) => request.method() === 'PATCH' && request.url().endsWith('/handoffs/handoff1'));
  await page.getByRole('button', { name: 'Save handoff' }).click();
  expect((await update).postDataJSON().receiving_agent).toBe('Agent B');
  await page.goto('/app/facts/42');
  await expect(page.getByText('Prior fact', { exact: false })).toBeVisible();
  await page.getByLabel('Corrected statement').fill('Corrected test fact');
  const correction = page.waitForRequest((request) => request.method() === 'PATCH' && request.url().endsWith('/facts/42'));
  await page.getByRole('button', { name: 'Correct in Geniffy' }).click();
  expect((await correction).postDataJSON().text).toBe('Corrected test fact');
  await page.getByRole('navigation', { name: 'Main navigation' }).getByRole('link', { name: 'Review Queue' }).click();
  await expect(page.getByText('Draft rule', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Inspect' }).click();
  const evidence = page.getByRole('dialog', { name: 'Geniffy evidence' });
  await expect(evidence.getByRole('heading', { name: 'Draft rule' })).toBeVisible();
  await evidence.getByText('View Geniffy response').click();
  await expect(evidence.locator('pre')).toContainText('"status": "draft"');
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'Approved and rejected findings' }).click();
  await expect(page.getByText('Accepted rule')).toBeVisible();
  await page.getByRole('navigation', { name: 'Main navigation' }).getByRole('link', { name: 'Analytics' }).click();
  await page.getByRole('button', { name: 'Add manual trial' }).click();
  const trial = page.getByRole('dialog', { name: 'Record a manual measurement' });
  await trial.getByLabel('Trial identifier').fill('manual-check');
  await trial.getByLabel('Task').fill('Check route');
  await trial.getByLabel('Seconds').fill('0.005');
  await trial.getByLabel('Attempts', { exact: true }).fill('1');
  await trial.getByLabel('Repeated failures').fill('0');
  await trial.getByRole('button', { name: 'Record measurement' }).click();
  await expect(page.getByText('Measurement recorded.')).toBeVisible();
});

test('live dashboard displays the Geniffy-backed demo record and completed handoff', async ({ page }, info) => {
  const run = process.env.MEMORA_LIVE_UI;
  const email = process.env.MEMORA_LIVE_EMAIL;
  const password = process.env.MEMORA_LIVE_PASSWORD;
  test.skip(!run || !email || !password, 'Supply a completed live demo run ID and a demo owner account.');
  await page.goto('/app');
  await page.getByLabel('Email').fill(email!);
  await page.getByLabel('Password', { exact: true }).fill(password!);
  await page.getByRole('button', { name: 'Log in' }).click();
  await expect(page.getByText('Geniffy connected', { exact: true })).toBeVisible();
  await expect(page.getByRole('link', { name: /Demo artifact resolution/ }).first()).toBeVisible();
  await page.screenshot({ path: info.outputPath('desktop-overview.png'), fullPage: true });
  await page.getByRole('link', { name: 'Start with project memory' }).click();
  await page.getByLabel('Task or error').fill(`Continue demo artifact resolution ${run}`);
  const briefing = page.waitForResponse((response) => response.url().endsWith('/briefing') && response.request().method() === 'POST');
  await page.getByRole('button', { name: 'Retrieve' }).click();
  expect((await briefing).ok()).toBe(true);
  await expect(page.locator('pre.output').first()).toBeVisible();
  await page.getByRole('combobox', { name: 'Type', exact: true }).selectOption('VERIFIED_FIX');
  await page.getByRole('link', { name: new RegExp(`Demo artifact resolution ${run}`, 'i') }).click();
  await expect(page.getByRole('heading', { name: `Demo artifact resolution ${run}`, exact: true })).toBeVisible();
  await expect(page.getByText('MEMORA_DEMO_ASSET_DIR', { exact: false })).toBeVisible();
  await page.getByRole('navigation').getByRole('link', { name: 'Agent Handoffs' }).click();
  await page.getByRole('link', { name: new RegExp(`Continue demo artifact resolution ${run}`, 'i') }).click();
  await expect(page.getByRole('heading', { name: 'Transfer briefing' })).toBeVisible();
  await page.screenshot({ path: info.outputPath('live-handoff.png'), fullPage: true });
  await page.getByRole('button', { name: 'Update handoff' }).click();
  await expect(page.getByRole('combobox', { name: 'Status', exact: true })).toHaveValue('completed');
  if (process.env.MEMORA_LIVE_RECEIVER) {
    await expect(page.getByRole('textbox', { name: 'Receiving agent' })).toHaveValue(process.env.MEMORA_LIVE_RECEIVER);
  }
});
