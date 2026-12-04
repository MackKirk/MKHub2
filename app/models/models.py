import uuid
from datetime import date, datetime
from typing import Optional, List

from sqlalchemy import (
    Column,
    String,
    DateTime,
    Date,
    Time,
    Boolean,
    ForeignKey,
    Table,
    Integer,
    SmallInteger,
    Float,
    Numeric,
    JSON,
    UniqueConstraint,
    BigInteger,
    Text,
    Index,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship, Mapped, mapped_column

from ..db import Base


def uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


# Association table for many-to-many User<->Role
user_roles = Table(
    "user_roles",
    Base.metadata,
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("role_id", UUID(as_uuid=True), ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    UniqueConstraint("user_id", "role_id", name="uq_user_role"),
)

# Association table for many-to-many Task<->User (assignees)
task_assignees = Table(
    "task_assignees",
    Base.metadata,
    Column("task_id", UUID(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    UniqueConstraint("task_id", "user_id", name="uq_task_user"),
)

# Association table for many-to-many User<->Division (SettingItem)
user_divisions = Table(
    "user_divisions",
    Base.metadata,
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("division_id", UUID(as_uuid=True), ForeignKey("setting_items.id", ondelete="CASCADE"), primary_key=True),
    UniqueConstraint("user_id", "division_id", name="uq_user_division"),
)


class Role(Base):
    __tablename__ = "roles"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(String(255))
    permissions: Mapped[Optional[dict]] = mapped_column(JSON, default=dict)

    users = relationship("User", secondary=user_roles, back_populates="roles")


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = uuid_pk()
    username: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    email_personal: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    email_corporate: Mapped[Optional[str]] = mapped_column(String(255), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    permissions_override: Mapped[Optional[dict]] = mapped_column(JSON)
    # Dispatch & Time Tracking fields
    mobile: Mapped[Optional[str]] = mapped_column(String(50))  # Mobile phone for notifications
    preferred_notification: Mapped[Optional[dict]] = mapped_column(JSON)  # Notification preferences {push: bool, email: bool, quiet_hours: dict}
    status: Mapped[Optional[str]] = mapped_column(String(50), default="active")  # User status: active|inactive|suspended
    # Incremented on logout / password reset / deactivate so outstanding access JWTs die immediately.
    session_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    roles = relationship("Role", secondary=user_roles, back_populates="users")
    divisions = relationship("SettingItem", secondary="user_divisions", backref="users")


class UserHomeDashboard(Base):
    """Per-user home dashboard layout and widgets (react-grid-layout format)."""
    __tablename__ = "user_home_dashboard"

    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, nullable=False)
    layout: Mapped[Optional[list]] = mapped_column(JSON)  # [{ i, x, y, w, h }]
    widgets: Mapped[Optional[list]] = mapped_column(JSON)  # [{ id, type, title?, config? }]
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class UserListPreferences(Base):
    """Per-user list UI preferences (e.g. opportunity status chip selection by business line)."""
    __tablename__ = "user_list_preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, nullable=False
    )
    data: Mapped[Optional[dict]] = mapped_column(JSON)  # { opportunity_status_ids: { construction: [], repairs: [] } }
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class UserDocumentEditorPreferences(Base):
    """Per-user document editor customization (e.g. how inline text editing ends)."""
    __tablename__ = "user_document_editor_preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, nullable=False
    )
    data: Mapped[Optional[dict]] = mapped_column(
        JSON
    )  # { text_edit_exit, snap_to_guides, show_drag_guides, default_zoom }
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class UsernameReservation(Base):
    __tablename__ = "username_reservations"

    id: Mapped[uuid.UUID] = uuid_pk()
    username: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    email_personal: Mapped[str] = mapped_column(String(255), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Invite(Base):
    __tablename__ = "invites"

    id: Mapped[uuid.UUID] = uuid_pk()
    email_personal: Mapped[str] = mapped_column(String(255), nullable=False)
    token: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    suggested_username: Mapped[Optional[str]] = mapped_column(String(100))
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    division_ids: Mapped[Optional[list]] = mapped_column(JSON)  # Array of department (HR division) UUIDs as strings
    project_division_ids: Mapped[Optional[list]] = mapped_column(JSON)  # Array of project division UUIDs as strings
    document_ids: Mapped[Optional[list]] = mapped_column(JSON)  # null = all hiring_package; [] = none; [ids] = subset
    additional_documents: Mapped[Optional[list]] = mapped_column(JSON)  # [{source, id, name}] document_type | onboarding_base
    onboarding_requirements: Mapped[Optional[dict]] = mapped_column(JSON)
    first_name: Mapped[Optional[str]] = mapped_column(String(100))
    last_name: Mapped[Optional[str]] = mapped_column(String(100))
    phone: Mapped[Optional[str]] = mapped_column(String(100))
    job_title: Mapped[Optional[str]] = mapped_column(String(255))
    hire_date: Mapped[Optional[str]] = mapped_column(String(50))
    work_email: Mapped[Optional[str]] = mapped_column(String(255))
    work_phone: Mapped[Optional[str]] = mapped_column(String(100))
    manager_user_id: Mapped[Optional[str]] = mapped_column(String(64))
    pay_rate: Mapped[Optional[str]] = mapped_column(String(100))
    pay_type: Mapped[Optional[str]] = mapped_column(String(50))
    employment_type: Mapped[Optional[str]] = mapped_column(String(50))
    # Client IP of the admin who created the invite (certificate Requested audit).
    created_from_ip: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"))
    jti: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PasswordReset(Base):
    __tablename__ = "password_resets"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"))
    token: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class PortalHubUser(Base):
    """Hub customer portal identity (never mixed with staff User or Metals website accounts)."""

    __tablename__ = "portal_hub_users"

    id: Mapped[uuid.UUID] = uuid_pk()
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[Optional[str]] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    session_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class PortalMetalsUser(Base):
    """Mack Kirk Metals website customer identity (isolated from Hub portal)."""

    __tablename__ = "portal_metals_users"

    id: Mapped[uuid.UUID] = uuid_pk()
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[Optional[str]] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    email_verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    session_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class PortalMetalsEmailVerification(Base):
    """Single-use hashed email verification tokens for MK Metals website accounts."""

    __tablename__ = "portal_metals_email_verifications"

    id: Mapped[uuid.UUID] = uuid_pk()
    metals_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("portal_metals_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)


class PortalMetalsRefreshToken(Base):
    __tablename__ = "portal_metals_refresh_tokens"

    id: Mapped[uuid.UUID] = uuid_pk()
    metals_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("portal_metals_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    jti: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PortalMetalsPasswordReset(Base):
    """Password reset tokens for Metals website accounts only (SHA-256 hashed)."""

    __tablename__ = "portal_metals_password_resets"

    id: Mapped[uuid.UUID] = uuid_pk()
    metals_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("portal_metals_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Legacy plaintext column retained nullable for safe schema rollout; new tokens store NULL here.
    token: Mapped[Optional[str]] = mapped_column(String(128), unique=True, index=True, nullable=True)
    token_hash: Mapped[Optional[str]] = mapped_column(String(64), unique=True, index=True, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class PortalHubMembership(Base):
    """Links a portal user to a CRM Client (company)."""

    __tablename__ = "portal_hub_memberships"
    __table_args__ = (UniqueConstraint("portal_user_id", "client_id", name="uq_portal_hub_membership_user_client"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    portal_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("portal_hub_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    client_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(50), nullable=False, default="member")
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="active")  # active|revoked
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class PortalHubInvite(Base):
    """Staff invite for a customer contact to join the Hub client portal."""

    __tablename__ = "portal_hub_invites"

    id: Mapped[uuid.UUID] = uuid_pk()
    token: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    client_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    invited_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="pending")  # pending|accepted|revoked|expired
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class PortalHubRefreshToken(Base):
    __tablename__ = "portal_hub_refresh_tokens"

    id: Mapped[uuid.UUID] = uuid_pk()
    portal_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("portal_hub_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    jti: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PortalMetalsMembership(Base):
    """Links a Metals website user to a Mack Kirk Metals CRM client (metals_clients)."""

    __tablename__ = "portal_metals_memberships"
    __table_args__ = (
        UniqueConstraint("metals_user_id", "metals_client_id", name="uq_portal_metals_membership_user_client"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    metals_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("portal_metals_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    metals_client_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_clients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(50), nullable=False, default="member")
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="active")  # active|revoked
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class FileObject(Base):
    __tablename__ = "file_objects"

    id: Mapped[uuid.UUID] = uuid_pk()
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    container: Mapped[str] = mapped_column(String(255), nullable=False)
    key: Mapped[str] = mapped_column(String(1024), nullable=False, index=True)
    size_bytes: Mapped[Optional[int]] = mapped_column(BigInteger)
    content_type: Mapped[Optional[str]] = mapped_column(String(255))
    checksum_sha256: Mapped[Optional[str]] = mapped_column(String(128))
    version: Mapped[Optional[str]] = mapped_column(String(64))

    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    client_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    employee_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    category_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))

    source_ref: Mapped[Optional[str]] = mapped_column(String(255))

    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    tags: Mapped[Optional[dict]] = mapped_column(JSON)


class TutorialMediaSlot(Base):
    """Admin-editable media override for a tutorial section."""

    __tablename__ = "tutorial_media_slots"

    tutorial_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    section_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    file_object_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id"), nullable=False
    )
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class TutorialMediaItem(Base):
    """Ordered image/clip belonging to a tutorial section (carousel)."""

    __tablename__ = "tutorial_media_items"

    id: Mapped[uuid.UUID] = uuid_pk()
    tutorial_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    section_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    file_object_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id"), nullable=False
    )
    caption: Mapped[Optional[str]] = mapped_column(String(120))
    frame_x: Mapped[float] = mapped_column(Float, nullable=False, default=50)
    frame_y: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    frame_zoom: Mapped[float] = mapped_column(Float, nullable=False, default=1)
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class TutorialSection(Base):
    """Admin overrides and custom steps for a seeded tutorial (markdown body)."""

    __tablename__ = "tutorial_sections"

    tutorial_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    section_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body_md: Mapped[str] = mapped_column(Text, nullable=False, default="")
    allows_media: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    origin: Mapped[str] = mapped_column(String(20), nullable=False, default="custom")  # seed | custom
    hidden: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    project_number: Mapped[Optional[str]] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[Optional[str]] = mapped_column(String(255), index=True)
    client_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    related_client_ids: Mapped[Optional[list]] = mapped_column(JSON)  # Array of client UUID strings (related customers)
    awarded_related_client_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))  # Legacy single winner; prefer awarded_related_client_ids
    awarded_related_client_ids: Mapped[Optional[list]] = mapped_column(JSON)  # Subset of related_client_ids marked as awarded (0+)
    site_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    address: Mapped[Optional[str]] = mapped_column(String(500))  # Full address for dispatch
    address_city: Mapped[Optional[str]] = mapped_column(String(100))
    address_province: Mapped[Optional[str]] = mapped_column(String(100))
    address_country: Mapped[Optional[str]] = mapped_column(String(100))
    lat: Mapped[Optional[float]] = mapped_column(Numeric(10, 7))  # Latitude for geofence
    lng: Mapped[Optional[float]] = mapped_column(Numeric(10, 7))  # Longitude for geofence
    geocoded_address: Mapped[Optional[str]] = mapped_column(String(500))
    geocoding_status: Mapped[Optional[str]] = mapped_column(String(20))  # pending|success|failed|manual
    geocoded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    geocoding_error: Mapped[Optional[str]] = mapped_column(String(500))
    timezone: Mapped[Optional[str]] = mapped_column(String(100), default="America/Vancouver")  # Project timezone
    status: Mapped[Optional[str]] = mapped_column(String(50))  # Project status
    division_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))  # Legacy: kept for backward compatibility
    status_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    # UI-friendly fields
    status_label: Mapped[Optional[str]] = mapped_column(String(100))
    division_ids: Mapped[Optional[list]] = mapped_column(JSON)  # Legacy: kept for backward compatibility
    project_division_ids: Mapped[Optional[list]] = mapped_column(JSON)  # Array of project division/subdivision UUIDs (from project_divisions SettingList)
    project_division_percentages: Mapped[Optional[dict]] = mapped_column(JSON)  # Maps division_id -> percentage (0-100), must sum to 100
    estimator_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))  # Legacy field, kept for backward compatibility
    estimator_ids: Mapped[Optional[list]] = mapped_column(JSON)  # Array of estimator user UUIDs (supports multiple estimators)
    project_admin_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))  # Project administrator user UUID
    onsite_lead_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))  # Legacy field, kept for backward compatibility
    division_onsite_leads: Mapped[Optional[dict]] = mapped_column(JSON)  # Maps division_id -> onsite_lead_id
    contact_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    date_start: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    date_eta: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    date_awarded: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    date_end: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    # Visual progress percentage 0-100 (driven by work_phases when a template is applied)
    progress: Mapped[Optional[int]] = mapped_column(Integer)
    # Job progress map (NOT system Tasks): [{id, key, label, done, sort}]
    work_phases: Mapped[Optional[list]] = mapped_column(JSON)
    work_phase_template_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("work_phase_templates.id", ondelete="SET NULL"), nullable=True, index=True
    )
    cost_estimated: Mapped[Optional[int]] = mapped_column(BigInteger)
    cost_actual: Mapped[Optional[int]] = mapped_column(BigInteger)
    service_value: Mapped[Optional[int]] = mapped_column(BigInteger)
    description: Mapped[Optional[str]] = mapped_column(String(2000))
    scope_of_work: Mapped[Optional[str]] = mapped_column(Text())
    job_completion_estimate: Mapped[Optional[str]] = mapped_column(String(500))
    crew_material_list: Mapped[Optional[list]] = mapped_column(JSON)
    notes: Mapped[Optional[str]] = mapped_column(String(2000))
    lead_source: Mapped[Optional[str]] = mapped_column(String(100))  # Lead source (same as Client)
    is_bidding: Mapped[bool] = mapped_column(Boolean, default=False)  # True if this is a bidding (quote), False if it's an active project
    # Optional legacy link from R&M opportunity to leak investigation (column retained; not exposed via API)
    related_leak_investigation_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # R&M opportunity created from a Finished Production project (Warranty Review).
    source_production_project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # construction | repairs_maintenance — separates Commercial/Construction vs Repairs & Maintenance workflows
    business_line: Mapped[str] = mapped_column(String(50), default="construction", index=True)
    # Billing snapshot (copied from Customer at project create / convert; independent thereafter)
    purchase_order_number: Mapped[Optional[str]] = mapped_column(String(100))
    billing_contact: Mapped[Optional[str]] = mapped_column(String(255))
    invoice_to: Mapped[Optional[str]] = mapped_column(String(255))
    billing_email: Mapped[Optional[str]] = mapped_column(String(255))
    po_required: Mapped[Optional[bool]] = mapped_column(Boolean, default=False)
    billing_address_line1: Mapped[Optional[str]] = mapped_column(String(255))
    billing_address_line2: Mapped[Optional[str]] = mapped_column(String(255))
    billing_city: Mapped[Optional[str]] = mapped_column(String(100))
    billing_province: Mapped[Optional[str]] = mapped_column(String(100))
    billing_postal_code: Mapped[Optional[str]] = mapped_column(String(50))
    billing_country: Mapped[Optional[str]] = mapped_column(String(100))
    status_changed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))  # Timestamp when status was last changed
    # First time an opportunity was marked Sent to Customer. Never overwritten.
    sent_to_customer_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    image_file_object_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))  # Image for general information card
    image_manually_set: Mapped[bool] = mapped_column(Boolean, default=False)  # True if user manually set the image (prevents auto-update from proposal)
    created_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    # Soft delete
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    deleted_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class WorkPhaseTemplate(Base):
    """Reusable job-progress phase lists (Production / R&M). Not system Tasks."""

    __tablename__ = "work_phase_templates"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    description: Mapped[Optional[str]] = mapped_column(Text)
    # construction | repairs_maintenance | null (any line)
    business_line: Mapped[Optional[str]] = mapped_column(String(50), index=True)
    # Ordered [{key, label}]
    phases: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class ProjectMember(Base):
    __tablename__ = "project_members"
    __table_args__ = (
        UniqueConstraint("project_id", "user_id", name="uq_project_members_project_user"),
        Index("idx_project_members_project_id", "project_id"),
        Index("idx_project_members_user_id", "user_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    member_role: Mapped[Optional[str]] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    added_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )


class ProjectUpdate(Base):
    __tablename__ = "project_updates"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"))
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    text: Mapped[Optional[str]] = mapped_column(String(2000))
    images: Mapped[Optional[dict]] = mapped_column(JSON)  # list of FileObject ids


class ProjectReport(Base):
    __tablename__ = "project_reports"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"))
    title: Mapped[Optional[str]] = mapped_column(String(255))  # Report title
    category_id: Mapped[Optional[str]] = mapped_column(String(100))  # Changed from UUID to String to store category values from settings
    division_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    description: Mapped[Optional[str]] = mapped_column(Text())  # Changed from String(2000) to Text for unlimited length
    images: Mapped[Optional[dict]] = mapped_column(JSON)
    status: Mapped[Optional[str]] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    
    # Financial report fields
    financial_value: Mapped[Optional[float]] = mapped_column(Float)  # For Additional Income/Expense
    financial_type: Mapped[Optional[str]] = mapped_column(String(50))  # "additional-income", "additional-expense", "estimate-changes"
    estimate_data: Mapped[Optional[dict]] = mapped_column(JSON)  # JSON with items, rates, etc. for Estimate Changes
    approval_status: Mapped[Optional[str]] = mapped_column(String(50))  # "pending", "approved", "rejected" (for Estimate Changes)
    approved_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class ClientNote(Base):
    """Customer-owned communication / contact log. Optionally linked to a project for reference."""

    __tablename__ = "client_notes"
    __table_args__ = (
        Index("ix_client_notes_client_created", "client_id", "created_at"),
        Index("ix_client_notes_project_id", "project_id"),
        Index("ix_client_notes_contact_id", "contact_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    client_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True
    )
    contact_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("client_contacts.id", ondelete="SET NULL"), nullable=True
    )
    # Snapshot of contact name at link time; retained after contact delete (contact_id cleared).
    contact_name: Mapped[Optional[str]] = mapped_column(String(255))
    title: Mapped[Optional[str]] = mapped_column(String(255))
    category_id: Mapped[Optional[str]] = mapped_column(String(100))
    description: Mapped[Optional[str]] = mapped_column(Text())
    images: Mapped[Optional[dict]] = mapped_column(JSON)
    status: Mapped[Optional[str]] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))


class FormTemplate(Base):
    """Shared form definition (Safety, Employee Review, Fieldwork). Category isolates domains."""
    __tablename__ = "form_templates"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(100), default="inspection", nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False, index=True)  # active | inactive
    definition: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    version_label: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    # Monotonic counter bumped whenever definition JSON is saved (instance snapshots stay immutable).
    definition_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    inspections = relationship("ProjectSafetyInspection", back_populates="form_template")


class FormCustomList(Base):
    """Global reusable option lists for form template dropdowns (hierarchical, max 3 levels)."""

    __tablename__ = "form_custom_lists"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False, index=True)
    # Domain isolation: shared | safety | employee_review | fieldwork (existing rows → shared).
    domain: Mapped[str] = mapped_column(String(40), default="shared", nullable=False, index=True)
    # When True, adding this list to a dropdown field auto-adds a Long Answer field labeled "Other:" below it.
    include_other: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    items = relationship(
        "FormCustomListItem",
        back_populates="list",
        cascade="all, delete-orphan",
        foreign_keys="FormCustomListItem.list_id",
    )


class FormCustomListItem(Base):
    """One node in a custom list tree; depth 1 = root under list, max depth 3."""

    __tablename__ = "form_custom_list_items"

    id: Mapped[uuid.UUID] = uuid_pk()
    list_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("form_custom_lists.id", ondelete="CASCADE"), nullable=False, index=True
    )
    parent_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("form_custom_list_items.id", ondelete="CASCADE"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    depth: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    list = relationship("FormCustomList", back_populates="items")


class FieldworkRecord(Base):
    """R&M Fieldwork report (Site Assessment or Work Report) on an Opportunity or Project."""

    __tablename__ = "fieldwork_records"
    __table_args__ = (
        Index("idx_fieldwork_records_project_kind_status", "project_id", "kind", "status"),
        Index("idx_fieldwork_records_revision_of", "revision_of_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # site_assessment | work_report | completion_report
    kind: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    form_template_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("form_templates.id", ondelete="SET NULL"), nullable=True, index=True
    )
    form_definition_snapshot: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    form_payload: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    # Copied from template settings at create (require_final_comments, require_min_photos, default folder, …)
    settings_snapshot: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    # draft | submitted | changes_requested | approved | superseded
    status: Mapped[str] = mapped_column(String(40), default="draft", nullable=False, index=True)
    final_comments: Mapped[Optional[str]] = mapped_column(Text)
    review_note: Mapped[Optional[str]] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    revision_of_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("fieldwork_records.id", ondelete="SET NULL"), nullable=True
    )
    superseded_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("fieldwork_records.id", ondelete="SET NULL"), nullable=True
    )
    # Optimistic concurrency for autosave / PATCH
    row_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    submitted_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    # Optional future signature payload (unused in MVP)
    signature_payload: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)


class FieldworkPhotoObservation(Base):
    """Classified technical photo linked to a Fieldwork record and Project Files."""

    __tablename__ = "fieldwork_photo_observations"
    __table_args__ = (
        Index("idx_fieldwork_photos_record_sort", "record_id", "sort_order"),
        UniqueConstraint("record_id", "client_mutation_id", name="uq_fieldwork_photo_mutation"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    record_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("fieldwork_records.id", ondelete="CASCADE"), nullable=False, index=True
    )
    file_object_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    client_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("client_files.id", ondelete="SET NULL"), nullable=True, index=True
    )
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # observation | work_performed
    entry_type: Mapped[str] = mapped_column(String(40), nullable=False)
    classification_item_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("form_custom_list_items.id", ondelete="SET NULL"), nullable=True
    )
    phrase_item_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("form_custom_list_items.id", ondelete="SET NULL"), nullable=True
    )
    classification_snapshot: Mapped[Optional[str]] = mapped_column(String(1000))
    phrase_text_snapshot: Mapped[Optional[str]] = mapped_column(Text)
    extra_notes: Mapped[Optional[str]] = mapped_column(String(2000))
    # Idempotent create from mobile retries
    client_mutation_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class FieldworkRecordEvent(Base):
    """Append-only workflow / audit trail for a Fieldwork record."""

    __tablename__ = "fieldwork_record_events"
    __table_args__ = (Index("idx_fieldwork_events_record_created", "record_id", "created_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    record_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("fieldwork_records.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(String(60), nullable=False)
    from_status: Mapped[Optional[str]] = mapped_column(String(40))
    to_status: Mapped[Optional[str]] = mapped_column(String(40))
    message: Mapped[Optional[str]] = mapped_column(Text)
    meta: Mapped[Optional[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ProjectSafetyInspection(Base):
    """Site safety inspection for awarded projects only (not opportunities). Form mirrors MKI safety PDF; payload is JSON."""
    __tablename__ = "project_safety_inspections"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    inspection_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    template_version: Mapped[str] = mapped_column(String(50), default="mki_safety_v1", nullable=False)
    # draft: in progress; finalized: submitted/closed (shown as complete in hub lists/calendar)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    form_payload: Mapped[Optional[dict]] = mapped_column(JSON)  # header fields + item responses by stable key
    form_template_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("form_templates.id", ondelete="SET NULL"), nullable=True, index=True
    )
    form_definition_snapshot: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    assigned_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    interim_pdf_client_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("client_files.id", ondelete="SET NULL"), nullable=True
    )
    final_pdf_client_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("client_files.id", ondelete="SET NULL"), nullable=True
    )
    # Immutable snapshot when the inspection first reached "finalized" (for PDF / regeneration after file delete)
    first_finalized_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    first_finalized_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    form_template = relationship("FormTemplate", back_populates="inspections")
    sign_requests = relationship(
        "ProjectSafetyInspectionSignRequest",
        back_populates="inspection",
        cascade="all, delete-orphan",
    )
    follow_ups = relationship(
        "ProjectSafetyFollowUp",
        back_populates="source_inspection",
        cascade="all, delete-orphan",
    )


class ProjectSafetyInspectionSignRequest(Base):
    """Additional signers after the worker submits an inspection for multi-party sign-off."""

    __tablename__ = "project_safety_inspection_sign_requests"
    __table_args__ = (
        UniqueConstraint("inspection_id", "signer_user_id", name="uq_inspection_signer"),
        Index("idx_sign_req_inspection_status", "inspection_id", "status"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    inspection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("project_safety_inspections.id", ondelete="CASCADE"), nullable=False, index=True
    )
    signer_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)  # pending | signed
    signature_file_object_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"), nullable=True
    )
    signed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    signer_display_name_snapshot: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    signature_meta_signed_at: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    signature_location_label: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    inspection = relationship("ProjectSafetyInspection", back_populates="sign_requests")


class ProjectSafetyFollowUp(Base):
    """SiteDocs-style flag/follow-up form linked to a field on a safety inspection."""

    __tablename__ = "project_safety_follow_ups"
    __table_args__ = (
        Index("idx_safety_follow_ups_inspection_field", "source_inspection_id", "source_field_key"),
        Index("idx_safety_follow_ups_assigned_status", "assigned_user_id", "status"),
        Index("idx_safety_follow_ups_project_status", "project_id", "status"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_inspection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("project_safety_inspections.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_field_key: Mapped[str] = mapped_column(String(255), nullable=False)
    source_field_label_snapshot: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    source_value_snapshot: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    # Frozen context for Flagged Form Item (stable if source inspection is later edited/duplicated)
    source_inspection_date_snapshot: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    source_template_name_snapshot: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    form_template_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("form_templates.id", ondelete="SET NULL"), nullable=True, index=True
    )
    form_definition_snapshot: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    form_payload: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    # SiteDocs-style free-text label for lists / search
    label: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    assigned_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    due_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)  # pending | completed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    source_inspection = relationship("ProjectSafetyInspection", back_populates="follow_ups")
    form_template = relationship("FormTemplate")


# =====================
# Project Warranties domain
# =====================


class ProjectWarranty(Base):
    """Warranty record for an awarded project."""

    __tablename__ = "project_warranties"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    warranty_type: Mapped[str] = mapped_column(String(50), nullable=False, default="workmanship")
    provider_type: Mapped[str] = mapped_column(String(50), nullable=False, default="other")
    provider_name: Mapped[Optional[str]] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="draft", index=True)
    certificate_or_registration_number: Mapped[Optional[str]] = mapped_column(String(255))
    internal_responsible_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    provider_contact_name: Mapped[Optional[str]] = mapped_column(String(255))
    provider_contact_email: Mapped[Optional[str]] = mapped_column(String(255))
    provider_contact_phone: Mapped[Optional[str]] = mapped_column(String(100))
    notes: Mapped[Optional[str]] = mapped_column(Text)
    supplier_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("suppliers.id", ondelete="SET NULL")
    )
    subcontractor_company_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subcontractor_companies.id", ondelete="SET NULL")
    )
    coverage_type: Mapped[str] = mapped_column(String(50), nullable=False, default="entire_project")
    covered_division_ids: Mapped[Optional[list]] = mapped_column(JSON)
    covered_scope_ids: Mapped[Optional[list]] = mapped_column(JSON)
    coverage_description: Mapped[Optional[str]] = mapped_column(Text)
    exclusions: Mapped[Optional[str]] = mapped_column(Text)
    special_conditions: Mapped[Optional[str]] = mapped_column(Text)
    maximum_coverage_amount: Mapped[Optional[float]] = mapped_column(Numeric(14, 2))
    start_date: Mapped[Optional[date]] = mapped_column(Date)
    duration_value: Mapped[Optional[int]] = mapped_column(Integer)
    duration_unit: Mapped[Optional[str]] = mapped_column(String(20))
    end_date: Mapped[Optional[date]] = mapped_column(Date, index=True)
    start_date_basis: Mapped[Optional[str]] = mapped_column(String(50))
    issue_date: Mapped[Optional[date]] = mapped_column(Date)
    activation_date: Mapped[Optional[date]] = mapped_column(Date)
    maintenance_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    maintenance_frequency: Mapped[Optional[str]] = mapped_column(String(50))
    maintenance_interval_value: Mapped[Optional[int]] = mapped_column(Integer)
    maintenance_interval_unit: Mapped[Optional[str]] = mapped_column(String(20))
    first_maintenance_due_date: Mapped[Optional[date]] = mapped_column(Date)
    next_maintenance_due_date: Mapped[Optional[date]] = mapped_column(Date, index=True)
    maintenance_instructions: Mapped[Optional[str]] = mapped_column(Text)
    maintenance_responsible_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    consequence_if_missed: Mapped[Optional[str]] = mapped_column(Text)
    last_maintenance_completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_maintenance_completed_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    document_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    registration_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    voided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    voided_reason: Mapped[Optional[str]] = mapped_column(Text)
    voided_notes: Mapped[Optional[str]] = mapped_column(Text)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cancelled_reason: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    maintenances = relationship(
        "WarrantyMaintenance",
        back_populates="warranty",
        cascade="all, delete-orphan",
        order_by="WarrantyMaintenance.completed_at.desc()",
    )
    claims = relationship("WarrantyClaim", back_populates="warranty")

    __table_args__ = (
        Index("ix_project_warranties_project_status", "project_id", "status"),
    )


class WarrantyMaintenance(Base):
    """Completed maintenance history for a warranty."""

    __tablename__ = "warranty_maintenances"

    id: Mapped[uuid.UUID] = uuid_pk()
    warranty_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("project_warranties.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    notes: Mapped[Optional[str]] = mapped_column(Text)
    next_due_date_snapshot: Mapped[Optional[date]] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    warranty = relationship("ProjectWarranty", back_populates="maintenances")

    __table_args__ = (
        Index("ix_warranty_maintenances_warranty_completed", "warranty_id", "completed_at"),
    )


class WarrantyClaim(Base):
    """Warranty claim for a project."""

    __tablename__ = "warranty_claims"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    warranty_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("project_warranties.id", ondelete="SET NULL"), index=True
    )
    claim_number: Mapped[str] = mapped_column(String(50), nullable=False)
    reported_date: Mapped[date] = mapped_column(Date, nullable=False)
    reported_by_name: Mapped[Optional[str]] = mapped_column(String(255))
    reported_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    customer_contact_name: Mapped[Optional[str]] = mapped_column(String(255))
    customer_contact_email: Mapped[Optional[str]] = mapped_column(String(255))
    customer_contact_phone: Mapped[Optional[str]] = mapped_column(String(100))
    issue_location: Mapped[Optional[str]] = mapped_column(String(500))
    description: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False, default="medium")
    assigned_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="reported", index=True)
    coverage_decision: Mapped[str] = mapped_column(String(50), nullable=False, default="pending_assessment")
    assessment_notes: Mapped[Optional[str]] = mapped_column(Text)
    decision_date: Mapped[Optional[date]] = mapped_column(Date)
    decision_made_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    customer_notified_date: Mapped[Optional[date]] = mapped_column(Date)
    denial_reason: Mapped[Optional[str]] = mapped_column(Text)
    follow_up_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    follow_up_date: Mapped[Optional[date]] = mapped_column(Date, index=True)
    root_cause: Mapped[Optional[str]] = mapped_column(Text)
    work_performed: Mapped[Optional[str]] = mapped_column(Text)
    resolution_notes: Mapped[Optional[str]] = mapped_column(Text)
    completion_date: Mapped[Optional[date]] = mapped_column(Date)
    resolved_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    customer_confirmation: Mapped[Optional[bool]] = mapped_column(Boolean)
    labour_cost: Mapped[Optional[float]] = mapped_column(Numeric(14, 2))
    material_cost: Mapped[Optional[float]] = mapped_column(Numeric(14, 2))
    subcontractor_cost: Mapped[Optional[float]] = mapped_column(Numeric(14, 2))
    other_cost: Mapped[Optional[float]] = mapped_column(Numeric(14, 2))
    total_internal_cost: Mapped[Optional[float]] = mapped_column(Numeric(14, 2))
    amount_charged_to_customer: Mapped[Optional[float]] = mapped_column(Numeric(14, 2))
    recoverable_amount: Mapped[Optional[float]] = mapped_column(Numeric(14, 2))
    cost_responsibility: Mapped[Optional[str]] = mapped_column(String(50))
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cancelled_reason: Mapped[Optional[str]] = mapped_column(Text)
    cancelled_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    warranty = relationship("ProjectWarranty", back_populates="claims")

    __table_args__ = (
        UniqueConstraint("project_id", "claim_number", name="uq_warranty_claim_project_number"),
        Index("ix_warranty_claims_project_status", "project_id", "status"),
    )


class WarrantyActivityLog(Base):
    """Activity timeline for warranties tab."""

    __tablename__ = "warranty_activity_logs"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    warranty_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("project_warranties.id", ondelete="SET NULL")
    )
    claim_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("warranty_claims.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    details: Mapped[Optional[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    __table_args__ = (
        Index("ix_warranty_activity_project_created", "project_id", "created_at"),
    )


class WarrantyAlertEvent(Base):
    """Tracks sent warranty/claim alerts for idempotency."""

    __tablename__ = "warranty_alert_events"

    id: Mapped[uuid.UUID] = uuid_pk()
    entity_type: Mapped[str] = mapped_column(String(20), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    alert_key: Mapped[str] = mapped_column(String(80), nullable=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("entity_type", "entity_id", "alert_key", name="uq_warranty_alert_event"),
        Index("ix_warranty_alert_events_entity", "entity_type", "entity_id"),
    )


class OpportunityAlertEvent(Base):
    """Tracks sent opportunity follow-up reminders so each milestone fires once."""

    __tablename__ = "opportunity_alert_events"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    alert_key: Mapped[str] = mapped_column(String(80), nullable=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("project_id", "alert_key", name="uq_opportunity_alert_event"),
        Index("ix_opportunity_alert_events_project", "project_id"),
    )


class ProjectFavorite(Base):
    """Per-user favorite bookmark for a project or opportunity."""

    __tablename__ = "project_favorites"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    __table_args__ = (Index("ix_project_favorites_project_id", "project_id"),)


class ProjectStartReminder(Base):
    """User-configured reminders anchored to a project's start date."""

    __tablename__ = "project_start_reminders"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    recipient_user_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    anchor: Mapped[str] = mapped_column(String(40), nullable=False, default="date_start")
    # relative = offset from date_start; absolute = absolute_start_date is first send day
    start_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="relative")
    absolute_start_date: Mapped[Optional[date]] = mapped_column(Date)
    offset_direction: Mapped[str] = mapped_column(String(10), nullable=False, default="before")
    offset_unit: Mapped[str] = mapped_column(String(10), nullable=False, default="days")
    offset_value: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    recurrence: Mapped[str] = mapped_column(String(20), nullable=False, default="once")
    recurrence_interval: Mapped[Optional[int]] = mapped_column(Integer)
    ends: Mapped[str] = mapped_column(String(20), nullable=False, default="on_anchor")
    end_count: Mapped[Optional[int]] = mapped_column(Integer)
    end_date: Mapped[Optional[date]] = mapped_column(Date)
    send_time_local: Mapped[str] = mapped_column(String(10), nullable=False, default="08:00")
    timezone: Mapped[str] = mapped_column(String(100), nullable=False, default="America/Vancouver")
    message: Mapped[Optional[str]] = mapped_column(String(2000))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow
    )

    __table_args__ = (Index("ix_project_start_reminders_project_active", "project_id", "is_active"),)


class ProjectStartReminderEvent(Base):
    """Idempotency for project start reminder sends (one per recipient per occurrence day)."""

    __tablename__ = "project_start_reminder_events"

    id: Mapped[uuid.UUID] = uuid_pk()
    reminder_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("project_start_reminders.id", ondelete="CASCADE"),
        nullable=False,
    )
    recipient_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    occurrence_date: Mapped[date] = mapped_column(Date, nullable=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint(
            "reminder_id",
            "recipient_user_id",
            "occurrence_date",
            name="uq_project_start_reminder_event",
        ),
        Index("ix_project_start_reminder_events_reminder", "reminder_id"),
    )


class ProjectEvent(Base):
    __tablename__ = "project_events"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    location: Mapped[Optional[str]] = mapped_column(String(500))
    start_datetime: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_datetime: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(String(2000))
    
    # Recurrence fields
    is_all_day: Mapped[bool] = mapped_column(Boolean, default=False)
    timezone: Mapped[Optional[str]] = mapped_column(String(100))  # e.g., "America/Vancouver"
    repeat_type: Mapped[Optional[str]] = mapped_column(String(50))  # "none", "daily", "weekly", "monthly", "yearly", "custom"
    repeat_config: Mapped[Optional[dict]] = mapped_column(JSON)  # JSON with repeat rules
    repeat_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    repeat_count: Mapped[Optional[int]] = mapped_column(Integer)
    exceptions: Mapped[Optional[list]] = mapped_column(JSON)  # List of exception dates (EXDATE)
    extra_dates: Mapped[Optional[list]] = mapped_column(JSON)  # List of extra dates (RDATE)
    overrides: Mapped[Optional[dict]] = mapped_column(JSON)  # Overrides for specific occurrences
    
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))


# Employee time entries per project
class ProjectTimeEntry(Base):
    __tablename__ = "project_time_entries"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"))
    work_date: Mapped[Date] = mapped_column(Date, nullable=False)
    start_time: Mapped[Optional[Time]] = mapped_column(Time(timezone=False))
    end_time: Mapped[Optional[Time]] = mapped_column(Time(timezone=False))
    minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    notes: Mapped[Optional[str]] = mapped_column(String(1000))
    # If this row was generated from an Attendance event, keep a stable reference to it.
    # This prevents duplicate/ghost records in UI and allows precise cleanup on deletes.
    source_attendance_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("attendance.id", ondelete="SET NULL"),
        nullable=True,
        unique=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    # Administrative approval
    is_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))


class ProjectTimeEntryLog(Base):
    __tablename__ = "project_time_entry_logs"

    id: Mapped[uuid.UUID] = uuid_pk()
    entry_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("project_time_entries.id", ondelete="CASCADE"), nullable=True)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"))
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(50))  # create|update|delete
    changes: Mapped[Optional[dict]] = mapped_column(JSON)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

class Client(Base):
    __tablename__ = "clients"

    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[Optional[str]] = mapped_column(String(50), unique=True, index=True)
    # Identity
    name: Mapped[str] = mapped_column(String(255), nullable=False)  # historical
    legal_name: Mapped[Optional[str]] = mapped_column(String(255))
    display_name: Mapped[Optional[str]] = mapped_column(String(255))
    client_type: Mapped[Optional[str]] = mapped_column(String(50))
    client_status: Mapped[Optional[str]] = mapped_column(String(50))
    lead_source: Mapped[Optional[str]] = mapped_column(String(100))
    estimator_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    description: Mapped[Optional[str]] = mapped_column(String(4000))
    # Product scope: Hub vs Mack Kirk Metals (a client may serve both later)
    serves_hub: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, server_default="true")
    serves_metals: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, server_default="false")

    # Primary address (supersedes legacy address fields)
    address_line1: Mapped[Optional[str]] = mapped_column(String(255))
    address_line2: Mapped[Optional[str]] = mapped_column(String(255))
    city: Mapped[Optional[str]] = mapped_column(String(100))
    province: Mapped[Optional[str]] = mapped_column(String(100))
    postal_code: Mapped[Optional[str]] = mapped_column(String(50))
    country: Mapped[Optional[str]] = mapped_column(String(100))

    # Billing address
    billing_address_line1: Mapped[Optional[str]] = mapped_column(String(255))
    billing_address_line2: Mapped[Optional[str]] = mapped_column(String(255))
    billing_city: Mapped[Optional[str]] = mapped_column(String(100))
    billing_province: Mapped[Optional[str]] = mapped_column(String(100))
    billing_postal_code: Mapped[Optional[str]] = mapped_column(String(50))
    billing_country: Mapped[Optional[str]] = mapped_column(String(100))
    # Behavior
    billing_same_as_address: Mapped[bool] = mapped_column(Boolean, default=False)

    type_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    status_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    payment_terms_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    billing_contact: Mapped[Optional[str]] = mapped_column(String(255))
    invoice_to: Mapped[Optional[str]] = mapped_column(String(255))
    billing_email: Mapped[Optional[str]] = mapped_column(String(255))
    po_required: Mapped[bool] = mapped_column(Boolean, default=False)
    tax_number: Mapped[Optional[str]] = mapped_column(String(100))
    dataforma_id: Mapped[Optional[str]] = mapped_column(String(100), unique=True)
    # Communication preferences
    preferred_language: Mapped[Optional[str]] = mapped_column(String(50))
    preferred_channels: Mapped[Optional[list]] = mapped_column(JSON)  # list of strings
    marketing_opt_in: Mapped[bool] = mapped_column(Boolean, default=False)
    invoice_delivery_method: Mapped[Optional[str]] = mapped_column(String(50))
    statement_delivery_method: Mapped[Optional[str]] = mapped_column(String(50))
    cc_emails_for_invoices: Mapped[Optional[list]] = mapped_column(JSON)  # list of emails
    cc_emails_for_estimates: Mapped[Optional[list]] = mapped_column(JSON)  # list of emails
    do_not_contact: Mapped[bool] = mapped_column(Boolean, default=False)
    do_not_contact_reason: Mapped[Optional[str]] = mapped_column(String(500))

    # System flag - marks clients that are system/internal (e.g., "Company Files")
    # These clients should be hidden from normal customer listings
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    
    # Audit
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    # Soft delete
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    deleted_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class ClientContact(Base):
    __tablename__ = "client_contacts"

    id: Mapped[uuid.UUID] = uuid_pk()
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("clients.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    role_title: Mapped[Optional[str]] = mapped_column(String(100))
    department: Mapped[Optional[str]] = mapped_column(String(100))
    email: Mapped[Optional[str]] = mapped_column(String(255))
    phone: Mapped[Optional[str]] = mapped_column(String(100))
    phone_extension: Mapped[Optional[str]] = mapped_column(String(20))
    mobile_phone: Mapped[Optional[str]] = mapped_column(String(100))
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_index: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[Optional[str]] = mapped_column(String(1000))
    role_tags: Mapped[Optional[list]] = mapped_column(JSON)  # list of strings


class ClientSite(Base):
    __tablename__ = "client_sites"

    id: Mapped[uuid.UUID] = uuid_pk()
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("clients.id", ondelete="CASCADE"))
    site_name: Mapped[Optional[str]] = mapped_column(String(255))
    site_address_line1: Mapped[Optional[str]] = mapped_column(String(255))
    site_address_line1_complement: Mapped[Optional[str]] = mapped_column(String(255))
    site_address_line2: Mapped[Optional[str]] = mapped_column(String(255))
    site_address_line2_complement: Mapped[Optional[str]] = mapped_column(String(255))
    site_address_line3: Mapped[Optional[str]] = mapped_column(String(255))
    site_address_line3_complement: Mapped[Optional[str]] = mapped_column(String(255))
    site_city: Mapped[Optional[str]] = mapped_column(String(100))
    site_province: Mapped[Optional[str]] = mapped_column(String(100))
    site_postal_code: Mapped[Optional[str]] = mapped_column(String(50))
    site_country: Mapped[Optional[str]] = mapped_column(String(100))
    site_lat: Mapped[Optional[float]] = mapped_column(Numeric(10, 7))  # Latitude for geofence
    site_lng: Mapped[Optional[float]] = mapped_column(Numeric(10, 7))  # Longitude for geofence
    site_notes: Mapped[Optional[str]] = mapped_column(String(1000))
    sort_index: Mapped[int] = mapped_column(Integer, default=0)


class ClientFile(Base):
    __tablename__ = "client_files"

    id: Mapped[uuid.UUID] = uuid_pk()
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("clients.id", ondelete="CASCADE"))
    site_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("client_sites.id", ondelete="CASCADE"))
    file_object_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="CASCADE"))
    category: Mapped[Optional[str]] = mapped_column(String(100))
    folder_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("project_folders.id", ondelete="SET NULL"))
    key: Mapped[Optional[str]] = mapped_column(String(1024))
    original_name: Mapped[Optional[str]] = mapped_column(String(255))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    uploaded_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    notes: Mapped[Optional[str]] = mapped_column(String(1000))
    # Soft-delete when removed from project/opportunity files (admin can purge row + storage later)
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    deleted_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    related_warranty_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("project_warranties.id", ondelete="SET NULL"), nullable=True, index=True
    )
    related_warranty_claim_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("warranty_claims.id", ondelete="SET NULL"), nullable=True
    )
    # When true, Hub client portal members for this client may see the file (subject to project scope).
    customer_visible: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, server_default="false")


# Logical customer folders and documents (parallel to employee folders/docs)
class ClientFolder(Base):
    __tablename__ = "client_folders"

    id: Mapped[uuid.UUID] = uuid_pk()
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    parent_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("client_folders.id", ondelete="SET NULL"))
    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    sort_index: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    # Access permissions for company files
    # JSON format: {"allowed_user_ids": [uuid, ...], "allowed_divisions": [string, ...], "is_public": bool}
    # If is_public is true or permissions is null/empty, all users can access
    # If is_public is false, only users in allowed_user_ids or with divisions in allowed_divisions can access
    access_permissions: Mapped[Optional[dict]] = mapped_column(JSON)


class ProjectFolder(Base):
    """User-created subfolders inside a project file category. Categories are fixed; only subfolders can be created."""
    __tablename__ = "project_folders"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    category: Mapped[str] = mapped_column(String(100), nullable=False)  # e.g. "drawings", "bid-documents"
    parent_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("project_folders.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    sort_index: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class ClientDocument(Base):
    __tablename__ = "client_documents"

    id: Mapped[uuid.UUID] = uuid_pk()
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    # Use doc_type to store folder link as tag "folder:<id>" for compatibility and easy filtering
    doc_type: Mapped[str] = mapped_column(String(100))
    title: Mapped[Optional[str]] = mapped_column(String(255))
    notes: Mapped[Optional[str]] = mapped_column(String(1000))
    file_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    deleted_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


# ---------------------------------------------------------------------------
# Mack Kirk Metals CRM (distinct from Hub clients)
# ---------------------------------------------------------------------------


class MetalsClient(Base):
    __tablename__ = "metals_clients"

    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[Optional[str]] = mapped_column(String(50), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    legal_name: Mapped[Optional[str]] = mapped_column(String(255))
    display_name: Mapped[Optional[str]] = mapped_column(String(255))
    client_type: Mapped[Optional[str]] = mapped_column(String(50))
    client_status: Mapped[Optional[str]] = mapped_column(String(50))
    lead_source: Mapped[Optional[str]] = mapped_column(String(100))
    estimator_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    description: Mapped[Optional[str]] = mapped_column(String(4000))

    address_line1: Mapped[Optional[str]] = mapped_column(String(255))
    address_line2: Mapped[Optional[str]] = mapped_column(String(255))
    city: Mapped[Optional[str]] = mapped_column(String(100))
    province: Mapped[Optional[str]] = mapped_column(String(100))
    postal_code: Mapped[Optional[str]] = mapped_column(String(50))
    country: Mapped[Optional[str]] = mapped_column(String(100))

    billing_address_line1: Mapped[Optional[str]] = mapped_column(String(255))
    billing_address_line2: Mapped[Optional[str]] = mapped_column(String(255))
    billing_city: Mapped[Optional[str]] = mapped_column(String(100))
    billing_province: Mapped[Optional[str]] = mapped_column(String(100))
    billing_postal_code: Mapped[Optional[str]] = mapped_column(String(50))
    billing_country: Mapped[Optional[str]] = mapped_column(String(100))
    billing_same_as_address: Mapped[bool] = mapped_column(Boolean, default=False)

    type_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    status_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    payment_terms_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    billing_contact: Mapped[Optional[str]] = mapped_column(String(255))
    invoice_to: Mapped[Optional[str]] = mapped_column(String(255))
    billing_email: Mapped[Optional[str]] = mapped_column(String(255))
    po_required: Mapped[bool] = mapped_column(Boolean, default=False)
    tax_number: Mapped[Optional[str]] = mapped_column(String(100))
    dataforma_id: Mapped[Optional[str]] = mapped_column(String(100), unique=True)

    preferred_language: Mapped[Optional[str]] = mapped_column(String(50))
    preferred_channels: Mapped[Optional[list]] = mapped_column(JSON)
    marketing_opt_in: Mapped[bool] = mapped_column(Boolean, default=False)
    invoice_delivery_method: Mapped[Optional[str]] = mapped_column(String(50))
    statement_delivery_method: Mapped[Optional[str]] = mapped_column(String(50))
    cc_emails_for_invoices: Mapped[Optional[list]] = mapped_column(JSON)
    cc_emails_for_estimates: Mapped[Optional[list]] = mapped_column(JSON)
    do_not_contact: Mapped[bool] = mapped_column(Boolean, default=False)
    do_not_contact_reason: Mapped[Optional[str]] = mapped_column(String(500))

    is_system: Mapped[bool] = mapped_column(Boolean, default=False, index=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    deleted_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class MetalsClientContact(Base):
    __tablename__ = "metals_client_contacts"

    id: Mapped[uuid.UUID] = uuid_pk()
    client_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_clients.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    role_title: Mapped[Optional[str]] = mapped_column(String(100))
    department: Mapped[Optional[str]] = mapped_column(String(100))
    email: Mapped[Optional[str]] = mapped_column(String(255))
    phone: Mapped[Optional[str]] = mapped_column(String(100))
    phone_extension: Mapped[Optional[str]] = mapped_column(String(20))
    mobile_phone: Mapped[Optional[str]] = mapped_column(String(100))
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_index: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[Optional[str]] = mapped_column(String(1000))
    role_tags: Mapped[Optional[list]] = mapped_column(JSON)


class MetalsClientSite(Base):
    __tablename__ = "metals_client_sites"

    id: Mapped[uuid.UUID] = uuid_pk()
    client_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_clients.id", ondelete="CASCADE"), index=True
    )
    site_name: Mapped[Optional[str]] = mapped_column(String(255))
    site_address_line1: Mapped[Optional[str]] = mapped_column(String(255))
    site_address_line1_complement: Mapped[Optional[str]] = mapped_column(String(255))
    site_address_line2: Mapped[Optional[str]] = mapped_column(String(255))
    site_address_line2_complement: Mapped[Optional[str]] = mapped_column(String(255))
    site_address_line3: Mapped[Optional[str]] = mapped_column(String(255))
    site_address_line3_complement: Mapped[Optional[str]] = mapped_column(String(255))
    site_city: Mapped[Optional[str]] = mapped_column(String(100))
    site_province: Mapped[Optional[str]] = mapped_column(String(100))
    site_postal_code: Mapped[Optional[str]] = mapped_column(String(50))
    site_country: Mapped[Optional[str]] = mapped_column(String(100))
    site_lat: Mapped[Optional[float]] = mapped_column(Numeric(10, 7))
    site_lng: Mapped[Optional[float]] = mapped_column(Numeric(10, 7))
    site_notes: Mapped[Optional[str]] = mapped_column(String(1000))
    sort_index: Mapped[int] = mapped_column(Integer, default=0)


class MetalsClientFolder(Base):
    __tablename__ = "metals_client_folders"

    id: Mapped[uuid.UUID] = uuid_pk()
    client_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_clients.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    parent_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_client_folders.id", ondelete="SET NULL")
    )
    sort_index: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    access_permissions: Mapped[Optional[dict]] = mapped_column(JSON)


class MetalsClientFile(Base):
    __tablename__ = "metals_client_files"

    id: Mapped[uuid.UUID] = uuid_pk()
    client_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_clients.id", ondelete="CASCADE"), index=True
    )
    site_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_client_sites.id", ondelete="CASCADE")
    )
    file_object_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="CASCADE")
    )
    category: Mapped[Optional[str]] = mapped_column(String(100))
    folder_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_client_folders.id", ondelete="SET NULL")
    )
    key: Mapped[Optional[str]] = mapped_column(String(1024))
    original_name: Mapped[Optional[str]] = mapped_column(String(255))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    uploaded_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    notes: Mapped[Optional[str]] = mapped_column(String(1000))
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    deleted_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    customer_visible: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, server_default="false")


class MetalsClientDocument(Base):
    __tablename__ = "metals_client_documents"

    id: Mapped[uuid.UUID] = uuid_pk()
    client_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_clients.id", ondelete="CASCADE"), index=True
    )
    doc_type: Mapped[str] = mapped_column(String(100))
    title: Mapped[Optional[str]] = mapped_column(String(255))
    notes: Mapped[Optional[str]] = mapped_column(String(1000))
    file_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    deleted_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class MetalsClientNote(Base):
    __tablename__ = "metals_client_notes"
    __table_args__ = (Index("ix_metals_client_notes_client_created", "client_id", "created_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    client_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_clients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[Optional[str]] = mapped_column(String(255))
    category_id: Mapped[Optional[str]] = mapped_column(String(100))
    description: Mapped[Optional[str]] = mapped_column(Text())
    images: Mapped[Optional[dict]] = mapped_column(JSON)
    status: Mapped[Optional[str]] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )


class MetalsMigrationBatch(Base):
    __tablename__ = "metals_migration_batches"

    id: Mapped[uuid.UUID] = uuid_pk()
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    mode: Mapped[str] = mapped_column(String(20), nullable=False)
    quotes_count: Mapped[Optional[int]] = mapped_column(Integer)
    distinct_hub_clients: Mapped[Optional[int]] = mapped_column(Integer)
    cloned_clients: Mapped[Optional[int]] = mapped_column(Integer)
    remapped_quotes: Mapped[Optional[int]] = mapped_column(Integer)
    hub_hidden: Mapped[Optional[int]] = mapped_column(Integer)
    notes: Mapped[Optional[str]] = mapped_column(Text())
    ok: Mapped[Optional[bool]] = mapped_column(Boolean)


class MetalsClientIdMap(Base):
    __tablename__ = "metals_client_id_map"

    hub_client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    metals_client_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_clients.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    batch_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_migration_batches.id", ondelete="SET NULL")
    )
    cloned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class MetalsContactIdMap(Base):
    __tablename__ = "metals_contact_id_map"

    hub_contact_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    metals_contact_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_client_contacts.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    hub_client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    batch_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_migration_batches.id", ondelete="SET NULL")
    )


class MetalsSiteIdMap(Base):
    __tablename__ = "metals_site_id_map"

    hub_site_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    metals_site_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_client_sites.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    hub_client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    batch_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_migration_batches.id", ondelete="SET NULL")
    )


class MetalsFolderIdMap(Base):
    __tablename__ = "metals_folder_id_map"

    hub_folder_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    metals_folder_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_client_folders.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    hub_client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    batch_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_migration_batches.id", ondelete="SET NULL")
    )


class MetalsFileIdMap(Base):
    __tablename__ = "metals_file_id_map"

    hub_file_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    metals_file_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_client_files.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    hub_client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    batch_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_migration_batches.id", ondelete="SET NULL")
    )


class MetalsDocumentIdMap(Base):
    __tablename__ = "metals_document_id_map"

    hub_document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    metals_document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_client_documents.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    hub_client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    batch_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_migration_batches.id", ondelete="SET NULL")
    )


class MetalsNoteIdMap(Base):
    __tablename__ = "metals_note_id_map"

    hub_note_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    metals_note_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_client_notes.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    hub_client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    batch_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_migration_batches.id", ondelete="SET NULL")
    )


# =====================
# MK Metals public website / catalog
# =====================


class MetalsCatalogCategory(Base):
    __tablename__ = "metals_catalog_categories"

    id: Mapped[uuid.UUID] = uuid_pk()
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text())
    image_file_object_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"), nullable=True
    )
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_published: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # active | archived
    lifecycle_status: Mapped[str] = mapped_column(String(20), nullable=False, default="active", index=True)
    archived_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    products = relationship("MetalsCatalogProduct", back_populates="category")


class MetalsConfigTemplate(Base):
    """Reusable configuration preset (materials, coatings, gauges, colours, options, services)."""

    __tablename__ = "metals_config_templates"

    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text())
    config_json: Mapped[Optional[dict]] = mapped_column(JSON)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class MetalsCatalogProduct(Base):
    """Catalog product (Phase 3A foundation: quote_only, standard_fixed, configurable)."""

    __tablename__ = "metals_catalog_products"

    id: Mapped[uuid.UUID] = uuid_pk()
    category_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_catalog_categories.id", ondelete="SET NULL"), index=True
    )
    sku: Mapped[Optional[str]] = mapped_column(String(80), unique=True, nullable=True, index=True)
    slug: Mapped[str] = mapped_column(String(150), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    short_description: Mapped[Optional[str]] = mapped_column(String(500))
    description: Mapped[Optional[str]] = mapped_column(Text())
    # specs: structured technical specs dict (e.g. { gauges: [], materials: [], ... })
    specs: Mapped[Optional[dict]] = mapped_column(JSON)
    image_url: Mapped[Optional[str]] = mapped_column(String(1024))
    image_file_object_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"), nullable=True
    )
    # quote_only | standard_fixed | configurable
    sales_mode: Mapped[str] = mapped_column(String(30), nullable=False, default="quote_only", index=True)
    # draft | active | archived
    lifecycle_status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft", index=True)
    is_published: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    # Explicitly separated from lifecycle_status and is_published; always False until Phase 3C pricing exists
    is_online_purchasable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    default_uom_code: Mapped[Optional[str]] = mapped_column(String(40))
    min_order_qty: Mapped[Optional[float]] = mapped_column(Numeric(12, 4))
    max_order_qty: Mapped[Optional[float]] = mapped_column(Numeric(12, 4))
    qty_step: Mapped[Optional[float]] = mapped_column(Numeric(12, 4))
    lead_time_note: Mapped[Optional[str]] = mapped_column(String(255))
    # in_stock | made_to_order | special_order | discontinued
    availability_status: Mapped[str] = mapped_column(String(30), nullable=False, default="made_to_order")
    allow_custom_request_notes: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    custom_request_label: Mapped[Optional[str]] = mapped_column(String(255))
    template_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_config_templates.id", ondelete="SET NULL"), nullable=True
    )
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    archived_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    category = relationship("MetalsCatalogCategory", back_populates="products")


class MetalsProductSlugHistory(Base):
    """Preserves legacy product slugs for 301/fallback lookup after a published slug changes."""

    __tablename__ = "metals_product_slug_history"

    id: Mapped[uuid.UUID] = uuid_pk()
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_catalog_products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    slug: Mapped[str] = mapped_column(String(150), unique=True, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class MetalsProductMedia(Base):
    """Multi-image gallery, section drawings, technical PDFs, and CAD attachments for a product."""

    __tablename__ = "metals_product_media"

    id: Mapped[uuid.UUID] = uuid_pk()
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_catalog_products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    file_object_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # photo | section_drawing | technical_pdf | cad_file
    media_kind: Mapped[str] = mapped_column(String(30), nullable=False, default="photo", index=True)
    title: Mapped[Optional[str]] = mapped_column(String(255))
    alt_text: Mapped[Optional[str]] = mapped_column(String(500))
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class MetalsMaterial(Base):
    __tablename__ = "metals_materials"

    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text())
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class MetalsGauge(Base):
    __tablename__ = "metals_gauges"

    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    thickness_in: Mapped[Optional[float]] = mapped_column(Numeric(10, 5))
    thickness_mm: Mapped[Optional[float]] = mapped_column(Numeric(10, 4))
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class MetalsMaterialGauge(Base):
    """Explicitly configured compatibility between a Material and a Gauge."""

    __tablename__ = "metals_material_gauges"
    __table_args__ = (UniqueConstraint("material_id", "gauge_id", name="uq_metals_material_gauges_pair"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    material_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_materials.id", ondelete="CASCADE"), nullable=False, index=True
    )
    gauge_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_gauges.id", ondelete="CASCADE"), nullable=False, index=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class MetalsCoating(Base):
    __tablename__ = "metals_coatings"

    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    supplier: Mapped[Optional[str]] = mapped_column(String(120))
    finish_type: Mapped[Optional[str]] = mapped_column(String(120))
    description: Mapped[Optional[str]] = mapped_column(Text())
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class MetalsMaterialCoating(Base):
    """Explicitly configured compatibility between a Material and a Coating."""

    __tablename__ = "metals_material_coatings"
    __table_args__ = (UniqueConstraint("material_id", "coating_id", name="uq_metals_material_coatings_pair"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    material_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_materials.id", ondelete="CASCADE"), nullable=False, index=True
    )
    coating_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_coatings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class MetalsColour(Base):
    """Shared colour library (e.g. Cascadia Metals 2026 official swatches)."""

    __tablename__ = "metals_colours"

    id: Mapped[uuid.UUID] = uuid_pk()
    import_key: Mapped[str] = mapped_column(String(180), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    supplier: Mapped[Optional[str]] = mapped_column(String(120), index=True)
    collection: Mapped[Optional[str]] = mapped_column(String(160), index=True)
    manufacturer_code: Mapped[Optional[str]] = mapped_column(String(80))
    material_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_materials.id", ondelete="SET NULL"), nullable=True, index=True
    )
    coating_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_coatings.id", ondelete="SET NULL"), nullable=True, index=True
    )
    hex_code: Mapped[Optional[str]] = mapped_column(String(16))
    swatch_file_object_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"), nullable=True
    )
    swatch_image_url: Mapped[Optional[str]] = mapped_column(String(1024))
    finish_note: Mapped[Optional[str]] = mapped_column(String(255))
    sri_value: Mapped[Optional[str]] = mapped_column(String(40))
    needs_swatch_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source_reference: Mapped[Optional[str]] = mapped_column(String(255))
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class MetalsUom(Base):
    __tablename__ = "metals_uoms"

    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    symbol: Mapped[Optional[str]] = mapped_column(String(30))
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class MetalsOptionalService(Base):
    __tablename__ = "metals_optional_services"

    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text())
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class MetalsProductMaterial(Base):
    __tablename__ = "metals_product_materials"
    __table_args__ = (UniqueConstraint("product_id", "material_id", name="uq_metals_product_materials_pair"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_catalog_products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    material_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_materials.id", ondelete="CASCADE"), nullable=False, index=True
    )
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class MetalsProductGauge(Base):
    __tablename__ = "metals_product_gauges"
    __table_args__ = (
        UniqueConstraint("product_id", "material_id", "gauge_id", name="uq_metals_product_gauges_triple"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_catalog_products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    material_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_materials.id", ondelete="CASCADE"), nullable=True, index=True
    )
    gauge_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_gauges.id", ondelete="CASCADE"), nullable=False, index=True
    )
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class MetalsProductCoating(Base):
    __tablename__ = "metals_product_coatings"
    __table_args__ = (
        UniqueConstraint("product_id", "material_id", "coating_id", name="uq_metals_product_coatings_triple"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_catalog_products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    material_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_materials.id", ondelete="CASCADE"), nullable=True, index=True
    )
    coating_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_coatings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class MetalsProductColour(Base):
    __tablename__ = "metals_product_colours"
    __table_args__ = (UniqueConstraint("product_id", "colour_id", name="uq_metals_product_colours_pair"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_catalog_products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    colour_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_colours.id", ondelete="CASCADE"), nullable=False, index=True
    )
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class MetalsProductOptionDefinition(Base):
    """Per-product configurable option definition (variable range, preset values, fixed value, library, service)."""

    __tablename__ = "metals_product_option_definitions"
    __table_args__ = (UniqueConstraint("product_id", "code", name="uq_metals_product_option_code"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_catalog_products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(80), nullable=False)
    label: Mapped[str] = mapped_column(String(255), nullable=False)
    # variable_range | preset_values | fixed_value | library_selection | optional_service
    option_type: Mapped[str] = mapped_column(String(30), nullable=False)
    # number | text | boolean | library_ref
    data_type: Mapped[str] = mapped_column(String(30), nullable=False, default="number")
    unit_code: Mapped[Optional[str]] = mapped_column(String(40))
    is_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    min_value: Mapped[Optional[float]] = mapped_column(Numeric(12, 4))
    max_value: Mapped[Optional[float]] = mapped_column(Numeric(12, 4))
    step_value: Mapped[Optional[float]] = mapped_column(Numeric(12, 4))
    default_value_text: Mapped[Optional[str]] = mapped_column(String(255))
    fixed_value_text: Mapped[Optional[str]] = mapped_column(String(255))
    # material | gauge | coating | colour | optional_service
    library_type: Mapped[Optional[str]] = mapped_column(String(40))
    help_text: Mapped[Optional[str]] = mapped_column(String(500))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class MetalsProductOptionValue(Base):
    """Allowed preset values for a preset_values option definition."""

    __tablename__ = "metals_product_option_values"

    id: Mapped[uuid.UUID] = uuid_pk()
    option_definition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("metals_product_option_definitions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    value_text: Mapped[str] = mapped_column(String(160), nullable=False)
    numeric_value: Mapped[Optional[float]] = mapped_column(Numeric(12, 4))
    label: Mapped[Optional[str]] = mapped_column(String(255))
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class MetalsProductOptionalService(Base):
    __tablename__ = "metals_product_optional_services"
    __table_args__ = (UniqueConstraint("product_id", "service_id", name="uq_metals_product_services_pair"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_catalog_products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    service_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_optional_services.id", ondelete="CASCADE"), nullable=False, index=True
    )
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class MetalsWebsiteSubmission(Base):
    """Inbound estimate or order from the public MK Metals website."""

    __tablename__ = "metals_website_submissions"

    id: Mapped[uuid.UUID] = uuid_pk()
    submission_code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    # estimate | order
    kind: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    # new | in_review | quoted | confirmed | in_production | ready | shipped | cancelled
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="new", index=True)

    contact_name: Mapped[str] = mapped_column(String(255), nullable=False)
    contact_email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    contact_phone: Mapped[Optional[str]] = mapped_column(String(100))
    company_name: Mapped[Optional[str]] = mapped_column(String(255))
    customer_type: Mapped[Optional[str]] = mapped_column(String(50))
    project_po: Mapped[Optional[str]] = mapped_column(String(100))
    notes: Mapped[Optional[str]] = mapped_column(Text())

    # pickup | delivery
    delivery_method: Mapped[Optional[str]] = mapped_column(String(20))
    delivery_address: Mapped[Optional[str]] = mapped_column(Text())
    # { email: bool, sms: bool }
    notification_prefs: Mapped[Optional[dict]] = mapped_column(JSON)

    metals_client_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_clients.id", ondelete="SET NULL"), nullable=True, index=True
    )
    metals_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("portal_metals_users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    converted_quote_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("quotes.id", ondelete="SET NULL"), nullable=True, index=True
    )

    internal_notes: Mapped[Optional[str]] = mapped_column(Text())
    source: Mapped[Optional[str]] = mapped_column(String(50), default="website")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    status_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    items = relationship(
        "MetalsWebsiteSubmissionItem",
        back_populates="submission",
        cascade="all, delete-orphan",
        order_by="MetalsWebsiteSubmissionItem.sort_index",
    )
    files = relationship(
        "MetalsWebsiteSubmissionFile",
        back_populates="submission",
        cascade="all, delete-orphan",
        order_by="MetalsWebsiteSubmissionFile.sort_index",
    )


class MetalsWebsiteSubmissionItem(Base):
    __tablename__ = "metals_website_submission_items"
    __table_args__ = (Index("idx_metals_website_submission_items_sub_sort", "submission_id", "sort_index"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    submission_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_website_submissions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    catalog_product_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_catalog_products.id", ondelete="SET NULL"), nullable=True, index=True
    )
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    gauge: Mapped[Optional[str]] = mapped_column(String(50))
    colour: Mapped[Optional[str]] = mapped_column(String(100))
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    notes: Mapped[Optional[str]] = mapped_column(Text())

    submission = relationship("MetalsWebsiteSubmission", back_populates="items")


class MetalsWebsiteSubmissionFile(Base):
    __tablename__ = "metals_website_submission_files"
    __table_args__ = (Index("idx_metals_website_submission_files_sub_sort", "submission_id", "sort_index"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    submission_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_website_submissions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    item_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("metals_website_submission_items.id", ondelete="CASCADE"), nullable=True, index=True
    )
    file_object_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    original_name: Mapped[Optional[str]] = mapped_column(String(500))
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    submission = relationship("MetalsWebsiteSubmission", back_populates="files")
    file_object = relationship("FileObject", foreign_keys=[file_object_id])


class MetalsSubmissionCounter(Base):
    """Atomic per-prefix, per-year sequence counter for MKE/MKO submission codes."""

    __tablename__ = "metals_submission_counters"

    prefix: Mapped[str] = mapped_column(String(10), primary_key=True)
    year: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_number: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class MetalsRateLimitEvent(Base):
    """Durable rate-limit hit log for MK Metals public and customer auth endpoints."""

    __tablename__ = "metals_rate_limit_events"
    __table_args__ = (Index("idx_metals_rate_limit_bucket_created", "bucket_key", "created_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    bucket_key: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)


class MetalsNotificationOutbox(Base):
    """Commit-first transactional outbox for MK Metals email notifications with durable retry/recovery."""

    __tablename__ = "metals_notification_outbox"
    __table_args__ = (
        Index("idx_metals_outbox_due", "status", "next_attempt_at"),
        Index("idx_metals_outbox_locked", "status", "locked_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    submission_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("metals_website_submissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # estimate_confirmation | order_confirmation | staff_new_submission | status_change
    notification_type: Mapped[str] = mapped_column(String(40), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False, unique=True, index=True)
    # customer | staff
    recipient_scope: Mapped[str] = mapped_column(String(20), nullable=False, default="customer")
    recipient_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # pending | processing | sent | failed | skipped
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, nullable=False, index=True
    )
    locked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    locked_by: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    payload: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )


class DocumentTemplate(Base):
    """Template for document creator: background art + optional area definitions, margins, default elements."""
    __tablename__ = "document_templates"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(String(500))
    background_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"))
    areas_definition: Mapped[Optional[dict]] = mapped_column(JSON)  # legacy
    # Content area: elements cannot be placed outside. { "left_pct", "right_pct", "top_pct", "bottom_pct" } (0-100)
    margins: Mapped[Optional[dict]] = mapped_column(JSON)
    # Pre-defined elements when a page uses this template (user can move after). Same shape as DocElement.
    default_elements: Mapped[Optional[dict]] = mapped_column(JSON)  # list of { type, content, x_pct, y_pct, width_pct, height_pct, fontSize? }
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    background_file = relationship("FileObject", foreign_keys=[background_file_id])


class DocumentType(Base):
    """Preset document layout: ordered list of page templates (e.g. cover + back cover + content page)."""
    __tablename__ = "document_types"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(String(500))
    # Optional category for grouping (e.g. "Commercial proposal", "Contract").
    category: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    # Ordered list of { "template_id": "uuid", "label": "Cover", "margins?", "elements?" }. Each entry becomes one page.
    page_templates: Mapped[Optional[list]] = mapped_column(JSON)
    # Free-form signer roles for Document Builder send-for-signature presets.
    signer_roles: Mapped[Optional[list]] = mapped_column(JSON)
    # When true, this type appears in Insert from Field Report and supplies photo_N/caption_N pages.
    valid_for_field_report: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class UserDocument(Base):
    """User-created document instance (document creator). Can be linked to a project/opportunity or a subject user."""
    __tablename__ = "user_documents"

    id: Mapped[uuid.UUID] = uuid_pk()
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    document_type_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))  # optional, for future document types
    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"), index=True
    )
    # Employee the document is about (HR user builder); mutually exclusive with project_id.
    subject_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    pages: Mapped[Optional[dict]] = mapped_column(JSON)  # [{ "template_id": uuid, "areas_content": { "areaKey": value } }, ...]
    # Free-form signer roles: [{ id, label, sortOrder, fillsEmployeeTokens }]
    signer_roles: Mapped[Optional[list]] = mapped_column(JSON)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    # Soft edit lock (exclusive editing lease; expired = free)
    edit_lock_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    edit_lock_session_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    edit_lock_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # Envelope-only docs created when sending from Signature Editor (hidden from hub list).
    signature_template_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("document_signature_templates.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )


class DocumentSignatureTemplate(Base):
    """PDF + overlay field template for Documents → Signature Editor (not hire onboarding)."""
    __tablename__ = "document_signature_templates"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="RESTRICT"), nullable=False
    )
    content_hash: Mapped[Optional[str]] = mapped_column(String(128))
    signature_template: Mapped[Optional[dict]] = mapped_column(JSON)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class DocumentSignatureRequest(Base):
    """Send-for-signature envelope from Document Builder (snapshot PDF + overlay template)."""
    __tablename__ = "document_signature_requests"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user_documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_pdf_file_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="RESTRICT"), nullable=False
    )
    # Latest PDF after each completed turn (starts equal to source).
    current_pdf_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"), nullable=True
    )
    signature_template: Mapped[Optional[dict]] = mapped_column(JSON)
    # Denormalized: user whose turn is ready (or last signer). Prefer participants table.
    signer_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    requested_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # Client IP captured when the signature request was created (certificate audit).
    requester_ip: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    signed_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"), nullable=True
    )
    signed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    signing_deadline_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    block_hub_access: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    message_to_signers: Mapped[Optional[str]] = mapped_column(String(4000), nullable=True)
    # invite = created from Invite New User additional/contract fire; null = manual send
    origin: Mapped[Optional[str]] = mapped_column(String(32), nullable=True, index=True)
    # When created from an onboarding base PDF template (package / additional).
    onboarding_base_document_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("onboarding_base_documents.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class DocumentSignatureParticipant(Base):
    """One role assignment on a multi-signer document signature envelope."""
    __tablename__ = "document_signature_participants"
    __table_args__ = (UniqueConstraint("request_id", "role", name="uq_doc_sig_participant_role"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("document_signature_requests.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(64), nullable=False)  # role id (UUID string)
    role_label: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    signer_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False, index=True)
    signed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    ip_address: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    user_agent: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    available_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    deadline_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


# Legacy Employee model removed in favor of EmployeeProfile linked to User


# Proposal drafts for saving in-progress proposals
class ProposalDraft(Base):
    __tablename__ = "proposal_drafts"

    id: Mapped[uuid.UUID] = uuid_pk()
    client_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    site_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    title: Mapped[Optional[str]] = mapped_column(String(255))
    data: Mapped[Optional[dict]] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class Proposal(Base):
    __tablename__ = "proposals"

    id: Mapped[uuid.UUID] = uuid_pk()
    # Optional explicit relation to a project for scoping proposals within a project view
    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    site_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    order_number: Mapped[Optional[str]] = mapped_column(String(20))
    title: Mapped[Optional[str]] = mapped_column(String(255))
    data: Mapped[Optional[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    # Change Order fields
    is_change_order: Mapped[bool] = mapped_column(Boolean, default=False)
    change_order_number: Mapped[Optional[int]] = mapped_column(Integer)
    parent_proposal_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    approved_report_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    approval_status: Mapped[Optional[str]] = mapped_column(String(50))  # "pending", "approved", "rejected"
    # Soft delete
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    deleted_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    customer_visible: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, server_default="false")
    shared_with_customer_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class Quote(Base):
    __tablename__ = "quotes"

    id: Mapped[uuid.UUID] = uuid_pk()
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    code: Mapped[Optional[str]] = mapped_column(String(50))
    name: Mapped[Optional[str]] = mapped_column(String(255))
    estimator_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    project_division_ids: Mapped[Optional[list]] = mapped_column(JSON)  # Array of division IDs
    order_number: Mapped[Optional[str]] = mapped_column(String(50))
    title: Mapped[Optional[str]] = mapped_column(String(255))
    data: Mapped[Optional[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow)
    customer_visible: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, server_default="false")
    shared_with_customer_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # Commercial outcome (pending | successful | not_successful)
    outcome_status: Mapped[str] = mapped_column(String(30), default="pending", nullable=False, index=True)
    outcome_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    outcome_set_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    outcome_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    lost_reason: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    outcome_value: Mapped[Optional[float]] = mapped_column(Numeric(14, 2), nullable=True)
    # Soft delete
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    deleted_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

class ReviewCycle(Base):
    __tablename__ = "review_cycles"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    period_start: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    form_template_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("form_templates.id", ondelete="RESTRICT"), nullable=False
    )
    template_by_department: Mapped[Optional[dict]] = mapped_column(JSON)  # division name -> form_template_id (str)
    # Who gets review assignments: null = entire company. explicit = union of user_ids, department_ids (HR divisions),
    # project_division_ids (EmployeeProfile.project_division_ids overlap).
    participant_scope: Mapped[Optional[dict]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(50), default="draft")
    # Per-reviewee: director–employee closing 1:1 after HR/director compare (ISO scheduled_at, optional notes).
    director_1on1_schedule: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    # Admin: meeting length + availability windows; slots are derived as non-overlapping segments of duration_minutes.
    director_1on1_slot_config: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)


class ReviewAssignment(Base):
    """Review assignment; form_definition_snapshot copies FormTemplate.definition at creation."""

    __tablename__ = "review_assignments"

    id: Mapped[uuid.UUID] = uuid_pk()
    cycle_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("review_cycles.id", ondelete="CASCADE"))
    reviewee_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"))
    reviewer_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(50), default="pending")
    due_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    form_definition_snapshot: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)


class ReviewAnswer(Base):
    __tablename__ = "review_answers"

    id: Mapped[uuid.UUID] = uuid_pk()
    assignment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("review_assignments.id", ondelete="CASCADE"))
    question_key: Mapped[str] = mapped_column(String(100), nullable=False)
    question_label_snapshot: Mapped[str] = mapped_column(String(1000), nullable=False)
    answer_json: Mapped[Optional[dict]] = mapped_column(JSON)
    score: Mapped[Optional[int]] = mapped_column(Integer)
    commented_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

class CalendarSource(Base):
    __tablename__ = "calendar_sources"

    id: Mapped[uuid.UUID] = uuid_pk()
    type: Mapped[str] = mapped_column(String(50))  # personal|shared|org
    account: Mapped[Optional[str]] = mapped_column(String(255))
    permissions: Mapped[Optional[str]] = mapped_column(String(50))  # delegated|application


class CalendarEvent(Base):
    __tablename__ = "calendar_events"

    id: Mapped[uuid.UUID] = uuid_pk()
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("calendar_sources.id", ondelete="CASCADE"))
    owner_email: Mapped[Optional[str]] = mapped_column(String(255))
    subject: Mapped[Optional[str]] = mapped_column(String(500))
    start: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    end: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    is_private: Mapped[bool] = mapped_column(Boolean, default=False)
    attendee_status: Mapped[Optional[str]] = mapped_column(String(50))
    last_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class SettingList(Base):
    __tablename__ = "setting_lists"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)


class SettingItem(Base):
    __tablename__ = "setting_items"

    id: Mapped[uuid.UUID] = uuid_pk()
    list_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("setting_lists.id", ondelete="CASCADE"))
    parent_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("setting_items.id", ondelete="CASCADE"), nullable=True)
    label: Mapped[str] = mapped_column(String(255), nullable=False)
    value: Mapped[Optional[str]] = mapped_column(String(255))
    sort_index: Mapped[int] = mapped_column(Integer, default=0)
    # Optional metadata for richer lists (e.g., { abbr: "OPS" })
    meta: Mapped[Optional[dict]] = mapped_column(JSON)


class PermissionCategory(Base):
    """Categorias de permissões para organização na UI"""
    __tablename__ = "permission_categories"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)  # e.g., "profile", "equipment", "salary"
    label: Mapped[str] = mapped_column(String(255), nullable=False)  # Nome amigável para exibição
    description: Mapped[Optional[str]] = mapped_column(String(500))  # Descrição da categoria
    sort_index: Mapped[int] = mapped_column(Integer, default=0)  # Ordem de exibição
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    
    # Relationships
    permissions = relationship("PermissionDefinition", back_populates="category", cascade="all, delete-orphan", order_by="PermissionDefinition.sort_index")


class PermissionDefinition(Base):
    """Definição de permissões disponíveis no sistema"""
    __tablename__ = "permission_definitions"

    id: Mapped[uuid.UUID] = uuid_pk()
    category_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("permission_categories.id", ondelete="CASCADE"), nullable=False, index=True)
    key: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)  # e.g., "profile:edit_personal", "equipment:manage"
    label: Mapped[str] = mapped_column(String(255), nullable=False)  # Nome amigável para exibição
    description: Mapped[Optional[str]] = mapped_column(String(500))  # Descrição da permissão
    sort_index: Mapped[int] = mapped_column(Integer, default=0)  # Ordem dentro da categoria
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    
    # Relationships
    category = relationship("PermissionCategory", back_populates="permissions")
    
    # Indexes
    __table_args__ = (
        Index('idx_permission_def_category', 'category_id', 'sort_index'),
    )


class PermissionTemplate(Base):
    """Gabarito de permissões: nome + lista de permission keys (reutiliza PermissionDefinition)."""
    __tablename__ = "permission_templates"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    permission_keys: Mapped[Optional[list]] = mapped_column(JSON, nullable=False, default=list)  # list of permission key strings
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


# Extended employee profile linked to users for onboarding
class EmployeeProfile(Base):
    __tablename__ = "employee_profiles"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), unique=True)

    # Identidade & Login (redundant fields kept in users table)
    created_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    last_login_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    # Dados Pessoais
    first_name: Mapped[Optional[str]] = mapped_column(String(100))
    last_name: Mapped[Optional[str]] = mapped_column(String(100))
    middle_name: Mapped[Optional[str]] = mapped_column(String(100))
    preferred_name: Mapped[Optional[str]] = mapped_column(String(100))
    gender: Mapped[Optional[str]] = mapped_column(String(50))
    date_of_birth: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    marital_status: Mapped[Optional[str]] = mapped_column(String(50))
    nationality: Mapped[Optional[str]] = mapped_column(String(100))
    phone: Mapped[Optional[str]] = mapped_column(String(100))
    mobile_phone: Mapped[Optional[str]] = mapped_column(String(100))
    address_line1: Mapped[Optional[str]] = mapped_column(String(255))
    address_line1_complement: Mapped[Optional[str]] = mapped_column(String(255))
    address_line2: Mapped[Optional[str]] = mapped_column(String(255))
    address_line2_complement: Mapped[Optional[str]] = mapped_column(String(255))
    city: Mapped[Optional[str]] = mapped_column(String(100))
    province: Mapped[Optional[str]] = mapped_column(String(100))
    postal_code: Mapped[Optional[str]] = mapped_column(String(50))
    country: Mapped[Optional[str]] = mapped_column(String(100))

    # Informações de Emprego
    hire_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    termination_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    job_title: Mapped[Optional[str]] = mapped_column(String(255))
    division: Mapped[Optional[str]] = mapped_column(String(255))
    work_email: Mapped[Optional[str]] = mapped_column(String(255))
    work_phone: Mapped[Optional[str]] = mapped_column(String(100))
    manager_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))

    # Financeiro & Contratual
    pay_rate: Mapped[Optional[str]] = mapped_column(String(100))
    pay_type: Mapped[Optional[str]] = mapped_column(String(50))  # hourly|salary
    employment_type: Mapped[Optional[str]] = mapped_column(String(50))  # Full-time|Part-time|Contract
    # Salary staff skip hours by default; set True when a salary role still must clock in.
    needs_register_hours: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Documentos & Legal
    profile_photo_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"))
    sin_number: Mapped[Optional[str]] = mapped_column(String(100))
    # Canadian driver's licence (and compatible) — stored on employee profile
    drivers_license_number: Mapped[Optional[str]] = mapped_column(String(100))
    drivers_license_jurisdiction: Mapped[Optional[str]] = mapped_column(String(10))  # province/territory code, e.g. ON
    drivers_license_class: Mapped[Optional[str]] = mapped_column(String(100))  # e.g. G, G2, Class 5, Class 1
    drivers_license_issue_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    drivers_license_expiry_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    drivers_license_conditions: Mapped[Optional[str]] = mapped_column(String(500))
    drivers_license_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    drivers_license_last_requested_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    permit_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"))
    pr_card_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"))
    work_permit_status: Mapped[Optional[str]] = mapped_column(String(100))
    visa_status: Mapped[Optional[str]] = mapped_column(String(100))
    emergency_contact_name: Mapped[Optional[str]] = mapped_column(String(255))
    emergency_contact_relationship: Mapped[Optional[str]] = mapped_column(String(100))
    emergency_contact_phone: Mapped[Optional[str]] = mapped_column(String(100))
    cloth_size: Mapped[Optional[str]] = mapped_column(String(50))
    cloth_sizes_custom: Mapped[Optional[list]] = mapped_column(JSON)
    project_division_ids: Mapped[Optional[list]] = mapped_column(JSON)  # Array of project division/subdivision UUIDs (from project_divisions SettingList)
    onboarding_document_ids: Mapped[Optional[list]] = mapped_column(JSON)  # From invite: null = all hiring_package; [] = none; [ids] = subset
    invite_additional_documents: Mapped[Optional[list]] = mapped_column(JSON)  # From invite additional_documents
    invite_additional_documents_applied_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    invited_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    # Copied from Invite.created_from_ip at accept — used when firing invite signature requests.
    invited_from_ip: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)

    # Sistema / Auditoria
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    # Manual marker: last calendar day Bamboo files were synced/updated for this employee (admin-only write)
    bamboo_files_last_sync_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


# Multi-record tables
class EmployeePassport(Base):
    __tablename__ = "employee_passports"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    passport_number: Mapped[str] = mapped_column(String(100))
    issuing_country: Mapped[Optional[str]] = mapped_column(String(100))
    issued_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    expiry_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class EmployeeEducation(Base):
    __tablename__ = "employee_education"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    college_institution: Mapped[Optional[str]] = mapped_column(String(255))
    degree: Mapped[Optional[str]] = mapped_column(String(255))
    major_specialization: Mapped[Optional[str]] = mapped_column(String(255))
    gpa: Mapped[Optional[str]] = mapped_column(String(50))
    start_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    end_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class EmployeeEmergencyContact(Base):
    __tablename__ = "employee_emergency_contacts"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    relationship: Mapped[Optional[str]] = mapped_column(String(100))
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    work_phone: Mapped[Optional[str]] = mapped_column(String(100))
    home_phone: Mapped[Optional[str]] = mapped_column(String(100))
    mobile_phone: Mapped[Optional[str]] = mapped_column(String(100))
    email: Mapped[Optional[str]] = mapped_column(String(255))
    address: Mapped[Optional[str]] = mapped_column(String(500))


class EmployeeDependent(Base):
    __tablename__ = "employee_dependents"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    relationship: Mapped[Optional[str]] = mapped_column(String(100))
    gender: Mapped[Optional[str]] = mapped_column(String(50))
    ssn: Mapped[Optional[str]] = mapped_column(String(100))
    birth_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class EmployeeFolder(Base):
    __tablename__ = "employee_folders"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    parent_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("employee_folders.id", ondelete="SET NULL"))
    sort_index: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))

class EmployeeTrainingRecord(Base):
    """HR training log (manual entry and optional mirror row when an internal LMS course completes with matrix sync)."""
    __tablename__ = "employee_training_records"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    subcontractor_worker_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subcontractor_workers.id", ondelete="CASCADE"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    provider: Mapped[Optional[str]] = mapped_column(String(500))
    category: Mapped[Optional[str]] = mapped_column(String(100))
    delivery_format: Mapped[Optional[str]] = mapped_column(String(50))  # in_person | online | hybrid
    start_date: Mapped[Optional[Date]] = mapped_column(Date)
    end_date: Mapped[Optional[Date]] = mapped_column(Date)
    completion_date: Mapped[Optional[Date]] = mapped_column(Date)  # required when status is completed/expired
    duration_hours: Mapped[Optional[float]] = mapped_column(Numeric(10, 2))
    status: Mapped[str] = mapped_column(String(50), default="completed")  # completed | in_progress | scheduled | expired
    certificate_number: Mapped[Optional[str]] = mapped_column(String(255))
    expiry_date: Mapped[Optional[Date]] = mapped_column(Date)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    # Safety / training schedule (spreadsheet-style: crew, location, session time)
    crew: Mapped[Optional[str]] = mapped_column(String(200))
    location: Mapped[Optional[str]] = mapped_column(String(500))
    session_time: Mapped[Optional[str]] = mapped_column(String(120))
    # Standard training matrix slug (see app.training_matrix_catalog)
    matrix_training_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    updated_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    worker = relationship("SubcontractorWorker", back_populates="training_records", foreign_keys=[subcontractor_worker_id])


class EmployeeVisa(Base):
    __tablename__ = "employee_visas"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    visa_type: Mapped[Optional[str]] = mapped_column(String(100))  # e.g., Work Permit, Visitor Visa, PR Card
    visa_number: Mapped[Optional[str]] = mapped_column(String(100))
    issuing_country: Mapped[Optional[str]] = mapped_column(String(100))
    issued_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    expiry_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    status: Mapped[Optional[str]] = mapped_column(String(100))  # e.g., Active, Expired, Pending
    notes: Mapped[Optional[str]] = mapped_column(String(1000))
    # Optional linkage to uploaded file object (from /files)
    file_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))


class TimeOffBalance(Base):
    """Time off balance/credits for employees"""
    __tablename__ = "time_off_balances"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    policy_name: Mapped[str] = mapped_column(String(100), nullable=False)  # e.g., "Vacation", "Sick Leave", "Personal Days"
    balance_hours: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False, default=0.0)  # Current balance in hours
    accrued_hours: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False, default=0.0)  # Total accrued
    used_hours: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False, default=0.0)  # Total used
    year: Mapped[int] = mapped_column(Integer, nullable=False)  # Year this balance applies to
    last_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))  # Last sync from BambooHR
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    
    __table_args__ = (
        # Unique constraint: one balance per user, policy, and year
        UniqueConstraint('user_id', 'policy_name', 'year', name='uq_time_off_balance_user_policy_year'),
    )


class TimeOffRequest(Base):
    """Time off requests from employees"""
    __tablename__ = "time_off_requests"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    policy_name: Mapped[str] = mapped_column(String(100), nullable=False)  # e.g., "Vacation", "Sick Leave"
    start_date: Mapped[Date] = mapped_column(Date, nullable=False)
    end_date: Mapped[Date] = mapped_column(Date, nullable=False)
    hours: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False)  # Total hours requested
    notes: Mapped[Optional[str]] = mapped_column(String(1000))  # Employee's notes/reason
    status: Mapped[str] = mapped_column(String(50), default="pending")  # pending|approved|rejected|cancelled
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    review_notes: Mapped[Optional[str]] = mapped_column(String(1000))  # Reviewer's notes
    bamboohr_request_id: Mapped[Optional[str]] = mapped_column(String(100))  # ID from BambooHR if synced
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class TimeOffHistory(Base):
    """Time off balance history/transactions from BambooHR"""
    __tablename__ = "time_off_history"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    policy_name: Mapped[str] = mapped_column(String(100), nullable=False)  # e.g., "Vacation", "Sick Leave"
    transaction_date: Mapped[Date] = mapped_column(Date, nullable=False, index=True)  # Date of the transaction
    description: Mapped[Optional[str]] = mapped_column(String(500))  # Description of the transaction
    used_days: Mapped[Optional[float]] = mapped_column(Numeric(10, 2), default=0.0)  # Days used (negative)
    earned_days: Mapped[Optional[float]] = mapped_column(Numeric(10, 2), default=0.0)  # Days earned (positive)
    balance_after: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False)  # Balance after this transaction
    bamboohr_transaction_id: Mapped[Optional[str]] = mapped_column(String(100))  # ID from BambooHR if synced
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    last_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))  # Last sync from BambooHR


class EmployeeDocument(Base):
    __tablename__ = "employee_documents"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # Generic document typing
    doc_type: Mapped[str] = mapped_column(String(100))  # e.g., passport, driver_license, bc_registration
    title: Mapped[Optional[str]] = mapped_column(String(255))
    number: Mapped[Optional[str]] = mapped_column(String(100))
    issuing_country: Mapped[Optional[str]] = mapped_column(String(100))
    issued_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    expiry_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    notes: Mapped[Optional[str]] = mapped_column(String(1000))
    # Optional linkage to uploaded file object (from /files)
    file_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))


HR_DOCUMENTS_FOLDER_NAME = "HR Documents"


class OnboardingBaseDocument(Base):
    """Template PDF for onboarding signing."""
    __tablename__ = "onboarding_base_documents"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="RESTRICT"), nullable=False)
    content_hash: Mapped[Optional[str]] = mapped_column(String(128))
    sign_placement: Mapped[Optional[dict]] = mapped_column(JSON)  # page_index, x, y, w, h
    signature_template: Mapped[Optional[dict]] = mapped_column(JSON)  # version + fields[] (PDF overlay template)
    default_deadline_days: Mapped[int] = mapped_column(Integer, default=7)
    # Per-document onboarding preferences (replaces package-item config for HR onboarding)
    assignee_type: Mapped[str] = mapped_column(String(20), default="employee")  # employee | user
    assignee_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True)
    # When assignee_type is user: one or more users who receive the document (UUID strings); legacy assignee_user_id may still exist alone
    assignee_user_ids: Mapped[Optional[list]] = mapped_column(JSON)
    required: Mapped[bool] = mapped_column(Boolean, default=True)
    employee_visible: Mapped[bool] = mapped_column(Boolean, default=True)
    # hiring_package = default invite package; additional = optional invite extras only
    package_role: Mapped[str] = mapped_column(String(32), default="hiring_package", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    display_name: Mapped[Optional[str]] = mapped_column(String(255))
    notification_message: Mapped[Optional[str]] = mapped_column(String(4000))
    delivery_mode: Mapped[str] = mapped_column(String(20), default="on_hire")  # on_hire | custom | none
    delivery_amount: Mapped[Optional[int]] = mapped_column(Integer)
    delivery_unit: Mapped[Optional[str]] = mapped_column(String(16))  # days | weeks | months
    delivery_direction: Mapped[Optional[str]] = mapped_column(String(16))  # before | after
    requires_signature: Mapped[bool] = mapped_column(Boolean, default=True)
    notification_policy: Mapped[Optional[dict]] = mapped_column(JSON)
    signing_deadline_days: Mapped[int] = mapped_column(Integer, default=7)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class OnboardingPackage(Base):
    __tablename__ = "onboarding_packages"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(String(1000))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # When False, automatic assignment of base documents for signature is skipped (admin toggle).
    document_delivery_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class OnboardingPackageItem(Base):
    __tablename__ = "onboarding_package_items"

    id: Mapped[uuid.UUID] = uuid_pk()
    package_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("onboarding_packages.id", ondelete="CASCADE"), index=True)
    base_document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("onboarding_base_documents.id", ondelete="CASCADE"), index=True)
    required: Mapped[bool] = mapped_column(Boolean, default=True)
    employee_visible: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    display_name: Mapped[Optional[str]] = mapped_column(String(255))
    notification_message: Mapped[Optional[str]] = mapped_column(String(4000))
    delivery_mode: Mapped[str] = mapped_column(String(20), default="on_hire")  # on_hire | custom | none
    delivery_amount: Mapped[Optional[int]] = mapped_column(Integer)
    delivery_unit: Mapped[Optional[str]] = mapped_column(String(16))  # days | weeks | months
    delivery_direction: Mapped[Optional[str]] = mapped_column(String(16))  # before | after
    requires_signature: Mapped[bool] = mapped_column(Boolean, default=True)
    notification_policy: Mapped[Optional[dict]] = mapped_column(JSON)
    recipient_scope: Mapped[str] = mapped_column(String(24), default="everyone")  # everyone | specific_users
    recipient_user_ids: Mapped[Optional[list]] = mapped_column(JSON)  # UUID strings when specific_users
    signing_deadline_days: Mapped[int] = mapped_column(Integer, default=7)  # days to sign after available_at


class OnboardingTrigger(Base):
    __tablename__ = "onboarding_triggers"

    id: Mapped[uuid.UUID] = uuid_pk()
    package_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("onboarding_packages.id", ondelete="CASCADE"), index=True)
    condition_type: Mapped[str] = mapped_column(String(50), nullable=False)  # all | division | flag
    condition_value: Mapped[Optional[dict]] = mapped_column(JSON)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class OnboardingAssignment(Base):
    __tablename__ = "onboarding_assignments"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    package_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("onboarding_packages.id", ondelete="CASCADE"), index=True)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    assigned_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))


class OnboardingAssignmentItem(Base):
    __tablename__ = "onboarding_assignment_items"

    id: Mapped[uuid.UUID] = uuid_pk()
    assignment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("onboarding_assignments.id", ondelete="CASCADE"), index=True)
    base_document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("onboarding_base_documents.id", ondelete="CASCADE"), index=True)
    required: Mapped[bool] = mapped_column(Boolean, default=True)
    employee_visible: Mapped[bool] = mapped_column(Boolean, default=True)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # scheduled | pending | signed
    display_name: Mapped[Optional[str]] = mapped_column(String(255))
    user_message: Mapped[Optional[str]] = mapped_column(String(4000))
    signed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    signed_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"))
    # When the signer is not the new hire, which user this document is about (new employee)
    subject_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True)
    # invite = assigned via Invite New User / hire profile-complete package; null = resend/manual
    origin: Mapped[Optional[str]] = mapped_column(String(32), nullable=True, index=True)


class OnboardingSignedDocument(Base):
    __tablename__ = "onboarding_signed_documents"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    base_document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("onboarding_base_documents.id", ondelete="CASCADE"), index=True)
    assignment_item_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("onboarding_assignment_items.id", ondelete="SET NULL"))
    signed_file_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="RESTRICT"), nullable=False)
    employee_document_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("employee_documents.id", ondelete="SET NULL"))
    certificate_hash: Mapped[Optional[str]] = mapped_column(String(128))
    signer_name: Mapped[Optional[str]] = mapped_column(String(255))
    signer_email: Mapped[Optional[str]] = mapped_column(String(255))
    signed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    ip_address: Mapped[Optional[str]] = mapped_column(String(100))
    user_agent: Mapped[Optional[str]] = mapped_column(String(500))
    acceptance_text: Mapped[Optional[str]] = mapped_column(String(2000))


# =====================
# Inventory domain
# =====================

# Employee notes
class EmployeeNote(Base):
    __tablename__ = "employee_notes"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    category: Mapped[Optional[str]] = mapped_column(String(100))
    text: Mapped[str] = mapped_column(String(2000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))


# =====================
# Employee Management domain
# =====================

class EmployeeSalaryHistory(Base):
    """Histórico de mudanças de salário do funcionário"""
    __tablename__ = "employee_salary_history"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    previous_salary: Mapped[Optional[str]] = mapped_column(String(100))  # Salário anterior
    new_salary: Mapped[str] = mapped_column(String(100), nullable=False)  # Novo salário
    pay_type: Mapped[Optional[str]] = mapped_column(String(50))  # hourly|salary|contract
    effective_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)  # Data de vigência
    justification: Mapped[str] = mapped_column(Text, nullable=False)  # Justificativa da mudança
    requested_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=False)  # Quem solicitou
    approved_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))  # Quem aprovou (se necessário)
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    
    # Indexes
    __table_args__ = (
        Index('idx_salary_history_user_date', 'user_id', 'effective_date'),
    )


class EmployeeLoan(Base):
    """Empréstimos que funcionários pegam da empresa"""
    __tablename__ = "employee_loans"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    loan_amount: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False)  # Valor total do empréstimo
    base_amount: Mapped[Optional[float]] = mapped_column(Numeric(10, 2))  # Valor base do empréstimo (antes dos fees)
    fees_percent: Mapped[Optional[float]] = mapped_column(Numeric(5, 2))  # Porcentagem de fees/juros
    remaining_balance: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False)  # Saldo restante
    weekly_payment: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False)  # Valor do pagamento semanal
    loan_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)  # Data do empréstimo
    payment_method: Mapped[Optional[str]] = mapped_column(String(50))  # Payroll|Manual
    status: Mapped[str] = mapped_column(String(50), default="active")  # active|closed|cancelled
    description: Mapped[Optional[str]] = mapped_column(Text)  # Descrição do empréstimo
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    paid_off_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    
    # Relationships
    payments = relationship("LoanPayment", back_populates="loan", cascade="all, delete-orphan", order_by="LoanPayment.payment_date.desc()")


class LoanPayment(Base):
    """Pagamentos semanais de empréstimos"""
    __tablename__ = "loan_payments"

    id: Mapped[uuid.UUID] = uuid_pk()
    loan_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("employee_loans.id", ondelete="CASCADE"), nullable=False, index=True)
    payment_amount: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False)  # Valor do pagamento
    payment_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)  # Data do pagamento
    payment_method: Mapped[Optional[str]] = mapped_column(String(50))  # Payroll|Manual
    balance_after: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False)  # Saldo após o pagamento
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    
    # Relationships
    loan = relationship("EmployeeLoan", back_populates="payments")
    
    # Indexes
    __table_args__ = (
        Index('idx_loan_payment_date', 'loan_id', 'payment_date'),
    )


class EmployeeReport(Base):
    """Reports/Ocorrências oficiais relacionadas a funcionários"""
    __tablename__ = "employee_reports"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    subcontractor_worker_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subcontractor_workers.id", ondelete="CASCADE"), nullable=True, index=True
    )
    
    # Basic information
    report_type: Mapped[str] = mapped_column(String(50), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    occurrence_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)  # Data da ocorrência
    severity: Mapped[str] = mapped_column(String(20), nullable=False, default="Medium")  # Low, Medium, High
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="Pending Review")
    
    # Type-specific fields
    # For Fine
    vehicle: Mapped[Optional[str]] = mapped_column(String(255))
    ticket_number: Mapped[Optional[str]] = mapped_column(String(100))
    fine_amount: Mapped[Optional[float]] = mapped_column(Numeric(10, 2))
    due_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    
    # For Warning/Suspension
    related_project_department: Mapped[Optional[str]] = mapped_column(String(255))
    
    # For Suspension
    suspension_start_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    suspension_end_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    
    # For Behavior Note
    behavior_note_type: Mapped[Optional[str]] = mapped_column(String(20))  # Positive, Negative
    
    # Audit fields
    reported_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=False)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    
    # Relationships
    worker = relationship("SubcontractorWorker", back_populates="reports", foreign_keys=[subcontractor_worker_id])
    attachments = relationship("ReportAttachment", back_populates="report", cascade="all, delete-orphan", order_by="ReportAttachment.created_at")
    comments = relationship("ReportComment", back_populates="report", cascade="all, delete-orphan", order_by="ReportComment.created_at")
    
    # Indexes
    __table_args__ = (
        Index('idx_report_user_date', 'user_id', 'occurrence_date'),
        Index('idx_report_status', 'status'),
        Index('idx_report_type', 'report_type'),
    )


class ReportAttachment(Base):
    """Anexos de arquivos para reports"""
    __tablename__ = "report_attachments"

    id: Mapped[uuid.UUID] = uuid_pk()
    report_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("employee_reports.id", ondelete="CASCADE"), nullable=False, index=True)
    file_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="CASCADE"), nullable=False)
    file_name: Mapped[Optional[str]] = mapped_column(String(255))
    file_size: Mapped[Optional[int]] = mapped_column(Integer)
    file_type: Mapped[Optional[str]] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=False)
    
    # Relationships
    report = relationship("EmployeeReport", back_populates="attachments")


class ReportComment(Base):
    """Comentários/Timeline para reports"""
    __tablename__ = "report_comments"

    id: Mapped[uuid.UUID] = uuid_pk()
    report_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("employee_reports.id", ondelete="CASCADE"), nullable=False, index=True)
    comment_text: Mapped[str] = mapped_column(Text, nullable=False)
    comment_type: Mapped[str] = mapped_column(String(50), default="comment")  # comment, status_change, system
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=False)
    
    # Relationships
    report = relationship("EmployeeReport", back_populates="comments")
    
    # Indexes
    __table_args__ = (
        Index('idx_report_comment_date', 'report_id', 'created_at'),
    )


class EmployeeNotice(Base):
    """Ocorrências (positivas e negativas) do funcionário"""
    __tablename__ = "employee_notices"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    notice_type: Mapped[str] = mapped_column(String(50), nullable=False)  # positive|negative|warning|commendation
    title: Mapped[str] = mapped_column(String(255), nullable=False)  # Título da ocorrência
    description: Mapped[str] = mapped_column(Text, nullable=False)  # Descrição detalhada
    justification: Mapped[Optional[str]] = mapped_column(Text)  # Justificativa (para ocorrências negativas)
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=False)  # Quem criou a ocorrência
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    incident_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))  # Data do incidente (pode ser diferente da data de criação)
    attachments: Mapped[Optional[list]] = mapped_column(JSON)  # Lista de IDs de arquivos anexados
    acknowledged_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))  # Funcionário que reconheceu
    acknowledged_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    
    # Indexes
    __table_args__ = (
        Index('idx_notice_user_type_date', 'user_id', 'notice_type', 'created_at'),
    )


class EmployeeFineTicket(Base):
    """Multas e tickets do funcionário"""
    __tablename__ = "employee_fines_tickets"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    type: Mapped[str] = mapped_column(String(50), nullable=False)  # fine|ticket|violation
    title: Mapped[str] = mapped_column(String(255), nullable=False)  # Título da multa/ticket
    description: Mapped[Optional[str]] = mapped_column(Text)  # Descrição
    amount: Mapped[Optional[float]] = mapped_column(Numeric(10, 2))  # Valor da multa (se aplicável)
    issue_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)  # Data da ocorrência
    due_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))  # Data de vencimento do pagamento
    status: Mapped[str] = mapped_column(String(50), default="pending")  # pending|paid|waived|cancelled
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    paid_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    attachments: Mapped[Optional[list]] = mapped_column(JSON)  # Lista de IDs de arquivos anexados
    
    # Indexes
    __table_args__ = (
        Index('idx_fine_ticket_user_status', 'user_id', 'status'),
        Index('idx_fine_ticket_due_date', 'due_date'),
    )


class EmployeeEquipment(Base):
    """Ferramentas e equipamentos que o funcionário possui da empresa"""
    __tablename__ = "employee_equipment"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    equipment_type: Mapped[str] = mapped_column(String(100), nullable=False)  # phone|notebook|tool|vehicle|other
    name: Mapped[str] = mapped_column(String(255), nullable=False)  # Nome/descrição do equipamento
    brand: Mapped[Optional[str]] = mapped_column(String(100))  # Marca
    model: Mapped[Optional[str]] = mapped_column(String(100))  # Modelo
    serial_number: Mapped[Optional[str]] = mapped_column(String(255))  # Número de série
    asset_tag: Mapped[Optional[str]] = mapped_column(String(100))  # Tag de ativo da empresa
    assigned_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)  # Data de atribuição
    return_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))  # Data de devolução
    status: Mapped[str] = mapped_column(String(50), default="assigned")  # assigned|returned|lost|damaged
    condition: Mapped[Optional[str]] = mapped_column(String(50))  # new|good|fair|poor|damaged
    value: Mapped[Optional[float]] = mapped_column(Numeric(10, 2))  # Valor do equipamento
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    
    # Indexes
    __table_args__ = (
        Index('idx_equipment_user_status', 'user_id', 'status'),
        Index('idx_equipment_type', 'equipment_type'),
    )

class InventoryProduct(Base):
    __tablename__ = "inventory_products"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    unit: Mapped[str] = mapped_column(String(50), nullable=False)
    stock_quantity: Mapped[int] = mapped_column(Integer, default=0)
    reorder_point: Mapped[int] = mapped_column(Integer, default=0)


class Supplier(Base):
    __tablename__ = "suppliers"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    legal_name: Mapped[Optional[str]] = mapped_column(String(255))
    email: Mapped[Optional[str]] = mapped_column(String(255))
    phone: Mapped[Optional[str]] = mapped_column(String(100))
    website: Mapped[Optional[str]] = mapped_column(String(255))

    address_line1: Mapped[Optional[str]] = mapped_column(String(255))
    address_line2: Mapped[Optional[str]] = mapped_column(String(255))
    city: Mapped[Optional[str]] = mapped_column(String(100))
    province: Mapped[Optional[str]] = mapped_column(String(100))
    postal_code: Mapped[Optional[str]] = mapped_column(String(50))
    country: Mapped[Optional[str]] = mapped_column(String(100))

    tax_number: Mapped[Optional[str]] = mapped_column(String(100))
    payment_terms: Mapped[Optional[str]] = mapped_column(String(100))  # e.g., Net 30
    currency: Mapped[Optional[str]] = mapped_column(String(10))  # e.g., CAD, USD
    lead_time_days: Mapped[Optional[int]] = mapped_column(Integer)
    category: Mapped[Optional[str]] = mapped_column(String(100))
    status: Mapped[Optional[str]] = mapped_column(String(50))  # active, paused
    notes: Mapped[Optional[str]] = mapped_column(String(2000))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    image_base64: Mapped[Optional[str]] = mapped_column(String)

    contacts = relationship("SupplierContact", back_populates="supplier", cascade="all, delete-orphan")


class SupplierContact(Base):
    __tablename__ = "supplier_contacts"

    id: Mapped[uuid.UUID] = uuid_pk()
    supplier_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("suppliers.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    email: Mapped[Optional[str]] = mapped_column(String(255))
    phone: Mapped[Optional[str]] = mapped_column(String(100))
    phone_extension: Mapped[Optional[str]] = mapped_column(String(20))
    title: Mapped[Optional[str]] = mapped_column(String(100))
    notes: Mapped[Optional[str]] = mapped_column(String(1000))
    image_base64: Mapped[Optional[str]] = mapped_column(String)

    supplier = relationship("Supplier", back_populates="contacts")


class InventoryOrder(Base):
    __tablename__ = "inventory_orders"

    id: Mapped[uuid.UUID] = uuid_pk()
    supplier_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=False)
    contact_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("supplier_contacts.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(50), default="pending")
    order_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    delivered_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    email_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    email_sent_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    items = relationship("InventoryOrderItem", back_populates="order", cascade="all, delete-orphan")

    @property
    def order_code(self) -> str:
        # Human-friendly code derived from UUID prefix
        return f"MK{str(self.id).split('-')[0].upper()}"


class InventoryOrderItem(Base):
    __tablename__ = "inventory_order_items"

    id: Mapped[uuid.UUID] = uuid_pk()
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("inventory_orders.id", ondelete="CASCADE"), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("inventory_products.id", ondelete="RESTRICT"), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)

    order = relationship("InventoryOrder", back_populates="items")


# =====================
# Estimate system domain
# =====================

class Material(Base):
    __tablename__ = "materials"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    category = Column(String)
    supplier_id = Column(Integer)
    supplier_name = Column(String)
    unit = Column(String)
    price = Column(Float)
    last_updated = Column(DateTime, default=datetime.utcnow)
    notes = Column(String)
    description = Column(String)
    image_base64 = Column(String)
    unit_type = Column(String)
    units_per_package = Column(Float)
    coverage_sqs = Column(Float)
    coverage_ft2 = Column(Float)
    coverage_m2 = Column(Float)
    technical_manual_url = Column(String)


class Estimate(Base):
    __tablename__ = "estimates"

    id = Column(Integer, primary_key=True, index=True)
    project_id = mapped_column(UUID(as_uuid=True))
    total_cost = Column(Float)
    markup = Column(Float)
    created_by = mapped_column(UUID(as_uuid=True))
    created_at = Column(DateTime, default=datetime.utcnow)
    version = Column(String)
    notes = Column(String)


class EstimateItem(Base):
    __tablename__ = "estimate_items"

    id = Column(Integer, primary_key=True, index=True)
    estimate_id = Column(Integer, ForeignKey("estimates.id"))
    material_id = Column(Integer, ForeignKey("materials.id"))  # Optional for manual entries
    quantity = Column(Float)
    unit_price = Column(Float)
    total_price = Column(Float)
    section = Column(String)
    description = Column(String)  # For manual entries (labour, sub-contractors, shop)
    item_type = Column(String)  # 'product', 'labour', 'subcontractor', 'shop'
    
    # Report tracking fields
    added_via_report_id = Column(UUID(as_uuid=True), ForeignKey("project_reports.id"), nullable=True)
    added_via_report_date = Column(DateTime(timezone=True), nullable=True)
    
    # Product snapshot fields - preserve product data at time of addition to estimate
    product_name_snapshot = Column(String, nullable=True)
    product_unit_snapshot = Column(String, nullable=True)
    product_supplier_name_snapshot = Column(String, nullable=True)
    product_price_snapshot = Column(Float, nullable=True)


class RelatedProduct(Base):
    __tablename__ = "related_products"

    id = Column(Integer, primary_key=True, index=True)
    product_a_id = Column(Integer, ForeignKey("materials.id"), nullable=False)
    product_b_id = Column(Integer, ForeignKey("materials.id"), nullable=False)
    __table_args__ = (UniqueConstraint("product_a_id", "product_b_id", name="uq_related_pair"),)


# =====================
# Chat domain
# =====================


class ChatConversation(Base):
    __tablename__ = "chat_conversations"

    id: Mapped[uuid.UUID] = uuid_pk()
    title: Mapped[Optional[str]] = mapped_column(String(255))
    is_group: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class ChatConversationMember(Base):
    __tablename__ = "chat_conversation_members"

    id: Mapped[uuid.UUID] = uuid_pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("chat_conversations.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    __table_args__ = (UniqueConstraint("conversation_id", "user_id", name="uq_chat_member"),)


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[uuid.UUID] = uuid_pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("chat_conversations.id", ondelete="CASCADE"), index=True
    )
    sender_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    content: Mapped[str] = mapped_column(String(4000), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, index=True)


class ChatMessageRead(Base):
    __tablename__ = "chat_message_reads"

    id: Mapped[uuid.UUID] = uuid_pk()
    message_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("chat_messages.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    __table_args__ = (UniqueConstraint("message_id", "user_id", name="uq_chat_read"),)


# =====================
# Task Request & Execution domain
# =====================


class TaskRequest(Base):
    __tablename__ = "task_requests"

    id: Mapped[uuid.UUID] = uuid_pk()
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(50), default="new", index=True)
    priority: Mapped[str] = mapped_column(String(20), default="normal")
    due_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)

    requested_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    requested_by_name: Mapped[Optional[str]] = mapped_column(String(255))

    target_type: Mapped[str] = mapped_column(String(20), default="user", index=True)  # user|division
    target_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    target_user_name: Mapped[Optional[str]] = mapped_column(String(255))
    target_division_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), index=True)
    target_division_label: Mapped[Optional[str]] = mapped_column(String(255))

    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"), index=True
    )
    project_name: Mapped[Optional[str]] = mapped_column(String(255))
    project_code: Mapped[Optional[str]] = mapped_column(String(50))

    accepted_task_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), index=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    messages = relationship(
        "TaskRequestMessage",
        back_populates="request",
        cascade="all, delete-orphan",
        order_by="TaskRequestMessage.created_at",
    )
    task = relationship("TaskItem", back_populates="request", uselist=False)


class TaskRequestMessage(Base):
    __tablename__ = "task_request_messages"

    id: Mapped[uuid.UUID] = uuid_pk()
    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("task_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sender_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    sender_name: Mapped[Optional[str]] = mapped_column(String(255))
    message_type: Mapped[str] = mapped_column(String(50), default="note")
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, index=True)

    request = relationship("TaskRequest", back_populates="messages")


class TaskItem(Base):
    __tablename__ = "tasks_v2"

    id: Mapped[uuid.UUID] = uuid_pk()
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(50), default="accepted", index=True)  # accepted|in_progress|done
    priority: Mapped[str] = mapped_column(String(20), default="normal")
    due_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)

    requested_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    requested_by_name: Mapped[Optional[str]] = mapped_column(String(255))

    assigned_to_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    assigned_to_name: Mapped[Optional[str]] = mapped_column(String(255))
    assigned_division_label: Mapped[Optional[str]] = mapped_column(String(255), index=True)

    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"), index=True
    )
    project_name: Mapped[Optional[str]] = mapped_column(String(255))
    project_code: Mapped[Optional[str]] = mapped_column(String(50))

    origin_type: Mapped[str] = mapped_column(String(50), default="manual_request", index=True)
    origin_reference: Mapped[Optional[str]] = mapped_column(String(255))
    origin_id: Mapped[Optional[str]] = mapped_column(String(255), index=True)

    request_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("task_requests.id", ondelete="SET NULL"), index=True
    )

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)
    started_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    started_by_name: Mapped[Optional[str]] = mapped_column(String(255))

    concluded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)
    concluded_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    concluded_by_name: Mapped[Optional[str]] = mapped_column(String(255))

    archived_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)

    request = relationship("TaskRequest", back_populates="task")


class TaskLogEntry(Base):
    """
    Append-only activity log for tasks (Trello-like).
    Stores comments and system events (status/title/description changes).
    """
    __tablename__ = "task_log_entries"

    id: Mapped[uuid.UUID] = uuid_pk()
    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tasks_v2.id", ondelete="CASCADE"), nullable=False, index=True
    )

    entry_type: Mapped[str] = mapped_column(String(50), default="comment", index=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)

    actor_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    actor_name: Mapped[Optional[str]] = mapped_column(String(255))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, index=True)


class AutoTaskRoute(Base):
    """Admin-configured recipients and SLA for a coded auto-task trigger."""
    __tablename__ = "auto_task_routes"

    id: Mapped[uuid.UUID] = uuid_pk()
    trigger_key: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    recipient_user_ids: Mapped[Optional[list]] = mapped_column(JSON, default=list)
    recipient_division_ids: Mapped[Optional[list]] = mapped_column(JSON, default=list)
    due_in_days: Mapped[Optional[int]] = mapped_column(Integer)
    # invite_sent | hire_date — when hire_date, due = hire_date + due_in_days
    due_anchor: Mapped[Optional[str]] = mapped_column(String(32), default="invite_sent")
    task_title: Mapped[Optional[str]] = mapped_column(String(255))
    task_description: Mapped[Optional[str]] = mapped_column(Text)
    notify_push: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notify_email: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    starts_after_key: Mapped[Optional[str]] = mapped_column(String(100))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )


class AutoTaskLog(Base):
    """One row per trigger firing (created, skipped, or error)."""
    __tablename__ = "auto_task_logs"

    id: Mapped[uuid.UUID] = uuid_pk()
    trigger_key: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    origin_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    origin_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    origin_label: Mapped[Optional[str]] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    task_ids: Mapped[Optional[list]] = mapped_column(JSON, default=list)
    payload_json: Mapped[Optional[dict]] = mapped_column(JSON)
    error_message: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, index=True)

    __table_args__ = (
        Index("idx_auto_task_log_trigger_origin", "trigger_key", "origin_id"),
    )


# Dispatch & Time Tracking Models

class Shift(Base):
    """Shift scheduling for workers on projects"""
    __tablename__ = "shifts"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    worker_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    date: Mapped[Date] = mapped_column(Date, nullable=False)  # Local date
    start_time: Mapped[Time] = mapped_column(Time(timezone=False), nullable=False)  # Local time
    end_time: Mapped[Time] = mapped_column(Time(timezone=False), nullable=False)  # Local time
    status: Mapped[str] = mapped_column(String(50), default="scheduled")  # scheduled|cancelled
    default_break_min: Mapped[int] = mapped_column(Integer, default=30)  # Break duration in minutes
    geofences: Mapped[Optional[list]] = mapped_column(JSON)  # List of {lat, lng, radius_m} geofences
    job_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), index=True)  # Job type/task identifier (to be linked to Job model when available)
    job_name: Mapped[Optional[str]] = mapped_column(String(255))  # Job name snapshot (for reference)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    # Multi-worker create: shared token per date; optional lead/helper roles
    crew_group_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), index=True)
    crew_role: Mapped[Optional[str]] = mapped_column(String(20))  # lead | helper | null
    # Worker confirmation: pending (not seen) | viewed | accepted | declined
    ack_status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending", nullable=False)
    ack_viewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    ack_responded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    ack_note: Mapped[Optional[str]] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cancelled_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    # Indexes for conflict checking
    __table_args__ = (
        Index('idx_shifts_worker_date_time', 'worker_id', 'date', 'start_time', 'end_time'),
        Index('idx_shifts_project_date', 'project_id', 'date'),
        Index('idx_shifts_crew_group_id', 'crew_group_id'),
    )


class ShiftResponse(Base):
    """History of a worker seeing, accepting, or declining a shift."""
    __tablename__ = "shift_responses"

    id: Mapped[uuid.UUID] = uuid_pk()
    shift_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("shifts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    worker_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(20), nullable=False)  # viewed|accepted|declined|reset
    note: Mapped[Optional[str]] = mapped_column(Text)
    shift_date: Mapped[Date] = mapped_column(Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    __table_args__ = (
        Index("idx_shift_responses_worker_created", "worker_id", "created_at"),
    )


class ProjectStatusHistory(Base):
    """Append-only log of project status transitions (automatic and manual)."""
    __tablename__ = "project_status_history"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    from_status_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    from_status_label: Mapped[Optional[str]] = mapped_column(String(100))
    from_workflow_key: Mapped[Optional[str]] = mapped_column(String(50))
    to_status_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    to_status_label: Mapped[Optional[str]] = mapped_column(String(100))
    to_workflow_key: Mapped[Optional[str]] = mapped_column(String(50))
    # auto | scheduler | manual (admin force / PATCH) | action (foreman/billing button)
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="auto")
    reason: Mapped[Optional[str]] = mapped_column(Text)
    actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    context: Mapped[Optional[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    __table_args__ = (
        Index("idx_project_status_history_project_created", "project_id", "created_at"),
    )


class ProjectWorkflowAlert(Base):
    """De-duplicates workflow alerts (e.g. shift starts with no confirmed foreman)."""
    __tablename__ = "project_workflow_alerts"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dedupe_key: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    kind: Mapped[str] = mapped_column(String(50), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class ShiftNoteTemplate(Base):
    """Reusable shift note. Project-scoped or available on every project."""
    __tablename__ = "shift_note_templates"

    id: Mapped[uuid.UUID] = uuid_pk()
    scope: Mapped[str] = mapped_column(String(20), nullable=False)  # project|global
    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("idx_shift_note_templates_scope", "scope"),
    )


class WorkType(Base):
    """Operational activity / project costing classification chosen at time entry.

    Independent of payroll treatment (PayrollCode / Sage Payroll Income).
    Regular is the default so most employees never pick. Sage Item mapping is later.
    """
    __tablename__ = "work_types"

    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sort_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sage_service_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    overtime_exempt: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    deduction_exempt: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class Attendance(Base):
    """Worker clock-in/out attendance records - single record per event"""
    __tablename__ = "attendance"

    id: Mapped[uuid.UUID] = uuid_pk()
    shift_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("shifts.id", ondelete="CASCADE"), nullable=True, index=True)  # Optional for direct attendance (non-scheduled)
    worker_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    
    # Clock-in fields
    clock_in_time: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)  # Selected clock-in time (after rounding)
    clock_in_entered_utc: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)  # When clock-in record was created
    clock_in_gps_lat: Mapped[Optional[float]] = mapped_column(Numeric(10, 7), nullable=True)  # GPS latitude for clock-in
    clock_in_gps_lng: Mapped[Optional[float]] = mapped_column(Numeric(10, 7), nullable=True)  # GPS longitude for clock-in
    clock_in_gps_accuracy_m: Mapped[Optional[float]] = mapped_column(Numeric(10, 2), nullable=True)  # GPS accuracy for clock-in
    clock_in_mocked_flag: Mapped[bool] = mapped_column(Boolean, default=False)  # Flag if GPS was mocked for clock-in
    
    # Clock-out fields
    clock_out_time: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)  # Selected clock-out time (after rounding)
    clock_out_entered_utc: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)  # When clock-out record was created
    clock_out_gps_lat: Mapped[Optional[float]] = mapped_column(Numeric(10, 7), nullable=True)  # GPS latitude for clock-out
    clock_out_gps_lng: Mapped[Optional[float]] = mapped_column(Numeric(10, 7), nullable=True)  # GPS longitude for clock-out
    clock_out_gps_accuracy_m: Mapped[Optional[float]] = mapped_column(Numeric(10, 2), nullable=True)  # GPS accuracy for clock-out
    clock_out_mocked_flag: Mapped[bool] = mapped_column(Boolean, default=False)  # Flag if GPS was mocked for clock-out
    
    # Common fields
    status: Mapped[str] = mapped_column(String(20), default="pending")  # approved|pending|rejected
    source: Mapped[str] = mapped_column(String(20), default="app")  # app|supervisor|kiosk|system
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    reason_text: Mapped[Optional[str]] = mapped_column(Text)  # Free-text justification when outside rules
    attachments: Mapped[Optional[list]] = mapped_column(JSON)  # List of file attachments
    break_minutes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, server_default=None)  # Break minutes deducted for shifts >= 5 hours
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    rejected_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    rejected_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    rejection_reason: Mapped[Optional[str]] = mapped_column(Text)

    # Structured period fields (Phase 1). Dual-written with reason_text markers.
    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    predefined_job_code: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, index=True)
    work_type_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("work_types.id", ondelete="SET NULL"), nullable=True, index=True
    )
    entry_kind: Mapped[str] = mapped_column(String(20), default="clock", nullable=False)
    declared_hours: Mapped[Optional[float]] = mapped_column(Numeric(10, 2), nullable=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    # Sage companion export (Time Slips). Companion acks sent/paid; MKHub never opens Sage.
    sage_state: Mapped[str] = mapped_column(String(20), default="none", nullable=False, index=True)
    sage_source_key: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    sage_rec_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    sage_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    sage_paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    sage_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    sage_urgent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # VeriClock history import — unique per punch so re-runs skip duplicates.
    external_ref: Mapped[Optional[str]] = mapped_column(String(80), nullable=True, unique=True, index=True)

    # Legacy fields (for migration compatibility - will be removed after migration)
    type: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)  # in|out - DEPRECATED, kept for migration
    time_entered_utc: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)  # DEPRECATED, kept for migration
    time_selected_utc: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)  # DEPRECATED, kept for migration
    gps_lat: Mapped[Optional[float]] = mapped_column(Numeric(10, 7), nullable=True)  # DEPRECATED, kept for migration
    gps_lng: Mapped[Optional[float]] = mapped_column(Numeric(10, 7), nullable=True)  # DEPRECATED, kept for migration
    gps_accuracy_m: Mapped[Optional[float]] = mapped_column(Numeric(10, 2), nullable=True)  # DEPRECATED, kept for migration
    mocked_flag: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)  # DEPRECATED, kept for migration

    # Indexes for queries
    __table_args__ = (
        Index('idx_attendance_worker_clock_in', 'worker_id', 'clock_in_time'),
        Index('idx_attendance_worker_clock_out', 'worker_id', 'clock_out_time'),
        Index('idx_attendance_shift', 'shift_id'),
        Index('idx_attendance_status', 'status'),
        Index('idx_attendance_project_id', 'project_id'),
        Index('idx_attendance_work_type_id', 'work_type_id'),
    )


class VeriClockEmployeeMap(Base):
    """Temporary VeriClock Employee ID → Hub user map for history import."""

    __tablename__ = "vericlock_employee_maps"

    vericlock_employee_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    hub_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    skip: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    vericlock_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    vericlock_group: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class VeriClockJobMap(Base):
    """Temporary VeriClock Job Code → Hub project / predefined job map."""

    __tablename__ = "vericlock_job_maps"

    vericlock_job_code: Mapped[str] = mapped_column(String(20), primary_key=True)
    hub_project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    predefined_job_code: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    skip: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    vericlock_label: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class SubcontractorCompany(Base):
    """Third-party company providing services to Mack Kirk."""
    __tablename__ = "subcontractor_companies"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    contact_name: Mapped[Optional[str]] = mapped_column(String(255))
    phone: Mapped[Optional[str]] = mapped_column(String(50))
    email: Mapped[Optional[str]] = mapped_column(String(255))
    address_line1: Mapped[Optional[str]] = mapped_column(String(255))
    address_line2: Mapped[Optional[str]] = mapped_column(String(255))
    city: Mapped[Optional[str]] = mapped_column(String(100))
    province: Mapped[Optional[str]] = mapped_column(String(100))
    postal_code: Mapped[Optional[str]] = mapped_column(String(20))
    country: Mapped[Optional[str]] = mapped_column(String(100))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    document_attachment_ids: Mapped[Optional[list]] = mapped_column(JSON)  # list of FileObject id strings
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    workers = relationship("SubcontractorWorker", back_populates="company")
    contacts = relationship(
        "SubcontractorCompanyContact", back_populates="company", cascade="all, delete-orphan"
    )
    company_files = relationship(
        "SubcontractorCompanyFile", back_populates="company", cascade="all, delete-orphan"
    )


class SubcontractorCompanyFile(Base):
    """Library files for a subcontractor company (parallel to client_files, no site scope)."""

    __tablename__ = "subcontractor_company_files"

    id: Mapped[uuid.UUID] = uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subcontractor_companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    file_object_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category: Mapped[Optional[str]] = mapped_column(String(100))
    key: Mapped[Optional[str]] = mapped_column(String(1024))
    original_name: Mapped[Optional[str]] = mapped_column(String(255))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    uploaded_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    deleted_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    company = relationship("SubcontractorCompany", back_populates="company_files")


class SubcontractorCompanyContact(Base):
    """Contact persons for a subcontractor company (similar to client_contacts)."""

    __tablename__ = "subcontractor_company_contacts"

    id: Mapped[uuid.UUID] = uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subcontractor_companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    role_title: Mapped[Optional[str]] = mapped_column(String(100))
    department: Mapped[Optional[str]] = mapped_column(String(100))
    email: Mapped[Optional[str]] = mapped_column(String(255))
    phone: Mapped[Optional[str]] = mapped_column(String(100))
    phone_extension: Mapped[Optional[str]] = mapped_column(String(20))
    mobile_phone: Mapped[Optional[str]] = mapped_column(String(100))
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sort_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(String(1000))
    role_tags: Mapped[Optional[list]] = mapped_column(JSON)
    photo_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"), nullable=True
    )

    company = relationship("SubcontractorCompany", back_populates="contacts")


class SubcontractorWorker(Base):
    """Worker employed by a subcontractor company (not an internal User)."""
    __tablename__ = "subcontractor_workers"

    id: Mapped[uuid.UUID] = uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subcontractor_companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    first_name: Mapped[Optional[str]] = mapped_column(String(255))
    last_name: Mapped[Optional[str]] = mapped_column(String(255))
    middle_name: Mapped[Optional[str]] = mapped_column(String(255))
    preferred_name: Mapped[Optional[str]] = mapped_column(String(255))
    gender: Mapped[Optional[str]] = mapped_column(String(100))
    phone: Mapped[Optional[str]] = mapped_column(String(50))
    email: Mapped[Optional[str]] = mapped_column(String(255))
    photo_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    job_title: Mapped[Optional[str]] = mapped_column(String(255))
    address_line1: Mapped[Optional[str]] = mapped_column(String(255))
    address_line2: Mapped[Optional[str]] = mapped_column(String(255))
    city: Mapped[Optional[str]] = mapped_column(String(100))
    province: Mapped[Optional[str]] = mapped_column(String(100))
    postal_code: Mapped[Optional[str]] = mapped_column(String(20))
    country: Mapped[Optional[str]] = mapped_column(String(100))
    emergency_contact_name: Mapped[Optional[str]] = mapped_column(String(255))
    emergency_contact_relationship: Mapped[Optional[str]] = mapped_column(String(255))
    emergency_contact_phone: Mapped[Optional[str]] = mapped_column(String(100))
    emergency_contact_home_phone: Mapped[Optional[str]] = mapped_column(String(50))
    emergency_contact_work_phone: Mapped[Optional[str]] = mapped_column(String(50))
    emergency_contact_email: Mapped[Optional[str]] = mapped_column(String(255))
    emergency_contact_address: Mapped[Optional[str]] = mapped_column(Text)
    qr_token: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), unique=True, nullable=False, default=uuid.uuid4, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    company = relationship("SubcontractorCompany", back_populates="workers")
    worker_files = relationship(
        "SubcontractorWorkerFile", back_populates="worker", cascade="all, delete-orphan"
    )
    training_records = relationship(
        "EmployeeTrainingRecord", back_populates="worker", foreign_keys="EmployeeTrainingRecord.subcontractor_worker_id"
    )
    reports = relationship(
        "EmployeeReport", back_populates="worker", foreign_keys="EmployeeReport.subcontractor_worker_id"
    )


class SubcontractorWorkerFile(Base):
    """Library files attached to a subcontractor worker (parallel to subcontractor_company_files)."""

    __tablename__ = "subcontractor_worker_files"

    id: Mapped[uuid.UUID] = uuid_pk()
    worker_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subcontractor_workers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    file_object_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category: Mapped[Optional[str]] = mapped_column(String(100))
    key: Mapped[Optional[str]] = mapped_column(String(1024))
    original_name: Mapped[Optional[str]] = mapped_column(String(255))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    uploaded_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    deleted_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    worker = relationship("SubcontractorWorker", back_populates="worker_files")


class SubcontractorAttendance(Base):
    """Clock-in/out session for a subcontractor worker on a project."""
    __tablename__ = "subcontractor_attendance"

    id: Mapped[uuid.UUID] = uuid_pk()
    worker_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subcontractor_workers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subcontractor_companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )

    clock_in_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    clock_in_entered_utc: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    clock_in_confirmed_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    clock_in_notes: Mapped[Optional[str]] = mapped_column(Text)
    clock_in_signature_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"), nullable=True
    )

    clock_out_time: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    clock_out_entered_utc: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    clock_out_confirmed_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    clock_out_notes: Mapped[Optional[str]] = mapped_column(Text)
    clock_out_signature_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"), nullable=True
    )

    total_hours: Mapped[Optional[float]] = mapped_column(Numeric(12, 4))
    break_minutes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="open", nullable=False)  # open|finalized
    hr_status: Mapped[str] = mapped_column(String(20), default="approved", nullable=False)  # pending|approved|rejected
    notes: Mapped[Optional[str]] = mapped_column(Text)

    __table_args__ = (
        Index("idx_sc_attendance_worker_project", "worker_id", "project_id"),
        Index("idx_sc_attendance_project_clock_in", "project_id", "clock_in_time"),
        Index("idx_sc_attendance_worker_open", "worker_id", "clock_out_time"),
    )


class AuditLog(Base):
    """Append-only audit log for all dispatch actions"""
    __tablename__ = "audit_logs"

    id: Mapped[uuid.UUID] = uuid_pk()
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)  # shift|attendance|project|user
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(50), nullable=False)  # CREATE|UPDATE|APPROVE|REJECT|DELETE|CLOCK_IN|CLOCK_OUT
    actor_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True)
    actor_role: Mapped[Optional[str]] = mapped_column(String(50))  # admin|supervisor|worker|system
    source: Mapped[Optional[str]] = mapped_column(String(50))  # app|supervisor|kiosk|system|api
    changes_json: Mapped[Optional[dict]] = mapped_column(JSON)  # Before/after diff
    timestamp_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False, index=True)
    context: Mapped[Optional[dict]] = mapped_column(JSON)  # Additional context: {project_id, worker_id, gps_lat, gps_lng, gps_accuracy_m, mocked_flag, reason_text, attachments}
    integrity_hash: Mapped[Optional[str]] = mapped_column(String(64))  # SHA256 hash for integrity verification

    # Indexes for common queries
    __table_args__ = (
        Index('idx_audit_entity', 'entity_type', 'entity_id'),
        Index('idx_audit_actor', 'actor_id', 'timestamp_utc'),
    )


class SystemLog(Base):
    """Application and error logs for debugging and diagnostics (admin only)."""
    __tablename__ = "system_logs"

    id: Mapped[uuid.UUID] = uuid_pk()
    timestamp_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False, index=True)
    level: Mapped[str] = mapped_column(String(20), nullable=False, index=True)  # info, warning, error
    category: Mapped[str] = mapped_column(String(50), nullable=False, index=True)  # request_error, auth, integration, upload, db, background
    message: Mapped[str] = mapped_column(Text, nullable=False)
    request_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    path: Mapped[Optional[str]] = mapped_column(String(512))
    method: Mapped[Optional[str]] = mapped_column(String(10))
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True)
    status_code: Mapped[Optional[int]] = mapped_column(Integer)
    detail: Mapped[Optional[str]] = mapped_column(Text)
    extra: Mapped[Optional[dict]] = mapped_column(JSON)

    __table_args__ = (
        Index('idx_system_log_timestamp', 'timestamp_utc'),
        Index('idx_system_log_level_category', 'level', 'category'),
    )


class Notification(Base):
    """Notification records for push and email"""
    __tablename__ = "notifications"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(20), nullable=False)  # push|email
    template_key: Mapped[Optional[str]] = mapped_column(String(100))  # Template identifier
    payload_json: Mapped[Optional[dict]] = mapped_column(JSON)  # Notification payload
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|sent|failed|delivered
    error_message: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    # Indexes
    __table_args__ = (
        Index('idx_notifications_user_status', 'user_id', 'status'),
        Index('idx_notifications_created', 'created_at'),
    )


class UserNotificationPreference(Base):
    """User notification preferences"""
    __tablename__ = "user_notification_preferences"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False, index=True)
    push: Mapped[bool] = mapped_column(Boolean, default=True)
    email: Mapped[bool] = mapped_column(Boolean, default=True)
    quiet_hours: Mapped[Optional[dict]] = mapped_column(JSON)  # {start: "HH:MM", end: "HH:MM", timezone: "America/Vancouver"}
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class DevicePushToken(Base):
    """Expo push tokens registered by the mobile app."""
    __tablename__ = "device_push_tokens"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    platform: Mapped[Optional[str]] = mapped_column(String(20))  # ios|android
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class HoursReminderEvent(Base):
    """Idempotency for 6 PM hours-reminder pushes (one per user per local date)."""
    __tablename__ = "hours_reminder_events"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    reminder_date: Mapped[date] = mapped_column(Date, nullable=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("user_id", "reminder_date", name="uq_hours_reminder_user_date"),
        Index("ix_hours_reminder_events_date", "reminder_date"),
    )


class ConsentLog(Base):
    """Consent tracking for policies"""
    __tablename__ = "consent_logs"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    policy_version: Mapped[str] = mapped_column(String(50), nullable=False)
    timestamp_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    ip_address: Mapped[Optional[str]] = mapped_column(String(50))
    user_agent: Mapped[Optional[str]] = mapped_column(String(500))


# =====================
# Project Orders domain
# =====================

class ProjectOrder(Base):
    """Orders generated from project estimates"""
    __tablename__ = "project_orders"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    estimate_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("estimates.id", ondelete="SET NULL"), index=True)
    order_type: Mapped[str] = mapped_column(String(50), nullable=False)  # 'supplier', 'shop_misc', 'subcontractor'
    supplier_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("suppliers.id", ondelete="SET NULL"), index=True)
    supplier_email: Mapped[Optional[str]] = mapped_column(String(255))  # For shop/misc or when supplier email is missing
    recipient_email: Mapped[Optional[str]] = mapped_column(String(255))  # For shop/misc orders
    recipient_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(50), default="draft", nullable=False)  # 'draft', 'awaiting_delivery', 'delivered'
    order_code: Mapped[Optional[str]] = mapped_column(String(100))
    email_subject: Mapped[Optional[str]] = mapped_column(String(500))
    email_body: Mapped[Optional[str]] = mapped_column(Text)
    email_cc: Mapped[Optional[str]] = mapped_column(String(500))
    email_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    email_sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    delivered_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class ProjectOrderItem(Base):
    """Items in a project order"""
    __tablename__ = "project_order_items"

    id: Mapped[uuid.UUID] = uuid_pk()
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("project_orders.id", ondelete="CASCADE"), nullable=False, index=True)
    estimate_item_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("estimate_items.id", ondelete="SET NULL"), index=True)
    material_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("materials.id", ondelete="SET NULL"))
    item_type: Mapped[str] = mapped_column(String(50), nullable=False)  # 'product', 'labour', 'subcontractor', 'shop', 'miscellaneous'
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    quantity: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[Optional[str]] = mapped_column(String(50))
    unit_price: Mapped[float] = mapped_column(Float, nullable=False)
    total_price: Mapped[float] = mapped_column(Float, nullable=False)
    section: Mapped[Optional[str]] = mapped_column(String(255))
    supplier_name: Mapped[Optional[str]] = mapped_column(String(255))
    is_ordered: Mapped[bool] = mapped_column(Boolean, default=False)  # Track if estimate item has been ordered
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)


class CommunityPost(Base):
    __tablename__ = "community_posts"

    id: Mapped[uuid.UUID] = uuid_pk()
    title: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    author_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    photo_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"), index=True)
    # Cover crop focal point for the post banner (CSS object-position, 0–100).
    banner_focal_x: Mapped[float] = mapped_column(Float, nullable=False, default=50.0)
    banner_focal_y: Mapped[float] = mapped_column(Float, nullable=False, default=50.0)
    document_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"), index=True)
    # Multiple downloadable attachments: [{"file_id": "<uuid>", "name": "report.pdf"}, ...]
    attachment_files: Mapped[Optional[list]] = mapped_column(JSON, default=list)
    is_urgent: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    is_required: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    requires_read_confirmation: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    target_type: Mapped[str] = mapped_column(String(20), default="all", index=True)  # all|divisions|users
    target_division_ids: Mapped[Optional[list]] = mapped_column(JSON, default=list)  # List of division UUIDs as strings
    target_user_ids: Mapped[Optional[list]] = mapped_column(JSON, default=list)  # List of user UUIDs as strings (when target_type == users)
    tags: Mapped[Optional[list]] = mapped_column(JSON, default=list)  # List of tags like ['Announcement', 'Mack Kirk News', 'Image']
    likes_count: Mapped[int] = mapped_column(Integer, default=0)
    comments_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    # Publication workflow (Communication Hub)
    status: Mapped[str] = mapped_column(String(20), default="published", index=True)  # draft|scheduled|published|cancelled
    publish_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)
    priority: Mapped[str] = mapped_column(String(20), default="normal", index=True)  # normal|important|urgent|critical
    related_area: Mapped[str] = mapped_column(String(40), default="general", index=True)
    notifications_sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    author: Mapped["User"] = relationship("User", foreign_keys=[author_id], backref="community_posts")
    read_confirmations: Mapped[List["CommunityPostReadConfirmation"]] = relationship("CommunityPostReadConfirmation", back_populates="post", cascade="all, delete-orphan")


class CommunityPostReadConfirmation(Base):
    __tablename__ = "community_post_read_confirmations"

    id: Mapped[uuid.UUID] = uuid_pk()
    post_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("community_posts.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False, index=True)

    post: Mapped["CommunityPost"] = relationship("CommunityPost", back_populates="read_confirmations")
    user: Mapped["User"] = relationship("User", foreign_keys=[user_id])

    __table_args__ = (
        UniqueConstraint("post_id", "user_id", name="uq_post_user_confirmation"),
    )


class CommunityPostView(Base):
    __tablename__ = "community_post_views"

    id: Mapped[uuid.UUID] = uuid_pk()
    post_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("community_posts.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    viewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False, index=True)

    post: Mapped["CommunityPost"] = relationship("CommunityPost", foreign_keys=[post_id])
    user: Mapped["User"] = relationship("User", foreign_keys=[user_id])

    __table_args__ = (
        UniqueConstraint("post_id", "user_id", name="uq_post_user_view"),
    )


class CommunityPostLike(Base):
    __tablename__ = "community_post_likes"

    id: Mapped[uuid.UUID] = uuid_pk()
    post_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("community_posts.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    liked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False, index=True)

    post: Mapped["CommunityPost"] = relationship("CommunityPost", foreign_keys=[post_id])
    user: Mapped["User"] = relationship("User", foreign_keys=[user_id])

    __table_args__ = (
        UniqueConstraint("post_id", "user_id", name="uq_post_user_like"),
    )


class CommunityPostComment(Base):
    __tablename__ = "community_post_comments"

    id: Mapped[uuid.UUID] = uuid_pk()
    post_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("community_posts.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    parent_comment_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("community_post_comments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    post: Mapped["CommunityPost"] = relationship("CommunityPost", foreign_keys=[post_id])
    user: Mapped["User"] = relationship("User", foreign_keys=[user_id])


class CommunityMention(Base):
    __tablename__ = "community_mentions"

    id: Mapped[uuid.UUID] = uuid_pk()
    post_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("community_posts.id", ondelete="CASCADE"), nullable=True, index=True
    )
    comment_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("community_post_comments.id", ondelete="CASCADE"), nullable=True, index=True
    )
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)  # user|division|community_group
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)


# Association table for many-to-many CommunityGroup<->User (members)
community_group_members = Table(
    "community_group_members",
    Base.metadata,
    Column("group_id", UUID(as_uuid=True), ForeignKey("community_groups.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    UniqueConstraint("group_id", "user_id", name="uq_group_user"),
)


class CommunityGroup(Base):
    __tablename__ = "community_groups"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text)
    photo_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"), index=True)
    created_by_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    created_by: Mapped["User"] = relationship("User", foreign_keys=[created_by_id])
    members: Mapped[List["User"]] = relationship("User", secondary=community_group_members, backref="community_groups")


# =====================
# Fleet & Equipment Management domain
# =====================

class FleetAsset(Base):
    """Fleet assets: vehicles, heavy machinery, other fleet assets"""
    __tablename__ = "fleet_assets"

    id: Mapped[uuid.UUID] = uuid_pk()
    asset_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)  # vehicle|heavy_machinery|other
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    unit_number: Mapped[Optional[str]] = mapped_column(String(50), index=True)  # UNIT # from maintenance sheet
    vin: Mapped[Optional[str]] = mapped_column(String(100))  # VIN for vehicles, serial for others
    license_plate: Mapped[Optional[str]] = mapped_column(String(50), index=True)  # License plate for vehicles; for heavy_machinery/other UI label is "License"
    make: Mapped[Optional[str]] = mapped_column(String(100))  # MAKE (brand/manufacturer)
    model: Mapped[Optional[str]] = mapped_column(String(255))
    year: Mapped[Optional[int]] = mapped_column(Integer)
    condition: Mapped[Optional[str]] = mapped_column(String(50))  # Condition: new|good|fair|poor
    body_style: Mapped[Optional[str]] = mapped_column(String(100))  # BODY STYLE: SUV, PICKUP, VAN, etc.
    division_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("setting_items.id", ondelete="SET NULL"), index=True)
    odometer_current: Mapped[Optional[int]] = mapped_column(Integer)  # Current odometer reading
    odometer_last_service: Mapped[Optional[int]] = mapped_column(Integer)  # Odometer at last service (auto-updated from inspections/work orders)
    hours_current: Mapped[Optional[float]] = mapped_column(Float)  # Current hours (for machinery)
    hours_last_service: Mapped[Optional[float]] = mapped_column(Float)  # Hours at last service (auto-updated from inspections/work orders)
    status: Mapped[str] = mapped_column(String(50), default="active", index=True)  # active|inactive|retired|maintenance
    # Driver/Assignment information (driver info comes from User model via driver_id relationship)
    driver_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True)  # DRIVER
    # Registration information
    icbc_registration_no: Mapped[Optional[str]] = mapped_column(String(50))  # ICBC REGISTRATION NO.
    vancouver_decals: Mapped[Optional[list]] = mapped_column(JSON)  # VANCOUVER DECAL # (array of decal numbers)
    # Note: inspection_expiry and crane_inspection_expiry removed - can be calculated from FleetInspection records
    # Physical specifications
    ferry_length: Mapped[Optional[str]] = mapped_column(String(50))  # FERRY LENGTH (e.g., "22L 8H")
    gvw_kg: Mapped[Optional[int]] = mapped_column(Integer)  # GVW (KG) - Gross Vehicle Weight in kg
    # Master Sheet / Fleet Master fields
    fuel_type: Mapped[Optional[str]] = mapped_column(String(100))
    vehicle_type: Mapped[Optional[str]] = mapped_column(String(100))  # Not shown in UI for heavy_machinery or other
    driver_contact_phone: Mapped[Optional[str]] = mapped_column(String(100))
    yard_location: Mapped[Optional[str]] = mapped_column(String(255))  # Excel "SLEEPS"
    gvw_value: Mapped[Optional[int]] = mapped_column(Integer)
    gvw_unit: Mapped[Optional[str]] = mapped_column(String(10))  # 'kg' or 'lbs'
    equipment_type_label: Mapped[Optional[str]] = mapped_column(String(255))  # For heavy_machinery/other; UI label is "Type"
    odometer_next_due_at: Mapped[Optional[int]] = mapped_column(Integer)
    odometer_noted_issues: Mapped[Optional[str]] = mapped_column(Text)
    propane_sticker_cert: Mapped[Optional[str]] = mapped_column(String(100))
    propane_sticker_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))  # DATE stored as datetime
    hours_next_due_at: Mapped[Optional[float]] = mapped_column(Numeric(12, 2))
    hours_noted_issues: Mapped[Optional[str]] = mapped_column(Text)
    photos: Mapped[Optional[list]] = mapped_column(JSON)  # Array of file_object_ids
    documents: Mapped[Optional[list]] = mapped_column(JSON)  # Array of file_object_ids
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    # Relationships
    driver = relationship("User", foreign_keys=[driver_id])
    assignments = relationship("FleetAssetAssignment", back_populates="fleet_asset", cascade="all, delete-orphan", order_by="FleetAssetAssignment.assigned_at.desc()")
    asset_assignments = relationship("AssetAssignment", back_populates="fleet_asset", foreign_keys="AssetAssignment.fleet_asset_id", cascade="all, delete-orphan", order_by="AssetAssignment.assigned_at.desc()")
    compliance_records = relationship("FleetComplianceRecord", back_populates="fleet_asset", cascade="all, delete-orphan", order_by="FleetComplianceRecord.expiry_date.desc()")
    inspections = relationship("FleetInspection", back_populates="fleet_asset", cascade="all, delete-orphan", order_by="FleetInspection.inspection_date.desc()")
    inspection_schedules = relationship("InspectionSchedule", back_populates="fleet_asset", cascade="all, delete-orphan", order_by="InspectionSchedule.scheduled_at.desc()")
    logs = relationship("FleetLog", back_populates="fleet_asset", cascade="all, delete-orphan", order_by="FleetLog.log_date.desc()")

    # Indexes
    __table_args__ = (
        Index('idx_fleet_asset_type_status', 'asset_type', 'status'),
    )


class FleetComplianceRecord(Base):
    """CVIP/CRANE/NDT/PROPANE compliance records for fleet assets"""
    __tablename__ = "fleet_compliance_records"

    id: Mapped[uuid.UUID] = uuid_pk()
    fleet_asset_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("fleet_assets.id", ondelete="CASCADE"), nullable=False, index=True)
    record_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)  # CVIP, CRANE, NDT, PROPANE, OTHER
    facility: Mapped[Optional[str]] = mapped_column(String(255))
    completed_by: Mapped[Optional[str]] = mapped_column(String(255))
    equipment_classification: Mapped[Optional[str]] = mapped_column(String(255))
    equipment_make_model: Mapped[Optional[str]] = mapped_column(String(255))
    serial_number: Mapped[Optional[str]] = mapped_column(String(255))
    annual_inspection_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    expiry_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    file_reference_number: Mapped[Optional[str]] = mapped_column(String(255))
    notes: Mapped[Optional[str]] = mapped_column(Text)
    documents: Mapped[Optional[list]] = mapped_column(JSON)  # Array of file_object_ids

    fleet_asset = relationship("FleetAsset", back_populates="compliance_records")

    __table_args__ = (
        Index('idx_fleet_compliance_asset_type_expiry', 'fleet_asset_id', 'record_type', 'expiry_date'),
        Index('idx_fleet_compliance_expiry', 'expiry_date'),
    )


class Equipment(Base):
    """Equipment items: generators, tools, electronics, small tools, safety equipment"""
    __tablename__ = "equipment"

    id: Mapped[uuid.UUID] = uuid_pk()
    category: Mapped[str] = mapped_column(String(50), nullable=False, index=True)  # generator|tool|electronics|small_tool|safety
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    unit_number: Mapped[Optional[str]] = mapped_column(String(50), index=True)
    serial_number: Mapped[Optional[str]] = mapped_column(String(255), index=True)
    brand: Mapped[Optional[str]] = mapped_column(String(100))
    model: Mapped[Optional[str]] = mapped_column(String(255))
    value: Mapped[Optional[float]] = mapped_column(Numeric(10, 2))
    warranty_expiry: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    purchase_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(50), default="active", index=True)  # active|inactive|maintenance|retired
    photos: Mapped[Optional[list]] = mapped_column(JSON)  # Array of file_object_ids
    documents: Mapped[Optional[list]] = mapped_column(JSON)  # Array of file_object_ids
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    # Relationships
    checkouts = relationship("EquipmentCheckout", back_populates="equipment", cascade="all, delete-orphan", order_by="EquipmentCheckout.checked_out_at.desc()")
    logs = relationship("EquipmentLog", back_populates="equipment", cascade="all, delete-orphan", order_by="EquipmentLog.log_date.desc()")
    assignments = relationship("EquipmentAssignment", back_populates="equipment", cascade="all, delete-orphan", order_by="EquipmentAssignment.assigned_at.desc()")
    asset_assignments = relationship("AssetAssignment", back_populates="equipment", foreign_keys="AssetAssignment.equipment_id", cascade="all, delete-orphan", order_by="AssetAssignment.assigned_at.desc()")

    # Indexes
    __table_args__ = (
        Index('idx_equipment_category_status', 'category', 'status'),
    )


class InspectionSchedule(Base):
    """Inspection appointment/schedule - vehicle, date, urgency, category. When started, creates two inspections (body + mechanical)."""
    __tablename__ = "inspection_schedules"

    id: Mapped[uuid.UUID] = uuid_pk()
    fleet_asset_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("fleet_assets.id", ondelete="CASCADE"), nullable=False, index=True)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    urgency: Mapped[str] = mapped_column(String(20), default="normal", index=True)  # low|normal|high|urgent
    category: Mapped[str] = mapped_column(String(50), default="inspection", index=True)  # maintenance|repair|inspection|other
    notes: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(50), default="scheduled", index=True)  # scheduled|in_progress|completed|cancelled
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    # Relationships
    fleet_asset = relationship("FleetAsset", back_populates="inspection_schedules")
    inspections = relationship("FleetInspection", back_populates="inspection_schedule", cascade="all, delete-orphan", order_by="FleetInspection.inspection_date.desc()")

    __table_args__ = (
        Index('idx_inspection_schedule_asset_date', 'fleet_asset_id', 'scheduled_at'),
        Index('idx_inspection_schedule_status', 'status'),
    )


class InspectionScheduleAlertEvent(Base):
    """Idempotent inspection schedule approaching/overdue alerts."""

    __tablename__ = "inspection_schedule_alert_events"

    id: Mapped[uuid.UUID] = uuid_pk()
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False, default="inspection_schedule")
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    alert_key: Mapped[str] = mapped_column(String(80), nullable=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("entity_type", "entity_id", "alert_key", name="uq_inspection_schedule_alert_event"),
        Index("ix_inspection_schedule_alert_events_entity", "entity_type", "entity_id"),
    )


class FleetInspection(Base):
    """Fleet inspections with checklist results. Type: body (funilaria/pintura) or mechanical (checklist A-H)."""
    __tablename__ = "fleet_inspections"

    id: Mapped[uuid.UUID] = uuid_pk()
    fleet_asset_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("fleet_assets.id", ondelete="CASCADE"), nullable=False, index=True)
    inspection_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    inspection_type: Mapped[str] = mapped_column(String(50), default="mechanical", index=True)  # body|mechanical
    inspection_schedule_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("inspection_schedules.id", ondelete="SET NULL"), index=True)
    inspector_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    checklist_results: Mapped[Optional[dict]] = mapped_column(JSON)  # mechanical: {A1: {status, comments}, ...}; body: {areas: [...], quote_amount, quote_file_ids}
    photos: Mapped[Optional[list]] = mapped_column(JSON)  # Array of file_object_ids
    result: Mapped[str] = mapped_column(String(50), default="pending", index=True)  # pending|pass|fail|conditional
    notes: Mapped[Optional[str]] = mapped_column(Text)
    odometer_reading: Mapped[Optional[int]] = mapped_column(Integer)  # Odometer reading at time of inspection
    hours_reading: Mapped[Optional[float]] = mapped_column(Float)  # Hours reading at time of inspection
    auto_generated_work_order_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("work_orders.id", ondelete="SET NULL"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    # Relationships
    fleet_asset = relationship("FleetAsset", back_populates="inspections")
    inspection_schedule = relationship("InspectionSchedule", back_populates="inspections")
    auto_generated_work_order = relationship("WorkOrder", foreign_keys=[auto_generated_work_order_id], post_update=True)

    # Indexes
    __table_args__ = (
        Index('idx_inspection_asset_date', 'fleet_asset_id', 'inspection_date'),
        Index('idx_inspection_result', 'result'),
        Index('idx_inspection_type', 'inspection_type'),
    )


class WorkOrder(Base):
    """Unified work orders for fleet and equipment"""
    __tablename__ = "work_orders"

    id: Mapped[uuid.UUID] = uuid_pk()
    work_order_number: Mapped[str] = mapped_column(String(50), unique=True, nullable=False, index=True)  # Auto-generated
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)  # fleet|equipment
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)  # FK to FleetAsset or Equipment
    description: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(50), default="maintenance", index=True)  # maintenance|repair|inspection|other
    urgency: Mapped[str] = mapped_column(String(20), default="normal", index=True)  # low|normal|high|urgent
    status: Mapped[str] = mapped_column(String(50), default="open", index=True)  # open|in_progress|pending_parts|closed|cancelled
    assigned_to_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True)
    assigned_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    photos: Mapped[Optional[list]] = mapped_column(JSON)  # Array of file_object_ids
    costs: Mapped[Optional[dict]] = mapped_column(JSON)  # Legacy: {labor: 0, parts: 0, other: 0, total: 0} or New: {labor: [{description, amount, invoice_files}], parts: [...], other: [...]}
    documents: Mapped[Optional[list]] = mapped_column(JSON)  # Array of file_object_ids for invoices and documents
    origin_source: Mapped[Optional[str]] = mapped_column(String(50))  # manual|inspection
    origin_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), index=True)  # FK to inspection or other source
    odometer_reading: Mapped[Optional[int]] = mapped_column(Integer)  # Odometer reading at time of work order (for fleet)
    hours_reading: Mapped[Optional[float]] = mapped_column(Float)  # Hours reading at time of work order (for fleet)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    # Workshop / revision scheduling (fleet service flow)
    scheduled_start_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)
    scheduled_end_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    estimated_duration_minutes: Mapped[Optional[int]] = mapped_column(Integer)
    check_in_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    check_out_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    body_repair_required: Mapped[bool] = mapped_column(Boolean, default=False)
    new_stickers_applied: Mapped[bool] = mapped_column(Boolean, default=False)
    quote_file_ids: Mapped[Optional[list]] = mapped_column(JSON)  # Array of file_object_ids for quotes

    # Relationships - Note: entity relationships are handled via queries, not direct relationships

    # Relationships
    work_order_files = relationship("WorkOrderFile", back_populates="work_order", cascade="all, delete-orphan", order_by="WorkOrderFile.created_at.desc()")
    activity_logs = relationship("WorkOrderActivityLog", back_populates="work_order", cascade="all, delete-orphan", order_by="WorkOrderActivityLog.created_at.desc()")

    # Indexes
    __table_args__ = (
        Index('idx_work_order_entity', 'entity_type', 'entity_id'),
        Index('idx_work_order_status', 'status'),
        Index('idx_work_order_assigned', 'assigned_to_user_id'),
    )


class WorkOrderFile(Base):
    """Files attached to a work order with category (orcamentos, photos, invoices, outros). Same pattern as project files."""
    __tablename__ = "work_order_files"

    id: Mapped[uuid.UUID] = uuid_pk()
    work_order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("work_orders.id", ondelete="CASCADE"), nullable=False, index=True)
    file_object_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="CASCADE"), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(50), nullable=False, index=True)  # orcamentos | photos | invoices | outros
    original_name: Mapped[Optional[str]] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    work_order = relationship("WorkOrder", back_populates="work_order_files")
    file_object = relationship("FileObject", foreign_keys=[file_object_id])

    __table_args__ = (Index("idx_work_order_file_wo_category", "work_order_id", "category"),)


class WorkOrderActivityLog(Base):
    """Log of actions on a work order: file attach/remove, status change, cost add/remove."""
    __tablename__ = "work_order_activity_logs"

    id: Mapped[uuid.UUID] = uuid_pk()
    work_order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("work_orders.id", ondelete="CASCADE"), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(50), nullable=False, index=True)  # file_attached | file_removed | status_changed | cost_added | cost_removed
    details: Mapped[Optional[dict]] = mapped_column(JSON)  # e.g. {"category": "labor", "description": "...", "amount": 100} or {"old_status": "open", "new_status": "in_progress"}
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    work_order = relationship("WorkOrder", back_populates="activity_logs")
    created_by_user = relationship("User", foreign_keys=[created_by])

    __table_args__ = (Index("idx_work_order_activity_wo_created", "work_order_id", "created_at"),)


class EquipmentCheckout(Base):
    """Equipment check-out/in tracking"""
    __tablename__ = "equipment_checkouts"

    id: Mapped[uuid.UUID] = uuid_pk()
    equipment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("equipment.id", ondelete="CASCADE"), nullable=False, index=True)
    checked_out_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    checked_out_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    expected_return_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)
    actual_return_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    condition_out: Mapped[str] = mapped_column(String(50), nullable=False)  # new|good|fair|poor
    condition_in: Mapped[Optional[str]] = mapped_column(String(50))  # new|good|fair|poor
    notes_out: Mapped[Optional[str]] = mapped_column(Text)
    notes_in: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(50), default="checked_out", index=True)  # checked_out|returned|overdue
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    # Relationships
    equipment = relationship("Equipment", back_populates="checkouts")

    # Indexes
    __table_args__ = (
        Index('idx_checkout_equipment_status', 'equipment_id', 'status'),
        Index('idx_checkout_user', 'checked_out_by_user_id'),
        Index('idx_checkout_expected_return', 'expected_return_date'),
    )


class FleetAssetAssignment(Base):
    """Fleet asset assignment history - tracks when vehicles/assets are assigned to users"""
    __tablename__ = "fleet_asset_assignments"

    id: Mapped[uuid.UUID] = uuid_pk()
    fleet_asset_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("fleet_assets.id", ondelete="CASCADE"), nullable=False, index=True)
    assigned_to_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    returned_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)
    returned_to_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))  # User who received it back
    notes: Mapped[Optional[str]] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)  # True if currently assigned
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    # Relationships
    fleet_asset = relationship("FleetAsset", back_populates="assignments")
    assigned_to_user = relationship("User", foreign_keys=[assigned_to_user_id])
    returned_to_user = relationship("User", foreign_keys=[returned_to_user_id])

    # Indexes
    __table_args__ = (
        Index('idx_fleet_assignment_asset_active', 'fleet_asset_id', 'is_active'),
        Index('idx_fleet_assignment_user_active', 'assigned_to_user_id', 'is_active'),
    )


class FleetLog(Base):
    """Fleet usage/status logs"""
    __tablename__ = "fleet_logs"

    id: Mapped[uuid.UUID] = uuid_pk()
    fleet_asset_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("fleet_assets.id", ondelete="CASCADE"), nullable=False, index=True)
    log_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)  # usage|status_change|repair|inspection|other
    log_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    description: Mapped[str] = mapped_column(Text, nullable=False)
    odometer_snapshot: Mapped[Optional[int]] = mapped_column(Integer)  # Odometer at time of log
    hours_snapshot: Mapped[Optional[float]] = mapped_column(Float)  # Hours at time of log
    status_snapshot: Mapped[Optional[str]] = mapped_column(String(50))  # Status at time of log
    related_work_order_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("work_orders.id", ondelete="SET NULL"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    # Relationships
    fleet_asset = relationship("FleetAsset", back_populates="logs")

    # Indexes
    __table_args__ = (
        Index('idx_fleet_log_asset_date', 'fleet_asset_id', 'log_date'),
        Index('idx_fleet_log_type', 'log_type'),
    )


class EquipmentLog(Base):
    """Equipment usage/issues logs"""
    __tablename__ = "equipment_logs"

    id: Mapped[uuid.UUID] = uuid_pk()
    equipment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("equipment.id", ondelete="CASCADE"), nullable=False, index=True)
    log_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)  # usage|issue|maintenance|checkout|checkin|other
    log_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    description: Mapped[str] = mapped_column(Text, nullable=False)
    related_work_order_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("work_orders.id", ondelete="SET NULL"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    # Relationships
    equipment = relationship("Equipment", back_populates="logs")

    # Indexes
    __table_args__ = (
        Index('idx_equipment_log_equipment_date', 'equipment_id', 'log_date'),
        Index('idx_equipment_log_type', 'log_type'),
    )


class EquipmentAssignment(Base):
    """Equipment assignment history - tracks when equipment is assigned to users"""
    __tablename__ = "equipment_assignments"

    id: Mapped[uuid.UUID] = uuid_pk()
    equipment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("equipment.id", ondelete="CASCADE"), nullable=False, index=True)
    assigned_to_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    returned_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)
    returned_to_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))  # User who received it back
    notes: Mapped[Optional[str]] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)  # True if currently assigned
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    # Relationships
    equipment = relationship("Equipment", back_populates="assignments")
    assigned_to_user = relationship("User", foreign_keys=[assigned_to_user_id])
    returned_to_user = relationship("User", foreign_keys=[returned_to_user_id])

    # Indexes
    __table_args__ = (
        Index('idx_equipment_assignment_equipment_active', 'equipment_id', 'is_active'),
        Index('idx_equipment_assignment_user_active', 'assigned_to_user_id', 'is_active'),
    )


class AssetAssignment(Base):
    """Unified assignment for FleetAsset and Equipment (Assign/Return with snapshots, odometer/hours, photos)"""
    __tablename__ = "asset_assignments"

    id: Mapped[uuid.UUID] = uuid_pk()
    target_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)  # fleet | equipment
    fleet_asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("fleet_assets.id", ondelete="CASCADE"), index=True)
    equipment_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("equipment.id", ondelete="CASCADE"), index=True)
    assigned_to_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True)
    assigned_to_name: Mapped[Optional[str]] = mapped_column(String(255))
    phone_snapshot: Mapped[Optional[str]] = mapped_column(String(255))
    address_snapshot: Mapped[Optional[str]] = mapped_column(Text)
    department_snapshot: Mapped[Optional[str]] = mapped_column(String(255))
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    expected_return_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    returned_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    odometer_out: Mapped[Optional[int]] = mapped_column(Integer)
    odometer_in: Mapped[Optional[int]] = mapped_column(Integer)
    hours_out: Mapped[Optional[float]] = mapped_column(Numeric(12, 2))
    hours_in: Mapped[Optional[float]] = mapped_column(Numeric(12, 2))
    notes_out: Mapped[Optional[str]] = mapped_column(Text)
    notes_in: Mapped[Optional[str]] = mapped_column(Text)
    photos_out: Mapped[Optional[list]] = mapped_column(JSON)  # Array of file_object_ids
    photos_in: Mapped[Optional[list]] = mapped_column(JSON)  # Array of file_object_ids

    fleet_asset = relationship("FleetAsset", back_populates="asset_assignments", foreign_keys=[fleet_asset_id])
    equipment = relationship("Equipment", back_populates="asset_assignments", foreign_keys=[equipment_id])
    assigned_to_user = relationship("User", foreign_keys=[assigned_to_user_id])

    __table_args__ = (
        Index('idx_asset_assignments_open_fleet', 'fleet_asset_id', postgresql_where=text('returned_at IS NULL')),
        Index('idx_asset_assignments_open_equipment', 'equipment_id', postgresql_where=text('returned_at IS NULL')),
        Index('idx_asset_assignments_user', 'assigned_to_user_id'),
    )


class CompanyCreditCard(Base):
    """Corporate payment cards — inventory only; never store full PAN/CVV (PCI)."""

    __tablename__ = "company_credit_cards"

    id: Mapped[uuid.UUID] = uuid_pk()
    label: Mapped[str] = mapped_column(String(255), nullable=False)
    network: Mapped[str] = mapped_column(String(50), nullable=False, index=True)  # visa|mastercard|amex|other
    last_four: Mapped[str] = mapped_column(String(4), nullable=False, index=True)
    expiry_month: Mapped[int] = mapped_column(Integer, nullable=False)
    expiry_year: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    cardholder_name: Mapped[Optional[str]] = mapped_column(String(255))
    issuer: Mapped[Optional[str]] = mapped_column(String(255))
    billing_entity: Mapped[Optional[str]] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(50), default="active", nullable=False, index=True)  # active|cancelled|replaced|lost
    notes: Mapped[Optional[str]] = mapped_column(Text)
    documents: Mapped[Optional[list]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    assignments = relationship(
        "CompanyCreditCardAssignment",
        back_populates="credit_card",
        cascade="all, delete-orphan",
        order_by="CompanyCreditCardAssignment.assigned_at.desc()",
    )

    __table_args__ = (Index("idx_company_credit_cards_status_expiry", "status", "expiry_year", "expiry_month"),)


class CompanyCreditCardAssignment(Base):
    """Custody history for corporate cards (who holds the physical card)."""

    __tablename__ = "company_credit_card_assignments"

    id: Mapped[uuid.UUID] = uuid_pk()
    company_credit_card_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("company_credit_cards.id", ondelete="CASCADE"), nullable=False, index=True
    )
    assigned_to_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    returned_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)
    returned_to_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    notes: Mapped[Optional[str]] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    credit_card = relationship("CompanyCreditCard", back_populates="assignments")
    assigned_to_user = relationship("User", foreign_keys=[assigned_to_user_id])
    returned_to_user = relationship("User", foreign_keys=[returned_to_user_id])

    __table_args__ = (
        Index("idx_cc_card_assignment_active", "company_credit_card_id", "is_active"),
        Index("idx_cc_assignment_user_active", "assigned_to_user_id", "is_active"),
    )


class FuelCard(Base):
    """Company fuel cards — card number, PIN, and issue date; assign custody to employees."""

    __tablename__ = "fuel_cards"

    id: Mapped[uuid.UUID] = uuid_pk()
    card_number: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    pin: Mapped[str] = mapped_column(String(50), nullable=False)
    date_issued: Mapped[Optional[date]] = mapped_column(Date, index=True)
    crew: Mapped[Optional[str]] = mapped_column(String(100), index=True)  # division/crew the card belongs to
    status: Mapped[str] = mapped_column(String(50), default="active", nullable=False, index=True)  # active|cancelled|replaced|lost
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    assignments = relationship(
        "FuelCardAssignment",
        back_populates="fuel_card",
        cascade="all, delete-orphan",
        order_by="FuelCardAssignment.assigned_at.desc()",
    )

    __table_args__ = (Index("idx_fuel_cards_status_issued", "status", "date_issued"),)


class FuelCardAssignment(Base):
    """Custody history for fuel cards (who holds the physical card)."""

    __tablename__ = "fuel_card_assignments"

    id: Mapped[uuid.UUID] = uuid_pk()
    fuel_card_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("fuel_cards.id", ondelete="CASCADE"), nullable=False, index=True
    )
    assigned_to_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    returned_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)
    returned_to_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    notes: Mapped[Optional[str]] = mapped_column(Text)  # assign notes (notes_out)
    notes_in: Mapped[Optional[str]] = mapped_column(Text)  # return notes
    reason_out: Mapped[Optional[str]] = mapped_column(String(255))
    reason_in: Mapped[Optional[str]] = mapped_column(String(255))
    attachments_out: Mapped[Optional[list]] = mapped_column(JSON)  # file_object_ids at assign
    attachments_in: Mapped[Optional[list]] = mapped_column(JSON)  # file_object_ids at return
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    fuel_card = relationship("FuelCard", back_populates="assignments")
    assigned_to_user = relationship("User", foreign_keys=[assigned_to_user_id])
    returned_to_user = relationship("User", foreign_keys=[returned_to_user_id])

    __table_args__ = (
        Index("idx_fuel_card_assignment_active", "fuel_card_id", "is_active"),
        Index("idx_fuel_assignment_user_active", "assigned_to_user_id", "is_active"),
    )


# =====================
# HR Offboarding
# =====================


class OffboardingCase(Base):
    """Employee offboarding case — orchestrates departure without duplicating subsystems."""

    __tablename__ = "offboarding_cases"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(32), default="draft", nullable=False, index=True)
    termination_type: Mapped[Optional[str]] = mapped_column(String(32))
    last_working_day: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    internal_notes: Mapped[Optional[str]] = mapped_column(Text)
    access_revocation_timing: Mapped[Optional[str]] = mapped_column(String(32))
    access_revoke_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    access_revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    access_revoked_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    access_revocation_reason: Mapped[Optional[str]] = mapped_column(Text)
    snapshot_employee_name: Mapped[Optional[str]] = mapped_column(String(255))
    snapshot_position: Mapped[Optional[str]] = mapped_column(String(255))
    snapshot_division: Mapped[Optional[str]] = mapped_column(String(255))
    snapshot_manager_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    snapshot_manager_name: Mapped[Optional[str]] = mapped_column(String(255))
    snapshot_termination_date_at_create: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False, index=True)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    user = relationship("User", foreign_keys=[user_id])
    asset_links = relationship("OffboardingAssetLink", back_populates="case", cascade="all, delete-orphan")
    checklist_items = relationship("OffboardingChecklistItem", back_populates="case", cascade="all, delete-orphan")
    activity_logs = relationship("OffboardingActivityLog", back_populates="case", cascade="all, delete-orphan", order_by="OffboardingActivityLog.created_at.desc()")

    __table_args__ = (
        Index(
            "uq_offboarding_active_user",
            "user_id",
            unique=True,
            postgresql_where=text("status IN ('draft', 'in_progress')"),
        ),
        Index("idx_offboarding_status_created", "status", "created_at"),
    )


class OffboardingAssetLink(Base):
    """Snapshot of assets linked when offboarding started; live return status resolved at read time."""

    __tablename__ = "offboarding_asset_links"

    id: Mapped[uuid.UUID] = uuid_pk()
    offboarding_case_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("offboarding_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_type: Mapped[str] = mapped_column(String(50), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    asset_name_snapshot: Mapped[str] = mapped_column(String(255), nullable=False)
    asset_type_snapshot: Mapped[str] = mapped_column(String(100), nullable=False)
    assigned_at_snapshot: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    status_at_case_creation: Mapped[Optional[str]] = mapped_column(String(50))
    fleet_asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), index=True)
    equipment_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)

    case = relationship("OffboardingCase", back_populates="asset_links")

    __table_args__ = (
        Index("idx_offboarding_asset_link_case_source", "offboarding_case_id", "source_type", "source_id"),
    )


class OffboardingChecklistItem(Base):
    __tablename__ = "offboarding_checklist_items"

    id: Mapped[uuid.UUID] = uuid_pk()
    offboarding_case_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("offboarding_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    item_key: Mapped[str] = mapped_column(String(64), nullable=False)
    is_completed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_not_applicable: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    completed_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    case = relationship("OffboardingCase", back_populates="checklist_items")

    __table_args__ = (
        Index("idx_offboarding_checklist_case_key", "offboarding_case_id", "item_key", unique=True),
    )


class OffboardingActivityLog(Base):
    __tablename__ = "offboarding_activity_logs"

    id: Mapped[uuid.UUID] = uuid_pk()
    offboarding_case_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("offboarding_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    details: Mapped[Optional[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False, index=True)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))

    case = relationship("OffboardingCase", back_populates="activity_logs")
    created_by_user = relationship("User", foreign_keys=[created_by])

    __table_args__ = (
        Index("idx_offboarding_activity_case_created", "offboarding_case_id", "created_at"),
    )


# =====================
# Training & Certification domain
# =====================

# Association tables for many-to-many relationships
training_course_required_roles = Table(
    "training_course_required_roles",
    Base.metadata,
    Column("course_id", UUID(as_uuid=True), ForeignKey("training_courses.id", ondelete="CASCADE"), primary_key=True),
    Column("role_id", UUID(as_uuid=True), ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    UniqueConstraint("course_id", "role_id", name="uq_training_course_role"),
)

training_course_required_divisions = Table(
    "training_course_required_divisions",
    Base.metadata,
    Column("course_id", UUID(as_uuid=True), ForeignKey("training_courses.id", ondelete="CASCADE"), primary_key=True),
    Column("division_id", UUID(as_uuid=True), ForeignKey("setting_items.id", ondelete="CASCADE"), primary_key=True),
    UniqueConstraint("course_id", "division_id", name="uq_training_course_division"),
)

training_course_required_users = Table(
    "training_course_required_users",
    Base.metadata,
    Column("course_id", UUID(as_uuid=True), ForeignKey("training_courses.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    UniqueConstraint("course_id", "user_id", name="uq_training_course_user"),
)


class TrainingCourse(Base):
    """Training courses with modules, lessons, and certificates"""
    __tablename__ = "training_courses"

    id: Mapped[uuid.UUID] = uuid_pk()
    title: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text)
    category_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("setting_items.id", ondelete="SET NULL"), index=True)
    status: Mapped[str] = mapped_column(String(50), default="draft", index=True)  # draft|published
    thumbnail_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"))
    estimated_duration_minutes: Mapped[Optional[int]] = mapped_column(Integer)
    tags: Mapped[Optional[list]] = mapped_column(JSON)  # List of tag strings
    
    # Requirements
    is_required: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    renewal_frequency: Mapped[str] = mapped_column(String(50), default="none")  # none|weekly|monthly|annual|days_X|every_new_job
    renewal_frequency_days: Mapped[Optional[int]] = mapped_column(Integer)  # For "days_X" option
    
    # Certificate settings
    generates_certificate: Mapped[bool] = mapped_column(Boolean, default=False)
    certificate_validity_days: Mapped[Optional[int]] = mapped_column(Integer)
    certificate_text: Mapped[Optional[str]] = mapped_column(Text)  # Custom certificate text
    certificate_background_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"), nullable=True
    )
    # Preset from SettingList `certificate_backgrounds` (meta.file_object_id). Ignored when certificate_background_file_id is set.
    certificate_background_setting_item_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("setting_items.id", ondelete="SET NULL"), nullable=True
    )
    certificate_logo_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"), nullable=True
    )
    # Preset from SettingList `organization_logos` (meta.file_object_id). Ignored when certificate_logo_file_id is set.
    certificate_logo_setting_item_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("setting_items.id", ondelete="SET NULL"), nullable=True
    )
    # Legacy bundled preset key (app/static/training/certificate_backgrounds). Null if using library item or custom file.
    certificate_background_preset_key: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    certificate_heading_primary: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    certificate_heading_secondary: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    certificate_body_template: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    certificate_instructor_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    certificate_layout: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)

    # HR matrix / employee training record sync (optional)
    matrix_training_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    sync_completion_to_employee_record: Mapped[bool] = mapped_column(Boolean, default=False)

    # Metadata
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cloned_from_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("training_courses.id", ondelete="SET NULL"))
    
    # Relationships
    category = relationship("SettingItem", foreign_keys=[category_id])
    modules = relationship("TrainingModule", back_populates="course", cascade="all, delete-orphan", order_by="TrainingModule.order_index")
    certificates = relationship("TrainingCertificate", back_populates="course", cascade="all, delete-orphan")
    progress_records = relationship("TrainingProgress", back_populates="course", cascade="all, delete-orphan")
    required_roles = relationship("Role", secondary=training_course_required_roles, backref="required_courses")
    required_divisions = relationship("SettingItem", secondary=training_course_required_divisions, backref="required_courses")
    required_users = relationship("User", secondary=training_course_required_users, backref="required_courses")
    cloned_from = relationship("TrainingCourse", remote_side=[id], foreign_keys=[cloned_from_id])
    
    # Indexes
    __table_args__ = (
        Index('idx_training_course_status', 'status'),
        Index('idx_training_course_category', 'category_id'),
    )


class TrainingModule(Base):
    """Course modules/units containing lessons"""
    __tablename__ = "training_modules"

    id: Mapped[uuid.UUID] = uuid_pk()
    course_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("training_courses.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    
    # Relationships
    course = relationship("TrainingCourse", back_populates="modules")
    lessons = relationship("TrainingLesson", back_populates="module", cascade="all, delete-orphan", order_by="TrainingLesson.order_index")
    
    # Indexes
    __table_args__ = (
        Index('idx_training_module_course_order', 'course_id', 'order_index'),
    )


class TrainingLesson(Base):
    """Individual lessons within a module"""
    __tablename__ = "training_lessons"

    id: Mapped[uuid.UUID] = uuid_pk()
    module_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("training_modules.id", ondelete="CASCADE"), nullable=False, index=True)
    lesson_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)  # video|pdf|text|image|quiz
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, default=0)
    requires_completion: Mapped[bool] = mapped_column(Boolean, default=True)
    content: Mapped[Optional[dict]] = mapped_column(JSON)  # Content varies by type
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    
    # Relationships
    module = relationship("TrainingModule", back_populates="lessons")
    quiz = relationship("TrainingQuiz", back_populates="lesson", uselist=False, cascade="all, delete-orphan")
    completed_by = relationship("TrainingCompletedLesson", back_populates="lesson", cascade="all, delete-orphan")
    
    # Indexes
    __table_args__ = (
        Index('idx_training_lesson_module_order', 'module_id', 'order_index'),
        Index('idx_training_lesson_type', 'lesson_type'),
    )


class TrainingQuiz(Base):
    """Quiz/assessment for lessons"""
    __tablename__ = "training_quizzes"

    id: Mapped[uuid.UUID] = uuid_pk()
    lesson_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("training_lessons.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    passing_score_percent: Mapped[int] = mapped_column(Integer, default=70)
    allow_retry: Mapped[bool] = mapped_column(Boolean, default=True)
    # NULL = unlimited attempts until pass; integer = max submissions (including failures)
    max_attempts: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    
    # Relationships
    lesson = relationship("TrainingLesson", back_populates="quiz", foreign_keys=[lesson_id])
    questions = relationship("TrainingQuizQuestion", back_populates="quiz", cascade="all, delete-orphan", order_by="TrainingQuizQuestion.order_index")
    
    # Indexes
    __table_args__ = (
        Index('idx_training_quiz_lesson', 'lesson_id'),
    )


class TrainingQuizUserAttempt(Base):
    """Tracks how many times a user submitted answers for a quiz (for attempt limits)."""

    __tablename__ = "training_quiz_user_attempts"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    quiz_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("training_quizzes.id", ondelete="CASCADE"), nullable=False, index=True)
    submission_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        UniqueConstraint("user_id", "quiz_id", name="uq_training_quiz_user_attempt"),
        Index("idx_training_quiz_attempt_quiz", "quiz_id"),
    )


class TrainingQuizQuestion(Base):
    """Quiz questions"""
    __tablename__ = "training_quiz_questions"

    id: Mapped[uuid.UUID] = uuid_pk()
    quiz_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("training_quizzes.id", ondelete="CASCADE"), nullable=False, index=True)
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    question_type: Mapped[str] = mapped_column(String(50), nullable=False)  # multiple_choice|true_false
    order_index: Mapped[int] = mapped_column(Integer, default=0)
    correct_answer: Mapped[str] = mapped_column(String(255), nullable=False)  # Answer key or index
    options: Mapped[Optional[list]] = mapped_column(JSON)  # Array of option strings for multiple choice
    
    # Relationships
    quiz = relationship("TrainingQuiz", back_populates="questions")
    
    # Indexes
    __table_args__ = (
        Index('idx_training_quiz_question_order', 'quiz_id', 'order_index'),
    )


class TrainingProgress(Base):
    """User progress tracking for courses"""
    __tablename__ = "training_progress"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    course_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("training_courses.id", ondelete="CASCADE"), nullable=False, index=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)
    last_accessed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    progress_percent: Mapped[int] = mapped_column(Integer, default=0)
    current_module_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("training_modules.id", ondelete="SET NULL"))
    current_lesson_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("training_lessons.id", ondelete="SET NULL"))
    
    # Relationships
    user = relationship("User", foreign_keys=[user_id])
    course = relationship("TrainingCourse", back_populates="progress_records")
    current_module = relationship("TrainingModule", foreign_keys=[current_module_id])
    current_lesson = relationship("TrainingLesson", foreign_keys=[current_lesson_id])
    completed_lessons = relationship("TrainingCompletedLesson", back_populates="progress", cascade="all, delete-orphan")
    
    # Indexes
    __table_args__ = (
        Index('idx_training_progress_user_course', 'user_id', 'course_id'),
        Index('idx_training_progress_completed', 'completed_at'),
    )


class TrainingCompletedLesson(Base):
    """Track completed lessons by users"""
    __tablename__ = "training_completed_lessons"

    id: Mapped[uuid.UUID] = uuid_pk()
    progress_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("training_progress.id", ondelete="CASCADE"), nullable=False, index=True)
    lesson_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("training_lessons.id", ondelete="CASCADE"), nullable=False, index=True)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    quiz_score: Mapped[Optional[int]] = mapped_column(Integer)  # Score percentage if lesson has quiz
    
    # Relationships
    progress = relationship("TrainingProgress", back_populates="completed_lessons")
    lesson = relationship("TrainingLesson", back_populates="completed_by")
    
    # Indexes
    __table_args__ = (
        Index('idx_training_completed_lesson_progress', 'progress_id', 'lesson_id'),
        UniqueConstraint("progress_id", "lesson_id", name="uq_training_completed_lesson"),
    )


class TrainingCertificate(Base):
    """Generated certificates for completed courses"""
    __tablename__ = "training_certificates"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    course_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("training_courses.id", ondelete="CASCADE"), nullable=False, index=True)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)
    certificate_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL"))
    qr_code_data: Mapped[Optional[str]] = mapped_column(String(500))  # QR code data for validation
    certificate_number: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    
    # Relationships
    user = relationship("User", foreign_keys=[user_id])
    course = relationship("TrainingCourse", back_populates="certificates")
    certificate_file = relationship("FileObject", foreign_keys=[certificate_file_id])
    
    # Indexes
    __table_args__ = (
        Index('idx_training_certificate_user_course', 'user_id', 'course_id'),
        Index('idx_training_certificate_expires', 'expires_at'),
    )


class PrintShopRequest(Base):
    """Internal print shop demand (header). Line items live in print_shop_request_items."""
    __tablename__ = "print_shop_requests"

    id: Mapped[uuid.UUID] = uuid_pk()
    request_code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    # todo | in_production | ready | cancelled
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="todo", index=True)
    # Denormalized summary from first item (list UI / legacy)
    product_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text())
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    width: Mapped[Optional[float]] = mapped_column(Float)
    height: Mapped[Optional[float]] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(10), nullable=False, default="in")
    due_date: Mapped[Optional[date]] = mapped_column(Date, index=True)
    # Staff-set estimate shared with the requester
    estimated_delivery_date: Mapped[Optional[date]] = mapped_column(Date, index=True)
    estimate_message: Mapped[Optional[str]] = mapped_column(Text())
    # Where the requester picks up when marked ready
    pickup_location: Mapped[Optional[str]] = mapped_column(Text())

    requester_name: Mapped[str] = mapped_column(String(255), nullable=False)
    requester_email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    requested_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )

    artwork_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    notes: Mapped[Optional[str]] = mapped_column(Text())
    internal_notes: Mapped[Optional[str]] = mapped_column(Text())
    cancelled_reason: Mapped[Optional[str]] = mapped_column(Text())
    received_emailed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    estimate_emailed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    ready_emailed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    status_changed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    status_changed_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )

    artwork_file = relationship("FileObject", foreign_keys=[artwork_file_id])
    requested_by_user = relationship("User", foreign_keys=[requested_by_user_id])
    items = relationship(
        "PrintShopRequestItem",
        back_populates="request",
        cascade="all, delete-orphan",
        order_by="PrintShopRequestItem.sort_index",
    )
    files = relationship(
        "PrintShopRequestFile",
        back_populates="request",
        cascade="all, delete-orphan",
        order_by="PrintShopRequestFile.sort_index",
    )

    __table_args__ = (
        Index("idx_print_shop_requests_status_created", "status", "created_at"),
    )


class PrintShopRequestItem(Base):
    """One product line on a print shop request (sign, sticker, etc.)."""
    __tablename__ = "print_shop_request_items"

    id: Mapped[uuid.UUID] = uuid_pk()
    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("print_shop_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # sign | sticker | other
    product_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text())
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    width: Mapped[Optional[float]] = mapped_column(Float)
    height: Mapped[Optional[float]] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(10), nullable=False, default="in")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)

    request = relationship("PrintShopRequest", back_populates="items")
    files = relationship(
        "PrintShopRequestFile",
        back_populates="item",
        order_by="PrintShopRequestFile.sort_index",
    )

    __table_args__ = (
        Index("idx_print_shop_request_items_request_sort", "request_id", "sort_index"),
    )


class PrintShopRequestFile(Base):
    """Artwork / attachment files for a print shop request (optionally tied to a line item)."""
    __tablename__ = "print_shop_request_files"

    id: Mapped[uuid.UUID] = uuid_pk()
    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("print_shop_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    item_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("print_shop_request_items.id", ondelete="CASCADE"), nullable=True, index=True
    )
    file_object_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    original_name: Mapped[Optional[str]] = mapped_column(String(500))
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)

    request = relationship("PrintShopRequest", back_populates="files")
    item = relationship("PrintShopRequestItem", back_populates="files")
    file_object = relationship("FileObject", foreign_keys=[file_object_id])

    __table_args__ = (
        Index("idx_print_shop_request_files_request_sort", "request_id", "sort_index"),
        Index("idx_print_shop_request_files_item_sort", "item_id", "sort_index"),
    )


class PrintShopSupplyProduct(Base):
    """Catalog + on-hand stock for print shop consumables (ink, vinyl, boards, etc.)."""
    __tablename__ = "print_shop_supply_products"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(500), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    unit: Mapped[str] = mapped_column(String(40), nullable=False, default="ea")
    list_price_note: Mapped[Optional[str]] = mapped_column(String(100))
    notes: Mapped[Optional[str]] = mapped_column(Text())
    manufacturer: Mapped[Optional[str]] = mapped_column(String(255), index=True)
    supplier_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    stock_quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reorder_point: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)

    supplier = relationship("Supplier", foreign_keys=[supplier_id])

    __table_args__ = (
        Index("idx_print_shop_supply_products_cat_sort", "category", "sort_index"),
    )


class PrintShopSupplyOrder(Base):
    """Supplier order for print shop supplies (email draft + receive with attachments)."""
    __tablename__ = "print_shop_supply_orders"

    id: Mapped[uuid.UUID] = uuid_pk()
    order_code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    # draft | ordered | received | cancelled
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="draft", index=True)

    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contact_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("supplier_contacts.id", ondelete="SET NULL"), index=True
    )

    email_to: Mapped[Optional[str]] = mapped_column(String(255))
    email_subject: Mapped[Optional[str]] = mapped_column(String(255))
    email_body: Mapped[Optional[str]] = mapped_column(Text())
    notes: Mapped[Optional[str]] = mapped_column(Text())

    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    ordered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    ordered_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    received_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    received_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)

    supplier = relationship("Supplier", foreign_keys=[supplier_id])
    contact = relationship("SupplierContact", foreign_keys=[contact_id])
    items = relationship(
        "PrintShopSupplyOrderItem",
        back_populates="order",
        cascade="all, delete-orphan",
        order_by="PrintShopSupplyOrderItem.sort_index",
    )
    files = relationship(
        "PrintShopSupplyOrderFile",
        back_populates="order",
        cascade="all, delete-orphan",
        order_by="PrintShopSupplyOrderFile.created_at",
    )

    __table_args__ = (
        Index("idx_print_shop_supply_orders_status_created", "status", "created_at"),
    )


class PrintShopSupplyOrderItem(Base):
    __tablename__ = "print_shop_supply_order_items"

    id: Mapped[uuid.UUID] = uuid_pk()
    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("print_shop_supply_orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    product_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("print_shop_supply_products.id", ondelete="SET NULL"), index=True
    )
    product_name: Mapped[str] = mapped_column(String(500), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    order = relationship("PrintShopSupplyOrder", back_populates="items")
    product = relationship("PrintShopSupplyProduct", foreign_keys=[product_id])

    __table_args__ = (
        Index("idx_print_shop_supply_order_items_order_sort", "order_id", "sort_index"),
    )


class PrintShopSupplyOrderFile(Base):
    """Attachments: supplier_order (quote/PO from supplier) or packing_slip (receipt photo)."""
    __tablename__ = "print_shop_supply_order_files"

    id: Mapped[uuid.UUID] = uuid_pk()
    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("print_shop_supply_orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # supplier_order | packing_slip | other
    kind: Mapped[str] = mapped_column(String(40), nullable=False, default="other", index=True)
    file_object_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    original_name: Mapped[Optional[str]] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )

    order = relationship("PrintShopSupplyOrder", back_populates="files")
    file_object = relationship("FileObject", foreign_keys=[file_object_id])


# ---------- Property Management (Mack Kirk + family portfolio) ----------


class PropertyEntity(Base):
    """Legal entity or person that owns/manages properties (company, owner, family member)."""
    __tablename__ = "property_entities"

    id: Mapped[uuid.UUID] = uuid_pk()
    legal_name: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[Optional[str]] = mapped_column(String(255))
    entity_type: Mapped[str] = mapped_column(String(50), default="company", index=True)  # company|person
    notes: Mapped[Optional[str]] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )


class Property(Base):
    """Real estate asset register (company yards/offices + family properties)."""
    __tablename__ = "properties"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    property_type: Mapped[Optional[str]] = mapped_column(String(50), index=True)  # office|yard|warehouse|...
    ownership: Mapped[str] = mapped_column(String(50), default="owned", index=True)  # owned|leased|managed|other
    visibility: Mapped[str] = mapped_column(String(20), default="company", index=True)  # company|family
    status: Mapped[str] = mapped_column(String(50), default="active", index=True)
    address_line1: Mapped[Optional[str]] = mapped_column(String(255))
    address_line2: Mapped[Optional[str]] = mapped_column(String(255))
    city: Mapped[Optional[str]] = mapped_column(String(100))
    province: Mapped[Optional[str]] = mapped_column(String(100))
    postal_code: Mapped[Optional[str]] = mapped_column(String(50))
    country: Mapped[Optional[str]] = mapped_column(String(100))
    lat: Mapped[Optional[float]] = mapped_column(Numeric(10, 7))
    lng: Mapped[Optional[float]] = mapped_column(Numeric(10, 7))
    notes: Mapped[Optional[str]] = mapped_column(Text)
    image_file_object_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)

    owners = relationship("PropertyOwner", back_populates="property", cascade="all, delete-orphan")
    access_grants = relationship("PropertyAccess", back_populates="property", cascade="all, delete-orphan")
    leases = relationship("PropertyLease", back_populates="property", cascade="all, delete-orphan")
    insurance_policies = relationship(
        "PropertyInsurancePolicy", back_populates="property", cascade="all, delete-orphan"
    )
    tax_records = relationship("PropertyTaxRecord", back_populates="property", cascade="all, delete-orphan")
    permits = relationship("PropertyPermit", back_populates="property", cascade="all, delete-orphan")
    files = relationship("PropertyFile", back_populates="property", cascade="all, delete-orphan")
    responsibilities = relationship(
        "PropertyResponsibility", back_populates="property", cascade="all, delete-orphan"
    )
    maintenance_items = relationship(
        "PropertyMaintenanceItem", back_populates="property", cascade="all, delete-orphan"
    )


class PropertyOwner(Base):
    __tablename__ = "property_owners"
    __table_args__ = (
        UniqueConstraint("property_id", "entity_id", name="uq_property_owners_property_entity"),
        Index("idx_property_owners_property", "property_id"),
        Index("idx_property_owners_entity", "entity_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    property_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("properties.id", ondelete="CASCADE"), nullable=False
    )
    entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("property_entities.id", ondelete="CASCADE"), nullable=False
    )
    ownership_percentage: Mapped[Optional[float]] = mapped_column(Numeric(5, 2))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    property = relationship("Property", back_populates="owners")
    entity = relationship("PropertyEntity")


class PropertyAccess(Base):
    """Extra user access for family-visible properties."""
    __tablename__ = "property_access"
    __table_args__ = (
        UniqueConstraint("property_id", "user_id", name="uq_property_access_property_user"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    property_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("properties.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    property = relationship("Property", back_populates="access_grants")


class PropertyLease(Base):
    __tablename__ = "property_leases"
    __table_args__ = (Index("idx_property_leases_property_status", "property_id", "status"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    property_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("properties.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)  # tenant|landlord
    landlord_entity_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("property_entities.id", ondelete="SET NULL")
    )
    tenant_entity_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("property_entities.id", ondelete="SET NULL")
    )
    counterparty_name: Mapped[Optional[str]] = mapped_column(String(255))
    start_date: Mapped[Optional[date]] = mapped_column(Date)
    end_date: Mapped[Optional[date]] = mapped_column(Date)
    base_rent: Mapped[Optional[float]] = mapped_column(Numeric(12, 2))
    rent_frequency: Mapped[Optional[str]] = mapped_column(String(50))  # monthly|annual|...
    currency: Mapped[Optional[str]] = mapped_column(String(10), default="CAD")
    deposit: Mapped[Optional[float]] = mapped_column(Numeric(12, 2))
    renewal_type: Mapped[Optional[str]] = mapped_column(String(50))
    renewal_date: Mapped[Optional[date]] = mapped_column(Date)
    notice_days: Mapped[Optional[int]] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(50), default="draft", index=True)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    property = relationship("Property", back_populates="leases")


class PropertyInsurancePolicy(Base):
    __tablename__ = "property_insurance_policies"
    __table_args__ = (Index("idx_property_insurance_property_expiry", "property_id", "expiry_date"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    property_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("properties.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[Optional[str]] = mapped_column(String(255))
    broker: Mapped[Optional[str]] = mapped_column(String(255))
    policy_number: Mapped[Optional[str]] = mapped_column(String(100))
    policy_type: Mapped[Optional[str]] = mapped_column(String(100))
    effective_date: Mapped[Optional[date]] = mapped_column(Date)
    expiry_date: Mapped[Optional[date]] = mapped_column(Date)
    coverage_amount: Mapped[Optional[float]] = mapped_column(Numeric(14, 2))
    deductible: Mapped[Optional[float]] = mapped_column(Numeric(12, 2))
    annual_premium: Mapped[Optional[float]] = mapped_column(Numeric(12, 2))
    contact_name: Mapped[Optional[str]] = mapped_column(String(255))
    contact_phone: Mapped[Optional[str]] = mapped_column(String(100))
    contact_email: Mapped[Optional[str]] = mapped_column(String(255))
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    property = relationship("Property", back_populates="insurance_policies")


class PropertyTaxRecord(Base):
    __tablename__ = "property_tax_records"
    __table_args__ = (
        Index("idx_property_tax_property_year", "property_id", "tax_year"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    property_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("properties.id", ondelete="CASCADE"), nullable=False, index=True
    )
    jurisdiction: Mapped[Optional[str]] = mapped_column(String(255))
    tax_year: Mapped[int] = mapped_column(Integer, nullable=False)
    assessed_value: Mapped[Optional[float]] = mapped_column(Numeric(14, 2))
    tax_amount: Mapped[Optional[float]] = mapped_column(Numeric(12, 2))
    due_date: Mapped[Optional[date]] = mapped_column(Date)
    paid_date: Mapped[Optional[date]] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(50), default="upcoming", index=True)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    property = relationship("Property", back_populates="tax_records")


class PropertyPermit(Base):
    __tablename__ = "property_permits"
    __table_args__ = (
        Index("idx_property_permits_property_stage", "property_id", "stage"),
        Index("idx_property_permits_expiry", "expiry_date"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    property_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("properties.id", ondelete="CASCADE"), nullable=False, index=True
    )
    permit_type: Mapped[Optional[str]] = mapped_column(String(100))
    title: Mapped[Optional[str]] = mapped_column(String(255))
    permit_number: Mapped[Optional[str]] = mapped_column(String(100))
    authority: Mapped[Optional[str]] = mapped_column(String(255))
    stage: Mapped[str] = mapped_column(String(50), default="identified", index=True)
    issued_date: Mapped[Optional[date]] = mapped_column(Date)
    expiry_date: Mapped[Optional[date]] = mapped_column(Date)
    checklist: Mapped[Optional[list]] = mapped_column(JSON, default=list)  # [{id, label, done}]
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    property = relationship("Property", back_populates="permits")


class PropertyFile(Base):
    __tablename__ = "property_files"
    __table_args__ = (
        Index("idx_property_files_property", "property_id"),
        Index("idx_property_files_related", "related_type", "related_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    property_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("properties.id", ondelete="CASCADE"), nullable=False
    )
    file_object_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("file_objects.id", ondelete="CASCADE"), nullable=False
    )
    category: Mapped[Optional[str]] = mapped_column(String(100))
    related_type: Mapped[Optional[str]] = mapped_column(String(50))  # property|lease|insurance|tax|permit|maintenance
    related_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    folder: Mapped[Optional[str]] = mapped_column(String(255))
    description: Mapped[Optional[str]] = mapped_column(String(1000))
    original_name: Mapped[Optional[str]] = mapped_column(String(255))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    uploaded_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))

    property = relationship("Property", back_populates="files")
    file_object = relationship("FileObject", foreign_keys=[file_object_id])


class PropertyResponsibility(Base):
    __tablename__ = "property_responsibilities"
    __table_args__ = (Index("idx_property_responsibilities_property", "property_id"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    property_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("properties.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(100), nullable=False)  # electrical|hvac|roof|...
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    contact_name: Mapped[Optional[str]] = mapped_column(String(255))
    contact_company: Mapped[Optional[str]] = mapped_column(String(255))
    contact_phone: Mapped[Optional[str]] = mapped_column(String(100))
    contact_email: Mapped[Optional[str]] = mapped_column(String(255))
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    property = relationship("Property", back_populates="responsibilities")


class PropertyMaintenanceItem(Base):
    __tablename__ = "property_maintenance_items"
    __table_args__ = (Index("idx_property_maintenance_property_due", "property_id", "next_due_date"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    property_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("properties.id", ondelete="CASCADE"), nullable=False, index=True
    )
    item_type: Mapped[Optional[str]] = mapped_column(String(100))
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    frequency: Mapped[Optional[str]] = mapped_column(String(50))  # monthly|quarterly|annual|...
    next_due_date: Mapped[Optional[date]] = mapped_column(Date)
    last_completed_date: Mapped[Optional[date]] = mapped_column(Date)
    responsible_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(50), default="scheduled", index=True)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    property = relationship("Property", back_populates="maintenance_items")


class PropertyAlertEvent(Base):
    """Idempotent property expiry alerts (leases, insurance, tax, permits)."""
    __tablename__ = "property_alert_events"

    id: Mapped[uuid.UUID] = uuid_pk()
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    alert_key: Mapped[str] = mapped_column(String(80), nullable=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("entity_type", "entity_id", "alert_key", name="uq_property_alert_event"),
        Index("ix_property_alert_events_entity", "entity_type", "entity_id"),
    )
