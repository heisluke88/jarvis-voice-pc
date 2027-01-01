"""Unified tool registration and Gemini Live FunctionDeclaration builder (100% hands-free)."""

from __future__ import annotations

from typing import Any

from jarvis.brain.memory import MemoryStore
from jarvis.brain.router import TaskRouter
from jarvis.control.computer_use import ComputerUseAgent
from jarvis.control.hands_free import HandsFreeInputController
from jarvis.control.windows_sys import WindowsSystemController
from jarvis.services.calendar_mail import CalendarMailService
from jarvis.services.media import MediaController
from jarvis.services.smart_home import SmartHomeService


def register_all_tools(
    router: TaskRouter,
    *,
    memory: MemoryStore,
    windows_sys: WindowsSystemController,
    hands_free: HandsFreeInputController,
    computer_use: ComputerUseAgent,
    media: MediaController,
    calendar_mail: CalendarMailService,
    smart_home: SmartHomeService,
) -> None:
    """Wire all Jarvis capabilities into TaskRouter (marking slow tasks as background)."""
    # 1. Cognitive / memory / orchestration / hands-free approval & voice brake
    router.register_tool("get_current_time", windows_sys.get_current_time)
    router.register_tool("get_system_status", windows_sys.get_system_status)
    router.register_tool(
        "remember_fact",
        lambda key, content, category="preference", importance=3: memory.remember(
            key=key, content=content, category=category, importance=importance
        ).to_dict(),
    )
    router.register_tool(
        "recall_memory",
        lambda query="", category="", limit=8: [
            m.to_dict() for m in memory.recall(query=query, category=category or None, limit=limit)
        ],
    )
    router.register_tool(
        "forget_fact",
        lambda key="last": memory.forget_topic(key),
    )
    router.register_tool("list_habits", lambda limit=8: memory.get_top_habits(limit=limit))
    router.register_tool("list_background_tasks", router.list_tasks)
    router.register_tool("cancel_task", router.cancel_task)
    router.register_tool("set_progress_interval", router.set_progress_interval)
    router.register_tool("emergency_stop_all", router.emergency_stop_all)
    router.register_tool("resume_after_emergency_stop", router.resume_after_emergency_stop)
    router.register_tool("list_pending_approvals", router.guardrails.list_pending_approvals)
    router.register_tool("deny_pending_action", router.guardrails.deny_pending_approval)

    # 2. Hands-free direct voice keyboard & mouse replacement (instant!)
    router.register_tool("voice_type_text", hands_free.voice_type_text)
    router.register_tool("press_key_action", hands_free.press_key_action)
    router.register_tool("run_shortcut", hands_free.run_shortcut)
    router.register_tool("scroll_screen", hands_free.scroll_screen)
    router.register_tool("show_screen_grid", hands_free.show_screen_grid)
    router.register_tool("hide_screen_grid", hands_free.hide_screen_grid)
    router.register_tool("click_grid_cell", hands_free.click_grid_cell)
    router.register_tool("drag_grid_cells", hands_free.drag_grid_cells)
    router.register_tool("click_visual_target", hands_free.click_visual_target)

    # 3. Fast Windows system control
    router.register_tool("open_application", windows_sys.open_application)
    router.register_tool("play_youtube", windows_sys.play_youtube)
    router.register_tool("search_web", windows_sys.search_web)
    router.register_tool("list_windows", windows_sys.list_windows)
    router.register_tool("focus_or_snap_window", windows_sys.focus_or_snap_window)
    router.register_tool("close_window", windows_sys.close_window)
    router.register_tool("close_all_windows", windows_sys.close_all_windows)
    router.register_tool("set_volume", windows_sys.set_volume)
    router.register_tool("get_clipboard", windows_sys.get_clipboard)
    router.register_tool("set_clipboard", windows_sys.set_clipboard)
    router.register_tool("list_directory", windows_sys.list_directory)
    router.register_tool("organize_folder", windows_sys.organize_folder)
    router.register_tool("run_shell_command", windows_sys.run_shell_command, run_in_background=True)

    # 4. Full-screen multi-step visual GUI agent (background)
    router.register_tool("run_desktop_gui_task", computer_use.run_task, run_in_background=True)

    # 5. Everyday services (media, calendar/email, smart home)
    router.register_tool("media_control", media.media_control)
    router.register_tool("create_calendar_event", calendar_mail.create_event)
    router.register_tool("list_calendar_events", calendar_mail.list_events)
    router.register_tool("list_recent_emails", calendar_mail.list_recent_emails)
    router.register_tool("send_email", calendar_mail.send_email)
    router.register_tool("get_smart_home_state", smart_home.get_state)
    router.register_tool("control_smart_home", smart_home.call_service)


def build_jarvis_tool_declarations() -> list[dict[str, Any]]:
    """Return Gemini Live API tool declarations (all NON_BLOCKING for smooth voice dialogue)."""

    def _fn(
        name: str,
        description: str,
        properties: dict[str, Any] | None = None,
        required: list[str] | None = None,
    ) -> dict[str, Any]:
        decl: dict[str, Any] = {
            "name": name,
            "description": description,
            "behavior": "NON_BLOCKING",
            "parameters": {
                "type": "OBJECT",
                "properties": properties or {},
            },
        }
        if required:
            decl["parameters"]["required"] = required
        return decl

    declarations = [
        # --- Voice Keyboard & Mouse Direct Replacements ---
        _fn(
            "voice_type_text",
            "把使用者口述的文字（支援繁體中文與英文）直接打字輸入到目前游標焦點位置。",
            {
                "text": {"type": "STRING", "description": "要輸入的完整文字"},
                "press_enter": {"type": "BOOLEAN", "description": "輸入完是否順便按 Enter 送出"},
            },
            ["text"],
        ),
        _fn(
            "press_key_action",
            "按一下或連按指定單鍵（例如 enter, esc, backspace, tab, space, up, down, left, right, pageup, pagedown）。",
            {
                "key": {"type": "STRING", "description": "按鍵名稱"},
                "repeat": {"type": "INTEGER", "description": "重複次數（預設 1）"},
            },
            ["key"],
        ),
        _fn(
            "run_shortcut",
            "執行常用鍵盤快捷鍵（例如：複製、貼上、復原、重做、全選、存檔、搜尋、新分頁、關閉分頁、下一個分頁、上一頁、下一頁、重新整理、切換視窗、關閉視窗、回到桌面、截圖，或自訂組合鍵如 ctrl+shift+n）。",
            {"shortcut": {"type": "STRING", "description": "快捷鍵名稱或組合鍵"}},
            ["shortcut"],
        ),
        _fn(
            "scroll_screen",
            "上下左右捲動目前畫面（不需動滑鼠滾輪）。",
            {
                "direction": {"type": "STRING", "description": "方向：up / down / left / right（或 上/下/左/右）"},
                "amount": {"type": "STRING", "description": "幅度：small / medium / large / page（或 一點/中等/多一點/一頁）"},
            },
        ),
        _fn(
            "click_visual_target",
            "單步快速視覺點擊：拍一張螢幕截圖，直接找出使用者口頭描述的按鈕、圖示、連結或欄位並點擊（比多步 GUI 代理快得多）。",
            {
                "target_description": {"type": "STRING", "description": "描述要點擊的畫面目標，例如『右上角設定齒輪』或『LINE 傳送按鈕』"},
                "button": {"type": "STRING", "description": "click / double_click / right_click / hover（預設 click）"},
            },
            ["target_description"],
        ),
        _fn(
            "show_screen_grid",
            "在螢幕上疊加透明免焦點的 A1–F6 座標格線，讓使用者喊編號精準點任何位置；若填入 zoom_cell（例如 C4）則放大該格為更細的 A1–F6 子格線。",
            {"zoom_cell": {"type": "STRING", "description": "選填：要二次放大的格線編號，例如 C4"}},
        ),
        _fn("hide_screen_grid", "隱藏螢幕上的 A1–F6 透明座標格線。"),
        _fn(
            "click_grid_cell",
            "點擊、雙擊、右鍵或移動滑鼠到螢幕格線的指定編號（例如 C4）。",
            {
                "cell": {"type": "STRING", "description": "格線編號，例如 A1 到 F6"},
                "button": {"type": "STRING", "description": "click / double_click / right_click / hover"},
                "hide_after": {"type": "BOOLEAN", "description": "點完後是否自動隱藏格線（預設 true）"},
            },
            ["cell"],
        ),
        _fn(
            "drag_grid_cells",
            "免滑鼠拖曳：從起始格線編號拖曳到目標格線編號（例如從 A2 拖到 D5）。",
            {
                "start_cell": {"type": "STRING", "description": "起點格線編號"},
                "end_cell": {"type": "STRING", "description": "終點格線編號"},
                "hide_after": {"type": "BOOLEAN", "description": "拖完後是否隱藏格線（預設 true）"},
            },
            ["start_cell", "end_cell"],
        ),
        # --- Hands-Free Safety Cancellations & Voice Emergency Brake (Confirmation is mic-only, NOT an AI tool!) ---
        _fn(
            "deny_pending_action",
            "當使用者拒絕或說不要、取消待確認的高風險操作時呼叫。",
            {"approval_id": {"type": "STRING", "description": "選填：待確認項目編號"}},
        ),
        _fn("list_pending_approvals", "查詢目前等待老闆麥克風語音「確認」的高風險項目清單。"),
        _fn("emergency_stop_all", "純語音緊急煞車：當使用者說『停』『全部停下來』時立即中止所有進行中的背景與 GUI 任務。"),
        _fn("resume_after_emergency_stop", "解除停止鎖定，恢復接受新操作指令。"),
        # --- Cognitive / Memory / Orchestration ---
        _fn("get_current_time", "取得目前本地日期與時間。"),
        _fn("get_system_status", "查詢目前電腦作業系統、工作目錄與剩餘磁碟空間。"),
        _fn(
            "remember_fact",
            "當使用者說『記住……』時，將重要事項、偏好、常用路徑或工作設定永久存入長期記憶（若新說法與舊紀錄不同，自動覆蓋更新）。",
            {
                "key": {"type": "STRING", "description": "記憶主題鍵名"},
                "content": {"type": "STRING", "description": "要永久記住的完整內容"},
                "category": {"type": "STRING", "description": "preference, path, app, workflow, note"},
                "importance": {"type": "INTEGER", "description": "重要度 1-5"},
            },
            ["key", "content"],
        ),
        _fn(
            "recall_memory",
            "搜尋先前儲存的長期記憶與個人偏好。",
            {
                "query": {"type": "STRING", "description": "關鍵字（留空則回傳最新且重要的記憶）"},
                "category": {"type": "STRING", "description": "選填分類過濾"},
                "limit": {"type": "INTEGER", "description": "回傳筆數上限"},
            },
        ),
        _fn(
            "forget_fact",
            "當使用者說『忘掉……』或『把剛剛那個忘掉』時，從資料庫徹底刪除該記憶與相關對話紀錄。",
            {"key": {"type": "STRING", "description": "要忘掉的主題關鍵字；若指剛剛那一筆請填 last"}},
            ["key"],
        ),
        _fn("list_habits", "查詢系統統計出使用者最常執行的習慣操作。"),
        _fn(
            "list_background_tasks",
            "查詢目前背景執行的任務狀態與進度。",
            {"only_running": {"type": "BOOLEAN", "description": "是否只顯示執行中的任務"}},
        ),
        _fn(
            "cancel_task",
            "立即中止指定的背景任務。",
            {"task_id": {"type": "STRING", "description": "任務 ID"}},
            ["task_id"],
        ),
        _fn(
            "set_progress_interval",
            "設定背景任務定期語音回報秒數（0 代表安靜模式）。",
            {"seconds": {"type": "INTEGER", "description": "回報間隔秒數"}},
            ["seconds"],
        ),
        # --- Windows System & Multi-Step GUI ---
        _fn(
            "open_application",
            "0.5 秒內直接啟動任何 Windows 程式、開始選單軟體、Store 應用、資料夾或網址（Chrome、LINE、Word、Excel、Steam、Spotify、記事本、遊戲等）。開程式一律優先用這個，不要用截圖點擊。",
            {
                "app_name": {"type": "STRING", "description": "應用程式名稱、完整路徑或網址"},
                "target": {"type": "STRING", "description": "選填：要開啟的檔案路徑或網址"},
            },
            ["app_name"],
        ),
        _fn(
            "play_youtube",
            "1 秒內直接搜尋並開啟 YouTube 播放指定歌曲、歌手、新聞或影片（零截圖、免點滑鼠）。使用者要求播歌或看 YouTube 一律用這個！",
            {
                "query": {"type": "STRING", "description": "要播放的歌名、歌手或影片關鍵字，例如：周杰倫 晴天"},
            },
            ["query"],
        ),
        _fn(
            "search_web",
            "0.3 秒內直接開啟瀏覽器搜尋 Google、YouTube、維基百科、Google 地圖、蝦皮、PChome 或 GitHub。",
            {
                "query": {"type": "STRING", "description": "搜尋關鍵字或完整網址"},
                "site": {"type": "STRING", "description": "google, youtube, wikipedia, maps, shopee, pchome, github（預設 google）"},
            },
            ["query"],
        ),
        _fn("list_windows", "列出目前 Windows 桌面上所有開啟的視窗標題。"),
        _fn(
            "focus_or_snap_window",
            "切換、最大化、最小化或左右貼齊指定視窗（嚴禁用於雷電模擬器）。",
            {
                "title_keyword": {"type": "STRING", "description": "視窗標題關鍵字"},
                "layout": {"type": "STRING", "description": "focus, maximize, minimize, left, right"},
            },
            ["title_keyword"],
        ),
        _fn(
            "close_window",
            "正常關閉（WM_CLOSE）指定視窗或目前視窗；若該視窗未存檔會先回報等待老闆說「確認」。",
            {
                "window_title": {"type": "STRING", "description": "選填：要關閉的視窗標題關鍵字"},
            },
        ),
        _fn(
            "close_all_windows",
            "正常關閉所有一般視窗（自動跳過雷電模擬器，若有未存檔視窗會保留並一次彙整詢問老闆確認）。",
        ),
        _fn(
            "set_volume",
            "調整 Windows 主音量（0 到 100）或靜音。",
            {
                "level": {"type": "INTEGER", "description": "音量百分比 0-100"},
                "mute": {"type": "BOOLEAN", "description": "是否靜音"},
            },
        ),
        _fn(
            "media_control",
            "控制目前播放中的音樂或影片（play_pause, next, previous, stop）。",
            {"action": {"type": "STRING", "description": "play_pause, next, previous, stop"}},
            ["action"],
        ),
        _fn("get_clipboard", "讀取目前 Windows 剪貼簿文字。"),
        _fn(
            "set_clipboard",
            "將文字複製到 Windows 剪貼簿。",
            {"text": {"type": "STRING", "description": "要寫入剪貼簿的內容"}},
            ["text"],
        ),
        _fn(
            "list_directory",
            "列出指定資料夾內的檔案與子資料夾。",
            {"path": {"type": "STRING", "description": "資料夾路徑"}},
            ["path"],
        ),
        _fn(
            "organize_folder",
            "依副檔名自動整理資料夾內的散落檔案。",
            {
                "folder": {"type": "STRING", "description": "目標資料夾路徑"},
                "dry_run": {"type": "BOOLEAN", "description": "true 表示僅預覽不移動"},
            },
            ["folder"],
        ),
        _fn(
            "run_shell_command",
            "在背景執行 PowerShell / 終端機指令（高風險指令會觸發安全授權）。",
            {
                "command": {"type": "STRING", "description": "要執行的指令"},
                "cwd": {"type": "STRING", "description": "選填工作目錄"},
            },
            ["command"],
        ),
        _fn(
            "run_desktop_gui_task",
            "啟動 Gemini Computer Use 多步視覺代理，僅限已開啟軟體內需要連續看畫面點擊多個步驟的複雜任務。開程式、播 YouTube、網頁搜尋請改用 open_application / play_youtube / search_web。",
            {
                "goal": {"type": "STRING", "description": "具體描述要在桌面上完成的操作目標"},
                "max_steps": {"type": "INTEGER", "description": "選填最大步數"},
            },
            ["goal"],
        ),
        # --- Everyday Services ---
        _fn(
            "create_calendar_event",
            "新增一筆行事曆行程或提醒。",
            {
                "title": {"type": "STRING", "description": "行程標題"},
                "start_time": {"type": "STRING", "description": "開始時間"},
                "notes": {"type": "STRING", "description": "選填備註"},
            },
            ["title", "start_time"],
        ),
        _fn(
            "list_calendar_events",
            "查看即將到來的行事曆行程。",
            {"limit": {"type": "INTEGER", "description": "顯示筆數"}},
        ),
        _fn(
            "list_recent_emails",
            "查看最近的 Email 主旨與摘要。",
            {"max_results": {"type": "INTEGER", "description": "讀取封數"}},
        ),
        _fn(
            "send_email",
            "寄出 Email（高風險動作，須經安全授權後才會寄送）。",
            {
                "to": {"type": "STRING", "description": "收件人 Email"},
                "subject": {"type": "STRING", "description": "主旨"},
                "body": {"type": "STRING", "description": "內文"},
            },
            ["to", "subject", "body"],
        ),
        _fn(
            "get_smart_home_state",
            "查詢 Home Assistant 智慧家電狀態。",
            {"entity_id": {"type": "STRING", "description": "例如 light.living_room"}},
            ["entity_id"],
        ),
        _fn(
            "control_smart_home",
            "控制 Home Assistant 智慧家電（開關燈、冷氣、場景）。",
            {
                "domain": {"type": "STRING", "description": "light, switch, climate, scene"},
                "service": {"type": "STRING", "description": "turn_on, turn_off, set_temperature"},
                "entity_id": {"type": "STRING", "description": "裝置 entity_id"},
            },
            ["domain", "service", "entity_id"],
        ),
    ]

    return [{"function_declarations": declarations}]
