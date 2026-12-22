"""Input/output schemas for users and profiles, shared by the REST and MCP adapters.

Inputs use extra="forbid", so a client (or an LLM) cannot smuggle in fields such
as `user_id` or `is_eval`. Diet and allergens are normalised to dataset vocabulary
here; unknown values fail validation rather than being dropped.
"""

import uuid
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from app.domain.vocab import Allergen, Diet, normalize_allergens, normalize_diet

Budget = Annotated[int, Field(gt=0, le=100_000, description="Default budget in rupees")]


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _diet(v: object) -> object:
    return normalize_diet(v) if isinstance(v, str) else v


def _allergens(v: object) -> object:
    return normalize_allergens(v) if isinstance(v, list) else v


class ProfileUpdate(_Input):
    """Partial update: only fields that are sent are changed. Send null to clear one."""

    full_name: str | None = Field(default=None, max_length=120)
    address_line: str | None = Field(default=None, max_length=300)
    city: str | None = Field(default=None, max_length=64)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    diet: Diet | None = None
    allergens: list[Allergen] | None = Field(default=None, max_length=20)
    default_budget: Budget | None = None

    _norm_diet = field_validator("diet", mode="before")(_diet)
    _norm_allergens = field_validator("allergens", mode="before")(_allergens)

    @model_validator(mode="after")
    def _latlng_together(self) -> "ProfileUpdate":
        sent = self.model_fields_set
        if ("lat" in sent) != ("lng" in sent) or (self.lat is None) != (self.lng is None):
            raise ValueError("lat and lng must be provided together")
        if "diet" in sent and self.diet is None:
            raise ValueError("diet cannot be cleared; choose veg, egg, nonveg or jain")
        if "allergens" in sent and self.allergens is None:
            raise ValueError("send an empty list to clear allergens")
        return self


class SignupRequest(_Input):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    profile: ProfileUpdate | None = None


class LoginRequest(_Input):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class EvalTokenRequest(BaseModel):
    """Body of POST /api/eval/token, exactly as the challenge specifies.

    Unknown extra keys are ignored (not rejected) so a grader adding fields does not
    break; the user's identity is never taken from the body.
    """

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    diet: Diet
    allergens: list[Allergen] = Field(default_factory=list, max_length=20)
    city: str = Field(min_length=1, max_length=64)
    budget: Budget | None = None

    _norm_diet = field_validator("diet", mode="before")(_diet)
    _norm_allergens = field_validator("allergens", mode="before")(_allergens)


class ProfileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    full_name: str | None
    address_line: str | None
    city: str | None
    lat: float | None
    lng: float | None
    diet: Diet | None  # None = not stated yet
    allergens: list[Allergen]
    default_budget: int | None


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    is_eval: bool
    profile: ProfileOut


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


class EvalTokenResponse(BaseModel):
    token: str
