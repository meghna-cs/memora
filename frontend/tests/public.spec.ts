import { expect, test } from '@playwright/test';

const publicSite = 'http://localhost:15174';

test('homepage motion responds to the pointer and respects reduced motion', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.goto(publicSite);
  const home = page.locator('.motion-landing');
  const cta = page.locator('.public-actions .public-primary');
  const title = page.getByRole('heading', { level: 1 });
  await title.hover();
  await expect(title).toHaveCSS('scale', '1.035');
  const login = page.getByRole('banner').getByRole('link', { name: 'Login' });
  await login.hover();
  await expect(login).toHaveCSS('scale', '1.04');
  const flow = page.getByRole('figure', { name: 'Example memory flow' });
  await flow.hover({ position: { x: 35, y: 30 } });
  await expect(flow).toHaveCSS('transform', /^matrix3d/);
  await expect(cta).toBeVisible();
  await cta.hover({ position: { x: 8, y: 6 } });
  await expect(home).toHaveAttribute('data-pointer-active', '');
  await expect.poll(() => cta.evaluate((node) => getComputedStyle(node).transform)).not.toBe('matrix(1, 0, 0, 1, 0, 0)');
  const section = page.locator('.memory-index');
  await section.scrollIntoViewIfNeeded();
  await expect(section).toHaveAttribute('data-entered', '');
  await page.evaluate(() => window.scrollTo(0, 0));
  await expect(section).toHaveAttribute('data-entered', '');
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await expect(home).not.toHaveAttribute('data-pointer-active', '');
  await expect(page.locator('.hero-line').first()).toHaveCSS('animation-name', 'none');
  await expect(cta).toHaveCSS('transform', 'none');
  await cta.click();
  await expect(page).toHaveURL(publicSite + '/signup');
});

test('public homepage renders, links to key sections, and makes no API requests', async ({ page }, info) => {
  const requests: string[] = [];
  page.on('request', (request) => requests.push(request.url()));
  await page.setViewportSize({ width: 1440, height: 980 });
  await page.goto(publicSite);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/Your AI forgets\.\s*Keep what\s*you learned\./);
  await expect(page.getByRole('figure', { name: /Project memory/ })).toContainText('Claude Code');
  await expect(page.getByRole('heading', { name: 'The next session shouldn’t start from zero.' })).toBeVisible();
  const flow = page.getByRole('figure', { name: 'Example memory flow' });
  await expect(flow.getByRole('listitem')).toHaveText([
    'CodexSave a verified fix', 'Shared project memory', 'Claude CodeRetrieve it in a fresh session',
  ]);
  await page.getByRole('link', { name: 'See how it works' }).click();
  await expect(page).toHaveURL(/#how-it-works$/);
  await expect(page.getByRole('heading', { name: 'Connect your agent' })).toBeVisible();
  await expect(page.getByText('One connection. Explicit project access.')).toBeVisible();
  await page.getByRole('navigation', { name: 'Product navigation' }).getByRole('link', { name: 'What it remembers' }).click();
  await expect(page).toHaveURL(/#features$/);
  const index = page.getByRole('heading', { name: 'What MEMORA remembers' });
  await expect(index).toBeVisible();
  await expect(page.locator('.memory-index dt')).toHaveText([
    'Technical decisions', 'Failed approaches', 'Verified fixes', 'Learned facts', 'Engineering records', 'Agent handoffs',
  ]);
  const preview = page.getByRole('figure', { name: /Project memory/ });
  await preview.getByRole('button', { name: 'Event API', exact: true }).click();
  await preview.getByRole('button', { name: /Hashing the raw event payload/ }).click();
  await expect(preview.getByRole('heading', { name: 'Hashing the raw event payload' })).toBeVisible();
  await expect(preview).toContainText('Access scoped to Event API');
  await expect(preview.getByRole('button', { name: /Hashing the raw event payload/ })).toHaveAttribute('aria-pressed', 'true');
  await preview.getByRole('button', { name: 'Build platform', exact: true }).click();
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: info.outputPath('homepage-desktop.png'), fullPage: true });
  expect(requests.every((url) => url.startsWith(`${publicSite}/`) && !new URL(url).pathname.startsWith('/api'))).toBe(true);
  await page.getByRole('banner').getByRole('link', { name: 'Get started' }).click();
  await expect(page).toHaveURL(`${publicSite}/signup`);
});

test('navigating through the public homepage keeps the workspace session warm', async ({ page }) => {
  const documents: string[] = [];
  const reads: string[] = [];
  await page.clock.setFixedTime(new Date());
  page.on('request', (request) => {
    if (request.resourceType() === 'document') documents.push(request.url());
  });
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    reads.push(path);
    if (path === '/api/auth/me') return route.fulfill({ json: { id: 'warm-user', email: 'member@example.com' } });
    return route.fulfill({ json: [{ id: 'w', name: 'Warm workspace', role: 'owner' }] });
  });
  await page.goto('/app/workspaces');
  await expect(page.getByRole('link', { name: /Warm workspace/ })).toBeVisible();
  await page.getByRole('link', { name: 'MEMORA home' }).click();
  await expect(page.getByRole('heading', { level: 1 })).toContainText('Your AI forgets.');
  await page.getByRole('navigation', { name: 'Product navigation' }).getByRole('link', { name: 'Product', exact: true }).click();
  await expect(page).toHaveURL(/\/#product$/);
  await page.getByRole('banner').getByRole('link', { name: 'Login' }).click();
  await expect(page).toHaveURL(/\/app\/workspaces$/);
  await expect(page.getByRole('link', { name: /Warm workspace/ })).toBeVisible();
  expect(documents).toHaveLength(1);
  expect(reads).toEqual(['/api/auth/me', '/api/workspaces']);
});

test('product links from the login page navigate without a new document', async ({ page }) => {
  await page.route('**/api/auth/me', (route) => route.fulfill({ status: 401, json: {} }));
  const documents: string[] = [];
  page.on('request', (request) => {
    if (request.resourceType() === 'document') documents.push(request.url());
  });
  await page.goto('/login');
  await expect(page.getByRole('heading', { name: 'Log in to MEMORA' })).toBeVisible();
  await page.getByRole('link', { name: 'What it remembers' }).click();
  await expect(page).toHaveURL(/\/#features$/);
  await expect(page.getByRole('heading', { name: 'What MEMORA remembers' })).toBeInViewport();
  expect(documents).toHaveLength(1);
});

test('mobile homepage fits the viewport and the main navigation is keyboard reachable', async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(publicSite);
  await expect(page.getByRole('navigation', { name: 'Product navigation' })).toBeVisible();
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await expect(page.getByRole('figure', { name: 'Example memory flow' })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.screenshot({ path: info.outputPath('homepage-mobile.png'), fullPage: true });
  await page.keyboard.press('Tab');
  await expect(page.getByRole('link', { name: 'Skip to content' })).toBeFocused();
  await page.setViewportSize({ width: 768, height: 1024 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(768);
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
  await expect(page.locator('.workspace-sidebar footer').getByText(email)).toBeVisible();
  await expect(page.getByText('You do not belong to any workspaces yet.')).toBeVisible();
  expect((await page.request.get('/api/projects/memora')).status()).toBe(403);
  expect(await page.evaluate(() => localStorage.length)).toBe(0);
});

test('signup sends the email-bound code and shows the server rejection', async ({ page }) => {
  const code = `v1.1234567890.${'a'.repeat(64)}`;
  await page.route('**/api/auth/me', route => route.fulfill({ status: 401, json: {} }));
  await page.route('**/api/auth/register', route => {
    expect(route.request().postDataJSON()).toMatchObject({ email: 'approved@example.com', signup_code: code });
    return route.fulfill({ status: 403, json: { detail: 'Enter a valid signup code issued for this email address.' } });
  });
  await page.goto('/signup');
  await page.getByLabel('Email').fill('approved@example.com');
  await page.getByLabel('Password', { exact: true }).fill('fixture-password');
  await page.getByLabel('Confirm password').fill('fixture-password');
  await page.getByLabel('Signup code (if required)').fill(code);
  await page.getByRole('button', { name: 'Create account' }).click();
  await expect(page.getByRole('alert')).toHaveText('Enter a valid signup code issued for this email address.');
});
