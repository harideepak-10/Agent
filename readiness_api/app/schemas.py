"""Request / response schemas."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from .models import Channel, Condition, FindingReason, FindingStatus, PRStatus, PropertyStage, QtyRule


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------- properties

class PropertyBase(BaseModel):
    name: Optional[str] = None
    property_type: Optional[str] = Field(None, examples=["villa"])
    bedrooms: Optional[int] = Field(None, ge=0, le=100)
    bathrooms: Optional[float] = Field(None, ge=0, le=100)
    beds: Optional[int] = Field(None, ge=0, le=200)
    max_guests: Optional[int] = Field(None, ge=1, le=500)
    has_kitchen: Optional[bool] = None
    self_checkin: Optional[bool] = Field(None, description="True if the property already has a smart lock/keypad")
    street: Optional[str] = None
    unit: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    postal_code: Optional[str] = None
    country: Optional[str] = None
    owner_name: Optional[str] = None
    owner_email: Optional[EmailStr] = None
    owner_phone: Optional[str] = None
    site_contact_name: Optional[str] = None
    site_contact_phone: Optional[str] = None
    notes: Optional[str] = None
    reinspect_every_days: Optional[int] = Field(
        None, ge=0, le=3650, description="Inspect again this many days after the last inspection. Empty = the default, 0 = never")


class PropertyCreate(PropertyBase):
    code: str = Field(..., min_length=1, max_length=64, examples=["GOA-0142"])
    name: str
    bedrooms: int = Field(..., ge=0, le=100)
    bathrooms: float = Field(..., ge=0, le=100)
    beds: int = Field(..., ge=0, le=200)
    max_guests: int = Field(..., ge=1, le=500)


class PropertyUpdate(PropertyBase):
    pass


class PropertyOut(PropertyBase, ORM):
    id: int
    code: str
    excluded_items: list[int] = Field(default_factory=list, description="Catalog items not needed at this property")
    stage: PropertyStage
    address: str
    cover_url: Optional[str] = Field(None, description="Uploaded property photo, else the newest inspection photo")
    has_photo: bool = Field(False, description="True when the cover is a photo uploaded for the property")
    last_inspected_at: Optional[datetime] = None
    next_inspection_due: Optional[datetime] = Field(None, description="When a ready property should be inspected again")
    reinspect_default_days: int = Field(0, description="The default used when reinspect_every_days is empty")
    owner_link: Optional[str] = Field(None, description="Private read-only page for the owner, if shared")
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------- catalog

class CatalogItemIn(BaseModel):
    key: str
    name: str
    category: str
    unit: str = "pcs"
    qty_rule: QtyRule = QtyRule.fixed
    qty: float = 1
    condition_field: Optional[str] = Field(None, description="Property field that must match, e.g. has_kitchen")
    condition_value: Optional[bool] = None
    unit_price_estimate: float = Field(..., gt=0, description="Estimated price for one unit; must be above 0")
    store_sku: Optional[str] = None
    search_name: Optional[str] = Field(None, max_length=200, description="Optional brand / product name the agent searches for online")
    store: Optional[str] = Field(None, max_length=60, description="Where this is normally bought, e.g. Amazon, IKEA")
    product_url: Optional[str] = Field(None, max_length=1000, description="Direct link to the product")
    item_type: Optional[str] = Field(None, max_length=80, description="Generic type used to cross-check carts, e.g. kettle")
    is_decor: bool = Field(False, description="Chosen by hand per unit; never added to orders automatically")
    description: Optional[str] = None
    active: bool = True


class CatalogItemUpdate(BaseModel):
    name: Optional[str] = None
    category: Optional[str] = None
    unit: Optional[str] = None
    qty_rule: Optional[QtyRule] = None
    qty: Optional[float] = None
    condition_field: Optional[str] = None
    condition_value: Optional[bool] = None
    unit_price_estimate: Optional[float] = Field(None, gt=0)
    store_sku: Optional[str] = None
    search_name: Optional[str] = Field(None, max_length=200)
    store: Optional[str] = Field(None, max_length=60)
    product_url: Optional[str] = Field(None, max_length=1000)
    item_type: Optional[str] = Field(None, max_length=80)
    is_decor: Optional[bool] = None
    description: Optional[str] = None
    active: Optional[bool] = None


class CatalogItemOut(CatalogItemIn, ORM):
    id: int
    # Imported checklist items may not include a price yet; zero represents
    # "not provided" until online pricing or an admin fills it in.
    unit_price_estimate: float = Field(0, ge=0)


class ChecklistLine(BaseModel):
    catalog_item_id: int
    key: str
    name: str
    category: str
    unit: str
    required_qty: float
    not_needed: bool = Field(False, description="Marked 'not needed here' in an earlier inspection")


# ---------------------------------------------------------------- inspections

class InspectionItemIn(BaseModel):
    catalog_item_id: Optional[int] = Field(None, description="Catalog item; leave empty for something not in the catalog")
    name: Optional[str] = Field(None, description="Required when catalog_item_id is empty")
    category: Optional[str] = None
    present_qty: float = Field(0, ge=0, description="How many are at the property (including damaged ones)")
    damaged_qty: float = Field(0, ge=0, description="How many of those are damaged / unusable")
    condition: Optional[Condition] = None
    needed_qty: Optional[float] = Field(None, gt=0, description="Items not in the catalog: how many to buy")
    not_applicable: bool = Field(False, description="This property doesn't need this item (e.g. smart lock instead of lockbox)")
    notes: Optional[str] = None


class InspectionCreate(BaseModel):
    inspector_name: Optional[str] = Field(None, description="Defaults to the signed-in user")
    inspected_at: Optional[datetime] = None
    general_notes: Optional[str] = Field(None, description="Anything else the inspector noticed. The AI reads this.")
    items: list[InspectionItemIn] = []
    submit: bool = Field(False, description="Submit and analyse straight away")


class InspectionItemOut(ORM):
    id: int
    catalog_item_id: Optional[int]
    name: str
    category: Optional[str]
    present_qty: float
    damaged_qty: float
    condition: Condition
    needed_qty: Optional[float] = None
    not_applicable: bool = False
    notes: Optional[str]


class PhotoOut(ORM):
    id: int
    item_id: Optional[int]
    caption: Optional[str]
    url: str


class InspectionOut(ORM):
    id: int
    property_id: int
    inspector_name: str
    inspected_at: datetime
    general_notes: Optional[str]
    status: str
    ai_summary: Optional[str]
    analysis_error: Optional[str]
    items: list[InspectionItemOut]
    photos: list[PhotoOut] = []


# ---------------------------------------------------------------- findings

class FindingOut(ORM):
    id: int
    property_id: int
    inspection_id: Optional[int]
    catalog_item_id: Optional[int]
    name: str
    category: str
    required_qty: float
    usable_qty: float
    shortfall_qty: float
    reason: FindingReason
    source: str
    detail: Optional[str]
    unit_price_estimate: float
    status: FindingStatus
    created_at: datetime


class FindingCreate(BaseModel):
    name: str
    category: str = "General"
    shortfall_qty: float = Field(..., gt=0)
    catalog_item_id: Optional[int] = None
    unit_price_estimate: float = Field(..., gt=0, description="Estimated price for one unit; must be above 0")
    detail: Optional[str] = None


class FindingUpdate(BaseModel):
    shortfall_qty: Optional[float] = Field(None, gt=0)
    unit_price_estimate: Optional[float] = Field(None, gt=0)
    status: Optional[FindingStatus] = Field(None, description="Use 'dismissed' to drop a finding")
    detail: Optional[str] = None


class AnalysisOut(BaseModel):
    inspection_id: int
    summary: Optional[str]
    findings: list[FindingOut]
    ai_used: bool
    ai_error: Optional[str] = None


# ---------------------------------------------------------------- vendors

class VendorIn(BaseModel):
    name: str
    contact_name: Optional[str] = None
    email: Optional[EmailStr] = None
    whatsapp: Optional[str] = Field(None, examples=["+919876543210"])
    channel: Channel = Channel.email
    categories: list[str] = Field(default_factory=lambda: ["*"], description='Catalog categories served, or ["*"]')
    cities: list[str] = Field(default_factory=list, description="Cities served; empty = everywhere")
    priority: int = 100
    active: bool = True
    notes: Optional[str] = None


class VendorUpdate(BaseModel):
    name: Optional[str] = None
    contact_name: Optional[str] = None
    email: Optional[EmailStr] = None
    whatsapp: Optional[str] = None
    channel: Optional[Channel] = None
    categories: Optional[list[str]] = None
    cities: Optional[list[str]] = None
    priority: Optional[int] = None
    active: Optional[bool] = None
    notes: Optional[str] = None


class VendorOut(VendorIn, ORM):
    id: int
    email: Optional[str] = None


# ---------------------------------------------------------------- purchasing

class PurchaseLineOut(ORM):
    id: int
    finding_id: Optional[int]
    name: str
    store_sku: Optional[str]
    qty: float
    unit: str
    unit_price_estimate: float
    unit_price_quoted: Optional[float]
    available: Optional[bool]
    note: Optional[str]
    buy_url: Optional[str] = None
    buy_store: Optional[str] = None
    flags: Optional[list[str]] = Field(None, description="Warnings: price_high, no_online_price, out_of_stock, duplicate, not_on_checklist")


class TrackingEventOut(ORM):
    status: str
    actor: str
    note: Optional[str]
    at: datetime


class ShipmentLineOut(ORM):
    id: int
    line_id: int
    name: str
    qty: float
    received_qty: Optional[float] = None
    note: Optional[str] = None


class ShipmentOut(ORM):
    id: int
    request_id: int
    carrier: Optional[str] = None
    tracking_number: Optional[str] = None
    tracking_url: Optional[str] = None
    status: str = Field(description="pending | dispatched | delivered | exception")
    tracking_status: Optional[str] = None
    eta: Optional[str] = None
    delivered_at: Optional[datetime] = None
    checked_at: Optional[datetime] = None
    note: Optional[str] = None
    items: list[ShipmentLineOut] = Field(default_factory=list)


class ApprovalRecordOut(ORM):
    id: int
    step: str = Field(description="plan | quote | admin | order")
    decision: str = Field(description="approved | rejected | escalated | cancelled")
    by: str
    reason: Optional[str] = None
    amount: Optional[float] = None
    currency: Optional[str] = None
    at: datetime


class OrderSnapshotOut(ORM):
    id: int
    property_id: int
    reason: str = Field(description="plan_approved | confirmed | delivered | installed | manual")
    summary: Optional[str] = None
    item_count: int = 0
    currency: Optional[str] = None
    emailed_to: Optional[str] = Field(None, description="Who it was emailed to, if anyone")
    created_by: str = "system"
    created_at: datetime


class OrderSnapshotDetailOut(OrderSnapshotOut):
    data: dict = Field(description="The order record as it was that day (same shape as /order-document)")


class PurchaseRequestOut(ORM):
    id: int
    number: str
    property_id: int
    vendor_id: int
    vendor_name: str
    vendor_email: Optional[str] = None
    vendor_whatsapp: Optional[str] = None
    group_id: Optional[str] = None
    group_size: int = 1
    group_vendors: list[str] = Field(default_factory=list, description="All vendors asked for the same items")
    buy_online: bool = False
    pricing: Optional[str] = None
    reply_by: Optional[datetime] = None
    tracking_status: Optional[str] = None
    tracking_checked_at: Optional[datetime] = None
    channel: Channel
    status: PRStatus
    estimate_total: float
    quoted_total: Optional[float]
    currency: str
    requested_by: str
    approved_by: Optional[str]
    approved_at: Optional[datetime]
    sent_at: Optional[datetime]
    needed_by: Optional[datetime]
    external_order_id: Optional[str]
    carrier: Optional[str]
    tracking_number: Optional[str]
    tracking_url: Optional[str]
    eta: Optional[str]
    vendor_note: Optional[str]
    notes: Optional[str]
    vendor_link: Optional[str] = None
    requires_admin: bool = Field(False, description="Above the admin limit: only an admin can approve")
    rejection_reason: Optional[str] = None
    gap_report: Optional[dict] = Field(None, description="Last gap check: missing, duplicates, not_on_checklist, flags")
    shipments: list[ShipmentOut] = Field(default_factory=list)
    approvals: list[ApprovalRecordOut] = Field(default_factory=list)
    lines: list[PurchaseLineOut]
    events: list[TrackingEventOut]
    created_at: datetime


class PurchaseRequestCreate(BaseModel):
    vendor_id: int
    finding_ids: list[int] = Field(..., min_length=1)
    needed_by: Optional[datetime] = None
    notes: Optional[str] = None
    requested_by: Optional[str] = None


class AutoPurchaseOut(BaseModel):
    created: list[PurchaseRequestOut]
    unassigned_findings: list[FindingOut] = Field(description="Items with no price yet: set a price on the item, then try again")


class ApproveIn(BaseModel):
    approved_by: Optional[str] = Field(None, description="Defaults to the signed-in user")


class RejectIn(BaseModel):
    rejected_by: Optional[str] = Field(None, description="Defaults to the signed-in user")
    reason: Optional[str] = None


class QuoteLineIn(BaseModel):
    line_id: int
    unit_price: Optional[float] = Field(None, gt=0, description="Price for one unit; must be above 0")
    available: bool = True
    note: Optional[str] = None


class QuoteIn(BaseModel):
    lines: list[QuoteLineIn]
    eta: Optional[str] = Field(None, examples=["2026-12-10"])
    note: Optional[str] = None


class AcceptIn(BaseModel):
    line_ids: list[int] = Field(default_factory=list, description="Lines the vendor can supply; the others are declined. "
                                "Empty = can't supply anything.")
    prices: dict[int, float] = Field(default_factory=dict, description="Optional: the vendor's own price for one unit, "
                                     "by line id. Lines without one use the catalog price.")
    eta: Optional[str] = Field(None, examples=["2026-12-10"])
    note: Optional[str] = None


class DecideIn(BaseModel):
    choices: dict[str, str] = Field(default_factory=dict, description='Override the recommendation per item key: '
                                    '"online", a purchase request id, or "none". Items not listed use the recommendation.')
    marketplace_urls: Optional[dict[str, str]] = Field(None, description="Exact displayed marketplace URLs by item key.")
    marketplace_tokens: Optional[dict[str, str]] = Field(None, description="Server-issued proof of the reviewed listing per selected online item. When present, all item choices must be explicit.")


class BoughtIn(BaseModel):
    order_id: Optional[str] = Field(None, max_length=100, description="Amazon / Flipkart order number")
    tracking_number: Optional[str] = Field(None, max_length=100, description="Courier tracking number (AWB), if already shipped")
    amount_paid: Optional[float] = Field(None, gt=0, allow_inf_nan=False, description="Actual amount in the request currency; defaults to estimated online prices")
    note: Optional[str] = None
    line_quantities: Optional[dict[int, float]] = Field(None, description="Actual purchased quantity per approved line ID. Omitted lines remain pending. Required order ID when provided.")


class StatusUpdateIn(BaseModel):
    status: PRStatus = Field(..., description="dispatched | delivered | installed (confirm with /accept or /bought)")
    carrier: Optional[str] = None
    tracking_number: Optional[str] = None
    tracking_url: Optional[str] = None
    eta: Optional[str] = None
    note: Optional[str] = None
    actor: Optional[str] = Field(None, description="Defaults to the signed-in user")


class StoreWebhookIn(BaseModel):
    external_order_id: str
    status: str
    carrier: Optional[str] = None
    tracking_number: Optional[str] = None
    tracking_url: Optional[str] = None
    eta: Optional[str] = None
    note: Optional[str] = None


# ---------------------------------------------------------------- overview

class ReadinessOut(BaseModel):
    property: PropertyOut
    stage: PropertyStage
    last_inspection_id: Optional[int]
    open_findings: int
    findings_by_status: dict[str, int]
    purchase_requests_by_status: dict[str, int]
    estimate_outstanding: float
    currency: str


# ---------------------------------------------------------------- shipments and onboarding

class ShipmentItemIn(BaseModel):
    line_id: int
    qty: float = Field(gt=0)


class ShipmentIn(BaseModel):
    tracking_number: Optional[str] = Field(None, max_length=100)
    carrier: Optional[str] = Field(None, max_length=100)
    tracking_url: Optional[str] = Field(None, max_length=500)
    items: Optional[list[ShipmentItemIn]] = Field(None, description="Items in this package; leave out for everything not yet shipped")
    note: Optional[str] = Field(None, max_length=300)


class ReceiveItemIn(BaseModel):
    line_id: int
    received_qty: float = Field(ge=0)
    note: Optional[str] = Field(None, max_length=300)


class ReceiveIn(BaseModel):
    items: list[ReceiveItemIn] = Field(min_length=1, description="What you counted when you opened the package")


class OnboardingStepOut(BaseModel):
    key: str
    title: str
    position: int
    owner: Optional[str] = None
    status: str
    due_date: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    completed_by: Optional[str] = None
    notes: Optional[str] = None
    overdue: bool = False


class OnboardingOut(BaseModel):
    property_id: int
    started: bool
    steps: list[OnboardingStepOut]
    done: int
    total: int
    percent: int
    next_step: Optional[dict] = None
    overdue: list[str] = Field(default_factory=list)
    blocked: list[str] = Field(default_factory=list)
    live: bool = False


class OnboardingStartIn(BaseModel):
    start: Optional[datetime] = Field(None, description="Agreement date; due dates count from here (default: now)")
    owners: Optional[dict[str, str]] = Field(None, description="Optional {step key: owner name}")


class OnboardingUpdateIn(BaseModel):
    status: Optional[Literal["todo", "in_progress", "blocked", "done", "skipped"]] = None
    owner: Optional[str] = Field(None, max_length=100)
    due_date: Optional[datetime] = None
    notes: Optional[str] = Field(None, max_length=2000)
    
