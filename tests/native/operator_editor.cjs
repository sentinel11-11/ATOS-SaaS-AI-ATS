/* Real Chromium check of operator entry on a populated Settings page. No live services. */
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const {chromium} = require('playwright');

const origin = process.env.ATS_EDITOR_TEST_ORIGIN || 'http://127.0.0.1:3300';
const baseline = process.env.ATS_EDITOR_BASELINE === '1';
const output = process.env.ATS_EDITOR_REPORT || '/tmp/operator-editor-browser.json';

(async () => {
  const browser = await chromium.launch({executablePath: '/usr/bin/chromium', headless: true,
    args: ['--no-sandbox', '--disable-dev-shm-usage']});
  try {
    const page = await browser.newPage({viewport: {width: 1366, height: 900}});
    const errors = [], requests = [], writes = [];
    page.on('pageerror', error => errors.push(error.message));
    const users = Array.from({length: 100}, (_, i) => ({id: String(i + 1), login: `operator${i + 1}`,
      op_name: `Оператор ${i + 1}`, name: `Оператор ${i + 1}`, role: 'operator', active: true,
      ext: String(100 + i), extension: String(100 + i)}));
    const amoUsers = Array.from({length: 1000}, (_, i) => ({id: 100000 + i, name: `Сотрудник ${i + 1}`}));
    const providerConfig = {crm: {driver: 'amocrm'}, amocrm: {subdomain: 'fixture-only', account_id: 12345,
      operator_user_map: Object.fromEntries(users.map((u, i) => [u.ext, amoUsers[i].id]))},
      multicom: {account_id: ''}};
    let releaseSave;
    const saving = new Promise(resolve => { releaseSave = resolve; });
    await page.route('**/api/**', async route => {
      const request = route.request(), path = new URL(request.url()).pathname;
      requests.push(`${request.method()} ${path}`);
      let payload = {ok: true};
      if (path === '/api/v2/auth/me') payload = {ok: true, role: 'admin', login: 'fixture-admin', user_id: 'fixture-admin'};
      if (path === '/api/v2/auth/ticket') payload = {ok: false};
      if (path === '/api/v2/settings/raw') payload = {ok: true, provider_config: providerConfig};
      if (path === '/api/v2/settings') payload = {ok: true, settings: {provider: 'multicom_ami'}};
      if (path === '/api/v2/users') payload = {ok: true, users};
      if (path === '/api/v2/amocrm/users') payload = {ok: true, users: amoUsers};
      if (path === '/api/v1/workspace/amo/pipelines') payload = {ok: true, pipelines: []};
      if (path === '/api/v1/workspace/settings/retention') payload = {ok: true, settings: {
        contacts_days: 0, recordings_days: 0, call_history_days: 0, service_data_days: 0, callback_affinity_days: 7}};
      if (path === '/api/v2/users/save') {
        writes.push(request.postDataJSON());
        await saving;
        users.push({id: 'created-operator', ...writes[0], op_name: writes[0].name});
      }
      await route.fulfill({contentType: 'application/json', body: JSON.stringify(payload)});
    });
    const session = await page.context().newCDPSession(page);
    await session.send('Emulation.setCPUThrottlingRate', {rate: 4});
    await session.send('Performance.enable');
    await page.goto(origin);
    await page.getByRole('button', {name: 'Настройки', exact: true}).click();
    await page.getByRole('button', {name: 'Новый пользователь / оператор', exact: true}).click();
    await page.getByPlaceholder('operator2').waitFor();
    await page.evaluate(() => {
      window.editorInputFrames = [];
      window.editorLongTasks = [];
      new PerformanceObserver(list => window.editorLongTasks.push(...list.getEntries().map(e => e.duration)))
        .observe({type: 'longtask', buffered: false});
      document.addEventListener('input', () => {
        const start = performance.now();
        requestAnimationFrame(() => window.editorInputFrames.push(performance.now() - start));
      }, true);
    });
    const formRequests = () => requests.filter(path => !path.includes('/auth/') &&
      !path.includes('/dashboard') && !path.endsWith('/events'));
    const requestCount = formRequests().length;
    const before = await session.send('Performance.getMetrics');
    const started = Date.now();
    await page.getByPlaceholder('operator2').pressSequentially('techoper');
    await page.getByPlaceholder('Иван Оператор').pressSequentially('Misha Operator');
    await page.getByPlaceholder('101', {exact: true}).pressSequentially('888');
    const password = baseline ? page.locator('input[type="password"]').last() : page.getByLabel('Пароль (мин. 12 символов)');
    await password.pressSequentially('SyntheticPass.123');
    const typingMs = Date.now() - started;
    assert.equal(await page.getByPlaceholder('operator2').inputValue(), 'techoper');
    assert.equal(await page.getByPlaceholder('Иван Оператор').inputValue(), 'Misha Operator');
    assert.equal(formRequests().length, requestCount,
      'typing must not fetch or save settings data: ' + JSON.stringify(formRequests().slice(requestCount)));
    const after = await session.send('Performance.getMetrics');
    const inputMetrics = await page.evaluate(() => ({frameDelaysMs: window.editorInputFrames,
      longTasksMs: window.editorLongTasks, domNodes: document.querySelectorAll('*').length}));
    const metrics = values => Object.fromEntries(values.metrics.map(m => [m.name, m.value]));
    const a = metrics(after), b = metrics(before);
    const report = {baseline, cpuSlowdown: 4, operatorCount: 100, amoEmployeeCount: 1000, typingMs,
      scriptSeconds: a.ScriptDuration - b.ScriptDuration, taskSeconds: a.TaskDuration - b.TaskDuration,
      ...inputMetrics};
    await page.screenshot({path: output.replace(/\.json$/, '.png')});
    await page.getByRole('button', {name: 'Сохранить пользователя', exact: true}).click();
    await page.waitForFunction(() => document.body.innerText.includes('Сохранение…')).catch(error => {
      if (!baseline) throw error;
    });
    if (!baseline) {
      assert.equal(await page.getByRole('button', {name: 'Сохранение…'}).isDisabled(), true);
      await page.getByPlaceholder('operator2').press('Enter');
      assert.equal(writes.length, 1, 'a pending save must not be submitted twice');
    }
    releaseSave();
    await page.getByText('Пользователь сохранён', {exact: true}).waitFor();
    await page.getByText('@techoper', {exact: true}).waitFor();
    assert.equal(writes.length, 1);
    assert.equal(writes[0].name, 'Misha Operator');
    assert.equal(writes[0].ext, '888');
    assert.equal(errors.length, 0, errors.join('\n'));
    report.saved = true;
    report.javascriptErrors = errors;
    report.saveRequests = writes.length;
    await fs.writeFile(output, JSON.stringify(report, null, 2) + '\n');
    console.log(JSON.stringify({...report, frameDelaysMs: undefined, longTasksMs: undefined,
      maxFrameDelayMs: Math.max(...report.frameDelaysMs), maxLongTaskMs: Math.max(0, ...report.longTasksMs)}));
  } finally { await browser.close(); }
})().catch(error => {console.error(error); process.exitCode = 1;});
