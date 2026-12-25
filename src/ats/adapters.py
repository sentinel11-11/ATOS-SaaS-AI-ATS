import ipaddress
import queue
import re
import socket
import ssl
import threading
from time import monotonic
from uuid import uuid4

import httpx


class DeliveryUnknown(Exception):
    """The remote side may have accepted a write. Never blindly repeat it."""

    def __init__(self, *args, operation=None, phase=None):
        super().__init__(*args)
        self.operation, self.phase = operation, phase


def delivery_failure_detail(error):
    """Fixed AMI metadata only: no exception text, credentials or action parameters."""
    parts = ["provider_delivery_unknown"]
    if error.operation in {"Login", "PJSIPShowEndpoint", "Getvar", "Originate"}:
        parts.append(f"ami_action={error.operation}")
    if error.phase in {"send", "response_timeout"}:
        parts.append(f"phase={error.phase}")
    error_number = getattr(error.__cause__, "errno", None)
    if type(error_number) is int and 0 <= error_number <= 4096:
        parts.append(f"errno={error_number}")
    return "; ".join(parts)


class Retryable(Exception):
    def __init__(self, code="temporary_failure", retry_after=0):
        self.code, self.retry_after = code, retry_after


class Rejected(Exception):
    def __init__(self, code="provider_rejected"):
        self.code = code


def https_origin(url):
    parsed = httpx.URL(url)
    if parsed.scheme != "https" or not parsed.host or parsed.username or parsed.password:
        raise Rejected("https_origin_required")
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise Rejected("origin_without_path_required")
    try:
        ip = ipaddress.ip_address(parsed.host)
    except ValueError:
        ip = None
    if ip and not ip.is_global:
        raise Rejected("private_http_destination_rejected")
    return str(parsed).rstrip("/")


def write_request(client, url, **kwargs):
    try:
        response = client.post(url, **kwargs)
    except (httpx.ConnectError, httpx.ConnectTimeout) as e:
        raise Retryable("connect_failed") from e
    except httpx.TransportError as e:
        raise DeliveryUnknown() from e
    if response.status_code == 429:
        raw = response.headers.get("retry-after", "0")
        raise Retryable("rate_limited", int(raw) if raw.isdigit() else 60)
    if response.status_code >= 500:
        raise DeliveryUnknown()
    if not 200 <= response.status_code < 300:
        raise Rejected(f"http_{response.status_code}")
    return response


class Megafon:
    def __init__(self, config, client=None):
        self.url = https_origin(config.megafon_url)
        self.user = config.megafon_user
        self.client = client or httpx.Client(
            timeout=httpx.Timeout(10, connect=3), follow_redirects=False
        )
        self.key = config.megafon_api_key.get_secret_value()

    def originate(self, attempt_id, phone, user=None):
        response = write_request(
            self.client,
            self.url + "/crmapi/v1/makecall",
            headers={"X-API-KEY": self.key},
            json={"phone": phone.lstrip("+"), "user": user or self.user},
        )
        try:
            result = str(response.json()["callid"])
        except (ValueError, TypeError, KeyError) as e:
            raise DeliveryUnknown() from e
        if not result or len(result) > 120:
            raise DeliveryUnknown()
        return result

    def close(self):
        self.client.close()


class AmoCRM:
    """Contact notes with a stable external marker. No claim of remote exactly-once."""

    def __init__(self, config, client=None):
        self.url = https_origin(config.amo_url)
        if not httpx.URL(self.url).host.endswith(".amocrm.ru"):
            raise Rejected("amo_domain_required")
        self.token = config.amo_access_token.get_secret_value()
        if not self.token:
            raise Rejected("crm_access_token_missing")
        self.client = client or httpx.Client(
            timeout=httpx.Timeout(10, connect=3), follow_redirects=False
        )

    def send(self, attempt_id, crm_contact_id, status):
        headers = {"Authorization": f"Bearer {self.token}"}
        marker = f"ATS#{attempt_id}"
        path = f"/api/v4/contacts/{int(crm_contact_id)}/notes"
        # Bounded search of existing notes; do not follow externally supplied links.
        for page in range(1, 21):
            try:
                response = self.client.get(
                    self.url + path, headers=headers, params={"limit": 250, "page": page}
                )
            except httpx.TransportError as e:
                raise Retryable("crm_read_failed") from e
            if response.status_code == 204:
                break
            if response.status_code == 429 or response.status_code >= 500:
                raise Retryable("crm_read_unavailable")
            if response.status_code != 200:
                raise Rejected(f"crm_read_http_{response.status_code}")
            try:
                notes = response.json().get("_embedded", {}).get("notes", [])
                if any(marker in str(n.get("params", {}).get("text", "")) for n in notes):
                    return
            except (ValueError, TypeError, AttributeError) as e:
                raise Retryable("crm_invalid_read_response") from e
            if len(notes) < 250:
                break
        else:
            raise Rejected("crm_reconciliation_page_limit")
        write_request(
            self.client,
            self.url + path,
            headers=headers,
            json=[
                {"note_type": "common", "params": {"text": f"{marker} Результат звонка: {status}"}}
            ],
        )

    def read(self, path, params=None):
        try:
            response = self.client.get(
                self.url + path, headers={"Authorization": f"Bearer {self.token}"}, params=params
            )
        except httpx.TransportError as exc:
            raise Retryable("crm_read_failed") from exc
        if response.status_code == 204:
            return {}
        if response.status_code == 429 or response.status_code >= 500:
            raise Retryable("crm_read_unavailable")
        if response.status_code != 200:
            raise Rejected(f"crm_read_http_{response.status_code}")
        try:
            result = response.json()
            if not isinstance(result, dict):
                raise ValueError("object required")
            return result
        except ValueError as exc:
            raise Retryable("crm_invalid_read_response") from exc

    @staticmethod
    def normalize_contact(raw):
        """Keep only fields that ATS can safely import from amoCRM."""
        if not isinstance(raw, dict) or not raw.get("id"):
            raise Rejected("crm_contact_shape_invalid")
        values = {"name": str(raw.get("name") or "")[:120], "phone": "", "email": "", "group": "", "consent": False}
        for field in raw.get("custom_fields_values") or []:
            code = str(field.get("field_code") or "").upper()
            for item in field.get("values") or []:
                value = str(item.get("value") or "").strip()
                if code == "PHONE" and not values["phone"]:
                    values["phone"] = value[:32]
                elif code == "EMAIL" and not values["email"]:
                    values["email"] = value[:254]
                elif code in {"CONSENT", "PD_CONSENT", "PERSONAL_DATA_CONSENT"}:
                    values["consent"] = value.lower() in {"1", "true", "yes", "да"}
        values["crm_contact_id"] = int(raw["id"])
        values["responsible_user_id"] = raw.get("responsible_user_id")
        tags = raw.get("_embedded", {}).get("tags", []) or raw.get("tags", []) or []
        values["tag_names"] = [str(tag.get("name") or "").strip() for tag in tags if tag.get("name")]
        if tags:
            values["group"] = str(tags[0].get("name") or "")[:120]
        values["updated_at"] = raw.get("updated_at")
        values["archived"] = bool(raw.get("is_deleted") or raw.get("deleted_at"))
        embedded = raw.get("_embedded", {}) or {}
        leads = embedded.get("leads") or raw.get("leads") or []
        if isinstance(leads, dict):
            leads = leads.get("items") or leads.get("_embedded", {}).get("leads", []) or []
        if not values["responsible_user_id"] and leads:
            values["responsible_user_id"] = leads[0].get("responsible_user_id")
        pipeline_ids = [x.get("pipeline_id") for x in leads if isinstance(x, dict) and x.get("pipeline_id")]
        status_ids = [x.get("status_id") for x in leads if isinstance(x, dict) and x.get("status_id")]
        if raw.get("pipeline_id"):
            pipeline_ids.append(raw["pipeline_id"])
        if raw.get("status_id"):
            status_ids.append(raw["status_id"])
        values["pipeline_ids"] = list(dict.fromkeys(int(value) for value in pipeline_ids))
        values["status_ids"] = list(dict.fromkeys(int(value) for value in status_ids))
        values["pipeline_names"] = [str(x.get("pipeline_name") or "") for x in leads if isinstance(x, dict) and x.get("pipeline_name")]
        values["status_names"] = [str(x.get("status_name") or x.get("status") or "") for x in leads if isinstance(x, dict) and (x.get("status_name") or x.get("status"))]
        return values

    def contacts(self, page=1, limit=250, ids=None, enrich_missing=False, created_from=None, created_to=None):
        params = {"page": page, "limit": min(250, max(1, limit)), "with": "leads"}
        if ids:
            params["filter[id][]"] = [int(i) for i in ids]
        if created_from:
            params["filter[created_at][from]"] = int(created_from)
        if created_to:
            params["filter[created_at][to]"] = int(created_to)
        data = self.read("/api/v4/contacts", params)
        result = []
        for item in data.get("_embedded", {}).get("contacts", []):
            normalized = self.normalize_contact(item)
            # Some amoCRM accounts omit linked leads from collection responses
            # even with `with=leads`; the detail endpoint returns them.
            if enrich_missing and not normalized["pipeline_ids"] and item.get("id"):
                detail = self.read(f"/api/v4/contacts/{int(item['id'])}", {"with": "leads"})
                detailed = self.normalize_contact(detail)
                for key in ("pipeline_ids", "status_ids", "pipeline_names", "status_names"):
                    if detailed.get(key):
                        normalized[key] = detailed[key]
                if not normalized.get("responsible_user_id"):
                    normalized["responsible_user_id"] = detailed.get("responsible_user_id")
            result.append(normalized)
        return result

    def lead_contacts(self, page=1, limit=250, created_from=None, created_to=None, updated_from=None, updated_to=None, pipeline_id=None, status_id=None):
        """Return unique contacts linked to leads, carrying lead attribution."""
        params = {"page": page, "limit": min(250, max(1, limit)), "with": "contacts"}
        if created_from:
            params["filter[created_at][from]"] = int(created_from)
        if created_to:
            params["filter[created_at][to]"] = int(created_to)
        if updated_from:
            params["filter[updated_at][from]"] = int(updated_from)
        if updated_to:
            params["filter[updated_at][to]"] = int(updated_to)
        if pipeline_id:
            params["filter[statuses][0][pipeline_id]"] = int(pipeline_id)
        if status_id:
            params["filter[statuses][0][status_id]"] = int(status_id)
        data = self.read("/api/v4/leads", params)
        self.last_lead_page_count = len(data.get("_embedded", {}).get("leads", []))
        lead_context = {}
        embedded_contacts = {}
        for lead in data.get("_embedded", {}).get("leads", []):
            pipeline_id = lead.get("pipeline_id")
            stage_id = lead.get("status_id")
            responsible_id = lead.get("responsible_user_id")
            lead_tags = lead.get("_embedded", {}).get("tags", []) or lead.get("tags", []) or []
            lead_tag_names = [str(tag.get("name") or "").strip() for tag in lead_tags if tag.get("name")]
            linked = lead.get("_embedded", {}).get("contacts", []) or []
            for linked_contact in linked:
                contact_id = linked_contact.get("id")
                if not contact_id:
                    continue
                embedded_contacts.setdefault(int(contact_id), linked_contact)
                context = lead_context.setdefault(int(contact_id), {"pipeline_ids": [], "status_ids": [], "pipeline_stages": [], "tag_names": [], "responsible_user_id": None})
                if pipeline_id:
                    context["pipeline_ids"].append(int(pipeline_id))
                if stage_id:
                    context["status_ids"].append(int(stage_id))
                if pipeline_id and stage_id:
                    context["pipeline_stages"].append({"pipeline_id": int(pipeline_id), "stage_id": int(stage_id)})
                context["tag_names"].extend(lead_tag_names)
                context["responsible_user_id"] = context["responsible_user_id"] or responsible_id
        by_id = {}
        contact_ids = list(lead_context)
        for _contact_id, linked_contact in embedded_contacts.items():
            if linked_contact.get("custom_fields_values"):
                normalized = self.normalize_contact(linked_contact)
                by_id[normalized["crm_contact_id"]] = normalized
        for start in range(0, len(contact_ids), 250):
            batch_ids = contact_ids[start : start + 250]
            missing_ids = [contact_id for contact_id in batch_ids if contact_id not in by_id]
            if missing_ids:
                full = self.contacts(ids=missing_ids, limit=250, enrich_missing=False)
                by_id.update({item["crm_contact_id"]: item for item in full})
        for contact_id, context in lead_context.items():
            normalized = by_id.get(contact_id)
            if not normalized:
                continue
            normalized["pipeline_ids"] = list(dict.fromkeys(normalized.get("pipeline_ids", []) + context["pipeline_ids"]))
            normalized["status_ids"] = list(dict.fromkeys(normalized.get("status_ids", []) + context["status_ids"]))
            normalized["pipeline_stages"] = list({
                (pair["pipeline_id"], pair["stage_id"]): pair
                for pair in normalized.get("pipeline_stages", []) + context["pipeline_stages"]
                if pair.get("pipeline_id") and pair.get("stage_id")
            }.values())
            normalized["tag_names"] = list(dict.fromkeys(normalized.get("tag_names", []) + context["tag_names"]))
            if context["responsible_user_id"] and not normalized.get("responsible_user_id"):
                normalized["responsible_user_id"] = context["responsible_user_id"]
        return list(by_id.values())

    def pipelines(self):
        return self.read("/api/v4/leads/pipelines", {"limit": 250}).get("_embedded", {}).get("pipelines", [])

    def pipeline_statuses(self, pipeline_id):
        for pipeline in self.pipelines():
            if int(pipeline.get("id", 0)) != int(pipeline_id):
                continue
            embedded = pipeline.get("_embedded", {}) or {}
            statuses = embedded.get("statuses") or pipeline.get("statuses")
            if isinstance(statuses, list):
                return statuses
        return self.read(f"/api/v4/leads/pipelines/{int(pipeline_id)}/statuses", {"limit": 250}).get("_embedded", {}).get("statuses", [])

    def users(self):
        return self.read("/api/v4/users", {"limit": 250}).get("_embedded", {}).get("users", [])

    def update_contact(self, crm_contact_id, phone=None, name=None):
        payload = {}
        if name is not None:
            payload["name"] = str(name)[:120]
        if phone is not None:
            payload["custom_fields_values"] = [
                {"field_code": "PHONE", "values": [{"value": str(phone), "enum_code": "WORK"}]}
            ]
        if not payload:
            return
        try:
            response = self.client.patch(
                self.url + f"/api/v4/contacts/{int(crm_contact_id)}",
                headers={"Authorization": f"Bearer {self.token}"},
                json=payload,
            )
        except httpx.TransportError as exc:
            raise Retryable("crm_write_failed") from exc
        if response.status_code == 429 or response.status_code >= 500:
            raise Retryable("crm_write_unavailable")
        if not 200 <= response.status_code < 300:
            raise Rejected(f"crm_write_http_{response.status_code}")

    def ensure_contact(self, name, phone, responsible=None):
        digits = phone.lstrip("+")
        for page in range(1, 21):
            contacts = (
                self.read("/api/v4/contacts", {"query": digits, "limit": 250, "page": page})
                .get("_embedded", {})
                .get("contacts", [])
            )
            for contact in contacts:
                for field in contact.get("custom_fields_values") or []:
                    if field.get("field_code") == "PHONE":
                        for value in field.get("values") or []:
                            number = "".join(c for c in str(value.get("value", "")) if c.isdigit())
                            if len(number) == 11 and number.startswith("8"):
                                number = "7" + number[1:]
                            if number == digits:
                                return int(contact["id"])
            if len(contacts) < 250:
                break
        else:
            raise Rejected("crm_contact_search_limit")
        data = {
            "name": name,
            "custom_fields_values": [
                {"field_code": "PHONE", "values": [{"value": phone, "enum_code": "WORK"}]}
            ],
        }
        if responsible:
            data["responsible_user_id"] = responsible
        response = write_request(
            self.client,
            self.url + "/api/v4/contacts",
            headers={"Authorization": f"Bearer {self.token}"},
            json=[data],
        )
        try:
            return int(response.json()["_embedded"]["contacts"][0]["id"])
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            raise DeliveryUnknown() from exc

    def create_task(self, attempt_id, contact_id, due_hours=24, responsible=None, *, entity_type="contacts"):
        from datetime import UTC, datetime, timedelta

        marker = f"ATS#{attempt_id}"
        for page in range(1, 21):
            tasks = (
                self.read(
                    "/api/v4/tasks",
                    {
                        "filter[entity_id]": contact_id,
                        "filter[entity_type]": entity_type,
                        "limit": 250,
                        "page": page,
                    },
                )
                .get("_embedded", {})
                .get("tasks", [])
            )
            if any(marker in str(t.get("text", "")) for t in tasks):
                return
            if len(tasks) < 250:
                break
        else:
            raise Rejected("crm_task_reconciliation_limit")
        task = {
            "text": f"{marker} Обработать результат звонка ATS",
            "entity_id": contact_id,
            "entity_type": entity_type,
            "task_type_id": 1,
            "complete_till": int((datetime.now(UTC) + timedelta(hours=due_hours)).timestamp()),
        }
        if responsible:
            task["responsible_user_id"] = responsible
        write_request(
            self.client,
            self.url + "/api/v4/tasks",
            headers={"Authorization": f"Bearer {self.token}"},
            json=[task],
        )

    def register_call(
        self,
        attempt_id,
        phone,
        status,
        created_at,
        duration=0,
        responsible=None,
        direction="outbound",
        link=None,
        source="ATS",
    ):
        data = {
            "phone": phone.lstrip("+"),
            "direction": direction,
            "duration": duration,
            "source": str(source or "ATS")[:80],
            "call_status": 4 if status == "completed" else 6,
            "call_result": status,
            "created_at": int(created_at.timestamp()),
            "uniq": str(attempt_id),
        }
        if responsible:
            data["responsible_user_id"] = responsible
        if link:
            data["link"] = str(link)[:500]
        write_request(
            self.client,
            self.url + "/api/v4/calls",
            headers={"Authorization": f"Bearer {self.token}"},
            json=[data],
        )

    def close(self):
        self.client.close()


class AMI:
    """One connection, one reader, correlated responses. Asterisk UserEvents carry call UUIDs."""

    def __init__(self, config, on_event):
        self.config, self.on_event = config, on_event
        self.sock = None
        self.reader = None
        self.pending = {}
        self.event_lists = {}
        self.lock = threading.RLock()
        self.write_lock = threading.Lock()

    def update_config(self, config):
        connection_fields = ("ami_host", "ami_port", "ami_tls", "ami_user", "ami_secret")
        with self.lock:
            if any(
                getattr(self.config, field, None) != getattr(config, field, None)
                for field in connection_fields
            ):
                self.close()
            self.config = config

    def connect(self):
        if self.sock is not None:
            return
        raw = socket.create_connection((self.config.ami_host, self.config.ami_port), timeout=5)
        if self.config.ami_tls:
            raw = ssl.create_default_context().wrap_socket(
                raw, server_hostname=self.config.ami_host
            )
        raw.settimeout(None)
        self.sock = raw
        self.reader = threading.Thread(target=self._read, args=(raw,), daemon=True)
        self.reader.start()
        try:
            self.action(
                "Login",
                [
                    ("Username", self.config.ami_user),
                    ("Secret", self.config.ami_secret.get_secret_value()),
                    ("Events", "on"),
                ],
            )
        except Exception:
            self.close()
            raise

    @staticmethod
    def encode(name, params, action_id):
        fields = [("Action", name), ("ActionID", action_id), *params]
        if any("\r" in str(v) or "\n" in str(v) for _, v in fields):
            raise Rejected("ami_header_injection")
        return ("\r\n".join(f"{k}: {v}" for k, v in fields) + "\r\n\r\n").encode()

    def action(self, name, params, action_id=None):
        action_id = action_id or str(uuid4())
        payload = self.encode(name, params, action_id)
        answer = queue.Queue(maxsize=1)
        with self.lock:
            self.pending[action_id] = answer
        try:
            with self.write_lock:
                if not self.sock:
                    raise Retryable("ami_disconnected")
                try:
                    self.sock.sendall(payload)
                except OSError as e:
                    raise DeliveryUnknown(operation=name, phase="send") from e
            try:
                response = answer.get(timeout=10)
            except queue.Empty as e:
                raise DeliveryUnknown(operation=name, phase="response_timeout") from e
            if response.get("Response") != "Success":
                raise Rejected("ami_action_rejected")
            return response
        finally:
            with self.lock:
                self.pending.pop(action_id, None)

    def channels(self):
        """Return only a complete, correlated CoreShowChannels snapshot."""
        action_id = str(uuid4())
        frames = queue.Queue(maxsize=4097)
        with self.lock:
            self.event_lists[action_id] = frames
        try:
            self.action("CoreShowChannels", [], action_id=action_id)
            result = []
            deadline = monotonic() + 10
            while True:
                try:
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise Retryable("ami_channel_snapshot_incomplete")
                    frame = frames.get(timeout=remaining)
                except queue.Empty as exc:
                    raise Retryable("ami_channel_snapshot_incomplete") from exc
                if frame.get("Event") == "CoreShowChannelsComplete":
                    if str(len(result)) != frame.get("ListItems"):
                        raise Retryable("ami_channel_snapshot_incomplete")
                    identities = {(row.get("Channel"), row.get("Uniqueid")) for row in result}
                    if len(identities) != len(result) or any(not all(row) for row in identities):
                        raise Retryable("ami_channel_snapshot_invalid")
                    return result
                if frame.get("Event") != "CoreShowChannel" or len(result) >= 4096:
                    raise Retryable("ami_channel_snapshot_invalid")
                result.append(frame)
        finally:
            with self.lock:
                self.event_lists.pop(action_id, None)

    def _read(self, raw):
        try:
            with raw.makefile("rb") as stream:
                frame, size = {}, 0
                while line := stream.readline(8193):
                    size += len(line)
                    if len(line) > 8192 or size > 65536:
                        raise OSError("AMI frame limit")
                    if line in {b"\r\n", b"\n"}:
                        if "Event" in frame:
                            with self.lock:
                                collector = self.event_lists.get(frame.get("ActionID"))
                            if collector is not None:
                                collector.put_nowait(frame)
                            try:
                                self.on_event(frame)
                            except Exception as exc:
                                import logging

                                logging.getLogger("ats.ami").error(
                                    "ami_event_handler_failed type=%s", type(exc).__name__
                                )
                        elif "Response" in frame:
                            with self.lock:
                                waiter = self.pending.get(frame.get("ActionID"))
                            if waiter:
                                waiter.put_nowait(frame)
                        frame, size = {}, 0
                    elif b":" in line:
                        key, value = line.decode("utf-8", "replace").split(":", 1)
                        frame[key.strip()] = value.strip()
        except (OSError, ValueError, queue.Full):
            import logging

            logging.getLogger("ats.ami").warning("ami_reader_disconnected")
        finally:
            with self.lock:
                if self.sock is raw:
                    self.sock = None
            raw.close()

    def originate(self, attempt_id, phone, caller_id=None, media=False, operator_ext=""):
        from ats.amd import variables as amd_variables
        from ats.schemas import phone_e164

        phone = phone_e164(phone)
        config = self.config
        context = getattr(config, "ami_context", "ats-beta")
        answer_context = getattr(config, "ami_answer_context", "ats-beta-answer")
        trunk = getattr(config, "ami_trunk", "mcm")
        prefix = getattr(config, "ami_cli_endpoint_prefix", "")
        if prefix:
            if prefix != "mcm-cli-" or not re.fullmatch(r"[0-9]{10}", str(caller_id or "")):
                raise Rejected("ami_caller_identity_not_verified")
            trunk = f"{prefix}{caller_id}"
        tech = getattr(config, "ami_tech", "PJSIP")
        self.connect()
        if prefix:
            if tech != "PJSIP":
                raise Rejected("ami_cli_requires_pjsip")
            try:
                self.action("PJSIPShowEndpoint", [("Endpoint", trunk)])
            except Rejected as exc:
                raise Rejected("ami_endpoint_unavailable") from exc
        self.action(
            "Originate",
            [
                ("Channel", f"Local/{phone}@{context}/n"),
                ("Context", answer_context),
                ("Exten", "s"),
                ("Priority", "1"),
                ("Timeout", "30000"),
                ("Async", "true"),
                ("CallerID", caller_id or config.ami_caller_id),
                ("Variable", f"__ATS_ATTEMPT_ID={attempt_id}"),
                ("Variable", f"__ATS_MEDIA={int(media)}"),
                ("Variable", f"__ATS_OPERATOR_EXT={operator_ext}"),
                ("Variable", f"__ATS_TRUNK={trunk}"),
                ("Variable", f"__ATS_TECH={tech}"),
                *amd_variables(config),
            ],
            action_id=str(attempt_id),
        )
        return str(attempt_id)

    def originate_callback(self, attempt_id, operator_phone, customer_phone, caller_id, endpoint):
        from ats.amd import variables as amd_variables
        from ats.schemas import phone_e164

        operator_phone, customer_phone = phone_e164(operator_phone), phone_e164(customer_phone)
        config = self.config
        if (
            not re.fullmatch(r"\+7[0-9]{10}", operator_phone)
            or not re.fullmatch(r"\+7[0-9]{10}", customer_phone)
            or operator_phone == customer_phone
            or not re.fullmatch(r"[0-9]{10}", caller_id)
            or config.ami_cli_endpoint_prefix != "mcm-cli-" or config.ami_tech != "PJSIP"
            or endpoint != f"mcm-cli-{caller_id}"
        ):
            raise Rejected("callback_route_invalid")
        self.connect()
        try:
            self.action("PJSIPShowEndpoint", [("Endpoint", endpoint)])
        except Rejected as exc:
            raise Rejected("ami_endpoint_unavailable") from exc
        self.action("Originate", [
            ("Channel", f"Local/{operator_phone}@ats-beta-callback-operator/n"),
            ("Context", "ats-beta-callback-customer"), ("Exten", "s"), ("Priority", "1"),
            ("Timeout", "30000"), ("Async", "true"), ("CallerID", caller_id),
            ("Variable", f"__ATS_ATTEMPT_ID={attempt_id}"),
            ("Variable", f"__ATS_CUSTOMER_PHONE={customer_phone}"),
            ("Variable", f"__ATS_TRUNK={endpoint}"),
            ("Variable", f"__ATS_CALLBACK_MAX_SECONDS={config.callback_max_seconds}"),
            ("Variable", f"__ATS_RECORD_CALLBACK={int(config.ami_record_calls)}"),
            *amd_variables(config),
        ], action_id=str(attempt_id))
        return str(attempt_id)

    def originate_browser(self, attempt_id, operator_id, customer_phone, caller_id, endpoint, device, token):
        from ats.amd import variables as amd_variables
        from ats.schemas import phone_e164

        customer_phone = phone_e164(customer_phone)
        if (
            not re.fullmatch(r"\+7[0-9]{10}", customer_phone)
            or not re.fullmatch(r"[0-9]{10}", caller_id)
            or not re.fullmatch(r"ats-web-[a-f0-9]{12,32}", device)
            or not re.fullmatch(r"[a-f0-9]{48}", token)
            or endpoint != "mcm-cli-" + caller_id
            or self.config.ami_tech != "PJSIP" or self.config.ami_cli_endpoint_prefix != "mcm-cli-"
        ):
            raise Rejected("callback_route_invalid")
        self.connect()
        for target in (endpoint, device):
            try:
                self.action("PJSIPShowEndpoint", [("Endpoint", target)])
            except Rejected as exc:
                raise Rejected("ami_endpoint_unavailable") from exc
        try:
            contacts = self.action("Getvar", [("Variable", f"PJSIP_DIAL_CONTACTS({device})")]).get("Value", "")
        except Rejected as exc:
            raise Rejected("browser_registration_check_failed") from exc
        if not contacts.strip():
            raise Rejected("browser_not_registered")
        self.action("Originate", [
            ("Channel", f"Local/{operator_id}@ats-beta-callback-browser/n"),
            ("Context", "ats-beta-callback-customer"), ("Exten", "s"), ("Priority", "1"),
            ("Timeout", "30000"), ("Async", "true"), ("CallerID", caller_id),
            ("Variable", f"__ATS_ATTEMPT_ID={attempt_id}"),
            ("Variable", f"__ATS_CUSTOMER_PHONE={customer_phone}"),
            ("Variable", f"__ATS_TRUNK={endpoint}"), ("Variable", "__ATS_BROWSER_CALL=1"),
            ("Variable", f"__ATS_OPERATOR_ENDPOINT={device}"),
            ("Variable", f"__ATS_OPERATOR_CALL_TOKEN={token}"),
            ("Variable", f"__ATS_CALLBACK_MAX_SECONDS={self.config.callback_max_seconds}"),
            ("Variable", f"__ATS_RECORD_CALLBACK={int(self.config.ami_record_calls)}"),
            *amd_variables(self.config),
        ], action_id=str(attempt_id))
        return str(attempt_id)

    def close(self):
        with self.lock:
            raw, self.sock = self.sock, None
        if raw:
            try:
                raw.shutdown(socket.SHUT_RDWR)
            except OSError:
                import logging

                logging.getLogger("ats.ami").debug("ami_socket_already_closed")
            raw.close()
