from pydantic_settings import BaseSettings
from pydantic import Field, AnyUrl
from typing import Optional, List, Dict


class Settings(BaseSettings):
    # Core
    environment: str = Field(default="dev", alias="ENVIRONMENT")
    app_name: str = Field(default="MK Hub API")
    tz_default: str = Field(default="America/Vancouver", alias="TZ_DEFAULT")

    # Server
    host: str = Field(default="0.0.0.0")
    port: int = Field(default=8000)
    # Number of trusted reverse-proxy hops in front of the API (used for safe X-Forwarded-For IP parsing)
    trusted_proxy_count: int = Field(default=1, alias="TRUSTED_PROXY_COUNT")

    # Database
    database_url: str = Field(
        default="sqlite:///./var/dev.db",
        alias="DATABASE_URL",
        description="e.g., postgresql+psycopg2://user:pass@host:5432/db",
    )
    auto_create_db: bool = Field(default=True, alias="AUTO_CREATE_DB")

    # JWT
    jwt_secret: str = Field(default="change-me", alias="JWT_SECRET")
    jwt_algorithm: str = Field(default="HS256")
    jwt_ttl_seconds: int = Field(default=60 * 60 * 12, alias="JWT_TTL")  # 12 hours
    refresh_ttl_seconds: int = Field(default=60 * 60 * 24 * 14, alias="REFRESH_TTL")  # 14d

    # Storage
    storage_provider: str = Field(default="blob", alias="STORAGE_PROVIDER")
    azure_blob_connection: Optional[str] = Field(default=None, alias="AZURE_BLOB_CONNECTION")
    azure_blob_container: Optional[str] = Field(default=None, alias="AZURE_BLOB_CONTAINER")

    # Integrations
    graph_app_client_id: Optional[str] = Field(default=None, alias="GRAPH_APP_CLIENT_ID")
    graph_app_tenant_id: Optional[str] = Field(default=None, alias="GRAPH_APP_TENANT_ID")
    graph_app_client_secret: Optional[str] = Field(default=None, alias="GRAPH_APP_CLIENT_SECRET")

    dataforma_api_key: Optional[str] = Field(default=None, alias="DATAFORMA_API_KEY")
    dataforma_service_code: Optional[str] = Field(default=None, alias="DATAFORMA_SERVICE_CODE")

    bamboohr_subdomain: Optional[str] = Field(default=None, alias="BAMBOOHR_SUBDOMAIN")
    bamboohr_api_key: Optional[str] = Field(default=None, alias="BAMBOOHR_API_KEY")

    # Google Maps / Places
    google_places_api_key: Optional[str] = Field(default=None, alias="GOOGLE_PLACES_API_KEY")

    # Invoice product suggestions. Empty key keeps the local PDF parser.
    openai_api_key: Optional[str] = Field(default=None, alias="OPENAI_API_KEY")
    openai_model: str = Field(default="gpt-4o-mini", alias="OPENAI_MODEL")

    # Mail / Public
    public_base_url: str = Field(default="http://localhost:8000", alias="PUBLIC_BASE_URL")
    # Public origin of the Metals website SPA (no trailing slash). Default: {PUBLIC_BASE_URL}/website
    # Local Vite: METALS_WEBSITE_PUBLIC_URL=http://localhost:5175/website
    metals_website_public_url: Optional[str] = Field(default=None, alias="METALS_WEBSITE_PUBLIC_URL")
    # Comma-separated internal staff emails notified on new MK Metals quote/order submissions.
    metals_notification_emails: Optional[str] = Field(default=None, alias="METALS_NOTIFICATION_EMAILS")
    smtp_host: Optional[str] = Field(default=None, alias="SMTP_HOST")
    smtp_port: int = Field(default=587, alias="SMTP_PORT")
    smtp_username: Optional[str] = Field(default=None, alias="SMTP_USERNAME")
    smtp_password: Optional[str] = Field(default=None, alias="SMTP_PASSWORD")
    smtp_tls: bool = Field(default=True, alias="SMTP_TLS")
    mail_from: Optional[str] = Field(default=None, alias="MAIL_FROM")

    # Inbound email (SendGrid Inbound Parse → project/opportunity Notes)
    # Webhook is disabled when secret is empty. Pass secret via header X-Inbound-Email-Secret or ?secret=.
    inbound_email_webhook_secret: Optional[str] = Field(default=None, alias="INBOUND_EMAIL_WEBHOOK_SECRET")
    # Comma-separated recipient addresses that route to project Notes (e.g. notes@mackkirk.com).
    inbound_email_notes_addresses: str = Field(
        default="notes@mackkirk.com",
        alias="INBOUND_EMAIL_NOTES_ADDRESSES",
    )
    # Comma-separated sender domains allowed to create notes.
    inbound_email_allowed_domains: str = Field(
        default="mackkirk.com,mackkirkroofing.com",
        alias="INBOUND_EMAIL_ALLOWED_DOMAINS",
    )
    # report_categories value used for inbound notes (seed: client-communication-log).
    inbound_email_notes_category_id: str = Field(
        default="client-communication-log",
        alias="INBOUND_EMAIL_NOTES_CATEGORY_ID",
    )
    inbound_email_max_attachments: int = Field(default=10, alias="INBOUND_EMAIL_MAX_ATTACHMENTS")
    inbound_email_max_attachment_mb: int = Field(default=20, alias="INBOUND_EMAIL_MAX_ATTACHMENT_MB")

    # Windows Sage companion (Time Slips). Header: X-Sage-Companion-Secret
    sage_companion_secret: Optional[str] = Field(default=None, alias="SAGE_COMPANION_SECRET")

    # Feature flags
    feature_flags_json: str = Field(default="{}", alias="FEATURE_FLAGS")
    signature_restricted_mode: bool = Field(default=False, alias="SIGNATURE_RESTRICTED_MODE")
    signature_builder_blocking_enabled: bool = Field(
        default=False, alias="SIGNATURE_BUILDER_BLOCKING_ENABLED"
    )

    # Rate limit
    rate_limit: str = Field(default="100/minute")

    # CORS: comma-separated origins (e.g. "https://mkhub2.onrender.com"). Use "*" for allow all (dev).
    allowed_origins: str = Field(
        default="*",
        alias="ALLOWED_ORIGINS",
        description="Comma-separated origins for CORS, or * for allow all",
    )

    # Upload: max file size in MB (enforced in upload-proxy and when Content-Length is present)
    upload_max_mb: int = Field(default=50, alias="UPLOAD_MAX_MB")

    # Dispatch & Time Tracking
    geo_radius_m_default: int = Field(default=150, alias="GEO_RADIUS_M_DEFAULT")
    tolerance_window_min: int = Field(default=30, alias="TOLERANCE_WINDOW_MIN")
    default_break_min: int = Field(default=30, alias="DEFAULT_BREAK_MIN")
    gps_accuracy_risk_m: int = Field(default=100, alias="GPS_ACCURACY_RISK_M")
    require_reason_min_chars: int = Field(default=15, alias="REQUIRE_REASON_MIN_CHARS")
    allow_supervisor_autoapprove_when_on_site: bool = Field(default=True, alias="ALLOW_SUPERVISOR_AUTOAPPROVE")
    enable_push: bool = Field(default=True, alias="ENABLE_PUSH")
    enable_email: bool = Field(default=True, alias="ENABLE_EMAIL")

    # PDF Image Optimization
    pdf_image_optimize_enabled: bool = Field(default=True, alias="PDF_IMAGE_OPTIMIZE_ENABLED")
    pdf_image_max_dim_cover: int = Field(default=1600, alias="PDF_IMAGE_MAX_DIM_COVER")
    # Align with proposal section JPEG exports (~2048px long side); safety net for PDF CPU/memory.
    pdf_image_max_dim_section: int = Field(default=2200, alias="PDF_IMAGE_MAX_DIM_SECTION")
    pdf_image_max_dim_thumb: int = Field(default=900, alias="PDF_IMAGE_MAX_DIM_THUMB")
    pdf_image_jpeg_quality_cover: int = Field(default=80, alias="PDF_IMAGE_JPEG_QUALITY_COVER")
    pdf_image_jpeg_quality_section: int = Field(default=75, alias="PDF_IMAGE_JPEG_QUALITY_SECTION")
    pdf_image_jpeg_quality_thumb: int = Field(default=70, alias="PDF_IMAGE_JPEG_QUALITY_THUMB")

    # Document creator (project documents) PDF: embed rasters near the on-page size instead of full camera resolution.
    # Prefer ≥200 DPI + no chroma subsample so full-page template backgrounds (text-as-image) stay sharp when signing.
    pdf_document_raster_dpi: float = Field(default=220.0, alias="PDF_DOCUMENT_RASTER_DPI")
    pdf_document_jpeg_quality: int = Field(default=88, alias="PDF_DOCUMENT_JPEG_QUALITY")
    pdf_document_raster_max_side_px: int = Field(default=4096, alias="PDF_DOCUMENT_RASTER_MAX_SIDE_PX")

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = False


settings = Settings()

