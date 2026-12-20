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
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Log in' }).click();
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
  let connectionCreated = false;
  const connection = { id: 'fixture-connection', expires_at: 2000000000, connected_at: null };
  await page.route(`**${endpoint}/mcp-credential`, async (route) => {
    expect(route.request().method()).toBe('POST');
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
  const config = page.getByLabel('Codex configuration');
  await expect(config).toHaveValue(/url = "http:\/\/localhost:15173\/api\/mcp\/[\w-]+\/[\w-]+"/);
  await expect(config).toHaveValue(/bearer_token_env_var = "MEMORA_MCP_[A-F0-9]{32}"/);
  await page.getByRole('button', { name: 'Create connection token' }).click();
  await expect(page.getByRole('button', { name: 'Copy connection token' })).toBeVisible();
  await expect(config).not.toHaveValue(/browser-token-fixture/);
  await page.getByRole('button', { name: 'Revoke token' }).click();
  await page.getByRole('button', { name: 'Confirm revoke' }).click();
  await expect(page.getByRole('button', { name: 'Copy connection token' })).toHaveCount(0);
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
    await expect(page.getByRole('heading', { name: 'Connect Codex in VS Code' })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    if (width !== 820) {
      await page.evaluate(() => window.scrollTo(0, 0));
      await page.screenshot({ path: info.outputPath(`project-memory-${width}.png`), fullPage: true });
    }
  }
});

test('workspace creation, selection, rename and membership isolation in the authenticated app', async ({ page }) => {
  test.skip(!process.env.MEMORA_TEST_LOCAL_BACKEND, 'Enable the isolated local FastAPI server for this check.');
  await signUpAndLogin(page, 'workspace-owner');
  await expect(page.getByText('You do not belong to any workspaces yet.')).toBeVisible();
  await createWorkspace(page, 'Engineering');
  const engineeringUrl = page.url();
  await expect(page.getByLabel('Current workspace').locator('option:checked')).toHaveText('Engineering');
  await page.getByRole('button', { name: 'Rename workspace' }).click();
  const dialog = page.getByRole('dialog', { name: 'Rename workspace' });
  await dialog.getByLabel('Workspace name').fill('Product Engineering');
  await dialog.getByRole('button', { name: 'Rename workspace' }).click();
  await expect(page.getByRole('heading', { name: 'Product Engineering', exact: true })).toBeVisible();
  await expect(page).toHaveURL(engineeringUrl);
  await page.getByRole('link', { name: 'All workspaces' }).click();
  await createWorkspace(page, 'Infrastructure');
  await page.getByLabel('Current workspace').selectOption({ label: 'Product Engineering' });
  await expect(page).toHaveURL(engineeringUrl);
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Product Engineering', exact: true })).toBeVisible();
  expect((await page.request.get('/api/projects/memora')).status()).toBe(403);

  await page.getByRole('button', { name: 'Sign out' }).click();
  await signUpAndLogin(page, 'workspace-outsider');
  await expect(page.getByText('You do not belong to any workspaces yet.')).toBeVisible();
  await page.goto(engineeringUrl);
  await expect(page.getByRole('alert')).toHaveText('Workspace not found.');
  await expect(page.getByRole('button', { name: 'Rename workspace' })).toHaveCount(0);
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
  await expect(page.getByRole('navigation', { name: 'Project breadcrumbs' })).toContainText('Product workshop');
  await expect(page.getByRole('heading', { name: 'Release automation' })).toBeVisible();
  await expect(page.getByText('Pending provisioning')).toBeVisible();
  await expect(page.getByRole('link', { name: 'https://example.com/team/release' })).toBeVisible();

  await page.getByRole('button', { name: 'Edit project' }).click();
  const edit = page.getByRole('dialog', { name: 'Edit project' });
  await edit.getByLabel('Project name').fill('Release engineering');
  await edit.getByRole('button', { name: 'Edit project' }).click();
  await expect(page.getByText('Project updated.')).toBeVisible();
  await expect(page).toHaveURL(projectUrl);
  await page.getByRole('button', { name: 'Archive project' }).click();
  await expect(page.getByText('Project archived.')).toBeVisible();
  await page.getByRole('link', { name: 'Back to projects' }).click();
  await page.getByRole('link', { name: /Release engineering.*archived/i }).click();
  await page.getByRole('button', { name: 'Restore project' }).click();
  await expect(page.getByText('Project restored.')).toBeVisible();
  await expect(page.getByText('Pending provisioning')).toBeVisible();

  await page.getByRole('link', { name: 'All workspaces' }).click();
  await createWorkspace(page, 'Other workshop');
  await expect(page.getByText('This workspace has no projects yet.')).toBeVisible();
  await page.goto(`${page.url()}/projects/${projectId}`);
  await expect(page.getByRole('alert')).toHaveText('Project not found.');
  await expect(page.getByRole('button', { name: 'Edit project' })).toHaveCount(0);
  expect((await page.request.get('/api/projects/memora')).status()).toBe(403);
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
    await invitee.getByLabel('Email').fill(email);
    await invitee.getByLabel('Password', { exact: true }).fill(password);
    await invitee.getByRole('button', { name: 'Log in' }).click();
    await expect(invitee.getByRole('heading', { name: 'Workspace invitation' })).toBeVisible();
    await invitee.getByRole('button', { name: 'Accept invitation' }).click();
    await expect(invitee).toHaveURL(workspaceUrl);
    await expect(invitee.getByRole('link', { name: /Shared build/ })).toBeVisible();
    await expect(invitee.getByRole('button', { name: 'Create project' })).toHaveCount(0);
    await expect(invitee.getByRole('link', { name: 'Local demo' })).toHaveCount(0);
    expect(await invitee.evaluate(() => localStorage.length)).toBe(0);

    await page.reload();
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
