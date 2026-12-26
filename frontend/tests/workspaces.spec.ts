import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';

const password = 'browser-workspace-test-password';

async function signUpAndLogin(page: Page, name: string) {
  const email = `${name}-${Date.now()}@example.com`;
  await page.goto('/signup');
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByLabel('Confirm password').fill(password);
  await page.getByRole('button', { name: 'Create account' }).click();
  await expect(page).toHaveURL(/\/login$/);
  const login = page.getByRole('form', { name: 'Log in', exact: true });
  await login.getByLabel('Email').fill(email);
  await login.getByLabel('Password', { exact: true }).fill(password);
  await login.getByRole('button', { name: 'Log in' }).click();
  await expect(page).toHaveURL(/\/app\/workspaces$/);
  return email;
}

async function createWorkspace(page: Page, name: string) {
  await page.getByRole('button', { name: 'Create workspace' }).click();
  const dialog = page.getByRole('dialog', { name: 'Create workspace' });
  await dialog.getByLabel('Workspace name').fill(name);
  await dialog.getByRole('button', { name: 'Create workspace' }).click();
  await expect(page.getByRole('heading', { name, exact: true })).toBeVisible();
}

test('project memory panel renders workspace save and recall responses', async ({ page }, info) => {
  test.skip(!process.env.MEMORA_TEST_LOCAL_BACKEND, 'Enable the isolated local FastAPI server for this check.');
  await signUpAndLogin(page, 'memory-owner');
  await createWorkspace(page, 'Pilot workspace');
  await page.getByRole('button', { name: 'Create project' }).click();
  const dialog = page.getByRole('dialog', { name: 'Create project' });
  await dialog.getByLabel('Project name').fill('Release pilot');
  await dialog.getByRole('button', { name: 'Create project' }).click();
  const link = page.getByRole('link', { name: /Release pilot/ });
  const href = await link.getAttribute('href');
  if (!href) throw new Error('Missing workspace project link');
  const endpoint = href.replace(/^\/app/, '/api');
  const record = { id: 'offline-source', title: 'Artifact manifest', learning_status: 'reading' };
  const items: typeof record[] = [];

  await page.route(`**${endpoint}`, async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...(await response.json()), memory_configured: true, mcp_available: true } });
  });
  const projectList = endpoint.slice(0, endpoint.lastIndexOf('/'));
  await page.route(`**${projectList}`, async (route) => {
    const response = await route.fetch();
    const rows = await response.json();
    await route.fulfill({ response, json: rows.map((row: object) => ({ ...row, mcp_available: true })) });
  });
  let connectionCreated = false;
  const connection = { id: 'fixture-connection', expires_at: 2000000000, connected_at: null as number | null,
    tool_count: null as number | null, agent: 'codex' };
  await page.route(`**${endpoint}/mcp-credential`, async (route) => {
    expect(route.request().method()).toBe('POST');
    expect(route.request().postDataJSON()).toEqual({ agent: 'codex' });
    connectionCreated = true;
    await route.fulfill({ json: { ...connection, token: 'browser-token-fixture' } });
  });
  await page.route(`**${endpoint}/mcp-credentials`, (route) => route.fulfill({ json: connectionCreated ? [connection] : [] }));
  await page.route(`**${endpoint}/mcp-credentials/${connection.id}`, async (route) => {
    expect(route.request().method()).toBe('DELETE');
    connectionCreated = false;
    await route.fulfill({ status: 204 });
  });
  await page.route(`**${endpoint}/memories`, async (route) => {
    if (route.request().method() === 'POST') {
      expect(route.request().postDataJSON()).toEqual({
        title: record.title, summary: 'Keep the violet manifest.', type: 'PROJECT_CONTEXT', source_agent: 'MEMORA',
      });
      items.push(record);
      await route.fulfill({ status: 201, json: record });
    } else {
      await route.fulfill({ json: { items } });
    }
  });
  await page.route(`**${endpoint}/search`, async (route) => {
    expect(route.request().postDataJSON()).toEqual({ cue: 'violet manifest' });
    await route.fulfill({ json: { memories: [{ id: 'offline-fact', text: 'Keep the violet manifest.' }] } });
  });

  await link.click();
  await expect(page.getByRole('heading', { name: 'Agent Connection Centre' })).toHaveCount(0);
  await page.getByRole('link', { name: 'All agent connections', exact: true }).click();
  await page.reload();
  await page.getByText('Set up a legacy single-project client').click();
  await page.getByRole('combobox', { name: 'Workspace', exact: true }).selectOption({ label: 'Pilot workspace' });
  await page.getByRole('combobox', { name: 'Project', exact: true }).selectOption({ label: 'Release pilot' });
  await page.getByRole('button', { name: 'Connect OpenAI Codex' }).last().click();
  await page.getByText('Configuration and PowerShell setup', { exact: true }).click();
  const config = page.getByLabel('OpenAI Codex configuration');
  await expect(config).toHaveValue(/url = "http:\/\/localhost:15173\/api\/mcp\/[\w-]+\/[\w-]+"/);
  await expect(config).toHaveValue(/bearer_token_env_var = "MEMORA_MCP_[A-F0-9]{32}"/);
  await page.getByRole('button', { name: 'Create connection token' }).click();
  await expect(page.getByRole('button', { name: 'Copy connection token' })).toBeVisible();
  await expect(config).not.toHaveValue(/browser-token-fixture/);
  await page.keyboard.press('Escape');
  await expect(page.getByText('Awaiting setup', { exact: true }).first()).toBeVisible();
  connection.connected_at = Math.floor(Date.now() / 1000);
  connection.tool_count = 15;
  await page.getByRole('button', { name: 'Refresh connection status' }).click();
  await expect(page.getByText('15 tools discovered')).toBeVisible();
  await page.route(`**${endpoint}/mcp-credentials`, (route) => route.fulfill({ json: [
    connection, { ...connection, id: 'legacy', agent: null }, { ...connection, id: 'pending', connected_at: null },
  ] }));
  await page.getByRole('button', { name: 'Refresh connection status' }).click();
  await expect(page.locator('dt', { hasText: 'Authenticated connections' }).locator('+ dd')).toHaveText('2');
  await page.unroute(`**${endpoint}/mcp-credentials`);
  await page.route(`**${endpoint}/mcp-credentials`, (route) => route.fulfill({ json: connectionCreated ? [connection] : [] }));
  await page.getByRole('button', { name: 'Refresh connection status' }).click();
  await expect(page.getByText('Connected', { exact: true }).first()).toBeVisible();
  await page.getByRole('button', { name: 'View requirements' }).click();
  await expect(page.getByRole('dialog', { name: 'Connect ChatGPT' })).toContainText('uses OAuth for private tools');
  await expect(page.getByRole('button', { name: 'Create connection token' })).toHaveCount(0);
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'Revoke token' }).click();
  await page.getByRole('button', { name: 'Confirm revoke' }).click();
  await expect(page.getByRole('button', { name: 'Copy connection token' })).toHaveCount(0);
  await page.goto(href);
  await expect(page.getByText('No project records have been saved from MEMORA.')).toBeVisible();
  await page.getByLabel('Memory title').fill(record.title);
  await page.getByLabel('What should the project remember?').fill('Keep the violet manifest.');
  await page.getByRole('button', { name: 'Save memory' }).click();
  await expect(page.getByText('Saved in Geniffy: Artifact manifest')).toBeVisible();
  await expect(page.getByRole('list', { name: 'Saved project records' })).toContainText(record.title);
  await page.getByLabel('Search project memory').fill('violet manifest');
  await page.getByRole('button', { name: 'Search memory' }).click();
  await expect(page.getByText('Keep the violet manifest.', { exact: true })).toBeVisible();
  for (const width of [1280, 820, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(page.getByRole('heading', { name: 'Release pilot' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Agent Connection Centre' })).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    if (width !== 820) {
      await page.evaluate(() => window.scrollTo(0, 0));
      await page.screenshot({ path: info.outputPath(`project-memory-${width}.png`), fullPage: true });
    }
  }
  await page.setViewportSize({ width: 1280, height: 900 });
  const navigation = page.getByRole('navigation', { name: 'Project navigation' });
  await expect(navigation.getByRole('link', { name: 'Overview', exact: true })).toHaveAttribute('aria-current', 'page');
  for (const [label, suffix, heading] of [
    ['Memory Explorer', 'memory', 'Memory Explorer'],
    ['Engineering Records', 'records', 'Engineering Records'],
    ['Learned Facts', 'facts', 'Learned Facts'],
    ['Search & Retrieval', 'search', 'Search shared knowledge'],
    ['Review Queue', 'review', 'Review Queue'],
    ['Agent Handoffs', 'handoffs', 'Agent Handoffs'],
    ['Analytics', 'analytics', 'Analytics'],
    ['Workflow Studio', 'workflows', 'Workflow Studio'],
  ]) {
    await navigation.getByRole('link', { name: label, exact: true }).click();
    await expect(navigation.getByRole('link', { name: label, exact: true })).toHaveAttribute('aria-current', 'page');
    expect(new URL(page.url()).pathname).toBe(`${href}/${suffix}`);
    await expect(page.getByRole('heading', { name: heading, exact: true })).toBeVisible();
    await expect(page.getByLabel('Switch workspace').locator('option:checked')).toHaveText('Pilot workspace · owner');
    await expect(page.getByLabel('Switch project').locator('option:checked')).toHaveText('Release pilot');
  }
  await expect(navigation.getByRole('link', { name: 'Agent Connections', exact: true })).toHaveCount(0);
  await page.goto(href + '/connections');
  await expect(page).toHaveURL('/app/agent-connections');
  await expect(page.getByRole('heading', { name: 'Your account connections' })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 900 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});

test('project owners can accept and decline queued Geniffy lessons', async ({ page }) => {
  test.skip(!process.env.MEMORA_TEST_LOCAL_BACKEND, 'Enable the isolated local FastAPI server for this check.');
  await signUpAndLogin(page, 'review-owner');
  await createWorkspace(page, 'Review workspace');
  await page.getByRole('button', { name: 'Create project' }).click();
  const create = page.getByRole('dialog', { name: 'Create project' });
  await create.getByLabel('Project name').fill('Review project');
  await create.getByRole('button', { name: 'Create project' }).click();
  const href = await page.getByRole('link', { name: /Review project/ }).getAttribute('href');
  if (!href) throw new Error('Missing workspace project link');
  const endpoint = href.replace(/^\/app/, '/api');

  let items = [
    { id: 11, title: 'Current lesson', status: 'current' },
    { id: 12, title: 'Draft lesson', status: 'draft' },
    { id: 13, title: 'Provider-protected lesson', status: 'current' },
  ];
  await page.route(`**${endpoint}`, async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...(await response.json()), memory_configured: true } });
  });
  await page.route(`**${endpoint}/review`, (route) => route.fulfill({ json: { items, waiting: items.length, drafts: 1 } }));
  await page.route(`**${endpoint}/review/lessons/*`, (route) => {
    const id = Number(route.request().url().split('/').at(-1));
    const action = id === 12 ? 'reject' : 'approve';
    expect(route.request().method()).toBe('POST');
    expect(route.request().postDataJSON()).toEqual({ action });
    if (id === 13) return route.fulfill({ status: 409, json: { detail: 'Project credential cannot decide lessons.' } });
    items = items.filter((item) => item.id !== id);
    return route.fulfill({ json: { action } });
  });
  await page.goto(`${href}/review`);

  const current = page.getByRole('listitem').filter({ hasText: 'Current lesson' });
  await current.getByRole('button', { name: 'Accept', exact: true }).click();
  await expect(current).toHaveCount(0);

  const draft = page.getByRole('listitem').filter({ hasText: 'Draft lesson' });
  await draft.getByRole('button', { name: 'Inspect' }).click();
  await page.getByRole('dialog', { name: 'Geniffy evidence' }).getByRole('button', { name: 'Decline' }).click();
  await expect(draft).toHaveCount(0);

  const protectedLesson = page.getByRole('listitem').filter({ hasText: 'Provider-protected lesson' });
  await protectedLesson.getByRole('button', { name: 'Accept', exact: true }).click();
  await expect(protectedLesson).toBeVisible();
  await expect(protectedLesson.getByRole('button', { name: 'Accept', exact: true })).toHaveCount(0);
  await expect(page.getByRole('link', { name: 'Geniffy Review' })).toBeVisible();
});

test('workspace creation, selection, rename and membership isolation in the authenticated app', async ({ page }) => {
  test.skip(!process.env.MEMORA_TEST_LOCAL_BACKEND, 'Enable the isolated local FastAPI server for this check.');
  const email = await signUpAndLogin(page, 'workspace-owner');
  const accountFooter = page.locator('.workspace-sidebar footer');
  await expect(accountFooter).toContainText(email);
  await expect(accountFooter.getByRole('button', { name: 'Sign out' })).toBeVisible();
  await expect(page.locator('.workspace-topbar')).not.toContainText(email);
  await expect(page.getByText('You do not belong to any workspaces yet.')).toBeVisible();
  await page.getByRole('link', { name: 'Agent Connections', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Agent Connections' })).toBeVisible();
  await expect(page.getByText('No active connections.')).toBeVisible();
  await page.getByRole('link', { name: 'Workspaces', exact: true }).first().click();
  await createWorkspace(page, 'Engineering');
  const engineeringUrl = page.url();
  await expect(page.getByLabel('Switch workspace').locator('option:checked')).toHaveText('Engineering · owner');
  await page.getByRole('button', { name: 'Rename workspace' }).click();
  const dialog = page.getByRole('dialog', { name: 'Rename workspace' });
  await dialog.getByLabel('Workspace name').fill('Product Engineering');
  await dialog.getByRole('button', { name: 'Rename workspace' }).click();
  await expect(page.getByRole('heading', { name: 'Product Engineering', exact: true })).toBeVisible();
  await expect(page).toHaveURL(engineeringUrl);
  await page.getByRole('link', { name: 'All workspaces' }).click();
  await createWorkspace(page, 'Infrastructure');
  await page.getByLabel('Switch workspace').selectOption({ label: 'Product Engineering · owner' });
  await expect(page).toHaveURL(engineeringUrl);
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Product Engineering', exact: true })).toBeVisible();
  expect((await page.request.get('/api/projects/memora')).status()).toBe(403);

  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: 'Open navigation' }).click();
  const mobileAccount = page.getByRole('dialog', { name: 'Workspace navigation' }).locator('footer');
  await expect(mobileAccount).toContainText(email);
  await mobileAccount.getByRole('button', { name: 'Sign out' }).click();
  await signUpAndLogin(page, 'workspace-outsider');
  await expect(page.getByText('You do not belong to any workspaces yet.')).toBeVisible();
  await page.goto(engineeringUrl);
  await expect(page.getByRole('alert')).toHaveText('Workspace not found.');
  await expect(page.getByRole('button', { name: 'Rename workspace' })).toHaveCount(0);
});

test('disconnected project shows its pages and reuses shared reads on navigation and focus', async ({ page }) => {
  test.skip(!process.env.MEMORA_TEST_LOCAL_BACKEND, 'Enable the isolated local FastAPI server for this check.');
  const now = Date.now();
  await page.clock.setFixedTime(now);
  await signUpAndLogin(page, 'disconnected-owner');
  await createWorkspace(page, 'Navigation workspace');
  await page.getByRole('button', { name: 'Create project' }).click();
  const dialog = page.getByRole('dialog', { name: 'Create project' });
  await dialog.getByLabel('Project name').fill('Disconnected project');
  await dialog.getByRole('button', { name: 'Create project' }).click();
  const projectLink = page.getByRole('link', { name: /Disconnected project/ });
  const root = (await projectLink.getAttribute('href'))!;
  const apiRoot = root.replace(/^\/app/, '/api');
  // The isolated demo backend omits the hosted workspace analytics routes.
  await page.route(`**${apiRoot}/benchmarks`, route => route.fulfill({ json: [] }));
  await page.route(`**${apiRoot}/retrievals`, route => route.fulfill({ json: { items: [] } }));
  const initialReads = [apiRoot, `${apiRoot}/benchmarks`, `${apiRoot}/retrievals`];
  const overviewResponses = Promise.all(initialReads.map(path => page.waitForResponse(response =>
    new URL(response.url()).pathname === path && response.request().method() === 'GET')));
  const nav = page.getByRole('navigation', { name: 'Project navigation' });
  const requests: string[] = [];
  const errors: string[] = [];
  const documents: string[] = [];
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname;
    if (request.resourceType() === 'document') documents.push(path);
    if (path.startsWith('/api/')) requests.push(path);
  });
  page.on('pageerror', (error) => errors.push(error.name));

  await projectLink.click();
  await expect(page).toHaveURL(root);
  for (const response of await overviewResponses) {
    expect(response.status()).toBe(200);
    await response.finished();
  }
  await expect(nav).toBeVisible();
  await expect(page.getByText('No dashboard retrievals recorded.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Save memory' })).toBeDisabled();
  await nav.getByRole('link', { name: 'Engineering Records', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Add record' })).toBeDisabled();
  await page.getByRole('combobox', { name: 'Type', exact: true }).selectOption('DECISION');
  await nav.getByRole('link', { name: 'Learned Facts', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Learned Facts', exact: true })).toBeVisible();
  await page.goBack();
  await expect(page.getByRole('combobox', { name: 'Type', exact: true })).toHaveValue('DECISION');
  await page.goForward();
  await expect(page.getByRole('heading', { name: 'Learned Facts', exact: true })).toBeVisible();

  for (const [label, heading] of [
    ['Memory Explorer', 'Memory Explorer'],
    ['Search & Retrieval', 'Search shared knowledge'],
    ['Review Queue', 'Review Queue'],
    ['Agent Handoffs', 'Agent Handoffs'],
    ['Analytics', 'Analytics'],
    ['Workflow Studio', 'Workflow Studio'],
  ]) {
    await nav.getByRole('link', { name: label, exact: true }).click();
    await expect(page.getByRole('heading', { name: heading, exact: true })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Project details', exact: true })).toHaveCount(0);
  }
  await expect(page.getByRole('button', { name: 'Create connection token' })).toHaveCount(0);
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect(page.getByRole('heading', { name: 'Workflow Studio', exact: true })).toBeVisible();
  expect(documents).toEqual([]);
  expect([...requests].sort()).toEqual(initialReads.sort());

  await page.route(`**${apiRoot}`, (route) => route.abort('failed'));
  await page.getByRole('button', { name: 'Check memory status' }).click();
  await expect(page.getByText(/Showing last loaded data/)).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Workflow Studio', exact: true })).toBeVisible();
  await page.unroute(`**${apiRoot}`);
  await page.route('**/api/auth/me', (route) => route.abort('failed'));
  await page.clock.setFixedTime(now + 31_000);
  await page.evaluate(() => {
    window.dispatchEvent(new Event('focus'));
    window.dispatchEvent(new Event('focus'));
  });
  await expect(page.getByText(/Could not check your session/)).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Workflow Studio', exact: true })).toBeVisible();
  expect(requests.filter((path) => path === '/api/auth/me')).toHaveLength(1);
  await page.unroute('**/api/auth/me');
  await page.goto(`${root}/handoffs`);
  await expect(page.getByRole('heading', { name: 'Agent Handoffs', exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('button', { name: 'New handoff' })).toBeDisabled();
  expect(errors).toEqual([]);
});

test('project deep links start independent reads and warm Overview returns without requests', async ({ page }) => {
  const workspacePath = '/api/workspaces/w';
  const projectPath = workspacePath + '/projects/p';
  const reads: string[] = [];
  const workspace = { id: 'w', name: 'Fixture workspace', role: 'owner' };
  const project = { id: 'p', workspace_id: 'w', name: 'Parallel project', provider_status: 'pending_provisioning' };
  let releaseWorkspace!: () => void;
  const workspaceGate = new Promise<void>((resolve) => { releaseWorkspace = resolve; });
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    reads.push(path);
    if (path === '/api/auth/me') return route.fulfill({ json: { id: 'fixture', email: 'owner@example.com' } });
    if (path === '/api/workspaces') return route.fulfill({ json: [workspace] });
    if (path === workspacePath) {
      await workspaceGate;
      return route.fulfill({ json: workspace });
    }
    if (path === workspacePath + '/projects') return route.fulfill({ json: [project] });
    if (path === projectPath) return route.fulfill({ json: project });
    if (path === projectPath + '/benchmarks') return route.fulfill({ json: [] });
    return route.fulfill({ json: { items: [] } });
  });
  await page.goto('/app/workspaces/w/projects/p');
  try {
    await expect.poll(() => reads.includes(projectPath), { timeout: 3000 }).toBe(true);
    await expect(page.getByRole('heading', { name: 'Parallel project' })).toHaveCount(0);
    expect(reads).toContain(workspacePath + '/projects');
  } finally {
    releaseWorkspace();
  }
  await expect(page.getByText('No dashboard retrievals recorded.')).toBeVisible();
  expect([...reads].sort()).toEqual([
    '/api/auth/me', '/api/workspaces', workspacePath, workspacePath + '/projects',
    projectPath, projectPath + '/benchmarks', projectPath + '/retrievals',
  ].sort());
  const coldReads = reads.length;
  const nav = page.getByRole('navigation', { name: 'Project navigation' });
  await nav.getByRole('link', { name: 'Learned Facts' }).click();
  await expect(page.getByRole('heading', { name: 'Learned Facts', exact: true })).toBeVisible();
  await nav.getByRole('link', { name: 'Overview' }).click();
  await expect(page.getByText('No dashboard retrievals recorded.')).toBeVisible();
  expect(reads.slice(coldReads)).toEqual([]);
  console.log(`Project navigation API reads: ${coldReads} cold, ${reads.length - coldReads} across tab switch and Overview revisit.`);
});

test('visited project screens reuse cached data until manual refresh or browser reload', async ({ page }) => {
  await page.clock.install();
  const base = '/api/workspaces/w/projects';
  const workspace = { id: 'w', name: 'Fixture workspace', role: 'owner' };
  const projects = ['first', 'second'].map((id) => ({
    id, workspace_id: 'w', name: id === 'first' ? 'First project' : 'Second project', memory_configured: true,
  }));
  const reads: string[] = [];
  let learned = 26;
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/auth/me') return route.fulfill({ json: { id: 'fixture', email: 'owner@example.com' } });
    reads.push(path);
    if (path === '/api/workspaces') return route.fulfill({ json: [workspace] });
    if (path === '/api/workspaces/w') return route.fulfill({ json: workspace });
    if (path === base) return route.fulfill({ json: projects });
    const project = projects.find(({ id }) => path === `${base}/${id}`);
    if (project) return route.fulfill({ json: project });
    if (path.endsWith('/facts')) return route.fulfill({ json: { total: path.startsWith(`${base}/first/`) ? learned : 8, memories: [] } });
    if (path.endsWith('/analytics')) return route.fulfill({ json: { categories: { VERIFIED_FIX: 0 } } });
    if (path.endsWith('/benchmarks')) return route.fulfill({ json: [] });
    return route.fulfill({ json: { items: [], total: 0 } });
  });
  const metric = (title: string) => page.locator('.stat').filter({ has: page.getByText(title, { exact: true }) }).locator('strong');
  await page.goto('/app/workspaces/w/projects/first');
  await expect(metric('Learned memories')).toHaveText('26');
  await expect(metric('Engineering records')).toHaveText('0');
  await expect(page.getByText('No project handoffs saved yet.')).toBeVisible();
  await page.getByRole('link', { name: 'Analytics', exact: true }).first().click();
  await expect(page.getByText('No structured engineering records saved for this project yet.')).toBeVisible();
  await page.getByRole('link', { name: 'Overview', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible();
  const switcher = page.getByRole('combobox', { name: 'Switch project' });
  await switcher.selectOption('second');
  await expect(metric('Learned memories')).toHaveText('8');
  await expect(page.getByText('No dashboard retrievals recorded.')).toBeVisible();
  await expect(page.getByText('Geniffy has no coding sessions for this space yet.')).toBeVisible();
  const before = reads.length;
  learned = 27;
  await page.clock.fastForward(6 * 60_000);
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await switcher.selectOption('first');
  await expect(metric('Learned memories')).toHaveText('26');
  expect(reads.slice(before)).toEqual([]);
  await page.getByRole('button', { name: 'Refresh project data' }).click();
  await expect(metric('Learned memories')).toHaveText('27');
  learned = 28;
  await page.reload();
  await expect(metric('Learned memories')).toHaveText('28');
});

test('pending agent connections stay idle until explicitly refreshed', async ({ page }) => {
  await page.clock.install();
  const path = '/api/account-agent-connections';
  let accountReads = 0;
  let legacyReads = 0;
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url()).pathname;
    if (url === '/api/auth/me') return route.fulfill({ json: { id: 'fixture', email: 'owner@example.com' } });
    if (url === path) {
      accountReads++;
      return route.fulfill({ json: [{ id: 'test-agent', agent: 'codex', projects: [],
        connected_at: accountReads === 1 ? null : 1, expires_at: 4102444800 }] });
    }
    if (url === '/api/agent-connections') legacyReads++;
    return route.fulfill({ json: [] });
  });
  await page.goto('/app/agent-connections');
  await expect(page.getByText('0 authenticated', { exact: true })).toBeVisible();
  await expect(page.getByText('No active connections.')).toBeVisible();
  await page.clock.runFor(31_000);
  expect([accountReads, legacyReads]).toEqual([1, 1]);
  const refreshed = page.waitForResponse((response) => new URL(response.url()).pathname === path);
  await page.getByRole('button', { name: 'Refresh account connections' }).click();
  await refreshed;
  await expect(page.getByText('1 authenticated', { exact: true })).toBeVisible();
  expect([accountReads, legacyReads]).toEqual([2, 1]);
  console.log('Agent Connections API reads: 2 initial, 0 over 31 seconds idle, 1 explicit refresh.');
});

test('workspace projects can be managed without provisioning or crossing workspace boundaries', async ({ page }) => {
  test.skip(!process.env.MEMORA_TEST_LOCAL_BACKEND, 'Enable the isolated local FastAPI server for this check.');
  await signUpAndLogin(page, 'project-owner');
  await createWorkspace(page, 'Product workshop');
  await expect(page.getByText('This workspace has no projects yet.')).toBeVisible();
  await page.getByRole('button', { name: 'Create project' }).click();
  const create = page.getByRole('dialog', { name: 'Create project' });
  await create.getByLabel('Project name').fill('Release automation');
  await create.getByLabel('Repository URL (optional)').fill('https://example.com/team/release');
  await create.getByRole('button', { name: 'Create project' }).click();
  await expect(page.getByText('Project created.')).toBeVisible();
  await page.getByRole('link', { name: /Release automation/ }).click();
  const projectUrl = page.url();
  const projectId = new URL(projectUrl).pathname.split('/').at(-1);
  await expect(page.getByLabel('Switch workspace').locator('option:checked')).toHaveText('Product workshop · owner');
  await expect(page.getByRole('heading', { name: 'Release automation' })).toBeVisible();
  await expect(page.getByText('Pending provisioning')).toBeVisible();
  await expect(page.getByRole('link', { name: 'https://example.com/team/release' })).toBeVisible();

  await page.getByRole('button', { name: 'Edit project' }).click();
  const edit = page.getByRole('dialog', { name: 'Edit project' });
  await edit.getByLabel('Project name').fill('Release engineering');
  await edit.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByText('Project updated.')).toBeVisible();
  await expect(page).toHaveURL(projectUrl);
  await page.getByRole('button', { name: 'Archive project' }).click();
  await expect(page.getByText('Project archived.')).toBeVisible();
  await expect(page.getByLabel('Switch project').locator('option:checked')).toHaveText('Release engineering · archived');
  await page.getByLabel('Switch workspace').selectOption({ label: 'Open workspace projects' });
  await page.getByRole('link', { name: /Release engineering.*archived/i }).click();
  await page.getByRole('button', { name: 'Restore project' }).click();
  await expect(page.getByText('Project restored.')).toBeVisible();
  await expect(page.getByText('Pending provisioning')).toBeVisible();

  await page.getByRole('link', { name: 'All workspaces' }).click();
  await createWorkspace(page, 'Other workshop');
  await expect(page.getByText('This workspace has no projects yet.')).toBeVisible();
  await page.goto(`${page.url()}/projects/${projectId}`);
  await expect(page.getByRole('alert')).toHaveText('Workspace project not found.');
  await expect(page.getByLabel('Switch project').locator('option:not(:disabled)')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Edit project' })).toHaveCount(0);
  expect((await page.request.get('/api/projects/memora')).status()).toBe(403);
});

test('managed provisioning updates only when checking project memory status', async ({ page }) => {
  test.skip(!process.env.MEMORA_TEST_LOCAL_BACKEND, 'Enable the isolated local FastAPI server for this check.');
  await page.goto('/app/workspaces');
  await page.getByLabel('Email').fill('demo-owner@example.com');
  await page.getByLabel('Password', { exact: true }).fill('browser-test-owner-password');
  await page.getByRole('button', { name: 'Log in' }).click();
  await expect(page).toHaveURL(/\/app\/workspaces$/);
  await createWorkspace(page, 'Managed memory');
  await page.getByRole('button', { name: 'Create project' }).click();
  const dialog = page.getByRole('dialog', { name: 'Create project' });
  await dialog.getByLabel('Project name').fill('Queued engineering project');
  await dialog.getByRole('button', { name: 'Create project' }).click();
  await expect(page.getByText('Project created.')).toBeVisible();
  let setup = 'queued';
  let reads = 0;
  await page.route(/\/api\/workspaces\/[^/]+\/projects\/[^/?]+$/, async (route) => {
    const response = await route.fetch();
    reads++;
    await route.fulfill({ response, json: { ...await response.json(), memory_setup: setup } });
  });
  await page.clock.install();
  await page.getByRole('link', { name: /Queued engineering project/ }).click();
  await expect(page.getByText('Queued', { exact: true })).toBeVisible();
  setup = 'provisioning';
  await page.clock.runFor(21_000);
  await expect(page.getByText('Queued', { exact: true })).toBeVisible();
  expect(reads).toBe(1);
  await page.getByRole('button', { name: 'Check memory status' }).click();
  await expect(page.getByText('Provisioning', { exact: true })).toBeVisible();
  setup = 'retrying';
  await page.getByRole('button', { name: 'Check memory status' }).click();
  await expect(page.getByText('Retrying', { exact: true })).toBeVisible();
  expect(reads).toBe(3);
});

test('hierarchical breadcrumbs switch context without reloading and fit long names on mobile', async ({ page }) => {
  test.skip(!process.env.MEMORA_TEST_LOCAL_BACKEND, 'Enable the isolated local FastAPI server for this check.');
  await page.goto('/app/workspaces');
  await page.getByLabel('Email').fill('demo-owner@example.com');
  await page.getByLabel('Password', { exact: true }).fill('browser-test-owner-password');
  await page.getByRole('button', { name: 'Log in' }).click();
  await expect(page).toHaveURL(/\/app\/workspaces$/);
  const crumb = page.getByRole('navigation', { name: 'Breadcrumb' });
  await expect(crumb.getByText('All workspaces')).toHaveAttribute('aria-current', 'page');
  await expect(crumb.getByRole('combobox')).toHaveCount(0);
  const projectNav = page.getByRole('navigation', { name: 'Project navigation' });
  await expect(projectNav).toHaveAccessibleDescription('Open a Project to Access');
  const analytics = projectNav.getByRole('link', { name: 'Analytics', exact: true });
  await expect(analytics).toBeVisible();
  await expect(analytics).toBeDisabled();
  expect(await analytics.getAttribute('href')).toBeNull();
  const workspace = 'Engineering ' + 'Observability'.repeat(9);
  await createWorkspace(page, workspace);
  const workspaceUrl = page.url();
  await expect(analytics).toBeDisabled();
  const project = 'Infrastructure ' + 'Reliability'.repeat(9);
  for (const name of [project, 'Release pilot B']) {
    await page.getByRole('button', { name: 'Create project' }).click();
    const dialog = page.getByRole('dialog', { name: 'Create project' });
    await dialog.getByLabel('Project name').fill(name);
    await dialog.getByRole('button', { name: 'Create project' }).click();
    await expect(page.getByRole('link', { name: new RegExp(name) })).toBeVisible();
  }
  await crumb.getByRole('link', { name: 'All workspaces' }).click();
  await createWorkspace(page, 'Empty testing workspace');
  const emptyUrl = page.url();
  await crumb.getByLabel('Switch workspace').selectOption({ label: `${workspace} · owner` });
  await expect(page).toHaveURL(workspaceUrl);
  await page.getByRole('link', { name: new RegExp(project) }).click();
  const firstUrl = page.url();
  await expect(projectNav).toHaveAccessibleDescription('');
  await expect(analytics).toBeEnabled();
  await analytics.click();
  const analyticsUrl = page.url();
  for (const width of [1280, 820, 390]) {
    await page.setViewportSize({ width, height: 860 });
    await expect(crumb.getByLabel('Switch workspace')).toBeVisible();
    await expect(crumb.getByLabel('Switch project').locator('option:checked')).toHaveText(project);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  }
  const documents: string[] = [];
  page.on('request', request => {
    if (request.resourceType() === 'document') documents.push(request.url());
  });
  await crumb.getByLabel('Switch project').selectOption({ label: 'Release pilot B' });
  await expect(page.getByRole('heading', { name: 'Release pilot B', exact: true })).toBeVisible();
  await expect(page).toHaveURL(/\/analytics$/);
  const toggle = page.getByRole('button', { name: 'Open navigation' });
  await toggle.click();
  const drawer = page.getByRole('dialog', { name: 'Workspace navigation' });
  await expect(drawer.getByRole('link', { name: 'Analytics', exact: true })).toHaveAttribute('aria-current', 'page');
  await page.keyboard.press('Escape');
  await expect(drawer).toHaveCount(0);
  await expect(toggle).toBeFocused();
  await page.setViewportSize({ width: 390, height: 470 });
  await toggle.click();
  expect(await drawer.evaluate((el) => el.scrollHeight > el.clientHeight)).toBe(true);
  await expect(drawer.getByRole('link', { name: 'Search & Retrieval' })).toBeVisible();
  await drawer.getByRole('link', { name: 'All agent connections', exact: true }).click();
  await expect(drawer).toHaveCount(0);
  await expect(page).toHaveURL('/app/agent-connections');
  await page.goBack();
  await expect(page).toHaveURL(/\/analytics$/);
  await page.goBack();
  await expect(page).toHaveURL(analyticsUrl);
  await expect(crumb.getByLabel('Switch project').locator('option:checked')).toHaveText(project);
  await page.goForward();
  await expect(page.getByRole('heading', { name: 'Release pilot B', exact: true })).toBeVisible();
  await crumb.getByLabel('Switch workspace').selectOption({ label: 'Empty testing workspace · owner' });
  await expect(page).toHaveURL(emptyUrl);
  await expect(crumb.getByLabel('Switch project')).toHaveCount(0);
  await expect(page.getByText('This workspace has no projects yet.')).toBeVisible();
  expect(documents).toEqual([]);
  await page.goto(firstUrl);
  await page.reload();
  await expect(crumb.getByLabel('Switch project').locator('option:checked')).toHaveText(project);

  await toggle.click();
  await drawer.getByRole('link', { name: 'MEMORA home' }).click();
  await expect(page).toHaveURL('/');
  await expect(page.getByRole('heading', { level: 1 })).toContainText('Your AI forgets.');
  await page.goBack();
  await expect(page).toHaveURL(firstUrl);
  await page.setViewportSize({ width: 1280, height: 860 });
  await page.locator('.workspace-sidebar').getByRole('link', { name: 'MEMORA home' }).click();
  await expect(page).toHaveURL('/');
});

async function createInvitation(page: Page, email: string) {
  await page.getByRole('button', { name: 'Invite member' }).click();
  const dialog = page.getByRole('dialog', { name: 'Invite member' });
  await dialog.getByLabel('Email').fill(email);
  await dialog.getByRole('button', { name: 'Create invitation' }).click();
  const link = dialog.getByLabel('Development invitation link');
  await expect(link).toBeVisible();
  const value = await link.inputValue();
  await dialog.getByRole('button', { name: 'Done' }).click();
  return value;
}

test('two accounts share projects through an invitation and can transfer ownership', async ({ page, browser }) => {
  test.skip(!process.env.MEMORA_TEST_LOCAL_BACKEND, 'Enable the isolated local FastAPI server for this check.');
  const ownerEmail = await signUpAndLogin(page, 'inviting-owner');
  await createWorkspace(page, 'Shared engineering');
  const workspaceUrl = page.url();
  await page.getByRole('button', { name: 'Create project' }).click();
  const project = page.getByRole('dialog', { name: 'Create project' });
  await project.getByLabel('Project name').fill('Shared build');
  await project.getByRole('button', { name: 'Create project' }).click();
  await expect(page.getByText('Project created.')).toBeVisible();
  await page.getByRole('button', { name: 'Create project' }).click();
  await project.getByLabel('Project name').fill('Restricted sibling');
  await project.getByRole('button', { name: 'Create project' }).click();
  await expect(page.getByRole('link', { name: /Restricted sibling/ })).toBeVisible();
  await page.getByRole('link', { name: 'Members and invitations' }).click();
  const membersUrl = page.url();
  const email = `invited-member-${Date.now()}@example.com`;
  const link = await createInvitation(page, email);
  await expect(page.getByText(email, { exact: true })).toBeVisible();

  const invitee = await browser.newPage({ viewport: { width: 390, height: 844 } });
  try {
    await invitee.goto(link);
    await invitee.getByRole('link', { name: 'Create an account' }).click();
    await invitee.getByLabel('Email').fill(email);
    await invitee.getByLabel('Password', { exact: true }).fill(password);
    await invitee.getByLabel('Confirm password').fill(password);
    await invitee.getByRole('button', { name: 'Create account' }).click();
    await expect(invitee).toHaveURL(/\/login$/);
    await expect(invitee.getByRole('heading', { name: 'Log in to MEMORA' })).toBeVisible();
    await invitee.getByLabel('Email').fill(email);
    await invitee.getByLabel('Password', { exact: true }).fill(password);
    await invitee.getByRole('button', { name: 'Log in' }).click();
    await expect(invitee.getByRole('heading', { name: 'Workspace invitation' })).toBeVisible();
    await invitee.getByRole('button', { name: 'Accept invitation' }).click();
    await expect(invitee).toHaveURL(workspaceUrl);
    await expect(invitee.getByText('This workspace has no projects yet.')).toBeVisible();
    await page.goto(workspaceUrl);
    await page.getByRole('link', { name: /Shared build/ }).click();
    await page.getByRole('link', { name: 'Project access', exact: true }).click();
    await page.getByRole('listitem').filter({ hasText: email }).getByRole('button', { name: 'Grant access' }).click();
    await expect(page.getByText('Project access granted.')).toBeVisible();
    await invitee.reload();
    await expect(invitee.getByRole('link', { name: /Shared build/ })).toBeVisible();
    await invitee.getByRole('link', { name: /Shared build/ }).click();
    await expect(invitee.getByLabel('Switch project').locator('option')).toHaveText(['Shared build']);
    await expect(invitee.getByLabel('Switch workspace').locator('option:checked')).toHaveText('Shared engineering · member');
    await expect(invitee.getByRole('button', { name: 'Create project' })).toHaveCount(0);
    await expect(invitee.getByRole('link', { name: 'Local demo' })).toHaveCount(0);
    expect(await invitee.evaluate(() => localStorage.length)).toBe(0);

    await page.goto(membersUrl);
    const row = page.locator('li').filter({ hasText: email }).filter({ has: page.getByRole('button', { name: 'Make admin' }) });
    await row.getByRole('button', { name: 'Make admin' }).click();
    await page.getByRole('button', { name: 'Confirm change role' }).click();
    await expect(page.getByRole('button', { name: 'Make member' })).toBeVisible();
    await page.getByRole('button', { name: 'Transfer ownership' }).click();
    await page.getByRole('button', { name: 'Confirm transfer ownership' }).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Transfer ownership' })).toHaveCount(0);

    await invitee.goto(membersUrl);
    const ownerRow = invitee.locator('li').filter({ hasText: ownerEmail });
    await ownerRow.getByRole('button', { name: 'Remove member' }).click();
    await invitee.getByRole('button', { name: 'Confirm remove member' }).click();
    await expect(ownerRow).toHaveCount(0);
    await page.reload();
    await expect(page.getByRole('alert')).toHaveText('Workspace not found.');

    const decline = await createInvitation(invitee, ownerEmail);
    await page.goto(decline);
    await page.getByRole('link', { name: 'Decline instead' }).click();
    await page.getByRole('button', { name: 'Decline invitation' }).click();
    await expect(page.getByRole('heading', { name: 'Invitation declined' })).toBeVisible();
    await expect(page).toHaveURL(/\/invitations\/decline$/);
  } finally {
    await invitee.close();
  }
});

test('account directory manages a legacy connection and configures a project from the dashboard', async ({ page }) => {
  const workspace = { id: 'workspace-a', name: 'Engineering' };
  const project = { id: 'project-a', name: 'Compiler', mcp_available: true, archived_at: null };
  const projectPath = '/api/workspaces/workspace-a/projects';
  const connection = { id: 'legacy-a', agent: null, project_id: project.id, project_name: project.name,
    workspace_id: workspace.id, workspace_name: workspace.name, expires_at: Math.floor(Date.now() / 1000) + 3600,
    connected_at: Math.floor(Date.now() / 1000), tool_count: 3 };
  let active = true;
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/auth/me') return route.fulfill({ json: { id: 'owner', email: 'owner@example.com' } });
    if (path === '/api/workspaces') return route.fulfill({ json: [workspace] });
    if (path === projectPath) return route.fulfill({ json: [project] });
    if (path === '/api/agent-connections' || path === projectPath + '/project-a/mcp-credentials') {
      return route.fulfill({ json: active ? [connection] : [] });
    }
    if (path === projectPath + '/project-a/mcp-credentials/legacy-a' && route.request().method() === 'DELETE') {
      active = false;
      return route.fulfill({ status: 204 });
    }
    return route.fulfill({ status: 404 });
  });
  await page.goto('/app/workspaces');
  await page.getByRole('link', { name: 'Agent Connections', exact: true }).click();
  await expect(page.getByText('Unspecified client')).toBeVisible();
  await expect(page.getByText('Engineering / Compiler')).toBeVisible();
  await expect(page.getByText(/3 tools discovered/)).toBeVisible();
  await page.getByRole('button', { name: 'Manage project connections' }).click();
  await expect(page.getByRole('combobox', { name: 'Project', exact: true })).toHaveValue(project.id);
  await page.getByRole('button', { name: 'Connect OpenAI Codex' }).last().click();
  await expect(page.getByRole('dialog')).toContainText('/api/mcp/workspace-a/project-a');
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'Revoke connection', exact: true }).click();
  await page.getByRole('button', { name: 'Confirm revoke' }).click();
  await expect(page.getByText('No active connections.')).toBeVisible();
  await expect(page).toHaveURL(/\/app\/agent-connections$/);
});

test('account setup creates a digest only, grants and removes projects and revokes', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-write', 'clipboard-read']);
  const projects = ['Alpha', 'Beta'].map((name) => ({ name, id: name, mcp_available: true }));
  const grants = new Set<string>();
  let created = false;
  let registrations = 0;
  let revoked = false;
  const path = '/api/account-agent-connections';
  function row() {
    return { id: 'fixture', agent: 'codex', projects: [...grants].map((id) => ({ id, name: id,
      workspace_id: 'w', workspace_name: 'Team' })), expires_at: 2000000000, revoked_at: revoked ? 1 : null };
  }
  await page.route('**/api/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url()).pathname;
    if (url === '/api/auth/me') return route.fulfill({ json: { id: 'owner', email: 'owner@example.com' } });
    if (url === '/api/workspaces') return route.fulfill({ json: [{ id: 'w', name: 'Team' }] });
    if (url === '/api/workspaces/w/projects') return route.fulfill({ json: projects });
    if (url === path && request.method() === 'POST') {
      expect(request.postDataJSON()).toEqual({ agent: 'codex', token_digest: expect.stringMatching(/^[0-9a-f]{64}$/) });
      registrations++;
      created = true;
      return route.fulfill({ json: row() });
    }
    if (url === path) return route.fulfill({ json: created ? [row()] : [] });
    if (url.startsWith(path + '/fixture/projects/w/')) {
      const id = url.split('/').at(-1)!;
      if (request.method() === 'PUT') grants.add(id);
      else grants.delete(id);
      return route.fulfill({ status: 204 });
    }
    if (url === path + '/fixture' && request.method() === 'DELETE') {
      revoked = true;
      return route.fulfill({ status: 204 });
    }
    return route.fulfill({ json: [] });
  });
  await page.goto('/app/agent-connections');
  const connect = page.getByRole('button', { name: 'Connect OpenAI Codex' });
  await expect(connect).toBeEnabled();
  await connect.evaluate((button: HTMLButtonElement) => {
    button.click(); button.click();
  });
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('No project access yet');
  await expect(dialog.locator('pre').first()).toContainText('/api/mcp/account');
  await expect(dialog).not.toContainText('memora_account_');
  await dialog.getByRole('combobox', { name: 'Grant access in' }).selectOption('w');
  for (const project of projects) {
    await dialog.getByRole('listitem').filter({ hasText: project.name }).getByText('Grant access').click();
    await expect(dialog.getByText('Team / ' + project.name)).toBeVisible();
  }
  await dialog.getByRole('button', { name: 'Remove access' }).first().click();
  await expect(dialog.getByText('Team / Alpha')).toHaveCount(0);
  for (const [id, key] of [['cursor', 'mcpServers'], ['windsurf', 'serverUrl'], ['copilot', 'servers'], ['gemini', 'httpUrl']]) {
    await dialog.getByLabel('Setup guide').selectOption(id);
    await expect(dialog.locator('.setup-snippet').nth(1)).toContainText(key);
    await expect(dialog.locator('.setup-snippet').nth(1)).not.toContainText('memora_account_');
  }
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBeTruthy();
  await dialog.getByRole('button', { name: 'Close dialog' }).click();
  await expect(dialog.getByText('Close before copying?')).toBeVisible();
  await dialog.getByRole('button', { name: 'Keep setting up' }).click();
  await page.keyboard.press('Escape');
  await dialog.getByRole('button', { name: 'Close without copying' }).click();
  await page.getByRole('button', { name: 'Manage access', exact: true }).click();
  await expect(dialog.getByRole('button', { name: 'Copy account credential' })).toHaveCount(0);
  await page.mouse.click(1, 1);
  await expect(dialog).toHaveCount(0);

  expect(registrations).toBe(1);
  await page.getByRole('button', { name: 'Connect OpenAI Codex' }).click();
  await dialog.getByRole('button', { name: 'Copy account credential' }).click();
  await expect(dialog.getByRole('button', { name: 'Credential copied' })).toBeDisabled();
  expect(await page.evaluate(async () => (await navigator.clipboard.readText()).startsWith('memora_account_'))).toBeTruthy();
  await dialog.getByRole('button', { name: 'Close dialog' }).click();
  await expect(dialog).toHaveCount(0);
  await page.getByText('Revoke agent', { exact: true }).click();
  await page.getByText('Revoke all access').click();
  await expect(page.getByText('Revoked', { exact: true })).toBeVisible();
});

test('account cards scroll independently and show the two latest revocations', async ({ page }) => {
  const active = Array.from({ length: 7 }, (_, index) => ({
    id: `active-${index}`, agent: 'codex', connected_at: index < 6 ? 100 : null,
    expires_at: 2000000000, revoked_at: null as number | null, projects: [],
  }));
  const revoked = [10, 30, 20, 5].map((time) => ({ ...active[0], id: `old-${time}`, revoked_at: time }));
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/auth/me') return route.fulfill({ json: { id: 'owner', email: 'owner@example.com' } });
    if (path === '/api/account-agent-connections') {
      return route.fulfill({ json: [revoked[0], ...active, ...revoked.slice(1)] });
    }
    if (path === '/api/account-agent-connections/active-6' && route.request().method() === 'DELETE') {
      active[6].revoked_at = 40;
      return route.fulfill({ status: 204 });
    }
    return route.fulfill({ json: [] });
  });
  await page.goto('/app/agent-connections');
  const list = page.getByRole('region', { name: 'Account connection cards' });
  const heading = page.getByRole('heading', { name: 'Your account connections' });
  const refresh = page.getByRole('button', { name: 'Refresh account connections' });
  const count = page.getByText('6 authenticated', { exact: true });
  await expect(heading).toBeVisible();
  await expect(refresh).toBeVisible();
  await expect(count).toBeVisible();
  await expect(list.getByRole('heading')).toHaveText(
    [...active.map((row) => row.id), 'old-30', 'old-20'].map((id) => 'OpenAI Codex ' + id),
  );
  for (const width of [1280, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await list.scrollIntoViewIfNeeded();
    await list.evaluate((node) => { node.scrollTop = 0; });
    const initial = await list.evaluate((node) => Array.from(node.querySelectorAll('article')).filter(
      (card) => card.getBoundingClientRect().top < node.getBoundingClientRect().bottom).length);
    expect(initial).toBeGreaterThanOrEqual(4);
    expect(initial).toBeLessThanOrEqual(6);
    const headingTop = (await heading.boundingBox())?.y;
    const refreshTop = (await refresh.boundingBox())?.y;
    const countTop = (await count.boundingBox())?.y;
    await list.evaluate((node) => { node.scrollTop = node.scrollHeight; });
    expect(await list.evaluate((node) => node.scrollTop)).toBeGreaterThan(0);
    expect((await heading.boundingBox())?.y).toBe(headingTop);
    expect((await refresh.boundingBox())?.y).toBe(refreshTop);
    expect((await count.boundingBox())?.y).toBe(countTop);
  }
  const pending = list.getByRole('article').filter({ hasText: 'active-6' });
  await pending.getByRole('button', { name: 'Revoke agent' }).click();
  await page.getByRole('button', { name: 'Revoke all access' }).click();
  await expect(list.getByRole('heading')).toHaveText(
    [...active.map((row) => row.id), 'old-30'].map((id) => 'OpenAI Codex ' + id),
  );
  await expect(list.getByText('Revoked', { exact: true })).toHaveCount(2);
});
