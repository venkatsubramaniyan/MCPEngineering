"""Transport-independent insurance operations and authorization."""

import json
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TypeVar

from security.permission_service import (
    is_data_allowed,
    is_tool_allowed,
)
from utils.logging_config import application_event, security_audit

_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
_POLICY_ID_FORMAT = re.compile(r"^POL\d{4}$")
_CLAIM_ID_FORMAT = re.compile(r"^CLM\d{4}$")
_RECORD_ACCESS_DENIED = "Record not found or access denied"
_T = TypeVar("_T")


class InsuranceServiceError(Exception):
    """Base error for transport-independent insurance operations."""


class ValidationError(InsuranceServiceError):
    """A supplied record identifier is invalid."""


class PermissionDenied(InsuranceServiceError):
    """The supplied authenticated identity lacks permission."""


class ToolPermissionDenied(PermissionDenied):
    """The identity's role is not permitted to invoke the operation."""


class RecordUnavailable(InsuranceServiceError):
    """A record is missing or its ownership relationship is invalid."""


class ServiceUnavailable(InsuranceServiceError):
    """Required service configuration or data is unavailable."""


class UnexpectedServiceError(InsuranceServiceError):
    """An unexpected internal failure occurred in a service operation."""


class InsuranceService:
    """Read insurance records after tool and owner authorization.

    The caller must pass the verified identity for its transport.
    This service does not access request context and its caller must
    not construct identities from untrusted input.
    """

    def __init__(self, data_dir: Path | None = None) -> None:
        self._data_dir = data_dir or _DATA_DIR
        try:
            self._customers = self._index_by(
                self._load_records("customers.json"),
                "customer_id",
            )
            self._policies = self._index_by(
                self._load_records("policies.json"),
                "policy_id",
            )
            self._claims = self._index_by(
                self._load_records("claims.json"),
                "claim_id",
            )
            self._premiums = self._index_by(
                self._load_records("premiums.json"),
                "policy_id",
            )
        except ServiceUnavailable:
            raise
        except Exception as exc:
            application_event(
                "insurance_service_configuration_failed",
                component="insurance_service",
                error_type=type(exc).__name__,
            )
            raise ServiceUnavailable(
                "Insurance service data is unavailable"
            ) from None

    def _load_records(self, filename: str) -> list:
        path = self._data_dir / filename
        if not path.is_file():
            raise ServiceUnavailable(
                "Insurance service data is unavailable"
            )

        try:
            records = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            raise ServiceUnavailable(
                "Insurance service data is unavailable"
            ) from None

        if not isinstance(records, list):
            raise ServiceUnavailable(
                "Insurance service data is unavailable"
            )
        return records

    @staticmethod
    def _index_by(
        records: list,
        key: str,
    ) -> dict[str, dict[str, object]]:
        indexed: dict[str, dict[str, object]] = {}
        for record in records:
            if not isinstance(record, dict):
                raise ServiceUnavailable(
                    "Insurance service data is unavailable"
                )
            value = record.get(key)
            if not isinstance(value, str) or not value.strip():
                raise ServiceUnavailable(
                    "Insurance service data is unavailable"
                )
            if value in indexed:
                raise ServiceUnavailable(
                    "Insurance service data is unavailable"
                )
            indexed[value] = record
        return indexed

    @staticmethod
    def _validate_id(value: object, pattern: re.Pattern) -> str:
        if not isinstance(value, str) or not pattern.fullmatch(value):
            raise ValidationError("Invalid record identifier")
        return value

    @staticmethod
    def _require_tool_permission(
        identity: Mapping[str, object] | None,
        tool_name: str,
    ) -> tuple[str, str]:
        if not isinstance(identity, Mapping):
            raise PermissionDenied("Permission denied")

        user_id = identity.get("customer_id")
        role = identity.get("role")
        if (
            not isinstance(user_id, str)
            or not user_id.strip()
            or not isinstance(role, str)
            or not role.strip()
        ):
            raise PermissionDenied("Permission denied")

        try:
            allowed = is_tool_allowed(role, tool_name)
        except RuntimeError:
            raise ServiceUnavailable(
                "Insurance service authorization is unavailable"
            ) from None

        if not allowed:
            raise ToolPermissionDenied("Permission denied")
        return user_id, role

    @staticmethod
    def _require_data_permission(
        identity: Mapping[str, object] | None,
        owner_customer_id: object,
        *,
        tool_name: str,
        policy_id: str | None = None,
        claim_id: str | None = None,
    ) -> None:
        user_id = identity.get("customer_id") if isinstance(identity, Mapping) else None
        role = identity.get("role") if isinstance(identity, Mapping) else None
        allowed = (
            is_data_allowed(user_id, role, owner_customer_id)
            if isinstance(user_id, str)
            and isinstance(role, str)
            and isinstance(owner_customer_id, str)
            else False
        )
        security_audit(
            "data_authorization",
            user_id=user_id if isinstance(user_id, str) else None,
            role=role if isinstance(role, str) else None,
            tool_name=tool_name,
            policy_id=policy_id,
            claim_id=claim_id,
            tool_authorized=True,
            data_authorized=allowed,
            outcome="allowed" if allowed else "denied",
        )
        if not allowed:
            application_event(
                "data_authorization_denied",
                component="insurance_service",
                tool_name=tool_name,
                reason="ownership_check_failed",
            )
            raise PermissionDenied(_RECORD_ACCESS_DENIED)

    @staticmethod
    def _execute(operation: Callable[..., _T], *args: object) -> _T:
        try:
            return operation(*args)
        except InsuranceServiceError:
            raise
        except Exception as exc:
            application_event(
                "unexpected_insurance_service_error",
                component="insurance_service",
                error_type=type(exc).__name__,
            )
            raise UnexpectedServiceError(
                "Insurance request could not be completed"
            ) from None

    def get_policy_status(
        self,
        identity: Mapping[str, object] | None,
        policy_id: str,
    ) -> str:
        """Return the status of an authorized policy."""
        return self._execute(
            self._get_policy_status,
            identity,
            policy_id,
        )

    def _get_policy_status(
        self,
        identity: Mapping[str, object] | None,
        policy_id: str,
    ) -> str:
        self._require_tool_permission(identity, "get_policy_status")
        policy_id = self._validate_id(policy_id, _POLICY_ID_FORMAT)
        policy = self._policies.get(policy_id)
        if not isinstance(policy, dict):
            raise RecordUnavailable(_RECORD_ACCESS_DENIED)
        self._require_data_permission(
            identity,
            policy.get("customer_id"),
            tool_name="get_policy_status",
            policy_id=policy_id,
        )
        status = policy.get("policy_status")
        if not isinstance(status, str):
            raise RecordUnavailable(_RECORD_ACCESS_DENIED)
        return status

    def get_policy_details(
        self,
        identity: Mapping[str, object] | None,
        policy_id: str,
    ) -> dict:
        """Return the complete record of an authorized policy."""
        return self._execute(
            self._get_policy_details,
            identity,
            policy_id,
        )

    def _get_policy_details(
        self,
        identity: Mapping[str, object] | None,
        policy_id: str,
    ) -> dict:
        self._require_tool_permission(identity, "get_policy_details")
        policy_id = self._validate_id(policy_id, _POLICY_ID_FORMAT)
        policy = self._policies.get(policy_id)
        if not isinstance(policy, dict):
            raise RecordUnavailable(_RECORD_ACCESS_DENIED)
        self._require_data_permission(
            identity,
            policy.get("customer_id"),
            tool_name="get_policy_details",
            policy_id=policy_id,
        )
        return policy

    def get_claim_status(
        self,
        identity: Mapping[str, object] | None,
        claim_id: str,
    ) -> str:
        """Return the status of a claim belonging to an authorized customer."""
        return self._execute(
            self._get_claim_status,
            identity,
            claim_id,
        )

    def _get_claim_status(
        self,
        identity: Mapping[str, object] | None,
        claim_id: str,
    ) -> str:
        self._require_tool_permission(identity, "get_claim_status")
        claim_id = self._validate_id(claim_id, _CLAIM_ID_FORMAT)
        claim = self._claims.get(claim_id)
        if not isinstance(claim, dict):
            raise RecordUnavailable(_RECORD_ACCESS_DENIED)

        policy_id = claim.get("policy_id")
        if not isinstance(policy_id, str) or not _POLICY_ID_FORMAT.fullmatch(
            policy_id
        ):
            raise RecordUnavailable(_RECORD_ACCESS_DENIED)
        policy = self._policies.get(policy_id)
        if not isinstance(policy, dict):
            raise RecordUnavailable(_RECORD_ACCESS_DENIED)
        self._require_data_permission(
            identity,
            policy.get("customer_id"),
            tool_name="get_claim_status",
            policy_id=policy_id,
            claim_id=claim_id,
        )
        status = claim.get("claim_status")
        if not isinstance(status, str):
            raise RecordUnavailable(_RECORD_ACCESS_DENIED)
        return status

    def get_premium_details(
        self,
        identity: Mapping[str, object] | None,
        policy_id: str,
    ) -> dict:
        """Return the premium arrangement for an authorized policy."""
        return self._execute(
            self._get_premium_details,
            identity,
            policy_id,
        )

    def _get_premium_details(
        self,
        identity: Mapping[str, object] | None,
        policy_id: str,
    ) -> dict:
        self._require_tool_permission(identity, "get_premium_details")
        policy_id = self._validate_id(policy_id, _POLICY_ID_FORMAT)
        premium = self._premiums.get(policy_id)
        if not isinstance(premium, dict):
            raise RecordUnavailable(_RECORD_ACCESS_DENIED)

        associated_policy_id = premium.get("policy_id")
        if (
            not isinstance(associated_policy_id, str)
            or associated_policy_id != policy_id
        ):
            raise RecordUnavailable(_RECORD_ACCESS_DENIED)
        policy = self._policies.get(associated_policy_id)
        if not isinstance(policy, dict):
            raise RecordUnavailable(_RECORD_ACCESS_DENIED)
        self._require_data_permission(
            identity,
            policy.get("customer_id"),
            tool_name="get_premium_details",
            policy_id=policy_id,
        )
        return premium
