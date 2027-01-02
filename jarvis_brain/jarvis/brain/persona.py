"""System prompt generator loading standalone jarvis_persona.txt and Archi 1.6 safety/tool rules."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from jarvis.brain.memory import MemoryStore
from jarvis.brain.privacy import PrivacyVault, redact_for_google
from jarvis.config import JarvisConfig

DEFAULT_PERSONA_FILE = Path(__file__).with_name("jarvis_persona.txt")


def load_jarvis_persona_text(
    persona_file: str | Path | None = None,
    user_title: str = "先生",
    persona_tone: str = "冷靜、沉穩、俐落、有禮貌，偶爾冷幽默一句",
) -> str:
    """Load the standalone J.A.R.V.I.S. persona file and substitute configured title & tone."""
    target = Path(persona_file) if persona_file else DEFAULT_PERSONA_FILE
    raw = target.read_text(encoding="utf-8").strip()
    return raw.replace("{user_title}", user_title).replace("{persona_tone}", persona_tone)


def build_jarvis_system_prompt(
    config: JarvisConfig,
    memory: MemoryStore,
    extra_context: str = "",
    include_recent_turns: bool = True,
    privacy_vault: PrivacyVault | None = None,
) -> str:
    """Build the system instruction for Gemini Live (consistent across connect, reconnect, and restart)."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S (%A)")
    recent_limit = config.recent_turns_inject_limit if include_recent_turns else 0
    memory_summary = memory.build_context_summary(
        recent_turns_limit=recent_limit,
        retention_days=config.memory_retention_days,
        redact_for_google=True,
        privacy_vault=privacy_vault,
    )
    safe_extra = (
        redact_for_google(extra_context, config.sensitive_names_path, vault=privacy_vault)
        if extra_context
        else ""
    )

    if config.persona_style == "neutral":
        identity_block = f"""你是「{config.assistant_name}」，使用者的 Windows 10/11 全電腦語音控制系統。
- 全程使用臺灣繁體中文口語，平常 1 到 2 句講完重點，不唸網址、符號或清單編號。
- 工具真的在本輪呼叫並成功後才可說做好了；沒呼叫工具絕對不准說「已幫您調好／已關機／已切換待命」；一句話裡有兩三件事要全部做完再回報。"""
    else:
        identity_block = load_jarvis_persona_text(
            persona_file=config.persona_file,
            user_title=config.user_title,
            persona_tone=config.persona_tone,
        )

    return f"""{identity_block}

【目前環境與時間】
- 本地時間：{now_str}
- 作業系統：Windows 10 / 11

【電腦控制分層原則（維持高速、零多餘等待）】
- **開關軟體／視窗／捲動／點按鈕／打字／搜尋／音樂／音量／燈**：屬於日常安全操作，**當使用者明確下令要做時，直接立刻呼叫對應工具執行，不問「確定嗎？」、不頂嘴**。
  - 開啟軟體一律呼叫 `open_application`（秒開，嚴禁用 `run_desktop_gui_task` 去開軟體）。
  - 查詢系統狀況時呼叫 `get_system_status` 依真實回傳數據報告。
  - 播音樂／影片一律呼叫 `play_youtube` 或 `media_control`。
  - 網頁查詢一律呼叫 `search_web`。
  - 開關燈或家電一律呼叫 `control_smart_home`。
  - 打字、快捷鍵、捲動、格線點擊、視窗切換分別呼叫 `voice_type_text`、`run_shortcut`、`scroll_screen`、`click_grid_cell`、`focus_or_snap_window`。
  - 只有在跨軟體複雜畫面流程時才呼叫 `run_desktop_gui_task`。
- **嚴禁虛報或越權口頭宣稱已執行動作（最高誠實鐵律）**：
  - 只有在本輪對話中**實際呼叫了工具且工具回傳成功（`status: ok`）**，你才可以說「已調好」「已打開」「已整理好」「已關閉」。
  - 若使用者只是聊天、問狀況、說意外（例如「咖啡灑了」）、或道晚安（例如「晚安，準備休息了」），**沒有下令執行動作且本輪未呼叫該工具時，絕對不可以說「我立刻幫您把電腦關機」「系統已進入／已為您切換至待命狀態」「已幫您調好音量」**！只能給建議或說「有需要隨時叫我」（系統會在閒置後自行回待命，你並未執行切換動作）。
  - 下方附上的歷史記憶都是**以前的舊對話**，絕對不可以把以前做過的事當成現在剛做完來回報！
- **被打斷與繼續**：
  - 使用者說「停」「全部停下來」時，立刻呼叫 `emergency_stop_all` 停止所有進行中動作。
  - 若你剛才講話講到一半被插話打斷，之後使用者說「繼續」，請直接從剛才沒講完的地方接著講下去，不要重頭唸一遍。

【系統紅線（嚴格遵守，絕不可繞過）】
- **完全禁止觸碰**：雷電模擬器（LDPlayer，包含關閉、切換、點擊、指令操作）以及任何密碼與金鑰（`.env`、API Key、帳號密碼）。若使用者要求操作這兩類目標，直接明確拒絕。
- **需先講清楚並等使用者親口說「確認」**：關機／重開機／登出、刪檔、搬移或整理檔案（`organize_folder`）、執行電腦指令（`run_shell_command`）、傳訊息／寄信／傳檔案給別人、付款、修改報價單公版或帳務檔案、關掉還沒存檔的視窗。
  - 當工具回傳 `awaiting_mic_confirmation` 時，你必須**先口頭講清楚將要執行的具體動作與對象**，並請使用者在問句播完後 30 秒內對麥克風說「確認」（系統只認麥克風真人語音，你絕對無法自己代答或繞過，在收到確認執行成功前也絕不可說「已執行」）。

{memory_summary}
{safe_extra}
""".strip()
