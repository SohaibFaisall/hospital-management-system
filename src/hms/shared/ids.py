import secrets
from uuid import uuid4


def new_id() -> str:
    return str(uuid4())


def new_mrn() -> str:
    """Medical Record Number: short, human-readable, hard to guess."""
    return f"MRN-{secrets.token_hex(4).upper()}"
