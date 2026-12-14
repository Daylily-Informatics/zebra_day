"""Explicit deployment grants. The lab selection is never an authorization decision."""

from __future__ import annotations

from ipaddress import IPv4Address, IPv4Network
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Permission = Literal[
    "view",
    "print",
    "design",
    "share",
    "activate",
    "manage",
    "simulate",
    "raw",
    "observe",
    "migrate",
    "collect",
]


class Lab(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organization: str = Field(min_length=1)
    site: str = Field(min_length=1)
    grants: dict[str, set[Permission]]
    # Authentication issuer → verified human role → lab permissions.
    role_grants: dict[str, dict[str, set[Permission]]] = Field(default_factory=dict)
    discovery: list[IPv4Address]
    discovery_groups: dict[str, list[IPv4Network]] = Field(default_factory=dict)
    http_port: int | None = Field(None, ge=1, le=65535)
    library: Literal["existing", "versioned"]

    def networks(self) -> dict[str, set[str]]:
        """Selectors can narrow the approved list, never extend it."""
        return {
            name: {str(ip) for ip in self.discovery if any(ip in network for network in selectors)}
            for name, selectors in self.discovery_groups.items()
        }

    def scan_selection(self, groups: list[str] | None):
        available = self.networks()
        if groups is None:
            return [str(ip) for ip in self.discovery], available
        if not groups or set(groups) - available.keys():
            raise ValueError("Select one or more configured discovery groups for this lab")
        chosen = {name: available[name] for name in groups}
        targets = set().union(*chosen.values())
        return [str(ip) for ip in self.discovery if str(ip) in targets], chosen


class SiteRate(BaseModel):
    updates: int = Field(gt=0)
    period_seconds: int = Field(gt=0)
    manual_stale_seconds: int | None = Field(None, gt=0)
    stale_seconds: int | None = Field(None, gt=0)


class Fleet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    labs: dict[str, Lab]
    rates: dict[str, SiteRate]
    simulator_socket: str | None = None

    @model_validator(mode="after")
    def valid_sites(self):
        import re

        if len({lab.organization for lab in self.labs.values() if lab.library == "existing"}) > 1:
            raise ValueError("The original template catalogue may belong to only one organization")
        if len({lab.site for lab in self.labs.values()}) != len(
            {(lab.site, lab.organization) for lab in self.labs.values()}
        ):
            raise ValueError("A site code may identify only one organization")
        for code, lab in self.labs.items():
            if not re.fullmatch(r"[a-zA-Z0-9_-]+", code):
                raise ValueError("Lab codes must be URL safe")
            if lab.site not in self.rates:
                raise ValueError(f"Configure monitoring rates for site {lab.site}")
            if any(ip.is_loopback or ip.is_unspecified or ip.is_multicast for ip in lab.discovery):
                raise ValueError("Invalid address in live discovery targets")
            if len(set(lab.discovery)) != len(lab.discovery):
                raise ValueError("Duplicate discovery address")
            for name, addresses in lab.networks().items():
                if not name.strip() or name.strip() != name or not addresses:
                    raise ValueError(
                        f"Each named network in {code} needs a name and approved targets"
                    )
        if self.simulator_socket and not self.simulator_socket.startswith("/"):
            raise ValueError("An absolute simulator socket path is required")
        return self


class Access:
    def __init__(self, settings, actor, roles=()):
        self.roles = roles
        self.fleet = settings.fleet
        self.actor = actor
        self.key = f"{actor.actor_issuer}|{actor.actor_subject}" if actor else None

    def permissions(self, code):
        lab = self.fleet.labs.get(code) if self.fleet else None
        if not lab or not self.key:
            return set()
        allowed = set(lab.grants.get(self.key, ()))
        if self.actor.actor_kind == "human":
            mappings = lab.role_grants.get(self.actor.actor_issuer, {})
            for role in self.roles:
                allowed.update(mappings.get(role, ()))
        return allowed

    def allows(self, code, permission):
        return permission in self.permissions(code)

    def require(self, code, permission):
        if not self.fleet:
            raise PermissionError("Configure fleet labs, explicit grants and site rates before use")
        if not self.allows(code, permission):
            raise PermissionError(
                f"This identity lacks {permission} permission in the selected lab"
            )
        return self.fleet.labs[code]

    def visible(self, permission="view"):
        if not self.fleet:
            return []
        return [lab for lab in self.fleet.labs if self.allows(lab, permission)]

    def organization(self, code):
        org = self.fleet.labs[code].organization
        return [k for k, lab in self.fleet.labs.items() if lab.organization == org]

    def check_range(self, code, stub, port):
        lab = self.require(code, "manage")
        if (port and lab.http_port != port) or not set(
            IPv4Network(f"{stub}.0/24").hosts()
        ).issubset(lab.discovery):
            raise PermissionError("Select the site's configured targets in Discovery")


def policy(client):
    from zebra_day.client import _authenticated_roles, _write_attribution

    return Access(client.settings, _write_attribution.get(), _authenticated_roles.get())
