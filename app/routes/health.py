from fastapi import APIRouter

from app.models.api import Health


router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health", response_model=Health)
async def health() -> Health:
    return Health()
