import { defineConfig } from '@playwright/test';

const live = Boolean(process.env.MEMORA_LIVE_UI);
const localBackend = Boolean(process.env.MEMORA_TEST_LOCAL_BACKEND);
const python = process.env.MEMORA_TEST_PYTHON ?? 'python';
const dashboard = 'http://localhost:15173';
const backend = 'http://127.0.0.1:18080';

export default defineConfig({
  testDir: './tests',
  use: { baseURL: dashboard, channel: process.env.MEMORA_BROWSER_CHANNEL || undefined },
  webServer: [
    { command: 'npm run dev -- --port 15173 --strictPort', url: dashboard, env: { MEMORA_PROXY_PORT: '18080' } },
    { command: 'npm run build && npm run preview -- --port 15174 --strictPort', url: 'http://localhost:15174',
      env: { MEMORA_PROXY_PORT: '18080' } },
    ...(live || localBackend ? [{
      command: `"${python}" -m uvicorn ${localBackend ? 'backend.tests.browser_app' : 'backend.app.main'}:app --host 127.0.0.1 --port 18080`,
      cwd: '..', url: `${backend}/api/health`, env: {
        FRONTEND_ORIGIN: dashboard, MEMORA_LOAD_DOTENV: '0',
        ...(localBackend ? { GENIFFY_API_KEY: '', DATABASE_URL: 'sqlite:///:memory:', MEMORA_PROFILE: 'demo' } : {}),
      },
    }] : []),
  ],
});
