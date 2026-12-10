"""Reports: spending, savings, how fast properties get ready, and vendor scorecards. Admins and managers only."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import staff
from ..services import reports

router = APIRouter(prefix="/reports", tags=["Reports"], dependencies=[Depends(staff)])


@router.get("/summary", summary="Spending by month, property and category; savings; days to guest-ready")
def summary(months: int = Query(12, ge=1, le=36), db: Session = Depends(get_db)):
    return reports.summary(db, months)


@router.get("/vendors", summary="Vendor scorecards: reply rate and speed, orders won, prices against the catalog")
def vendors(db: Session = Depends(get_db)):
    return reports.vendor_scores(db)


@router.get("/purchases.csv", summary="Every confirmed order line, as a spreadsheet (CSV)")
def purchases_csv(db: Session = Depends(get_db)):
    return Response(reports.purchases_csv(db), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="purchases-{date.today()}.csv"'})
