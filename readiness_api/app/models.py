"""Database tables."""
from __future__ import annotations

import enum
import secrets
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (JSON, Boolean, DateTime, Enum, Float, ForeignKey, Integer, LargeBinary, String, Text,
                        UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Role(str, enum.Enum):
    admin = "admin"          # everything, including users
    manager = "manager"      # approves purchases, manages vendors & catalog
    inspector = "inspector"  # properties (read), inspections


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(300))
    role: Mapped[Role] = mapped_column(Enum(Role), default=Role.inspector)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    # Notifications newer than this are unread for this person.
    notifications_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class PropertyStage(str, enum.Enum):
    awaiting_inspection = "awaiting_inspection"   # no submitted inspection yet
    gaps_found = "gaps_found"                     # open findings not yet in a purchase request
    purchasing = "purchasing"                     # requests waiting on approval / vendor / quote
    in_transit = "in_transit"                     # confirmed, being delivered
    awaiting_install = "awaiting_install"         # delivered, not yet installed
    ready = "ready"                               # inspected and nothing outstanding


class QtyRule(str, enum.Enum):
    fixed = "fixed"                       # qty
    per_bed = "per_bed"                   # qty × beds
    per_guest = "per_guest"               # qty × max guests
    per_bedroom = "per_bedroom"           # qty × bedrooms
    per_bedroom_plus_one = "per_bedroom_plus_one"   # qty × bedrooms + 1
    per_bathroom = "per_bathroom"         # qty × bathrooms (rounded up)


class Condition(str, enum.Enum):
    good = "good"
    damaged = "damaged"
    missing = "missing"


class FindingReason(str, enum.Enum):
    missing = "missing"
    insufficient = "insufficient"
    damaged = "damaged"
    ai_detected = "ai_detected"


class FindingStatus(str, enum.Enum):
    open = "open"
    requested = "requested"       # on a purchase request
    ordered = "ordered"
    delivered = "delivered"
    resolved = "resolved"         # installed / fixed
    dismissed = "dismissed"


class Channel(str, enum.Enum):
    email = "email"
    whatsapp = "whatsapp"
    email_and_whatsapp = "email_and_whatsapp"
    online_store = "online_store"


class PRStatus(str, enum.Enum):
    pending_approval = "pending_approval"
    approved = "approved"           # approved, not yet sent (channel failed or manual send)
    sent = "sent"                   # sent to vendor, waiting for quote
    quote_review = "quote_review"   # vendor quote above tolerance → needs approval
    confirmed = "confirmed"         # vendor confirmed / store order placed
    dispatched = "dispatched"
    delivered = "delivered"
    installed = "installed"
    rejected = "rejected"
    cancelled = "cancelled"


class Property(Base):
    __tablename__ = "properties"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    property_type: Mapped[Optional[str]] = mapped_column(String(40))
    bedrooms: Mapped[int] = mapped_column(Integer, default=0)
    bathrooms: Mapped[float] = mapped_column(Float, default=1)
    beds: Mapped[int] = mapped_column(Integer, default=1)
    max_guests: Mapped[int] = mapped_column(Integer, default=1)
    has_kitchen: Mapped[bool] = mapped_column(Boolean, default=True)
    self_checkin: Mapped[bool] = mapped_column(Boolean, default=False)
    street: Mapped[Optional[str]] = mapped_column(String(300))
    unit: Mapped[Optional[str]] = mapped_column(String(50))
    city: Mapped[Optional[str]] = mapped_column(String(100))
    state: Mapped[Optional[str]] = mapped_column(String(100))
    postal_code: Mapped[Optional[str]] = mapped_column(String(20))
    country: Mapped[Optional[str]] = mapped_column(String(100))
    owner_name: Mapped[Optional[str]] = mapped_column(String(200))
    owner_email: Mapped[Optional[str]] = mapped_column(String(200))
    owner_phone: Mapped[Optional[str]] = mapped_column(String(40))
    site_contact_name: Mapped[Optional[str]] = mapped_column(String(200))
    site_contact_phone: Mapped[Optional[str]] = mapped_column(String(40))
    notes: Mapped[Optional[str]] = mapped_column(Text)
    # Cover photo chosen by the team (relative to the upload dir). Falls back to the newest inspection photo.
    photo_path: Mapped[Optional[str]] = mapped_column(String(300))
    # Catalog items this property doesn't need (e.g. no lockbox because it has a smart lock).
    excluded_items: Mapped[list] = mapped_column(JSON, default=list)
    # Inspect again this many days after the last inspection once the property is ready.
    # None = the default (REINSPECT_EVERY_DAYS); 0 = never.
    reinspect_every_days: Mapped[Optional[int]] = mapped_column(Integer)
    # Private read-only link for the owner (/owner/p/{token}). None = not shared.
    owner_token: Mapped[Optional[str]] = mapped_column(String(64), unique=True, index=True)
    stage: Mapped[PropertyStage] = mapped_column(Enum(PropertyStage), default=PropertyStage.awaiting_inspection)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    inspections: Mapped[list["Inspection"]] = relationship(back_populates="property", cascade="all, delete-orphan")
    findings: Mapped[list["Finding"]] = relationship(back_populates="property", cascade="all, delete-orphan")
    onboarding_steps: Mapped[list["OnboardingStep"]] = relationship(
        back_populates="property", cascade="all, delete-orphan", order_by="OnboardingStep.position")
    order_snapshots: Mapped[list["OrderRecordSnapshot"]] = relationship(
        back_populates="property", cascade="all, delete-orphan", order_by="OrderRecordSnapshot.id")
    listing_drafts: Mapped[list["ListingDraft"]] = relationship(
        back_populates="property", cascade="all, delete-orphan", order_by="ListingDraft.updated_at.desc()")

    @property
    def address(self) -> str:
        return ", ".join(x for x in [self.street, self.unit, self.city, self.state, self.postal_code, self.country] if x)


class CatalogItem(Base):
    """What a guest-ready property must have, and how many."""
    __tablename__ = "catalog_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(64), index=True)
    unit: Mapped[str] = mapped_column(String(20), default="pcs")
    qty_rule: Mapped[QtyRule] = mapped_column(Enum(QtyRule), default=QtyRule.fixed)
    qty: Mapped[float] = mapped_column(Float, default=1)
    # only needed when the property has a kitchen / isn't self check-in, etc.
    condition_field: Mapped[Optional[str]] = mapped_column(String(64))
    condition_value: Mapped[Optional[bool]] = mapped_column(Boolean)
    unit_price_estimate: Mapped[float] = mapped_column(Float, default=0)
    store_sku: Mapped[Optional[str]] = mapped_column(String(100))
    # optional: what to search for online, e.g. "Prestige 1.5L stainless steel electric kettle"
    search_name: Mapped[Optional[str]] = mapped_column(String(200))
    # where we normally buy it (Amazon, Walmart, IKEA, Costco, Home Depot…) and the exact product page
    store: Mapped[Optional[str]] = mapped_column(String(60))
    product_url: Mapped[Optional[str]] = mapped_column(String(1000))
    # "kettle", "duvet cover"…: used to cross-check carts by item type rather than by brand
    item_type: Mapped[Optional[str]] = mapped_column(String(80))
    # decor (lamps, art, throws…) is chosen by hand per unit and never auto-added to orders
    is_decor: Mapped[bool] = mapped_column(Boolean, default=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Inspection(Base):
    __tablename__ = "inspections"
    id: Mapped[int] = mapped_column(primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id", ondelete="CASCADE"), index=True)
    inspector_name: Mapped[str] = mapped_column(String(200))
    inspected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    general_notes: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="draft")   # draft | submitted | analyzed
    ai_summary: Mapped[Optional[str]] = mapped_column(Text)
    analysis_error: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    property: Mapped[Property] = relationship(back_populates="inspections")
    items: Mapped[list["InspectionItem"]] = relationship(back_populates="inspection", cascade="all, delete-orphan")
    photos: Mapped[list["InspectionPhoto"]] = relationship(back_populates="inspection", cascade="all, delete-orphan")


class InspectionItem(Base):
    __tablename__ = "inspection_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    inspection_id: Mapped[int] = mapped_column(ForeignKey("inspections.id", ondelete="CASCADE"), index=True)
    catalog_item_id: Mapped[Optional[int]] = mapped_column(ForeignKey("catalog_items.id"))
    name: Mapped[str] = mapped_column(String(200))          # catalog name or free text ("bathroom mirror")
    category: Mapped[Optional[str]] = mapped_column(String(64))
    present_qty: Mapped[float] = mapped_column(Float, default=0)
    damaged_qty: Mapped[float] = mapped_column(Float, default=0)
    condition: Mapped[Condition] = mapped_column(Enum(Condition), default=Condition.good)
    needed_qty: Mapped[Optional[float]] = mapped_column(Float)   # for items not in the catalog: how many to buy
    not_applicable: Mapped[bool] = mapped_column(Boolean, default=False)  # "not needed at this property"
    notes: Mapped[Optional[str]] = mapped_column(Text)

    inspection: Mapped[Inspection] = relationship(back_populates="items")
    catalog_item: Mapped[Optional[CatalogItem]] = relationship()


class Notification(Base):
    """Something the team should know about or act on. Shown under the bell; important ones are also emailed."""
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(30))              # approval, quote, problem, delivery, ready, reinspect …
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[Optional[str]] = mapped_column(Text)
    link: Mapped[Optional[str]] = mapped_column(String(300))    # page in the web app, e.g. /properties/4?tab=purchases
    property_id: Mapped[Optional[int]] = mapped_column(ForeignKey("properties.id", ondelete="CASCADE"), index=True)
    audience: Mapped[str] = mapped_column(String(10), default="staff")   # staff (admins, managers) | all
    # Stops the same reminder twice, e.g. "reinspect:4:17". Empty for one-off events.
    key: Mapped[Optional[str]] = mapped_column(String(120), unique=True)
    email_pending: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class StoredFile(Base):
    """An uploaded photo, kept in the database so it survives deploys. Served at /media/{key}."""
    __tablename__ = "stored_files"
    key: Mapped[str] = mapped_column(String(500), primary_key=True)
    content_type: Mapped[str] = mapped_column(String(60))
    size: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class InspectionPhoto(Base):
    __tablename__ = "inspection_photos"
    id: Mapped[int] = mapped_column(primary_key=True)
    inspection_id: Mapped[int] = mapped_column(ForeignKey("inspections.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[Optional[int]] = mapped_column(ForeignKey("inspection_items.id"))
    path: Mapped[str] = mapped_column(String(500))
    caption: Mapped[Optional[str]] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    inspection: Mapped[Inspection] = relationship(back_populates="photos")


class Finding(Base):
    """Something the property needs: a missing, short, damaged or AI-spotted item."""
    __tablename__ = "findings"
    id: Mapped[int] = mapped_column(primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id", ondelete="CASCADE"), index=True)
    inspection_id: Mapped[Optional[int]] = mapped_column(ForeignKey("inspections.id"))
    catalog_item_id: Mapped[Optional[int]] = mapped_column(ForeignKey("catalog_items.id"))
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(64), default="General")
    required_qty: Mapped[float] = mapped_column(Float, default=0)
    usable_qty: Mapped[float] = mapped_column(Float, default=0)
    shortfall_qty: Mapped[float] = mapped_column(Float)
    reason: Mapped[FindingReason] = mapped_column(Enum(FindingReason))
    source: Mapped[str] = mapped_column(String(10), default="rule")   # rule | ai | manual
    detail: Mapped[Optional[str]] = mapped_column(Text)
    unit_price_estimate: Mapped[float] = mapped_column(Float, default=0)
    status: Mapped[FindingStatus] = mapped_column(Enum(FindingStatus), default=FindingStatus.open)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    property: Mapped[Property] = relationship(back_populates="findings")
    catalog_item: Mapped[Optional[CatalogItem]] = relationship()


class Vendor(Base):
    __tablename__ = "vendors"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    contact_name: Mapped[Optional[str]] = mapped_column(String(200))
    email: Mapped[Optional[str]] = mapped_column(String(200))
    whatsapp: Mapped[Optional[str]] = mapped_column(String(40))     # E.164, e.g. +919876543210
    channel: Mapped[Channel] = mapped_column(Enum(Channel), default=Channel.email)
    categories: Mapped[list] = mapped_column(JSON, default=list)    # ["Safety", "Linen"] or ["*"]
    cities: Mapped[list] = mapped_column(JSON, default=list)        # [] = serves everywhere
    priority: Mapped[int] = mapped_column(Integer, default=100)     # lower = preferred
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    notes: Mapped[Optional[str]] = mapped_column(Text)


class PurchaseRequest(Base):
    __tablename__ = "purchase_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id", ondelete="CASCADE"), index=True)
    vendor_id: Mapped[int] = mapped_column(ForeignKey("vendors.id"))
    channel: Mapped[Channel] = mapped_column(Enum(Channel))
    status: Mapped[PRStatus] = mapped_column(Enum(PRStatus), default=PRStatus.pending_approval, index=True)
    estimate_total: Mapped[float] = mapped_column(Float, default=0)
    quoted_total: Mapped[Optional[float]] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(3), default="CAD")
    requested_by: Mapped[str] = mapped_column(String(100), default="agent")
    approved_by: Mapped[Optional[str]] = mapped_column(String(100))
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    needed_by: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    vendor_token: Mapped[str] = mapped_column(String(64), unique=True, default=lambda: secrets.token_urlsafe(24))
    # Requests for the same items sent to several vendors share a group, so their quotes can be compared.
    group_id: Mapped[Optional[str]] = mapped_column(String(40), index=True)
    # Items found online at or below the catalog price: the team buys them from the product links.
    buy_online: Mapped[bool] = mapped_column(Boolean, default=False)
    pricing: Mapped[Optional[str]] = mapped_column(String(20))        # best_price | first_accept (None = first_accept)
    reply_by: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    tracking_id: Mapped[Optional[str]] = mapped_column(String(64))    # AfterShip tracking id
    tracking_status: Mapped[Optional[str]] = mapped_column(String(200))
    tracking_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    external_order_id: Mapped[Optional[str]] = mapped_column(String(100))
    carrier: Mapped[Optional[str]] = mapped_column(String(100))
    tracking_number: Mapped[Optional[str]] = mapped_column(String(100))
    tracking_url: Mapped[Optional[str]] = mapped_column(String(500))
    eta: Mapped[Optional[str]] = mapped_column(String(40))
    vendor_note: Mapped[Optional[str]] = mapped_column(Text)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    # Approval: a plan above APPROVAL_ADMIN_ABOVE can only be approved by an admin.
    requires_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    rejection_reason: Mapped[Optional[str]] = mapped_column(Text)
    # What the agent found when it checked the plan: {"missing": [...], "duplicates": [...], "flags": [...]}.
    gap_report: Mapped[Optional[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    property: Mapped[Property] = relationship()
    vendor: Mapped[Vendor] = relationship()
    lines: Mapped[list["PurchaseLine"]] = relationship(back_populates="request", cascade="all, delete-orphan")
    events: Mapped[list["TrackingEvent"]] = relationship(back_populates="request", cascade="all, delete-orphan",
                                                          order_by="TrackingEvent.at")
    shipments: Mapped[list["Shipment"]] = relationship(back_populates="request", cascade="all, delete-orphan",
                                                        order_by="Shipment.id")
    approvals: Mapped[list["ApprovalRecord"]] = relationship(back_populates="request", cascade="all, delete-orphan",
                                                              order_by="ApprovalRecord.at")


class PurchaseLine(Base):
    __tablename__ = "purchase_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("purchase_requests.id", ondelete="CASCADE"), index=True)
    finding_id: Mapped[Optional[int]] = mapped_column(ForeignKey("findings.id"))
    name: Mapped[str] = mapped_column(String(200))
    store_sku: Mapped[Optional[str]] = mapped_column(String(100))
    qty: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(20), default="pcs")
    unit_price_estimate: Mapped[float] = mapped_column(Float, default=0)
    unit_price_quoted: Mapped[Optional[float]] = mapped_column(Float)
    available: Mapped[Optional[bool]] = mapped_column(Boolean)
    note: Mapped[Optional[str]] = mapped_column(String(300))
    buy_url: Mapped[Optional[str]] = mapped_column(String(1000))      # product page, for online buys
    buy_store: Mapped[Optional[str]] = mapped_column(String(60))
    # Warnings the agent attached to this line: price_high, out_of_stock, duplicate, not_on_checklist.
    flags: Mapped[Optional[list]] = mapped_column(JSON)

    request: Mapped[PurchaseRequest] = relationship(back_populates="lines")
    finding: Mapped[Optional[Finding]] = relationship()


class OnlinePrice(Base):
    """A price found online (Amazon, Flipkart, …) for an item in a quote comparison."""
    __tablename__ = "online_prices"
    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[str] = mapped_column(String(40), index=True)
    item_name: Mapped[str] = mapped_column(String(200))
    store: Mapped[str] = mapped_column(String(60))
    title: Mapped[Optional[str]] = mapped_column(String(400))
    price: Mapped[float] = mapped_column(Float)
    url: Mapped[Optional[str]] = mapped_column(String(1000))
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TrackingEvent(Base):
    __tablename__ = "tracking_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("purchase_requests.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(40))
    actor: Mapped[str] = mapped_column(String(100))      # system | team:<name> | vendor | store
    note: Mapped[Optional[str]] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    request: Mapped[PurchaseRequest] = relationship(back_populates="events")


class Shipment(Base):
    """One package on its way. An order can arrive in several shipments, each with its own tracking number."""
    __tablename__ = "shipments"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("purchase_requests.id", ondelete="CASCADE"), index=True)
    carrier: Mapped[Optional[str]] = mapped_column(String(100))
    tracking_number: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    tracking_id: Mapped[Optional[str]] = mapped_column(String(64))           # AfterShip tracking id
    tracking_url: Mapped[Optional[str]] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default="dispatched")    # pending | dispatched | delivered | exception
    tracking_status: Mapped[Optional[str]] = mapped_column(String(200))      # the courier's latest words
    eta: Mapped[Optional[str]] = mapped_column(String(40))
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    note: Mapped[Optional[str]] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    request: Mapped[PurchaseRequest] = relationship(back_populates="shipments")
    items: Mapped[list["ShipmentLine"]] = relationship(back_populates="shipment", cascade="all, delete-orphan")


class ShipmentLine(Base):
    """Which ordered item, and how many, is in a shipment; received_qty is what was counted on arrival."""
    __tablename__ = "shipment_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"), index=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("purchase_lines.id", ondelete="CASCADE"), index=True)
    qty: Mapped[float] = mapped_column(Float)
    received_qty: Mapped[Optional[float]] = mapped_column(Float)
    note: Mapped[Optional[str]] = mapped_column(String(300))

    shipment: Mapped[Shipment] = relationship(back_populates="items")
    line: Mapped[PurchaseLine] = relationship()

    @property
    def name(self) -> str:
        return self.line.name if self.line is not None else ""


class ApprovalRecord(Base):
    """Who decided what on a purchase request, and why. Kept forever; never edited."""
    __tablename__ = "approval_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("purchase_requests.id", ondelete="CASCADE"), index=True)
    step: Mapped[str] = mapped_column(String(20))            # plan | quote | admin
    decision: Mapped[str] = mapped_column(String(20))        # approved | rejected | escalated | cancelled
    by: Mapped[str] = mapped_column(String(100))
    reason: Mapped[Optional[str]] = mapped_column(Text)
    amount: Mapped[Optional[float]] = mapped_column(Float)
    currency: Mapped[Optional[str]] = mapped_column(String(3))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    request: Mapped[PurchaseRequest] = relationship(back_populates="approvals")


class OnboardingStep(Base):
    """One step on a property's way from signed agreement to live listing."""
    __tablename__ = "onboarding_steps"
    __table_args__ = (UniqueConstraint("property_id", "key", name="uq_onboarding_property_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer, default=0)
    owner: Mapped[Optional[str]] = mapped_column(String(100))        # who is responsible
    status: Mapped[str] = mapped_column(String(20), default="todo")  # todo | in_progress | blocked | done | skipped
    due_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    completed_by: Mapped[Optional[str]] = mapped_column(String(100))
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    property: Mapped[Property] = relationship(back_populates="onboarding_steps")


class OrderRecordSnapshot(Base):
    """A dated copy of a property's order record, saved automatically when something important happens
    (plan approved, order confirmed, goods delivered, items installed). Never edited after it is saved."""
    __tablename__ = "order_record_snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id", ondelete="CASCADE"), index=True)
    reason: Mapped[str] = mapped_column(String(30))                 # plan_approved | confirmed | delivered | installed | manual
    summary: Mapped[Optional[str]] = mapped_column(String(300))     # e.g. "34 items ordered, 2 still to order"
    digest: Mapped[str] = mapped_column(String(40))                 # fingerprint of the content, so identical copies aren't saved twice
    data: Mapped[dict] = mapped_column(JSON)                        # the order document as it was
    item_count: Mapped[int] = mapped_column(Integer, default=0)
    currency: Mapped[Optional[str]] = mapped_column(String(3))
    emailed_to: Mapped[Optional[str]] = mapped_column(String(500))  # who it was emailed to, if anyone
    created_by: Mapped[str] = mapped_column(String(100), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    property: Mapped[Property] = relationship(back_populates="order_snapshots")


class ListingDraft(Base):
    """A reviewable property listing draft. Publishing is an explicit later action."""
    __tablename__ = "listing_drafts"
    id: Mapped[int] = mapped_column(primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    nickname: Mapped[str] = mapped_column(String(64), default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    property_type: Mapped[Optional[str]] = mapped_column(String(80))
    location: Mapped[dict] = mapped_column(JSON, default=dict)
    accommodation: Mapped[dict] = mapped_column(JSON, default=dict)
    amenities: Mapped[list] = mapped_column(JSON, default=list)
    check_in_features: Mapped[list] = mapped_column(JSON, default=list)
    missing_information: Mapped[list] = mapped_column(JSON, default=list)
    content_status: Mapped[str] = mapped_column(String(20), default="draft")
    generation_method: Mapped[str] = mapped_column(String(30), default="template")
    ai_used: Mapped[bool] = mapped_column(Boolean, default=False)
    auto_publish_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    nightly_rate: Mapped[Optional[float]] = mapped_column(Float)
    currency: Mapped[Optional[str]] = mapped_column(String(3))
    timezone: Mapped[Optional[str]] = mapped_column(String(80))
    min_nights: Mapped[int] = mapped_column(Integer, default=1)
    max_nights: Mapped[int] = mapped_column(Integer, default=45)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)  # draft | approved | published | rejected
    approved_by: Mapped[Optional[str]] = mapped_column(String(200))
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    guesty_listing_id: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    guesty_published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    guesty_response: Mapped[Optional[dict]] = mapped_column(JSON)
    angel_host_notified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    property: Mapped[Property] = relationship(back_populates="listing_drafts")
    photos: Mapped[list["ListingPhoto"]] = relationship(
        back_populates="listing", cascade="all, delete-orphan", order_by="ListingPhoto.position, ListingPhoto.id")


class ListingPhoto(Base):
    """A listing photo uploaded to app storage or referenced from an externally accessible URL."""
    __tablename__ = "listing_photos"
    id: Mapped[int] = mapped_column(primary_key=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("listing_drafts.id", ondelete="CASCADE"), index=True)
    storage_key: Mapped[Optional[str]] = mapped_column(String(500))
    source_url: Mapped[Optional[str]] = mapped_column(String(2000))
    source_type: Mapped[str] = mapped_column(String(20), default="upload")  # upload | google_drive | external
    caption: Mapped[Optional[str]] = mapped_column(String(300))
    position: Mapped[int] = mapped_column(Integer, default=0)
    is_cover: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    listing: Mapped[ListingDraft] = relationship(back_populates="photos")


class AgentSetting(Base):
    """Persistent global switches for background agents."""
    __tablename__ = "agent_settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
