from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.deps import CurrentUser, require_permission
from app.routers import auth, finance, inventory, purchasing, sales, users


def create_app(cors_origins: list[str] | None = None) -> FastAPI:
    app = FastAPI(title="Mini ERP API", version="0.6.0")

    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
        )

    app.include_router(auth.router)
    app.include_router(inventory.router)
    app.include_router(purchasing.router)
    app.include_router(sales.router)
    app.include_router(finance.router)
    app.include_router(users.router)

    @app.get("/health")
    def health(db: Session = Depends(get_db)):
        db.execute(text("SELECT 1"))
        return {"status": "ok", "database": "up"}

    @app.get("/accounts")
    def list_accounts(
        user: CurrentUser = Depends(require_permission("finance.account.read")),
        db: Session = Depends(get_db),
    ):
        rows = (
            db.execute(
                text(
                    "SELECT code, name, type FROM accounts "
                    "WHERE tenant_id = :tid ORDER BY code"
                ),
                {"tid": user.tenant_id},
            )
            .mappings()
            .all()
        )
        return [dict(r) for r in rows]

    return app


app = create_app(settings.cors_origin_list)
