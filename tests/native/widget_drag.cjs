// Real Chromium pointer capture, touch and layout; CRM is a fixture, no calls.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');
const root = path.resolve(__dirname, '../..');
const script = fs.readFileSync(path.join(root,'amo-widget/script.js'),'utf8');
const css = fs.readFileSync(path.join(root,'amo-widget/style.css'),'utf8');

async function install(page) {
  await page.goto('https://omkr.amocrm.ru/leads/list/');
  await page.evaluate(() => {
    function request() {
      const promise=Promise.resolve({operator_id:'fixture',status:'free',browser_available:false,pipelines:[]});
      const deferred={done(fn){promise.then(fn);return deferred;},fail(fn){promise.catch(fn);return deferred;}};
      return deferred;
    }
    window.define=(_deps,factory)=>{window.Widget=factory({ajax:request});};
    window.install=()=>{
      const widget=window.widget=new Widget();
      widget.system=()=>({area:'dashboard',subdomain:'omkr'});
      widget.get_settings=()=>({ratsUrl:'https://ats.example.invalid'});
      widget.$authorizedAjax=request;widget.add_action=()=>{};
      widget.callbacks.render();widget.callbacks.init();
    };
  });
  await page.addScriptTag({content:script});
  await page.addStyleTag({content:css});
  await page.evaluate(()=>install());
  await page.locator('.rats-agent-toggle').waitFor();
}
async function drag(page,x,y) {
  const handle=await page.locator('.rats-agent-toggle').boundingBox();
  await page.mouse.move(handle.x+40,handle.y+20);
  await page.mouse.down();
  await page.mouse.move(x+40,y+20,{steps:10});
  await page.mouse.up();
}
async function inside(page) {
  await page.waitForFunction(()=>{
    const r=document.querySelector('#rats-browser-agent').getBoundingClientRect();
    return r.x>=0&&r.y>=0&&r.right<=innerWidth&&r.bottom<=innerHeight;
  });
}
async function samePosition(page,expected) {
  const actual=await page.locator('#rats-browser-agent').boundingBox();
  assert.ok(Math.abs(actual.x-expected.x)<2&&Math.abs(actual.y-expected.y)<2,JSON.stringify({actual,expected}));
}

(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||(fs.existsSync('/usr/bin/chromium')?'/usr/bin/chromium':undefined),headless:true,args:['--no-sandbox']});
  const errors=[];
  async function context(options) {
    const ctx=await browser.newContext(options);
    await ctx.route('https://omkr.amocrm.ru/**',route=>route.request().url().endsWith('/fonts/onest.ttf')?
      route.fulfill({contentType:'font/ttf',path:path.join(root,'amo-widget/fonts/onest.ttf')}):route.fulfill({contentType:'text/html',body:
      '<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Проверка перемещения RATS</title></head><body style="margin:0;min-height:1800px;background:#102635;color:#edf3fa;font:15px Arial"><main style="padding:28px"><h1>Сделки</h1><p>Поля карточки доступны после перемещения телефона.</p><label>Комментарий <input placeholder="Введите комментарий"></label></main></body></html>'}));
    ctx.on('page',page=>page.on('pageerror',error=>errors.push(error.message)));
    return ctx;
  }
  try {
    const ctx=await context({viewport:{width:1440,height:950}}),page=await ctx.newPage();
    await install(page);
    await drag(page,140,100);
    await samePosition(page,{x:140,y:100});
    assert.equal(await page.locator('.rats-agent-toggle').getAttribute('aria-expanded'),'false');
    const saved=await page.evaluate(()=>JSON.parse(localStorage.getItem('rats.phone.position')));
    const placed=await page.locator('#rats-browser-agent').boundingBox();
    assert.deepEqual(saved,{left:placed.x,top:placed.y});
    await page.locator('.rats-agent-toggle').click();
    assert.equal(await page.locator('.rats-agent-toggle').getAttribute('aria-expanded'),'true');
    await drag(page,-1000,-1000);await samePosition(page,{x:12,y:12});
    await drag(page,3000,3000);await inside(page);
    const before=await page.locator('#rats-browser-agent').boundingBox();
    await install(page);await samePosition(page,before);
    await page.locator('.rats-agent-dialer').click();await inside(page);
    await page.evaluate(()=>{document.body.innerHTML='<main style="padding:28px"><h1>Другая карточка</h1><p>Положение окна сохранено при переходе в CRM.</p></main>';widget.callbacks.destroy();});
    await page.locator('#rats-dialer:visible').waitFor();await inside(page);
    await drag(page,120,100);
    fs.mkdirSync(path.join(root,'artifacts'),{recursive:true});
    await page.screenshot({path:path.join(root,'artifacts/widget-571-movable.png')});
    await page.setViewportSize({width:390,height:450});await inside(page);
    await page.locator('.rats-agent-toggle').click();await inside(page);
    await page.locator('.rats-agent-toggle').click();await inside(page);
    await page.setViewportSize({width:1440,height:950});await inside(page);
    await page.locator('.rats-agent-toggle').focus();await page.keyboard.press('Home');
    assert.equal(await page.evaluate(()=>localStorage.getItem('rats.phone.position')),null);
    const reset=await page.locator('#rats-browser-agent').boundingBox();
    await page.keyboard.press('ArrowLeft');await samePosition(page,{x:reset.x-20,y:reset.y});
    await page.evaluate(()=>Object.defineProperty(window,'localStorage',{configurable:true,get(){throw Error('Storage disabled');}}));
    await drag(page,160,100);await samePosition(page,{x:160,y:100});
    const touch=await context({viewport:{width:390,height:700},isMobile:true,hasTouch:true}),mobile=await touch.newPage();
    await install(mobile);
    const cdp=await touch.newCDPSession(mobile);
    async function touchDrag(end) {
      const h=await mobile.locator('.rats-agent-toggle').boundingBox();
      await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x:h.x+35,y:h.y+20}]});
      await cdp.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[end==='touchCancel'?{x:120,y:160}:{x:55,y:100}]});
      await cdp.send('Input.dispatchTouchEvent',{type:end,touchPoints:[]});
    }
    await touchDrag('touchEnd');await inside(mobile);
    await samePosition(mobile,{x:20,y:80});
    assert.equal(await mobile.locator('.rats-agent-toggle').getAttribute('aria-expanded'),'false');
    const touchPosition=await mobile.locator('#rats-browser-agent').boundingBox();
    await touchDrag('touchCancel');await samePosition(mobile,touchPosition);
    assert.equal(await mobile.locator('.rats-agent-dragging').count(),0);
    assert.deepEqual(errors,[]);
    console.log('PASS: mouse/touch dragging, click separation, viewport bounds, expansion, CRM body replacement, reload persistence, keyboard reset and unavailable storage');
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
