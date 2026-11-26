"""Missing-item preference. Only saved in Step 1; recovery comes later."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.domain.errors import ValidationFailed


class MissingItemMode(StrEnum):
    SUBSTITUTE = "SUBSTITUTE"
    SEND_REST = "SEND_REST"
    CANCEL = "CANCEL"
    ASK_ME = "ASK_ME"


BACKUP_MODES = frozenset({MissingItemMode.SEND_REST, MissingItemMode.CANCEL})
NEEDS_BACKUP = frozenset({MissingItemMode.SUBSTITUTE, MissingItemMode.ASK_ME})


@dataclass(frozen=True)
class MissingItemPreference:
    mode: MissingItemMode
    backup: MissingItemMode | None
    substitutes: dict[str, str]  # sku -> substitute sku


def validate_preference(
    mode: str, backup: str | None, substitutes: dict[str, str], skus: list[str]
) -> MissingItemPreference:
    try:
        m = MissingItemMode(mode)
    except ValueError:
        raise ValidationFailed(f"Unknown missing-item choice '{mode}'.")
    b = None
    if m in NEEDS_BACKUP:
        if not backup:
            raise ValidationFailed(f"{m.value} needs a backup choice: SEND_REST or CANCEL.")
        try:
            b = MissingItemMode(backup)
        except ValueError:
            raise ValidationFailed(f"Unknown backup choice '{backup}'.")
        if b not in BACKUP_MODES:
            raise ValidationFailed("Backup must be SEND_REST or CANCEL.")
    elif backup:
        raise ValidationFailed(f"{m.value} does not take a backup choice.")

    subs = {k: v for k, v in (substitutes or {}).items() if v}
    if m == MissingItemMode.SUBSTITUTE:
        missing = [s for s in skus if s not in subs]
        if missing:
            raise ValidationFailed(
                "SUBSTITUTE needs a named substitute product for every item.", details={"missing": missing}
            )
        same = [s for s in skus if subs.get(s) == s]
        if same:
            raise ValidationFailed("A substitute must be a different product.", details={"skus": same})
        extra = [k for k in subs if k not in skus]
        if extra:
            raise ValidationFailed("Substitute given for an item not in the cart.", details={"skus": extra})
    elif subs:
        raise ValidationFailed("Substitutes are only used with SUBSTITUTE.")
    return MissingItemPreference(m, b, subs)
