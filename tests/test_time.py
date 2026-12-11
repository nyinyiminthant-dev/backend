import json
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.agents.tools.execution import ToolExecutionManager
from app.agents.tools.registry import ToolRegistry
from app.agents.tools.time_tools import GetCurrentTimeInput
from app.core.config import Settings


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("arguments", "expected_timezone"),
    [({}, "Asia/Yangon"), ({"timezone": "Europe/London"}, "Europe/London")],
)
async def test_current_time_tool_uses_default_or_requested_timezone(
    arguments: dict[str, str],
    expected_timezone: str,
) -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    manager = ToolExecutionManager(
        Settings(default_timezone="Asia/Yangon"),
        ToolRegistry(),
    )

    async with session_factory() as session:
        result = await manager.execute(
            name="get_current_time",
            arguments_json=json.dumps(arguments),
            user_id=uuid4(),
            conversation_id=uuid4(),
            session=session,
        )

    assert result["ok"] is True
    clock_result = result["result"]
    assert isinstance(clock_result, dict)
    current = datetime.fromisoformat(clock_result["datetime"])
    assert clock_result["timezone"] == expected_timezone
    assert clock_result["date"] == current.date().isoformat()
    assert clock_result["time"] == current.strftime("%H:%M:%S")
    assert current.utcoffset() is not None
    if expected_timezone == "Asia/Yangon":
        assert current.utcoffset() == timedelta(hours=6, minutes=30)
        assert clock_result["utc_offset"] == "+0630"

    await engine.dispose()


def test_current_time_tool_rejects_invalid_timezone() -> None:
    with pytest.raises(ValidationError):
        GetCurrentTimeInput.model_validate({"timezone": "Not/A_Timezone"})
