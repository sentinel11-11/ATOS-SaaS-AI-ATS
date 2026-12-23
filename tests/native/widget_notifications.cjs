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
    await context.route('https://omkr.amocrm.ru/**', route => route.request().url().endsWith('/fonts/onest.ttf')?
      route.fulfill({contentType:'font/ttf',path:path.join(root,'amo-widget/fonts/onest.ttf')}):route.fulfill({contentType:'text/html',body:
      '<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>Проверка телефона RATS</title></head><body><main><h1>Сделки</h1><p>Проверочный список сделок. Карточка клиента закрыта.</p></main></body></html>'}));
    await page.goto('https://omkr.amocrm.ru/leads/pipeline/');
    await page.evaluate(() => {
      const fixture=window.fixture={state:'ringing_operator',events:{},uaCount:0,uaStops:0,micRequests:0,micStops:0,configReads:0,soundStarts:0,soundStops:0,pageHides:0,sequence:0,callRequests:[]};
      window.addEventListener('pagehide',()=>fixture.pageHides++);
      fixture.navigate=path=>{history.pushState({},'',path);widget.callbacks.destroy();};
      window.APP={navigate:path=>fixture.navigate(path)};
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
        start(){if(fixture.delayRegistration)fixture.resumeRegistration=()=>this.events.registered();else this.events.registered();}
        stop(){fixture.uaStops++;}
      }
      window.RATSJsSIP={UA,WebSocketInterface:class{}};
      Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia:async()=>{
        fixture.micRequests++;return {active:true,getTracks:()=>[{stop(){fixture.micStops++;}}]};
      }}});
      const response=()=>({call_id:'incoming-'+fixture.sequence,state:fixture.state,operator_call_token:'a'.repeat(48),
        context:{contact_id:123,contact_name:'Проверочный клиент',phone:'+79990000101'}});
      const manual=()=>({...response(),call_id:'manual',mode:'browser',is_participant:true});
      function request(options){
        const promise=Promise.resolve().then(()=>{
          const url=new URL(options.url,location.origin);
          const body=JSON.parse(options.data||'{}');
          if(url.pathname==='/api/v4/leads/101')return {id:101,_embedded:{contacts:[{id:123}]}};
          if(url.pathname==='/api/v4/contacts/123')return {id:123,name:'Проверочный клиент',custom_fields_values:[{field_code:'PHONE',values:[{value:'+79990000101'}]}]};
          if(url.pathname.endsWith('/context'))return {responsible:{operator_id:'operator',operator_name:'Оператор',status:'free',browser_online:true,browser_can_call:true}};
          if(url.pathname.endsWith('/agent/lease')){fixture.leasedSession=body.session_id;return {ok:true};}
          if(url.pathname.endsWith('/calls')&&options.type==='POST'){fixture.callRequests.push(body);fixture.state='queued';return manual();}
          if(/\/calls\/manual(?:\/start)?$/.test(url.pathname))return manual();
          if(url.pathname.endsWith('/me'))return {operator_id:'operator',status:'free',browser_available:true};
          if(url.pathname.endsWith('/webrtc/config')){
            fixture.configReads++;fixture.configCache=options.cache;
            if(fixture.failConfig)throw {status:503,responseJSON:{error:'connection_failed'}};
            const config={ready:true,wss_url:'wss://ats.example.invalid/ws',sip_uri:'sip:manager@ats.example.invalid',sip_password:'fixture',
              ice_servers:[{urls:'turn:relay.example.invalid',username:'fresh-'+fixture.configReads,credential:'fixture'}]};
            return fixture.holdConfig?new Promise(resolve=>{fixture.resolveConfig=()=>resolve(config);}):config;
          }
          if(url.pathname.endsWith('/agent/invite')&&fixture.failInvite)throw {status:409,responseJSON:{error:'browser_call_mismatch'}};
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
        widget.system=()=>({area:fixture.card?'lcard':'dashboard',subdomain:'omkr'});
        widget.get_settings=()=>({ratsUrl:'https://ats.example.invalid'});
        widget.render_template=data=>{document.querySelector('main').innerHTML=data.render;};
        widget.$authorizedAjax=request;widget.add_action=()=>{};
        widget.callbacks.render();widget.callbacks.init();window.widget=widget;
      };
      fixture.invite=()=>{
        fixture.sequence++;fixture.state='ringing_operator';fixture.events={};
        fixture.pcEvents={};
        const session={connection:{connectionState:'new',addEventListener:(name,fn)=>{fixture.pcEvents[name]=fn;}},
          on:(name,fn)=>{(fixture.events[name]??=[]).push(fn);},
          answer(options){this.answerCount=(this.answerCount||0)+1;fixture.answerOptions=options;fixture.state='connected';fixture.events.confirmed?.forEach(fn=>fn());},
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
    await page.locator('.rats-agent-open').click();
    assert.ok(page.url().endsWith('/contacts/detail/123'));
    assert.equal(context.pages().length,1);
    assert.equal(await page.evaluate(()=>fixture.pageHides),0);
    await page.emulateMedia({reducedMotion:'reduce'});
    assert.equal(await page.locator('.rats-agent-dot').evaluate(el=>getComputedStyle(el).animationName),'none');
    const screenshot=path.join(root,'artifacts/widget-550-incoming.png');
    fs.mkdirSync(path.dirname(screenshot),{recursive:true});
    await page.screenshot({path:screenshot,fullPage:true});
    await page.locator('.rats-agent-answer').click();
    await page.waitForFunction(()=>fixture.state==='connected');
    assert.equal(await page.evaluate(()=>fixture.micRequests),1);
    assert.equal(await page.evaluate(()=>fixture.configReads),2);
    assert.equal(await page.evaluate(()=>fixture.configCache),false);
    assert.equal(await page.evaluate(()=>fixture.answerOptions.pcConfig.iceServers[0].username),'fresh-2');
    const stopped=await page.evaluate(()=>fixture.soundStarts);
    await page.waitForTimeout(3000);
    assert.equal(await page.evaluate(()=>fixture.soundStarts),stopped);
    assert.equal(await page.locator('.rats-agent-answer').isVisible(),false);
    assert.equal(await page.evaluate(()=>fixture.uaCount),1);
    // Older amoCRM pages can expose the Backbone router instead of navigate().
    await page.evaluate(()=>{history.pushState({},'','/todo/');window.APP={router:{navigate(fragment,options){
      if(options.trigger!==true)throw Error('Missing SPA route trigger');fixture.navigate('/'+fragment);
    }}};});
    await page.locator('.rats-agent-open').click();
    assert.ok(page.url().endsWith('/contacts/detail/123'));
    assert.equal(context.pages().length,1);
    assert.equal(await page.evaluate(()=>fixture.uaStops),0);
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
    // A failed refresh must release the microphone, explain the error and allow
    // an explicit answer retry on the same incoming call without restarting SIP.
    await page.evaluate(()=>{fixture.failConfig=true;fixture.invite();});
    await page.locator('.rats-agent-answer:visible').click();
    await page.waitForFunction(()=>document.querySelector('.rats-agent-status').textContent.includes('Сервер ATOS недоступен'));
    assert.equal(await page.locator('.rats-agent-answer').isVisible(),true);
    assert.equal(await page.evaluate(()=>fixture.session.answerCount||0),0);
    assert.equal(await page.evaluate(()=>fixture.micStops),2);
    await page.evaluate(()=>fixture.failConfig=false);
    await page.locator('.rats-agent-answer').click();
    await page.waitForFunction(()=>fixture.state==='connected');
    assert.equal(await page.evaluate(()=>fixture.answerOptions.pcConfig.iceServers[0].username),'fresh-4');
    assert.equal(await page.evaluate(()=>fixture.uaCount),1);
    assert.equal(await page.evaluate(()=>fixture.uaStops),0);
    await page.locator('.rats-agent-hangup').click();
    await page.waitForFunction(()=>document.querySelector('.rats-agent-hangup').hidden);
    // Hanging up while a configuration request is in flight must not answer
    // the cancelled call when that response finally arrives.
    await page.evaluate(()=>{fixture.holdConfig=true;fixture.invite();});
    await page.locator('.rats-agent-answer:visible').click();
    await page.waitForFunction(()=>typeof fixture.resolveConfig==='function');
    await page.locator('.rats-agent-hangup').click();
    await page.waitForFunction(()=>document.querySelector('.rats-agent-hangup').hidden);
    await page.evaluate(()=>{fixture.resolveConfig();fixture.holdConfig=false;});
    await page.waitForTimeout(100);
    assert.equal(await page.evaluate(()=>fixture.session.answerCount||0),0);
    assert.equal(await page.evaluate(()=>fixture.micStops),4);
    // An invite rejected by the signed API must be visible to the operator.
    await page.evaluate(()=>{fixture.failInvite=true;fixture.invite();});
    await page.waitForFunction(()=>document.querySelector('.rats-agent-status').textContent==='Вызов не относится к этому браузеру');
    assert.equal(await page.evaluate(()=>fixture.session.answerCount||0),0);
    await page.evaluate(()=>fixture.failInvite=false);
    await page.evaluate(()=>fixture.invite());
    await page.locator('.rats-agent-answer:visible').waitFor();
    assert.equal(await page.locator('.rats-agent-toggle').getAttribute('aria-expanded'),'true');
    await page.locator('.rats-agent-hangup').click();
    await page.waitForFunction(()=>document.querySelector('.rats-agent-hangup').hidden);
    // A card can still report an online manager just after local SIP disconnects.
    // Wait for this browser to register before creating the outgoing attempt.
    await page.evaluate(()=>{
      fixture.card=true;history.pushState({},'','/leads/detail/101');widget.callbacks.render();widget.callbacks.init();
    });
    await page.locator('.rats-start:enabled').waitFor();
    await page.evaluate(async()=>{
      await document.fonts.load('12px "RATS Onest"');
      document.querySelector('main').style.width='340px';
    });
    assert.ok(await page.locator('#rats-widget-root').evaluate(el=>getComputedStyle(el).fontFamily.includes('RATS Onest')));
    fs.mkdirSync(path.join(root,'.runtime'),{recursive:true});
    await page.locator('#rats-widget-root').screenshot({path:path.join(root,'.runtime/widget-5100-card.png')});
    const micBefore=await page.evaluate(()=>fixture.micRequests);
    await page.evaluate(()=>{fixture.ua.events.unregistered();fixture.delayRegistration=true;});
    await page.locator('.rats-start').click();
    await page.waitForFunction(()=>typeof fixture.resumeRegistration==='function');
    assert.equal(await page.evaluate(()=>fixture.callRequests.length),0);
    assert.equal(await page.evaluate(()=>fixture.micRequests),micBefore);
    await page.evaluate(()=>fixture.ua.events.registrationFailed());
    await page.locator('.rats-start:enabled').waitFor();
    assert.equal(await page.locator('.rats-retry').isVisible(),false,'A SIP preflight failure has not dispatched a call');
    await page.evaluate(()=>fixture.resumeRegistration=null);
    await page.locator('.rats-start').click();
    await page.waitForFunction(()=>typeof fixture.resumeRegistration==='function');
    assert.equal(await page.evaluate(()=>fixture.callRequests.length),0);
    await page.evaluate(()=>{fixture.delayRegistration=false;fixture.resumeRegistration();});
    await page.waitForFunction(()=>fixture.callRequests.length===1);
    assert.equal(await page.evaluate(()=>fixture.callRequests[0].session_id===fixture.leasedSession),true);
    assert.equal(await page.evaluate(()=>fixture.micRequests),micBefore+1);
    await page.locator('.rats-hangup:enabled').click();
    await page.waitForFunction(()=>document.querySelector('.rats-call-state').textContent==='Ошибка');
    assert.deepEqual(errors,[]);
    console.log('PASS: incoming/navigation/audio, fresh TURN per answer, failed refresh/retry, cancellation during refresh, visible invite rejection, outgoing SIP preflight/retry');
    console.log('Screenshot:',screenshot);
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
