"""Work order listing, generation, status update, and deletion routes."""

import logging
from typing import List, Optional

from fastapi import APIRouter, Form, HTTPException

import backend.state as app_state
from backend.models.schemas import WorkOrder

logger = logging.getLogger("RoadHazardAI")
router = APIRouter()


@router.get("/api/work-orders", response_model=List[WorkOrder])
async def list_work_orders(state: Optional[str] = None):
    app_state.sync_hazards_from_disk()
    if state and state.lower() != "all":
        return [wo for wo in app_state.work_orders_db if wo.state.lower() == state.lower()]
    return app_state.work_orders_db


@router.post("/api/work-orders/generate", response_model=List[WorkOrder])
async def regenerate_work_orders():
    app_state.sync_hazards_from_disk()
    return app_state.refresh_work_orders()


@router.post("/api/work-orders/{order_id}/status")
async def update_work_order_status(order_id: str, status: str = Form(...)):
    for wo in app_state.work_orders_db:
        if wo.id.upper() == order_id.upper():
            wo.status = status
            return {"success": True, "order_id": order_id, "new_status": status}
    raise HTTPException(status_code=404, detail="Work order not found")


@router.delete("/api/work-orders/{order_id}")
async def delete_work_order(order_id: str):
    """Deletes/cancels a specific PWD work order."""
    app_state.sync_hazards_from_disk()
    previous_orders = list(app_state.work_orders_db)
    previous_deleted_order_ids = set(app_state.deleted_work_order_ids)
    target = None
    for wo in app_state.work_orders_db:
        if wo.id.upper() == order_id.upper():
            target = wo
            break

    if not target:
        raise HTTPException(status_code=404, detail=f"Work order '{order_id}' not found.")

    app_state.deleted_work_order_ids.add(order_id.upper())
    app_state.work_orders_db.remove(target)
    app_state.save_persisted_citizen_hazards(app_state.hazards_db)
    persisted = app_state.save_hazards_to_cloud(app_state.hazards_db)
    if app_state.durable_storage_required() and not persisted:
        app_state.deleted_work_order_ids.clear()
        app_state.deleted_work_order_ids.update(previous_deleted_order_ids)
        app_state.work_orders_db[:] = previous_orders
        logger.error("Work order deletion rejected because durable storage is unavailable in Vercel.")
        raise HTTPException(
            status_code=503,
            detail=app_state.durable_storage_failure_detail("Work order deletion"),
        )

    return {
        "status": "success",
        "message": f"Work order '{order_id}' successfully cancelled/deleted.",
        "deleted_order_id": order_id,
        "target_hazard_ids": target.target_hazard_ids,
        "remaining_work_orders": len(app_state.work_orders_db),
    }
