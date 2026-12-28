import unittest

import card_trace

TEXT = "수단: 통화\n\n상대: 1월 4일까지 보내 주세요\n나: 네, 30분 뒤에 연락드리겠습니다"


def item(**values):
    return {"prev_id": None, "change": "추가", "kind": "내 약속", "text": "다시 연락하기", "due": None, "quote": "30분 뒤에 연락드리겠습니다", "reason": "약속", **values}


class CardTraceTest(unittest.TestCase):
    def build(self, answer, items=(), done=(), previous=()):
        return card_trace.build(TEXT, {"items": answer}, {"items": list(items), "done": list(done)}, {"items": list(previous)}, {"model": "solar"})

    def test_untouched_answer_has_no_fixes(self):
        old = item(prev_id=1, text="제안서 보내기", due="2026-12-31")
        new = item(prev_id=1, text="제안서 보내기", due="2027-01-04", change="변경", quote="1월 4일까지 보내 주세요")
        trace = self.build([new], [dict(new)], previous=[old])
        self.assertEqual((trace["fixes"], trace["quotes"], trace["quotesFound"], trace["lines"]), ([], 1, 1, 2))
        self.assertEqual(trace["decisions"][0]["prevDue"], "2026-12-31")

    def test_changes_by_code_are_listed(self):
        added = item(text="명단 확인", quote="명단")
        trace = self.build([item(due="2026-12-30"), item(text="겹친 일", quote="없는 말")], [item(due="2026-12-27 19:39"), added])
        self.assertEqual(trace["fixes"], [
            "기한 고침: 다시 연락하기 2026-12-30 → 2026-12-27 19:39",
            "따로 올리지 않음: 겹친 일",
            "원문에서 찾아 넣음: 명단 확인",
        ])
        self.assertEqual((trace["quotes"], trace["quotesFound"]), (2, 1))

    def test_unproven_done_is_listed(self):
        old = item(prev_id=1, text="제안서 보내기")
        trace = self.build([item(prev_id=1, text=None, change="완료")], [old], previous=[old])
        self.assertEqual(trace["fixes"], ["끝났다는 말이 없어 남김: 제안서 보내기"])


if __name__ == "__main__":
    unittest.main()
