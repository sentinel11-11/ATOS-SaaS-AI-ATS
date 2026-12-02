from sqlalchemy import event
from sqlalchemy.engine import Engine

from ats.models import Contact, RuntimeLog


def test_request_logs_do_not_restart_read_only_journal_or_other_pages(logged, tenants, factory):
    notifications = []

    def observe(connection, cursor, statement, params, context, many):
        if "pg_notify('ats_ui'" in statement:
            notifications.append(params)

    event.listen(Engine, "before_cursor_execute", observe)
    try:
        for _ in range(3):
            response = logged.post("/api/v2/calls", json={"limit": 100})
            assert response.status_code == 200
        with factory.begin() as db:
            db.add(RuntimeLog(tenant_id=tenants[0], level="INFO", component="api", code="http_request"))
        assert not notifications

        # A log alongside an actual data change must not suppress the real
        # invalidation. Browsers still learn about new/updated calls and contacts.
        with factory.begin() as db:
            db.add(RuntimeLog(tenant_id=tenants[0], level="INFO", component="api", code="http_request"))
            db.add(Contact(tenant_id=tenants[0], phone="+79990000100", name="Changed contact"))
        assert len(notifications) == 1
    finally:
        event.remove(Engine, "before_cursor_execute", observe)
