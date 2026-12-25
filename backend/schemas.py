
from typing import Literal, Optional

from pydantic import BaseModel, EmailStr, Field


Diet = Literal[
    "veg",
    "jain",
    "eggetarian",
    "nonveg"
]


class EvalTokenRequest(BaseModel):
    diet: Diet = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: int = Field(default=500, ge=1)


class RegisterRequest(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    password: str = Field(min_length=8)
    city: str = "Bengaluru"
    diet: Diet = "veg"
    allergens: list[str] = Field(default_factory=list)
    budget: int = Field(default=500, ge=1)
    address: str | None = None


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class ProfileUpdateRequest(BaseModel):
    name: str | None = None
    address: Optional[str] = None
    city: str | None = None
    diet: Diet | None = None
    allergens: list[str] | None = None
    budget: int | None = Field(default=None, ge=1)


class UserResponse(BaseModel):
    id: str
    name: str
    email: str
    address: str | None
    city: str
    diet: str
    allergens: list[str]
    budget: int
