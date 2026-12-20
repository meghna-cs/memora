import { expect, test } from '@playwright/test';

const publicSite = 'http://localhost:15174';

test('public homepage renders, links to key sections, and makes no API requests', async ({ page }, info) => {
  const requests: string[] = [];
  page.on('request', (request) => requests.push(request.url()));
  await page.setViewportSize({ width: 1440, height: 980 });
  await page.goto(publicSite);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('One shared engineering memory for every AI agent.');
  await expect(page.getByRole('figure', { name: 'Example memory flow' })).toContainText('Claude Code');
  await expect(page.getByRole('heading', { name: 'Give each agent the same project memory.' })).toBeVisible();
  await page.getByRole('link', { name: 'See how it works' }).click();
  await expect(page).toHaveURL(/#how-it-works$/);
  await expect(page.getByRole('heading', { name: 'Connect agents' })).toBeVisible();
  await expect(page.getByText(/Automatic recall and saving depend/)).toBeVisible();
  await page.getByRole('navigation', { name: 'Product navigation' }).getByRole('link', { name: 'Features' }).click();
  await expect(page).toHaveURL(/#features$/);
  for (const name of ['Dead-End Firewall', 'Architecture Guardian', 'RepoMentor', 'ReviewDNA', 'IncidentMemory', 'Agent Handoff OS']) {
    await expect(page.getByRole('heading', { name })).toBeVisible();
  }
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: info.outputPath('homepage-desktop.png'), fullPage: true });
  expect(requests.every((url) => url.startsWith(`${publicSite}/`) && !new URL(url).pathname.startsWith('/api'))).toBe(true);
  await page.getByRole('banner').getByRole('link', { name: 'Get started' }).click();
  await expect(page).toHaveURL(`${publicSite}/signup`);
});

test('mobile homepage fits the viewport and the main navigation is keyboard reachable', async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(publicSite);
  await expect(page.getByRole('navigation', { name: 'Product navigation' })).toBeVisible();
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.screenshot({ path: info.outputPath('homepage-mobile.png'), fullPage: true });
  await page.keyboard.press('Tab');
  await expect(page.getByRole('link', { name: 'Skip to content' })).toBeFocused();
  await page.setViewportSize({ width: 320, height: 720 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
});

test('public account pages are reachable and use labelled fields', async ({ page }, info) => {
  await page.goto(publicSite);
  await page.getByRole('link', { name: 'Login', exact: true }).click();
  await expect(page).toHaveURL(`${publicSite}/login`);
  await expect(page.getByRole('heading', { name: 'Log in to MEMORA' })).toBeVisible();
  await expect(page.getByLabel('Email')).toBeEnabled();
  await expect(page.getByLabel('Password', { exact: true })).toBeEnabled();
  await page.getByRole('link', { name: 'Create an account' }).click();
  await expect(page).toHaveURL(`${publicSite}/signup`);
  await expect(page.getByLabel('Confirm password')).toBeEnabled();
  await page.screenshot({ path: info.outputPath('signup.png'), fullPage: true });
});

test('production preview blocks both dashboard routes and direct API reads', async ({ page, request }) => {
  const apiRequests: string[] = [];
  page.on('request', (entry) => {
    if (new URL(entry.url()).pathname.startsWith('/api')) apiRequests.push(entry.url());
  });
  for (const route of ['/app', '/app/memory/demo-record']) {
    await page.goto(`${publicSite}${route}`);
    await expect(page).toHaveURL(`${publicSite}/login`);
    await expect(page.getByRole('heading', { name: 'Log in to MEMORA' })).toBeVisible();
    await expect(page.getByRole('navigation', { name: 'Main navigation' })).toHaveCount(0);
  }
  for (const endpoint of ['/api/projects', '/api/projects/memora/memories', '/api/geniffy/status']) {
    const response = await request.get(`${publicSite}${endpoint}`);
    expect(response.status()).toBe(404);
    expect(await response.text()).toBe('');
  }
  expect(apiRequests.length).toBeGreaterThan(0);
  expect(apiRequests.every((url) => new URL(url).pathname === '/api/auth/me')).toBe(true);
});

test('demo owner signs in, restores a session, loads real local metadata and signs out', async ({ page, request }) => {
  test.skip(!process.env.MEMORA_TEST_LOCAL_BACKEND, 'Enable the isolated local FastAPI server for this check.');
  expect((await request.get('/api/projects')).status()).toBe(401);
  await page.goto('/app/projects');
  await expect(page).toHaveURL(/\/login$/);
  await page.getByLabel('Email').fill('demo-owner@example.com');
  await page.getByLabel('Password', { exact: true }).fill('browser-test-owner-password');
  const status = page.waitForResponse((response) => response.url().endsWith('/api/geniffy/status'));
  await page.getByRole('button', { name: 'Log in' }).click();
  expect(await (await status).json()).toMatchObject({ key_configured: false, connected: false });
  await expect(page).toHaveURL(/\/app\/projects$/);
  const memoraProject = page.getByRole('list', { name: 'Registered projects' }).getByRole('heading', { name: 'MEMORA' });
  await expect(memoraProject).toBeVisible();
  await page.reload();
  await expect(memoraProject).toBeVisible();
  await page.getByRole('button', { name: 'Sign out' }).click();
  await expect(page).toHaveURL(/\/login$/);
  expect((await page.request.get('/api/projects')).status()).toBe(401);
});

test('registration validates inputs and a new account cannot access demo data', async ({ page }) => {
  test.skip(!process.env.MEMORA_TEST_LOCAL_BACKEND, 'Enable the isolated local FastAPI server for this check.');
  await page.goto('/signup');
  const email = `browser-${Date.now()}@example.com`;
  const password = 'browser-user-test-password';
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByLabel('Confirm password').fill('another-browser-test-password');
  await page.getByRole('button', { name: 'Create account' }).click();
  await expect(page.getByRole('alert')).toHaveText('Passwords must match.');
  await page.getByLabel('Confirm password').fill(password);
  await page.getByRole('button', { name: 'Create account' }).click();
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByRole('status')).toContainText('If registration completed');
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password', { exact: true }).fill('another-browser-test-password');
  await page.getByRole('button', { name: 'Log in' }).click();
  await expect(page.getByRole('alert')).toHaveText('Invalid email or password.');
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Log in' }).click();
  await expect(page).toHaveURL(/\/app\/workspaces$/);
  await expect(page.getByText(email)).toBeVisible();
  await expect(page.getByText('You do not belong to any workspaces yet.')).toBeVisible();
  expect((await page.request.get('/api/projects/memora')).status()).toBe(403);
  expect(await page.evaluate(() => localStorage.length)).toBe(0);
});
