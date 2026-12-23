from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import UUID, uuid4

import jwt
import pytest
from sqlalchemy import func, select
from test_mobile_callback import callback as callback_fixture
from test_widget_protocol import SECRET
from test_widget_protocol import browser_agent as browser_agent_fixture
from test_widget_protocol import widget as widget_fixture

from ats.adapters import AmoCRM, Rejected, Retryable
from ats.config import settings
from ats.models import (
    Attempt,
    CallerNumber,
    Campaign,
    Operator,
    OperatorDevice,
    Tenant,
    WidgetCall,
    WidgetDialer,
    now,
)
from ats.services import finish_attempt, schedule_one
from ats.workers import Worker

callback, widget, browser_agent = callback_fixture, widget_fixture, browser_agent_fixture
BASE = '/api/v1/amo/widget/v2/dialer'
CALLS = '/api/v1/amo/widget/v2/calls'


@pytest.fixture
def dialer(widget, browser_agent, monkeypatch, factory):
    owner = widget['claims']['user_id']
    contacts = {1000+i: {'id': 1000+i, 'name': f'Contact {i}', 'responsible_user_id': owner,
        'custom_fields_values': [{'field_code': 'PHONE', 'values': [{'value': f'+79990001{i:03d}'}]}]}
        for i in range(1, 13)}
    leads = {2000+i: {'id': 2000+i, 'name': f'Deal {i}', 'responsible_user_id': owner,
        'pipeline_id': 10 if i <= 5 else 20, 'status_id': 11 if i <= 5 else 21,
        '_embedded': {'contacts': [{'id': 1000+i, 'is_main': True}]}} for i in range(1, 13)}
    data = {'contacts': contacts, 'leads': leads, 'reads': [], 'barrier': None, 'error': None, 'ignore_filters': False,
            'on_lead_read': None, 'card_fields': [], 'field_page_size': 250,
            'tags': [], 'tag_page_size': 250, 'lead_page_size': None, 'pipelines': [{'id': pid, 'name': f'Pipeline {pid}',
                '_embedded': {'statuses': [{'id': pid+1, 'name': f'Stage {pid+1}'}]}} for pid in (10, 20)]}

    class CRM(AmoCRM):
        def __init__(self, config):
            pass

        def read(self, path, params=None):
            data['reads'].append((path, params))
            if data['error']:
                raise data['error']
            if path == '/api/v4/leads/pipelines':
                return {'_embedded': {'pipelines': data['pipelines']}}
            if path == '/api/v4/leads/tags':
                if params and 'filter[id][0]' in params:
                    selected = {value for key, value in params.items() if key.startswith('filter[id]')}
                    return {'_embedded': {'tags': [row for row in data['tags'] if row['id'] in selected]}}
                offset = (int(params['page'])-1)*data['tag_page_size']
                rows = data['tags'][offset:offset+data['tag_page_size']]
                return {'_embedded': {'tags': rows}, '_links': {'next': {'href': 'https://untrusted.invalid/tags'}}
                        if len(data['tags']) > offset+data['tag_page_size'] else {}}
            if path == '/api/v4/leads/custom_fields':
                offset = (int(params['page'])-1)*data['field_page_size']
                fields = data['card_fields'][offset:offset+data['field_page_size']]
                return {'_embedded': {'custom_fields': fields},
                        '_links': {'next': {'href': 'https://untrusted.invalid/next'}}
                        if len(data['card_fields']) > offset+data['field_page_size'] else {}}
            if path.startswith('/api/v4/leads/custom_fields/'):
                for field in data['card_fields']:
                    if field['id'] == int(path.rsplit('/', 1)[-1]):
                        return field
                raise Rejected('crm_read_http_404')
            if path in ('/api/v4/leads', '/api/v4/contacts'):
                source = leads if path.endswith('leads') else contacts
                ids = {int(value) for key, value in (params or {}).items() if key.startswith('filter[id]')}
                rows = [row for key, row in source.items() if not ids or key in ids]
                if path.endswith('leads') and params and 'filter[statuses][0][pipeline_id]' in params and not data['ignore_filters']:
                    rows = [row for row in rows if row['pipeline_id'] == params['filter[statuses][0][pipeline_id]']
                            and row['status_id'] == params['filter[statuses][0][status_id]']
                            and row['responsible_user_id'] == params['filter[responsible_user_id][0]']]
                    for key, value in params.items():
                        if key.startswith('filter[custom_fields_values]'):
                            field_id = int(key.split('[')[2].rstrip(']'))
                            rows = [row for row in rows if any(field.get('field_id') == field_id
                                and any(item.get('enum_id') == value for item in field.get('values') or [])
                                for field in row.get('custom_fields_values') or [])]
                if path.endswith('leads') and params and 'filter[statuses][0][pipeline_id]' in params:
                    rows.sort(key=lambda row: row['id'], reverse=params.get('order[id]') == 'desc')
                    size = data['lead_page_size'] or int(params['limit'])
                    offset = (int(params.get('page', 1))-1)*size
                    has_more = len(rows) > offset+size
                    return {'_embedded': {'leads': rows[offset:offset+size]},
                            '_links': {'next': {'href': '/api/v4/leads?page=2'}} if has_more else {}}
                return {'_embedded': {path.rsplit('/', 1)[-1]: rows}}
            if path.startswith('/api/v4/users/'):
                return {'id': owner, 'name': 'My manager'}
            ident = int(path.rsplit('/', 1)[-1])
            source = leads if '/leads/' in path else contacts
            if ident not in source:
                raise Rejected('crm_read_http_404')
            if data['barrier'] and '/leads/' in path:
                data['barrier'].wait(timeout=10)
            if data['on_lead_read'] and '/leads/' in path:
                data['on_lead_read']()
            return source[ident]

        def close(self):
            pass

    monkeypatch.setattr('ats.api_widget.AmoCRM', CRM)
    monkeypatch.setattr('ats.widget_bulk.AmoCRM', CRM)
    monkeypatch.setenv('ATS_TEST_DESTINATIONS', ','.join(f'+79990001{i:03d}' for i in range(15)))
    settings.cache_clear()
    with factory.begin() as db:
        db.get(Tenant, widget['tenant_id']).max_channels = 1
        for number in db.scalars(select(CallerNumber)):
            number.cooldown_seconds = 0
    return {**widget, **data, 'data': data, 'agent': browser_agent}


def request(dialer, method, path='', body=None, expected=200):
    response = getattr(dialer['client'], method)(BASE+path, headers=dialer['headers'], **({'json': body} if body is not None else {}))
    assert response.status_code == expected, response.text
    return response.json()


def selection(dialer, index):
    return {'lead_id': 2000+index, 'contact_id': 1000+index, 'phone': f'+79990001{index:03d}'}


def batch(dialer, indexes=(1, 2, 3), start=False):
    created = request(dialer, 'post', body={'client_request_id': str(uuid4())})['batch']
    result = request(dialer, 'post', f"/{created['id']}/items", {'items': [selection(dialer, index) for index in indexes]})['batch']
    if start:
        result = request(dialer, 'post', f"/{result['id']}/control", {'action': 'start', 'session_id': dialer['agent']})['batch']
    return result


def advance(dialer, current):
    return request(dialer, 'post', f"/{current['id']}/next", {'session_id': dialer['agent']})['batch']


def finish(dialer, factory, call, success=True):
    response = dialer['client'].post(CALLS+f"/{call['call_id']}/start", headers=dialer['headers'])
    assert response.status_code == 202, response.text
    Worker(factory).schedule()
    with factory.begin() as db:
        attempt = db.scalar(select(Attempt).where(Attempt.status == 'prepared'))
        assert attempt is not None
        finish_attempt(db, attempt, 'completed' if success else 'failed', '' if success else 'no_answer')


def configure_delay(dialer, current, seconds):
    return request(dialer, 'post', f"/{current['id']}/control", {'action': 'configure', 'delay_seconds': seconds})['batch']


def test_new_queue_retains_its_delay_and_start_can_explicitly_change_it(dialer):
    body = {'client_request_id': str(uuid4()), 'delay_seconds': 3600}
    current = request(dialer, 'post', body=body)['batch']
    assert current['delay_seconds'] == 3600
    assert request(dialer, 'post', body={**body, 'delay_seconds': 10})['batch']['delay_seconds'] == 3600
    request(dialer, 'post', f"/{current['id']}/items", {'items': [selection(dialer, 1)]})
    current = request(dialer, 'post', f"/{current['id']}/control",
                      {'action': 'start', 'session_id': dialer['agent'], 'delay_seconds': 15})['batch']
    assert current['delay_seconds'] == 15 and advance(dialer, current)['current_call']


@pytest.mark.parametrize('success', [True, False])
def test_delay_starts_at_call_end_and_is_enforced_across_polling_and_resume(dialer, factory, monkeypatch, success):
    current = configure_delay(dialer, batch(dialer, start=True), 30)
    current = advance(dialer, current)
    first = current['current_call']
    assert first and current['wait_seconds'] == 0  # No delay before the first call.
    assert configure_delay(dialer, current, 30)['current_call']['call_id'] == first['call_id']
    finish(dialer, factory, first, success=success)
    with factory() as db:
        ended = db.scalar(select(Attempt.ended_at))
    monkeypatch.setattr('ats.widget_bulk.now', lambda: ended + timedelta(seconds=4))
    for _ in range(2):
        restored = request(dialer, 'get')['batch']
        assert restored['delay_seconds'] == 30 and restored['wait_seconds'] == 26
        current = advance(dialer, restored)
        assert current['current_call'] is None and current['counts']['waiting'] == 2
    assert current['next_call_at'] == (ended + timedelta(seconds=30)).isoformat()
    request(dialer, 'post', f"/{current['id']}/control", {'action': 'pause'})
    current = request(dialer, 'post', f"/{current['id']}/control", {'action': 'start', 'session_id': dialer['agent']})['batch']
    assert advance(dialer, current)['current_call'] is None
    monkeypatch.setattr('ats.widget_bulk.now', lambda: ended + timedelta(seconds=30))
    current = advance(dialer, current)
    assert current['current_call']['context']['phone'] == selection(dialer, 2)['phone']
    assert advance(dialer, current)['current_call']['call_id'] == current['current_call']['call_id']
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(WidgetCall)) == 2


def test_delay_can_be_changed_or_disabled_during_the_wait(dialer, factory, monkeypatch):
    current = configure_delay(dialer, batch(dialer, start=True), 30)
    current = advance(dialer, current)
    finish(dialer, factory, current['current_call'])
    with factory() as db:
        ended = db.scalar(select(Attempt.ended_at))
    monkeypatch.setattr('ats.widget_bulk.now', lambda: ended + timedelta(seconds=10))
    assert configure_delay(dialer, current, 60)['wait_seconds'] == 50
    assert advance(dialer, current)['current_call'] is None
    assert configure_delay(dialer, current, 15)['wait_seconds'] == 5
    assert configure_delay(dialer, current, 0)['wait_seconds'] == 0
    assert advance(dialer, current)['current_call']['context']['phone'] == selection(dialer, 2)['phone']


def test_delay_is_rechecked_after_crm_read_before_call_is_claimed(dialer, factory):
    current = advance(dialer, batch(dialer, start=True))
    finish(dialer, factory, current['current_call'])
    def change_delay():
        dialer['data']['on_lead_read'] = None
        configure_delay(dialer, current, 60)
    dialer['data']['on_lead_read'] = change_delay
    current = advance(dialer, current)
    assert current['state'] == 'running' and current['current_call'] is None
    assert current['wait_seconds'] > 0 and current['counts']['waiting'] == 2
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(WidgetCall)) == 1


@pytest.mark.parametrize('value', [-1, 3601, 1.5, '30', True])
def test_delay_rejects_invalid_values_without_changing_the_queue(dialer, value):
    current = batch(dialer)
    request(dialer, 'post', f"/{current['id']}/control", {'action': 'configure', 'delay_seconds': value}, expected=422)
    assert request(dialer, 'get')['batch']['delay_seconds'] == 0


def test_own_deals_filter_is_enforced_even_if_crm_returns_other_users_or_pipelines(dialer):
    dialer['leads'][2001]['responsible_user_id'] = 9999
    dialer['data']['ignore_filters'] = True
    result = request(dialer, 'get', '/deals?pipeline_id=10&status_id=11&limit=100')
    assert [row['lead_id'] for row in result['items']] == [2005, 2004, 2003, 2002]
    query = next(params for path, params in dialer['reads'] if path == '/api/v4/leads')
    assert query['filter[responsible_user_id][0]'] == dialer['claims']['user_id']
    assert request(dialer, 'get', '/pipelines')['pipelines'][1]['statuses'][0]['id'] == 21


def test_mixed_pipelines_keep_selection_order_and_duplicate_contacts_are_not_dialed_twice(dialer, factory):
    current = batch(dialer, (6, 2, 9, 1))
    assert [row['lead_id'] for row in current['items']] == [2006, 2002, 2009, 2001]
    result = request(dialer, 'post', f"/{current['id']}/items", {'items': [selection(dialer, 2), selection(dialer, 3)]})
    assert result['added'] == 1 and result['duplicates'] == 1
    assert len(result['batch']['items']) == 5
    assert result['batch']['items'][0]['contact_url'] == 'https://omkr.amocrm.ru/contacts/detail/1006'
    with factory() as db:
        assert not db.scalar(select(WidgetCall))


def test_ten_sequential_calls_advance_only_after_terminal_results(dialer, factory):
    current = batch(dialer, tuple(range(1, 11)), start=True)
    seen = []
    for index in range(1, 11):
        current = advance(dialer, current)
        call = current['current_call']
        assert call['context']['phone'] == selection(dialer, index)['phone']
        seen.append(call['call_id'])
        duplicate = advance(dialer, current)
        assert duplicate['current_call']['call_id'] == call['call_id']
        assert sum(row['state'] == 'active' for row in duplicate['items']) == 1
        finish(dialer, factory, call, success=index % 2 == 0)
    result = request(dialer, 'get')['batch']
    assert result['state'] == 'completed' and len(set(seen)) == 10
    assert result['counts']['completed'] == 5 and result['counts']['failed'] == 5
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(WidgetCall)) == 10
        assert db.scalar(select(func.count()).select_from(Attempt)) == 10


def test_parallel_next_requests_share_one_widget_call(dialer, factory):
    current = batch(dialer, start=True)
    dialer['data']['barrier'] = Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: advance(dialer, current), range(2)))
    assert results[0]['current_call']['call_id'] == results[1]['current_call']['call_id']
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(WidgetCall)) == 1


def test_dynamic_add_remove_and_pause_preserve_the_current_conversation(dialer, factory):
    current = batch(dialer, (1, 2), start=True)
    current = advance(dialer, current)
    call_id = current['current_call']['call_id']
    current = request(dialer, 'delete', f"/{current['id']}/items/{current['items'][1]['id']}")['batch']
    current = request(dialer, 'post', f"/{current['id']}/items", {'items': [selection(dialer, 6)]})['batch']
    paused = request(dialer, 'post', f"/{current['id']}/control", {'action': 'pause'})['batch']
    assert paused['current_call']['call_id'] == call_id and paused['counts']['waiting'] == 1
    assert advance(dialer, paused)['current_call']['call_id'] == call_id
    with factory() as db:
        assert not db.get(WidgetCall, UUID(call_id)).cancel_requested


@pytest.mark.parametrize('change,reason', [('owner', 'dialer_responsible_changed'), ('phone', 'contact_phone_mismatch'), ('deleted', 'crm_card_unavailable')])
def test_live_crm_changes_skip_the_affected_contact_without_calling_it(dialer, change, reason):
    current = batch(dialer, (1, 2), start=True)
    if change == 'owner':
        dialer['leads'][2001]['responsible_user_id'] = 8888
    elif change == 'phone':
        dialer['contacts'][1001]['custom_fields_values'][0]['values'][0]['value'] = '+79990001012'
    else:
        del dialer['leads'][2001]
    current = advance(dialer, current)
    assert current['items'][0]['state'] == 'skipped' and current['items'][0]['reason'] == reason
    assert current['current_call'] is None
    assert advance(dialer, current)['current_call']['context']['phone'] == '+79990001002'


def test_crm_outage_pauses_the_queue_instead_of_skipping_all_contacts(dialer, factory):
    current = batch(dialer, start=True)
    dialer['data']['error'] = Retryable('crm_read_unavailable')
    current = advance(dialer, current)
    assert current['state'] == 'paused' and current['reason'] == 'crm_read_failed'
    assert current['counts']['waiting'] == 3
    with factory() as db:
        assert not db.scalar(select(WidgetCall))


def test_running_queue_blocks_manual_parallel_calls(dialer):
    batch(dialer, start=True)
    response = dialer['client'].post(CALLS, headers=dialer['headers'], json={
        'phone': '+79990001012', 'crm_contact_id': 1012, 'entity_type': 'leads', 'entity_id': 2012,
        'mode': 'browser', 'client_request_id': str(uuid4()), 'protocol_version': 3, 'session_id': dialer['agent']})
    assert response.status_code == 409 and response.json()['error'] == 'dialer_operator_reserved'


def test_expired_browser_pauses_queue_and_a_new_tab_must_explicitly_resume(dialer, factory):
    current = batch(dialer, start=True)
    with factory.begin() as db:
        db.scalar(select(OperatorDevice)).agent_expires_at = now() - timedelta(seconds=1)
    current = request(dialer, 'get')['batch']
    assert current['state'] == 'paused' and current['reason'] == 'responsible_browser_offline'
    new_session = str(uuid4())
    for name, extra in [('lease', {}), ('heartbeat', {'registered': True})]:
        response = dialer['client'].post('/api/v1/amo/widget/v2/agent/'+name,
            json={'session_id': new_session, **extra}, headers=dialer['headers'])
        assert response.status_code == 200, response.text
    dialer['agent'] = new_session
    current = request(dialer, 'post', f"/{current['id']}/control", {'action': 'start', 'session_id': new_session})['batch']
    assert advance(dialer, current)['current_call']['call_id']


def test_queue_and_selection_cannot_be_accessed_by_another_signed_manager(dialer):
    current = batch(dialer)
    other = {**dialer['headers'], 'Origin': 'https://other.amocrm.ru'}
    response = dialer['client'].get(BASE, headers=other)
    assert response.status_code == 403
    dialer['leads'][2006]['responsible_user_id'] = 9999
    request(dialer, 'post', f"/{current['id']}/items", {'items': [selection(dialer, 6)]}, expected=403)
    unknown = {**dialer['claims'], 'user_id': 9999}
    response = dialer['client'].get(BASE, headers={**dialer['headers'], 'X-Auth-Token': jwt.encode(unknown, SECRET, algorithm='HS256')})
    assert response.status_code == 409


def test_scheduler_respects_the_running_dialer_reservation(dialer, factory, monkeypatch):
    batch(dialer, start=True)
    monkeypatch.setenv('ATS_MEDIA_ENABLED', 'true')
    settings.cache_clear()
    with factory.begin() as db:
        db.get(Operator, dialer['operator_id']).connection_method = 'sip'
        campaign = db.get(Campaign, dialer['campaign_id'])
        campaign.status, campaign.mode = 'running', 'operator'
        assert not schedule_one(db, dialer['tenant_id'])
        assert not db.scalar(select(Attempt))


def test_stop_keeps_results_and_cancels_only_waiting_items(dialer):
    current = batch(dialer, start=True)
    current = advance(dialer, current)
    stopped = request(dialer, 'post', f"/{current['id']}/control", {'action': 'stop'})['batch']
    assert stopped['state'] == 'stopped' and stopped['counts']['skipped'] == 2
    assert stopped['current_call']['call_id'] == current['current_call']['call_id']


def test_removing_and_readding_a_waiting_contact_moves_it_to_the_end(dialer):
    current = batch(dialer, (1, 2, 3))
    request(dialer, 'delete', f"/{current['id']}/items/{current['items'][0]['id']}")
    current = request(dialer, 'post', f"/{current['id']}/items", {'items': [selection(dialer, 1)]})['batch']
    assert [row['contact_id'] for row in current['items']] == [1002, 1003, 1001]
    assert current['counts']['waiting'] == 3


def test_browser_remove_route_has_a_valid_signed_widget_cors_preflight(dialer):
    current = batch(dialer)
    response = dialer['client'].options(BASE+f"/{current['id']}/items/{current['items'][0]['id']}", headers={
        'Origin': 'https://omkr.amocrm.ru', 'Access-Control-Request-Method': 'DELETE',
        'Access-Control-Request-Headers': 'X-Auth-Token'})
    assert response.status_code == 200 and 'DELETE' in response.headers['access-control-allow-methods']


def test_another_mapped_manager_cannot_read_or_mutate_this_queue(dialer, factory):
    from ats.connections import save_provider_config
    from ats.models import User

    current = batch(dialer)
    with factory.begin() as db:
        user = User(tenant_id=dialer['tenant_id'], login='different-manager', role='operator', password_hash='fixture')
        db.add(user)
        db.flush()
        db.add(Operator(tenant_id=user.tenant_id, user_id=user.id, name='Other manager', extension='705', status='free'))
        db.flush()
        save_provider_config(db, user.tenant_id, {'amocrm': {'operator_user_map': {'704': 7654321, '705': 9999}}})
    headers = {**dialer['headers'], 'X-Auth-Token': jwt.encode({**dialer['claims'], 'user_id': 9999}, SECRET, algorithm='HS256')}
    response = dialer['client'].get(BASE, headers=headers)
    assert response.status_code == 200 and response.json()['batch'] is None
    for path, body in [(f"/{current['id']}/control", {'action': 'stop'}),
                       (f"/{current['id']}/control", {'action': 'configure', 'delay_seconds': 30}),
                       (f"/{current['id']}/next", {'session_id': dialer['agent']}),
                       (f"/{current['id']}/items", {'items': [selection(dialer, 6)]})]:
        assert dialer['client'].post(BASE+path, headers=headers, json=body).status_code == 404
    assert dialer['client'].delete(BASE+f"/{current['id']}/items/{current['items'][0]['id']}", headers=headers).status_code == 404


def test_reconciliation_required_never_advances_to_the_next_contact(dialer, factory):
    current = batch(dialer, start=True)
    current = advance(dialer, current)
    dialer['client'].post(CALLS+f"/{current['current_call']['call_id']}/start", headers=dialer['headers'])
    Worker(factory).schedule()
    with factory.begin() as db:
        attempt = db.scalar(select(Attempt))
        attempt.status, attempt.reason = 'unknown', 'callback_evidence_missing'
    current = advance(dialer, current)
    assert current['state'] == 'paused' and current['reason'] == 'reconciliation_required'
    assert current['counts']['active'] == 1 and current['counts']['waiting'] == 2
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(WidgetCall)) == 1


def test_current_draft_call_is_rejected_if_responsible_changes_before_activation(dialer):
    current = advance(dialer, batch(dialer, start=True))
    dialer['leads'][2001]['responsible_user_id'] = 9999
    response = dialer['client'].post(CALLS+f"/{current['current_call']['call_id']}/start", headers=dialer['headers'])
    assert response.status_code == 409
    current = request(dialer, 'get')['batch']
    assert current['items'][0]['state'] == 'failed' and current['items'][0]['reason'] == 'responsible_changed'
    assert advance(dialer, current)['current_call']['context']['phone'] == '+79990001002'


def test_queue_restores_from_server_state_without_creating_another_call(dialer, factory):
    current = advance(dialer, batch(dialer, start=True))
    restored = request(dialer, 'get')['batch']
    assert restored['id'] == current['id'] and restored['current_call']['call_id'] == current['current_call']['call_id']
    retry = request(dialer, 'post', body={'client_request_id': str(uuid4())})['batch']
    assert retry['id'] == current['id']
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(WidgetDialer)) == 1
        assert db.scalar(select(func.count()).select_from(WidgetCall)) == 1


def test_hangup_after_a_successful_conversation_counts_as_completed(dialer, factory):
    current = advance(dialer, batch(dialer, (1, 2), start=True))
    call = current['current_call']
    finish(dialer, factory, call, success=True)
    with factory.begin() as db:
        db.get(WidgetCall, UUID(call['call_id'])).cancel_requested = True
    current = advance(dialer, current)
    assert current['items'][0]['state'] == 'completed' and not current['items'][0]['reason']
    assert current['current_call']['call_id'] != call['call_id']


def test_another_online_tab_cannot_steal_a_running_queue(dialer, factory):
    from ats.webrtc import save_device

    current = batch(dialer, start=True)
    with factory.begin() as db:
        endpoint = 'ats-web-' + uuid4().hex
        save_device(db, db.get(Operator, dialer['operator_id']), endpoint, endpoint, 'x'*48, slot=1)
    other = str(uuid4())
    for name, extra in [('lease', {}), ('heartbeat', {'registered': True})]:
        response = dialer['client'].post('/api/v1/amo/widget/v2/agent/'+name,
            json={'session_id': other, **extra}, headers=dialer['headers'])
        assert response.status_code == 200, response.text
    for path, body in [('control', {'action': 'start', 'session_id': other}), ('next', {'session_id': other})]:
        response = request(dialer, 'post', f"/{current['id']}/{path}", body, expected=409)
        assert response['error'] == 'dialer_other_session'
    assert advance(dialer, current)['current_call']['call_id']


def test_active_item_cannot_be_removed_and_foreign_contact_cannot_be_added(dialer):
    current = advance(dialer, batch(dialer, start=True))
    response = request(dialer, 'delete', f"/{current['id']}/items/{current['items'][0]['id']}", expected=409)
    assert response['error'] == 'dialer_item_started'
    response = request(dialer, 'post', f"/{current['id']}/items", {'items': [{**selection(dialer, 6), 'contact_id': 1007}]}, expected=403)
    assert response['error'] == 'contact_not_in_card'


def test_new_deal_is_first_even_when_more_than_a_hundred_own_deals_match(dialer):
    owner = dialer['claims']['user_id']
    dialer['leads'].clear()
    dialer['contacts'].clear()
    for index in range(1, 152):
        contact = {'id': 10000+index, 'name': f'Contact {index}',
                   'custom_fields_values': [{'field_code': 'PHONE', 'values': [{'value': f'+7999{index:07d}'}]}]}
        lead = {'id': 20000+index, 'name': f'Deal {index}', 'responsible_user_id': owner,
                'pipeline_id': 10, 'status_id': 11, '_embedded': {'contacts': [{'id': contact['id'], 'is_main': True}]}}
        if index <= 150:
            dialer['contacts'][contact['id']] = contact
            dialer['leads'][lead['id']] = lead
    first = request(dialer, 'get', '/deals?pipeline_id=10&status_id=11&limit=100')
    assert first['items'][0]['lead_id'] == 20150 and len(first['items']) == 100 and first['has_more']
    # A newly created deal must appear on the next live read, without an ATS sync.
    dialer['contacts'][contact['id']] = contact
    dialer['leads'][lead['id']] = lead
    refreshed = dialer['client'].get(BASE+'/deals?pipeline_id=10&status_id=11&limit=100', headers=dialer['headers'])
    assert refreshed.status_code == 200 and refreshed.headers['cache-control'] == 'no-store'
    assert [row['lead_id'] for row in refreshed.json()['items']] == list(range(20151, 20051, -1))
    second = request(dialer, 'get', '/deals?pipeline_id=10&status_id=11&limit=100&page=2')
    assert [row['lead_id'] for row in second['items']] == list(range(20051, 20000, -1)) and not second['has_more']
    query = next(params for path, params in dialer['reads'] if path == '/api/v4/leads')
    assert query['order[id]'] == 'desc' and query['filter[responsible_user_id][0]'] == owner


def test_pipeline_stages_follow_their_own_order_and_hidden_unsorted_is_not_a_stage(dialer):
    dialer['data']['pipelines'] = [
        {'id': 20, 'name': 'Second', 'sort': 20, 'is_unsorted_on': True, '_embedded': {'statuses': [
            {'id': 22, 'name': 'Second later', 'sort': 30, 'pipeline_id': 20, 'type': 0},
            {'id': 21, 'name': 'Incoming enabled', 'sort': 10, 'pipeline_id': 20, 'type': 1}]}},
        {'id': 10, 'name': 'Call centre', 'sort': 10, 'is_unsorted_on': False, '_embedded': {'statuses': [
            {'id': 12, 'name': 'Next stage', 'sort': 30, 'pipeline_id': 10, 'type': 0},
            {'id': 11, 'name': 'БАЗА КОНТАКТОВ', 'sort': 20, 'pipeline_id': 10, 'type': 0},
            {'id': 99, 'name': 'Неразобранное', 'sort': 0, 'pipeline_id': 10, 'type': 1},
            {'id': 1, 'name': 'Legacy incoming', 'sort': 5, 'pipeline_id': 10},
            {'id': 13, 'name': 'Неразобранное', 'sort': 40, 'pipeline_id': 10, 'type': 0},
            {'id': 77, 'name': 'Another pipeline stage', 'sort': 1, 'pipeline_id': 20, 'type': 0}]}},
        {'id': 30, 'name': 'Archived', 'is_archive': True, '_embedded': {'statuses': []}},
    ]
    response = dialer['client'].get(BASE+'/pipelines', headers=dialer['headers'])
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    rows = response.json()['pipelines']
    assert [row['id'] for row in rows] == [10, 20]
    assert [row['id'] for row in rows[0]['statuses']] == [11, 12, 13]
    assert [row['id'] for row in rows[1]['statuses']] == [21, 22]
    # The flag is a pipeline setting, not a hardcoded test against Russian names.
    dialer['data']['pipelines'][1]['is_unsorted_on'] = True
    updated = request(dialer, 'get', '/pipelines')['pipelines']
    assert updated[0]['statuses'][0]['id'] == 99
    dialer['data']['pipelines'][1].pop('is_unsorted_on')
    without_flag = request(dialer, 'get', '/pipelines')['pipelines']
    assert [row['id'] for row in without_flag[0]['statuses']] == [11, 12, 13]


@pytest.fixture
def card_status_data(dialer):
    dialer['data']['card_fields'] = [
        {'id': 501, 'name': 'СТАТУС', 'type': 'select', 'enums': [
            {'id': 51, 'value': 'ндз1', 'sort': 20}, {'id': 52, 'value': 'лид', 'sort': 10}]},
        {'id': 502, 'name': 'Статус КЦ', 'type': 'multiselect', 'enums': [
            {'id': 61, 'value': 'ндз1', 'sort': 10}, {'id': 62, 'value': 'отказ', 'sort': 20}]},
        {'id': 503, 'name': 'Маршрут', 'type': 'select', 'enums': [{'id': 71, 'value': 'ндз1'}]},
        {'id': 504, 'name': 'Статус комментарий', 'type': 'text'},
        {'id': 505, 'name': 'Статус старый', 'type': 'select', 'is_deleted': True},
    ]
    for index in range(1, 13):
        dialer['leads'][2000+index]['custom_fields_values'] = [
            {'field_id': 501, 'values': [{'enum_id': 51 if index % 2 else 52, 'value': 'same text'}]},
            {'field_id': 502, 'values': [{'enum_id': 61}, {'enum_id': 62}]},
        ]
    return dialer


def test_card_status_metadata_uses_current_account_fields_and_all_pages(card_status_data):
    dialer = card_status_data
    dialer['data']['field_page_size'] = 1
    response = dialer['client'].get(BASE+'/card-statuses', headers=dialer['headers'])
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    assert response.json()['fields'] == [
        {'id': 501, 'name': 'СТАТУС', 'values': [{'id': 52, 'name': 'лид'}, {'id': 51, 'name': 'ндз1'}]},
        {'id': 502, 'name': 'Статус КЦ', 'values': [{'id': 61, 'name': 'ндз1'}, {'id': 62, 'name': 'отказ'}]},
    ]
    assert [params['page'] for path, params in dialer['reads'] if path == '/api/v4/leads/custom_fields'] == [1, 2, 3, 4, 5]
    # The next link is not followed; metadata changes are read from this CRM.
    dialer['data']['card_fields'][0]['enums'][0]['value'] = 'ндз2'
    assert request(dialer, 'get', '/card-statuses')['fields'][0]['values'][1]['name'] == 'ндз2'


def test_card_status_is_combined_with_own_pipeline_stage_and_pagination(card_status_data):
    dialer = card_status_data
    first = request(dialer, 'get', '/deals?pipeline_id=10&status_id=11&card_status_field_id=501&card_status_value_id=51&limit=2')
    assert [row['lead_id'] for row in first['items']] == [2005, 2003] and first['has_more']
    second = request(dialer, 'get', '/deals?pipeline_id=10&status_id=11&card_status_field_id=501&card_status_value_id=51&limit=2&page=2')
    assert [row['lead_id'] for row in second['items']] == [2001] and not second['has_more']
    params = next(params for path, params in dialer['reads'] if path == '/api/v4/leads')
    assert params['filter[custom_fields_values][501][0]'] == 51
    assert params['filter[statuses][0][status_id]'] == 11
    assert params['filter[responsible_user_id][0]'] == dialer['claims']['user_id']
    assert [row['lead_id'] for row in request(dialer, 'get', '/deals?pipeline_id=10&status_id=11')['items']] == [2005, 2004, 2003, 2002, 2001]


def test_status_filter_rechecks_provider_results_without_matching_labels(card_status_data):
    dialer = card_status_data
    dialer['data']['ignore_filters'] = True
    dialer['leads'][2001]['responsible_user_id'] = 9999
    dialer['leads'][2003]['custom_fields_values'] = [{'field_id': 501, 'values': [{'enum_id': 52, 'value': 'ндз1'}]}]
    result = request(dialer, 'get', '/deals?pipeline_id=10&status_id=11&card_status_field_id=501&card_status_value_id=51')
    assert [row['lead_id'] for row in result['items']] == [2005]


def test_status_filter_matches_any_selected_multiselect_value(card_status_data):
    result = request(card_status_data, 'get', '/deals?pipeline_id=10&status_id=11&card_status_field_id=502&card_status_value_id=62')
    assert len(result['items']) == 5


@pytest.mark.parametrize('query', [
    'card_status_field_id=501', 'card_status_value_id=51',
    'card_status_field_id=0&card_status_value_id=51', 'card_status_field_id=501&card_status_value_id=-1',
    'card_status_field_id=bad&card_status_value_id=51',
])
def test_incomplete_or_invalid_card_status_filters_are_rejected(card_status_data, query):
    request(card_status_data, 'get', '/deals?pipeline_id=10&status_id=11&'+query, expected=422)
    assert not any(path == '/api/v4/leads' for path, _ in card_status_data['reads'])


@pytest.mark.parametrize('field,value', [(501, 999), (501, 61), (503, 71), (504, 51), (505, 51), (999, 51)])
def test_changed_unknown_or_wrong_field_status_never_becomes_an_unfiltered_list(card_status_data, field, value):
    result = request(card_status_data, 'get', f'/deals?pipeline_id=10&status_id=11&card_status_field_id={field}&card_status_value_id={value}', expected=409)
    assert result['error'] == 'card_status_filter_changed'
    assert not any(path == '/api/v4/leads' for path, _ in card_status_data['reads'])


def test_card_status_filter_does_not_change_the_active_queue(card_status_data):
    dialer = card_status_data
    current = batch(dialer, start=True)
    call_id = advance(dialer, current)['current_call']['call_id']
    assert request(dialer, 'get', '/deals?pipeline_id=20&status_id=21&card_status_field_id=501&card_status_value_id=52')['items']
    retained = request(dialer, 'get')['batch']
    assert retained['current_call']['call_id'] == call_id and len(retained['items']) == 3


@pytest.fixture
def tag_data(card_status_data):
    dialer = card_status_data
    dialer['data']['tags'] = [{'id': 701, 'name': 'VICTORY NEW'}, {'id': 702, 'name': 'но'},
                             {'id': 703, 'name': 'VICTORY NEW'}]
    for index in range(1, 13):
        dialer['leads'][2000+index]['_embedded']['tags'] = [{'id': 701 if index % 2 else 702}]
        dialer['contacts'][1000+index]['_embedded'] = {'tags': [{'id': 703}]}
    return dialer


def test_lead_tag_catalog_reads_all_pages_and_retains_distinct_ids(tag_data):
    tag_data['data']['tag_page_size'] = 1
    tag_data['data']['tags'].append({'id': 701, 'name': 'VICTORY NEW renamed'})
    response = tag_data['client'].get(BASE+'/tags', headers=tag_data['headers'])
    assert response.status_code == 200 and response.headers['Cache-Control'] == 'no-store'
    assert {row['id']: row['name'] for row in response.json()['tags']} == {
        701: 'VICTORY NEW renamed', 702: 'но', 703: 'VICTORY NEW',
    }
    assert [params['page'] for path, params in tag_data['reads'] if path.endswith('/tags')] == [1, 2, 3, 4]
    assert all(path.startswith('/api/v4/') for path, _ in tag_data['reads'])


def test_tag_filter_combines_owner_stage_custom_status_and_cursor_pages(tag_data):
    query = '/deals?pipeline_id=10&status_id=11&tag_id=701&card_status_field_id=501&card_status_value_id=51&limit=2'
    first = request(tag_data, 'get', query)
    assert [row['lead_id'] for row in first['items']] == [2005, 2003]
    assert first['tag_id'] == 701 and first['has_more'] and first['next_cursor']
    second = request(tag_data, 'get', query+'&page=2&cursor='+first['next_cursor'])
    assert [row['lead_id'] for row in second['items']] == [2001] and not second['has_more']
    assert not request(tag_data, 'get', '/deals?pipeline_id=10&status_id=11&tag_id=703')['items'], 'Contact tags must not match lead tags'
    tag_data['leads'][2002]['_embedded']['tags'].append({'id': 701})
    assert 2002 in {row['lead_id'] for row in request(tag_data, 'get', '/deals?pipeline_id=10&status_id=11&tag_id=701')['items']}
    assert [row['lead_id'] for row in request(tag_data, 'get', '/deals?pipeline_id=10&status_id=11')['items']] == [2005, 2004, 2003, 2002, 2001]


def test_tag_scan_finds_sparse_matches_after_many_raw_pages(tag_data):
    for lead in tag_data['leads'].values():
        lead['_embedded']['tags'] = []
    tag_data['leads'][2001]['_embedded']['tags'] = [{'id': 701}]
    tag_data['data']['lead_page_size'] = 1
    result = request(tag_data, 'get', '/deals?pipeline_id=10&status_id=11&tag_id=701&limit=2')
    assert [row['lead_id'] for row in result['items']] == [2001] and not result['has_more']
    assert [params['page'] for path, params in tag_data['reads'] if path == '/api/v4/leads'] == [1, 2, 3, 4, 5]


def test_tag_scan_budget_returns_continuation_instead_of_truncating(tag_data, monkeypatch):
    monkeypatch.setattr('ats.widget_tags.MAX_SCAN_PAGES', 2)
    tag_data['data']['lead_page_size'] = 1
    for lead in tag_data['leads'].values():
        lead['_embedded']['tags'] = []
    tag_data['leads'][2001]['_embedded']['tags'] = [{'id': 701}]
    query = '/deals?pipeline_id=10&status_id=11&tag_id=701'
    first = request(tag_data, 'get', query)
    assert first['items'] == [] and first['next_cursor'] == '3:0' and first['has_more']
    second = request(tag_data, 'get', query+'&cursor='+first['next_cursor'])
    assert second['items'] == [] and second['next_cursor'] == '5:0'
    last = request(tag_data, 'get', query+'&cursor='+second['next_cursor'])
    assert [row['lead_id'] for row in last['items']] == [2001] and not last['has_more']


def test_tag_filter_rechecks_membership_and_privacy_if_crm_ignores_filters(tag_data):
    tag_data['data']['ignore_filters'] = True
    tag_data['leads'][2005]['responsible_user_id'] = 9999
    tag_data['leads'][2003]['_embedded']['tags'] = [{'id': 703, 'name': 'VICTORY NEW'}]
    result = request(tag_data, 'get', '/deals?pipeline_id=10&status_id=11&tag_id=701')
    assert [row['lead_id'] for row in result['items']] == [2001]
    assert all(params['filter[responsible_user_id][0]'] == tag_data['claims']['user_id']
               for path, params in tag_data['reads'] if path == '/api/v4/leads')


@pytest.mark.parametrize('query', ['tag_id=0', 'tag_id=-1', 'tag_id=oops', 'tag_id=701&cursor=oops',
                                  'tag_id=701&cursor=0:0', 'tag_id=701&cursor=10001:0',
                                  'tag_id=701&cursor=1:250', 'cursor=1:0', 'tag_id=701&page=2'])
def test_invalid_tag_and_cursor_filters_fail_before_reading_leads(tag_data, query):
    request(tag_data, 'get', '/deals?pipeline_id=10&status_id=11&'+query, expected=422)
    assert not tag_data['reads']


def test_removed_tag_does_not_fall_back_to_an_unfiltered_list(tag_data):
    tag_data['data']['tags'] = []
    result = request(tag_data, 'get', '/deals?pipeline_id=10&status_id=11&tag_id=701', expected=409)
    assert result['error'] == 'tag_filter_changed'
    assert not any(path == '/api/v4/leads' for path, _ in tag_data['reads'])


def test_tag_filter_keeps_the_existing_active_queue(tag_data):
    current = batch(tag_data, start=True)
    call_id = advance(tag_data, current)['current_call']['call_id']
    assert request(tag_data, 'get', '/deals?pipeline_id=20&status_id=21&tag_id=701')['items']
    retained = request(tag_data, 'get')['batch']
    assert retained['current_call']['call_id'] == call_id and len(retained['items']) == 3


def test_multiple_tags_match_any_and_paginate_without_duplicate_leads(tag_data):
    tag_data['leads'][2005]['_embedded']['tags'].append({'id': 702})
    query = '/deals?pipeline_id=10&status_id=11&tag_ids=702&tag_ids=701&tag_ids=702&limit=2'
    seen, cursor, page = [], None, 1
    while True:
        result = request(tag_data, 'get', query+(f'&cursor={cursor}&page={page}' if cursor else ''))
        assert result['tag_ids'] == [701, 702] and result['tag_match'] == 'any'
        seen.extend(row['lead_id'] for row in result['items'])
        cursor = result['next_cursor']
        if not cursor:
            break
        page += 1
    assert seen == [2005, 2004, 2003, 2002, 2001]
    checks = [params for path, params in tag_data['reads'] if path.endswith('/tags')]
    assert len(checks) == 3 and all(params == {'filter[id][0]': 701, 'filter[id][1]': 702, 'limit': 2} for params in checks)


def test_multiple_tags_combine_with_owner_and_custom_status_even_if_crm_ignores_filters(tag_data):
    tag_data['data']['ignore_filters'] = True
    tag_data['leads'][2005]['responsible_user_id'] = 9999
    result = request(tag_data, 'get', '/deals?pipeline_id=10&status_id=11&tag_ids=701&tag_ids=702'
                     '&card_status_field_id=501&card_status_value_id=51')
    assert [row['lead_id'] for row in result['items']] == [2003, 2001]


def test_multiple_tags_accept_legacy_single_id_and_keep_legacy_response(tag_data):
    result = request(tag_data, 'get', '/deals?pipeline_id=10&status_id=11&tag_id=701&tag_ids=703')
    assert result['tag_id'] == 701 and result['tag_ids'] == [701, 703]
    assert [row['lead_id'] for row in result['items']] == [2005, 2003, 2001]


def test_any_removed_tag_rejects_the_whole_selection_before_loading_leads(tag_data):
    result = request(tag_data, 'get', '/deals?pipeline_id=10&status_id=11&tag_ids=701&tag_ids=9999', expected=409)
    assert result['error'] == 'tag_filter_changed'
    assert not any(path == '/api/v4/leads' for path, _ in tag_data['reads'])


@pytest.mark.parametrize('query', ['tag_ids=0', 'tag_ids=-1', 'tag_ids=oops', 'tag_ids=',
                                  '&'.join(f'tag_ids={index}' for index in range(1, 52)),
                                  'tag_id=999&'+'&'.join(f'tag_ids={index}' for index in range(1, 51))])
def test_multiple_tag_limits_and_positive_ids_are_validated_before_crm(tag_data, query):
    request(tag_data, 'get', '/deals?pipeline_id=10&status_id=11&'+query, expected=422)
    assert not tag_data['reads']


def test_fifty_selected_tags_use_one_metadata_request(tag_data):
    tag_data['data']['tags'] = [{'id': index, 'name': f'Tag {index}'} for index in range(800, 850)]
    tag_data['leads'][2001]['_embedded']['tags'] = [{'id': 800}]
    query = '&'.join(f'tag_ids={index}' for index in range(800, 850))
    result = request(tag_data, 'get', '/deals?pipeline_id=10&status_id=11&'+query)
    assert [row['lead_id'] for row in result['items']] == [2001]
    assert result['tag_ids'] == list(range(800, 850))
    assert len([path for path, _ in tag_data['reads'] if path.endswith('/tags')]) == 1


def test_multiple_tag_selection_keeps_the_current_call_and_queue(tag_data):
    current = batch(tag_data, start=True)
    call_id = advance(tag_data, current)['current_call']['call_id']
    request(tag_data, 'get', '/deals?pipeline_id=10&status_id=11&tag_ids=701&tag_ids=702')
    retained = request(tag_data, 'get')['batch']
    assert retained['current_call']['call_id'] == call_id and len(retained['items']) == 3
