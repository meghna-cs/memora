# Local setup

MEMORA is a loopback-only development application. Start it from the repository root. Install Python 3.12+ and Node 22.9+. The implementation also runs on the Python 3.11.9 version available in the development workspace.

## Credentials

Keep the existing root .env file. A new checkout can copy .env.example and set GENIFFY_API_KEY to a restricted key for GENIFFY_SPACE_ID. The configured MVP space is team_nova. Backend environment variables take precedence over .env. The dashboard displays only whether a credential is configured. Keep keys out of screenshots, source, and Git.

DATABASE_URL defaults to a repository-local SQLite file. FRONTEND_ORIGIN defaults to http://localhost:5173. The example host and port correspond to the loopback flags in the launch commands. Keep those ports for the default Vite proxy. Only the configured space can use the backend credential. Each coding agent uses its own restricted key through the native MCP endpoint.

Settings displays a validated expiry when Geniffy returns one. Set the optional, non-secret `MEMORA_KEY_EXPIRES_ON` date if the owner has confirmed the expiry and Geniffy does not return it. MEMORA labels that value as operator-supplied.

## Windows

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
npm --prefix frontend ci
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

## macOS and Linux

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements-dev.txt
npm --prefix frontend ci
.venv/bin/python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

In a second terminal run `npm --prefix frontend run dev`. Open http://localhost:5173. The backend API specification is available at http://127.0.0.1:8000/docs.

## Tests and build

- From the root, run `<venv-python> -m pytest backend/tests demo -q` for the offline suite.
- Run `npm run check` for the original proof's syntax checks, and `npm --prefix frontend run build` for the TypeScript check and production build.
- Run `npx playwright install chromium` from `frontend/` if a supported browser is not installed. Run `npx playwright test` there for the isolated dashboard test.
- For an installed Chrome, set `MEMORA_BROWSER_CHANNEL=chrome`. To include the live browser test, set `MEMORA_LIVE_UI` to a recorded demo run ID and `MEMORA_TEST_PYTHON` to the full path of your virtual-environment Python.
- The [demo guide](demo.md) covers opt-in live writes and native MCP diagnostics.
