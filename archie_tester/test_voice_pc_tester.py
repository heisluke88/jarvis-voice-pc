"""Unit tests verifying standalone voice_pc_tester.py tools and declarations."""

from types import SimpleNamespace

import pytest

from voice_pc_tester import DesktopController, build_tool_declarations, dispatch_tool


@pytest.mark.asyncio
async def test_standalone_voice_pc_tester_tools() -> None:
    fake_client = SimpleNamespace(
        models=SimpleNamespace(
            generate_content=lambda **kwargs: SimpleNamespace(
                text='{"found": true, "x": 500, "y": 500, "label": "測試按鈕"}'
            )
        )
    )
    ctrl = DesktopController(simulate=True, genai_client=fake_client)

    assert (await dispatch_tool(ctrl, "type_text", {"text": "你好台灣", "press_enter": True}))["ok"] is True
    assert (await dispatch_tool(ctrl, "hotkey", {"shortcut": "複製"}))["keys"] == ["ctrl", "c"]
    assert (await dispatch_tool(ctrl, "scroll", {"direction": "往下", "amount": "一頁"}))["amount"] == 1400
    assert (await dispatch_tool(ctrl, "show_grid", {}))["ok"] is True
    assert (await dispatch_tool(ctrl, "show_grid", {"zoom_cell": "C4"}))["zoomed"] == "C4"
    assert (await dispatch_tool(ctrl, "click_grid", {"cell": "B2", "button": "右鍵"}))["cell"] == "B2"

    vis = await dispatch_tool(ctrl, "click_target", {"description": "正中間測試按鈕"})
    assert vis["ok"] is True
    assert vis["label"] == "測試按鈕"
    assert vis["pixel"] == [960, 540]

    # Verify all declared tools are NON_BLOCKING
    decls = build_tool_declarations()[0]["function_declarations"]
    assert len(decls) == 9
    assert all(d["behavior"] == "NON_BLOCKING" for d in decls)
