from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.core import security
from app.core.config import settings
from app.core.permissions import is_system_admin
from app.db.session import get_db
from app.models.user import User
from app.schemas import token as token_schema

reusable_oauth2 = OAuth2PasswordBearer(tokenUrl=f"{settings.API_V1_STR}/auth/login")


async def get_current_user(
    db: AsyncSession = Depends(get_db), token: str = Depends(reusable_oauth2)
) -> User:
    credentials_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="无法验证凭据",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[security.ALGORITHM])
        token_data = token_schema.TokenPayload(**payload)
    except (JWTError, ValidationError):
        raise credentials_error from None

    token_version = payload.get("tv", 0)
    if type(token_version) is not int or not 0 <= token_version <= 2**31 - 1:
        raise credentials_error
    result = await db.execute(
        select(User).where(User.id == token_data.sub, User.token_version == token_version)
    )
    user = result.scalars().first()

    if not user:
        existing = await db.execute(select(User.id).where(User.id == token_data.sub))
        if existing.scalars().first() is not None:
            raise credentials_error
        raise HTTPException(status_code=404, detail="用户不存在")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="用户已被禁用")
    return user


async def get_current_admin(
    current_user: User = Depends(get_current_user),
) -> User:
    if not is_system_admin(current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="权限不足")
    return current_user


get_current_active_superuser = get_current_admin
