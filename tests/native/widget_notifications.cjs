// Real Chromium DOM, navigation and Web Audio. CRM SDK/API and SIP sessions are fixtures.
// No production account or PSTN is contacted.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');
const root = path.resolve(__dirname, '../..');

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM_PATH || (fs.existsSync('/usr/bin/chromium') ? '/usr/bin/chromium' : undefined),
    headless: true,
    args: ['--no-sandbox', '--autoplay-policy=document-user-activation-required'],
  });
  try {
    const context = await browser.newContext({viewport:{width:1440,height:950}});
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await context.route('https://omkr.amocrm.ru/**', route => route.fulfill({contentType:'text/html',body:
      '<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>Проверка телефона RATS</title></head><body><main><h1>Сделки</h1><p>Проверочный список сделок. Карточка клиента закрыта.</p></main></body></html>'}));
    await page.goto('https://omkr.amocrm.ru/leads/pipeline/');
    await page.evaluate(() => {
      const fixture=window.fixture={state:'ringing_operator',events:{},uaCount:0,uaStops:0,micRequests:0,soundStarts:0,soundStops:0,pageHides:0,sequence:0};
      window.addEventListener('pagehide',()=>fixture.pageHides++);
      const NativeAudio=window.AudioContext;
      window.AudioContext=class extends NativeAudio {
        createOscillator(){
          const node=super.createOscillator(),start=node.start.bind(node),stop=node.stop.bind(node);
          node.start=(...args)=>{fixture.soundStarts++;return start(...args);};
          node.stop=(...args)=>{if(!args.length)fixture.soundStops++;return stop(...args);};
          return node;
        }
      };
      class UA {
        constructor(){this.events={};fixture.ua=this;fixture.uaCount++;}
        on(name,fn){this.events[name]=fn;}
        start(){this.events.registered();}
        stop(){fixture.uaStops++;}
      }
      window.RATSJsSIP={UA,WebSocketInterface:class{}};
      Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia:async()=>{
        fixture.micRequests++;return {active:true,getTracks:()=>[]};
      }}});
      const response=()=>({call_id:'incoming-'+fixture.sequence,state:fixture.state,operator_call_token:'a'.repeat(48),
        context:{contact_id:123,contact_name:'Проверочный клиент',phone:'+79990000101'}});
      function request(options){
        const promise=Promise.resolve().then(()=>{
          const url=new URL(options.url);
          if(url.pathname.endsWith('/me'))return {operator_id:'operator',status:'free',browser_available:true};
          if(url.pathname.endsWith('/webrtc/config'))return {ready:true,wss_url:'wss://ats.example.invalid/ws',sip_uri:'sip:manager@ats.example.invalid',sip_password:'fixture'};
          if(url.pathname.endsWith('/hangup'))fixture.state='failed';
          if(url.pathname.endsWith('/agent/invite')||/\/calls\/incoming-\d+$/.test(url.pathname))return response();
          return {ok:true};
        });
        const deferred={done(fn){promise.then(fn,()=>{});return deferred;},fail(fn){promise.catch(fn);return deferred;}};
        return deferred;
      }
      window.define=(_deps,factory)=>{window.Widget=factory({ajax:request});};
      fixture.install=()=>{
        const widget=new window.Widget();
        widget.system=()=>({area:'dashboard',subdomain:'omkr'});
        widget.get_settings=()=>({ratsUrl:'https://ats.example.invalid'});
        widget.$authorizedAjax=request;widget.add_action=()=>{};
        widget.callbacks.render();widget.callbacks.init();window.widget=widget;
      };
      fixture.invite=()=>{
        fixture.sequence++;fixture.state='ringing_operator';fixture.events={};
        fixture.pcEvents={};
        const session={connection:{connectionState:'new',addEventListener:(name,fn)=>{fixture.pcEvents[name]=fn;}},
          on:(name,fn)=>{(fixture.events[name]??=[]).push(fn);},
          answer(){fixture.state='connected';fixture.events.confirmed?.forEach(fn=>fn());},
          terminate(){fixture.state='ended';fixture.events.ended?.forEach(fn=>fn());}};
        fixture.session=session;
        fixture.ua.events.newRTCSession({originator:'remote',session,request:{getHeader:()=> 'a'.repeat(48)}});
      };
    });
    await page.addScriptTag({content:fs.readFileSync(path.join(root,'amo-widget/script.js'),'utf8')});
    await page.addStyleTag({content:fs.readFileSync(path.join(root,'amo-widget/style.css'),'utf8')});
    await page.addStyleTag({content:'body{margin:0;background:#112736;color:#e5edf5;font:15px Arial}main{padding:30px}h1{font-size:23px}main p{color:#a1b5c5}'});
    await page.evaluate(()=>fixture.install());
    await page.waitForFunction(()=>document.querySelector('.rats-agent-status')?.textContent.includes('зарегистрирован'));
    assert.equal(await page.locator('#rats-widget-root').count(),0);
    assert.equal(await page.locator('.rats-agent-toggle').getAttribute('aria-expanded'),'false');
    await page.evaluate(()=>{
      const body=document.createElement('body');
      body.innerHTML='<main><h1>Задачи</h1><p>CRM заменила содержимое страницы.</p></main>';
      document.body.replaceWith(body);
    });
    await page.locator('.rats-agent-toggle:visible').waitFor({timeout:500});
    assert.equal(await page.evaluate(()=>fixture.uaCount),1);
    assert.equal(await page.evaluate(()=>fixture.uaStops),0);
    await page.evaluate(()=>fixture.invite());
    await page.locator('.rats-agent-answer:visible').waitFor();
    assert.equal(await page.locator('.rats-agent-toggle').getAttribute('aria-expanded'),'true');
    assert.equal(await page.evaluate(()=>fixture.micRequests),0);
    assert.equal(await page.evaluate(()=>fixture.soundStarts),0);
    assert.equal(await page.locator('.rats-agent-open').getAttribute('href'),'/contacts/detail/123');
    await page.locator('.rats-agent-ringtone').click();
    await page.waitForFunction(()=>fixture.soundStarts>0);
    const count=await page.evaluate(()=>fixture.soundStarts);
    await page.locator('.rats-agent-toggle').click();
    assert.equal(await page.locator('.rats-agent-details').isVisible(),false);
    await page.waitForFunction(count=>fixture.soundStarts>count,count);
    await page.evaluate(()=>{
      widget.callbacks.destroy();
      document.querySelector('main').innerHTML='<h1>Задачи</h1><p>Оператор перешёл из сделок в задачи во время входящего звонка.</p>';
      history.pushState({},'', '/todo/');
    });
    assert.equal(await page.locator('.rats-agent-toggle').isVisible(),true);
    assert.equal(await page.evaluate(()=>fixture.uaStops),0);
    await page.locator('.rats-agent-toggle').click();
    const popupPromise=context.waitForEvent('page');
    await page.locator('.rats-agent-open').click();
    const popup=await popupPromise;await popup.waitForLoadState();
    assert.ok(popup.url().endsWith('/contacts/detail/123'));
    assert.equal(await page.evaluate(()=>fixture.pageHides),0);
    await popup.close();
    const screenshot=path.join(root,'artifacts/widget-550-incoming.png');
    fs.mkdirSync(path.dirname(screenshot),{recursive:true});
    await page.screenshot({path:screenshot,fullPage:true});
    await page.locator('.rats-agent-answer').click();
    await page.waitForFunction(()=>fixture.state==='connected');
    assert.equal(await page.evaluate(()=>fixture.micRequests),1);
    const stopped=await page.evaluate(()=>fixture.soundStarts);
    await page.waitForTimeout(3000);
    assert.equal(await page.evaluate(()=>fixture.soundStarts),stopped);
    assert.equal(await page.locator('.rats-agent-answer').isVisible(),false);
    assert.equal(await page.evaluate(()=>fixture.uaCount),1);
    // A denied audio.play() must be actionable even when the phone was collapsed.
    await page.locator('.rats-agent-toggle').click();
    await page.evaluate(()=>{
      const audio=new AudioContext(),source=audio.createOscillator(),output=audio.createMediaStreamDestination();
      source.connect(output);source.start();fixture.voice={audio,source};
      const play=HTMLMediaElement.prototype.play;
      let blocked=true;
      HTMLMediaElement.prototype.play=function(){
        if(blocked){blocked=false;return Promise.reject(new DOMException('Playback denied','NotAllowedError'));}
        return play.call(this);
      };
      fixture.pcEvents.track({streams:[output.stream]});
    });
    await page.locator('.rats-agent-audio:visible').waitFor();
    assert.equal(await page.locator('.rats-agent-toggle').getAttribute('aria-expanded'),'true');
    await page.waitForTimeout(1900);
    assert.equal(await page.locator('.rats-agent-audio-warning').isVisible(),true);
    await page.locator('.rats-agent-audio').click();
    await page.waitForFunction(()=>{
      const audio=document.querySelector('audio');
      return audio&&!audio.paused&&audio.currentTime>0&&!document.querySelector('.rats-agent-audio-warning').offsetHeight;
    });
    await page.evaluate(()=>{
      widget.callbacks.destroy();
      const body=document.createElement('body');body.innerHTML='<main><h1>Список контактов</h1></main>';
      document.body.replaceWith(body);
    });
    await page.locator('.rats-agent-hangup:visible').waitFor({timeout:500});
    await page.waitForFunction(()=>{const audio=document.querySelector('audio');return audio&&!audio.paused&&audio.currentTime>0;},null,{timeout:2000});
    await page.locator('.rats-agent-hangup').click();
    await page.waitForFunction(()=>document.querySelector('.rats-agent-hangup').hidden);
    await page.evaluate(()=>{fixture.voice.source.stop();fixture.voice.audio.close();});
    await page.locator('.rats-agent-toggle').click();
    await page.evaluate(()=>fixture.invite());
    await page.locator('.rats-agent-answer:visible').waitFor();
    assert.equal(await page.locator('.rats-agent-toggle').getAttribute('aria-expanded'),'true');
    await page.locator('.rats-agent-hangup').click();
    await page.waitForFunction(()=>document.querySelector('.rats-agent-hangup').hidden);
    assert.deepEqual(errors,[]);
    console.log('PASS: pipeline startup, collapse/expand, incoming auto-open, real Web Audio, blocked playback recovery, SPA navigation, safe card link, answer/decline and repeated calls');
    console.log('Screenshot:',screenshot);
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
