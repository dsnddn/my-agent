import copy
import os
import tempfile
import unittest
from pathlib import Path

import work_folder

CONTACTS = [{"이름": "윤도경", "회사": "도담건설"}, {"이름": "임하준", "회사": "마루물류"}]


def item(prev_id, text):
    return {"prev_id": prev_id, "kind": "내 약속", "text": text, "due": "2026-12-31", "check": None, "work": []}


def one_card(*items):
    return [{"name": "윤도경", "company": "도담건설", "items": list(items), "done": []}]


class Solar:
    """정해 둔 답을 돌려주고 몇 번 불렸는지 센다."""

    def __init__(self, *answers):
        self.answers, self.users = list(answers), []

    def __call__(self, system, user, schema, name):
        self.users.append(user)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def answer(ref, quote, status="진행", summary="요약"):
    return {"updates": [{"refs": [ref], "status": status, "summary": summary, "next": None, "next_due": None,
                         "next_due_text": None, "quote": quote, "reason": "이유"}]}


class WorkFolderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.clock = 1_798_000_000

    def write(self, name, text, encoding="utf-8"):
        path = self.folder / name
        path.write_bytes(text.encode(encoding))
        self.clock += 60
        os.utime(path, (self.clock, self.clock))

    def sync(self, cards, docs, solar):
        return work_folder.sync(cards, docs, CONTACTS, solar, self.folder)

    def check(self, state):
        return work_folder.check(state["cards"], state["docs"], CONTACTS, self.folder)

    def start(self):
        self.write("견적.txt", "교육비 합계: 1,000,000원")
        return self.sync(one_card(item(1, "교육비 안내")), {}, Solar(answer("c1-i1", "교육비 합계: 1,000,000원", summary="100만 원")))

    def test_first_read_then_no_call(self):
        state = self.start()
        self.assertEqual(state["calls"], 1)
        self.assertEqual(self.check(state)["pending"], 0)
        self.assertEqual(self.sync(state["cards"], state["docs"], Solar())["calls"], 0)

    def test_edit_replaces_instead_of_piling_up(self):
        state = self.start()
        for n in (2, 3):
            self.write("견적.txt", f"교육비 합계: {n},000,000원")
            self.assertEqual(self.check(state)["files"][0]["state"], "정리 전")
            state = self.sync(state["cards"], state["docs"], Solar(answer("c1-i1", f"교육비 합계: {n},000,000원", summary=f"{n}00만 원")))
        work = state["cards"][0]["items"][0]["work"]
        self.assertEqual([w["summary"] for w in work], ["300만 원"])
        self.assertEqual((state["changes"][0]["before"], state["changes"][0]["after"]), ("200만 원", "300만 원"))

    def test_whitespace_only_edit_is_ignored(self):
        state = self.start()
        self.write("견적.txt", "\n교육비  합계: 1,000,000원\r\n\r\n")
        self.assertEqual(self.check(state)["pending"], 0)

    def test_unrelated_and_other_company_never_call(self):
        self.write("비품.txt", "토너 주문함")
        self.write("다른회사.txt", "마루물류 교육비 견적")
        state = self.sync(one_card(item(1, "교육비 안내")), {}, Solar())
        self.assertEqual((state["calls"], state["pending"]), (0, 0))

    def test_new_task_makes_old_document_pending(self):
        self.write("견적.txt", "교육비 합계: 1,000,000원")
        state = self.sync([], {}, Solar())
        state["cards"] = one_card(item(1, "교육비 안내"))
        self.assertEqual(self.check(state)["pending"], 1)

    def test_finished_document_does_not_move_to_another_task(self):
        state = self.start()
        card = state["cards"][0]
        card["done"] = [card["items"].pop()]
        card["items"] = [item(2, "안전 교육 수칙 자료 보내기")]
        self.write("견적.txt", "안전 교육비 합계: 2,000,000원")
        after = self.sync(state["cards"], state["docs"], Solar())
        self.assertEqual((after["calls"], after["files"][0]["state"]), (0, "정리됨"))
        self.assertEqual(after["cards"][0]["items"][0]["work"], [])
        # 같은 일을 다시 부탁받으면 다시 살펴본다.
        state["cards"][0]["items"] = [item(3, "교육비 다시 안내")]
        self.assertEqual(self.check(state)["pending"], 1)

    def test_not_linked_is_read_once(self):
        self.write("견적.txt", "교육비 이야기")
        state = self.sync(one_card(item(1, "교육비 안내")), {}, Solar({"updates": []}))
        self.assertEqual((state["pending"], state["files"][0]["state"]), (0, "연결 안 됨"))

    def test_failure_keeps_card_and_retries(self):
        state = self.start()
        before = copy.deepcopy(state["cards"])
        self.write("견적.txt", "교육비 합계: 2,000,000원")
        failed = self.sync(state["cards"], state["docs"], Solar(ValueError("연결 실패")))
        self.assertEqual(failed["cards"], before)
        self.assertEqual((len(failed["errors"]), failed["pending"]), (1, 1))

    def test_deleted_document_is_removed_without_call(self):
        state = self.start()
        (self.folder / "견적.txt").unlink()
        self.assertEqual(self.check(state)["pending"], 1)
        state = self.sync(state["cards"], state["docs"], Solar())
        self.assertEqual((state["cards"][0]["items"][0]["work"], state["calls"], state["pending"]), ([], 0, 0))

    def test_done_needs_a_sent_sentence(self):
        for text, expected in (("교육비 알려 드림", "완료"), ("교육비 계산 끝", "진행"), ("교육비 아직 알리지 않음, 안내 예정", "진행")):
            self.write("기록.txt", text)
            state = self.sync(one_card(item(1, "교육비 안내")), {}, Solar(answer("c1-i1", text, "완료")))
            self.assertEqual(state["cards"][0]["items"][0]["work"][0]["status"], expected, text)

    def test_edit_after_done_asks_to_check(self):
        state = self.start()
        self.write("기록.txt", "교육비 알려 드림")
        state = self.sync(state["cards"], state["docs"], Solar(answer("c1-i1", "교육비 알려 드림", "완료")))
        self.assertEqual(state["cards"][0]["items"][0]["work"][-1]["status"], "완료")
        self.write("견적.txt", "교육비 합계: 2,000,000원")
        state = self.sync(state["cards"], state["docs"], Solar(answer("c1-i1", "교육비 합계: 2,000,000원")))
        self.assertIn("다시 알려야", state["cards"][0]["items"][0]["work"][-1]["check"])

    def test_unlinked_after_edit_removes_old_entry(self):
        state = self.start()
        self.write("견적.txt", "교육비 이 견적은 취소")
        state = self.sync(state["cards"], state["docs"], Solar({"updates": []}))
        self.assertEqual(state["cards"][0]["items"][0]["work"], [])
        self.assertEqual(state["changes"][0]["change"], "제거")

    def test_no_candidate_after_edit_removes_without_call(self):
        state = self.start()
        self.write("견적.txt", "프린터 토너")
        self.assertEqual(self.check(state)["pending"], 1)
        state = self.sync(state["cards"], state["docs"], Solar())
        self.assertEqual((state["cards"][0]["items"][0]["work"], state["calls"], state["pending"]), ([], 0, 0))

    def test_noun_ending_counts_as_sent(self):
        for text, expected in (("교육비 메일로 보냄", "완료"), ("교육비 보냄 예정", "진행")):
            self.write("기록.txt", text)
            state = self.sync(one_card(item(1, "교육비 안내")), {}, Solar(answer("c1-i1", text, "완료")))
            self.assertEqual(state["cards"][0]["items"][0]["work"][0]["status"], expected)

    def test_cp949_and_other_formats(self):
        self.write("메모장.txt", "교육비 합계", "cp949")
        self.write("견적.xlsx", "x")
        states = {f["name"]: f["state"] for f in work_folder.check(one_card(item(1, "교육비 안내")), {}, CONTACTS, self.folder)["files"]}
        self.assertEqual(states, {"메모장.txt": "정리 전", "견적.xlsx": "읽지 못함"})



class OpenDocumentTest(unittest.TestCase):
    def test_only_listed_documents_open(self):
        import tempfile
        from pathlib import Path
        from unittest import mock

        import work_folder

        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "folder"
            folder.mkdir()
            (folder / "견적.txt").write_text("가상", encoding="utf-8")
            (folder / "실행.bat").write_text("", encoding="utf-8")
            (Path(root) / "밖.txt").write_text("", encoding="utf-8")
            with mock.patch.object(work_folder.sys, "platform", "win32"), mock.patch.object(work_folder.subprocess, "Popen") as popen, mock.patch.object(work_folder, "_bring_to_front"):
                work_folder.open_document(folder, "견적.txt")
                popen.assert_called_once_with(["notepad.exe", str(folder / "견적.txt")])
                for name in ("../밖.txt", "실행.bat", "없음.txt", None):
                    with self.assertRaises(ValueError):
                        work_folder.open_document(folder, name)
                popen.assert_called_once()


if __name__ == "__main__":
    unittest.main()
