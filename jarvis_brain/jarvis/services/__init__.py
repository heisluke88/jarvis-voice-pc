"""Pluggable everyday services: media control, calendar/email, smart home, and tool registry."""

from jarvis.services.calendar_mail import CalendarMailService
from jarvis.services.media import MediaController
from jarvis.services.registry import build_jarvis_tool_declarations, register_all_tools
from jarvis.services.smart_home import SmartHomeService

__all__ = [
    "CalendarMailService",
    "MediaController",
    "SmartHomeService",
    "build_jarvis_tool_declarations",
    "register_all_tools",
]
