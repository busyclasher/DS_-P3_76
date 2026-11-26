// Real-session browser suite: the application against real, disposable PostgreSQL and
// MongoDB databases. Set DATABASE_URL, MONGO_URL and MONGO_DATABASE to those databases
// and PARKSMART_E2E=1 first; see docs/BROWSER_TESTING.md. Never point it at the team's data.
const path = require('node:path');
const { defineConfig } = require('@playwright/test');

const port = Number(process.env.PARKSMART_E2E_PORT || 8878);
const python = path.resolve(process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python');

module.exports = defineConfig({
  testDir: './tests/browser',
  testMatch: /real_session\.e2e\.cjs$/,
  timeout: 60000,
  workers: 1,
  reporter: [['list']],
  use: { baseURL: `http://127.0.0.1:${port}`, timezoneId: 'Asia/Singapore', viewport: { width: 1280, height: 900 } },
  webServer: {
    command: `"${python}" -m uvicorn app.main:app --host 127.0.0.1 --port ${port}`,
    url: `http://127.0.0.1:${port}/api/health`,
    reuseExistingServer: false,
    timeout: 60000,
    env: { ...process.env, PARKSMART_MODE: 'live' },
  },
});
