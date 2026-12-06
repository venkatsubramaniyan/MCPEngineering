"""Customer and support-agent authentication service.

Authenticates identities by email and password against the
synthetic datasets. No authorization or RBAC enforcement here.
Never logs passwords, salts or password hashes.
"""

import json
from pathlib import Path

from security.password_utils import verify_password

# Data files resolve relative to the project root, independent
# of the current working directory.
DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _load_records(filename: str) -> list:
    """Load a JSON array of records from the data directory."""
    path = DATA_DIR / filename

    if not path.is_file():
        raise RuntimeError(
            f"Missing data file: {filename}"
        )

    try:
        records = json.loads(
            path.read_text(encoding="utf-8")
        )
    except json.JSONDecodeError:
        raise RuntimeError(
            f"Invalid JSON in data file: {filename}"
        ) from None

    if not isinstance(records, list):
        raise RuntimeError(
            f"Expected a JSON array in data file: {filename}"
        )

    return records


def authenticate(email: str, password: str) -> dict | None:
    """Authenticate a customer or support agent.

    Returns {"customer_id": ..., "role": "customer"} on
    success (the customer_id key is retained for compatibility),
    or None on any failure without revealing which check failed.
    """
    if not isinstance(email, str) or not email.strip():
        return None

    if not isinstance(password, str) or not password:
        return None

    customers = _load_records("customers.json")
    support_agents = _load_records("support_agents.json")
    credentials = _load_records("credentials.json")

    normalized_email = email.strip().casefold()
    identities = [
        (record, "customer_id", "customer_status")
        for record in customers
        if isinstance(record, dict)
    ] + [
        (record, "agent_id", "agent_status")
        for record in support_agents
        if isinstance(record, dict)
    ]

    matches = [
        (record, id_field, status_field)
        for record, id_field, status_field in identities
        if isinstance(record.get("email"), str)
        and record["email"].strip().casefold() == normalized_email
    ]

    if len(matches) != 1:
        return None

    identity, id_field, status_field = matches[0]
    identity_id = identity.get(id_field)
    role = identity.get("role")

    if (
        not isinstance(identity_id, str)
        or not identity_id.strip()
        or identity.get(status_field) != "Active"
        or role not in {"customer", "support_agent"}
    ):
        return None

    # A repeated ID across either identity dataset makes this
    # identity ambiguous, even if only one record matched email.
    identity_ids = [
        record.get(record_id_field)
        for record, record_id_field, _ in identities
    ]
    if identity_ids.count(identity_id) != 1:
        return None

    matching_credentials = [
        record
        for record in credentials
        if isinstance(record, dict)
        and record.get("user_id") == identity_id
    ]
    if len(matching_credentials) != 1:
        return None

    if not verify_password(password, matching_credentials[0]):
        return None

    return {
        "customer_id": identity_id,
        "role": role,
    }
