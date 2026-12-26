from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.security import PermissionScope, RoleKey
from app.modules.access.catalog import (
    FINANCE_PERMISSION_CATALOG,
    FINANCE_POLICY_PERMISSION_CATALOG,
    PERMISSION_CATALOG,
    ROLE_PERMISSION_MATRIX,
)
from app.modules.finance.schemas import (
    FeeCategoryCreateRequest,
    FeeStructureCreateRequest,
    InvoiceAdjustRequest,
    InvoiceCreateRequest,
    InvoiceManualItemInput,
    PaymentRecordRequest,
    PaymentVerifyRequest,
)


def test_finance_permission_catalog_and_role_matrix() -> None:
    codes = {p.code for p in FINANCE_PERMISSION_CATALOG}
    assert {
        "finance.category.view",
        "finance.category.manage",
        "finance.structure.view",
        "finance.structure.manage",
        "finance.assignment.view",
        "finance.assignment.manage",
        "finance.invoice.view",
        "finance.invoice.manage",
        "finance.invoice.issue",
        "finance.invoice.adjust",
        "finance.payment.view",
        "finance.payment.record",
        "finance.payment.verify",
        "finance.payment.reverse",
        "finance.receipt.view",
        "finance.report.view",
        "finance.self.view",
    } <= codes

    all_codes = {p.code for p in PERMISSION_CATALOG}
    assert "finance.policy.manage" in {p.code for p in FINANCE_POLICY_PERMISSION_CATALOG}
    assert "finance.policy.manage" in all_codes

    # finance.policy.manage is granted ONLY to RoleKey.UNIVERSITY_ADMIN
    assert "finance.policy.manage" in ROLE_PERMISSION_MATRIX[RoleKey.UNIVERSITY_ADMIN]
    for role_key, perms in ROLE_PERMISSION_MATRIX.items():
        if role_key != RoleKey.UNIVERSITY_ADMIN:
            assert "finance.policy.manage" not in perms, (
                f"{role_key} must not inherit finance.policy.manage"
            )

    # Least-privilege role separation
    fin_perms = set(ROLE_PERMISSION_MATRIX[RoleKey.FINANCE_STAFF])
    assert "finance.category.manage" in fin_perms
    assert "finance.structure.manage" in fin_perms
    assert "finance.payment.record" in fin_perms
    assert "finance.payment.verify" in fin_perms
    assert "finance.policy.manage" not in fin_perms
    assert "finance.self.view" not in fin_perms
    assert "admissions.application.decide" not in fin_perms
    assert "exams.results.publish" not in fin_perms

    # Registrar has read-only institutional fee views, zero mutations
    reg_perms = set(ROLE_PERMISSION_MATRIX[RoleKey.REGISTRAR])
    assert "finance.invoice.view" in reg_perms
    assert "finance.report.view" in reg_perms
    assert "finance.payment.record" not in reg_perms
    assert "finance.payment.verify" not in reg_perms
    assert "finance.invoice.adjust" not in reg_perms

    # Faculty & Exam Controller have zero finance privileges
    assert not any(c.startswith("finance.") for c in ROLE_PERMISSION_MATRIX[RoleKey.FACULTY])
    assert not any(
        c.startswith("finance.") for c in ROLE_PERMISSION_MATRIX[RoleKey.EXAM_CONTROLLER]
    )

    # Student only sees own fee statement (finance.self.view)
    stu_perms = {c for c in ROLE_PERMISSION_MATRIX[RoleKey.STUDENT] if c.startswith("finance.")}
    assert stu_perms == {"finance.self.view"}
    assert PermissionScope.SELF == PermissionScope.SELF


def test_decimal_money_precision_and_currency_validation() -> None:
    # Exact 2-decimal Decimal preserved; 3+ decimals rejected without silent rounding
    fs_ok = FeeStructureCreateRequest(
        fee_category_id=uuid4(),
        academic_year_id=uuid4(),
        name="Semester Tuition",
        currency=" inr ",
        amount=Decimal("45000.5"),
        effective_from=date(2026, 8, 1),
        effective_to=date(2026, 12, 31),
        is_mandatory=True,
        activate=True,
    )
    assert fs_ok.currency == "INR"
    assert fs_ok.amount == Decimal("45000.50")

    with pytest.raises(ValidationError):
        FeeStructureCreateRequest(
            fee_category_id=uuid4(),
            academic_year_id=uuid4(),
            name="Bad Precision",
            currency="INR",
            amount=Decimal("100.123"),
            effective_from=date(2026, 8, 1),
        )

    with pytest.raises(ValidationError):
        FeeStructureCreateRequest(
            fee_category_id=uuid4(),
            academic_year_id=uuid4(),
            name="Negative Fee",
            currency="INR",
            amount=Decimal("-1.00"),
            effective_from=date(2026, 8, 1),
        )

    with pytest.raises(ValidationError):
        FeeStructureCreateRequest(
            fee_category_id=uuid4(),
            academic_year_id=uuid4(),
            name="Invalid Currency",
            currency="IN1",
            amount=Decimal("100.00"),
            effective_from=date(2026, 8, 1),
        )

    with pytest.raises(ValidationError):
        FeeStructureCreateRequest(
            fee_category_id=uuid4(),
            academic_year_id=uuid4(),
            name="Inverted Dates",
            currency="INR",
            amount=Decimal("100.00"),
            effective_from=date(2026, 12, 1),
            effective_to=date(2026, 8, 1),
        )


def test_category_invoice_payment_schema_rules() -> None:
    cat = FeeCategoryCreateRequest(code=" tuition ", name="Tuition Fee")
    assert cat.code == "TUITION"

    with pytest.raises(ValidationError):
        InvoiceCreateRequest(student_id=uuid4(), due_date=date(2026, 9, 30))

    inv = InvoiceCreateRequest(
        student_id=uuid4(),
        due_date=date(2026, 9, 30),
        currency="usd",
        items=[
            InvoiceManualItemInput(
                fee_category_id=uuid4(),
                description="Lab Deposit",
                quantity=2,
                unit_amount=Decimal("250.25"),
            )
        ],
    )
    assert inv.currency == "USD"

    # External reference mandatory for non-cash methods, optional for cash
    with pytest.raises(ValidationError):
        PaymentRecordRequest(
            student_id=uuid4(),
            amount=Decimal("500.00"),
            payment_date=date(2026, 9, 10),
            payment_method="upi_external",
        )

    cash_pay = PaymentRecordRequest(
        student_id=uuid4(),
        amount=Decimal("500.00"),
        payment_date=date(2026, 9, 10),
        payment_method="cash",
    )
    assert cash_pay.external_reference is None

    # Zero-amount payment rejected
    with pytest.raises(ValidationError):
        PaymentRecordRequest(
            student_id=uuid4(),
            amount=Decimal("0.00"),
            payment_date=date(2026, 9, 10),
            payment_method="cash",
        )

    # Adjustment non-zero and reason >= 5 chars enforced
    with pytest.raises(ValidationError):
        InvoiceAdjustRequest(
            adjustment_type="waiver", amount=Decimal("0.00"), reason="Valid reason"
        )
    with pytest.raises(ValidationError):
        InvoiceAdjustRequest(adjustment_type="waiver", amount=Decimal("-100.00"), reason="no")

    # Reject client-supplied extra fields (no authoritative client balance/totals)
    with pytest.raises(ValidationError):
        PaymentVerifyRequest.model_validate(
            {"auto_allocate": True, "status": "verified"}  # type: ignore[arg-type]
        )
