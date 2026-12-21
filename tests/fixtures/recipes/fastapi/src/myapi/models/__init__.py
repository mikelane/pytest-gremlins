"""SQLAlchemy models."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base class of every model."""


from myapi.models.user import User  # noqa: E402 - the model needs Base defined first

__all__ = ['Base', 'User']
