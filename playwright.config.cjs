// Playwright configuration for the browser suite: the demo app with fixture responses, on desktop and mobile viewports.
const { defineConfig } = require('@playwright/test');

module.exports = defineConfig({
  testDir: './tests/browser',
  timeout: 30000,
  expect: { timeout: 7000 },
  workers: 1,
  forbidOnly: !!process.env.CI,
  retries: 0,
  reporter: [['list'], ['html', { open: 'never' }]],
  use: {
    baseURL: 'http://127.0.0.1:8877',
    headless: true,
    timezoneId: 'Asia/Singapore',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
  projects: [
    { name: 'chromium-desktop', use: { browserName: 'chromium', viewport: { width: 1280, height: 900 } } },
    { name: 'chromium-mobile', use: { browserName: 'chromium', viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true } },
  ],
  webServer: {
    command: `"${require('node:path').resolve(process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python')}" -m uvicorn app.main:app --host 127.0.0.1 --port 8877`,
    url: 'http://127.0.0.1:8877/api/health',
    reuseExistingServer: false,
    env: { PARKSMART_MODE: 'demo' },
  },
});
