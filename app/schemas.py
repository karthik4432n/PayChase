"""Pydantic schemas and input validators for PayChase MVP APIs."""

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

InvoiceStatus = Literal["PENDING", "PROMISED", "PAID", "DISPUTED", "ESCALATED"]
VALID_STATUSES: tuple[str, ...] = ("PENDING", "PROMISED", "PAID", "DISPUTED", "ESCALATED")


def normalize_phone(raw: str) -> str:
    """Normalize an Indian phone number to +91XXXXXXXXXX or raise ValueError."""
    cleaned = re.sub(r"[\s\-\(\)]+", "", (raw or "").strip())
    if cleaned.startswith("+91"):
        digits = cleaned[3:]
    elif cleaned.startswith("91") and len(cleaned) == 12:
        digits = cleaned[2:]
    elif cleaned.startswith("0") and len(cleaned) == 11:
        digits = cleaned[1:]
    else:
        digits = cleaned

    if not re.fullmatch(r"[6-9]\d{9}", digits):
        raise ValueError("Invalid Indian mobile number; expected 10 digits starting with 6-9")
    return f"+91{digits}"


class CustomerCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    phone: str

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        name = v.strip()
        if not name:
            raise ValueError("Customer name cannot be empty")
        return name

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        return normalize_phone(v)


class CustomerOut(BaseModel):
    id: int
    name: str
    phone: str
    created_at: str


class InvoiceCreate(BaseModel):
    invoice_no: str = Field(..., min_length=1, max_length=100)
    customer_id: int = Field(..., gt=0)
    amount: float = Field(..., gt=0)
    due_date: date

    @field_validator("invoice_no")
    @classmethod
    def strip_invoice_no(cls, v: str) -> str:
        inv = v.strip()
        if not inv:
            raise ValueError("invoice_no cannot be empty")
        return inv


class InvoiceStatusUpdate(BaseModel):
    status: InvoiceStatus
    promised_date: date | None = None

    @model_validator(mode="after")
    def require_promised_date_for_promised(self):
        if self.status == "PROMISED" and self.promised_date is None:
            raise ValueError("promised_date is required when status is PROMISED")
        return self


class InvoiceOut(BaseModel):
    id: int
    invoice_no: str
    customer_id: int
    customer_name: str | None = None
    customer_phone: str | None = None
    amount: float
    due_date: str
    status: str
    promised_date: str | None = None
    last_reminded_at: str | None = None
    created_at: str


ReminderState = Literal["PENDING_APPROVAL", "APPROVED", "SKIPPED", "SENT"]
VALID_REMINDER_STATES: tuple[str, ...] = ("PENDING_APPROVAL", "APPROVED", "SKIPPED", "SENT")


class ReminderMessageUpdate(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)

    @field_validator("message")
    @classmethod
    def strip_message(cls, v: str) -> str:
        msg = v.strip()
        if not msg:
            raise ValueError("Reminder message cannot be empty")
        return msg


class ReminderOut(BaseModel):
    id: int
    invoice_id: int
    invoice_no: str | None = None
    customer_id: int | None = None
    customer_name: str | None = None
    customer_phone: str | None = None
    amount: float | None = None
    due_date: str | None = None
    tone: str
    message: str
    state: str
    created_at: str
    sent_at: str | None = None


class LoginRequest(BaseModel):
    password: str = Field(..., min_length=1)


class InboundMessageCreate(BaseModel):
    phone: str
    text: str = Field(..., min_length=1, max_length=2000)

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        return normalize_phone(v)

    @field_validator("text")
    @classmethod
    def strip_text(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Reply text cannot be empty")
        return cleaned
