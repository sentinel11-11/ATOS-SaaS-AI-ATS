const fs=require('node:fs');
const path=require('node:path');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const fixture=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));
const screenshots=path.join(fixture.root,'.runtime/v9-screenshots');fs.mkdirSync(screenshots,{recursive:true});
(async()=>{
 const browser=await chromium.launch({executablePath:'/usr/bin/chromium',headless:true,args:['--no-sandbox','--disable-dev-shm-usage']});
 const errors=[],policyErrors=[],summary=[];
 try{
  const context=await browser.newContext({viewport:{width:1440,height:1000},locale:'ru-RU'});
  const page=await context.newPage();
  page.on('pageerror',error=>errors.push(error.message));
  page.on('console',message=>{if(message.type()==='error'&&/Content Security Policy|violates/.test(message.text()))policyErrors.push(message.text());});
  await page.goto(fixture.origin);await page.getByLabel('Логин',{exact:true}).waitFor();
  await page.screenshot({path:path.join(screenshots,'login-desktop.png')});
  assert.equal(await page.locator('.sea>svg').first().evaluate(el=>getComputedStyle(el).animationName),'rats-swell');
  await page.getByRole('button',{name:'Остановить анимацию'}).click();
  assert.equal(await page.locator('.sea>svg').first().evaluate(el=>getComputedStyle(el).animationPlayState),'paused');
  await page.getByRole('button',{name:'Включить анимацию'}).click();
  async function login(name){
   const slowDashboard=async route=>{await new Promise(resolve=>setTimeout(resolve,700));await route.continue();};
   if(name==='alice')await page.route('**/api/v2/dashboard',slowDashboard);
   await page.getByLabel('Логин',{exact:true}).fill(name);
   await page.getByLabel('Пароль',{exact:true}).fill('FixturePasswordOnly.123');
   await page.getByRole('button',{name:'Войти в систему',exact:true}).click();
   if(name==='alice'){
    await page.locator('.rn-live b').waitFor();
    assert.equal(await page.locator('.rn-live b').textContent(),'0','A new operator session must not briefly display the administrator call count');
   }
   await page.locator('.rats-dashboard .journal-table, .rats-dashboard table').first().waitFor();
   await page.waitForFunction(()=>!document.querySelector('.stats')?.getAttribute('aria-busy')||document.querySelector('.stats')?.getAttribute('aria-busy')==='false');
   if(name==='alice')await page.unroute('**/api/v2/dashboard',slowDashboard);
  }
  async function nav(id){await page.locator('.rn-rail [data-tab="'+id+'"]').click();}
  async function transition(phase,name='alice'){
   const response=await page.request.post(fixture.origin+fixture.controlPath+'?'+new URLSearchParams({phase,name}),{headers:{Origin:fixture.origin}});
   assert(response.ok(),await response.text());
  }
  await login('admin');
  const adminTabs=await page.locator('.rn-rail [data-tab]').evaluateAll(nodes=>nodes.map(el=>el.dataset.tab));
  assert.deepEqual(adminTabs,['dashboard','campaigns','journal','numbers','acd','reports','settings']);
  for(const tab of adminTabs){
   console.log('Admin page',tab);
   await nav(tab);await page.waitForTimeout(500);
   if(tab==='dashboard'){
    await page.getByRole('heading',{name:'Последние звонки',exact:true}).waitFor();
    await page.getByRole('button',{name:'＋ Кампания',exact:true}).click();
    await page.getByRole('dialog',{name:'Создание новой кампании',exact:true}).waitFor();
    await page.getByRole('button',{name:'Закрыть',exact:true}).click();
    await nav('dashboard');
    await page.locator('.stats[aria-busy="false"]').waitFor();
    await page.waitForFunction(()=>document.querySelectorAll('.phone').length===2);
    const timer=await page.locator('.phone>span').first().textContent();
    await page.waitForFunction(previous=>document.querySelector('.phone>span')?.textContent!==previous,timer);
    assert.equal(await page.locator('.rats-track g').first().evaluate(el=>getComputedStyle(el).animationName),'rats-roll');
    assert.equal(await page.locator('.chart i').first().evaluate(el=>getComputedStyle(el,'::before').animationName),'rats-rise');
   }
   if(tab==='campaigns'){
    await page.getByText('Общая кампания',{exact:true}).waitFor();
    assert.equal(await page.getByRole('dialog',{name:'Создание новой кампании',exact:true}).count(),0,'Returning to campaigns must not repeat a consumed create request');
    await page.getByRole('button',{name:'Доска',exact:true}).click();assert.equal(await page.locator('.board>div').count(),3);
    await transition('pause_campaign');
    await page.locator('.board>div').nth(1).getByText('Общая кампания',{exact:true}).waitFor();
    assert.equal(await page.locator('.board>div').nth(0).locator('.camp').count(),0,'The campaign must move when its server status changes');
    await page.screenshot({path:path.join(screenshots,'admin-campaign-board.png')});
    await page.getByRole('button',{name:'Список',exact:true}).click();
    await page.getByRole('button',{name:'Новая кампания',exact:true}).click();
    await page.getByRole('dialog',{name:'Создание новой кампании',exact:true}).waitFor();
    await page.getByRole('button',{name:'Закрыть',exact:true}).click();
   }
   if(tab==='journal'){
    await page.locator('.journal-table tbody tr').first().waitFor();
    await page.getByRole('button',{name:'Прослушать',exact:true}).first().click();
    await page.waitForFunction(()=>document.querySelector('audio[data-call-recording]')?.readyState>=2);
    const audio=await page.locator('audio[data-call-recording]').evaluate(el=>({src:el.getAttribute('src'),duration:el.duration}));
    assert.match(audio.src,/^\/api\/v2\/recordings\//);assert(audio.duration>0);
    await page.getByRole('button',{name:'Экспорт',exact:true}).click();
    const [download]=await Promise.all([page.waitForEvent('download'),page.getByRole('menuitem',{name:'Excel (.xlsx)',exact:true}).click()]);
    const file=await download.path();assert.equal(fs.readFileSync(file).subarray(0,2).toString(),'PK');
   }
   if(tab==='settings')await page.getByRole('button',{name:'Новый пользователь / оператор',exact:true}).waitFor();
   if(tab==='reports'){
    const sizes=await page.locator('.filters8 select').evaluateAll(nodes=>nodes.map(el=>({width:el.getBoundingClientRect().width,parent:el.parentElement.getBoundingClientRect().width})));
    assert(sizes.every(size=>size.width>=size.parent-2),'Report selects should fill their grid cells: '+JSON.stringify(sizes));
   }
   await page.screenshot({path:path.join(screenshots,'admin-'+tab+'.png')});
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'Document overflow on '+tab);
  }
  await page.setViewportSize({width:390,height:844});
  for(const tab of ['journal','numbers','reports','settings']){
   console.log('Mobile admin page',tab);
   await page.getByRole('button',{name:'Открыть меню',exact:true}).click();
   await page.locator('#rn-menu [data-tab="'+tab+'"]').click();
   await page.waitForTimeout(500);
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'Document overflow on mobile '+tab);
   await page.screenshot({path:path.join(screenshots,'admin-'+tab+'-mobile.png')});
  }
  await page.setViewportSize({width:1440,height:1000});
  assert.equal(await page.locator('iframe').count(),0,'The application uses one React tree, no embedded demo pages');
  await page.locator('.rn-rail .rn-exit').click();await page.getByLabel('Логин',{exact:true}).waitFor();
  for(const name of ['alice','bob']){
   console.log('Operator session',name);
   await login(name);
   const tabs=await page.locator('.rn-rail [data-tab]').evaluateAll(nodes=>nodes.map(el=>el.dataset.tab));
   assert.deepEqual(tabs,['dashboard','campaigns','journal','numbers','acd']);
   const dashboard=await page.evaluate(()=>fetch('/api/v2/dashboard').then(response=>response.json()));
   assert.equal(dashboard.scope,'personal');assert.equal(dashboard.calls_today,4);
   assert.deepEqual(dashboard.active_calls.map(call=>call.id),[fixture.live[name]]);
   await page.waitForFunction(()=>document.querySelectorAll('.phone').length===1);
   await page.waitForFunction(()=>document.querySelector('.rn-live b')?.textContent==='1');
   await page.waitForTimeout(1000);
   await page.screenshot({path:path.join(screenshots,name+'-dashboard.png')});
   if(name==='alice'){
    await transition('answer');
    await page.waitForFunction(async id=>(await fetch('/api/v2/dashboard').then(response=>response.json())).active_calls.find(call=>call.id===id)?.status==='answered',fixture.live[name]);
    await page.waitForFunction(()=>document.querySelectorAll('.stats b')[1]?.textContent==='100%');
    await page.screenshot({path:path.join(screenshots,'alice-answered-dashboard.png')});
    await transition('finish');
    await page.waitForFunction(()=>document.querySelectorAll('.phone').length===0&&document.querySelector('.rn-live b')?.textContent==='0');
    await page.waitForFunction(()=>document.querySelector('.rn-status button')?.getAttribute('aria-pressed')==='true');
    await page.screenshot({path:path.join(screenshots,'alice-completed-dashboard.png')});
   }
   await nav('journal');await page.locator('.journal-table tbody tr').first().waitFor();
   const response=await page.evaluate(()=>fetch('/api/v2/calls').then(response=>response.json()));
   assert.equal(response.total,4);assert(response.calls.every(call=>call.contact_phone===fixture[name].phone));
   if(name==='alice')assert.equal(response.calls.find(call=>call.id===fixture.live[name]).outcome,'reached');
   const other=name==='alice'?'bob':'alice';
   assert.equal(await page.evaluate(id=>fetch('/api/v2/recordings/'+id).then(response=>response.status),fixture[other].recording),404);
   const options=await page.getByLabel('Оператор',{exact:true}).locator('option').allTextContents();assert.equal(options.length,2);
   assert.equal(await page.getByRole('button',{name:'Очистить журнал',exact:true}).count(),0);
   await page.screenshot({path:path.join(screenshots,name+'-journal.png')});
   if(name==='alice'){
    await page.setViewportSize({width:390,height:844});
    await page.getByRole('button',{name:'Открыть меню',exact:true}).click();
    assert.equal(await page.locator('#rn-menu[open]').count(),1);
    await page.locator('#rn-menu [data-tab="dashboard"]').click();
    assert.equal(await page.locator('#rn-menu[open]').count(),0);
    await page.locator('.stats[aria-busy="false"]').waitFor();
    await page.waitForTimeout(1000);
    await page.screenshot({path:path.join(screenshots,'operator-mobile.png')});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
    await page.setViewportSize({width:1440,height:1000});
   }
   summary.push({name,tabs,calls:response.total});
   await page.locator('.rn-rail .rn-exit').click();await page.getByLabel('Логин',{exact:true}).waitFor();
  }
  await page.setViewportSize({width:390,height:844});await page.screenshot({path:path.join(screenshots,'login-mobile.png')});
  await context.close();
  assert.deepEqual(errors,[]);assert.deepEqual(policyErrors,[]);
  fs.writeFileSync(path.join(fixture.root,'.runtime/v9-browser-report.json'),JSON.stringify({adminTabs,operators:summary,liveTransitions:['ringing','answered','completed'],campaignMovedAfterServerEvent:true,errors,policyErrors,screenshots},null,2));
  console.log('PASS: real login/logout, exact 7/5 role navigation, isolated active calls, ticking duration, original wave/chart/count animations, server-driven campaign movement, ringing/answer/end invalidations, personal journals, protected WAV, XLSX, mobile drawer; production CSP unchanged.');
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1);});
