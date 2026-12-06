from typing import Annotated, Optional

from fastapi import Depends
from sqlmodel.ext.asyncio.session import AsyncSession

from ...core.database import Repository, db_manager
from .models import User


class UserRepository(Repository[User]):
    def __init__(
        self,
        session: Annotated[AsyncSession, Depends(db_manager.session_dependency)],
    ):
        super().__init__(session=session, model=User)

    async def get_by_email(self, email: str) -> Optional[User]:
        return await self.get_first(email=email)
