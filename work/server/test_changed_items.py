import json
import unittest

import card_cleanup
import card_engine

CONTACTS = [
    {"이름": "김하나", "회사": "가온상사", "개인 번호": "010-1111-1111", "사무실 번호": "02-111-1111"},
    {"이름": "김하늘", "회사": "가온상사", "개인 번호": "010-2222-2222", "사무실 번호": "02-111-1111"},
]


def answer(*items, name=None):
    base = {"prev_id": None, "from_id": None, "due": None, "due_text": None, "quote": None, "check": None, "change": "유지", "kind": "내 약속", "text": "", "reason": ""}
    return {"speaker_name": name, "speaker_company": None, "purpose": None, "facts": [], "items": [{**base, **item} for item in items]}


def run(body, reply, previous=(), phone="010-1111-1111", who="김하나"):
    cards = [{"name": who, "company": "가온상사", "items": [
        {"prev_id": n, "kind": kind, "text": text, "due": due, "change": "유지"} for n, (kind, text, due) in enumerate(previous, 1)
    ]}] if previous else []
    text = f"수단: 통화\n일시: 2026-12-21(월) 10:00\n상대 연락처: {phone}\n\n{body}"
    card = card_engine.make_card(text, cards, CONTACTS, lambda *_: (json.loads(json.dumps(reply)), "가짜", 0))
    return card_cleanup.tidy(card, text, cards)


def left(card):
    return [(item["kind"], item["text"], item["due"]) for item in card["items"]]


class ChangedItemsTests(unittest.TestCase):
    def test_new_due_marked_unchanged_is_applied(self):
        reply = answer({"prev_id": 1, "text": "계약서 보내기", "due": "2026-12-30", "due_text": "30일까지", "quote": "계약서는 30일까지 드리겠습니다."})
        card = run("나: 계약서는 30일까지 드리겠습니다.", reply, [("상대 요청", "계약서 보내기", None)])
        self.assertEqual(left(card), [("내 약속", "계약서 보내기", "2026-12-30")])

    def test_unspoken_due_does_not_change_item(self):
        reply = answer({"prev_id": 1, "text": "계약서 보내기", "due": "2026-12-30", "due_text": "2026-12-30", "quote": None})
        card = run("상대: 안녕하세요.", reply, [("내 약속", "계약서 보내기", "2026-12-28")])
        self.assertEqual(left(card), [("내 약속", "계약서 보내기", "2026-12-28")])

    def test_cancelled_item_is_finished(self):
        for said in ("회의록은 이제 안 보내셔도 됩니다.", "회의록은 필요 없어요.", "회의록 건은 취소됐습니다."):
            for change in ("유지", "완료"):
                reply = answer({"prev_id": 1, "change": change, "text": "회의록 보내기", "quote": None}, {"prev_id": 2, "text": "견적서 보내기"})
                card = run(f"상대: {said} 견적서만 주세요.\n나: 네.", reply, [("내 약속", "회의록 보내기", None), ("내 약속", "견적서 보내기", None)])
                self.assertEqual([text for _, text, _ in left(card)], ["견적서 보내기"], (said, change))
                self.assertEqual([(item["text"], item["done_quote"]) for item in card["done"]], [("회의록 보내기", said)])

    def test_postponed_item_is_not_cancelled(self):
        for said in ("회의록은 24일까지 안 주셔도 됩니다.", "회의록은 아직 안 왔어요.", "견적서는 안 주셔도 됩니다."):
            card = run(f"상대: {said}", answer({"prev_id": 1, "text": "회의록 보내기"}), [("내 약속", "회의록 보내기", None)])
            self.assertEqual([text for _, text, _ in left(card)], ["회의록 보내기"], said)

    def test_their_promise_is_a_fact(self):
        said = "초대장은 제가 내일 보내 드릴게요."
        card = run(f"상대: {said}\n나: 감사합니다.", answer({"change": "추가", "kind": "상대 요청", "text": "초대장 보내기", "due_text": "내일", "due": "2026-12-22", "quote": said}))
        self.assertEqual(card["items"], [])
        self.assertEqual([fact["text"] for fact in card["facts"]], ["상대가 하기로 한 일: 초대장은 제가 내일 보내 드릴게요."])

    def test_request_stays(self):
        for said in ("초대장 부탁드리겠습니다.", "초대장은 내일까지 받을게요.", "초대장 보내 주시면 확인하겠습니다.", "초대장을 보내 주세요."):
            card = run(f"상대: {said}", answer({"change": "추가", "kind": "상대 요청", "text": "초대장 보내기", "quote": said}))
            self.assertEqual(len(card["items"]), 1, said)

    def test_promise_without_words_is_not_kept(self):
        asked = {"change": "추가", "kind": "상대 요청", "text": "초대장 받기", "quote": "초대장을 받아 볼 수 있을까요?"}
        unspoken = {"change": "추가", "text": "초대장 보내기"}
        for items, checks in (((asked, unspoken), 0), ((unspoken,), 1)):
            card = run("상대: 초대장을 받아 볼 수 있을까요?", answer(*items))
            self.assertEqual([item["kind"] for item in card["items"]], ["상대 요청"])
            self.assertEqual(len([item for item in card["items"] if item["check"]]), checks)

    def test_new_task_with_old_number_survives(self):
        body = "상대: 계약서는 잘 받았습니다. 초대장도 보내 주실 수 있나요?\n나: 네, 30일까지 보내 드리겠습니다."
        reply = answer({"prev_id": 1, "change": "변경", "text": "초대장 보내기", "due": "2026-12-30", "due_text": "30일까지", "quote": "네, 30일까지 보내 드리겠습니다."})
        card = run(body, reply, [("내 약속", "계약서 보내기", "2026-12-28")])
        self.assertEqual(left(card), [("내 약속", "초대장 보내기", "2026-12-30")])
        self.assertEqual([item["text"] for item in card["done"]], ["계약서 보내기"])
        card = run(body.replace("계약서는 잘 받았습니다. ", ""), reply, [("내 약속", "계약서 보내기", "2026-12-28")])
        self.assertEqual(sorted(text for _, text, _ in left(card)), ["계약서 보내기", "초대장 보내기"])

    def test_same_task_marked_new_is_a_change(self):
        reply = answer({"prev_id": 1, "change": "추가", "text": "계약서 보내기", "due": "2026-12-30", "due_text": "30일까지", "quote": "계약서는 30일까지 드리겠습니다."})
        card = run("나: 계약서는 30일까지 드리겠습니다.", reply, [("상대 요청", "계약서 보내기", None)])
        self.assertEqual(left(card), [("내 약속", "계약서 보내기", "2026-12-30")])
        self.assertIsNone(card["items"][0]["check"])

    def test_accepted_request_is_not_doubled(self):
        said = "네, 계약서는 30일까지 드리겠습니다."
        promise = {"prev_id": 1, "change": "추가", "text": "계약서 보내기", "due": "2026-12-30", "due_text": "30일까지", "quote": said}
        card = run(f"나: {said}", answer({"prev_id": 1, "change": "완료", "kind": "상대 요청", "text": "계약서 보내기", "quote": said}, promise), [("상대 요청", "계약서 보내기", None)])
        self.assertEqual(left(card), [("내 약속", "계약서 보내기", "2026-12-30")])

    def test_added_detail_belongs_to_old_task(self):
        for name, texts in (("행사 안내문에 약도 넣기", ["행사 안내문 보내기 (약도 넣기)"]), ("초대장에 약도 넣기", ["행사 안내문 보내기", "초대장에 약도 넣기"])):
            reply = answer({"prev_id": 1, "text": "행사 안내문 보내기"}, {"change": "추가", "text": name, "quote": "네, 넣겠습니다."})
            card = run("상대: 약도도 넣어 주세요.\n나: 네, 넣겠습니다.", reply, [("내 약속", "행사 안내문 보내기", "2026-12-28")])
            self.assertEqual([text for _, text, _ in left(card)], texts)
            self.assertEqual(left(card)[0][2], "2026-12-28")

    def test_missed_proceed_request_is_added(self):
        card = run("상대: 어제 얘기한 건 진행 부탁드립니다.", answer())
        self.assertEqual([(item["kind"], item["quote"]) for item in card["items"]], [("상대 요청", "어제 얘기한 건 진행 부탁드립니다.")])

    def test_unlisted_name_on_shared_number(self):
        item = {"change": "추가", "text": "초대장 보내기", "quote": "네 보내겠습니다"}
        body = "상대: 가온상사 김하루인데요 초대장 부탁드려요\n나: 네 보내겠습니다"
        card = run(body, answer(item, name="김하루"), phone="02-111-1111")
        self.assertEqual((card["name"], card["company"], card["status"]), ("김하루", "가온상사", "새 연락처"))
        self.assertIn("김하나, 김하늘", card["guidance"])
        again = run(body, answer({"prev_id": 1, "text": "계약서 보내기"}, item), [("내 약속", "계약서 보내기", None)], "02-111-1111", "김하루")
        self.assertEqual([text for _, text, _ in left(again)], ["계약서 보내기", "초대장 보내기"])

    def test_name_not_spoken_stays_unknown(self):
        self.assertEqual(run("상대: 가온상사입니다.", answer(name="김하루"), phone="02-111-1111")["name"], "")

    def test_promise_quoted_with_their_words(self):
        ask = "초대장을 30일까지 받을 수 있을까요?"
        item = {"change": "추가", "text": "초대장 보내기", "due": "2026-12-30", "due_text": "30일까지", "quote": ask}
        for reply, kind in (("네, 그렇게 하겠습니다.", "내 약속"), ("네 초대장은 그날 드릴게요", "내 약속"), ("그건 확인해 보겠습니다.", "상대 요청"),
                            ("네, 알겠습니다.", "상대 요청"), ("그날은 어렵겠습니다.", "상대 요청"), ("감사합니다.", "상대 요청")):
            card = run(f"상대: {ask}\n나: {reply}", answer(item))
            self.assertEqual([row["kind"] for row in card["items"]], [kind], reply)

    def test_waiting_for_their_promise_is_not_mine(self):
        said = "초대장은 제가 내일까지 만들어 드릴게요."
        for reply in ("감사합니다. 기다리겠습니다.", "네, 받아 보겠습니다.", "네, 그렇게 하겠습니다."):
            card = run(f"상대: {said}\n나: {reply}", answer({"change": "추가", "text": "초대장 받기", "due": "2026-12-22", "due_text": "내일까지", "quote": said}))
            self.assertEqual(card["items"], [], reply)
            self.assertEqual(len(card["facts"]), 1, reply)

    def test_only_the_accepted_one_is_a_promise(self):
        first, second = "초대장 부탁드려요.", "주차권도 주실 수 있나요?"
        items = [{"change": "추가", "text": "초대장 보내기", "quote": first}, {"change": "추가", "text": "주차권 보내기", "quote": second}]
        card = run(f"상대: {first} {second}\n나: 초대장은 보내 드리겠습니다. 주차권은 알아보겠습니다.", answer(*items))
        self.assertEqual([row["kind"] for row in card["items"]], ["내 약속", "상대 요청"])

    def test_request_accepted_in_short_words(self):
        for reply in ("네 그렇게 하겠습니다", "네, 그때까지 보내 드릴게요."):
            card = run(f"상대: 초대장 부탁드려요.\n나: {reply}", answer({"change": "추가", "kind": "상대 요청", "text": "초대장 보내기", "quote": "초대장 부탁드려요."}))
            self.assertEqual([row["kind"] for row in card["items"]], ["내 약속"], reply)

    def test_cancelled_by_short_name(self):
        said = "회의록은 안 보내셔도 됩니다."
        old = [("내 약속", "정리한 회의록 보내기", None)]
        self.assertEqual(run(f"상대: {said}", answer({"prev_id": 1, "text": "정리한 회의록 보내기"}), old)["items"], [])
        # 회의록이 둘이면 어느 것인지 알 수 없어 남겨 둔다.
        both = old + [("내 약속", "지난달 회의록 보내기", None)]
        card = run(f"상대: {said}", answer({"prev_id": 1, "text": "정리한 회의록 보내기"}, {"prev_id": 2, "text": "지난달 회의록 보내기"}), both)
        self.assertEqual(len(card["items"]), 2)

    def test_cancelled_task_leaves_when_new_one_takes_its_number(self):
        reply = answer({"prev_id": 1, "change": "변경", "text": "초대장 보내기", "quote": "초대장은 보내 드리겠습니다."})
        card = run("상대: 회의록은 필요 없어요. 초대장만 주세요.\n나: 초대장은 보내 드리겠습니다.", reply, [("내 약속", "정리한 회의록 보내기", None)])
        self.assertEqual([text for _, text, _ in left(card)], ["초대장 보내기"])

    def test_told_fact_is_not_a_request(self):
        for said, count in (("행사에는 서른 명이 옵니다.", 0), ("초대장이 아직 안 왔습니다.", 1), ("좌석 수가 궁금합니다.", 1), ("초대장 서른 장이 필요합니다.", 1)):
            reply = answer({"change": "추가", "kind": "상대 요청", "text": "행사 확인", "quote": said})
            reply["facts"] = [{"text": "행사", "quote": said}]
            self.assertEqual(len(run(f"상대: {said}", reply)["items"]), count, said)


if __name__ == "__main__":
    unittest.main()
