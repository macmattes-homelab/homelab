from dataclasses import dataclass, field


@dataclass
class AutheliaUser:
    name: str = ""
    email: str = ""
    groups: list[str] = field(default_factory=list)

    @property
    def authenticated(self) -> bool:
        return bool(self.name)


def extract_user_from_headers(headers) -> AutheliaUser:
    remote_user = headers.get("Remote-User", "")
    remote_email = headers.get("Remote-Email", "")
    remote_groups_raw = headers.get("Remote-Groups", "")
    groups = (
        [g.strip() for g in remote_groups_raw.split(",") if g.strip()]
        if remote_groups_raw
        else []
    )
    return AutheliaUser(name=remote_user, email=remote_email, groups=groups)
