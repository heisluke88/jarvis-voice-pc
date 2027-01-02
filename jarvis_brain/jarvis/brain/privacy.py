"""Local PII redactor & reversible placeholder vault before sending text or tool results to Google.

Per Archi 1.6 specification (Section 三.2, 賈維斯接入單 #5, and Claude回覆 A6):
- Records stay strictly on the local PC.
- Any user text, saved history, memory summary, background context, OR tool output (window titles,
  clipboard, filenames, email lists, calendar events) sent to Google MUST strip:
  1. Phone numbers (電話) -> `[PHONE_1]`, `[PHONE_2]`, ...
  2. Physical addresses (地址, incl. road+section without city/number like 中山北路二段, 信義路五段7號) -> `[ADDR_1]`, ...
  3. Monetary amounts / prices / quotes (金額, incl. bare large amounts like 這間做 1250000) -> `[AMT_1]`, ...
  4. Client / person names (客戶姓名, incl. 王大明, 林先生那間, 小王, 老張) -> `[NAME_1]`, ...
- Local `PrivacyVault` maintains a bidirectional in-memory mapping (`token <-> raw`) so when the model
  refers to `[NAME_1]` or `[ADDR_1]` in a tool call, local tools resolve the real window title or file path seamlessly.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any, Iterable

# 1. Taiwan & international phone patterns (mobile 09xx, landline 02-xxxx, +886, ext)
_PHONE_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"(?:\+?886[-\s]?)?0?9\d{2}[-\s]?\d{3}[-\s]?\d{3}(?!\d)"),
    re.compile(r"\(?0[2-89]\)?[-\s]?\d{3,4}[-\s]?\d{4}(?:\s*(?:#|分機|ext\.?)\s*\d{1,5})?", re.IGNORECASE),
    re.compile(r"(?P<prefix>(?:電話|手機|聯絡電話|市話|傳真)\s*[：:為是]?\s*)(?P<val>[\d\-\(\)\s+#]{7,18})"),
]

# Common non-address road-like words to avoid false positives
_NON_ADDRESS_WORDS = frozenset(
    {
        "網路", "線路", "電路", "思路", "套路", "出路", "退路", "通路", "迴路", "短路", "斷路",
        "馬路", "道路", "山路", "水路", "鐵路", "公路", "半路", "順路", "迷路", "走路", "趕路",
        "逛街", "老街", "商店街", "華爾街", "撲街",
        "手段", "階段", "時段", "片段", "段落", "區段", "波段", "頻段", "身段", "地段", "後段", "前段",
    }
)

# 2. Taiwan street address patterns (full city+road, road+section, road+number, alley/lane)
_ADDRESS_PATTERNS: list[re.Pattern[str]] = [
    # Full county/city + district/road/section/number
    re.compile(
        r"(?:[臺台](?:北市|中市|南市|東縣|灣)|新北市|桃園市|高雄市|基隆市|新竹[市縣]|苗栗縣|彰化縣|南投縣|"
        r"雲林縣|嘉義[市縣]|屏東縣|宜蘭縣|花蓮縣|澎湖縣|金門縣|連江縣)"
        r"[\u4e00-\u9fff]{0,6}?(?:區|鄉|鎮|市)?"
        r"[\u4e00-\u9fff]{1,10}?(?:路|街|大道)"
        r"(?:[一二三四五六七八九十\d]+段)?"
        r"(?:[\d一二三四五六七八九十]+巷)?"
        r"(?:[\d一二三四五六七八九十]+弄)?"
        r"(?:[\d一二三四五六七八九十]+號(?:之\d+)?)?"
        r"(?:[\d一二三四五六七八九十]+樓(?:之\d+)?)?"
    ),
    # District + road/street + optional section/lane/number
    re.compile(
        r"(?<![\u4e00-\u9fff])[\u4e00-\u9fff]{1,4}(?:區|鄉|鎮|市)"
        r"[\u4e00-\u9fff]{1,8}(?:路|街|大道)"
        r"(?:[一二三四五六七八九十\d]+段)?"
        r"(?:[\d一二三四五六七八九十]+巷)?"
        r"(?:[\d一二三四五六七八九十]+弄)?"
        r"(?:[\d一二三四五六七八九十]+號(?:之\d+)?)?"
        r"(?:[\d一二三四五六七八九十]+樓(?:之\d+)?)?"
    ),
    # Road/Street/Boulevard + Section (+ optional lane/alley/number/floor), e.g. "中山北路二段", "信義路五段7號"
    re.compile(
        r"(?:(?<=[在到住去往從至：:\s，。、])|^)"
        r"(?P<addr>[\u4e00-\u9fff]{2,6}?(?:路|街|大道)"
        r"[一二三四五六七八九十\d]+段"
        r"(?:[\d一二三四五六七八九十]+巷)?"
        r"(?:[\d一二三四五六七八九十]+弄)?"
        r"(?:[\d一二三四五六七八九十]+號(?:之\d+)?)?"
        r"(?:[\d一二三四五六七八九十]+樓(?:之\d+)?)?)"
    ),
    # Road/Street/Boulevard (without section) + Lane/Alley/Number, e.g. "松仁路100號8樓", "民生東路25巷6號"
    re.compile(
        r"(?:(?<=[在到住去往從至：:\s，。、])|^)"
        r"(?P<addr>[\u4e00-\u9fff]{2,6}?(?:路|街|大道)"
        r"(?:[\d一二三四五六七八九十]+巷)?"
        r"(?:[\d一二三四五六七八九十]+弄)?"
        r"[\d一二三四五六七八九十]+號(?:之\d+)?"
        r"(?:[\d一二三四五六七八九十]+樓(?:之\d+)?)?)"
    ),
    # Fallback standalone Road + Section anywhere in sentence (e.g. "中山北路二段")
    re.compile(
        r"(?P<addr>(?:中山[南北]?|忠孝[東西]?|仁愛|信義|和平[東西]?|民權[東西]?|民族[東西]?|民生[東西]?|"
        r"南京[東西]?|長安[東西]?|八德|市民|羅斯福|敦化[南北]?|復興[南北]?|建國[南北]?|新生[南北]?|"
        r"松仁|松高|松壽|松智|基隆|內湖|成功|文心|臺灣大|台灣大|中正|中華|三多|四維|五福|七賢|九如|博愛|"
        r"光復[南北]?|延吉|安和|瑞光|承德|重慶[南北]?|延平[南北]?|林森[南北]?|金山[南北]?)"
        r"(?:路|街|大道)[一二三四五六七八九十\d]+段"
        r"(?:[\d一二三四五六七八九十]+巷)?"
        r"(?:[\d一二三四五六七八九十]+弄)?"
        r"(?:[\d一二三四五六七八九十]+號(?:之\d+)?)?"
        r"(?:[\d一二三四五六七八九十]+樓(?:之\d+)?)?)"
    ),
]

# 3. Monetary amounts, quotes, budgets (including bare large numbers like "這間做 1250000")
_AMOUNT_PATTERNS: list[re.Pattern[str]] = [
    # Currency symbol / prefix + number
    re.compile(
        r"(?:NT\$|US\$|NTD|USD|新台幣|新臺幣|台幣|臺幣|美金|人民幣|RMB|\$)\s*"
        r"[\d,]+(?:\.\d+)?\s*(?:億|萬|千|百|元|塊|圓|美金|美元)?",
        re.IGNORECASE,
    ),
    # Financial noun + number (keeping noun prefix readable, masking the value!)
    re.compile(
        r"(?P<prefix>(?:報價|總價|單價|金額|預算|訂金|尾款|貨款|工程款|費用|收費|售價|成本|匯款|轉帳|開價|成交價?|估價|款項)"
        r"(?:還差|差|約|大概|為|是|共|總共|做|收|開|[：:\s])*)"
        r"(?P<val>(?:[\d,]+(?:\.\d+)?|[一二三四五六七八九十百千萬億兩]+)\s*(?:億|萬|千|百)?\s*(?:元整|元|塊錢|塊|圓|萬|千|美金|台幣|臺幣)?)"
    ),
    # Transactional verb ("這間做 1250000", "報 85000", "收 120000", "算 65000") + >=4 digit number
    re.compile(
        r"(?P<prefix>(?:這間|那間|這個案子|全室|整間|總共|一共)?\s*(?:做|收|算|報|開|花|付|匯|轉)了?\s*)"
        r"(?P<val>\d[\d,]{3,}(?:\.\d+)?\s*(?:元|塊|圓|萬)?)"
    ),
    # Number + explicit money unit（後面接中文也算，例如「3000元的」「128萬元整」）
    re.compile(
        r"(?<![A-Za-z0-9])[\d,]+(?:\.\d+)?\s*(?:[億萬千百]\s*)?"
        r"(?:元整|元(?![素件旦宇氣老])|塊錢|塊(?![板磚木地玻磁石布肉夾]))"
        r"|(?<![A-Za-z0-9])[\d,]+(?:\.\d+)?\s*[萬億](?:[\d一二三四五六七八九]+千?)?(?!\s*[人次字公倍張則筆步里畫點個名戶隻])"
    ),
    # Chinese numeral + 萬/億
    re.compile(
        r"(?<![A-Za-z0-9])[一二三四五六七八九十兩百千]+(?:萬|億)[一二三四五六七八九十百千]*(?:元|塊)?"
    ),
    # Standalone large integer >= 5 digits (e.g. 1250000 in quotes/tables), excluding 8-digit YYYYMMDD dates
    re.compile(
        r"(?<![A-Za-z0-9_.\-/\[])(?!20\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?!\d))\d{5,9}(?![A-Za-z0-9_.\-/\]])"
    ),
]

# 證件、信箱、帳號（不管前後接什麼都遮）
_ID_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("MAIL", re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")),
    ("ID", re.compile(r"(?<![A-Za-z0-9])[A-Za-z][1289]\d{8}(?!\d)")),
    ("ID", re.compile(r"(?<=統編)[\s：:是為]*\d{8}(?!\d)|(?<=統一編號)[\s：:是為]*\d{8}(?!\d)")),
    ("ID", re.compile(r"(?<![\d\[_])\d{3,4}[- ]\d{2,6}[- ]\d{4,8}(?:[- ]\d{1,6})?(?![\d\]])")),
    ("ID", re.compile(r"(?<![\d\[_.])\d{11,16}(?![\d\].])")),
]

# Common Chinese surnames
_SURNAMES = (
    "陳林黃張李王吳劉蔡楊許鄭謝郭洪曾邱廖賴周徐蘇葉莊呂江何蕭羅高簡朱鍾施游詹沈彭胡余盧潘顏梁趙柯翁魏房孫戴范方宋鄧杜傅侯曹薛丁卓馬阮董唐"
)

# 較少見的姓，只在後面有稱呼時才認，免得誤遮一般用字
_TITLED_SURNAMES = _SURNAMES + "石龍白溫馮尤童姜柳連康莫鄒湯殷涂凃巫古歐藍駱符甘丘秦史雷黎賀向伍田饒"

# Stop-characters that indicate end of a given name when following "客戶王大明..."
_POST_NAME_STOP_CHARS = "電話手機地址住址說講要的在是與和跟及或來去給找問看買做報價單案場那這有沒已把被讓請"

# Common non-name words starting with 小/老/阿 + surname char
_NON_NICKNAME_WORDS = frozenset(
    {
        "小心", "小時", "小學", "小算", "小畫", "小寫", "小聲", "小姐", "小號", "小費", "小額", "小馬", "小牛",
        "老闆", "老師", "老婆", "老鼠", "老實", "老街", "老舊", "老人", "老大", "老高",
        "阿奇", "阿姨", "阿公", "阿嬤",
    }
)

_ROLE_NAME_RE = re.compile(
    r"(?P<role>客戶|業主|屋主|聯絡人|窗口|廠商|設計師|會計|包商|工班|收件人|寄件人|匯給|轉給|寄給|傳給|聯絡|通知|給)\s*[：:為是]?\s*"
    rf"(?P<name>[{_SURNAMES}][^{_POST_NAME_STOP_CHARS}\s，。、；;！？!?\d\[\]A-Za-z]{{1,2}})"
)

_FULLNAME_TITLE_RE = re.compile(
    rf"(?<![\u4e00-\u9fff])(?P<name>[{_SURNAMES}][\u4e00-\u9fff]{{1,2}}"
    r"(?:先生|小姐|女士|老闆|總監|經理|董事長|執行長|主任|師傅|建築師|設計師|會計師|律師|醫師))"
)

# Note: NO trailing (?![\u4e00-\u9fff]) so "林先生那間" matches "林先生" cleanly!
_SURNAME_TITLE_RE = re.compile(
    rf"(?P<name>[{_TITLED_SURNAMES}](?:先生|小姐|女士|太太|媽媽|爸爸|大哥|大姐|老師|醫師|律師|代書|設計師|老闆|總監|經理|董座|董事長|執行長|主任|師傅|建築師|總裁|"
    r"董(?!事)|總(?![是共計之會要算])|公館|宅(?![配急男女經])))"
)

_NICKNAME_RE = re.compile(
    rf"(?P<name>(?:小|老|阿)[{_SURNAMES}])"
)

# 「客戶姓名：張雅婷」
_LABELLED_NAME_RE = re.compile(
    r"(?P<role>(?:客戶|業主|屋主|聯絡人|收件人)?(?:姓名|名字|大名)\s*[：:為是叫]\s*)(?P<name>[\u4e00-\u9fff]{2,4})"
)

# 檔名、視窗標題裡獨立一段的名字，例如「案場_張雅婷_報價.xlsx」
_FILELIKE_RE = re.compile(r"(?:報價|案場|合約|請款|估價|追加|對帳|\.(?:xlsx?|xlsm|docx?|pdf|dwg|csv|jpe?g|png))", re.IGNORECASE)
_SEGMENT_NAME_RE = re.compile(
    rf"(?:(?<=[_\-\s（(\\/])|^)(?P<name>[{_SURNAMES}][\u4e00-\u9fff]{{1,2}})(?=[_\-\s）).\\/]|$)"
)
_NON_NAME_SEGMENTS = frozenset(
    {"高雄", "金山", "方案", "程式", "黃色", "葉片", "謝謝", "高級", "范本", "簡報", "簡易", "簡約", "施工", "施工圖",
     "江子翠", "周邊", "方向", "房間", "馬桶", "馬達", "宋體", "沈澱", "鍾表", "董事會", "余額", "許可證", "張數",
     "高度", "高櫃", "高低櫃", "洪水", "曹操", "蔡司", "梁柱", "盧森堡", "卓面", "阮囊", "簡介", "方格", "連絡"}
)

_TOKEN_RE = re.compile(r"\[(?:NAME|PHONE|ADDR|AMT|ID|MAIL)_\d+\]")


class PrivacyVault:
    """Thread-safe local reversible PII vault (`raw <-> [KIND_N]`).

    Ensures Google never sees phones, addresses, amounts, or client names—even in window titles,
    directory listings, clipboard contents, or emails—while local OS tools can still resolve `[NAME_1]`
    back to the real window title or filename on the boss's computer.
    """

    def __init__(
        self,
        custom_terms: Iterable[str] | None = None,
        sensitive_file: str | Path | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._raw_to_token: dict[str, str] = {}
        self._token_to_raw: dict[str, str] = {}
        self._counters: dict[str, int] = {"NAME": 0, "PHONE": 0, "ADDR": 0, "AMT": 0, "ID": 0, "MAIL": 0}
        self._custom_terms: list[str] = []
        self._sensitive_file: Path | None = Path(sensitive_file) if sensitive_file else None
        if custom_terms:
            self._custom_terms.extend(t.strip() for t in custom_terms if t and t.strip())
        self._reload_sensitive_file()

    def _reload_sensitive_file(self) -> None:
        if self._sensitive_file and self._sensitive_file.exists():
            try:
                for line in self._sensitive_file.read_text(encoding="utf-8").splitlines():
                    cleaned = line.strip()
                    if cleaned and not cleaned.startswith("#") and cleaned not in self._custom_terms:
                        self._custom_terms.append(cleaned)
            except OSError:
                pass
        self._custom_terms.sort(key=len, reverse=True)

    def add_custom_terms(self, terms: Iterable[str]) -> None:
        with self._lock:
            for t in terms:
                if t and t.strip() and t.strip() not in self._custom_terms:
                    self._custom_terms.append(t.strip())
            self._custom_terms.sort(key=len, reverse=True)

    def _get_or_mint(self, kind: str, raw_value: str) -> str:
        if not raw_value:
            return raw_value
        stripped = raw_value.strip()
        if not stripped:
            return raw_value
        if _TOKEN_RE.fullmatch(stripped):
            return raw_value
        lead_len = len(raw_value) - len(raw_value.lstrip())
        trail_len = len(raw_value) - len(raw_value.rstrip())
        lead = raw_value[:lead_len] if lead_len > 0 else ""
        trail = raw_value[len(raw_value) - trail_len :] if trail_len > 0 else ""
        with self._lock:
            existing = self._raw_to_token.get(stripped)
            if existing:
                return f"{lead}{existing}{trail}"
            self._counters[kind] = self._counters.get(kind, 0) + 1
            tok = f"[{kind}_{self._counters[kind]}]"
            self._raw_to_token[stripped] = tok
            self._token_to_raw[tok] = stripped
            return f"{lead}{tok}{trail}"

    def redact(self, text: str) -> str:
        """Replace PII in `text` with reversible `[KIND_N]` tokens."""
        if not text or not isinstance(text, str):
            return text
        self._reload_sensitive_file()
        out = text

        # 0. Custom local client/project terms + previously learned NAME/ADDR/PHONE entities
        with self._lock:
            terms = list(self._custom_terms)
            known_entities = sorted(
                (
                    (k, v)
                    for k, v in self._raw_to_token.items()
                    if len(k) >= 2 and not v.startswith("[AMT_")
                ),
                key=lambda kv: len(kv[0]),
                reverse=True,
            )
        for term in terms:
            if term and term in out:
                out = out.replace(term, self._get_or_mint("NAME", term))
        for raw_ent, tok in known_entities:
            if raw_ent in out:
                out = out.replace(raw_ent, tok)

        # 0b. 證件、信箱、帳號（電話格式的先讓給電話）
        out = _ID_PATTERNS[0][1].sub(lambda m: self._get_or_mint("MAIL", m.group(0)), out)
        for kind, pat in _ID_PATTERNS[1:3]:
            out = pat.sub(lambda m, _k=kind: self._get_or_mint(_k, m.group(0)), out)

        # 1. Phones (run before amounts so 0912345678 isn't caught as a bare 9-digit amount)
        out = _PHONE_PATTERNS[0].sub(lambda m: self._get_or_mint("PHONE", m.group(0)), out)
        out = _PHONE_PATTERNS[1].sub(lambda m: self._get_or_mint("PHONE", m.group(0)), out)
        out = _PHONE_PATTERNS[2].sub(
            lambda m: f"{m.group('prefix')}{self._get_or_mint('PHONE', m.group('val'))}",
            out,
        )

        for kind, pat in _ID_PATTERNS[3:]:
            out = pat.sub(lambda m, _k=kind: self._get_or_mint(_k, m.group(0)), out)

        # 2. Addresses (city+road, district+road, road+section, road+number)
        for idx, pat in enumerate(_ADDRESS_PATTERNS):
            def _addr_repl(m: re.Match[str], _has_group: bool = "addr" in pat.groupindex) -> str:
                candidate = m.group("addr") if _has_group else m.group(0)
                for bad in _NON_ADDRESS_WORDS:
                    if candidate == bad or candidate.startswith(bad):
                        return m.group(0)
                # Split leading context prefix like "工地在..." -> keep "工地在" + "[ADDR_1]"
                for sep in ("在", "到", "住", "去", "往", "從", "至"):
                    pos = candidate.find(sep)
                    if 0 <= pos <= 3 and (len(candidate) - pos - 1) >= 4:
                        return candidate[: pos + 1] + self._get_or_mint("ADDR", candidate[pos + 1 :])
                return self._get_or_mint("ADDR", candidate)

            out = pat.sub(_addr_repl, out)

        # 3. Monetary amounts
        out = _AMOUNT_PATTERNS[0].sub(lambda m: self._get_or_mint("AMT", m.group(0)), out)
        out = _AMOUNT_PATTERNS[1].sub(
            lambda m: (
                f"{m.group('prefix')}{self._get_or_mint('AMT', m.group('val'))}"
                if any(c.isdigit() or c in "一二三四五六七八九十百千萬億兩" for c in m.group("val"))
                else m.group(0)
            ),
            out,
        )
        out = _AMOUNT_PATTERNS[2].sub(
            lambda m: f"{m.group('prefix')}{self._get_or_mint('AMT', m.group('val'))}",
            out,
        )
        out = _AMOUNT_PATTERNS[3].sub(lambda m: self._get_or_mint("AMT", m.group(0)), out)
        out = _AMOUNT_PATTERNS[4].sub(lambda m: self._get_or_mint("AMT", m.group(0)), out)
        out = _AMOUNT_PATTERNS[5].sub(lambda m: self._get_or_mint("AMT", m.group(0)), out)

        # 4. Client & person names (Role+Name, FullName+Title, Surname+Title anywhere, Nickname 小王/老張)
        out = _LABELLED_NAME_RE.sub(
            lambda m: f"{m.group('role')}{self._get_or_mint('NAME', m.group('name'))}", out
        )
        out = _ROLE_NAME_RE.sub(
            lambda m: f"{m.group('role')}{self._get_or_mint('NAME', m.group('name'))}",
            out,
        )
        out = _FULLNAME_TITLE_RE.sub(lambda m: self._get_or_mint("NAME", m.group("name")), out)
        out = _SURNAME_TITLE_RE.sub(lambda m: self._get_or_mint("NAME", m.group("name")), out)

        def _nick_repl(m: re.Match[str]) -> str:
            cand = m.group("name")
            start = m.start()
            end = m.end()
            two_after = out[start : min(len(out), start + 2)]
            three_window = out[start : min(len(out), end + 1)]
            if cand in _NON_NICKNAME_WORDS or three_window in _NON_NICKNAME_WORDS or two_after in _NON_NICKNAME_WORDS:
                return cand
            return self._get_or_mint("NAME", cand)

        out = _NICKNAME_RE.sub(_nick_repl, out)
        if _FILELIKE_RE.search(out):
            out = _SEGMENT_NAME_RE.sub(
                lambda m: m.group("name")
                if m.group("name") in _NON_NAME_SEGMENTS
                else self._get_or_mint("NAME", m.group("name")),
                out,
            )
        return out

    def unmask(self, text: str) -> str:
        """Restore `[KIND_N]` tokens back to real local values for local OS/window/file execution."""
        if not text or not isinstance(text, str) or "[" not in text:
            return text
        with self._lock:
            if not self._token_to_raw:
                return text
            return _TOKEN_RE.sub(lambda m: self._token_to_raw.get(m.group(0), m.group(0)), text)

    def redact_data(self, obj: Any) -> Any:
        """Recursively scrub strings (and dict keys if needed) in tool results before sending to Google."""
        if isinstance(obj, str):
            return self.redact(obj)
        if isinstance(obj, dict):
            return {
                (self.redact(k) if isinstance(k, str) else k): self.redact_data(v)
                for k, v in obj.items()
            }
        if isinstance(obj, list):
            return [self.redact_data(x) for x in obj]
        if isinstance(obj, tuple):
            return tuple(self.redact_data(x) for x in obj)
        return obj

    def unmask_data(self, obj: Any) -> Any:
        """Recursively restore `[KIND_N]` placeholders in tool arguments received from Google."""
        if isinstance(obj, str):
            return self.unmask(obj)
        if isinstance(obj, dict):
            return {k: self.unmask_data(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.unmask_data(x) for x in obj]
        if isinstance(obj, tuple):
            return tuple(self.unmask_data(x) for x in obj)
        return obj


class PrivacyRedactor(PrivacyVault):
    """Backwards-compatible alias of PrivacyVault with reversible token redaction."""


DEFAULT_VAULT = PrivacyVault()
DEFAULT_REDACTOR = DEFAULT_VAULT


def redact_for_google(
    text: str,
    custom_file: str | Path | None = None,
    vault: PrivacyVault | None = None,
) -> str:
    """Scrub PII into `[KIND_N]` tokens using the shared or provided local vault."""
    target_vault = vault or DEFAULT_VAULT
    if custom_file:
        p = Path(custom_file)
        if p.exists():
            try:
                target_vault.add_custom_terms(
                    line.strip()
                    for line in p.read_text(encoding="utf-8").splitlines()
                    if line.strip() and not line.strip().startswith("#")
                )
            except OSError:
                pass
    return target_vault.redact(text)
