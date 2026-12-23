define(['jquery'], function ($) {
  'use strict';

  return function RATSWidget() {
    if(window.RATSPhoneWidget)return window.RATSPhoneWidget;
    var self = this;
    window.RATSPhoneWidget=self;
    var VERSION = '5.11.0';
    var BRAND_ICON = '<svg class="rats-brand-icon" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" fill="none" stroke="currentColor" stroke-width="4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+
      '<path d="M7 34C4 0 58-2 57 34M8 30h5v15H9q-5 0-5-7t4-8M56 30h-5v15h5q5 0 5-7t-5-8M55 46q-2 10-15 10h-3"/>'+
      '<path fill="currentColor" stroke="none" d="M20 31C8 16 29 11 30 23h4c1-12 22-7 10 8l2 5-10 15q-4 5-8 0L18 36z"/>'+
      '<path stroke="#062030" stroke-width="3.5" d="m25 34 2 2m12-2-2 2m-6 10h2"/></svg>';
    var ROOT = 'rats-widget-root';
    var alive = false;
    var wired = false;
    var phoneActionRegistered = false;
    var timer = null;
    var refreshTimer = null;
    var lastCardKey = '';
    var cardCache = {};
    var pendingCard = false;
    var pendingCardKey = '';
    var cardRequest = 0;
    var cardMounted = false;
    var principal = null;
    var mode = 'browser';
    var manager = null;
    var managerKey = '';
    var managerPending = false;
    var managerSynced = 0;
    var managerRequest = 0;
    var managerPendingKey = '';
    var identityInFlight = false;
    var identityRequest = 0;
    var identityError = '';
    var nextIdentityAt = 0;
    var agentObserver = null;
    var agentId = null;
    var agentLease = false;
    var connectingPromise = null;
    var connectionEpoch = 0;
    var heartbeatInFlight = false;
    var agentPolling = false;
    var agentTickCount = 0;
    var agentStatus = 'Подключаем телефон RATS';
    var receiveCall = null;
    var endedBrowserCallId = null;
    var busy = false;
    var callId = null;
    var hangupRequested = false;
    var call = null;
    var callState = 'idle';
    var pollInFlight = false;
    var sipUA = null;
    var sipRegistered = false;
    var sipSession = null;
    var sipIncoming = false;
    var incomingAutoAnswer = false;
    var webrtc = null;
    var loadedJsSIP = false;
    var remoteAudio = null;
    var playbackBlocked = false;
    var playbackRequest = 0;
    var remoteAudioReceived = false;
    var mediaProbeInFlight = false;
    var errorMessage = '';
    var statusMessage = 'Выберите режим и нажмите «Позвонить клиенту»';
    var localStream = null;
    var mediaReadySent = false;
    var mediaConnection = null;
    var requestId = null;
    var requestBody = null;
    var requestSelf = false;
    var requestDispatched = false;
    var requestAmbiguous = false;
    var boundConnections = new WeakSet();
    var phoneExpanded = false;
    var preferredExpanded = false;
    var notifiedCallId = null;
    var ringtoneContext = null;
    var ringtoneTimer = null;
    var ringbackMediaTimer = null;
    var ringtoneCallId = null;
    var ringtoneNodes = [];
    var ringerEnabled = true;
    var phonePosition = null;
    var phoneDrag = null;
    var phoneSkipClick = false;
    var phoneSizeObserver = null;
    var phoneObservedPanel = null;
    try {
      var savedMode=window.localStorage.getItem('rats.phone.mode');
      if(savedMode==='forward'||savedMode==='browser')mode=savedMode;
      ringerEnabled = window.localStorage.getItem('rats.phone.sound') !== 'off';
      preferredExpanded = window.localStorage.getItem('rats.phone.expanded') === 'yes';
      phoneExpanded = preferredExpanded;
    } catch (ignore) {}
    try {
      var savedPosition=JSON.parse(window.localStorage.getItem('rats.phone.position'));
      if(savedPosition&&Number.isFinite(savedPosition.left)&&Number.isFinite(savedPosition.top))phonePosition=savedPosition;
    } catch (ignore) {}

    var ERROR_MAP = {
      responsible_mapping_missing: 'Ответственный из карточки ещё не связан с оператором ATOS',
      responsible_user_missing: 'Назначьте ответственного в карточке amoCRM',
      responsible_changed: 'Ответственный изменился. Обновите карточку и повторите звонок',
      responsible_browser_offline: 'Ответственный должен открыть amoCRM и подключить браузерный телефон',
      widget_upgrade_required: 'Обновите виджет и перезагрузите страницы amoCRM',
      dialer_operator_reserved: 'Массовый обзвон активен. Поставьте очередь на паузу для ручного звонка',
      dialer_responsible_changed: 'У сделки изменился ответственный',
      dialer_other_session: 'Обзвон уже запущен в другой вкладке',
      browser_devices_exhausted: 'Все 8 браузерных подключений этого аккаунта заняты. Закройте неиспользуемые сессии или обратитесь к администратору',
      agent_session_lost: 'Подключение браузерного телефона обновляется',
      browser_call_mismatch: 'Вызов не относится к этому браузеру',
      invalid_rats_url: 'Укажите публичный HTTPS-адрес ATOS в настройках виджета',
      amocrm_signed_request_unavailable: 'SDK amoCRM не предоставил подписанный запрос. Обновите страницу и интеграцию',
      amo_widget_origin_rejected: 'Аккаунт amoCRM отличается от настроенного в ATOS',
      crm_tenant_not_bound: 'Свяжите amoCRM с рабочей организацией ATOS на сервере',
      callback_disabled: 'На сервере ещё не включён сценарий соединения менеджера с клиентом',
      contact_phone_mismatch: 'Телефон контакта изменился. Обновите карточку и синхронизацию ATOS',
      contact_not_in_card: 'Выбранный контакт не связан с открытой карточкой',
      crm_read_failed: 'Не удалось проверить контакт в amoCRM. Проверьте токен API в ATOS',
      operator_destination_not_allowed: 'Телефон менеджера не добавлен в тестовые направления VPS',
      callback_parties_must_differ: 'Телефоны менеджера и клиента должны отличаться',
      browser_turn_not_configured: 'На сервере не завершена настройка TURN для браузерной связи',
      call_request_expired: 'Истекло ожидание запуска. Обновите состояние звонка',
      widget_auth_not_configured: 'В ATOS заполните ID аккаунта, ID интеграции и секретный ключ amoCRM',
      amo_widget_token_invalid: 'Подпись amoCRM не прошла проверку. Проверьте ID и секрет этой интеграции в ATOS',
      authentication_required: 'amoCRM не передала X-Auth-Token. Обновите интеграцию и повторите вход',
      widget_queue_timeout: 'Истекло ожидание свободной линии',
      reconciliation_required: 'Состояние звонка сверяется с Asterisk. Повторный вызов пока недоступен',
      connection_failed: 'Сервер ATOS недоступен или запрос блокируется CORS. Проверьте адрес сервера и его обновление',
      unauthorized: 'Не удалось проверить пользователя amoCRM — обратитесь к администратору',
      unauthenticated: 'Интеграция amoCRM и RATS не настроена администратором',
      operator_mapping_missing: 'Сотрудник amoCRM не сопоставлен с оператором RATS',
      operator_unavailable: 'Оператор недоступен или уже занят',
      operator_selection_required: 'Неоднозначная привязка оператора',
      caller_pool_exhausted: 'Нет доступных подтверждённых А-номеров',
      caller_number_unavailable: 'Выбранный А-номер временно недоступен',
      channel_limit: 'Достигнут лимит каналов транка',
      no_consent: 'Контакт не разрешён для исходящих звонков',
      contact_blacklisted: 'Номер находится в чёрном списке ATOS. Согласие amoCRM не снимает запрет чёрного списка',
      destination_not_allowed: 'Номер клиента недоступен для звонка',
      browser_endpoint_not_ready: 'WebRTC сотрудника ещё не настроен',
      browser_not_registered: 'Браузерный телефон ответственного не зарегистрирован на Asterisk. Откройте его amoCRM и дождитесь подключения телефона',
      browser_registration_check_failed: 'Не удалось проверить регистрацию браузерного телефона. Обратитесь к администратору ATOS',
      forward_number_not_set: 'Не привязан телефон сотрудника для переадресации',
      widget_backend_not_ready: 'Сервер RATS ещё не поддерживает новый протокол виджета',
      media_not_configured: 'Разговорный мост Asterisk ещё не настроен',
      ami_not_configured: 'Не настроена связь RATS → Asterisk AMI',
      crm_contact_not_synced: 'Контакт не найден в RATS',
      telephony_route_mismatch: 'Основной маршрут должен быть Мультиком / Asterisk',
      forbidden: 'Операция запрещена для этого оператора',
      busy: 'Линия занята',
      no_answer: 'Абонент не ответил'
    };

    function settings() { try { return self.get_settings() || {}; } catch (e) { return {}; } }
    function system() { try { return self.system() || {}; } catch (e) { return {}; } }
    function positiveId(x) { var n = Number(x); return isFinite(n) && n > 0 && Math.floor(n) === n ? n : null; }
    function amoUser() {
      var s = system();
      var app = typeof APP !== 'undefined' ? APP : null;
      return positiveId(s.amouser_id || s.amo_user_id || s.user_id) ||
        positiveId(app && typeof app.constant === 'function' ? app.constant('user_id') : null);
    }
    function baseUrl() {
      var raw = String(settings().ratsUrl || settings().atsUrl || '').trim().replace(/\/+$/, '');
      try { var u = new URL(raw); if (u.protocol === 'https:' && !u.username && !u.password && !u.search && !u.hash) return u.origin + u.pathname.replace(/\/+$/, ''); }
      catch (e) {}
      return '';
    }
    function normalizePhone(value) {
      var digits = String(value || '').replace(/\D/g, '');
      if (digits.length === 10 && digits.charAt(0) === '9') digits = '7' + digits;
      if (digits.length === 11 && digits.charAt(0) === '8') digits = '7' + digits.slice(1);
      return digits.length >= 11 && digits.length <= 15 ? '+' + digits : '';
    }
    function areaType(value) {
      var v = String(value || '').replace(/-\d+$/, '').toLowerCase();
      if (/^(lcard|leads|lead)$/.test(v)) return 'leads';
      if (/^(ccard|contacts|contact)$/.test(v)) return 'contacts';
      if (/^(comcard|companies|company)$/.test(v)) return 'companies';
      return '';
    }
    function context() {
      var s = system(); var app = typeof APP !== 'undefined' ? APP : null;
      var type = areaType(s.area), id = null;
      var match = String(window.location.pathname).match(/\/(leads|contacts|companies)\/detail\/(\d+)/i);
      if (match) { type = match[1].toLowerCase(); id = positiveId(match[2]); }
      if (!id && app && app.data && app.data.current_card) {
        var card = app.data.current_card;
        id = positiveId(card.id);
        if (!id && card.model && typeof card.model.get === 'function') id = positiveId(card.model.get('id'));
      }
      if (!id) id = positiveId(s.entity_id || s.card_id || s.lead_id || s.contact_id || s.company_id);
      return {type: type, id: id, key: type && id ? type + ':' + id : ''};
    }
    function phoneFields(record) {
      var out = [], fields = record && record.custom_fields_values || [];
      fields.forEach(function (f) {
        if (String(f.field_code || f.code || '').toUpperCase() !== 'PHONE') return;
        (f.values || []).forEach(function (v) {
          var p = normalizePhone(v && v.value);
          if (p && out.indexOf(p) < 0) out.push(p);
        });
      });
      return out;
    }
    function amoGet(url) {
      return new Promise(function (resolve, reject) {
        $.ajax({url: url, type: 'GET', dataType: 'json', timeout: 12000})
          .done(resolve).fail(function () { reject(new Error('amo_read_failed')); });
      });
    }
    function resolveCard(ctx, chosen) {
      var url = '/api/v4/' + ctx.type + '/' + ctx.id + (ctx.type === 'contacts' ? '' : '?with=contacts');
      return amoGet(url).then(function (raw) {
        var linked = ctx.type === 'contacts' ? [{id:ctx.id, record:raw}] : (raw._embedded && raw._embedded.contacts || []);
        function next(i) {
          if (i >= linked.length) return Promise.reject(new Error('no_contact_phone'));
          var contactId = positiveId(linked[i].id || linked[i].contact_id);
          if (!contactId) return next(i+1);
          var record = linked[i].record ? Promise.resolve(linked[i].record) : amoGet('/api/v4/contacts/' + contactId);
          return record.then(function (data) {
            var phones = phoneFields(data);
            var p = chosen ? phones.filter(function (x) { return x === chosen; })[0] : phones[0];
            return p ? { key: ctx.key, crm_contact_id: contactId, phone: p,
              name: data.name || raw.name || '', responsible_user_id: positiveId(raw.responsible_user_id)} : next(i+1);
          }).catch(function () { return next(i+1); });
        }
        return next(0).catch(function(original){
          if(ctx.type==='contacts')throw original;
          function more(page){
            return amoGet('/api/v4/'+ctx.type+'/'+ctx.id+'/links?limit=250&page='+page).then(function(response){
              var rows=response._embedded&&response._embedded.links||[],start=linked.length;
              rows.forEach(function(row){
                var id=positiveId(row.to_entity_id);
                if(row.to_entity_type==='contacts'&&id&&!linked.some(function(contact){return positiveId(contact.id)===id;}))linked.push({id:id});
              });
              return next(start).catch(function(error){
                if(page<20&&(rows.length>=250||response._links&&response._links.next))return more(page+1);
                throw error;
              });
            });
          }
          return more(1);
        });
      });
    }
    function setError(message) { errorMessage = String(message || ''); statusMessage = ''; draw(); }
    function setStatus(message) { statusMessage = String(message || ''); draw(); }
    function serverError(error) {
      var code = error && (error.code || error.error || error.message) || '';
      return ERROR_MAP[code] || (error && error.status === 404 ? ERROR_MAP.widget_backend_not_ready : code) || 'Ошибка подключения к RATS';
    }
    function api(path, method, data) {
      var url = baseUrl();
      if (!url) return Promise.reject({code: 'invalid_rats_url'});
      if (typeof self.$authorizedAjax !== 'function')
        return Promise.reject({code: 'amocrm_signed_request_unavailable'});
      return new Promise(function (resolve, reject) {
        var options = {
          url: url + '/api/v1/amo/widget/v2' + path,
          type: method || 'GET', dataType: 'json', timeout: 15000,
          crossDomain: true, xhrFields: {withCredentials: false},
          headers: {'Accept': 'application/json'}
        };
        if (path.indexOf('/dialer')===0 || path.indexOf('/journal')===0 || path.indexOf('/webrtc/config')===0) options.cache=false;
        if (data !== undefined) {
          options.contentType = 'application/json';
          options.data = JSON.stringify(data);
          options.processData = false;
        }
        try {
          self.$authorizedAjax(options).done(resolve).fail(function (xhr) {
            var payload = xhr && xhr.responseJSON || {};
            reject({status: xhr && xhr.status, code: payload.error || payload.code ||
              (xhr && xhr.status === 404 ? 'widget_backend_not_ready' : 'connection_failed')});
          });
        } catch (e) { reject({code:'amocrm_signed_request_unavailable'}); }
      });
    }
    function autoIdentify() {
      // Fully automatic; the current amoCRM user's signed token accompanies this request.
      if(!alive||identityInFlight)return;
      identityInFlight=true;nextIdentityAt=Date.now()+15000;
      var request=++identityRequest,epoch=connectionEpoch;
      try{if(!agentId)agentId=randomId();}catch(e){identityInFlight=false;agentStatus=serverError(e);setError(agentStatus);return;}
      api('/me?session_id='+encodeURIComponent(agentId),'GET').then(function (res) {
        if (!alive||request!==identityRequest||epoch!==connectionEpoch) return;
        if(identityError&&errorMessage===identityError)errorMessage='';
        identityError='';
        if(principal&&principal.operator_id!==res.operator_id&&!sipSession){
          connectionEpoch++;agentLease=false;sipRegistered=false;connectingPromise=null;
          if(sipUA){sipUA.stop();sipUA=null;}
          manager=null;managerKey='';managerSynced=0;
        }
        principal = res;
        var active=res&&(res.initiated_call||res.active_call||res.forward_call);
        if (active && active.call_id && active.state!=='ended'&&active.state!=='failed' && !callId) {
          call=active;callId = String(active.call_id); callState = active.state; callingStatus(true);
          if (!refreshTimer) refreshTimer = setInterval(refreshCall, 1800); refreshCall();
        }
        if (res && res.browser_available) sipConnect().catch(function () {});
        else agentStatus='Браузерный телефон не настроен для этого сотрудника';
        draw();journalTick();
      }).catch(function (e) {
        if(!alive||request!==identityRequest||epoch!==connectionEpoch)return;
        nextIdentityAt=Date.now()+5000;identityError=serverError(e);agentStatus=identityError;
        if(e.status===401||e.status===403||e.code==='operator_mapping_missing')journalReset();
        if(e.code==='operator_mapping_missing'){
          principal=null;manager=null;managerKey='';agentLease=false;sipRegistered=false;
          if(sipUA&&!sipSession){sipUA.stop();sipUA=null;}
        }
        setError(serverError(e));drawAgent();
      }).finally(function(){if(request===identityRequest)identityInFlight=false;});
    }
    function safeText(el, text) { var value=String(text == null ? '' : text);if(el&&el.textContent!==value)el.textContent=value; }
    function element(cls) { var root = document.getElementById(ROOT); return root && root.querySelector('.' + cls); }
    function callingStatus(active) {
      try { if (typeof APP !== 'undefined' && APP.sdk && typeof APP.sdk.setCallingStatus === 'function') APP.sdk.setCallingStatus(!!active); }
      catch (e) {}
    }
    function draw() {
      drawAgent();
      var root = document.getElementById(ROOT); if (!root) return;
      var ctx = context(), card = cardCache[ctx.key];
      var active=receiveCall||(callId&&call),viewMode=active&&active.mode||(receiveCall?'browser':mode);
      safeText(element('rats-phone'), card && card.phone || '—');
      safeText(element('rats-name'), card && card.name || 'Контакт не выбран');
      var owner = managerKey === ctx.key ? manager : null;
      safeText(element('rats-user'), owner ? owner.operator_name : 'Определяется по карточке');
      safeText(element('rats-forward'), owner ? owner.forward_number_masked || 'Не назначен' : '—');
      safeText(element('rats-manager-status'), owner ? (owner.reason ? serverError({code:owner.reason}) :
        owner.status==='busy'&&!owner.browser_can_call ? 'Ответственный занят разговором' : owner.status==='break' ? 'Ответственный на перерыве' :
        viewMode==='browser' ? (owner.browser_online?'Браузер ответственного подключён':'Ответственный должен открыть amoCRM и подключить браузерный телефон') :
        owner.forward_available?'Первый вызов поступит на телефон ответственного':'Телефон ответственного не назначен') : '');
      var receiving=!callId&&receiveCall,shownState=receiving?receiveCall.state:callState;
      safeText(element('rats-status'), errorMessage || (receiving?agentStatus:statusMessage));
      safeText(element('rats-call-state'), ({idle:'Нет разговора', queued:'В очереди', ringing_operator:'Вызываем менеджера', ringing_customer:'Звоним клиенту', connected:'Разговор', ending:'Завершаем', reconciliation_required:'Требуется сверка Asterisk', ended:'Завершён', failed:'Ошибка'})[shownState] || shownState);
      var shownId=callId||(receiveCall&&receiveCall.call_id);
      var activeContext=call&&call.context;
      var otherClient=shownId&&activeContext&&(!card||Number(card.crm_contact_id)!==Number(activeContext.contact_id)||normalizePhone(card.phone)!==normalizePhone(activeContext.phone));
      var activeClient=element('rats-active-client');
      if(activeClient){activeClient.hidden=!otherClient;safeText(activeClient,otherClient?'Текущий звонок: '+(activeContext.contact_name||'Клиент')+' '+(activeContext.phone||''):'');}
      safeText(element('rats-call-id'), shownId ? 'ID: ' + shownId.slice(0,8) : '');
      var browser = element('rats-mode-browser'), forward = element('rats-mode-forward');
      if (browser) {browser.checked = viewMode === 'browser';browser.disabled=!!shownId||busy;}
      if (forward) {forward.checked = viewMode === 'forward';forward.disabled=!!shownId||busy;}
      var userBlock = element('rats-user-block'); if (userBlock) userBlock.hidden = false;
      var ready = !!principal && !identityError && !!owner && !owner.reason && !!card && !!card.phone && !busy && !callId && !receiveCall &&
        (mode === 'browser' ? (owner.browser_can_call===undefined?owner.status==='free'&&owner.browser_online:owner.browser_can_call) : owner.status==='free'&&owner.forward_available);
      var start = element('rats-start'); if (start) start.disabled = !ready;
      var mic = element('rats-microphone'); if (mic) {mic.hidden=false;safeText(mic,viewMode==='forward'?'Сначала вызов поступит на личный телефон ответственного, затем — клиенту.':'Первый вызов поступит в браузер ответственного из карточки.');}
      var hangup = element('rats-hangup'); if (hangup) hangup.disabled = !shownId;
      var retry=element('rats-retry');if(retry)retry.hidden=!requestId||!!shownId||busy;
      root.classList.toggle('rats-live', !!shownId);
      root.classList.toggle('rats-error', !!errorMessage);
    }
    function syncCard(force) {
      if (!alive) return;
      var ctx=context(); if (!ctx.key) { lastCardKey=''; draw(); return; }
      if(pendingCard&&pendingCardKey===ctx.key&&!force)return;
      if (ctx.key === lastCardKey && cardCache[ctx.key] && !force) { syncManager(ctx); draw(); return; }
      lastCardKey=ctx.key; pendingCard=true;pendingCardKey=ctx.key;var request=++cardRequest;
      resolveCard(ctx).then(function (card) {
        if(request!==cardRequest)return;
        cardCache[ctx.key]=card;
        if (context().key===ctx.key) {if(force)errorMessage='';setStatus('Контакт готов для звонка');}
      }).catch(function () { if (request===cardRequest&&context().key===ctx.key) setError('В карточке нет связанного контакта с телефоном'); })
        .then(function () {if(request!==cardRequest)return;pendingCard=false;pendingCardKey='';syncManager(ctx,force);draw();});
    }
    function syncManager(ctx, force) {
      if (!ctx.key || (!force&&((managerPending&&managerPendingKey===ctx.key)||(managerKey===ctx.key&&Date.now()-managerSynced<5000)))) return;
      managerPending=true;managerPendingKey=ctx.key;managerSynced=Date.now();var request=++managerRequest;
      api('/context','POST',{entity_type:ctx.type,entity_id:ctx.id,session_id:agentId}).then(function(res){
        if(request!==managerRequest||context().key !== ctx.key)return;
        manager=res.responsible;managerKey=ctx.key;draw();
      }).catch(function(e){if(request===managerRequest&&context().key===ctx.key){manager=null;managerKey='';setError(serverError(e));}})
        .finally(function(){if(request===managerRequest){managerPending=false;managerPendingKey='';}});
    }
    function randomId() {
      if(window.crypto&&typeof window.crypto.randomUUID==='function')return window.crypto.randomUUID();
      if(!window.crypto||!window.crypto.getRandomValues)throw new Error('Для звонков требуется безопасное HTTPS-подключение');
      var bytes=window.crypto.getRandomValues(new Uint8Array(16));bytes[6]=(bytes[6]&15)|64;bytes[8]=(bytes[8]&63)|128;
      var hex=Array.prototype.map.call(bytes,function(b){return ('0'+b.toString(16)).slice(-2);}).join('');
      return hex.slice(0,8)+'-'+hex.slice(8,12)+'-'+hex.slice(12,16)+'-'+hex.slice(16,20)+'-'+hex.slice(20);
    }
    function loadJsSIP(url) {
      if(window.RATSJsSIP) return Promise.resolve(window.RATSJsSIP);
      if(!url) return Promise.reject(new Error('Отсутствует локальная библиотека JsSIP'));
      var parsed = new URL(url,baseUrl());
      if(parsed.origin !== new URL(baseUrl()).origin || parsed.protocol!=='https:')return Promise.reject(new Error('JsSIP должен загружаться только с HTTPS-сервера RATS'));
      if(loadedJsSIP) return Promise.reject(new Error('JsSIP ещё загружается'));
      loadedJsSIP=true;
      return new Promise(function(resolve,reject){
        var script=document.createElement('script');script.src=parsed.href;script.async=true;
        script.onload=function(){loadedJsSIP=false;window.RATSJsSIP?resolve(window.RATSJsSIP):reject(new Error('JsSIP не загружен'));};
        script.onerror=function(){loadedJsSIP=false;reject(new Error('Не удалось загрузить JsSIP с сервера RATS'));};
        document.head.appendChild(script);
      });
    }
    function ensureAudio() {
      if (!remoteAudio) { remoteAudio=document.createElement('audio');remoteAudio.autoplay=true;remoteAudio.setAttribute('playsinline','');remoteAudio.style.display='none';document.body.appendChild(remoteAudio); }
      if(!remoteAudio.isConnected)document.body.appendChild(remoteAudio);
      return remoteAudio;
    }
    function playRemoteAudio() {
      var audio=ensureAudio(),session=sipSession,stream=audio.srcObject,request=++playbackRequest;
      if(!session||!stream)return;
      function result(blocked){
        if(!alive||sipSession!==session||audio.srcObject!==stream||request!==playbackRequest)return;
        playbackBlocked=blocked;
        if(blocked)phoneExpanded=true;
        drawAgent();
      }
      try{
        var playing=audio.play();
        if(playing&&playing.then)playing.then(function(){result(false);},function(){result(true);});
        else result(false);
      }catch(ignore){result(true);}
    }
    function setPhoneExpanded(expanded, remember) {
      phoneExpanded=!!expanded;
      if(remember){
        preferredExpanded=phoneExpanded;
        try{window.localStorage.setItem('rats.phone.expanded',phoneExpanded?'yes':'no');}catch(ignore){}
      }
      drawAgent();
    }
    function stopRingtone() {
      if(ringtoneTimer!==null)clearInterval(ringtoneTimer);
      if(ringbackMediaTimer!==null)clearInterval(ringbackMediaTimer);
      ringbackMediaTimer=null;
      ringtoneTimer=null;ringtoneCallId=null;
      ringtoneNodes.splice(0).forEach(function(node){
        try{node.stop();}catch(ignore){}
        try{node.disconnect();}catch(ignore){}
      });
    }
    function hasRemoteAudio() {
      if(remoteAudioReceived)return true;
      var pc=mediaConnection;
      if(!pc)return false;
      if(pc.getStats){
        if(!mediaProbeInFlight){
          mediaProbeInFlight=true;
          Promise.resolve().then(function(){return pc.getStats();}).then(function(report){
            if(pc!==mediaConnection)return;
            report.forEach(function(stat){
              if(stat.type==='inbound-rtp'&&(stat.kind||stat.mediaType)==='audio'&&
                (typeof stat.audioLevel==='number'?stat.audioLevel>0.001:stat.totalAudioEnergy>0.000001))remoteAudioReceived=true;
            });
            if(remoteAudioReceived)stopRingtone();
          }).catch(function(){}).finally(function(){if(pc===mediaConnection)mediaProbeInFlight=false;});
        }
        return false;
      }
      if(!pc.getReceivers)return false;
      try{
        remoteAudioReceived=pc.getReceivers().some(function(receiver){
          return receiver.track&&receiver.track.kind==='audio'&&receiver.getSynchronizationSources&&
            receiver.getSynchronizationSources().length>0;
        });
      }catch(ignore){}
      return remoteAudioReceived;
    }
    function ringPulse(preview, outgoing) {
      if(!ringtoneContext||ringtoneContext.state!=='running')return;
      var start=ringtoneContext.currentTime;
      var duration=outgoing?1:0.3;
      (outgoing?[0]:[0,0.42]).forEach(function(offset){
        (outgoing?[425]:[440,480]).forEach(function(frequency){
          var oscillator=ringtoneContext.createOscillator(),gain=ringtoneContext.createGain();
          oscillator.frequency.value=frequency;
          gain.gain.setValueAtTime(0,start+offset);
          gain.gain.linearRampToValueAtTime(0.035,start+offset+0.02);
          gain.gain.setValueAtTime(0.035,start+offset+duration-0.05);
          gain.gain.linearRampToValueAtTime(0,start+offset+duration);
          oscillator.connect(gain);gain.connect(ringtoneContext.destination);
          if(!preview)ringtoneNodes.push(oscillator);
          oscillator.onended=function(){
            var index=ringtoneNodes.indexOf(oscillator);if(index>=0)ringtoneNodes.splice(index,1);
            oscillator.disconnect();gain.disconnect();
          };
          oscillator.start(start+offset);oscillator.stop(start+offset+duration+0.01);
        });
      });
    }
    function syncRingtone() {
      var ringing=alive&&sipIncoming&&!incomingAutoAnswer&&receiveCall&&
        receiveCall.state==='ringing_operator'&&!receiveCall.cancel_requested;
      var outgoing=alive&&receiveCall&&sipSession&&!sipIncoming&&!receiveCall.cancel_requested&&
        receiveCall.state==='ringing_customer'&&!hasRemoteAudio();
      if((!ringing&&!outgoing)||!ringerEnabled||!ringtoneContext||ringtoneContext.state!=='running'){
        stopRingtone();return;
      }
      var key=(outgoing?'outgoing:':'incoming:')+receiveCall.call_id;
      if(ringtoneCallId===key&&ringtoneTimer!==null)return;
      stopRingtone();ringtoneCallId=key;
      ringPulse(false,outgoing);
      ringtoneTimer=setInterval(function(){ringPulse(false,outgoing);},outgoing?5000:2800);
      if(outgoing)ringbackMediaTimer=setInterval(function(){if(hasRemoteAudio())stopRingtone();},100);
    }
    function unlockRingtone(test) {
      if(!alive||(!ringerEnabled&&!test))return;
      var Audio=window.AudioContext||window.webkitAudioContext;
      if(!Audio)return;
      try{
        if(!ringtoneContext||ringtoneContext.state==='closed'){
          ringtoneContext=new Audio();
          ringtoneContext.addEventListener('statechange',function(){drawAgent();});
        }
        if(ringtoneContext.state==='running'){drawAgent();if(test)ringPulse(true);return;}
        var resumed=ringtoneContext.resume();
        if(resumed&&resumed.then)resumed.then(function(){if(alive){drawAgent();if(test)ringPulse(true);}}).catch(function(){if(alive){agentStatus='Разрешите звук для сайта amoCRM и проверьте динамики компьютера';drawAgent();}});
      }catch(ignore){}
    }
    function unlockOnGesture(event) {
      if(!event.isTrusted||event.target&&event.target.closest&&event.target.closest('.rats-agent-ringtone'))return;
      unlockRingtone();
    }
    function callCard() {
      var ctx=(receiveCall||call||{}).context||{};
      var type=String(ctx.entity_type||''),id=positiveId(ctx.entity_id);
      if(['leads','contacts','companies'].indexOf(type)<0||!id){type='contacts';id=positiveId(ctx.contact_id);}
      return id?{href:'/'+type+'/detail/'+id,label:type==='leads'?'Открыть сделку':type==='companies'?'Открыть компанию':'Открыть контакт'}:null;
    }
    function navigateCard(event) {
      if(event.defaultPrevented||event.button!==0||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
      var link=event.target.closest&&event.target.closest('a.rats-crm-link');if(!link)return;
      var url;try{url=new URL(link.href,window.location.href);}catch(ignore){return;}
      if(url.origin!==window.location.origin||!/^\/(leads|contacts|companies)\/detail\/[1-9][0-9]*\/?$/.test(url.pathname))return;
      var apps=[typeof APP!=='undefined'?APP:null,typeof AMOCRM!=='undefined'?AMOCRM:null];
      for(var index=0;index<apps.length;index++){
        var app=apps[index];if(!app)continue;
        var nativeNavigate=typeof app.navigate==='function',router=app.router;
        if(!nativeNavigate&&!(router&&typeof router.navigate==='function'))continue;
        event.preventDefault();event.stopPropagation();
        try{
          if(nativeNavigate)app.navigate(url.pathname);
          else router.navigate(url.pathname.replace(/^\//,''),{trigger:true});
        }catch(error){cardNavigationError();}
        return;
      }
      // Reloading the whole page would tear down this browser's live SIP call.
      if(sipSession||receiveCall||callId||dialer&&dialer.state==='running'){
        event.preventDefault();event.stopPropagation();
        cardNavigationError();
      }
    }
    function cardNavigationError(){
      agentStatus='Не удалось открыть карточку в amoCRM. Повторите переход после завершения звонка';
      if(journalOpen){journalError=agentStatus;journalDraw();}drawAgent();
    }
    function signalMediaReady() {
      if (!alive || !sipSession || mediaReadySent || !receiveCall || !localStream || !localStream.active || !mediaConnection) return;
      if (mediaConnection.connectionState !== 'connected') return;
      var session=sipSession,pc=mediaConnection,id=receiveCall.call_id,epoch=connectionEpoch;
      mediaReadySent = true;
      api('/calls/'+encodeURIComponent(id)+'/ready','POST',{session_id:agentId,token:receiveCall.operator_call_token})
        .catch(function(e){
          // A slow response for the finished call must not reset its successor.
          if(!alive||epoch!==connectionEpoch||sipSession!==session||mediaConnection!==pc||!receiveCall||receiveCall.call_id!==id)return;
          mediaReadySent=false;setError(serverError(e));
        });
    }
    function sessionAttach(session, isIncoming) {
      sipSession=session; sipIncoming=!!isIncoming; playbackBlocked=false; remoteAudioReceived=false; mediaProbeInFlight=false; draw();
      var authoritativeConnection=null;
      function bind(pc,fromEvent) {
        // Queued events from an old RTCSession cannot own the current media.
        if(!alive||sipSession!==session||!pc)return;
        if(fromEvent)authoritativeConnection=pc;
        if(fromEvent||!authoritativeConnection)mediaConnection=pc;
        if(boundConnections.has(pc))return;
        boundConnections.add(pc);
        pc.addEventListener('track',function(track){
          if(sipSession!==session||pc!==mediaConnection)return;
          ensureAudio().srcObject = track.streams && track.streams[0] || new MediaStream([track.track]);
          playRemoteAudio();
        });
        function mediaChanged(){if(alive&&sipSession===session&&pc===mediaConnection)signalMediaReady();}
        pc.addEventListener('connectionstatechange',mediaChanged);
        pc.addEventListener('iceconnectionstatechange',mediaChanged);
        mediaChanged();
      }
      session.on('peerconnection', function(e){bind(e.peerconnection,true);});
      bind(session.connection);
      session.on('confirmed',function(){if(!alive||sipSession!==session)return;sipIncoming=false;incomingAutoAnswer=false;callingStatus(true);agentStatus='Браузер подключён. Ожидаем клиента';drawAgent();bind(session.connection);});
      function finish(){if(sipSession!==session)return;sipSession=null;sipIncoming=false;mediaConnection=null;mediaReadySent=false;
        playbackBlocked=false;remoteAudioReceived=false;mediaProbeInFlight=false;if(remoteAudio)remoteAudio.srcObject=null;
        if(receiveCall)endedBrowserCallId=receiveCall.call_id;
        receiveCall=null;incomingAutoAnswer=false;notifiedCallId=null;phoneExpanded=preferredExpanded;stopRingtone();agentStatus='Браузерный телефон готов';
        if(localStream){localStream.getTracks().forEach(function(t){t.stop();});localStream=null;}
        callingStatus(!!callId);drawAgent();draw();}
      session.on('ended',finish);session.on('failed',finish);
    }
    function sipConnect() {
      if(sipUA && sipRegistered) return Promise.resolve();
      if(connectingPromise)return connectingPromise;
      if(!principal) return Promise.reject({code:'operator_mapping_missing'});
      var epoch=connectionEpoch;
      function current(){if(!alive||epoch!==connectionEpoch)throw{code:'agent_session_lost'};}
      agentStatus='Подготавливаем браузерный телефон';drawAgent();
      connectingPromise=Promise.resolve().then(function(){
        current();
        if(!agentId)agentId=randomId();
        if(sipUA){sipUA.stop();sipUA=null;}
        return api('/agent/lease','POST',{session_id:agentId});
      }).then(function(){
        current();
        agentLease=true;
        return api('/webrtc/config?session_id='+encodeURIComponent(agentId),'GET');
      }).then(function(cfg){
        current();
        webrtc=cfg;
        if(cfg.ready!==true||!/^wss:\/\//.test(cfg.wss_url||'')||!/^sip:[^@]+@[^@]+$/.test(cfg.sip_uri||''))throw{code:'browser_endpoint_not_ready'};
        return loadJsSIP(cfg.library_url||'');
      }).then(function(JsSIP){
        current();
        var password=webrtc.sip_password||'';
        if(!password)throw {code:'browser_endpoint_not_ready'};
        var socket=new JsSIP.WebSocketInterface(webrtc.wss_url);
        sipUA=new JsSIP.UA({sockets:[socket],uri:webrtc.sip_uri,password:password,
          authorization_user:webrtc.auth_user||undefined,register:true,session_timers:false});
        webrtc.sip_password=null;
        var ua=sipUA,registerResolve,registerReject;
        var registration=new Promise(function(resolve,reject){registerResolve=resolve;registerReject=reject;});
        var registrationTimer=setTimeout(function(){registerReject({code:'browser_not_registered'});},20000);
        sipUA.on('registered',function(){if(sipUA!==ua)return;sipRegistered=true;agentStatus='Браузерный телефон зарегистрирован на Asterisk';heartbeat();drawAgent();clearTimeout(registrationTimer);registerResolve();});
        sipUA.on('unregistered',function(){if(sipUA!==ua)return;sipRegistered=false;agentStatus='Браузерный телефон отключён';heartbeat();drawAgent();});
        sipUA.on('disconnected',function(){if(sipUA!==ua)return;sipRegistered=false;agentStatus='Нет подключения к Asterisk';heartbeat();drawAgent();});
        sipUA.on('registrationFailed',function(){if(sipUA!==ua)return;sipRegistered=false;agentStatus='Ошибка регистрации браузерного телефона';heartbeat();drawAgent();clearTimeout(registrationTimer);registerReject({code:'browser_not_registered'});});
        sipUA.on('newRTCSession',function(e){
          if(e.originator!=='remote')return;
          if(!alive||sipUA!==ua){e.session.terminate();return;}
          if(sipSession){e.session.terminate();return;}
          var deliveredToken = '';
          try { deliveredToken = String(e.request && e.request.getHeader && e.request.getHeader('X-RATS-Call-Token') || ''); } catch (_error) {}
          if (!/^[a-f0-9]{48}$/.test(deliveredToken)) {e.session.terminate();return;}
          // Only the participant's signed identity and leased page can accept this nonce.
          sipSession=e.session;
          function abandoned(){if(sipSession===e.session&&!receiveCall){sipSession=null;sipIncoming=false;drawAgent();}}
          e.session.on('ended',abandoned);e.session.on('failed',abandoned);
          api('/agent/invite','POST',{session_id:agentId,token:deliveredToken}).then(function(res){
            if(sipSession!==e.session)return;
            var autoAnswer=!!localStream&&res.call_id===callId;
            incomingAutoAnswer=autoAnswer;
            receiveCall=res;call=res;mediaReadySent=false;
            if(!callId){callId=res.call_id;callState=res.state;errorMessage='';statusMessage='Входящий звонок';
              if(!refreshTimer)refreshTimer=setInterval(refreshCall,1800);}
            sessionAttach(e.session,true);
            agentStatus='Входящий звонок — '+(res.context.contact_name||'Клиент');drawAgent();
            if(autoAnswer)answer();
          }).catch(function(error){
            if(sipSession===e.session){sipSession=null;agentStatus=serverError(error);drawAgent();}
            try{e.session.terminate();}catch(ignore){}
          });
        });
        try{sipUA.start();}catch(startError){registerReject(startError);}
        if(!sipRegistered){agentStatus='Подключаем браузерный SIP-телефон';drawAgent();}
        return registration.finally(function(){clearTimeout(registrationTimer);});
      }).catch(function(e){if(epoch!==connectionEpoch)throw e;agentLease=false;sipRegistered=false;
        if(sipUA&&!sipSession){var failed=sipUA;sipUA=null;try{failed.stop();}catch(ignore){}}
        agentStatus=serverError(e);drawAgent();throw e;})
        .finally(function(){if(epoch===connectionEpoch)connectingPromise=null;});
      return connectingPromise;
    }
    function freshIceServers() {
      var epoch=connectionEpoch,sessionId=agentId;
      return api('/webrtc/config?session_id='+encodeURIComponent(sessionId),'GET').then(function(cfg){
        if(!alive||epoch!==connectionEpoch||sessionId!==agentId)throw{code:'agent_session_lost'};
        if(!cfg||cfg.ready!==true)throw{code:'browser_endpoint_not_ready'};
        // SIP registration can outlive TURN REST credentials. Only the new peer
        // needs fresh ICE servers; keep the registered UA and any other calls.
        cfg.sip_password=null;
        return Array.isArray(cfg.ice_servers)?cfg.ice_servers:[];
      });
    }
    function answer() {
      if(!sipSession||!sipIncoming)return;
      var session=sipSession;sipIncoming=false;incomingAutoAnswer=false;drawAgent();
      var media=localStream?Promise.resolve(localStream):navigator.mediaDevices.getUserMedia({audio:true,video:false});
      media.then(function(stream){
        if(sipSession!==session){stream.getTracks().forEach(function(t){t.stop();});return;}
        localStream=stream;
        return freshIceServers().then(function(servers){
          if(sipSession!==session)return;
          session.answer({mediaStream:stream,mediaConstraints:{audio:true,video:false},pcConfig:{iceServers:servers}});
        });
      }).catch(function(error){
        if(sipSession!==session)return;
        if(localStream){localStream.getTracks().forEach(function(t){t.stop();});localStream=null;}
        var microphone=error&&['NotAllowedError','NotFoundError','NotReadableError'].indexOf(error.name)>=0;
        agentStatus=microphone?'Разрешите доступ к микрофону и проверьте устройство':
          error&&(error.code||error.status)?serverError(error):'Не удалось подключить звук браузерного телефона';
        sipIncoming=true;incomingAutoAnswer=false;drawAgent();
      });
    }
    function heartbeat(){
      if(!alive||!agentLease||heartbeatInFlight)return;
      var epoch=connectionEpoch,sessionId=agentId;
      heartbeatInFlight=true;
      api('/agent/heartbeat','POST',{session_id:agentId,registered:sipRegistered}).then(function(res){
        if(epoch!==connectionEpoch||sessionId!==agentId)return;
        if(res.status)principal.status=res.status;drawAgent();
      }).catch(function(e){
        if(epoch!==connectionEpoch||sessionId!==agentId)return;
        if(e.code==='agent_session_lost'){
          agentLease=false;sipRegistered=false;
          if(sipUA){try{sipUA.stop();}catch(ignore){}sipUA=null;}
          if(!callId&&!receiveCall&&!requestId)agentId=null;
        }
        agentStatus=serverError(e);drawAgent();
      }).finally(function(){if(epoch===connectionEpoch)heartbeatInFlight=false;});
    }
    function positionPhone(panel){
      if(!panel||!panel.isConnected||panel.hidden)return;
      if(!phonePosition){panel.style.left='';panel.style.top='';panel.style.right='';panel.style.bottom='';return;}
      var rect=panel.getBoundingClientRect(),width=document.documentElement.clientWidth||window.innerWidth,height=window.innerHeight;
      panel.style.right='auto';panel.style.bottom='auto';
      panel.style.left=Math.round(Math.max(12,Math.min(phonePosition.left,width-rect.width-12)))+'px';
      panel.style.top=Math.round(Math.max(12,Math.min(phonePosition.top,height-rect.height-12)))+'px';
    }
    function rememberPhonePosition(panel){
      if(phonePosition){var rect=panel.getBoundingClientRect();phonePosition={left:rect.left,top:rect.top};}
      try{
        if(phonePosition)window.localStorage.setItem('rats.phone.position',JSON.stringify(phonePosition));
        else window.localStorage.removeItem('rats.phone.position');
      }catch(ignore){}
    }
    function phonePointerDown(e){
      var handle=e.target.closest&&e.target.closest('#rats-browser-agent .rats-agent-toggle');
      if(!handle||e.button!==0||e.isPrimary===false||phoneDrag)return;
      phoneSkipClick=false;
      var rect=handle.parentNode.getBoundingClientRect();
      phoneDrag={id:e.pointerId,x:e.clientX,y:e.clientY,left:rect.left,top:rect.top,handle:handle,previous:phonePosition,moved:false};
      try{handle.setPointerCapture(e.pointerId);}catch(ignore){}
    }
    function phonePointerMove(e){
      if(!phoneDrag||e.pointerId!==phoneDrag.id)return;
      var dx=e.clientX-phoneDrag.x,dy=e.clientY-phoneDrag.y;
      if(!phoneDrag.moved&&Math.abs(dx)+Math.abs(dy)<5)return;
      phoneDrag.moved=true;
      phoneDrag.handle.parentNode.classList.add('rats-agent-dragging');
      phonePosition={left:phoneDrag.left+dx,top:phoneDrag.top+dy};
      positionPhone(phoneDrag.handle.parentNode);
      e.preventDefault();
    }
    function finishPhoneDrag(cancelled){
      var drag=phoneDrag;if(!drag)return;
      phoneDrag=null;
      var panel=drag.handle.parentNode;
      panel.classList.remove('rats-agent-dragging');
      if(cancelled){phonePosition=drag.previous;positionPhone(panel);}
      else if(drag.moved){rememberPhonePosition(panel);phoneSkipClick=true;}
      try{drag.handle.releasePointerCapture(drag.id);}catch(ignore){}
    }
    function phonePointerEnd(e){
      if(phoneDrag&&e.pointerId===phoneDrag.id)finishPhoneDrag(e.type!=='pointerup');
    }
    function phonePositionKey(e){
      if(!e.target.matches||!e.target.matches('#rats-browser-agent .rats-agent-toggle')||e.ctrlKey||e.altKey||e.metaKey)return;
      var moves={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]},panel=e.target.parentNode;
      if(e.key==='Home')phonePosition=null;
      else if(moves[e.key]){
        var rect=panel.getBoundingClientRect(),step=e.shiftKey?50:20,delta=moves[e.key];
        phonePosition={left:rect.left+delta[0]*step,top:rect.top+delta[1]*step};
      }else return;
      e.preventDefault();positionPhone(panel);rememberPhonePosition(panel);
    }
    function phoneViewportChanged(){positionPhone(document.getElementById('rats-browser-agent'));}
    function drawAgent(){
      var panel=document.getElementById('rats-browser-agent');
      var host=element('rats-agent-host');
      if(!panel){panel=document.createElement('section');panel.id='rats-browser-agent';panel.className='rats-agent rats-agent-fallback';
        panel.setAttribute('role','region');panel.setAttribute('aria-label','Телефон RATS');
        panel.innerHTML='<button type="button" class="rats-agent-toggle" aria-controls="rats-agent-details" aria-expanded="false" title="Перетащите за заголовок, чтобы переместить окно. Стрелки — перемещение, Home — вернуть в угол.">'+
          '<span class="rats-agent-symbol" aria-hidden="true">'+BRAND_ICON+'<span class="rats-agent-dot"></span></span><span class="rats-agent-heading"><span class="rats-agent-title">Телефон RATS</span><span class="rats-agent-summary"></span></span><span class="rats-agent-chevron" aria-hidden="true"></span></button>'+
          '<nav class="rats-agent-tabs" aria-label="Режим телефона" hidden><button type="button" class="rats-agent-phone">Телефон</button><button type="button" class="rats-agent-dialer">Обзвон</button><button type="button" class="rats-agent-journal">Журнал</button></nav>' +
          '<div class="rats-agent-current" hidden><div><a class="rats-agent-current-contact rats-crm-link" target="_self"></a><small class="rats-agent-current-state"></small></div><button type="button" class="rats-agent-current-answer rats-answer" hidden>Ответить</button><button type="button" class="rats-agent-current-audio rats-text" hidden>Включить звук</button><button type="button" class="rats-agent-current-hangup rats-danger">Завершить</button></div>' +
          '<div id="rats-agent-details" class="rats-agent-details"><div class="rats-agent-status" role="status" aria-live="polite"></div><div class="rats-agent-client"></div>'+
          '<a class="rats-agent-open rats-crm-link" target="_self" hidden>Открыть карточку</a>'+
          '<div class="rats-agent-call-actions"><button type="button" class="rats-agent-answer rats-answer" hidden>Ответить</button><button type="button" class="rats-agent-hangup rats-danger" hidden>Завершить</button></div>'+
          '<div class="rats-agent-audio-warning" role="alert" hidden>Звук разговора не воспроизводится. Нажмите «Включить звук разговора», разрешите звук для сайта amoCRM и проверьте устройство вывода.</div>'+
          '<button type="button" class="rats-agent-audio rats-text" hidden>Включить звук разговора</button>'+
          '<button type="button" class="rats-agent-ringtone rats-text">Включить звуковой звонок</button>'+
          '<button type="button" class="rats-agent-sound-test rats-text">Проверить динамики</button>'+
          '<button type="button" class="rats-agent-availability rats-text">Перерыв</button><div class="rats-agent-version">RATS '+VERSION+'</div></div>';
      }
      if(panel.parentNode!==document.body)document.body.appendChild(panel);
      if(alive&&phoneObservedPanel!==panel){
        finishPhoneDrag(true);
        if(phoneSizeObserver)phoneSizeObserver.disconnect();
        phoneObservedPanel=panel;
        if(window.ResizeObserver){phoneSizeObserver=new ResizeObserver(function(){positionPhone(panel);});phoneSizeObserver.observe(panel);}
      }
      var ringing=!!receiveCall&&sipIncoming&&!incomingAutoAnswer&&receiveCall.state==='ringing_operator'&&!receiveCall.cancel_requested;
      if(ringing&&notifiedCallId!==receiveCall.call_id){notifiedCallId=receiveCall.call_id;phoneExpanded=true;}
      var current=receiveCall||(callId&&call&&callId!==endedBrowserCallId?call:null),state=current&&(current.state||callState);
      var ctx=current&&current.context||{};
      var summary=current?(ctx.phone||ctx.contact_name||'Текущий вызов'):
        principal&&principal.status==='break'?'Перерыв':sipRegistered?'Готов к входящим':agentStatus;
      if(!current&&mode==='forward')summary='Режим: личный телефон';
      if(!current&&dialer&&dialer.state==='running')summary='Обзвон · в очереди '+(dialer.counts&&dialer.counts.waiting||0);
      if(identityError&&!current)summary=identityError;
      if(playbackBlocked)summary='Звук разговора не включён';
      var title=ringing?'Входящий звонок':current&&({queued:'Заявка на звонок',ringing_operator:'Вызываем менеджера',connected:'Разговор',ringing_customer:'Вызываем клиента',ending:'Завершаем вызов',reconciliation_required:'Сверяем вызов'})[state]||'Телефон RATS';
      safeText(panel.querySelector('.rats-agent-title'),title);
      safeText(panel.querySelector('.rats-agent-summary'),summary);
      safeText(panel.querySelector('.rats-agent-status'),identityError||(current&&current.mode==='forward'?'Звонок через личный телефон менеджера':!current&&mode==='forward'?'Для исходящих выбран личный телефон менеджера':agentStatus));
      safeText(panel.querySelector('.rats-agent-client'),current?((ctx.contact_name||'Клиент')+' '+(ctx.phone||'')):'');
      panel.querySelector('.rats-agent-client').hidden=!current;
      panel.querySelector('.rats-agent-answer').hidden=!sipIncoming;
      panel.querySelector('.rats-agent-hangup').hidden=!current;
      panel.querySelector('.rats-agent-audio').hidden=!playbackBlocked;
      panel.querySelector('.rats-agent-audio-warning').hidden=!playbackBlocked;
      panel.querySelector('.rats-agent-sound-test').disabled=!!receiveCall||!(window.AudioContext||window.webkitAudioContext);
      safeText(panel.querySelector('.rats-agent-hangup'),ringing?'Отклонить':'Завершить');
      var link=panel.querySelector('.rats-agent-open'),card=current&&callCard();
      link.hidden=!card;
      if(card){link.setAttribute('href',card.href);safeText(link,card.label);}else link.removeAttribute('href');
      var available=panel.querySelector('.rats-agent-availability');
      available.hidden=!agentLease||!!current;
      available.disabled=!!principal&&principal.status==='busy';
      safeText(available,principal&&principal.status==='break'?'Готов к звонкам':'Перерыв');
      journalSyncIdentity();
      panel.querySelector('.rats-agent-details').hidden=!phoneExpanded||dialerOpen||journalOpen;
      panel.querySelector('.rats-agent-tabs').hidden=!phoneExpanded;
      panel.querySelector('.rats-agent-phone').setAttribute('aria-pressed',String(!dialerOpen&&!journalOpen));
      panel.querySelector('.rats-agent-dialer').setAttribute('aria-pressed',String(!!dialerOpen));
      panel.querySelector('.rats-agent-journal').setAttribute('aria-pressed',String(!!journalOpen));
      var currentBar=panel.querySelector('.rats-agent-current');
      currentBar.hidden=!phoneExpanded||(!dialerOpen&&!journalOpen)||!current;
      var currentLink=panel.querySelector('.rats-agent-current-contact');
      safeText(currentLink,ctx.phone||ctx.contact_name||'Текущий звонок');
      var currentCard=current&&callCard();
      if(currentCard){currentLink.href=currentCard.href;currentLink.title=currentCard.label;}else currentLink.removeAttribute('href');
      safeText(panel.querySelector('.rats-agent-current-state'),title);
      panel.querySelector('.rats-agent-current-answer').hidden=!sipIncoming;
      panel.querySelector('.rats-agent-current-audio').hidden=!playbackBlocked;
      safeText(panel.querySelector('.rats-agent-current-hangup'),ringing?'Отклонить':'Завершить');
      panel.classList.toggle('rats-agent-expanded',phoneExpanded);
      panel.classList.toggle('rats-agent-dialer-view',phoneExpanded&&!!dialerOpen);
      panel.classList.toggle('rats-agent-journal-view',phoneExpanded&&!!journalOpen);
      if(dialerOpen)dialerEnsure();
      var queuePane=document.getElementById('rats-dialer');if(queuePane)queuePane.hidden=!phoneExpanded||!dialerOpen;
      if(journalOpen)journalEnsure();
      var journalPane=document.getElementById('rats-journal');if(journalPane)journalPane.hidden=!phoneExpanded||!journalOpen;
      panel.querySelector('.rats-agent-toggle').setAttribute('aria-expanded',String(phoneExpanded));
      panel.querySelector('.rats-agent-toggle').setAttribute('aria-label',phoneExpanded?'Свернуть телефон RATS':'Развернуть телефон RATS');
      safeText(panel.querySelector('.rats-agent-chevron'),phoneExpanded?'−':'+');
      panel.classList.toggle('rats-agent-ringing',ringing);
      panel.classList.toggle('rats-agent-connected',sipRegistered);
      panel.classList.toggle('rats-agent-audio-blocked',playbackBlocked);
      panel.hidden=!alive||!agentStatus;
      var sound=panel.querySelector('.rats-agent-ringtone');
      sound.disabled=!(window.AudioContext||window.webkitAudioContext);
      safeText(sound,sound.disabled?'Звуковой звонок недоступен':
        !ringerEnabled?'Звук звонка выключен':ringtoneContext&&ringtoneContext.state==='running'?'Звук звонка включён':'Включить звуковой звонок');
      sound.setAttribute('aria-pressed',String(!!ringerEnabled&&!!ringtoneContext&&ringtoneContext.state==='running'));
      sound.title='Первый клик в amoCRM или эта кнопка разрешает звуковой звонок. Звук разговора настраивается отдельно.';
      if(host){
        host.hidden=!agentStatus||(mode!=='browser'&&!sipSession);
        safeText(host.querySelector('.rats-phone-status'),agentStatus);
      }
      positionPhone(panel);
      syncRingtone();
    }
    function agentTick(){
      if(Date.now()>=nextIdentityAt)autoIdentify();
      if(!principal || !principal.browser_available)return;
      if(!agentLease){if(++agentTickCount%4===0)sipConnect().catch(function(){});return;}
      if(++agentTickCount%2===0)heartbeat();
      signalMediaReady();
      if(!receiveCall||agentPolling)return;
      agentPolling=true;var id=receiveCall.call_id;
      api('/calls/'+encodeURIComponent(id),'GET').then(function(res){
        if(!receiveCall||receiveCall.call_id!==id)return;
        receiveCall.state=res.cancel_requested&&res.state==='reconciliation_required'?'ending':res.state;
        receiveCall.cancel_requested=!!res.cancel_requested;
        if(res.cancel_requested)mediaReadySent=true;
        agentStatus=({connected:'Разговор с клиентом',ringing_customer:'Вызываем клиента',ringing_operator:'Вызов менеджера'})[res.state]||agentStatus;
        if(res.state==='ended'||res.state==='failed'){
          if(sipSession)try{sipSession.terminate();}catch(ignore){}
        }
        drawAgent();draw();
      }).finally(function(){agentPolling=false;}).catch(function(){});
    }
    // History is a separate signed, read-only projection of the current operator.
    var journalOpen=false,journalOwner='',journalRows=[],journalTotal=0,journalOffset=0,journalLimit=30;
    var journalDirection='all',journalTimezone='',journalLoading=false,journalError='',journalRequest=0,journalNextAt=0,journalSignature='';
    function journalReset(){
      journalRequest++;journalOwner='';journalRows=[];journalTotal=0;journalOffset=0;
      journalLoading=false;journalError='';journalNextAt=0;journalSignature='';journalDraw();
    }
    function journalSyncIdentity(){
      var owner=dialerIdentity();if(owner===journalOwner)return;
      journalReset();journalOwner=owner;
    }
    function journalEnsure(){
      var panel=document.getElementById('rats-journal');if(panel)return panel;
      var agent=document.getElementById('rats-browser-agent');if(!agent)return null;
      panel=document.createElement('section');panel.id='rats-journal';panel.className='rats-journal';
      panel.setAttribute('role','region');panel.setAttribute('aria-label','Мои звонки за последние 24 часа');
      panel.innerHTML='<header class="rats-journal-heading"><div><strong>Мои звонки</strong><small>За последние 24 часа</small></div><button type="button" class="rats-journal-refresh rats-text">Обновить</button></header>'+
        '<nav class="rats-journal-filters" aria-label="Направление звонков"><button type="button" data-direction="all">Все</button><button type="button" data-direction="out">Исходящие</button><button type="button" data-direction="in">Входящие</button></nav>'+
        '<div class="rats-journal-feedback" role="status" aria-live="polite"></div><ol class="rats-journal-rows" aria-label="Звонки"></ol>'+
        '<footer><span class="rats-journal-count"></span><button type="button" class="rats-journal-prev rats-text" aria-label="Предыдущие звонки">←</button><button type="button" class="rats-journal-next rats-text" aria-label="Следующие звонки">→</button></footer>';
      agent.appendChild(panel);journalSignature='';journalDraw();return panel;
    }
    function journalTime(value){
      var date=new Date(value);if(!Number.isFinite(date.getTime()))return '—';
      try{return date.toLocaleString('ru-RU',{timeZone:journalTimezone||undefined,day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'});}
      catch(ignore){return date.toLocaleString('ru-RU');}
    }
    function journalDuration(value){var n=Math.max(0,Math.floor(Number(value)||0));return String(Math.floor(n/60)).padStart(2,'0')+':'+String(n%60).padStart(2,'0');}
    function journalResult(row){
      if(!row.ended_at)return ({prepared:'Подготовка',dispatching:'Набираем',accepted:'Вызов',answered:'Разговор',ringing:'Входящий вызов',connected:'Разговор'})[row.status]||'Уточняется';
      if(row.outcome==='reached')return 'Ответ сети'+(row.answer_type==='robot'?' · вероятно робот':'');
      if(row.outcome==='not_reached')return row.direction==='in'?'Пропущен':'Не дозвон';
      return 'Уточняется';
    }
    function journalDraw(){
      var panel=document.getElementById('rats-journal');if(!panel)return;
      panel.setAttribute('aria-busy',String(journalLoading));
      panel.querySelectorAll('[data-direction]').forEach(function(button){button.setAttribute('aria-pressed',String(button.getAttribute('data-direction')===journalDirection));});
      panel.querySelector('.rats-journal-refresh').disabled=journalLoading||!principal||!!identityError;
      panel.querySelector('.rats-journal-prev').disabled=journalLoading||!journalOffset;
      panel.querySelector('.rats-journal-next').disabled=journalLoading||journalOffset+journalRows.length>=journalTotal;
      safeText(panel.querySelector('.rats-journal-feedback'),journalError||identityError||(journalLoading?'Обновление…':!principal?'Подтверждаем пользователя amoCRM…':!journalRows.length?'За последние 24 часа звонков нет':''));
      panel.querySelector('.rats-journal-feedback').classList.toggle('rats-feedback-error',!!(journalError||identityError));
      safeText(panel.querySelector('.rats-journal-count'),journalRows.length?(journalOffset+1)+'–'+Math.min(journalOffset+journalRows.length,journalTotal)+' из '+journalTotal:'0 звонков');
      var signature=JSON.stringify([journalRows,journalTimezone]);if(signature===journalSignature)return;journalSignature=signature;
      var list=panel.querySelector('.rats-journal-rows');list.replaceChildren();
      journalRows.forEach(function(row){
        var item=document.createElement('li');item.className='rats-journal-row';item.setAttribute('data-call-id',row.id);
        var top=document.createElement('div');top.className='rats-journal-line';
        var direction=document.createElement('span');direction.className='rats-journal-direction '+(row.direction==='in'?'rats-journal-in':'rats-journal-out');
        direction.textContent=row.direction==='in'?'Входящий':'Исходящий';
        var time=document.createElement('time');time.dateTime=row.started_at;time.textContent=journalTime(row.started_at);top.append(direction,time);
        var name=document.createElement('strong');name.textContent=row.contact_name||'Клиент';
        var phone=document.createElement('div');phone.className='rats-journal-phone';phone.textContent=row.contact_phone||'—';
        var result=document.createElement('div');result.className='rats-journal-result';result.textContent=journalResult(row)+(row.ended_at?' · '+journalDuration(row.duration_sec):'');
        var cards=document.createElement('div');cards.className='rats-journal-cards';
        (row.cards||[]).forEach(function(card){
          if(!/^\/(leads|contacts|companies)\/detail\/[1-9][0-9]*$/.test(String(card.href||'')))return;
          cards.appendChild(dialerLink(card.href,card.label||'Карточка'));
        });
        if(!cards.childElementCount){var missing=document.createElement('small');missing.textContent='Карточка не связана';cards.appendChild(missing);}
        item.append(top,name,phone,result,cards);list.appendChild(item);
      });
      positionPhone(document.getElementById('rats-browser-agent'));
    }
    function journalLoad(offset){
      journalSyncIdentity();if(!alive||!principal||identityError)return;
      var request=++journalRequest,stamp=dialerStamp(),direction=journalDirection;
      journalOffset=Math.max(0,offset);journalLoading=true;journalError='';journalNextAt=Date.now()+15000;journalDraw();
      api('/journal?'+new URLSearchParams({direction:direction,offset:journalOffset,limit:journalLimit}),'GET').then(function(result){
        if(!alive||request!==journalRequest||stamp!==dialerStamp())return;
        if(String(result.operator_id)!==String(principal.operator_id)||Number(result.amo_user_id)!==Number(principal.amo_user_id)){
          journalRows=[];journalTotal=0;journalError='Сотрудник изменился. Обновите страницу amoCRM';nextIdentityAt=0;return;
        }
        journalRows=Array.isArray(result.calls)?result.calls:[];journalTotal=Number(result.total)||0;
        journalTimezone=result.timezone||'';
      }).catch(function(error){
        if(!alive||request!==journalRequest||stamp!==dialerStamp())return;
        if(error.status===401||error.status===403){journalRows=[];journalTotal=0;}
        journalError=serverError(error);
      }).finally(function(){if(alive&&request===journalRequest){journalLoading=false;journalDraw();}});
    }
    function journalShow(){
      dialerOpen=false;journalOpen=true;setPhoneExpanded(true,true);journalEnsure();journalLoad(0);
    }
    function journalTick(){
      journalSyncIdentity();
      if(!alive||!journalOpen||!phoneExpanded||document.hidden||journalLoading||journalOffset||Date.now()<journalNextAt)return;
      journalLoad(0);
    }
    function journalClick(event){
      var button=event.target.closest('button');if(!button)return;
      if(button.hasAttribute('data-direction')){
        journalDirection=button.getAttribute('data-direction');journalRows=[];journalTotal=0;journalLoad(0);
      }
      if(button.classList.contains('rats-journal-refresh'))journalLoad(0);
      if(button.classList.contains('rats-journal-prev'))journalLoad(Math.max(0,journalOffset-journalLimit));
      if(button.classList.contains('rats-journal-next'))journalLoad(journalOffset+journalLimit);
    }

    // The persistent queue is server-owned. This page drives one existing
    // WebRTC request at a time; it never schedules parallel browser calls.
    var dialer=null,dialerOpen=false,dialerKnown=false,dialerOwner=null,dialerBusy=false,dialerPicking=true;
    var dialerPollAt=0,dialerPipelines=[],dialerDeals=[],dialerSelected={},dialerPage=1;
    var dialerPipeline='',dialerStage='',dialerLimit=10,dialerDefaults=true;
    var dialerMetaLoading=false,dialerMetaRequest=0,dialerDealsRequest=0,dialerDealsLoaded=false;
    var dialerMetaReady=false,dialerStatusFields=[],dialerStatusField='',dialerCardStatus='';
    var dialerTags=[],dialerTagIds=[],dialerNextCursor=null;
    var dialerTagsOpen=false,dialerTagQuery='',dialerTagVisible=50,dialerTagRevision=0,dialerTagSignature='';
    var MAX_SELECTED_TAGS=50;
    var dialerHasMore=false,dialerLoading=false,dialerError='',dialerMessage='',dialerSignature='';
    var dialerDelayDraft='0',dialerDelayDirty=false,dialerDelayLocal=false,dialerControlBusy=false,dialerWaitUntil=0;
    var DIALER_STATES={draft:'Готов к запуску',running:'Обзвон идёт',paused:'Пауза',completed:'Обзвон завершён',stopped:'Очередь остановлена'};
    var DIALER_RESULTS={completed:'Разговор завершён',failed:'Не удалось дозвониться',skipped:'Пропущен',removed:'Удалён',waiting:'В очереди',active:'Текущий звонок'};
    var DIALER_REASONS={no_answer:'Не ответил',busy:'Занято',connect_failed:'Ошибка соединения',operator_no_answer:'Оператор не ответил',
      paused_by_user:'Пауза после текущего звонка',stopped_by_user:'Обзвон остановлен',removed_by_user:'Удалён из очереди',
      dialer_responsible_changed:'У сделки изменился ответственный',dialer_queue_limit:'В одной очереди допускается до 1000 контактов',
      dialer_empty:'Добавьте контакты в очередь',dialer_closed:'Создайте новую очередь',dialer_other_session:'Обзвон открыт в другой вкладке',
      dialer_operator_reserved:'Сначала поставьте массовый обзвон на паузу',dialer_item_started:'Текущий звонок можно завершить в телефоне',
      call_history_unavailable:'История звонка удалена',dialer_delay_invalid:'Укажите паузу целым числом от 0 до 3600 секунд',
      dialer_delay_active:'Ожидаем окончания паузы между звонками',
      card_status_filter_changed:'Поле или варианты статуса изменились в amoCRM. Нажмите «Сбросить параметры» и выберите статус заново.',
      card_status_filter_incomplete:'Выберите поле и значение статуса карточки',
      card_status_filter_unavailable:'Обновите сервер ATС для фильтра по статусу карточки',
      tag_filter_changed:'Тег удалён или недоступен в amoCRM. Нажмите «Сбросить параметры» и выберите тег заново.',
      tag_filter_unavailable:'Обновите сервер АТС для фильтра по тегам сделки',
      tag_multiselect_unavailable:'Обновите сервер АТС для выбора нескольких тегов сделки',
      tag_selection_limit:'Можно выбрать до 50 тегов',
      tag_cursor_invalid:'Не удалось продолжить список. Нажмите «Показать сделки» для обновления.',
      tag_cursor_required:'Обновите список кнопкой «Показать сделки»',
      tag_scan_limit:'Слишком большая выборка. Уточните воронку, этап или статус карточки.'};
    function dialerText(code){return DIALER_REASONS[code]||ERROR_MAP[code]||code||'';}
    function dialerElement(cls){var panel=document.getElementById('rats-dialer');return panel&&panel.querySelector('.'+cls);}
    function dialerLink(url,text){var a=document.createElement('a');a.href=url;a.target='_self';a.className='rats-crm-link';a.textContent=text;return a;}
    function dialerIdentity(){return principal?String(principal.operator_id)+':'+String(principal.amo_user_id):'';}
    function dialerStamp(){return String(connectionEpoch)+':'+dialerIdentity();}
    function dialerApi(path,method,data){
      var stamp=dialerStamp();return api(path,method,data).then(function(result){
        if(!alive||stamp!==dialerStamp())throw{code:'agent_session_lost'};return result;
      });
    }
    function dialerApply(result){
      var batch=result&&result.batch;
      if(!alive||!principal||batch&&(String(batch.operator_id)!==String(principal.operator_id)||Number(batch.amo_user_id)!==Number(principal.amo_user_id)))throw{code:'agent_session_lost'};
      dialer=batch||null;dialerKnown=true;
      var open=batch&&['draft','running','paused'].indexOf(batch.state)>=0;
      if(batch&&!dialerDelayDirty&&(!dialerDelayLocal||open))dialerDelayDraft=String(batch.delay_seconds||0);
      if(open)dialerDelayLocal=false;
      dialerWaitUntil=Date.now()+Math.max(0,Number(batch&&batch.wait_seconds)||0)*1000;
      dialerDraw();
    }
    function dialerDelayValue(){
      if(!/^[0-9]+$/.test(dialerDelayDraft)||Number(dialerDelayDraft)>3600)throw{code:'dialer_delay_invalid'};
      return Number(dialerDelayDraft);
    }
    function dialerWait(){return dialer&&dialer.state==='running'&&!dialer.current_call?Math.max(0,Math.ceil((dialerWaitUntil-Date.now())/1000)):0;}
    function dialerInput(event){
      if(event.target.classList.contains('rats-dialer-tag-search')){
        dialerTagQuery=event.target.value;dialerTagVisible=50;dialerTagsDraw();return;
      }
      if(!event.target.classList.contains('rats-dialer-delay'))return;
      dialerDelayDraft=event.target.value;dialerDelayDirty=true;dialerDraw();
    }
    function dialerEnsure(){
      var panel=document.getElementById('rats-dialer');if(panel)return panel;
      panel=document.createElement('section');panel.id='rats-dialer';panel.className='rats-dialer';
      panel.setAttribute('role','region');panel.setAttribute('aria-label','Последовательный обзвон');
      panel.innerHTML='<header class="rats-dialer-heading"><div><strong>Последовательный обзвон</strong><small>Ваши сделки · один звонок за раз</small></div></header>'+
        '<div class="rats-dialer-content"><button type="button" class="rats-dialer-picker rats-text">Выбор контактов</button><div class="rats-dialer-filters">'+
        '<label>Воронка<select class="rats-dialer-pipeline" aria-label="Воронка обзвона"></select></label>'+
        '<label>Этап<select class="rats-dialer-stage" aria-label="Этап обзвона"></select></label>'+
        '<label>Сделок<input class="rats-dialer-limit" aria-label="Количество сделок" type="number" min="1" max="100" value="10"></label>'+
        '<label class="rats-dialer-status-field-label" hidden>Поле статуса<select class="rats-dialer-status-field" aria-label="Поле статуса карточки"></select></label>'+
        '<label class="rats-dialer-card-status-label">Статус карточки<select class="rats-dialer-card-status" aria-label="Статус карточки"></select></label>'+
        '<div class="rats-dialer-tag-field"><span id="rats-dialer-tag-label">Теги сделки</span>'+
        '<button type="button" class="rats-dialer-tag-toggle rats-text" aria-labelledby="rats-dialer-tag-label rats-dialer-tag-summary" aria-controls="rats-dialer-tag-panel" aria-expanded="false"><span id="rats-dialer-tag-summary">Все теги</span><span aria-hidden="true">⌄</span></button>'+
        '<div class="rats-dialer-tag-chips" role="group" aria-label="Выбранные теги"></div>'+
        '<div id="rats-dialer-tag-panel" class="rats-dialer-tag-panel" hidden><label for="rats-dialer-tag-search">Поиск тегов</label>'+
        '<input type="search" id="rats-dialer-tag-search" class="rats-dialer-tag-search" placeholder="Найти тег…" maxlength="120" autocomplete="off" aria-controls="rats-dialer-tag-options">'+
        '<div id="rats-dialer-tag-options" class="rats-dialer-tag-options" role="group" aria-label="Доступные теги"></div>'+
        '<button type="button" class="rats-dialer-tag-more rats-text" hidden>Показать ещё теги</button>'+
        '<div class="rats-dialer-tag-actions"><small class="rats-dialer-tag-count" role="status" aria-live="polite"></small><button type="button" class="rats-dialer-tag-clear rats-text">Снять все</button></div></div>'+
        '<small class="rats-dialer-tag-hint">Без ограничения по тегам</small></div>'+
        '<div class="rats-dialer-filter-actions"><button type="button" class="rats-dialer-load rats-primary">Показать сделки</button><button type="button" class="rats-dialer-reset rats-text" title="Сбросить фильтры, количество и отметки в списке. Очередь сохраняется.">Сбросить параметры</button></div></div>'+
        '<div class="rats-dialer-selection"><div class="rats-dialer-subheading"><strong>Выбор контактов</strong><button type="button" class="rats-dialer-all rats-text">Выбрать показанные</button></div>'+
        '<div class="rats-dialer-candidates"></div><div class="rats-dialer-selection-actions"><button type="button" class="rats-dialer-add rats-primary">Добавить выбранные</button><button type="button" class="rats-dialer-more rats-text" hidden>Следующие сделки</button></div></div>'+
        '<div class="rats-dialer-subheading"><strong>Очередь обзвона</strong><span class="rats-dialer-progress"></span></div>'+
        '<div class="rats-dialer-queue" aria-live="polite"></div></div>'+
        '<footer><div class="rats-dialer-delay-row"><label>Пауза между звонками, с<input class="rats-dialer-delay" aria-label="Пауза между звонками, секунд" type="number" min="0" max="3600" step="1" value="0"></label><button type="button" class="rats-dialer-delay-apply rats-text">Применить</button></div><small class="rats-dialer-delay-hint">После завершения звонка · 0 — без паузы</small><div class="rats-dialer-feedback" role="status" aria-live="polite"></div><div class="rats-dialer-controls">'+
        '<button type="button" class="rats-dialer-start rats-primary">Обзвонить</button><button type="button" class="rats-dialer-pause rats-text">Пауза после звонка</button>'+
        '<button type="button" class="rats-dialer-stop rats-danger">Остановить после звонка</button><button type="button" class="rats-dialer-new rats-text" hidden>Новая очередь</button></div></footer>';
      var phone=document.getElementById('rats-browser-agent');if(!phone){drawAgent();phone=document.getElementById('rats-browser-agent');}phone.appendChild(panel);dialerSignature='';dialerFilters();dialerDrawCandidates();return panel;
    }
    function dialerDraw(){
      var panel=document.getElementById('rats-dialer');if(!panel)return;
      panel.hidden=!dialerOpen||!phoneExpanded;if(!dialerOpen||!phoneExpanded){dialerTagsOpen=false;return;}
      var counts=dialer&&dialer.counts||{},active=dialer&&dialer.current_call;
      var running=!!dialer&&dialer.state==='running',closed=!!dialer&&['completed','stopped'].indexOf(dialer.state)>=0;
      var other=running&&dialer.session_id!==agentId;
      dialerElement('rats-dialer-filters').hidden=!dialerPicking;
      dialerElement('rats-dialer-selection').hidden=!dialerPicking;
      safeText(dialerElement('rats-dialer-picker'),dialerPicking?'Свернуть выбор контактов':'Добавить контакты');
      safeText(dialerElement('rats-dialer-progress'),dialer?(DIALER_STATES[dialer.state]||dialer.state)+' · осталось '+(counts.waiting||0)+' · завершено '+((counts.completed||0)+(counts.failed||0)+(counts.skipped||0)):'Добавьте контакты');
      var wait=dialerWait();
      safeText(dialerElement('rats-dialer-feedback'),dialerError||(other?DIALER_REASONS.dialer_other_session:wait?'Следующий звонок через '+wait+' с.':dialerMessage||dialerText(dialer&&dialer.reason)));
      dialerElement('rats-dialer-feedback').classList.toggle('rats-feedback-error',!!dialerError);
      var delayInput=dialerElement('rats-dialer-delay');
      if(delayInput.value!==dialerDelayDraft)delayInput.value=dialerDelayDraft;
      delayInput.disabled=dialerControlBusy||other;
      dialerElement('rats-dialer-delay-apply').disabled=dialerBusy||other||!dialerDelayDirty;
      var start=dialerElement('rats-dialer-start');start.disabled=dialerBusy||!principal||!dialer||closed||running||!(counts.waiting||active)||busy;
      safeText(start,running?'Обзвон идёт':dialer&&dialer.state==='paused'?'Продолжить':'Обзвонить');
      dialerElement('rats-dialer-pause').disabled=dialerBusy||!running;
      dialerElement('rats-dialer-stop').disabled=dialerBusy||!dialer||closed;
      dialerElement('rats-dialer-new').hidden=!closed;
      dialerElement('rats-dialer-load').disabled=dialerMetaLoading||!dialerMetaReady||dialerLoading||!dialerElement('rats-dialer-pipeline').value||!dialerElement('rats-dialer-stage').value;
      dialerElement('rats-dialer-reset').disabled=dialerMetaLoading||dialerBusy;
      ['pipeline','stage','limit'].forEach(function(field){dialerElement('rats-dialer-'+field).disabled=dialerMetaLoading;});
      dialerElement('rats-dialer-status-field').disabled=dialerMetaLoading||!dialerMetaReady;
      dialerElement('rats-dialer-card-status').disabled=dialerMetaLoading||!dialerMetaReady||!dialerStatusField;
      dialerTagsDraw();
      dialerElement('rats-dialer-all').disabled=dialerLoading||dialerMetaLoading||!dialerDeals.some(function(row){return !!row.phone;});
      dialerElement('rats-dialer-more').disabled=dialerLoading||dialerMetaLoading;
      panel.querySelectorAll('.rats-dialer-check').forEach(function(input){input.disabled=dialerLoading||dialerMetaLoading||input.getAttribute('data-callable')!=='1';});
      dialerElement('rats-dialer-add').disabled=dialerBusy||dialerLoading||dialerMetaLoading||!principal||!Object.keys(dialerSelected).length||closed;
      dialerElement('rats-dialer-more').hidden=!dialerHasMore;
      var signature=JSON.stringify([dialer&&dialer.items,active&&active.state]);
      if(signature!==dialerSignature){
        dialerSignature=signature;var queue=dialerElement('rats-dialer-queue'),scroll=queue.scrollTop;
        queue.textContent='';var rows=(dialer&&dialer.items||[]).filter(function(row){return row.state!=='removed';});
        if(!rows.length){var empty=document.createElement('p');empty.className='rats-dialer-empty';empty.textContent='Выберите контакты из одной или нескольких воронок и добавьте их сюда.';queue.appendChild(empty);}
        var sections=[['active','Сейчас'],['waiting','В очереди'],['completed','Дозвонились'],['failed','Не удалось дозвониться'],['skipped','Пропущены']];
        sections.forEach(function(section){
          var group=rows.filter(function(row){return row.state===section[0];});if(!group.length)return;
          var title=document.createElement('h4');title.textContent=section[1]+' · '+group.length;queue.appendChild(title);
          group.forEach(function(row){
            var item=document.createElement('div');item.className='rats-dialer-item rats-dialer-'+row.state;item.setAttribute('data-item-id',row.id);
            var body=document.createElement('div');body.className='rats-dialer-item-body';
            body.appendChild(dialerLink(row.contact_url,row.phone));
            var name=document.createElement('span');name.textContent=row.contact_name;body.appendChild(name);
            body.appendChild(dialerLink(row.lead_url,row.lead_name||'Сделка #'+row.lead_id));
            var state=document.createElement('small');state.textContent=row.state==='active'&&active?({queued:'Ожидаем линию',ringing_operator:'Вызов оператора',ringing_customer:'Звоним клиенту',connected:'Разговор',ending:'Завершаем звонок',reconciliation_required:'Сверяем завершение'})[active.state]||'Текущий звонок':dialerText(row.reason)||DIALER_RESULTS[row.state];
            body.appendChild(state);item.appendChild(body);
            if(row.state==='waiting'){var remove=document.createElement('button');remove.type='button';remove.className='rats-dialer-remove rats-text';remove.setAttribute('data-item-id',row.id);remove.setAttribute('aria-label','Удалить '+row.phone+' из очереди');remove.textContent='×';remove.disabled=dialerBusy;item.appendChild(remove);}
            queue.appendChild(item);
          });
        });queue.scrollTop=scroll;
      }
      panel.querySelectorAll('.rats-dialer-remove').forEach(function(button){button.disabled=dialerBusy;});
    }
    function dialerOption(field,value,label){var option=document.createElement('option');option.value=value;option.textContent=label;field.appendChild(option);}
    function dialerFilters(){
      var field=dialerElement('rats-dialer-pipeline');if(!field)return;field.textContent='';
      dialerOption(field,'','Выберите воронку');
      dialerPipelines.forEach(function(row){dialerOption(field,String(row.id),row.name);});
      field.value=dialerPipeline&&dialerPipelines.some(function(row){return String(row.id)===dialerPipeline;})?dialerPipeline:
        dialerDefaults&&dialerPipelines.length?String(dialerPipelines[0].id):'';
      dialerPipeline=field.value;dialerElement('rats-dialer-limit').value=dialerLimit;dialerStages(dialerDefaults);
      dialerCardStatuses();
      dialerTagOptions();
      if(dialerPipelines.length)dialerDefaults=false;
    }
    function dialerStages(selectFirst){
      var field=dialerElement('rats-dialer-stage');if(!field)return;
      var pipeline=dialerPipelines.find(function(row){return String(row.id)===dialerElement('rats-dialer-pipeline').value;});
      var stages=pipeline&&pipeline.statuses||[];field.textContent='';dialerOption(field,'','Выберите этап');
      stages.forEach(function(row){dialerOption(field,String(row.id),row.name);});
      field.value=dialerStage&&stages.some(function(row){return String(row.id)===dialerStage;})?dialerStage:selectFirst&&stages.length?String(stages[0].id):'';
      dialerStage=field.value;
    }
    function dialerCardStatuses(){
      var field=dialerElement('rats-dialer-status-field');if(!field)return;field.textContent='';
      dialerOption(field,'','Выберите поле');
      dialerStatusFields.forEach(function(row){dialerOption(field,String(row.id),row.name);});
      var exact=dialerStatusFields.find(function(row){return row.name.trim().toLowerCase()==='статус';});
      var preferred=exact||(dialerStatusFields.length===1?dialerStatusFields[0]:null);
      field.value=dialerStatusField&&dialerStatusFields.some(function(row){return String(row.id)===dialerStatusField;})?dialerStatusField:preferred?String(preferred.id):'';
      dialerStatusField=field.value;
      dialerElement('rats-dialer-status-field-label').hidden=!dialerStatusFields.length||(dialerStatusFields.length===1&&!!exact);
      var chosen=dialerStatusFields.find(function(row){return String(row.id)===dialerStatusField;}),values=chosen&&chosen.values||[];
      var status=dialerElement('rats-dialer-card-status');status.textContent='';
      dialerOption(status,'',chosen?'Все статусы':dialerStatusFields.length?'Сначала выберите поле':'Поле «СТАТУС» не найдено');
      values.forEach(function(row){dialerOption(status,String(row.id),row.name);});
      status.value=values.some(function(row){return String(row.id)===dialerCardStatus;})?dialerCardStatus:'';
      status.title=chosen?'Значение поля «'+chosen.name+'» внутри карточки':'Поле «СТАТУС» внутри карточки';
      dialerCardStatus=status.value;
    }
    function dialerMetadata(){
      if(dialerMetaLoading)return;var request=++dialerMetaRequest;dialerMetaLoading=true;dialerMetaReady=false;dialerDraw();
      var statuses=dialerApi('/dialer/card-statuses','GET').catch(function(e){if(e.status===404)throw{code:'card_status_filter_unavailable'};throw e;});
      var tags=dialerApi('/dialer/tags','GET').catch(function(e){if(e.status===404)throw{code:'tag_filter_unavailable'};throw e;});
      return Promise.all([dialerApi('/dialer/pipelines','GET'),statuses,tags]).then(function(results){
        if(request!==dialerMetaRequest)return;dialerPipelines=results[0].pipelines||[];dialerStatusFields=results[1].fields||[];dialerTags=results[2].tags||[];dialerTagRevision++;dialerMetaReady=true;dialerFilters();
      }).catch(function(e){if(request===dialerMetaRequest)dialerError=dialerText(e.code)||serverError(e);})
        .finally(function(){if(request===dialerMetaRequest){dialerMetaLoading=false;dialerDraw();}});
    }
    function dialerTagOptions(){
      dialerTagSignature='';dialerTagsDraw();
    }
    function dialerTagName(id){
      var row=dialerTags.find(function(tag){return String(tag.id)===id;});
      return row?row.name:'Тег недоступен (#'+id+')';
    }
    function dialerTagsDraw(){
      var toggle=dialerElement('rats-dialer-tag-toggle');if(!toggle)return;
      var locked=dialerMetaLoading||!dialerMetaReady,panel=dialerElement('rats-dialer-tag-panel');
      toggle.disabled=locked;toggle.setAttribute('aria-expanded',String(dialerTagsOpen));panel.hidden=!dialerTagsOpen;
      var search=dialerElement('rats-dialer-tag-search');search.disabled=locked;
      if(search.value!==dialerTagQuery)search.value=dialerTagQuery;
      var chips=dialerElement('rats-dialer-tag-chips');
      if(dialerTagsOpen&&chips.parentNode!==panel)search.after(chips);
      else if(!dialerTagsOpen&&chips.parentNode===panel)toggle.after(chips);
      var signature=JSON.stringify([dialerTagRevision,dialerTagIds,dialerTagQuery,dialerTagVisible,locked]);
      if(signature===dialerTagSignature)return;dialerTagSignature=signature;
      safeText(document.getElementById('rats-dialer-tag-summary'),!dialerTagIds.length?'Все теги':dialerTagIds.length===1?dialerTagName(dialerTagIds[0]):'Выбрано тегов: '+dialerTagIds.length);
      safeText(dialerElement('rats-dialer-tag-hint'),dialerTagIds.length?'Подойдут сделки с любым из выбранных тегов':'Без ограничения по тегам');
      var active=document.activeElement,focused=active&&active.classList.contains('rats-dialer-tag-check')?active.value:null;
      chips.replaceChildren();chips.hidden=!dialerTagIds.length;
      dialerTagIds.forEach(function(id){
        var chip=document.createElement('button');chip.type='button';chip.className='rats-dialer-tag-chip';chip.setAttribute('data-tag-remove',id);chip.disabled=locked;
        var name=dialerTagName(id);chip.setAttribute('aria-label','Убрать тег '+name);chip.title=name;
        var text=document.createElement('span');text.textContent=name;var cross=document.createElement('span');cross.textContent='×';cross.setAttribute('aria-hidden','true');chip.append(text,cross);chips.appendChild(chip);
      });
      var words=dialerTagQuery.trim().toLocaleLowerCase('ru-RU').split(/\s+/).filter(Boolean);
      var matching=dialerTags.filter(function(tag){var name=tag.name.toLocaleLowerCase('ru-RU');return words.every(function(word){return name.indexOf(word)>=0;});});
      var list=dialerElement('rats-dialer-tag-options'),scroll=list.scrollTop;list.replaceChildren();
      var names=Object.create(null);dialerTags.forEach(function(tag){names[tag.name]=(names[tag.name]||0)+1;});
      matching.slice(0,dialerTagVisible).forEach(function(tag){
        var label=document.createElement('label');label.className='rats-dialer-tag-option';
        var check=document.createElement('input');check.type='checkbox';check.className='rats-dialer-tag-check';check.value=String(tag.id);check.checked=dialerTagIds.indexOf(check.value)>=0;check.disabled=locked||!check.checked&&dialerTagIds.length>=MAX_SELECTED_TAGS;
        var text=document.createElement('span');text.textContent=tag.name+(names[tag.name]>1?' (#'+tag.id+')':'');label.append(check,text);list.appendChild(label);
      });
      if(!matching.length){var empty=document.createElement('p');empty.className='rats-dialer-empty';empty.textContent=dialerTagQuery?'Теги не найдены':'В аккаунте пока нет тегов';list.appendChild(empty);}
      list.scrollTop=scroll;
      if(focused&&dialerTagsOpen){var restored=Array.from(list.querySelectorAll('input')).find(function(input){return input.value===focused;});if(restored)restored.focus({preventScroll:true});}
      dialerElement('rats-dialer-tag-more').hidden=matching.length<=dialerTagVisible;
      dialerElement('rats-dialer-tag-more').disabled=locked;
      dialerElement('rats-dialer-tag-clear').disabled=locked||!dialerTagIds.length;
      safeText(dialerElement('rats-dialer-tag-count'),'Найдено: '+matching.length+' · выбрано '+dialerTagIds.length+' / '+MAX_SELECTED_TAGS);
    }
    function dialerSetTag(id,selected){
      if(dialerMetaLoading||!dialerMetaReady)return;
      if(selected){if(dialerTagIds.indexOf(id)>=0||dialerTagIds.length>=MAX_SELECTED_TAGS||!dialerTags.some(function(tag){return String(tag.id)===id;}))return;dialerTagIds.push(id);}
      else dialerTagIds=dialerTagIds.filter(function(value){return value!==id;});
      dialerTagIds.sort(function(a,b){return Number(a)-Number(b);});dialerClearCandidates();
    }
    function dialerTagKey(event){
      var field=dialerElement('rats-dialer-tag-field');
      if(event.key==='Escape'&&dialerTagsOpen&&field&&field.contains(event.target)){
        event.preventDefault();dialerTagsOpen=false;dialerTagsDraw();dialerElement('rats-dialer-tag-toggle').focus();
      }
    }
    function dialerShow(){
      journalOpen=false;dialerOpen=true;setPhoneExpanded(true,true);if(dialer&&dialer.state==='running')dialerPicking=false;dialerEnsure();dialerDraw();
      if(!dialerMetaReady||!dialerPipelines.length)dialerMetadata();
      else if(dialerDealsLoaded&&dialerPicking&&!Object.keys(dialerSelected).length)dialerLoadDeals(false);
      dialerPollAt=0;dialerTick();
    }
    function dialerClearCandidates(){
      dialerDealsRequest++;dialerLoading=false;dialerDealsLoaded=false;dialerDeals=[];dialerSelected={};dialerHasMore=false;dialerPage=1;dialerNextCursor=null;dialerError='';dialerMessage='';
      dialerDrawCandidates();
    }
    function dialerReset(){
      if(dialerBusy||dialerMetaLoading)return;
      dialerDefaults=false;dialerPipeline='';dialerStage='';dialerStatusField='';dialerCardStatus='';dialerTagIds=[];dialerTagQuery='';dialerTagsOpen=false;dialerTagVisible=50;dialerLimit=10;dialerPicking=true;
      dialerClearCandidates();dialerFilters();dialerMessage='Параметры сброшены. Очередь и текущий звонок сохранены.';dialerDraw();dialerMetadata();
    }
    function dialerDrawCandidates(){
      var list=dialerElement('rats-dialer-candidates');if(!list)return;list.textContent='';
      if(!dialerDeals.length){var empty=document.createElement('p');empty.className='rats-dialer-empty';empty.textContent=dialerLoading?'Загружаем сделки…':dialerDealsLoaded?(dialerTagIds.length&&dialerHasMore?'В этой части списка совпадений по тегам нет. Нажмите «Следующие сделки».':'По этому фильтру ваши сделки не найдены.'):'Выберите воронку и этап, затем нажмите «Показать сделки».';list.appendChild(empty);}
      dialerDeals.forEach(function(row){
        var label=document.createElement('label');label.className='rats-dialer-candidate';
        var input=document.createElement('input');input.type='checkbox';input.className='rats-dialer-check';input.value=String(row.lead_id);input.disabled=!row.phone;input.setAttribute('data-callable',row.phone?'1':'0');input.checked=!!dialerSelected[row.lead_id];label.appendChild(input);
        var body=document.createElement('span');var name=document.createElement('strong');name.textContent=row.lead_name;body.appendChild(name);
        var detail=document.createElement('small');detail.textContent=row.contact_name+' · '+(row.phone||'Нет телефона');body.appendChild(detail);label.appendChild(body);list.appendChild(label);
      });dialerDraw();
    }
    function dialerLoadDeals(more){
      if(dialerLoading||dialerMetaLoading||!dialerMetaReady)return;var pipeline=dialerElement('rats-dialer-pipeline').value,stage=dialerElement('rats-dialer-stage').value;
      if(!pipeline||!stage){dialerError='Выберите воронку и этап';dialerDraw();return;}
      if(more&&dialerTagIds.length&&!dialerNextCursor){dialerError=DIALER_REASONS.tag_cursor_invalid;dialerDraw();return;}
      var limit=Math.max(1,Math.min(100,parseInt(dialerElement('rats-dialer-limit').value,10)||10)),request=++dialerDealsRequest;
      var tags=dialerTagIds.slice(),cursor=more?dialerNextCursor:null;dialerTagsOpen=false;
      dialerElement('rats-dialer-limit').value=limit;dialerLimit=limit;dialerPipeline=pipeline;dialerStage=stage;dialerPage=more?dialerPage+1:1;dialerLoading=true;dialerError='';dialerMessage='';dialerDraw();
      var query='/dialer/deals?pipeline_id='+encodeURIComponent(pipeline)+'&status_id='+encodeURIComponent(stage)+'&limit='+limit+'&page='+dialerPage;
      if(dialerCardStatus)query+='&card_status_field_id='+encodeURIComponent(dialerStatusField)+'&card_status_value_id='+encodeURIComponent(dialerCardStatus);
      if(tags.length){tags.forEach(function(tag){query+='&tag_ids='+encodeURIComponent(tag);});if(cursor)query+='&cursor='+encodeURIComponent(cursor);}
      dialerApi(query,'GET')
        .then(function(result){if(request!==dialerDealsRequest)return;if(tags.length&&(!Array.isArray(result.tag_ids)||JSON.stringify(result.tag_ids.map(String).sort(function(a,b){return Number(a)-Number(b);}))!==JSON.stringify(tags)||result.tag_match!=='any'))throw{code:'tag_multiselect_unavailable'};if(tags.length&&result.has_more&&typeof result.next_cursor!=='string')throw{code:'tag_cursor_invalid'};dialerNextCursor=result.next_cursor||null;dialerDeals=result.items||[];dialerDealsLoaded=true;dialerHasMore=!!result.has_more;dialerSelected={};dialerLoading=false;dialerDrawCandidates();})
        .catch(function(e){if(request!==dialerDealsRequest)return;if(more)dialerPage--;dialerError=DIALER_REASONS[e.code]||serverError(e);})
        .finally(function(){if(request===dialerDealsRequest){dialerLoading=false;dialerDraw();}});
    }
    function dialerAdd(){
      if(dialerBusy)return;var selections=dialerDeals.filter(function(row){return dialerSelected[row.lead_id]&&row.phone;}).map(function(row){return {lead_id:row.lead_id,contact_id:row.contact_id,phone:row.phone};});
      if(!selections.length)return;dialerBusy=true;dialerError='';dialerDraw();
      var created=dialer&&['draft','running','paused'].indexOf(dialer.state)>=0?Promise.resolve({batch:dialer}):dialerCreate();
      created.then(function(result){dialerApply(result);return dialerApi('/dialer/'+encodeURIComponent(dialer.id)+'/items','POST',{items:selections});})
        .then(function(result){dialerApply(result);dialerSelected={};dialerMessage='Добавлено: '+result.added+(result.duplicates?'. Уже в очереди: '+result.duplicates:'');dialerDrawCandidates();})
        .catch(function(e){dialerError=DIALER_REASONS[e.code]||serverError(e);}).finally(function(){dialerBusy=false;dialerDraw();});
    }
    function dialerCreate(){
      return Promise.resolve().then(function(){return dialerApi('/dialer','POST',{client_request_id:randomId(),delay_seconds:dialerDelayValue()});})
        .then(function(result){if(result.batch&&/^[0-9]+$/.test(dialerDelayDraft)&&Number(dialerDelayDraft)===result.batch.delay_seconds)dialerDelayDirty=false;return result;});
    }
    function dialerNew(){
      if(dialerBusy)return;dialerBusy=true;
      dialerCreate().then(function(result){dialerDelayDirty=false;dialerError='';dialerMessage='';dialerPicking=true;dialerApply(result);})
        .catch(function(e){dialerError=dialerText(e.code)||serverError(e);}).finally(function(){dialerBusy=false;dialerDraw();});
    }
    function dialerControl(action){
      if(dialerBusy)return;
      var delay;
      if(action==='start'||action==='configure'){
        try{delay=dialerDelayValue();}catch(e){dialerError=dialerText(e.code);dialerDraw();return;}
      }
      if(action==='configure'&&(!dialer||['completed','stopped'].indexOf(dialer.state)>=0)){
        dialerDelayDraft=String(delay);dialerDelayDirty=false;dialerDelayLocal=true;dialerError='';dialerMessage='Пауза будет применена к новой очереди';dialerDraw();return;
      }
      if(!dialer)return;dialerBusy=true;dialerControlBusy=true;dialerError='';dialerMessage='';dialerDraw();
      var media=Promise.resolve();
      if(action==='start'){
        media=sipConnect().then(function(){return navigator.mediaDevices.getUserMedia({audio:true,video:false});})
          .then(function(stream){if(localStream)stream.getTracks().forEach(function(track){track.stop();});else localStream=stream;});
      }
      media.then(function(){return dialerApi('/dialer/'+encodeURIComponent(dialer.id)+'/control','POST',Object.assign({action:action,session_id:agentId},delay===undefined?{}:{delay_seconds:delay}));})
        .then(function(result){if(action==='start')dialerPicking=false;if(delay!==undefined)dialerDelayDirty=false;dialerApply(result);}).catch(function(e){dialerError=e.name==='NotAllowedError'?'Разрешите доступ к микрофону':DIALER_REASONS[e.code]||serverError(e);})
        .finally(function(){if((!dialer||dialer.state!=='running'||dialerWait())&&!callId&&!sipSession&&localStream){localStream.getTracks().forEach(function(t){t.stop();});localStream=null;}dialerBusy=false;dialerControlBusy=false;dialerPollAt=0;dialerDraw();});
    }
    function launchPreparedCall(result){
      if(!result.call_id)throw {code:'widget_backend_not_ready'};
      call=result;callId=String(result.call_id);callState=result.state||'queued';mode=result.mode||mode;callingStatus(true);
      if(!result.is_participant&&localStream){localStream.getTracks().forEach(function(t){t.stop();});localStream=null;}
      setStatus(mode==='browser'?'Ожидаем вызов в браузере':'Сначала вызываем телефон менеджера');
      if(refreshTimer)clearInterval(refreshTimer);refreshTimer=setInterval(refreshCall,1800);
      return api('/calls/'+encodeURIComponent(callId)+'/start','POST',{}).then(refreshCall);
    }
    function dialerTick(){
      if(!alive||!principal||dialerBusy)return;
      if(dialerOwner!==dialerIdentity()){
        var changed=!!dialerOwner;dialerOwner=dialerIdentity();dialerKnown=false;dialer=null;dialerDelayDraft='0';dialerDelayDirty=false;dialerDelayLocal=false;dialerWaitUntil=0;dialerError='';dialerSignature='';
        if(changed){dialerMetaRequest++;dialerMetaLoading=false;dialerMetaReady=false;dialerPipelines=[];dialerStatusFields=[];dialerTags=[];dialerTagRevision++;dialerPipeline='';dialerStage='';dialerStatusField='';dialerCardStatus='';dialerTagIds=[];dialerTagQuery='';dialerTagsOpen=false;dialerTagVisible=50;dialerDefaults=true;dialerFilters();}
        dialerClearCandidates();if(changed&&dialerOpen)dialerMetadata();
      }
      if(dialerKnown&&!dialerOpen&&(!dialer||['completed','stopped'].indexOf(dialer.state)>=0))return;
      if(Date.now()<dialerPollAt)return;dialerPollAt=Date.now()+1700;dialerBusy=true;
      dialerApi('/dialer','GET').then(function(result){
        dialerApply(result);
        if(!dialer||dialer.state!=='running'||dialer.session_id!==agentId||busy||requestAmbiguous||!sipRegistered)return;
        if(callId&&dialer.current_call&&dialer.current_call.call_id===callId&&dialer.current_call.state==='queued')return api('/calls/'+encodeURIComponent(callId)+'/start','POST',{}).then(refreshCall);
        if(callId||sipSession||receiveCall)return;
        if(dialerWait())return;
        var current=dialer.current_call;
        if(!current&&!(dialer.counts&&dialer.counts.waiting))return;
        return Promise.resolve(localStream||navigator.mediaDevices.getUserMedia({audio:true,video:false})).then(function(stream){
          localStream=stream;
          return current?{batch:dialer}:dialerApi('/dialer/'+encodeURIComponent(dialer.id)+'/next','POST',{session_id:agentId});
        }).then(function(next){
          dialerApply(next);var prepared=dialer&&dialer.current_call;
          if(prepared&&prepared.state!=='ended'&&prepared.state!=='failed'&&!callId&&!sipSession&&dialer.session_id===agentId){
            requestSelf=true;requestDispatched=true;mediaReadySent=false;errorMessage='';return launchPreparedCall(prepared);
          }
        });
      }).catch(function(e){
        if(e.code==='agent_session_lost')return;
        if(e.status===404){dialerKnown=true;return;} // Server update may precede the widget update.
        dialerError=e.name==='NotAllowedError'?'Разрешите микрофон и нажмите «Продолжить».':DIALER_REASONS[e.code]||serverError(e);
        if(dialer&&dialer.state==='running'&&dialer.session_id===agentId)return dialerApi('/dialer/'+encodeURIComponent(dialer.id)+'/control','POST',{action:'pause'}).then(dialerApply).catch(function(){});
      }).finally(function(){if((!dialer||dialer.state!=='running'||dialerWait())&&!callId&&!sipSession&&!receiveCall&&localStream){localStream.getTracks().forEach(function(t){t.stop();});localStream=null;}dialerBusy=false;dialerDraw();});
    }
    function dialerClick(event){
      var target=event.target.closest('button,input');if(!target)return;
      if(target.classList.contains('rats-dialer-tag-toggle')){
        dialerTagsOpen=!dialerTagsOpen;dialerTagsDraw();
        if(dialerTagsOpen){var search=dialerElement('rats-dialer-tag-search');search.focus({preventScroll:true});search.select();var panel=dialerElement('rats-dialer-tag-panel');if(panel.scrollIntoView)panel.scrollIntoView({block:'start'});}return;
      }
      if(target.hasAttribute('data-tag-remove')){
        dialerSetTag(target.getAttribute('data-tag-remove'),false);
        (dialerElement('rats-dialer-tag-chips').querySelector('button')||dialerElement('rats-dialer-tag-toggle')).focus({preventScroll:true});return;
      }
      if(target.classList.contains('rats-dialer-tag-clear')){dialerTagIds=[];dialerClearCandidates();return;}
      if(target.classList.contains('rats-dialer-tag-more')){dialerTagVisible+=50;dialerTagsDraw();return;}
      if(target.classList.contains('rats-dialer-picker')){dialerPicking=!dialerPicking;dialerDraw();}
      if(target.classList.contains('rats-dialer-load'))dialerLoadDeals(false);
      if(target.classList.contains('rats-dialer-reset'))dialerReset();
      if(target.classList.contains('rats-dialer-more'))dialerLoadDeals(true);
      if(target.classList.contains('rats-dialer-all')){dialerDeals.forEach(function(row){if(row.phone)dialerSelected[row.lead_id]=true;});dialerDrawCandidates();}
      if(target.classList.contains('rats-dialer-check')){if(target.checked)dialerSelected[target.value]=true;else delete dialerSelected[target.value];dialerDraw();}
      if(target.classList.contains('rats-dialer-add'))dialerAdd();
      if(target.classList.contains('rats-dialer-start'))dialerControl('start');
      if(target.classList.contains('rats-dialer-pause'))dialerControl('pause');
      if(target.classList.contains('rats-dialer-stop'))dialerControl('stop');
      if(target.classList.contains('rats-dialer-delay-apply'))dialerControl('configure');
      if(target.classList.contains('rats-dialer-new'))dialerNew();
      if(target.classList.contains('rats-dialer-remove')&&!dialerBusy){dialerBusy=true;dialerApi('/dialer/'+encodeURIComponent(dialer.id)+'/items/'+encodeURIComponent(target.getAttribute('data-item-id')),'DELETE').then(dialerApply).catch(function(e){dialerError=DIALER_REASONS[e.code]||serverError(e);}).finally(function(){dialerBusy=false;dialerSignature='';dialerDraw();});}
    }

    function startCall(card,overridePhone,replay) {
      if(dialer&&dialer.state==='running')return setError(DIALER_REASONS.dialer_operator_reserved);
      if(busy||callId||sipSession)return;
      var selected=element('rats-mode-forward');
      if(selected)mode=selected.checked?'forward':'browser';
      var c=card,phone=normalizePhone(overridePhone||(c&&c.phone));
      if(!principal)return setError('Сначала необходимо подтвердить пользователя amoCRM');
      if(!replay&&(!c||!c.crm_contact_id||!phone))return setError('Выберите контакт с действительным номером');
      if(!replay&&(!manager||managerKey!==context().key))return setError('Подождите определения ответственного');
      var ctx=context();
      var body={phone:phone,crm_contact_id:c.crm_contact_id,mode:mode,
        amo_account:system().subdomain||'',entity_type:ctx.type||'contacts',entity_id:ctx.id||c.crm_contact_id,protocol_version:3,session_id:agentId};
      if(replay){if(!requestBody)return;body=requestBody;mode=body.mode;}
      if(requestBody && JSON.stringify(body)!==JSON.stringify(requestBody))return setError('Повторите предыдущий запрос в исходной карточке, чтобы уточнить его результат');
      try{if(!requestId){requestId=randomId();requestBody=body;requestSelf=manager.operator_id===principal.operator_id;requestDispatched=false;requestAmbiguous=false;}}
      catch(e){return setError(serverError(e));}
      busy=true;errorMessage='';setStatus('Запрашиваем звонок через Мультиком…');
      var isSelf=requestSelf;
      var media=Promise.resolve().then(function(){
        if(mode!=='browser'||!isSelf)return null;
        return sipConnect().then(function(){
          if(!requestDispatched)body.session_id=agentId;
          return navigator.mediaDevices.getUserMedia({audio:true,video:false});
        });
      });
      media.then(function(stream){localStream=stream;mediaReadySent=false;requestDispatched=true;return api('/calls','POST',Object.assign({},body,{client_request_id:requestId}));})
        .then(launchPreparedCall).catch(function(e){
          if(e.name==='NotAllowedError'||e.name==='NotFoundError'||e.name==='NotReadableError')setError('Разрешите микрофон в браузере и проверьте выбранное устройство');
          else setError(serverError(e));
          if(!requestDispatched){requestId=null;requestBody=null;}
          if(!callId&&requestDispatched&&(!e.status||e.status>=500))requestAmbiguous=true;
          if(e.status && e.status<500 && !callId&&!requestAmbiguous){requestId=null;requestBody=null;}
          if(!callId && localStream){localStream.getTracks().forEach(function(t){t.stop();});localStream=null;}
        })
        .then(function(){busy=false;draw();});
    }
    function refreshCall() {
      if(!callId||pollInFlight)return;
      pollInFlight=true;var id=callId;
      api('/calls/'+encodeURIComponent(id),'GET').then(function(result){
        if(callId!==id)return;
        call=result;
        callState=result.state||callState;
        if((result.cancel_requested||hangupRequested) && callState==='reconciliation_required')callState='ending';
        if (!result.cancel_requested && !hangupRequested && callState !== 'ended' && callState !== 'failed') signalMediaReady();
        if(callState==='ended'||callState==='failed'){
          setStatus(callState==='ended'?'Звонок завершён':serverError({code:result.reason})||'Звонок завершился ошибкой');
          callId=null;call=null;hangupRequested=false;requestId=null;requestBody=null;requestDispatched=false;requestAmbiguous=false;mediaReadySent=false;callingStatus(!!sipSession);
          if(sipSession&&receiveCall&&receiveCall.call_id===id)try{sipSession.terminate();}catch(ignore){}
          if(localStream&&!receiveCall){localStream.getTracks().forEach(function(t){t.stop();});localStream=null;}
          if(refreshTimer)clearInterval(refreshTimer);refreshTimer=null;
          managerSynced=0;syncManager(context());
        }else { statusMessage=({ringing_operator:'Вызов менеджера',ringing_customer:'Вызываем клиента',connected:'Разговор с клиентом',ending:'Проверяем завершение звонка в Asterisk'})[callState]||'Ожидаем ответа';draw(); }
      }).catch(function(e){if(e.status===401){principal=null;setError(serverError(e));}})
        .then(function(){pollInFlight=false;draw();});
    }
    function hangup(){
      var id=callId||(receiveCall&&receiveCall.call_id);if(!id)return;
      api('/calls/'+encodeURIComponent(id)+'/hangup','POST',{})
        .then(function(){hangupRequested=true;callState='ending';if(call&&call.call_id===id)call.state='ending';if(receiveCall&&receiveCall.call_id===id)receiveCall.state='ending';setStatus('Проверяем завершение звонка в Asterisk');})
        .catch(function(e){setError(serverError(e));});
      if(sipSession&&receiveCall&&receiveCall.call_id===id)try{sipSession.terminate();}catch(e){}
    }
    function selectMode(next) {
      if(callId||receiveCall||busy||requestId)return setError('Сначала завершите текущий запрос');
      if(next!=='browser'&&next!=='forward')return;
      mode=next;
      try{window.localStorage.setItem('rats.phone.mode',next);}catch(ignore){}
      if(next === 'browser' && !sipRegistered && principal) sipConnect().catch(function () {});
      setStatus(next==='browser'?'Разговор через компьютер и WebRTC':'Первый вызов поступит на закреплённый телефон менеджера');
    }
    function routePhoneClick(data) {
      var phone=normalizePhone(data&&data.value!==undefined?data.value:data);if(!phone)return;
      var ctx=context();if(!ctx.key)return setError('Откройте сохранённую карточку');
      resolveCard(ctx,phone).then(function(c){startCall(c,phone);}).catch(function(){setError('Номер не принадлежит контакту карточки');});
    }
    function click(e) {
      var tags=dialerElement('rats-dialer-tag-field');
      if(dialerTagsOpen&&tags&&!tags.contains(e.target)){dialerTagsOpen=false;dialerTagsDraw();}
      var journalPanel=document.getElementById('rats-journal');
      if(journalPanel&&journalPanel.contains(e.target)){journalClick(e);return;}
      var dialerPanel=document.getElementById('rats-dialer');
      if(dialerPanel&&dialerPanel.contains(e.target)){dialerClick(e);return;}
      var agent=document.getElementById('rats-browser-agent');
      if(agent&&agent.contains(e.target)){
        var action=e.target.closest('button');if(!action)return;
        if(action.classList.contains('rats-agent-toggle')&&phoneSkipClick&&e.detail){phoneSkipClick=false;e.preventDefault();return;}
        if(action.classList.contains('rats-agent-phone')){dialerOpen=false;journalOpen=false;setPhoneExpanded(true,true);dialerDraw();}
        if(action.classList.contains('rats-agent-dialer'))dialerShow();
        if(action.classList.contains('rats-agent-journal'))journalShow();
        if(action.classList.contains('rats-agent-toggle'))setPhoneExpanded(!phoneExpanded,true);
        if(action.classList.contains('rats-agent-ringtone')){
          ringerEnabled=!(ringerEnabled&&ringtoneContext&&ringtoneContext.state==='running');
          try{window.localStorage.setItem('rats.phone.sound',ringerEnabled?'on':'off');}catch(ignore){}
          if(ringerEnabled)unlockRingtone();
          drawAgent();
        }
        if(action.classList.contains('rats-agent-answer')||action.classList.contains('rats-agent-current-answer'))answer();
        if((action.classList.contains('rats-agent-hangup')||action.classList.contains('rats-agent-current-hangup'))&&!receiveCall&&callId){hangup();return;}
        if((action.classList.contains('rats-agent-hangup')||action.classList.contains('rats-agent-current-hangup'))&&receiveCall){
          receiveCall.cancel_requested=true;receiveCall.state='ending';drawAgent();
          api('/calls/'+encodeURIComponent(receiveCall.call_id)+'/hangup','POST',{}).catch(function(e){agentStatus=serverError(e);drawAgent();});
          if(sipSession)try{sipSession.terminate();}catch(ignore){}
        }
        if(action.classList.contains('rats-agent-audio')||action.classList.contains('rats-agent-current-audio'))playRemoteAudio();
        if(action.classList.contains('rats-agent-sound-test')&&!receiveCall)unlockRingtone(true);
        if(action.classList.contains('rats-agent-availability')){
          api('/agent/availability','POST',{status:principal.status==='break'?'free':'break'}).then(function(res){
            principal.status=res.status;drawAgent();syncManager(context());
          }).catch(function(e){agentStatus=serverError(e);drawAgent();});
        }
        return;
      }
      var r=document.getElementById(ROOT);if(!r||!r.contains(e.target))return;
      var t=e.target.closest&&e.target.closest('button,input');if(!t)return;
      if(t.classList.contains('rats-open-dialer')){e.preventDefault();dialerShow();}
      if(t.classList.contains('rats-open-phone')){e.preventDefault();setPhoneExpanded(true,true);}
      if(t.classList.contains('rats-start')){e.preventDefault();startCall(cardCache[context().key]);}
      if(t.classList.contains('rats-retry')&&requestBody){e.preventDefault();startCall({crm_contact_id:requestBody.crm_contact_id,phone:requestBody.phone},null,true);}
      if(t.classList.contains('rats-hangup')){e.preventDefault();hangup();}
      if(t.classList.contains('rats-answer')){e.preventDefault();answer();}
      if(t.classList.contains('rats-audio')){e.preventDefault();playRemoteAudio();}
      if(t.classList.contains('rats-refresh')){e.preventDefault();delete cardCache[context().key];syncCard(true);}
    }
    function changeMode(e){
      if(e.target.classList.contains('rats-dialer-tag-check')){dialerSetTag(e.target.value,e.target.checked);return;}
      if(e.target.classList.contains('rats-dialer-status-field')||e.target.classList.contains('rats-dialer-card-status')){
        if(e.target.classList.contains('rats-dialer-status-field')){dialerStatusField=e.target.value;dialerCardStatus='';dialerCardStatuses();}else dialerCardStatus=e.target.value;
        dialerClearCandidates();return;
      }
      if(e.target.classList.contains('rats-dialer-pipeline')||e.target.classList.contains('rats-dialer-stage')||e.target.classList.contains('rats-dialer-limit')){if(e.target.classList.contains('rats-dialer-pipeline')){dialerPipeline=e.target.value;dialerStage='';dialerStages(true);}else if(e.target.classList.contains('rats-dialer-stage'))dialerStage=e.target.value;else dialerLimit=Math.max(1,Math.min(100,parseInt(e.target.value,10)||10));dialerClearCandidates();return;}
      var root=document.getElementById(ROOT);
      if(!root||!root.contains(e.target))return;
      if(e.target.classList.contains('rats-mode-browser'))selectMode('browser');
      if(e.target.classList.contains('rats-mode-forward'))selectMode('forward');
    }
    function template() {
      return '<section id="'+ROOT+'" class="rats-widget" role="region" aria-label="Телефония RATS">' +
        '<header class="rats-head"><div class="rats-mark">'+BRAND_ICON+'<span>RATS <small>ATS</small></span></div><div class="rats-head-sub">Телефония</div></header>' +
        '<div class="rats-section"><div class="rats-label">Клиент</div><div class="rats-name">Контакт не выбран</div><div class="rats-phone">—</div></div>' +
        '<div class="rats-section rats-user-block" hidden><div class="rats-label">Ответственный менеджер</div><div class="rats-user"></div><div class="rats-label rats-label-small">Телефон переадресации</div><div class="rats-forward">—</div><p class="rats-hint rats-manager-status"></p></div>' +
        '<div class="rats-section"><div class="rats-label">Куда подключить менеджера?</div><label class="rats-radio"><input type="radio" name="rats-mode" class="rats-mode-browser" checked> В браузере amoCRM</label>' +
        '<label class="rats-radio"><input type="radio" name="rats-mode" class="rats-mode-forward"> На телефон ответственного</label>' +
        '<p class="rats-hint rats-microphone">Первый вызов поступит в браузер ответственного из карточки.</p></div>' +
        '<div class="rats-section rats-agent-host"><div class="rats-label">Мой браузерный телефон</div><div class="rats-phone-status"></div><button type="button" class="rats-open-phone rats-text">Открыть телефон</button></div>' +
        '<div class="rats-actions">' +
        '<button class="rats-start rats-primary" type="button" disabled>Позвонить клиенту</button>' +
        '<button class="rats-open-dialer rats-text" type="button">Обзвон по списку</button>' +
        '<button class="rats-hangup rats-danger" type="button" disabled>Завершить разговор</button>' +
        '<button class="rats-retry rats-text" type="button" hidden>Продолжить предыдущий звонок</button>' +
        '<button class="rats-refresh rats-text" type="button">Обновить контакт</button></div>' +
        '<div class="rats-call"><span class="rats-call-state">Нет разговора</span><small class="rats-call-id"></small></div>' +
        '<p class="rats-active-client rats-hint" hidden></p>' +
        '<div class="rats-status" role="status" aria-live="polite"></div><div class="rats-footer">RATS '+VERSION+'</div></section>';
    }
    function loadStyles() {
      var s=settings(),path=String(s.path||(self.params&&self.params.path)||'').replace(/\/+$/,'');
      if(!path&&s.widget_code)path='/widgets/'+encodeURIComponent(String(s.widget_code));
      if(!path)return;
      var href=path+'/style.css?v='+VERSION;
      if(document.querySelector('link[data-rats-style="'+href+'"]'))return;
      Array.prototype.forEach.call(document.querySelectorAll('link[data-rats-style]'),function(old){old.remove();});
      var link=document.createElement('link');link.rel='stylesheet';link.href=href;link.setAttribute('data-rats-style',href);document.head.appendChild(link);
    }
    function watchPhone(){
      if(agentObserver||!window.MutationObserver||!document.body)return;
      agentObserver=new MutationObserver(function(){
        if(!alive)return;
        if(!document.getElementById('rats-browser-agent'))drawAgent();
        if(dialerOpen&&!document.getElementById('rats-dialer'))dialerEnsure();
        if(journalOpen&&!document.getElementById('rats-journal'))journalEnsure();
        if(remoteAudio&&!remoteAudio.isConnected){ensureAudio();if(sipSession)playRemoteAudio();}
      });
      agentObserver.observe(document.documentElement,{childList:true,subtree:true});
    }
    self.callbacks={
      render:function(){alive=true;cardMounted=false;loadStyles();if(areaType(system().area)&&typeof self.render_template==='function'){
        try{document.querySelectorAll('#'+ROOT).forEach(function(node){node.remove();});self.render_template({caption:{class_name:'rats-widget-caption'},body:'',render:template()});cardMounted=true;draw();}
        catch(e){console.warn('RATS render error',e);}
      }return true;},
      init:function(){alive=true;
        drawAgent();watchPhone();
        if(!phoneActionRegistered&&typeof self.add_action==='function'){
          try{self.add_action('phone',routePhoneClick);phoneActionRegistered=true;}catch(e){console.warn('RATS phone action',e);}
        }
        if(!timer)timer=setInterval(function(){if(cardMounted&&document.getElementById(ROOT))syncCard(false);agentTick();dialerTick();journalTick();drawAgent();},1700);
        if(!wired){document.addEventListener('click',navigateCard,true);document.addEventListener('click',click,false);document.addEventListener('change',changeMode,false);document.addEventListener('input',dialerInput,false);
          document.addEventListener('pointerdown',phonePointerDown,false);document.addEventListener('pointermove',phonePointerMove,false);
          document.addEventListener('pointerup',phonePointerEnd,false);document.addEventListener('pointercancel',phonePointerEnd,false);document.addEventListener('lostpointercapture',phonePointerEnd,false);
          document.addEventListener('keydown',phonePositionKey,false);document.addEventListener('keydown',dialerTagKey,false);window.addEventListener('resize',phoneViewportChanged);
          document.addEventListener('pointerdown',unlockOnGesture,true);document.addEventListener('keydown',unlockOnGesture,true);wired=true;}
        autoIdentify();
        setTimeout(function(){syncCard(false);draw();},0);
        return true;},
      bind_actions:function(){draw();return true;},
      settings:function(){return true;},onSave:function(){return true;},
      // amoCRM destroys card views during navigation. The receiving phone belongs
      // to the signed-in manager's page and continues through those transitions.
      destroy:function(){cardMounted=false;lastCardKey='';managerKey='';cardCache={};managerRequest++;managerPending=false;managerPendingKey='';cardRequest++;pendingCard=false;pendingCardKey='';drawAgent();return true;}
    };
    window.addEventListener('pagehide',function(){
      alive=false;connectionEpoch++;connectingPromise=null;heartbeatInFlight=false;
      journalReset();
      if(agentObserver){agentObserver.disconnect();agentObserver=null;}
      finishPhoneDrag(true);
      if(phoneSizeObserver){phoneSizeObserver.disconnect();phoneSizeObserver=null;}phoneObservedPanel=null;
      stopRingtone();
      if(ringtoneContext&&ringtoneContext.state==='running')ringtoneContext.suspend().catch(function(){});
      drawAgent();
      if(timer)clearInterval(timer);
      if(refreshTimer)clearInterval(refreshTimer);
      timer=null;refreshTimer=null;
      if(receiveCall&&receiveCall.operator_call_token){
        // A narrowly scoped participant capability; closing an initiator's page
        // must never disconnect a conversation taking place in someone else's browser.
        var payload=JSON.stringify({call_id:receiveCall.call_id,session_id:agentId,token:receiveCall.operator_call_token});
        var url=baseUrl()+'/api/v1/amo/widget/v2/agent/disconnect';
        try{if(!navigator.sendBeacon||!navigator.sendBeacon(url,new Blob([payload],{type:'text/plain'})))
          fetch(url,{method:'POST',body:payload,keepalive:true,credentials:'omit',headers:{'Content-Type':'text/plain'}}).catch(function(){});
        }catch(ignore){}
      }
      if(sipUA){var leaving=sipUA;sipUA=null;try{leaving.stop();}catch(ignore){}}
      sipRegistered=false;agentLease=false;
      if(localStream)localStream.getTracks().forEach(function(t){t.stop();});
    });
    window.addEventListener('pageshow',function(event){
      if(!event.persisted)return;
      alive=true;sipUA=null;sipSession=null;receiveCall=null;localStream=null;incomingAutoAnswer=false;notifiedCallId=null;phoneExpanded=preferredExpanded;
      sipRegistered=false;agentLease=false;mediaReadySent=false;mediaConnection=null;
      nextIdentityAt=0;identityInFlight=false;drawAgent();watchPhone();
      if(!timer)timer=setInterval(function(){if(cardMounted&&document.getElementById(ROOT))syncCard(false);agentTick();dialerTick();journalTick();drawAgent();},1700);
      if(callId&&!refreshTimer)refreshTimer=setInterval(refreshCall,1800);
      autoIdentify();
    });
    return this;
  };
});
