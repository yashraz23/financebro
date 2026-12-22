from fastapi import APIRouter

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict[str, str]:
    """Liveness check. The web app polls this while a sleeping API wakes up (SPEC §11)."""
    return {"status": "ok"}
