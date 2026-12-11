from datetime import UTC, datetime
from http import HTTPStatus
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException


def get_current_time(timezone_name: str) -> dict[str, str]:
    try:
        timezone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise HTTPException(
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            detail="The requested timezone is not available.",
        ) from exc

    current = datetime.now(UTC).astimezone(timezone)
    return {
        "date": current.date().isoformat(),
        "time": current.strftime("%H:%M:%S"),
        "datetime": current.isoformat(timespec="seconds"),
        "timezone": timezone.key,
        "utc_offset": current.strftime("%z"),
    }
