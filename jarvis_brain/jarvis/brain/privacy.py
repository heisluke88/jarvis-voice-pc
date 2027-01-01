"""Local PII redactor before re-feeding stored memory or conversation logs to Google.

Per Archi 1.6 specification (Section 三.2 & 賈維斯接入單 #5):
- Records stay strictly on the local PC.
- Any saved history, memory summary, or background context re-fed to Google MUST first strip:
  1. Phone numbers (電話)
  2. Physical addresses (地址)
  3. Monetary amounts / prices / quotes (金額)
  4. Client / person names (客戶姓名)
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

# 1. Taiwan & international phone patterns (mobile 09xx, landline 02-xxxx, +886, ext)
_PHONE_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"(?:\+?886[-\s]?)?0?9\d{2}[-\s]?\d{3}[-\s]?\d{3}\b"),
    re.compile(r"\(?0[2-89]\)?[-\s]?\d{3,4}[-\s]?\d{4}(?:\s*(?:#|分機|ext\.?)\s*\d{1,5})?", re.IGNORECASE),
    re.compile(r"(?:電話|手機|聯絡電話|市話|傳真)\s*[：:為是]?\s*[\d\-\(\)\s+#]{7,18}"),
]

# 2. Taiwan street address patterns
_ADDRESS_PATTERNS: list[re.Pattern[str]] = [
    re.compile(
        r"(?:[臺台](?:北市|中市|南市|東縣)|新北市|桃園市|高雄市|基隆市|新竹[市縣]|苗栗縣|彰化縣|南投縣|"
        r"雲林縣|嘉義[市縣]|屏東縣|宜蘭縣|花蓮縣|澎湖縣|金門縣|連江縣)"
        r"[^\s，。、；;！？!?\n]{2,28}?(?:路|街|大道|段|巷|弄|號|樓|室)(?:[^\s，。、；;！？!?\n]{0,12}?(?:號|樓|之\d+|室))?"
    ),
    re.compile(
        r"[\u4e00-\u9fff]{1,6}(?:區|鄉|鎮|市)[\u4e00-\u9fff]{1,8}(?:路|街|大道)"
        r"(?:[一二三四五六七八九十\d]+段)?"
        r"(?:[\d]+巷)?(?:[\d]+弄)?[\d]+號(?:\d+樓|之\d+)?"
    ),
    re.compile(r"(?:地址|住址|工地位置|送貨到|寄到)\s*[：:在為是]\s*[^\s，。、；;\n]{5,30}"),
]

# 3. Monetary amounts, quotes, budgets (NT$, US$, $, 元, 塊, 萬, 億, 報價/金額/預算 + digits)
_AMOUNT_PATTERNS: list[re.Pattern[str]] = [
    re.compile(
        r"(?:NT\$|US\$|NTD|USD|新台幣|新臺幣|台幣|臺幣|美金|人民幣|RMB|\$)\s*"
        r"[\d,]+(?:\.\d+)?\s*(?:億|萬|千|百|元|塊|圓|美金|美元)?",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:報價|總價|單價|金額|預算|訂金|尾款|貨款|工程款|費用|收費|售價|成本|匯款|轉帳)\s*"
        r"(?:約|大概|為|是|共|總共|[：:])?\s*"
        r"[\d,一二三四五六七八九十百千萬億兩]+(?:\.\d+)?\s*(?:億|萬|千|百)?\s*(?:元|塊|圓|萬|千|美金|台幣|臺幣)?"
    ),
    re.compile(
        r"\b[\d,]+(?:\.\d+)?\s*(?:萬元|萬塊|億元|千塊|千元|元整|塊錢|元|塊)\b"
    ),
    re.compile(
        r"(?<![A-Za-z0-9])[一二三四五六七八九十兩百千]+(?:萬|億)[一二三四五六七八九十百千]*(?:元|塊)?"
    ),
]

# Common Chinese surnames for contextual client/contact name detection
_SURNAMES = (
    "陳林黃張李王吳劉蔡楊許鄭謝郭洪曾邱廖賴周徐蘇葉莊呂江何蕭羅高簡朱鍾施游詹沈彭胡余盧潘顏梁趙柯翁魏房孫戴范方宋鄧杜傅侯曹薛丁卓馬阮董唐"
)

# 4. Contextual client & person names (without clobbering "陳執行長" style pure title if configured, or masking full names)
_NAME_PATTERNS: list[re.Pattern[str]] = [
    # Prefix role + full name: e.g. "客戶王大明", "業主林小姐", "聯絡人張志豪", "廠商陳總"
    re.compile(
        r"(?P<role>客戶|業主|屋主|聯絡人|窗口|廠商|設計師|會計|包商|工班)\s*[：:為是]?\s*"
        rf"(?P<name>[{_SURNAMES}][\u4e00-\u9fff]{{1,3}})"
    ),
    # Surname + 1-2 given chars + honorific/title: e.g. "王大明先生", "林淑芬小姐"
    re.compile(
        rf"(?<![\u4e00-\u9fff])[{_SURNAMES}][\u4e00-\u9fff]{{1,2}}(?:先生|小姐|女士|老闆|總監|經理|董事長|執行長|主任|師傅|建築師|設計師|會計師|律師|醫師)"
    ),
    # Surname + honorific directly: e.g. "王先生", "林小姐", "陳總", "張經理", "李師傅"
    re.compile(
        rf"(?<![\u4e00-\u9fff])[{_SURNAMES}](?:先生|小姐|女士|總監|經理|老闆|董座|主任|師傅|總)(?![\u4e00-\u9fff])"
    ),
]


class PrivacyRedactor:
    """Scrubs phone numbers, addresses, monetary amounts, and client names before Google upload."""

    def __init__(
        self,
        custom_terms: Iterable[str] | None = None,
        sensitive_file: str | Path | None = None,
    ) -> None:
        self._custom_terms: list[str] = []
        if custom_terms:
            self._custom_terms.extend(t.strip() for t in custom_terms if t and t.strip())
        if sensitive_file:
            p = Path(sensitive_file)
            if p.exists():
                for line in p.read_text(encoding="utf-8").splitlines():
                    cleaned = line.strip()
                    if cleaned and not cleaned.startswith("#"):
                        self._custom_terms.append(cleaned)
        # Sort longest first so full names match before prefixes
        self._custom_terms.sort(key=len, reverse=True)

    def redact(self, text: str) -> str:
        """Return a sanitized copy of `text` safe to include in Google prompts/context."""
        if not text:
            return text
        out = text

        # 0. Custom local client/project sensitive terms list
        for term in self._custom_terms:
            if term in out:
                out = out.replace(term, "[姓名已隱去]")

        # 1. Phones (run before amounts so 09xx numbers aren't split)
        for pat in _PHONE_PATTERNS:
            out = pat.sub("[電話已隱去]", out)

        # 2. Addresses
        for pat in _ADDRESS_PATTERNS:
            out = pat.sub("[地址已隱去]", out)

        # 3. Monetary amounts
        for pat in _AMOUNT_PATTERNS:
            out = pat.sub("[金額已隱去]", out)

        # 4. Client / person names
        out = _NAME_PATTERNS[0].sub(lambda m: f"{m.group('role')}[姓名已隱去]", out)
        for pat in _NAME_PATTERNS[1:]:
            out = pat.sub("[姓名已隱去]", out)

        return out


DEFAULT_REDACTOR = PrivacyRedactor()


def redact_for_google(text: str, custom_file: str | Path | None = None) -> str:
    """Convenience helper to strip PII before sending saved context to Google."""
    if custom_file:
        return PrivacyRedactor(sensitive_file=custom_file).redact(text)
    return DEFAULT_REDACTOR.redact(text)
