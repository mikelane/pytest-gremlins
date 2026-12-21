"""User registration and sign-in, independent of the web layer."""

import hashlib
import hmac
from typing import (
    Protocol,
    TypedDict,
)

from myapi.schemas.user import UserCreate


class PasswordHasher:
    """Hashes and checks passwords."""

    def hash(self, password: str) -> str:
        """Return the hash of ``password``."""
        return hashlib.sha256(password.encode()).hexdigest()

    def verify(self, password: str, hashed_password: str) -> bool:
        """Return whether ``password`` matches ``hashed_password``."""
        return hmac.compare_digest(self.hash(password), hashed_password)


class UserRecord(TypedDict, total=False):
    """A stored user as the repository returns it."""

    id: int
    email: str
    hashed_password: str
    is_active: bool


class UserRepository(Protocol):
    """Where users are stored."""

    async def get_by_email(self, email: str) -> UserRecord | None:
        """Return the user with this email, or None."""

    async def create(self, *, email: str, hashed_password: str) -> UserRecord:
        """Store a user and return it."""


class UserService:
    """Creates and authenticates users through a repository."""

    def __init__(self, repository: UserRepository, password_hasher: PasswordHasher) -> None:
        self.repository = repository
        self.password_hasher = password_hasher

    async def create_user(self, user_data: UserCreate) -> dict[str, object]:
        """Store a new user and return it without its password hash."""
        if await self.repository.get_by_email(user_data.email) is not None:
            msg = 'Email already registered'
            raise ValueError(msg)
        user = await self.repository.create(
            email=user_data.email,
            hashed_password=self.password_hasher.hash(user_data.password),
        )
        return {key: value for key, value in user.items() if key != 'hashed_password'}

    async def authenticate(self, email: str, password: str) -> UserRecord | None:
        """Return the user for valid credentials of an active account, else None."""
        user = await self.repository.get_by_email(email)
        if user is None or not user['is_active']:
            return None
        if not self.password_hasher.verify(password, user['hashed_password']):
            return None
        return user
