import {readFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {afterEach, beforeEach, expect, it, vi} from 'vitest';

const source = readFileSync(resolve('../amo-widget/script.js'), 'utf8');
let widget;
let listeners;
let windowListeners;

function deferred(promise) {
  const result = {done(fn) {promise.then(fn, () => {}); return result;}, fail(fn) {promise.catch(fn); return result;}};
  return result;
}

async function flush() {await vi.advanceTimersByTimeAsync(1);}

function mount(handler, owner=identity, area='lcard') {
  let Constructor;
  const signed = vi.fn(options => deferred(Promise.resolve().then(() =>
    pathOf(options).endsWith('/context') ? {responsible: owner} : handler(options))));
  const jquery = {ajax: options => deferred(Promise.resolve(options.url.includes('/contacts/') ? {
    id: 123, name: 'Client from CRM', custom_fields_values: [{field_code: 'PHONE', values: [{value: '+79990000101'}]}],
  } : {_embedded: {contacts: [{id: 123}]}}))};
  new Function('define', source)((_deps, factory) => {Constructor = factory(jquery);});
  widget = new Constructor();
  widget.system = () => ({area, entity_id: area==='lcard'?101:null, subdomain: 'omkr'});
  widget.get_settings = () => ({ratsUrl: 'https://ats.example.invalid'});
  widget.$authorizedAjax = signed;
  widget.render_template = data => {document.body.innerHTML = data.render;};
  widget.add_action = vi.fn();
  widget.callbacks.render(); widget.callbacks.init();
  return signed;
}

beforeEach(() => {vi.useFakeTimers(); window.localStorage.clear(); listeners = vi.spyOn(document, 'addEventListener'); windowListeners=vi.spyOn(window,'addEventListener');});
afterEach(() => {
  vi.stubGlobal('fetch', vi.fn(async()=>({ok:true})));
  window.dispatchEvent(new Event('pagehide'));
  if (widget) widget.callbacks.destroy();
  for (const [event, listener] of listeners.mock.calls) if (['click','change','input','pointerdown','pointermove','pointerup','pointercancel','lostpointercapture','keydown'].includes(event)) document.removeEventListener(event, listener, false);
  for (const [event, listener] of listeners.mock.calls) if (['pointerdown','keydown'].includes(event)) document.removeEventListener(event, listener, true);
  for (const [event, listener] of windowListeners.mock.calls) if (['pagehide','pageshow','resize'].includes(event)) window.removeEventListener(event, listener);
  vi.clearAllTimers(); vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals(); document.body.innerHTML = '';
  delete window.RATSJsSIP;
  delete window.RATSPhoneWidget;
});

const identity = {operator_name: 'Manager', operator_id: 'operator', status: 'free',
  forward_number_masked: '+7***1000', forward_available: true, browser_online: true};
const pathOf = options => new URL(options.url).pathname;

const journalOwner = {...identity, amo_user_id: 7654321};
const journalCall = {id:'journal-one',source:'attempt',started_at:'2026-12-20T12:00:00Z',ended_at:'2026-12-20T12:01:00Z',
  contact_name:'Клиент журнала',contact_phone:'+79990000101',direction:'out',status:'completed',outcome:'reached',duration_sec:60,
  cards:[{href:'/leads/detail/101',label:'Сделка'},{href:'/contacts/detail/123',label:'Контакт'}]};
const journalPage = (calls=[journalCall], owner=journalOwner) => ({ok:true,operator_id:owner.operator_id,amo_user_id:owner.amo_user_id,
  calls,total:calls.length,offset:0,limit:30,timezone:'Europe/Moscow'});

const taggedCandidate={lead_id:101,lead_name:'Сделка по тегу',contact_id:123,contact_name:'Клиент',phone:'+79990000101'};
function mountTagDialer(handler){
  return mount(options=>{
    const url=new URL(options.url),path=url.pathname.replace('/api/v1/amo/widget/v2','');
    if(path==='/me')return journalOwner;
    if(path==='/dialer/pipelines')return {ok:true,pipelines:[{id:10,name:'Воронка',statuses:[{id:11,name:'Этап'}]}]};
    if(path==='/dialer/card-statuses')return {ok:true,fields:[{id:501,name:'СТАТУС',values:[{id:51,name:'ндз1'}]}]};
    if(handler){const value=handler(path,url,options);if(value!==undefined)return value;}
    if(path==='/dialer/tags')return {ok:true,tags:[{id:701,name:'VICTORY NEW'},{id:702,name:'но'},{id:703,name:'<img src=x>'}]};
    return {ok:true,batch:null};
  },journalOwner);
}
async function openTagDialer(){await flush();document.querySelector('.rats-agent-dialer').click();await flush();}

function chooseTags(...ids){
  const selected=[...document.querySelectorAll('[data-tag-remove]')].map(button=>button.getAttribute('data-tag-remove'));
  selected.filter(id=>!ids.includes(id)).forEach(id=>document.querySelector('[data-tag-remove="'+id+'"]').click());
  if(document.querySelector('.rats-dialer-tag-toggle').getAttribute('aria-expanded')==='false')document.querySelector('.rats-dialer-tag-toggle').click();
  ids.forEach(id=>{const check=document.querySelector('.rats-dialer-tag-check[value="'+id+'"]');if(!check.checked)check.click();});
}
function searchTags(query){
  const input=document.querySelector('.rats-dialer-tag-search');input.value=query;input.dispatchEvent(new Event('input',{bubbles:true}));
}
const tagResponse=(ids,items=[taggedCandidate],extra={})=>({ok:true,tag_ids:ids,tag_match:'any',items,has_more:false,...extra});

it('combines multiple lead tags with pipeline, stage and custom status using signed uncached reads',async()=>{
  const signed=mountTagDialer(path=>path==='/dialer/deals'?tagResponse([701,702]):undefined);
  await openTagDialer();chooseTags('701','702');
  expect([...document.querySelectorAll('.rats-dialer-tag-option')].map(label=>label.textContent)).toEqual(['VICTORY NEW','но','<img src=x>']);
  expect(document.querySelector('#rats-dialer img')).toBeNull();
  document.querySelector('.rats-dialer-card-status').value='51';document.querySelector('.rats-dialer-card-status').dispatchEvent(new Event('change',{bubbles:true}));
  document.querySelector('.rats-dialer-load').click();await flush();
  expect(document.querySelector('.rats-dialer-candidates').textContent).toContain('Сделка по тегу');
  const request=signed.mock.calls.find(([options])=>pathOf(options).endsWith('/dialer/deals'))[0];
  const params=new URL(request.url).searchParams;
  expect(params.getAll('tag_ids')).toEqual(['701','702']);expect(params.get('pipeline_id')).toBe('10');expect(params.get('status_id')).toBe('11');
  expect(params.get('card_status_field_id')).toBe('501');expect(params.get('card_status_value_id')).toBe('51');
  expect(params.has('operator_id')).toBe(false);expect(request.cache).toBe(false);
  expect(document.querySelector('.rats-dialer-tag-hint').textContent).toContain('любым');
});

it('continues a tagged page with its cursor and drops late results when the selection changes',async()=>{
  let release;
  const signed=mountTagDialer((path,url)=>{
    if(path!=='/dialer/deals')return;
    const tags=url.searchParams.getAll('tag_ids');
    if(tags.length===1)return new Promise(resolve=>{release=resolve;});
    if(url.searchParams.has('cursor'))return tagResponse([701,702],[{...taggedCandidate,lead_name:'Следующая страница'}]);
    return tagResponse([701,702],[],{has_more:true,next_cursor:'6:0'});
  });
  await openTagDialer();chooseTags('701');document.querySelector('.rats-dialer-load').click();await flush();
  chooseTags('701','702');document.querySelector('.rats-dialer-load').click();await flush();
  release(tagResponse([701]));await flush();
  expect(document.querySelector('.rats-dialer-candidates').textContent).not.toContain('Сделка по тегу');
  expect(document.querySelector('.rats-dialer-empty').textContent).toContain('Следующие сделки');
  document.querySelector('.rats-dialer-more').click();await flush();
  expect(document.querySelector('.rats-dialer-candidates').textContent).toContain('Следующая страница');
  const next=signed.mock.calls.filter(([options])=>pathOf(options).endsWith('/dialer/deals')).at(-1)[0];
  expect(new URL(next.url).searchParams.get('cursor')).toBe('6:0');
  expect(new URL(next.url).searchParams.getAll('tag_ids')).toEqual(['701','702']);
  document.querySelector('.rats-dialer-reset').click();await flush();
  expect(document.querySelectorAll('[data-tag-remove]')).toHaveLength(0);
  expect(document.querySelector('.rats-dialer-pipeline').value).toBe('');
  expect(document.querySelectorAll('.rats-dialer-candidate')).toHaveLength(0);
});

it('searches names locally without losing selected tags or the displayed candidates',async()=>{
  const signed=mountTagDialer(path=>path==='/dialer/deals'?tagResponse([701,702]):undefined);
  await openTagDialer();chooseTags('701','702');document.querySelector('.rats-dialer-load').click();await flush();
  document.querySelector('.rats-dialer-tag-toggle').click();
  const requests=signed.mock.calls.length;
  searchTags('  new  vicTORY ');
  expect(document.querySelectorAll('.rats-dialer-tag-check')).toHaveLength(1);
  expect(document.querySelector('.rats-dialer-tag-check').value).toBe('701');
  expect(document.querySelectorAll('[data-tag-remove]')).toHaveLength(2);
  expect(document.querySelectorAll('.rats-dialer-candidate')).toHaveLength(1);
  searchTags('НО');expect(document.querySelector('.rats-dialer-tag-check').value).toBe('702');
  searchTags('ничего нет');expect(document.querySelector('.rats-dialer-tag-options').textContent).toContain('Теги не найдены');
  searchTags('<IMG');expect(document.querySelector('.rats-dialer-tag-option').textContent).toBe('<img src=x>');
  expect(document.querySelector('#rats-dialer img')).toBeNull();expect(signed.mock.calls).toHaveLength(requests);
});

it('removes individual chips and clears all tags back to an unfiltered tag selection',async()=>{
  const signed=mountTagDialer((path,url)=>path==='/dialer/deals'?tagResponse(url.searchParams.getAll('tag_ids').map(Number)):undefined);
  await openTagDialer();chooseTags('701','702');
  document.querySelector('[data-tag-remove="701"]').click();
  expect(document.querySelectorAll('[data-tag-remove]')).toHaveLength(1);
  expect(document.querySelector('.rats-dialer-tag-check[value="701"]').checked).toBe(false);
  document.querySelector('.rats-dialer-tag-clear').click();
  expect(document.querySelectorAll('[data-tag-remove]')).toHaveLength(0);
  expect(document.querySelector('#rats-dialer-tag-summary').textContent).toBe('Все теги');
  document.querySelector('.rats-dialer-load').click();await flush();
  const request=signed.mock.calls.filter(([options])=>pathOf(options).endsWith('/dialer/deals')).at(-1)[0];
  expect(new URL(request.url).searchParams.has('tag_ids')).toBe(false);
});

it('keeps focus in the picker while selecting and returns it to the trigger on Escape',async()=>{
  mountTagDialer();await openTagDialer();
  document.querySelector('.rats-dialer-tag-toggle').click();
  expect(document.activeElement.classList.contains('rats-dialer-tag-search')).toBe(true);
  const check=document.querySelector('.rats-dialer-tag-check[value="701"]');check.focus();check.click();
  expect(document.activeElement.value).toBe('701');
  document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));
  expect(document.querySelector('.rats-dialer-tag-panel').hidden).toBe(true);
  expect(document.activeElement.classList.contains('rats-dialer-tag-toggle')).toBe(true);
  document.querySelector('.rats-dialer-tag-toggle').click();document.body.click();
  expect(document.querySelector('.rats-dialer-tag-panel').hidden).toBe(true);
});

it('pages a large catalog locally, distinguishes duplicate names and limits selection to fifty',async()=>{
  const catalog=Array.from({length:101},(_,index)=>({id:800+index,name:index<2?'Одинаковое имя':'Тег '+index}));
  const signed=mountTagDialer(path=>path==='/dialer/tags'?{ok:true,tags:catalog}:undefined);
  await openTagDialer();document.querySelector('.rats-dialer-tag-toggle').click();
  expect(document.querySelectorAll('.rats-dialer-tag-check')).toHaveLength(50);
  expect(document.querySelectorAll('.rats-dialer-tag-option')[0].textContent).toContain('#800');
  const requests=signed.mock.calls.length;
  for(let id=800;id<850;id++)document.querySelector('.rats-dialer-tag-check[value="'+id+'"]').click();
  document.querySelector('.rats-dialer-tag-more').click();
  expect(document.querySelectorAll('.rats-dialer-tag-check')).toHaveLength(100);
  expect(document.querySelector('.rats-dialer-tag-check[value="850"]').disabled).toBe(true);
  document.querySelector('[data-tag-remove="800"]').click();
  expect(document.querySelector('.rats-dialer-tag-check[value="850"]').disabled).toBe(false);
  searchTags('ТЕГ 100');expect(document.querySelectorAll('.rats-dialer-tag-check')).toHaveLength(1);
  expect(document.querySelector('.rats-dialer-tag-check').value).toBe('900');
  expect(document.querySelectorAll('[data-tag-remove]')).toHaveLength(49);
  expect(signed.mock.calls).toHaveLength(requests);
});

it('keeps a removed tag selected and displays an error instead of showing every deal',async()=>{
  const signed=mountTagDialer(path=>{if(path==='/dialer/deals')throw {status:409,responseJSON:{error:'tag_filter_changed'}};});
  await openTagDialer();chooseTags('701','702');document.querySelector('.rats-dialer-load').click();await flush();
  expect(document.querySelectorAll('[data-tag-remove]')).toHaveLength(2);
  expect(document.querySelectorAll('.rats-dialer-candidate')).toHaveLength(0);
  expect(document.querySelector('.rats-dialer-feedback').textContent).toContain('Тег удалён');
  expect(signed.mock.calls.filter(([options])=>pathOf(options).endsWith('/dialer/deals'))).toHaveLength(1);
});

it('explains that the server needs an update when tag metadata is unavailable',async()=>{
  mountTagDialer(path=>{if(path==='/dialer/tags')throw {status:404};});await openTagDialer();
  expect(document.querySelector('.rats-dialer-load').disabled).toBe(true);
  expect(document.querySelector('.rats-dialer-feedback').textContent).toContain('Обновите сервер');
});

it.each([{tag_id:701},{tag_ids:[701],tag_match:'any'},{tag_ids:[701,702],tag_match:'all'}])('rejects a response that did not acknowledge the full tag selection and match mode: %j',async response=>{
  mountTagDialer(path=>path==='/dialer/deals'?{ok:true,items:[taggedCandidate],has_more:false,...response}:undefined);
  await openTagDialer();chooseTags('701','702');document.querySelector('.rats-dialer-load').click();await flush();
  expect(document.querySelectorAll('.rats-dialer-candidate')).toHaveLength(0);
  expect(document.querySelector('.rats-dialer-feedback').textContent).toContain('Обновите сервер');
});

it('opens personal signed history and navigates to CRM cards while preserving current call controls',async()=>{
  vi.stubGlobal('APP',{navigate:vi.fn()});
  const active={call_id:'live-journal-call',state:'connected',mode:'forward',context:{entity_type:'leads',entity_id:101,phone:'+79990000101'}};
  const signed=mount(options=>pathOf(options).endsWith('/me')?{...journalOwner,active_call:active}:pathOf(options).endsWith('/journal')?journalPage():active,journalOwner);
  await flush();
  document.querySelector('.rats-agent-journal').click();await flush();
  expect(document.querySelector('.rats-agent-journal').getAttribute('aria-pressed')).toBe('true');
  expect(document.querySelector('.rats-journal-rows').textContent).toContain('Клиент журнала');
  expect(document.querySelector('.rats-agent-current').hidden).toBe(false);
  expect(document.querySelector('.rats-agent-current-hangup').hidden).toBe(false);
  const request=signed.mock.calls.find(([options])=>pathOf(options).endsWith('/journal'))[0];
  expect(request.cache).toBe(false);expect(request.xhrFields.withCredentials).toBe(false);
  expect(new URL(request.url).searchParams.has('operator_id')).toBe(false);
  document.querySelector('.rats-journal-cards a').click();
  expect(APP.navigate).toHaveBeenCalledWith('/leads/detail/101');
  widget.callbacks.destroy();
  expect(document.querySelector('.rats-agent-current').hidden).toBe(false);
  expect(signed.mock.calls.some(([options])=>pathOf(options).endsWith('/hangup'))).toBe(false);
  vi.stubGlobal('APP',{});
  const click=new MouseEvent('click',{bubbles:true,cancelable:true,button:0});
  document.querySelector('.rats-journal-cards a').dispatchEvent(click);
  expect(click.defaultPrevented).toBe(true);
  expect(document.querySelector('.rats-journal-feedback').textContent).toContain('Не удалось открыть карточку');
});

it('paginates history, filters directions and ignores a late response from the previous filter',async()=>{
  let release;
  const signed=mount(options=>{
    if(pathOf(options).endsWith('/me'))return journalOwner;
    const url=new URL(options.url);
    if(url.pathname.endsWith('/journal')){
      if(url.searchParams.get('direction')==='all')return new Promise(resolve=>{release=resolve;});
      if(url.searchParams.get('offset')==='30')return journalPage([{...journalCall,id:'last',contact_name:'Последний'}]);
      return {...journalPage(Array.from({length:30},(_,index)=>({...journalCall,id:String(index)}))),total:31};
    }
    return {ok:true};
  },journalOwner);
  await flush();document.querySelector('.rats-agent-journal').click();await flush();
  document.querySelector('.rats-journal-filters [data-direction="out"]').click();await flush();
  expect(document.querySelectorAll('.rats-journal-row')).toHaveLength(30);
  release(journalPage([{...journalCall,contact_name:'Устаревший ответ'}]));await flush();
  expect(document.querySelector('.rats-journal-rows').textContent).not.toContain('Устаревший ответ');
  document.querySelector('.rats-journal-next').click();await flush();
  expect(document.querySelector('.rats-journal-rows').textContent).toContain('Последний');
  expect(signed.mock.calls.some(([options])=>new URL(options.url).searchParams.get('offset')==='30')).toBe(true);
  document.querySelector('.rats-journal-refresh').click();await flush();
  expect(document.querySelectorAll('.rats-journal-row')).toHaveLength(30);
});

it('updates visible history periodically, pauses hidden history and clears it after an authorization failure',async()=>{
  vi.spyOn(document,'hidden','get').mockReturnValue(false);
  let fail=false,failIdentity=false;
  const signed=mount(options=>{
    if(pathOf(options).endsWith('/me')){
      if(failIdentity)throw {status:401,responseJSON:{error:'amo_widget_token_invalid'}};
      return journalOwner;
    }
    if(pathOf(options).endsWith('/journal')){
      if(fail)throw {status:401,responseJSON:{error:'amo_widget_token_invalid'}};
      return journalPage();
    }
    return {ok:true};
  },journalOwner);
  await flush();document.querySelector('.rats-agent-journal').click();await flush();
  const reads=()=>signed.mock.calls.filter(([options])=>pathOf(options).endsWith('/journal')).length;
  expect(reads()).toBe(1);await vi.advanceTimersByTimeAsync(17000);expect(reads()).toBe(2);
  document.querySelector('.rats-agent-phone').click();await vi.advanceTimersByTimeAsync(17000);expect(reads()).toBe(2);
  document.querySelector('.rats-agent-journal').click();await flush();fail=true;
  document.querySelector('.rats-journal-refresh').click();await flush();
  expect(document.querySelectorAll('.rats-journal-row')).toHaveLength(0);
  expect(document.querySelector('.rats-journal-feedback').textContent).toContain('Подпись amoCRM');
  fail=false;document.querySelector('.rats-journal-refresh').click();await flush();
  expect(document.querySelectorAll('.rats-journal-row')).toHaveLength(1);
  failIdentity=true;await vi.advanceTimersByTimeAsync(17000);
  expect(document.querySelectorAll('.rats-journal-row')).toHaveLength(0);
  expect(document.querySelector('.rats-journal-feedback').textContent).toContain('Подпись amoCRM');
});

it('renders history text safely and accepts only internal CRM card paths',async()=>{
  mount(options=>pathOf(options).endsWith('/me')?journalOwner:journalPage([{...journalCall,
    contact_name:'<img src=x onerror=alert(1)>',cards:[{href:'https://outside.example/leads/detail/1',label:'Внешняя'},...journalCall.cards]}]),journalOwner);
  await flush();document.querySelector('.rats-agent-journal').click();await flush();
  expect(document.querySelector('.rats-journal-rows img')).toBeNull();
  expect(document.querySelector('.rats-journal-rows').textContent).toContain('<img src=x');
  expect(document.querySelectorAll('.rats-journal-cards a')).toHaveLength(2);
  expect(document.querySelector('.rats-journal-cards').textContent).not.toContain('Внешняя');
});

it('drops the previous operator history and its pending response when signed identity changes',async()=>{
  vi.spyOn(document,'hidden','get').mockReturnValue(false);
  let owner=journalOwner,release;
  mount(options=>{
    if(pathOf(options).endsWith('/me'))return owner;
    if(pathOf(options).endsWith('/journal')){
      if(owner===journalOwner)return new Promise(resolve=>{release=resolve;});
      return journalPage([{...journalCall,contact_name:'Личный клиент второго'}],owner);
    }
    return {ok:true};
  },journalOwner);
  await flush();document.querySelector('.rats-agent-journal').click();await flush();
  owner={...journalOwner,operator_id:'operator-two',amo_user_id:7654322};
  await vi.advanceTimersByTimeAsync(17000);
  expect(document.querySelector('.rats-journal-rows').textContent).toContain('Личный клиент второго');
  release(journalPage([{...journalCall,contact_name:'Чужой поздний ответ'}]));await flush();
  expect(document.querySelector('.rats-journal-rows').textContent).not.toContain('Чужой поздний ответ');
});

it('keeps calling disabled until the signed identity has arrived', async () => {
  let identify;
  const signed = mount(() => new Promise(resolve => {identify = resolve;}));
  await flush();
  expect(document.querySelector('.rats-start').disabled).toBe(true);
  identify(identity); await flush();
  expect(document.querySelector('.rats-start').disabled).toBe(false);
  expect(signed.mock.calls[0][0].xhrFields.withCredentials).toBe(false);
  expect(document.querySelector('.rats-user').textContent).toBe('Manager');
});

it('lets the participant cancel their active call from another computer and waits for confirmed termination', async () => {
  let cancelled=false, ended=false;
  const signed=mount(options => {
    if(pathOf(options).endsWith('/me'))return {...identity,active_call:{call_id:'owned-call',state:'reconciliation_required'}};
    if(pathOf(options).endsWith('/hangup')){cancelled=true;return {ok:true,state:'ending'};}
    return {call_id:'owned-call',state:ended?'ended':'reconciliation_required',cancel_requested:cancelled};
  });
  await flush();
  expect(document.querySelector('.rats-hangup').disabled).toBe(false);
  document.querySelector('.rats-hangup').click();await flush();
  expect(signed.mock.calls.some(([o])=>pathOf(o).endsWith('/owned-call/hangup'))).toBe(true);
  await vi.advanceTimersByTimeAsync(1800);
  expect(document.querySelector('.rats-call-state').textContent).toBe('Завершаем');
  expect(document.querySelector('.rats-start').disabled).toBe(true);
  ended=true;await vi.advanceTimersByTimeAsync(1800);
  expect(document.querySelector('.rats-call-state').textContent).toBe('Завершён');
  expect(document.querySelector('.rats-hangup').disabled).toBe(true);
});

it('double click creates and starts one request; no keypress is required', async () => {
  const signed = mount(options => pathOf(options).endsWith('/me') ? identity : {call_id: 'call-one', state: 'queued', operator_call_token: 'nonce'});
  await flush();
  document.querySelector('.rats-mode-forward').click();
  document.querySelector('.rats-start').click(); document.querySelector('.rats-start').click();
  await flush();
  const calls = signed.mock.calls.map(([value]) => value);
  expect(calls.filter(value => pathOf(value).endsWith('/calls'))).toHaveLength(1);
  expect(calls.filter(value => pathOf(value).endsWith('/start'))).toHaveLength(1);
  const command = JSON.parse(calls.find(value => pathOf(value).endsWith('/calls')).data);
  expect(command.mode).toBe('forward');
  expect(command.crm_contact_id).toBe(123);
  expect(command.amo_user_id).toBeUndefined();
  expect(command.operator_id).toBeUndefined();
});

it('honors forwarding selected without a mouse click and keeps it after refresh', async () => {
  const mic=vi.fn();
  Object.defineProperty(navigator,'mediaDevices',{configurable:true,value:{getUserMedia:mic}});
  const signed=mount(options=>pathOf(options).endsWith('/me')?identity:{call_id:'forward-call',state:'queued'});
  await flush();
  const forward=document.querySelector('.rats-mode-forward');
  forward.checked=true;forward.dispatchEvent(new Event('change',{bubbles:true}));
  await vi.advanceTimersByTimeAsync(1800);
  expect(forward.checked).toBe(true);
  document.querySelector('.rats-start').click();await flush();
  const command=signed.mock.calls.find(([o])=>pathOf(o).endsWith('/calls'))[0];
  expect(JSON.parse(command.data).mode).toBe('forward');
  expect(mic).not.toHaveBeenCalled();
});

it('uses the card responsible and starts their browser without requesting the initiators microphone', async () => {
  const getUserMedia = vi.fn();
  Object.defineProperty(navigator, 'mediaDevices', {configurable: true, value: {getUserMedia}});
  const owner = {...identity, operator_id: 'responsible', operator_name: 'Renat', forward_number_masked: '+7***2000'};
  const signed = mount(options => pathOf(options).endsWith('/me') ? identity :
    {call_id: 'remote-call', state: 'queued', is_participant: false}, owner);
  await flush();
  expect(document.querySelector('.rats-user').textContent).toBe('Renat');
  expect(document.querySelector('.rats-forward').textContent).toBe('+7***2000');
  document.querySelector('.rats-start').click();await flush();
  expect(getUserMedia).not.toHaveBeenCalled();
  const command = signed.mock.calls.find(([value]) => pathOf(value).endsWith('/calls'))[0];
  expect(JSON.parse(command.data)).toMatchObject({mode: 'browser', protocol_version: 3});
  expect(JSON.parse(command.data).operator_id).toBeUndefined();
});

it('refreshes the responsible and forwarding number while the same card stays open', async () => {
  const owner = {...identity, operator_name: 'Ilya'};
  mount(() => identity, owner);await flush();
  expect(document.querySelector('.rats-user').textContent).toBe('Ilya');
  owner.operator_name='Renat';owner.operator_id='responsible';owner.forward_number_masked='+7***2000';
  await vi.advanceTimersByTimeAsync(5200);
  expect(document.querySelector('.rats-user').textContent).toBe('Renat');
  expect(document.querySelector('.rats-forward').textContent).toBe('+7***2000');
});

it('clears a removed forwarding number and keeps the selected phone mode through a card rerender', async()=>{
  const owner={...identity};
  mount(()=>identity,owner);await flush();
  document.querySelector('.rats-mode-forward').click();await flush();
  owner.forward_number_masked='';owner.forward_available=false;
  await vi.advanceTimersByTimeAsync(5200);
  expect(document.querySelector('.rats-forward').textContent).toBe('Не назначен');
  expect(document.querySelector('.rats-manager-status').textContent).toBe('Телефон ответственного не назначен');
  expect(document.querySelector('.rats-agent-host').hidden).toBe(true);
  widget.callbacks.destroy();widget.callbacks.render();widget.callbacks.init();await flush();
  expect(document.querySelector('.rats-mode-forward').checked).toBe(true);
  expect(document.querySelectorAll('#rats-widget-root')).toHaveLength(1);
  expect(window.localStorage.getItem('rats.phone.mode')).toBe('forward');
});

it('shows the global phone immediately and retries a missing CRM binding without reopening a card', async()=>{
  let bound=false;
  mount(options=>{
    if(pathOf(options).endsWith('/me')&&!bound)throw {status:409,responseJSON:{error:'operator_mapping_missing'}};
    return identity;
  },identity,'dashboard');
  expect(document.querySelector('#rats-browser-agent').hidden).toBe(false);
  await flush();
  expect(document.querySelector('.rats-agent-status').textContent).toContain('оператор');
  bound=true;await vi.advanceTimersByTimeAsync(6800);
  expect(document.querySelector('#rats-browser-agent').hidden).toBe(false);
  expect(document.querySelector('.rats-agent-status').textContent).toContain('не настроен');
});

it('reattaches the global phone after CRM replaces the page content', async()=>{
  mount(()=>identity,identity,'dashboard');await flush();
  document.body.replaceChildren(document.createElement('main'));
  await flush();
  expect(document.querySelector('#rats-browser-agent')?.parentNode).toBe(document.body);
  expect(document.querySelector('#rats-browser-agent').hidden).toBe(false);
});

it('keeps a forwarded call visible with hangup controls outside its card', async()=>{
  const call={call_id:'forwarded',mode:'forward',state:'ringing_operator',context:{contact_name:'Client',phone:'+79990000101'}};
  let stopped=false;
  mount(options=>{
    if(pathOf(options).endsWith('/me'))return {...identity,forward_call:call};
    if(pathOf(options).endsWith('/hangup')){stopped=true;return {ok:true};}
    return call;
  },identity,'dashboard');await flush();
  expect(document.querySelector('.rats-agent-title').textContent).toBe('Вызываем менеджера');
  expect(document.querySelector('.rats-agent-status').textContent).toContain('личный телефон');
  expect(document.querySelector('.rats-agent-hangup').hidden).toBe(false);
  document.querySelector('.rats-agent-hangup').click();await flush();
  expect(stopped).toBe(true);
});

it('keeps the receiving phone through card destruction and reconnects after browser back navigation', async () => {
  const agents=[];
  class UA {
    constructor(){this.events={};this.stop=vi.fn();agents.push(this);}
    on(name, fn){this.events[name]=fn;}
    start(){this.events.registered();}
  }
  window.RATSJsSIP={UA,WebSocketInterface:class {}};
  mount(options => {
    if(pathOf(options).endsWith('/me'))return {...identity,browser_available:true};
    if(pathOf(options).endsWith('/webrtc/config'))return {ready:true,wss_url:'wss://ats.example.invalid/ws',sip_uri:'sip:manager@ats.example.invalid',sip_password:'fixture-only'};
    return {ok:true};
  });
  await flush();expect(agents).toHaveLength(1);
  widget.callbacks.destroy();expect(agents[0].stop).not.toHaveBeenCalled();
  window.dispatchEvent(new Event('pagehide'));expect(agents[0].stop).toHaveBeenCalledOnce();
  const event=new Event('pageshow');Object.defineProperty(event,'persisted',{value:true});
  window.dispatchEvent(event);await flush();expect(agents).toHaveLength(2);
});

it('retries an ambiguous network failure with the same request ID', async () => {
  let attempts = 0;
  const signed = mount(options => {
    if (pathOf(options).endsWith('/me')) return identity;
    if (pathOf(options).endsWith('/calls') && ++attempts === 1) throw {status: 503, responseJSON: {error: 'connection_failed'}};
    return {call_id: 'call-one', state: 'queued', operator_call_token: 'nonce'};
  });
  await flush(); document.querySelector('.rats-mode-forward').click(); document.querySelector('.rats-start').click(); await flush();
  document.querySelector('.rats-start').click(); await flush();
  const commands = signed.mock.calls.filter(([value]) => pathOf(value).endsWith('/calls')).map(([value]) => JSON.parse(value.data));
  expect(commands).toHaveLength(2);
  expect(commands[0].client_request_id).toBe(commands[1].client_request_id);
});

it('can resume an ambiguous request after navigating to another card without changing its destination or request ID', async () => {
  let tries=0;
  const signed=mount(options=>{
    if(pathOf(options).endsWith('/me'))return identity;
    if(pathOf(options).endsWith('/calls')&&++tries===1)throw {status:0};
    return {call_id:'original-call',state:'queued'};
  });
  await flush();document.querySelector('.rats-mode-forward').click();
  document.querySelector('.rats-start').click();await flush();
  widget.system=()=>({area:'lcard',entity_id:202,subdomain:'omkr'});
  await vi.advanceTimersByTimeAsync(5200);
  expect(document.querySelector('.rats-retry').hidden).toBe(false);
  document.querySelector('.rats-retry').click();await flush();
  const requests=signed.mock.calls.filter(([o])=>pathOf(o).endsWith('/calls')).map(([o])=>JSON.parse(o.data));
  expect(requests).toHaveLength(2);expect(requests[0]).toEqual(requests[1]);
  expect(requests[1].entity_id).toBe(101);
});

it('resolves a clicked phone through card membership even when the SDK supplies a different contact ID', async () => {
  const signed=mount(options=>pathOf(options).endsWith('/me')?identity:{call_id:'verified',state:'queued'});
  await flush();document.querySelector('.rats-mode-forward').click();
  widget.add_action.mock.calls[0][1]({contact_id:999,value:'+79990000101'});await flush();
  const command=JSON.parse(signed.mock.calls.find(([o])=>pathOf(o).endsWith('/calls'))[0].data);
  expect(command.crm_contact_id).toBe(123);
});

it('shares pending SIP initialization and serializes slow heartbeats', async () => {
  const agents=[];let leased,beat;
  class UA{
    constructor(){this.events={};agents.push(this);}
    on(name,fn){this.events[name]=fn;}
    start(){}
    stop(){}
  }
  window.RATSJsSIP={UA,WebSocketInterface:class{}};
  const signed=mount(options=>{
    const path=pathOf(options);
    if(path.endsWith('/me'))return {...identity,browser_available:true};
    if(path.endsWith('/agent/lease'))return new Promise(resolve=>{leased=resolve;});
    if(path.endsWith('/webrtc/config'))return {ready:true,wss_url:'wss://ats.example.invalid/ws',sip_uri:'sip:manager@ats.example.invalid',sip_password:'fixture'};
    if(path.endsWith('/heartbeat'))return new Promise(resolve=>{beat=resolve;});
    return {ok:true};
  });
  await flush();widget.callbacks.init();await flush();
  expect(signed.mock.calls.filter(([o])=>pathOf(o).endsWith('/agent/lease'))).toHaveLength(1);
  leased({ok:true});await flush();expect(agents).toHaveLength(1);
  expect(document.querySelector('.rats-agent-status').textContent).not.toContain('зарегистрирован');
  agents[0].events.registered();await flush();
  await vi.advanceTimersByTimeAsync(9000);
  expect(signed.mock.calls.filter(([o])=>pathOf(o).endsWith('/heartbeat'))).toHaveLength(1);
  beat({status:'free'});await flush();
  await vi.advanceTimersByTimeAsync(3500);
  expect(signed.mock.calls.filter(([o])=>pathOf(o).endsWith('/heartbeat'))).toHaveLength(2);
});

it('ignores a late heartbeat rejection belonging to the page before back navigation', async () => {
  const agents=[],beats=[];
  class UA{
    constructor(){this.events={};this.stop=vi.fn();agents.push(this);}
    on(name,fn){this.events[name]=fn;}
    start(){this.events.registered();}
  }
  window.RATSJsSIP={UA,WebSocketInterface:class{}};
  mount(options=>{
    const path=pathOf(options);
    if(path.endsWith('/me'))return {...identity,browser_available:true};
    if(path.endsWith('/webrtc/config'))return {ready:true,wss_url:'wss://ats.example.invalid/ws',sip_uri:'sip:manager@ats.example.invalid',sip_password:'fixture'};
    if(path.endsWith('/heartbeat'))return new Promise((resolve,reject)=>beats.push({resolve,reject}));
    return {ok:true};
  });
  await flush();expect(beats).toHaveLength(1);
  window.dispatchEvent(new Event('pagehide'));
  const event=new Event('pageshow');Object.defineProperty(event,'persisted',{value:true});
  window.dispatchEvent(event);await flush();
  expect(agents).toHaveLength(2);expect(beats).toHaveLength(2);
  beats[0].reject({status:409,responseJSON:{error:'agent_session_lost'}});await flush();
  expect(agents[1].stop).not.toHaveBeenCalled();
  expect(document.querySelector('.rats-agent-status').textContent).toContain('зарегистрирован');
  beats[1].resolve({status:'free'});await flush();
});

it('rejects an unrelated SIP invite and waits for the real bridge before showing a conversation', async () => {
  let ua;
  class UA {
    constructor() {this.events = {}; ua = this;}
    on(name, fn) {this.events[name] = fn;}
    start() {this.events.registered();}
    stop() {}
  }
  window.RATSJsSIP = {UA, WebSocketInterface: class {}};
  Object.defineProperty(navigator, 'mediaDevices', {configurable: true, value: {getUserMedia: vi.fn(async () => ({active: true, getTracks: () => [{stop() {}}]}))}});
  let serverState = 'ringing_operator';
  const signed = mount(options => {
    if (pathOf(options).endsWith('/me')) return {...identity, browser_available: true};
    if (pathOf(options).endsWith('/webrtc/config')) return {ready: true, wss_url: 'wss://ats.example.invalid/asterisk/ws', sip_uri: 'sip:manager@ats.example.invalid', sip_password: 'fixture-only'};
    return {call_id: 'browser-call', operator_call_token: 'a'.repeat(48), state: serverState,
      is_participant: true, context: {contact_name: 'Client'}};
  });
  await flush(); document.querySelector('.rats-mode-browser').click(); await flush();
  document.querySelector('.rats-start').click(); await flush();
  const bad = {terminate: vi.fn()};
  ua.events.newRTCSession({originator: 'remote', session: bad, request: {getHeader: () => 'unrelated'}});
  expect(bad.terminate).toHaveBeenCalledOnce();
  const handlers = {};
  const pcEvents = {};
  const pc = {connectionState: 'new', addEventListener: (name, fn) => {pcEvents[name] = fn;}};
  const session = {connection: pc, terminate: vi.fn(), answer: vi.fn(), on: (name, fn) => {handlers[name] = fn;}};
  ua.events.newRTCSession({originator: 'remote', session, request: {getHeader: () => 'a'.repeat(48)}});
  await flush();
  expect(session.answer).toHaveBeenCalledOnce();
  const actualEvents={};
  const actual={connectionState:'new',addEventListener:(name,fn)=>{actualEvents[name]=fn;}};
  handlers.peerconnection({peerconnection:actual});
  handlers.confirmed(); await flush();
  expect(document.querySelector('.rats-call-state').textContent).not.toBe('Разговор');
  expect(signed.mock.calls.some(([value]) => pathOf(value).endsWith('/ready'))).toBe(false);
  pc.connectionState='connected';pcEvents.connectionstatechange();await flush();
  expect(signed.mock.calls.some(([value]) => pathOf(value).endsWith('/ready'))).toBe(false);
  actual.connectionState='connected';actualEvents.connectionstatechange();await flush();
  expect(signed.mock.calls.some(([value]) => pathOf(value).endsWith('/ready'))).toBe(true);
  serverState = 'connected'; await vi.advanceTimersByTimeAsync(1800);
  expect(document.querySelector('.rats-call-state').textContent).toBe('Разговор');
  expect(document.querySelector('#rats-browser-agent').parentNode).toBe(document.body);
  expect(document.querySelector('#rats-widget-root #rats-browser-agent')).toBeNull();
  expect(document.querySelector('.rats-agent-hangup').hidden).toBe(false);
});

function receivingPhone({area='dashboard', rejectInvite=false, blockedSound=false, name='Incoming client', contact=123, ready}={}) {
  let ua, state='ringing_operator', callId='incoming-call';
  const oscillators=[], contexts=[];
  class Audio {
    constructor(){this.state='suspended';this.currentTime=0;this.destination={};this.events={};contexts.push(this);}
    addEventListener(name,fn){this.events[name]=fn;}
    resume(){
      if(blockedSound)return Promise.reject(new Error('Autoplay blocked'));
      this.state='running';this.events.statechange?.();return Promise.resolve();
    }
    suspend(){this.state='suspended';this.events.statechange?.();return Promise.resolve();}
    createGain(){return {connect:vi.fn(),disconnect:vi.fn(),gain:{setValueAtTime:vi.fn(),linearRampToValueAtTime:vi.fn()}};}
    createOscillator(){const oscillator={frequency:{value:0},connect:vi.fn(),disconnect:vi.fn(),start:vi.fn(),stop:vi.fn()};oscillators.push(oscillator);return oscillator;}
  }
  vi.stubGlobal('AudioContext',Audio);
  class UA {
    constructor(){this.events={};ua=this;this.stop=vi.fn();}
    on(name,fn){this.events[name]=fn;}
    start(){this.events.registered();}
  }
  window.RATSJsSIP={UA,WebSocketInterface:class{}};
  const stream={active:true,getTracks:()=>[{stop:vi.fn()}]};
  const mic=vi.fn(async()=>stream);
  Object.defineProperty(navigator,'mediaDevices',{configurable:true,value:{getUserMedia:mic}});
  const call=()=>({call_id:callId,state,operator_call_token:'a'.repeat(48),is_participant:true,
    context:{contact_id:contact,contact_name:name,phone:'+79990000101'}});
  const signed=mount(options=>{
    const path=pathOf(options);
    if(path.endsWith('/me'))return {...identity,browser_available:true};
    if(path.endsWith('/webrtc/config'))return {ready:true,wss_url:'wss://ats.example.invalid/ws',sip_uri:'sip:manager@ats.example.invalid',sip_password:'fixture'};
    if(path.endsWith('/agent/invite')&&rejectInvite)throw {status:403};
    if(path.endsWith('/ready')&&ready)return ready(options);
    if(path.endsWith('/hangup')){state='failed';return {ok:true};}
    if(path.endsWith('/agent/invite')||path.endsWith('/calls/'+callId))return call();
    return {ok:true};
  },identity,area);
  function makeSession(){
    const events={},pcEvents={};let mediaSources=[];
    const session={connection:{connectionState:'new',addEventListener:(name,fn)=>{pcEvents[name]=fn;},
      getReceivers:()=>[{track:{kind:'audio'},getSynchronizationSources:()=>mediaSources}]},
      on:(name,fn)=>{(events[name]??=[]).push(fn);},answer:vi.fn(),
      terminate:vi.fn(()=>{events.ended?.forEach(fn=>fn());})};
    return {session,pcEvents,emit:(name,value)=>events[name]?.forEach(fn=>fn(value)),
      remoteTrack:(stream={getTracks:()=>[]})=>{mediaSources=[{source:1}];pcEvents.track({streams:[stream]});}};
  }
  const first=makeSession();let current=first;
  return {signed,...first,mic,contexts,oscillators,
    invite:()=>ua.events.newRTCSession({originator:'remote',session:current.session,request:{getHeader:()=> 'a'.repeat(48)}}),
    nextCall:id=>{callId=id;state='ringing_operator';current=makeSession();return current;},
    setState:value=>{state=value;},ua:()=>ua};
}

it.each(['peerconnection','confirmed'])('ignores a late %s from the previous call before authorizing the next customer', async(event)=>{
  vi.spyOn(HTMLMediaElement.prototype,'play').mockResolvedValue();
  const phone=receivingPhone();await flush();phone.invite();await flush();
  document.querySelector('.rats-agent-answer').click();await flush();
  phone.session.connection.connectionState='connected';phone.emit('confirmed');phone.pcEvents.connectionstatechange();
  phone.setState('ended');phone.emit('ended');await vi.advanceTimersByTimeAsync(1800);
  const second=phone.nextCall('second-call');phone.invite();await flush();
  document.querySelector('.rats-agent-answer').click();await flush();
  expect(second.session.answer).toHaveBeenCalledOnce();
  second.emit('confirmed');
  phone.emit(event,{peerconnection:phone.session.connection});phone.pcEvents.connectionstatechange();await flush();
  const readyCalls=()=>phone.signed.mock.calls.filter(([o])=>pathOf(o).endsWith('/calls/second-call/ready'));
  expect(readyCalls()).toHaveLength(0);
  second.session.connection.connectionState='connected';second.pcEvents.connectionstatechange();
  const stream={getTracks:()=>[]};second.remoteTrack(stream);await flush();
  expect(document.querySelector('audio').srcObject).toBe(stream);
  expect(readyCalls()).toHaveLength(1);
  phone.pcEvents.connectionstatechange();phone.emit('failed');await flush();
  expect(document.querySelector('audio').srcObject).toBe(stream);
});

it('keeps a failed readiness response from a finished call out of the following call', async()=>{
  let rejectOld;
  const phone=receivingPhone({ready:options=>pathOf(options).endsWith('/calls/incoming-call/ready')?
    new Promise((_resolve,reject)=>{rejectOld=reject;}):{ok:true}});
  await flush();phone.invite();await flush();
  document.querySelector('.rats-agent-answer').click();await flush();
  phone.session.connection.connectionState='connected';phone.emit('confirmed');phone.pcEvents.connectionstatechange();await flush();
  expect(rejectOld).toBeTypeOf('function');
  phone.setState('ended');phone.emit('ended');await vi.advanceTimersByTimeAsync(1800);
  const second=phone.nextCall('second-call');phone.invite();await flush();
  document.querySelector('.rats-agent-answer').click();await flush();
  second.session.connection.connectionState='connected';second.emit('confirmed');second.pcEvents.connectionstatechange();await flush();
  rejectOld({status:409,responseJSON:{error:{code:'call_not_ready'}}});await flush();
  await vi.advanceTimersByTimeAsync(1800);
  expect(phone.signed.mock.calls.filter(([o])=>pathOf(o).endsWith('/calls/second-call/ready'))).toHaveLength(1);
  expect(document.querySelector('.rats-agent-status').textContent).not.toContain('call_not_ready');
});

it('still retries readiness when the current call receives a temporary API error', async()=>{
  let requests=0;
  const phone=receivingPhone({ready:()=>{if(++requests===1)throw {status:502};return {ok:true};}});
  await flush();phone.invite();await flush();
  document.querySelector('.rats-agent-answer').click();await flush();
  phone.session.connection.connectionState='connected';phone.pcEvents.connectionstatechange();await flush();
  expect(requests).toBe(1);
  await vi.advanceTimersByTimeAsync(1800);
  expect(requests).toBe(2);
  await vi.advanceTimersByTimeAsync(1800);
  expect(requests).toBe(2);
});

it('reveals blocked conversation audio and keeps recovery visible through polling and collapse', async()=>{
  const play=vi.spyOn(HTMLMediaElement.prototype,'play').mockRejectedValue(new DOMException('Blocked','NotAllowedError'));
  const phone=receivingPhone();await flush();phone.invite();await flush();
  document.querySelector('.rats-agent-answer').click();await flush();
  document.querySelector('.rats-agent-toggle').click();
  expect(document.querySelector('.rats-agent-details').hidden).toBe(true);
  phone.remoteTrack();await flush();
  expect(document.querySelector('.rats-agent-details').hidden).toBe(false);
  expect(document.querySelector('.rats-agent-audio').hidden).toBe(false);
  expect(document.querySelector('.rats-agent-audio-warning').hidden).toBe(false);
  phone.setState('connected');await vi.advanceTimersByTimeAsync(1800);
  expect(document.querySelector('.rats-agent-audio-warning').hidden).toBe(false);
  document.querySelector('.rats-agent-toggle').click();
  expect(document.querySelector('.rats-agent-summary').textContent).toContain('Звук разговора не включён');
  document.querySelector('.rats-agent-toggle').click();
  play.mockResolvedValue();document.querySelector('.rats-agent-audio').click();await flush();
  expect(document.querySelector('.rats-agent-audio').hidden).toBe(true);
  expect(document.querySelector('.rats-agent-audio-warning').hidden).toBe(true);
  expect(document.querySelector('.rats-agent-summary').textContent).not.toContain('не включён');
  phone.emit('ended');await flush();
  expect(document.querySelector('audio').srcObject).toBeNull();
});

it('ignores a delayed playback failure after the conversation ends', async()=>{
  let reject;
  vi.spyOn(HTMLMediaElement.prototype,'play').mockImplementation(()=>new Promise((resolve,fail)=>{reject=fail;}));
  const phone=receivingPhone();await flush();phone.invite();await flush();
  phone.remoteTrack();await flush();phone.emit('ended');await flush();
  reject(new DOMException('Blocked','NotAllowedError'));await flush();
  expect(document.querySelector('.rats-agent-audio-warning').hidden).toBe(true);
  expect(document.querySelector('.rats-agent-summary').textContent).toBe('Готов к входящим');
});

it('tests speakers without a call or microphone request and preserves muted ringing', async()=>{
  const phone=receivingPhone();await flush();
  document.querySelector('.rats-agent-ringtone').click();await flush();
  document.querySelector('.rats-agent-ringtone').click();await flush();
  expect(window.localStorage.getItem('rats.phone.sound')).toBe('off');
  document.querySelector('.rats-agent-sound-test').click();await flush();
  expect(phone.oscillators).toHaveLength(4);
  expect(phone.oscillators.every(node=>node.stop.mock.calls.every(args=>args.length===1))).toBe(true);
  expect(window.localStorage.getItem('rats.phone.sound')).toBe('off');
  expect(phone.mic).not.toHaveBeenCalled();
  expect(phone.signed.mock.calls.some(([o])=>pathOf(o).endsWith('/calls'))).toBe(false);
});

it('registers on the pipeline without a card and expands the global phone only for an authenticated incoming call', async()=>{
  const phone=receivingPhone();await flush();
  expect(document.getElementById('rats-widget-root')).toBeNull();
  const panel=document.getElementById('rats-browser-agent');
  expect(panel.hidden).toBe(false);
  expect(panel.parentNode).toBe(document.body);
  expect(document.querySelector('.rats-agent-toggle').getAttribute('aria-expanded')).toBe('false');
  phone.invite();await flush();
  expect(document.querySelector('.rats-agent-toggle').getAttribute('aria-expanded')).toBe('true');
  expect(document.querySelector('.rats-agent-title').textContent).toBe('Входящий звонок');
  expect(document.querySelector('.rats-agent-client').textContent).toContain('+79990000101');
  expect(document.querySelector('.rats-agent-answer').hidden).toBe(false);
  expect(document.querySelector('.rats-agent-open').getAttribute('href')).toBe('/contacts/detail/123');
  expect(document.querySelector('.rats-agent-open').target).toBe('_self');
  expect(phone.mic).not.toHaveBeenCalled();
  expect(phone.signed.mock.calls.some(([o])=>pathOf(o).endsWith('/calls'))).toBe(false);
});

it('survives removal of the card, can be minimized while ringing and accepts without opening the card', async()=>{
  const phone=receivingPhone({area:'lcard'});await flush();
  const panel=document.getElementById('rats-browser-agent');
  widget.callbacks.destroy();document.getElementById('rats-widget-root').remove();
  widget.system=()=>({area:'dashboard',subdomain:'omkr'});
  phone.invite();await flush();
  document.querySelector('.rats-agent-toggle').click();await flush();
  expect(document.querySelector('.rats-agent-details').hidden).toBe(true);
  expect(document.querySelector('.rats-agent-summary').textContent).toContain('+79990000101');
  await vi.advanceTimersByTimeAsync(3500);
  expect(document.querySelector('.rats-agent-details').hidden).toBe(true);
  expect(document.getElementById('rats-browser-agent')).toBe(panel);
  expect(phone.ua().stop).not.toHaveBeenCalled();
  document.querySelector('.rats-agent-toggle').click();
  document.querySelector('.rats-agent-answer').click();await flush();
  expect(phone.session.answer).toHaveBeenCalledOnce();
  expect(phone.mic).toHaveBeenCalledOnce();
});

it('rings repeatedly after sound is enabled and stops immediately on answer', async()=>{
  const phone=receivingPhone();await flush();
  document.querySelector('.rats-agent-ringtone').click();await flush();
  phone.invite();await flush();
  expect(phone.oscillators.length).toBeGreaterThan(0);
  const count=phone.oscillators.length;
  await vi.advanceTimersByTimeAsync(2800);
  expect(phone.oscillators.length).toBeGreaterThan(count);
  const ringing=phone.oscillators.length;
  document.querySelector('.rats-agent-answer').click();await flush();
  expect(phone.oscillators.every(node=>node.stop.mock.calls.some(args=>args.length===0))).toBe(true);
  await vi.advanceTimersByTimeAsync(6000);
  expect(phone.oscillators).toHaveLength(ringing);
});

it('plays local outgoing ringback and stops as soon as conversation audio starts', async()=>{
  vi.spyOn(HTMLMediaElement.prototype,'play').mockResolvedValue();
  const phone=receivingPhone();await flush();
  document.querySelector('.rats-agent-ringtone').click();await flush();
  phone.invite();await flush();
  document.querySelector('.rats-agent-answer').click();await flush();
  phone.emit('confirmed');phone.setState('ringing_customer');
  await vi.advanceTimersByTimeAsync(1800);
  const tones=()=>phone.oscillators.filter(node=>node.frequency.value===425);
  expect(tones()).toHaveLength(1);
  await vi.advanceTimersByTimeAsync(5000);
  expect(tones()).toHaveLength(2);
  phone.remoteTrack();await flush();await vi.advanceTimersByTimeAsync(100);
  expect(tones().every(node=>node.stop.mock.calls.some(args=>args.length===0))).toBe(true);
  await vi.advanceTimersByTimeAsync(6000);
  expect(tones()).toHaveLength(2);
  expect(document.querySelector('.rats-agent-audio-warning').hidden).toBe(true);
});

it.each(['connected','failed','ending'])('stops outgoing ringback when the call becomes %s', async(state)=>{
  const phone=receivingPhone();await flush();
  document.querySelector('.rats-agent-ringtone').click();await flush();
  phone.invite();await flush();document.querySelector('.rats-agent-answer').click();await flush();
  phone.emit('confirmed');phone.setState('ringing_customer');
  await vi.advanceTimersByTimeAsync(1800);
  expect(phone.oscillators.some(node=>node.frequency.value===425)).toBe(true);
  phone.setState(state);await vi.advanceTimersByTimeAsync(1800);
  const count=phone.oscillators.length;
  await vi.advanceTimersByTimeAsync(6000);
  expect(phone.oscillators).toHaveLength(count);
  expect(phone.oscillators.every(node=>node.stop.mock.calls.some(args=>args.length===0))).toBe(true);
});

it('keeps outgoing ringback during silent early RTP and stops on audible customer audio', async()=>{
  vi.spyOn(HTMLMediaElement.prototype,'play').mockResolvedValue();
  const phone=receivingPhone();await flush();
  const stats=(level)=>new Map([['audio',{type:'inbound-rtp',kind:'audio',audioLevel:level,packetsReceived:100}]]);
  phone.session.connection.getStats=vi.fn(async()=>stats(0));
  document.querySelector('.rats-agent-ringtone').click();await flush();
  phone.invite();await flush();document.querySelector('.rats-agent-answer').click();await flush();
  phone.emit('confirmed');phone.setState('ringing_customer');phone.remoteTrack();await flush();
  await vi.advanceTimersByTimeAsync(6800);
  const tones=()=>phone.oscillators.filter(node=>node.frequency.value===425);
  expect(tones()).toHaveLength(2);
  phone.session.connection.getStats.mockResolvedValue(stats(0.2));
  await vi.advanceTimersByTimeAsync(100);
  expect(tones().every(node=>node.stop.mock.calls.some(args=>args.length===0))).toBe(true);
  await vi.advanceTimersByTimeAsync(6000);
  expect(tones()).toHaveLength(2);
});

it('keeps the incoming controls usable when autoplay is blocked and supports declining the call', async()=>{
  const phone=receivingPhone({blockedSound:true});await flush();
  document.querySelector('.rats-agent-ringtone').click();await flush();
  phone.invite();await flush();
  expect(phone.oscillators).toHaveLength(0);
  expect(document.querySelector('.rats-agent-ringtone').textContent).toBe('Включить звуковой звонок');
  expect(document.querySelector('.rats-agent-answer').hidden).toBe(false);
  document.querySelector('.rats-agent-hangup').click();await flush();
  expect(phone.session.terminate).toHaveBeenCalledOnce();
  expect(phone.signed.mock.calls.filter(([o])=>pathOf(o).endsWith('/incoming-call/hangup'))).toHaveLength(1);
});

it('stops sound when the caller cancels and alerts again for the next incoming session', async()=>{
  const phone=receivingPhone();await flush();
  document.querySelector('.rats-agent-ringtone').click();await flush();
  phone.invite();await flush();
  const count=phone.oscillators.length;
  phone.setState('failed');await vi.advanceTimersByTimeAsync(1800);
  expect(phone.session.terminate).toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(6000);
  expect(phone.oscillators).toHaveLength(count);
  expect(document.querySelector('.rats-agent-title').textContent).toBe('Телефон RATS');
  phone.setState('ringing_operator');phone.invite();await flush();
  expect(document.querySelector('.rats-agent-details').hidden).toBe(false);
  expect(phone.oscillators.length).toBeGreaterThan(count);
});

it('does not disclose or ring an invite rejected by the signed API', async()=>{
  const phone=receivingPhone({rejectInvite:true});await flush();
  document.querySelector('.rats-agent-ringtone').click();await flush();
  phone.invite();await flush();
  expect(phone.session.terminate).toHaveBeenCalledOnce();
  expect(phone.oscillators).toHaveLength(0);
  expect(document.querySelector('.rats-agent-client').textContent).toBe('');
  expect(document.querySelector('.rats-agent-details').hidden).toBe(true);
});

it('renders caller data as text and omits the card link when the CRM contact is unknown', async()=>{
  const phone=receivingPhone({name:'<img src=x onerror=alert(1)>',contact:null});await flush();
  phone.invite();await flush();
  expect(document.querySelector('.rats-agent-client').textContent).toContain('<img');
  expect(document.querySelector('.rats-agent-client img')).toBeNull();
  expect(document.querySelector('.rats-agent-open').hidden).toBe(true);
});

it('remembers muted ringing and lets the operator enable it during an incoming call', async()=>{
  window.localStorage.setItem('rats.phone.sound','off');
  const phone=receivingPhone();await flush();phone.invite();await flush();
  expect(document.querySelector('.rats-agent-ringtone').textContent).toBe('Звук звонка выключен');
  expect(phone.oscillators).toHaveLength(0);
  document.querySelector('.rats-agent-ringtone').click();await flush();
  expect(phone.oscillators.length).toBeGreaterThan(0);
  const count=phone.oscillators.length;
  document.querySelector('.rats-agent-ringtone').click();await flush();
  await vi.advanceTimersByTimeAsync(6000);
  expect(phone.oscillators).toHaveLength(count);
  expect(window.localStorage.getItem('rats.phone.sound')).toBe('off');
});

it('does not resurrect incoming controls when microphone permission fails after the caller hung up', async()=>{
  const phone=receivingPhone();let reject;
  phone.mic.mockImplementation(()=>new Promise((_resolve,rejection)=>{reject=rejection;}));
  await flush();phone.invite();await flush();
  document.querySelector('.rats-agent-answer').click();await flush();
  phone.emit('ended');reject(new Error('Permission denied'));await flush();
  expect(document.querySelector('.rats-agent-answer').hidden).toBe(true);
  expect(document.querySelector('.rats-agent-title').textContent).toBe('Телефон RATS');
});
