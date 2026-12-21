"""The /users endpoints."""

from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status,
)
from myapi.dependencies import get_db
from myapi.models.user import User
from myapi.schemas.user import (
    UserCreate,
    UserRead,
)
from myapi.services.user_service import PasswordHasher
from sqlalchemy import select
from sqlalchemy.orm import Session

router = APIRouter(prefix='/users', tags=['users'])
Database = Annotated[Session, Depends(get_db)]

DEFAULT_PAGE_SIZE = 100


@router.post('/', response_model=UserRead, status_code=status.HTTP_201_CREATED)
def create_user(user: UserCreate, db: Database) -> User:
    """Register a user; an email that is already registered gets a 400."""
    if db.scalar(select(User).where(User.email == user.email)) is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Email already registered')
    row = User(email=user.email, hashed_password=PasswordHasher().hash(user.password))
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.get('/{user_id}', response_model=UserRead)
def get_user(user_id: int, db: Database) -> User:
    """Return one user, or 404."""
    row = db.get(User, user_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='User not found')
    return row


@router.get('/', response_model=list[UserRead])
def list_users(db: Database, limit: int = DEFAULT_PAGE_SIZE, offset: int = 0) -> list[User]:
    """Return a page of users."""
    return list(db.scalars(select(User).order_by(User.id).offset(offset).limit(limit)))
