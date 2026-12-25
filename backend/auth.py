import os
import uuid
from pathlib import Path
from datetime import datetime, timedelta, timezone

import bcrypt
from dotenv import load_dotenv
from jose import jwt, JWTError
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from database import get_db
from models import User
from schemas import (
    EvalTokenRequest,
    RegisterRequest,
    LoginRequest,
    ProfileUpdateRequest,
)

load_dotenv(Path(__file__).resolve().parent / ".env")

router = APIRouter(
    prefix="/api",
    tags=["Authentication"],
)

JWT_SECRET = os.getenv(
    "JWT_SECRET",
    "local-development-secret-change-before-deployment",
)

JWT_ALGORITHM = "HS256"
TOKEN_EXPIRY_HOURS = 24

security = HTTPBearer()


def normalize_allergen_list(values: list[str] | None) -> list[str]:
    if not values:
        return []
    seen = set()
    cleaned = []
    for v in values:
        norm = str(v).strip().lower()
        if norm and norm not in seen:
            seen.add(norm)
            cleaned.append(norm)
    return cleaned


def hash_password(password: str) -> str:
    return bcrypt.hashpw(
        password.encode("utf-8"),
        bcrypt.gensalt(),
    ).decode("utf-8")


def verify_password(password: str, hashed: str) -> bool:
    return bcrypt.checkpw(
        password.encode("utf-8"),
        hashed.encode("utf-8"),
    )


def create_token(user_id: str) -> str:
    payload = {
        "sub": user_id,
        "exp": datetime.now(timezone.utc)
        + timedelta(hours=TOKEN_EXPIRY_HOURS),
    }

    return jwt.encode(
        payload,
        JWT_SECRET,
        algorithm=JWT_ALGORITHM,
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db),
):
    token = credentials.credentials

    try:
        payload = jwt.decode(
            token,
            JWT_SECRET,
            algorithms=[JWT_ALGORITHM],
        )

        user_id = payload.get("sub")

        if not user_id:
            raise HTTPException(
                status_code=401,
                detail="Invalid token",
            )

    except JWTError:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired token",
        )

    user = db.query(User).filter(
        User.id == user_id
    ).first()

    if not user or not user.is_active:
        raise HTTPException(
            status_code=401,
            detail="User not found or inactive",
        )

    return user


def create_user(
    db: Session,
    name: str,
    email: str,
    password: str,
    city: str,
    diet: str,
    allergens: list[str],
    budget: int,
    address: str | None = None,
):
    user = User(
        id=str(uuid.uuid4()),
        name=name.strip(),
        email=email.strip().lower(),
        password_hash=hash_password(password),
        city=city.strip(),
        diet=diet.strip().lower(),
        allergens=normalize_allergen_list(allergens),
        budget=budget,
        address=address.strip() if isinstance(address, str) and address.strip() else None,
    )

    db.add(user)
    db.commit()
    db.refresh(user)

    return user


@router.post("/eval/token")
def create_eval_token(
    request: EvalTokenRequest,
    db: Session = Depends(get_db),
):
    # A fresh user is created for every evaluation token.
    user = create_user(
        db=db,
        name="Evaluation User",
        email=f"eval-{uuid.uuid4()}@twiggy.local",
        password=str(uuid.uuid4()),
        city=request.city,
        diet=request.diet,
        allergens=request.allergens,
        budget=request.budget,
    )

    return {
        "token": create_token(user.id),
    }


@router.post("/auth/register")
def register(
    request: RegisterRequest,
    db: Session = Depends(get_db),
):
    existing = db.query(User).filter(
        User.email == request.email.strip().lower()
    ).first()

    if existing:
        raise HTTPException(
            status_code=409,
            detail="Email already registered",
        )

    user = create_user(
        db=db,
        name=request.name,
        email=request.email,
        password=request.password,
        city=request.city,
        diet=request.diet,
        allergens=request.allergens,
        budget=request.budget,
        address=request.address,
    )

    return {
        "token": create_token(user.id),
        "user": {
            "id": user.id,
            "name": user.name,
            "email": user.email,
            "city": user.city,
            "diet": user.diet,
            "allergens": user.allergens,
            "budget": user.budget,
            "address": user.address,
        },
    }


@router.post("/auth/login")
def login(
    request: LoginRequest,
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(
        User.email == request.email.strip().lower()
    ).first()

    if not user or not verify_password(
        request.password,
        user.password_hash,
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid email or password",
        )

    return {
        "token": create_token(user.id),
        "user": {
            "id": user.id,
            "name": user.name,
            "email": user.email,
            "city": user.city,
            "diet": user.diet,
            "allergens": user.allergens,
            "budget": user.budget,
            "address": user.address,
        },
    }


@router.get("/auth/profile")
def get_profile(
    user: User = Depends(get_current_user),
):
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "address": user.address,
        "city": user.city,
        "diet": user.diet,
        "allergens": user.allergens or [],
        "budget": user.budget,
    }


@router.put("/auth/profile")
def update_profile(
    request: ProfileUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    updates = request.model_dump(exclude_unset=True)

    if "allergens" in updates:
        updates["allergens"] = normalize_allergen_list(updates["allergens"])
    if "address" in updates and isinstance(updates["address"], str):
        updates["address"] = updates["address"].strip() or None
    if "city" in updates and isinstance(updates["city"], str):
        updates["city"] = updates["city"].strip() or user.city
    if "name" in updates and isinstance(updates["name"], str):
        updates["name"] = updates["name"].strip() or user.name

    for key, value in updates.items():
        setattr(user, key, value)

    db.commit()
    db.refresh(user)

    return {
        "success": True,
        "message": "Profile updated",
        "profile": {
            "id": user.id,
            "name": user.name,
            "email": user.email,
            "address": user.address,
            "city": user.city,
            "diet": user.diet,
            "allergens": user.allergens or [],
            "budget": user.budget,
        },
    }
