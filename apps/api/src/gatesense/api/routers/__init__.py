from fastapi import APIRouter

from gatesense.api.routers import gates, meta, reports, sensor, stations, subscribe

api_router = APIRouter()
api_router.include_router(stations.router)
api_router.include_router(gates.router)
api_router.include_router(reports.router)
api_router.include_router(subscribe.router)
api_router.include_router(sensor.router)
api_router.include_router(meta.router)

__all__ = ["api_router"]
