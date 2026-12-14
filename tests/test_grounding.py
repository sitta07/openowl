"""The grounding gate: what a summary may say is checked against the source in code, not trusted to the model."""
import pytest

from openowl.shared import llm

SOURCE = ("Nvidia reported revenue of $57 billion for the quarter, up 62% from a year earlier. "
          "Chief executive Jensen Huang said \"demand for Blackwell is off the charts\" on a call with analysts.")
TITLE = "Nvidia revenue jumps 62% as Jensen Huang points to Blackwell demand"


def story(**kw):
    base = {"headline": "", "what": "", "why": "", "takeaway": ""}
    return base | kw


# ---------- parse: five labelled lines instead of a JSON grammar ----------
def test_parse_reads_labelled_lines_and_ignores_chatter():
    out = llm.parse("Sure!\n**HEADLINE:** หัวข่าว\nWHAT: เนื้อหา\nWHY: เหตุผล\nTAKEAWAY: -\nSTATUS: Confirmed\nSUBJECT: Nvidia")
    assert out["headline"] == "หัวข่าว" and out["what"] == "เนื้อหา" and out["subject"] == "Nvidia"
    assert out["status"] == "confirmed"


def test_parse_unknown_status_falls_back_to_reported():
    assert llm.parse("STATUS: maybe")["status"] == "reported"


# ---------- numbers and quotes ----------
def test_numbers_from_the_source_pass():
    s = story(headline="Nvidia รายได้โต 62%", what="รายได้ไตรมาสนี้ $57 พันล้าน")
    assert llm.unsupported(s, SOURCE) == []


def test_invented_number_is_caught():
    s = story(what="รายได้ $57 พันล้าน กำไร 31 พันล้าน")
    assert llm.unsupported(s, SOURCE) == ["31"]


def test_invented_quote_is_caught():
    s = story(why='Jensen Huang กล่าวว่า "we will double revenue next year"')
    assert llm.unsupported(s, SOURCE) == ["we will double revenue next year"]


def test_quote_from_the_source_passes():
    s = story(why='Jensen Huang กล่าวว่า "demand for Blackwell is off the charts"')
    assert llm.unsupported(s, SOURCE) == []


@pytest.mark.parametrize("answer,ok", [("ราคา 172.3 ดอลลาร์", True), ("ราคา 172 ดอลลาร์", True),
                                       ("ลดลง 17.8%", True), ("ราคา 180 ดอลลาร์", False)])
def test_chat_answers_may_round_honestly(answer, ok):
    facts = '{"price": 172.29, "month_change_pct": -17.82}'
    assert (llm.loose_unsupported(answer, facts) == []) is ok


# ---------- names: the right article, in English letters ----------
def test_names_take_proper_names_not_title_case_words():
    # a name counts when the source also capitalises it mid-sentence; "Revenue" or "Jumps" never qualify
    assert llm.names(TITLE, SOURCE) == ["Jensen", "Huang", "Blackwell"]


def test_names_in_english_pass():
    s = story(headline="Nvidia รายได้โต", what="Jensen Huang บอกว่า Blackwell ขายดี")
    assert llm.missing_names(s, TITLE, SOURCE) == []


def test_names_spelled_in_thai_fail():
    # the Broadcom/บรอดแคสต์ failure: names turned into Thai script
    s = story(headline="เอ็นวิเดียรายได้โต", what="เจนเซน หวง บอกว่าแบล็กเวลล์ขายดี")
    assert llm.missing_names(s, TITLE, SOURCE)


def test_summary_of_another_article_fails():
    s = story(headline="OpenAI เปิดตัวโมเดลใหม่", what="Sam Altman ประกาศ GPT รุ่นใหม่")
    assert llm.missing_names(s, TITLE, SOURCE)


# ---------- language and advice ----------
def test_thai_share():
    assert llm.thai_share(story(what="ข่าวนี้เป็นภาษาไทย")) == 1
    assert llm.thai_share(story(what="This is English")) == 0


@pytest.mark.parametrize("text", ["นักลงทุนควรซื้อหุ้นนี้", "น่าลงทุนมาก", "ควรพิจารณาลงทุนใน Broadcom", "ถือหุ้นต่อได้"])
def test_investment_advice_is_caught(text):
    assert llm.ADVICE.search(text)


@pytest.mark.parametrize("text", ["ราคาหุ้นลดลง 12%", "บริษัทจะประกาศงบเดือนหน้า"])
def test_facts_are_not_advice(text):
    assert not llm.ADVICE.search(text)


# ---------- text shaping ----------
def test_clip_keeps_whole_sentences_and_closes_brackets():
    assert llm.clip("ประโยคแรก ประโยคที่สอง (วงเล็บยาว", 25) == "ประโยคแรก ประโยคที่สอง"
    assert llm.clip("สั้น", 25) == "สั้น"


def test_tidy_removes_polite_particles():
    assert llm.tidy("รายได้โตขึ้นครับ  และกำไรดีค่ะ") == "รายได้โตขึ้น และกำไรดี"


def test_drop_repeats_cuts_restated_text():
    s = llm.drop_repeats(story(what="Nvidia ประกาศรายได้ไตรมาสล่าสุด 57 พันล้านดอลลาร์",
                               why="ตลาดตอบรับดี Nvidia ประกาศรายได้ไตรมาสล่าสุด 57 พันล้านดอลลาร์", takeaway="-"))
    assert s["why"] == "ตลาดตอบรับดี" and s["takeaway"] == ""


# ---------- the whole gate, with the model replaced ----------
GOOD = ("HEADLINE: Nvidia รายได้โต 62%\nWHAT: Nvidia รายงานรายได้ $57 พันล้าน Jensen Huang บอกว่า Blackwell ขายดี\n"
        "WHY: เป็นไตรมาสที่โตแรง\nTAKEAWAY: -\nSTATUS: confirmed\nSUBJECT: Nvidia")
INVENTED = GOOD.replace("WHY: เป็นไตรมาสที่โตแรง", "WHY: กำไรสุทธิ 31 พันล้าน")
ITEM = {"source": "Reuters", "title": TITLE, "depth": "article"}


def fake_chat(replies):
    calls = []

    def chat(msgs, n=420, model=None, ctx=None):
        calls.append(msgs)
        if "NAMES:" in msgs[-1]["content"]:
            return "NONE"
        return replies.pop(0)
    return chat, calls


def test_gate_accepts_a_grounded_story(monkeypatch):
    chat, _ = fake_chat([GOOD])
    monkeypatch.setattr(llm, "chat", chat)
    s, note = llm.summarize(ITEM, SOURCE, "AI news")
    assert note == "ok" and s["headline"] == "Nvidia รายได้โต 62%"


def test_gate_asks_for_a_rewrite_then_accepts(monkeypatch):
    chat, calls = fake_chat([INVENTED, GOOD])
    monkeypatch.setattr(llm, "chat", chat)
    s, note = llm.summarize(ITEM, SOURCE, "AI news")
    assert note == "fixed on retry" and "31" in calls[1][-1]["content"]


def test_gate_drops_a_story_that_stays_wrong(monkeypatch):
    chat, _ = fake_chat([INVENTED, INVENTED])
    monkeypatch.setattr(llm, "chat", chat)
    s, note = llm.summarize(ITEM, SOURCE, "AI news")
    assert s is None and note.startswith("dropped")


def test_restore_names_replaces_thai_spelling(monkeypatch):
    monkeypatch.setattr(llm, "chat", lambda *a, **k: "เอ็นวิเดีย => Nvidia\nNONE")
    s = llm.restore_names(story(headline="เอ็นวิเดียรายได้โต"), SOURCE)
    assert s["headline"] == "Nvidiaรายได้โต"
