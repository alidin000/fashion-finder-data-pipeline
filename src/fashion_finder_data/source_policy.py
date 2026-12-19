"""Explicit publication policy for each retailer and market.

Collection can be useful for local evaluation without granting publication rights.
An absent policy therefore denies public display and image processing.

Open mode (``FASHION_FINDER_POLICY_MODE=open``) switches this gate off for a personal
experiment: every source is treated as approved for listing, photo display and photo
processing, and any policy file is ignored. Unset the variable to restore the gate.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from .sources import SourceKey


class SourcePolicy(BaseModel):
    source_key: SourceKey
    market_code: Literal["HU"] = "HU"
    approval_status: Literal["pending", "approved", "revoked"] = "pending"
    evidence_ref: str | None = None
    access_method: str | None = None
    allow_public_listing: bool = False
    allow_image_display: bool = False
    allow_image_processing: bool = False
    attribution: str | None = None
    freshness_hours: int = Field(default=72, ge=1, le=24 * 365)
    policy_version: str = "1"

    @model_validator(mode="after")
    def check_approval(self) -> SourcePolicy:
        if self.approval_status != "approved" and (
            self.allow_public_listing or self.allow_image_display or self.allow_image_processing
        ):
            raise ValueError("unapproved source cannot grant publication or image permissions")
        if self.approval_status == "approved" and not self.evidence_ref:
            raise ValueError("approved source requires an evidence reference")
        if (
            self.allow_image_display or self.allow_image_processing
        ) and not self.allow_public_listing:
            raise ValueError("image permissions require public listing permission")
        return self


POLICY_MODE_ENV = "FASHION_FINDER_POLICY_MODE"


def policies_open() -> bool:
    """True when the publication gate is switched off for every source."""
    return os.environ.get(POLICY_MODE_ENV, "").strip().lower() == "open"


def open_policies() -> dict[tuple[str, str], SourcePolicy]:
    """An approved, allow-everything policy for every configured source."""
    from .sources import SOURCES

    return {
        (key, "HU"): SourcePolicy(
            source_key=key,
            approval_status="approved",
            evidence_ref=f"{POLICY_MODE_ENV}=open: personal experiment, gate switched off",
            access_method="public storefront pages (robots.txt honoured)",
            allow_public_listing=True,
            allow_image_display=True,
            allow_image_processing=True,
            attribution=f"Product data and photos: {source.name}",
            policy_version="open",
        )
        for key, source in SOURCES.items()
    }


def load_policies(path: Path | None) -> dict[tuple[str, str], SourcePolicy]:
    """Policies in force: every source in open mode, else the file's, else none."""
    if policies_open():
        return open_policies()
    return read_policy_file(path)


def read_policy_file(path: Path | None) -> dict[tuple[str, str], SourcePolicy]:
    """The policies a file grants; no permissions when no file is configured."""
    if path is None:
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise TypeError("source policy file must contain a list")
    result: dict[tuple[str, str], SourcePolicy] = {}
    for entry in raw:
        policy = SourcePolicy.model_validate(entry)
        key = (policy.source_key, policy.market_code)
        if key in result:
            raise ValueError(f"duplicate source policy: {key}")
        result[key] = policy
    return result
