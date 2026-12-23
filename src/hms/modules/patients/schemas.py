from datetime import date
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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
    emergency_contact_name: str | None = Field(default=None, min_length=1, max_length=100)
    emergency_contact_phone: str | None = Field(default=None, pattern=r"^\+?[0-9][0-9 \-]{6,19}$")

    @field_validator("birth_date")
    @classmethod
    def birth_date_not_in_future(cls, value: date) -> date:
        if value > date.today():
            raise ValueError("birth_date cannot be in the future")
        return value

    @model_validator(mode="after")
    def emergency_contact_is_complete(self) -> Self:
        if (self.emergency_contact_name is None) != (self.emergency_contact_phone is None):
            raise ValueError("an emergency contact needs both a name and a phone")
        return self


class PatientRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    mrn: str
    given_name: str
    family_name: str
    birth_date: date
    gender: Gender
    phone: str | None
    emergency_contact_name: str | None
    emergency_contact_phone: str | None
    created_at: UtcDatetime
