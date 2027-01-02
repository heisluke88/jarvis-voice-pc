"""「確認」之後真的要做、只做一次；看不出安不安全的送出要先問，日常不多問。"""

import asyncio
from pathlib import Path
from types import SimpleNamespace as N

import pytest

from jarvis.brain.guardrails import GuardrailEngine, RiskLevel
from jarvis.brain.router import TaskRouter
from jarvis.config import JarvisConfig
from jarvis.control.computer_use import ComputerUseAgent
from jarvis.control.desktop_driver import MockDesktopDriver
from jarvis.control.hands_free import HandsFreeInputController


class _Overlay:
    def __getattr__(self, _name):
        return lambda *a, **k: None


def _call(name, **args):
    return N(candidates=[N(content=N(role="model", parts=[N(function_call=N(name=name, args=args), text=None)]))])


def _done():
    return N(candidates=[N(content=N(role="model", parts=[N(function_call=None, text="完成")]))])


class _Client:
    def __init__(self, outs):
        self.outs, self.models, self.calls = list(outs), self, 0

    def generate_content(self, **_k):
        self.calls += 1
        return self.outs.pop(0)


def _setup(tmp_path: Path, title: str, proc: str, outs):
    win = {"title": title, "process_name": proc, "hwnd": 7}
    g = GuardrailEngine(tmp_path / "g.db", active_window_provider=lambda: win, window_enumerator=lambda: [win])
    cfg = JarvisConfig(data_dir=tmp_path, gui_step_delay_seconds=0.0)
    d, c, r = MockDesktopDriver(), _Client(outs), TaskRouter(g)
    h = HandsFreeInputController(cfg, d, overlay=_Overlay(), genai_client=c, guardrails=g)
    r.register_tool("click_visual_target", h.click_visual_target)
    r.register_tool("run_desktop_gui_task", ComputerUseAgent(cfg, d, g, genai_client=c).run_task, run_in_background=True)
    return g, r, d, c, win


async def _confirm(g, r, approval_id):
    g.mark_prompt_spoken(approval_id)
    await asyncio.sleep(0.002)
    res = await r.execute_confirmed_by_mic(g.minter.mint_from_mic_audio("確認"), approval_id)
    await asyncio.sleep(0.15)
    return res


@pytest.mark.asyncio
async def test_click_runs_exactly_once_after_confirm(tmp_path):
    g, r, d, _, _ = _setup(tmp_path, "LINE", "LINE.exe", [N(text='{"found":true,"x":5,"y":5,"label":"傳送鈕"}')] * 3)
    ask = await r.execute("click_visual_target", {"target_description": "傳送"})
    assert ask["status"] == "awaiting_mic_confirmation" and d.executed_actions == []
    assert (await _confirm(g, r, ask["approval_id"]))["status"] == "ok"
    assert len(d.executed_actions) == 1 and not g.has_pending_approval()
    # 下一次要重新問
    assert (await r.execute("click_visual_target", {"target_description": "傳送"}))["status"] == "awaiting_mic_confirmation"
    assert len(d.executed_actions) == 1


@pytest.mark.asyncio
async def test_click_asks_again_when_found_button_is_riskier(tmp_path):
    g, r, d, _, _ = _setup(tmp_path, "文件 - 檔案總管", "explorer.exe", [N(text='{"found":true,"x":5,"y":5,"label":"刪除"}')] * 3)
    ask = await r.execute("click_visual_target", {"target_description": "上面那個"})
    again = await _confirm(g, r, ask["approval_id"])
    assert again["status"] == "awaiting_mic_confirmation" and d.executed_actions == []
    assert (await _confirm(g, r, again["approval_id"]))["status"] == "ok"
    assert len(d.executed_actions) == 1


@pytest.mark.asyncio
async def test_gui_task_goal_and_middle_step_confirm_then_continue(tmp_path):
    outs = [_call("scroll", direction="down"), _call("click", x=1, y=1, intent="點擊刪除"), _call("scroll", direction="up"), _done()]
    g, r, d, c, _ = _setup(tmp_path, "文件 - 檔案總管", "explorer.exe", outs)
    ask = await r.execute("run_desktop_gui_task", {"goal": "整理桌面"})
    await _confirm(g, r, ask["approval_id"])
    assert [a for a, _ in d.executed_actions] == ["scroll"]
    assert not r.successful_tool_history  # 還沒做完不可以記成做好了
    pend = g.list_pending_approvals()
    assert len(pend) == 1 and pend[0]["tool_name"] == "computer_use.click"
    await _confirm(g, r, pend[0]["approval_id"])
    assert [a for a, _ in d.executed_actions] == ["scroll", "click", "scroll"]
    assert c.calls == 4 and not g.has_pending_approval()


@pytest.mark.asyncio
async def test_confirm_stops_when_window_changed(tmp_path):
    g, r, d, _, win = _setup(tmp_path, "LINE", "LINE.exe", [N(text='{"found":true,"x":5,"y":5,"label":"傳送"}')])
    ask = await r.execute("click_visual_target", {"target_description": "傳送"})
    win.update(title="雷電模擬器", process_name="dnplayer.exe", hwnd=9)
    assert (await _confirm(g, r, ask["approval_id"]))["status"] == "aborted_window_changed"
    assert d.executed_actions == []


ASK = [
    ("voice_type_text", {"text": "x", "press_enter": True}, "搜尋", "SearchHost.exe"),
    ("voice_type_text", {"text": "x", "press_enter": True}, "報表 - 檔案總管", "explorer.exe"),
    ("voice_type_text", {"text": "x", "press_enter": True}, "proj - Visual Studio Code", "Code.exe"),
    ("voice_type_text", {"text": "x", "press_enter": True}, "不認識的網站 - Google Chrome", "chrome.exe"),
    ("press_key_action", {"key": "ctrl+enter"}, "Facebook - Google Chrome", "chrome.exe"),
    ("run_shortcut", {"shortcut": "tab enter"}, "LINE", "LINE.exe"),
    ("press_key_action", {"key": "delete"}, "工作管理員", "Taskmgr.exe"),
]
GO = [
    ("voice_type_text", {"text": "木作", "press_enter": True}, "Google - Google Chrome", "chrome.exe"),
    ("press_key_action", {"key": "space"}, "YouTube - Google Chrome", "chrome.exe"),
    ("voice_type_text", {"text": "明天到"}, "LINE", "LINE.exe"),
    ("press_key_action", {"key": "down"}, "文件 - 檔案總管", "explorer.exe"),
    ("run_shortcut", {"shortcut": "回到桌面"}, "文件 - 檔案總管", "explorer.exe"),
]


@pytest.mark.parametrize("case,want", [(c, RiskLevel.CONFIRM_REQUIRED) for c in ASK] + [(c, RiskLevel.AUTO_ALLOW) for c in GO])
def test_submit_default_ask(tmp_path, case, want):
    tool, args, title, proc = case
    g = GuardrailEngine(tmp_path / "s.db", active_window_provider=lambda: {"title": title, "process_name": proc})
    assert g.assess_risk(tool, args)[0] == want
