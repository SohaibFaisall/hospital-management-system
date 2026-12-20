from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from hms.shared.time import UtcDatetime

# FHIR AdministrativeGender value set.
Gender = Literal["male", "female", "other", "unknown"]


class PatientCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    given_name: str = Field(min_length=1, max_length=100)
    family_name: str = Field(min_length=1, max_length=100)
    birth_date: date
    gender: Gender
    phone: str | None = Field(default=None, pattern=r"^\+?[0-9][0-9 \-]{6,19}$")

    @field_validator("birth_date")
    @classmethod
    def birth_date_not_in_future(cls, value: date) -> date:
        if value > date.today():
            raise ValueError("birth_date cannot be in the future")
        return value


class PatientRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    mrn: str
    given_name: str
    family_name: str
    birth_date: date
    gender: Gender
    phone: str | None
    created_at: UtcDatetime
