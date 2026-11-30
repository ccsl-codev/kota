"""Affiliation adapters over the organization database v4.9."""

from __future__ import annotations

import re
from datetime import datetime

from kota.adapters.base import INDEPENDENT, UNKNOWN
from kota.orgdb import OrgDB

_GIT_SVN_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def email_domain(email: str) -> str:
    """The domain key of release_info: ``lower(trim(coalesce(person_domain, '')))``."""
    _, at, domain = (email or "").partition("@")
    return domain.strip(" ").lower() if at else ""


class OrgDBAffiliation:
    """README section 5.2 "Domain rules" and 5.1 "Kinds and pseudo ids".

    An exact match, else the longest suffix match on whole labels. A blank domain, one with no
    dot, or a git-svn id gives ``unknown``. A real domain with no row gives ``independent``.
    Free mail providers, alumni forwards included, are rows with the id ``free-provider``.
    With ``follow_parents``, section 4.1 ``parent_company_id`` is followed to the top.
    ``when`` is ignored: the database gives the organizations as of 2026-10 (section 6).
    """

    def __init__(self, db: OrgDB, follow_parents: bool = False) -> None:
        self.db = db
        self.follow_parents = follow_parents
        self.name = "orgdb-4.9-parent" if follow_parents else "orgdb-4.9"

    def organization(self, author_email: str, when: datetime | None = None) -> str:
        domain = email_domain(author_email)
        if "." not in domain or _GIT_SVN_ID.match(domain.split(".", 1)[0]):
            return UNKNOWN
        labels = domain.split(".")
        for i in range(len(labels)):
            org = self.db.domains.get(".".join(labels[i:]))
            if org is not None:
                return self._top(org) if self.follow_parents else org
        return INDEPENDENT

    def _top(self, org: str) -> str:
        seen = {org}
        while (parent := self.db.parents.get(org)) is not None and parent not in seen:
            seen.add(parent)
            org = parent
        return org
