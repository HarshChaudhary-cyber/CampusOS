import uuid

import pytest

from app.core.errors import CampusOSError
from app.core.tenancy import validate_tenant_header_against_session


def test_untrusted_header_cannot_establish_tenant_context_alone() -> None:
    with pytest.raises(CampusOSError) as exc_info:
        validate_tenant_header_against_session(
            session_tenant_id=None,
            untrusted_header_tenant_id=str(uuid.uuid4()),
        )
    assert exc_info.value.status_code == 403
    assert exc_info.value.code == "TENANT_CONTEXT_REQUIRED"


def test_mismatched_tenant_header_rejected() -> None:
    session_tid = uuid.uuid4()
    other_tid = uuid.uuid4()
    with pytest.raises(CampusOSError) as exc_info:
        validate_tenant_header_against_session(
            session_tenant_id=session_tid,
            untrusted_header_tenant_id=str(other_tid),
        )
    assert exc_info.value.status_code == 403
    assert exc_info.value.code == "TENANT_MISMATCH"


def test_malformed_tenant_header_rejected() -> None:
    with pytest.raises(CampusOSError) as exc_info:
        validate_tenant_header_against_session(
            session_tenant_id=uuid.uuid4(),
            untrusted_header_tenant_id="not-a-uuid",
        )
    assert exc_info.value.status_code == 400
    assert exc_info.value.code == "INVALID_TENANT_HEADER"


def test_matching_verified_session_returns_tenant_context() -> None:
    tid = uuid.uuid4()
    ctx = validate_tenant_header_against_session(
        session_tenant_id=tid,
        untrusted_header_tenant_id=str(tid),
    )
    assert ctx.tenant_id == tid
    assert ctx.source == "verified_session"
