"""Bounded, opt-in observations; AMD never changes call outcome or hangs up a call."""

import re
import stat
import time
from pathlib import Path
from uuid import UUID

# public profile name: (default, minimum, maximum), in AMD's positional order.
OPTIONS = {
    "amd_initial_silence_ms": (2500, 100, 10000),
    "amd_greeting_ms": (1500, 100, 10000),
    "amd_after_greeting_silence_ms": (800, 100, 5000),
    "amd_total_analysis_ms": (5000, 500, 10000),
    "amd_min_word_ms": (100, 20, 1000),
    "amd_between_words_ms": (50, 10, 1000),
    "amd_max_words": (3, 1, 50),
    "amd_silence_threshold": (256, 1, 32767),
    "amd_max_word_ms": (5000, 100, 15000),
}
FINAL = {"HUMAN", "MACHINE", "NOTSURE", "HANGUP", "UNAVAILABLE"}
UNCERTAIN = {"NOTSURE", "HANGUP", "UNAVAILABLE"}


def answer_type(status, terminal=False):
    if status == "checking" and terminal:
        return "unknown"
    return {"HUMAN": "human", "MACHINE": "robot", "checking": "checking"}.get(
        status, "unknown" if status in UNCERTAIN else "not_checked")


def shadow_ready(config):
    """Only capture while the local, tenant-bound analyzer reports capacity."""
    if not (getattr(config, "ami_amd2_enabled", False) and config.ami_record_calls and config.telephony_tenant_id):
        return False
    try:
        folder = Path(config.asterisk_recordings_dir) / "amd2"
        marker = folder / f".ready-{config.telephony_tenant_id}"
        info = marker.lstat()
        return not folder.is_symlink() and stat.S_ISREG(info.st_mode) and 0 <= time.time() - info.st_mtime < 30
    except (OSError, ValueError):
        return False


def variables(config):
    if not getattr(config, "ami_amd_enabled", False):
        return []
    # AMI Variable headers can split comma-separated values. Pass each bounded
    # integer separately rather than an AMD argument string in a header.
    headers = [("Variable", "__ATS_AMD_ENABLED=1"),
               ("Variable", f"__ATS_RECORD_AMD={int(config.ami_record_calls)}")]
    if shadow_ready(config):
        headers.append(("Variable", "__ATS_AMD2=1"))
    headers.extend(("Variable", f"__ATS_{key.upper()}={getattr(config, 'ami_' + key)}") for key in OPTIONS)
    return headers


def prepare(db, attempt, config):
    from ats.models import AnswerDetection

    if attempt.route != "multicom_ami" or not config.ami_amd_enabled:
        return
    endpoint = config.ami_cli_endpoint_prefix + attempt.caller_number if config.ami_cli_endpoint_prefix else config.ami_trunk
    parameters = {"ami_" + key: getattr(config, "ami_" + key) for key in OPTIONS}
    if (attempt.call_flow in {"mobile_callback", "browser_callback"} and config.ami_amd2_enabled
            and attempt.tenant_id == config.telephony_tenant_id and config.ami_record_calls):
        parameters["amd2_capture"] = "requested" if shadow_ready(config) else "offline"
    db.add(AnswerDetection(attempt_id=attempt.id, tenant_id=attempt.tenant_id,
                          endpoint=f"{config.ami_tech}/{endpoint}-",
                          parameters=parameters))


def frozen_config(config, detection):
    return config.model_copy(update={"ami_amd_enabled": detection is not None,
        "ami_amd2_enabled": bool(detection and detection.parameters.get("amd2_capture") == "requested"
                                 and config.ami_amd2_enabled and config.ami_amd_enabled and config.ami_record_calls),
        **{key: value for key, value in (detection.parameters if detection else {}).items()
           if key in {"ami_" + option for option in OPTIONS}}})


def handle_frame(factory, tenant_id, frame):
    if frame.get("Event") != "UserEvent" or frame.get("UserEvent") != "ATSAMD":
        return False
    from sqlalchemy import select

    from ats.models import AnswerDetection, Attempt, CallLeg, Tenant, now
    from ats.workspace_service import event

    if not tenant_id or frame.get("Leg") != "customer":
        return True
    try:
        ident = UUID(frame.get("AttemptID", ""))
    except (ValueError, TypeError, AttributeError):
        return True
    phase = frame.get("Phase")
    status, cause = frame.get("AMDStatus", ""), frame.get("AMDCause", "")
    if phase not in {"started", "result"} or (phase == "result" and status not in FINAL):
        return True
    if not re.fullmatch(r"(?:HUMAN|LONGGREETING|INITIALSILENCE|MAXWORDS|MAXWORDLENGTH|TOOLONG|NOAUDIODATA)(?:-[0-9]+){0,3}|NO_RESULT|APP_UNAVAILABLE|CHANNEL_HANGUP", cause):
        cause = "NO_RESULT"
    with factory.begin() as db:
        # Match the allocator/callback lock order when hangup reconciliation
        # below releases tenant channels and the reserved operator.
        db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
        attempt = db.scalar(select(Attempt).where(Attempt.id == ident, Attempt.tenant_id == tenant_id).with_for_update())
        detection = db.get(AnswerDetection, ident, with_for_update=True)
        if not attempt or attempt.route != "multicom_ami" or not detection or detection.tenant_id != tenant_id:
            return True
        if frame.get("ObservationMode", "") not in {"", "parallel"}:
            return True
        parallel = frame.get("ObservationMode") == "parallel"
        observer = None
        if parallel:
            observer = {"mode": "parallel", "channel": str(frame.get("Channel", "")),
                        "uniqueid": str(frame.get("Uniqueid", ""))}
            if (not observer["channel"].startswith(f"Local/{ident}@ats-beta-amd-spy-")
                or not observer["channel"].endswith(";1") or len(observer["channel"]) > 160
                or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", observer["uniqueid"])):
                return True
            previous = detection.parameters.get("observer")
            if (previous and previous != observer) or (phase == "result" and not previous):
                return True
            channel, uniqueid = str(frame.get("ObservedChannel", "")), str(frame.get("ObservedUniqueid", ""))
        else:
            if detection.parameters.get("observer"):
                return True
            channel, uniqueid = str(frame.get("Channel", "")), str(frame.get("Uniqueid", ""))
        if (len(channel) > 160 or not channel.startswith(detection.endpoint)
            or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", uniqueid)):
            return True
        if attempt.call_flow in {"browser_callback", "mobile_callback"}:
            leg = db.scalar(select(CallLeg).where(CallLeg.attempt_id == ident, CallLeg.tenant_id == tenant_id,
                                                  CallLeg.role == "customer"))
            if not leg or leg.channel != channel or leg.uniqueid != uniqueid or not leg.answered_at:
                return True
        if detection.channel and (detection.channel != channel or detection.uniqueid != uniqueid):
            return True
        if detection.finished_at:
            return True  # Duplicate/final hangup reports never replace the first observation.
        if phase == "started":
            if detection.started_at:
                return True
            detection.channel, detection.uniqueid = channel, uniqueid
            if observer:
                detection.parameters = {**detection.parameters, "observer": observer}
            detection.status, detection.started_at = "checking", now()
            event(db, attempt, "amd_checking")
        elif detection.started_at:
            detection.status, detection.cause, detection.finished_at = status, cause[:120], now()
            if (not parallel and status == "HANGUP" and attempt.status == "failed" and not attempt.bridged_at
                and attempt.reason in {"", "customer_unavailable", "callback_originate_failed"}):
                attempt.reason = "customer_ended_during_amd"
            if not parallel and status == "HANGUP" and attempt.call_flow in {"mobile_callback", "browser_callback"} and not attempt.bridged_at:
                # The called channel's hangup handler can report after the
                # caller's terminal event. Reconcile that order from actual
                # hangup evidence instead of leaving a false completed claim.
                from ats.callbacks import _finish_if_proven

                pending = attempt.pending_terminal or {}
                if pending.get("state") == "completed" and not pending.get("conflict"):
                    attempt.pending_terminal = {"state": "failed", "reason": "customer_ended_during_amd", "source": "asterisk_amd_hangup"}
                _finish_if_proven(db, attempt)
            event(db, attempt, "amd_result", f"{status}:{detection.cause}")
    return True
