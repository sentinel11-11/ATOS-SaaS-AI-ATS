// Real Chromium queue UI and CRM navigation. The CRM SDK, SIP and HTTP are fixtures.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'../..');
async function chooseTags(page,ids){
 if(await page.locator('.rats-dialer-tag-toggle').getAttribute('aria-expanded')==='false')await page.locator('.rats-dialer-tag-toggle').click();
 await page.locator('.rats-dialer-tag-search').fill('');
 const selected=await page.locator('[data-tag-remove]').evaluateAll(buttons=>buttons.map(button=>button.getAttribute('data-tag-remove')));
 for(const id of selected)if(!ids.includes(id))await page.locator('[data-tag-remove="'+id+'"]').click();
 for(const id of ids)await page.locator('.rats-dialer-tag-check[value="'+id+'"]').check();
}

(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||(fs.existsSync('/usr/bin/chromium')?'/usr/bin/chromium':undefined),headless:true,args:['--no-sandbox','--autoplay-policy=document-user-activation-required']});
 try{
  const context=await browser.newContext({viewport:{width:1064,height:984}});
  const page=await context.newPage();
  await page.route('https://omkr.amocrm.ru/**',route=>route.request().url().endsWith('/fonts/onest.ttf')?
   route.fulfill({contentType:'font/ttf',path:path.join(root,'amo-widget/fonts/onest.ttf')}):
   route.fulfill({contentType:'text/html',body:'<html><body style="background:#122936;color:#eee;font:16px Arial"><main><h1>Сделки amoCRM</h1><p>Проверка последовательного обзвона</p></main></body></html>'}));
  await page.goto('https://omkr.amocrm.ru/leads/list/');
  await page.evaluate(()=>{
   const f=window.fixture={batch:null,started:[],concurrent:0,maxConcurrent:0,agent:null,active:null,mic:0,callOrdinal:0,nextRequests:0,selectedRows:[],uaCount:0,requests:[],metaReads:0,pageHides:0};
   window.addEventListener('pagehide',()=>f.pageHides++);
   window.APP={navigate:path=>{history.pushState({},'',path);widget.callbacks.destroy();}};
   class UA{constructor(){this.events={};f.ua=this;f.uaCount++;}on(name,callback){this.events[name]=callback;}start(){this.events.registered();}stop(){}}
   window.RATSJsSIP={UA,WebSocketInterface:class{}};
   Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia:async()=>{f.mic++;if(f.denyMic)throw new DOMException('Denied','NotAllowedError');return {getTracks:()=>[{stop(){}}]};}}});
   const candidate=index=>({lead_id:2000+index,contact_id:1000+index,lead_name:index===1?'<img src=x onerror=window.ratsExecuted=1>':'Сделка '+index,contact_name:'Контакт '+index,
     phone:'+79990001'+String(index).padStart(3,'0'),pipeline_id:index<=5?10:20,status_id:index<=5?11:21});
   const clone=value=>JSON.parse(JSON.stringify(value));
   function snapshot(){
    if(f.batch){
     for(const item of f.batch.items)if(item.state==='active'&&f.active&&item.call_id===f.active.call_id&&['ended','failed'].includes(f.active.state)){
      item.state=f.active.state==='ended'?'completed':'failed';item.reason=item.state==='failed'?'no_answer':'';
      f.batch.lastEndedAt=f.finishedAt;
     }
     const rows=f.batch.items;
     f.batch.counts=Object.fromEntries(['waiting','active','completed','failed','skipped','removed'].map(state=>[state,rows.filter(row=>row.state===state).length]));
     f.batch.current_call=rows.some(row=>row.state==='active')?clone(f.active):null;
     if(f.batch.state==='running'&&!rows.some(row=>['waiting','active'].includes(row.state)))f.batch.state='completed';
     const due=f.batch.lastEndedAt+(f.batch.delay_seconds||0)*1000;
     f.batch.wait_seconds=f.batch.state==='running'&&!f.batch.current_call&&rows.some(row=>row.state==='waiting')?Math.max(0,Math.ceil((due-Date.now())/1000)):0;
    }
    return {ok:true,batch:clone(f.batch)};
   }
   function request(options){
    const pending=Promise.resolve().then(()=>{
     const url=new URL(options.url),p=url.pathname.replace('/api/v1/amo/widget/v2','');
     const method=options.type||options.method||'GET';f.requests.push({path:p,method,cache:options.cache,query:{...Object.fromEntries(url.searchParams),tag_ids:url.searchParams.getAll('tag_ids')}});let body={};try{body=JSON.parse(options.data||'{}');}catch{}
     if(p==='/me')return {operator_id:'operator',amo_user_id:7654321,operator_name:'Оператор',status:f.active&&!['ended','failed'].includes(f.active.state)?'busy':'free',browser_available:true};
     if(p==='/agent/lease'){f.agent=body.session_id;return {ok:true};}
     if(p==='/webrtc/config')return {ready:true,wss_url:'wss://ats.example.invalid/ws',sip_uri:'sip:manager@ats.example.invalid',sip_password:'fixture'};
     if(p==='/agent/calls')return {ok:true,calls:[]};
     if(p==='/journal')return {ok:true,operator_id:'operator',amo_user_id:7654321,timezone:'Europe/Moscow',total:f.started.length,
      calls:f.started.map(id=>({id:'history-'+id,source:'attempt',started_at:new Date().toISOString(),ended_at:id===f.started.at(-1)?null:new Date().toISOString(),
       contact_name:'Контакт '+(id-1000),contact_phone:candidate(id-1000).phone,direction:'out',status:'answered',outcome:'reached',duration_sec:12,
       cards:[{href:'/leads/detail/'+(id+1000),label:'Сделка'},{href:'/contacts/detail/'+id,label:'Контакт'}]}))};
     if(p==='/dialer/pipelines'){f.metaReads++;return {ok:true,pipelines:[{id:10,name:'Первая воронка',statuses:[{id:11,name:'Первый этап'}]},{id:20,name:'Вторая воронка',statuses:[{id:21,name:'Второй этап'},...(f.newStage?[{id:22,name:'Новый этап'}]:[])]}]};}
     if(p==='/dialer/card-statuses')return {ok:true,fields:[
      {id:501,name:'СТАТУС',values:[{id:51,name:'ндз1'},{id:52,name:'ндз2'},{id:53,name:'отказ'},{id:54,name:'лид'}]},
      {id:502,name:'Статус КЦ',values:[{id:61,name:'ндз1'}]}]};
     if(p==='/dialer/tags')return {ok:true,tags:[{id:701,name:'VICTORY NEW'},{id:702,name:'но'},{id:703,name:'КНАМ-ЗВОНКИ'}]};
     if(p==='/dialer/deals'){
      const first=url.searchParams.get('pipeline_id')==='10'?1:6;
      let items=[...(f.extraLead&&first===1?[{...candidate(99),pipeline_id:10,status_id:11,lead_name:'Новая сделка'}]:[]),...Array.from({length:5},(_,i)=>candidate(first+i))];
      const field=url.searchParams.get('card_status_field_id'),value=url.searchParams.get('card_status_value_id');
      if(field==='501'&&value)items=items.filter(row=>(row.lead_id%2?51:52)===Number(value));
      if(field==='502'&&value)items=items.filter(row=>row.lead_id%5===1);
      const tags=url.searchParams.getAll('tag_ids').map(Number);
      if(tags.length)items=items.filter(row=>tags.includes(row.lead_id%2?701:702));
      const result={ok:true,items,has_more:false,tag_ids:tags.sort(),tag_match:'any'};return f.holdDeals?new Promise(resolve=>{f.resolveDeals=()=>resolve(result);}):result;
     }
     if(p==='/dialer'&&method==='POST'){
      if(!f.batch||['completed','stopped'].includes(f.batch.state))f.batch={id:'batch',operator_id:'operator',amo_user_id:7654321,state:'draft',session_id:null,items:[],reason:'',delay_seconds:body.delay_seconds||0,lastEndedAt:0};
      return snapshot();
     }
     if(p==='/dialer')return snapshot();
     if(p==='/dialer/batch/items'){
      let added=0,duplicates=0;
      for(const row of body.items){const old=f.batch.items.find(old=>old.contact_id===row.contact_id);if(old){if(old.state==='removed'){old.state='waiting';added++;}else duplicates++;continue;}
       f.batch.items.push({...candidate(row.lead_id-2000),id:'item-'+row.lead_id,position:f.batch.items.length+1,state:'waiting',reason:'',contact_url:'https://omkr.amocrm.ru/contacts/detail/'+row.contact_id,lead_url:'https://omkr.amocrm.ru/leads/detail/'+row.lead_id});added++;}
      return {...snapshot(),added,duplicates};
     }
     if(p==='/dialer/batch/control'){
      if(body.delay_seconds!==undefined)f.batch.delay_seconds=body.delay_seconds;
      if(body.action==='start'){f.batch.state='running';f.batch.session_id=body.session_id;}
      if(body.action==='pause')f.batch.state='paused';
      if(body.action==='stop'){f.batch.state='stopped';f.batch.items.forEach(row=>{if(row.state==='waiting')row.state='skipped';});}
      return snapshot();
     }
     if(p.startsWith('/dialer/batch/items/')&&method==='DELETE'){
      const row=f.batch.items.find(row=>row.id===p.split('/').pop());if(row.state!=='waiting')throw {status:409,code:'dialer_item_started'};row.state='removed';return snapshot();
     }
     if(p==='/dialer/batch/next'){
      f.nextRequests++;snapshot();
      if(f.batch.state==='running'&&!f.batch.current_call&&!f.batch.wait_seconds){
       const row=f.batch.items.find(row=>row.state==='waiting');
       if(row){if(f.concurrent)throw Error('Parallel call attempted');f.concurrent++;f.maxConcurrent=Math.max(f.maxConcurrent,f.concurrent);row.state='active';row.call_id='call-'+(++f.callOrdinal);
        f.active={call_id:row.call_id,state:'queued',mode:'browser',is_participant:true,operator_call_token:'a'.repeat(48),context:{entity_type:'leads',entity_id:row.lead_id,contact_id:row.contact_id,phone:row.phone,contact_name:row.contact_name}};f.started.push(row.contact_id);}
      }
      return snapshot();
     }
     if(/^\/calls\/call-\d+\/start$/.test(p)){
      if(f.active.state==='queued'){
       f.active.state='ringing_operator';
       setTimeout(()=>{
        const events={},pcEvents={};
        const session={connection:{connectionState:'connected',iceConnectionState:'connected',addEventListener:(name,fn)=>{pcEvents[name]=fn;},getStats:async()=>new Map()},on:(name,fn)=>{(events[name]??=[]).push(fn);},
         answer(){f.active.state='connected';events.confirmed?.forEach(fn=>fn());},terminate(){f.complete(true);}};
        f.sip={session,events};f.ua.events.newRTCSession({originator:'remote',session,request:{getHeader:()=> 'a'.repeat(48)}});
       },20);
      }
      return clone(f.active);
     }
     if(p==='/agent/invite')return clone(f.active);
     if(/^\/calls\/call-\d+$/.test(p))return clone(f.active);
     if(p.endsWith('/ready'))return {ok:true};
     if(p.endsWith('/hangup')){f.complete(false);return {ok:true};}
     return {ok:true};
    });
    const deferred={done(callback){pending.then(callback,()=>{});return deferred;},fail(callback){pending.catch(callback);return deferred;}};return deferred;
   }
   f.complete=success=>{if(!f.active||['ended','failed'].includes(f.active.state))return;f.finishedAt=Date.now();f.active.state=success?'ended':'failed';f.active.reason=success?'':'no_answer';f.concurrent--;f.sip?.events.ended?.forEach(fn=>fn());};
   window.define=(_deps,factory)=>{window.Widget=factory({ajax:request});};
   f.install=()=>{const widget=new window.Widget();widget.system=()=>({area:'leads',subdomain:'omkr'});widget.get_settings=()=>({ratsUrl:'https://ats.example.invalid'});widget.$authorizedAjax=request;widget.add_action=()=>{};widget.callbacks.init();window.widget=widget;};
  });
  await page.addScriptTag({content:fs.readFileSync(path.join(root,'amo-widget/script.js'),'utf8')});
  await page.addStyleTag({content:fs.readFileSync(path.join(root,'amo-widget/style.css'),'utf8')});
  await page.evaluate(()=>fixture.install());
  assert.equal(await page.evaluate(async()=>{
   const faces=await document.fonts.load('12px "RATS Onest"');return faces.length;
  }),1,'The packaged Onest font must load, without a CDN');
  const theme=await page.evaluate(()=>({font:getComputedStyle(document.querySelector('#rats-browser-agent')).fontFamily,
   panel:getComputedStyle(document.querySelector('#rats-browser-agent')).backgroundColor,
   hostFont:getComputedStyle(document.body).fontFamily,hostColor:getComputedStyle(document.body).color}));
  assert.ok(theme.font.includes('RATS Onest'));
  assert.equal(theme.panel,'rgb(10, 33, 51)');
  assert.equal(theme.hostFont,'Arial','The widget must not restyle amoCRM');
  assert.equal(theme.hostColor,'rgb(238, 238, 238)');
  fs.mkdirSync(path.join(root,'.runtime'),{recursive:true});
  await page.locator('#rats-browser-agent').screenshot({path:path.join(root,'.runtime/widget-5100-collapsed.png')});
  await page.locator('.rats-agent-toggle').click();
  await page.locator('#rats-browser-agent').screenshot({path:path.join(root,'.runtime/widget-5100-phone.png')});
  await page.locator('.rats-agent-dialer').click();
  await page.waitForFunction(()=>document.querySelector('.rats-dialer-pipeline')?.options.length===3);
  const emptyBounds=await page.locator('#rats-browser-agent').boundingBox();
  assert.equal(emptyBounds.width,440);
  assert.ok(emptyBounds.height<=600,'Empty queue should fit its content instead of filling the CRM height');
  await page.mouse.move(0,0);
  await page.waitForTimeout(200);
  assert.equal(await page.locator('.rats-dialer-load').evaluate(el=>getComputedStyle(el).backgroundColor),'rgb(25, 227, 212)');
  assert.equal(await page.locator('.rats-agent-dialer').evaluate(el=>getComputedStyle(el).color),'rgb(25, 227, 212)');
  fs.mkdirSync(path.join(root,'artifacts'),{recursive:true});
  await page.locator('#rats-browser-agent').screenshot({path:path.join(root,'artifacts/widget-561-compact-empty.png')});
  assert.equal(await page.locator('.rats-dialer-status-field').inputValue(),'501');
  assert.equal((await page.locator('.rats-dialer-tag-toggle').boundingBox()).width,(await page.locator('.rats-dialer-tag-field').boundingBox()).width);
  assert.equal(await page.locator('[data-tag-remove]').count(),0);
  await chooseTags(page,['701','703']);
  await page.locator('.rats-dialer-tag-search').fill('victory');
  assert.equal(await page.locator('.rats-dialer-tag-check').count(),1);
  assert.equal(await page.locator('[data-tag-remove]').count(),2);
  assert.ok((await page.locator('[data-tag-remove]').first().boundingBox()).height<=28);
  await page.locator('#rats-browser-agent').screenshot({path:path.join(root,'.runtime/widget-5110-search.png')});
  await page.locator('.rats-dialer-tag-search').press('Escape');
  assert.equal(await page.locator('.rats-dialer-tag-panel').isVisible(),false);
  await page.locator('.rats-dialer-load').click();
  await page.waitForFunction(()=>document.querySelectorAll('.rats-dialer-candidate').length===3);
  assert.deepEqual(await page.evaluate(()=>fixture.requests.filter(row=>row.path==='/dialer/deals').at(-1).query.tag_ids),['701','703']);
  await page.locator('#rats-browser-agent').screenshot({path:path.join(root,'.runtime/widget-5110-selected.png')});
  await page.evaluate(()=>{fixture.holdDeals=true;fixture.resolveDeals=null;});
  await page.locator('.rats-dialer-load').click();
  await page.waitForFunction(()=>typeof fixture.resolveDeals==='function');
  await chooseTags(page,['702']);
  await page.evaluate(()=>fixture.holdDeals=false);
  await page.locator('.rats-dialer-load').click();
  await page.waitForFunction(()=>document.querySelectorAll('.rats-dialer-candidate').length===2);
  await page.evaluate(()=>fixture.resolveDeals());await page.waitForTimeout(100);
  assert.equal(await page.locator('.rats-dialer-candidate').count(),2,'Late results for a previous tag must not replace the current selection');
  await page.locator('#rats-browser-agent').screenshot({path:path.join(root,'.runtime/widget-5100-tags.png')});
  await chooseTags(page,[]);
  await page.locator('.rats-dialer-card-status').selectOption('51');
  await page.locator('.rats-dialer-load').click();
  await page.waitForFunction(()=>document.querySelectorAll('.rats-dialer-candidate').length===3);
  assert.equal(await page.evaluate(()=>fixture.requests.filter(row=>row.path==='/dialer/deals').at(-1).query.card_status_field_id),'501');
  await page.locator('.rats-dialer-status-field').selectOption('502');
  assert.equal(await page.locator('.rats-dialer-card-status').inputValue(),'');
  await page.locator('.rats-dialer-card-status').selectOption('61');
  await page.locator('.rats-dialer-load').click();
  await page.waitForFunction(()=>document.querySelectorAll('.rats-dialer-candidate').length===1);
  assert.equal(await page.evaluate(()=>fixture.requests.filter(row=>row.path==='/dialer/deals').at(-1).query.card_status_field_id),'502');
  await page.locator('.rats-dialer-status-field').selectOption('501');
  await page.locator('.rats-dialer-card-status').selectOption('51');
  await page.evaluate(()=>{fixture.holdDeals=true;fixture.resolveDeals=null;});
  await page.locator('.rats-dialer-load').click();
  await page.waitForFunction(()=>typeof fixture.resolveDeals==='function');
  await page.locator('.rats-dialer-card-status').selectOption('52');
  await page.evaluate(()=>fixture.holdDeals=false);
  await page.locator('.rats-dialer-load').click();
  await page.waitForFunction(()=>document.querySelectorAll('.rats-dialer-candidate').length===2);
  await page.evaluate(()=>fixture.resolveDeals());await page.waitForTimeout(100);
  assert.equal(await page.locator('.rats-dialer-candidate').count(),2,'Late status response must not replace the new filter');
  await page.locator('#rats-browser-agent').screenshot({path:path.join(root,'artifacts/widget-580-card-status.png')});
  await page.locator('.rats-dialer-card-status').selectOption('');
  await page.locator('.rats-dialer-load').click();
  await page.locator('.rats-dialer-candidate').first().waitFor();
  assert.equal(await page.locator('.rats-dialer-candidate').count(),5);
  assert.equal(await page.evaluate(()=>window.ratsExecuted),undefined);
  // A new CRM deal must be visible on a fresh first-page read.
  await page.evaluate(()=>fixture.extraLead=true);
  await page.locator('.rats-dialer-load').click();
  await page.waitForFunction(()=>document.querySelector('.rats-dialer-candidate strong')?.textContent==='Новая сделка');
  assert.equal(await page.locator('.rats-dialer-candidate').count(),6);
  await page.evaluate(()=>fixture.extraLead=false);
  await page.locator('.rats-dialer-limit').fill('100');
  await page.evaluate(()=>fixture.holdDeals=true);
  await page.locator('.rats-dialer-load').click();
  await page.waitForFunction(()=>typeof fixture.resolveDeals==='function');
  await page.locator('.rats-dialer-reset').click();
  await page.waitForFunction(()=>document.querySelector('.rats-dialer-pipeline').value===''&&!document.querySelector('.rats-dialer-pipeline').disabled);
  assert.equal(await page.locator('.rats-dialer-stage').inputValue(),'');
  assert.equal(await page.locator('.rats-dialer-limit').inputValue(),'10');
  assert.equal(await page.locator('.rats-dialer-card-status').inputValue(),'');
  await page.evaluate(()=>{fixture.resolveDeals();fixture.holdDeals=false;});
  await page.waitForTimeout(100);
  assert.equal(await page.locator('.rats-dialer-candidate').count(),0,'Late response must not undo reset');
  assert.deepEqual(await page.evaluate(()=>fixture.started),[]);
  assert.equal(await page.evaluate(()=>fixture.batch),null);
  await page.locator('#rats-browser-agent').screenshot({path:path.join(root,'artifacts/widget-562-reset.png')});
  // Changing the filter also invalidates a delayed response for the old stage.
  await page.locator('.rats-dialer-pipeline').selectOption('10');
  await page.evaluate(()=>{fixture.holdDeals=true;fixture.resolveDeals=null;});
  await page.locator('.rats-dialer-load').click();
  await page.waitForFunction(()=>typeof fixture.resolveDeals==='function');
  await page.locator('.rats-dialer-pipeline').selectOption('20');
  await page.evaluate(()=>fixture.holdDeals=false);
  await page.locator('.rats-dialer-load').click();
  await page.waitForFunction(()=>document.querySelector('.rats-dialer-candidate strong')?.textContent==='Сделка 6');
  await page.evaluate(()=>fixture.resolveDeals());await page.waitForTimeout(100);
  assert.equal(await page.locator('.rats-dialer-candidate strong').first().textContent(),'Сделка 6');
  await page.locator('.rats-dialer-pipeline').selectOption('10');
  await page.locator('.rats-dialer-load').click();
  await page.waitForFunction(()=>document.querySelectorAll('.rats-dialer-candidate').length===5);
  assert.equal(await page.evaluate(()=>fixture.requests.filter(row=>row.path.startsWith('/dialer')).every(row=>row.cache===false)),true);
  await page.locator('.rats-dialer-all').click();await page.locator('.rats-dialer-add').click();
  await page.waitForFunction(()=>fixture.batch?.items.length===5);
  await page.locator('.rats-dialer-pipeline').selectOption('20');
  assert.equal(await page.locator('.rats-dialer-stage').inputValue(),'21');
  await page.locator('.rats-dialer-load').click();
  await page.waitForFunction(()=>document.querySelector('.rats-dialer-candidate strong')?.textContent==='Сделка 6');
  await page.locator('.rats-dialer-all').click();await page.locator('.rats-dialer-add').click();
  await page.waitForFunction(()=>fixture.batch?.items.length===10);
  assert.equal(await page.locator('#rats-browser-agent > #rats-dialer').count(),1);
  assert.equal(await page.locator('body > #rats-dialer').count(),0);
  assert.deepEqual(await page.evaluate(()=>fixture.started),[]);
  assert.equal(await page.locator('.rats-dialer-item').count(),10);
  const contact=page.locator('.rats-dialer-item-body > a').first();
  assert.equal(await contact.getAttribute('href'),'https://omkr.amocrm.ru/contacts/detail/1001');
  assert.equal(await contact.getAttribute('target'),'_self');
  await page.locator('[data-item-id="item-2010"] .rats-dialer-remove').click();
  await page.waitForFunction(()=>fixture.batch.items[9].state==='removed');
  assert.equal(await page.locator('.rats-dialer-item').count(),9);
  await page.locator('.rats-dialer-check').last().check();
  await page.locator('.rats-dialer-add').click();
  await page.waitForFunction(()=>fixture.batch.items[9].state==='waiting');
  assert.equal(await page.locator('.rats-dialer-item').count(),10);
  await page.locator('.rats-dialer-delay').fill('12');
  await page.waitForTimeout(1800);
  assert.equal(await page.locator('.rats-dialer-delay').inputValue(),'12','Polling must not overwrite an unfinished edit');
  await page.locator('.rats-dialer-delay').fill('5');
  await page.locator('.rats-dialer-delay-apply').click();
  await page.waitForFunction(()=>fixture.batch.delay_seconds===5);
  await page.evaluate(()=>fixture.denyMic=true);
  await page.locator('.rats-dialer-start').click();
  await page.waitForFunction(()=>document.querySelector('.rats-dialer-feedback').textContent.includes('микрофону'));
  assert.deepEqual(await page.evaluate(()=>fixture.started),[]);
  await page.evaluate(()=>fixture.denyMic=false);
  await page.locator('.rats-dialer-start').click();
  await page.waitForFunction(()=>fixture.active?.state==='connected');
  await page.waitForTimeout(2200);
  assert.deepEqual(await page.evaluate(()=>fixture.started),[1001]);
  await page.locator('.rats-dialer-pause').click();
  await page.waitForFunction(()=>fixture.batch.state==='paused');
  await page.evaluate(()=>fixture.complete(false));
  await page.waitForFunction(()=>fixture.batch.items[0].state==='failed');
  await page.waitForTimeout(2200);
  assert.deepEqual(await page.evaluate(()=>fixture.started),[1001]);
  await page.locator('.rats-dialer-start').click();
  await page.waitForFunction(()=>document.querySelector('.rats-dialer-feedback').textContent.includes('Следующий звонок через'));
  await page.waitForTimeout(700);
  assert.deepEqual(await page.evaluate(()=>fixture.started),[1001]);
  await page.waitForFunction(()=>fixture.active?.state==='connected'&&fixture.started.length===2);
  const secondId=await page.evaluate(()=>fixture.active.call_id);
  await page.locator('.rats-dialer-delay').fill('0');
  await page.locator('.rats-dialer-delay-apply').click();
  await page.waitForFunction(()=>fixture.batch.delay_seconds===0);
  assert.equal(await page.evaluate(()=>fixture.active.call_id),secondId);
  await page.locator('[data-item-id="item-2001"] .rats-dialer-item-body > a').first().click();
  assert.ok(page.url().endsWith('/contacts/detail/1001'));
  await page.locator('[data-item-id="item-2001"] .rats-dialer-item-body > a').nth(1).click();
  assert.ok(page.url().endsWith('/leads/detail/2001'));
  assert.equal(context.pages().length,1);
  assert.equal(await page.evaluate(()=>fixture.pageHides),0);
  assert.equal(await page.evaluate(()=>fixture.active.call_id),secondId);
  assert.ok((await page.locator('.rats-agent-current-contact').getAttribute('href')).endsWith('/leads/detail/2002'));
  await page.locator('.rats-agent-journal').click();
  await page.locator('.rats-journal-row').nth(1).waitFor();
  assert.equal(await page.evaluate(()=>fixture.batch.state),'running');
  await page.locator('.rats-journal-cards a[href="/leads/detail/2001"]').click();
  assert.ok(page.url().endsWith('/leads/detail/2001'));
  assert.equal(await page.evaluate(()=>fixture.active.call_id),secondId);
  assert.equal(await page.evaluate(()=>fixture.pageHides),0);
  await page.locator('#rats-browser-agent').screenshot({path:path.join(root,'.runtime/widget-journal-bulk.png')});
  await page.locator('.rats-agent-dialer').click();
  await page.locator('.rats-agent-phone').click();
  assert.equal(await page.locator('.rats-agent-details').isVisible(),true);
  assert.equal(await page.locator('#rats-dialer').isVisible(),false);
  await page.locator('.rats-agent-dialer').click();
  assert.equal(await page.locator('.rats-agent-current-hangup').isVisible(),true);
  const currentId=await page.evaluate(()=>fixture.active.call_id);
  await page.locator('.rats-dialer-picker').click();
  await page.evaluate(()=>fixture.newStage=true);
  await page.locator('.rats-dialer-reset').click();
  await page.waitForFunction(()=>document.querySelector('.rats-dialer-pipeline').value===''&&!document.querySelector('.rats-dialer-pipeline').disabled);
  assert.equal(await page.evaluate(()=>fixture.active.call_id),currentId);
  assert.equal(await page.evaluate(()=>fixture.concurrent),1);
  assert.equal(await page.evaluate(()=>fixture.batch.items.length),10);
  assert.equal(await page.evaluate(()=>fixture.started.length),2);
  assert.equal(await page.locator('.rats-dialer-delay').inputValue(),'0','Filter reset must preserve the saved call interval');
  await page.locator('.rats-dialer-pipeline').selectOption('20');
  assert.equal(await page.locator('.rats-dialer-stage option[value="22"]').count(),1,'Reset must refresh CRM stage metadata');
  await page.locator('.rats-dialer-load').click();
  await page.waitForFunction(()=>document.querySelectorAll('.rats-dialer-candidate').length===5);
  await page.locator('.rats-dialer-card-status').selectOption('52');
  await page.locator('.rats-dialer-load').click();
  await page.waitForFunction(()=>document.querySelectorAll('.rats-dialer-candidate').length===3);
  assert.equal(await page.evaluate(()=>fixture.active.call_id),currentId);
  assert.equal(await page.evaluate(()=>fixture.batch.items.length),10);
  await page.locator('.rats-agent-toggle').click();
  assert.equal(await page.locator('#rats-dialer').isVisible(),false);
  assert.equal(await page.locator('#rats-browser-agent').evaluate(el=>el.getBoundingClientRect().width),310);
  await page.locator('.rats-agent-toggle').click();
  // Replacing the CRM card must preserve both the current call and the queue.
  await page.evaluate(()=>{widget.callbacks.destroy();document.querySelector('main').innerHTML='<h1>Другая сделка</h1>';history.pushState({},'','/leads/detail/999');});
  assert.equal(await page.locator('#rats-dialer:visible').count(),1);
  // Full body replacement must reattach the same workspace and restore filters.
  await chooseTags(page,['701','703']);
  await page.evaluate(()=>{document.body.innerHTML='<main><h1>Список сделок</h1></main>';history.pushState({},'','/leads/list/');});
  await page.waitForFunction(()=>document.querySelector('.rats-dialer-pipeline')?.options.length===3);
  assert.equal(await page.locator('.rats-dialer-pipeline').inputValue(),'20');
  assert.equal(await page.locator('.rats-dialer-stage').inputValue(),'21');
  assert.equal(await page.locator('[data-tag-remove]').count(),2);
  await chooseTags(page,[]);
  await page.locator('.rats-dialer-load').click();
  await page.waitForFunction(()=>document.querySelectorAll('.rats-dialer-candidate').length===3);
  assert.equal(await page.locator('.rats-dialer-card-status').inputValue(),'52');
  assert.equal(await page.locator('.rats-dialer-delay').inputValue(),'0');
  await page.waitForFunction(()=>document.querySelector('.rats-agent-current-state')?.textContent==='Разговор');
  const bar=await page.locator('.rats-agent-current-contact').boundingBox();
  assert.ok(bar.width>180&&bar.height<35,'Current phone must remain one readable line');
  const activeBounds=await page.locator('#rats-browser-agent').boundingBox();
  assert.equal(activeBounds.width,440);
  assert.ok(activeBounds.height<=600);
  assert.equal(await page.locator('.rats-dialer-content').evaluate(el=>el.scrollHeight>el.clientHeight),true);
  assert.equal(await page.locator('.rats-dialer-start').isVisible(),true);
  await page.locator('#rats-browser-agent').screenshot({path:path.join(root,'artifacts/widget-561-compact-active.png')});
  await page.locator('#rats-browser-agent').screenshot({path:path.join(root,'artifacts/widget-570-delay.png')});
  fs.mkdirSync(path.join(root,'artifacts'),{recursive:true});
  await page.screenshot({path:path.join(root,'artifacts/widget-560-active.png'),fullPage:true});
  for(let n=2;n<=10;n++){
   await page.waitForFunction(n=>fixture.started.length===n&&fixture.active.state==='connected',n);
   if(n===2)await page.locator('.rats-agent-journal').click();
   if(n===3){assert.equal(await page.locator('#rats-journal').isVisible(),true);await page.locator('.rats-agent-dialer').click();}
   assert.equal(await page.evaluate(()=>fixture.concurrent),1);
   await page.evaluate(n=>fixture.complete(n%2===0),n);
  }
  await page.waitForFunction(()=>fixture.batch.state==='completed');
  assert.deepEqual(await page.evaluate(()=>fixture.started),Array.from({length:10},(_,i)=>1001+i));
  assert.equal(await page.evaluate(()=>fixture.maxConcurrent),1);
  assert.equal(await page.evaluate(()=>fixture.uaCount),1);
  assert.equal(await page.locator('.rats-dialer-completed').count(),5);
  assert.equal(await page.locator('.rats-dialer-failed').count(),5);
  await page.waitForFunction(()=>document.querySelector('.rats-agent-current')?.hidden);
  await page.screenshot({path:path.join(root,'artifacts/widget-560-dialer.png'),fullPage:true});
  await page.setViewportSize({width:390,height:700});
  const bounds=await page.locator('#rats-browser-agent').boundingBox();
  assert.ok(bounds.x>=0&&bounds.y>=0&&bounds.x+bounds.width<=390&&bounds.y+bounds.height<=700);
  await page.locator('#rats-browser-agent').screenshot({path:path.join(root,'.runtime/widget-5110-mobile.png')});
  assert.equal(await page.locator('.rats-dialer-new').isVisible(),true);
  await page.locator('.rats-dialer-picker').click();
  await chooseTags(page,['701','703']);
  await page.locator('.rats-dialer-tag-search').fill('КНАМ');
  assert.equal(await page.locator('.rats-dialer-tag-check').count(),1);
  const pickerBounds=await page.locator('#rats-browser-agent').boundingBox();
  assert.ok(pickerBounds.x>=0&&pickerBounds.y>=0&&pickerBounds.x+pickerBounds.width<=390&&pickerBounds.y+pickerBounds.height<=700);
  await page.locator('#rats-browser-agent').screenshot({path:path.join(root,'.runtime/widget-5110-mobile-picker.png')});
  await page.locator('.rats-dialer-tag-search').press('Escape');
  await page.locator('.rats-dialer-picker').click();
  await page.locator('.rats-dialer-delay').fill('3601');
  await page.locator('.rats-dialer-delay-apply').click();
  await page.waitForFunction(()=>document.querySelector('.rats-dialer-feedback').textContent.includes('от 0 до 3600'));
  assert.equal(await page.locator('.rats-dialer-feedback').evaluate(el=>getComputedStyle(el).color),'rgb(255, 182, 192)');
  assert.equal(await page.evaluate(()=>fixture.batch.state),'completed');
  await page.locator('.rats-dialer-delay').fill('7');
  await page.locator('.rats-dialer-delay-apply').click();
  await page.waitForTimeout(2000);
  assert.equal(await page.locator('.rats-dialer-delay').inputValue(),'7','A saved next-queue preference must survive polling of the completed queue');
  await page.locator('.rats-dialer-new').click();
  await page.waitForFunction(()=>fixture.batch.state==='draft'&&fixture.batch.delay_seconds===7);
  assert.equal(await page.evaluate(()=>fixture.started.length),10);
  console.log('Chromium: mixed pipelines, 10 sequential calls, pause/resume, safe contact links and navigation passed');
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1);});
