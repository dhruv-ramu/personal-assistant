"""Security domains: seeded labels and per-device authorization."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from della.core.errors import Forbidden
from della.models import AccessGrant, SecurityDomain

SEED_DOMAINS: tuple[tuple[str, str], ...] = (
    ("personal", "Personal"),
    ("university", "University"),
    ("professional", "Professional"),
    ("research", "Research"),
    ("startup", "Startup"),
)


@dataclass(frozen=True)
class DomainScope:
    """The set of domains the current principal may touch. Every owner-data query filters on it."""

    by_slug: dict[str, uuid.UUID]

    @property
    def ids(self) -> list[uuid.UUID]:
        return list(self.by_slug.values())

    def slug_for(self, domain_id: uuid.UUID) -> str | None:
        for slug, did in self.by_slug.items():
            if did == domain_id:
                return slug
        return None

    def require(self, slug: str) -> uuid.UUID:
        did = self.by_slug.get(slug)
        if did is None:
            raise Forbidden(
                "This device is not authorized for that security domain.", code="domain_forbidden"
            )
        return did


def seed_domains(session: Session, owner_id: uuid.UUID) -> list[SecurityDomain]:
    existing = {
        d.slug
        for d in session.scalars(select(SecurityDomain).where(SecurityDomain.owner_id == owner_id))
    }
    created = []
    for slug, label in SEED_DOMAINS:
        if slug not in existing:
            d = SecurityDomain(owner_id=owner_id, slug=slug, label=label)
            session.add(d)
            created.append(d)
    session.flush()
    return created


def grant_all_domains(
    session: Session, owner_id: uuid.UUID, device_id: uuid.UUID, now: datetime
) -> None:
    for d in session.scalars(select(SecurityDomain).where(SecurityDomain.owner_id == owner_id)):
        session.add(AccessGrant(device_id=device_id, domain_id=d.id, granted_at=now))
    session.flush()


def scope_for_device(session: Session, owner_id: uuid.UUID, device_id: uuid.UUID) -> DomainScope:
    rows = session.execute(
        select(SecurityDomain.slug, SecurityDomain.id)
        .join(AccessGrant, AccessGrant.domain_id == SecurityDomain.id)
        .where(
            SecurityDomain.owner_id == owner_id,
            AccessGrant.device_id == device_id,
            AccessGrant.revoked_at.is_(None),
        )
    ).all()
    return DomainScope(by_slug={slug: did for slug, did in rows})
