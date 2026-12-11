from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import get_db

app = FastAPI(title="Mini ERP API", version="0.1.0")


@app.get("/health")
def health(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "up"}


@app.get("/accounts")
def list_accounts(db: Session = Depends(get_db)):
    rows = db.execute(
        text("SELECT code, name, type FROM accounts ORDER BY code")
    ).mappings().all()
    return [dict(r) for r in rows]