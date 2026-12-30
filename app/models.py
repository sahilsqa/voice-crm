"""Pydantic schemas for requests, LLM outputs, plans, predictions, and CRM objects."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field


class ExtractedCustomer(BaseModel):
    name: str | None = None
    company: str | None = None
    phone: str | None = None
    email: str | None = None


class ExtractedDeal(BaseModel):
    stage: str | None = None
    amount: int | None = None
    product: str | None = None
    competitor: str | None = None


class TaskItem(BaseModel):
    title: str
    due: str | None = None


class MeetingItem(BaseModel):
    title: str
    start: str
    attendees: list[str] = Field(default_factory=list)


class DealSignals(BaseModel):
    decision_maker: bool = False
    budget_discussed: bool = False
    competitor_mentioned: bool = False
    timeline: str | None = None


class LLMPlanExtraction(BaseModel):
    customer: ExtractedCustomer = Field(default_factory=ExtractedCustomer)
    deal: ExtractedDeal = Field(default_factory=ExtractedDeal)
    note: str = ""
    tasks: list[TaskItem] = Field(default_factory=list)
    meeting: MeetingItem | None = None
    signals: DealSignals = Field(default_factory=DealSignals)
    confidence: float = 0.75
    needs_clarification: list[str] = Field(default_factory=list)


class CustomerMatch(BaseModel):
    customer_id: int
    name: str
    company: str | None = None
    phone: str | None = None
    email: str | None = None
    city: str | None = None
    confidence: float


class PlanCustomerResolution(BaseModel):
    match: CustomerMatch | None = None
    candidates: list[CustomerMatch] = Field(default_factory=list)
    new_customer: bool = False
    needs_customer_choice: bool = False
    extracted: ExtractedCustomer = Field(default_factory=ExtractedCustomer)


class DriverItem(BaseModel):
    label: str
    impact: float


class SimilarDealItem(BaseModel):
    deal_id: int
    title: str
    company: str
    amount: int
    won: bool | int = True
    similarity: float


class PredictionResult(BaseModel):
    probability: float
    tier: Literal["A", "B", "C"]
    drivers: list[DriverItem] = Field(default_factory=list)
    similar: list[SimilarDealItem] = Field(default_factory=list)
    engine: str = "gbdt"


class PrepBrief(BaseModel):
    questions: list[str] = Field(default_factory=list)
    offer: str
    likely_objection: str
    opening_line: str
    checklist: list[str] = Field(default_factory=list)
    engine: str | None = None


class PlanPayload(BaseModel):
    id: str
    rep: str = "Rep"
    transcript: str
    engine: str = "local"
    customer: PlanCustomerResolution
    deal_id: int | None = None
    deal: ExtractedDeal
    note: str
    tasks: list[TaskItem] = Field(default_factory=list)
    meeting: MeetingItem | None = None
    signals: DealSignals = Field(default_factory=DealSignals)
    confidence: float = 0.75
    needs_clarification: list[str] = Field(default_factory=list)
    enrichment: dict[str, Any] | None = None
    prediction: PredictionResult | None = None
    status: str = "pending"


class NoteRequest(BaseModel):
    transcript: str
    rep: str | None = None


class ConfirmPlanRequest(BaseModel):
    customer_id: int | None = None
    deal: ExtractedDeal | None = None
    note: str | None = None
    tasks: list[TaskItem] | None = None
    meeting: MeetingItem | None = None


class CoachTurn(BaseModel):
    slot_updates: dict[str, str | int | bool | None] = Field(
        default_factory=dict,
        description=(
            "Extracted deal slot updates; allowed keys: decision_maker, decision_maker_name, "
            "budget, timeline, competitor, pain, next_step, industry, amount, stage, role, employees."
        ),
    )
    reply: str
    next_question: str | None = None
    talking_points: list[str] = Field(default_factory=list)
    private_notes: str = ""
    opening_line: str | None = None


class CoachStartRequest(BaseModel):
    customer_id: int | None = None
    rep: str | None = None


class CoachReplyRequest(BaseModel):
    message: str


class CoachScheduleRequest(BaseModel):
    start: str
    title: str | None = None
    attendees: str | None = None


class TTSRequest(BaseModel):
    text: str
    language: str | None = None


class CreateProspectRequest(BaseModel):
    name: str
    company: str
    email: str | None = None
    phone: str | None = None
    city: str | None = None
    industry: str | None = None
    title: str | None = None
    deal_title: str | None = None
    stage: str = "contacted"
    amount: int = 15000
    notes: str | None = None
    rep: str | None = None


class CreateMeetingRequest(BaseModel):
    customer_id: int | None = None
    deal_id: int | None = None
    customer_name: str | None = None
    company: str | None = None
    title: str
    start: str
    attendees: str | None = None
    notes: str | None = None
    rep: str | None = None


class UpdateActivityRequest(BaseModel):
    status: Literal["open", "done"]


class ProductProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_name: str | None = None
    crm_label: str | None = None
    category: str | None = None
    one_liner: str | None = None
    pricing_model: str | None = None
    currency: str | None = None
    greeting: str | None = None
    default_deal_title_tpl: str | None = None
    value_props: list[str] | None = None
    competitors: list[str] | None = None
    proof_points: list[dict[str, Any]] | None = None
    discovery_questions: dict[str, str] | None = None


class ApplyTemplateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str


class SignupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str
    password: str
    name: str
    workspace_name: str


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str
    password: str


class CreateInviteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str
    role: str = "rep"


class AcceptInviteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    password: str


class UpdateMemberRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str | None = None
    status: str | None = None


