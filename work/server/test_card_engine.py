import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from card_engine import _fill_time, make_card, parse_case


CONTACTS = [
    {"이름": "강다인", "직함": "팀장", "회사": "별솔디자인", "개인 번호": "010-0000-0101", "사무실 번호": "", "메일": "dain@byeolsol.example"},
    {"이름": "문태호", "직함": "과장", "회사": "새론유통", "개인 번호": "010-0000-0114", "사무실 번호": "02-0000-2100", "메일": "taeho@saeron.example"},
    {"이름": "오세린", "직함": "대리", "회사": "새론유통", "개인 번호": "010-0000-0113", "사무실 번호": "02-0000-2100", "메일": "serin@saeron.example"},
]


def card(name, company, items=None, done=None, facts=None):
    return {
        "name": name,
        "company": company,
        "status": "기존",
        "guidance": "",
        "last_contact": {"at": "2026-12-17", "method": "통화"},
        "purpose": None,
        "items": items or [],
        "done": done or [],
        "facts": facts or [],
    }


def item(prev_id, text, due=None, due_text=None, change="추가", kind="내 약속", quote=None, check=None, work=None, history=None, from_id=None):
    return {
        "prev_id": prev_id,
        "from_id": from_id,
        "due": due,
        "due_text": due_text,
        "quote": quote,
        "check": check,
        "change": change,
        "kind": kind,
        "text": text,
        "reason": "test",
        "work": work or [],
        "history": history or [],
    }


def answer(items, facts=None, speaker_name="강다인", speaker_company="별솔디자인", purpose=None):
    return {
        "speaker_name": speaker_name,
        "speaker_company": speaker_company,
        "purpose": purpose,
        "items": items,
        "facts": facts or [],
    }


def fake(answer):
    return lambda *args, **kwargs: (answer, "fake-model", 0)


def new_contact(phone, body="안녕하세요, 강다인 팀장님.\n나: 네."):
    return (
        "[새 연락]\n"
        "번호: 11\n"
        "수단: 통화\n"
        "일시: 2026-12-23 14:00\n"
        f"상대 연락처: {phone}\n\n{body}"
    )


def run(phone, body, answer, cards, contacts=CONTACTS):
    return make_card(new_contact(phone, body), cards, contacts, fake(answer))


def all_checks(result):
    return " ".join((item.get("check") or "") for item in result["items"]) + " " + result.get("guidance", "")


class ParseCaseTests(unittest.TestCase):
    def test_splits_cards_and_moves_due(self):
        text = """[기존 카드]
상대: 강다인 팀장 (별솔디자인)
마지막 연락: 2026-12-17 통화
내가 한 약속:
- 로고 시안 3종 보내기 (12/24까지)
답하지 않은 요청:
- 없음

[새 연락]
번호: 11
수단: 통화
일시: 2026-12-23 14:00
상대 연락처: 010-0000-0101

상대: 안녕하세요
나: 네"""
        parsed = parse_case(text)
        self.assertEqual(len(parsed.cards), 1)
        item = parsed.cards[0]["items"][0]
        self.assertEqual(item["due"], "2026-12-24")
        self.assertEqual(item["due_text"], "12/24까지")
        self.assertEqual(item["text"], "로고 시안 3종 보내기")
        self.assertNotIn("- 없음", parsed.cards[0]["items"][0]["text"])

    def test_next_year_when_month_is_more_than_six_ahead(self):
        text = """[기존 카드]
상대: 강다인 팀장 (별솔디자인)
마지막 연락: 2026-01-10 통화
내가 한 약속:
- 견적서 보내기 (08/15까지)
답하지 않은 요청:
- 없음

[새 연락]
수단: 메일
일시: 2026-01-10 09:00
상대 연락처: 010-0000-0101

상대: 안녕
나: 네"""
        parsed = parse_case(text)
        self.assertEqual(parsed.cards[0]["items"][0]["due"], "2027-08-15")


class ContactResolutionTests(unittest.TestCase):
    def test_single_match(self):
        cards = [card("강다인", "별솔디자인")]
        result = run("010-0000-0101", "안녕하세요, 강다인 팀장님.", answer([], speaker_name="강다인", speaker_company="별솔디자인"), cards)
        self.assertEqual(result["name"], "강다인")
        self.assertEqual(result["company"], "별솔디자인")
        self.assertEqual(result["status"], "기존")

    def test_multiple_matches_unique_name(self):
        cards = [card("문태호", "새론유통")]
        result = run("02-0000-2100", "안녕하세요, 문태호 과장님.", answer([], speaker_name="문태호", speaker_company="새론유통"), cards)
        self.assertEqual(result["name"], "문태호")
        self.assertEqual(result["company"], "새론유통")

    def test_multiple_matches_without_unique_name(self):
        cards = [card("오세린", "새론유통")]
        result = run("02-0000-2100", "안녕하세요.", answer([], speaker_name="오세린", speaker_company="새론유통"), cards)
        self.assertEqual(result["name"], "")
        self.assertEqual(result["company"], "새론유통")
        self.assertEqual(result["status"], "이름 미확인")

    def test_no_match_uses_solar_name(self):
        cards = []
        result = run("010-0000-0999", "안녕하세요.", answer([], speaker_name="새 사람", speaker_company="새회사"), cards)
        self.assertEqual(result["name"], "새 사람")
        self.assertEqual(result["status"], "새 연락처")

    def test_no_match_without_solar_name(self):
        cards = []
        result = run("010-0000-0999", "안녕하세요.", answer([], speaker_name=None, speaker_company=None), cards)
        self.assertEqual(result["name"], "")
        self.assertEqual(result["status"], "확인 필요")


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.cards = [card("강다인", "별솔디자인", [item(1, "기존 약속", due="2026-12-30", due_text="12/30까지")])]

    def test_quote_must_be_in_new_contact(self):
        result = run(
            "010-0000-0101",
            "안녕하세요, 강다인 팀장님.\n나: 네.",
            answer([item(None, "새 일", quote="원문에 없는 문장")], speaker_name="강다인", speaker_company="별솔디자인"),
            self.cards,
        )
        self.assertIn("근거 원문에 없어요.", all_checks(result))

    def test_due_format_and_relative(self):
        result = run(
            "010-0000-0101",
            "안녕하세요, 강다인 팀장님.\n나: 네.",
            answer([item(None, "새 일", due="2026-13-01", due_text="13/01까지")], speaker_name="강다인", speaker_company="별솔디자인"),
            self.cards,
        )
        self.assertIn("due 형식이 맞지 않아요.", all_checks(result))

    def test_due_text_vs_due(self):
        result = run(
            "010-0000-0101",
            "안녕하세요, 강다인 팀장님.\n나: 네.",
            answer([item(None, "새 일", due="2026-12-24", due_text="오늘")], speaker_name="강다인", speaker_company="별솔디자인"),
            self.cards,
        )
        self.assertIn("기한 계산이 due와 맞지 않아요.", all_checks(result))

    def test_prev_id_and_from_id(self):
        result = run(
            "010-0000-0101",
            "안녕하세요, 강다인 팀장님.\n나: 네.",
            answer(
                [
                    item(999, "새 일", change="추가"),
                    item(None, "연결된 일", from_id=999),
                ],
                speaker_name="강다인",
                speaker_company="별솔디자인",
            ),
            self.cards,
        )
        checks = " ".join(item.get("check") or "" for item in result["items"])
        self.assertIn("이전 항목에 없는 prev_id예요.", checks)
        self.assertNotIn("from_id", checks)

    def test_name_mismatch(self):
        result = run(
            "010-0000-0101",
            "안녕하세요, 강다인 팀장님.\n나: 네.",
            answer([item(None, "새 일")], speaker_name="다른 사람", speaker_company="다른 회사"),
            self.cards,
        )
        self.assertIn("본문의 이름과 연락처의 이름이 달라요.", all_checks(result))


class MergeTests(unittest.TestCase):
    def test_missing_previous_item_is_restored(self):
        cards = [card("강다인", "솔솔디자인", [item(1, "빠진 일")])]
        # Use the real company to match the contact.
        cards[0]["company"] = "별솔디자인"
        result = run(
            "010-0000-0101",
            "안녕하세요, 강다인 팀장님.\n나: 네.",
            answer([], speaker_name="강다인", speaker_company="별솔디자인"),
            cards,
        )
        self.assertEqual(len(result["items"]), 1)
        self.assertIn("AI가 빠뜨린 항목", result["items"][0]["check"])

    def test_change_keep_complete_and_new_ids(self):
        previous = [
            item(1, "유지할 일", due="2026-12-30", due_text="12/30까지"),
            item(2, "완료될 요청", due="2026-12-24", due_text="12/24까지", kind="상대 요청", work=[{"note": "old"}]),
        ]
        done = [item(9, "이미 끝난 일", change="완료")]
        cards = [card("강다인", "별솔디자인", previous, done=done)]
        result = run(
            "010-0000-0101",
            "안녕하세요, 강다인 팀장님.\n나: 네.",
            answer(
                [
                    item(1, "유지할 일", due="2026-12-30", due_text="12/30까지", change="유지"),
                    item(2, "완료될 요청", change="완료", kind="상대 요청"),
                    item(None, "새 약속", from_id=2, work=[]),
                    item(None, "새 일"),
                ],
                speaker_name="강다인",
                speaker_company="별솔디자인",
            ),
            cards,
        )
        ids = {item["prev_id"] for item in result["items"]} | {item["prev_id"] for item in result["done"]}
        self.assertNotIn(2, {item["prev_id"] for item in result["items"]})
        self.assertIn(2, {item["prev_id"] for item in result["done"]})
        new_items = [item for item in result["items"] if item["change"] == "추가"]
        self.assertTrue(new_items)
        self.assertTrue(all(item["prev_id"] not in {1, 2, 9} for item in new_items))
        copied = [item for item in new_items if item.get("from_id") == 2]
        self.assertTrue(copied)
        self.assertEqual(copied[0]["work"], [{"note": "old"}])

    def test_change_keeps_history(self):
        cards = [card("강다인", "별솔디자인", [item(1, "이전 글", due="2026-12-24", due_text="12/24까지", quote="이전 인용")])]
        result = run(
            "010-0000-0101",
            "안녕하세요, 강다인 팀장님.\n나: 네.",
            answer([item(1, "새 글", due="2026-12-31", due_text="12/31까지", quote="새 인용", change="변경")], speaker_name="강다인", speaker_company="별솔디자인"),
            cards,
        )
        merged_item = result["items"][0]
        self.assertEqual(merged_item["change"], "변경")
        self.assertEqual(merged_item["text"], "새 글")
        self.assertTrue(merged_item["history"])
        self.assertEqual(merged_item["history"][0]["text"], "이전 글")


class RealInputTests(unittest.TestCase):
    def test_day_of_month_is_a_date(self):
        ok = item(None, "제안서 보내기", due="2026-12-28", due_text="28일까지", quote="제안서는 28일까지 보내 드리겠습니다")
        bad = item(None, "자료 보내기", due="2026-12-29", due_text="28일까지", quote="제안서는 28일까지 보내 드리겠습니다")
        text = new_contact("010-0000-0101", "나: 제안서는 28일까지 보내 드리겠습니다")
        result = make_card(text, [], CONTACTS, fake(answer([ok, bad])))
        self.assertIsNone(result["items"][0]["check"])
        self.assertIn("기한 계산", result["items"][1]["check"])

    def test_email_contact(self):
        result = make_card(new_contact("dain@byeolsol.example"), [], CONTACTS, fake(answer([])))
        self.assertEqual(result["name"], "강다인")

    def test_from_id_order_does_not_matter(self):
        previous = card("강다인", "별솔디자인", [item(1, "교육비 알려 주기", kind="상대 요청", work=[{"status": "진행"}])])
        rows = [
            item(None, "교육비 알려 주기", from_id=1, quote="네"),
            item(1, "교육비 알려 주기", kind="상대 요청", change="완료", quote="네"),
        ]
        result = make_card(new_contact("010-0000-0101"), [previous], CONTACTS, fake(answer(rows)))
        self.assertIsNone(result["items"][0]["check"])
        self.assertEqual(result["items"][0]["work"], [{"status": "진행"}])

    def test_due_sent_as_date_and_sources_kept(self):
        seen = []

        def ask_with(rows):
            def ask(system, user, schema, name):
                seen.append(user)
                return answer(rows)
            return ask

        def contact(day, body):
            return new_contact("010-0000-0101", body).replace(FIRST_DATE, day)

        FIRST_DATE = new_contact("010-0000-0101").split("일시: ")[1][:10]
        cards = [make_card(contact("2026-12-22", "나: 차량 번호는 내일 오전까지 보내겠습니다."), [], CONTACTS, ask_with([
            item(None, "차량 번호 보내기", due="2026-12-23", due_text="내일 오전까지", quote="차량 번호는 내일 오전까지 보내겠습니다."),
            item(None, "교육 제안서 보내기", due="2026-12-28", due_text=None, quote="나"),
        ]))]
        cards = [make_card(contact("2026-12-23", "상대: 차량 번호는 잘 받았습니다."), cards, CONTACTS, ask_with([
            item(1, "차량 번호 보내기", change="완료", quote="차량 번호는 잘 받았습니다."),
            item(2, "교육 제안서 보내기", change="유지"),
        ]))]
        self.assertIn("차량 번호 보내기 | 2026-12-23", seen[1])
        self.assertNotIn("내일 오전까지", seen[1])
        self.assertEqual(cards[0]["done"][0]["done_quote"], "차량 번호는 잘 받았습니다.")
        self.assertEqual(cards[0]["done"][0]["done_at"], "2026-12-23")
        cards = [make_card(contact("2026-12-24", "상대: 네."), cards, CONTACTS, ask_with([item(2, "교육 제안서 보내기", change="유지")]))]
        self.assertEqual(cards[0]["items"][0]["source_at"], "2026-12-22")

    def test_received_but_kept_is_flagged(self):
        previous = card("강다인", "별솔디자인", [item(1, "차량 번호 보내기"), item(2, "교육 제안서 보내기")])
        rows = [item(1, "차량 번호 보내기", change="유지"), item(2, "교육 제안서 보내기", change="유지")]
        text = new_contact("010-0000-0101", "상대: 안녕하세요. 차량 번호는 잘 받았습니다. 제안서는 받았나요?")
        result = make_card(text, [previous], CONTACTS, fake(answer(rows)))
        self.assertIn("받았다고", result["items"][0]["check"])
        self.assertNotIn("받았다고", result["items"][1]["check"] or "")

    def test_time_is_filled_from_due_text(self):
        self.assertEqual(_fill_time("2026-12-24", "내일 오후 5시까지"), "2026-12-24 17:00")
        self.assertEqual(_fill_time("2026-12-24", "오전 9시 반"), "2026-12-24 09:30")
        self.assertEqual(_fill_time("2026-12-24", "내일 5시"), "2026-12-24")
        self.assertEqual(_fill_time("2026-12-24", "내일 오전까지"), "2026-12-24")

    def test_omitted_mark_is_cleared_when_item_returns(self):
        base = [card("강다인", "별솔디자인", [item(1, "교육 제안서 보내기", due="2026-12-28")])]
        text = new_contact("010-0000-0101")
        first = make_card(text, base, CONTACTS, fake(answer([])))
        self.assertIn("빠뜨린", first["items"][0]["check"])
        for change in ("유지", "변경"):
            row = item(1, "교육 제안서 보내기", due="2026-12-30", change=change, quote="네")
            second = make_card(text, [first], CONTACTS, fake(answer([row])))
            self.assertNotIn("빠뜨린", second["items"][0]["check"] or "")

    def test_unanswered_request_is_not_a_promise(self):
        text = new_contact("010-0000-0101", "상대: 회사 소개서를 받아 볼 수 있을까요?")
        rows = [
            item(None, "회사 소개서 보내기", quote="회사 소개서를 받아 볼 수 있을까요?"),
            item(None, "회사 소개서 받기", kind="상대 요청", quote="회사 소개서를 받아 볼 수 있을까요?"),
        ]
        result = make_card(text, [], CONTACTS, fake(answer(rows)))
        self.assertEqual([(i["kind"], i["text"]) for i in result["items"]], [("상대 요청", "회사 소개서 보내기")])

    def test_two_requests_in_one_sentence_are_kept(self):
        quote = "사진과 영수증을 보내 주세요."
        rows = [item(None, "사진 보내기", kind="상대 요청", quote=quote), item(None, "영수증 보내기", kind="상대 요청", quote=quote)]
        result = make_card(new_contact("010-0000-0101", "상대: " + quote), [], CONTACTS, fake(answer(rows)))
        self.assertEqual(len(result["items"]), 2)

    def test_deferred_answer_stays_a_request(self):
        text = new_contact("010-0000-0101", "상대: 안전모 사이즈도 알려 주세요.\n나: 확인해 보겠습니다.\n나: 견적은 내일까지 확인하고 보내겠습니다.")
        rows = [
            item(None, "안전모 사이즈 알려 주기", quote="확인해 보겠습니다."),
            item(None, "견적 보내기", due="2026-12-24", quote="견적은 내일까지 확인하고 보내겠습니다."),
        ]
        result = make_card(text, [], CONTACTS, fake(answer(rows)))
        self.assertEqual([i["kind"] for i in result["items"]], ["상대 요청", "내 약속"])

    def test_completion_needs_the_item_in_the_contact(self):
        previous = card("강다인", "별솔디자인", [item(1, "교육비 안내", kind="상대 요청"), item(2, "차량 번호 보내기")])
        rows = [
            item(1, "교육비 안내", kind="상대 요청", change="완료", quote="차량 번호는 잘 받았습니다."),
            item(2, "차량 번호 보내기", change="완료", quote="차량 번호는 잘 받았습니다."),
        ]
        text = new_contact("010-0000-0101", "상대: 차량 번호는 잘 받았습니다.")
        result = make_card(text, [previous], CONTACTS, fake(answer(rows)))
        self.assertEqual([i["text"] for i in result["items"]], ["교육비 안내"])
        self.assertIn("남겨 두었어요", result["items"][0]["check"])
        self.assertEqual([i["text"] for i in result["done"]], ["차량 번호 보내기"])

    def test_accepted_request_is_a_promise_and_received_item_is_done(self):
        previous = card("강다인", "별솔디자인", [item(1, "내년 단가표를 메일로 보내기", due="2026-12-22")])
        ask_line = "카탈로그도 두 부 보내 주실 수 있나요?"
        text = new_contact(
            "010-0000-0101",
            f"상대: 단가표는 잘 받았습니다. {ask_line}\n나: 네, 29일까지 우편으로 보내 드리겠습니다.",
        )
        for kind in ("내 약속", "상대 요청"):
            rows = [
                item(1, "단가표 우편 발송", due="2026-12-29", due_text="29일까지", change="변경", quote="네, 29일까지 우편으로 보내 드리겠습니다."),
                item(None, "카탈로그 2부 우편 발송", due="2026-12-29", due_text="29일까지", kind=kind, quote=ask_line),
            ]
            result = make_card(text, [previous], CONTACTS, fake(answer(rows)))
            self.assertEqual([(i["kind"], i["text"]) for i in result["items"]], [("내 약속", "카탈로그 2부 우편 발송")])
            self.assertEqual([i["done_quote"] for i in result["done"]], ["단가표는 잘 받았습니다."])

    def test_request_becomes_promise_when_i_give_a_date(self):
        previous = card("강다인", "별솔디자인", [item(1, "교육비 안내", kind="상대 요청")])
        for line, due, due_text, kind in (
            ("내일 오후 5시까지 말씀드리겠습니다.", "2026-12-24", "내일 오후 5시까지", "내 약속"),
            ("교육비는 확인해 보겠습니다.", None, None, "상대 요청"),
        ):
            rows = [item(1, "교육비 안내", due=due, due_text=due_text, change="변경", kind="내 약속", quote=line)]
            reply = answer(rows)
            reply["facts"] = [{"text": "답변 기한", "quote": line}, {"text": "인원: 3명", "quote": "인원은 3명입니다."}]
            text = new_contact("010-0000-0101", "상대: 교육비는요? 인원은 3명입니다.\n나: " + line)
            result = make_card(text, [previous], CONTACTS, fake(reply))
            self.assertEqual(result["items"][0]["kind"], kind)
            self.assertEqual([f["text"] for f in result["facts"]], ["인원: 3명"])

    def test_schema_is_closed(self):
        seen = {}

        def ask(system, user, schema, name):
            seen.update(schema)
            return answer([])

        make_card(new_contact("010-0000-0101"), [], CONTACTS, ask)

        def walk(node):
            if isinstance(node, dict):
                if node.get("type") == "object":
                    self.assertIs(node.get("additionalProperties"), False)
                    self.assertEqual(set(node["required"]), set(node["properties"]))
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(seen)


if __name__ == "__main__":
    unittest.main()