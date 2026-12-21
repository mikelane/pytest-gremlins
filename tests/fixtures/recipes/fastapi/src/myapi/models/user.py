"""The user table."""

from myapi.models import Base
from sqlalchemy import String
from sqlalchemy.orm import (
    Mapped,
    mapped_column,
)


class User(Base):
    """A registered user."""

    __tablename__ = 'users'

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    hashed_password: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(default=True)
