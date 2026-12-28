import csv
import unittest
from pathlib import Path

import card_engine
from work_memo import link_memo

CONTACTS = list(
    csv.DictReader(
        (Path(__file__).resolve().parents[2] / "eval/contacts.csv")
        .open(encoding="utf-8-sig", newline="")
    )
)


def card(name, company, items):
    return {
        "name": name,
        "company": company,
        "status": "기존",
        "guidance": "",
        "last_contact": {"at": "2026-12-20 10:00", "method": "통화"},
        "purpose": "업무",
        "items": items,
        "done": [],
        "facts": [],
    }


def item(prev_id, text, due, kind="내 약속", work=None):
    return {
        "prev_id": prev_id,
        "from_id": None,
        "due": due,
        "due_text": None,
        "quote": "기존 인용",
        "check": None,
        "change": "유지",
        "kind": kind,
        "text": text,
        "reason": "기존 이유",
        "work": work or [],
        "history": [],
    }


def memo(date_text, body):
    return f"일시: {date_text}\n{body}"


def fake_answer(answer):
    def ask(system, user, schema, name):
        return answer

    return ask


class WorkMemoTests(unittest.TestCase):
    def test_one_match(self):
        cards = [
            card("강다인", "별솔디자인", [item(1, "제안서 보내기", "2026-12-30")]),
            card("조민서", "이음교육", [item(1, "교재 영수증 보내기", "2026-12-28")]),
        ]
        text = memo(
            "2026-12-24 10:00",
            "강다인 팀장님께 제안서를 보내드렸습니다. 견적도 함께 정리했어요.",
        )
        answer = {
            "updates": [
                {
                    "refs": ["c1-i1"],
                    "status": "완료",
                    "summary": "제안서 발송",
                    "next": "견적 확인",
                    "next_due": "2026-12-26",
                    "next_due_text": "모레",
                    "quote": "강다인 팀장님께 제안서를 보내드렸습니다.",
                    "reason": "제안서 발송에 해당",
                }
            ]
        }
        result = link_memo(text, cards, fake_answer(answer))
        self.assertEqual(len(result["linked"]), 1)
        self.assertEqual(result["unlinked"], [])
        item1 = result["cards"][0]["items"][0]
        self.assertEqual(item1["text"], "제안서 보내기")
        self.assertEqual(item1["due"], "2026-12-30")
        self.assertEqual(item1["kind"], "내 약속")
        self.assertEqual(len(item1["work"]), 1)
        work = item1["work"][0]
        self.assertEqual(work["status"], "완료")
        self.assertEqual(work["summary"], "제안서 발송")
        self.assertEqual(work["next"], "견적 확인")
        self.assertEqual(work["next_due"], "2026-12-26")
        self.assertEqual(work["next_due_text"], "모레")
        self.assertEqual(work["quote"], "강다인 팀장님께 제안서를 보내드렸습니다.")

    def test_two_candidates(self):
        cards = [
            card("강다인", "별솔디자인", [item(1, "제안서 보내기", "2026-12-30")]),
            card("조민서", "이음교육", [item(1, "교재 영수증 보내기", "2026-12-28")]),
        ]
        text = memo(
            "2026-12-24 10:00",
            "제안서를 보내드렸습니다. 견적도 함께 정리했어요.",
        )
        answer = {
            "updates": [
                {
                    "refs": ["c1-i1", "c2-i1"],
                    "status": "진행",
                    "summary": "제안서 정리",
                    "next": None,
                    "next_due": None,
                    "next_due_text": None,
                    "quote": "제안서를 보내드렸습니다.",
                    "reason": "두 건이 비슷함",
                }
            ]
        }
        result = link_memo(text, cards, fake_answer(answer))
        self.assertEqual(len(result["linked"]), 0)
        self.assertEqual(len(result["unlinked"]), 1)
        self.assertEqual(result["unlinked"][0]["reason"], "후보가 여러 개예요.")
        self.assertEqual(result["unlinked"][0]["candidates"], ["c1-i1", "c2-i1"])
        self.assertEqual(result["cards"][0]["items"][0]["work"], [])

    def test_no_candidate(self):
        cards = [card("강다인", "별솔디자인", [item(1, "제안서 보내기", "2026-12-30")])]
        text = memo("2026-12-24 10:00", "오늘 사무실을 정리했습니다.")
        answer = {
            "updates": [
                {
                    "refs": [],
                    "status": "진행",
                    "summary": "사무실 정리",
                    "next": None,
                    "next_due": None,
                    "next_due_text": None,
                    "quote": "오늘 사무실을 정리했습니다.",
                    "reason": "할 일과 관련 없음",
                }
            ]
        }
        result = link_memo(text, cards, fake_answer(answer))
        self.assertEqual(len(result["linked"]), 0)
        self.assertEqual(result["unlinked"][0]["reason"], "후보가 없어요.")
        self.assertEqual(result["unlinked"][0]["candidates"], [])

    def test_unknown_number(self):
        cards = [card("강다인", "별솔디자인", [item(1, "제안서 보내기", "2026-12-30")])]
        text = memo("2026-12-24 10:00", "제안서를 보내드렸습니다.")
        answer = {
            "updates": [
                {
                    "refs": ["c9-i1"],
                    "status": "진행",
                    "summary": "제안서 발송",
                    "next": None,
                    "next_due": None,
                    "next_due_text": None,
                    "quote": "제안서를 보내드렸습니다.",
                    "reason": "목록에 없는 번호",
                }
            ]
        }
        result = link_memo(text, cards, fake_answer(answer))
        self.assertEqual(len(result["linked"]), 0)
        self.assertEqual(result["unlinked"][0]["reason"], "목록에 없는 번호예요.")
        self.assertEqual(result["unlinked"][0]["candidates"], ["c9-i1"])

    def test_quote_not_in_memo(self):
        cards = [card("강다인", "별솔디자인", [item(1, "제안서 보내기", "2026-12-30")])]
        text = memo("2026-12-24 10:00", "제안서를 보내드렸습니다.")
        answer = {
            "updates": [
                {
                    "refs": ["c1-i1"],
                    "status": "진행",
                    "summary": "제안서 발송",
                    "next": None,
                    "next_due": None,
                    "next_due_text": None,
                    "quote": "전혀 다른 문장입니다.",
                    "reason": "근거 없음",
                }
            ]
        }
        result = link_memo(text, cards, fake_answer(answer))
        self.assertEqual(len(result["linked"]), 0)
        self.assertEqual(result["unlinked"][0]["reason"], "근거 문장이 메모에 없어요.")
        self.assertEqual(result["unlinked"][0]["candidates"], ["c1-i1"])

    def _one_ref(self, body, ref):
        cards = [
            card("강다인", "별솔디자인", [item(1, "교육 제안서 보내기", "2026-12-30"), item(2, "차량 번호 보내기", "2026-12-23")]),
        ]
        update = {
            "refs": [ref], "status": "완료", "summary": "한 일", "next": None, "next_due": None,
            "next_due_text": None, "quote": body, "reason": "시험",
        }
        return link_memo(memo("2026-12-23 17:30", body), cards, fake_answer({"updates": [update]}))

    def test_unrelated_choice_is_not_linked(self):
        for body, ref, candidates in (
            ("사무실 프린터 토너 주문함.", "c1-i2", ["c1-i2"]),
            ("별솔디자인에 줄 자료 정리하는 중.", "c1-i1", ["c1-i1", "c1-i2"]),
        ):
            result = self._one_ref(body, ref)
            self.assertEqual(result["linked"], [])
            self.assertEqual(result["unlinked"][0]["candidates"], candidates)
            self.assertTrue(all(entry["work"] == [] for entry in result["cards"][0]["items"]))

    def test_split_answer_is_shown_once(self):
        body = "별솔디자인에 줄 자료 정리하는 중."
        cards = [card("강다인", "별솔디자인", [item(1, "교육 제안서 보내기", None), item(2, "차량 번호 보내기", None)])]
        rows = [
            {"refs": [ref], "status": "진행", "summary": "자료 정리", "next": None, "next_due": None,
             "next_due_text": None, "quote": body, "reason": "시험"}
            for ref in ("c1-i1", "c1-i2")
        ]
        result = link_memo(memo("2026-12-23 17:00", body), cards, fake_answer({"updates": rows}))
        self.assertEqual(len(result["unlinked"]), 1)
        self.assertEqual(result["unlinked"][0]["candidates"], ["c1-i1", "c1-i2"])

    def test_related_choice_is_linked(self):
        self.assertEqual(len(self._one_ref("차량 번호 문자로 보냄.", "c1-i2")["linked"]), 1)

    def _make_card_case(self, change, kind_change=False):
        cards = [
            card(
                "강다인",
                "별솔디자인",
                [
                    item(
                        1,
                        "제안서 보내기",
                        "2026-12-30",
                        "상대 요청" if kind_change else "내 약속",
                        work=[{"at": "2026-12-20 10:00", "status": "진행", "summary": "초안 작성"}],
                    )
                ],
            )
        ]
        new_text = """[새 연락]
번호: 99
수단: 통화
일시: 2026-12-24 09:00
상대 연락처: 010-0000-0101

상대: 강다인 팀장님입니다. 제안서 잘 받았습니다.
나: 네."""
        if change == "완료":
            answer_items = [
                {
                    "prev_id": 1,
                    "from_id": None,
                    "due": "2026-12-30",
                    "due_text": None,
                    "quote": "기존 인용",
                    "check": None,
                    "change": "완료",
                    "kind": "상대 요청" if kind_change else "내 약속",
                    "text": "제안서 보내기",
                    "reason": "완료",
                }
            ]
        elif change == "변경":
            answer_items = [
                {
                    "prev_id": 1,
                    "from_id": None,
                    "due": "2026-12-31",
                    "due_text": None,
                    "quote": "기존 인용",
                    "check": None,
                    "change": "변경",
                    "kind": "상대 요청" if kind_change else "내 약속",
                    "text": "제안서 보내기 수정",
                    "reason": "기한 변경",
                }
            ]
        elif change == "유지":
            answer_items = [
                {
                    "prev_id": 1,
                    "from_id": None,
                    "due": "2026-12-30",
                    "due_text": None,
                    "quote": "기존 인용",
                    "check": None,
                    "change": "유지",
                    "kind": "상대 요청" if kind_change else "내 약속",
                    "text": "제안서 보내기",
                    "reason": "유지",
                }
            ]
        else:
            answer_items = [
                {
                    "prev_id": 1,
                    "from_id": None,
                    "due": "2026-12-30",
                    "due_text": None,
                    "quote": "기존 인용",
                    "check": None,
                    "change": "유지",
                    "kind": "상대 요청",
                    "text": "제안서 보내기",
                    "reason": "유지",
                },
                {
                    "prev_id": None,
                    "from_id": None,
                    "due": "2026-12-30",
                    "due_text": None,
                    "quote": "새 약속입니다.",
                    "check": None,
                    "change": "추가",
                    "kind": "내 약속",
                    "text": "제안서 보내기",
                    "reason": "새 약속",
                },
            ]
        answer = {
            "speaker_name": "강다인",
            "speaker_company": "별솔디자인",
            "purpose": "업무",
            "items": answer_items,
            "facts": [],
        }

        def ask(system, user, schema, name):
            return (answer, "fake-model", 0)

        result = card_engine.make_card(new_text, cards, CONTACTS, ask)
        item1 = next(
            (entry for entry in result["items"] + result["done"] if entry.get("prev_id") == 1),
            None,
        )
        self.assertIsNotNone(item1)
        self.assertEqual(len(item1.get("work") or []), 1)
        self.assertEqual(item1["work"][0]["summary"], "초안 작성")
        if change == "완료":
            self.assertEqual(result["items"], [])
            self.assertEqual(result["done"][0]["prev_id"], 1)
        if kind_change:
            self.assertTrue(any(entry.get("kind") == "내 약속" for entry in result["items"]))
            self.assertTrue(any(entry.get("text") == "제안서 보내기" for entry in result["items"]))

    def test_work_kept_on_keep(self):
        self._make_card_case("유지")

    def test_work_kept_on_change(self):
        self._make_card_case("변경")

    def test_work_kept_on_complete(self):
        self._make_card_case("완료")

    def test_work_kept_when_request_becomes_promise(self):
        self._make_card_case("추가", kind_change=True)


if __name__ == "__main__":
    unittest.main()