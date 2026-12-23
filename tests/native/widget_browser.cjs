// Native fixture only: no production account, provider credentials or telephone numbers.
const fs = require('fs');
const https = require('https');
const http = require('http');
const net = require('net');
const path = require('path');
const crypto = require('crypto');
const {chromium} = require('playwright');
const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const expiredTurn = {username:'1:fixture-expired-session'};
expiredTurn.credential = crypto.createHmac('sha1','fixture-turn-secret-for-native-only')
  .update(expiredTurn.username).digest('base64');
const server = https.createServer({key:fs.readFileSync(path.join(cfg.folder,'key.pem')),cert:fs.readFileSync(path.join(cfg.folder,'cert.pem'))},(req,res)=>{
  const upstream = http.request({host:'127.0.0.1',port:cfg.apiPort,path:req.url,method:req.method,headers:req.headers},answer=>{
    res.writeHead(answer.statusCode,answer.headers);answer.pipe(res);
  });
  upstream.on('error',()=>{res.writeHead(502);res.end();});req.pipe(upstream);
});
server.on('upgrade',(req,socket,head)=>{
  const upstream = net.connect(cfg.wsPort,'127.0.0.1',()=>{
    upstream.write(req.method+' /ws HTTP/1.1\r\n'+Object.entries(req.headers).map(([k,v])=>k+': '+v).join('\r\n')+'\r\n\r\n');
    if(head.length)upstream.write(head);socket.pipe(upstream);upstream.pipe(socket);
  });
  upstream.on('error',()=>socket.destroy());socket.on('error',()=>upstream.destroy());socket.on('close',()=>upstream.destroy());
});
(async()=>{
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const port = server.address().port;
  fs.writeFileSync(path.join(cfg.folder,'gateway.json'),JSON.stringify({port}));
  while(!fs.existsSync(path.join(cfg.folder,'token.txt')))await new Promise(r=>setTimeout(r,20));
  while(!fs.existsSync(path.join(cfg.folder,'recipient-token.txt')))await new Promise(r=>setTimeout(r,20));
  const token=fs.readFileSync(path.join(cfg.folder,'token.txt'),'utf8');
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||(fs.existsSync('/usr/bin/chromium')?'/usr/bin/chromium':undefined),headless:true,args:['--no-sandbox','--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream','--ignore-certificate-errors','--disable-features=LocalNetworkAccessChecks','--autoplay-policy=no-user-gesture-required',...(cfg.bulk?['--use-file-for-fake-audio-capture='+path.join(cfg.folder,'microphone.wav')]:[])]});
  try{
    async function setup(token,receiver=false){
    const context=await browser.newContext({ignoreHTTPSErrors:true,permissions:['microphone']});
    const page=await context.newPage();
    page.on('console',m=>console.log('browser:',m.type(),m.text()));
    page.on('pageerror',e=>console.log('pageerror:',e.message));
    page.on('response',r=>{if(r.url().includes('/widget/v2/'))console.log('api',r.status(),new URL(r.url()).pathname);});
    await page.route('https://omkr.amocrm.ru/**',route=>{
      const url=new URL(route.request().url());
      if(url.pathname.endsWith('/fonts/onest.ttf'))return route.fulfill({contentType:'font/ttf',path:path.join(cfg.root,'amo-widget/fonts/onest.ttf')});
      if(url.pathname.startsWith('/api/v4/'))return route.fulfill({json:url.pathname.includes('/contacts/')?{id:123,name:'Native customer',custom_fields_values:[{field_code:'PHONE',values:[{value:'+79990000101'}]}]}:{id:101,_embedded:{contacts:[{id:123}]}}});
      return route.fulfill({contentType:'text/html',body:'<!doctype html><html><body><main></main></body></html>'});
    });
    await page.goto('https://omkr.amocrm.ru/'+(receiver?'contacts/list':'leads/detail/101'));
    await page.evaluate(({port,token,receiver,staleTurn,expiredTurn})=>{
      window.iceConfigReads=0;window.initialTurnExpired=false;
      window.pageHides=0;window.addEventListener('pagehide',()=>window.pageHides++);
      window.APP={navigate:path=>{history.pushState({},'',path);window.widget.callbacks.destroy();window.widget.callbacks.render();}};
      function request(options,signed){
        const headers=Object.assign({},options.headers||{});if(signed)headers['X-Auth-Token']=token;
        if(options.contentType)headers['Content-Type']=options.contentType;
        const p=fetch(options.url,{method:options.type||'GET',headers,body:options.data}).then(async response=>{
          const json=await response.json();if(!response.ok)throw{status:response.status,responseJSON:json};
          if(options.url.includes('/webrtc/config')){
            window.iceConfigReads++;
            if(staleTurn&&window.iceConfigReads===1){
              json.ice_servers=json.ice_servers.map(server=>({...server,...expiredTurn}));
              window.initialTurnExpired=true;
            }
          }
          return json;
        });
        const deferred={done(fn){p.then(fn,()=>{});return deferred;},fail(fn){p.catch(fn);return deferred;}};return deferred;
      }
      window.define=(_dependencies,factory)=>{window.Widget=factory({ajax:o=>request(o,false)});};
      window.install=()=>{
        const widget=new window.Widget();
        widget.get_settings=()=>({ratsUrl:'https://localhost:'+port});
        widget.system=()=>({area:receiver?'dashboard':'lcard',subdomain:'omkr',amouser_id:7654321});
        widget.$authorizedAjax=o=>request(o,true);
        widget.render_template=data=>{document.querySelector('main').innerHTML=data.render;};
        widget.add_action=()=>{};widget.callbacks.render();widget.callbacks.init();window.widget=widget;
      };
      window.micRequests=0;const gum=navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
      navigator.mediaDevices.getUserMedia=(...args)=>{window.micRequests++;return gum(...args);};
      const Original=window.RTCPeerConnection;window.peers=[];
      // Force the real relay path on every runner; production keeps the normal ICE policy.
      window.RTCPeerConnection=function(...args){const pc=new Original({...args[0],iceTransportPolicy:'relay'},args[1]);window.peers.push(pc);pc.addEventListener('connectionstatechange',()=>console.log('PC',pc.connectionState,pc.iceConnectionState));return pc;};
      window.RTCPeerConnection.prototype=Original.prototype;
      const NativeAudio=window.AudioContext;window.callProgressFrequencies=[];
      window.AudioContext=class extends NativeAudio {
        createOscillator(){
          const node=super.createOscillator(),start=node.start.bind(node);
          node.start=(...args)=>{window.callProgressFrequencies.push(node.frequency.value);return start(...args);};
          return node;
        }
      };
    },{port,token,receiver,staleTurn:cfg.staleTurn,expiredTurn});
    await page.addScriptTag({content:fs.readFileSync(path.join(cfg.root,'amo-widget/script.js'),'utf8')});
    await page.addStyleTag({content:fs.readFileSync(path.join(cfg.root,'amo-widget/style.css'),'utf8')});
    await page.addStyleTag({content:'main{width:280px;margin-left:auto}body{background:#102432}'});
    await page.evaluate(()=>window.install());
    return page;
    }
    const recipient=cfg.cross?await setup(fs.readFileSync(path.join(cfg.folder,'recipient-token.txt'),'utf8'),true):null;
    if(recipient)await recipient.waitForFunction(()=>document.querySelector('.rats-agent-status')?.textContent.includes('зарегистрирован'));
    const page=await setup(token);
    const parallel=cfg.parallel?await setup(token):null;
    if(parallel)await parallel.waitForFunction(()=>document.querySelector('.rats-agent-status')?.textContent.includes('зарегистрирован'));
    await page.locator('.rats-name').filter({hasText:'Native customer'}).waitFor();
    await page.locator('.rats-mode-browser').click();
    await page.waitForFunction(()=>document.querySelector('.rats-agent-status')?.textContent.includes('зарегистрирован'),null,{timeout:15000});
    if(cfg.bulk){
      await page.locator('.rats-agent-toggle').click();
      await page.locator('.rats-agent-dialer').click();
      await page.waitForFunction(()=>document.querySelector('.rats-dialer-pipeline')?.options.length===2);
      await page.locator('.rats-dialer-card-status').selectOption('51');
      await page.locator('.rats-dialer-tag-toggle').click();
      await page.locator('.rats-dialer-tag-check[value="701"]').check();
      await page.locator('.rats-dialer-tag-check[value="703"]').check();
      await page.locator('.rats-dialer-load').click();
      await page.locator('.rats-dialer-candidate').first().waitFor();
      await page.locator('.rats-dialer-all').click();
      await page.locator('.rats-dialer-add').click();
      await page.waitForFunction(()=>document.querySelectorAll('.rats-dialer-waiting').length===2);
      if(cfg.delaySeconds){
        await page.locator('.rats-dialer-delay').fill(String(cfg.delaySeconds));
        await page.locator('.rats-dialer-delay-apply').click();
        await page.waitForFunction(()=>document.querySelector('.rats-dialer-delay-apply').disabled);
      }
      await page.locator('.rats-dialer-start').click();
    }else await page.locator('.rats-start').click();
    if(recipient){
      await recipient.locator('.rats-agent-answer:visible').waitFor();
      const before=await page.evaluate(()=>({peers:peers.length,mic:micRequests}));
      if(before.peers||before.mic)throw Error('Initiator must not acquire a microphone or create a peer for another manager');
      await recipient.evaluate(()=>{window.widget.callbacks.destroy();history.pushState({},'', '/contacts/list');});
      await recipient.locator('.rats-agent-answer').click();
    }
    if(cfg.ringback&&!cfg.serverRingbackReference){
      await page.waitForFunction(()=>window.callProgressFrequencies.includes(425),null,{timeout:12000});
      const received=await page.evaluate(async()=>{
        let packets=0;for(const pc of peers)for(const stat of (await pc.getStats()).values())
          if(stat.type==='inbound-rtp')packets+=stat.packetsReceived||0;
        return packets;
      });
      if(received)throw Error('Browser ringback must be local, without server-generated RTP before answer');
    }
    await page.waitForFunction(()=>document.querySelector('.rats-call-state').textContent==='Разговор',null,{timeout:25000});
    if(cfg.staleTurn){
      const state=await page.evaluate(()=>({reads:window.iceConfigReads,expired:window.initialTurnExpired,
        usernames:peers.flatMap(pc=>pc.getConfiguration().iceServers.map(server=>server.username))}));
      if(!state.expired||state.reads<2||state.usernames.includes(expiredTurn.username))
        throw Error('A registered browser must refresh expired TURN credentials before answering');
    }
    if(parallel){
      await parallel.locator('.rats-start').click();
      await parallel.waitForFunction(()=>document.querySelector('.rats-call-state').textContent==='Разговор',null,{timeout:25000});
      if(!await page.evaluate(()=>peers.some(pc=>pc.connectionState==='connected')))throw Error('Second session displaced the first browser phone');
    }
    if(!await page.evaluate(()=>document.querySelector('#rats-browser-agent')?.parentNode===document.body))throw Error('Browser phone must survive outside the card');
    if(await page.locator('#rats-widget-root .rats-agent-hangup').count())throw Error('Duplicate browser controls in the card');
    await page.screenshot({path:path.join(cfg.root,'.runtime/widget-inline.png'),fullPage:true});
    await page.waitForTimeout(1000);
    const mediaPage=recipient||page;
    if(recipient){
      await page.close();
      await recipient.waitForTimeout(1500);
      if(!await recipient.evaluate(()=>peers.some(pc=>pc.connectionState==='connected')))throw Error('Closing initiator page interrupted responsible manager');
    }
    async function mediaStats(mediaPage){return mediaPage.evaluate(async()=>{
      const rows=[];let relay=false;
      for(const pc of window.peers){
        const report=await pc.getStats();
        for(const stat of report.values()){
          if(['inbound-rtp','outbound-rtp'].includes(stat.type))rows.push({type:stat.type,received:stat.packetsReceived||0,sent:stat.packetsSent||0,
            energy:stat.totalAudioEnergy||0,samples:stat.jitterBufferEmittedCount||0,concealed:stat.concealedSamples||0});
          if(stat.type==='transport'&&stat.selectedCandidatePairId){const pair=report.get(stat.selectedCandidatePairId);const candidate=pair&&report.get(pair.localCandidateId);if(candidate&&candidate.candidateType==='relay')relay=true;}
        }
      }
      return {rows,relay};
    });}
    for(const active of parallel?[mediaPage,parallel]:[mediaPage]){
      const result=await mediaStats(active),stats=result.rows;
      console.log('media statistics',JSON.stringify(stats));
      if(!result.relay)throw Error('Selected ICE candidate must use the TURN relay');
      if(!stats.some(s=>s.type==='inbound-rtp'&&s.received>5)||!stats.some(s=>s.type==='outbound-rtp'&&s.sent>5))throw Error('Bidirectional browser SRTP not established');
    }
    if(cfg.journal){
      const before=(await mediaStats(page)).rows.find(row=>row.type==='inbound-rtp');
      if(await page.locator('.rats-agent-toggle').getAttribute('aria-expanded')!=='true')await page.locator('.rats-agent-toggle').click();
      await page.locator('.rats-agent-journal').click();
      await page.locator('.rats-journal-row').first().waitFor();
      if(await page.locator('.rats-journal-row').count()!==1)throw Error('Personal history must contain the current own call');
      await page.locator('.rats-journal-cards a[href="/contacts/detail/123"]').click();
      if(!page.url().endsWith('/contacts/detail/123')||page.context().pages().length!==1)throw Error('History card must open in the current CRM tab');
      await page.waitForTimeout(1000);
      const after=(await mediaStats(page)).rows.find(row=>row.type==='inbound-rtp');
      if(await page.evaluate(()=>window.pageHides)||!after||after.received<=before.received||!await page.evaluate(()=>peers[0].connectionState==='connected'))throw Error('History navigation interrupted the real call');
      await page.locator('#rats-browser-agent').screenshot({path:path.join(cfg.root,'.runtime/widget-journal-active.png')});
      await page.setViewportSize({width:390,height:844});
      await page.waitForTimeout(150);
      const bounds=await page.locator('#rats-browser-agent').boundingBox();
      if(bounds.x<0||bounds.y<0||bounds.x+bounds.width>391||bounds.y+bounds.height>845)throw Error('Journal does not fit the mobile viewport');
      await page.locator('#rats-browser-agent').screenshot({path:path.join(cfg.root,'.runtime/widget-journal-mobile.png')});
      await page.setViewportSize({width:1280,height:720});
      console.log('PASS: personal journal and same-tab contact navigation preserve real WebRTC/SRTP media; mobile bounds fit');
    }
    if(cfg.drag){
      const before=(await mediaStats(page)).rows.find(row=>row.type==='inbound-rtp');
      if(await page.locator('.rats-agent-toggle').getAttribute('aria-expanded')!=='true')await page.locator('.rats-agent-toggle').click();
      const handle=await page.locator('.rats-agent-toggle').boundingBox();
      await page.mouse.move(handle.x+60,handle.y+20);
      await page.mouse.down();
      await page.mouse.move(160,90,{steps:10});
      await page.mouse.up();
      if(await page.locator('.rats-agent-toggle').getAttribute('aria-expanded')!=='true')throw Error('Dragging collapsed the phone');
      const moved=await page.locator('#rats-browser-agent').boundingBox();
      if(Math.abs(moved.x-handle.x)<50)throw Error('Phone did not move during the call');
      await page.waitForTimeout(1000);
      const after=(await mediaStats(page)).rows.find(row=>row.type==='inbound-rtp');
      if(!after||after.received<=before.received||!await page.evaluate(()=>peers[0].connectionState==='connected'))
        throw Error('Moving the phone interrupted the real call');
      console.log('PASS: phone moved while real WebRTC/SRTP media continued');
    }
    if(cfg.navigate){
      const before=(await mediaStats(page)).rows.find(row=>row.type==='inbound-rtp');
      await page.evaluate(()=>{history.pushState({},'','/leads/list/');widget.callbacks.destroy();});
      if(await page.locator('.rats-agent-toggle').getAttribute('aria-expanded')!=='true')await page.locator('.rats-agent-toggle').click();
      await page.locator('.rats-agent-open').click();
      if(!page.url().endsWith('/leads/detail/101')||page.context().pages().length!==1)throw Error('Deal must open in the current CRM tab');
      await page.waitForTimeout(1000);
      const after=(await mediaStats(page)).rows.find(row=>row.type==='inbound-rtp');
      if(await page.evaluate(()=>window.pageHides)||!after||after.received<=before.received||!await page.evaluate(()=>peers[0].connectionState==='connected'))
        throw Error('SPA card navigation interrupted the real call');
    }
    if(cfg.ringback){
      const before=(await mediaStats(mediaPage)).rows.find(row=>row.type==='inbound-rtp');
      await mediaPage.waitForTimeout(2500);
      const after=(await mediaStats(mediaPage)).rows.find(row=>row.type==='inbound-rtp');
      console.log('decoded voice after ringback',JSON.stringify({before,after}));
      if(!before||!after||after.energy<=before.energy+.001||after.samples<=before.samples)
        throw Error('Customer audio is not decoded after ringback');
      if(!await mediaPage.evaluate(()=>{const audio=document.querySelector('audio');return audio&&!audio.paused&&audio.currentTime>0;}))
        throw Error('Conversation audio element is not playing');
    }
    if(cfg.disconnect){
      await page.close();
      await new Promise(resolve=>setTimeout(resolve,1500));
      console.log('PASS: participant close sends scoped hangup beacon');
      return;
    }
    if(recipient){
      await recipient.locator('.rats-agent-hangup').click();
      await recipient.waitForFunction(()=>!document.querySelector('.rats-agent-hangup')||document.querySelector('.rats-agent-hangup').hidden,null,{timeout:10000});
    }else{
      await page.locator(cfg.bulk||cfg.journal?'.rats-agent-current-hangup':cfg.navigate||cfg.drag?'.rats-agent-hangup':'.rats-hangup').click();
      if(!cfg.bulk)await page.waitForFunction(()=>document.querySelector('.rats-call-state').textContent==='Завершён',null,{timeout:10000});
    }
    if(cfg.journal){
      await page.locator('.rats-journal-refresh').click();
      await page.waitForFunction(()=>document.querySelector('.rats-journal-result')?.textContent.includes('Ответ сети'),null,{timeout:20000});
      await page.locator('#rats-browser-agent').screenshot({path:path.join(cfg.root,'.runtime/widget-journal-ended.png')});
    }
    if(cfg.bulk){
      if(cfg.delaySeconds){
        await page.waitForFunction(()=>document.querySelector('.rats-dialer-feedback')?.textContent.includes('Следующий звонок через'),null,{timeout:10000});
        await page.waitForTimeout(750);
        if(await page.evaluate(()=>peers.length)!==1)throw Error('Queue started the next call during its delay');
      }
      await page.waitForFunction(()=>peers.length===2&&peers[1].connectionState==='connected'&&document.querySelector('.rats-call-state').textContent==='Разговор',null,{timeout:25000});
      if(await page.evaluate(()=>peers.filter(pc=>pc.connectionState==='connected').length)!==1)throw Error('Bulk queue opened parallel calls');
      await page.waitForTimeout(1200);
      const second=await page.evaluate(async()=>Array.from((await peers[1].getStats()).values()).filter(stat=>['inbound-rtp','outbound-rtp'].includes(stat.type)));
      if(!second.some(s=>s.packetsReceived>5)||!second.some(s=>s.packetsSent>5))throw Error('Second sequential call has no bidirectional media');
      await page.locator('.rats-agent-current-hangup').click();
      await page.waitForFunction(()=>document.querySelector('.rats-dialer-progress')?.textContent.includes('Обзвон завершён'),null,{timeout:10000});
      if(await page.locator('.rats-dialer-completed').count()!==2)throw Error('Completed calls were classified incorrectly');
      console.log('PASS: two sequential calls through shipped queue, signed API, workers and real bidirectional WebRTC/SRTP');
    }
    if(cfg.incoming){
      fs.writeFileSync(path.join(cfg.folder,'return-ready'),'ready');
      await page.locator('.rats-agent-answer:visible').waitFor({timeout:15000});
      if(await page.locator('.rats-agent-open').getAttribute('href')!=='/leads/detail/101')throw Error('Return call lost the original outbound deal');
      await page.waitForTimeout(3000);
      const progress=JSON.parse(fs.readFileSync(path.join(cfg.folder,'return-progress.json'),'utf8'));
      console.log('incoming ringback before answer',JSON.stringify(progress));
      if(progress.answered||!progress.codes.includes(183)||progress.early_rtp<10||progress.early_ring_ratio<.25)throw Error('Caller has no audible ringback before operator answer');
      await page.locator('.rats-agent-answer').click();
      await page.waitForFunction(()=>document.querySelector('.rats-agent-title')?.textContent==='Разговор',null,{timeout:15000});
      await page.waitForTimeout(1500);
      const inbound=await page.evaluate(async()=>Array.from((await peers[1].getStats()).values()).filter(stat=>['inbound-rtp','outbound-rtp'].includes(stat.type)));
      if(!inbound.some(s=>s.packetsReceived>10&&s.totalAudioEnergy>.001)||!inbound.some(s=>s.packetsSent>10))throw Error('Return conversation has no bidirectional decoded audio');
      const connected=JSON.parse(fs.readFileSync(path.join(cfg.folder,'return-progress.json'),'utf8'));
      console.log('incoming conversation after ringback',JSON.stringify(connected));
      if(connected.voice_rtp<10||connected.voice_energy<=1||connected.voice_ring_ratio>.15)throw Error('Caller audio missing or ringback continued after answer');
      await page.locator('.rats-agent-hangup').click();
      await page.waitForFunction(()=>document.querySelector('.rats-call-state')?.textContent==='Завершён',null,{timeout:10000});
      if(await page.locator('.rats-agent-toggle').getAttribute('aria-expanded')!=='true')await page.locator('.rats-agent-toggle').click();
      await page.locator('.rats-agent-journal').click();
      await page.locator('.rats-journal-filters [data-direction="in"]').click();
      await page.waitForFunction(()=>document.querySelector('.rats-journal-row')&&document.querySelector('.rats-journal-result')?.textContent.includes('Ответ сети'),null,{timeout:20000});
      if(await page.locator('.rats-journal-cards a[href="/leads/detail/101"]').count()!==1)throw Error('Incoming history lost the original deal');
      await page.locator('#rats-browser-agent').screenshot({path:path.join(cfg.root,'.runtime/widget-journal-incoming.png')});
      console.log('PASS: real incoming SIP early media, manual WebRTC answer, original deal link and two-way conversation');
    }
    if(parallel){
      const state=await parallel.evaluate(async({port,token})=>(await fetch('https://localhost:'+port+'/api/v1/amo/widget/v2/me',{headers:{'X-Auth-Token':token}})).json(),{port,token});
      if(state.status!=='busy'||!await parallel.evaluate(()=>peers.some(pc=>pc.connectionState==='connected')))throw Error('First hangup interrupted second conversation or freed its operator');
      await parallel.locator('.rats-hangup').click();
      await parallel.waitForFunction(()=>document.querySelector('.rats-call-state').textContent==='Завершён',null,{timeout:10000});
      console.log('PASS: shared account has two concurrent private SIP/SRTP calls and independent hangup');
    }
    console.log('PASS: shipped widget + signed API + WSS registration + real WebRTC/SRTP + bridge + hangup');
  }finally{await browser.close();server.close();}
})().then(()=>process.exit(0)).catch(error=>{console.error(error);server.close();process.exit(1);});
