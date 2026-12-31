"""Protect dataclass members during mixed-version deployments."""

from django_dto_field.adapters.base import DTO
from django_dto_field.adapters.msgspec import MsgspecAdapter


class StrictMsgspecAdapter(MsgspecAdapter[DTO]):
    """Reject unknown dataclass fields before constructing the DTO.

    Select with ``adapter=StrictMsgspecAdapter`` on either DTO field.
    """

    _reject_unknown = True
