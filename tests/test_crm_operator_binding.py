from datetime import timedelta

import pytest
from sqlalchemy import select
from test_mobile_callback import callback as callback_fixture
from test_widget_protocol import browser_agent as browser_agent_fixture
from test_widget_protocol import create
from test_widget_protocol import widget as widget_fixture

from ats.connections import public_provider_config, save_provider_config
from ats.domain import Problem
from ats.models import CallbackAffinity, Operator, OperatorDevice, now
from ats.workers import Worker

callback, widget, browser_agent = callback_fixture, widget_fixture, browser_agent_fixture


def test_reassigning_crm_user_clears_previous_phone_browser_lease_and_return_routing(factory, widget, browser_agent):
    with factory.begin() as db:
        op = db.get(Operator, widget["operator_id"])
        assert op.mobile_phone
        db.add(CallbackAffinity(tenant_id=op.tenant_id, phone="+79990000101", last_operator_id=op.id,
                               call_flow="browser_callback", dialed_at=now(), expires_at=now()+timedelta(days=1)))
        save_provider_config(db, op.tenant_id, {"amocrm": {"operator_user_map": {op.extension: 7654322}}})
    with factory() as db:
        op = db.get(Operator, widget["operator_id"])
        assert op.mobile_phone == "" and op.connection_method == "sip"
        device = db.scalar(select(OperatorDevice).where(OperatorDevice.operator_id == op.id))
        assert device.agent_session_id is None and device.agent_expires_at is None and not device.agent_registered
        assert db.scalar(select(CallbackAffinity)).expires_at <= now()


def test_saving_same_crm_binding_preserves_phone_and_browser_session(factory, widget, browser_agent):
    with factory.begin() as db:
        op = db.get(Operator, widget["operator_id"])
        phone = op.mobile_phone
        save_provider_config(db, op.tenant_id, {"amocrm": {"operator_user_map": {op.extension: "7654321"}}})
    with factory() as db:
        assert db.get(Operator, widget["operator_id"]).mobile_phone == phone
        assert db.scalar(select(OperatorDevice)).agent_session_id is not None


def test_clearing_phone_in_sip_mode_immediately_updates_widget_context(logged, widget, factory):
    response = logged.post(f"/api/v2/operators/{widget['operator_id']}/connection",
                           json={"connection_method": "sip", "mobile_phone": ""})
    assert response.status_code == 200, response.text
    result = widget["client"].post("/api/v1/amo/widget/v2/context", headers=widget["headers"],
                                   json={"entity_type": "leads", "entity_id": 101})
    assert result.status_code == 200, result.text
    assert result.json()["responsible"]["forward_number_masked"] == ""
    assert not result.json()["responsible"]["forward_available"]


def test_crm_reassignment_is_rejected_while_operator_has_allocated_call(factory, widget):
    call_id = create(widget)["call_id"]
    widget["client"].post(f"/api/v1/amo/widget/v2/calls/{call_id}/start", headers=widget["headers"])
    Worker(factory).schedule()
    with pytest.raises(Problem, match="operator_mapping_has_active_call"), factory.begin() as db:
        save_provider_config(db, widget["tenant_id"], {"amocrm": {"operator_user_map": {"704": 7654322}}})
    with factory() as db:
        assert public_provider_config(db, widget["tenant_id"])["amocrm"]["operator_user_map"] == {"704": 7654321}
        assert db.get(Operator, widget["operator_id"]).mobile_phone


def test_context_reads_updated_phone_after_a_slow_crm_user_lookup(factory, widget, monkeypatch):
    from ats.api_widget import AmoCRM

    original = AmoCRM.read

    def read(crm, path, params=None):
        if path.startswith("/api/v4/users/"):
            with factory.begin() as db:
                db.get(Operator, widget["operator_id"]).mobile_phone = ""
        return original(crm, path, params)

    monkeypatch.setattr(AmoCRM, "read", read)
    result = widget["client"].post("/api/v1/amo/widget/v2/context", headers=widget["headers"],
                                   json={"entity_type": "leads", "entity_id": 101})
    assert result.status_code == 200
    assert result.json()["responsible"]["forward_number_masked"] == ""
    assert not result.json()["responsible"]["forward_available"]
