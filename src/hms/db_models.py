"""Imports every module's models so `Base.metadata` is complete.

Used by Alembic to compare the models with the database. Add each new module here.
"""

from hms.modules.admissions import models as admissions_models
from hms.modules.audit import models as audit_models
from hms.modules.billing import models as billing_models
from hms.modules.patients import models as patients_models
from hms.modules.scheduling import models as scheduling_models
from hms.shared import outbox
from hms.shared.db import Base

__all__ = [
    "Base",
    "admissions_models",
    "audit_models",
    "billing_models",
    "outbox",
    "patients_models",
    "scheduling_models",
]
