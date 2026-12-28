import unittest

import card_cleanup

import card_engine
from card_cleanup import drop_answered_requests, drop_guessed_due, merge_repeated_items, tidy


def item(kind, text, due=None, change="추가"):
    return {"kind": kind, "text": text, "due": due, "change": change}


class CardCleanupTests(unittest.TestCase):
    def left(self, *items):
        return [i["text"] for i in drop_answered_requests({"items": list(items)})["items"]]

    def test_answered_request_becomes_one_promise(self):
        self.assertEqual(self.left(
            item("내 약속", "교육 제안서 보내기", "2026-12-31"),
            item("상대 요청", "교육비 확인 및 안내"),
            item("상대 요청", "교육 제안서 12월 31일까지 받기", "2026-12-31"),
        ), ["교육 제안서 보내기", "교육비 확인 및 안내"])

    def test_different_due_or_deliverable_stays(self):
        promise = item("내 약속", "교육 제안서 보내기", "2026-12-31")
        for request in (item("상대 요청", "교육 제안서 받기", "2026-12-30"), item("상대 요청", "교육 제안서 수정본 받기", "2026-12-31")):
            self.assertEqual(len(self.left(promise, request)), 2)

    def test_old_items_stay(self):
        self.assertEqual(len(self.left(item("내 약속", "제안서 보내기", None, "유지"), item("상대 요청", "제안서 받기"))), 2)
        self.assertEqual(len(self.left(item("내 약속", "제안서 보내기"), item("상대 요청", "제안서 받기", None, "유지"))), 2)

    def test_unnamed_request_stays(self):
        self.assertEqual(len(self.left(item("내 약속", "자료 보내기"), item("상대 요청", "자료 받기"))), 2)

    def test_accepted_request_becomes_promise(self):
        def kind(reply, *more):
            text = f"수단: 통화\n일시: 2026-12-27 11:11\n\n상대: 1월 5일까지 내용 정리해서 보내주실 수 있나요?\n상대: 메일도 드릴게요\n나: {reply}\n상대: 네"
            new = {**item("상대 요청", "자료 정리해서 보내기"), "quote": "1월 5일까지 내용 정리해서 보내주실 수 있나요?"}
            return tidy({"items": [new, *more], "last_contact": {"at": "2026-12-27", "method": "통화"}}, text, [])["items"][0]["kind"]

        for reply in ("넵 전달드리겠습니다", "네, 보내 드리겠습니다.", "알겠습니다. 정리해서 보내드리겠습니다"):
            self.assertEqual(kind(reply), "내 약속", reply)
        for reply in ("넵 알겠습니다", "확인해 보겠습니다", "교육비는 확인하고 알려 드리겠습니다", "제안서는 31일까지 보내 드리겠습니다"):
            self.assertEqual(kind(reply), "상대 요청", reply)
        other = {**item("상대 요청", "교육비 안내"), "quote": "메일도 드릴게요"}
        self.assertEqual(kind("넵 전달드리겠습니다", other), "상대 요청")

    def test_deferred_answer_is_not_a_second_request(self):
        text = "수단: 통화\n일시: 2026-12-27 13:00\n\n상대: 교육비도 알려 주세요. 교재비도 알려 주세요.\n나: 교육비는 확인해 보겠습니다."
        mine = {**item("상대 요청", "교육비 확인 후 안내"), "quote": "교육비는 확인해 보겠습니다."}
        for name in ("교육비 안내 요청", "교육비 안내"):
            theirs = {**item("상대 요청", name), "quote": "교육비도 알려 주세요."}
            left = tidy({"items": [dict(mine), theirs]}, text, [])["items"]
            self.assertEqual([i["text"] for i in left], [name])
        other = {**item("상대 요청", "교재비 안내"), "quote": "교재비도 알려 주세요."}
        self.assertEqual(len(tidy({"items": [dict(mine), other]}, text, [])["items"]), 2)
        self.assertEqual(len(tidy({"items": [dict(mine)]}, text, [])["items"]), 1)

    def test_misread_place_fact_is_dropped(self):
        text = "수단: 통화\n일시: 2026-12-27 13:00\n\n상대: 1월 현장 안전 교육을 부탁드립니다. 인원은 25명입니다. 장소는 본사 3층 회의실입니다."
        facts = [
            {"text": "교육 장소: 1월 현장", "quote": "1월 현장 안전 교육"},
            {"text": "교육 장소: 본사 3층 회의실", "quote": "장소는 본사 3층 회의실입니다."},
            {"text": "교육 인원: 25명", "quote": "인원은 25명입니다."},
        ]
        left = tidy({"items": [], "facts": facts}, text, [])["facts"]
        self.assertEqual([f["text"] for f in left], ["교육 장소: 본사 3층 회의실", "교육 인원: 25명"])

    def test_reason_matches_kind(self):
        def reason(kind):
            card = {"items": [{**item(kind, "교육비 안내"), "reason": "내 약속으로 추가한다."}]}
            return tidy(card, "수단: 통화\n일시: 2026-12-27 13:00\n\n상대: 네", [])["items"][0]["reason"]

        self.assertEqual(reason("상대 요청"), "상대가 물었고 아직 답하지 않았습니다.")
        self.assertEqual(reason("내 약속"), "내 약속으로 추가한다.")

    def test_repeated_previous_item_is_merged(self):
        items = [
            {**item("내 약속", "제안서 보내기", "2026-12-31", "유지"), "prev_id": 1, "check": card_engine.OMITTED_CHECK},
            {**item("내 약속", "제안서 보내기", "2026-12-31"), "prev_id": 3},
            {**item("내 약속", "계약서 보내기"), "prev_id": 4},
            {**item("내 약속", "제안서 보내기", "2027-01-04"), "prev_id": 5},
        ]
        left = merge_repeated_items({"items": items}, {"items": [{"prev_id": 1}]})["items"]
        self.assertEqual([i["prev_id"] for i in left], [1, 4, 5])
        self.assertIsNone(left[0]["check"])

    def test_guessed_due_is_dropped(self):
        def due(due_text):
            card = {"items": [{**item("내 약속", "자료 보내기", "2027-01-04"), "due_text": due_text}]}
            return drop_guessed_due(card)["items"][0]["due"]

        self.assertIsNone(due("다음 주쯤"))
        self.assertEqual(due("1월 4일까지"), "2027-01-04")


class DoneGuardTests(unittest.TestCase):
    def result(self, body, kind="내 약속", text="자료 내용 정리해서 보내기", method="메일"):
        old = {"prev_id": 1, "kind": kind, "text": text, "due": "2027-01-05", "check": None, "quote": "q", "work": []}
        before = {"name": "윤도경", "company": "도담건설", "items": [old]}
        card = {"name": "윤도경", "company": "도담건설", "last_contact": {"at": "2026-12-27", "method": method}, "items": [], "done": [{**old, "change": "완료"}]}
        card = tidy(card, f"수단: {method}\n일시: 2026-12-27 11:13\n\n{body}", [before])
        return card, [i["text"] for i in card["items"]]

    def test_their_sending_does_not_finish_my_task(self):
        for kind in ("내 약속", "상대 요청"):
            card, names = self.result("상대: 통화로 말씀주신 내용 메일에 zip으로 첨부해서 보냈습니다 읽고 확인 부탁드립니다", kind)
            self.assertEqual(names, ["자료 내용 정리해서 보내기", "메일로 받은 내용 읽고 확인하기"])
            self.assertEqual(card["done"], [])
            self.assertEqual(card["items"][1]["quote"], "읽고 확인 부탁드립니다")
            self.assertEqual(card["last_contact"]["at"], "2026-12-27 11:13")

    def test_real_finish_stays_done(self):
        for body in ("상대: 자료 잘 받았습니다.", "나: 자료 정리해서 메일로 보냈습니다.", "나: 요청하신 자료 보내 드립니다."):
            self.assertEqual(self.result(body)[1], [], body)
        self.assertEqual(self.result("상대: 어디였죠?\n나: 3층입니다.", "상대 요청", "회의실 위치 안내")[1], [])

    def test_no_receipt_or_small_talk_is_not_done(self):
        for body in ("상대: 자료 아직 못 받았습니다.", "상대: 곧 다시 연락드릴게요\n나: 네 알겠습니다", "나: 내일 보내 드리겠습니다."):
            self.assertEqual(self.result(body)[1], ["자료 내용 정리해서 보내기"], body)

    def test_answered_ask_is_not_added(self):
        self.assertEqual(self.result("상대: 자료 잘 받았습니다. 회의록 확인 부탁드립니다.\n나: 네, 확인했습니다.")[1], [])
        self.assertEqual(self.result("상대: 자료 잘 받았습니다. 회의록 확인 부탁드립니다.")[1], ["회의록 확인하기"])


class SaidDueTest(unittest.TestCase):
    TEXT = """수단: 통화
일시: 2026-12-27 19:09

상대: 저번에 말씀주신 건 진행상황 여쭤보려고 연락드렸습니다
나: 그거 확인하고 제가 30분 뒤에 연락드리겠습니다
상대: 네 참여자 명단 제공 가능한지도 확인 부탁드립니다
나: 확인하고 연락드리겠습니다 언제까지 해드리면 될까요
상대: 3일 내로만 해주시면 됩니다"""

    def card(self, **item):
        base = {"prev_id": 1, "change": "추가", "kind": "상대 요청", "text": "참여자 명단 제공 가능 여부 확인", "due": "2026-12-30", "due_text": "3일 내로만 해주시면 됩니다", "quote": "3일 내로만 해주시면 됩니다", "check": "기한 계산이 due와 맞지 않아요."}
        return {"last_contact": {"method": "통화"}, "items": [{**base, **item}], "done": []}

    def test_within_days_counts_from_contact(self):
        for due in ("2026-12-30", "2027-01-03"):
            item = card_cleanup.fix_within_days(self.card(due=due), self.TEXT)["items"][0]
            self.assertEqual((item["due"], item["check"]), ("2026-12-30", None))

    def after(self, due_text, text=None, **item):
        card = self.card(due="2026-12-30", due_text=due_text, **item)
        return card_cleanup.fix_after_time(card, text or self.TEXT)["items"][0]["due"]

    def test_after_time_counts_from_contact(self):
        for due_text, due in (("30분 뒤", "19:39"), ("2시간 안에", "21:09"), ("1시간 30분 뒤", "20:39"), ("1시간 반 뒤", "20:39"), ("90분 내", "20:39")):
            self.assertEqual(self.after(due_text), f"2026-12-27 {due}", due_text)

    def test_after_time_crosses_midnight(self):
        self.assertEqual(self.after("30분 뒤", self.TEXT.replace("2026-12-27 19:09", "2026-12-31 23:50")), "2027-01-01 00:20")

    def test_after_time_leaves_unclear_words(self):
        for due_text in ("한 시간 30분 뒤", "1시간 하고 30분 뒤", "3시 30분 후", "20~30분 뒤", "회의 끝나고 30분 뒤", "1월 4일 3시까지", "3일 내", None):
            self.assertEqual(self.after(due_text), "2026-12-30", due_text)

    def test_after_time_leaves_kept_items(self):
        for change in ("유지", "완료"):
            self.assertEqual(self.after("30분 뒤", change=change), "2026-12-30")

    def test_missed_call_back_reads_hours_and_minutes(self):
        for said, dues in (("1시간 30분 뒤에", ["2026-12-27 20:39"]), ("1시간 반 뒤에", ["2026-12-27 20:39"]), ("한 시간 30분 뒤에", [])):
            card = card_cleanup.add_missed_call_back(self.card(), self.TEXT.replace("30분 뒤에", said))
            self.assertEqual([item["due"] for item in card["items"][1:]], dues, said)

    def test_calendar_date_is_kept(self):
        item = card_cleanup.fix_within_days(self.card(due="2027-01-03", due_text="1월 3일 안에", check=None), self.TEXT)["items"][0]
        self.assertEqual(item["due"], "2027-01-03")

    def test_missed_call_back_is_added_once(self):
        card = card_cleanup.add_missed_call_back(self.card(), self.TEXT)
        card_cleanup.add_missed_call_back(card, self.TEXT)
        self.assertEqual([(item["kind"], item["due"]) for item in card["items"]], [("상대 요청", "2026-12-30"), ("내 약속", "2026-12-27 19:39")])

    def test_other_person_call_back_is_ignored(self):
        text = self.TEXT.replace("나: 그거 확인하고 제가", "상대: 제가")
        self.assertEqual(len(card_cleanup.add_missed_call_back(self.card(), text)["items"]), 1)


if __name__ == "__main__":
    unittest.main()
