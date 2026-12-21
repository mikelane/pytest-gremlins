"""Request and response schemas for users."""

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)

MIN_PASSWORD_LENGTH = 4


class UserCreate(BaseModel):
    """The body of a sign-up request."""

    email: str
    password: str = Field(min_length=MIN_PASSWORD_LENGTH)

    @field_validator('email')
    @classmethod
    def email_has_a_domain(cls, value: str) -> str:
        """Reject an address without an ``@`` and a dotted domain."""
        _, at, domain = value.partition('@')
        if not at or '.' not in domain:
            msg = 'not a valid email address'
            raise ValueError(msg)
        return value


class UserRead(BaseModel):
    """A user as the API returns it, without the password."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    is_active: bool
