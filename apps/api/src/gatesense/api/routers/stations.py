from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from gatesense.api.deps import get_db_session
from gatesense.models import Station
from gatesense.schemas import StationOut

router = APIRouter(prefix="/api/v1", tags=["stations"])


@router.get("/stations", response_model=list[StationOut])
async def list_stations(session: AsyncSession = Depends(get_db_session)) -> list[StationOut]:
    rows = (await session.execute(select(Station).order_by(Station.code))).scalars().all()
    return [
        StationOut(code=s.code, name=s.name, lat=s.lat, lon=s.lon, zone=s.zone) for s in rows
    ]
