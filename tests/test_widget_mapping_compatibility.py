"""Keep existing employee bindings independent across customer installations."""

import jwt
from test_mobile_callback import callback as callback_fixture
from test_widget_protocol import SECRET
from test_widget_protocol import widget as widget_fixture

from ats.config import settings
from ats.connections import public_provider_config, save_provider_config
from ats.models import Operator, User

callback, widget = callback_fixture, widget_fixture


def test_archived_operator_with_same_extension_does_not_break_existing_binding(factory, widget):
    with factory.begin() as db:
        archived = User(tenant_id=widget["tenant_id"], login="former-operator", role="operator",
                        active=False, archived=True, password_hash="fixture-only")
        db.add(archived)
        db.flush()
        db.add(Operator(tenant_id=widget["tenant_id"], user_id=archived.id, extension="704"))
    response = widget["client"].get("/api/v1/amo/widget/v2/me", headers=widget["headers"])
    assert response.status_code == 200, response.text
    assert response.json()["operator_id"] == str(widget["operator_id"])
    assert response.json()["amo_user_id"] == 7654321


def test_two_accounts_keep_their_bindings_when_saved_and_selected(factory, widget, tenants, monkeypatch):
    other_tenant = tenants[1]
    with factory.begin() as db:
        user = User(tenant_id=other_tenant, login="other-customer", role="operator",
                    password_hash="fixture-only")
        db.add(user)
        db.flush()
        operator = Operator(tenant_id=other_tenant, user_id=user.id, extension="711")
        db.add(operator)
        db.flush()
        other_operator_id = operator.id
        save_provider_config(db, other_tenant, {"amocrm": {
            "subdomain": "another-customer", "account_id": 67890,
            "client_id": widget["claims"]["client_uuid"], "client_secret": SECRET,
            "operator_user_map": {"711": 7654321},
        }})
        # A normal settings round trip after an update must preserve both maps.
        for tenant_id in (widget["tenant_id"], other_tenant):
            config = public_provider_config(db, tenant_id)
            save_provider_config(db, tenant_id, config)
        assert public_provider_config(db, widget["tenant_id"])["amocrm"]["operator_user_map"] == {"704": 7654321}
        assert public_provider_config(db, other_tenant)["amocrm"]["operator_user_map"] == {"711": 7654321}

    other_claims = {**widget["claims"], "account_id": 67890, "subdomain": "another-customer"}
    other_headers = {"Origin": "https://another-customer.amocrm.ru",
                     "X-Auth-Token": jwt.encode(other_claims, SECRET, algorithm="HS256")}
    for tenant_id, headers, expected_operator, wrong_headers in (
        (other_tenant, other_headers, other_operator_id, widget["headers"]),
        (widget["tenant_id"], widget["headers"], widget["operator_id"], other_headers),
    ):
        monkeypatch.setenv("ATS_AMO_TENANT_ID", str(tenant_id))
        settings.cache_clear()
        response = widget["client"].get("/api/v1/amo/widget/v2/me", headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["operator_id"] == str(expected_operator)
        denied = widget["client"].get("/api/v1/amo/widget/v2/me", headers=wrong_headers)
        assert denied.status_code == 403
        assert denied.json()["error"] == "amo_widget_origin_rejected"


def test_unmapped_logged_in_user_cannot_borrow_the_card_responsibles_binding(widget):
    headers = {**widget["headers"], "X-Auth-Token": jwt.encode(
        {**widget["claims"], "user_id": 9999999}, SECRET, algorithm="HS256",
    )}
    response = widget["client"].get("/api/v1/amo/widget/v2/me", headers=headers)
    assert response.status_code == 409
    assert response.json()["error"] == "operator_mapping_missing"


def test_mapped_logged_in_employee_can_open_a_different_responsibles_card(factory, widget):
    with factory.begin() as db:
        initiator = User(tenant_id=widget["tenant_id"], login="initiating-employee", role="operator",
                         password_hash="fixture-only")
        db.add(initiator)
        db.flush()
        operator = Operator(tenant_id=widget["tenant_id"], user_id=initiator.id, extension="705", status="free")
        db.add(operator)
        db.flush()
        initiator_operator_id = operator.id
        save_provider_config(db, widget["tenant_id"], {"amocrm": {
            "operator_user_map": {"704": 7654321, "705": 7654322},
        }})
    headers = {**widget["headers"], "X-Auth-Token": jwt.encode(
        {**widget["claims"], "user_id": 7654322}, SECRET, algorithm="HS256",
    )}
    identity = widget["client"].get("/api/v1/amo/widget/v2/me", headers=headers)
    assert identity.status_code == 200, identity.text
    assert identity.json()["operator_id"] == str(initiator_operator_id)
    context = widget["client"].post("/api/v1/amo/widget/v2/context", headers=headers,
                                    json={"entity_type": "leads", "entity_id": 101})
    assert context.status_code == 200, context.text
    assert context.json()["responsible"]["operator_id"] == str(widget["operator_id"])
    assert context.json()["responsible"]["amo_user_id"] == 7654321
