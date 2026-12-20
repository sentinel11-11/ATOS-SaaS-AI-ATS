from datetime import timedelta
from uuid import uuid4

import jwt
import pytest
from cryptography.fernet import Fernet
from test_personal_call_visibility import personal as personal_fixture

from ats.config import settings
from ats.connections import save_provider_config
from ats.models import Attempt, Campaign, CampaignItem, Contact, InboundCall, WidgetCall, now
from ats.widget_journal import cards_for

personal = personal_fixture
SECRET = "journal-fixture-secret-only-at-least-32-bytes"
PATH = "/api/v1/amo/widget/v2/journal"


@pytest.fixture
def signed(factory, client, personal, monkeypatch):
    monkeypatch.setenv("ATS_AMO_TENANT_ID", str(personal["tenant"]))
    monkeypatch.setenv("ATS_AMO_URL", "https://omkr.amocrm.ru")
    monkeypatch.setenv("ATS_CRM_ENABLED", "true")
    monkeypatch.setenv("ATS_CONNECTION_ENCRYPTION_KEY", Fernet.generate_key().decode())
    settings.cache_clear()
    with factory.begin() as db:
        save_provider_config(db, personal["tenant"], {"amocrm": {
            "subdomain": "omkr", "client_id": "journal-fixture-client", "account_id": 12345,
            "client_secret": SECRET, "operator_user_map": {"711": 71, "712": 72},
        }})
        for index, name in enumerate(("alice", "bob")):
            item = db.get(CampaignItem, db.get(Attempt, personal[name]["attempts"][0]).item_id)
            contact = db.get(Contact, item.contact_id)
            contact.crm_contact_id = 123 + index
            inbound = db.get(InboundCall, personal[name]["incoming"])
            inbound.contact_id = contact.id
            inbound.crm_context = {"account_id": 12345, "contact_id": 123 + index,
                                   "entity_type": "leads", "entity_id": 101 + index}

    def headers(name="alice", **updates):
        claims = {"exp": int((now() + timedelta(minutes=5)).timestamp()), "aud": "http://testserver",
                  "client_uuid": "journal-fixture-client", "account_id": 12345,
                  "user_id": 71 if name == "alice" else 72, "subdomain": "omkr", "jti": str(uuid4()),
                  "is_admin": False, **updates}
        return {"Origin": "https://omkr.amocrm.ru", "X-Auth-Token": jwt.encode(claims, SECRET, algorithm="HS256")}

    return headers


def widget_attempt(factory, personal, owner, initiator):
    with factory.begin() as db:
        previous = db.get(Attempt, personal[owner]["attempts"][0])
        old_item = db.get(CampaignItem, previous.item_id)
        campaign = Campaign(tenant_id=personal["tenant"], name="CRM call", route="multicom_ami",
                            idempotency_key=str(uuid4()), request_hash="fixture", status="completed")
        db.add(campaign)
        db.flush()
        item = CampaignItem(tenant_id=personal["tenant"], campaign_id=campaign.id,
                            contact_id=old_item.contact_id, status="completed")
        db.add(item)
        db.flush()
        attempt = Attempt(tenant_id=personal["tenant"], item_id=item.id, route="multicom_ami",
                          status="completed", answered_at=now()-timedelta(seconds=30), ended_at=now())
        db.add(attempt)
        db.add(WidgetCall(tenant_id=personal["tenant"], campaign_id=campaign.id,
            operator_id=personal[owner]["operator"], initiator_user_id=personal[initiator]["user"],
            client_request_id=uuid4(), request_hash="fixture", mode="browser", operator_token="a"*48,
            expires_at=now()+timedelta(minutes=5),
            crm_context={"account_id": 12345, "entity_type": "leads", "entity_id": 555, "contact_id": 124}))
        db.flush()
        return str(attempt.id)


@pytest.mark.parametrize("name", ["alice", "bob"])
def test_signed_journal_is_personal_and_has_current_crm_cards(client, personal, signed, name):
    response = client.get(PATH, headers=signed(name), params={"operator_id": str(personal["bob"]["operator"]), "scope": "all"})
    assert response.status_code == 200, response.text
    result = response.json()
    assert response.headers["Cache-Control"] == "no-store"
    assert result["operator_id"] == str(personal[name]["operator"])
    assert result["total"] == 3
    assert {row["id"] for row in result["calls"]} == {
        *(str(ident) for ident in personal[name]["attempts"]), str(personal[name]["incoming"]),
    }
    assert all(row["contact_phone"] == personal[name]["phone"] for row in result["calls"])
    incoming = next(row for row in result["calls"] if row["direction"] == "in")
    lead = 101 if name == "alice" else 102
    assert incoming["cards"][0]["href"] == f"/leads/detail/{lead}"
    assert all(card["href"].startswith(("/contacts/detail/", "/leads/detail/")) for row in result["calls"] for card in row["cards"])
    assert all("recording" not in row and "context" not in row and "operator_token" not in row for row in result["calls"])


def test_history_uses_recipient_not_initiator_and_never_grants_admin_scope(client, factory, personal, signed):
    ident = widget_attempt(factory, personal, "bob", "alice")
    alice = client.get(PATH, headers=signed("alice", is_admin=True)).json()
    bob = client.get(PATH, headers=signed("bob")).json()
    assert alice["total"] == 3 and ident not in {row["id"] for row in alice["calls"]}
    assert bob["total"] == 4
    assert next(row for row in bob["calls"] if row["id"] == ident)["cards"][0]["href"] == "/leads/detail/555"


def test_rolling_window_direction_and_stable_paging(client, factory, personal, signed, monkeypatch):
    stamp = now()
    monkeypatch.setattr("ats.widget_journal.now", lambda: stamp)
    seen = []
    for offset in range(3):
        page = client.get(PATH, headers=signed(), params={"offset": offset, "limit": 1}).json()
        seen.append(page["calls"][0]["id"])
        assert page["has_more"] == (offset < 2)
    assert len(set(seen)) == 3
    for direction, count in (("in", 1), ("out", 2)):
        page = client.get(PATH, headers=signed(), params={"direction": direction}).json()
        assert page["total"] == count and all(row["direction"] == direction for row in page["calls"])
    with factory.begin() as db:
        db.get(Attempt, personal["alice"]["attempts"][0]).created_at = stamp-timedelta(hours=24, seconds=1)
        db.get(Attempt, personal["alice"]["attempts"][1]).created_at = stamp+timedelta(minutes=1)
        db.get(InboundCall, personal["alice"]["incoming"]).created_at = stamp-timedelta(hours=23, minutes=59)
    result = client.get(PATH, headers=signed()).json()
    assert result["total"] == 1 and result["calls"][0]["id"] == str(personal["alice"]["incoming"])
    assert result["from"] == (stamp-timedelta(hours=24)).isoformat()


def test_journal_requires_signed_identity_and_valid_page(client, personal, signed):
    assert client.get(PATH, headers={"Origin": "https://omkr.amocrm.ru"}).status_code == 401
    assert client.get(PATH, headers={**signed(), "Origin": "https://other.amocrm.ru"}).status_code == 403
    assert client.get(PATH, headers=signed(account_id=99999)).status_code == 401
    for params in ({"limit": 101}, {"offset": -1}, {"direction": "internal"}):
        assert client.get(PATH, headers=signed(), params=params).status_code == 422


def test_crm_links_reject_foreign_accounts_and_untrusted_urls():
    assert cards_for({"account_id": 54321, "entity_type": "leads", "entity_id": 10}, 123, 12345) == []
    assert cards_for({"entity_type": "https://outside.example", "entity_id": "1/../../", "contact_id": True}, None, 12345) == []
    assert cards_for({"entity_type": ["leads"], "entity_id": 10}, None, 12345) == []
    assert cards_for(None, 123, 12345) == [{"entity_type": "contacts", "entity_id": 123, "href": "/contacts/detail/123", "label": "Контакт"}]
