from dataclasses import dataclass

from app.storage.models import User


@dataclass
class Principal:
    user: User
    sid: str
    ip: str | None

    @property
    def id(self) -> int:
        return self.user.id

    @property
    def role(self) -> str:
        return self.user.role
