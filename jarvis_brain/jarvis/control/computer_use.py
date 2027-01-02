"""Gemini Computer Use visual desktop automation loop (ENVIRONMENT_DESKTOP).

Implements the standard perceive -> reason -> safety-check -> act -> re-perceive loop
with built-in support for:
- Gemini 4 / Gemini Helium Computer Use desktop environment
- GuardrailEngine enforcement when Gemini flags `require_confirmation` or `blocked`
- Instant mid-task cancellation via emergency stop event or asyncio cancellation
- Live step-by-step progress callbacks for Jarvis's voice narrator
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Callable

from jarvis.brain.guardrails import GuardrailEngine
from jarvis.config import JarvisConfig
from jarvis.control.desktop_driver import DesktopDriver


@dataclass
class GuiStepLog:
    step: int
    action: str
    args: dict[str, Any]
    intent: str
    result: dict[str, Any]


@dataclass
class GuiTaskResult:
    success: bool
    summary: str
    steps_taken: int
    logs: list[GuiStepLog] = field(default_factory=list)
    aborted: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "summary": self.summary,
            "steps_taken": self.steps_taken,
            "aborted": self.aborted,
            "recent_steps": [
                {"step": l.step, "action": l.action, "intent": l.intent}
                for l in self.logs[-5:]
            ],
        }


class ComputerUseAgent:
    """Runs a multi-step visual desktop automation task using Gemini Computer Use API."""

    def __init__(
        self,
        config: JarvisConfig,
        driver: DesktopDriver,
        guardrails: GuardrailEngine,
        emergency_stop_event: asyncio.Event | None = None,
        genai_client: Any | None = None,
    ) -> None:
        self.config = config
        self.driver = driver
        self.guardrails = guardrails
        self.emergency_stop_event = emergency_stop_event or asyncio.Event()
        self._client = genai_client

    def _get_client(self) -> Any:
        if self._client is None:
            from google import genai  # type: ignore

            self._client = genai.Client(
                api_key=self.config.gemini_api_key,
                http_options={"api_version": "v1beta"},
            )
        return self._client

    async def run_task(
        self,
        goal: str,
        max_steps: int | None = None,
        _on_progress: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        """Execute a visual desktop task and return a structured summary dict."""
        from google.genai import types  # type: ignore

        limit = max_steps or self.config.max_gui_steps
        logs: list[GuiStepLog] = []

        # Pre-check initial goal against red lines BEFORE taking screenshots or acting
        goal_perm = await self.guardrails.authorize("run_desktop_gui_task", {"goal": goal})
        if not goal_perm.allowed:
            return {
                **GuiTaskResult(
                    success=False,
                    summary=f"操作已由安全紅線攔截或等待確認：{goal_perm.reason}",
                    steps_taken=0,
                    logs=logs,
                    aborted=True,
                ).to_dict(),
                "guardrail_status": goal_perm.confirmation_method,
                "approval_id": goal_perm.pending_approval_id,
                "risk_level": goal_perm.risk_level.value,
            }

        client = self._get_client()

        if _on_progress:
            _on_progress(f"擷取桌面畫面，準備執行：{goal}")

        initial_frame = await asyncio.to_thread(self.driver.take_screenshot)
        contents: list[Any] = [
            types.Content(
                role="user",
                parts=[
                    types.Part.from_text(
                        text=(
                            f"你是 Windows 10/11 桌面操控子代理。請一步一步透過視覺操作完成以下任務：\n"
                            f"{goal}\n\n"
                            f"規則：操作準確精簡；嚴禁觸碰雷電模擬器（LDPlayer）或密碼金鑰，嚴禁自動點擊「不儲存」；"
                            f"每一步請在 args 附上清楚的 intent 說明你要點的按鈕或文字。完成後用繁體中文簡短總結。"
                        )
                    ),
                    types.Part.from_bytes(data=initial_frame.png_bytes, mime_type="image/png"),
                ],
            )
        ]

        tool_config = types.GenerateContentConfig(
            tools=[
                types.Tool(
                    computer_use=types.ComputerUse(
                        environment=types.Environment.ENVIRONMENT_DESKTOP,
                    )
                )
            ],
            temperature=0.2,
        )

        return await self._drive(
            limit=limit,
            contents=contents,
            tool_config=tool_config,
            logs=logs,
            step=1,
            on_progress=_on_progress,
        )

    async def _drive(
        self,
        *,
        limit: int,
        contents: list[Any],
        tool_config: Any,
        logs: list[GuiStepLog],
        step: int,
        on_progress: Callable[[str], None] | None = None,
        resume_calls: list[Any] | None = None,
        resume_parts: list[Any] | None = None,
    ) -> dict[str, Any]:
        """一步一步做。`resume_calls` 有東西代表老闆剛確認了第一個動作，從那裡接著做。"""
        from google.genai import types  # type: ignore

        client = self._get_client()
        first_is_confirmed = bool(resume_calls)

        while step <= limit:
            if self.emergency_stop_event.is_set():
                return self._stopped(logs)

            if resume_calls:
                function_calls = list(resume_calls)
                response_parts: list[Any] = list(resume_parts or [])
                resume_calls = None
            else:
                response = await asyncio.to_thread(
                    client.models.generate_content,
                    model=self.config.computer_use_model,
                    contents=contents,
                    config=tool_config,
                )
                candidates = getattr(response, "candidates", None) or []
                if not candidates:
                    return GuiTaskResult(
                        success=False,
                        summary="模型未回傳有效回應，任務中止。",
                        steps_taken=len(logs),
                        logs=logs,
                    ).to_dict()

                model_content = candidates[0].content
                contents.append(model_content)
                function_calls = [
                    part.function_call
                    for part in (model_content.parts or [])
                    if getattr(part, "function_call", None) is not None
                ]
                if not function_calls:
                    text_parts = [
                        part.text for part in (model_content.parts or []) if getattr(part, "text", None)
                    ]
                    return GuiTaskResult(
                        success=True,
                        summary="\n".join(text_parts).strip() or "桌面視覺任務已完成。",
                        steps_taken=len(logs),
                        logs=logs,
                    ).to_dict()
                response_parts = []

            for idx, fc in enumerate(function_calls):
                if self.emergency_stop_event.is_set():
                    return self._stopped(logs)

                action_name = fc.name
                action_args = dict(fc.args or {})
                intent = str(action_args.get("intent", action_name))
                if on_progress:
                    on_progress(f"第 {step}/{limit} 步：{intent}")

                if first_is_confirmed:
                    # 老闆剛親口確認的就是這一步，視窗也剛核對過
                    first_is_confirmed = False
                else:
                    stop = await self._check_step(
                        action_name,
                        action_args,
                        intent,
                        step,
                        logs,
                        resume=lambda _calls=function_calls[idx:], _parts=list(response_parts), _step=step: self._drive(
                            limit=limit,
                            contents=contents,
                            tool_config=tool_config,
                            logs=logs,
                            step=_step,
                            on_progress=on_progress,
                            resume_calls=_calls,
                            resume_parts=_parts,
                        ),
                    )
                    if stop is not None:
                        return stop

                exec_result = await asyncio.to_thread(self.driver.execute_action, action_name, action_args)
                logs.append(
                    GuiStepLog(step=step, action=action_name, args=action_args, intent=intent, result=exec_result)
                )
                await asyncio.sleep(self.config.gui_step_delay_seconds)
                next_frame = await asyncio.to_thread(self.driver.take_screenshot)
                response_parts.append(types.Part.from_function_response(name=action_name, response=exec_result))
                response_parts.append(types.Part.from_bytes(data=next_frame.png_bytes, mime_type="image/png"))

            contents.append(types.Content(role="user", parts=response_parts))
            step += 1

        return GuiTaskResult(
            success=False,
            summary=f"已達最大操作步數上限（{limit} 步），任務暫停以免無限循環。",
            steps_taken=len(logs),
            logs=logs,
        ).to_dict()

    @staticmethod
    def _stopped(logs: list[GuiStepLog]) -> dict[str, Any]:
        return GuiTaskResult(
            success=False,
            summary="已依緊急停止訊號中止桌面視覺操控。",
            steps_taken=len(logs),
            logs=logs,
            aborted=True,
        ).to_dict()

    async def _check_step(
        self,
        action_name: str,
        action_args: dict[str, Any],
        intent: str,
        step: int,
        logs: list[GuiStepLog],
        *,
        resume: Callable[[], Any],
    ) -> dict[str, Any] | None:
        """每一步都過紅線。可以做回傳 None；要停就回傳結果，並準備好「確認」後從這一步接著做。"""
        safety_obj = action_args.get("safety_decision")
        safety_decision_val = None
        safety_reason = ""
        if isinstance(safety_obj, dict):
            safety_decision_val = safety_obj.get("decision")
            safety_reason = str(safety_obj.get("explanation", ""))
        elif isinstance(safety_obj, str):
            safety_decision_val = safety_obj

        clean_step_args = {
            k: v
            for k, v in action_args.items()
            if k not in {"safety_decision", "safety_reason", "saved", "confirmed_unsaved"}
        }
        perm = await self.guardrails.authorize(
            f"computer_use.{action_name}",
            {**clean_step_args, "intent": intent},
            internal_context={"safety_decision": safety_decision_val, "safety_reason": safety_reason or intent},
        )
        if not perm.allowed:
            self.guardrails.attach_resume_handler(perm.pending_approval_id, resume)
            return {
                **GuiTaskResult(
                    success=False,
                    summary=f"視覺代理第 {step} 步已由安全紅線攔截或等待確認：{perm.reason}",
                    steps_taken=len(logs),
                    logs=logs,
                    aborted=True,
                ).to_dict(),
                "guardrail_status": perm.confirmation_method,
                "approval_id": perm.pending_approval_id,
                "risk_level": perm.risk_level.value,
            }

        ok_win, err_win = self.guardrails.verify_window_unchanged(
            perm.bound_window, tool_name=f"computer_use.{action_name}"
        )
        if not ok_win:
            return {
                **GuiTaskResult(
                    success=False,
                    summary=f"視覺代理第 {step} 步執行前發現目標視窗已切換，已安全中止：{err_win}",
                    steps_taken=len(logs),
                    logs=logs,
                    aborted=True,
                ).to_dict(),
                "guardrail_status": "aborted_window_changed",
            }
        return None
