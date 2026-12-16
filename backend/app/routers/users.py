from fastapi import APIRouter, Depends, HTTPException

from app.auth import CurrentUser, get_current_user
from app.db import get_db
from app.schemas import ProfileOut, ProfileUpdate

router = APIRouter(prefix="/users", tags=["users"])


@router.get("/me", response_model=ProfileOut)
def read_me(user: CurrentUser = Depends(get_current_user)):
    return user.__dict__


@router.patch("/me", response_model=ProfileOut)
def update_me(changes: ProfileUpdate, user: CurrentUser = Depends(get_current_user), db=Depends(get_db)):
    values = changes.model_dump(exclude_none=True)
    if not values:
        raise HTTPException(422, "Nothing to update")
    db.table("profiles").update(values).eq("id", user.id).execute()
    return {**user.__dict__, **values}
