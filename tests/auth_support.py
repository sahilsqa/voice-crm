"""Shared test helper for authenticating FastAPI TestClient fixtures."""

from __future__ import annotations

from typing import Any


def authenticate(
    tc: Any,
    *,
    email: str = "owner@test.local",
    password: str = "test-password-123",
    name: str = "Priya Nair",
    workspace_name: str = "Test Workspace",
) -> dict[str, Any]:
    """Sign up a default owner and leave the session cookie on the TestClient."""
    r = tc.post(
        "/api/auth/signup",
        json={
            "email": email,
            "password": password,
            "name": name,
            "workspace_name": workspace_name,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()
