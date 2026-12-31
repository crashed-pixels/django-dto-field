"""Check the class references preserved by DTO field deconstruction."""

from pkgutil import resolve_name
from typing import Any

from django.core import checks
from django.db import models

CheckMessages = list[checks.CheckMessage]


def _is_importable(candidate: type[Any]) -> bool:
    """Resolve the module and qualified name Django writes into migrations."""
    if candidate.__module__ == "__main__":
        return False
    path = f"{candidate.__module__}:{candidate.__qualname__}"
    try:
        return resolve_name(path) is candidate
    except (AttributeError, ImportError, ValueError):
        return False


def check_migration_classes(
    field: "models.Field[Any, Any]",
    schema: type[Any],
    adapter: type[Any] | None,
) -> CheckMessages:
    """Identify class references that a future migration cannot import."""
    errors: CheckMessages = []
    for option, candidate, check_id in (
        ("schema", schema, "django_dto_field.E001"),
        ("adapter", adapter, "django_dto_field.E002"),
    ):
        if candidate is not None and not _is_importable(candidate):
            errors.append(
                checks.Error(
                    f"Migrations cannot import the {option} class "
                    f"'{candidate.__module__}.{candidate.__qualname__}'.",
                    hint=f"Define the {option} class in an importable module.",
                    obj=field,
                    id=check_id,
                )
            )
    return errors
