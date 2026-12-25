from functools import lru_cache
from typing import Literal
from uuid import UUID

from pydantic import AliasChoices, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ATS_", env_file=".env", env_ignore_empty=True, extra="ignore", populate_by_name=True
    )
    database_url: str
    # Deployment identity is deliberately explicit so health checks and
    # operators can distinguish the pre-production instance from legacy ATS.
    deployment: Literal["preprod", "production"] = "preprod"
    instance_name: str = Field(default="ats-preprod", pattern=r"^[a-zA-Z0-9_.-]{1,64}$")
    secure_cookies: bool = True
    public_origin: str = "https://ats.example.invalid"
    session_hours: int = Field(default=8, ge=1, le=24)
    live_calls_enabled: bool = False
    telephony_tenant_id: UUID | None = None
    test_destinations: str = ""
    ami_host: str = "127.0.0.1"
    ami_port: int = 5039
    ami_tls: bool = True
    ami_user: str = "ats-beta"
    ami_secret: SecretStr = SecretStr("")
    ami_caller_id: str = Field(default="", pattern=r"^(|[0-9]{10})$")
    ami_trunk: str = Field(default="mcm", pattern=r"^[a-zA-Z0-9_.-]{1,80}$")
    ami_cli_endpoint_prefix: str = Field(default="", pattern=r"^(|mcm-cli-)$")
    ami_operator_number_map: dict[str, list[str]] = Field(default_factory=dict)
    ami_tech: str = Field(default="PJSIP", pattern=r"^(PJSIP|SIP)$")
    ami_context: str = Field(default="ats-beta", pattern=r"^[a-zA-Z0-9_.-]{1,80}$")
    ami_answer_context: str = Field(
        default="ats-beta-answer", pattern=r"^[a-zA-Z0-9_.-]{1,80}$"
    )
    ami_number_format: str = Field(default="ru8", pattern=r"^(ru8|e164|d10)$")
    ami_caller_id_format: str = Field(default="d10", pattern=r"^(d10|ru8|e164)$")
    ami_dial_prefix: str = Field(default="", pattern=r"^[0-9]{0,10}$")
    ami_play_message: bool = True
    ami_record_calls: bool = True
    ami_amd_enabled: bool = False
    ami_amd2_enabled: bool = False
    ami_amd_initial_silence_ms: int = Field(default=2500, ge=100, le=10000)
    ami_amd_greeting_ms: int = Field(default=1500, ge=100, le=10000)
    ami_amd_after_greeting_silence_ms: int = Field(default=800, ge=100, le=5000)
    ami_amd_total_analysis_ms: int = Field(default=5000, ge=500, le=10000)
    ami_amd_min_word_ms: int = Field(default=100, ge=20, le=1000)
    ami_amd_between_words_ms: int = Field(default=50, ge=10, le=1000)
    ami_amd_max_words: int = Field(default=3, ge=1, le=50)
    ami_amd_silence_threshold: int = Field(default=256, ge=1, le=32767)
    ami_amd_max_word_ms: int = Field(default=5000, ge=100, le=15000)
    callback_enabled: bool = False
    callback_max_seconds: int = Field(default=3600, ge=60, le=7200)
    webrtc_enabled: bool = False
    webrtc_wss_url: str = ""
    webrtc_sip_domain: str = ""
    webrtc_ice_servers: list[dict] = Field(default_factory=list)
    webrtc_turn_urls: list[str] = Field(default_factory=list)
    webrtc_turn_secret: SecretStr = SecretStr("")
    widget_call_ttl_seconds: int = Field(default=180, ge=30, le=600)
    megafon_url: str = ""
    megafon_api_key: SecretStr = SecretStr("")
    megafon_crm_token: SecretStr = SecretStr("")
    megafon_user: str = ""
    amo_url: str = ""
    amo_access_token: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices("ATS_AMOCRM_TOKEN", "ATS_AMO_ACCESS_TOKEN"),
    )
    amo_webhook_token: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices("ATS_AMOCRM_WEBHOOK_TOKEN", "ATS_AMO_WEBHOOK_TOKEN"),
    )
    amo_tenant_id: UUID | None = None
    crm_enabled: bool = False
    worker_poll_seconds: float = Field(default=1, ge=0.05, le=60)
    recordings_dir: str = "var/recordings"
    inbound_enabled: bool = False
    inbound_contexts: str = "from-mcm,ats-in"
    media_enabled: bool = False
    media_dir: str = "/var/lib/ats-beta-media"
    asterisk_recordings_dir: str = "/var/spool/asterisk/monitor/ats-beta"
    recording_max_file_mb: int = Field(default=256, ge=10, le=2048)
    connection_encryption_key: SecretStr = SecretStr("")
    events_enabled: bool = True

    @model_validator(mode="after")
    def validate_live(self):
        if self.inbound_enabled and not self.telephony_tenant_id:
            raise ValueError("Inbound calls require a tenant binding")
        if self.live_calls_enabled and not self.telephony_tenant_id:
            raise ValueError("Live calls require a tenant binding")
        if self.live_calls_enabled and self.deployment != "production" and not self.destinations:
            raise ValueError("Preprod live calls require explicit test destinations")
        if not self.ami_tls and self.ami_host not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("Remote AMI requires TLS; use a local secured tunnel otherwise")
        # The access token can also live encrypted in the tenant's ConnectionProfile.
        # Its availability is checked after that overlay, by the CRM adapter.
        if self.crm_enabled and not self.amo_tenant_id:
            raise ValueError("CRM requires an explicit tenant binding")
        return self

    @property
    def destinations(self) -> set[str]:
        return {p.strip() for p in self.test_destinations.split(",") if p.strip()}

    def destination_allowed(self, phone: str) -> bool:
        """Production uses consent/blocklist checks; preprod keeps an allowlist."""
        return self.deployment == "production" or phone in self.destinations


@lru_cache
def settings() -> Settings:
    return Settings()
