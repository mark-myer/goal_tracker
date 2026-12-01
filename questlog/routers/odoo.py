from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session, selectinload

from questlog import models as schemas
from questlog.crypto import encrypt_value
from questlog.database import IncomeStream, Metric, MetricSourceOdoo, OdooConnection, get_db
from questlog.services.odoo_fetcher import browse_models, debug_query, get_numeric_fields, test_connection

router = APIRouter(prefix="/odoo", tags=["odoo"])


@router.get("/connections", response_model=list[schemas.OdooConnectionOut])
def list_connections(db: Session = Depends(get_db)):
    return db.query(OdooConnection).all()


@router.post("/connections", response_model=schemas.OdooConnectionOut)
def create_connection(payload: schemas.OdooConnectionCreate, db: Session = Depends(get_db)):
    connection = OdooConnection(
        name=payload.name,
        url=payload.url,
        db=payload.db,
        user=payload.user,
        api_key=encrypt_value(payload.api_key),
    )
    db.add(connection)
    db.commit()
    db.refresh(connection)
    return connection


@router.delete("/connections/{connection_id}")
def delete_connection(connection_id: int, db: Session = Depends(get_db)):
    connection = (
        db.query(OdooConnection)
        .options(
            selectinload(OdooConnection.metric_sources)
            .selectinload(MetricSourceOdoo.metric)
            .selectinload(Metric.quest)
        )
        .filter(OdooConnection.id == connection_id)
        .first()
    )
    if not connection:
        raise HTTPException(status_code=404, detail="Connection not found")

    # Deleting a connection that metrics still poll would break them silently.
    if connection.metric_sources:
        in_use = ", ".join(
            f"{source.metric.quest.title} › {source.metric.label}" for source in connection.metric_sources
        )
        raise HTTPException(
            status_code=409,
            detail=f"Connection is used by {len(connection.metric_sources)} metric(s): {in_use}. "
            "Delete those metrics first.",
        )

    streams = db.query(IncomeStream).filter(IncomeStream.connection_id == connection_id).all()
    if streams:
        names = ", ".join(stream.name for stream in streams)
        raise HTTPException(
            status_code=409,
            detail=f"Connection is used by income stream(s): {names}. Delete or change those first.",
        )

    db.delete(connection)
    db.commit()
    return {"deleted": True}


@router.post("/connections/{connection_id}/test")
def test_odoo_connection(connection_id: int, db: Session = Depends(get_db)):
    connection = db.query(OdooConnection).filter(OdooConnection.id == connection_id).first()
    if not connection:
        raise HTTPException(status_code=404, detail="Connection not found")
    return test_connection(connection)


@router.get("/connections/{connection_id}/models")
def models(connection_id: int, db: Session = Depends(get_db)):
    connection = db.query(OdooConnection).filter(OdooConnection.id == connection_id).first()
    if not connection:
        raise HTTPException(status_code=404, detail="Connection not found")
    return browse_models(connection)


@router.get("/connections/{connection_id}/fields")
def fields(connection_id: int, model: str = Query(...), db: Session = Depends(get_db)):
    connection = db.query(OdooConnection).filter(OdooConnection.id == connection_id).first()
    if not connection:
        raise HTTPException(status_code=404, detail="Connection not found")
    return get_numeric_fields(connection, model)


@router.post("/connections/{connection_id}/query")
def run_query(connection_id: int, payload: schemas.OdooQueryRequest, db: Session = Depends(get_db)):
    """Debug endpoint: runs a raw Odoo query and returns full diagnostic info."""
    connection = db.query(OdooConnection).filter(OdooConnection.id == connection_id).first()
    if not connection:
        raise HTTPException(status_code=404, detail="Connection not found")
    try:
        return debug_query(
            connection,
            payload.model,
            payload.domain,
            payload.field,
            payload.aggregate,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
