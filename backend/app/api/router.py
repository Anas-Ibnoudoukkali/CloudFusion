from fastapi import APIRouter

from app.api import applications, deployments, evaluations, health, observability

router = APIRouter(prefix="/api/v1")
router.include_router(health.router)
router.include_router(applications.router)
router.include_router(evaluations.router)
router.include_router(deployments.router)
router.include_router(observability.router)
