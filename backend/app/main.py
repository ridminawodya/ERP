from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import CurrentUser, require_permission
from app.routers import auth, finance, inventory, purchasing, sales

app = FastAPI(title="Mini ERP API", version="0.5.0")
app.include_router(auth.router)
app.include_router(inventory.router)
app.include_router(purchasing.router)
app.include_router(sales.router)
app.include_router(finance.router)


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
