"""送 Google 之前要遮掉的東西，和不可以誤遮的日常用字。全部是假資料。"""

import pytest

from jarvis.brain.privacy import PrivacyVault

LEAK = [
    ("陳太太那間", "陳太太"), ("林董說要改", "林董"), ("白小姐來電", "白小姐"), ("王宅 木作報價.xlsx", "王宅"),
    ("128萬元整", "128"), ("這個3000元的門", "3000"), ("大概 85.6 萬左右", "85.6"), ("test.user@example.com", "example"),
    ("身分證 A123456789", "A123456789"), ("統編 12345678", "12345678"), ("帳號 012-345678-901234", "345678"),
    ("客戶姓名：張雅婷", "張雅婷"), ("案場_張雅婷_報價.xlsx", "張雅婷"), ("報價單 (李小明).xlsx - Excel", "李小明"),
]
KEEP = [
    "明天早上九點開會", "音量調到 30", "2027 年 1 月 2 日", "搜尋 矽酸鈣板 6mm", "買 3 塊板", "影片有 10 萬次觀看",
    "高雄 天氣", "施工圖.pdf", "方案_報價.xlsx", "總共三個視窗", "化學元素", "宅配到了", "2027-01-02 17:22", "現在 17:30",
    "黃色的門", "打開小算盤", "周杰倫的歌",
]


@pytest.mark.parametrize("raw,secret", LEAK)
def test_masked_and_reversible(raw, secret):
    v = PrivacyVault()
    out = v.redact(raw)
    assert secret not in out
    assert v.unmask(out) == raw


@pytest.mark.parametrize("raw", KEEP)
def test_daily_words_untouched(raw):
    assert PrivacyVault().redact(raw) == raw
